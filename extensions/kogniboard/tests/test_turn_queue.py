"""Pruebas de cola de turnos ordenada por menciones (@) en chat de texto y videollamadas."""
import asyncio
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import backend.orchestrator as orch


def _make_agent(name, role="General", dept="General", active=True, is_moderator=False):
    return SimpleNamespace(
        id=uuid.uuid4(),
        name=name,
        role_title=role,
        department=dept,
        is_active=active,
        is_moderator=is_moderator,
        system_prompt=f"Eres {name}.",
        avatar_emoji="🤖",
        avatar_color="#6366f1",
        voice_id="ef_dora",
        voice_speed=1.0,
        tts_engine="auto",
        elevenlabs_voice_id=None,
    )


class _FakeDirectMessage:
    def __init__(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)
        if not hasattr(self, "id") or self.id is None:
            self.id = uuid.uuid4()
        if not hasattr(self, "created_at") or self.created_at is None:
            self.created_at = datetime.now(timezone.utc)
        if not hasattr(self, "speaker_agent_id"):
            self.speaker_agent_id = None
        if not hasattr(self, "artifact_markdown"):
            self.artifact_markdown = None


class _FakeBoardroomTurn:
    def __init__(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)
        if not hasattr(self, "id") or self.id is None:
            self.id = uuid.uuid4()
        if not hasattr(self, "created_at") or self.created_at is None:
            self.created_at = datetime.now(timezone.utc)
        if not hasattr(self, "artifact_markdown"):
            self.artifact_markdown = None


class _FakeDB:
    def add(self, obj):
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        if getattr(obj, "created_at", None) is None:
            obj.created_at = datetime.now(timezone.utc)

    async def flush(self):
        return None

    async def commit(self):
        return None


def test_select_group_responders_preserves_mention_order_and_supports_1to1():
    esteban = _make_agent("Esteban Paz", "Tech")
    mario = _make_agent("Mario Ruiz", "Finanzas")
    camila = _make_agent("Camila Soto", "Marketing")

    # En grupal: respeta el orden exacto de las etiquetas, no el de participants
    ordered = orch._select_group_responders(
        [esteban, mario, camila],
        "@Camila @Mario @Esteban revisen el lanzamiento",
    )
    assert [a.name for a in ordered] == ["Camila Soto", "Mario Ruiz", "Esteban Paz"]

    # En 1 a 1 (solo Camila como anfitrión): también encola a los colegas activos etiquetados
    ordered_1to1 = orch._select_group_responders(
        [camila],
        "@Camila @Mario @Esteban coordinemos esto",
        company_agents=[esteban, mario, camila],
    )
    assert [a.name for a in ordered_1to1] == ["Camila Soto", "Mario Ruiz", "Esteban Paz"]


def test_select_speakers_video_call_preserves_mention_order_without_cap_of_two():
    esteban = _make_agent("Esteban Paz", "Tech")
    camila = _make_agent("Camila Soto", "Marketing")
    mario = _make_agent("Mario Ruiz", "Finanzas")
    maria = _make_agent("María Sol", "Legal")

    speakers, reason = asyncio.run(
        orch.select_speakers(
            llm=None,
            user_text="@Camila @Mario @Esteban y @Maria denme su opinión",
            agents=[esteban, maria, mario, camila],
            recent_turns=[],
            target_agent_id=esteban.id,  # @menciones explícitas prevalecen en orden
        )
    )

    assert [s.name for s in speakers] == [
        "Camila Soto",
        "Mario Ruiz",
        "Esteban Paz",
        "María Sol",
    ]
    assert "Cola de turnos" in reason


def test_direct_chat_turn_queue_user_and_agent_mentions_in_order(monkeypatch):
    camila = _make_agent("Camila Soto", "Marketing")
    mario = _make_agent("Mario Ruiz", "Finanzas")
    esteban = _make_agent("Esteban Paz", "Tech")
    sofia = _make_agent("Sofía León", "Operaciones")
    company = SimpleNamespace(
        id=uuid.uuid4(),
        name="Acme",
        mission="Crecer",
        context_summary="",
        workspace_id=None,
        agents=[esteban, sofia, mario, camila],
    )

    replies_by_name = {
        "Camila Soto": "Listo desde Marketing. Le paso también a @Sofía para logística.",
        "Mario Ruiz": "Presupuesto aprobado desde Finanzas.",
        "Esteban Paz": "Arquitectura lista desde Tech.",
        "Sofía León": "Operaciones coordinadas. @Camila ya quedó cerrado.",
    }

    def _agent_name_from_system(messages):
        content = str(getattr(messages[0], "content", "") or "")
        for line in content.splitlines():
            if line.startswith("- Nombre:"):
                return line.split(":", 1)[1].strip()
        return ""

    async def fake_stream_llm_with_tools(account_id, llm, messages, **kwargs):
        yield ("delta", replies_by_name[_agent_name_from_system(messages)])

    async def fake_resolve_llm(account_id):
        return object()

    async def fake_persist(db, msg, **kwargs):
        return msg

    async def fake_memory(**kwargs):
        return ""

    async def fake_slash_skills(**kwargs):
        return ("", [])

    monkeypatch.setattr(orch, "BoardroomDirectMessage", _FakeDirectMessage)
    monkeypatch.setattr(orch, "_resolve_llm", fake_resolve_llm)
    monkeypatch.setattr(orch, "_persist_direct_message", fake_persist)
    monkeypatch.setattr(orch, "load_company_meeting_memory", fake_memory)
    monkeypatch.setattr(orch, "_resolve_slash_skills_block", fake_slash_skills)
    monkeypatch.setattr(orch, "_stream_llm_with_tools", fake_stream_llm_with_tools)

    async def run():
        events = []
        async for ev in orch.stream_direct_chat_turn(
            db=_FakeDB(),
            account_id=str(uuid.uuid4()),
            company=company,
            agent=camila,
            user_text="@Camila @Mario @Esteban revisen el plan Q3",
            history_messages=[],
            invited_agents=[mario, esteban],
        ):
            events.append(ev)
        return events

    events = asyncio.run(run())
    spoken_order = [
        ev["agent_name"]
        for ev in events
        if ev.get("type") == "agent_start"
    ]
    # Camila -> Mario -> Esteban (orden del usuario) -> Sofía (etiquetada por Camila).
    # Sofía etiqueta @Camila pero Camila ya habló: no se repite (anti-bucle).
    assert spoken_order == ["Camila Soto", "Mario Ruiz", "Esteban Paz", "Sofía León"]

    queue_events = [ev for ev in events if ev.get("type") == "turn_queue"]
    assert queue_events
    assert [q["agent_name"] for q in queue_events[0]["queue"]] == [
        "Camila Soto",
        "Mario Ruiz",
        "Esteban Paz",
    ]


def test_video_call_single_step_turn_queue_preserves_order_and_agent_mentions(monkeypatch):
    camila = _make_agent("Camila Soto", "Marketing")
    mario = _make_agent("Mario Ruiz", "Finanzas")
    esteban = _make_agent("Esteban Paz", "Tech")
    sofia = _make_agent("Sofía León", "Operaciones")
    company = SimpleNamespace(
        id=uuid.uuid4(),
        name="Acme",
        mission="Crecer",
        context_summary="",
        workspace_id=None,
        agents=[esteban, sofia, mario, camila],
    )
    meeting = SimpleNamespace(
        id=uuid.uuid4(),
        title="Comité Semanal",
        agenda="Plan Q3",
        participant_agent_ids=[],
        turns=[],
        company=company,
    )

    replies_by_name = {
        "Camila Soto": "Desde Marketing todo listo.",
        "Mario Ruiz": "Desde Finanzas ok. @Sofía, confírmanos logística por favor.",
        "Esteban Paz": "Desde Tech desplegamos el viernes.",
        "Sofía León": "Logística confirmada. @Camila ya quedó.",
    }

    async def fake_invoke_llm_with_tools(account_id, llm, messages, **kwargs):
        human = str(getattr(messages[-1], "content", "") or "")
        for name, reply in replies_by_name.items():
            if f"Ahora es tu turno, {name}" in human:
                return SimpleNamespace(content=reply)
        return SimpleNamespace(content="Ok.")

    async def fake_resolve_llm(account_id):
        return object()

    async def fake_memory(**kwargs):
        return ""

    async def fake_slash_skills(**kwargs):
        return ("", [])

    monkeypatch.setattr(orch, "BoardroomTurn", _FakeBoardroomTurn)
    monkeypatch.setattr(orch, "_resolve_llm", fake_resolve_llm)
    monkeypatch.setattr(orch, "load_company_meeting_memory", fake_memory)
    monkeypatch.setattr(orch, "_resolve_slash_skills_block", fake_slash_skills)
    monkeypatch.setattr(orch, "_invoke_llm_with_tools", fake_invoke_llm_with_tools)
    monkeypatch.setattr(orch, "_native_tools_enabled", lambda: False)

    async def run_call_steps():
        db = _FakeDB()
        spoken_ids = []
        pending_ids = []
        next_agent_id = None
        spoken_order = []

        for step in range(6):
            user_turn, reason, replies, next_agent, remaining_queue, _ = await orch.run_meeting_turn(
                db=db,
                account_id=str(uuid.uuid4()),
                company=company,
                meeting=meeting,
                user_text="@Camila @Mario @Esteban revisen el plan" if step == 0 else "__continuation__",
                target_agent_id=next_agent_id,
                voice_mode=True,
                single_step=True,
                is_continuation=step > 0,
                chain_step=step,
                spoken_agent_ids=list(spoken_ids),
                pending_agent_ids=list(pending_ids),
            )
            if user_turn:
                meeting.turns.append(user_turn)
            for turn, ag in replies:
                meeting.turns.append(turn)
                spoken_order.append(ag.name)
                spoken_ids.append(ag.id)

            pending_ids = [a.id for a in remaining_queue]
            next_agent_id = next_agent.id if next_agent else None
            if not next_agent_id:
                break
        return spoken_order

    order = asyncio.run(run_call_steps())
    assert order == ["Camila Soto", "Mario Ruiz", "Esteban Paz", "Sofía León"]
