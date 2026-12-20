"""Pruebas del guardián de agenda sin superposiciones entre workspaces."""

import asyncio
import uuid
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from core.database import AgendaEvent, Task, Workspace, WorkspacePermission
from core.schedule_guard import (
    ScheduleConflictError,
    _accessible_workspace_ids,
    build_conflict_message,
    find_conflicts,
    find_free_slots,
    find_next_free_slot,
    get_scheduled_items,
    intervals_overlap,
    normalize_interval,
    parse_date_value,
    parse_datetime_value,
    task_effective_interval,
    event_effective_interval,
)


class _Result:
    def __init__(self, rows):
        self._rows = list(rows)

    def all(self):
        return list(self._rows)

    def fetchall(self):
        return list(self._rows)

    def scalars(self):
        return self

    def first(self):
        return self._rows[0] if self._rows else None


class _FakeDB:
    """Sesión falsa que responde a las consultas del guardián por entidad."""

    def __init__(
        self,
        *,
        tasks=None,
        events=None,
        permission_workspaces=None,
        owned_workspaces=None,
        timezone_name="UTC",
    ):
        self.tasks = list(tasks or [])
        self.events = list(events or [])
        self.permission_workspaces = list(permission_workspaces or [])
        self.owned_workspaces = list(owned_workspaces or [])
        self.timezone_name = timezone_name
        self.statements = []

    async def execute(self, stmt):
        self.statements.append(stmt)
        desc = getattr(stmt, "column_descriptions", None) or []
        entity = desc[0].get("entity") if desc else None
        if entity is WorkspacePermission:
            return _Result((ws_id,) for ws_id in self.permission_workspaces)
        if entity is Workspace:
            return _Result((ws_id,) for ws_id in self.owned_workspaces)
        if entity is Task:
            return _Result(self.tasks)
        if entity is AgendaEvent:
            return _Result(self.events)
        return _Result([])

    async def get(self, _model, _key):
        return SimpleNamespace(timezone=self.timezone_name)


def _task(
    start,
    end,
    *,
    description="Tarea",
    workspace_id=None,
    workspace_name=None,
    is_completed=False,
    status="Pendiente",
    task_id=None,
):
    workspace = (
        SimpleNamespace(name=workspace_name) if workspace_name is not None else None
    )
    return SimpleNamespace(
        id=task_id or uuid.uuid4(),
        description=description,
        start_date=start,
        end_date=end,
        due_date=end,
        workspace_id=workspace_id,
        workspace=workspace,
        is_completed=is_completed,
        status=status,
    )


def _event(start, end, *, summary="Evento", workspace_id=None, workspace_name=None, is_active=True):
    workspace = (
        SimpleNamespace(name=workspace_name) if workspace_name is not None else None
    )
    return SimpleNamespace(
        id=7,
        summary=summary,
        event_datetime_utc=start,
        end_date=end,
        duration_minutes=None,
        workspace_id=workspace_id,
        workspace=workspace,
        is_active=is_active,
        status="Pendiente",
    )


def test_intervals_overlap_is_half_open():
    start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    assert intervals_overlap(start, end, start, end)
    assert intervals_overlap(start, end, start + timedelta(minutes=30), end)
    # Adyacentes no se solapan.
    assert not intervals_overlap(
        start, end, end, end + timedelta(minutes=60)
    )
    assert not intervals_overlap(
        start, end, start - timedelta(minutes=60), start
    )


def test_task_effective_interval_ignores_completed_and_done_statuses():
    start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    assert task_effective_interval(_task(start, end, is_completed=True)) is None
    assert task_effective_interval(_task(start, end, status="Hecho")) is None
    assert task_effective_interval(_task(start, end, status="Cancelada")) is None

    interval = task_effective_interval(_task(start, None))
    assert interval == (start, start + timedelta(minutes=60))


def test_event_effective_interval_uses_duration_when_end_missing():
    start = datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc)
    event = _event(start, None)
    event.duration_minutes = 45
    assert event_effective_interval(event) == (start, start + timedelta(minutes=45))


def test_accessible_workspace_ids_unions_owned_and_shared_workspaces():
    shared = uuid.uuid4()
    owned = uuid.uuid4()
    account_id = str(uuid.uuid4())
    db = _FakeDB(permission_workspaces=[shared], owned_workspaces=[owned])

    result = set(asyncio.run(_accessible_workspace_ids(db, uuid.UUID(account_id))))
    assert result == {shared, owned}


@pytest.mark.asyncio
async def test_find_conflicts_detects_tasks_and_events_from_any_workspace():
    account_id = str(uuid.uuid4())
    ws_a = uuid.uuid4()
    ws_b = uuid.uuid4()
    start = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 20, 11, 0, tzinfo=timezone.utc)

    task = _task(
        start + timedelta(minutes=15),
        start + timedelta(minutes=45),
        description="Tarea de otro equipo",
        workspace_id=ws_a,
        workspace_name="Equipo A",
    )
    event = _event(
        start + timedelta(minutes=30),
        start + timedelta(minutes=90),
        summary="Reunión de Equipo B",
        workspace_id=ws_b,
        workspace_name="Equipo B",
    )
    db = _FakeDB(
        tasks=[task],
        events=[event],
        permission_workspaces=[ws_b],
        owned_workspaces=[ws_a],
    )

    conflicts = await find_conflicts(db, account_id, start, end, include_all_workspaces=True)

    assert {c["id"] for c in conflicts} == {str(task.id), "7"}
    assert {c["workspace_name"] for c in conflicts} == {"Equipo A", "Equipo B"}
    assert {c["kind"] for c in conflicts} == {"task", "event"}


@pytest.mark.asyncio
async def test_find_conflicts_excludes_current_task_and_event_on_update():
    account_id = str(uuid.uuid4())
    start = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 20, 11, 0, tzinfo=timezone.utc)
    task_id = uuid.uuid4()
    task = _task(start, end, task_id=task_id, description="Misma tarea")
    event = _event(start, end, summary="Mismo evento")
    db = _FakeDB(tasks=[task], events=[event])

    conflicts = await find_conflicts(
        db,
        account_id,
        start,
        end,
        exclude_task_id=str(task_id),
        exclude_event_id="7",
    )
    assert conflicts == []


@pytest.mark.asyncio
async def test_find_free_slots_skips_busy_slots_and_past_times():
    account_id = str(uuid.uuid4())
    ws = uuid.uuid4()
    day = date(2026, 12, 21)  # lunes
    busy_start = datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc)
    busy_end = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
    db = _FakeDB(
        tasks=[_task(busy_start, busy_end, workspace_id=ws, workspace_name="Otro")],
        events=[],
        owned_workspaces=[ws],
    )
    not_before = datetime(2026, 12, 21, 9, 30, tzinfo=timezone.utc)

    slots = await find_free_slots(
        db,
        account_id,
        day,
        days=1,
        duration_minutes=60,
        work_start_hour=9,
        work_end_hour=18,
        tz_name="UTC",
        max_slots=5,
        not_before=not_before,
    )

    assert slots
    assert slots[0]["start_local"] == "2026-12-21 10:00"
    assert slots[0]["end_local"] == "2026-12-21 11:00"


@pytest.mark.asyncio
async def test_find_next_free_slot_skips_weekend():
    account_id = str(uuid.uuid4())
    saturday = date(2026, 12, 19)
    db = _FakeDB()

    slot = await find_next_free_slot(
        db,
        account_id,
        saturday,
        duration_minutes=60,
        days_ahead=3,
        tz_name="UTC",
    )

    assert slot is not None
    assert slot["date"] == "2026-12-21"  # lunes


@pytest.mark.asyncio
async def test_get_scheduled_items_serializes_cross_workspace_entries():
    account_id = str(uuid.uuid4())
    start = datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 20, 23, 59, tzinfo=timezone.utc)
    ws = uuid.uuid4()
    task = _task(
        datetime(2026, 12, 20, 9, 0, tzinfo=timezone.utc),
        datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc),
        description="Preparar propuesta",
        workspace_id=ws,
        workspace_name="Comercial",
    )
    event = _event(
        datetime(2026, 12, 20, 11, 0, tzinfo=timezone.utc),
        datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc),
        summary="Llamada cliente",
        workspace_id=ws,
        workspace_name="Comercial",
    )
    db = _FakeDB(tasks=[task], events=[event], owned_workspaces=[ws])

    items = await get_scheduled_items(
        db, account_id, start, end, include_all_workspaces=True
    )

    assert len(items) == 2
    assert items[0]["type"] == "Tarea"
    assert items[0]["workspace_name"] == "Comercial"
    assert items[1]["type"] == "Evento"


def test_normalize_interval_and_parsers():
    start = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    assert normalize_interval(start, None) == (start, start + timedelta(minutes=60))
    assert normalize_interval(None, start) == (
        start - timedelta(minutes=60),
        start,
    )

    utc_dt = parse_datetime_value("2026-12-20 10:00", tz_name="UTC")
    assert utc_dt == start
    assert parse_date_value("2026-12-20") == date(2026, 12, 20)
    # Con dateparser mockeado por el conftest, forzamos el fallback a None.
    from unittest.mock import patch

    with patch("dateparser.parse", return_value=None):
        assert parse_date_value("fecha-invalida", tz_name="UTC") is None


def test_build_conflict_message_lists_conflicts_and_suggestions():
    start = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 20, 11, 0, tzinfo=timezone.utc)
    conflicts = [
        {
            "kind": "task",
            "type": "Tarea",
            "id": "abc",
            "title": "Otra tarea",
            "start": start.isoformat(),
            "end": end.isoformat(),
            "workspace_name": "Equipo X",
        }
    ]
    slots = [
        {
            "start_local": "2026-12-20 11:00",
            "end_local": "2026-12-20 12:00",
            "duration_minutes": 60,
        }
    ]
    message = build_conflict_message(
        conflicts=conflicts, tz_name="UTC", free_slots=slots
    )
    assert "SUPERPOSICIÓN" in message
    assert "Equipo X" in message
    assert "Otra tarea" in message
    assert "2026-12-20 11:00" in message
    assert ScheduleConflictError("x").conflicts == []
