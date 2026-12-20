import asyncio
from types import SimpleNamespace

from langchain_core.messages import AIMessage, HumanMessage

from backend.mcp_bridge import (
    _build_kognito_connection_spec,
    _is_account_admin,
    get_kognito_mcp_tools,
)
from backend.orchestrator import _inject_tool_args, _invoke_llm_with_tools


def test_kognito_connection_uses_current_account_over_inherited_account(monkeypatch):
    monkeypatch.setenv("KOGNITO_ACCOUNT_ID", "inherited-account")

    def fake_build_kognito_mcp_server_entry(account_id=None, workspace_id=None, extra_env=None):
        return {
            "name": "kognitoai",
            "command": "kognitoai-mcp",
            "args": [],
            "env": [{"name": "KOGNITO_ACCOUNT_ID", "value": "inherited-account"}],
        }

    monkeypatch.setattr(
        "core.acp_client.build_kognito_mcp_server_entry",
        fake_build_kognito_mcp_server_entry,
    )

    current_account = "5b8d59b0-69b7-4aa8-9bb0-bf07511222a6"
    spec = _build_kognito_connection_spec(account_id=current_account, workspace_id=None)

    assert spec is not None
    assert spec["env"]["KOGNITO_ACCOUNT_ID"] == current_account


def test_admin_only_tools_are_available_only_for_admins(monkeypatch):
    async def scenario(is_admin: bool):
        async def fake_base_tools(**kwargs):
            return [
                SimpleNamespace(name="terminal_executor"),
                SimpleNamespace(name="knowledge_search"),
            ]

        async def fake_user_tools(account_id: str):
            return [SimpleNamespace(name="terminal_executor_user_mcp")]

        async def fake_is_account_admin(account_id: str):
            return is_admin

        monkeypatch.setattr("backend.mcp_bridge.kognito_mcp_bridge.get_tools", fake_base_tools)
        monkeypatch.setattr("backend.mcp_bridge._get_user_mcp_tools", fake_user_tools)
        monkeypatch.setattr("backend.mcp_bridge._is_account_admin", fake_is_account_admin)
        monkeypatch.setattr("backend.mcp_bridge.native_mcp_enabled", lambda: True)

        return await get_kognito_mcp_tools(account_id="5b8d59b0-69b7-4aa8-9bb0-bf07511222a6")

    admin_names = {tool.name for tool in asyncio.run(scenario(True))}
    regular_names = {tool.name for tool in asyncio.run(scenario(False))}

    assert "terminal_executor" in admin_names
    assert "knowledge_search" in admin_names
    assert "terminal_executor" not in regular_names
    assert "knowledge_search" in regular_names


def test_is_account_admin_reads_current_account_permission(monkeypatch):
    account_id = "5b8d59b0-69b7-4aa8-9bb0-bf07511222a6"

    class FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return None

        async def get(self, model, key):
            assert str(key) == account_id
            return SimpleNamespace(is_admin=True)

    monkeypatch.setattr("core.database.SessionLocal", lambda: FakeSession())

    assert asyncio.run(_is_account_admin(account_id)) is True
    assert asyncio.run(_is_account_admin(None)) is False
    assert asyncio.run(_is_account_admin("not-a-uuid")) is False


def test_is_account_admin_fails_closed(monkeypatch):
    class BrokenSession:
        async def __aenter__(self):
            raise RuntimeError("database unavailable")

        async def __aexit__(self, exc_type, exc, tb):
            return None

    monkeypatch.setattr("core.database.SessionLocal", lambda: BrokenSession())

    assert asyncio.run(_is_account_admin("5b8d59b0-69b7-4aa8-9bb0-bf07511222a6")) is False


def test_terminal_executor_call_rechecks_current_account_admin(monkeypatch):
    async def scenario(is_admin: bool):
        called = False

        async def fake_terminal(args, **kwargs):
            nonlocal called
            called = True
            return "terminal output"

        class FakeLLM:
            def __init__(self):
                self.calls = 0
                self.tool_result = None

            def bind(self, **kwargs):
                return self

            async def ainvoke(self, messages):
                self.calls += 1
                if self.calls == 1:
                    return AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "name": "terminal_executor",
                                "args": {"command": "pwd"},
                                "id": "call_terminal",
                                "type": "tool_call",
                            }
                        ],
                    )
                self.tool_result = messages[-1].content
                return AIMessage(content="done")

        async def fake_is_account_admin(account_id: str):
            return is_admin

        monkeypatch.setattr("backend.orchestrator._is_account_admin", fake_is_account_admin)
        monkeypatch.setattr(
            "backend.orchestrator._prepare_mcp_tools",
            lambda tools: (
                [{"type": "function", "function": {"name": "terminal_executor", "parameters": {}}}],
                {"terminal_executor": SimpleNamespace(ainvoke=fake_terminal, metadata={})},
            ),
        )

        llm = FakeLLM()
        response = await _invoke_llm_with_tools(
            "5b8d59b0-69b7-4aa8-9bb0-bf07511222a6",
            llm,
            [HumanMessage(content="run")],
            mcp_tools=[object()],
        )
        assert response.content == "done"
        return called, llm.tool_result

    admin_called, admin_result = asyncio.run(scenario(True))
    regular_called, regular_result = asyncio.run(scenario(False))

    assert admin_called is True
    assert admin_result == "terminal output"
    assert regular_called is False
    assert "Solo los administradores" in regular_result


def test_model_cannot_override_account_or_workspace_identity():
    tool = SimpleNamespace(
        metadata={
            "kogniboard_inject": {
                "account_id": "5b8d59b0-69b7-4aa8-9bb0-bf07511222a6",
                "workspace_id": "trusted-workspace",
            }
        }
    )

    result = _inject_tool_args(
        tool,
        {
            "command": "pwd",
            "account_id": "11111111-1111-1111-1111-111111111111",
            "workspace_id": "other-workspace",
        },
    )

    assert result["command"] == "pwd"
    assert result["account_id"] == "5b8d59b0-69b7-4aa8-9bb0-bf07511222a6"
    assert result["workspace_id"] == "trusted-workspace"


def test_unrelated_mcp_tools_keep_their_own_account_argument():
    result = _inject_tool_args(
        SimpleNamespace(metadata={}),
        {"account_id": "service-account", "workspace_id": "service-workspace"},
    )

    assert result == {"account_id": "service-account", "workspace_id": "service-workspace"}
