import asyncio
import uuid
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from extensions.kogniboard.backend.router import convert_thread_to_meeting
from extensions.kogniboard.backend.schemas import ThreadToMeetingRequest
from extensions.kogniboard.backend.models import BoardroomMeeting, BoardroomTurn


class _FakeExecuteResult:
    def __init__(self, scalar=None, items=None):
        self._scalar = scalar
        self._items = items or []

    def scalar_one_or_none(self):
        return self._scalar

    def scalars(self):
        return SimpleNamespace(all=lambda: self._items)


def test_convert_thread_to_meeting_imports_history_and_long_artifact(monkeypatch):
    account_id = uuid.uuid4()
    company_id = uuid.uuid4()
    thread_id = uuid.uuid4()
    agent1_id = uuid.uuid4()
    agent2_id = uuid.uuid4()

    agent1 = SimpleNamespace(
        id=agent1_id,
        name="Elena",
        role_title="CTO",
        voice_id="ef_dora",
        is_active=True,
    )
    agent2 = SimpleNamespace(
        id=agent2_id,
        name="Marco",
        role_title="CFO",
        voice_id="em_alex",
        is_active=True,
    )
    company = SimpleNamespace(
        id=company_id,
        account_id=account_id,
        name="Kognito Labs",
        agents=[agent1, agent2],
    )
    thread = SimpleNamespace(
        id=thread_id,
        company_id=company_id,
        agent_id=agent1_id,
        account_id=account_id,
        title="Arquitectura Q2",
    )

    t0 = datetime(2026, 12, 6, 15, 0, tzinfo=timezone.utc)
    long_reply = "A" * 1500
    # Nota: el query ordena DESC y luego router hace reversed(), así que mockeamos en orden DESC
    raw_msgs_desc = [
        SimpleNamespace(
            role="agent",
            agent_id=agent1_id,
            speaker_agent_id=agent1_id,
            content=long_reply,
            created_at=t0 + timedelta(minutes=1),
        ),
        SimpleNamespace(
            role="user",
            agent_id=agent1_id,
            speaker_agent_id=None,
            content="Revisemos el plan técnico",
            created_at=t0,
        ),
    ]

    added_objects = []
    db = MagicMock()
    db.execute = AsyncMock(
        side_effect=[
            _FakeExecuteResult(scalar=thread),
            _FakeExecuteResult(items=raw_msgs_desc),
        ]
    )
    db.add = MagicMock(side_effect=lambda obj: added_objects.append(obj))
    db.flush = AsyncMock()
    db.commit = AsyncMock()

    monkeypatch.setattr(
        "extensions.kogniboard.backend.router._get_owned_company",
        AsyncMock(return_value=company),
    )

    captured_meeting_id = {}

    async def _fake_get_owned_meeting(_db, mid, _acc):
        captured_meeting_id["id"] = mid
        return next(o for o in added_objects if isinstance(o, BoardroomMeeting))

    monkeypatch.setattr(
        "extensions.kogniboard.backend.router._get_owned_meeting",
        _fake_get_owned_meeting,
    )

    payload = ThreadToMeetingRequest(
        title="",
        agenda="Definir presupuesto",
        mode="webrtc",
        participant_agent_ids=[],
        include_history=True,
    )

    meeting = asyncio.run(
        convert_thread_to_meeting(
            thread_id=thread_id,
            payload=payload,
            account_id=str(account_id),
            db=db,
        )
    )

    assert isinstance(meeting, BoardroomMeeting)
    assert meeting.title == "Arquitectura Q2"
    assert "Definir presupuesto" in meeting.agenda
    assert "Elena" in meeting.agenda
    assert meeting.participant_agent_ids == []

    turns = [o for o in added_objects if isinstance(o, BoardroomTurn)]
    assert len(turns) == 3

    assert turns[0].speaker_type == "user"
    assert turns[0].content == "Revisemos el plan técnico"

    assert turns[1].speaker_type == "agent"
    assert turns[1].speaker_name == "Elena"
    assert turns[1].artifact_markdown == long_reply
    assert "Artefactos" in turns[1].content

    assert turns[2].speaker_type == "system"
    assert "2 mensajes importados" in turns[2].content


def test_convert_thread_to_meeting_subset_and_no_history(monkeypatch):
    account_id = uuid.uuid4()
    company_id = uuid.uuid4()
    thread_id = uuid.uuid4()
    agent1_id = uuid.uuid4()
    agent2_id = uuid.uuid4()

    agent1 = SimpleNamespace(id=agent1_id, name="Elena", role_title="CTO", voice_id="ef_dora", is_active=True)
    agent2 = SimpleNamespace(id=agent2_id, name="Marco", role_title="CFO", voice_id="em_alex", is_active=True)
    company = SimpleNamespace(id=company_id, account_id=account_id, name="Kognito Labs", agents=[agent1, agent2])
    thread = SimpleNamespace(
        id=thread_id,
        company_id=company_id,
        agent_id=agent1_id,
        account_id=account_id,
        title="Nueva conversación",
    )

    added_objects = []
    db = MagicMock()
    db.execute = AsyncMock(return_value=_FakeExecuteResult(scalar=thread))
    db.add = MagicMock(side_effect=lambda obj: added_objects.append(obj))
    db.flush = AsyncMock()
    db.commit = AsyncMock()

    monkeypatch.setattr(
        "extensions.kogniboard.backend.router._get_owned_company",
        AsyncMock(return_value=company),
    )
    monkeypatch.setattr(
        "extensions.kogniboard.backend.router._get_owned_meeting",
        AsyncMock(side_effect=lambda _db, _mid, _acc: next(o for o in added_objects if isinstance(o, BoardroomMeeting))),
    )

    payload = ThreadToMeetingRequest(
        mode="text",
        participant_agent_ids=[agent1_id],
        include_history=False,
    )

    meeting = asyncio.run(
        convert_thread_to_meeting(
            thread_id=thread_id,
            payload=payload,
            account_id=str(account_id),
            db=db,
        )
    )

    assert meeting.title == "Videollamada de equipo · Elena"
    assert meeting.mode == "text"
    assert meeting.participant_agent_ids == [str(agent1_id)]
    assert [o for o in added_objects if isinstance(o, BoardroomTurn)] == []
