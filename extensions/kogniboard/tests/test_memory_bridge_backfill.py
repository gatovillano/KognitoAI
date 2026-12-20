import asyncio
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from backend import memory_bridge


def test_backfill_replays_conversations_and_heartbeat(monkeypatch):
    monkeypatch.setenv("KOGNIBOARD_WORKSPACE_MEMORY_ENABLED", "true")
    account_id = uuid.uuid4()
    company_id = uuid.uuid4()
    workspace_id = uuid.uuid4()
    company = SimpleNamespace(
        id=company_id,
        account_id=account_id,
        workspace_id=workspace_id,
        name="Kognito Labs",
    )

    conversations = [
        {
            "id": str(uuid.uuid4()),
            "source": "chat",
            "kind": "chat 1 a 1",
            "title": "Decisión de memoria",
            "participants": ["Director (usuario)", "Ana"],
            "created_at": "2026-12-01T10:00:00+00:00",
            "updated_at": "2026-12-01T10:05:00+00:00",
            "message_count": 4,
        },
        {
            "id": str(uuid.uuid4()),
            "source": "meeting",
            "kind": "videollamada",
            "title": "Reunión de arquitectura",
            "participants": ["Ana", "CTO"],
            "created_at": "2026-12-02T10:00:00+00:00",
            "updated_at": "2026-12-02T11:00:00+00:00",
            "message_count": 20,
        },
    ]
    rendered_calls = []
    ingest_calls = []

    async def fake_list_past_conversations(_db, requested_company_id, requested_account_id, **kwargs):
        assert requested_company_id == company_id
        assert requested_account_id == account_id
        assert kwargs["limit"] == 50
        return conversations

    async def fake_get_past_conversation(_db, _company_id, _account_id, identifier, **kwargs):
        rendered_calls.append({"identifier": identifier, **kwargs})
        return f"### Conversación\n\nContenido histórico verificado de {identifier}"

    async def fake_ingest_event(**kwargs):
        ingest_calls.append(kwargs)
        return 1

    # `backfill_company_workspace_memory` importa ambos helpers dentro de la función;
    # se parcha el módulo real de conversaciones, no sólo el namespace de memoria.
    monkeypatch.setattr("backend.conversations_store._list_past_conversations", fake_list_past_conversations)
    monkeypatch.setattr("backend.conversations_store._get_past_conversation", fake_get_past_conversation)
    monkeypatch.setattr(memory_bridge, "ingest_event", fake_ingest_event)

    run = SimpleNamespace(
        id=uuid.uuid4(),
        trigger="scheduled",
        status="completed",
        tasks_processed=2,
        docs_created=1,
        summary_markdown="# Heartbeat\n\nDos entregables.",
        results_json=[{"status": "completed", "title": "Memoria"}],
        started_at=datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc),
        finished_at=datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc),
    )

    class FakeScalars:
        def all(self):
            return [run]

    class FakeResult:
        def scalars(self):
            return FakeScalars()

    class FakeDB:
        async def execute(self, _stmt):
            return FakeResult()

    result = asyncio.run(
        memory_bridge.backfill_company_workspace_memory(
            FakeDB(),
            account_id=str(account_id),
            company=company,
            conversation_limit=50,
            max_messages_per_conversation=500,
            include_heartbeat=True,
        )
    )

    assert result == {"conversations": 2, "heartbeat": 1, "failed": 0, "skipped": 0}
    assert len(rendered_calls) == 2
    assert rendered_calls[0]["max_messages"] == 500
    assert {call["source_type"] for call in ingest_calls} == {"chat", "meeting", "heartbeat"}

    chat_call = next(call for call in ingest_calls if call["source_type"] == "chat")
    assert chat_call["source_id"] == conversations[0]["id"]
    assert chat_call["extra_metadata"]["backfill"] is True
    assert chat_call["extra_metadata"]["thread_id"] == conversations[0]["id"]
    assert chat_call["extra_metadata"]["meeting_id"] is None

    heartbeat_call = next(call for call in ingest_calls if call["source_type"] == "heartbeat")
    assert heartbeat_call["source_id"] == str(run.id)
    assert "RESULTADOS ESTRUCTURADOS" in heartbeat_call["content"]
    assert heartbeat_call["extra_metadata"]["tasks_processed"] == 2


def test_backfill_requires_workspace_memory(monkeypatch):
    monkeypatch.setenv("KOGNIBOARD_WORKSPACE_MEMORY_ENABLED", "true")
    company = SimpleNamespace(workspace_id=None)

    result = asyncio.run(
        memory_bridge.backfill_company_workspace_memory(
            SimpleNamespace(),
            account_id=str(uuid.uuid4()),
            company=company,
        )
    )

    assert result == {"conversations": 0, "heartbeat": 0, "failed": 0, "skipped": 1}
