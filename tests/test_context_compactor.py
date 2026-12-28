import asyncio
from typing import Any, List, Optional

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage

from core.context_compactor import (
    TurnBudgetTracker,
    compact_turn_messages,
    estimate_messages_tokens,
    segment_tool_blocks,
)


def _make_tool_block(
    step_idx: int,
    *,
    tool_name: str = "search_docs",
    tool_output: Optional[str] = None,
    with_image: bool = False,
) -> List[BaseMessage]:
    tc_id = f"call_{step_idx}"
    ai_msg = AIMessage(
        content="",
        tool_calls=[{"id": tc_id, "name": tool_name, "args": {"q": f"query {step_idx}"}}],
    )
    out = tool_output if tool_output is not None else f"Resultado detallado del paso {step_idx}. " * 15
    tool_msg = ToolMessage(content=out, tool_call_id=tc_id)
    msgs: List[BaseMessage] = [ai_msg, tool_msg]
    if with_image:
        fake_b64 = "data:image/jpeg;base64," + ("A" * 8000)
        msgs.append(
            HumanMessage(
                content=[
                    {
                        "type": "text",
                        "text": "Imágenes adjuntas del resultado de la herramienta para tu inspección visual:",
                    },
                    {"type": "image_url", "image_url": {"url": fake_b64, "detail": "auto"}},
                ]
            )
        )
    return msgs


def _assert_tool_call_integrity(messages: List[BaseMessage]) -> None:
    """Verifica que no existan ToolMessages huérfanos ni AIMessage(tool_calls) sin respuesta."""
    expected_ids = set()
    for msg in messages:
        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            assert not expected_ids, f"AIMessage con tool_calls antes de cerrar IDs previos: {expected_ids}"
            expected_ids = {tc["id"] for tc in msg.tool_calls}
        elif isinstance(msg, ToolMessage):
            assert msg.tool_call_id in expected_ids, f"ToolMessage huérfano: {msg.tool_call_id}"
            expected_ids.remove(msg.tool_call_id)
        else:
            assert not expected_ids, f"Mensaje {type(msg).__name__} interrumpió tool_calls sin responder: {expected_ids}"
    assert not expected_ids, f"AIMessage(tool_calls) quedó sin ToolMessage: {expected_ids}"


class _MockFastLLM:
    def __init__(self, response_text: str = "Resumen estructurado LLM."):
        self.response_text = response_text
        self.calls: List[Any] = []

    async def ainvoke(self, messages: Any) -> AIMessage:
        self.calls.append(messages)
        return AIMessage(content=self.response_text)


@pytest.mark.asyncio
async def test_noop_when_under_k_blocks_and_threshold():
    history: List[BaseMessage] = [HumanMessage(content="Hola, investiga esto")]
    for i in range(1, 4):  # 3 bloques <= K=5
        history.extend(_make_tool_block(i))

    res = await compact_turn_messages(
        history,
        system_message=SystemMessage(content="Eres KAI"),
        enabled=True,
        keep_recent_tool_turns=5,
        token_threshold=24000,
    )

    assert res.compacted_blocks_count == 0
    assert res.messages_for_llm == history
    assert res.estimated_tokens_before == res.estimated_tokens_after
    _assert_tool_call_integrity(res.messages_for_llm)


@pytest.mark.asyncio
async def test_compacts_k_plus_3_blocks_preserving_integrity():
    k = 5
    history: List[BaseMessage] = [
        HumanMessage(content="Turno anterior"),
        AIMessage(content="Respuesta anterior"),
        HumanMessage(content="Investiga profundamente el tema X"),
    ]
    for i in range(1, k + 4):  # 8 bloques = K + 3
        history.extend(_make_tool_block(i))

    mock_llm = _MockFastLLM("Resumen compacto de los 3 primeros pasos.")
    res = await compact_turn_messages(
        history,
        system_message=SystemMessage(content="Eres KAI"),
        enabled=True,
        keep_recent_tool_turns=k,
        fast_llm=mock_llm,
    )

    assert res.compacted_blocks_count == 3
    assert res.used_llm_summary is True
    assert res.estimated_tokens_after < res.estimated_tokens_before
    _assert_tool_call_integrity(res.messages_for_llm)

    # Verificar que los últimos K bloques (call_4..call_8) están intactos
    _, remaining_blocks, _ = segment_tool_blocks(res.messages_for_llm)
    assert len(remaining_blocks) == k
    remaining_ids = [b.tool_call_ids[0] for b in remaining_blocks]
    assert remaining_ids == [f"call_{i}" for i in range(4, 9)]

    # Verificar que existe el mensaje de resumen compacto
    summary_msgs = [
        m for m in res.messages_for_llm
        if isinstance(m, HumanMessage)
        and (m.additional_kwargs or {}).get("role") == "tool_compaction_summary"
    ]
    assert len(summary_msgs) == 1
    assert "[MEMORIA COMPACTA DE PASOS ANTERIORES DEL TURNO]" in str(summary_msgs[0].content)


@pytest.mark.asyncio
async def test_preserves_citations_in_llm_and_fallback_modes():
    history: List[BaseMessage] = [HumanMessage(content="Cita las fuentes")]
    history.extend(_make_tool_block(1, tool_output="Hallazgo crítico sobre IA [1] y regulación [14]."))
    history.extend(_make_tool_block(2, tool_output="Segundo hallazgo reciente [22]."))
    history.extend(_make_tool_block(3, tool_output="Tercer hallazgo reciente."))

    # Modo 1: LLM mockeado que olvida citar [14] -> el compactor debe reinyectar las citas faltantes
    mock_llm = _MockFastLLM("Se encontró un hallazgo crítico sobre IA [1].")
    res_llm = await compact_turn_messages(
        history,
        enabled=True,
        keep_recent_tool_turns=2,
        fast_llm=mock_llm,
    )
    assert "[1]" in res_llm.summary_text
    assert "[14]" in res_llm.summary_text

    # Modo 2: Fallback determinista (sin LLM)
    res_fallback = await compact_turn_messages(
        history,
        enabled=True,
        keep_recent_tool_turns=2,
        fast_llm=None,
    )
    assert res_fallback.used_llm_summary is False
    assert "[1]" in res_fallback.summary_text
    assert "[14]" in res_fallback.summary_text


@pytest.mark.asyncio
async def test_incremental_compaction_does_not_resummarize_old_blocks():
    k = 2
    compacted_ids: set[str] = set()
    running_summary = ""
    mock_llm = _MockFastLLM("Resumen paso 1.")

    history: List[BaseMessage] = [HumanMessage(content="Tarea larga")]
    for i in range(1, 4):  # K+1 = 3 bloques -> compacta call_1
        history.extend(_make_tool_block(i, tool_output=f"UNIQUE_TOKEN_STEP_{i}"))

    res1 = await compact_turn_messages(
        history,
        enabled=True,
        keep_recent_tool_turns=k,
        running_summary=running_summary,
        compacted_tool_call_ids=compacted_ids,
        fast_llm=mock_llm,
    )
    assert res1.compacted_blocks_count == 1
    assert "call_1" in compacted_ids
    assert len(mock_llm.calls) == 1
    assert "UNIQUE_TOKEN_STEP_1" in str(mock_llm.calls[0][1].content)

    # Avanzar a K+2 = 4 bloques -> solo debe enviar call_2 al resumidor, NO call_1
    running_summary = res1.summary_text
    mock_llm.response_text = "Resumen pasos 1 y 2."
    history.extend(_make_tool_block(4, tool_output="UNIQUE_TOKEN_STEP_4"))

    res2 = await compact_turn_messages(
        history,
        enabled=True,
        keep_recent_tool_turns=k,
        running_summary=running_summary,
        compacted_tool_call_ids=compacted_ids,
        fast_llm=mock_llm,
    )
    assert res2.compacted_blocks_count == 2
    assert "call_2" in compacted_ids
    assert len(mock_llm.calls) == 2
    second_prompt = str(mock_llm.calls[1][1].content)
    assert "UNIQUE_TOKEN_STEP_2" in second_prompt
    assert "UNIQUE_TOKEN_STEP_1" not in second_prompt


@pytest.mark.asyncio
async def test_fail_open_fallback_on_exception_and_timeout():
    history: List[BaseMessage] = [HumanMessage(content="Prueba fail-open")]
    history.extend(_make_tool_block(1, tool_output="Dato importante [7] en bloque antiguo."))
    history.extend(_make_tool_block(2, tool_output="Bloque reciente 1."))
    history.extend(_make_tool_block(3, tool_output="Bloque reciente 2."))

    class _ErrorLLM:
        async def ainvoke(self, _msgs: Any) -> AIMessage:
            raise RuntimeError("LLM provider down")

    res_err = await compact_turn_messages(
        history,
        enabled=True,
        keep_recent_tool_turns=2,
        fast_llm=_ErrorLLM(),
    )
    assert res_err.used_llm_summary is False
    assert res_err.compacted_blocks_count == 1
    assert "[7]" in res_err.summary_text
    _assert_tool_call_integrity(res_err.messages_for_llm)

    class _SlowLLM:
        async def ainvoke(self, _msgs: Any) -> AIMessage:
            await asyncio.sleep(0.5)
            return AIMessage(content="tarde")

    res_timeout = await compact_turn_messages(
        history,
        enabled=True,
        keep_recent_tool_turns=2,
        summary_timeout=0.05,
        fast_llm=_SlowLLM(),
    )
    assert res_timeout.used_llm_summary is False
    assert res_timeout.compacted_blocks_count == 1
    assert "[7]" in res_timeout.summary_text
    _assert_tool_call_integrity(res_timeout.messages_for_llm)


@pytest.mark.asyncio
async def test_purges_old_base64_images_and_keeps_recent_images():
    history: List[BaseMessage] = [HumanMessage(content="Inspecciona capturas")]
    history.extend(_make_tool_block(1, tool_output="Captura antigua", with_image=True))
    history.extend(_make_tool_block(2, tool_output="Captura reciente", with_image=True))

    res = await compact_turn_messages(
        history,
        enabled=True,
        keep_recent_tool_turns=1,
        fast_llm=None,
    )

    assert res.compacted_blocks_count == 1
    assert "Imagen inspeccionada en paso previo" in res.summary_text
    _assert_tool_call_integrity(res.messages_for_llm)

    # Solo debe quedar 1 bloque con image_url (el del bloque reciente)
    image_msgs = [
        m for m in res.messages_for_llm
        if isinstance(m, HumanMessage)
        and isinstance(m.content, list)
        and any(isinstance(p, dict) and p.get("type") == "image_url" for p in m.content)
    ]
    assert len(image_msgs) == 1
    assert estimate_messages_tokens(res.messages_for_llm) < estimate_messages_tokens(history)


def test_turn_budget_tracker_triggers_force_final_answer():
    tracker = TurnBudgetTracker(max_turn_token_budget=10000)
    assert tracker.should_force_final_answer() is False

    tracker.record_iteration(4500)
    assert tracker.loop_count == 1
    assert tracker.cumulative_input_tokens == 4500
    assert tracker.should_force_final_answer() is False

    tracker.record_iteration(6000, tokens_saved=1200, compacted=True)
    assert tracker.loop_count == 2
    assert tracker.cumulative_input_tokens == 10500
    assert tracker.compactions_performed == 1
    assert tracker.total_tokens_saved == 1200
    assert tracker.should_force_final_answer() is True

    # Presupuesto 0 = desactivado
    unlimited = TurnBudgetTracker(max_turn_token_budget=0)
    unlimited.record_iteration(999999)
    assert unlimited.should_force_final_answer() is False
