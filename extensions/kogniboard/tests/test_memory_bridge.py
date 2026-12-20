import asyncio
import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from backend import memory_bridge


def _company(workspace_id=None):
    return SimpleNamespace(
        id=uuid.uuid4(),
        account_id=uuid.uuid4(),
        workspace_id=workspace_id if workspace_id is not None else uuid.uuid4(),
        name="Empresa Kognito",
    )


def _enable(monkeypatch, target="vector"):
    monkeypatch.setenv("KOGNIBOARD_WORKSPACE_MEMORY_ENABLED", "true")
    monkeypatch.setenv("KOGNIBOARD_WORKSPACE_MEMORY_TARGET", target)

    async def fake_source_already_ingested(**_kwargs):
        return False

    async def fake_document_in_workspace(**_kwargs):
        return True

    monkeypatch.setattr(memory_bridge, "_source_already_ingested", fake_source_already_ingested)
    monkeypatch.setattr(memory_bridge, "_document_in_workspace", fake_document_in_workspace)


def test_disabled_does_not_call_extractor_or_memory(monkeypatch):
    monkeypatch.delenv("KOGNIBOARD_WORKSPACE_MEMORY_ENABLED", raising=False)

    async def fail_if_called(**_kwargs):
        raise AssertionError("memory should not be called while disabled")

    monkeypatch.setattr(memory_bridge, "extract_atomic_memories", fail_if_called)

    result = asyncio.run(
        memory_bridge.ingest_event(
            account_id=str(uuid.uuid4()),
            company=_company(),
            source_type="meeting",
            source_id=uuid.uuid4(),
            source_title="Reunión",
            content="Se decidió migrar a pgvector.",
        )
    )

    assert result == 0


def test_requires_workspace(monkeypatch):
    _enable(monkeypatch, "both")
    company = _company()
    company.workspace_id = None

    async def fail_if_called(**_kwargs):
        raise AssertionError("memory should not be called without workspace_id")

    monkeypatch.setattr(memory_bridge, "extract_atomic_memories", fail_if_called)

    result = asyncio.run(
        memory_bridge.ingest_event(
            account_id=str(uuid.uuid4()),
            company=company,
            source_type="meeting",
            source_id=uuid.uuid4(),
            source_title="Reunión",
            content="Se decidió migrar a pgvector.",
        )
    )

    assert result == 0


def test_vector_dual_write_preserves_workspace_source_and_metadata(monkeypatch):
    _enable(monkeypatch, "vector")
    account_id = str(uuid.uuid4())
    company = _company()
    source_id = uuid.uuid4()
    occurred_at = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    add_calls = []
    schedule_calls = []

    async def fake_extract(**kwargs):
        assert kwargs["source_type"] == "meeting"
        assert kwargs["source_id"] == str(source_id)
        assert kwargs["source_title"] == "Reunión de arquitectura"
        return [
            {
                "content": "Se decidió migrar la memoria a pgvector.",
                "topic": "Infraestructura",
                "category": "decision",
                "memory_type": "agent_memory",
            }
        ]

    async def fake_add_memory(**kwargs):
        add_calls.append(kwargs)

    async def fake_schedule(**kwargs):
        schedule_calls.append(kwargs)

    monkeypatch.setattr(memory_bridge, "extract_atomic_memories", fake_extract)
    monkeypatch.setattr("core.memory_manager.add_memory_to_vector_db", fake_add_memory)
    monkeypatch.setattr(
        "knowledge_graph.memory_graph_processor.schedule_memory_graph_processing",
        fake_schedule,
    )

    result = asyncio.run(
        memory_bridge.ingest_event(
            account_id=account_id,
            company=company,
            source_type="meeting",
            source_id=source_id,
            source_title="Reunión de arquitectura",
            content="Transcripción completa...",
            participants=["Ana", "Ana", "CTO"],
            occurred_at=occurred_at,
            extra_metadata={"meeting_id": str(source_id)},
        )
    )

    assert result == 1
    assert len(add_calls) == 1
    call = add_calls[0]
    assert call["account_id"] == account_id
    assert call["workspace_id"] == str(company.workspace_id)
    assert call["type"] == "agent_memory"
    assert call["topic"] == "Infraestructura"
    assert call["category"] == "decision"
    assert call["thread_id"] == str(source_id)
    assert "Se decidió migrar la memoria a pgvector." in call["content"]
    assert "[Procedencia KogniBoard]" in call["content"]
    assert "source_type: meeting" in call["content"]
    assert f"source_id: {source_id}" in call["content"]
    assert f"workspace_id: {company.workspace_id}" in call["content"]
    assert f"company_id: {company.id}" in call["content"]
    assert "participants: Ana, CTO" in call["content"]
    assert "meeting_id" in call["content"]
    assert schedule_calls == []


def test_non_uuid_source_id_is_preserved_without_breaking_uuid_thread_column(monkeypatch):
    _enable(monkeypatch, "vector")
    add_calls = []

    async def fake_extract(**_kwargs):
        return [{"content": "Memoria de una ventana de chat.", "memory_type": "agent_memory"}]

    async def fake_add_memory(**kwargs):
        add_calls.append(kwargs)

    monkeypatch.setattr(memory_bridge, "extract_atomic_memories", fake_extract)
    monkeypatch.setattr("core.memory_manager.add_memory_to_vector_db", fake_add_memory)

    source_id = "chat-1:turn:5"
    asyncio.run(
        memory_bridge.ingest_event(
            account_id=str(uuid.uuid4()),
            company=_company(),
            source_type="chat_window",
            source_id=source_id,
            source_title="Chat",
            content="Contenido",
        )
    )

    assert len(add_calls) == 1
    assert add_calls[0]["thread_id"] is None
    assert f"source_id: {source_id}" in add_calls[0]["content"]


def test_graph_and_both_trigger_memory_graph_processing(monkeypatch):
    _enable(monkeypatch, "graph")
    account_id = str(uuid.uuid4())
    schedule_calls = []

    async def fake_extract(**_kwargs):
        return [
            {
                "content": "Ana lidera el proyecto de memoria.",
                "topic": "Proyectos",
                "category": "person",
                "memory_type": "agent_memory",
            }
        ]

    async def fake_add_memory(**_kwargs):
        return None

    async def fake_schedule(**kwargs):
        schedule_calls.append(kwargs)

    monkeypatch.setattr(memory_bridge, "extract_atomic_memories", fake_extract)
    monkeypatch.setattr("core.memory_manager.add_memory_to_vector_db", fake_add_memory)
    monkeypatch.setattr(
        "knowledge_graph.memory_graph_processor.schedule_memory_graph_processing",
        fake_schedule,
    )

    result = asyncio.run(
        memory_bridge.ingest_event(
            account_id=account_id,
            company=_company(),
            source_type="heartbeat",
            source_id=uuid.uuid4(),
            source_title="Heartbeat",
            content="Ana lidera el proyecto de memoria.",
        )
    )

    assert result == 1
    assert schedule_calls == [{"account_id": account_id}]


def test_no_candidates_does_not_schedule_graph(monkeypatch):
    _enable(monkeypatch, "both")

    async def fake_extract(**_kwargs):
        return []

    async def fail_schedule(**_kwargs):
        raise AssertionError("graph should not run without memories")

    monkeypatch.setattr(memory_bridge, "extract_atomic_memories", fake_extract)
    monkeypatch.setattr(
        "knowledge_graph.memory_graph_processor.schedule_memory_graph_processing",
        fail_schedule,
    )

    result = asyncio.run(
        memory_bridge.ingest_event(
            account_id=str(uuid.uuid4()),
            company=_company(),
            source_type="chat",
            source_id=uuid.uuid4(),
            source_title="Chat",
            content="Hola",
        )
    )

    assert result == 0


def test_already_ingested_source_is_not_reprocessed(monkeypatch):
    _enable(monkeypatch, "both")

    async def source_already_ingested(**_kwargs):
        return True

    async def fail_if_called(**_kwargs):
        raise AssertionError("duplicate source should not invoke extraction or insertion")

    monkeypatch.setattr(memory_bridge, "_source_already_ingested", source_already_ingested)
    monkeypatch.setattr(memory_bridge, "extract_atomic_memories", fail_if_called)
    monkeypatch.setattr("core.memory_manager.add_memory_to_vector_db", fail_if_called)

    result = asyncio.run(
        memory_bridge.ingest_event(
            account_id=str(uuid.uuid4()),
            company=_company(),
            source_type="meeting",
            source_id=uuid.uuid4(),
            source_title="Reunión",
            content="Contenido",
        )
    )

    assert result == 0


def test_unconfirmed_vector_insertion_is_not_counted_or_sent_to_graph(monkeypatch):
    _enable(monkeypatch, "both")
    schedule_calls = []

    async def fake_extract(**_kwargs):
        return [{"content": "Memoria verificada.", "memory_type": "agent_memory"}]

    async def fake_add_memory(**_kwargs):
        return None

    async def document_in_workspace(**_kwargs):
        return False

    async def fake_schedule(**kwargs):
        schedule_calls.append(kwargs)

    monkeypatch.setattr(memory_bridge, "extract_atomic_memories", fake_extract)
    monkeypatch.setattr(memory_bridge, "_document_in_workspace", document_in_workspace)
    monkeypatch.setattr("core.memory_manager.add_memory_to_vector_db", fake_add_memory)
    monkeypatch.setattr(
        "knowledge_graph.memory_graph_processor.schedule_memory_graph_processing",
        fake_schedule,
    )

    result = asyncio.run(
        memory_bridge.ingest_event(
            account_id=str(uuid.uuid4()),
            company=_company(),
            source_type="meeting",
            source_id=uuid.uuid4(),
            source_title="Reunión",
            content="Contenido",
        )
    )

    assert result == 0
    assert schedule_calls == []


def test_memory_failure_does_not_break_original_process(monkeypatch):
    _enable(monkeypatch, "both")

    async def fake_extract(**_kwargs):
        raise RuntimeError("LLM unavailable")

    monkeypatch.setattr(memory_bridge, "extract_atomic_memories", fake_extract)

    result = asyncio.run(
        memory_bridge.ingest_event(
            account_id=str(uuid.uuid4()),
            company=_company(),
            source_type="meeting",
            source_id=uuid.uuid4(),
            source_title="Reunión",
            content="Contenido",
        )
    )

    assert result == 0


def test_extract_atomic_memories_reuses_kognitoai_pipeline(monkeypatch):
    account_id = str(uuid.uuid4())
    filter_calls = []
    received_prompt = ""

    class FakeLLM:
        async def ainvoke(self, prompt):
            nonlocal received_prompt
            received_prompt = prompt
            return SimpleNamespace(
                content=json.dumps(
                    {
                        "memories": [
                            {
                                "content": "Se decidió migrar a pgvector para memoria vectorial.",
                                "topic": "Infraestructura",
                                "category": "decision",
                                "memory_type": "agent_memory",
                            }
                        ]
                    }
                )
            )

    async def fake_get_llm_for_user(requested_account_id, purpose=None):
        assert requested_account_id == account_id
        assert purpose == "fast"
        return FakeLLM()

    async def fake_filter_workspace_duplicates(*, account_id, workspace_id, candidates, threshold):
        filter_calls.append(
            {
                "account_id": account_id,
                "workspace_id": workspace_id,
                "candidates": candidates,
                "threshold": threshold,
            }
        )
        return candidates

    monkeypatch.setattr("core.llm_manager.get_llm_for_user", fake_get_llm_for_user)
    monkeypatch.setattr(memory_bridge, "_filter_workspace_duplicates", fake_filter_workspace_duplicates)

    memories = asyncio.run(
        memory_bridge.extract_atomic_memories(
            account_id=account_id,
            source_type="meeting",
            source_id="meeting-1",
            source_title="Reunión de arquitectura",
            content="Se decidió migrar a pgvector.",
            participants=["Ana", "CTO"],
            occurred_at="2026-12-10",
            extra_metadata={"meeting_id": "meeting-1"},
        )
    )

    assert len(memories) == 1
    assert memories[0]["memory_type"] == "agent_memory"
    assert memories[0]["category"] == "decision"
    assert "ORIGEN KOGNIBOARD" in received_prompt
    assert "Reunión de arquitectura" in received_prompt
    assert "Se decidió migrar a pgvector." in received_prompt
    assert "No inventes datos" in received_prompt
    assert len(filter_calls) == 1
    assert filter_calls[0]["account_id"] == account_id


def test_extract_atomic_memories_ignores_invalid_json(monkeypatch):
    class FakeLLM:
        async def ainvoke(self, _prompt):
            return SimpleNamespace(content="no es JSON")

    async def fake_get_llm_for_user(_account_id, purpose=None):
        return FakeLLM()

    monkeypatch.setattr("core.llm_manager.get_llm_for_user", fake_get_llm_for_user)

    result = asyncio.run(
        memory_bridge.extract_atomic_memories(
            account_id=str(uuid.uuid4()),
            source_type="chat",
            source_id="chat-1",
            source_title="Chat",
            content="Contenido suficientemente largo para intentar extraer memoria.",
        )
    )

    assert result == []


def test_workspace_duplicate_query_is_restricted_to_same_workspace(monkeypatch):
    account_id = str(uuid.uuid4())
    workspace_id = str(uuid.uuid4())
    executed = []

    class FakeEmbeddings:
        async def aembed_documents(self, texts):
            assert texts == ["Memoria verificada en otro workspace."]
            return [[0.1, 0.2, 0.3]]

    class FakeResult:
        def scalar_one_or_none(self):
            return None

    class RecordingDBSession:
        def __init__(self, _session_factory):
            self.db = self

        async def __aenter__(self):
            return self

        async def __aexit__(self, _exc_type, _exc, _tb):
            return None

        async def execute(self, query, params):
            executed.append({"sql": str(query), "params": params})
            return FakeResult()

    monkeypatch.setattr("utils.db_session.DBSession", RecordingDBSession)
    monkeypatch.setattr("utils.embeddings.get_embedding_model", lambda: FakeEmbeddings())

    result = asyncio.run(
        memory_bridge._filter_workspace_duplicates(
            account_id=account_id,
            workspace_id=workspace_id,
            candidates=[{"content": "Memoria verificada en otro workspace."}],
            threshold=0.88,
        )
    )

    assert len(result) == 1
    assert len(executed) == 1
    sql = executed[0]["sql"]
    assert "workspace_id = CAST(:workspace_id AS uuid)" in sql
    assert "cmetadata->>'workspace_id'" in sql
    assert executed[0]["params"]["workspace_id"] == workspace_id
    assert executed[0]["params"]["account_id"] == account_id


def test_conversation_window_due_uses_turn_interval(monkeypatch):
    monkeypatch.setenv("KOGNIBOARD_WORKSPACE_MEMORY_TURN_INTERVAL", "5")

    assert not memory_bridge.conversation_window_due(0)
    assert not memory_bridge.conversation_window_due(1)
    assert not memory_bridge.conversation_window_due(4)
    assert memory_bridge.conversation_window_due(5)
    assert memory_bridge.conversation_window_due(10)
    assert not memory_bridge.conversation_window_due(10, interval=0)
    assert memory_bridge.conversation_window_due(3, interval=3)


def test_render_memory_content_includes_only_real_metadata():
    rendered = memory_bridge.render_memory_content(
        "Memoria atómica.",
        {
            "source_type": "chat",
            "source_id": "thread-1",
            "participants": [],
            "extra": {},
            "workspace_id": "workspace-1",
        },
    )

    assert rendered.startswith("Memoria atómica.")
    assert "source_type: chat" in rendered
    assert "source_id: thread-1" in rendered
    assert "workspace_id: workspace-1" in rendered
    assert "participants:" not in rendered
    assert "extra_metadata:" not in rendered
