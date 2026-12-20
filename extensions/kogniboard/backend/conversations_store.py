"""Consultas y serialización de conversaciones pasadas de los agentes.

Lee los hilos de chat (1 a 1, grupales, diálogos entre agentes, Heartbeat) y las
videollamadas/reuniones de una empresa KogniBoard, con transcripción, hablantes,
roles, fechas y artefactos. Expuesto a los agentes vía MCP (`mcp_server.py`).
"""

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from uuid import UUID


def _iso(value: Optional[datetime]) -> str:
    if value is None:
        return ""
    try:
        return value.isoformat()
    except Exception:
        return str(value)


def _sort_ts(value: Optional[datetime]) -> float:
    if value is None:
        return 0.0
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    try:
        return value.timestamp()
    except Exception:
        return 0.0


def _agent_matches(agent: Any, filter_text: str) -> bool:
    """Coincidencia flexible de un agente por ID, nombre o rol."""
    f = (filter_text or "").strip().lower()
    if not f:
        return True
    agent_id = str(getattr(agent, "id", "") or "").lower()
    name = (getattr(agent, "name", "") or "").lower()
    role = (getattr(agent, "role_title", "") or "").lower()
    department = (getattr(agent, "department", "") or "").lower()
    return (
        f == agent_id
        or agent_id.startswith(f)
        or f in name
        or f in role
        or f in department
    )


def _participant_names(
    ids: List[Any],
    agents_by_id: Dict[str, Any],
    *,
    include_user: bool = False,
    include_all_team: bool = False,
) -> List[str]:
    names: List[str] = []
    if include_user:
        names.append("Director (usuario)")
    for raw in ids:
        pid = str(raw or "").strip()
        if not pid:
            continue
        agent = agents_by_id.get(pid)
        name = ((getattr(agent, "name", None) or "").strip() if agent else "")
        if not name:
            continue
        if name not in names:
            names.append(name)
    if not names and include_all_team:
        names.append("todo el equipo activo")
    return names


async def _messages_for_threads(
    db, account_id: UUID, thread_ids: List[UUID]
) -> Dict[UUID, List[Any]]:
    """Mensajes de los hilos indicados, agrupados por hilo en orden cronológico."""
    from sqlalchemy import select

    from .models import BoardroomDirectMessage

    grouped: Dict[UUID, List[Any]] = {tid: [] for tid in thread_ids}
    if not thread_ids:
        return grouped
    stmt = (
        select(BoardroomDirectMessage)
        .where(
            BoardroomDirectMessage.thread_id.in_(thread_ids),
            BoardroomDirectMessage.account_id == account_id,
        )
        .order_by(BoardroomDirectMessage.created_at.asc())
    )
    rows = list((await db.execute(stmt)).scalars().all())
    for m in rows:
        tid = m.thread_id
        if tid in grouped:
            grouped[tid].append(m)
        else:
            grouped.setdefault(tid, []).append(m)
    return grouped


async def _recent_chat_threads(db, company_id: UUID, account_id: UUID, limit: int = 200) -> List[Any]:
    from sqlalchemy import select

    from .models import BoardroomChatThread

    stmt = (
        select(BoardroomChatThread)
        .where(
            BoardroomChatThread.company_id == company_id,
            BoardroomChatThread.account_id == account_id,
        )
        .order_by(BoardroomChatThread.updated_at.desc())
        .limit(max(1, limit))
    )
    return list((await db.execute(stmt)).scalars().all())


def _chat_kind(thread: Any, msgs: List[Any]) -> str:
    """Clasifica el hilo: chat 1 a 1, grupal, entre agentes o con el usuario."""
    title = (getattr(thread, "title", "") or "")
    invited = [str(x or "") for x in (getattr(thread, "invited_agent_ids", None) or [])]
    owner_id = str(getattr(thread, "agent_id", "") or "")
    has_user = any(getattr(m, "role", None) == "user" for m in msgs)
    agent_speakers = {
        str(getattr(m, "speaker_agent_id", None) or getattr(m, "agent_id", None) or "")
        for m in msgs
        if getattr(m, "role", None) == "agent"
    }
    agent_speakers.discard("")
    if title.startswith("🤝") or (not has_user and len(agent_speakers) >= 2):
        return "chat entre agentes"
    participants = {owner_id, *invited} - {""}
    if len(participants) > 1 or len(agent_speakers) > 1:
        return "chat grupal"
    return "chat 1 a 1" if has_user else "chat con agente"


def _render_chat_conversation(
    thread: Any,
    msgs: List[Any],
    agents_by_id: Dict[str, Any],
    *,
    max_messages: int = 200,
    offset: int = 0,
) -> str:
    title = (getattr(thread, "title", "") or "Conversación").strip()
    kind = _chat_kind(thread, msgs)
    owner_id = str(getattr(thread, "agent_id", "") or "")
    owner = agents_by_id.get(owner_id)
    owner_name = (getattr(owner, "name", None) or "").strip() if owner else ""

    participant_ids: List[Any] = [owner_id]
    participant_ids.extend(getattr(thread, "invited_agent_ids", None) or [])
    participant_ids.extend(
        getattr(m, "speaker_agent_id", None) or getattr(m, "agent_id", None) or ""
        for m in msgs
        if getattr(m, "role", None) == "agent"
    )
    participants = _participant_names(
        participant_ids,
        agents_by_id,
        include_user=any(getattr(m, "role", None) == "user" for m in msgs),
    )

    total = len(msgs)
    effective_offset = max(0, total - max_messages) if (offset == 0 and total > max_messages) else offset
    shown = msgs[effective_offset : effective_offset + max_messages]
    created_at = _iso(getattr(thread, "created_at", None)) or (_iso(getattr(msgs[0], "created_at", None)) if msgs else "")
    updated_at = _iso(getattr(thread, "updated_at", None))

    lines = [
        f"### Conversación — {title}",
        f"- ID: `{thread.id}`",
        f"- Origen: {kind} (chat)",
        f"- Fecha inicio: {created_at[:19].replace('T', ' ') if created_at else 'desconocida'}",
        f"- Última actividad: {updated_at[:19].replace('T', ' ') if updated_at else 'desconocida'}",
    ]
    if owner_name:
        lines.append(f"- Agente principal: {owner_name}")
    lines.append(f"- Participantes: {', '.join(participants) if participants else 'sin participantes registrados'}")
    if total == 0:
        lines.append("\n_No hay mensajes registrados en esta conversación._")
        return "\n".join(lines)

    if total > len(shown) or effective_offset:
        range_txt = f"mensajes {effective_offset + 1}-{effective_offset + len(shown)} de {total}" if shown else f"0 de {total}"
        lines.append(f"- Mensajes: {total} (mostrando {range_txt})")
        if effective_offset > 0 and offset == 0:
            lines.append(
                f"_Se omitieron los primeros {effective_offset} mensaje(s) antiguos para conservar el final más reciente del hilo._"
            )
    else:
        lines.append(f"- Mensajes: {total}")
    lines.append("")

    for m in shown:
        speaker_role = getattr(m, "role", None)
        if speaker_role == "user":
            speaker = "Director (usuario)"
        elif speaker_role == "agent":
            sp_id = str(getattr(m, "speaker_agent_id", None) or getattr(m, "agent_id", None) or owner_id)
            agent = agents_by_id.get(sp_id)
            name = ((getattr(agent, "name", None) or "").strip() if agent else "") or "Agente"
            role = ((getattr(agent, "role_title", None) or "").strip() if agent else "")
            speaker = f"{name} ({role})" if role else name
        else:
            speaker = "Sistema"
        ts = _iso(getattr(m, "created_at", None))[:19].replace("T", " ")
        content = (getattr(m, "content", None) or "").strip() or "(sin contenido)"
        lines.append(f"**[{ts}] {speaker}:**\n{content}\n")

    remaining = max(0, total - (effective_offset + len(shown)))
    if remaining:
        lines.append(
            f"_Conversación truncada: hay {remaining} mensaje(s) más. "
            "Ajusta `max_messages` u `offset`._"
        )
    return "\n".join(lines).rstrip()


def _render_meeting_conversation(
    meeting: Any,
    turns: List[Any],
    agents_by_id: Dict[str, Any],
    *,
    max_messages: int = 200,
    offset: int = 0,
) -> str:
    title = (getattr(meeting, "title", "") or "Reunión").strip()
    total = len(turns)
    effective_offset = max(0, total - max_messages) if (offset == 0 and total > max_messages) else offset
    shown = turns[effective_offset : effective_offset + max_messages]

    invited_ids = [
        str(x or "").strip()
        for x in (getattr(meeting, "participant_agent_ids", None) or [])
        if str(x or "").strip()
    ]
    spoken_ids = [str(getattr(t, "agent_id", None) or "") for t in turns if getattr(t, "agent_id", None)]
    participants = _participant_names(
        [*invited_ids, *spoken_ids],
        agents_by_id,
        include_user=any(getattr(t, "speaker_type", None) == "user" for t in turns),
        include_all_team=not invited_ids and not spoken_ids,
    )

    started = _iso(getattr(meeting, "started_at", None))
    ended = _iso(getattr(meeting, "ended_at", None))
    agenda = (getattr(meeting, "agenda", None) or "").strip()
    status = getattr(meeting, "status", None) or ""

    lines = [
        f"### Conversación — {title}",
        f"- ID: `{meeting.id}`",
        "- Origen: videollamada / reunión (meeting)",
        f"- Fecha inicio: {started[:19].replace('T', ' ') if started else 'desconocida'}",
        f"- Fecha fin: {ended[:19].replace('T', ' ') if ended else 'en curso / sin registrar'}",
    ]
    if status:
        lines.append(f"- Estado: {status}")
    if agenda:
        lines.append(f"- Agenda: {agenda}")
    lines.append(f"- Participantes: {', '.join(participants) if participants else 'sin participantes registrados'}")
    lines.append(f"- Participación convocada: {'todo el equipo activo' if not invited_ids else 'agentes convocados'}")
    if (getattr(meeting, "summary_markdown", None) or "").strip():
        lines.append("- Acta disponible: sí (ver `boardroom_get_acta`)")

    if total == 0:
        lines.append("\n_No hay turnos registrados en esta conversación._")
        return "\n".join(lines)

    if total > len(shown) or effective_offset:
        range_txt = f"turnos {effective_offset + 1}-{effective_offset + len(shown)} de {total}" if shown else f"0 de {total}"
        lines.append(f"- Turnos: {total} (mostrando {range_txt})")
        if effective_offset > 0 and offset == 0:
            lines.append(
                f"_Se omitieron los primeros {effective_offset} turno(s) antiguos para conservar el final más reciente de la reunión._"
            )
    else:
        lines.append(f"- Turnos: {total}")
    lines.append("")

    for t in shown:
        ts = _iso(getattr(t, "created_at", None))[:19].replace("T", " ")
        speaker = (getattr(t, "speaker_name", None) or "").strip() or "Participante"
        role = (getattr(t, "speaker_role", None) or "").strip()
        speaker_txt = f"{speaker} ({role})" if role else speaker
        content = (getattr(t, "content", None) or "").strip() or "(sin contenido)"
        lines.append(f"**[{ts}] {speaker_txt}:**\n{content}")
        artifact = (getattr(t, "artifact_markdown", None) or "").strip()
        if artifact:
            lines.append(f"\n[Artefacto compartido]\n{artifact}")
        lines.append("")

    remaining = max(0, total - (effective_offset + len(shown)))
    if remaining:
        lines.append(
            f"_Conversación truncada: hay {remaining} turno(s) más. "
            "Ajusta `max_messages` u `offset`._"
        )
    return "\n".join(lines).rstrip()


async def _list_past_conversations(
    db,
    company_id: UUID,
    account_id: UUID,
    *,
    agent: str = "",
    query: str = "",
    source: str = "all",
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """Lista conversaciones pasadas (chats + reuniones) de la empresa, recientes primero."""
    from sqlalchemy import select

    from .models import BoardroomAgent, BoardroomDirectMessage, BoardroomMeeting, BoardroomTurn

    source = (source or "all").strip().lower()
    if source not in ("all", "chat", "meeting"):
        source = "all"
    limit = max(1, min(int(limit or 50), 100))
    agent_filter = (agent or "").strip().lower()
    query_filter = (query or "").strip().lower()

    agents = list(
        (await db.execute(select(BoardroomAgent).where(BoardroomAgent.company_id == company_id)))
        .scalars()
        .all()
    )
    agents_by_id = {str(a.id): a for a in agents}
    matching_agent_ids = {str(a.id) for a in agents if _agent_matches(a, agent_filter)} if agent_filter else set()

    def _agent_hit(participant_ids: set) -> bool:
        """¿Participa el agente indicado en la conversación?"""
        if not agent_filter:
            return True
        return bool(participant_ids & matching_agent_ids)

    def _query_hit(title: str, haystack_lower: str, participant_names: List[str]) -> bool:
        if not query_filter:
            return True
        title_lower = (title or "").lower()
        if query_filter in title_lower or query_filter in haystack_lower:
            return True
        return any(query_filter in p.lower() for p in participant_names)

    items: List[Dict[str, Any]] = []
    scan_limit = max(100, limit * 5)

    # --- Chats (1 a 1, grupales, entre agentes, heartbeat, reuniones vinculadas) ---
    if source in ("all", "chat"):
        threads = await _recent_chat_threads(db, company_id, account_id, limit=scan_limit)
        grouped = await _messages_for_threads(db, account_id, [t.id for t in threads])
        for t in threads:
            msgs = grouped.get(t.id, [])
            title = (t.title or "").strip()
            title_lower = title.lower()
            content_lower = "\n".join((m.content or "") for m in msgs).lower()
            haystack_lower = f"{title_lower}\n{content_lower}"

            participant_ids = {str(t.agent_id or ""), *[str(x or "") for x in (t.invited_agent_ids or [])]}
            participant_ids.update(
                str(getattr(m, "speaker_agent_id", None) or getattr(m, "agent_id", None) or "")
                for m in msgs
                if getattr(m, "role", None) == "agent"
            )
            participant_ids.discard("")
            invited_for_names: List[Any] = [str(t.agent_id or ""), *(t.invited_agent_ids or [])]
            invited_for_names.extend(
                getattr(m, "speaker_agent_id", None) or getattr(m, "agent_id", None) or ""
                for m in msgs
                if getattr(m, "role", None) == "agent"
            )
            participant_display = _participant_names(
                invited_for_names,
                agents_by_id,
                include_user=any(getattr(m, "role", None) == "user" for m in msgs),
            )

            if not _agent_hit(participant_ids):
                continue
            if not _query_hit(title, haystack_lower, participant_display):
                continue

            kind = _chat_kind(t, msgs)
            created_at = _iso(t.created_at)
            updated_at = _iso(t.updated_at) or created_at
            items.append(
                {
                    "id": str(t.id),
                    "source": "chat",
                    "kind": kind,
                    "title": title or "Conversación",
                    "created_at": created_at,
                    "updated_at": updated_at,
                    "participants": participant_display,
                    "message_count": len(msgs),
                    "sort_ts": _sort_ts(t.updated_at or t.created_at),
                }
            )

    # --- Mensajes legacy sin hilo (thread_id NULL): una conversación por agente ---
    if source in ("all", "chat"):
        from types import SimpleNamespace

        legacy_stmt = (
            select(BoardroomDirectMessage)
            .where(
                BoardroomDirectMessage.company_id == company_id,
                BoardroomDirectMessage.account_id == account_id,
                BoardroomDirectMessage.thread_id.is_(None),
            )
            .order_by(BoardroomDirectMessage.created_at.asc())
            .limit(1000)
        )
        legacy_msgs = list((await db.execute(legacy_stmt)).scalars().all())
        legacy_by_agent: Dict[str, List[Any]] = {}
        for m in legacy_msgs:
            agent_key = str(getattr(m, "agent_id", None) or "")
            if not agent_key:
                continue
            legacy_by_agent.setdefault(agent_key, []).append(m)

        for agent_key, msgs in legacy_by_agent.items():
            agent = agents_by_id.get(agent_key)
            owner_name = ((getattr(agent, "name", None) or "").strip() if agent else "") or "Agente"
            title = f"Conversación sin hilo — {owner_name}"
            title_lower = title.lower()
            content_lower = "\n".join((m.content or "") for m in msgs).lower()
            haystack_lower = f"{title_lower}\n{content_lower}"
            created_at = _iso(msgs[0].created_at)
            updated_at = _iso(msgs[-1].created_at) or created_at

            participant_ids = {agent_key}
            participant_ids.update(
                str(getattr(m, "speaker_agent_id", None) or getattr(m, "agent_id", None) or "")
                for m in msgs
                if getattr(m, "role", None) == "agent"
            )
            participant_ids.discard("")
            participant_display = _participant_names(
                [agent_key, *[getattr(m, "speaker_agent_id", None) or getattr(m, "agent_id", None) or "" for m in msgs if getattr(m, "role", None) == "agent"]],
                agents_by_id,
                include_user=any(getattr(m, "role", None) == "user" for m in msgs),
            )

            if not _agent_hit(participant_ids):
                continue
            if not _query_hit(title, haystack_lower, participant_display):
                continue

            synthetic_thread = SimpleNamespace(
                id=f"legacy:{agent_key}",
                title=title,
                created_at=msgs[0].created_at,
                updated_at=msgs[-1].created_at,
                agent_id=getattr(msgs[0], "agent_id", None),
                invited_agent_ids=[],
            )
            items.append(
                {
                    "id": f"legacy:{agent_key}",
                    "source": "chat",
                    "kind": _chat_kind(synthetic_thread, msgs),
                    "title": title,
                    "created_at": created_at,
                    "updated_at": updated_at,
                    "participants": participant_display,
                    "message_count": len(msgs),
                    "sort_ts": _sort_ts(msgs[-1].created_at or msgs[0].created_at),
                }
            )

    # --- Reuniones / videollamadas ---
    if source in ("all", "meeting"):
        mstmt = (
            select(BoardroomMeeting)
            .where(
                BoardroomMeeting.company_id == company_id,
                BoardroomMeeting.account_id == account_id,
            )
            .order_by(BoardroomMeeting.started_at.desc())
            .limit(scan_limit)
        )
        meetings = list((await db.execute(mstmt)).scalars().all())
        meeting_ids = [m.id for m in meetings]
        grouped_turns: Dict[UUID, List[Any]] = {mid: [] for mid in meeting_ids}
        if meeting_ids:
            tstmt = (
                select(BoardroomTurn)
                .where(BoardroomTurn.meeting_id.in_(meeting_ids))
                .order_by(BoardroomTurn.created_at.asc())
            )
            for turn in list((await db.execute(tstmt)).scalars().all()):
                grouped_turns.setdefault(turn.meeting_id, []).append(turn)

        for m in meetings:
            turns = grouped_turns.get(m.id, [])
            title = (m.title or "").strip()
            title_lower = title.lower()
            content_lower = "\n".join(
                f"{getattr(t, 'speaker_name', '') or ''}\n{getattr(t, 'content', '') or ''}"
                for t in turns
            ).lower()
            haystack_lower = f"{title_lower}\n{(m.agenda or '').lower()}\n{content_lower}"

            invited_ids = [str(x or "") for x in (m.participant_agent_ids or [])]
            participant_ids = set(invited_ids)
            participant_ids.update(str(getattr(t, "agent_id", None) or "") for t in turns if getattr(t, "agent_id", None))
            participant_ids.discard("")
            if not invited_ids:
                # Sin convocados explícitos, la reunión incluye a todo el equipo activo.
                participant_ids.update(str(a.id) for a in agents if getattr(a, "is_active", True))

            participant_display = _participant_names(
                [*invited_ids, *[str(getattr(t, "agent_id", None) or "") for t in turns if getattr(t, "agent_id", None)]],
                agents_by_id,
                include_user=any(getattr(t, "speaker_type", None) == "user" for t in turns),
                include_all_team=not invited_ids and not any(getattr(t, "agent_id", None) for t in turns),
            )

            if not _agent_hit(participant_ids):
                continue
            if not _query_hit(title, haystack_lower, participant_display):
                continue

            started = _iso(m.started_at)
            updated = _iso(m.ended_at or m.started_at)
            items.append(
                {
                    "id": str(m.id),
                    "source": "meeting",
                    "kind": "videollamada" if (m.mode or "") == "webrtc" else "reunión",
                    "title": title or "Reunión",
                    "created_at": started,
                    "updated_at": updated,
                    "participants": participant_display,
                    "message_count": len(turns),
                    "status": m.status,
                    "agenda": m.agenda,
                    "thread_id": str(m.thread_id) if m.thread_id else None,
                    "has_acta": bool((m.summary_markdown or "").strip()),
                    "sort_ts": _sort_ts(m.ended_at or m.started_at),
                }
            )

    items.sort(key=lambda x: x.get("sort_ts") or 0.0, reverse=True)
    trimmed = items[:limit]
    for item in trimmed:
        item.pop("sort_ts", None)
    return trimmed


async def _get_past_conversation(
    db,
    company_id: UUID,
    account_id: UUID,
    identifier: str,
    *,
    source: str = "auto",
    max_messages: int = 200,
    offset: int = 0,
) -> Optional[str]:
    """Recupera la transcripción completa de una conversación por ID (o prefijo) o título."""
    from sqlalchemy import select

    from .models import BoardroomAgent, BoardroomChatThread, BoardroomDirectMessage, BoardroomMeeting

    token = (identifier or "").strip().strip('"').strip("'")
    if not token:
        return None
    token_low = token.lower()
    source = (source or "auto").strip().lower()
    if source not in ("auto", "chat", "meeting"):
        source = "auto"
    max_messages = max(1, min(int(max_messages or 200), 1000))
    offset = max(0, int(offset or 0))

    agents = list(
        (await db.execute(select(BoardroomAgent).where(BoardroomAgent.company_id == company_id)))
        .scalars()
        .all()
    )
    agents_by_id = {str(a.id): a for a in agents}

    # ---------------- Chats ----------------
    if source in ("auto", "chat"):
        thread: Optional[BoardroomChatThread] = None

        # Mensajes legacy sin hilo: `legacy:<agent_id>` (IDs emitidos por boardroom_list_conversations).
        if token_low.startswith("legacy:"):
            from types import SimpleNamespace

            legacy_agent_token = token.split(":", 1)[1].strip()
            try:
                legacy_agent_id = UUID(legacy_agent_token)
            except ValueError:
                legacy_agent_id = None
            if legacy_agent_id is not None:
                legacy_stmt = (
                    select(BoardroomDirectMessage)
                    .where(
                        BoardroomDirectMessage.company_id == company_id,
                        BoardroomDirectMessage.account_id == account_id,
                        BoardroomDirectMessage.thread_id.is_(None),
                        BoardroomDirectMessage.agent_id == legacy_agent_id,
                    )
                    .order_by(BoardroomDirectMessage.created_at.asc())
                    .limit(1000)
                )
                legacy_msgs = list((await db.execute(legacy_stmt)).scalars().all())
                if legacy_msgs:
                    agent = agents_by_id.get(str(legacy_agent_id))
                    owner_name = ((getattr(agent, "name", None) or "").strip() if agent else "") or "Agente"
                    synthetic_thread = SimpleNamespace(
                        id=f"legacy:{legacy_agent_id}",
                        title=f"Conversación sin hilo — {owner_name}",
                        created_at=legacy_msgs[0].created_at,
                        updated_at=legacy_msgs[-1].created_at,
                        agent_id=legacy_agent_id,
                        invited_agent_ids=[],
                    )
                    return _render_chat_conversation(
                        synthetic_thread,
                        legacy_msgs,
                        agents_by_id,
                        max_messages=max_messages,
                        offset=offset,
                    )

        # 1. UUID exacto
        try:
            uid = UUID(token)
            thread = (
                await db.execute(
                    select(BoardroomChatThread).where(
                        BoardroomChatThread.company_id == company_id,
                        BoardroomChatThread.account_id == account_id,
                        BoardroomChatThread.id == uid,
                    )
                )
            ).scalar_one_or_none()
        except ValueError:
            thread = None

        # 2. Prefijo de ID / título
        if thread is None:
            recent = await _recent_chat_threads(db, company_id, account_id, limit=300)
            for t in recent:
                if str(t.id).lower().startswith(token_low):
                    thread = t
                    break
            if thread is None:
                for t in recent:
                    if token_low == (t.title or "").strip().lower():
                        thread = t
                        break
            if thread is None:
                for t in recent:
                    title_low = (t.title or "").strip().lower()
                    if token_low in title_low or title_low in token_low:
                        thread = t
                        break
            # 3. Coincidencia en el contenido de los mensajes
            if thread is None and token_low:
                grouped = await _messages_for_threads(db, account_id, [t.id for t in recent])
                for t in recent:
                    if any(token_low in (m.content or "").lower() for m in grouped.get(t.id, [])):
                        thread = t
                        break

        if thread is not None:
            msgs = (await _messages_for_threads(db, account_id, [thread.id])).get(thread.id, [])
            return _render_chat_conversation(
                thread,
                msgs,
                agents_by_id,
                max_messages=max_messages,
                offset=offset,
            )

    # ---------------- Reuniones ----------------
    if source in ("auto", "meeting"):
        meeting: Optional[BoardroomMeeting] = None

        try:
            uid = UUID(token)
            meeting = (
                await db.execute(
                    select(BoardroomMeeting).where(
                        BoardroomMeeting.company_id == company_id,
                        BoardroomMeeting.account_id == account_id,
                        BoardroomMeeting.id == uid,
                    )
                )
            ).scalar_one_or_none()
        except ValueError:
            meeting = None

        if meeting is None:
            mstmt = (
                select(BoardroomMeeting)
                .where(
                    BoardroomMeeting.company_id == company_id,
                    BoardroomMeeting.account_id == account_id,
                )
                .order_by(BoardroomMeeting.started_at.desc())
                .limit(300)
            )
            recent_meetings = list((await db.execute(mstmt)).scalars().all())
            for m in recent_meetings:
                if str(m.id).lower().startswith(token_low):
                    meeting = m
                    break
            if meeting is None:
                for m in recent_meetings:
                    if token_low == (m.title or "").strip().lower():
                        meeting = m
                        break
            if meeting is None:
                for m in recent_meetings:
                    title_low = (m.title or "").strip().lower()
                    if token_low in title_low or title_low in token_low:
                        meeting = m
                        break

        if meeting is not None:
            from .models import BoardroomTurn

            tstmt = (
                select(BoardroomTurn)
                .where(BoardroomTurn.meeting_id == meeting.id)
                .order_by(BoardroomTurn.created_at.asc())
            )
            turns = list((await db.execute(tstmt)).scalars().all())
            return _render_meeting_conversation(
                meeting,
                turns,
                agents_by_id,
                max_messages=max_messages,
                offset=offset,
            )

    return None
