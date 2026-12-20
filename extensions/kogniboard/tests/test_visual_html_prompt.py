"""Promoción de respuestas visuales HTML+CSS en chats y reuniones.

Los agentes deben entregar las respuestas largas/estructuradas como un
bloque HTML autocontenido legible, no como un muro de Markdown. La
promoción se puede desactivar con KOGNIBOARD_VISUAL_HTML_PROMPT=false.
"""
import uuid
from types import SimpleNamespace

import pytest

from backend.orchestrator import (
    _build_direct_chat_system_prompt,
    _split_spoken_and_artifact,
    _visual_html_prompt_section,
)


def _agent(name, role="General", dept="General"):
    return SimpleNamespace(
        id=uuid.uuid4(),
        name=name,
        role_title=role,
        department=dept,
        is_active=True,
        system_prompt=f"Eres {name}.",
        avatar_emoji="🤖",
    )


def _company(agents):
    return SimpleNamespace(
        name="Acme", mission="Vender", context_summary="", agents=agents
    )


def test_direct_chat_prompt_promotes_visual_html_by_default():
    agent = _agent("Roberto Paz", "Director Comercial", "Comercial")
    colleague = _agent("Ana Prada", "Marketing", "Marketing")
    company = _company([agent, colleague])

    prompt = _build_direct_chat_system_prompt(company, agent)

    assert "RESPUESTAS VISUALES EN HTML + CSS" in prompt
    # Regla por defecto para respuestas largas, no un "puedes opcional".
    assert "~120 palabras" in prompt
    assert "```html" in prompt
    assert "<style>" in prompt
    assert "sin <script>" in prompt
    assert "NO repitas el contenido del HTML también en Markdown" in prompt
    # El bloque va en la burbuja, no dentro del artefacto (documento Markdown).
    assert "fuera de [[ARTEFACTO]]" in prompt


def test_visual_html_prompt_can_be_disabled_by_env(monkeypatch):
    monkeypatch.setenv("KOGNIBOARD_VISUAL_HTML_PROMPT", "false")
    agent = _agent("Roberto Paz")
    company = _company([agent])

    prompt = _build_direct_chat_system_prompt(company, agent)

    assert "RESPUESTAS VISUALES EN HTML + CSS" not in prompt
    assert _visual_html_prompt_section() == ""


def test_meeting_voice_prompt_keeps_html_only_inside_artifact():
    section = _visual_html_prompt_section("meeting_voice")

    assert "ÚNICAMENTE dentro de [[ARTEFACTO]]" in section
    assert "sin etiquetas HTML ni código" in section


def test_spoken_text_never_carries_the_html_block():
    raw = (
        "Resumen hablado breve.\n"
        "[[ARTEFACTO]]\n```html\n<style>.k{color:red}</style><div class=\"k\">KPIs</div>\n```\n[[/ARTEFACTO]]"
    )

    spoken, artifact = _split_spoken_and_artifact(raw)

    assert spoken == "Resumen hablado breve."
    assert "<style>" not in spoken and "```" not in spoken
    assert artifact is not None and "<style>" in artifact


@pytest.mark.parametrize("surface", ["chat", "meeting_text", "meeting_voice"])
def test_visual_html_section_is_self_contained_and_responsive(surface):
    section = _visual_html_prompt_section(surface)

    assert "sin recursos externos" in section
    assert "@import" in section
    assert "responsive" in section
    assert "<details>" in section
