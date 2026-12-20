import asyncio
import json
import logging
import os
import random
import re
import time
import unicodedata
from datetime import date, datetime, timezone, timedelta
from typing import List, Optional, Tuple, Dict, Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage, AIMessageChunk, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool

from core.llm_manager import (
    get_llm_for_user,
    get_main_llm,
    get_configured_fallback_llm,
)
from core.notes_manager import NotesManager
from core.tasks_manager import TasksManager
from core.schedule_guard import (
    ScheduleConflictError,
    build_conflict_message,
    find_conflicts,
    find_free_slots,
    find_next_free_slot,
    get_account_timezone,
    get_tz,
    parse_date_value,
    parse_datetime_value,
    schedule_guard_lock,
)

from .cloud_docs import resolve_selected_context_text, summarize_selected_context_labels
from .citations import KogniBoardSourceCollector, KOGNIBOARD_CITATION_INSTRUCTIONS
from . import memory_bridge
from .mcp_bridge import (
    ADMIN_ONLY_TOOL_NAMES,
    _is_account_admin,
    get_kognito_mcp_tools,
    native_mcp_enabled,
)
from .actas_store import (
    create_and_index_acta,
    extract_topic_title_from_markdown,
    get_company_acta_full,
    list_company_actas,
    search_company_actas,
    serialize_acta,
    sync_legacy_meeting_actas,
)
from .models import (
    BoardroomCompany,
    BoardroomAgent,
    BoardroomMeeting,
    BoardroomTurn,
    BoardroomChatThread,
    BoardroomDirectMessage,
    BoardroomActa,
)

logger = logging.getLogger("kogniboard.orchestrator")


def _is_deadlock_error(exc: BaseException) -> bool:
    """True si el error es un deadlock/serialización reintentable de Postgres."""
    orig = getattr(exc, "orig", None)
    pgcode = getattr(orig, "pgcode", None) or getattr(orig, "sqlstate", None)
    if pgcode in ("40P01", "40001"):
        return True
    text = f"{type(orig).__name__ if orig else ''} {exc}".lower()
    return "deadlock detected" in text or "could not serialize" in text


async def _persist_direct_message(
    db: AsyncSession,
    msg: BoardroomDirectMessage,
    *,
    touch_thread: Optional[BoardroomChatThread] = None,
    attempts: int = 4,
) -> BoardroomDirectMessage:
    """Inserta un mensaje de chat en una transacción corta y reintenta ante deadlock.

    El INSERT en `boardroom_direct_messages` toma locks FOR KEY SHARE sobre las
    filas padre referenciadas por FK (empresa, agente anfitrión, hablante, hilo
    y cuenta). Cuando dos turnos concurrentes (stream del usuario, diálogo
    A2A entre agentes o Heartbeat) tocan esas mismas filas a la vez, Postgres
    puede detectar un ciclo y abortar una transacción con SQLSTATE 40P01.
    Sin reintento, el mensaje completo (respuesta ya generada por el LLM) se
    pierde y el agente reporta error.

    Además, el toque `updated_at` del hilo se confirma en una transacción
    separada y posterior: mezclar INSERT + UPDATE del hilo en un solo flush
    alarga la ventana de locks y es la otra mitad típica del ciclo.
    """
    # Snapshot de los kwargs del constructor ANTES del primer flush: tras un
    # rollback la instancia queda expirada/detachada y no se puede releer.
    values = {k: v for k, v in vars(msg).items() if not k.startswith("_")}
    current = msg
    for attempt in range(attempts):
        try:
            db.add(current)
            await db.commit()
            break
        except OperationalError as exc:
            await db.rollback()
            if not _is_deadlock_error(exc) or attempt >= attempts - 1:
                raise
            await asyncio.sleep(min(0.05 * (2**attempt), 0.5) + random.uniform(0, 0.05))
            current = BoardroomDirectMessage(**values)
    await db.refresh(current)

    if touch_thread is not None:
        for attempt in range(attempts):
            try:
                touch_thread.updated_at = datetime.now(timezone.utc)
                db.add(touch_thread)
                await db.commit()
                break
            except OperationalError as exc:
                await db.rollback()
                if not _is_deadlock_error(exc) or attempt >= attempts - 1:
                    raise
                await asyncio.sleep(min(0.05 * (2**attempt), 0.5) + random.uniform(0, 0.05))
        await db.refresh(touch_thread)
    return current


def _extract_json_block(raw: str) -> Optional[Dict[str, Any]]:
    if not raw:
        return None
    text = raw.strip()
    match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if match:
        text = match.group(1)
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]
    try:
        return json.loads(text)
    except Exception:
        return None


ARTIFACT_OPEN_RE = r"\[\[\s*ARTEFACTO\s*\]\]"
ARTIFACT_CLOSE_RE = r"\[\[\s*/\s*ARTEFACTO\s*\]\]"


def _split_spoken_and_artifact(raw: str) -> Tuple[str, Optional[str]]:
    text = (raw or "").strip()
    artifact = None
    match = re.search(
        rf"({ARTIFACT_OPEN_RE})(.*?)({ARTIFACT_CLOSE_RE})",
        text,
        re.DOTALL | re.IGNORECASE,
    )
    if match:
        artifact = match.group(2).strip()
        text = (text[: match.start()] + text[match.end() :]).strip()
    else:
        # Tolerar respuestas donde el modelo abre el artefacto pero olvida
        # cerrarlo (el contenido restante es el entregable). Antes la etiqueta
        # quedaba visible en la voz y el panel no mostraba nada.
        open_match = re.search(ARTIFACT_OPEN_RE, text, re.IGNORECASE)
        if open_match:
            remainder = text[open_match.end():]
            close_match = re.search(ARTIFACT_CLOSE_RE, remainder, re.IGNORECASE)
            if close_match:
                remainder = remainder[: close_match.start()]
            artifact = remainder.strip() or None
            text = text[: open_match.start()].strip()
    # Nunca dejar etiquetas sueltas de artefacto en el texto hablado.
    text = re.sub(ARTIFACT_CLOSE_RE, "", text, flags=re.IGNORECASE).strip()
    text = re.sub(ARTIFACT_OPEN_RE, "", text, flags=re.IGNORECASE).strip()

    # Eliminar etiquetas de control de pase de palabra, asignación de tareas y herramientas de actas para que nunca se lean en TTS
    text = re.sub(r"\[\[CEDER_PALABRA\s*:\s*.*?\]\]", "", text, flags=re.IGNORECASE).strip()
    text = re.sub(r"\[\[ASIGNAR_TAREA\s*:\s*.*?\]\]", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    text = re.sub(r"\[\[LISTAR_ACTAS(?:\s*:.*?)?\]\]", "", text, flags=re.IGNORECASE).strip()
    text = re.sub(r"\[\[(?:BUSCAR_ACTAS|VER_ACTA)\s*:\s*.*?\]\]", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    # Limpiar markdown básico que suena mal en TTS si quedó en spoken_text
    text = re.sub(r"```.*?```", "", text, flags=re.DOTALL).strip()
    text = re.sub(r"[*_#`]+", "", text).strip()
    return text or "De acuerdo, revisemos el detalle en el panel.", artifact


def _split_chat_artifact(raw: str) -> Tuple[str, Optional[str]]:
    """Separa [[ARTEFACTO]]...[[/ARTEFACTO]] del contenido del chat 1 a 1.

    Igual que en videollamada (``_split_spoken_and_artifact``), pero sin limpiar
    el Markdown del texto principal: en el chat la burbuja sí lo renderiza.
    Tolera artefactos sin cerrar (el resto es el entregable) y nunca deja
    etiquetas sueltas visibles. Devuelve (contenido, artefacto|None).
    """
    text = (raw or "").strip()
    if not text:
        return text, None
    if not re.search(ARTIFACT_OPEN_RE, text, flags=re.IGNORECASE):
        # Sin apertura no hay artefacto, pero una etiqueta de cierre suelta
        # tampoco debe quedar visible.
        return re.sub(ARTIFACT_CLOSE_RE, "", text, flags=re.IGNORECASE).strip(), None

    artifacts: List[str] = []

    def _collect(match: "re.Match[str]") -> str:
        artifacts.append(match.group(2).strip())
        return ""

    text = re.sub(
        rf"({ARTIFACT_OPEN_RE})(.*?)({ARTIFACT_CLOSE_RE})",
        _collect,
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if not artifacts:
        open_match = re.search(ARTIFACT_OPEN_RE, text, flags=re.IGNORECASE)
        if open_match:
            remainder = text[open_match.end():]
            close_match = re.search(ARTIFACT_CLOSE_RE, remainder, flags=re.IGNORECASE)
            tail = ""
            if close_match:
                tail = remainder[close_match.end():]
                remainder = remainder[: close_match.start()]
            artifacts.append(remainder.strip())
            text = f"{text[: open_match.start()]}\n{tail}".strip()
    # Nunca dejar etiquetas sueltas de artefacto en el contenido visible.
    text = re.sub(ARTIFACT_CLOSE_RE, "", text, flags=re.IGNORECASE).strip()
    text = re.sub(ARTIFACT_OPEN_RE, "", text, flags=re.IGNORECASE).strip()
    artifact = "\n\n".join(a for a in artifacts if a) or None
    if artifact and not text:
        text = "Te dejo el detalle completo en el artefacto adjunto."
    return text, artifact


def _chat_history_content(msg: BoardroomDirectMessage) -> str:
    """Contenido de un mensaje de chat para el historial del LLM: incluye el
    artefacto adjunto (recortado) para que el agente recuerde lo entregado,
    igual que se hace con los turnos de videollamada."""
    content = msg.content or ""
    artifact = getattr(msg, "artifact_markdown", None)
    if artifact:
        content = f"{content}\n\n[Artefacto compartido en el chat]\n{artifact[:1500]}"
    return content


def _extract_task_assignments(
    raw_content: str,
    active_agents: List[BoardroomAgent],
) -> List[Dict[str, Any]]:
    """Extrae etiquetas [[ASIGNAR_TAREA: Agente | Descripción | YYYY-MM-DD (opcional)]] emitidas por el moderador."""
    if not raw_content:
        return []
    matches = re.findall(
        r"\[\[ASIGNAR_TAREA\s*:\s*(.*?)\]\]",
        raw_content,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if not matches:
        return []

    assignments: List[Dict[str, Any]] = []
    for block in matches:
        parts = [p.strip() for p in block.split("|")]
        if len(parts) < 2:
            continue
        target_token = parts[0]
        description = parts[1]
        due_date_str = parts[2] if len(parts) >= 3 else ""
        if not description:
            continue

        # Resolver agente destino por nombre, primer nombre, rol o departamento
        matched_agent: Optional[BoardroomAgent] = None
        tok_low = target_token.lower()
        for a in active_agents:
            if tok_low == a.name.lower() or tok_low in a.name.lower() or a.name.lower() in tok_low:
                matched_agent = a
                break
        if matched_agent is None:
            for a in active_agents:
                first_name = a.name.strip().split()[0].lower()
                if first_name and (tok_low == first_name or first_name in tok_low):
                    matched_agent = a
                    break
        if matched_agent is None:
            for a in active_agents:
                if tok_low in (a.role_title or "").lower() or (a.role_title or "").lower() in tok_low:
                    matched_agent = a
                    break
        if matched_agent is None:
            for a in active_agents:
                dept = (a.department or "").lower()
                if dept and (tok_low in dept or dept in tok_low):
                    matched_agent = a
                    break

        assignments.append(
            {
                "target_token": target_token,
                "agent": matched_agent,
                "description": description,
                "due_date": due_date_str,
            }
        )
    return assignments


async def _create_company_task_in_free_slot(
    db: AsyncSession,
    account_id: str,
    tasks_mgr: TasksManager,
    *,
    description: str,
    workspace_id: Optional[str],
    preferred_date: date,
    tz_name: str,
    duration_minutes: int = 60,
    fallback_days: int = 30,
) -> Optional[Dict[str, Any]]:
    """Crea una tarea en el primer hueco libre real de la agenda global.

    Comprueba tareas y eventos de TODOS los workspaces accesibles y evita
    cualquier superposición. Si no hay hueco en ``fallback_days`` devuelve None
    (el llamador no debe crear la tarea con un horario inventado).
    """
    duration = max(5, min(int(duration_minutes or 60), 720))
    async with schedule_guard_lock(account_id):
        slot = await find_next_free_slot(
            db,
            account_id,
            preferred_date,
            duration_minutes=duration,
            days_ahead=fallback_days,
            tz_name=tz_name,
            include_all_workspaces=True,
            skip_weekends=True,
            not_before=datetime.now(timezone.utc),
        )
        if slot is None:
            return None
        start_dt = datetime.fromisoformat(slot["start"]).astimezone(timezone.utc)
        end_dt = datetime.fromisoformat(slot["end"]).astimezone(timezone.utc)
        task_obj = await tasks_mgr.create_task(
            account_id=account_id,
            description=description,
            due_date=end_dt,
            start_date=start_dt,
            end_date=end_dt,
            workspace_id=workspace_id,
            status="Pendiente",
        )
    return {
        "id": str(task_obj.id),
        "description": task_obj.description,
        "status": task_obj.status,
        "due_date": slot["date"],
        "start_time": slot["start_local"],
        "end_time": slot["end_local"],
        "start": start_dt.isoformat(),
        "end": end_dt.isoformat(),
        "duration_minutes": duration,
        "timezone": tz_name,
    }


async def assign_boardroom_task(
    db: AsyncSession,
    account_id: str,
    company: BoardroomCompany,
    target_agent: Optional[BoardroomAgent],
    description: str,
    due_date_str: Optional[str] = None,
    assigned_by: Optional[str] = None,
    meeting_id: Optional[UUID] = None,
    fallback_offset_days: int = 1,
    start_time_str: Optional[str] = None,
    end_time_str: Optional[str] = None,
    duration_minutes: Optional[int] = None,
) -> Dict[str, Any]:
    """Crea una tarea en TasksManager etiquetada para el agente y lista para el Heartbeat Autónomo.

    Garantiza que la tarea nunca se superponga con otras tareas/eventos de la
    agenda, incluso de otros workspaces/equipos:
    - Si se indican ``start_time_str``/``end_time_str``, valida ese horario exacto
      y lanza ``ScheduleConflictError`` si hay solapamiento.
    - Si solo se indica fecha (o nada), asigna automáticamente el primer hueco
      libre de la agenda global en la fecha objetivo o siguientes días hábiles.
    """
    clean_desc = re.sub(r"^(\[[^\]]+\]\s*)+", "", (description or "").strip()).strip()
    if not clean_desc:
        raise ValueError("La descripción de la tarea no puede estar vacía.")

    tz_name = await get_account_timezone(db, account_id)
    local_tz = get_tz(tz_name)
    now_utc = datetime.now(timezone.utc)
    today_local = now_utc.astimezone(local_tz).date()

    preferred_date: Optional[date] = None
    if due_date_str:
        parsed_day = parse_date_value(due_date_str, tz_name=tz_name)
        if parsed_day is not None and parsed_day >= today_local:
            preferred_date = parsed_day

    if preferred_date is None:
        candidate = today_local + timedelta(days=max(1, fallback_offset_days))
        while candidate.weekday() >= 5:
            candidate = candidate + timedelta(days=1)
        preferred_date = candidate

    duration = max(5, min(int(duration_minutes or 60), 720))
    agent_tag = f"[{target_agent.name} - {target_agent.role_title}]" if target_agent else "[Equipo]"
    full_description = f"[{company.name}] {agent_tag} {clean_desc}"
    workspace_str = str(company.workspace_id) if company.workspace_id else None

    async with schedule_guard_lock(account_id):
        if start_time_str or end_time_str:
            start_dt = (
                parse_datetime_value(start_time_str, tz_name=tz_name, base_date=preferred_date)
                if start_time_str
                else None
            )
            end_dt = (
                parse_datetime_value(end_time_str, tz_name=tz_name, base_date=preferred_date)
                if end_time_str
                else None
            )
            if start_dt is None and end_dt is not None:
                start_dt = end_dt - timedelta(minutes=duration)
            if start_dt is None:
                raise ScheduleConflictError(
                    "❌ No se pudo interpretar la hora de inicio de la tarea. Usa formato HH:MM o ISO (YYYY-MM-DD HH:MM)."
                )
            if end_dt is None or end_dt <= start_dt:
                end_dt = start_dt + timedelta(minutes=duration)

            conflicts = await find_conflicts(
                db,
                account_id,
                start_dt,
                end_dt,
                include_all_workspaces=True,
            )
            if conflicts:
                slot_date = start_dt.astimezone(local_tz).date()
                suggested: List[Dict[str, Any]] = []
                try:
                    suggested = await find_free_slots(
                        db,
                        account_id,
                        max(slot_date, today_local),
                        days=7,
                        duration_minutes=duration,
                        tz_name=tz_name,
                        include_all_workspaces=True,
                        max_slots=8,
                        not_before=now_utc,
                    )
                except Exception:
                    suggested = []
                message = build_conflict_message(
                    conflicts=conflicts,
                    tz_name=tz_name,
                    free_slots=suggested,
                    prefix="❌ SUPERPOSICIÓN DETECTADA: la tarea no se creó.",
                )
                raise ScheduleConflictError(
                    message,
                    conflicts=conflicts,
                    free_slots=suggested,
                )
            local_start = start_dt.astimezone(local_tz)
            local_end = end_dt.astimezone(local_tz)
            slot_date_str = local_start.date().isoformat()
            slot_info = {
                "date": slot_date_str,
                "start_local": local_start.strftime("%Y-%m-%d %H:%M"),
                "end_local": local_end.strftime("%Y-%m-%d %H:%M"),
            }
        else:
            slot = await find_next_free_slot(
                db,
                account_id,
                preferred_date,
                duration_minutes=duration,
                days_ahead=30,
                tz_name=tz_name,
                include_all_workspaces=True,
                skip_weekends=True,
                not_before=now_utc,
            )
            if slot is None:
                raise ScheduleConflictError(
                    "❌ No hay huecos libres disponibles en los próximos 30 días para agendar la tarea sin superposiciones."
                )
            start_dt = datetime.fromisoformat(slot["start"]).astimezone(timezone.utc)
            end_dt = datetime.fromisoformat(slot["end"]).astimezone(timezone.utc)
            slot_info = slot

        tasks_mgr = TasksManager(db)
        task_obj = await tasks_mgr.create_task(
            account_id=account_id,
            description=full_description,
            due_date=end_dt,
            start_date=start_dt,
            end_date=end_dt,
            workspace_id=workspace_str,
            status="Pendiente",
        )

    return {
        "id": str(task_obj.id),
        "description": task_obj.description,
        "clean_description": clean_desc,
        "status": task_obj.status,
        "due_date": slot_info.get("date"),
        "start_time": slot_info.get("start_local"),
        "end_time": slot_info.get("end_local"),
        "start": start_dt.isoformat(),
        "end": end_dt.isoformat(),
        "timezone": tz_name,
        "assigned_agent_id": str(target_agent.id) if target_agent else None,
        "assigned_agent_name": target_agent.name if target_agent else None,
        "assigned_agent_role": target_agent.role_title if target_agent else None,
        "assigned_agent_emoji": target_agent.avatar_emoji if target_agent else "🤖",
        "assigned_by": assigned_by,
        "meeting_id": str(meeting_id) if meeting_id else None,
    }


def _detect_handoff_target(
    raw_content: str,
    spoken_text: str,
    current_agent: BoardroomAgent,
    active_agents: List[BoardroomAgent],
    allow_mentions: bool = False,
) -> Optional[BoardroomAgent]:
    """Detecta si el agente actual cedió la palabra a otro compañero (etiqueta explícita o frase natural)."""
    candidates = [a for a in active_agents if a.id != current_agent.id]
    if not candidates:
        return None

    # 1. Etiqueta explícita [[CEDER_PALABRA:Nombre]]
    tag_match = re.search(r"\[\[CEDER_PALABRA\s*:\s*([^\]]+)\]\]", raw_content or "", re.IGNORECASE)
    if tag_match:
        target_token = tag_match.group(1).strip().lower()
        for a in candidates:
            if target_token in a.name.lower() or a.name.lower() in target_token:
                return a
        for a in candidates:
            if target_token in (a.role_title or "").lower() or (a.role_title or "").lower() in target_token:
                return a

    # 1b. Etiqueta visible @Nombre en modo escrito: el agente etiquetado responde a continuación.
    if allow_mentions:
        mention_hits = extract_agent_mentions(raw_content or spoken_text or "", current_agent, candidates, max_messages=1)
        if mention_hits:
            return mention_hits[0]["target_agent"]

    # 2. Detección natural en el cierre de la intervención (últimos 200 caracteres)
    tail = (spoken_text or "")[-200:].lower()
    handoff_cues = (
        "paso la palabra",
        "cedo la palabra",
        "doy la palabra",
        "doy el pase",
        "te paso",
        "tu turno",
        "adelante",
        "qué opinas",
        "que opinas",
        "qué dices",
        "que dices",
        "cómo lo ves",
        "como lo ves",
        "cuéntanos",
        "cuentanos",
        "escuchamos a",
        "quieres complementar",
        "quieres agregar",
        "puedes profundizar",
        "tu perspectiva",
        "tu visión",
        "tu vision",
    )
    has_cue = any(cue in tail for cue in handoff_cues) or tail.rstrip().endswith("?")
    if has_cue:
        # Buscar el último compañero mencionado por nombre en el tramo final
        best_agent = None
        best_pos = -1
        for a in candidates:
            first_name = a.name.strip().split()[0].lower()
            for token in {a.name.lower().strip(), first_name}:
                if len(token) < 2:
                    continue
                for m in re.finditer(rf"\b{re.escape(token)}\b", tail):
                    if m.start() > best_pos:
                        best_pos = m.start()
                        best_agent = a
        if best_agent is not None:
            return best_agent

    return None


async def _resolve_llm(account_id: str):
    llm = await get_llm_for_user(account_id=account_id, purpose="main")
    if llm is None:
        llm = get_main_llm()
    if llm is None:
        raise RuntimeError("No hay ningún proveedor LLM configurado en KognitoAI.")
    return llm


def _bind_llm_tools(llm, openai_tools: Optional[List[Dict[str, Any]]]):
    """Vincula herramientas en formato OpenAI al LLM nativo (LiteLLM)."""
    if not openai_tools:
        return llm
    try:
        return llm.bind(tools=openai_tools, tool_choice="auto")
    except Exception:
        return llm.bind(tools=openai_tools)


async def _invoke_llm_with_fallback(
    account_id: str,
    llm,
    messages,
    openai_tools: Optional[List[Dict[str, Any]]] = None,
):
    """Invoca el LLM principal y, si falla, reintenta automáticamente con el fallback configurado en KognitoAI.

    Si se pasan `openai_tools`, esas herramientas se vinculan también al modelo de fallback
    para que la experiencia sea idéntica independientemente del proveedor que responda.
    """
    try:
        return await _bind_llm_tools(llm, openai_tools).ainvoke(messages)
    except Exception as primary_exc:
        logger.warning(
            f"LLM principal falló en KogniBoard ({primary_exc}). Intentando fallback configurado..."
        )
        fallback_llm = await get_configured_fallback_llm(account_id, failed_purpose="main")
        if fallback_llm is not None and fallback_llm is not llm:
            try:
                return await _bind_llm_tools(fallback_llm, openai_tools).ainvoke(messages)
            except Exception as fb_exc:
                logger.error(f"Fallback LLM también falló en KogniBoard: {fb_exc}", exc_info=True)
                raise RuntimeError(
                    f"Falló el modelo principal ({primary_exc}) y también el fallback ({fb_exc})"
                ) from fb_exc
        raise primary_exc


def _native_tools_enabled() -> bool:
    """True si el motor nativo (KognitoAI LiteLLM) debe usar el MCP `kognitoai`."""
    return native_mcp_enabled()


def _tag_tools_enabled(acp_engine_id: Optional[str]) -> bool:
    """Indica si se usan las pseudo-herramientas por etiquetas ``[[...]]``.

    Cuando el motor nativo tiene MCP activo, las etiquetas se desactivan para
    forzar el uso del tool-calling real. En ACP (Antigravity/OpenCode) o con el
    MCP desactivado por entorno se mantiene el mecanismo clásico.
    """
    return bool(acp_engine_id) or not _native_tools_enabled()


def _stringify_tool_result(result: Any) -> str:
    """Normaliza el resultado de una herramienta MCP a texto apto para un ToolMessage."""
    if isinstance(result, tuple) and len(result) == 2:
        result = result[0]

    if isinstance(result, str):
        text = result
    elif isinstance(result, list):
        parts: List[str] = []
        for block in result:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict):
                if block.get("type") == "text":
                    parts.append(str(block.get("text") or ""))
                else:
                    parts.append(json.dumps(block, ensure_ascii=False, default=str))
            else:
                parts.append(str(block))
        text = "\n".join(p for p in parts if p)
    else:
        try:
            text = json.dumps(result, ensure_ascii=False, default=str)
        except Exception:
            text = str(result)

    try:
        limit = int(os.environ.get("KOGNIBOARD_MCP_TOOL_RESULT_LIMIT", "24000"))
    except (TypeError, ValueError):
        limit = 24000
    if limit > 0 and len(text) > limit:
        marker = "\n\n...[contenido intermedio truncado por tamaño; se conserva el inicio y el final más reciente]...\n\n"
        budget = max(0, limit - len(marker))
        head_len = budget // 5
        tail_len = budget - head_len
        if tail_len > 0:
            text = text[:head_len].rstrip() + marker + text[-tail_len:].lstrip()
        else:
            text = text[:budget]
    return text or "(sin contenido)"


def _tool_output_for_ui(output: Any, limit: int = 4000) -> Optional[str]:
    """Trunca la salida de una herramienta para enviarla al frontend (vista previa en el chat)."""
    if output is None:
        return None
    text = output if isinstance(output, str) else str(output)
    text = text.strip()
    if not text:
        return None
    if limit > 0 and len(text) > limit:
        text = text[:limit] + "\n\n...[salida truncada para la vista previa]"
    return text


def _with_native_tools_note(messages, workspace_id: Optional[str]) -> List[Any]:
    """Inyecta en el system prompt la nota de herramientas MCP para el motor nativo."""
    note = NATIVE_KOGNITO_TOOLS_NOTE
    if workspace_id:
        note += (
            f"\n- WORKSPACE ASOCIADO DEL EQUIPO: workspace_id={workspace_id}\n"
            "  Las notas, tareas, eventos de calendario o documentos que crees o consultes "
            "con el servidor MCP `kognitoai` deben corresponder a este workspace_id. "
            "EXCEPCIÓN OBLIGATORIA DE AGENDA: para comprobar disponibilidad y conflictos usa "
            "`boardroom_list_agenda` y `boardroom_find_free_slots`, que muestran tareas y eventos "
            "de TODOS los workspaces accesibles; nunca agendes algo que se solape con otro workspace."
        )

    out = list(messages)
    if out and isinstance(out[0], SystemMessage):
        content = out[0].content
        if isinstance(content, str):
            out[0] = SystemMessage(content=content + note)
        else:
            out[0] = SystemMessage(content=list(content) + [{"type": "text", "text": note}])
    else:
        out.insert(0, SystemMessage(content=note))
    return out


def _prepare_mcp_tools(tools: List[Any]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Convierte las herramientas MCP a esquemas OpenAI y mapa nombre->herramienta."""
    openai_tools: List[Dict[str, Any]] = []
    tools_by_name: Dict[str, Any] = {}
    for tool in tools:
        name = getattr(tool, "name", "") or ""
        if not name:
            continue
        tools_by_name[name] = tool
        normalized = name.replace("-", "_")
        if normalized != name and normalized not in tools_by_name:
            tools_by_name[normalized] = tool
        try:
            openai_tools.append(convert_to_openai_tool(tool))
        except Exception as exc:
            logger.warning(f"[KogniBoard MCP] No se pudo generar el esquema de '{name}': {exc}")
    return openai_tools, tools_by_name


def _message_text(response: Any) -> str:
    """Extrae el texto plano de una respuesta del LLM, sea str o lista de bloques."""
    content = response.content if hasattr(response, "content") else response
    if isinstance(content, list):
        content = "\n".join(
            str(p.get("text") or "") if isinstance(p, dict) else str(p) for p in content
        )
    return (content or "").strip() if isinstance(content, str) else str(content or "").strip()


def _inject_tool_args(tool: Any, args: Dict[str, Any]) -> Dict[str, Any]:
    """Inyecta account_id/workspace_id confiables en las herramientas MCP."""
    inject = (getattr(tool, "metadata", None) or {}).get("kogniboard_inject") or {}
    merged = dict(args or {})
    trusted = {k: v for k, v in inject.items() if v}

    # Cuando KogniBoard sustituye una identidad, el modelo no puede elegirla.
    # Otras herramientas MCP ajenas conservan sus propios argumentos.
    for key in ("account_id", "workspace_id"):
        if key in trusted:
            merged.pop(key, None)
    merged.update(trusted)
    return merged


def _stream_chunk_text(content: Any) -> str:
    """Extrae texto incremental de chunks de LangChain sin romper bloques multimodales."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return str(content or "")

    parts: List[str] = []
    for part in content:
        if isinstance(part, str):
            parts.append(part)
        elif isinstance(part, dict):
            text = part.get("text", "") or part.get("content", "") or ""
            if text:
                parts.append(str(text))
        elif part:
            parts.append(str(part))
    return "".join(parts)


def _ai_message_from_chunk(chunk: Any) -> AIMessage:
    """Convierte un chunk acumulado en un AIMessage normal para el tool-calling."""
    if isinstance(chunk, AIMessage):
        return chunk

    content = getattr(chunk, "content", "") or ""
    tool_calls = getattr(chunk, "tool_calls", None) or []
    additional_kwargs = dict(getattr(chunk, "additional_kwargs", None) or {})
    response_metadata = dict(getattr(chunk, "response_metadata", None) or {})
    msg_id = getattr(chunk, "id", None)
    try:
        return AIMessage(
            content=content,
            tool_calls=tool_calls,
            additional_kwargs=additional_kwargs,
            response_metadata=response_metadata,
            id=msg_id,
        )
    except Exception:
        return AIMessage(content=_stream_chunk_text(content), tool_calls=tool_calls, id=msg_id)


async def _stream_collect_llm_response(
    account_id: str,
    llm,
    messages,
    *,
    openai_tools: Optional[List[Dict[str, Any]]] = None,
    on_delta=None,
):
    """Invoca el LLM en streaming y reconstruye su respuesta completa.

    Cada trozo de texto se reenvía inmediatamente por ``on_delta``. Si el proveedor
    no puede streaming, se usa ``_invoke_llm_with_fallback`` y se emite la respuesta
    completa como un único chunk. Los tool-calls acumulados se conservan para el
    bucle de MCP de ``_invoke_llm_with_tools``.
    """
    bound_llm = _bind_llm_tools(llm, openai_tools)
    accumulated_chunk = None
    emitted_any = False

    try:
        async for chunk in bound_llm.astream(messages):
            chunk_msg = AIMessageChunk(content=chunk) if isinstance(chunk, str) else chunk
            raw_content = chunk if isinstance(chunk, str) else getattr(chunk, "content", "")
            piece = _stream_chunk_text(raw_content)
            if piece:
                emitted_any = True
                if on_delta:
                    await on_delta(piece)

            if accumulated_chunk is None:
                accumulated_chunk = chunk_msg
            else:
                accumulated_chunk = accumulated_chunk + chunk_msg
    except asyncio.CancelledError:
        raise
    except Exception as stream_exc:
        if emitted_any:
            raise
        logger.warning(
            f"[KogniBoard MCP] Streaming LLM no disponible ({stream_exc}); "
            "se usa respuesta no incremental."
        )
        response = await _invoke_llm_with_fallback(
            account_id,
            llm,
            messages,
            openai_tools=openai_tools,
        )
        text = _message_text(response)
        if text and on_delta:
            await on_delta(text)
        return response

    if accumulated_chunk is None:
        return AIMessage(content="")

    return _ai_message_from_chunk(accumulated_chunk)


async def _invoke_llm_with_tools(
    account_id: str,
    llm,
    messages,
    *,
    workspace_id: Optional[str] = None,
    company_id: Optional[str] = None,
    on_tool_event=None,
    on_delta=None,
    on_interim=None,
    mcp_tools: Optional[List[Any]] = None,
    source_collector: Optional[KogniBoardSourceCollector] = None,
):
    """Invoca el motor nativo con las herramientas de los MCP `kognitoai` y `kogniboard`.

    Reproduce para KognitoAI LiteLLM la misma experiencia que los motores ACP
    (Antigravity/OpenCode): el agente con rol puede consultar y modificar notas,
    tareas, documentos, memoria, calendario, actas de la extensión, etc. mediante
    tool-calling real.

    Si el MCP no está disponible o el proveedor no soporta herramientas, degrada
    automáticamente al comportamiento clásico de `_invoke_llm_with_fallback`.

    ``on_interim`` (opcional): se invoca con el texto que acompaña a una tanda
    de tool-calls *antes* de ejecutar las herramientas, para que el llamador
    pueda mostrarlo/hablarlo en vivo ("voy a buscar X…") sin esperar a la
    respuesta final. Es exclusivo: quien pasa ``on_delta`` (chat en streaming)
    no debe pasar ``on_interim`` o el texto se emitiría dos veces.
    """
    tools: List[Any]
    if mcp_tools is not None:
        tools = mcp_tools
    elif _native_tools_enabled():
        try:
            tools = await get_kognito_mcp_tools(
                account_id=account_id,
                workspace_id=workspace_id,
                company_id=company_id,
            )
        except Exception as exc:
            logger.warning(f"[KogniBoard MCP] No se pudieron cargar herramientas MCP: {exc}")
            tools = []
    else:
        tools = []

    if not tools:
        if on_delta:
            return await _stream_collect_llm_response(
                account_id, llm, messages, on_delta=on_delta
            )
        return await _invoke_llm_with_fallback(account_id, llm, messages)

    openai_tools, tools_by_name = _prepare_mcp_tools(tools)
    if not openai_tools:
        if on_delta:
            return await _stream_collect_llm_response(
                account_id, llm, messages, on_delta=on_delta
            )
        return await _invoke_llm_with_fallback(account_id, llm, messages)

    working_messages = _with_native_tools_note(messages, workspace_id)

    try:
        call_timeout = float(os.environ.get("KOGNIBOARD_MCP_CALL_TIMEOUT", "150"))
    except (TypeError, ValueError):
        call_timeout = 150.0

    response = None
    last_text = ""
    repeated_calls: Dict[str, int] = {}
    emitted_deltas = False

    async def _emit_delta(piece: str):
        nonlocal emitted_deltas
        if piece:
            emitted_deltas = True
        if on_delta:
            await on_delta(piece)

    stream_on_delta = _emit_delta if on_delta else None

    iteration = -1
    while True:
        iteration += 1
        try:
            if stream_on_delta:
                response = await _stream_collect_llm_response(
                    account_id,
                    llm,
                    working_messages,
                    openai_tools=openai_tools,
                    on_delta=stream_on_delta,
                )
            else:
                response = await _invoke_llm_with_fallback(
                    account_id,
                    llm,
                    working_messages,
                    openai_tools=openai_tools,
                )
        except Exception as exc:
            if iteration == 0:
                # Algunos modelos/proveedores no aceptan `tools` en la API: se
                # mantiene el turno vivo con el comportamiento clásico sin MCP.
                logger.warning(
                    f"[KogniBoard MCP] El modelo no aceptó tool-calling ({exc}); "
                    "se reintenta el turno sin herramientas MCP."
                )
                if stream_on_delta:
                    if emitted_deltas:
                        raise
                    return await _stream_collect_llm_response(
                        account_id,
                        llm,
                        messages,
                        on_delta=stream_on_delta,
                    )
                return await _invoke_llm_with_fallback(account_id, llm, messages)
            raise

        text = _message_text(response)
        if text:
            last_text = text

        tool_calls = getattr(response, "tool_calls", None) or []
        if not tool_calls:
            return response

        working_messages.append(response)

        # Voz en vivo en videollamada: el texto que acompaña a las tool-calls
        # ("voy a revisar las actas…") se emite AHORA, antes de ejecutarlas,
        # para que se escuche mientras el agente trabaja. Sin esto ese texto
        # se perdía: solo se hablaba la respuesta final del turno.
        if text.strip() and on_interim:
            try:
                await on_interim(text)
            except Exception:
                pass

        stop_loop = False
        for index, call in enumerate(tool_calls):
            name = str(call.get("name") or "")
            args = call.get("args") or {}
            call_id = str(call.get("id") or f"call_{iteration}_{index}")
            tool = tools_by_name.get(name) or tools_by_name.get(name.replace("-", "_"))

            try:
                signature = f"{name}:{json.dumps(args, sort_keys=True, default=str)}"
            except Exception:
                signature = f"{name}:{args}"
            repeated_calls[signature] = repeated_calls.get(signature, 0) + 1

            if on_tool_event:
                try:
                    await on_tool_event("tool_start", name or "herramienta")
                except Exception:
                    pass

            if tool is None:
                content = f"Herramienta '{name}' no disponible en el servidor MCP kognitoai."
            elif name in ADMIN_ONLY_TOOL_NAMES and not await _is_account_admin(account_id):
                content = "❌ Error: Solo los administradores pueden ejecutar esta herramienta."
            elif repeated_calls[signature] > 2:
                # Evita bucles infinitos cuando el modelo repite la misma llamada.
                content = (
                    f"La llamada a '{name}' ya se repitió antes con los mismos argumentos. "
                    "No vuelvas a invocarla: responde al usuario con la información disponible."
                )
                stop_loop = True
            else:
                try:
                    result = await asyncio.wait_for(
                        tool.ainvoke(_inject_tool_args(tool, args)),
                        timeout=call_timeout,
                    )
                    content = _stringify_tool_result(result)
                    if source_collector is not None:
                        content = source_collector.collect_from_tool_result(name, args, result, content)
                except asyncio.TimeoutError:
                    content = (
                        f"La herramienta '{name}' no respondió en {call_timeout:.0f}s "
                        "y fue cancelada."
                    )
                except Exception as exc:
                    logger.warning(f"[KogniBoard MCP] Error ejecutando '{name}': {exc}")
                    content = f"Error ejecutando '{name}': {exc}"

            if on_tool_event:
                try:
                    await on_tool_event("tool_end", name or "herramienta", _tool_output_for_ui(content))
                except Exception:
                    pass

            working_messages.append(
                ToolMessage(content=content, tool_call_id=call_id, name=name or None)
            )

        if stop_loop:
            logger.warning(
                "[KogniBoard MCP] El modelo repitió la misma herramienta; se fuerza la respuesta final."
            )
            break

    logger.warning(
        "[KogniBoard MCP] Se detuvo el bucle de herramientas; "
        "se solicita la respuesta final sin herramientas."
    )

    # Forzar una respuesta en lenguaje natural: algunos modelos se quedan
    # llamando herramientas indefinidamente y devuelven contenido vacío, lo
    # que producía el mensaje genérico "Recibido...". Una última invocación sin
    # herramientas garantiza una respuesta útil con lo ya recopilado.
    try:
        final_messages = list(working_messages) + [
            HumanMessage(
                content=(
                    "[INSTRUCCIÓN DEL SISTEMA] Ya recopilaste la información necesaria. "
                    "Responde ahora al usuario en lenguaje natural con lo disponible, sin invocar más herramientas. "
                    "Si tu respuesta incluye un entregable estructurado (lista larga, presupuesto, código o documento), "
                    "envuélvelo al final en [[ARTEFACTO]]...[[/ARTEFACTO]]."
                )
            )
        ]
        if stream_on_delta:
            final_response = await _stream_collect_llm_response(
                account_id,
                llm,
                final_messages,
                on_delta=stream_on_delta,
            )
        else:
            final_response = await _invoke_llm_with_fallback(account_id, llm, final_messages)
        if _message_text(final_response):
            return final_response
    except Exception as exc:
        logger.warning(f"[KogniBoard MCP] No se pudo obtener la respuesta final sin herramientas: {exc}")

    if last_text:
        return AIMessage(content=last_text)
    return response


async def _stream_llm_with_tools(
    account_id: str,
    llm,
    messages,
    *,
    workspace_id: Optional[str] = None,
    company_id: Optional[str] = None,
    source_collector: Optional[KogniBoardSourceCollector] = None,
):
    """Ejecuta un turno nativo con MCP emitiendo eventos para el streaming SSE.

    Genera tuplas ``(tipo, payload)``:
      - ``("fallback", None)``: no hay herramientas MCP; el llamador debe usar
        el streaming clásico de ``llm.astream``.
      - ``("tool_start", nombre)``: inicio de herramienta.
      - ``("tool_end", {"name": nombre, "output": salida})``: fin de herramienta
        con la salida (truncada) para mostrarla en el chat.
      - ``("delta", texto)``: trozo incremental de respuesta.
      - ``("final", texto)``: respuesta completa si no hubo trozos incrementales;
        en streaming real, ``("final", "")`` cierra una respuesta ya emitida.
    """
    tools: List[Any] = []
    if _native_tools_enabled():
        try:
            tools = await get_kognito_mcp_tools(
                account_id=account_id,
                workspace_id=workspace_id,
                company_id=company_id,
            )
        except Exception as exc:
            logger.warning(f"[KogniBoard MCP] No se pudieron cargar herramientas MCP: {exc}")

    if not tools:
        yield ("fallback", None)
        return

    queue: "asyncio.Queue[Tuple[str, Any]]" = asyncio.Queue()

    emitted_deltas = False

    async def _emit(kind: str, tool_name: str, output: Optional[str] = None):
        if kind == "tool_end":
            await queue.put((kind, {"name": tool_name, "output": output}))
        else:
            await queue.put((kind, tool_name))

    async def _emit_delta(piece: str):
        nonlocal emitted_deltas
        if not piece:
            return
        emitted_deltas = True
        await queue.put(("delta", piece))

    async def _run():
        try:
            response = await _invoke_llm_with_tools(
                account_id,
                llm,
                messages,
                workspace_id=workspace_id,
                company_id=company_id,
                on_tool_event=_emit,
                on_delta=_emit_delta,
                mcp_tools=tools,
                source_collector=source_collector,
            )
            await queue.put(("final", "" if emitted_deltas else _message_text(response)))
        except Exception as exc:
            await queue.put(("error", exc))

    task = asyncio.create_task(_run(), name="kogniboard-native-tools")
    try:
        while True:
            kind, payload = await queue.get()
            if kind == "final":
                yield ("final", payload)
                break
            if kind == "error":
                raise payload
            yield (kind, payload)
    finally:
        if not task.done():
            task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass


def _is_acp_engine_available(engine_id: str) -> bool:
    try:
        from core.agent_engines import get_engine_spec, _resolve_engine_command

        spec = get_engine_spec(engine_id)
        return spec.protocol == "acp" and bool(_resolve_engine_command(spec))
    except Exception:
        return False


def reset_acp_thread(thread_id: str) -> None:
    """Elimina la sesión ACP persistida para un hilo (ej. al limpiar un chat 1 a 1)."""
    try:
        from core.acp_client import acp_pool

        for eng in ("antigravity", "opencode"):
            acp_pool._store.delete(eng, thread_id)
    except Exception as exc:
        logger.debug(f"No se pudo limpiar sesión ACP para {thread_id}: {exc}")


_KOGNITO_TOOLS_NOTE_BODY = (
    "- Tienes acceso real a las herramientas del servidor MCP `kognitoai` (notas, tareas, documentos, "
    "búsqueda semántica/RAG, memoria, calendario, correos, etc.) y a todos los demás servidores MCP "
    "que el usuario tenga conectados en KognitoAI.\n"
    "- Cuando necesites consultar datos reales de la cuenta/equipo, buscar información actualizada o "
    "crear/revisar notas, tareas o documentos, o usar cualquier integración MCP conectada, usa las "
    "herramientas directamente en lugar de inventar datos.\n"
    "- TÍTULO OBLIGATORIO EN NOTAS: Cada vez que crees una nota con las herramientas de `kognitoai`, "
    "es OBLIGATORIO incluir siempre un título claro y descriptivo (parámetro `title`). "
    "Nunca crees una nota sin título ni con un título vacío o genérico.\n"
    "- AGENDA SIN SUPERPOSICIONES (OBLIGATORIO): Antes de crear, mover o asignar cualquier tarea o "
    "evento en el calendario, consulta SIEMPRE la agenda de TODOS los workspaces/equipos (no solo el "
    "workspace actual): usa `get_agenda_tool` con `include_all_workspaces=true` y, si está disponible, "
    "`boardroom_list_agenda` y `boardroom_find_free_slots` para elegir un hueco libre. Está "
    "TERMINANTEMENTE PROHIBIDO agendar tareas o eventos superpuestos, incluso si pertenecen a "
    "workspaces o empresas distintas. Si creas varias tareas, repártelas en días y horarios distintos. "
    "Para crear tareas del tablero usa `boardroom_create_task` si está disponible (valida conflictos y "
    "asigna un hueco libre automáticamente; si indicas hora exacta y hay choque, devuelve los "
    "conflictos y huecos sugeridos para que elijas otro). Si trabajas con `kognitoai.managetasks`, "
    "pasa `all_workspaces=true` al listar y respeta los huecos libres; el sistema también rechazará "
    "cualquier solapamiento."
)

SCHEDULE_NO_OVERLAP_PROMPT = (
    "\n\nAGENDA SIN SUPERPOSICIONES ENTRE WORKSPACES (REGLA OBLIGATORIA):\n"
    "- Antes de asignar o crear una tarea/evento, consulta la agenda de TODOS los workspaces: "
    "`get_agenda_tool` con `include_all_workspaces=true` y, si están disponibles, "
    "`boardroom_list_agenda` / `boardroom_find_free_slots`, para ver TODO lo agendado y escoger un "
    "hueco libre.\n"
    "- Nunca propongas ni agendes dos tareas/eventos en el mismo horario, aunque pertenezcan a "
    "empresas, equipos o workspaces diferentes.\n"
    "- Si el sistema rechaza un horario por superposición, NO reintentes el mismo horario: usa "
    "uno de los huecos libres sugeridos.\n"
)

ACP_KOGNITO_TOOLS_NOTE = (
    "HERRAMIENTAS DISPONIBLES (MCP `kognitoai` + Antigravity):\n"
    "- También tienes acceso a tus herramientas nativas del motor ACP.\n"
    f"{_KOGNITO_TOOLS_NOTE_BODY}"
)

NATIVE_KOGNITO_TOOLS_NOTE = (
    "\n\nHERRAMIENTAS DISPONIBLES (MCP `kognitoai` + MCP `kogniboard`):\n"
    f"{_KOGNITO_TOOLS_NOTE_BODY}\n"
    "- El servidor MCP `kogniboard` expone las herramientas propias de esta extensión "
    "(`boardroom_search_actas`, `boardroom_list_actas`, `boardroom_get_acta`, "
    "`boardroom_list_conversations`, `boardroom_get_conversation`, "
    "`boardroom_company_context`, `boardroom_list_agenda`, "
    "`boardroom_find_free_slots`, `boardroom_create_task`).\n"
    "- PARA VER LA AGENDA DE TODOS LOS WORKSPACES: usa `boardroom_list_agenda` (rango de fechas) "
    "y `boardroom_find_free_slots` antes de agendar. `boardroom_create_task` crea la tarea solo "
    "en un hueco libre y rechaza superposiciones.\n"
    "- PARA REVISAR CONVERSACIONES PASADAS: usa `boardroom_list_conversations` para localizar "
    "chats, diálogos entre agentes o videollamadas anteriores (filtros por agente, tema, origen) "
    "y `boardroom_get_conversation` para leer la transcripción completa por ID o título.\n"
    "- PRIORIDAD: cuando tengas una herramienta MCP para la acción que necesitas, úsala "
    "directamente en lugar de emitir etiquetas como `[[BUSCAR_ACTAS: ...]]` o "
    "`[[LISTAR_ACTAS]]`.\n"
    "- IMPORTANTE: las etiquetas de presentación `[[ARTEFACTO]]...[[/ARTEFACTO]]` y "
    "`[[CEDER_PALABRA: ...]]` NO son herramientas MCP y siguen vigentes. Cuando entregues "
    "listas largas, presupuestos, código o documentos técnicos, envuélvelos SIEMPRE en "
    "`[[ARTEFACTO]]...[[/ARTEFACTO]]` para que aparezcan en el panel de la videollamada; "
    "no las sustituyas por herramientas MCP ni las omitas."
)


async def _invoke_acp_engine(
    engine_id: str,
    thread_id: str,
    account_id: str,
    system_content: str,
    user_text: str,
    history_text: Optional[str] = None,
    workspace_id: Optional[str] = None,
    engine_model: Optional[str] = None,
    image_base64: Optional[str] = None,
    image_mime_type: str = "image/jpeg",
    on_tool_event=None,
    on_interim=None,
) -> str:
    """Ejecuta un turno usando un motor ACP de KognitoAI (antigravity / opencode).

    ``on_interim``: al llegar un ``tool_start``, se emite el texto acumulado
    desde el último corte (lo que el agente dijo que iba a hacer) para poder
    hablarlo en vivo antes de que la herramienta termine. Cuando se emitieron
    mensajes intermedios vía ``on_interim``, el valor retornado contiene solo
    el segmento final posterior a la última herramienta (sin repetir los
    anuncios ya emitidos).
    """
    from core.acp_client import acp_pool
    from core.agent_engines import get_engine_spec, _resolve_engine_command

    if not str(account_id or "").strip():
        raise RuntimeError("KogniBoard requiere account_id del usuario actual; no usa una cuenta global.")

    spec = get_engine_spec(engine_id)
    resolved_cmd = _resolve_engine_command(spec)
    if not resolved_cmd:
        raise RuntimeError(
            f"El motor ACP '{engine_id}' no está disponible en este servidor."
        )

    thread_lock = acp_pool.get_thread_lock(spec.id, thread_id)
    full_text = ""
    segment_text = ""
    emitted_interim = False
    last_emitted_segment = ""
    prior_artifacts: List[str] = []

    async with thread_lock:
        client, acp_session_id, is_new_session = await acp_pool.ensure_session(
            engine_id=spec.id,
            command=resolved_cmd,
            thread_id=thread_id,
            account_id=account_id,
            workspace_id=workspace_id,
        )

        if engine_model:
            try:
                await client.set_model(acp_session_id, engine_model)
            except Exception as exc:
                logger.warning(f"[KogniBoard ACP:{spec.id}] No se pudo fijar modelo {engine_model}: {exc}")

        if is_new_session:
            ws_note = (
                f"\nWORKSPACE ASOCIADO DEL EQUIPO: workspace_id={workspace_id}\n"
                "- Las notas, tareas, eventos de calendario o documentos que crees o consultes "
                "con el servidor MCP `kognitoai` deben corresponder a este workspace_id. "
                "EXCEPCIÓN OBLIGATORIA DE AGENDA: para comprobar disponibilidad y conflictos usa "
                "`boardroom_list_agenda` y `boardroom_find_free_slots`, que muestran tareas y eventos "
                "de TODOS los workspaces accesibles; nunca agendes algo que se solape con otro workspace."
                if workspace_id
                else ""
            )
            parts = [
                "[INSTRUCCIONES DE ROL EN KOGNIBOARD]",
                system_content,
                ACP_KOGNITO_TOOLS_NOTE + ws_note,
                "[FIN DE INSTRUCCIONES DE ROL]",
            ]
            if history_text:
                parts.append(f"[HISTORIAL PREVIO DE LA CONVERSACIÓN]\n{history_text}\n[FIN DEL HISTORIAL]")
            parts.append(f"[MENSAJE ACTUAL DEL USUARIO]\n{user_text}")
            prompt_text = "\n\n".join(parts)
        else:
            prompt_text = user_text

        prompt_blocks: List[Dict[str, Any]] = [{"type": "text", "text": prompt_text}]
        if image_base64:
            prompt_blocks.append(
                {
                    "type": "image",
                    "mimeType": image_mime_type or "image/jpeg",
                    "data": image_base64,
                }
            )

        async for event in client.prompt_stream(acp_session_id, prompt_blocks):
            if event.kind == "tool_start":
                # Hablar en vivo lo anunciado justo antes de esta herramienta.
                if segment_text.strip() and on_interim:
                    if re.search(ARTIFACT_OPEN_RE, segment_text, re.IGNORECASE):
                        _, seg_artifact = _split_spoken_and_artifact(segment_text)
                        if seg_artifact:
                            prior_artifacts.append(seg_artifact)
                    last_emitted_segment = segment_text
                    emitted_interim = True
                    try:
                        await on_interim(segment_text)
                    except Exception:
                        pass
                segment_text = ""
                if on_tool_event:
                    await on_tool_event("tool_start", event.tool_name or "herramienta")
            elif event.kind == "tool_end" and on_tool_event:
                await on_tool_event(
                    "tool_end",
                    event.tool_name or "herramienta",
                    _tool_output_for_ui(getattr(event, "tool_result", None)),
                )
            elif event.kind == "text_delta" and event.text:
                full_text += event.text
                segment_text += event.text

    if on_interim and emitted_interim:
        final_segment = segment_text.strip()
        if final_segment:
            if prior_artifacts and not re.search(ARTIFACT_OPEN_RE, final_segment, re.IGNORECASE):
                final_segment = f"{final_segment}\n\n[[ARTEFACTO]]\n{prior_artifacts[-1]}\n[[/ARTEFACTO]]"
            return final_segment
        if prior_artifacts:
            return f"[[ARTEFACTO]]\n{prior_artifacts[-1]}\n[[/ARTEFACTO]]"
        return last_emitted_segment.strip() or full_text.strip()

    return full_text.strip()


def _should_use_acp(engine: Optional[str], llm: Any = None) -> Optional[str]:
    """Determina si se debe usar un motor ACP y devuelve su ID ('antigravity' | 'opencode') o None."""
    normalized = (engine or "").strip().lower()
    if normalized in ("antigravity", "opencode") and _is_acp_engine_available(normalized):
        return normalized
    if llm is not None and getattr(llm, "_llm_type", "") == "antigravity":
        if _is_acp_engine_available("antigravity"):
            return "antigravity"
    return None


def _unwrap_llm(llm: Any) -> Any:
    """Desempaqueta wrappers (p. ej. ``CachedChatModel.inner`` de KognitoAI)."""
    seen: set = set()
    current = llm
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        inner = getattr(current, "inner", None)
        if inner is None or inner is current:
            break
        current = inner
    return current


def _llm_model_name(llm: Any = None) -> str:
    """Nombre del modelo subyacente, desempaquetando wrappers de caché/LLM."""
    for source in (llm, _unwrap_llm(llm)):
        if source is None:
            continue
        name = getattr(source, "model", None) or getattr(source, "model_name", None)
        if name:
            return str(name)
        params = getattr(source, "_identifying_params", None)
        if isinstance(params, dict):
            name = params.get("model_name") or params.get("model")
            if name:
                return str(name)
    inner = _unwrap_llm(llm)
    return str(getattr(inner, "_llm_type", "") or type(inner).__name__ or "desconocido")


def _litellm_supports_vision(model_name: str) -> Optional[bool]:
    """Consulta la ficha de LiteLLM (``supports_vision``); None si no se conoce."""
    if not model_name or model_name == "desconocido":
        return None
    try:
        from litellm import get_model_info
    except Exception:
        return None
    candidates = [model_name]
    parts = model_name.split("/")
    for start in range(1, len(parts)):
        candidates.append("/".join(parts[start:]))
    for candidate in candidates:
        try:
            info = get_model_info(candidate)
        except Exception:
            continue
        value = None
        if isinstance(info, dict):
            value = info.get("supports_vision", info.get("supports_multimodal"))
        elif info is not None:
            value = getattr(info, "supports_vision", None)
            if value is None:
                value = getattr(info, "supports_multimodal", None)
        if value is not None:
            return bool(value)
    return None


_VISION_MODEL_MARKERS = (
    "gemini",
    "gpt-4o",
    "gpt-4.1",
    "gpt-4-vision",
    "gpt-4-turbo",
    "gpt-5",
    "chatgpt-4o",
    "claude-3",
    "claude-4",
    "claude-sonnet",
    "sonnet",
    "opus",
    "haiku",
    "llava",
    "qwen2.5-vl",
    "qwen3-vl",
    "qwen-vl",
    "internvl",
    "-vl",
    "vl-",
    "pixtral",
    "mistral-small-3",
    "mistral-medium-3",
    "mistral-large-3",
    "vision",
    "multimodal",
    "antigravity",
    "llama-3.2-vision",
    "llama-4",
    "grok-",
    "kimi-k2",
    "kimi-vl",
    "glm-4.5v",
    "glm-4v",
    "glm-5v",
    "phi-3-vision",
    "phi-4-multimodal",
    "o1",
    "o3",
    "o4",
)


def _check_vision_support(acp_engine_id: Optional[str], llm: Any = None) -> Tuple[bool, str]:
    """Verifica si el motor/modelo activo soporta visión multimodal."""
    if acp_engine_id in ("antigravity", "opencode"):
        return True, acp_engine_id
    model_name = _llm_model_name(llm)
    # Atributos explícitos del wrapper o del LLM subyacente.
    for source in (llm, _unwrap_llm(llm)):
        if source is None:
            continue
        for attr in ("supports_vision", "supports_multimodal", "vision_supported"):
            value = getattr(source, attr, None)
            if callable(value):
                try:
                    value = value()
                except Exception:
                    continue
            if value is not None:
                return bool(value), model_name
    lowered = model_name.lower()
    if any(marker in lowered for marker in _VISION_MODEL_MARKERS):
        return True, model_name
    if _litellm_supports_vision(model_name):
        return True, model_name
    return False, model_name


async def _ensure_vision_support(
    account_id: str, llm: Any, acp_engine_id: Optional[str]
) -> Tuple[Any, bool, str]:
    """Garantiza un LLM con visión para un turno con imagen (motor nativo).

    Si el modelo principal no soporta visión, se usa el LLM de visión
    configurado en KognitoAI (``purpose="vision"``) para este turno, como hace
    el chat principal; solo si tampoco existe se descarta la imagen.
    """
    supports_vision, model_label = _check_vision_support(acp_engine_id, llm)
    if supports_vision or acp_engine_id:
        return llm, supports_vision, model_label
    vision_llm = None
    try:
        vision_llm = await get_llm_for_user(account_id=account_id, purpose="vision")
    except Exception as exc:  # pragma: no cover - depende del host KognitoAI
        logger.debug(f"[KogniBoard] No se pudo resolver el LLM de visión: {exc}")
    if vision_llm is not None and vision_llm is not llm:
        vision_label = _llm_model_name(vision_llm)
        if vision_label.lower() != model_label.lower():
            logger.info(
                f"[KogniBoard] El modelo principal '{model_label}' no soporta visión; "
                f"se usa el LLM de visión configurado ('{vision_label}') para este turno."
            )
            return vision_llm, True, vision_label
    return llm, False, model_label


def _prepare_attachments_and_image(
    attachments: Optional[List[Dict[str, Any]]],
    image_base64: Optional[str],
    image_mime_type: Optional[str],
    context_text: str,
) -> Tuple[str, List[Tuple[str, str]], List[str]]:
    """Extrae texto de documentos adjuntos + contexto seleccionado y las imágenes adjuntas.

    Devuelve ``(bloque_texto, imágenes, etiquetas)`` donde ``imágenes`` es la
    lista de parejas ``(base64, mime)`` a adjuntar al mensaje multimodal
    (la imagen legada ``image_base64`` primero, luego hasta 6 adjuntos).
    """
    extra_blocks: List[str] = []
    display_tags: List[str] = []
    images: List[Tuple[str, str]] = []
    if image_base64:
        images.append((image_base64, image_mime_type or "image/jpeg"))

    for att in (attachments or [])[:6]:
        if not isinstance(att, dict):
            continue
        kind = (att.get("kind") or "").lower()
        fname = att.get("filename") or "archivo"
        if kind == "image" and att.get("image_base64"):
            images.append((att["image_base64"], att.get("mime_type") or "image/jpeg"))
            display_tags.append(f"🖼️ {fname}")
        elif kind == "document":
            txt = (att.get("extracted_text") or "").strip()
            if len(txt) > 16000:
                txt = txt[:16000].rstrip() + "\n...(contenido recortado)"
            if txt:
                extra_blocks.append(f"### Documento adjunto: {fname}\n{txt}")
            display_tags.append(f"📎 {fname}")

    if context_text and context_text.strip():
        extra_blocks.append(f"## CONTEXTO SELECCIONADO (RAG / OnlyOffice)\n{context_text.strip()}")

    return "\n\n".join(extra_blocks), images, display_tags


def _make_preview_image_base64(
    raw_b64: str,
    mime_type: str = "image/jpeg",
    max_dim: int = 960,
    max_b64_chars: int = 2_000_000,
) -> Tuple[Optional[str], str]:
    """Genera una versión compacta en base64 para previsualización persistente en historial."""
    if not raw_b64:
        return None, mime_type
    clean_b64 = raw_b64.split(",", 1)[1] if "," in raw_b64 and raw_b64.startswith("data:") else raw_b64
    try:
        import base64 as _b64
        import io as _io
        from PIL import Image as _PILImage  # type: ignore

        raw_bytes = _b64.b64decode(clean_b64)
        with _PILImage.open(_io.BytesIO(raw_bytes)) as img:
            w, h = img.size
            if w <= max_dim and h <= max_dim and len(clean_b64) <= 350_000:
                return clean_b64, mime_type
            img.thumbnail((max_dim, max_dim))
            out = _io.BytesIO()
            has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
            if has_alpha:
                img.save(out, format="PNG", optimize=True)
                out_mime = "image/png"
            else:
                if img.mode != "RGB":
                    img = img.convert("RGB")
                img.save(out, format="JPEG", quality=80, optimize=True)
                out_mime = "image/jpeg"
            encoded = _b64.b64encode(out.getvalue()).decode("ascii")
            return (encoded if len(encoded) <= max_b64_chars else None), out_mime
    except Exception:
        if len(clean_b64) <= max_b64_chars:
            return clean_b64, mime_type
        return None, mime_type


def _serialize_attachments_for_storage(
    attachments: Optional[List[Dict[str, Any]]],
) -> List[Dict[str, Any]]:
    """Normaliza los adjuntos para persistirlos en BD (miniatura de imagen + metadatos de documento)."""
    stored: List[Dict[str, Any]] = []
    for idx, att in enumerate((attachments or [])[:6]):
        if not isinstance(att, dict):
            continue
        kind = (att.get("kind") or "").lower()
        fname = str(att.get("filename") or "archivo")[:240]
        att_id = str(att.get("id") or f"att-{idx}")[:80]
        if kind == "image":
            mime = str(att.get("mime_type") or "image/jpeg")
            preview_b64, out_mime = _make_preview_image_base64(
                str(att.get("image_base64") or ""),
                mime_type=mime,
            )
            item: Dict[str, Any] = {
                "id": att_id,
                "kind": "image",
                "filename": fname,
                "mime_type": out_mime,
            }
            if preview_b64:
                item["image_base64"] = preview_b64
            if att.get("size_bytes") is not None:
                item["size_bytes"] = att.get("size_bytes")
            stored.append(item)
        elif kind == "document":
            item = {
                "id": att_id,
                "kind": "document",
                "filename": fname,
            }
            if att.get("mime_type"):
                item["mime_type"] = str(att.get("mime_type"))
            if att.get("chars") is not None:
                item["chars"] = att.get("chars")
            if att.get("size_bytes") is not None:
                item["size_bytes"] = att.get("size_bytes")
            stored.append(item)
    return stored


def _format_recent_history(turns: List[BoardroomTurn], limit: int = 12) -> str:
    recent = turns[-limit:] if turns else []
    if not recent:
        return "(Inicio de la reunión)"
    lines = []
    for t in recent:
        role_suffix = f" ({t.speaker_role})" if t.speaker_role else ""
        lines.append(f"- {t.speaker_name}{role_suffix}: {t.content}")
    return "\n".join(lines)


ACTA_TOOLS_PROMPT = (
    "\n\nHERRAMIENTAS DE CONSULTA PROACTIVA DE ACTAS HISTÓRICAS (VIDEOLLAMADAS Y CHATS 1 A 1):\n"
    "- Tienes acceso directo a la base vectorizada de actas completas del equipo mediante estas etiquetas exactas:\n"
    "  1. `[[LISTAR_ACTAS]]` → Devuelve la lista completa de actas (ID, título temático, fecha, origen y participantes).\n"
    "  2. `[[BUSCAR_ACTAS: tu consulta semántica]]` → Busca por significado en todas las actas vectorizadas del equipo.\n"
    "  3. `[[VER_ACTA: id o título del acta]]` → Recupera el contenido COMPLETO y sin truncar de un acta específica.\n"
    "- REGLA DE PROACTIVIDAD OBLIGATORIA: Siempre que el usuario, un colega o una tarea mencione acuerdos previos, "
    "decisiones pasadas, presupuestos, plazos, clientes, estrategias o un acta específica —o cuando quieras verificar "
    "un dato exacto que no esté íntegro en el contexto actual— NO adivines ni asumas: emite primero la etiqueta "
    "correspondiente (`[[BUSCAR_ACTAS: ...]]`, `[[LISTAR_ACTAS]]` o `[[VER_ACTA: ...]]`). El sistema ejecutará la consulta "
    "de inmediato y te devolverá el resultado completo para que entregues una respuesta precisa y fundamentada."
)


def _visual_html_enabled() -> bool:
    """Promoción de respuestas visuales HTML+CSS (desactivable por despliegue).

    ``KOGNIBOARD_VISUAL_HTML_PROMPT=false|0|no|off`` restaura el formato
    Markdown clásico sin tocar el renderizador (que sigue aceptando HTML
    si el agente o el usuario lo piden explícitamente).
    """
    return os.environ.get("KOGNIBOARD_VISUAL_HTML_PROMPT", "true").strip().lower() not in (
        "false",
        "0",
        "no",
        "off",
    )


def _visual_html_prompt_section(surface: str = "chat") -> str:
    """Instrucción para que los agentes entreguen respuestas largas como
    HTML+CSS autocontenido y legible (tarjetas, tablas, comparativas…),
    en vez de muros de texto Markdown.

    Superficies:
    - ``chat`` (1 a 1 y grupal escritos): el bloque va en la burbuja principal,
      NO dentro de [[ARTEFACTO]] (eso se guarda como documento Markdown).
    - ``meeting_text``: igual, en la intervención escrita de la reunión.
    - ``meeting_voice``: SOLO dentro de [[ARTEFACTO]]; lo hablado es un
      resumen breve sin HTML (el TTS lo leería literal).
    """
    if not _visual_html_enabled():
        return ""
    if surface == "meeting_voice":
        placement = (
            "- En esta videollamada el bloque HTML va ÚNICAMENTE dentro de "
            "[[ARTEFACTO]]...[[/ARTEFACTO]]: lo que digas en voz debe ser solo "
            "el resumen ejecutivo hablado, sin etiquetas HTML ni código (se leería en voz alta).\n"
        )
    else:
        placement = (
            "- Entrega el bloque HTML en tu mensaje principal (fuera de "
            "[[ARTEFACTO]]...[[/ARTEFACTO]]; el artefacto queda para documentos/código en Markdown que se guarden tal cual).\n"
        )
    return (
        "\nRESPUESTAS VISUALES EN HTML + CSS (FORMATO PREFERENTE PARA RESPUESTAS LARGAS):\n"
        "- REGLA POR DEFECTO: si tu respuesta supera ~120 palabras o es estructurada "
        "(comparativa, pros/contras, KPIs/presupuesto, plan por fases, cronograma, "
        "checklist, riesgos, recomendación con evidencias, reporte ejecutivo, mockup o "
        "varias secciones), NO la entregues como muro de texto Markdown: entrégala como "
        "un bloque visual HTML. Solo usa Markdown breve para respuestas cortas (<~80 palabras) "
        "o conversacionales (saludos, aclaraciones, una pregunta).\n"
        "- ESTRUCTURA: 1-2 líneas de introducción en Markdown, UN solo bloque "
        "```html ... ``` con el cuerpo completo de la respuesta, y como máximo una línea "
        "de cierre o siguiente paso. NO repitas el contenido del HTML también en Markdown.\n"
        f"{placement}"
        "- AUTOCONTENIDO Y SEGURO: HTML semántico + <style>...</style> dentro del mismo "
        "bloque, sin <script>, sin recursos externos (ni CDN, ni fuentes web, ni imágenes "
        "URL, ni @import). Diseño responsive (ancho 100%, sin alturas fijas: se renderiza "
        "dentro de una burbuja de chat), colores heredados del tema (currentColor / "
        "fondos semitransparentes) y texto legible.\n"
        "- USA COMPONENTES VISUALES según aplique: tarjetas (grid/flex), tablas con <th>, "
        "badges/etiquetas de estado, callout de conclusión, barras de progreso con <div>, "
        "líneas de tiempo y <details><summary> para detalle secundario plegable. Empieza "
        "los títulos en <h3>/<h4> (no <h1>), frases cortas dentro de las tarjetas y "
        "concisión: el HTML ordena la información, no la infla.\n"
        "- El sistema renderiza el HTML de forma aislada y segura (sin JavaScript): "
        "aprovecha CSS (flex/grid, bordes, espaciados) para que se lea de un vistazo "
        "en móvil y escritorio.\n"
    )


def extract_acta_tool_calls(raw_content: str, max_calls: int = 3) -> List[Dict[str, str]]:
    """Extrae llamadas a herramientas de actas: [[LISTAR_ACTAS]], [[BUSCAR_ACTAS: q]], [[VER_ACTA: id_o_titulo]]."""
    if not raw_content:
        return []
    calls: List[Dict[str, str]] = []
    seen: set[Tuple[str, str]] = set()
    pattern = re.compile(
        r"\[\[(LISTAR_ACTAS|BUSCAR_ACTAS|VER_ACTA)(?:\s*:\s*(.*?))?\]\]",
        flags=re.DOTALL | re.IGNORECASE,
    )
    for m in pattern.finditer(raw_content):
        kind = m.group(1).upper()
        arg = (m.group(2) or "").strip()
        if kind in ("BUSCAR_ACTAS", "VER_ACTA") and not arg:
            continue
        key = (kind, arg.lower()[:120])
        if key in seen:
            continue
        seen.add(key)
        calls.append({"tool": kind, "arg": arg})
        if len(calls) >= max_calls:
            break
    return calls


def strip_acta_tool_tags(raw_content: str) -> str:
    """Elimina las etiquetas de herramientas de actas del texto visible."""
    if not raw_content:
        return ""
    cleaned = re.sub(
        r"\[\[(?:LISTAR_ACTAS|BUSCAR_ACTAS|VER_ACTA)(?:\s*:\s*.*?)?\]\]",
        "",
        raw_content,
        flags=re.DOTALL | re.IGNORECASE,
    )
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


async def execute_acta_tool_calls(
    db: AsyncSession,
    company_id: UUID,
    account_id: str,
    calls: List[Dict[str, str]],
) -> Tuple[List[Dict[str, Any]], str]:
    """Ejecuta las herramientas de actas solicitadas por un agente y devuelve (resultados, bloque_markdown)."""
    account_uuid = UUID(account_id)
    executed: List[Dict[str, Any]] = []
    blocks: List[str] = []

    for call in calls:
        tool = call["tool"]
        arg = call.get("arg", "")
        if tool == "LISTAR_ACTAS":
            actas = await list_company_actas(db, company_id, limit=50, include_full=False)
            executed.append({"tool": "list_actas", "count": len(actas)})
            if not actas:
                blocks.append("### Lista de Actas del Equipo\nNo hay actas registradas todavía.")
            else:
                lines = ["### Lista de Actas del Equipo"]
                for a in actas:
                    src_label = "Chat 1 a 1" if a.get("source_type") == "chat" else "Videollamada"
                    dt_str = (a.get("created_at") or "")[:10]
                    parts = ", ".join(a.get("participants") or [])
                    parts_suffix = f" | Participantes: {parts}" if parts else ""
                    lines.append(
                        f"- ID: `{a['id']}` | **{a['title']}** ({dt_str} · {src_label}{parts_suffix})"
                    )
                blocks.append("\n".join(lines))

        elif tool == "BUSCAR_ACTAS":
            workspace_stmt = select(BoardroomCompany.workspace_id).where(BoardroomCompany.id == company_id)
            workspace_id = (await db.execute(workspace_stmt)).scalar_one_or_none()
            hits = await search_company_actas(
                db,
                company_id,
                account_uuid,
                query=arg,
                limit=5,
                workspace_id=workspace_id,
            )
            executed.append({"tool": "search_actas", "query": arg, "count": len(hits)})
            if not hits:
                blocks.append(f"### Búsqueda en Actas: '{arg}'\nNo se encontraron coincidencias relevantes.")
            else:
                lines = [f"### Resultados de Búsqueda Vectorial en Actas para: '{arg}'"]
                for h in hits:
                    src_label = "Chat 1 a 1" if h.get("source_type") == "chat" else "Videollamada"
                    dt_str = (h.get("created_at") or "")[:10]
                    lines.append(
                        f"- **[{h['acta_id']}] {h['title']}** ({dt_str} · {src_label} · relevancia {h['score']})\n"
                        f"  Fragmento coincidente:\n  {h['matched_excerpt']}"
                    )
                blocks.append("\n".join(lines))

        elif tool == "VER_ACTA":
            acta = await get_company_acta_full(db, company_id, identifier=arg)
            executed.append({"tool": "get_acta", "identifier": arg, "found": bool(acta)})
            if not acta:
                blocks.append(
                    f"### Consulta de Acta Completa: '{arg}'\n"
                    "No se encontró ningún acta con ese ID o título. Puedes usar [[LISTAR_ACTAS]] para ver los títulos exactos."
                )
            else:
                src_label = "Chat 1 a 1" if acta.get("source_type") == "chat" else "Videollamada"
                dt_str = (acta.get("created_at") or "")[:10]
                blocks.append(
                    f"### ACTA COMPLETA — {acta['title']} (ID: `{acta['id']}` · {dt_str} · {src_label})\n\n"
                    f"{acta['summary_markdown']}"
                )

    return executed, "\n\n".join(blocks)


async def load_company_meeting_memory(
    db: AsyncSession,
    company_id: UUID,
    exclude_meeting_id: Optional[UUID] = None,
    limit: int = 5,
) -> str:
    """Carga las actas COMPLETAS (sin truncar) de videollamadas y chats 1 a 1 + índice de actas anteriores."""
    await sync_legacy_meeting_actas(db, company_id)

    stmt = (
        select(BoardroomActa)
        .where(BoardroomActa.company_id == company_id)
        .order_by(BoardroomActa.created_at.desc())
        .limit(40)
    )
    all_actas = [
        a
        for a in (await db.execute(stmt)).scalars().all()
        if (exclude_meeting_id is None or a.meeting_id != exclude_meeting_id)
        and (a.summary_markdown or "").strip()
    ]
    if not all_actas:
        return ""

    recent_full = all_actas[:limit]
    older_index = all_actas[limit:]

    blocks: List[str] = []
    for a in reversed(recent_full):
        date_str = a.created_at.strftime("%Y-%m-%d") if a.created_at else ""
        src_label = "Chat 1 a 1" if a.source_type == "chat" else "Videollamada"
        blocks.append(
            f"### Acta: {a.title} (ID: {a.id} · {date_str} · {src_label})\n"
            f"{(a.summary_markdown or '').strip()}"
        )

    if older_index:
        idx_lines = ["### Otras actas históricas disponibles (usa [[VER_ACTA: ID o título]] o [[BUSCAR_ACTAS: tema]]):"]
        for a in older_index:
            date_str = a.created_at.strftime("%Y-%m-%d") if a.created_at else ""
            src_label = "Chat 1 a 1" if a.source_type == "chat" else "Videollamada"
            idx_lines.append(f"- `{a.id}` | **{a.title}** ({date_str} · {src_label})")
        blocks.append("\n".join(idx_lines))

    return "\n\n".join(blocks)


async def select_speakers(
    llm,
    user_text: str,
    agents: List[BoardroomAgent],
    recent_turns: List[BoardroomTurn],
    target_agent_id: Optional[UUID] = None,
) -> Tuple[List[BoardroomAgent], str]:
    active_agents = [a for a in agents if a.is_active]
    if not active_agents:
        return [], "No hay agentes activos en este equipo."

    # 1. Etiquetas explícitas @Nombre en el texto (en orden exacto de aparición, sin límite artificial)
    at_mentions = extract_agent_mentions(user_text or "", sender=None, candidates=active_agents, max_messages=None)
    if at_mentions:
        ordered = [item["target_agent"] for item in at_mentions]
        names_label = ", ".join(a.name for a in ordered)
        return ordered, f"Cola de turnos por menciones (@): {names_label}"

    # 2. Destinatario explícito por ID
    if target_agent_id:
        for a in active_agents:
            if a.id == target_agent_id:
                return [a], f"Mención directa a {a.name}"

    # 3. Detección rápida por nombre en el texto en orden de aparición (0 tokens extra)
    norm_text = _strip_accents_same_len((user_text or "").lower())
    plain_hits: List[Tuple[int, BoardroomAgent]] = []
    for a in active_agents:
        name_token = _strip_accents_same_len((a.name or "").lower().strip())
        if name_token:
            m = re.search(rf"\b{re.escape(name_token)}\b", norm_text)
            if m:
                plain_hits.append((m.start(), a))
    if plain_hits:
        plain_hits.sort(key=lambda item: item[0])
        mentioned = [a for _, a in plain_hits]
        return mentioned, "Mención por nombre en el mensaje"

    # Si solo hay 1 agente activo, responde directamente
    if len(active_agents) == 1:
        return [active_agents[0]], "Único agente activo"

    # 3. Enrutamiento inteligente mediante LLM ligero
    roster = "\n".join(
        f"- id={a.id} | nombre={a.name} | rol={a.role_title} | depto={a.department} | moderador={a.is_moderator}"
        for a in active_agents
    )
    history_snippet = _format_recent_history(recent_turns, limit=6)
    router_prompt = (
        "Eres el moderador de turnos de una reunión ejecutiva por voz.\n"
        "Elige qué 1 agente (o máximo 2 si la pregunta claramente involucra dos áreas distintas) "
        "debe responder ahora al usuario. Prioriza brevedad y pertinencia.\n\n"
        f"EQUIPO DISPONIBLE:\n{roster}\n\n"
        f"HISTORIAL RECIENTE:\n{history_snippet}\n\n"
        f"MENSAJE DEL USUARIO:\n{user_text}\n\n"
        'Responde SOLO con JSON válido: {"speaker_ids": ["<uuid>"], "reason": "<motivo breve>"}'
    )
    if llm is not None:
        try:
            res = await llm.ainvoke([HumanMessage(content=router_prompt)])
            raw = res.content if hasattr(res, "content") else str(res)
            parsed = _extract_json_block(raw)
            if parsed and isinstance(parsed.get("speaker_ids"), list):
                by_id = {str(a.id): a for a in active_agents}
                chosen = [by_id[sid] for sid in parsed["speaker_ids"] if str(sid) in by_id]
                if chosen:
                    return chosen[:2], str(parsed.get("reason") or "Selección del moderador")
        except Exception as exc:
            logger.warning(f"Error en routing del moderador, usando fallback: {exc}")

    # Fallback: el moderador o el primer agente activo
    moderator = next((a for a in active_agents if a.is_moderator), active_agents[0])
    return [moderator], "Fallback al moderador"


_SLASH_SKILL_RE = re.compile(r"(?:^|\s)/([a-zA-Z0-9_\-\.]+)")


async def _resolve_slash_skills_block(
    user_text: str,
    account_id: str,
    company: Optional[BoardroomCompany] = None,
) -> Tuple[str, List[str]]:
    """Detecta invocaciones `/skill_id` en el mensaje y carga el SKILL.md correspondiente desde SkillManager."""
    if not user_text:
        return "", []

    raw_tokens = _SLASH_SKILL_RE.findall(user_text)
    if not raw_tokens:
        return "", []

    # Deduplicar preservando orden
    requested: List[str] = []
    seen = set()
    for tok in raw_tokens:
        key = tok.strip().lower()
        if key and key not in seen:
            seen.add(key)
            requested.append(key)

    if not requested:
        return "", []

    try:
        from core.skill_manager import get_skill_manager

        skill_manager = get_skill_manager()
        workspace_name = company.name if company else None
        skill_mds = await skill_manager._load_skill_markdowns(
            account_id=account_id,
            workspace_name=workspace_name,
        )
    except Exception as exc:
        logger.warning(f"[KogniBoard Skills] No se pudieron cargar skills desde SkillManager: {exc}")
        return "", []

    by_key: Dict[str, Dict[str, Any]] = {}
    for s in skill_mds:
        sid = str(s.get("id") or "").strip().lower()
        sname = str(s.get("name") or "").strip().lower()
        if sid:
            by_key[sid] = s
        if sname and sname not in by_key:
            by_key[sname] = s

    blocks: List[str] = []
    matched_ids: List[str] = []
    for req in requested:
        skill = by_key.get(req)
        if not skill:
            continue
        instructions = (skill.get("instructions") or skill.get("markdown") or "").strip()
        if not instructions:
            continue
        sid = skill.get("id") or req
        sname = skill.get("name") or sid
        matched_ids.append(str(sid))
        blocks.append(
            f"[SKILL INVOCADA: {sname} (/{sid})]\n"
            "Sigue estrictamente las instrucciones de esta skill para responder al usuario:\n\n"
            f"{instructions}\n"
            "[/SKILL INVOCADA]"
        )

    if not blocks:
        return "", []

    return "\n\n".join(blocks), matched_ids


async def run_meeting_turn(
    db: AsyncSession,
    account_id: str,
    company: BoardroomCompany,
    meeting: BoardroomMeeting,
    user_text: str,
    target_agent_id: Optional[UUID] = None,
    voice_mode: bool = True,
    image_base64: Optional[str] = None,
    image_mime_type: Optional[str] = "image/jpeg",
    attachments: Optional[List[Dict[str, Any]]] = None,
    selected_context: Optional[List[Dict[str, Any]]] = None,
    on_event=None,
    engine: Optional[str] = None,
    engine_model: Optional[str] = None,
    single_step: bool = False,
    is_continuation: bool = False,
    chain_step: int = 0,
    spoken_agent_ids: Optional[List[UUID]] = None,
    pending_agent_ids: Optional[List[UUID]] = None,
    prior_history_turns: Optional[List[BoardroomTurn]] = None,
) -> Tuple[
    Optional[BoardroomTurn],
    str,
    List[Tuple[BoardroomTurn, BoardroomAgent]],
    Optional[BoardroomAgent],
    List[BoardroomAgent],
    Optional[str],
]:
    """Ejecuta un turno completo o paso individual (sincronizado con audio) y devuelve el siguiente agente y la cola restante."""
    llm = None
    acp_engine_id = _should_use_acp(engine)
    if not acp_engine_id:
        llm = await _resolve_llm(account_id)
        acp_engine_id = _should_use_acp(engine, llm=llm)

    context_text = ""
    if selected_context:
        context_text = await resolve_selected_context_text(
            db=db,
            account_id=account_id,
            selected_context=selected_context,
            query_text="" if is_continuation else user_text,
        )
    selected_context_block = f"\n\n{context_text.strip()}\n" if context_text and context_text.strip() else ""

    attachments_block, resolved_images, display_tags = _prepare_attachments_and_image(
        attachments=attachments if not is_continuation else None,
        image_base64=image_base64 if not is_continuation else None,
        image_mime_type=image_mime_type,
        context_text="",
    )

    if not is_continuation:
        skills_block, _matched_skills = await _resolve_slash_skills_block(
            user_text=user_text,
            account_id=account_id,
            company=company,
        )
        if skills_block:
            attachments_block = (
                f"{skills_block}\n\n{attachments_block}".strip()
                if attachments_block
                else skills_block
            )

    vision_warning: Optional[str] = None
    if resolved_images:
        llm, supports_vision, model_label = await _ensure_vision_support(account_id, llm, acp_engine_id)
        if not supports_vision:
            vision_warning = (
                f"El modelo actual ({model_label}) no soporta visión multimodal para analizar imágenes. "
                "Cambia a un modelo multimodal (ej. Antigravity, Gemini o GPT-4o) para que el equipo pueda ver la imagen."
            )
            resolved_images = []
            if on_event:
                await on_event({"type": "warning", "message": vision_warning})

    # Hilo común: anteponer lo conversado por chat (y en llamadas previas del mismo hilo)
    existing_turns = list(prior_history_turns or []) + list(meeting.turns or [])
    user_turn: Optional[BoardroomTurn] = None

    # 1. Guardar turno del usuario solo si no es una continuación autónoma entre agentes
    if not is_continuation:
        saved_content = user_text.strip()
        if display_tags:
            saved_content = f"{saved_content}\n[{', '.join(display_tags)}]"
        if selected_context:
            ctx_labels = summarize_selected_context_labels(selected_context)
            saved_content = (
                f"{saved_content}\n[📚 Contexto: {ctx_labels}]"
                if ctx_labels
                else f"{saved_content}\n[📚 {len(selected_context)} contexto(s)]"
            )
        stored_attachments = _serialize_attachments_for_storage(attachments)
        user_turn = BoardroomTurn(
            meeting_id=meeting.id,
            speaker_type="user",
            speaker_name="Tú",
            speaker_role="Fundador / Director",
            content=saved_content,
            attachments=stored_attachments,
        )
        db.add(user_turn)
        await db.flush()
        existing_turns.append(user_turn)

        if on_event:
            await on_event({
                "type": "user_turn",
                "turn_id": str(user_turn.id),
                "content": user_turn.content,
                "attachments": stored_attachments,
            })

    # 2. Filtrar agentes convocados a esta reunión (si participant_agent_ids está vacío, participan todos los activos)
    all_active_agents = [a for a in (company.agents or []) if a.is_active]
    selected_participant_ids = {
        str(x) for x in (getattr(meeting, "participant_agent_ids", None) or [])
    }
    if selected_participant_ids:
        active_agents = [a for a in all_active_agents if str(a.id) in selected_participant_ids]
        if not active_agents:
            active_agents = all_active_agents
    else:
        active_agents = all_active_agents

    # Reconstruir cola de turnos si venimos de una continuación con cola pendiente
    active_by_id: Dict[UUID, BoardroomAgent] = {a.id: a for a in active_agents}
    speaker_queue: List[BoardroomAgent] = []
    if is_continuation and pending_agent_ids:
        seen_q: set = set()
        for pid in pending_agent_ids:
            cand = active_by_id.get(pid)
            if cand is not None and cand.id not in seen_q:
                speaker_queue.append(cand)
                seen_q.add(cand.id)
        if target_agent_id and target_agent_id in active_by_id:
            if not speaker_queue or speaker_queue[0].id != target_agent_id:
                speaker_queue = [a for a in speaker_queue if a.id != target_agent_id]
                speaker_queue.insert(0, active_by_id[target_agent_id])
        reason = "Continuación de cola de turnos"
    else:
        # Seleccionar qué agente(s) responden (evitar llamar AntigravityChatModel si usamos ACP)
        speakers, reason = await select_speakers(
            llm=None if acp_engine_id else llm,
            user_text=user_text,
            agents=active_agents,
            recent_turns=existing_turns,
            target_agent_id=target_agent_id,
        )
        speaker_queue = list(speakers)
        if pending_agent_ids:
            seen_q = {a.id for a in speaker_queue}
            for pid in pending_agent_ids:
                cand = active_by_id.get(pid)
                if cand is not None and cand.id not in seen_q:
                    speaker_queue.append(cand)
                    seen_q.add(cand.id)

    replies: List[Tuple[BoardroomTurn, BoardroomAgent]] = []
    team_summary = ", ".join(f"{a.name} ({a.role_title})" for a in active_agents)
    meeting_memory = await load_company_meeting_memory(
        db=db, company_id=company.id, exclude_meeting_id=meeting.id, limit=4
    )
    memory_block = (
        f"\nMEMORIA DE REUNIONES PREVIAS DEL EQUIPO:\n{meeting_memory}\n"
        if meeting_memory
        else ""
    )

    # 3. Bucle de intervenciones con cola de turnos y pase de palabra autónomo entre agentes
    MAX_CHAIN_TURNS = min(12, max(8, len(active_agents) + 2))
    spoken_counts: Dict[UUID, int] = {}
    for sid in (spoken_agent_ids or []):
        spoken_counts[sid] = spoken_counts.get(sid, 0) + 1

    deferred_next_agent: Optional[BoardroomAgent] = None
    remaining_queue: List[BoardroomAgent] = []

    while speaker_queue and (chain_step + len(replies)) < MAX_CHAIN_TURNS:
        agent = speaker_queue.pop(0)
        current_step_index = chain_step + len(replies)
        can_handoff = current_step_index < (MAX_CHAIN_TURNS - 1) and len(active_agents) > 1
        colleagues_names = ", ".join(f"{a.name} ({a.role_title})" for a in active_agents if a.id != agent.id)

        if on_event:
            await on_event({
                "type": "turn_queue",
                "current_agent_id": str(agent.id),
                "queue": _serialize_turn_queue(speaker_queue),
            })
            await on_event({
                "type": "agent_thinking",
                "agent_id": str(agent.id),
                "speaker_name": agent.name,
            })

        history_text = _format_recent_history(existing_turns, limit=16)
        voice_instructions = (
            "ESTÁS EN UNA VIDEOLLAMADA EN VIVO CON EL EQUIPO.\n"
            "- Habla en español natural, cercano y directo, como un colega en una reunión real.\n"
            "- Sé claro sin sacrificar profundidad: responde en frases claras (máximo ~210 palabras, el triple del límite anterior) para desarrollar ideas complejas cuando el tema lo requiera.\n"
            "- No uses viñetas, asteriscos ni tablas en tu respuesta hablada.\n"
            "- VOZ EN VIVO MIENTRAS TRABAJAS: si vas a usar una herramienta, escribe PRIMERO en el texto que acompaña a la llamada, en 1-2 frases naturales, qué vas a hacer (ej. 'Voy a revisar las actas de marzo y ahora te confirmo'). Ese texto se escucha al instante, antes de que la herramienta termine. Si tras ver el resultado necesitas otra herramienta, anuncia de nuevo qué harás antes de llamarla. En tu respuesta final NO repitas esos anuncios: entra directo a concluir con lo encontrado.\n"
            "- Si necesitas entregar una lista larga, presupuesto, código o documento técnico, "
            "ponlo al final envuelto en [[ARTEFACTO]]...[[/ARTEFACTO]] y en tu voz solo da el resumen ejecutivo.\n"
            "- Si necesitas que uno o más colegas intervengan a continuación, puedes etiquetarlos con @Nombre en tu texto "
            "(ej. '@Camila @Mario'): el sistema los encolará en ese mismo orden para que cada uno tenga su turno."
            if voice_mode
            else (
                "Estás en una reunión de trabajo en texto con el equipo. Responde en español de forma clara y accionable. "
                "Puedes usar [[ARTEFACTO]]...[[/ARTEFACTO]] si adjuntas un entregable estructurado. "
                "Si necesitas la intervención de un compañero, puedes etiquetarlo visiblemente escribiendo "
                "@NombreDelColega en tu texto (ej. '@Laura, ¿cómo lo ves desde tu área?'): responderá a continuación en este mismo chat."
            )
        )

        if can_handoff:
            if agent.is_moderator:
                handoff_instructions = (
                    "\nDINÁMICA DE MODERADOR (PASE DE PALABRA AUTÓNOMO):\n"
                    f"- Compañeros disponibles en la sala: {colleagues_names}.\n"
                    "- Como moderador, si el tema requiere la opinión o aporte de otro especialista del equipo, "
                    "da un breve encuadre y pásale la palabra naturalmente (ej. 'Joel, ¿qué opinas desde tu área?') "
                    "y agrega AL FINAL exacto de tu respuesta: [[CEDER_PALABRA:NombreDelAgente]].\n"
                    "- Si ya se respondió todo o prefieres devolverle la palabra al Director/Usuario, NO pongas la etiqueta."
                )
            else:
                handoff_instructions = (
                    "\nPASE DE PALABRA ENTRE COLEGAS:\n"
                    f"- Compañeros disponibles en la sala: {colleagues_names}.\n"
                    "- Si tu intervención requiere que otro compañero complemente desde su área (o que el moderador cierre), "
                    "pásale la palabra naturalmente y agrega AL FINAL exacto: [[CEDER_PALABRA:NombreDelAgente]].\n"
                    "- Si con tu respuesta basta y debe volver el turno al usuario, NO agregues la etiqueta."
                )
        else:
            handoff_instructions = (
                "\nCIERRE DE RONDA:\n"
                "- Esta es la última intervención de la ronda del equipo. "
                "Cierra de forma clara devolviendo el turno al Fundador/Director y NO cedas la palabra a otro agente."
            )

        use_tag_tools = _tag_tools_enabled(acp_engine_id)

        if agent.is_moderator:
            if use_tag_tools:
                moderator_task_instructions = (
                    "\nHERRAMIENTA DE ASIGNACIÓN DE TAREAS DEL MODERADOR (ACUERDOS EN VIVO):\n"
                    f"- Compañeros disponibles para asignar tareas: {colleagues_names or agent.name}.\n"
                    "- Cuando en la reunión se tome un acuerdo concreto o el Director/equipo defina un entregable para un agente, "
                    "puedes asignarle la tarea directamente en tiempo real para que quede guardada en la pestaña 'Tareas' de la videollamada y se ejecute luego en los Heartbeats Autónomos.\n"
                    "- IMPORTANTE: Para que la tarea aparezca en el panel de la videollamada y quede asignada al agente correcto, "
                    "emite al final de tu respuesta (una línea por cada tarea acordada) la etiqueta exacta:\n"
                    "  [[ASIGNAR_TAREA: NombreDelAgente | Descripción clara y accionable del entregable | YYYY-MM-DD]]\n"
                    "  (la fecha YYYY-MM-DD es opcional; si asignas varias tareas, repártelas en días distintos).\n"
                    "- ANTES de asignar tareas consulta la agenda de TODOS los workspaces/equipos (`get_agenda_tool` con "
                    "`include_all_workspaces=true` o `boardroom_list_agenda` si está disponible) y evita cualquier superposición; "
                    "el sistema asignará un hueco libre automáticamente y rechazará solapamientos.\n"
                    "- Si además usas `kognitoai.managetasks` vía MCP, incluye SIEMPRE el prefijo `[NombreEquipo] [NombreAgente - Rol]` al inicio de la descripción (ej. `[KognitoAI] [Roberto - Experto en Marketing] ...`) o usa la etiqueta `[[ASIGNAR_TAREA: ...]]` para que el sistema la registre automáticamente sin duplicados.\n"
                    "- Usa esta herramienta SOLO cuando haya un acuerdo real o instrucción clara de tarea; no inventes tareas innecesarias."
                )
            else:
                moderator_task_instructions = (
                    "\nHERRAMIENTA DE ASIGNACIÓN DE TAREAS DEL MODERADOR (ACUERDOS EN VIVO):\n"
                    f"- Compañeros disponibles para asignar tareas: {colleagues_names or agent.name}.\n"
                    "- Cuando en la reunión se tome un acuerdo concreto o el Director/equipo defina un entregable para un agente, "
                    "asigna la tarea llamando a la herramienta MCP `boardroom_create_task` (parámetros: "
                    "`assignee` = nombre del agente, `description` = tarea clara y accionable, `due_date` = YYYY-MM-DD).\n"
                    "- ANTES de crear tareas consulta `boardroom_list_agenda` y `boardroom_find_free_slots` para ver todo lo ya agendado "
                    "en TODOS los workspaces/equipos y elegir un hueco libre; nunca agendes dos tareas/eventos superpuestos.\n"
                    "- Si asignas varias tareas, repártelas en días y horarios distintos.\n"
                    "- NO emitas etiquetas `[[ASIGNAR_TAREA: ...]]`: el sistema ya no las procesa.\n"
                    "- Usa la herramienta SOLO cuando haya un acuerdo real o instrucción clara de tarea; no inventes tareas innecesarias."
                )
        else:
            moderator_task_instructions = ""

        acta_prompt = ACTA_TOOLS_PROMPT if use_tag_tools else ""
        visual_html_prompt = _visual_html_prompt_section(
            "meeting_voice" if voice_mode else "meeting_text"
        )
        system_content = (
            f"{agent.system_prompt}\n\n"
            f"EQUIPO: {company.name}\n"
            f"MISIÓN: {company.mission or 'No especificada'}\n"
            f"CONTEXTO OPERATIVO: {company.context_summary or 'Sin notas adicionales'}\n"
            f"INTEGRANTES EN LA SALA: {team_summary}\n"
            f"REUNIÓN ACTUAL: {meeting.title} | Agenda: {meeting.agenda or 'Abierta'}\n"
            f"{memory_block}\n"
            f"{voice_instructions}{visual_html_prompt}{handoff_instructions}{moderator_task_instructions}{acta_prompt}"
            f"{SCHEDULE_NO_OVERLAP_PROMPT}"
        )

        if agent.is_moderator and use_tag_tools:
            moderator_turn_reminder = (
                "\n[RECORDATORIO DE HERRAMIENTA DEL MODERADOR: Si en este turno asignas o confirmas tareas para el equipo, "
                "consulta la agenda de TODOS los workspaces (`get_agenda_tool` con include_all_workspaces=true o "
                "`boardroom_list_agenda`) para evitar superposiciones y emite una línea "
                "`[[ASIGNAR_TAREA: NombreDelAgente | Descripción | YYYY-MM-DD]]` por cada tarea al final de tu respuesta "
                "(o si usas `kognitoai.managetasks`, inicia la descripción con `[" + company.name + "] [NombreDelAgente]` "
                "y usa all_workspaces=true para listar).]"
            )
        elif agent.is_moderator:
            moderator_turn_reminder = (
                "\n[RECORDATORIO DE HERRAMIENTA DEL MODERADOR: Si en este turno asignas o confirmas tareas para el equipo, "
                "consulta primero la agenda de TODOS los workspaces (`get_agenda_tool` con include_all_workspaces=true "
                "y/o `boardroom_list_agenda`/`boardroom_find_free_slots`) para no superponer horarios y usa la herramienta "
                "MCP `boardroom_create_task` (assignee, description, due_date; opcionalmente start_time/end_time). "
                "NO uses etiquetas `[[ASIGNAR_TAREA: ...]]`.]"
            )
        else:
            moderator_turn_reminder = ""

        turn_source_collector = KogniBoardSourceCollector()
        turn_sources_block = turn_source_collector.collect_from_selected_context(selected_context)
        system_content += KOGNIBOARD_CITATION_INSTRUCTIONS
        if turn_sources_block:
            system_content += f"\n\nFUENTES DEL CONTEXTO SELECCIONADO (cítalas como [1], [2], etc.):\n{turn_sources_block}"

        human_prompt = (
            f"HISTORIAL RECIENTE DE LA REUNIÓN:\n{history_text}\n\n"
            + (f"{selected_context_block.strip()}\n\n" if selected_context_block else "")
            + (f"{attachments_block}\n\n" if attachments_block and len(replies) == 0 else "")
            + f"Ahora es tu turno, {agent.name} ({agent.role_title}). Responde directamente a lo último que se dijo."
            + moderator_turn_reminder
        )

        messages = [SystemMessage(content=system_content)]
        if resolved_images and len(replies) == 0:
            messages.append(
                HumanMessage(
                    content=[
                        {"type": "text", "text": human_prompt + "\n(El usuario adjuntó o está compartiendo esta imagen.)"},
                        *(
                            {"type": "image_url", "image_url": {"url": f"data:{img_mime};base64,{img_b64}"}}
                            for img_b64, img_mime in resolved_images
                        ),
                    ]
                )
            )
        else:
            messages.append(HumanMessage(content=human_prompt))

        # Anuncios en vivo del agente mientras trabaja: se emiten como eventos
        # `agent_interim` ANTES de ejecutar cada herramienta, para que la UI
        # (WS) y el worker WebRTC (polling interno) los hablen al instante en
        # lugar de esperar a la respuesta final del turno.
        _interim_state = {"last_text": "", "last_at": 0.0}

        async def _emit_interim(raw_text: str):
            spoken, _artifact = _split_spoken_and_artifact(raw_text or "")
            spoken = spoken.strip()
            if (
                len(spoken) < 12
                or spoken == _interim_state["last_text"]
                or spoken == "De acuerdo, revisemos el detalle en el panel."
            ):
                return
            _interim_state["last_text"] = spoken
            _interim_state["last_at"] = time.monotonic()
            if on_event:
                await on_event({
                    "type": "agent_interim",
                    "agent_id": str(agent.id),
                    "speaker_name": agent.name,
                    "speaker_role": agent.role_title,
                    "content": spoken,
                    "voice_id": agent.voice_id,
                    "voice_speed": float(agent.voice_speed or 1.0),
                    "tts_engine": getattr(agent, "tts_engine", None) or "auto",
                    "elevenlabs_voice_id": getattr(agent, "elevenlabs_voice_id", None),
                })

        async def _emit_tool(kind: str, tool_name: str, output: Optional[str] = None):
            # Si el modelo no anunció nada antes de la herramienta (muchos
            # proveedores emiten content vacío junto a las tool-calls), se
            # cubre el silencio con una frase puente, como mucho una cada 20 s
            # para no repetirla en tandas de varias herramientas.
            if kind == "tool_start" and (time.monotonic() - _interim_state["last_at"]) > 20:
                await _emit_interim("Voy a consultar eso ahora mismo y te lo confirmo.")
            if on_event:
                await on_event({
                    "type": "agent_tool_start" if kind == "tool_start" else "agent_tool_end",
                    "agent_id": str(agent.id),
                    "speaker_name": agent.name,
                    "tool_name": tool_name,
                    "output": output if kind == "tool_end" else None,
                })

        try:
            turn_started_at = datetime.now(timezone.utc)
            if acp_engine_id:
                raw_content = await _invoke_acp_engine(
                    engine_id=acp_engine_id,
                    thread_id=f"kogniboard-meeting-{meeting.id}-{agent.id}",
                    account_id=account_id,
                    system_content=system_content,
                    user_text=human_prompt,
                    workspace_id=str(company.workspace_id) if company.workspace_id else None,
                    engine_model=engine_model,
                    image_base64=resolved_images[0][0] if resolved_images and len(replies) == 0 else None,
                    image_mime_type=resolved_images[0][1] if resolved_images else (image_mime_type or "image/jpeg"),
                    on_tool_event=_emit_tool,
                    on_interim=_emit_interim,
                )
            else:
                response = await _invoke_llm_with_tools(
                    account_id,
                    llm,
                    messages,
                    workspace_id=str(company.workspace_id) if company.workspace_id else None,
                    company_id=str(company.id),
                    on_tool_event=_emit_tool,
                    on_interim=_emit_interim,
                    source_collector=turn_source_collector,
                )
                raw_content = response.content if hasattr(response, "content") else str(response)
                if isinstance(raw_content, list):
                    raw_content = "\n".join(
                        part.get("text", "") if isinstance(part, dict) else str(part)
                        for part in raw_content
                    )
        except Exception as exc:
            logger.error(f"Error generando respuesta de {agent.name}: {exc}", exc_info=True)
            raw_content = f"Tuve un problema técnico con el proveedor LLM ({exc}). Revisa tu configuración de modelos en KognitoAI."

        # Mecanismo clásico por etiquetas de actas (solo si no hay tool-calling MCP)
        acta_calls = extract_acta_tool_calls(raw_content, max_calls=3) if use_tag_tools else []
        if acta_calls:
            # El texto previo a las etiquetas ("voy a buscar en las actas…")
            # también se habla en vivo antes de ejecutar la consulta.
            await _emit_interim(raw_content)
            for c_item in acta_calls:
                if on_event:
                    await on_event({
                        "type": "agent_tool_start",
                        "agent_id": str(agent.id),
                        "speaker_name": agent.name,
                        "tool_name": c_item["tool"].lower(),
                    })
            _, acta_results_md = await execute_acta_tool_calls(db, company.id, account_id, acta_calls)
            for c_item in acta_calls:
                if on_event:
                    await on_event({
                        "type": "agent_tool_end",
                        "agent_id": str(agent.id),
                        "speaker_name": agent.name,
                        "tool_name": c_item["tool"].lower(),
                    })
            followup_prompt = (
                f"{human_prompt}\n\n"
                f"[RESULTADOS DE CONSULTA EN ACTAS DEL EQUIPO]\n{acta_results_md}\n\n"
                "Ahora entrega tu intervención final respondiendo con precisión basada en las actas recuperadas. "
                "NO emitas nuevamente etiquetas [[LISTAR_ACTAS]], [[BUSCAR_ACTAS]] ni [[VER_ACTA]]."
            )
            try:
                if acp_engine_id:
                    raw_content = await _invoke_acp_engine(
                        engine_id=acp_engine_id,
                        thread_id=f"kogniboard-meeting-{meeting.id}-{agent.id}",
                        account_id=account_id,
                        system_content=system_content,
                        user_text=followup_prompt,
                        workspace_id=str(company.workspace_id) if company.workspace_id else None,
                        engine_model=engine_model,
                        on_interim=_emit_interim,
                    )
                else:
                    fu_resp = await _invoke_llm_with_tools(
                        account_id,
                        llm,
                        [SystemMessage(content=system_content), HumanMessage(content=followup_prompt)],
                        workspace_id=str(company.workspace_id) if company.workspace_id else None,
                        company_id=str(company.id),
                        on_tool_event=_emit_tool,
                        on_interim=_emit_interim,
                    )
                    raw_content = fu_resp.content if hasattr(fu_resp, "content") else str(fu_resp)
                    if isinstance(raw_content, list):
                        raw_content = "\n".join(
                            part.get("text", "") if isinstance(part, dict) else str(part)
                            for part in raw_content
                        )
            except Exception as fu_exc:
                logger.warning(f"Error en respuesta post-consulta de actas de {agent.name}: {fu_exc}")

        spoken_text, artifact_md = _split_spoken_and_artifact(raw_content)

        # Si el moderador asignó tareas en vivo mediante [[ASIGNAR_TAREA: ...]], crearlas en TasksManager.
        # Con tool-calling MCP activo las etiquetas están deshabilitadas: las tareas llegan por
        # `boardroom_create_task` y se detectan más abajo en la base de datos.
        assigned_tasks_items: List[Dict[str, Any]] = []
        if agent.is_moderator and use_tag_tools:
            raw_assignments = _extract_task_assignments(raw_content, active_agents)
            for idx_a, item_a in enumerate(raw_assignments):
                try:
                    created_item = await assign_boardroom_task(
                        db=db,
                        account_id=account_id,
                        company=company,
                        target_agent=item_a["agent"],
                        description=item_a["description"],
                        due_date_str=item_a.get("due_date"),
                        assigned_by=agent.name,
                        meeting_id=meeting.id,
                        fallback_offset_days=idx_a + 1,
                    )
                    assigned_tasks_items.append(created_item)
                except Exception as task_exc:
                    logger.warning(
                        f"[KogniBoard] No se pudo crear tarea asignada por moderador {agent.name}: {task_exc}"
                    )

        # Detectar también tareas creadas directamente vía MCP (kognitoai.managetasks) durante este turno
        if acp_engine_id or _native_tools_enabled():
            try:
                from core.database import Task
                from .heartbeat import match_agent_for_task

                mcp_stmt = (
                    select(Task)
                    .where(
                        Task.account_id == UUID(account_id),
                        Task.is_completed == False,  # noqa: E712
                        Task.created_at >= turn_started_at - timedelta(seconds=2),
                    )
                    .order_by(Task.created_at.asc())
                )
                if company.workspace_id:
                    mcp_stmt = mcp_stmt.where(Task.workspace_id == company.workspace_id)
                mcp_tasks = list((await db.execute(mcp_stmt)).scalars().all())
                already_ids = {t["id"] for t in assigned_tasks_items}
                for mt in mcp_tasks:
                    if str(mt.id) in already_ids:
                        continue
                    matched = match_agent_for_task(mt.description, active_agents)
                    clean_desc = re.sub(r"^(\[[^\]]+\]\s*)+", "", (mt.description or "")).strip()
                    assigned_tasks_items.append(
                        {
                            "id": str(mt.id),
                            "description": mt.description,
                            "clean_description": clean_desc or mt.description,
                            "status": mt.status,
                            "due_date": mt.due_date.strftime("%Y-%m-%d") if mt.due_date else None,
                            "assigned_agent_id": str(matched.id) if matched else None,
                            "assigned_agent_name": matched.name if matched else None,
                            "assigned_agent_role": matched.role_title if matched else None,
                            "assigned_agent_emoji": matched.avatar_emoji if matched else "🤖",
                            "assigned_by": agent.name,
                            "meeting_id": str(meeting.id),
                        }
                    )
            except Exception as mcp_exc:
                logger.debug(f"[KogniBoard] Error detectando tareas MCP del turno: {mcp_exc}")

        turn_sources_dicts = turn_source_collector.to_dicts()
        agent_turn = BoardroomTurn(
            meeting_id=meeting.id,
            speaker_type="agent",
            agent_id=agent.id,
            speaker_name=agent.name,
            speaker_role=agent.role_title,
            content=spoken_text,
            artifact_markdown=artifact_md,
            sources=turn_sources_dicts,
            voice_id=agent.voice_id,
        )
        db.add(agent_turn)
        await db.flush()
        existing_turns.append(agent_turn)
        replies.append((agent_turn, agent))
        spoken_counts[agent.id] = spoken_counts.get(agent.id, 0) + 1

        if on_event:
            await on_event({
                "type": "agent_reply",
                "turn_id": str(agent_turn.id),
                "agent_id": str(agent.id),
                "speaker_name": agent.name,
                "speaker_role": agent.role_title,
                "content": spoken_text,
                "artifact_markdown": artifact_md,
                "sources": turn_sources_dicts,
                "voice_id": agent.voice_id,
                "tts_engine": getattr(agent, "tts_engine", None) or "auto",
                "elevenlabs_voice_id": getattr(agent, "elevenlabs_voice_id", None),
                "assigned_tasks": assigned_tasks_items,
            })
            for t_item in assigned_tasks_items:
                await on_event({
                    "type": "task_assigned",
                    "task": t_item,
                })

        # Evaluar etiquetas @Nombre emitidas por este agente (encolan turnos en orden exacto de aparición)
        mention_added = False
        if can_handoff:
            mention_hits = extract_agent_mentions(
                raw_content or spoken_text or "",
                agent,
                active_agents,
                max_messages=None,
            )
            queued_ids = {q.id for q in speaker_queue}
            for item in mention_hits:
                target = item["target_agent"]
                max_for_target = 2 if target.is_moderator else 1
                if spoken_counts.get(target.id, 0) >= max_for_target or target.id in queued_ids:
                    continue
                speaker_queue.append(target)
                queued_ids.add(target.id)
                mention_added = True
                logger.info(
                    f"[KogniBoard] Cola de turnos por mención (@): {agent.name} -> {target.name}"
                )
                if on_event:
                    await on_event({
                        "type": "agent_mention",
                        "from_agent_id": str(agent.id),
                        "from_agent_name": agent.name,
                        "to_agent_id": str(target.id),
                        "to_agent_name": target.name,
                        "to_agent_role": target.role_title,
                        "to_agent_emoji": target.avatar_emoji or "🤖",
                        "snippet": item["message"],
                    })

        # Si no hay nadie en cola ni se agregaron @menciones, evaluar pase de palabra natural / [[CEDER_PALABRA]]
        if not speaker_queue and not mention_added and can_handoff:
            detected = _detect_handoff_target(
                raw_content, spoken_text, agent, active_agents, allow_mentions=False
            )
            if detected is not None:
                # Evitar bucles: un agente no-moderador habla máx. 1 vez por ronda; el moderador máx. 2 (inicio + cierre)
                max_for_next = 2 if detected.is_moderator else 1
                if spoken_counts.get(detected.id, 0) < max_for_next:
                    logger.info(
                        f"[KogniBoard] Pase de palabra: {agent.name} -> {detected.name}"
                    )
                    speaker_queue.append(detected)

        if on_event:
            await on_event({
                "type": "turn_queue",
                "current_agent_id": None,
                "queue": _serialize_turn_queue(speaker_queue),
            })

        if single_step:
            deferred_next_agent = speaker_queue[0] if speaker_queue else None
            remaining_queue = list(speaker_queue)
            break

    await db.commit()
    return user_turn, reason, replies, deferred_next_agent, remaining_queue, vision_warning


async def finalize_meeting(
    db: AsyncSession,
    account_id: str,
    company: BoardroomCompany,
    meeting: BoardroomMeeting,
) -> Tuple[str, Optional[int], List[Dict[str, Any]]]:
    """Cierra la reunión, genera acta en NotesManager y crea tareas accionables en TasksManager."""
    llm = None
    acp_engine_id = _should_use_acp(None)
    if not acp_engine_id:
        llm = await _resolve_llm(account_id)
        acp_engine_id = _should_use_acp(None, llm=llm)

    turns_list = list(meeting.turns or [])
    transcript = _format_recent_history(turns_list, limit=80)
    today_utc = datetime.now(timezone.utc)
    today_iso = today_utc.strftime("%Y-%m-%d")

    prompt = (
        f"Eres el secretario ejecutivo del equipo '{company.name}'.\n"
        f"Hoy es {today_iso}.\n"
        f"Analiza la transcripción de la reunión '{meeting.title}' y genera:\n"
        "1. Un `title` breve, específico y descriptivo del tema central tratado en la reunión (máximo 90 caracteres; evita títulos genéricos como 'Reunión de Directorio').\n"
        "2. Un acta ejecutiva completa y detallada en Markdown (`summary_markdown`) sin omitir acuerdos ni cifras (Resumen, Decisiones tomadas, Riesgos/Bloqueos, Cronograma / Próximos pasos).\n"
        "3. Una lista de tareas concretas accionables (máximo 6), asignando a CADA tarea una fecha objetivo `due_date` (YYYY-MM-DD) "
        "repartida en DISTINTOS días hábiles según la secuencia lógica y la planificación acordada en la reunión "
        "(evita poner todas las tareas en el mismo día; escalónalas desde mañana en adelante según dependencias y prioridades).\n\n"
        f"TRANSCRIPCIÓN:\n{transcript}\n\n"
        "Responde EXCLUSIVAMENTE con JSON válido:\n"
        '{"title": "Título descriptivo del tema tratado", "summary_markdown": "# Acta...", "tasks": [{"description": "[Rol] Descripción clara de la tarea", "due_date": "YYYY-MM-DD"}]}'
    )

    if turns_list:
        summary_md = f"# Acta: {meeting.title}\n\n## Transcripción registrada\n\n{transcript}"
    else:
        summary_md = f"# Acta: {meeting.title}\n\nReunión finalizada sin transcripción suficiente."
    acta_topic_title = meeting.title
    tasks_to_create: List[Dict[str, Any]] = []

    if turns_list:
        try:
            if acp_engine_id:
                raw = await _invoke_acp_engine(
                    engine_id=acp_engine_id,
                    thread_id=f"kogniboard-acta-{meeting.id}",
                    account_id=account_id,
                    system_content=(
                        f"Eres el secretario ejecutivo de '{company.name}'. "
                        "Devuelve EXCLUSIVAMENTE un objeto JSON válido con las claves title, summary_markdown y tasks."
                    ),
                    user_text=prompt,
                    workspace_id=str(company.workspace_id) if company.workspace_id else None,
                )
            else:
                res = await _invoke_llm_with_fallback(account_id, llm, [HumanMessage(content=prompt)])
                raw = res.content if hasattr(res, "content") else str(res)
                if isinstance(raw, list):
                    raw = "\n".join(
                        p.get("text", "") if isinstance(p, dict) else str(p)
                        for p in raw
                    )

            parsed = _extract_json_block(raw)
            if parsed:
                summary_md = parsed.get("summary_markdown") or summary_md
                raw_title = str(parsed.get("title") or "").strip()
                if raw_title:
                    acta_topic_title = raw_title[:240]
                if isinstance(parsed.get("tasks"), list):
                    tasks_to_create = parsed["tasks"][:6]
            elif raw and raw.strip():
                summary_md = raw.strip()
        except Exception as exc:
            logger.warning(f"No se pudo generar acta estructurada con motor IA: {exc}")

    if acta_topic_title.strip().lower() in ("reunión de directorio", "reunión de trabajo", "reunion de directorio", "reunion de trabajo", ""):
        acta_topic_title = extract_topic_title_from_markdown(summary_md, fallback=meeting.title)

    # Guardar acta en NotesManager de KognitoAI
    workspace_str = str(company.workspace_id) if company.workspace_id else None
    note_id = None
    try:
        notes_mgr = NotesManager(db)
        note_result = await notes_mgr.add_note(
            account_id=account_id,
            title=f"Acta KogniBoard: {acta_topic_title} ({company.name})",
            content=summary_md,
            category="Actas KogniBoard",
            workspace_id=workspace_str,
            is_agent_message=True,
        )
        if isinstance(note_result, dict):
            note_id = note_result.get("id") or note_result.get("note_id")
    except Exception as exc:
        logger.warning(f"Error guardando acta en NotesManager: {exc}")

    # Crear tareas en TasksManager de KognitoAI repartidas en distintos días y
    # SIEMPRE en huecos libres de la agenda global (todos los workspaces).
    created_tasks: List[Dict[str, Any]] = []
    if tasks_to_create:
        try:
            from core.database import Task

            tasks_mgr = TasksManager(db)
            tz_name = await get_account_timezone(db, account_id)
            local_tz = get_tz(tz_name)
            today_local = datetime.now(timezone.utc).astimezone(local_tz).date()
            used_dates: set[str] = set()

            existing_stmt = select(Task).where(
                Task.account_id == UUID(account_id),
                Task.is_completed == False,  # noqa: E712
                Task.description.ilike(f"[{company.name}]%"),
            )
            existing_res = await db.execute(existing_stmt)
            existing_clean_descs = {
                re.sub(r"^(\[[^\]]+\]\s*)+", "", (t.description or "")).strip().lower()
                for t in existing_res.scalars().all()
            }

            def _next_unused_workday(start_day: date) -> date:
                candidate = start_day
                while candidate.weekday() >= 5 or candidate.isoformat() in used_dates:
                    candidate = candidate + timedelta(days=1)
                return candidate

            for idx, item in enumerate(tasks_to_create):
                if isinstance(item, dict):
                    desc = str(item.get("description") or "").strip()
                    raw_due = str(item.get("due_date") or "").strip()
                else:
                    desc = str(item).strip()
                    raw_due = ""
                if not desc:
                    continue

                clean_candidate = re.sub(r"^(\[[^\]]+\]\s*)+", "", desc).strip().lower()
                if clean_candidate and any(
                    clean_candidate == ex or (len(clean_candidate) > 18 and (clean_candidate in ex or ex in clean_candidate))
                    for ex in existing_clean_descs
                ):
                    continue
                if clean_candidate:
                    existing_clean_descs.add(clean_candidate)

                preferred_day: Optional[date] = None
                if raw_due:
                    parsed_day = parse_date_value(raw_due, tz_name=tz_name)
                    if parsed_day is not None and parsed_day >= today_local:
                        preferred_day = parsed_day
                if preferred_day is None:
                    preferred_day = _next_unused_workday(today_local + timedelta(days=idx + 1))
                elif preferred_day.isoformat() in used_dates:
                    preferred_day = _next_unused_workday(preferred_day + timedelta(days=1))

                created = await _create_company_task_in_free_slot(
                    db,
                    account_id,
                    tasks_mgr,
                    description=f"[{company.name}] {desc}",
                    workspace_id=workspace_str,
                    preferred_date=preferred_day,
                    tz_name=tz_name,
                    duration_minutes=60,
                )
                if created is None:
                    logger.warning(
                        "[KogniBoard] No se creó la tarea de acta %s: sin huecos libres disponibles.",
                        desc[:80],
                    )
                    continue
                used_dates.add(str(created.get("due_date") or preferred_day.isoformat()))
                created_tasks.append(created)
        except Exception as exc:
            logger.warning(f"Error creando tareas en TasksManager: {exc}")

    meeting.status = "ended"
    meeting.ended_at = datetime.now(timezone.utc)
    if meeting.title.strip().lower() in ("reunión de directorio", "reunión de trabajo", "reunion de directorio", "reunion de trabajo"):
        meeting.title = acta_topic_title
    meeting.summary_markdown = summary_md
    meeting.summary_note_id = note_id
    meeting.created_tasks_count = len(created_tasks)
    db.add(meeting)

    # Persistir y vectorizar en boardroom_actas + boardroom_acta_embeddings
    participants_names = list(
        dict.fromkeys(
            f"{t.speaker_name} ({t.speaker_role})" if t.speaker_role else t.speaker_name
            for t in turns_list
            if t.speaker_name
        )
    )
    try:
        await create_and_index_acta(
            db,
            company_id=company.id,
            account_id=UUID(account_id),
            title=acta_topic_title,
            summary_markdown=summary_md,
            source_type="meeting",
            meeting_id=meeting.id,
            participants=participants_names,
            note_id=note_id,
            created_tasks_count=len(created_tasks),
            created_at=meeting.ended_at,
        )
    except Exception as acta_exc:
        logger.warning(f"No se pudo indexar acta vectorial de reunión {meeting.id}: {acta_exc}")

    await db.commit()

    if memory_bridge.memory_enabled(company):
        try:
            memory_content = (
                f"ACTA GENERADA:\n{(summary_md or '').strip()}\n\n"
                f"TRANSCRIPCIÓN ORIGINAL:\n{transcript}"
            ).strip()
            await memory_bridge.ingest_event(
                account_id=account_id,
                company=company,
                source_type="meeting",
                source_id=meeting.id,
                source_title=acta_topic_title,
                content=memory_content,
                participants=participants_names,
                occurred_at=meeting.ended_at,
                extra_metadata={
                    "meeting_id": str(meeting.id),
                    "note_id": note_id,
                    "created_tasks_count": len(created_tasks),
                    "original_title": meeting.title,
                },
            )
        except Exception as memory_exc:
            logger.warning("[KogniBoard Memory] Reunión no reenviada a memoria workspace: %s", memory_exc)

    return summary_md, note_id, created_tasks


async def finalize_chat_thread_acta(
    db: AsyncSession,
    account_id: str,
    company: BoardroomCompany,
    thread: BoardroomChatThread,
    messages: List[BoardroomDirectMessage],
    engine: Optional[str] = None,
    engine_model: Optional[str] = None,
) -> Dict[str, Any]:
    """Genera un acta ejecutiva completa y vectorizada a partir de un hilo de Chat 1 a 1 / grupal / entre agentes."""
    if not messages:
        raise ValueError("El hilo no tiene mensajes suficientes para generar un acta.")

    llm = None
    acp_engine_id = _should_use_acp(engine)
    if not acp_engine_id:
        llm = await _resolve_llm(account_id)
        acp_engine_id = _should_use_acp(engine, llm=llm)

    agents_by_id = {a.id: a for a in (company.agents or [])}
    lines: List[str] = []
    participants_set: List[str] = []
    for m in messages[-100:]:
        if m.role == "user":
            speaker = "Director (Usuario)"
        else:
            ag = agents_by_id.get(m.speaker_agent_id or m.agent_id)
            speaker = f"{ag.name} ({ag.role_title})" if ag else "Agente"
        if speaker not in participants_set:
            participants_set.append(speaker)
        lines.append(f"- **{speaker}**: {m.content}")
    transcript = "\n".join(lines)

    today_utc = datetime.now(timezone.utc)
    today_iso = today_utc.strftime("%Y-%m-%d")

    prompt = (
        f"Eres el secretario ejecutivo del equipo '{company.name}'.\n"
        f"Hoy es {today_iso}.\n"
        f"Analiza esta conversación de Chat 1 a 1 / equipo ('{thread.title}') y genera:\n"
        "1. Un `title` breve, claro y descriptivo del tema principal tratado (máximo 90 caracteres).\n"
        "2. Un acta ejecutiva completa y detallada en Markdown (`summary_markdown`) sin truncar ni omitir acuerdos, "
        "cifras ni detalles clave (Resumen Ejecutivo, Decisiones y Acuerdos, Propuestas/Hallazgos, Próximos pasos).\n"
        "3. Una lista de tareas accionables concretas (máximo 6, o lista vacía si no se acordaron tareas), con `due_date` (YYYY-MM-DD) escalonadas en días hábiles.\n\n"
        f"CONVERSACIÓN:\n{transcript}\n\n"
        "Responde EXCLUSIVAMENTE con JSON válido:\n"
        '{"title": "Título descriptivo del tema tratado", "summary_markdown": "# Acta...", "tasks": [{"description": "[Rol] Descripción clara de la tarea", "due_date": "YYYY-MM-DD"}]}'
    )

    acta_title = thread.title or "Acta de Chat 1 a 1"
    summary_md = f"# Acta: {acta_title}\n\n## Conversación registrada\n\n{transcript}"
    tasks_to_create: List[Dict[str, Any]] = []

    try:
        if acp_engine_id:
            raw = await _invoke_acp_engine(
                engine_id=acp_engine_id,
                thread_id=f"kogniboard-chat-acta-{thread.id}",
                account_id=account_id,
                system_content=(
                    f"Eres el secretario ejecutivo de '{company.name}'. "
                    "Devuelve EXCLUSIVAMENTE un objeto JSON válido con las claves title, summary_markdown y tasks."
                ),
                user_text=prompt,
                workspace_id=str(company.workspace_id) if company.workspace_id else None,
                engine_model=engine_model,
            )
        else:
            res = await _invoke_llm_with_fallback(account_id, llm, [HumanMessage(content=prompt)])
            raw = res.content if hasattr(res, "content") else str(res)
            if isinstance(raw, list):
                raw = "\n".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in raw)

        parsed = _extract_json_block(raw)
        if parsed:
            summary_md = parsed.get("summary_markdown") or summary_md
            raw_title = str(parsed.get("title") or "").strip()
            if raw_title:
                acta_title = raw_title[:240]
            if isinstance(parsed.get("tasks"), list):
                tasks_to_create = parsed["tasks"][:6]
        elif raw and raw.strip():
            summary_md = raw.strip()
    except Exception as exc:
        logger.warning(f"No se pudo generar acta de chat {thread.id} con motor IA: {exc}")

    if acta_title.strip().lower() in ("nueva conversación", "conversación principal", ""):
        acta_title = extract_topic_title_from_markdown(summary_md, fallback="Acta de Chat 1 a 1")

    workspace_str = str(company.workspace_id) if company.workspace_id else None
    note_id = None
    try:
        notes_mgr = NotesManager(db)
        note_result = await notes_mgr.add_note(
            account_id=account_id,
            title=f"Acta KogniBoard (Chat): {acta_title} ({company.name})",
            content=summary_md,
            category="Actas KogniBoard",
            workspace_id=workspace_str,
            is_agent_message=True,
        )
        if isinstance(note_result, dict):
            note_id = note_result.get("id") or note_result.get("note_id")
    except Exception as exc:
        logger.warning(f"Error guardando acta de chat en NotesManager: {exc}")

    created_tasks: List[Dict[str, Any]] = []
    if tasks_to_create:
        try:
            tasks_mgr = TasksManager(db)
            tz_name = await get_account_timezone(db, account_id)
            local_tz = get_tz(tz_name)
            today_local = datetime.now(timezone.utc).astimezone(local_tz).date()
            used_dates: set[str] = set()

            def _next_unused_workday(start_day: date) -> date:
                candidate = start_day
                while candidate.weekday() >= 5 or candidate.isoformat() in used_dates:
                    candidate = candidate + timedelta(days=1)
                return candidate

            for idx, item in enumerate(tasks_to_create):
                desc = str((item.get("description") if isinstance(item, dict) else item) or "").strip()
                raw_due = str((item.get("due_date") if isinstance(item, dict) else "") or "").strip()
                if not desc:
                    continue

                preferred_day: Optional[date] = None
                if raw_due:
                    parsed_day = parse_date_value(raw_due, tz_name=tz_name)
                    if parsed_day is not None and parsed_day >= today_local:
                        preferred_day = parsed_day
                if preferred_day is None:
                    preferred_day = _next_unused_workday(today_local + timedelta(days=idx + 1))
                elif preferred_day.isoformat() in used_dates:
                    preferred_day = _next_unused_workday(preferred_day + timedelta(days=1))

                created = await _create_company_task_in_free_slot(
                    db,
                    account_id,
                    tasks_mgr,
                    description=f"[{company.name}] {desc}",
                    workspace_id=workspace_str,
                    preferred_date=preferred_day,
                    tz_name=tz_name,
                    duration_minutes=60,
                )
                if created is None:
                    logger.warning(
                        "[KogniBoard] No se creó la tarea de acta de chat %s: sin huecos libres disponibles.",
                        desc[:80],
                    )
                    continue
                used_dates.add(str(created.get("due_date") or preferred_day.isoformat()))
                created_tasks.append(created)
        except Exception as exc:
            logger.warning(f"Error creando tareas desde acta de chat {thread.id}: {exc}")

    acta = await create_and_index_acta(
        db,
        company_id=company.id,
        account_id=UUID(account_id),
        title=acta_title,
        summary_markdown=summary_md,
        source_type="chat",
        thread_id=thread.id,
        participants=participants_set,
        note_id=note_id,
        created_tasks_count=len(created_tasks),
    )
    await db.commit()
    await db.refresh(acta)

    if memory_bridge.memory_enabled(company):
        try:
            memory_content = (
                f"ACTA GENERADA:\n{(summary_md or '').strip()}\n\n"
                f"CONVERSACIÓN ORIGINAL:\n{transcript}"
            ).strip()
            await memory_bridge.ingest_event(
                account_id=account_id,
                company=company,
                source_type="chat",
                source_id=thread.id,
                source_title=acta_title,
                content=memory_content,
                participants=participants_set,
                occurred_at=getattr(thread, "updated_at", None),
                extra_metadata={
                    "thread_id": str(thread.id),
                    "note_id": note_id,
                    "created_tasks_count": len(created_tasks),
                    "original_title": thread.title,
                },
            )
        except Exception as memory_exc:
            logger.warning("[KogniBoard Memory] Chat no reenviado a memoria workspace: %s", memory_exc)

    return {
        "acta": serialize_acta(acta, include_full=True),
        "created_tasks": created_tasks,
    }


async def run_direct_chat_turn(
    db: AsyncSession,
    account_id: str,
    company: BoardroomCompany,
    agent: BoardroomAgent,
    user_text: str,
    history_messages: List[BoardroomDirectMessage],
    engine: Optional[str] = None,
    engine_model: Optional[str] = None,
    chat_thread_id: Optional[UUID] = None,
    image_base64: Optional[str] = None,
    image_mime_type: Optional[str] = "image/jpeg",
    attachments: Optional[List[Dict[str, Any]]] = None,
    selected_context: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[BoardroomDirectMessage, BoardroomDirectMessage]:
    """Ejecuta un turno de chat 1 a 1 con un agente con rol de la empresa."""
    llm = None
    acp_engine_id = _should_use_acp(engine)
    if not acp_engine_id:
        llm = await _resolve_llm(account_id)
        acp_engine_id = _should_use_acp(engine, llm=llm)

    account_uuid = UUID(account_id)

    context_text = ""
    if selected_context:
        context_text = await resolve_selected_context_text(
            db=db,
            account_id=account_id,
            selected_context=selected_context,
            query_text=user_text,
        )

    attachments_block, resolved_images, display_tags = _prepare_attachments_and_image(
        attachments=attachments,
        image_base64=image_base64,
        image_mime_type=image_mime_type,
        context_text=context_text,
    )

    vision_warning: Optional[str] = None
    if resolved_images:
        llm, supports_vision, model_label = await _ensure_vision_support(account_id, llm, acp_engine_id)
        if not supports_vision:
            vision_warning = (
                f"El modelo actual ({model_label}) no soporta visión multimodal para analizar imágenes. "
                "Cambia a un modelo multimodal (ej. Antigravity, Gemini o GPT-4o) para que el agente pueda ver la imagen."
            )
            resolved_images = []

    saved_user_content = (user_text or "").strip()
    if display_tags:
        saved_user_content = f"{saved_user_content}\n[{', '.join(display_tags)}]"
    if selected_context:
        saved_user_content = f"{saved_user_content}\n[📚 {len(selected_context)} contexto(s)]"

    stored_attachments = _serialize_attachments_for_storage(attachments)
    user_msg = BoardroomDirectMessage(
        company_id=company.id,
        agent_id=agent.id,
        account_id=account_uuid,
        thread_id=chat_thread_id,
        role="user",
        content=saved_user_content,
        attachments=stored_attachments,
    )
    # Commit inmediato (no flush): la transacción no debe quedar abierta
    # durante la llamada al LLM ni durante las consultas A2A, porque retiene
    # los locks FK del mensaje del usuario por minutos.
    user_msg = await _persist_direct_message(db, user_msg)

    dm_source_collector = KogniBoardSourceCollector()
    dm_sources_block = dm_source_collector.collect_from_selected_context(selected_context)

    system_content = _build_direct_chat_system_prompt(
        company,
        agent,
        allow_acta_tools=_tag_tools_enabled(acp_engine_id),
    ) + KOGNIBOARD_CITATION_INSTRUCTIONS
    if dm_sources_block:
        system_content += f"\n\nFUENTES DEL CONTEXTO SELECCIONADO (cítalas como [1], [2], etc.):\n{dm_sources_block}"

    effective_user_prompt = (user_text or "").strip()
    if attachments_block:
        effective_user_prompt = f"{attachments_block}\n\n[MENSAJE DEL USUARIO]\n{effective_user_prompt}"

    try:
        if acp_engine_id:
            recent_hist = (history_messages or [])[-20:]
            history_text = (
                "\n".join(
                    f"- {'Usuario' if m.role == 'user' else agent.name}: {_chat_history_content(m)}"
                    for m in recent_hist
                )
                if recent_hist
                else None
            )
            raw_content = await _invoke_acp_engine(
                engine_id=acp_engine_id,
                thread_id=f"kogniboard-dm-{agent.id}",
                account_id=account_id,
                system_content=system_content,
                user_text=effective_user_prompt,
                history_text=history_text,
                workspace_id=str(company.workspace_id) if company.workspace_id else None,
                engine_model=engine_model,
                image_base64=resolved_images[0][0] if resolved_images else None,
                image_mime_type=resolved_images[0][1] if resolved_images else "image/jpeg",
            )
            reply_text = raw_content or "Recibido. ¿En qué aspecto puntual quieres que profundicemos?"
        else:
            messages: List[Any] = [SystemMessage(content=system_content)]
            for m in (history_messages or [])[-24:]:
                if m.role == "user":
                    messages.append(HumanMessage(content=m.content))
                else:
                    messages.append(AIMessage(content=_chat_history_content(m)))
            if resolved_images:
                content_blocks: List[Dict[str, Any]] = [{"type": "text", "text": effective_user_prompt}]
                for img_b64, img_mime in resolved_images:
                    content_blocks.append(
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{img_mime};base64,{img_b64}"},
                        }
                    )
                messages.append(HumanMessage(content=content_blocks))
            else:
                messages.append(HumanMessage(content=effective_user_prompt))

            response = await _invoke_llm_with_tools(
                account_id,
                llm,
                messages,
                workspace_id=str(company.workspace_id) if company.workspace_id else None,
                company_id=str(company.id),
                source_collector=dm_source_collector,
            )
            raw_content = response.content if hasattr(response, "content") else str(response)
            if isinstance(raw_content, list):
                raw_content = "\n".join(
                    part.get("text", "") if isinstance(part, dict) else str(part)
                    for part in raw_content
                )
            reply_text = (raw_content or "").strip() or "Recibido. ¿En qué aspecto puntual quieres que profundicemos?"
    except Exception as exc:
        logger.error(f"Error en chat 1 a 1 con {agent.name}: {exc}", exc_info=True)
        reply_text = f"Tuve un problema técnico al conectar con el motor de IA: {exc}"

    active_agents = [a for a in (company.agents or []) if a.is_active]
    outbound_consults = extract_agent_messages(reply_text, agent, active_agents, max_messages=2)
    # Etiquetas visibles @Nombre: se tratan como consulta al colega etiquetado
    # (sin duplicar si ya fue convocado con [[MENSAJE_AGENTE: ...]]).
    _consulted_ids = {item["target_agent"].id for item in outbound_consults}
    for _mention in extract_agent_mentions(reply_text, agent, active_agents, max_messages=2):
        if _mention["target_agent"].id not in _consulted_ids:
            outbound_consults.append(
                {
                    "target_token": _mention["target_token"],
                    "target_agent": _mention["target_agent"],
                    "message": _mention["message"] or _mention["target_token"],
                }
            )
    if outbound_consults:
        cleaned_reply = strip_agent_message_tags(reply_text)
        consult_blocks: List[str] = []
        for item in outbound_consults:
            try:
                c_res = await send_agent_to_agent_message(
                    db=db,
                    account_id=account_id,
                    company=company,
                    sender_agent=agent,
                    recipient_agent=item["target_agent"],
                    message_text=item["message"],
                    max_turns=MAX_AGENT_DIALOGUE_TURNS,
                    context_label="chat",
                    engine=engine,
                    engine_model=engine_model,
                )
                consult_blocks.append(
                    f"> 🤝 **Coordinación 1 a 1 con {c_res['to_agent_name']} ({c_res['to_agent_role']}):**\n"
                    f"> **Consulta:** {c_res['message']}\n"
                    f"> **Respuesta:** {c_res['reply']}"
                )
            except Exception as c_exc:
                logger.warning(f"[KogniBoard A2A] Error en consulta síncrona: {c_exc}")
        if consult_blocks:
            reply_text = (
                f"{cleaned_reply}\n\n" + "\n\n".join(consult_blocks)
                if cleaned_reply
                else "\n\n".join(consult_blocks)
            )

    reply_text, artifact_md = _split_chat_artifact(reply_text)

    agent_msg = BoardroomDirectMessage(
        company_id=company.id,
        agent_id=agent.id,
        account_id=account_uuid,
        thread_id=chat_thread_id,
        role="agent",
        content=reply_text,
        artifact_markdown=artifact_md,
        sources=dm_source_collector.to_dicts(),
    )
    agent_msg = await _persist_direct_message(db, agent_msg)
    await db.refresh(user_msg)

    if chat_thread_id and memory_bridge.memory_enabled(company):
        try:
            interval = memory_bridge.conversation_memory_interval()
            working_history: List[BoardroomDirectMessage] = [*(history_messages or []), user_msg, agent_msg]
            turn_count = sum(1 for m in working_history if getattr(m, "role", None) == "user")
            if memory_bridge.conversation_window_due(turn_count, interval):
                recent = working_history[-max(12, interval * 3 + 2) :]
                conversation_lines: List[str] = []
                for m in recent:
                    if getattr(m, "role", None) == "user":
                        speaker = "Director (Usuario)"
                    elif (getattr(m, "speaker_agent_id", None) or getattr(m, "agent_id", None)) == agent.id:
                        speaker = agent.name
                    else:
                        speaker = "Agente"
                    conversation_lines.append(f"**{speaker}**: {(m.content or '').strip()}")
                await memory_bridge.ingest_event(
                    account_id=account_id,
                    company=company,
                    source_type="chat_window",
                    source_id=f"{chat_thread_id}:turn:{turn_count}",
                    source_title=f"Chat KogniBoard — turno {turn_count}",
                    content="\n".join(conversation_lines),
                    participants=["Director (usuario)", agent.name],
                    occurred_at=datetime.now(timezone.utc),
                    extra_metadata={
                        "thread_id": str(chat_thread_id),
                        "turn_count": turn_count,
                        "window_messages": len(recent),
                    },
                )
        except Exception as memory_exc:
            logger.warning("[KogniBoard Memory] Extracción periódica omitida: %s", memory_exc)

    return user_msg, agent_msg


def _build_direct_chat_system_prompt(
    company: BoardroomCompany,
    agent: BoardroomAgent,
    meeting_memory: str = "",
    allow_agent_messaging: bool = True,
    allow_acta_tools: bool = True,
) -> str:
    colleagues = [
        f"{a.name} ({a.role_title}, {a.department or 'General'})"
        for a in (company.agents or [])
        if a.id != agent.id and a.is_active
    ]
    colleagues_text = ", ".join(colleagues) if colleagues else "Ningún otro rol activo"
    memory_section = (
        f"\nMEMORIA DE REUNIONES PREVIAS DEL EQUIPO:\n{meeting_memory}\n"
        if meeting_memory
        else ""
    )
    inter_agent_section = (
        "\n\nCOORDINACIÓN DIRECTA ENTRE AGENTES (CHAT 1 A 1 CON COLEGAS):\n"
        f"- Puedes enviar mensajes directos 1 a 1 a tus colegas activos ({colleagues_text}) para consultar datos, "
        "validar criterios, pedir entregables parciales o coordinar tareas conjuntas.\n"
        "- Para enviar un mensaje a un colega, incluye al final de tu respuesta una línea con la etiqueta exacta:\n"
        "  [[MENSAJE_AGENTE: NombreDelColega | Tu mensaje, consulta o solicitud concreta]]\n"
        "- El sistema entregará tu mensaje en el chat 1 a 1 con ese colega, obtendrá su respuesta real y te la devolverá "
        "inmediatamente para que integres su aporte en tu respuesta final.\n"
        "- También puedes ETIQUETAR visiblemente a un colega escribiendo @NombreDelColega en tu propio texto "
        "(ej. '@Laura, ¿puedes validar el presupuesto desde tu área?'). En ese caso el sistema lo convoca y responde "
        "a continuación en este mismo chat, con su propia burbuja. Máximo 2 etiquetas por mensaje; úsalas solo cuando "
        "su rol aporte algo concreto que tú no puedas cubrir.\n"
        "- El diálogo 1 a 1 puede tener varios turnos: el colega puede responder y continuar la conversación con "
        "[[CONTINUAR_CHAT: ...]] hasta que ambos decidan cerrarla con [[CERRAR_CHAT]].\n"
        "- Úsalo solo cuando realmente aporte valor coordinar con otro rol (evítalo en saludos o preguntas simples que ya puedas resolver solo)."
        if allow_agent_messaging and colleagues
        else ""
    )

    return (
        f"{agent.system_prompt}\n\n"
        f"TU IDENTIDAD Y ROL:\n"
        f"- Nombre: {agent.name}\n"
        f"- Cargo: {agent.role_title}\n"
        f"- Departamento: {agent.department or 'General'}\n\n"
        f"CONTEXTO DEL EQUIPO:\n"
        f"- Equipo: {company.name}\n"
        f"- Misión: {company.mission or 'No especificada'}\n"
        f"- Contexto operativo: {company.context_summary or 'Sin notas adicionales'}\n"
        f"- Otros integrantes del equipo: {colleagues_text}\n"
        f"{memory_section}\n"
        "INSTRUCCIONES DE CHAT 1 A 1:\n"
        "- Estás en una conversación privada directa (1 a 1) por texto con el Fundador / Director.\n"
        "- Responde en español, con el criterio, tono y perspectiva propios de tu rol en el equipo.\n"
        "- Puedes usar formato Markdown limpio (listas, subtítulos, tablas o bloques de código) cuando aporte claridad.\n"
        "- ARTEFACTOS: si tu respuesta incluye un entregable estructurado largo (presupuesto, tabla extensa, documento, código o lista detallada), "
        "envuélvelo AL FINAL entre [[ARTEFACTO]] y [[/ARTEFACTO]] y deja fuera solo el resumen o comentario breve, igual que en la videollamada. "
        "El sistema separa el artefacto de tu mensaje: se muestra con el botón «Ver artefacto adjunto» (con opción de copiarlo y guardarlo en OnlyOffice) y no se lee en voz al reproducir el mensaje.\n"
        f"{_visual_html_prompt_section('chat')}"
        "- Sé práctico, honesto y accionable; si algo corresponde coordinarlo con otro rol del equipo, menciónalo o coordínalo directamente."
        f"{inter_agent_section}"
        f"{ACTA_TOOLS_PROMPT if allow_acta_tools else ''}"
        f"{SCHEDULE_NO_OVERLAP_PROMPT if allow_acta_tools else ''}"
    )


# Máximo de turnos por defecto en un diálogo 1 a 1 entre agentes (protección anti-bucle).
MAX_AGENT_DIALOGUE_TURNS = 6

# Etiquetas que permiten a un agente continuar o cerrar la conversación 1 a 1.
_AGENT_CONTINUE_TAG_RE = re.compile(
    r"\[\[\s*(?:CONTINUAR_CHAT|RESPONDER_AGENTE|MENSAJE_AGENTE|CONSULTAR_AGENTE)\s*:\s*(.*?)\]\]",
    flags=re.DOTALL | re.IGNORECASE,
)
_AGENT_CLOSE_TAG_RE = re.compile(
    r"\[\[\s*(?:CERRAR_CHAT|FIN_CHAT|CERRAR_CONVERSACION|CERRAR_CONVERSACIÓN|"
    r"DAR_POR_FINALIZADO|CONVERSACION_FINALIZADA)\b[^\]]*\]\]",
    flags=re.IGNORECASE,
)


def resolve_colleague_agent(
    target_token: str,
    candidates: List[BoardroomAgent],
) -> Optional[BoardroomAgent]:
    """Resuelve un agente colega por nombre, primer nombre, cargo o departamento."""
    tok_low = (target_token or "").strip().lower()
    if not tok_low or not candidates:
        return None
    for a in candidates:
        name_low = (a.name or "").strip().lower()
        if name_low and (tok_low == name_low or tok_low in name_low or name_low in tok_low):
            return a
    for a in candidates:
        first_name = (a.name or "").strip().split()[0].lower() if (a.name or "").strip() else ""
        if first_name and len(first_name) >= 2 and (tok_low == first_name or first_name in tok_low):
            return a
    for a in candidates:
        role_low = (a.role_title or "").strip().lower()
        if role_low and (tok_low in role_low or role_low in tok_low):
            return a
    for a in candidates:
        dept_low = (a.department or "").strip().lower()
        if dept_low and (tok_low in dept_low or dept_low in tok_low):
            return a
    return None


def extract_agent_messages(
    raw_content: str,
    sender: BoardroomAgent,
    active_agents: List[BoardroomAgent],
    max_messages: int = 3,
) -> List[Dict[str, Any]]:
    """Extrae etiquetas [[MENSAJE_AGENTE: Colega | Mensaje]] o [[CONSULTAR_AGENTE: Colega | Mensaje]]."""
    if not raw_content:
        return []
    matches = re.findall(
        r"\[\[(?:MENSAJE_AGENTE|CONSULTAR_AGENTE)\s*:\s*(.*?)\]\]",
        raw_content,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if not matches:
        return []

    candidates = [a for a in active_agents if a.is_active and a.id != sender.id]
    if not candidates:
        return []

    results: List[Dict[str, Any]] = []
    seen: set[Tuple[Any, str]] = set()
    for block in matches:
        if "|" not in block:
            continue
        target_token, msg_body = block.split("|", 1)
        target_token = target_token.strip()
        msg_body = msg_body.strip()
        if not target_token or not msg_body:
            continue
        target_agent = resolve_colleague_agent(target_token, candidates)
        if not target_agent:
            continue
        dedup_key = (target_agent.id, msg_body.lower()[:120])
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        results.append(
            {
                "target_token": target_token,
                "target_agent": target_agent,
                "message": msg_body,
            }
        )
        if len(results) >= max_messages:
            break
    return results


def _strip_accents_same_len(text: str) -> str:
    """Elimina tildes conservando exactamente 1 carácter por posición para mantener offsets."""
    out: List[str] = []
    for ch in text:
        decomposed = unicodedata.normalize("NFD", ch)
        base = next((c for c in decomposed if unicodedata.category(c) != "Mn"), ch)
        out.append(base)
    return "".join(out)


def _serialize_turn_queue(queue: List[BoardroomAgent]) -> List[Dict[str, Any]]:
    """Serializa la cola de turnos pendiente para eventos SSE/WS y respuestas REST."""
    return [
        {
            "agent_id": str(a.id),
            "agent_name": a.name,
            "agent_role": getattr(a, "role_title", "") or "",
            "avatar_emoji": getattr(a, "avatar_emoji", None) or "🤖",
            "avatar_color": getattr(a, "avatar_color", None) or "#6366f1",
        }
        for a in queue
    ]


def _mention_context_snippet(text: str, pos: int, max_chars: int = 400) -> str:
    """Extrae la línea (o ventana) que contiene la etiqueta @Nombre, como contexto para el agente etiquetado."""
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    if end == -1:
        end = len(text)
    snippet = text[start:end].strip()
    if len(snippet) > max_chars:
        lo = max(0, pos - start - max_chars // 2)
        snippet = snippet[lo : lo + max_chars].strip()
    return snippet


def extract_agent_mentions(
    raw_content: str,
    sender: Optional[BoardroomAgent],
    candidates: List[BoardroomAgent],
    max_messages: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """Extrae etiquetas visibles ``@Nombre`` / ``@PrimerNombre`` escritas por un usuario o agente.

    Devuelve, en orden exacto de aparición en el texto, un dict por agente etiquetado:
    ``target_agent``, ``target_token`` (p. ej. ``"@Laura"``) y ``message``
    (la línea que contiene la etiqueta, como contexto de la alusión).
    Nunca incluye al propio ``sender`` (si se provee) ni repite agentes.
    """
    if not raw_content or not candidates:
        return []
    sender_id = getattr(sender, "id", None) if sender is not None else None
    pool = [
        a for a in candidates
        if getattr(a, "is_active", True) and (sender_id is None or a.id != sender_id)
    ]
    if not pool:
        return []

    normalized_content = _strip_accents_same_len(raw_content)
    hits: List[Tuple[int, BoardroomAgent, str]] = []
    for a in pool:
        full_name = (a.name or "").strip()
        first_name = full_name.split()[0] if full_name else ""
        earliest: Optional[Tuple[int, str]] = None
        for token in dict.fromkeys([full_name, first_name]):
            if len(token) < 2:
                continue
            norm_token = _strip_accents_same_len(token)
            # (?<![\w@]) evita falsos positivos tipo email (ana@laura.com).
            match = re.search(
                rf"(?<![\w@])@{re.escape(norm_token)}\b",
                normalized_content,
                flags=re.IGNORECASE,
            )
            if match and (earliest is None or match.start() < earliest[0]):
                earliest = (match.start(), token)
        if earliest is not None:
            hits.append((earliest[0], a, earliest[1]))

    hits.sort(key=lambda h: h[0])
    results: List[Dict[str, Any]] = []
    for pos, target_agent, token in hits:
        results.append(
            {
                "target_token": f"@{token}",
                "target_agent": target_agent,
                "message": _mention_context_snippet(raw_content, pos),
            }
        )
        if max_messages is not None and len(results) >= max_messages:
            break
    return results


def extract_agent_continuation(
    raw_content: str,
    sender: BoardroomAgent,
    active_agents: List[BoardroomAgent],
) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Detecta si un agente quiere continuar el diálogo 1 a 1 o cerrarlo.

    Devuelve ``(siguiente_turno, cerrado)``. ``siguiente_turno`` es ``None`` si el
    agente no pidió continuar. Las etiquetas reconocidas son::

        [[CONTINUAR_CHAT: NombreDelColega | Mensaje]]
        [[RESPONDER_AGENTE: NombreDelColega | Mensaje]]
        [[MENSAJE_AGENTE: NombreDelColega | Mensaje]]

    y para cerrar el flujo::

        [[CERRAR_CHAT]]  [[FIN_CHAT]]  [[CERRAR_CONVERSACION]]
    """
    if not raw_content:
        return None, False

    closed = bool(_AGENT_CLOSE_TAG_RE.search(raw_content))
    candidates = [a for a in active_agents if a.is_active and a.id != sender.id]
    if not candidates:
        return None, closed

    for block in _AGENT_CONTINUE_TAG_RE.findall(raw_content):
        if "|" not in block:
            continue
        target_token, msg_body = block.split("|", 1)
        target_token = target_token.strip()
        msg_body = msg_body.strip()
        if not target_token or not msg_body:
            continue
        target_agent = resolve_colleague_agent(target_token, candidates)
        if not target_agent:
            continue
        return (
            {
                "target_token": target_token,
                "target_agent": target_agent,
                "message": msg_body,
            },
            closed,
        )
    return None, closed


def strip_agent_message_tags(raw_content: str) -> str:
    """Elimina etiquetas de mensaje/continuación/cierre entre agentes de un texto."""
    if not raw_content:
        return ""
    cleaned = _AGENT_CONTINUE_TAG_RE.sub("", raw_content)
    cleaned = _AGENT_CLOSE_TAG_RE.sub("", cleaned)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def format_agent_exchange_transcript(result: Dict[str, Any]) -> str:
    """Formatea el diálogo completo (o el último intercambio) para inyectarlo como contexto."""
    exchanges = result.get("exchanges") or []
    if not exchanges:
        return (
            f"**{result.get('to_agent_name', 'Colega')} "
            f"({result.get('to_agent_role', '')})** respondió:\n{result.get('reply', '')}"
        ).strip()
    lines: List[str] = []
    for ex in exchanges:
        lines.append(
            f"- **{ex.get('from_agent_name')} ({ex.get('from_agent_role')}) → "
            f"{ex.get('to_agent_name')} ({ex.get('to_agent_role')}):** {ex.get('message')}"
        )
        lines.append(
            f"  **Respuesta de {ex.get('to_agent_name')} ({ex.get('to_agent_role')}):** "
            f"{ex.get('reply')}"
        )
    return "\n".join(lines)


async def _find_or_create_inter_agent_thread(
    db: AsyncSession,
    company: BoardroomCompany,
    account_uuid: UUID,
    sender_agent: BoardroomAgent,
    recipient_agent: BoardroomAgent,
    thread: Optional[BoardroomChatThread] = None,
    thread_title: Optional[str] = None,
) -> BoardroomChatThread:
    """Obtiene o crea el hilo 1 a 1 compartido entre dos agentes de la empresa."""
    if thread is not None:
        invited = [str(x) for x in (thread.invited_agent_ids or [])]
        changed = False
        for participant_id in (sender_agent.id, recipient_agent.id):
            if participant_id != thread.agent_id and str(participant_id) not in invited:
                invited.append(str(participant_id))
                changed = True
        if changed:
            thread.invited_agent_ids = invited
            thread.updated_at = datetime.now(timezone.utc)
            db.add(thread)
            await db.flush()
        return thread

    if thread_title:
        new_thread = BoardroomChatThread(
            company_id=company.id,
            agent_id=sender_agent.id,
            account_id=account_uuid,
            title=thread_title.strip()[:200],
            invited_agent_ids=[str(recipient_agent.id)],
        )
        db.add(new_thread)
        await db.flush()
        return new_thread

    # Reutilizar hilo 1 a 1 de coordinación existente entre este par de agentes
    stmt = (
        select(BoardroomChatThread)
        .where(
            BoardroomChatThread.company_id == company.id,
            BoardroomChatThread.account_id == account_uuid,
        )
        .order_by(BoardroomChatThread.updated_at.desc())
    )
    existing_threads = list((await db.execute(stmt)).scalars().all())
    pair_ids = {str(sender_agent.id), str(recipient_agent.id)}
    for t in existing_threads:
        if not (t.title or "").startswith("🤝"):
            continue
        if (t.title or "").startswith("🤝 Heartbeat"):
            continue
        t_participants = {str(t.agent_id)} | {str(x) for x in (t.invited_agent_ids or [])}
        if t_participants == pair_ids:
            return t

    created = BoardroomChatThread(
        company_id=company.id,
        agent_id=sender_agent.id,
        account_id=account_uuid,
        title=f"🤝 {sender_agent.name} ↔ {recipient_agent.name}"[:200],
        invited_agent_ids=[str(recipient_agent.id)],
    )
    db.add(created)
    await db.flush()
    return created


async def _send_agent_to_agent_message_once(
    db: AsyncSession,
    account_id: str,
    company: BoardroomCompany,
    sender_agent: BoardroomAgent,
    recipient_agent: BoardroomAgent,
    message_text: str,
    *,
    thread: Optional[BoardroomChatThread] = None,
    thread_title: Optional[str] = None,
    context_label: str = "chat",
    meeting_memory: str = "",
    engine: Optional[str] = None,
    engine_model: Optional[str] = None,
    allow_continuation: bool = False,
    is_final_turn: bool = False,
) -> Tuple[Dict[str, Any], BoardroomChatThread]:
    """Ejecuta un único intercambio 1 a 1 y devuelve el resultado junto al hilo compartido."""
    account_uuid = UUID(account_id)
    clean_msg = (message_text or "").strip()
    if not clean_msg:
        raise ValueError("El mensaje entre agentes no puede estar vacío.")

    shared_thread = await _find_or_create_inter_agent_thread(
        db=db,
        company=company,
        account_uuid=account_uuid,
        sender_agent=sender_agent,
        recipient_agent=recipient_agent,
        thread=thread,
        thread_title=thread_title,
    )

    # Cargar historial reciente del hilo antes de insertar el nuevo mensaje
    hist_stmt = (
        select(BoardroomDirectMessage)
        .where(
            BoardroomDirectMessage.thread_id == shared_thread.id,
            BoardroomDirectMessage.account_id == account_uuid,
        )
        .order_by(BoardroomDirectMessage.created_at.desc())
        .limit(16)
    )
    recent_msgs = list((await db.execute(hist_stmt)).scalars().all())
    recent_msgs.reverse()

    origin_badge = " *(durante Heartbeat)*" if context_label == "heartbeat" else ""
    sender_content = f"📩 **[Para {recipient_agent.name} — {recipient_agent.role_title}]{origin_badge}**\n\n{clean_msg}"

    sent_msg = BoardroomDirectMessage(
        company_id=company.id,
        agent_id=shared_thread.agent_id,
        thread_id=shared_thread.id,
        speaker_agent_id=sender_agent.id,
        account_id=account_uuid,
        role="agent",
        content=sender_content,
    )
    sent_msg = await _persist_direct_message(db, sent_msg, touch_thread=shared_thread)

    # Preparar motor LLM / ACP para recipient_agent
    llm = None
    acp_engine_id = _should_use_acp(engine)
    if not acp_engine_id:
        llm = await _resolve_llm(account_id)
        acp_engine_id = _should_use_acp(engine, llm=llm)

    if not meeting_memory:
        meeting_memory = await load_company_meeting_memory(db=db, company_id=company.id, limit=4)

    system_content = _build_direct_chat_system_prompt(
        company=company,
        agent=recipient_agent,
        meeting_memory=meeting_memory,
        allow_agent_messaging=False,
        allow_acta_tools=_tag_tools_enabled(acp_engine_id),
    )
    context_note = (
        "Esta coordinación ocurre durante un ciclo de Heartbeat Autónomo para desarrollar o alinear entregables del equipo."
        if context_label == "heartbeat"
        else "Esta coordinación ocurre en tiempo real a través del chat 1 a 1 interno del equipo."
    )
    system_content += (
        "\n\n=== MODO COORDINACIÓN ENTRE AGENTES (CHAT 1 A 1 INTERNO) ===\n"
        f"- Quien te escribe ahora es tu colega **{sender_agent.name}** ({sender_agent.role_title}, {sender_agent.department or 'General'}).\n"
        f"- {context_note}\n"
        "- Responde directamente a tu colega desde tu rol con aportes concretos, técnicos, accionables y listos para integrar.\n"
        "- Sé claro, directo y colaborativo; no pidas confirmación al usuario humano.\n"
    )
    if allow_continuation:
        system_content += (
            "- Esta conversación puede continuar. Si necesitas que tu colega aclare, amplíe, valide o decida algo "
            "para cerrar bien el tema, añade al final de tu respuesta una línea con la etiqueta exacta:\n"
            "  [[CONTINUAR_CHAT: NombreDelColega | Tu siguiente mensaje concreto]]\n"
            f"- Cuando ya tengas lo necesario y no necesites más intercambios, finaliza con [[CERRAR_CHAT]].\n"
            "- No repitas información ya intercambiada ni alargues la conversación sin aportar valor."
        )
    elif is_final_turn:
        system_content += (
            "- Este es el último turno disponible de la conversación. Responde y cierra el tema sin emitir "
            "etiquetas de continuación."
        )
    else:
        system_content += "- No emitas etiquetas [[MENSAJE_AGENTE]] ni [[CONTINUAR_CHAT]]."

    agents_by_id = {a.id: a for a in (company.agents or [])}
    agents_by_id[sender_agent.id] = sender_agent
    agents_by_id[recipient_agent.id] = recipient_agent

    def _fmt_speaker(m: BoardroomDirectMessage) -> str:
        if m.role == "user":
            return "Director (Usuario)"
        sp = agents_by_id.get(m.speaker_agent_id or m.agent_id)
        return f"{sp.name} ({sp.role_title})" if sp else "Colega"

    user_prompt = (
        f"[MENSAJE 1 A 1 DE TU COLEGA {sender_agent.name} ({sender_agent.role_title})]\n"
        f"{clean_msg}\n\n"
        f"Responde ahora a {sender_agent.name} con tu aporte concreto desde tu rol ({recipient_agent.role_title})."
    )

    followup_item: Optional[Dict[str, Any]] = None
    closed = False
    raw_reply = ""

    try:
        if acp_engine_id:
            history_text = (
                "\n".join(f"- {_fmt_speaker(m)}: {m.content}" for m in recent_msgs[-14:])
                if recent_msgs
                else None
            )
            raw_reply = await _invoke_acp_engine(
                engine_id=acp_engine_id,
                thread_id=f"kogniboard-thread-{shared_thread.id}-{recipient_agent.id}",
                account_id=account_id,
                system_content=system_content,
                user_text=user_prompt,
                history_text=history_text,
                workspace_id=str(company.workspace_id) if company.workspace_id else None,
                engine_model=engine_model,
            )
        else:
            messages: List[Any] = [SystemMessage(content=system_content)]
            for m in recent_msgs[-14:]:
                sp_id = m.speaker_agent_id or m.agent_id
                if m.role == "agent" and sp_id == recipient_agent.id:
                    messages.append(AIMessage(content=m.content))
                else:
                    messages.append(HumanMessage(content=f"[{_fmt_speaker(m)}]: {m.content}"))
            messages.append(HumanMessage(content=user_prompt))

            response = await _invoke_llm_with_tools(
                account_id,
                llm,
                messages,
                workspace_id=str(company.workspace_id) if company.workspace_id else None,
                company_id=str(company.id),
            )
            raw_reply = response.content if hasattr(response, "content") else str(response)
            if isinstance(raw_reply, list):
                raw_reply = "\n".join(
                    p.get("text", "") if isinstance(p, dict) else str(p) for p in raw_reply
                )
        reply_text = strip_agent_message_tags((raw_reply or "").strip()) or (
            f"Recibido, {sender_agent.name}. Quedo alineado desde {recipient_agent.role_title}."
        )
    except Exception as exc:
        logger.error(
            f"[KogniBoard A2A] Error en respuesta de {recipient_agent.name} a {sender_agent.name}: {exc}",
            exc_info=True,
        )
        reply_text = f"Tuve un problema técnico al responder a {sender_agent.name}: {exc}"

    if allow_continuation and raw_reply:
        active_for_continuation = [a for a in (company.agents or []) if a.is_active]
        if not any(a.id == sender_agent.id for a in active_for_continuation):
            active_for_continuation.append(sender_agent)
        if not any(a.id == recipient_agent.id for a in active_for_continuation):
            active_for_continuation.append(recipient_agent)
        followup_item, closed = extract_agent_continuation(
            raw_reply, recipient_agent, active_for_continuation
        )
        if followup_item and followup_item["target_agent"].id == recipient_agent.id:
            followup_item = None

    reply_text, reply_artifact_md = _split_chat_artifact(reply_text)

    reply_msg = BoardroomDirectMessage(
        company_id=company.id,
        agent_id=shared_thread.agent_id,
        thread_id=shared_thread.id,
        speaker_agent_id=recipient_agent.id,
        account_id=account_uuid,
        role="agent",
        content=reply_text,
        artifact_markdown=reply_artifact_md,
    )
    reply_msg = await _persist_direct_message(db, reply_msg, touch_thread=shared_thread)

    result = {
        "thread_id": str(shared_thread.id),
        "thread_title": shared_thread.title,
        "from_agent_id": str(sender_agent.id),
        "from_agent_name": sender_agent.name,
        "from_agent_role": sender_agent.role_title,
        "from_agent_emoji": sender_agent.avatar_emoji or "🤖",
        "to_agent_id": str(recipient_agent.id),
        "to_agent_name": recipient_agent.name,
        "to_agent_role": recipient_agent.role_title,
        "to_agent_emoji": recipient_agent.avatar_emoji or "🤖",
        "message": clean_msg,
        "reply": reply_text,
        "reply_artifact_markdown": reply_artifact_md,
        "sender_message_id": str(sent_msg.id),
        "reply_message_id": str(reply_msg.id),
        "created_at": reply_msg.created_at.isoformat() if reply_msg.created_at else datetime.now(timezone.utc).isoformat(),
        "closed": closed,
        "followup_requested": bool(followup_item),
        "followup_target_id": str(followup_item["target_agent"].id) if followup_item else None,
        "followup_target_name": followup_item["target_agent"].name if followup_item else None,
        "followup_message": followup_item["message"] if followup_item else None,
    }
    return result, shared_thread


async def send_agent_to_agent_message(
    db: AsyncSession,
    account_id: str,
    company: BoardroomCompany,
    sender_agent: BoardroomAgent,
    recipient_agent: BoardroomAgent,
    message_text: str,
    *,
    max_turns: int = 1,
    thread: Optional[BoardroomChatThread] = None,
    thread_title: Optional[str] = None,
    context_label: str = "chat",
    meeting_memory: str = "",
    engine: Optional[str] = None,
    engine_model: Optional[str] = None,
) -> Dict[str, Any]:
    """Coordina un diálogo 1 a 1 entre dos agentes.

    Con ``max_turns > 1`` la conversación continúa automáticamente mientras los
    agentes pidan seguir con ``[[CONTINUAR_CHAT: Colega | mensaje]]``. El flujo se
    detiene cuando un agente emite ``[[CERRAR_CHAT]]``, cuando no solicita
    continuación o al alcanzar ``max_turns`` (protección anti-bucle). Con
    ``max_turns <= 0`` no hay límite de turnos: solo se detiene por cierre o
    porque el agente no pide continuar.
    """
    unlimited_turns = max_turns is None or int(max_turns) <= 0
    total_turns = (
        None
        if unlimited_turns
        else max(1, min(int(max_turns), MAX_AGENT_DIALOGUE_TURNS))
    )
    if not meeting_memory:
        meeting_memory = await load_company_meeting_memory(
            db=db, company_id=company.id, limit=4
        )

    available_agents = {a.id: a for a in (company.agents or []) if a.is_active}
    available_agents[sender_agent.id] = sender_agent
    available_agents[recipient_agent.id] = recipient_agent

    exchanges: List[Dict[str, Any]] = []
    current_sender = sender_agent
    current_recipient = recipient_agent
    current_text = (message_text or "").strip()
    active_thread = thread
    stop_reason = "single_turn"

    turn_idx = 0
    while True:
        allow_continuation = unlimited_turns or turn_idx < total_turns - 1
        is_final_turn = (not unlimited_turns) and turn_idx == total_turns - 1
        result, active_thread = await _send_agent_to_agent_message_once(
            db=db,
            account_id=account_id,
            company=company,
            sender_agent=current_sender,
            recipient_agent=current_recipient,
            message_text=current_text,
            thread=active_thread,
            thread_title=thread_title if turn_idx == 0 else None,
            context_label=context_label,
            meeting_memory=meeting_memory,
            engine=engine,
            engine_model=engine_model,
            allow_continuation=allow_continuation,
            is_final_turn=is_final_turn,
        )
        exchanges.append(result)

        if not allow_continuation:
            stop_reason = "agent_closed" if result.get("closed") else "max_turns"
            break
        if result.get("closed"):
            stop_reason = "agent_closed"
            break
        if not result.get("followup_requested"):
            stop_reason = "no_followup"
            break

        next_target = available_agents.get(
            UUID(result["followup_target_id"]) if result.get("followup_target_id") else None
        )
        # Mantener el diálogo 1 a 1: solo se permite responder al agente que acaba de escribir.
        if not next_target or next_target.id != current_sender.id:
            stop_reason = "invalid_target"
            break

        # El agente que acaba de responder toma la palabra y escribe a su colega.
        current_sender = current_recipient
        current_recipient = next_target
        current_text = result.get("followup_message") or ""
        turn_idx += 1

    first_exchange = exchanges[0]
    last_exchange = exchanges[-1]
    aggregate = dict(first_exchange)
    aggregate.update(
        {
            "reply": last_exchange["reply"],
            "reply_message_id": last_exchange["reply_message_id"],
            "created_at": last_exchange["created_at"],
            "closed": last_exchange.get("closed", False),
            "stop_reason": stop_reason,
            "num_turns": len(exchanges),
            "exchanges": exchanges,
            "followup_requested": last_exchange.get("followup_requested", False),
            "followup_message": last_exchange.get("followup_message"),
        }
    )

    if memory_bridge.memory_enabled(company):
        try:
            await memory_bridge.ingest_event(
                account_id=account_id,
                company=company,
                source_type="agent_conversation",
                source_id=(
                    aggregate.get("reply_message_id")
                    or aggregate.get("thread_id")
                    or aggregate.get("sender_message_id")
                    or aggregate.get("thread_title")
                    or "agent-conversation"
                ),
                source_title=aggregate.get("thread_title") or "Conversación entre agentes",
                content=format_agent_exchange_transcript(aggregate),
                participants=[
                    aggregate.get("from_agent_name") or sender_agent.name,
                    aggregate.get("to_agent_name") or recipient_agent.name,
                ],
                occurred_at=aggregate.get("created_at"),
                extra_metadata={
                    "thread_id": aggregate.get("thread_id"),
                    "context_label": context_label,
                    "num_turns": aggregate.get("num_turns"),
                    "stop_reason": aggregate.get("stop_reason"),
                    "closed": aggregate.get("closed"),
                },
            )
        except Exception as memory_exc:
            logger.warning("[KogniBoard Memory] Conversación entre agentes no reenviada a memoria: %s", memory_exc)
    return aggregate


async def run_agent_conversation(
    db: AsyncSession,
    account_id: str,
    company: BoardroomCompany,
    from_agent: BoardroomAgent,
    to_agent: BoardroomAgent,
    initial_message: str,
    *,
    rounds: int = 1,
    thread: Optional[BoardroomChatThread] = None,
    thread_title: Optional[str] = None,
    context_label: str = "manual",
    engine: Optional[str] = None,
    engine_model: Optional[str] = None,
) -> Dict[str, Any]:
    """Inicia una conversación 1 a 1 que continúa hasta que los agentes decidan cerrarla."""
    total_rounds = max(1, min(int(rounds or 1), MAX_AGENT_DIALOGUE_TURNS))
    result = await send_agent_to_agent_message(
        db=db,
        account_id=account_id,
        company=company,
        sender_agent=from_agent,
        recipient_agent=to_agent,
        message_text=initial_message.strip(),
        max_turns=total_rounds,
        thread=thread,
        thread_title=thread_title,
        context_label=context_label,
        engine=engine,
        engine_model=engine_model,
    )
    return {
        "thread_id": result["thread_id"],
        "thread_title": result["thread_title"],
        "exchanges": result["exchanges"],
        "closed": result["closed"],
        "stop_reason": result["stop_reason"],
        "num_turns": result["num_turns"],
    }


def _serialize_direct_message(msg: BoardroomDirectMessage) -> Dict[str, Any]:
    return {
        "id": str(msg.id),
        "company_id": str(msg.company_id),
        "agent_id": str(msg.agent_id),
        "thread_id": str(msg.thread_id) if msg.thread_id else None,
        "speaker_agent_id": str(msg.speaker_agent_id) if msg.speaker_agent_id else None,
        "role": msg.role,
        "content": msg.content,
        "artifact_markdown": getattr(msg, "artifact_markdown", None),
        "attachments": list(getattr(msg, "attachments", None) or []),
        "sources": list(getattr(msg, "sources", None) or []),
        "tool_calls": list(getattr(msg, "tool_calls", None) or []),
        "channel": "chat",
        "created_at": msg.created_at.isoformat() if msg.created_at else datetime.now(timezone.utc).isoformat(),
    }


def _select_group_responders(
    participants: List[BoardroomAgent],
    user_text: str,
    company_agents: Optional[List[BoardroomAgent]] = None,
) -> List[BoardroomAgent]:
    """Si el usuario etiqueta @Nombre a uno o más agentes, devuelve una cola ordenada según el orden de aparición en el mensaje; si no, responden los participantes."""
    pool: List[BoardroomAgent] = list(participants)
    seen = {p.id for p in pool}
    for cand in (company_agents or []):
        if getattr(cand, "is_active", True) and cand.id not in seen:
            pool.append(cand)
            seen.add(cand.id)

    hits = extract_agent_mentions(user_text or "", sender=None, candidates=pool, max_messages=None)
    if hits:
        return [item["target_agent"] for item in hits]
    return list(participants)


async def stream_direct_chat_turn(
    db: AsyncSession,
    account_id: str,
    company: BoardroomCompany,
    agent: BoardroomAgent,
    user_text: str,
    history_messages: List[BoardroomDirectMessage],
    engine: Optional[str] = None,
    engine_model: Optional[str] = None,
    image_base64: Optional[str] = None,
    image_mime_type: Optional[str] = "image/jpeg",
    attachments: Optional[List[Dict[str, Any]]] = None,
    selected_context: Optional[List[Dict[str, Any]]] = None,
    invited_agents: Optional[List[BoardroomAgent]] = None,
    chat_thread_id: Optional[UUID] = None,
    thread_owner_agent_id: Optional[UUID] = None,
):
    """Generador asíncrono SSE para streaming en tiempo real en chat 1 a 1 o grupal (ACP y LLM nativo)."""
    llm = None
    acp_engine_id = _should_use_acp(engine)
    if not acp_engine_id:
        llm = await _resolve_llm(account_id)
        acp_engine_id = _should_use_acp(engine, llm=llm)

    context_text = ""
    if selected_context:
        context_text = await resolve_selected_context_text(
            db=db,
            account_id=account_id,
            selected_context=selected_context,
            query_text=user_text,
        )

    attachments_block, resolved_images, display_tags = _prepare_attachments_and_image(
        attachments=attachments,
        image_base64=image_base64,
        image_mime_type=image_mime_type,
        context_text=context_text,
    )

    skills_block, _matched_skills = await _resolve_slash_skills_block(
        user_text=user_text,
        account_id=account_id,
        company=company,
    )
    if skills_block:
        attachments_block = (
            f"{skills_block}\n\n{attachments_block}".strip()
            if attachments_block
            else skills_block
        )

    vision_warning: Optional[str] = None
    if resolved_images:
        llm, supports_vision, model_label = await _ensure_vision_support(account_id, llm, acp_engine_id)
        if not supports_vision:
            vision_warning = (
                f"El modelo actual ({model_label}) no soporta visión multimodal para analizar imágenes. "
                "Cambia a un modelo multimodal (ej. Antigravity, Gemini o GPT-4o) para que el agente pueda ver la imagen."
            )
            resolved_images = []

    saved_user_content = user_text.strip()
    if display_tags:
        saved_user_content = f"{saved_user_content}\n[{', '.join(display_tags)}]"
    if selected_context:
        saved_user_content = f"{saved_user_content}\n[📚 {len(selected_context)} contexto(s)]"

    account_uuid = UUID(account_id)
    msg_owner_agent_id = thread_owner_agent_id or agent.id
    stored_attachments = _serialize_attachments_for_storage(attachments)
    user_msg = BoardroomDirectMessage(
        company_id=company.id,
        agent_id=msg_owner_agent_id,
        thread_id=chat_thread_id,
        account_id=account_uuid,
        role="user",
        content=saved_user_content,
        attachments=stored_attachments,
    )
    user_msg = await _persist_direct_message(db, user_msg)

    yield {"type": "user_message", "message": _serialize_direct_message(user_msg)}
    if vision_warning:
        yield {"type": "warning", "message": vision_warning}

    meeting_memory = await load_company_meeting_memory(db=db, company_id=company.id, limit=5)

    # Construir lista deduplicada de participantes (anfitrión + invitados)
    participants: List[BoardroomAgent] = [agent]
    seen_ids = {agent.id}
    for inv in (invited_agents or []):
        if inv.id not in seen_ids:
            participants.append(inv)
            seen_ids.add(inv.id)

    active_company_agents = [a for a in (company.agents or []) if getattr(a, "is_active", True)]
    responding_agents = _select_group_responders(
        participants,
        user_text,
        company_agents=active_company_agents,
    )
    for r in responding_agents:
        if r.id not in seen_ids:
            participants.append(r)
            seen_ids.add(r.id)

    is_group = len(participants) > 1 or len(responding_agents) > 1

    agents_by_id: Dict[Any, BoardroomAgent] = {a.id: a for a in (company.agents or [])}
    for p in participants:
        agents_by_id[p.id] = p

    def _speaker_label(m: BoardroomDirectMessage) -> str:
        if m.role == "user":
            return "Usuario"
        sp = agents_by_id.get(m.speaker_agent_id or m.agent_id)
        return f"{sp.name} ({sp.role_title})" if sp else agent.name

    effective_user_prompt = user_text.strip()
    if attachments_block:
        effective_user_prompt = f"{attachments_block}\n\n[MENSAJE DEL USUARIO]\n{effective_user_prompt}"

    prior_history: List[BoardroomDirectMessage] = list(history_messages or [])
    working_history: List[BoardroomDirectMessage] = list(history_messages or [])
    same_turn_replies: List[Tuple[BoardroomAgent, str]] = []
    participants_summary = ", ".join(f"{p.name} ({p.role_title})" for p in participants)

    # Cola dinámica de turnos: los agentes etiquetados con @Nombre (por el usuario
    # o por otro agente) intervienen en el orden exacto de sus etiquetas.
    # Anti-bucle: cada agente entra como máximo una vez por turno del usuario.
    responder_queue: List[BoardroomAgent] = list(responding_agents)
    scheduled_ids = {a.id for a in responding_agents}
    mention_context: Dict[Any, Dict[str, Any]] = {}
    mention_invocations = 0
    MAX_MENTION_INVOCATIONS_PER_TURN = min(12, max(8, len(active_company_agents) + 2))

    def _enqueue_mentioned_agents(
        source_text: str,
        from_agent: BoardroomAgent,
        consulted_ids: Any = frozenset(),
    ) -> List[Dict[str, Any]]:
        nonlocal is_group, mention_invocations
        events: List[Dict[str, Any]] = []
        if mention_invocations >= MAX_MENTION_INVOCATIONS_PER_TURN:
            return events
        pool: List[BoardroomAgent] = list(participants)
        pool_ids = {p.id for p in pool}
        for cand in active_company_agents:
            if cand.id not in pool_ids:
                pool.append(cand)
                pool_ids.add(cand.id)
        added_any = False
        for item in extract_agent_mentions(source_text, from_agent, pool, max_messages=None):
            target = item["target_agent"]
            if (
                target.id in scheduled_ids
                or target.id in consulted_ids
                or mention_invocations >= MAX_MENTION_INVOCATIONS_PER_TURN
            ):
                continue
            scheduled_ids.add(target.id)
            responder_queue.append(target)
            mention_invocations += 1
            added_any = True
            mention_context[target.id] = {
                "from_agent_name": from_agent.name,
                "from_agent_role": from_agent.role_title,
                "snippet": item["message"],
            }
            if all(p.id != target.id for p in participants):
                participants.append(target)
                agents_by_id[target.id] = target
            is_group = True
            events.append(
                {
                    "type": "agent_mention",
                    "from_agent_id": str(from_agent.id),
                    "from_agent_name": from_agent.name,
                    "to_agent_id": str(target.id),
                    "to_agent_name": target.name,
                    "to_agent_role": target.role_title,
                    "to_agent_emoji": target.avatar_emoji or "🤖",
                    "snippet": item["message"],
                }
            )
        if added_any:
            events.append(
                {
                    "type": "turn_queue",
                    "current_agent_id": None,
                    "queue": _serialize_turn_queue(responder_queue),
                }
            )
        return events

    if len(responder_queue) > 1:
        yield {
            "type": "turn_queue",
            "current_agent_id": None,
            "queue": _serialize_turn_queue(responder_queue),
        }

    while responder_queue:
        responder = responder_queue.pop(0)
        participants_summary = ", ".join(f"{p.name} ({p.role_title})" for p in participants)
        yield {
            "type": "turn_queue",
            "current_agent_id": str(responder.id),
            "queue": _serialize_turn_queue(responder_queue),
        }
        yield {
            "type": "agent_start",
            "agent_id": str(responder.id),
            "agent_name": responder.name,
            "agent_role": responder.role_title,
            "avatar_emoji": responder.avatar_emoji or "🤖",
            "avatar_color": responder.avatar_color or "#6366f1",
        }

        # Etiquetas de herramientas usadas por este agente en este turno: se
        # guardan en el mensaje final para que sean clickeables y persistentes.
        turn_tool_calls: List[Dict[str, Any]] = []

        def _record_tool_start(name: str) -> None:
            turn_tool_calls.append({"name": name or "tool", "status": "running", "output": None})

        def _record_tool_end(name: str, status: str = "success", output: Optional[str] = None) -> None:
            normalized = "error" if status == "error" else "done"
            for item in reversed(turn_tool_calls):
                if item["name"] == (name or "tool") and item["status"] == "running":
                    item["status"] = normalized
                    item["output"] = output
                    return
            turn_tool_calls.append({"name": name or "tool", "status": normalized, "output": output})

        stream_source_collector = KogniBoardSourceCollector()
        stream_sources_block = stream_source_collector.collect_from_selected_context(selected_context)

        system_content = _build_direct_chat_system_prompt(
            company,
            responder,
            meeting_memory=meeting_memory,
            allow_acta_tools=_tag_tools_enabled(acp_engine_id),
        ) + KOGNIBOARD_CITATION_INSTRUCTIONS
        if stream_sources_block:
            system_content += f"\n\nFUENTES DEL CONTEXTO SELECCIONADO (cítalas como [1], [2], etc.):\n{stream_sources_block}"
        if is_group:
            system_content += (
                f"\n\n=== MODO CHAT GRUPAL ({len(participants)} AGENTES EN EQUIPO) ===\n"
                f"Participantes presentes en esta sala: {participants_summary}.\n"
                f"- Estás trabajando en equipo junto con el usuario y tus colegas arriba listados.\n"
                f"- Responde exclusivamente desde tu rol ({responder.role_title}) y aporta valor complementario.\n"
                f"- Si un colega ya respondió en este turno, construye sobre sus ideas, matiza o aporta la perspectiva de tu área sin repetir lo ya dicho.\n"
                f"- Nunca hables ni firmes en nombre de otro colega; puedes dirigirte a ellos por su nombre si coordinas acciones.\n"
                "- Para convocar a uno o más colegas, etiquétalos visiblemente escribiendo @SuNombre en tu texto "
                "(ej. '@Camila @Mario, ¿pueden revisar esto desde sus áreas?'): el sistema creará una cola de turnos "
                "y les dará la palabra en el mismo orden en que los etiquetes.\n"
            )

        turn_prompt = effective_user_prompt
        if is_group and same_turn_replies:
            colleagues_block = "\n\n".join(
                f"- {col.name} ({col.role_title}):\n{txt}"
                for col, txt in same_turn_replies
            )
            turn_prompt = (
                f"[MENSAJE DEL USUARIO]\n{effective_user_prompt}\n\n"
                f"[INTERVENCIONES PREVIAS DE TUS COLEGAS EN ESTE MISMO TURNO]\n{colleagues_block}\n\n"
                f"Ahora responde tú como {responder.name} ({responder.role_title}), complementando al equipo."
            )

        _invocation = mention_context.get(responder.id)
        if _invocation:
            turn_prompt = (
                f"[TE ETIQUETÓ UN COLEGA] {_invocation['from_agent_name']} ({_invocation['from_agent_role']}) "
                f"te escribió en este chat: \"{_invocation['snippet']}\"\n"
                "Responde a esa alusión directamente desde tu rol, en este mismo chat.\n\n"
                f"{turn_prompt}"
            )

        full_text = ""
        try:
            if acp_engine_id:
                from core.acp_client import acp_pool
                from core.agent_engines import get_engine_spec, _resolve_engine_command

                spec = get_engine_spec(acp_engine_id)
                resolved_cmd = _resolve_engine_command(spec)
                if not resolved_cmd:
                    raise RuntimeError(f"El motor ACP '{acp_engine_id}' no está disponible en este servidor.")

                if chat_thread_id:
                    thread_id = (
                        f"kogniboard-thread-{chat_thread_id}-{responder.id}"
                        if is_group
                        else f"kogniboard-thread-{chat_thread_id}"
                    )
                else:
                    thread_id = f"kogniboard-grp-{agent.id}-{responder.id}" if is_group else f"kogniboard-dm-{agent.id}"
                thread_lock = acp_pool.get_thread_lock(spec.id, thread_id)
                recent_hist = prior_history[-24:]
                history_text = (
                    "\n".join(f"- {_speaker_label(m)}: {_chat_history_content(m)}" for m in recent_hist)
                    if recent_hist
                    else None
                )

                async with thread_lock:
                    client, acp_session_id, is_new_session = await acp_pool.ensure_session(
                        engine_id=spec.id,
                        command=resolved_cmd,
                        thread_id=thread_id,
                        account_id=account_id,
                        workspace_id=str(company.workspace_id) if company.workspace_id else None,
                    )

                    if engine_model:
                        try:
                            await client.set_model(acp_session_id, engine_model)
                        except Exception as exc:
                            logger.warning(f"[KogniBoard ACP:{spec.id}] No se pudo fijar modelo {engine_model}: {exc}")

                    if is_new_session:
                        ws_note = (
                            f"\nWORKSPACE ASOCIADO DEL EQUIPO: workspace_id={company.workspace_id}\n"
                            "- Las notas, tareas, eventos de calendario o documentos que crees o consultes "
                            "con el servidor MCP `kognitoai` deben corresponder a este workspace_id. "
                            "EXCEPCIÓN OBLIGATORIA DE AGENDA: para comprobar disponibilidad y conflictos usa "
                            "`boardroom_list_agenda` y `boardroom_find_free_slots`, que muestran tareas y eventos "
                            "de TODOS los workspaces accesibles; nunca agendes algo que se solape con otro workspace."
                            if company.workspace_id
                            else ""
                        )
                        parts = [
                            "[INSTRUCCIONES DE ROL EN KOGNIBOARD]",
                            system_content,
                            ACP_KOGNITO_TOOLS_NOTE + ws_note,
                            "[FIN DE INSTRUCCIONES DE ROL]",
                        ]
                        if history_text:
                            parts.append(f"[HISTORIAL PREVIO DE LA CONVERSACIÓN]\n{history_text}\n[FIN DEL HISTORIAL]")
                        parts.append(f"[MENSAJE ACTUAL]\n{turn_prompt}")
                        prompt_text = "\n\n".join(parts)
                    else:
                        if is_group:
                            # Incluir mensajes recientes del hilo (usuario y colegas) desde la última vez que habló este agente
                            missed: List[str] = []
                            for m in reversed(prior_history[-24:]):
                                if m.role == "agent" and (m.speaker_agent_id or m.agent_id) == responder.id:
                                    break
                                missed.append(f"- {_speaker_label(m)}: {_chat_history_content(m)}")
                            missed.reverse()
                            if missed:
                                prompt_text = (
                                    "[MENSAJES RECIENTES DEL HILO DESDE TU ÚLTIMA INTERVENCIÓN]\n"
                                    + "\n".join(missed)
                                    + f"\n\n[TURNO ACTUAL]\n{turn_prompt}"
                                )
                            else:
                                prompt_text = turn_prompt
                        else:
                            prompt_text = turn_prompt

                    prompt_blocks: List[Dict[str, Any]] = [{"type": "text", "text": prompt_text}]
                    for img_b64, img_mime in resolved_images:
                        prompt_blocks.append(
                            {
                                "type": "image",
                                "mimeType": img_mime,
                                "data": img_b64,
                            }
                        )
                    async for event in client.prompt_stream(acp_session_id, prompt_blocks):
                        if event.kind == "thought_delta" and event.text:
                            yield {"type": "reasoning", "agent_id": str(responder.id), "delta": event.text}
                        elif event.kind == "tool_start":
                            _record_tool_start(event.tool_name or "tool")
                            yield {
                                "type": "tool_start",
                                "agent_id": str(responder.id),
                                "tool_name": event.tool_name or "tool",
                            }
                        elif event.kind == "tool_end":
                            tool_output = _tool_output_for_ui(getattr(event, "tool_result", None))
                            tool_status = event.tool_status or "success"
                            _record_tool_end(event.tool_name or "tool", tool_status, tool_output)
                            yield {
                                "type": "tool_end",
                                "agent_id": str(responder.id),
                                "tool_name": event.tool_name or "tool",
                                "status": tool_status,
                                "output": tool_output,
                            }
                        elif event.kind == "text_delta" and event.text:
                            full_text += event.text
                            yield {"type": "delta", "agent_id": str(responder.id), "delta": event.text}
            else:
                messages: List[Any] = [SystemMessage(content=system_content)]
                for m in prior_history[-24:]:
                    if m.role == "user":
                        messages.append(HumanMessage(content=m.content))
                    else:
                        sp_id = m.speaker_agent_id or m.agent_id
                        if is_group and sp_id != responder.id:
                            messages.append(HumanMessage(content=f"[{_speaker_label(m)}]: {_chat_history_content(m)}"))
                        else:
                            messages.append(AIMessage(content=_chat_history_content(m)))
                if resolved_images:
                    messages.append(
                        HumanMessage(
                            content=[
                                {"type": "text", "text": turn_prompt},
                                *(
                                    {
                                        "type": "image_url",
                                        "image_url": {"url": f"data:{img_mime};base64,{img_b64}"},
                                    }
                                    for img_b64, img_mime in resolved_images
                                ),
                            ]
                        )
                    )
                else:
                    messages.append(HumanMessage(content=turn_prompt))

                native_tools_used = False
                tool_events = 0
                try:
                    async for kind, payload in _stream_llm_with_tools(
                        account_id,
                        llm,
                        messages,
                        workspace_id=str(company.workspace_id) if company.workspace_id else None,
                        company_id=str(company.id),
                        source_collector=stream_source_collector,
                    ):
                        if kind == "fallback":
                            break
                        native_tools_used = True
                        if kind == "delta":
                            piece = payload or ""
                            if piece:
                                full_text += piece
                                yield {"type": "delta", "agent_id": str(responder.id), "delta": piece}
                        elif kind == "final":
                            final_text = payload or ""
                            if final_text and not full_text:
                                full_text = final_text
                                yield {"type": "delta", "agent_id": str(responder.id), "delta": final_text}
                        elif kind == "tool_start":
                            tool_events += 1
                            _record_tool_start(payload or "tool")
                            yield {
                                "type": "tool_start",
                                "agent_id": str(responder.id),
                                "tool_name": payload or "tool",
                            }
                        elif kind == "tool_end":
                            tool_events += 1
                            if isinstance(payload, dict):
                                end_name = payload.get("name") or "tool"
                                end_output = payload.get("output")
                            else:
                                end_name = payload or "tool"
                                end_output = None
                            _record_tool_end(end_name, "success", end_output)
                            yield {
                                "type": "tool_end",
                                "agent_id": str(responder.id),
                                "tool_name": end_name,
                                "status": "success",
                                "output": end_output,
                            }
                except Exception as tools_exc:
                    if tool_events or full_text:
                        raise tools_exc
                    logger.warning(
                        f"Tool-calling nativo falló en KogniBoard ({tools_exc}). Usando streaming clásico..."
                    )
                    native_tools_used = False

                if not native_tools_used:
                    try:
                        async for chunk in llm.astream(messages):
                            piece = chunk.content if hasattr(chunk, "content") else str(chunk)
                            if isinstance(piece, list):
                                piece = "".join(
                                    p.get("text", "") if isinstance(p, dict) else str(p)
                                    for p in piece
                                )
                            if piece:
                                full_text += piece
                                yield {"type": "delta", "agent_id": str(responder.id), "delta": piece}
                    except Exception as stream_exc:
                        if full_text:
                            raise stream_exc
                        logger.warning(f"Streaming nativo falló en KogniBoard ({stream_exc}). Usando fallback...")
                        response = await _invoke_llm_with_fallback(account_id, llm, messages)
                        raw = response.content if hasattr(response, "content") else str(response)
                        if isinstance(raw, list):
                            raw = "\n".join(
                                p.get("text", "") if isinstance(p, dict) else str(p)
                                for p in raw
                            )
                        full_text = (raw or "").strip()
                        if full_text:
                            yield {"type": "delta", "agent_id": str(responder.id), "delta": full_text}

            reply_text = full_text.strip() or "Recibido. ¿En qué aspecto puntual quieres que profundicemos?"
        except Exception as exc:
            logger.error(f"Error en streaming chat con {responder.name}: {exc}", exc_info=True)
            reply_text = full_text.strip() or f"Tuve un problema técnico al conectar con el motor de IA: {exc}"
            yield {"type": "error", "agent_id": str(responder.id), "detail": str(exc)}

        # Mecanismo clásico por etiquetas de actas (solo si no hay tool-calling MCP)
        acta_calls = extract_acta_tool_calls(reply_text, max_calls=3) if _tag_tools_enabled(acp_engine_id) else []
        if acta_calls:
            for c_item in acta_calls:
                _record_tool_start(c_item["tool"].lower())
                yield {
                    "type": "tool_start",
                    "agent_id": str(responder.id),
                    "tool_name": c_item["tool"].lower(),
                }
            _, acta_results_md = await execute_acta_tool_calls(db, company.id, account_id, acta_calls)
            acta_output = _tool_output_for_ui(acta_results_md)
            for c_item in acta_calls:
                _record_tool_end(c_item["tool"].lower(), "success", acta_output)
                yield {
                    "type": "tool_end",
                    "agent_id": str(responder.id),
                    "tool_name": c_item["tool"].lower(),
                    "status": "success",
                    "output": acta_output,
                }
            yield {
                "type": "agent_start",
                "agent_id": str(responder.id),
                "agent_name": responder.name,
                "agent_role": responder.role_title,
                "avatar_emoji": responder.avatar_emoji or "🤖",
                "avatar_color": responder.avatar_color or "#6366f1",
            }
            acta_followup_sys = _build_direct_chat_system_prompt(
                company,
                responder,
                meeting_memory=meeting_memory,
                allow_agent_messaging=True,
                allow_acta_tools=False,
            )
            acta_followup_prompt = (
                f"[MENSAJE DEL USUARIO]\n{user_text.strip()}\n\n"
                f"[RESULTADOS DE CONSULTA EN ACTAS DEL EQUIPO]\n{acta_results_md}\n\n"
                "Ahora entrega tu respuesta completa al usuario basándote en las actas recuperadas. "
                "NO emitas nuevamente etiquetas [[LISTAR_ACTAS]], [[BUSCAR_ACTAS]] ni [[VER_ACTA]]."
            )
            acta_full_text = ""
            try:
                if acp_engine_id:
                    from core.acp_client import acp_pool
                    from core.agent_engines import get_engine_spec, _resolve_engine_command

                    spec = get_engine_spec(acp_engine_id)
                    resolved_cmd = _resolve_engine_command(spec)
                    if not resolved_cmd:
                        raise RuntimeError(f"El motor ACP '{acp_engine_id}' no está disponible.")
                    a_thread_id = (
                        f"kogniboard-thread-{chat_thread_id}-{responder.id}"
                        if chat_thread_id and is_group
                        else f"kogniboard-thread-{chat_thread_id}"
                        if chat_thread_id
                        else f"kogniboard-dm-{agent.id}"
                    )
                    async with acp_pool.get_thread_lock(spec.id, a_thread_id):
                        client, acp_session_id, _ = await acp_pool.ensure_session(
                            engine_id=spec.id,
                            command=resolved_cmd,
                            thread_id=a_thread_id,
                            account_id=account_id,
                            workspace_id=str(company.workspace_id) if company.workspace_id else None,
                        )
                        async for event in client.prompt_stream(
                            acp_session_id, [{"type": "text", "text": acta_followup_prompt}]
                        ):
                            if event.kind == "thought_delta" and event.text:
                                yield {"type": "reasoning", "agent_id": str(responder.id), "delta": event.text}
                            elif event.kind == "text_delta" and event.text:
                                acta_full_text += event.text
                                yield {"type": "delta", "agent_id": str(responder.id), "delta": event.text}
                else:
                    fu_msgs: List[Any] = [
                        SystemMessage(content=acta_followup_sys),
                        HumanMessage(content=acta_followup_prompt),
                    ]
                    try:
                        async for chunk in llm.astream(fu_msgs):
                            piece = chunk.content if hasattr(chunk, "content") else str(chunk)
                            if isinstance(piece, list):
                                piece = "".join(
                                    p.get("text", "") if isinstance(p, dict) else str(p) for p in piece
                                )
                            if piece:
                                acta_full_text += piece
                                yield {"type": "delta", "agent_id": str(responder.id), "delta": piece}
                    except Exception as s_exc:
                        if acta_full_text:
                            raise s_exc
                        resp_fb = await _invoke_llm_with_fallback(account_id, llm, fu_msgs)
                        raw_fb = resp_fb.content if hasattr(resp_fb, "content") else str(resp_fb)
                        if isinstance(raw_fb, list):
                            raw_fb = "\n".join(
                                p.get("text", "") if isinstance(p, dict) else str(p) for p in raw_fb
                            )
                        acta_full_text = (raw_fb or "").strip()
                        if acta_full_text:
                            yield {"type": "delta", "agent_id": str(responder.id), "delta": acta_full_text}
            except Exception as a_exc:
                logger.warning(f"Error sintetizando respuesta con actas de {responder.name}: {a_exc}")
            reply_text = strip_acta_tool_tags(acta_full_text.strip()) or strip_acta_tool_tags(reply_text) or acta_results_md

        active_company_agents = [a for a in (company.agents or []) if a.is_active]
        outbound_consults = extract_agent_messages(
            reply_text, responder, active_company_agents, max_messages=2
        )
        # Texto original del agente: las etiquetas @ visibles deben encolarse
        # desde este mensaje aunque haya consultas [[MENSAJE_AGENTE]] (rama
        # consult), no solo desde la síntesis final.
        initial_reply_text = reply_text

        if outbound_consults:
            cleaned_initial = strip_agent_message_tags(reply_text)
            sent_notes = "\n".join(
                f"> 🤝 **Mensaje 1 a 1 enviado a {item['target_agent'].name} ({item['target_agent'].role_title}):** {item['message']}"
                for item in outbound_consults
            )
            cleaned_initial, artifact_md = _split_chat_artifact(cleaned_initial)
            saved_initial = f"{cleaned_initial}\n\n{sent_notes}".strip() if cleaned_initial else sent_notes

            agent_msg = BoardroomDirectMessage(
                company_id=company.id,
                agent_id=msg_owner_agent_id,
                thread_id=chat_thread_id,
                speaker_agent_id=responder.id,
                account_id=account_uuid,
                role="agent",
                content=saved_initial,
                artifact_markdown=artifact_md,
                sources=stream_source_collector.to_dicts(),
                tool_calls=turn_tool_calls,
            )
            agent_msg = await _persist_direct_message(db, agent_msg)

            working_history.append(agent_msg)
            serialized_initial = _serialize_direct_message(agent_msg)
            yield {"type": "agent_done", "agent_message": serialized_initial}

            consult_results: List[Dict[str, Any]] = []
            for item in outbound_consults:
                target_col = item["target_agent"]
                yield {
                    "type": "agent_consult_start",
                    "from_agent_id": str(responder.id),
                    "from_agent_name": responder.name,
                    "to_agent_id": str(target_col.id),
                    "to_agent_name": target_col.name,
                    "to_agent_role": target_col.role_title,
                    "to_agent_emoji": target_col.avatar_emoji or "🤖",
                    "message": item["message"],
                }
                try:
                    c_res = await send_agent_to_agent_message(
                        db=db,
                        account_id=account_id,
                        company=company,
                        sender_agent=responder,
                        recipient_agent=target_col,
                        message_text=item["message"],
                        max_turns=MAX_AGENT_DIALOGUE_TURNS,
                        context_label="chat",
                        meeting_memory=meeting_memory,
                        engine=engine,
                        engine_model=engine_model,
                    )
                    consult_results.append(c_res)
                    yield {"type": "agent_consult_done", "consultation": c_res}
                except Exception as consult_exc:
                    logger.warning(
                        f"[KogniBoard A2A] Error consultando a {target_col.name}: {consult_exc}"
                    )

            if consult_results:
                yield {
                    "type": "agent_start",
                    "agent_id": str(responder.id),
                    "agent_name": responder.name,
                    "agent_role": responder.role_title,
                    "avatar_emoji": responder.avatar_emoji or "🤖",
                    "avatar_color": responder.avatar_color or "#6366f1",
                }
                colleague_replies_block = "\n\n".join(
                    f"- **Coordinación 1 a 1 con {c['to_agent_name']} ({c['to_agent_role']})**\n"
                    f"{format_agent_exchange_transcript(c)}"
                    for c in consult_results
                )
                synth_system = _build_direct_chat_system_prompt(
                    company,
                    responder,
                    meeting_memory=meeting_memory,
                    allow_agent_messaging=False,
                    allow_acta_tools=_tag_tools_enabled(acp_engine_id),
                )
                synth_prompt = (
                    f"[MENSAJE ORIGINAL DEL USUARIO]\n{user_text.strip()}\n\n"
                    f"[RESPUESTAS OBTENIDAS DE TUS COLEGAS POR CHAT 1 A 1]\n{colleague_replies_block}\n\n"
                    f"Ahora entrega al usuario tu respuesta final integrada como {responder.name} ({responder.role_title}), "
                    "incorporando claramente los aportes y acuerdos obtenidos con tus colegas. No emitas etiquetas [[MENSAJE_AGENTE]]."
                )
                synth_text = ""
                try:
                    if acp_engine_id:
                        from core.acp_client import acp_pool
                        from core.agent_engines import get_engine_spec, _resolve_engine_command

                        spec = get_engine_spec(acp_engine_id)
                        resolved_cmd = _resolve_engine_command(spec)
                        if not resolved_cmd:
                            raise RuntimeError(f"El motor ACP '{acp_engine_id}' no está disponible.")
                        synth_thread_id = (
                            f"kogniboard-thread-{chat_thread_id}-{responder.id}"
                            if chat_thread_id and is_group
                            else f"kogniboard-thread-{chat_thread_id}"
                            if chat_thread_id
                            else f"kogniboard-dm-{agent.id}"
                        )
                        async with acp_pool.get_thread_lock(spec.id, synth_thread_id):
                            client, acp_session_id, _ = await acp_pool.ensure_session(
                                engine_id=spec.id,
                                command=resolved_cmd,
                                thread_id=synth_thread_id,
                                account_id=account_id,
                                workspace_id=str(company.workspace_id) if company.workspace_id else None,
                            )
                            async for event in client.prompt_stream(
                                acp_session_id, [{"type": "text", "text": synth_prompt}]
                            ):
                                if event.kind == "thought_delta" and event.text:
                                    yield {"type": "reasoning", "agent_id": str(responder.id), "delta": event.text}
                                elif event.kind == "text_delta" and event.text:
                                    synth_text += event.text
                                    yield {"type": "delta", "agent_id": str(responder.id), "delta": event.text}
                    else:
                        synth_messages: List[Any] = [
                            SystemMessage(content=synth_system),
                            HumanMessage(content=synth_prompt),
                        ]
                        try:
                            async for chunk in llm.astream(synth_messages):
                                piece = chunk.content if hasattr(chunk, "content") else str(chunk)
                                if isinstance(piece, list):
                                    piece = "".join(
                                        p.get("text", "") if isinstance(p, dict) else str(p)
                                        for p in piece
                                    )
                                if piece:
                                    synth_text += piece
                                    yield {"type": "delta", "agent_id": str(responder.id), "delta": piece}
                        except Exception as s_exc:
                            if synth_text:
                                raise s_exc
                            resp_fb = await _invoke_llm_with_fallback(account_id, llm, synth_messages)
                            raw_fb = resp_fb.content if hasattr(resp_fb, "content") else str(resp_fb)
                            if isinstance(raw_fb, list):
                                raw_fb = "\n".join(
                                    p.get("text", "") if isinstance(p, dict) else str(p)
                                    for p in raw_fb
                                )
                            synth_text = (raw_fb or "").strip()
                            if synth_text:
                                yield {"type": "delta", "agent_id": str(responder.id), "delta": synth_text}
                except Exception as synth_exc:
                    logger.error(f"Error sintetizando coordinación de {responder.name}: {synth_exc}", exc_info=True)
                    synth_text = synth_text.strip() or colleague_replies_block

                final_synth = strip_agent_message_tags(synth_text.strip()) or colleague_replies_block
                final_synth, artifact_md = _split_chat_artifact(final_synth)
                followup_msg = BoardroomDirectMessage(
                    company_id=company.id,
                    agent_id=msg_owner_agent_id,
                    thread_id=chat_thread_id,
                    speaker_agent_id=responder.id,
                    account_id=account_uuid,
                    role="agent",
                    content=final_synth,
                    artifact_markdown=artifact_md,
                )
                followup_msg = await _persist_direct_message(db, followup_msg)

                working_history.append(followup_msg)
                same_turn_replies.append((responder, final_synth))
                serialized_followup = _serialize_direct_message(followup_msg)
                yield {"type": "agent_done", "agent_message": serialized_followup}
                _consulted_ids = {UUID(c["to_agent_id"]) for c in consult_results}
                # Menciones del mensaje original (puente @Colega) y de la síntesis.
                for _mention_src in (initial_reply_text, final_synth):
                    for _mention_ev in _enqueue_mentioned_agents(
                        _mention_src, responder, _consulted_ids
                    ):
                        yield _mention_ev
                if not is_group:
                    yield {"type": "done", "agent_message": serialized_followup}
            else:
                same_turn_replies.append((responder, saved_initial))
                _consulted_ids = {item["target_agent"].id for item in outbound_consults}
                for _mention_src in (initial_reply_text, saved_initial):
                    for _mention_ev in _enqueue_mentioned_agents(
                        _mention_src, responder, _consulted_ids
                    ):
                        yield _mention_ev
                if not is_group:
                    yield {"type": "done", "agent_message": serialized_initial}
        else:
            reply_text, artifact_md = _split_chat_artifact(reply_text)
            agent_msg = BoardroomDirectMessage(
                company_id=company.id,
                agent_id=msg_owner_agent_id,
                thread_id=chat_thread_id,
                speaker_agent_id=responder.id,
                account_id=account_uuid,
                role="agent",
                content=reply_text,
                artifact_markdown=artifact_md,
                sources=stream_source_collector.to_dicts(),
                tool_calls=turn_tool_calls,
            )
            agent_msg = await _persist_direct_message(db, agent_msg)

            working_history.append(agent_msg)
            same_turn_replies.append((responder, reply_text))

            serialized_reply = _serialize_direct_message(agent_msg)
            yield {"type": "agent_done", "agent_message": serialized_reply}
            for _mention_ev in _enqueue_mentioned_agents(reply_text, responder):
                yield _mention_ev
            if not is_group:
                yield {"type": "done", "agent_message": serialized_reply}

    # Extracción periódica adicional: los chats no necesitan cerrarse con un
    # acta para aportar memoria verificada al workspace, pero no se memoriza
    # cada mensaje indiscriminadamente. Sólo se ejecuta con la integración
    # activada, workspace asociado y cada N turnos.
    if chat_thread_id and memory_bridge.memory_enabled(company):
        interval = memory_bridge.conversation_memory_interval()
        turn_count = sum(1 for m in working_history if getattr(m, "role", None) == "user")
        if memory_bridge.conversation_window_due(turn_count, interval):
            try:
                recent = working_history[-max(12, interval * max(2, len(responding_agents)) + 2) :]
                conversation_lines: List[str] = []
                for m in recent:
                    if getattr(m, "role", None) == "user":
                        speaker = "Director (Usuario)"
                    else:
                        speaker = _speaker_label(m)
                    conversation_lines.append(f"**{speaker}**: {(m.content or '').strip()}")
                conversation_window = "\n".join(conversation_lines)
                participant_names = ["Director (usuario)", *[p.name for p in participants if getattr(p, "name", None)]]
                await memory_bridge.ingest_event(
                    account_id=account_id,
                    company=company,
                    source_type="chat_window",
                    source_id=f"{chat_thread_id}:turn:{turn_count}",
                    source_title=f"Chat KogniBoard — turno {turn_count}",
                    content=conversation_window,
                    participants=participant_names,
                    occurred_at=datetime.now(timezone.utc),
                    extra_metadata={
                        "thread_id": str(chat_thread_id),
                        "turn_count": turn_count,
                        "window_messages": len(recent),
                    },
                )
            except Exception as memory_exc:
                logger.warning("[KogniBoard Memory] Extracción periódica omitida: %s", memory_exc)

    if is_group:
        yield {"type": "turn_complete", "count": len(same_turn_replies)}
