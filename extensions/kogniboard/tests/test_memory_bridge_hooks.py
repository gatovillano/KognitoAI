import asyncio
import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from langchain_core.messages import AIMessage

from backend import heartbeat, memory_bridge
from backend import orchestrator


def _company():
    return SimpleNamespace(
        id=uuid.uuid4(),
        account_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        name="Kognito Labs",
        mission="Construir memoria útil",
        context_summary="",
        agents=[],
    )


def _db():
    db = SimpleNamespace(committed=0, executed=[], added=[])

    async def commit():
        db.committed += 1

    async def execute(stmt):
        db.executed.append(stmt)
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))

    def add(obj):
        db.added.append(obj)

    db.commit = commit
    db.execute = execute
    db.add = add
    return db


def _enable(monkeypatch):
    monkeypatch.setenv("KOGNIBOARD_WORKSPACE_MEMORY_ENABLED", "true")
    monkeypatch.setenv("KOGNIBOARD_WORKSPACE_MEMORY_TARGET", "both")


def _capture_memory(monkeypatch, calls):
    async def fake_ingest_event(**kwargs):
        calls.append(kwargs)
        return 1

    monkeypatch.setattr(memory_bridge, "ingest_event", fake_ingest_event)


def _fake_notes(monkeypatch):
    class FakeNotesManager:
        def __init__(self, _db):
            pass

        async def add_note(self, **_kwargs):
            return {"id": 123}

    monkeypatch.setattr(orchestrator, "NotesManager", FakeNotesManager)


def _fake_tasks(monkeypatch):
    class FakeTasksManager:
        def __init__(self, _db):
            pass

    monkeypatch.setattr(orchestrator, "TasksManager", FakeTasksManager)


def _fake_acta(monkeypatch):
    async def fake_create_and_index_acta(_db, **kwargs):
        return SimpleNamespace(id=uuid.uuid4(), **kwargs)

    monkeypatch.setattr(orchestrator, "create_and_index_acta", fake_create_and_index_acta)


def _fake_llm(monkeypatch, payload):
    async def fake_resolve_llm(_account_id):
        return object()

    async def fake_invoke(_account_id, _llm, _messages, **_kwargs):
        return AIMessage(content=json.dumps(payload))

    monkeypatch.setattr(orchestrator, "_should_use_acp", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(orchestrator, "_resolve_llm", fake_resolve_llm)
    monkeypatch.setattr(orchestrator, "_invoke_llm_with_fallback", fake_invoke)


def test_finalize_meeting_dual_writes_conversation_and_summary_to_memory(monkeypatch):
    _enable(monkeypatch)
    memory_calls = []
    _capture_memory(monkeypatch, memory_calls)
    _fake_notes(monkeypatch)
    _fake_tasks(monkeypatch)
    _fake_acta(monkeypatch)
    _fake_llm(
        monkeypatch,
        {
            "title": "Migración a memoria vectorial",
            "summary_markdown": "# Acta\n\nSe decidió migrar a pgvector.",
            "tasks": [],
        },
    )

    account_id = str(uuid.uuid4())
    company = _company()
    meeting_id = uuid.uuid4()
    meeting = SimpleNamespace(
        id=meeting_id,
        company_id=company.id,
        account_id=company.account_id,
        title="Reunión de Directorio",
        agenda="Infraestructura",
        status="active",
        mode="webrtc",
        summary_markdown=None,
        summary_note_id=None,
        created_tasks_count=0,
        started_at=datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc),
        ended_at=None,
        turns=[
            SimpleNamespace(
                speaker_name="Ana",
                speaker_role="CTO",
                content="Se decidió migrar a pgvector.",
                artifact_markdown=None,
                created_at=datetime(2026, 12, 10, 12, 1, tzinfo=timezone.utc),
            )
        ],
    )

    asyncio.run(orchestrator.finalize_meeting(db=_db(), account_id=account_id, company=company, meeting=meeting))

    assert len(memory_calls) == 1
    event = memory_calls[0]
    assert event["account_id"] == account_id
    assert event["company"] is company
    assert event["source_type"] == "meeting"
    assert event["source_id"] == meeting_id
    assert event["source_title"] == "Migración a memoria vectorial"
    assert "Se decidió migrar a pgvector." in event["content"]
    assert "ACTA GENERADA" in event["content"]
    assert "TRANSCRIPCIÓN ORIGINAL" in event["content"]
    assert "Ana (CTO)" in event["participants"]
    assert event["extra_metadata"]["meeting_id"] == str(meeting_id)


def test_finalize_chat_thread_acta_dual_writes_conversation_and_summary(monkeypatch):
    _enable(monkeypatch)
    memory_calls = []
    _capture_memory(monkeypatch, memory_calls)
    _fake_notes(monkeypatch)
    _fake_tasks(monkeypatch)

    async def fake_create_and_index_acta(_db, **kwargs):
        return SimpleNamespace(id=uuid.uuid4(), **kwargs)

    monkeypatch.setattr(orchestrator, "create_and_index_acta", fake_create_and_index_acta)
    monkeypatch.setattr(orchestrator, "serialize_acta", lambda acta, include_full=True: {"id": str(acta.id)})

    async def fake_refresh(obj):
        return obj

    db = _db()
    db.refresh = fake_refresh

    _fake_llm(
        monkeypatch,
        {
            "title": "Acuerdo de memoria",
            "summary_markdown": "# Acta\n\nSe acordó guardar memorias atómicas.",
            "tasks": [],
        },
    )

    account_id = str(uuid.uuid4())
    company = _company()
    thread_id = uuid.uuid4()
    thread = SimpleNamespace(
        id=thread_id,
        title="Conversación principal",
        created_at=datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc),
        updated_at=datetime(2026, 12, 10, 12, 5, tzinfo=timezone.utc),
    )
    messages = [
        SimpleNamespace(
            role="user",
            speaker_agent_id=None,
            agent_id=uuid.uuid4(),
            content="¿Guardamos memoria atómica?",
        ),
        SimpleNamespace(
            role="agent",
            speaker_agent_id=None,
            agent_id=uuid.uuid4(),
            content="Sí, memorias atómicas verificadas.",
        ),
    ]

    asyncio.run(
        orchestrator.finalize_chat_thread_acta(
            db=db,
            account_id=account_id,
            company=company,
            thread=thread,
            messages=messages,
        )
    )

    assert len(memory_calls) == 1
    event = memory_calls[0]
    assert event["source_type"] == "chat"
    assert event["source_id"] == thread_id
    assert event["source_title"] == "Acuerdo de memoria"
    assert "Se acordó guardar memorias atómicas." in event["content"]
    assert "CONVERSACIÓN ORIGINAL" in event["content"]
    assert "¿Guardamos memoria atómica?" in event["content"]
    assert "Director (Usuario)" in event["participants"]
    assert event["extra_metadata"]["thread_id"] == str(thread_id)


def test_heartbeat_run_feeds_workspace_memory_with_structured_results(monkeypatch):
    _enable(monkeypatch)
    memory_calls = []
    _capture_memory(monkeypatch, memory_calls)

    run = SimpleNamespace(
        id=uuid.uuid4(),
        status="completed",
        tasks_processed=2,
        docs_created=1,
        summary_markdown="# Heartbeat\n\nSe completaron dos entregables.",
        results_json=[{"task_id": "1", "status": "completed", "title": "Memoria"}],
        finished_at=datetime(2026, 12, 10, 13, 0, tzinfo=timezone.utc),
    )
    company = _company()

    result = asyncio.run(
        heartbeat._remember_heartbeat_run(
            account_id=str(company.account_id),
            company=company,
            run=run,
            trigger="scheduled",
            extra_metadata={"mode": "tasks_processed"},
        )
    )

    assert result == 1
    assert len(memory_calls) == 1
    event = memory_calls[0]
    assert event["source_type"] == "heartbeat"
    assert event["source_id"] == run.id
    assert event["source_title"] == f"Heartbeat KogniBoard: {company.name}"
    assert "Se completaron dos entregables." in event["content"]
    assert "RESULTADOS ESTRUCTURADOS" in event["content"]
    assert '"title": "Memoria"' in event["content"]
    assert event["extra_metadata"]["trigger"] == "scheduled"
    assert event["extra_metadata"]["tasks_processed"] == 2
    assert event["extra_metadata"]["mode"] == "tasks_processed"


def test_agent_to_agent_conversation_feeds_workspace_memory(monkeypatch):
    _enable(monkeypatch)
    memory_calls = []
    _capture_memory(monkeypatch, memory_calls)

    async def fake_load_meeting_memory(**_kwargs):
        return ""

    async def fake_once(**kwargs):
        result = {
            "thread_id": str(uuid.uuid4()),
            "thread_title": "🤝 Ana ↔ CTO",
            "from_agent_id": str(uuid.uuid4()),
            "from_agent_name": kwargs["sender_agent"].name,
            "from_agent_role": kwargs["sender_agent"].role_title,
            "to_agent_id": str(uuid.uuid4()),
            "to_agent_name": kwargs["recipient_agent"].name,
            "to_agent_role": kwargs["recipient_agent"].role_title,
            "message": kwargs["message_text"],
            "reply": "Aprobado: memoria atómica con procedencia.",
            "sender_message_id": str(uuid.uuid4()),
            "reply_message_id": str(uuid.uuid4()),
            "created_at": datetime(2026, 12, 10, 13, 0, tzinfo=timezone.utc).isoformat(),
            "closed": True,
            "followup_requested": False,
            "followup_message": None,
        }
        return result, kwargs.get("thread") or SimpleNamespace(id=uuid.uuid4())

    monkeypatch.setattr(orchestrator, "load_company_meeting_memory", fake_load_meeting_memory)
    monkeypatch.setattr(orchestrator, "_send_agent_to_agent_message_once", fake_once)

    sender = SimpleNamespace(id=uuid.uuid4(), name="Ana", role_title="CTO")
    recipient = SimpleNamespace(id=uuid.uuid4(), name="Luis", role_title="CIO")
    company = _company()
    account_id = str(uuid.uuid4())

    result = asyncio.run(
        orchestrator.send_agent_to_agent_message(
            db=_db(),
            account_id=account_id,
            company=company,
            sender_agent=sender,
            recipient_agent=recipient,
            message_text="¿Aprobamos memoria atómica?",
            max_turns=1,
            context_label="heartbeat",
        )
    )

    assert len(memory_calls) == 1
    event = memory_calls[0]
    assert event["source_type"] == "agent_conversation"
    assert event["source_title"] == "🤝 Ana ↔ CTO"
    assert event["participants"] == ["Ana", "Luis"]
    assert "¿Aprobamos memoria atómica?" in event["content"]
    assert "Aprobado: memoria atómica con procedencia." in event["content"]
    assert event["extra_metadata"]["context_label"] == "heartbeat"
    assert event["extra_metadata"]["closed"] is True
    assert result["num_turns"] == 1


def test_schedule_ingest_event_runs_in_background_with_company_snapshot(monkeypatch):
    _enable(monkeypatch)
    started = asyncio.Event()
    release = asyncio.Event()
    captured = []

    async def slow_ingest_event(**kwargs):
        captured.append(kwargs)
        started.set()
        await release.wait()
        return 1

    monkeypatch.setattr(memory_bridge, "ingest_event", slow_ingest_event)

    async def run():
        company = _company()
        task = memory_bridge.schedule_ingest_event(
            account_id=str(company.account_id),
            company=company,
            source_type="chat_window",
            source_id="thread-1:turn:1",
            source_title="Chat KogniBoard — turno 1",
            content="**Usuario**: Hola\n**Ana**: Listo",
            participants=["Director (usuario)", "Ana"],
        )
        assert task is not None
        assert not task.done()
        await started.wait()
        release.set()
        await task
        return company

    company = asyncio.run(run())
    assert len(captured) == 1
    assert captured[0]["source_type"] == "chat_window"
    assert captured[0]["company"] is not company
    assert captured[0]["company"].id == company.id
    assert captured[0]["company"].workspace_id == company.workspace_id
    assert captured[0]["company"].name == company.name
