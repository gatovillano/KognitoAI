import asyncio

from types import SimpleNamespace
from unittest.mock import patch

from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.tools import StructuredTool

from backend.orchestrator import (
    _invoke_acp_engine,
    _invoke_llm_with_tools,
    _stream_llm_with_tools,
)


def _echo_tool():
    def echo(text: str) -> str:
        """Echo text."""
        return f"echo:{text}"

    return StructuredTool.from_function(echo, name="echo")


def test_native_mcp_streaming_emits_chunks_and_rebuilds_full_response():
    class FakeLLM:
        def bind(self, **kwargs):
            return self

        async def astream(self, messages):
            for piece in ["Hello", " ", "world"]:
                yield AIMessageChunk(content=piece)

        async def ainvoke(self, messages):  # pragma: no cover - no debe usarse
            raise AssertionError("No debe caer al modo no incremental")

    async def run():
        pieces = []

        async def on_delta(piece):
            pieces.append(piece)

        response = await _invoke_llm_with_tools(
            "account-id",
            FakeLLM(),
            [HumanMessage(content="hi")],
            mcp_tools=[_echo_tool()],
            on_delta=on_delta,
        )
        return pieces, response

    pieces, response = asyncio.run(run())
    assert pieces == ["Hello", " ", "world"]
    assert response.content == "Hello world"
    assert response.tool_calls == []


def test_native_mcp_streaming_preserves_tool_calls_and_streams_final_answer():
    class FakeLLM:
        def __init__(self):
            self.calls = 0

        def bind(self, **kwargs):
            return self

        async def astream(self, messages):
            self.calls += 1
            if self.calls == 1:
                yield AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": "echo",
                            "args": '{"text":',
                            "id": "call_1",
                            "index": 0,
                            "type": "tool_call_chunk",
                        }
                    ],
                )
                yield AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": None,
                            "args": '"hello"}',
                            "id": None,
                            "index": 0,
                            "type": "tool_call_chunk",
                        }
                    ],
                )
            else:
                assert messages[-1].content == "echo:hello"
                for piece in ["Final", " answer"]:
                    yield AIMessageChunk(content=piece)

    async def run():
        pieces = []

        async def on_delta(piece):
            pieces.append(piece)

        response = await _invoke_llm_with_tools(
            "account-id",
            FakeLLM(),
            [HumanMessage(content="hi")],
            mcp_tools=[_echo_tool()],
            on_delta=on_delta,
        )
        return pieces, response

    pieces, response = asyncio.run(run())
    assert pieces == ["Final", " answer"]
    assert response.content == "Final answer"


def test_non_streaming_native_mcp_callers_keep_using_ainvoke():
    class FakeLLM:
        def bind(self, **kwargs):
            return self

        async def astream(self, messages):  # pragma: no cover - no debe usarse
            raise AssertionError("No debe usar streaming sin on_delta")

        async def ainvoke(self, messages):
            return AIMessage(content="ok")

    async def run():
        return await _invoke_llm_with_tools(
            "account-id",
            FakeLLM(),
            [HumanMessage(content="hi")],
            mcp_tools=[_echo_tool()],
        )

    response = asyncio.run(run())
    assert response.content == "ok"


def test_stream_llm_with_tools_closes_without_duplicate_final(monkeypatch):
    import backend.orchestrator as orchestrator

    async def fake_get_tools(**kwargs):
        return [_echo_tool()]

    async def fake_invoke_with_tools(*args, **kwargs):
        on_delta = kwargs["on_delta"]
        await on_delta("Hello")
        await on_delta(" world")
        return AIMessage(content="Hello world")

    monkeypatch.setattr(orchestrator, "get_kognito_mcp_tools", fake_get_tools)
    monkeypatch.setattr(orchestrator, "_invoke_llm_with_tools", fake_invoke_with_tools)

    async def run():
        events = []
        async for event in _stream_llm_with_tools(
            "account-id",
            object(),
            [HumanMessage(content="hi")],
        ):
            events.append(event)
        return events

    events = asyncio.run(run())
    assert events == [("delta", "Hello"), ("delta", " world"), ("final", "")]


def _tool_call_llm(order, pre_tool_text):
    class FakeLLM:
        def __init__(self):
            self.calls = 0

        def bind(self, **kwargs):
            return self

        async def ainvoke(self, messages):
            self.calls += 1
            if self.calls == 1:
                return AIMessage(
                    content=pre_tool_text,
                    tool_calls=[
                        {"name": "echo", "args": {"text": "hola"}, "id": "call_1", "type": "tool_call"}
                    ],
                )
            return AIMessage(content="Respuesta final.")

    return FakeLLM()


def test_on_interim_fires_before_tool_execution_with_pre_tool_text():
    order = []

    def echo(text: str) -> str:
        """Echo text."""
        order.append("tool")
        return f"echo:{text}"

    tool = StructuredTool.from_function(echo, name="echo")

    async def run():
        async def on_interim(text):
            order.append(f"interim:{text}")

        return await _invoke_llm_with_tools(
            "account-id",
            _tool_call_llm(order, "Voy a consultar eso ahora mismo."),
            [HumanMessage(content="hi")],
            mcp_tools=[tool],
            on_interim=on_interim,
        )

    response = asyncio.run(run())
    assert order == ["interim:Voy a consultar eso ahora mismo.", "tool"]
    assert response.content == "Respuesta final."


def test_on_interim_skipped_when_model_sends_no_pre_tool_text():
    order = []

    def echo(text: str) -> str:
        """Echo text."""
        order.append("tool")
        return f"echo:{text}"

    tool = StructuredTool.from_function(echo, name="echo")

    async def run():
        interims = []

        async def on_interim(text):
            interims.append(text)

        await _invoke_llm_with_tools(
            "account-id",
            _tool_call_llm(order, ""),
            [HumanMessage(content="hi")],
            mcp_tools=[tool],
            on_interim=on_interim,
        )
        return interims

    interims = asyncio.run(run())
    assert interims == []
    assert order == ["tool"]


def _fake_acp_env(events):
    class FakeClient:
        async def prompt_stream(self, session_id, prompt_blocks):
            for ev in events:
                yield ev

    class FakePool:
        def get_thread_lock(self, engine_id, thread_id):
            return asyncio.Lock()

        async def ensure_session(self, **kwargs):
            return FakeClient(), "sess-1", False

    fake_spec = SimpleNamespace(id="antigravity")
    return FakePool(), fake_spec


def test_acp_engine_with_on_interim_returns_only_final_segment():
    events = [
        SimpleNamespace(kind="text_delta", text="Voy a revisar el documento consolidado."),
        SimpleNamespace(kind="tool_start", tool_name="list_files"),
        SimpleNamespace(kind="tool_end", tool_name="list_files"),
        SimpleNamespace(kind="text_delta", text="\n\nEstoy leyendo la segunda mitad."),
        SimpleNamespace(kind="tool_start", tool_name="read_file"),
        SimpleNamespace(kind="tool_end", tool_name="read_file"),
        SimpleNamespace(
            kind="text_delta",
            text="\n\nEl protocolo tiene una columna vertebral sólida.\n\n[[ARTEFACTO]]\n# Diagnóstico\n[[/ARTEFACTO]]",
        ),
    ]
    fake_pool, fake_spec = _fake_acp_env(events)

    async def run():
        interims = []

        async def on_interim(text):
            interims.append(text.strip())

        with (
            patch("core.acp_client.acp_pool", fake_pool),
            patch("core.agent_engines.get_engine_spec", return_value=fake_spec),
            patch("core.agent_engines._resolve_engine_command", return_value=["fake-acp"]),
        ):
            final = await _invoke_acp_engine(
                engine_id="antigravity",
                thread_id="thread-1",
                account_id="acc-1",
                system_content="sys",
                user_text="hola",
                on_interim=on_interim,
            )
        return interims, final

    interims, final = asyncio.run(run())
    assert interims == [
        "Voy a revisar el documento consolidado.",
        "Estoy leyendo la segunda mitad.",
    ]
    assert final == "El protocolo tiene una columna vertebral sólida.\n\n[[ARTEFACTO]]\n# Diagnóstico\n[[/ARTEFACTO]]"
    assert "Voy a revisar el documento consolidado." not in final
    assert "Estoy leyendo la segunda mitad." not in final


def test_acp_engine_without_on_interim_preserves_full_text():
    events = [
        SimpleNamespace(kind="text_delta", text="Paso 1."),
        SimpleNamespace(kind="tool_start", tool_name="read_file"),
        SimpleNamespace(kind="tool_end", tool_name="read_file"),
        SimpleNamespace(kind="text_delta", text="\n\nResultado final."),
    ]
    fake_pool, fake_spec = _fake_acp_env(events)

    async def run():
        with (
            patch("core.acp_client.acp_pool", fake_pool),
            patch("core.agent_engines.get_engine_spec", return_value=fake_spec),
            patch("core.agent_engines._resolve_engine_command", return_value=["fake-acp"]),
        ):
            return await _invoke_acp_engine(
                engine_id="antigravity",
                thread_id="thread-2",
                account_id="acc-1",
                system_content="sys",
                user_text="hola",
            )

    final = asyncio.run(run())
    assert final == "Paso 1.\n\nResultado final."


def test_acp_engine_with_on_interim_preserves_prior_artifact_and_handles_empty_tail():
    events = [
        SimpleNamespace(kind="text_delta", text="Preparé el diagnóstico.\n[[ARTEFACTO]]\n# Reporte\n[[/ARTEFACTO]]"),
        SimpleNamespace(kind="tool_start", tool_name="create_task"),
        SimpleNamespace(kind="tool_end", tool_name="create_task"),
        SimpleNamespace(kind="text_delta", text="Listo, creé la tarea."),
    ]
    fake_pool, fake_spec = _fake_acp_env(events)

    async def run():
        interims = []

        async def on_interim(text):
            interims.append(text.strip())

        with (
            patch("core.acp_client.acp_pool", fake_pool),
            patch("core.agent_engines.get_engine_spec", return_value=fake_spec),
            patch("core.agent_engines._resolve_engine_command", return_value=["fake-acp"]),
        ):
            return await _invoke_acp_engine(
                engine_id="antigravity",
                thread_id="thread-3",
                account_id="acc-1",
                system_content="sys",
                user_text="hola",
                on_interim=on_interim,
            )

    final = asyncio.run(run())
    assert final.startswith("Listo, creé la tarea.")
    assert "[[ARTEFACTO]]\n# Reporte\n[[/ARTEFACTO]]" in final
    assert "Preparé el diagnóstico." not in final
