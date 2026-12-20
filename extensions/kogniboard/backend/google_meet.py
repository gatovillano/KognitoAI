"""
Integración 100% gratuita con Google Meet para KogniBoard:
1) Google Calendar API v3 (OAuth 2.0): crea eventos con enlace de Google Meet automático,
   invita participantes y lista reuniones próximas.
2) Puente HTTP hacia el worker Docker self-hosted `kogniboard-meet-bot` (:8016), que entra
   a Google Meet con Chromium + audio virtual + faster-whisper + Kokoro/Edge-TTS.
3) Scheduler ligero para unir automáticamente a los agentes cuando llega la hora programada.
"""

import asyncio
import logging
import os
import re
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from core.repositories.secret_repository import SecretRepository
from .models import BoardroomCompany, BoardroomMeeting, BoardroomMeetSession

logger = logging.getLogger("kogniboard.google_meet")

MEET_BOT_URL = os.getenv("KOGNIBOARD_MEET_BOT_URL", "http://127.0.0.1:8018")
CALLBACK_API_URL = os.getenv("KOGNIBOARD_CALLBACK_API_URL", "").strip()
WORKER_SECRET = os.getenv("KOGNIBOARD_WORKER_SECRET", "kogniboard-local-dev-secret")

GOOGLE_CALENDAR_SCOPES = (
    "https://www.googleapis.com/auth/calendar.events "
    "https://www.googleapis.com/auth/userinfo.email"
)

SECRET_CLIENT_ID = "BOARDROOM_GOOGLE_CLIENT_ID"
SECRET_CLIENT_SECRET = "BOARDROOM_GOOGLE_CLIENT_SECRET"
SECRET_REFRESH_TOKEN = "BOARDROOM_GOOGLE_REFRESH_TOKEN"
SECRET_GOOGLE_EMAIL = "BOARDROOM_GOOGLE_EMAIL"

_MEET_URL_RE = re.compile(r"^https://meet\.google\.com/[a-zA-Z0-9\-_]+(?:\?.*)?$")
_scheduler_task: Optional[asyncio.Task] = None


def normalize_meet_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    if not url:
        return ""
    if not url.startswith("http://") and not url.startswith("https://"):
        if url.startswith("meet.google.com/"):
            url = f"https://{url}"
        elif re.match(r"^[a-z]{3}-[a-z]{4}-[a-z]{3}$", url, re.IGNORECASE):
            url = f"https://meet.google.com/{url.lower()}"
    return url


def is_valid_meet_url(url: str) -> bool:
    return bool(_MEET_URL_RE.match((url or "").strip()))


# =====================================================================
# Credenciales y OAuth 2.0 (Google Calendar API - Gratis)
# =====================================================================

async def get_google_oauth_credentials(
    db: AsyncSession,
    account_id: uuid.UUID,
) -> Tuple[Optional[str], Optional[str]]:
    """Obtiene Client ID y Secret de Boardroom, con fallback a los de Email o variables de entorno."""
    repo = SecretRepository(db)
    client_id = (
        await repo.get_decrypted_secret(account_id, SECRET_CLIENT_ID)
        or await repo.get_decrypted_secret(account_id, "EMAIL_GOOGLE_CLIENT_ID")
        or os.getenv("GOOGLE_MEET_CLIENT_ID")
    )
    client_secret = (
        await repo.get_decrypted_secret(account_id, SECRET_CLIENT_SECRET)
        or await repo.get_decrypted_secret(account_id, "EMAIL_GOOGLE_CLIENT_SECRET")
        or os.getenv("GOOGLE_MEET_CLIENT_SECRET")
    )
    return (client_id or None, client_secret or None)


async def save_google_oauth_credentials(
    db: AsyncSession,
    account_id: uuid.UUID,
    client_id: str,
    client_secret: str,
) -> None:
    repo = SecretRepository(db)
    await repo.set_secret(account_id, SECRET_CLIENT_ID, client_id.strip(), "Google OAuth Client ID for KogniBoard Meet")
    await repo.set_secret(account_id, SECRET_CLIENT_SECRET, client_secret.strip(), "Google OAuth Client Secret for KogniBoard Meet")


async def save_google_refresh_token(
    db: AsyncSession,
    account_id: uuid.UUID,
    refresh_token: str,
    email: Optional[str] = None,
) -> None:
    repo = SecretRepository(db)
    await repo.set_secret(account_id, SECRET_REFRESH_TOKEN, refresh_token, "Google OAuth Refresh Token for KogniBoard Meet")
    if email:
        await repo.set_secret(account_id, SECRET_GOOGLE_EMAIL, email, "Google Account Email for KogniBoard Meet")


async def clear_google_oauth_connection(db: AsyncSession, account_id: uuid.UUID) -> None:
    repo = SecretRepository(db)
    for key in (SECRET_REFRESH_TOKEN, SECRET_GOOGLE_EMAIL):
        try:
            await repo.set_secret(account_id, key, "", f"Cleared {key}")
        except Exception:
            pass


async def get_google_connection_info(db: AsyncSession, account_id: uuid.UUID) -> Dict[str, Any]:
    repo = SecretRepository(db)
    client_id, client_secret = await get_google_oauth_credentials(db, account_id)
    refresh_token = await repo.get_decrypted_secret(account_id, SECRET_REFRESH_TOKEN)
    google_email = await repo.get_decrypted_secret(account_id, SECRET_GOOGLE_EMAIL)
    return {
        "has_credentials": bool(client_id and client_secret),
        "connected": bool(refresh_token and client_id and client_secret),
        "google_email": google_email or None,
        "google_client_id": client_id or None,
    }


def build_google_calendar_auth_url(client_id: str, redirect_uri: str, state: str) -> str:
    params = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": GOOGLE_CALENDAR_SCOPES,
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
        }
    )
    return f"https://accounts.google.com/o/oauth2/v2/auth?{params}"


async def exchange_code_for_google_tokens(
    client_id: str,
    client_secret: str,
    code: str,
    redirect_uri: str,
) -> Dict[str, Any]:
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        if resp.status_code != 200:
            raise ValueError(f"Error intercambiando código OAuth: {resp.text}")
        return resp.json()


async def fetch_google_user_email(access_token: str) -> Optional[str]:
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                "https://www.googleapis.com/oauth2/v2/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if resp.status_code == 200:
                return resp.json().get("email")
    except Exception:
        pass
    return None


async def get_fresh_google_access_token(db: AsyncSession, account_id: uuid.UUID) -> str:
    repo = SecretRepository(db)
    refresh_token = await repo.get_decrypted_secret(account_id, SECRET_REFRESH_TOKEN)
    if not refresh_token:
        raise ValueError("Cuenta de Google no conectada. Autoriza Google Calendar primero.")

    client_id, client_secret = await get_google_oauth_credentials(db, account_id)
    if not client_id or not client_secret:
        raise ValueError("Faltan credenciales Google OAuth (Client ID y Client Secret).")

    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
        if resp.status_code != 200:
            raise ValueError(f"No se pudo renovar el token de Google (reautoriza OAuth): {resp.text}")
        token = resp.json().get("access_token")
        if not token:
            raise ValueError("Google no devolvió access_token.")
        return token


# =====================================================================
# Google Calendar API v3 (Creación de eventos con Google Meet)
# =====================================================================

async def create_google_meet_calendar_event(
    access_token: str,
    title: str,
    agenda: str = "",
    start_dt: Optional[datetime] = None,
    duration_minutes: int = 30,
    attendees: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Crea un evento en Google Calendar con enlace de Google Meet generado automáticamente."""
    start = start_dt or datetime.now(timezone.utc)
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    end = start + timedelta(minutes=max(5, int(duration_minutes)))

    clean_attendees = [
        {"email": em.strip()}
        for em in (attendees or [])
        if em and "@" in em.strip()
    ]

    body: Dict[str, Any] = {
        "summary": title.strip(),
        "description": (agenda or "").strip() or "Reunión creada desde KogniBoard con agentes IA.",
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": end.isoformat()},
        "conferenceData": {
            "createRequest": {
                "requestId": f"kogniboard-{uuid.uuid4().hex[:16]}",
                "conferenceSolutionKey": {"type": "hangoutsMeet"},
            }
        },
    }
    if clean_attendees:
        body["attendees"] = clean_attendees

    params = {
        "conferenceDataVersion": "1",
        "sendUpdates": "all" if clean_attendees else "none",
    }

    async with httpx.AsyncClient(timeout=25.0) as client:
        resp = await client.post(
            "https://www.googleapis.com/calendar/v3/calendars/primary/events",
            params=params,
            json=body,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if resp.status_code not in (200, 201):
            raise ValueError(f"Google Calendar API error ({resp.status_code}): {resp.text}")
        data = resp.json()

    meet_url = data.get("hangoutLink") or ""
    if not meet_url:
        for ep in (data.get("conferenceData") or {}).get("entryPoints", []):
            if ep.get("entryPointType") == "video" and ep.get("uri"):
                meet_url = ep["uri"]
                break

    if not meet_url:
        raise ValueError(
            "El evento se creó en Google Calendar pero Google no devolvió un enlace de Meet. "
            "Verifica que Google Meet esté habilitado en tu cuenta."
        )

    return {
        "event_id": data.get("id"),
        "meet_url": meet_url,
        "html_link": data.get("htmlLink"),
        "start": start,
        "end": end,
    }


async def list_upcoming_google_meet_events(
    access_token: str,
    max_results: int = 12,
) -> List[Dict[str, Any]]:
    """Lista los próximos eventos del calendario que tienen un enlace de Google Meet."""
    now_iso = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    params = {
        "timeMin": now_iso,
        "maxResults": str(max(1, min(30, max_results))),
        "singleEvents": "true",
        "orderBy": "startTime",
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.get(
            "https://www.googleapis.com/calendar/v3/calendars/primary/events",
            params=params,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if resp.status_code != 200:
            raise ValueError(f"Error consultando Google Calendar ({resp.status_code}): {resp.text}")
        items = resp.json().get("items", [])

    events: List[Dict[str, Any]] = []
    for item in items:
        meet_url = item.get("hangoutLink") or ""
        if not meet_url:
            for ep in (item.get("conferenceData") or {}).get("entryPoints", []):
                if ep.get("entryPointType") == "video" and ep.get("uri"):
                    meet_url = ep["uri"]
                    break
        if not meet_url:
            continue
        events.append(
            {
                "event_id": item.get("id"),
                "title": item.get("summary") or "Reunión sin título",
                "description": item.get("description") or "",
                "meet_url": meet_url,
                "html_link": item.get("htmlLink"),
                "start": (item.get("start") or {}).get("dateTime") or (item.get("start") or {}).get("date"),
                "end": (item.get("end") or {}).get("dateTime") or (item.get("end") or {}).get("date"),
                "attendees": [a.get("email") for a in item.get("attendees", []) if a.get("email")],
            }
        )
    return events


# =====================================================================
# Cliente HTTP hacia el Worker Docker `kogniboard-meet-bot` (:8016)
# =====================================================================

async def get_meet_bot_health() -> Tuple[bool, Optional[Dict[str, Any]]]:
    try:
        async with httpx.AsyncClient(timeout=2.5) as client:
            resp = await client.get(f"{MEET_BOT_URL}/health")
            if resp.status_code == 200:
                return True, resp.json()
    except Exception as exc:
        return False, {"error": str(exc)}
    return False, None


async def dispatch_meet_bot_join(
    session: BoardroomMeetSession,
    company: BoardroomCompany,
    meeting: BoardroomMeeting,
) -> Dict[str, Any]:
    agents_payload = [
        {
            "id": str(a.id),
            "name": a.name,
            "role_title": a.role_title,
            "voice_id": a.voice_id,
            "voice_speed": float(a.voice_speed or 1.0),
            "is_moderator": bool(a.is_moderator),
        }
        for a in company.agents
        if a.is_active
    ]
    payload = {
        "session_id": str(session.id),
        "meeting_id": str(meeting.id),
        "meet_url": session.meet_url,
        "bot_display_name": session.bot_display_name or f"{company.name} (Agentes IA)",
        "company_name": company.name,
        "title": session.title,
        "agenda": session.agenda or "",
        "callback_api_url": CALLBACK_API_URL or None,
        "agents": agents_payload,
    }
    async with httpx.AsyncClient(timeout=25.0) as client:
        resp = await client.post(
            f"{MEET_BOT_URL}/sessions/join",
            json=payload,
            headers={"X-Boardroom-Worker-Secret": WORKER_SECRET},
        )
        if resp.status_code != 200:
            raise ValueError(f"Meet Bot error ({resp.status_code}): {resp.text}")
        return resp.json()


async def dispatch_meet_bot_leave(session_id: uuid.UUID) -> bool:
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{MEET_BOT_URL}/sessions/{session_id}/leave",
                headers={"X-Boardroom-Worker-Secret": WORKER_SECRET},
            )
            return resp.status_code == 200
    except Exception as exc:
        logger.warning(f"No se pudo notificar salida al Meet Bot para {session_id}: {exc}")
        return False


async def ensure_meeting_and_join_session(
    db: AsyncSession,
    session: BoardroomMeetSession,
    company: BoardroomCompany,
) -> BoardroomMeetSession:
    """Crea la BoardroomMeeting vinculada si no existe y despacha el bot Docker a Google Meet."""
    meeting: Optional[BoardroomMeeting] = None
    if session.meeting_id:
        res = await db.execute(select(BoardroomMeeting).where(BoardroomMeeting.id == session.meeting_id))
        meeting = res.scalar_one_or_none()

    if meeting is None:
        meeting = BoardroomMeeting(
            company_id=company.id,
            account_id=session.account_id,
            title=session.title,
            agenda=f"[Google Meet: {session.meet_url}]\n{session.agenda or ''}".strip(),
            mode="google_meet",
            status="active",
        )
        db.add(meeting)
        await db.flush()
        session.meeting_id = meeting.id

    try:
        await dispatch_meet_bot_join(session, company, meeting)
        session.status = "joining"
        session.last_error = None
    except httpx.ConnectError:
        session.status = "failed"
        session.last_error = (
            "El worker kogniboard-meet-bot no está activo en :8018. "
            "Levántalo con: docker compose -f docker-compose.media.yml up -d --build"
        )
        db.add(session)
        await db.commit()
        raise ConnectionError(session.last_error)
    except Exception as exc:
        session.status = "failed"
        session.last_error = str(exc)
        db.add(session)
        await db.commit()
        raise

    db.add(session)
    await db.commit()
    await db.refresh(session)
    return session


# =====================================================================
# Scheduler en segundo plano para auto-unirse a reuniones programadas
# =====================================================================

async def _meet_auto_join_loop() -> None:
    from core.database import SessionLocal

    while True:
        try:
            await asyncio.sleep(30)
            now_plus = datetime.now(timezone.utc) + timedelta(minutes=1)
            async with SessionLocal() as db:
                stmt = select(BoardroomMeetSession).where(
                    BoardroomMeetSession.status == "scheduled",
                    BoardroomMeetSession.auto_join.is_(True),
                    BoardroomMeetSession.scheduled_start.is_not(None),
                    BoardroomMeetSession.scheduled_start <= now_plus,
                )
                res = await db.execute(stmt)
                due_sessions = res.scalars().all()
                for sess in due_sessions:
                    comp_stmt = (
                        select(BoardroomCompany)
                        .options(selectinload(BoardroomCompany.agents))
                        .where(BoardroomCompany.id == sess.company_id)
                    )
                    comp = (await db.execute(comp_stmt)).scalar_one_or_none()
                    if not comp:
                        continue
                    logger.info(f"Auto-uniendo bot de KogniBoard a Meet '{sess.title}' ({sess.meet_url})...")
                    try:
                        await ensure_meeting_and_join_session(db, sess, comp)
                    except Exception as exc:
                        logger.warning(f"Auto-join falló para sesión {sess.id}: {exc}")
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.debug(f"Meet auto-join scheduler tick error: {exc}")


def ensure_meet_scheduler_started() -> None:
    global _scheduler_task
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if _scheduler_task is None or _scheduler_task.done():
        _scheduler_task = loop.create_task(_meet_auto_join_loop())
