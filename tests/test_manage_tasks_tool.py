import pytest
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytz

from skills.profile_and_tasks_skill.scripts.manage_tasks_tool import ManageTasksInput, ManageTasksTool


class _FakeDateparser:
    """Stub mínimo de dateparser para pruebas (el conftest mockea dateparser)."""

    @staticmethod
    def parse(time_str, settings=None):
        if not time_str:
            return None
        raw = str(time_str).strip().replace(" ", "T")
        try:
            dt = datetime.fromisoformat(raw)
        except Exception:
            return None
        tz = (settings or {}).get("RELATIVE_BASE")
        tzinfo = getattr(tz, "tzinfo", None) or pytz.UTC
        if dt.tzinfo is None:
            if hasattr(tzinfo, "localize"):
                dt = tzinfo.localize(dt)
            else:
                dt = dt.replace(tzinfo=tzinfo)
        return dt


def test_manage_tasks_input_accepts_list_action():
    payload = ManageTasksInput(action="list", status="Pendiente")
    assert payload.action == "list"
    assert payload.status == "Pendiente"


@pytest.mark.asyncio
async def test_manage_tasks_tool_arun_list_no_tasks():
    tool = ManageTasksTool(account_id=str(uuid.uuid4()))
    
    mock_manager = AsyncMock()
    mock_manager.list_tasks.return_value = []
    
    mock_db = AsyncMock()
    mock_db.get.return_value = None

    with patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.DBSession") as mock_db_session_cls, \
         patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.TasksManager", return_value=mock_manager):
        
        mock_db_session_cls.return_value.__aenter__.return_value = mock_db
        
        res = await tool._arun(action="list")
        assert "No se encontraron tareas" in res


@pytest.mark.asyncio
async def test_manage_tasks_tool_arun_list_with_tasks():
    account_id = str(uuid.uuid4())
    tool = ManageTasksTool(account_id=account_id)
    
    task_id_1 = str(uuid.uuid4())
    task_id_2 = str(uuid.uuid4())
    
    sample_tasks = [
        {
            "id": task_id_1,
            "description": "Comprar insumos",
            "is_completed": False,
            "status": "Pendiente",
            "start_date": "2026-08-01T10:00:00+00:00",
            "end_date": "2026-08-01T18:00:00+00:00",
            "due_date": None,
        },
        {
            "id": task_id_2,
            "description": "Revisar correo",
            "is_completed": True,
            "status": "Hecho",
            "start_date": None,
            "end_date": None,
            "due_date": "2026-08-02T12:00:00+00:00",
        }
    ]
    
    mock_manager = AsyncMock()
    mock_manager.list_tasks.return_value = sample_tasks
    
    mock_db = AsyncMock()
    mock_db.get.return_value = None

    with patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.DBSession") as mock_db_session_cls, \
         patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.TasksManager", return_value=mock_manager):
        
        mock_db_session_cls.return_value.__aenter__.return_value = mock_db
        
        res = await tool._arun(action="list")
        
        # Verify output includes IDs, descriptions, statuses, and dates
        assert task_id_1 in res
        assert "Comprar insumos" in res
        assert task_id_2 in res
        assert "Revisar correo" in res
        assert "2026-08-01" in res
        assert "2026-08-02" in res


@pytest.mark.asyncio
async def test_manage_tasks_tool_create_rejects_cross_workspace_overlap():
    account_id = str(uuid.uuid4())
    tool = ManageTasksTool(account_id=account_id)

    mock_manager = AsyncMock()
    mock_db = AsyncMock()
    mock_db.get.return_value = None

    conflict = {
        "kind": "task",
        "type": "Tarea",
        "id": str(uuid.uuid4()),
        "title": "Tarea de otro workspace",
        "start": "2030-01-02T10:00:00+00:00",
        "end": "2030-01-02T11:00:00+00:00",
        "workspace_name": "Equipo B",
    }

    with patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.DBSession") as db_session_cls, \
         patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.TasksManager", return_value=mock_manager), \
         patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.find_conflicts", new=AsyncMock(return_value=[conflict])) as mock_find_conflicts, \
         patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.find_free_slots", new=AsyncMock(return_value=[])), \
         patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.dateparser", _FakeDateparser()):
        db_session_cls.return_value.__aenter__.return_value = mock_db

        res = await tool._arun(
            action="create",
            description="Nueva tarea",
            start_time="2030-01-02 10:00",
            end_time="2030-01-02 11:00",
            workspace_id=str(uuid.uuid4()),
        )

    assert "SUPERPOSICIÓN" in res
    assert "Equipo B" in res
    mock_manager.create_task.assert_not_awaited()
    mock_find_conflicts.assert_awaited_once()
    assert mock_find_conflicts.await_args.kwargs["include_all_workspaces"] is True


@pytest.mark.asyncio
async def test_manage_tasks_tool_create_succeeds_without_conflicts():
    account_id = str(uuid.uuid4())
    tool = ManageTasksTool(account_id=account_id)

    created_id = uuid.uuid4()
    mock_manager = AsyncMock()
    mock_manager.create_task.return_value = type("TaskObj", (), {"id": created_id})()
    mock_db = AsyncMock()
    mock_db.get.return_value = None

    with patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.DBSession") as db_session_cls, \
         patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.TasksManager", return_value=mock_manager), \
         patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.find_conflicts", new=AsyncMock(return_value=[])), \
         patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.dateparser", _FakeDateparser()):
        db_session_cls.return_value.__aenter__.return_value = mock_db

        res = await tool._arun(
            action="create",
            description="Nueva tarea",
            start_time="2030-01-02 10:00",
            end_time="2030-01-02 11:00",
        )

    assert "Tarea creada con éxito" in res
    assert str(created_id) in res
    mock_manager.create_task.assert_awaited_once()


@pytest.mark.asyncio
async def test_manage_tasks_tool_list_all_workspaces_ignores_current_workspace_filter():
    account_id = str(uuid.uuid4())
    tool = ManageTasksTool(account_id=account_id)

    mock_manager = AsyncMock()
    mock_manager.list_tasks.return_value = []

    with patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.DBSession") as db_session_cls, \
         patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.TasksManager", return_value=mock_manager):
        mock_db = AsyncMock()
        mock_db.get.return_value = None
        db_session_cls.return_value.__aenter__.return_value = mock_db

        await tool._arun(action="list", workspace_id=str(uuid.uuid4()), all_workspaces=True)

    mock_manager.list_tasks.assert_awaited_once()
    assert mock_manager.list_tasks.await_args.kwargs["workspace_id"] is None


@pytest.mark.asyncio
async def test_manage_tasks_tool_update_rejects_overlap_and_excludes_self():
    account_id = str(uuid.uuid4())
    tool = ManageTasksTool(account_id=account_id)
    task_id = uuid.uuid4()

    existing = type(
        "ExistingTask",
        (),
        {
            "start_date": datetime(2030, 1, 2, 10, 0, tzinfo=timezone.utc),
            "end_date": datetime(2030, 1, 2, 11, 0, tzinfo=timezone.utc),
            "due_date": datetime(2030, 1, 2, 11, 0, tzinfo=timezone.utc),
        },
    )()
    conflict = {
        "kind": "event",
        "type": "Evento",
        "id": "9",
        "title": "Cita",
        "start": "2030-01-02T10:00:00+00:00",
        "end": "2030-01-02T11:00:00+00:00",
        "workspace_name": "Personal",
    }
    mock_manager = AsyncMock()
    mock_db = AsyncMock()
    # Primer get(): Account (timezone). Segundo get(): Task existente.
    mock_db.get.side_effect = [SimpleNamespace(timezone="UTC"), existing]

    with patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.DBSession") as db_session_cls, \
         patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.TasksManager", return_value=mock_manager), \
         patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.find_conflicts", new=AsyncMock(return_value=[conflict])) as mock_find_conflicts, \
         patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.find_free_slots", new=AsyncMock(return_value=[])), \
         patch("skills.profile_and_tasks_skill.scripts.manage_tasks_tool.dateparser", _FakeDateparser()):
        db_session_cls.return_value.__aenter__.return_value = mock_db

        res = await tool._arun(
            action="update",
            task_id=str(task_id),
            start_time="2030-01-02 10:00",
            end_time="2030-01-02 11:00",
        )

    assert "SUPERPOSICIÓN" in res
    mock_manager.update_task.assert_not_awaited()
    assert mock_find_conflicts.await_args.kwargs["exclude_task_id"] == str(task_id)
    assert mock_find_conflicts.await_args.kwargs["include_all_workspaces"] is True
