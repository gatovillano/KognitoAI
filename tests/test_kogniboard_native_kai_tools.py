import asyncio
from types import SimpleNamespace

from langchain_core.messages import AIMessage

from extensions.kogniboard.backend import orchestrator


class _FakeTool:
    name = "test_tool"

    async def ainvoke(self, args, config=None):
        return {"ok": True, "args": args, "configurable": (config or {}).get("configurable", {})}


class _FakeLLM:
    def __init__(self):
        self.calls = 0
        self.received_messages = []

    def bind_tools(self, tools, **kwargs):
        self.bound_tools = list(tools)
        return self

    async def ainvoke(self, messages):
        self.calls += 1
        self.received_messages.append(list(messages))
        if self.calls == 1:
            return AIMessage(
                content="",
                tool_calls=[{"name": "test_tool", "args": {"x": 1}, "id": "call_1"}],
            )
        return AIMessage(content="final")


def test_kogniboard_native_llm_runs_kai_tool_calling(monkeypatch):
    async def fake_load_kai_tools(*_args, **_kwargs):
        return [_FakeTool()]

    monkeypatch.setattr(orchestrator, "_load_kai_tools", fake_load_kai_tools)

    llm = _FakeLLM()
    result = asyncio.run(
        orchestrator._invoke_llm_with_kai_tools(
            "account-id",
            llm,
            [SimpleNamespace(type="human", content="hola")],
            workspace_id="workspace-id",
            thread_id="thread-id",
            company_id="company-id",
        )
    )

    assert result.content == "final"
    assert llm.calls == 2
    assert len(llm.bound_tools) == 1
    # Segunda llamada incluye ToolMessage con el resultado de la tool.
    second_call_messages = llm.received_messages[1]
    assert second_call_messages[-1].content.startswith("{")
    assert '"ok": true' in second_call_messages[-1].content
    assert '"x": 1' in second_call_messages[-1].content
