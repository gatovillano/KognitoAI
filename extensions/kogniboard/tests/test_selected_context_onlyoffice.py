"""Verificación del manifiesto de contexto seleccionado para documentos OnlyOffice."""

import asyncio
import uuid
from types import SimpleNamespace

from backend.cloud_docs import (
    format_selected_context_manifest,
    resolve_selected_context_text,
    summarize_selected_context_labels,
)


def test_onlyoffice_manifest_emits_reference_and_tool_instructions_without_content():
    doc_id = str(uuid.uuid4())
    manifest = format_selected_context_manifest(
        [
            {
                "id": doc_id,
                "type": "onlyoffice",
                "doc_source": "onlyoffice",
                "name": "[OnlyOffice] Plan Comercial 2026.docx",
            }
        ],
        onlyoffice_metadata={
            doc_id: {
                "filename": "Plan Comercial 2026.docx",
                "folder_path": "Propuestas",
            }
        },
    )

    assert "Plan Comercial 2026.docx" in manifest
    assert doc_id in manifest
    assert f'read_onlyoffice_document(document_id="{doc_id}")' in manifest
    assert f'edit_onlyoffice_document(document_id="{doc_id}", action=...)' in manifest
    assert "Propuestas" in manifest
    assert "NO busques estos documentos explorando carpetas de la nube" in manifest
    assert "get_document_content_tool" in manifest


def test_resolve_selected_context_text_onlyoffice_uses_metadata_not_file_bytes():
    account_id = str(uuid.uuid4())
    doc_id = uuid.uuid4()
    folder_id = uuid.uuid4()

    fake_doc = SimpleNamespace(
        id=doc_id,
        account_id=uuid.UUID(account_id),
        filename="Presupuesto Q4.docx",
        file_path="/ruta/inexistente/no-debe-leerse.docx",
        folder_id=folder_id,
    )
    fake_folder = SimpleNamespace(id=folder_id, name="Finanzas")

    class FakeDB:
        async def get(self, model, pk):
            if pk == doc_id:
                return fake_doc
            if pk == folder_id:
                return fake_folder
            return None

    result = asyncio.run(
        resolve_selected_context_text(
            db=FakeDB(),
            account_id=account_id,
            selected_context=[
                {
                    "id": str(doc_id),
                    "type": "onlyoffice",
                    "doc_source": "onlyoffice",
                    "name": "Presupuesto Q4.docx",
                }
            ],
            query_text="Revisen el presupuesto que adjunté",
        )
    )

    assert "Presupuesto Q4.docx" in result
    assert str(doc_id) in result
    assert "Finanzas" in result
    assert f'read_onlyoffice_document(document_id="{doc_id}")' in result


def test_summarize_selected_context_labels():
    labels = summarize_selected_context_labels(
        [
            {"id": "1", "name": "[OnlyOffice] Estrategia.docx", "doc_source": "onlyoffice"},
            {"id": "2", "name": "Manual Ventas.pdf", "doc_source": "rag"},
        ]
    )
    assert labels == "Estrategia.docx, Manual Ventas.pdf"


def test_meeting_turn_delivers_onlyoffice_manifest_to_acp_and_native_engines(monkeypatch):
    import backend.orchestrator as orch

    account_id = str(uuid.uuid4())
    doc_id = str(uuid.uuid4())
    agent = SimpleNamespace(
        id=uuid.uuid4(),
        name="Camila",
        role_title="Directora Financiera",
        department="Finanzas",
        is_active=True,
        is_moderator=False,
        system_prompt="Eres Camila.",
        voice_id="ef_dora",
        voice_speed=1.0,
        tts_engine="auto",
        elevenlabs_voice_id=None,
        avatar_color="#6366f1",
        avatar_emoji="📊",
    )
    company = SimpleNamespace(
        id=uuid.uuid4(),
        name="Acme",
        mission="Crecer",
        context_summary="",
        workspace_id=None,
        agents=[agent],
    )
    meeting = SimpleNamespace(
        id=uuid.uuid4(),
        title="Revisión Q4",
        agenda="Presupuesto",
        turns=[],
        participant_agent_ids=[],
    )
    selected_ctx = [
        {
            "id": doc_id,
            "type": "onlyoffice",
            "doc_source": "onlyoffice",
            "name": "Presupuesto_Q4.docx",
        }
    ]

    class FakeDB:
        async def get(self, model, pk):
            return None

        def add(self, obj):
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()

        async def flush(self):
            pass

        async def commit(self):
            pass

    async def fake_memory(*args, **kwargs):
        return ""

    async def fake_speakers(*args, **kwargs):
        return [agent], "direct"

    async def fake_skills(*args, **kwargs):
        return "", []

    class _FakeBoardroomTurn:
        def __init__(self, **kwargs):
            self.id = kwargs.get("id") or uuid.uuid4()
            self.speaker_type = kwargs.get("speaker_type", "agent")
            self.speaker_name = kwargs.get("speaker_name", "")
            self.speaker_role = kwargs.get("speaker_role", "")
            self.content = kwargs.get("content", "")
            self.artifact_markdown = kwargs.get("artifact_markdown")

    monkeypatch.setattr(orch, "BoardroomTurn", _FakeBoardroomTurn)
    monkeypatch.setattr(orch, "load_company_meeting_memory", fake_memory)
    monkeypatch.setattr(orch, "select_speakers", fake_speakers)
    monkeypatch.setattr(orch, "_resolve_slash_skills_block", fake_skills)

    # 1) ACP engines (opencode / antigravity) reciben el manifiesto en user_text (incluso en sesiones existentes)
    for acp_engine in ("opencode", "antigravity"):
        captured = {}

        async def fake_invoke_acp(**kwargs):
            captured.update(kwargs)
            return "Revisando el documento ahora."

        monkeypatch.setattr(orch, "_should_use_acp", lambda eng, llm=None, _e=acp_engine: _e)
        monkeypatch.setattr(orch, "_invoke_acp_engine", fake_invoke_acp)

        asyncio.run(
            orch.run_meeting_turn(
                db=FakeDB(),
                account_id=account_id,
                company=company,
                meeting=meeting,
                user_text="Revisa el documento que adjunté",
                selected_context=selected_ctx,
                engine=acp_engine,
                single_step=True,
                is_continuation=False,
            )
        )
        assert doc_id in captured["user_text"]
        assert f'read_onlyoffice_document(document_id="{doc_id}")' in captured["user_text"]

    # 2) Motor nativo recibe el manifiesto en HumanMessage
    captured_native = {}

    async def fake_resolve_llm(_account_id):
        return object()

    async def fake_invoke_native(account_id, llm, messages, **kwargs):
        captured_native["messages"] = messages
        return SimpleNamespace(content="Listo, lo reviso con su ID.")

    monkeypatch.setattr(orch, "_should_use_acp", lambda eng, llm=None: None)
    monkeypatch.setattr(orch, "_resolve_llm", fake_resolve_llm)
    monkeypatch.setattr(orch, "_invoke_llm_with_tools", fake_invoke_native)

    asyncio.run(
        orch.run_meeting_turn(
            db=FakeDB(),
            account_id=account_id,
            company=company,
            meeting=meeting,
            user_text="Revisa el documento que adjunté",
            selected_context=selected_ctx,
            engine=None,
            single_step=True,
            is_continuation=False,
        )
    )
    human_msg_text = captured_native["messages"][-1].content
    assert doc_id in human_msg_text
    assert f'read_onlyoffice_document(document_id="{doc_id}")' in human_msg_text
