"""Pruebas anti-superposición para KogniBoard (tareas del tablero y MCP)."""

import sys
import types
import uuid
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest


# --- Stub MCP server API (la versión instalada de mcp no expone los decoradores
# list_tools/call_tool en Server; este stub permite importar mcp_server para
# probar los handlers sin depender del transporte stdio real). ---
def _install_mcp_stub():
    if "mcp" not in sys.modules:
        mcp_mod = types.ModuleType("mcp")
        mcp_mod.__path__ = []
        sys.modules["mcp"] = mcp_mod
    if "mcp.server" not in sys.modules:
        srv_pkg = types.ModuleType("mcp.server")
        srv_pkg.__path__ = []
        sys.modules["mcp.server"] = srv_pkg
    if "mcp.server.lowlevel" not in sys.modules:
        low = types.ModuleType("mcp.server.lowlevel")

        class _FakeServer:
            def __init__(self, name):
                self.name = name

            def list_tools(self):
                def deco(fn):
                    self._list_tools = fn
                    return fn
                return deco

            def call_tool(self):
                def deco(fn):
                    self._call_tool = fn
                    return fn
                return deco

            def create_initialization_options(self):
                return {}

            async def run(self, *args, **kwargs):
                return None

        low.Server = _FakeServer
        sys.modules["mcp.server.lowlevel"] = low
    if "mcp.server.stdio" not in sys.modules:
        stdio = types.ModuleType("mcp.server.stdio")

        async def stdio_server(*args, **kwargs):
            class _Ctx:
                async def __aenter__(self):
                    return (None, None)

                async def __aexit__(self, exc_type, exc, tb):
                    return None

            return _Ctx()

        stdio.stdio_server = stdio_server
        sys.modules["mcp.server.stdio"] = stdio
    if "mcp.types" not in sys.modules:
        mt = types.ModuleType("mcp.types")

        class TextContent:
            def __init__(self, type="text", text=""):
                self.type = type
                self.text = text

        class Tool:
            def __init__(self, name="", description="", inputSchema=None):
                self.name = name
                self.description = description
                self.inputSchema = inputSchema

        mt.TextContent = TextContent
        mt.Tool = Tool
        sys.modules["mcp.types"] = mt


_install_mcp_stub()

from backend import mcp_server, orchestrator  # noqa: E402
from core.schedule_guard import ScheduleConflictError  # noqa: E402


class _FakeSession:
    def __init__(self, db):
        self._db = db

    async def __aenter__(self):
        return self._db

    async def __aexit__(self, exc_type, exc, tb):
        return None


def _db():
    async def get(_model, _key):
        return SimpleNamespace(timezone="UTC")

    return SimpleNamespace(get=get)


def _company():
    return SimpleNamespace(
        id=uuid.uuid4(),
        account_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        name="Kognito Labs",
        mission="",
        context_summary="",
        agents=[],
    )


class _FakeTasksManager:
    instances = []

    def __init__(self, db):
        self.db = db
        self.created = []
        _FakeTasksManager.instances.append(self)

    async def create_task(self, **kwargs):
        self.created.append(kwargs)
        task_id = uuid.uuid4()
        return SimpleNamespace(
            id=task_id,
            description=kwargs["description"],
            status=kwargs["status"],
        )


@pytest.mark.asyncio
async def test_assign_boardroom_task_rejects_overlapping_explicit_time(monkeypatch):
    account_id = str(uuid.uuid4())
    company = _company()
    conflict = {
        "kind": "task",
        "type": "Tarea",
        "id": str(uuid.uuid4()),
        "title": "Tarea de otro equipo",
        "start": "2030-01-02T10:30:00+00:00",
        "end": "2030-01-02T11:30:00+00:00",
        "workspace_name": "Equipo B",
    }
    suggested = [
        {
            "start_local": "2030-01-02 12:00",
            "end_local": "2030-01-02 13:00",
            "duration_minutes": 60,
        }
    ]

    async def fake_find_conflicts(*_args, **_kwargs):
        return [conflict]

    async def fake_find_free_slots(*_args, **_kwargs):
        return suggested

    monkeypatch.setattr(orchestrator, "find_conflicts", fake_find_conflicts)
    monkeypatch.setattr(orchestrator, "find_free_slots", fake_find_free_slots)
    monkeypatch.setattr(orchestrator, "TasksManager", _FakeTasksManager)
    _FakeTasksManager.instances.clear()

    with pytest.raises(ScheduleConflictError) as exc_info:
        await orchestrator.assign_boardroom_task(
            db=_db(),
            account_id=account_id,
            company=company,
            target_agent=None,
            description="Preparar informe",
            due_date_str="2030-01-02",
            start_time_str="10:00",
            end_time_str="11:00",
        )

    assert "SUPERPOSICIÓN" in str(exc_info.value)
    assert "Equipo B" in str(exc_info.value)
    assert exc_info.value.conflicts == [conflict]
    assert _FakeTasksManager.instances == []


@pytest.mark.asyncio
async def test_assign_boardroom_task_uses_free_slot_when_no_explicit_time(monkeypatch):
    account_id = str(uuid.uuid4())
    company = _company()
    slot = {
        "date": "2030-01-02",
        "start_local": "2030-01-02 14:00",
        "end_local": "2030-01-02 15:00",
        "start": "2030-01-02T14:00:00+00:00",
        "end": "2030-01-02T15:00:00+00:00",
        "duration_minutes": 60,
        "timezone": "UTC",
    }
    captured = {}

    async def fake_find_next_free_slot(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return slot

    monkeypatch.setattr(orchestrator, "find_next_free_slot", fake_find_next_free_slot)
    monkeypatch.setattr(orchestrator, "TasksManager", _FakeTasksManager)
    _FakeTasksManager.instances.clear()

    created = await orchestrator.assign_boardroom_task(
        db=_db(),
        account_id=account_id,
        company=company,
        target_agent=None,
        description="Revisar contrato",
        due_date_str="2030-01-02",
    )

    assert captured["kwargs"]["include_all_workspaces"] is True
    assert created["due_date"] == "2030-01-02"
    assert created["start_time"] == "2030-01-02 14:00"
    assert created["end_time"] == "2030-01-02 15:00"
    manager = _FakeTasksManager.instances[0]
    assert len(manager.created) == 1
    task_kwargs = manager.created[0]
    assert task_kwargs["start_date"] == datetime(2030, 1, 2, 14, 0, tzinfo=timezone.utc)
    assert task_kwargs["end_date"] == datetime(2030, 1, 2, 15, 0, tzinfo=timezone.utc)
    assert task_kwargs["workspace_id"] == str(company.workspace_id)


@pytest.mark.asyncio
async def test_create_company_task_in_free_slot_returns_none_without_slots(monkeypatch):
    async def fake_find_next_free_slot(*_args, **_kwargs):
        return None

    monkeypatch.setattr(orchestrator, "find_next_free_slot", fake_find_next_free_slot)
    monkeypatch.setattr(orchestrator, "TasksManager", _FakeTasksManager)
    _FakeTasksManager.instances.clear()

    result = await orchestrator._create_company_task_in_free_slot(
        _db(),
        str(uuid.uuid4()),
        _FakeTasksManager(_db()),
        description="Tarea sin hueco",
        workspace_id=None,
        preferred_date=date(2030, 1, 2),
        tz_name="UTC",
        duration_minutes=60,
    )

    assert result is None
    manager = _FakeTasksManager.instances[0]
    assert manager.created == []


@pytest.mark.asyncio
async def test_mcp_lists_new_agenda_tools():
    tools = await mcp_server.handle_list_tools()
    names = {tool.name for tool in tools}
    assert "boardroom_list_agenda" in names
    assert "boardroom_find_free_slots" in names
    assert "boardroom_create_task" in names


@pytest.mark.asyncio
async def test_mcp_create_task_returns_conflict_message(monkeypatch):
    monkeypatch.setattr(mcp_server, "ACCOUNT_ID", str(uuid.uuid4()))
    monkeypatch.setattr(mcp_server, "COMPANY_ID", str(uuid.uuid4()))

    async def fake_company_and_agents(_db):
        return _company(), []

    async def fake_assign_boardroom_task(**_kwargs):
        raise ScheduleConflictError("❌ SUPERPOSICIÓN DETECTADA: prueba")

    monkeypatch.setattr(mcp_server, "_company_and_agents", fake_company_and_agents)
    monkeypatch.setattr(orchestrator, "assign_boardroom_task", fake_assign_boardroom_task)
    monkeypatch.setattr("core.database.SessionLocal", lambda: _FakeSession(_db()))

    result = await mcp_server.handle_call_tool(
        "boardroom_create_task",
        {
            "assignee": "Ana",
            "description": "Tarea en conflicto",
            "due_date": "2030-01-02",
            "start_time": "10:00",
            "end_time": "11:00",
        },
    )
    assert "SUPERPOSICIÓN" in result[0].text
