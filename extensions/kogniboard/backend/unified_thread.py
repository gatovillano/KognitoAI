"""Hilo común entre Chat (1 a 1 / grupal) y Videollamada.

Un `BoardroomChatThread` es la conversación canónica. Cada `BoardroomMeeting` puede
quedar vinculada a un hilo mediante `meeting.thread_id`. Los mensajes se siguen
guardando en su tabla nativa (`boardroom_direct_messages` para el chat y
`boardroom_turns` para la llamada), pero se LEEN fusionados y ordenados
cronológicamente, de modo que ambos modos consumen la misma línea de tiempo y los
agentes recuerdan lo dicho en el otro canal.
"""

from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .models import (
    BoardroomAgent,
    BoardroomChatThread,
    BoardroomDirectMessage,
    BoardroomMeeting,
    BoardroomTurn,
)

CHANNEL_CHAT = "chat"
CHANNEL_CALL = "call"

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_attachments_columns_ensured = False


async def ensure_attachments_columns(db: AsyncSession) -> None:
    """Asegura que las columnas JSON `attachments` existan en mensajes y turnos (idempotente)."""
    global _attachments_columns_ensured
    if _attachments_columns_ensured:
        return
    try:
        await db.execute(
            text(
                "ALTER TABLE boardroom_direct_messages "
                "ADD COLUMN IF NOT EXISTS attachments JSON DEFAULT '[]'::json"
            )
        )
        await db.execute(
            text(
                "ALTER TABLE boardroom_turns "
                "ADD COLUMN IF NOT EXISTS attachments JSON DEFAULT '[]'::json"
            )
        )
        await db.execute(
            text(
                "ALTER TABLE boardroom_direct_messages "
                "ADD COLUMN IF NOT EXISTS sources JSON DEFAULT '[]'::json"
            )
        )
        await db.execute(
            text(
                "ALTER TABLE boardroom_turns "
                "ADD COLUMN IF NOT EXISTS sources JSON DEFAULT '[]'::json"
            )
        )
        await db.execute(
            text(
                "ALTER TABLE boardroom_direct_messages "
                "ADD COLUMN IF NOT EXISTS tool_calls JSON DEFAULT '[]'::json"
            )
        )
        await db.commit()
        _attachments_columns_ensured = True
    except Exception:
        try:
            await db.rollback()
        except Exception:
            pass


def _ts(value: Optional[datetime]) -> datetime:
    if value is None:
        return _EPOCH
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


# ---------------------------------------------------------------------------
# Consultas
# ---------------------------------------------------------------------------

async def load_thread_call_turns(
    db: AsyncSession,
    thread_id: UUID,
    account_uuid: UUID,
    exclude_meeting_id: Optional[UUID] = None,
    limit: int = 200,
) -> List[BoardroomTurn]:
    """Turnos de TODAS las videollamadas vinculadas al hilo (orden cronológico)."""
    stmt = (
        select(BoardroomTurn)
        .join(BoardroomMeeting, BoardroomMeeting.id == BoardroomTurn.meeting_id)
        .where(
            BoardroomMeeting.thread_id == thread_id,
            BoardroomMeeting.account_id == account_uuid,
        )
        .order_by(BoardroomTurn.created_at.desc())
        .limit(limit)
    )
    if exclude_meeting_id is not None:
        stmt = stmt.where(BoardroomMeeting.id != exclude_meeting_id)
    rows = list((await db.execute(stmt)).scalars().all())
    rows.reverse()
    return rows


async def load_thread_chat_messages(
    db: AsyncSession,
    thread_id: UUID,
    account_uuid: UUID,
    limit: int = 200,
) -> List[BoardroomDirectMessage]:
    stmt = (
        select(BoardroomDirectMessage)
        .where(
            BoardroomDirectMessage.thread_id == thread_id,
            BoardroomDirectMessage.account_id == account_uuid,
        )
        .order_by(BoardroomDirectMessage.created_at.desc())
        .limit(limit)
    )
    rows = list((await db.execute(stmt)).scalars().all())
    rows.reverse()
    return rows


async def find_active_thread_meeting(
    db: AsyncSession, thread_id: UUID, account_uuid: UUID
) -> Optional[BoardroomMeeting]:
    stmt = (
        select(BoardroomMeeting)
        .where(
            BoardroomMeeting.thread_id == thread_id,
            BoardroomMeeting.account_id == account_uuid,
            BoardroomMeeting.status == "active",
        )
        .order_by(BoardroomMeeting.started_at.desc())
        .limit(1)
    )
    return (await db.execute(stmt)).scalar_one_or_none()


async def map_active_meetings_by_thread(
    db: AsyncSession, thread_ids: Iterable[UUID], account_uuid: UUID
) -> Dict[str, str]:
    ids = [t for t in thread_ids if t is not None]
    if not ids:
        return {}
    stmt = select(BoardroomMeeting.thread_id, BoardroomMeeting.id).where(
        BoardroomMeeting.thread_id.in_(ids),
        BoardroomMeeting.account_id == account_uuid,
        BoardroomMeeting.status == "active",
    )
    return {str(tid): str(mid) for tid, mid in (await db.execute(stmt)).all()}


# ---------------------------------------------------------------------------
# Serialización (vista Chat)
# ---------------------------------------------------------------------------

def serialize_chat_message(msg: BoardroomDirectMessage) -> Dict[str, Any]:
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
        "channel": CHANNEL_CHAT,
        "created_at": _ts(msg.created_at).isoformat(),
    }


def turn_to_chat_message(turn: BoardroomTurn, thread: BoardroomChatThread) -> Dict[str, Any]:
    role = {"user": "user", "agent": "agent"}.get(turn.speaker_type, "system")
    content = turn.content or ""
    if role == "system" and turn.speaker_role:
        content = f"{turn.speaker_role}: {content}"
    return {
        "id": str(turn.id),
        "company_id": str(thread.company_id),
        "agent_id": str(thread.agent_id),
        "thread_id": str(thread.id),
        "speaker_agent_id": str(turn.agent_id) if turn.agent_id else None,
        "role": role,
        "content": content,
        "artifact_markdown": getattr(turn, "artifact_markdown", None),
        "attachments": list(getattr(turn, "attachments", None) or []),
        "sources": list(getattr(turn, "sources", None) or []),
        "channel": CHANNEL_CALL,
        "created_at": _ts(turn.created_at).isoformat(),
    }


def merge_for_chat_view(
    thread: BoardroomChatThread,
    chat_messages: List[BoardroomDirectMessage],
    call_turns: List[BoardroomTurn],
    limit: int = 200,
) -> List[Dict[str, Any]]:
    items = [(_ts(m.created_at), serialize_chat_message(m)) for m in chat_messages]
    items += [
        (_ts(t.created_at), turn_to_chat_message(t, thread))
        for t in call_turns
        if t.speaker_type in ("user", "agent")
    ]
    items.sort(key=lambda x: x[0])
    return [payload for _, payload in items[-limit:]]


# ---------------------------------------------------------------------------
# Serialización (vista Videollamada)
# ---------------------------------------------------------------------------

def serialize_call_turn(turn: BoardroomTurn) -> Dict[str, Any]:
    return {
        "id": str(turn.id),
        "meeting_id": str(turn.meeting_id),
        "speaker_type": turn.speaker_type,
        "agent_id": str(turn.agent_id) if turn.agent_id else None,
        "speaker_name": turn.speaker_name,
        "speaker_role": turn.speaker_role,
        "content": turn.content,
        "artifact_markdown": turn.artifact_markdown,
        "attachments": list(getattr(turn, "attachments", None) or []),
        "sources": list(getattr(turn, "sources", None) or []),
        "voice_id": turn.voice_id,
        "channel": CHANNEL_CALL,
        "created_at": _ts(turn.created_at).isoformat(),
    }


def chat_message_to_call_turn(
    msg: BoardroomDirectMessage,
    meeting_id: UUID,
    agents_by_id: Dict[Any, BoardroomAgent],
) -> Dict[str, Any]:
    if msg.role == "user":
        speaker_type, agent_id, name, role_title, voice = "user", None, "Tú", "Fundador / Director", None
    else:
        sp = agents_by_id.get(msg.speaker_agent_id or msg.agent_id)
        speaker_type = "agent"
        agent_id = str(sp.id) if sp else None
        name = sp.name if sp else "Asistente"
        role_title = sp.role_title if sp else None
        voice = sp.voice_id if sp else None
    return {
        "id": str(msg.id),
        "meeting_id": str(meeting_id),
        "speaker_type": speaker_type,
        "agent_id": agent_id,
        "speaker_name": name,
        "speaker_role": role_title,
        "content": msg.content,
        "artifact_markdown": getattr(msg, "artifact_markdown", None),
        "attachments": list(getattr(msg, "attachments", None) or []),
        "sources": list(getattr(msg, "sources", None) or []),
        "voice_id": voice,
        "channel": CHANNEL_CHAT,
        "created_at": _ts(msg.created_at).isoformat(),
    }


def merge_for_call_view(
    meeting: BoardroomMeeting,
    own_turns: List[BoardroomTurn],
    other_call_turns: List[BoardroomTurn],
    chat_messages: List[BoardroomDirectMessage],
    agents_by_id: Dict[Any, BoardroomAgent],
) -> List[Dict[str, Any]]:
    items = [(_ts(t.created_at), serialize_call_turn(t)) for t in own_turns]
    items += [(_ts(t.created_at), serialize_call_turn(t)) for t in other_call_turns]
    items += [
        (_ts(m.created_at), chat_message_to_call_turn(m, meeting.id, agents_by_id))
        for m in chat_messages
    ]
    items.sort(key=lambda x: x[0])
    return [payload for _, payload in items]


# ---------------------------------------------------------------------------
# Objetos transitorios (NO se agregan a la sesión) para contexto del LLM
# ---------------------------------------------------------------------------

def call_turns_as_transient_messages(
    turns: List[BoardroomTurn], thread: BoardroomChatThread
) -> List[BoardroomDirectMessage]:
    """Convierte turnos de llamada en mensajes de chat en memoria para el historial del LLM."""
    out: List[BoardroomDirectMessage] = []
    for t in turns:
        if t.speaker_type not in ("user", "agent"):
            continue
        content = t.content or ""
        if t.artifact_markdown:
            content = f"{content}\n\n[Artefacto compartido en la llamada]\n{t.artifact_markdown[:1500]}"
        out.append(
            BoardroomDirectMessage(
                id=t.id,
                company_id=thread.company_id,
                agent_id=thread.agent_id,
                thread_id=thread.id,
                speaker_agent_id=t.agent_id,
                account_id=thread.account_id,
                role="user" if t.speaker_type == "user" else "agent",
                content=f"[🎙️ en videollamada] {content}",
                created_at=_ts(t.created_at),
            )
        )
    return out


def merge_chat_history(
    chat_history: List[BoardroomDirectMessage],
    transient: List[BoardroomDirectMessage],
    limit: int,
) -> List[BoardroomDirectMessage]:
    merged = list(chat_history) + list(transient)
    merged.sort(key=lambda m: _ts(m.created_at))
    return merged[-limit:]


def chat_messages_as_transient_turns(
    messages: List[BoardroomDirectMessage],
    meeting_id: UUID,
    agents_by_id: Dict[Any, BoardroomAgent],
) -> List[BoardroomTurn]:
    """Convierte mensajes del chat del hilo en turnos en memoria para el historial de la llamada."""
    out: List[BoardroomTurn] = []
    for m in messages:
        if m.role == "user":
            out.append(
                BoardroomTurn(
                    id=m.id,
                    meeting_id=meeting_id,
                    speaker_type="user",
                    speaker_name="Tú",
                    speaker_role="Fundador / Director · vía chat",
                    content=m.content,
                    created_at=_ts(m.created_at),
                )
            )
        else:
            sp = agents_by_id.get(m.speaker_agent_id or m.agent_id)
            artifact = getattr(m, "artifact_markdown", None)
            content = (m.content or "")[:2000]
            if artifact:
                content = f"{content}\n\n[Artefacto compartido en el chat]\n{artifact[:1500]}"
            out.append(
                BoardroomTurn(
                    id=m.id,
                    meeting_id=meeting_id,
                    speaker_type="agent",
                    agent_id=sp.id if sp else None,
                    speaker_name=sp.name if sp else "Asistente",
                    speaker_role=f"{sp.role_title} · vía chat" if sp else "vía chat",
                    content=content,
                    artifact_markdown=artifact,
                    created_at=_ts(m.created_at),
                )
            )
    return out


async def build_meeting_prior_history(
    db: AsyncSession,
    meeting: BoardroomMeeting,
    agents_by_id: Dict[Any, BoardroomAgent],
    limit: int = 40,
) -> List[BoardroomTurn]:
    """Historial previo del hilo (chat + otras llamadas) para inyectar en el contexto de la llamada."""
    if not getattr(meeting, "thread_id", None):
        return []
    chat_msgs = await load_thread_chat_messages(db, meeting.thread_id, meeting.account_id, limit=limit)
    other_turns = await load_thread_call_turns(
        db, meeting.thread_id, meeting.account_id, exclude_meeting_id=meeting.id, limit=limit
    )
    prior = chat_messages_as_transient_turns(chat_msgs, meeting.id, agents_by_id) + [
        t for t in other_turns if t.speaker_type in ("user", "agent")
    ]
    prior.sort(key=lambda t: _ts(t.created_at))
    return prior[-limit:]
