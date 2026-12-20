"""Etiqueta [[ARTEFACTO]] en el chat 1 a 1: separación contenido/artefacto,
prompt que la instruye y contexto con artefacto para el historial del LLM."""
import uuid
from types import SimpleNamespace

from backend import orchestrator
from backend.orchestrator import (
    _build_direct_chat_system_prompt,
    _chat_history_content,
    _serialize_direct_message,
    _split_chat_artifact,
)


def _agent(name="Ada", role="CTO"):
    return SimpleNamespace(
        id=uuid.uuid4(),
        name=name,
        role_title=role,
        department="Ingeniería",
        system_prompt="Eres el CTO.",
        is_active=True,
    )


def test_split_closed_artifact_preserves_markdown():
    raw = "Resumen breve.\n\n[[ARTEFACTO]]\n# Presupuesto\n\n| Concepto | Monto |\n|---|---|\n| Servidores | 100 |\n[[/ARTEFACTO]]"
    content, artifact = _split_chat_artifact(raw)

    assert content == "Resumen breve."
    assert artifact == "# Presupuesto\n\n| Concepto | Monto |\n|---|---|\n| Servidores | 100 |"


def test_split_unclosed_artifact_takes_remainder():
    content, artifact = _split_chat_artifact("Intro.\n[[ARTEFACTO]]\nDetalle sin cierre")

    assert content == "Intro."
    assert artifact == "Detalle sin cierre"


def test_split_without_tag_returns_raw_unchanged():
    raw = "# Título\n\n- **negrita** y `código`"
    content, artifact = _split_chat_artifact(raw)

    assert content == raw
    assert artifact is None


def test_split_stray_tags_never_visible():
    content, artifact = _split_chat_artifact("Hola [[/ARTEFACTO]] mundo")

    assert "[[" not in content
    assert artifact is None


def test_split_only_artifact_keeps_placeholder_content():
    content, artifact = _split_chat_artifact("[[ARTEFACTO]]Solo detalle[[/ARTEFACTO]]")

    assert content == "Te dejo el detalle completo en el artefacto adjunto."
    assert artifact == "Solo detalle"


def test_direct_chat_prompt_instructs_artifact_tag():
    company = SimpleNamespace(
        name="Acme",
        mission="Vender",
        context_summary="",
        agents=[_agent()],
    )
    prompt = _build_direct_chat_system_prompt(company, company.agents[0])

    assert "[[ARTEFACTO]]" in prompt
    assert "[[/ARTEFACTO]]" in prompt
    assert "Ver artefacto adjunto" in prompt


def test_serializer_and_history_include_artifact():
    msg = SimpleNamespace(
        id=uuid.uuid4(),
        company_id=uuid.uuid4(),
        agent_id=uuid.uuid4(),
        thread_id=None,
        speaker_agent_id=None,
        role="agent",
        content="Resumen",
        artifact_markdown="# Detalle",
        created_at=None,
    )

    serialized = _serialize_direct_message(msg)

    assert serialized["content"] == "Resumen"
    assert serialized["artifact_markdown"] == "# Detalle"
    assert "[Artefacto compartido en el chat]" in _chat_history_content(msg)
    assert "# Detalle" in _chat_history_content(msg)
