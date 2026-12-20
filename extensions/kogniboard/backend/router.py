import asyncio
import base64
import io
import json
import logging
import os
import uuid
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Any, Optional, Set, Tuple

import httpx
from fastapi import APIRouter, Depends, HTTPException, Header, WebSocket, WebSocketDisconnect, Request, UploadFile, File, Query
from fastapi.responses import StreamingResponse, HTMLResponse
from pydantic import BaseModel
from sqlalchemy import select, delete, update
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from core.dependencies import get_db_session
from utils.security import get_current_account_id

from .models import (
    BoardroomCompany,
    BoardroomCompanyShare,
    BoardroomAgent,
    BoardroomMeeting,
    BoardroomTurn,
    BoardroomChatThread,
    BoardroomDirectMessage,
    BoardroomHeartbeatConfig,
    BoardroomHeartbeatRun,
    BoardroomMeetSession,
    BoardroomActa,
)
from .permissions import (
    build_company_out,
    ensure_company_shares_table,
    find_account_by_identifier,
    get_company_access,
    get_company_shares_overview,
    list_accessible_companies_out,
    verify_workspace_access,
)
from .schemas import (
    CompanyCreate,
    CompanyUpdate,
    CompanyOut,
    CompanyShareCreateRequest,
    CompanyShareUpdateRequest,
    CompanyShareItemOut,
    CompanySharesOverviewOut,
    AgentCreate,
    AgentUpdate,
    AgentOut,
    MeetingCreate,
    MeetingParticipantsUpdate,
    MeetingOut,
    MeetingDetailOut,
    UserTurnRequest,
    MeetingContextUpdateRequest,
    UserTurnResponse,
    TurnQueueItem,
    AgentReplyItem,
    MeetingTaskAssignRequest,
    MeetingTaskAssignResponse,
    MeetingEndResponse,
    WebRTCOfferRequest,
    ChatThreadCreateRequest,
    ChatThreadUpdateRequest,
    ThreadToMeetingRequest,
    ChatThreadOut,
    DirectMessageOut,
    DirectChatSendRequest,
    DirectChatSendResponse,
    AgentToAgentMessageRequest,
    ChatThreadActaRequest,
    MeetingTurnOut,
    ThreadCallRequest,
    ActaOut,
    SaveCloudDocRequest,
    SaveCloudDocResponse,
    HeartbeatConfigUpdate,
    HeartbeatConfigOut,
    HeartbeatRunTriggerRequest,
    HeartbeatRunOut,
    ElevenLabsConfigOut,
    ElevenLabsConfigUpdate,
    GoogleMeetOAuthConfigUpdate,
    GoogleMeetStatusOut,
    MeetSessionCreateRequest,
    MeetSessionOut,
    MeetBotStatusWebhook,
)
from .unified_thread import (
    build_meeting_prior_history,
    call_turns_as_transient_messages,
    ensure_attachments_columns,
    find_active_thread_meeting,
    load_thread_call_turns,
    load_thread_chat_messages,
    map_active_meetings_by_thread,
    merge_chat_history,
    merge_for_call_view,
    merge_for_chat_view,
)
from .presets import COMPANY_PRESETS, list_presets
from .tts import (
    GLOBAL_USAGE_ACCOUNT,
    TTSUnavailableError,
    elevenlabs_status,
    list_elevenlabs_voices,
    reset_cooldown,
    synthesize_speech,
    validate_api_key,
)
from core.repositories.secret_repository import SecretRepository
from .cloud_docs import (
    save_markdown_as_onlyoffice_doc,
    list_company_cloud_docs,
    sync_company_cloud_workspace,
)
from .heartbeat import (
    get_or_create_heartbeat_config,
    list_company_pending_tasks,
    run_company_heartbeat,
    sync_company_heartbeat_schedule,
    ensure_all_heartbeats_scheduled,
    _running_companies,
)
from .actas_store import (
    get_company_acta_full,
    list_company_actas,
    search_company_actas,
    serialize_acta,
)
from .orchestrator import (
    run_meeting_turn,
    finalize_meeting,
    finalize_chat_thread_acta,
    assign_boardroom_task,
    run_direct_chat_turn,
    stream_direct_chat_turn,
    run_agent_conversation,
    reset_acp_thread,
)
from .google_meet import (
    normalize_meet_url,
    is_valid_meet_url,
    get_google_oauth_credentials,
    save_google_oauth_credentials,
    save_google_refresh_token,
    clear_google_oauth_connection,
    get_google_connection_info,
    build_google_calendar_auth_url,
    exchange_code_for_google_tokens,
    fetch_google_user_email,
    get_fresh_google_access_token,
    create_google_meet_calendar_event,
    list_upcoming_google_meet_events,
    get_meet_bot_health,
    dispatch_meet_bot_leave,
    ensure_meeting_and_join_session,
    ensure_meet_scheduler_started,
)

logger = logging.getLogger("kogniboard")

router = APIRouter(prefix="/api/kogniboard", tags=["kogniboard"])

KOKORO_TTS_URL = os.getenv("KOKORO_TTS_URL", "http://localhost:8011")
MEDIA_WORKER_URL = os.getenv("KOGNIBOARD_MEDIA_URL", "http://localhost:8017")
CALLBACK_API_URL = os.getenv("KOGNIBOARD_CALLBACK_API_URL", "").strip()
WORKER_SECRET = os.getenv("KOGNIBOARD_WORKER_SECRET", "kogniboard-local-dev-secret")

# Hub WebSocket en memoria por meeting_id para eventos de UI en tiempo real
_meeting_sockets: Dict[str, Set[WebSocket]] = {}

# Hub WebSocket en memoria por thread_id para sincronización en tiempo real de chats (Web <-> Android)
_thread_sockets: Dict[str, Set[WebSocket]] = {}


async def broadcast_thread_event(thread_id: str, payload: Dict[str, Any]):
    conns = list(_thread_sockets.get(thread_id, set()))
    if not conns:
        return
    dead = []
    for ws in conns:
        try:
            await ws.send_json(payload)
        except Exception:
            dead.append(ws)
    for ws in dead:
        _thread_sockets.get(thread_id, set()).discard(ws)

# Anuncios en vivo (`agent_interim`) retenidos por meeting para que el worker
# WebRTC (Pipecat) los recoja por polling interno y los hable mientras el
# turno HTTP aún está en curso — el worker no escucha el WS de la UI.
_meeting_interim_events: Dict[str, List[Dict[str, Any]]] = {}
_meeting_interim_seq: Dict[str, int] = {}

# Contexto seleccionado en la UI (ContextSelectorButton: OnlyOffice / RAG) por meeting_id,
# para que también esté disponible en turnos de voz WebRTC (Pipecat) y continuaciones.
_meeting_selected_context: Dict[str, List[Dict[str, Any]]] = {}


async def broadcast_meeting_event(meeting_id: str, payload: Dict[str, Any]):
    if isinstance(payload, dict) and payload.get("type") == "agent_interim":
        seq = _meeting_interim_seq.get(meeting_id, 0) + 1
        _meeting_interim_seq[meeting_id] = seq
        bucket = _meeting_interim_events.setdefault(meeting_id, [])
        bucket.append({**payload, "seq": seq})
        if len(bucket) > 100:
            del bucket[:-100]
    conns = list(_meeting_sockets.get(meeting_id, set()))
    dead = []
    for ws in conns:
        try:
            await ws.send_json(payload)
        except Exception:
            dead.append(ws)
    for ws in dead:
        _meeting_sockets.get(meeting_id, set()).discard(ws)


async def _get_owned_company(
    db: AsyncSession,
    company_id: uuid.UUID,
    account_id: str,
    required_roles: Optional[tuple] = None,
) -> BoardroomCompany:
    access = await get_company_access(
        db=db,
        company_id=company_id,
        account_id=account_id,
        required_roles=required_roles,
    )
    return access.company


async def _get_owned_meeting(db: AsyncSession, meeting_id: uuid.UUID, account_id: Optional[str] = None) -> BoardroomMeeting:
    await ensure_attachments_columns(db)
    stmt = (
        select(BoardroomMeeting)
        .options(
            selectinload(BoardroomMeeting.turns),
            selectinload(BoardroomMeeting.company).selectinload(BoardroomCompany.agents),
        )
        .where(BoardroomMeeting.id == meeting_id)
    )
    res = await db.execute(stmt)
    meeting = res.scalar_one_or_none()
    if not meeting:
        raise HTTPException(status_code=404, detail="Reunión no encontrada")
    if account_id and meeting.account_id != uuid.UUID(account_id):
        try:
            await get_company_access(db, meeting.company_id, account_id)
        except HTTPException:
            raise HTTPException(status_code=404, detail="Reunión no encontrada")
    return meeting


async def _meeting_detail_unified(
    db: AsyncSession, meeting: BoardroomMeeting, account_id: Optional[str] = None
) -> MeetingDetailOut:
    """MeetingDetailOut con `turns` fusionados del hilo común (chat + llamadas) en orden cronológico."""
    base = MeetingDetailOut.model_validate(meeting, from_attributes=True)
    own_turns = list(meeting.turns or [])
    if not meeting.thread_id:
        base.turns = [MeetingTurnOut.model_validate(t, from_attributes=True) for t in own_turns]
        return base

    account_uuid = uuid.UUID(account_id) if account_id else meeting.account_id
    agents_by_id = (
        {a.id: a for a in (meeting.company.agents or [])} if meeting.company is not None else {}
    )
    chat_messages = await load_thread_chat_messages(
        db, meeting.thread_id, account_uuid, limit=400
    )
    other_call_turns = await load_thread_call_turns(
        db, meeting.thread_id, account_uuid, exclude_meeting_id=meeting.id, limit=400
    )
    merged = merge_for_call_view(
        meeting, own_turns, other_call_turns, chat_messages, agents_by_id
    )
    base.turns = [MeetingTurnOut.model_validate(t) for t in merged]
    return base


# =====================================================================
# Presets, Voces y Estado del Worker WebRTC
# =====================================================================

ELEVENLABS_SECRET_KEY = "BOARDROOM_ELEVENLABS_API_KEY"
# Nombre canónico en el resto de la plataforma (Ajustes → Llaves de API y
# core.tts_manager). El resolver de KogniBoard solo miraba el nombre propio
# BOARDROOM_*, así que una key guardada desde Ajustes generales era invisible
# aquí y todo el TTS caía a Kokoro. Se leen ambos (propio primero) y al
# guardar se escriben los dos para mantenerlos sincronizados.
ELEVENLABS_CANONICAL_SECRET_KEY = "ELEVENLABS_API_KEY"
ELEVENLABS_SECRET_KEYS = (ELEVENLABS_SECRET_KEY, ELEVENLABS_CANONICAL_SECRET_KEY)
_elevenlabs_key_cache: Dict[str, Any] = {}  # account_id -> (timestamp, key, source)


async def _resolve_elevenlabs_key(
    db: Optional[AsyncSession], account_id: Optional[str]
) -> Tuple[Optional[str], Optional[str]]:
    """Key de ElevenLabs de la cuenta (secreto cifrado, cacheado 60s) o, si no
    hay, la del entorno ELEVENLABS_API_KEY. Devuelve (key, 'account'|'env'|None)."""
    import time as _time

    if account_id and db is not None:
        cached = _elevenlabs_key_cache.get(account_id)
        if cached and (_time.time() - cached[0]) < 60:
            return cached[1], cached[2]
        secret = None
        try:
            repo = SecretRepository(db)
            for key_name in ELEVENLABS_SECRET_KEYS:
                secret = await repo.get_decrypted_secret(uuid.UUID(account_id), key_name)
                if secret:
                    break
        except Exception:
            secret = None
        if secret:
            _elevenlabs_key_cache[account_id] = (_time.time(), secret, "account")
            return secret, "account"
    env_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    if env_key:
        return env_key, "env"
    return None, None


def _elevenlabs_config_out(
    account_id: Optional[str],
    key: Optional[str],
    source: Optional[str],
    *,
    voices_count: Optional[int] = None,
    message: Optional[str] = None,
) -> ElevenLabsConfigOut:
    status = elevenlabs_status(
        api_key=key, usage_account=account_id or GLOBAL_USAGE_ACCOUNT
    )
    return ElevenLabsConfigOut(
        configured=bool(key),
        source=source,
        api_key_hint=f"••••{key[-4:]}" if key and len(key) >= 4 else None,
        model_id=status["model_id"],
        chars_used_month=status["chars_used_month"],
        monthly_char_budget=status["monthly_char_budget"],
        chars_remaining_month=status["chars_remaining_month"],
        cooldown_remaining_seconds=status["cooldown_remaining_seconds"],
        voices_count=voices_count,
        message=message,
    )

@router.get("/presets")
async def get_company_presets(account_id: str = Depends(get_current_account_id)):
    return {"presets": list_presets()}


@router.get("/voices")
async def get_available_voices(
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    fallback = [
        {"id": "ef_dora", "label": "Dora (Kokoro Local - ES)", "engine": "kokoro"},
        {"id": "es-MX-DaliaNeural", "label": "Dalia (Edge-TTS - ES MX)", "engine": "edge"},
        {"id": "es-MX-JorgeNeural", "label": "Jorge (Edge-TTS - ES MX)", "engine": "edge"},
        {"id": "es-ES-AlvaroNeural", "label": "Álvaro (Edge-TTS - ES ES)", "engine": "edge"},
        {"id": "es-ES-ElviraNeural", "label": "Elvira (Edge-TTS - ES ES)", "engine": "edge"},
        {"id": "es-CL-CatalinaNeural", "label": "Catalina (Edge-TTS - ES CL)", "engine": "edge"},
        {"id": "es-CL-LorenzoNeural", "label": "Lorenzo (Edge-TTS - ES CL)", "engine": "edge"},
    ]
    el_key, _el_source = await _resolve_elevenlabs_key(db, account_id)
    elevenlabs_voices = await list_elevenlabs_voices(api_key=el_key)
    tts_online = False
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{KOKORO_TTS_URL}/voices")
            if resp.status_code == 200:
                raw_voices = resp.json().get("voices", [])
                seen = {v["id"] for v in fallback}
                extra = []
                for v in raw_voices:
                    if v not in seen:
                        engine = "edge" if "-" in v else "kokoro"
                        extra.append({"id": v, "label": f"{v} ({engine})", "engine": engine})
                fallback = fallback + extra
                tts_online = True
    except Exception:
        pass
    return {
        "voices": fallback,
        "tts_online": tts_online,
        "elevenlabs_voices": elevenlabs_voices,
        "elevenlabs": elevenlabs_status(api_key=el_key, usage_account=account_id),
    }


@router.get("/media-status")
async def get_media_worker_status(account_id: str = Depends(get_current_account_id)):
    try:
        async with httpx.AsyncClient(timeout=2.5) as client:
            resp = await client.get(f"{MEDIA_WORKER_URL}/health")
            if resp.status_code == 200:
                return {"online": True, "details": resp.json()}
    except Exception as exc:
        return {"online": False, "error": str(exc)}
    return {"online": False}


class TTSPreviewRequest(BaseModel):
    text: str
    voice: str = "ef_dora"
    speed: float = 1.0
    # ElevenLabs (opcional): si viene elevenlabs_voice_id y el motor lo permite,
    # se intenta ElevenLabs primero y Kokoro/Edge como fallback.
    tts_engine: str = "auto"
    elevenlabs_voice_id: Optional[str] = None
    # Solo para el endpoint interno: los workers lo pasan para resolver la
    # API key/cuota de la cuenta dueña de la reunión.
    meeting_id: Optional[str] = None


async def _synthesize_or_502(
    payload: TTSPreviewRequest,
    db: Optional[AsyncSession] = None,
    account_id: Optional[str] = None,
):
    if account_id is None and payload.meeting_id and db is not None:
        try:
            meeting = await _get_owned_meeting(db, uuid.UUID(payload.meeting_id), account_id=None)
            account_id = str(meeting.account_id)
        except Exception:
            account_id = None
    api_key, _source = await _resolve_elevenlabs_key(db, account_id)
    try:
        audio, content_type, engine_used = await synthesize_speech(
            payload.text,
            kokoro_voice=payload.voice,
            elevenlabs_voice_id=payload.elevenlabs_voice_id,
            tts_engine=payload.tts_engine,
            speed=payload.speed,
            api_key=api_key,
            usage_account=account_id or GLOBAL_USAGE_ACCOUNT,
        )
    except TTSUnavailableError as exc:
        raise HTTPException(status_code=502, detail=f"Error en servicio TTS: {exc}")
    from fastapi.responses import Response

    return Response(
        content=audio,
        media_type=content_type,
        headers={"X-TTS-Engine": engine_used},
    )


@router.post("/tts/preview")
async def tts_preview(
    payload: TTSPreviewRequest,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """Sintetiza audio (ElevenLabs → Kokoro) para probar voces o reproducir respuestas."""
    return await _synthesize_or_502(payload, db=db, account_id=account_id)


@router.post("/internal/tts")
async def internal_tts(
    payload: TTSPreviewRequest,
    x_boardroom_worker_secret: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db_session),
):
    """Endpoint interno para los workers WebRTC/Meet: centraliza ElevenLabs→Kokoro
    para que la API key y el contador de cuota vivan solo en este backend."""
    if x_boardroom_worker_secret != WORKER_SECRET:
        raise HTTPException(status_code=403, detail="Unauthorized worker secret")
    return await _synthesize_or_502(payload, db=db)


@router.get("/tts/elevenlabs-config", response_model=ElevenLabsConfigOut)
async def get_elevenlabs_config(
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """Estado de la API key de ElevenLabs de la cuenta (nunca devuelve la key)."""
    key, source = await _resolve_elevenlabs_key(db, account_id)
    return _elevenlabs_config_out(account_id, key, source)


@router.put("/tts/elevenlabs-config", response_model=ElevenLabsConfigOut)
async def update_elevenlabs_config(
    payload: ElevenLabsConfigUpdate,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """Valida la key contra ElevenLabs y la guarda cifrada en los secretos de la cuenta."""
    candidate = payload.api_key.strip()
    valid, message = await validate_api_key(candidate)
    if not valid:
        raise HTTPException(status_code=400, detail=message)
    repo = SecretRepository(db)
    # Escribir también el nombre canónico: es el que leen Ajustes generales y
    # core.tts_manager; si solo se guardara el BOARDROOM_*, ambas UIs
    # mostrarían estados distintos de la misma key.
    for key_name in ELEVENLABS_SECRET_KEYS:
        await repo.set_secret(
            uuid.UUID(account_id),
            key_name,
            candidate,
            "ElevenLabs API key for KogniBoard TTS",
        )
    _elevenlabs_key_cache.pop(account_id, None)
    reset_cooldown()
    voices = await list_elevenlabs_voices(api_key=candidate, force_refresh=True)
    return _elevenlabs_config_out(
        account_id, candidate, "account", voices_count=len(voices), message=message
    )


@router.delete("/tts/elevenlabs-config", response_model=ElevenLabsConfigOut)
async def delete_elevenlabs_config(
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """Borra la key guardada de la cuenta (si hay ELEVENLABS_API_KEY en el entorno, seguirá activa)."""
    repo = SecretRepository(db)
    for key_name in ELEVENLABS_SECRET_KEYS:
        try:
            await repo.delete_secret(uuid.UUID(account_id), key_name)
        except Exception:
            pass
    _elevenlabs_key_cache.pop(account_id, None)
    key, source = await _resolve_elevenlabs_key(db, account_id)
    return _elevenlabs_config_out(
        account_id, key, source, message="API key de ElevenLabs eliminada de tu cuenta."
    )


@router.post("/stt")
async def transcribe_dictation_audio(
    audio: UploadFile = File(...),
    account_id: str = Depends(get_current_account_id),
):
    """Transcribe audio dictado desde el navegador usando Faster-Whisper de KognitoAI."""
    from utils.audio_transcriber import transcribe_audio_file

    raw_bytes = await audio.read()
    if not raw_bytes:
        return {"text": ""}

    filename = (audio.filename or "audio.webm").lower()
    ctype = (audio.content_type or "").lower()
    if "ogg" in ctype or filename.endswith(".ogg"):
        fmt = "ogg"
    elif "wav" in ctype or filename.endswith(".wav"):
        fmt = "wav"
    elif "mp4" in ctype or "m4a" in ctype or filename.endswith((".mp4", ".m4a")):
        fmt = "mp4"
    else:
        fmt = "webm"

    try:
        text = await transcribe_audio_file(io.BytesIO(raw_bytes), file_format=fmt)
        return {"text": (text or "").strip()}
    except Exception as exc:
        logger.error(f"Error transcribiendo dictado en KogniBoard: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error al transcribir audio: {exc}")


@router.post("/attachments/parse")
async def parse_chat_attachment(
    file: UploadFile = File(...),
    account_id: str = Depends(get_current_account_id),
):
    """Procesa un archivo adjunto (imagen o documento) para enviarlo en chat 1 a 1 o videollamada."""
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="El archivo está vacío.")
    if len(raw_bytes) > 20 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="El archivo supera el límite de 20 MB.")

    filename = file.filename or "archivo"
    ctype = (file.content_type or "").lower()
    ext = os.path.splitext(filename)[1].lower()

    image_exts = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
    if ctype.startswith("image/") or ext in image_exts:
        mime = ctype if ctype.startswith("image/") else (
            "image/png" if ext == ".png"
            else "image/webp" if ext == ".webp"
            else "image/gif" if ext == ".gif"
            else "image/jpeg"
        )
        b64 = base64.b64encode(raw_bytes).decode("ascii")
        return {
            "kind": "image",
            "filename": filename,
            "mime_type": mime,
            "image_base64": b64,
            "size_bytes": len(raw_bytes),
        }

    # Documento: extraer texto con parser de KognitoAI
    extracted_text = ""
    try:
        from utils.document_parser import extract_text_and_metadata_from_document

        extracted_text, _ = await extract_text_and_metadata_from_document(filename, raw_bytes)
    except Exception as exc:
        logger.warning(f"extract_text_and_metadata_from_document falló para {filename}: {exc}")

    if not extracted_text:
        try:
            extracted_text = raw_bytes.decode("utf-8", errors="ignore")
        except Exception:
            extracted_text = ""

    extracted_text = (extracted_text or "").strip()
    if not extracted_text:
        raise HTTPException(
            status_code=422,
            detail=f"No se pudo extraer texto legible del documento '{filename}'.",
        )

    return {
        "kind": "document",
        "filename": filename,
        "mime_type": ctype or None,
        "extracted_text": extracted_text[:28000],
        "chars": len(extracted_text),
        "size_bytes": len(raw_bytes),
    }


# =====================================================================
# Empresas y Agentes (Organigrama)
# =====================================================================

@router.get("/companies", response_model=List[CompanyOut])
async def list_companies(
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    return await list_accessible_companies_out(db, account_id)


@router.post("/companies", response_model=CompanyOut)
async def create_company(
    payload: CompanyCreate,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    if payload.workspace_id is not None:
        await verify_workspace_access(db, payload.workspace_id, account_id)

    preset = COMPANY_PRESETS.get(payload.preset_id) if payload.preset_id else None
    company = BoardroomCompany(
        account_id=uuid.UUID(account_id),
        workspace_id=payload.workspace_id,
        name=payload.name.strip(),
        mission=payload.mission or (preset["mission"] if preset else ""),
        context_summary=payload.context_summary or "",
    )
    db.add(company)
    await db.flush()

    if preset:
        for agent_cfg in preset["agents"]:
            db.add(BoardroomAgent(company_id=company.id, **agent_cfg))

    await db.commit()
    access = await get_company_access(db, company.id, account_id)
    return await build_company_out(db, access)


@router.patch("/companies/{company_id}", response_model=CompanyOut)
async def update_company(
    company_id: uuid.UUID,
    payload: CompanyUpdate,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    access = await get_company_access(db, company_id, account_id, required_roles=("owner", "editor"))
    company = access.company
    prev_workspace_id = company.workspace_id
    updates = payload.model_dump(exclude_unset=True)
    if "workspace_id" in updates and updates["workspace_id"] is not None:
        await verify_workspace_access(db, updates["workspace_id"], account_id)
    for field, value in updates.items():
        setattr(company, field, value)
    db.add(company)
    await db.commit()

    if "workspace_id" in updates and company.workspace_id != prev_workspace_id:
        try:
            await sync_company_cloud_workspace(db=db, account_id=str(company.account_id), company=company)
        except Exception as exc:
            logger.warning(f"No se pudo sincronizar workspace en documentos de la empresa: {exc}")
        for agent in (company.agents or []):
            reset_acp_thread(f"kogniboard-dm-{agent.id}")

    refreshed = await get_company_access(db, company_id, account_id)
    return await build_company_out(db, refreshed)


@router.delete("/companies/{company_id}")
async def delete_company(
    company_id: uuid.UUID,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    company = await _get_owned_company(db, company_id, account_id, required_roles=("owner",))
    await db.delete(company)
    await db.commit()
    return {"status": "deleted", "company_id": str(company_id)}


# =====================================================================
# Compartición de Equipos (directa + heredada desde Workspaces)
# =====================================================================

@router.get("/companies/{company_id}/shares", response_model=CompanySharesOverviewOut)
async def get_company_shares(
    company_id: uuid.UUID,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    access = await get_company_access(db, company_id, account_id)
    return await get_company_shares_overview(db, access)


@router.post("/companies/{company_id}/shares", response_model=CompanyShareItemOut)
async def share_company_with_user(
    company_id: uuid.UUID,
    payload: CompanyShareCreateRequest,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    await ensure_company_shares_table(db)
    access = await get_company_access(db, company_id, account_id, required_roles=("owner", "editor"))
    company = access.company

    identifier = (payload.identifier or payload.email or "").strip()
    if not identifier:
        raise HTTPException(status_code=400, detail="Debes indicar un email o nombre de usuario.")

    target_account = await find_account_by_identifier(db, identifier)
    if target_account.id == company.account_id:
        raise HTTPException(status_code=409, detail="Este usuario ya es el propietario del equipo.")

    existing = (
        await db.execute(
            select(BoardroomCompanyShare).where(
                BoardroomCompanyShare.company_id == company.id,
                BoardroomCompanyShare.account_id == target_account.id,
            )
        )
    ).scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=409, detail="El usuario ya tiene acceso directo a este equipo.")

    share = BoardroomCompanyShare(
        company_id=company.id,
        account_id=target_account.id,
        role=payload.role,
        shared_by_account_id=uuid.UUID(account_id),
    )
    db.add(share)
    await db.commit()
    await db.refresh(share)

    return CompanyShareItemOut(
        account_id=target_account.id,
        email=getattr(target_account, "email", None),
        name=getattr(target_account, "name", None),
        username=getattr(target_account, "username", None),
        role=share.role,
        created_at=share.created_at,
    )


@router.put("/companies/{company_id}/shares/{target_account_id}", response_model=CompanyShareItemOut)
async def update_company_share_role(
    company_id: uuid.UUID,
    target_account_id: uuid.UUID,
    payload: CompanyShareUpdateRequest,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    await ensure_company_shares_table(db)
    await get_company_access(db, company_id, account_id, required_roles=("owner", "editor"))

    share = (
        await db.execute(
            select(BoardroomCompanyShare).where(
                BoardroomCompanyShare.company_id == company_id,
                BoardroomCompanyShare.account_id == target_account_id,
            )
        )
    ).scalar_one_or_none()
    if not share:
        raise HTTPException(status_code=404, detail="El usuario no tiene un permiso directo en este equipo.")

    share.role = payload.role
    db.add(share)
    await db.commit()
    await db.refresh(share)

    email = name = username = None
    try:
        from core.database import Account
        acc = (await db.execute(select(Account).where(Account.id == target_account_id))).scalar_one_or_none()
        if acc:
            email = acc.email
            name = acc.name
            username = acc.username
    except Exception:
        pass

    return CompanyShareItemOut(
        account_id=share.account_id,
        email=email,
        name=name,
        username=username,
        role=share.role,
        created_at=share.created_at,
    )


@router.delete("/companies/{company_id}/shares/{target_account_id}")
async def revoke_company_share(
    company_id: uuid.UUID,
    target_account_id: uuid.UUID,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    await ensure_company_shares_table(db)
    current_uuid = uuid.UUID(account_id)
    if target_account_id != current_uuid:
        await get_company_access(db, company_id, account_id, required_roles=("owner", "editor"))
    else:
        await get_company_access(db, company_id, account_id)

    share = (
        await db.execute(
            select(BoardroomCompanyShare).where(
                BoardroomCompanyShare.company_id == company_id,
                BoardroomCompanyShare.account_id == target_account_id,
            )
        )
    ).scalar_one_or_none()
    if not share:
        raise HTTPException(status_code=404, detail="El usuario no tiene un permiso directo en este equipo.")

    await db.delete(share)
    await db.commit()
    return {"status": "revoked", "company_id": str(company_id), "account_id": str(target_account_id)}


@router.get("/companies/{company_id}/cloud-docs")
async def get_company_cloud_docs(
    company_id: uuid.UUID,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    company = await _get_owned_company(db, company_id, account_id)
    return await list_company_cloud_docs(db=db, account_id=str(company.account_id), company=company)


@router.post("/companies/{company_id}/cloud-docs", response_model=SaveCloudDocResponse)
async def save_company_cloud_doc(
    company_id: uuid.UUID,
    payload: SaveCloudDocRequest,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    company = await _get_owned_company(db, company_id, account_id)
    result = await save_markdown_as_onlyoffice_doc(
        db=db,
        account_id=str(company.account_id),
        company=company,
        title=payload.title,
        markdown_content=payload.content_markdown,
        subfolder=payload.subfolder,
        author_name=payload.author_name,
        author_role=payload.author_role,
    )
    return SaveCloudDocResponse(**result)


# =====================================================================
# Heartbeat Autónomo de Empresa
# =====================================================================

@router.get("/companies/{company_id}/heartbeat")
async def get_company_heartbeat_state(
    company_id: uuid.UUID,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    await ensure_all_heartbeats_scheduled()
    company = await _get_owned_company(db, company_id, account_id)
    owner_account_id = str(company.account_id)
    config = await get_or_create_heartbeat_config(db, company, owner_account_id)
    pending_tasks = await list_company_pending_tasks(db, owner_account_id, company)

    runs_stmt = (
        select(BoardroomHeartbeatRun)
        .where(BoardroomHeartbeatRun.company_id == company.id)
        .order_by(BoardroomHeartbeatRun.started_at.desc())
        .limit(10)
    )
    runs_res = await db.execute(runs_stmt)
    runs = [HeartbeatRunOut.model_validate(r).model_dump(mode="json") for r in runs_res.scalars().all()]

    return {
        "config": HeartbeatConfigOut.model_validate(config).model_dump(mode="json"),
        "is_running": str(company.id) in _running_companies,
        "pending_tasks": pending_tasks,
        "runs": runs,
    }


@router.put("/companies/{company_id}/heartbeat", response_model=HeartbeatConfigOut)
async def update_company_heartbeat_config(
    company_id: uuid.UUID,
    payload: HeartbeatConfigUpdate,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    company = await _get_owned_company(db, company_id, account_id, required_roles=("owner", "editor"))
    config = await get_or_create_heartbeat_config(db, company, str(company.account_id))
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(config, field, value)
    db.add(config)
    await db.commit()
    await db.refresh(config)

    sync_company_heartbeat_schedule(
        company_id=company.id,
        enabled=config.enabled,
        interval_hours=config.interval_hours,
    )
    return config


@router.post("/companies/{company_id}/heartbeat/run")
async def trigger_company_heartbeat_now(
    company_id: uuid.UUID,
    payload: Optional[HeartbeatRunTriggerRequest] = None,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    company = await _get_owned_company(db, company_id, account_id, required_roles=("owner", "editor"))
    if str(company.id) in _running_companies:
        return {"status": "already_running", "company_id": str(company.id)}

    engine = payload.engine if payload else None
    engine_model = payload.engine_model if payload else None
    asyncio.create_task(
        run_company_heartbeat(
            company_id=company.id,
            trigger="manual",
            engine=engine,
            engine_model=engine_model,
        )
    )
    return {"status": "started", "company_id": str(company.id)}


@router.post("/companies/{company_id}/agents", response_model=AgentOut)
async def add_agent(
    company_id: uuid.UUID,
    payload: AgentCreate,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    company = await _get_owned_company(db, company_id, account_id, required_roles=("owner", "editor"))
    agent = BoardroomAgent(company_id=company.id, **payload.model_dump())
    db.add(agent)
    await db.commit()
    await db.refresh(agent)
    return agent


@router.patch("/agents/{agent_id}", response_model=AgentOut)
async def update_agent(
    agent_id: uuid.UUID,
    payload: AgentUpdate,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    agent = await db.get(BoardroomAgent, agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agente no encontrado")
    await _get_owned_company(db, agent.company_id, account_id, required_roles=("owner", "editor"))

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(agent, field, value)
    db.add(agent)
    await db.commit()
    await db.refresh(agent)
    return agent


@router.delete("/agents/{agent_id}")
async def delete_agent(
    agent_id: uuid.UUID,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    agent = await db.get(BoardroomAgent, agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agente no encontrado")
    await _get_owned_company(db, agent.company_id, account_id, required_roles=("owner", "editor"))
    await db.delete(agent)
    await db.commit()
    return {"status": "deleted", "agent_id": str(agent_id)}


# =====================================================================
# Chat 1 a 1 con Agentes de la Empresa
# =====================================================================

async def _get_owned_agent_and_company(
    db: AsyncSession, agent_id: uuid.UUID, account_id: str
):
    agent = await db.get(BoardroomAgent, agent_id)
    if not agent:
        raise HTTPException(status_code=404, detail="Agente no encontrado")
    company = await _get_owned_company(db, agent.company_id, account_id)
    return agent, company


async def _ensure_agent_threads(
    db: AsyncSession,
    agent: BoardroomAgent,
    company: BoardroomCompany,
    account_uuid: uuid.UUID,
) -> List[BoardroomChatThread]:
    """Devuelve los hilos propios e invitados (incluyendo chats 1 a 1 entre agentes); crea hilo principal si no tiene propios."""
    stmt = (
        select(BoardroomChatThread)
        .where(
            BoardroomChatThread.company_id == company.id,
            BoardroomChatThread.account_id == account_uuid,
        )
        .order_by(BoardroomChatThread.updated_at.desc())
    )
    res = await db.execute(stmt)
    all_company_threads = list(res.scalars().all())
    agent_id_str = str(agent.id)
    threads = [
        t
        for t in all_company_threads
        if t.agent_id == agent.id or agent_id_str in [str(x) for x in (t.invited_agent_ids or [])]
    ]
    has_owned = any(t.agent_id == agent.id for t in threads)
    if not has_owned:
        default_thread = BoardroomChatThread(
            company_id=company.id,
            agent_id=agent.id,
            account_id=account_uuid,
            title="Conversación principal",
            invited_agent_ids=[],
        )
        db.add(default_thread)
        await db.flush()
        # Migrar mensajes previos sin thread_id al hilo principal
        await db.execute(
            update(BoardroomDirectMessage)
            .where(
                BoardroomDirectMessage.agent_id == agent.id,
                BoardroomDirectMessage.account_id == account_uuid,
                BoardroomDirectMessage.thread_id.is_(None),
            )
            .values(thread_id=default_thread.id)
        )
        await db.commit()
        await db.refresh(default_thread)
        threads = [default_thread] + threads
    return threads


@router.get("/companies/{company_id}/agent-threads", response_model=List[ChatThreadOut])
async def list_company_inter_agent_threads(
    company_id: uuid.UUID,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """Lista los hilos de coordinación entre agentes (Chat 1 a 1 interno y Heartbeats) de la empresa."""
    company = await _get_owned_company(db, company_id, account_id)
    stmt = (
        select(BoardroomChatThread)
        .where(
            BoardroomChatThread.company_id == company.id,
            BoardroomChatThread.account_id == uuid.UUID(account_id),
        )
        .order_by(BoardroomChatThread.updated_at.desc())
        .limit(40)
    )
    all_threads = list((await db.execute(stmt)).scalars().all())
    return [
        t
        for t in all_threads
        if (t.title or "").startswith("🤝") or len(t.invited_agent_ids or []) > 0
    ]


@router.post("/companies/{company_id}/agent-message")
async def trigger_agent_to_agent_message(
    company_id: uuid.UUID,
    payload: AgentToAgentMessageRequest,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """Permite disparar una coordinación 1 a 1 directa entre dos agentes de la empresa.

    La conversación continúa mientras los agentes pidan seguir con
    ``[[CONTINUAR_CHAT: Colega | mensaje]]`` y se detiene cuando alguno emite
    ``[[CERRAR_CHAT]]``, cuando no pide continuación o al llegar a ``rounds``.
    """
    company = await _get_owned_company(db, company_id, account_id)
    agents_map = {a.id: a for a in (company.agents or [])}
    from_agent = agents_map.get(payload.from_agent_id)
    to_agent = agents_map.get(payload.to_agent_id)
    if not from_agent or not to_agent:
        raise HTTPException(status_code=404, detail="Agente origen o destino no encontrado en este equipo")
    if from_agent.id == to_agent.id:
        raise HTTPException(status_code=400, detail="El agente origen y destino deben ser distintos")

    existing_thread: Optional[BoardroomChatThread] = None
    if payload.thread_id:
        t_res = await db.execute(
            select(BoardroomChatThread).where(
                BoardroomChatThread.id == payload.thread_id,
                BoardroomChatThread.company_id == company.id,
                BoardroomChatThread.account_id == uuid.UUID(account_id),
            )
        )
        existing_thread = t_res.scalar_one_or_none()

    return await run_agent_conversation(
        db=db,
        account_id=account_id,
        company=company,
        from_agent=from_agent,
        to_agent=to_agent,
        initial_message=payload.message,
        rounds=payload.rounds,
        thread=existing_thread,
        thread_title=payload.thread_title,
        context_label="manual",
        engine=payload.engine,
        engine_model=payload.engine_model,
    )


@router.get("/agents/{agent_id}/threads", response_model=List[ChatThreadOut])
async def list_agent_chat_threads(
    agent_id: uuid.UUID,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    agent, company = await _get_owned_agent_and_company(db, agent_id, account_id)
    account_uuid = uuid.UUID(account_id)
    threads = await _ensure_agent_threads(db, agent, company, account_uuid)
    active_map = await map_active_meetings_by_thread(
        db, [t.id for t in threads], account_uuid
    )
    return [
        ChatThreadOut(
            id=t.id,
            company_id=t.company_id,
            agent_id=t.agent_id,
            title=t.title,
            invited_agent_ids=list(t.invited_agent_ids or []),
            active_meeting_id=active_map.get(str(t.id)),
            created_at=t.created_at,
            updated_at=t.updated_at,
        )
        for t in threads
    ]


@router.post("/agents/{agent_id}/threads", response_model=ChatThreadOut)
async def create_agent_chat_thread(
    agent_id: uuid.UUID,
    payload: ChatThreadCreateRequest,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    agent, company = await _get_owned_agent_and_company(db, agent_id, account_id)
    valid_ids = {a.id for a in (company.agents or []) if a.id != agent.id}
    clean_invited = [str(i) for i in (payload.invited_agent_ids or []) if i in valid_ids]
    thread = BoardroomChatThread(
        company_id=company.id,
        agent_id=agent.id,
        account_id=uuid.UUID(account_id),
        title=(payload.title or "Nueva conversación").strip()[:200] or "Nueva conversación",
        invited_agent_ids=clean_invited,
    )
    db.add(thread)
    await db.commit()
    await db.refresh(thread)
    return thread


@router.patch("/threads/{thread_id}", response_model=ChatThreadOut)
async def update_chat_thread(
    thread_id: uuid.UUID,
    payload: ChatThreadUpdateRequest,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    stmt = select(BoardroomChatThread).where(
        BoardroomChatThread.id == thread_id,
        BoardroomChatThread.account_id == uuid.UUID(account_id),
    )
    thread = (await db.execute(stmt)).scalar_one_or_none()
    if not thread:
        raise HTTPException(status_code=404, detail="Hilo de conversación no encontrado")

    if payload.title is not None:
        clean_title = payload.title.strip()[:200]
        if clean_title:
            thread.title = clean_title
    if payload.invited_agent_ids is not None:
        _, company = await _get_owned_agent_and_company(db, thread.agent_id, account_id)
        valid_ids = {a.id for a in (company.agents or []) if a.id != thread.agent_id}
        thread.invited_agent_ids = [str(i) for i in payload.invited_agent_ids if i in valid_ids]

    db.add(thread)
    await db.commit()
    await db.refresh(thread)
    return thread


@router.post("/threads/{thread_id}/to-meeting", response_model=MeetingDetailOut)
async def convert_thread_to_meeting(
    thread_id: uuid.UUID,
    payload: ThreadToMeetingRequest,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """Transforma un hilo de chat 1 a 1 (o grupal) en una videollamada de equipo importando su contexto."""
    account_uuid = uuid.UUID(account_id)
    t_res = await db.execute(
        select(BoardroomChatThread).where(
            BoardroomChatThread.id == thread_id,
            BoardroomChatThread.account_id == account_uuid,
        )
    )
    thread = t_res.scalar_one_or_none()
    if not thread:
        raise HTTPException(status_code=404, detail="Hilo de conversación no encontrado")

    company = await _get_owned_company(db, thread.company_id, account_id)
    agents_by_id = {a.id: a for a in (company.agents or [])}
    host_agent = agents_by_id.get(thread.agent_id)

    valid_agent_ids = {a.id for a in (company.agents or []) if a.is_active}
    selected_ids = [
        str(aid)
        for aid in dict.fromkeys(payload.participant_agent_ids or [])
        if aid in valid_agent_ids
    ]
    if selected_ids and len(selected_ids) >= len(valid_agent_ids):
        selected_ids = []

    custom_title = (payload.title or "").strip()
    thread_title = (thread.title or "").strip()
    if custom_title:
        meeting_title = custom_title[:255]
    elif thread_title and thread_title.lower() != "nueva conversación":
        meeting_title = thread_title[:255]
    elif host_agent:
        meeting_title = f"Videollamada de equipo · {host_agent.name}"[:255]
    else:
        meeting_title = "Videollamada de equipo"

    custom_agenda = (payload.agenda or "").strip()
    origin_desc = (
        f"Continuación del chat '{thread_title or '1 a 1'}' con {host_agent.name} ({host_agent.role_title}) escalado a videollamada de equipo."
        if host_agent
        else f"Continuación del chat '{thread_title or '1 a 1'}' escalado a videollamada de equipo."
    )
    meeting_agenda = f"{custom_agenda}\n\n{origin_desc}".strip() if custom_agenda else origin_desc

    # Hilo común: la videollamada se vincula al hilo de chat; el historial NO se duplica
    # como turnos, se lee fusionado vía unified_thread (chat + llamada).
    meeting = BoardroomMeeting(
        company_id=company.id,
        account_id=account_uuid,
        title=meeting_title,
        agenda=meeting_agenda,
        mode=payload.mode or "webrtc",
        participant_agent_ids=selected_ids,
        thread_id=thread.id,
    )
    db.add(meeting)
    await db.flush()

    now_utc = datetime.now(timezone.utc)
    db.add(
        BoardroomTurn(
            meeting_id=meeting.id,
            speaker_type="system",
            agent_id=None,
            speaker_name="Sistema",
            speaker_role="Transferencia desde Chat",
            content=(
                f"Chat «{thread_title or '1 a 1'}» continúa en videollamada de equipo; "
                "el historial del hilo es común en ambos modos."
            ),
            created_at=now_utc,
        )
    )

    await db.commit()
    meeting = await _get_owned_meeting(db, meeting.id, account_id)
    return await _meeting_detail_unified(db, meeting, account_id)


@router.post("/threads/{thread_id}/call", response_model=MeetingDetailOut)
async def start_or_resume_thread_call(
    thread_id: uuid.UUID,
    payload: Optional[ThreadCallRequest] = None,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """Intercalar a videollamada desde el hilo común: crea la llamada o retoma la activa.

    El dueño del hilo y los invitados quedan como participantes; el historial
    se comparte (no se duplica) entre chat y llamada.
    """
    account_uuid = uuid.UUID(account_id)
    t_res = await db.execute(
        select(BoardroomChatThread).where(
            BoardroomChatThread.id == thread_id,
            BoardroomChatThread.account_id == account_uuid,
        )
    )
    thread = t_res.scalar_one_or_none()
    if not thread:
        raise HTTPException(status_code=404, detail="Hilo de conversación no encontrado")

    # Reanudar llamada activa si existe
    existing = await find_active_thread_meeting(db, thread.id, account_uuid)
    if existing is not None:
        return await _meeting_detail_unified(db, existing, account_id)

    company = await _get_owned_company(db, thread.company_id, account_id)
    agents_by_id = {a.id: a for a in (company.agents or [])}
    valid_agent_ids = {a.id for a in (company.agents or []) if a.is_active}

    participant_ids: List[uuid.UUID] = [thread.agent_id]
    invited = [str(x) for x in (thread.invited_agent_ids or [])]
    extra = [str(x) for x in ((payload.participant_agent_ids if payload else None) or [])]
    for raw in invited + extra:
        try:
            aid = uuid.UUID(raw)
        except (ValueError, AttributeError, TypeError):
            continue
        if aid in valid_agent_ids and aid not in participant_ids:
            participant_ids.append(aid)

    selected_ids = [str(aid) for aid in participant_ids]
    if len(selected_ids) >= len(valid_agent_ids) and len(valid_agent_ids) > 1:
        selected_ids = []  # vacío = todo el equipo activo

    thread_title = (thread.title or "").strip()
    meeting_title = ((payload.title if payload else None) or "").strip() or (
        thread_title if thread_title and thread_title.lower() != "nueva conversación" else "Videollamada de equipo"
    )

    meeting = BoardroomMeeting(
        company_id=company.id,
        account_id=account_uuid,
        title=meeting_title[:255],
        agenda=((payload.agenda if payload else None) or "").strip(),
        mode=((payload.mode if payload else None) or "webrtc"),
        participant_agent_ids=selected_ids,
        thread_id=thread.id,
    )
    db.add(meeting)
    await db.flush()
    db.add(
        BoardroomTurn(
            meeting_id=meeting.id,
            speaker_type="system",
            agent_id=None,
            speaker_name="Sistema",
            speaker_role="Videollamada",
            content=f"Videollamada iniciada desde el hilo «{thread_title or '1 a 1'}»; historial común con el chat.",
        )
    )
    await db.commit()
    meeting = await _get_owned_meeting(db, meeting.id, account_id)
    return await _meeting_detail_unified(db, meeting, account_id)


@router.post("/meetings/{meeting_id}/thread", response_model=ChatThreadOut)
async def get_or_create_meeting_thread(
    meeting_id: uuid.UUID,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """Devuelve el hilo común de la reunión; lo crea (y lo vincula) si aún no existe."""
    account_uuid = uuid.UUID(account_id)
    meeting = await _get_owned_meeting(db, meeting_id, account_id)

    if meeting.thread_id:
        t_res = await db.execute(
            select(BoardroomChatThread).where(
                BoardroomChatThread.id == meeting.thread_id,
                BoardroomChatThread.account_id == account_uuid,
            )
        )
        thread = t_res.scalar_one_or_none()
        if thread is not None:
            return thread

    company = await _get_owned_company(db, meeting.company_id, account_id)
    participant_ids = [str(x) for x in (meeting.participant_agent_ids or [])]
    owner_agent_id = (
        uuid.UUID(participant_ids[0])
        if participant_ids
        else next((a.id for a in (company.agents or []) if a.is_active), None)
    )
    if owner_agent_id is None:
        raise HTTPException(status_code=400, detail="El equipo no tiene agentes para crear el hilo")

    thread = BoardroomChatThread(
        company_id=company.id,
        account_id=account_uuid,
        agent_id=owner_agent_id,
        title=(meeting.title or "Videollamada").strip()[:200] or "Videollamada",
        invited_agent_ids=[pid for pid in participant_ids if pid != str(owner_agent_id)],
    )
    db.add(thread)
    await db.flush()
    meeting.thread_id = thread.id
    db.add(meeting)
    await db.commit()
    await db.refresh(thread)
    return thread


@router.post("/threads/{thread_id}/acta")
async def generate_chat_thread_acta(
    thread_id: uuid.UUID,
    payload: Optional[ChatThreadActaRequest] = None,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """Genera un acta ejecutiva completa y vectorizada a partir de un hilo de Chat 1 a 1 / grupal / entre agentes."""
    account_uuid = uuid.UUID(account_id)
    stmt = select(BoardroomChatThread).where(
        BoardroomChatThread.id == thread_id,
        BoardroomChatThread.account_id == account_uuid,
    )
    thread = (await db.execute(stmt)).scalar_one_or_none()
    if not thread:
        raise HTTPException(status_code=404, detail="Hilo de conversación no encontrado")

    company = await _get_owned_company(db, thread.company_id, account_id)
    msg_stmt = (
        select(BoardroomDirectMessage)
        .where(
            BoardroomDirectMessage.thread_id == thread.id,
            BoardroomDirectMessage.account_id == account_uuid,
        )
        .order_by(BoardroomDirectMessage.created_at.asc())
        .limit(200)
    )
    messages = list((await db.execute(msg_stmt)).scalars().all())
    if not messages:
        raise HTTPException(status_code=400, detail="El hilo no tiene mensajes para generar un acta.")

    return await finalize_chat_thread_acta(
        db=db,
        account_id=account_id,
        company=company,
        thread=thread,
        messages=messages,
        engine=payload.engine if payload else None,
        engine_model=payload.engine_model if payload else None,
    )


@router.get("/companies/{company_id}/actas")
async def get_company_actas_list(
    company_id: uuid.UUID,
    include_full: bool = Query(default=True),
    limit: int = Query(default=50, ge=1, le=100),
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """Lista todas las actas unificadas de la empresa (videollamadas y chats 1 a 1)."""
    company = await _get_owned_company(db, company_id, account_id)
    return await list_company_actas(db, company.id, limit=limit, include_full=include_full)


@router.get("/companies/{company_id}/actas/search")
async def search_company_actas_endpoint(
    company_id: uuid.UUID,
    q: str = Query(..., min_length=1),
    limit: int = Query(default=5, ge=1, le=10),
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """Búsqueda semántica vectorial en las actas de la empresa."""
    company = await _get_owned_company(db, company_id, account_id)
    hits = await search_company_actas(
        db,
        company.id,
        uuid.UUID(account_id),
        query=q,
        limit=limit,
        workspace_id=company.workspace_id,
    )
    return {"query": q, "results": hits}


@router.get("/actas/{acta_id}")
async def get_single_acta_detail(
    acta_id: uuid.UUID,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """Devuelve el contenido completo (sin truncar) de un acta específica."""
    stmt = select(BoardroomActa).where(BoardroomActa.id == acta_id)
    acta = (await db.execute(stmt)).scalar_one_or_none()
    if not acta:
        raise HTTPException(status_code=404, detail="Acta no encontrada")
    if acta.account_id != uuid.UUID(account_id):
        try:
            await get_company_access(db, acta.company_id, account_id)
        except HTTPException:
            raise HTTPException(status_code=404, detail="Acta no encontrada")
    return serialize_acta(acta, include_full=True)


@router.delete("/threads/{thread_id}")
async def delete_chat_thread(
    thread_id: uuid.UUID,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    stmt = select(BoardroomChatThread).where(
        BoardroomChatThread.id == thread_id,
        BoardroomChatThread.account_id == uuid.UUID(account_id),
    )
    thread = (await db.execute(stmt)).scalar_one_or_none()
    if not thread:
        raise HTTPException(status_code=404, detail="Hilo de conversación no encontrado")

    _, company = await _get_owned_agent_and_company(db, thread.agent_id, account_id)
    await db.delete(thread)
    await db.commit()

    reset_acp_thread(f"kogniboard-thread-{thread_id}")
    for a in (company.agents or []):
        reset_acp_thread(f"kogniboard-thread-{thread_id}-{a.id}")
    return {"status": "deleted", "thread_id": str(thread_id)}


@router.get("/agents/{agent_id}/chat", response_model=List[DirectMessageOut])
async def get_direct_chat_history(
    agent_id: uuid.UUID,
    limit: int = 100,
    thread_id: Optional[uuid.UUID] = Query(default=None),
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    agent, company = await _get_owned_agent_and_company(db, agent_id, account_id)
    await ensure_attachments_columns(db)
    account_uuid = uuid.UUID(account_id)
    if thread_id is None:
        threads = await _ensure_agent_threads(db, agent, company, account_uuid)
        thread = threads[0]
        thread_id = thread.id
    else:
        t_res = await db.execute(
            select(BoardroomChatThread).where(
                BoardroomChatThread.id == thread_id,
                BoardroomChatThread.company_id == company.id,
                BoardroomChatThread.account_id == account_uuid,
            )
        )
        thread = t_res.scalar_one_or_none()
        if not thread:
            raise HTTPException(status_code=404, detail="Hilo de conversación no encontrado")

    limit_n = min(max(limit, 1), 200)
    # Hilo común: mensajes de chat + turnos de videollamada fusionados en orden cronológico
    messages = await load_thread_chat_messages(db, thread_id, account_uuid, limit=limit_n)
    call_turns = await load_thread_call_turns(db, thread_id, account_uuid, limit=limit_n)
    return merge_for_chat_view(thread, messages, call_turns, limit=limit_n)


@router.post("/agents/{agent_id}/chat", response_model=DirectChatSendResponse)
async def send_direct_chat_message(
    agent_id: uuid.UUID,
    payload: DirectChatSendRequest,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
    x_client_id: Optional[str] = Header(default=None, alias="X-KogniBoard-Client-Id"),
):
    agent, company = await _get_owned_agent_and_company(db, agent_id, account_id)
    await ensure_attachments_columns(db)
    account_uuid = uuid.UUID(account_id)

    # Resolver hilo (propio o compartido) para un historial unificado
    chat_thread: Optional[BoardroomChatThread] = None
    if payload.thread_id:
        t_res = await db.execute(
            select(BoardroomChatThread).where(
                BoardroomChatThread.id == payload.thread_id,
                BoardroomChatThread.company_id == company.id,
                BoardroomChatThread.account_id == account_uuid,
            )
        )
        chat_thread = t_res.scalar_one_or_none()
    if chat_thread is None:
        threads = await _ensure_agent_threads(db, agent, company, account_uuid)
        chat_thread = threads[0]

    stmt = (
        select(BoardroomDirectMessage)
        .where(
            BoardroomDirectMessage.account_id == account_uuid,
            BoardroomDirectMessage.thread_id == chat_thread.id,
        )
        .order_by(BoardroomDirectMessage.created_at.desc())
        .limit(24)
    )
    res = await db.execute(stmt)
    history = list(res.scalars().all())
    history.reverse()

    # Hilo común: incluir turnos de videollamada del hilo como memoria del agente
    call_turns = await load_thread_call_turns(db, chat_thread.id, account_uuid, limit=24)
    if call_turns:
        history = merge_chat_history(
            history,
            call_turns_as_transient_messages(call_turns, chat_thread),
            limit=24,
        )

    user_msg, agent_msg = await run_direct_chat_turn(
        db=db,
        account_id=account_id,
        company=company,
        agent=agent,
        user_text=payload.text,
        history_messages=history,
        engine=payload.engine,
        engine_model=payload.engine_model,
        chat_thread_id=chat_thread.id,
        image_base64=payload.image_base64,
        image_mime_type=payload.image_mime_type,
        attachments=payload.attachments,
        selected_context=payload.selected_context,
    )
    thread_id_str = str(chat_thread.id)
    user_out = DirectMessageOut.model_validate(user_msg).model_dump(mode="json")
    agent_out = DirectMessageOut.model_validate(agent_msg).model_dump(mode="json")
    await broadcast_thread_event(
        thread_id_str,
        {
            "type": "user_message",
            "message": user_out,
            "thread_id": thread_id_str,
            "origin_client_id": x_client_id,
        },
    )
    await broadcast_thread_event(
        thread_id_str,
        {
            "type": "done",
            "agent_message": agent_out,
            "thread_id": thread_id_str,
            "origin_client_id": x_client_id,
        },
    )
    return DirectChatSendResponse(
        user_message=user_msg,
        agent_message=agent_msg,
    )


@router.post("/agents/{agent_id}/chat/stream")
async def stream_direct_chat_message(
    agent_id: uuid.UUID,
    payload: DirectChatSendRequest,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
    x_client_id: Optional[str] = Header(default=None, alias="X-KogniBoard-Client-Id"),
):
    """Streaming SSE en tiempo real para el chat 1 a 1 o grupal con soporte multihilo."""
    from datetime import datetime, timezone

    agent, company = await _get_owned_agent_and_company(db, agent_id, account_id)
    await ensure_attachments_columns(db)
    account_uuid = uuid.UUID(account_id)

    # Resolver o asegurar el hilo de conversación (propio o compartido entre agentes)
    chat_thread: Optional[BoardroomChatThread] = None
    if payload.thread_id:
        t_res = await db.execute(
            select(BoardroomChatThread).where(
                BoardroomChatThread.id == payload.thread_id,
                BoardroomChatThread.company_id == company.id,
                BoardroomChatThread.account_id == account_uuid,
            )
        )
        candidate_thread = t_res.scalar_one_or_none()
        if candidate_thread is not None:
            inv_strs = [str(x) for x in (candidate_thread.invited_agent_ids or [])]
            if candidate_thread.agent_id == agent.id or str(agent.id) in inv_strs:
                chat_thread = candidate_thread
    if chat_thread is None:
        threads = await _ensure_agent_threads(db, agent, company, account_uuid)
        chat_thread = threads[0]

    # Resolver agentes invitados de la misma empresa (respetando el orden recibido)
    company_agents_map = {a.id: a for a in (company.agents or [])}
    invited_agents = [
        company_agents_map[inv_id]
        for inv_id in (payload.invited_agent_ids or [])
        if inv_id in company_agents_map and inv_id != agent.id
    ]
    # Si el usuario escribe en un hilo compartido propiedad de otro agente, incluir al anfitrión original
    if chat_thread.agent_id != agent.id and chat_thread.agent_id in company_agents_map:
        host_agent = company_agents_map[chat_thread.agent_id]
        if all(a.id != host_agent.id for a in invited_agents):
            invited_agents.insert(0, host_agent)

    # Auto-titular hilo nuevo en su primer mensaje y actualizar timestamp + invitados
    title_updated = False
    if chat_thread.title in ("Nueva conversación", "Conversación principal"):
        first_line = (payload.text or "").strip().splitlines()[0].strip() if payload.text else ""
        if first_line:
            chat_thread.title = (first_line[:52] + "…") if len(first_line) > 52 else first_line
            title_updated = True
    if chat_thread.agent_id == agent.id:
        chat_thread.invited_agent_ids = [str(a.id) for a in invited_agents]
    chat_thread.updated_at = datetime.now(timezone.utc)
    db.add(chat_thread)
    await db.commit()
    await db.refresh(chat_thread)

    stmt = (
        select(BoardroomDirectMessage)
        .where(
            BoardroomDirectMessage.account_id == account_uuid,
            BoardroomDirectMessage.thread_id == chat_thread.id,
        )
        .order_by(BoardroomDirectMessage.created_at.desc())
        .limit(32)
    )
    res = await db.execute(stmt)
    history = list(res.scalars().all())
    history.reverse()

    # Hilo común: incluir lo conversado en videollamadas del hilo como memoria del agente
    call_turns = await load_thread_call_turns(db, chat_thread.id, account_uuid, limit=32)
    if call_turns:
        history = merge_chat_history(
            history,
            call_turns_as_transient_messages(call_turns, chat_thread),
            limit=32,
        )

    thread_meta = {
        "id": str(chat_thread.id),
        "company_id": str(chat_thread.company_id),
        "agent_id": str(chat_thread.agent_id),
        "title": chat_thread.title,
        "invited_agent_ids": list(chat_thread.invited_agent_ids or []),
        "created_at": chat_thread.created_at.isoformat(),
        "updated_at": chat_thread.updated_at.isoformat(),
    }

    async def event_generator():
        # P0 keepalive: la colaboracion A2A (agent_consult) ejecuta turnos
        # LLM/ACP bloqueantes de minutos sin emitir eventos. Sin bytes en
        # el wire, Cloudflare (~100s idle) / nginx cortan el SSE y el
        # frontend cae en el catch generico. Un productor en background +
        # cola permite emitir comentarios SSE `: keepalive` cada 15s
        # mientras no haya eventos reales. El parser del frontend ignora
        # lineas sin `data: `, asi que es retrocompatible.
        queue: asyncio.Queue = asyncio.Queue()

        async def producer():
            thread_id_str = str(chat_thread.id)

            async def _emit(ev: Dict[str, Any]):
                await queue.put(ev)
                await broadcast_thread_event(
                    thread_id_str,
                    {
                        **ev,
                        "thread_id": thread_id_str,
                        "origin_client_id": x_client_id,
                    },
                )

            try:
                if title_updated:
                    await _emit(
                        {"type": "thread_updated", "thread": thread_meta}
                    )
                async for ev in stream_direct_chat_turn(
                    db=db,
                    account_id=account_id,
                    company=company,
                    agent=agent,
                    user_text=payload.text,
                    history_messages=history,
                    engine=payload.engine,
                    engine_model=payload.engine_model,
                    image_base64=payload.image_base64,
                    image_mime_type=payload.image_mime_type,
                    attachments=payload.attachments,
                    selected_context=payload.selected_context,
                    invited_agents=invited_agents,
                    chat_thread_id=chat_thread.id,
                    thread_owner_agent_id=chat_thread.agent_id,
                ):
                    await _emit(ev)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - se reporta por SSE
                logger.exception("Error en streaming de chat directo (kogniboard)")
                await _emit({"type": "error", "detail": str(exc)})
            finally:
                await queue.put(None)

        task = asyncio.create_task(producer())
        try:
            while True:
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                if ev is None:
                    break
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.delete("/agents/{agent_id}/chat")
async def clear_direct_chat_history(
    agent_id: uuid.UUID,
    thread_id: Optional[uuid.UUID] = Query(default=None),
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    _, company = await _get_owned_agent_and_company(db, agent_id, account_id)
    if thread_id is not None:
        stmt = delete(BoardroomDirectMessage).where(
            BoardroomDirectMessage.thread_id == thread_id,
            BoardroomDirectMessage.account_id == uuid.UUID(account_id),
        )
    else:
        stmt = delete(BoardroomDirectMessage).where(
            BoardroomDirectMessage.agent_id == agent_id,
            BoardroomDirectMessage.account_id == uuid.UUID(account_id),
        )
    await db.execute(stmt)
    await db.commit()
    if thread_id is not None:
        reset_acp_thread(f"kogniboard-thread-{thread_id}")
        for a in (company.agents or []):
            reset_acp_thread(f"kogniboard-thread-{thread_id}-{a.id}")
    else:
        reset_acp_thread(f"kogniboard-dm-{agent_id}")
        for a in (company.agents or []):
            reset_acp_thread(f"kogniboard-grp-{agent_id}-{a.id}")
    return {"status": "cleared", "agent_id": str(agent_id), "thread_id": str(thread_id) if thread_id else None}


# =====================================================================
# Reuniones, Turnos y Cierre con Acta + Tareas
# =====================================================================

@router.get("/companies/{company_id}/meetings", response_model=List[MeetingOut])
async def list_company_meetings(
    company_id: uuid.UUID,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    await _get_owned_company(db, company_id, account_id)
    stmt = (
        select(BoardroomMeeting)
        .where(BoardroomMeeting.company_id == company_id)
        .order_by(BoardroomMeeting.started_at.desc())
        .limit(30)
    )
    res = await db.execute(stmt)
    return res.scalars().all()


@router.post("/meetings", response_model=MeetingDetailOut)
async def create_meeting(
    payload: MeetingCreate,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    company = await _get_owned_company(db, payload.company_id, account_id)
    valid_agent_ids = {a.id for a in (company.agents or []) if a.is_active}
    selected_ids = [
        str(aid)
        for aid in dict.fromkeys(payload.participant_agent_ids or [])
        if aid in valid_agent_ids
    ]
    # Si se seleccionaron todos los activos, guardar [] (equivale a todo el equipo)
    if selected_ids and len(selected_ids) >= len(valid_agent_ids):
        selected_ids = []
    meeting = BoardroomMeeting(
        company_id=company.id,
        account_id=uuid.UUID(account_id),
        title=payload.title.strip(),
        agenda=payload.agenda or "",
        mode=payload.mode,
        participant_agent_ids=selected_ids,
        active_document_id=payload.active_document_id,
    )
    db.add(meeting)
    await db.commit()
    return await _get_owned_meeting(db, meeting.id, account_id)


@router.get("/meetings/{meeting_id}", response_model=MeetingDetailOut)
async def get_meeting_detail(
    meeting_id: uuid.UUID,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    meeting = await _get_owned_meeting(db, meeting_id, account_id)
    return await _meeting_detail_unified(db, meeting, account_id)


class DocumentProjectRequest(BaseModel):
    document_id: Optional[str] = None


@router.patch("/meetings/{meeting_id}/document")
async def update_projected_document(
    meeting_id: uuid.UUID,
    payload: DocumentProjectRequest,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    meeting = await _get_owned_meeting(db, meeting_id, account_id)
    meeting.active_document_id = payload.document_id
    db.add(meeting)
    await db.commit()
    await broadcast_meeting_event(
        str(meeting_id),
        {"type": "document_updated", "document_id": payload.document_id},
    )
    return {"status": "ok", "active_document_id": payload.document_id}


@router.patch("/meetings/{meeting_id}/participants")
async def update_meeting_participants(
    meeting_id: uuid.UUID,
    payload: MeetingParticipantsUpdate,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    meeting = await _get_owned_meeting(db, meeting_id, account_id)
    if meeting.status != "active":
        raise HTTPException(status_code=400, detail="La reunión ya finalizó.")

    all_active_agents = [a for a in (meeting.company.agents or []) if a.is_active]
    valid_agent_ids = {a.id for a in all_active_agents}
    all_active_id_strs = {str(a.id) for a in all_active_agents}

    prev_raw = [str(x) for x in (meeting.participant_agent_ids or []) if str(x) in all_active_id_strs]
    prev_effective = set(prev_raw) if prev_raw else set(all_active_id_strs)

    selected_ids = [
        str(aid)
        for aid in dict.fromkeys(payload.participant_agent_ids or [])
        if aid in valid_agent_ids
    ]
    # Si la lista está vacía o incluye a todos los activos, guardar [] (equipo completo)
    if not selected_ids or len(selected_ids) >= len(valid_agent_ids):
        selected_ids = []
        next_effective = set(all_active_id_strs)
    else:
        next_effective = set(selected_ids)

    added_ids = next_effective - prev_effective
    added_agents = [a for a in all_active_agents if str(a.id) in added_ids]

    meeting.participant_agent_ids = list(selected_ids)
    db.add(meeting)

    system_turn_payload: Optional[Dict[str, Any]] = None
    if added_agents:
        if len(added_agents) == 1:
            ag = added_agents[0]
            sys_role = "Participante invitado"
            sys_content = f"{ag.name} ({ag.role_title}) se unió a la reunión."
        else:
            joined_names = ", ".join(f"{ag.name} ({ag.role_title})" for ag in added_agents)
            sys_role = "Participantes invitados"
            sys_content = f"Se unieron a la reunión: {joined_names}."

        sys_turn = BoardroomTurn(
            meeting_id=meeting.id,
            speaker_type="system",
            agent_id=None,
            speaker_name="Sistema",
            speaker_role=sys_role,
            content=sys_content,
            created_at=datetime.now(timezone.utc),
        )
        db.add(sys_turn)
        await db.flush()
        system_turn_payload = {
            "id": str(sys_turn.id),
            "meeting_id": str(meeting.id),
            "speaker_type": "system",
            "agent_id": None,
            "speaker_name": sys_turn.speaker_name,
            "speaker_role": sys_turn.speaker_role,
            "content": sys_turn.content,
            "created_at": sys_turn.created_at.isoformat(),
        }

    await db.commit()

    await broadcast_meeting_event(
        str(meeting_id),
        {
            "type": "participants_updated",
            "participant_agent_ids": selected_ids,
            "system_turn": system_turn_payload,
        },
    )

    return {
        "status": "ok",
        "participant_agent_ids": selected_ids,
        "system_turn": system_turn_payload,
    }


async def _execute_turn_and_format(
    db: AsyncSession,
    account_id: str,
    meeting: BoardroomMeeting,
    payload: UserTurnRequest,
) -> UserTurnResponse:
    assigned_tasks_collected: List[Dict[str, Any]] = []

    async def on_event(ev: Dict[str, Any]):
        if ev.get("type") == "task_assigned" and isinstance(ev.get("task"), dict):
            assigned_tasks_collected.append(ev["task"])
        await broadcast_meeting_event(str(meeting.id), ev)

    # Hilo común: inyectar lo conversado por chat (y llamadas previas del hilo) como contexto previo
    prior_history_turns = await build_meeting_prior_history(
        db,
        meeting,
        {a.id: a for a in (meeting.company.agents or [])} if meeting.company else {},
    )

    meeting_key = str(meeting.id)
    if payload.selected_context:
        effective_selected_context = list(payload.selected_context)
        if not payload.is_continuation:
            _meeting_selected_context[meeting_key] = effective_selected_context
    else:
        effective_selected_context = list(_meeting_selected_context.get(meeting_key) or [])

    user_turn, reason, replies, next_agent, remaining_queue, vision_warning = await run_meeting_turn(
        db=db,
        account_id=account_id,
        company=meeting.company,
        meeting=meeting,
        prior_history_turns=prior_history_turns,
        user_text=payload.text,
        target_agent_id=payload.target_agent_id,
        voice_mode=payload.voice_mode,
        image_base64=payload.image_base64,
        image_mime_type=payload.image_mime_type,
        attachments=payload.attachments,
        selected_context=effective_selected_context,
        on_event=on_event,
        engine=payload.engine,
        engine_model=payload.engine_model,
        single_step=payload.single_step,
        is_continuation=payload.is_continuation,
        chain_step=payload.chain_step,
        spoken_agent_ids=payload.spoken_agent_ids,
        pending_agent_ids=payload.pending_agent_ids,
    )

    reply_items = [
        AgentReplyItem(
            turn_id=turn.id,
            agent_id=agent.id,
            speaker_name=agent.name,
            speaker_role=agent.role_title,
            voice_id=agent.voice_id,
            voice_speed=float(agent.voice_speed or 1.0),
            tts_engine=getattr(agent, "tts_engine", None) or "auto",
            elevenlabs_voice_id=getattr(agent, "elevenlabs_voice_id", None),
            spoken_text=turn.content,
            artifact_markdown=turn.artifact_markdown,
            sources=list(getattr(turn, "sources", None) or []),
            avatar_color=agent.avatar_color,
            avatar_emoji=agent.avatar_emoji,
        )
        for turn, agent in replies
    ]
    queue_items = [
        TurnQueueItem(
            agent_id=a.id,
            agent_name=a.name,
            agent_role=a.role_title or "",
            avatar_emoji=a.avatar_emoji or "🤖",
            avatar_color=a.avatar_color or "#6366f1",
        )
        for a in (remaining_queue or [])
    ]
    return UserTurnResponse(
        user_turn_id=user_turn.id if user_turn else None,
        user_attachments=list(getattr(user_turn, "attachments", None) or []) if user_turn else [],
        routing_reason=reason,
        replies=reply_items,
        next_agent_id=next_agent.id if next_agent else None,
        next_agent_name=next_agent.name if next_agent else None,
        pending_queue=queue_items,
        assigned_tasks=assigned_tasks_collected,
        warning=vision_warning,
    )


@router.post("/meetings/{meeting_id}/turn", response_model=UserTurnResponse)
async def submit_meeting_turn(
    meeting_id: uuid.UUID,
    payload: UserTurnRequest,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    meeting = await _get_owned_meeting(db, meeting_id, account_id)
    if meeting.status != "active":
        raise HTTPException(status_code=400, detail="La reunión ya finalizó.")
    return await _execute_turn_and_format(db, account_id, meeting, payload)


@router.put("/meetings/{meeting_id}/context")
async def update_meeting_context(
    meeting_id: uuid.UUID,
    payload: MeetingContextUpdateRequest,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """Sincroniza el contexto seleccionado (OnlyOffice / RAG) de la videollamada para turnos de voz WebRTC y continuaciones."""
    meeting = await _get_owned_meeting(db, meeting_id, account_id)
    if meeting.status != "active":
        raise HTTPException(status_code=400, detail="La reunión ya finalizó.")
    items = [item for item in (payload.selected_context or []) if isinstance(item, dict)][:10]
    _meeting_selected_context[str(meeting.id)] = items
    return {"ok": True, "count": len(items)}


@router.post("/meetings/{meeting_id}/tasks", response_model=MeetingTaskAssignResponse)
async def assign_task_during_meeting(
    meeting_id: uuid.UUID,
    payload: MeetingTaskAssignRequest,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """Permite asignar una tarea a un agente durante la videollamada (acuerdo en vivo para Heartbeat Autónomo)."""
    meeting = await _get_owned_meeting(db, meeting_id, account_id)
    if meeting.status != "active":
        raise HTTPException(status_code=400, detail="La reunión ya finalizó.")

    agents = list(meeting.company.agents or [])
    target_agent: Optional[BoardroomAgent] = None
    if payload.agent_id:
        target_agent = next((a for a in agents if a.id == payload.agent_id), None)
        if not target_agent:
            raise HTTPException(status_code=404, detail="Agente destino no encontrado en este equipo.")
    else:
        target_agent = next((a for a in agents if a.is_active and a.is_moderator), None) or next(
            (a for a in agents if a.is_active), None
        )

    moderator = next((a for a in agents if a.is_active and a.is_moderator), None)
    assigned_by = (payload.assigned_by or "").strip() or (
        f"{moderator.name} (Moderador)" if moderator else "Moderador / Director"
    )

    from core.schedule_guard import ScheduleConflictError

    try:
        task_item = await assign_boardroom_task(
            db=db,
            account_id=account_id,
            company=meeting.company,
            target_agent=target_agent,
            description=payload.description,
            due_date_str=payload.due_date,
            assigned_by=assigned_by,
            meeting_id=meeting.id,
        )
    except ScheduleConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    await broadcast_meeting_event(
        str(meeting.id),
        {"type": "task_assigned", "task": task_item},
    )
    return MeetingTaskAssignResponse(task=task_item)


@router.post("/meetings/{meeting_id}/end", response_model=MeetingEndResponse)
async def end_meeting(
    meeting_id: uuid.UUID,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    meeting = await _get_owned_meeting(db, meeting_id, account_id)
    summary_md, note_id, created_tasks = await finalize_meeting(
        db=db,
        account_id=account_id,
        company=meeting.company,
        meeting=meeting,
    )
    _meeting_selected_context.pop(str(meeting_id), None)
    await broadcast_meeting_event(
        str(meeting_id),
        {"type": "meeting_ended", "summary_note_id": note_id, "tasks_count": len(created_tasks)},
    )
    return MeetingEndResponse(
        meeting_id=meeting.id,
        summary_markdown=summary_md,
        summary_note_id=note_id,
        created_tasks=created_tasks,
    )


# =====================================================================
# Señalización WebRTC + Puente Interno para Pipecat Media Worker
# =====================================================================

@router.post("/webrtc/offer")
async def proxy_webrtc_offer(
    payload: WebRTCOfferRequest,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """Autentica al usuario y reenvía el SDP offer al worker Pipecat WebRTC."""
    meeting = await _get_owned_meeting(db, payload.meeting_id, account_id)
    if meeting.status != "active":
        raise HTTPException(status_code=400, detail="La reunión no está activa.")

    try:
        selected_ids = {str(x) for x in (meeting.participant_agent_ids or [])}
        active_agents = [
            a
            for a in meeting.company.agents
            if a.is_active and (not selected_ids or str(a.id) in selected_ids)
        ]
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(
                f"{MEDIA_WORKER_URL}/offer",
                json={
                    "sdp": payload.sdp,
                    "type": payload.type,
                    "meeting_id": str(meeting.id),
                    "company_name": meeting.company.name,
                    "callback_api_url": CALLBACK_API_URL or None,
                    "agents": [
                        {
                            "id": str(a.id),
                            "name": a.name,
                            "role_title": a.role_title,
                            "voice_id": a.voice_id,
                            "voice_speed": float(a.voice_speed or 1.0),
                            "tts_engine": getattr(a, "tts_engine", None) or "auto",
                            "elevenlabs_voice_id": getattr(a, "elevenlabs_voice_id", None),
                        }
                        for a in active_agents
                    ],
                },
                headers={"X-Boardroom-Worker-Secret": WORKER_SECRET},
            )
            if resp.status_code != 200:
                raise HTTPException(status_code=502, detail=f"Media worker error: {resp.text}")
            return resp.json()
    except httpx.ConnectError:
        raise HTTPException(
            status_code=503,
            detail="El worker WebRTC (kogniboard-media) no está activo en :8017. Levántalo con docker compose -f docker-compose.media.yml up -d.",
        )


@router.post("/internal/meetings/{meeting_id}/turn", response_model=UserTurnResponse)
async def internal_worker_turn(
    meeting_id: uuid.UUID,
    payload: UserTurnRequest,
    x_boardroom_worker_secret: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db_session),
):
    """Endpoint usado exclusivamente por kogniboard-media (Pipecat) tras transcribir voz del usuario."""
    if x_boardroom_worker_secret != WORKER_SECRET:
        raise HTTPException(status_code=403, detail="Unauthorized worker secret")
    meeting = await _get_owned_meeting(db, meeting_id, account_id=None)
    return await _execute_turn_and_format(db, str(meeting.account_id), meeting, payload)


@router.post("/internal/meetings/{meeting_id}/event")
async def internal_worker_event(
    meeting_id: uuid.UUID,
    request: Request,
    x_boardroom_worker_secret: Optional[str] = Header(default=None),
):
    """Permite al worker Pipecat emitir eventos en vivo (ej. agent_speaking_start/end) al frontend."""
    if x_boardroom_worker_secret != WORKER_SECRET:
        raise HTTPException(status_code=403, detail="Unauthorized worker secret")
    data = await request.json()
    await broadcast_meeting_event(str(meeting_id), data)
    return {"ok": True}


@router.get("/internal/meetings/{meeting_id}/interim")
async def internal_worker_interim(
    meeting_id: uuid.UUID,
    after_seq: int = Query(0),
    x_boardroom_worker_secret: Optional[str] = Header(default=None),
):
    """Polling del worker WebRTC: anuncios en vivo del agente (`agent_interim`)
    emitidos mientras el turno aún se está ejecutando, para hablarlos al
    instante sin esperar a que termine el turno completo."""
    if x_boardroom_worker_secret != WORKER_SECRET:
        raise HTTPException(status_code=403, detail="Unauthorized worker secret")
    events = [e for e in _meeting_interim_events.get(str(meeting_id), []) if e.get("seq", 0) > after_seq]
    return {"events": events, "next_seq": events[-1]["seq"] if events else after_seq}


@router.websocket("/ws/{meeting_id}")
async def boardroom_meeting_ws(websocket: WebSocket, meeting_id: str):
    await websocket.accept()
    _meeting_sockets.setdefault(meeting_id, set()).add(websocket)
    try:
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        pass
    finally:
        _meeting_sockets.get(meeting_id, set()).discard(websocket)


@router.websocket("/ws/threads/{thread_id}")
async def boardroom_thread_ws(websocket: WebSocket, thread_id: str):
    await websocket.accept()
    _thread_sockets.setdefault(thread_id, set()).add(websocket)
    try:
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        pass
    finally:
        _thread_sockets.get(thread_id, set()).discard(websocket)


# =====================================================================
# Google Meet (Calendar API Gratuita + Bot Self-Hosted Docker :8016)
# =====================================================================

async def _get_owned_meet_session(
    db: AsyncSession,
    session_id: uuid.UUID,
    account_id: Optional[str] = None,
) -> BoardroomMeetSession:
    stmt = select(BoardroomMeetSession).where(BoardroomMeetSession.id == session_id)
    if account_id:
        stmt = stmt.where(BoardroomMeetSession.account_id == uuid.UUID(account_id))
    res = await db.execute(stmt)
    sess = res.scalar_one_or_none()
    if not sess:
        raise HTTPException(status_code=404, detail="Sesión de Google Meet no encontrada")
    return sess


@router.get("/meet/status", response_model=GoogleMeetStatusOut)
async def get_google_meet_status(
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    ensure_meet_scheduler_started()
    uid = uuid.UUID(account_id)
    g_info = await get_google_connection_info(db, uid)
    bot_online, bot_details = await get_meet_bot_health()
    return GoogleMeetStatusOut(
        has_credentials=g_info["has_credentials"],
        connected=g_info["connected"],
        google_email=g_info["google_email"],
        google_client_id=g_info["google_client_id"],
        bot_online=bot_online,
        bot_details=bot_details,
    )


@router.put("/meet/oauth/config", response_model=GoogleMeetStatusOut)
async def update_google_meet_oauth_config(
    payload: GoogleMeetOAuthConfigUpdate,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    uid = uuid.UUID(account_id)
    await save_google_oauth_credentials(db, uid, payload.google_client_id, payload.google_client_secret)
    return await get_google_meet_status(account_id, db)


@router.get("/meet/oauth/url")
async def get_google_meet_oauth_url(
    request: Request,
    redirect_uri: Optional[str] = Query(default=None),
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    uid = uuid.UUID(account_id)
    client_id, client_secret = await get_google_oauth_credentials(db, uid)
    if not client_id or not client_secret:
        raise HTTPException(
            status_code=400,
            detail="Configura primero el Google Client ID y Client Secret de Google Cloud Console.",
        )
    cb_uri = redirect_uri or str(request.url_for("google_meet_oauth_callback"))
    # state lleva account_id|redirect_uri para poder intercambiar el código en el callback
    state_payload = base64.urlsafe_b64encode(
        json.dumps({"account_id": account_id, "redirect_uri": cb_uri}).encode("utf-8")
    ).decode("ascii")
    return {
        "auth_url": build_google_calendar_auth_url(client_id, cb_uri, state_payload),
        "redirect_uri": cb_uri,
    }


@router.get("/meet/oauth/callback", name="google_meet_oauth_callback")
async def google_meet_oauth_callback(
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    db: AsyncSession = Depends(get_db_session),
):
    if error:
        return HTMLResponse(
            f"<html><body style='font-family:sans-serif;padding:24px'><h3>Error de Google OAuth</h3><p>{error}</p></body></html>",
            status_code=400,
        )
    if not code or not state:
        raise HTTPException(status_code=400, detail="Faltan parámetros code/state en callback OAuth.")

    try:
        padded = state + "=" * (-len(state) % 4)
        state_data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        account_id = state_data["account_id"]
        redirect_uri = state_data["redirect_uri"]
        uid = uuid.UUID(account_id)
    except Exception:
        raise HTTPException(status_code=400, detail="Parámetro state OAuth inválido.")

    client_id, client_secret = await get_google_oauth_credentials(db, uid)
    if not client_id or not client_secret:
        raise HTTPException(status_code=400, detail="Credenciales Google OAuth no encontradas.")

    try:
        tokens = await exchange_code_for_google_tokens(client_id, client_secret, code, redirect_uri)
        refresh_token = tokens.get("refresh_token")
        access_token = tokens.get("access_token")
        if not refresh_token:
            raise ValueError(
                "Google no devolvió refresh_token. Revoca el acceso previo en myaccount.google.com/permissions y vuelve a conectar."
            )
        email = await fetch_google_user_email(access_token) if access_token else None
        await save_google_refresh_token(db, uid, refresh_token, email=email)
    except Exception as exc:
        return HTMLResponse(
            f"<html><body style='font-family:sans-serif;padding:24px'><h3>No se pudo conectar Google Calendar</h3><p>{exc}</p></body></html>",
            status_code=400,
        )

    return HTMLResponse(
        """<!doctype html>
<html><body style="font-family:sans-serif;background:#09090b;color:#f4f4f5;display:flex;align-items:center;justify-content:center;height:100vh;margin:0">
<div style="text-align:center;max-width:420px;padding:24px;border:1px solid #27272a;border-radius:16px">
  <h2 style="margin-top:0">✅ Google Calendar + Meet conectado</h2>
  <p style="color:#a1a1aa">Ya puedes cerrar esta ventana y volver a KogniBoard.</p>
</div>
<script>
  try {
    if (window.opener) {
      window.opener.postMessage({ type: 'kogniboard_google_meet_connected' }, '*');
    }
  } catch (e) {}
  setTimeout(function() { window.close(); }, 1200);
</script>
</body></html>"""
    )


@router.delete("/meet/oauth")
async def disconnect_google_meet_oauth(
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    await clear_google_oauth_connection(db, uuid.UUID(account_id))
    return {"status": "disconnected"}


@router.get("/meet/calendar-events")
async def get_upcoming_google_meet_events(
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    uid = uuid.UUID(account_id)
    try:
        access_token = await get_fresh_google_access_token(db, uid)
        events = await list_upcoming_google_meet_events(access_token, max_results=12)
        return {"events": events}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/companies/{company_id}/meet-sessions", response_model=List[MeetSessionOut])
async def list_company_meet_sessions(
    company_id: uuid.UUID,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    ensure_meet_scheduler_started()
    await _get_owned_company(db, company_id, account_id)
    stmt = (
        select(BoardroomMeetSession)
        .where(BoardroomMeetSession.company_id == company_id)
        .order_by(BoardroomMeetSession.created_at.desc())
        .limit(30)
    )
    res = await db.execute(stmt)
    return res.scalars().all()


@router.post("/companies/{company_id}/meet-sessions", response_model=MeetSessionOut)
async def create_company_meet_session(
    company_id: uuid.UUID,
    payload: MeetSessionCreateRequest,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    ensure_meet_scheduler_started()
    company = await _get_owned_company(db, company_id, account_id)
    uid = uuid.UUID(account_id)

    meet_url = normalize_meet_url(payload.meet_url or "")
    google_event_id: Optional[str] = None
    calendar_html_link: Optional[str] = None
    sched_start = payload.scheduled_start
    sched_end = None

    if payload.create_calendar_event:
        try:
            access_token = await get_fresh_google_access_token(db, uid)
            ev = await create_google_meet_calendar_event(
                access_token=access_token,
                title=payload.title,
                agenda=payload.agenda or "",
                start_dt=payload.scheduled_start,
                duration_minutes=payload.duration_minutes,
                attendees=payload.attendees,
            )
            meet_url = ev["meet_url"]
            google_event_id = ev.get("event_id")
            calendar_html_link = ev.get("html_link")
            sched_start = ev.get("start")
            sched_end = ev.get("end")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    else:
        if not is_valid_meet_url(meet_url):
            raise HTTPException(
                status_code=400,
                detail="Ingresa un enlace válido de Google Meet (ej: https://meet.google.com/abc-defg-hij) o activa 'Crear sala con Google Calendar'.",
            )

    bot_name = (payload.bot_display_name or "").strip() or f"{company.name} (Agentes IA)"
    sess = BoardroomMeetSession(
        company_id=company.id,
        account_id=uid,
        title=payload.title.strip(),
        agenda=(payload.agenda or "").strip(),
        meet_url=meet_url,
        google_event_id=google_event_id,
        calendar_html_link=calendar_html_link,
        attendees=[em.strip() for em in payload.attendees if em and em.strip()],
        bot_display_name=bot_name,
        status="scheduled",
        auto_join=bool(payload.auto_join),
        scheduled_start=sched_start,
        scheduled_end=sched_end,
    )
    db.add(sess)
    await db.commit()
    await db.refresh(sess)

    if payload.join_now:
        try:
            sess = await ensure_meeting_and_join_session(db, sess, company)
        except ConnectionError as exc:
            raise HTTPException(status_code=503, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))

    return sess


@router.post("/meet-sessions/{session_id}/join", response_model=MeetSessionOut)
async def join_meet_session_now(
    session_id: uuid.UUID,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    sess = await _get_owned_meet_session(db, session_id, account_id)
    company = await _get_owned_company(db, sess.company_id, account_id)
    try:
        return await ensure_meeting_and_join_session(db, sess, company)
    except ConnectionError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/meet-sessions/{session_id}/leave")
async def leave_meet_session(
    session_id: uuid.UUID,
    finalize: bool = Query(default=True),
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    from datetime import datetime, timezone

    sess = await _get_owned_meet_session(db, session_id, account_id)
    await dispatch_meet_bot_leave(sess.id)
    sess.status = "ended"
    sess.ended_at = datetime.now(timezone.utc)
    db.add(sess)
    await db.commit()

    end_result = None
    if finalize and sess.meeting_id:
        try:
            meeting = await _get_owned_meeting(db, sess.meeting_id, account_id)
            if meeting.status == "active":
                summary_md, note_id, created_tasks = await finalize_meeting(
                    db=db,
                    account_id=account_id,
                    company=meeting.company,
                    meeting=meeting,
                )
                await broadcast_meeting_event(
                    str(meeting.id),
                    {"type": "meeting_ended", "summary_note_id": note_id, "tasks_count": len(created_tasks)},
                )
                end_result = {
                    "meeting_id": str(meeting.id),
                    "summary_markdown": summary_md,
                    "summary_note_id": note_id,
                    "created_tasks": created_tasks,
                }
        except Exception as exc:
            logger.warning(f"Error finalizando acta de Meet {session_id}: {exc}")

    return {"status": "ended", "session_id": str(sess.id), "summary": end_result}


@router.delete("/meet-sessions/{session_id}")
async def delete_meet_session(
    session_id: uuid.UUID,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    sess = await _get_owned_meet_session(db, session_id, account_id)
    if sess.status in ("joining", "waiting_admission", "in_call"):
        await dispatch_meet_bot_leave(sess.id)
    await db.delete(sess)
    await db.commit()
    return {"status": "deleted", "session_id": str(session_id)}


@router.post("/internal/meet-sessions/{session_id}/status")
async def internal_meet_session_status(
    session_id: uuid.UUID,
    payload: MeetBotStatusWebhook,
    x_boardroom_worker_secret: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db_session),
):
    """Webhook interno llamado por kogniboard-meet-bot para reportar cambios de estado en vivo."""
    from datetime import datetime, timezone

    if x_boardroom_worker_secret != WORKER_SECRET:
        raise HTTPException(status_code=403, detail="Unauthorized worker secret")
    sess = await _get_owned_meet_session(db, session_id, account_id=None)
    sess.status = payload.status
    if payload.last_error is not None:
        sess.last_error = payload.last_error
    if payload.status == "in_call" and sess.joined_at is None:
        sess.joined_at = datetime.now(timezone.utc)
    if payload.status in ("ended", "failed"):
        sess.ended_at = datetime.now(timezone.utc)
    db.add(sess)
    await db.commit()

    if sess.meeting_id:
        await broadcast_meeting_event(
            str(sess.meeting_id),
            {
                "type": "meet_bot_status",
                "session_id": str(sess.id),
                "status": sess.status,
                "last_error": sess.last_error,
            },
        )
    return {"ok": True}
