"""Etiquetas visibles @Nombre entre agentes en chats escritos (grupal y 1 a 1)."""
import uuid
from types import SimpleNamespace

from backend.orchestrator import (
    _build_direct_chat_system_prompt,
    _detect_handoff_target,
    extract_agent_mentions,
)


def _agent(name, role="General", dept="General", active=True):
    return SimpleNamespace(
        id=uuid.uuid4(),
        name=name,
        role_title=role,
        department=dept,
        is_active=active,
        system_prompt=f"Eres {name}.",
        avatar_emoji="🤖",
    )


def test_extract_mentions_by_first_and_full_name_in_text_order():
    ana = _agent("Ana Prada", "Marketing")
    luis = _agent("Luis Gil", "Finanzas")
    sender = _agent("Roberto Paz", "Director")
    text = "@Luis, ¿revisas el presupuesto? Mejor @Ana Prada para la campaña."

    hits = extract_agent_mentions(text, sender, [ana, luis, sender])

    assert [h["target_agent"].name for h in hits] == ["Luis Gil", "Ana Prada"]
    assert hits[0]["target_token"].lower() == "@luis"
    assert "@Luis" in hits[0]["message"]


def test_extract_mentions_excludes_sender_inactive_and_duplicates():
    ana = _agent("Ana Prada")
    inactive = _agent("Bruno Díaz", active=False)
    text = "@Ana y otra vez @Ana. @Roberto_Paz soy yo y @Bruno también."

    hits = extract_agent_mentions(text, ana, [ana, inactive])

    # El remitente es Ana: su propia etiqueta no la convoca; inactivo nunca entra.
    assert hits == []


def test_extract_mentions_respects_max_and_ignores_emails():
    sender = _agent("Roberto Paz")
    pool = [_agent(n) for n in ("Ana Prada", "Luis Gil", "María Sol")]
    text = "Escríbeme a ana@luis.com y etiqueta a @Ana, @Luis y @María."

    hits = extract_agent_mentions(text, sender, pool, max_messages=2)

    assert [h["target_agent"].name for h in hits] == ["Ana Prada", "Luis Gil"]


def test_detect_handoff_target_uses_visible_mention_only_in_written_mode():
    sender = _agent("Ana Prada", "Marketing")
    luis = _agent("Luis Gil", "Finanzas")
    text = "Lo valida mejor @Luis desde finanzas."

    assert _detect_handoff_target(text, text, sender, [sender, luis], allow_mentions=True) is luis
    # En voz la mención visible no cede la palabra (quedan etiqueta oculta / frase natural).
    assert _detect_handoff_target(text, text, sender, [sender, luis], allow_mentions=False) is None


def _stream_scenario(monkeypatch, roberto_reply):
    """Monta stream_direct_chat_turn 1 a 1 (Roberto) con LLM/DB falsos.

    Roberto responde ``roberto_reply``; Ana responde si el sistema la encola.
    Devuelve la lista de eventos SSE emitidos.
    """
    import asyncio
    import uuid as _uuid
    from datetime import datetime, timezone

    import backend.orchestrator as orch

    def _full_agent(name, role, dept="General"):
        a = _agent(name, role, dept)
        a.avatar_color = "#6366f1"
        return a

    roberto = _full_agent("Roberto Paz", "Director Comercial")
    ana = _full_agent("Ana Prada", "Marketing", "Marketing")
    luis = _full_agent("Luis Gil", "Finanzas", "Finanzas")
    company = SimpleNamespace(
        id=_uuid.uuid4(),
        name="Acme",
        mission="Vender",
        context_summary="",
        workspace_id=None,
        agents=[roberto, ana, luis],
    )
    replies = {
        "Roberto Paz": roberto_reply,
        "Ana Prada": "Claro, como Ana valido la campaña desde Marketing.",
    }

    def _agent_name_from_system(messages):
        content = getattr(messages[0], "content", "") or ""
        for line in str(content).splitlines():
            if line.startswith("- Nombre:"):
                return line.split(":", 1)[1].strip()
        return ""

    async def fake_stream_llm_with_tools(account_id, llm, messages, **kwargs):
        yield ("delta", replies[_agent_name_from_system(messages)])

    class FakeLLM:
        async def astream(self, messages):
            from langchain_core.messages import AIMessageChunk

            prompt = str(getattr(messages[-1], "content", "") or "")
            assert "[RESPUESTAS OBTENIDAS" in prompt  # síntesis tras la consulta
            yield AIMessageChunk(content="Integro el aporte de Luis en mi respuesta final.")

    async def fake_resolve_llm(account_id):
        return FakeLLM()

    async def fake_persist(db, msg, **kwargs):
        if getattr(msg, "id", None) is None:
            msg.id = _uuid.uuid4()
        if getattr(msg, "created_at", None) is None:
            msg.created_at = datetime.now(timezone.utc)
        return msg

    async def fake_memory(**kwargs):
        return ""

    async def fake_slash_skills(**kwargs):
        return ("", [])

    async def fake_a2a(db, account_id, company, sender_agent, recipient_agent, message_text, **kwargs):
        return {
            "to_agent_id": str(recipient_agent.id),
            "to_agent_name": recipient_agent.name,
            "to_agent_role": recipient_agent.role_title,
            "from_agent_name": sender_agent.name,
            "message": message_text,
            "reply": "Presupuesto ok.",
        }

    monkeypatch.setattr(orch, "_resolve_llm", fake_resolve_llm)
    monkeypatch.setattr(orch, "_persist_direct_message", fake_persist)
    monkeypatch.setattr(orch, "load_company_meeting_memory", fake_memory)
    monkeypatch.setattr(orch, "_resolve_slash_skills_block", fake_slash_skills)
    monkeypatch.setattr(orch, "_stream_llm_with_tools", fake_stream_llm_with_tools)
    monkeypatch.setattr(orch, "send_agent_to_agent_message", fake_a2a)

    async def run():
        events = []
        async for ev in orch.stream_direct_chat_turn(
            db=object(),
            account_id=str(_uuid.uuid4()),
            company=company,
            agent=roberto,
            user_text="¿Cómo va la campaña y el presupuesto?",
            history_messages=[],
        ):
            events.append(ev)
        return events

    events = asyncio.run(run())
    return events, ana


def _agent_done_contents(events, agent):
    return [
        ev["agent_message"]["content"]
        for ev in events
        if ev.get("type") == "agent_done"
        and ev.get("agent_message", {}).get("speaker_agent_id") == str(agent.id)
    ]


def test_stream_mention_without_consult_enqueues_tagged_agent(monkeypatch):
    events, ana = _stream_scenario(monkeypatch, "@Ana, ¿puedes validar la campaña?")
    assert _agent_done_contents(events, ana)
    assert "valido la campaña" in _agent_done_contents(events, ana)[0]


def test_stream_mention_survives_agent_consult_branch(monkeypatch):
    """@Ana en el mensaje original + [[MENSAJE_AGENTE: Luis]] en el mismo mensaje:
    Ana debe responder con su propia burbuja a continuación, no perderse."""
    reply = (
        "@Ana, ¿puedes validar la campaña?\n"
        "[[MENSAJE_AGENTE: Luis Gil | ¿El presupuesto está ok?]]"
    )
    events, ana = _stream_scenario(monkeypatch, reply)
    assert any(
        ev.get("type") == "agent_mention" and ev.get("to_agent_name") == "Ana Prada"
        for ev in events
    )
    assert _agent_done_contents(events, ana)
    assert "valido la campaña" in _agent_done_contents(events, ana)[0]


def test_direct_chat_prompt_instructs_agents_to_tag_colleagues():
    agent = _agent("Roberto Paz", "Director Comercial", "Comercial")
    colleague = _agent("Ana Prada", "Marketing", "Marketing")
    company = SimpleNamespace(
        name="Acme",
        mission="Vender",
        context_summary="",
        agents=[agent, colleague],
    )

    prompt = _build_direct_chat_system_prompt(company, agent)

    assert "@NombreDelColega" in prompt
    assert "Ana Prada" in prompt
