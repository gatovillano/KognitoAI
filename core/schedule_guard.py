"""Guardián de agenda sin superposiciones entre workspaces.

Los agentes de KogniBoard pueden crear tareas y eventos desde distintos
workspaces/equipos (que en KognitoAI se traducen en distintos calendarios).
Para evitar que se pisen entre sí, este módulo ofrece:

- Consulta de tareas y eventos de **todos los workspaces accesibles** por la
  cuenta (no filtrada por el workspace de origen del agente).
- Detección de solapamientos de intervalos (tareas y eventos).
- Búsqueda de huecos libres dentro del horario laboral local del usuario.

Todas las funciones trabajan con fechas UTC "aware" en la base de datos y
devuelven intervalos en UTC; la presentación en hora local se hace en los
formatters/tools que las invocan.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

import pytz
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from core.database import (
    Account,
    AgendaEvent,
    Task,
    Workspace,
    WorkspacePermission,
)

logger = logging.getLogger(__name__)

DEFAULT_SLOT_MINUTES = 60
DEFAULT_WORK_START_HOUR = 9
DEFAULT_WORK_END_HOUR = 18
DEFAULT_STEP_MINUTES = 30

# Candados por bucle de eventos + cuenta para serializar la comprobación de
# conflictos y la inserción en el mismo proceso. Sin esto, dos agentes que
# agendan a la vez podrían pasar ambos la comprobación antes de que el otro
# haga commit y quedar superpuestos.
_SCHEDULE_LOCKS: Dict[Tuple[int, str], asyncio.Lock] = {}


class ScheduleConflictError(Exception):
    """Error de negocio cuando el horario solicitado se superpone con otro."""

    def __init__(
        self,
        message: str,
        *,
        conflicts: Optional[List[Dict[str, Any]]] = None,
        free_slots: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.conflicts = conflicts or []
        self.free_slots = free_slots or []


@asynccontextmanager
async def schedule_guard_lock(account_id: str):
    """Serializa la reserva de horarios de una cuenta dentro del proceso actual."""
    try:
        loop_key = id(asyncio.get_running_loop())
    except RuntimeError:
        loop_key = 0
    key = (loop_key, str(account_id))
    lock = _SCHEDULE_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _SCHEDULE_LOCKS[key] = lock
    async with lock:
        yield

_DONE_STATUSES = {
    "hecho",
    "completado",
    "completada",
    "done",
    "completed",
    "finalizado",
    "finalizada",
    "cancelado",
    "cancelada",
    "cancelled",
    "canceled",
}


def _to_uuid(value: Any) -> Optional[uuid.UUID]:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def as_utc(value: Optional[datetime]) -> Optional[datetime]:
    """Normaliza un datetime (consciente o naive) a UTC aware."""
    if value is None:
        return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def get_tz(tz_name: Optional[str]) -> pytz.BaseTzInfo:
    try:
        return pytz.timezone(tz_name or "UTC")
    except Exception:
        return pytz.utc


def intervals_overlap(
    start_a: datetime,
    end_a: datetime,
    start_b: datetime,
    end_b: datetime,
) -> bool:
    """Solapamiento de intervalos semiabiertos [start, end)."""
    start_a = as_utc(start_a)  # type: ignore[assignment]
    end_a = as_utc(end_a)  # type: ignore[assignment]
    start_b = as_utc(start_b)  # type: ignore[assignment]
    end_b = as_utc(end_b)  # type: ignore[assignment]
    if not all((start_a, end_a, start_b, end_b)):
        return False
    return start_a < end_b and end_a > start_b  # type: ignore[operator]


def _task_is_done(task: Any) -> bool:
    if getattr(task, "is_completed", False):
        return True
    status = (getattr(task, "status", None) or "").strip().lower()
    return status in _DONE_STATUSES


def task_effective_interval(task: Any) -> Optional[Tuple[datetime, datetime]]:
    """Intervalo ocupado por una tarea (ignora completadas/canceladas)."""
    if task is None or _task_is_done(task):
        return None
    start = as_utc(
        getattr(task, "start_date", None)
        or getattr(task, "due_date", None)
        or getattr(task, "end_date", None)
    )
    if start is None:
        return None
    end = as_utc(getattr(task, "end_date", None) or getattr(task, "due_date", None))
    if end is None or end <= start:
        end = start + timedelta(minutes=DEFAULT_SLOT_MINUTES)
    return start, end


def event_effective_interval(event: Any) -> Optional[Tuple[datetime, datetime]]:
    """Intervalo ocupado por un evento activo de agenda."""
    if event is None or not getattr(event, "is_active", True):
        return None
    start = as_utc(getattr(event, "event_datetime_utc", None))
    if start is None:
        return None
    end = as_utc(getattr(event, "end_date", None))
    if end is None or end <= start:
        duration = getattr(event, "duration_minutes", None) or DEFAULT_SLOT_MINUTES
        try:
            duration_int = max(1, int(duration))
        except (TypeError, ValueError):
            duration_int = DEFAULT_SLOT_MINUTES
        end = start + timedelta(minutes=duration_int)
    return start, end


async def _accessible_workspace_ids(
    db: AsyncSession,
    account_uuid: uuid.UUID,
) -> List[uuid.UUID]:
    """Todos los workspaces accesibles (propios o compartidos) por la cuenta.

    Cualquier fallo de consulta se propaga: el guardián debe fallar cerrado
    antes que permitir una reserva sin haber podido ver todos los workspaces.
    """
    ids: set[uuid.UUID] = set()
    try:
        res = await db.execute(
            select(WorkspacePermission.workspace_id).where(
                WorkspacePermission.account_id == account_uuid
            )
        )
        for row in res.all():
            ws_id = row[0] if not hasattr(row, "workspace_id") else row.workspace_id
            parsed = _to_uuid(ws_id)
            if parsed:
                ids.add(parsed)
    except Exception as exc:
        raise RuntimeError(
            f"No se pudieron leer los workspaces compartidos de la cuenta: {exc}"
        ) from exc
    try:
        res = await db.execute(
            select(Workspace.id).where(Workspace.account_id == account_uuid)
        )
        for row in res.all():
            ws_id = row[0] if not hasattr(row, "id") else row.id
            parsed = _to_uuid(ws_id)
            if parsed:
                ids.add(parsed)
    except Exception as exc:
        raise RuntimeError(
            f"No se pudieron leer los workspaces propios de la cuenta: {exc}"
        ) from exc
    return list(ids)


async def _collect_schedule_entries(
    db: AsyncSession,
    account_id: str,
    start_utc: datetime,
    end_utc: datetime,
    *,
    include_all_workspaces: bool = True,
    workspace_id: Optional[str] = None,
    include_tasks: bool = True,
    include_events: bool = True,
) -> List[Dict[str, Any]]:
    """Recopila entradas (tareas y eventos) que se solapan con [start_utc, end_utc]."""
    account_uuid = _to_uuid(account_id)
    if account_uuid is None:
        return []
    start_utc = as_utc(start_utc)  # type: ignore[assignment]
    end_utc = as_utc(end_utc)  # type: ignore[assignment]
    if start_utc is None or end_utc is None:
        return []

    ws_filter_uuid = _to_uuid(workspace_id) if workspace_id else None
    accessible_ws_ids: List[uuid.UUID] = []
    if include_all_workspaces:
        accessible_ws_ids = await _accessible_workspace_ids(db, account_uuid)

    entries: List[Dict[str, Any]] = []

    if include_tasks:
        effective_start = func.coalesce(Task.start_date, Task.due_date, Task.end_date)
        effective_end = func.coalesce(Task.end_date, Task.due_date, Task.start_date)
        task_stmt = (
            select(Task)
            .options(selectinload(Task.workspace))
            .where(
                Task.is_completed == False,  # noqa: E712
                effective_start.isnot(None),
                effective_start <= end_utc,
                effective_end >= start_utc,
            )
        )
        if include_all_workspaces:
            scope = [Task.account_id == account_uuid]
            if accessible_ws_ids:
                scope.append(Task.workspace_id.in_(accessible_ws_ids))
            task_stmt = task_stmt.where(or_(*scope))
        elif ws_filter_uuid is not None:
            task_stmt = task_stmt.where(Task.workspace_id == ws_filter_uuid)
        else:
            task_stmt = task_stmt.where(
                or_(
                    Task.account_id == account_uuid,
                    Task.workspace_id.in_(accessible_ws_ids or [account_uuid]),
                )
            )
        try:
            task_res = await db.execute(task_stmt)
            tasks = list(task_res.scalars().all())
        except Exception as exc:
            raise RuntimeError(
                f"No se pudo consultar las tareas agendadas para validar conflictos: {exc}"
            ) from exc
        for task in tasks:
            interval = task_effective_interval(task)
            if not interval:
                continue
            t_start, t_end = interval
            if not intervals_overlap(t_start, t_end, start_utc, end_utc):
                continue
            ws = getattr(task, "workspace", None)
            workspace_obj = ws if ws is not None else None
            ws_name = (
                getattr(workspace_obj, "name", None)
                if workspace_obj is not None
                else getattr(task, "workspace_name", None)
            )
            raw_desc = getattr(task, "description", "") or "Tarea sin descripción"
            entries.append(
                {
                    "kind": "task",
                    "id": str(getattr(task, "id", "")),
                    "title": raw_desc,
                    "description": raw_desc,
                    "status": getattr(task, "status", None),
                    "start_dt": t_start,
                    "end_dt": t_end,
                    "workspace_id": (
                        str(task.workspace_id) if getattr(task, "workspace_id", None) else None
                    ),
                    "workspace_name": ws_name,
                }
            )

    if include_events:
        event_stmt = (
            select(AgendaEvent)
            .options(selectinload(AgendaEvent.workspace))
            .where(
                AgendaEvent.is_active == True,  # noqa: E712
                AgendaEvent.event_datetime_utc <= end_utc,
                or_(
                    AgendaEvent.end_date.is_(None),
                    AgendaEvent.end_date >= start_utc - timedelta(days=1),
                    AgendaEvent.event_datetime_utc >= start_utc - timedelta(days=1),
                ),
            )
        )
        if include_all_workspaces:
            scope = [AgendaEvent.account_id == account_uuid]
            if accessible_ws_ids:
                scope.append(AgendaEvent.workspace_id.in_(accessible_ws_ids))
            event_stmt = event_stmt.where(
                or_(
                    *scope,
                    AgendaEvent.attendees.any(Account.id == account_uuid),
                )
            )
        elif ws_filter_uuid is not None:
            event_stmt = event_stmt.where(AgendaEvent.workspace_id == ws_filter_uuid)
        else:
            event_stmt = event_stmt.where(
                or_(
                    AgendaEvent.account_id == account_uuid,
                    AgendaEvent.workspace_id.in_(accessible_ws_ids or [account_uuid]),
                    AgendaEvent.attendees.any(Account.id == account_uuid),
                )
            )
        try:
            event_res = await db.execute(event_stmt)
            events = list(event_res.scalars().all())
        except Exception as exc:
            raise RuntimeError(
                f"No se pudieron consultar los eventos agendados para validar conflictos: {exc}"
            ) from exc
        for event in events:
            interval = event_effective_interval(event)
            if not interval:
                continue
            e_start, e_end = interval
            if not intervals_overlap(e_start, e_end, start_utc, end_utc):
                continue
            ws = getattr(event, "workspace", None)
            entries.append(
                {
                    "kind": "event",
                    "id": str(getattr(event, "id", "")),
                    "title": getattr(event, "summary", "") or "Evento sin título",
                    "description": getattr(event, "description", None),
                    "status": getattr(event, "status", None),
                    "start_dt": e_start,
                    "end_dt": e_end,
                    "workspace_id": (
                        str(event.workspace_id) if getattr(event, "workspace_id", None) else None
                    ),
                    "workspace_name": getattr(ws, "name", None) if ws is not None else None,
                }
            )

    entries.sort(key=lambda item: (item["start_dt"], item["end_dt"]))
    return entries


def _serialize_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "kind": entry["kind"],
        "type": "Tarea" if entry["kind"] == "task" else "Evento",
        "id": entry["id"],
        "title": entry["title"],
        "description": entry.get("description"),
        "status": entry.get("status"),
        "start": entry["start_dt"].isoformat(),
        "end": entry["end_dt"].isoformat(),
        "workspace_id": entry.get("workspace_id"),
        "workspace_name": entry.get("workspace_name") or "Personal",
    }


async def get_scheduled_items(
    db: AsyncSession,
    account_id: str,
    start_utc: datetime,
    end_utc: datetime,
    *,
    include_all_workspaces: bool = True,
    workspace_id: Optional[str] = None,
    include_events: bool = True,
    include_tasks: bool = True,
) -> List[Dict[str, Any]]:
    """Lista tareas y eventos agendados en el rango, por defecto de todos los workspaces."""
    entries = await _collect_schedule_entries(
        db,
        account_id,
        start_utc,
        end_utc,
        include_all_workspaces=include_all_workspaces,
        workspace_id=workspace_id,
        include_tasks=include_tasks,
        include_events=include_events,
    )
    return [_serialize_entry(entry) for entry in entries]


async def find_conflicts(
    db: AsyncSession,
    account_id: str,
    start: datetime,
    end: datetime,
    *,
    exclude_task_id: Optional[str] = None,
    exclude_event_id: Optional[str] = None,
    include_all_workspaces: bool = True,
    workspace_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Devuelve las tareas/eventos que se solapan con [start, end)."""
    interval = normalize_interval(start, end)
    if interval is None:
        return []
    start_utc, end_utc = interval
    entries = await _collect_schedule_entries(
        db,
        account_id,
        start_utc,
        end_utc,
        include_all_workspaces=include_all_workspaces,
        workspace_id=workspace_id,
    )
    excluded_task = str(exclude_task_id) if exclude_task_id else None
    excluded_event = str(exclude_event_id) if exclude_event_id else None
    conflicts: List[Dict[str, Any]] = []
    for entry in entries:
        if entry["kind"] == "task" and excluded_task and str(entry["id"]) == excluded_task:
            continue
        if entry["kind"] == "event" and excluded_event and str(entry["id"]) == excluded_event:
            continue
        if not intervals_overlap(entry["start_dt"], entry["end_dt"], start_utc, end_utc):
            continue
        conflicts.append(_serialize_entry(entry))
    return conflicts


def normalize_interval(
    start: Optional[datetime],
    end: Optional[datetime],
    default_minutes: int = DEFAULT_SLOT_MINUTES,
) -> Optional[Tuple[datetime, datetime]]:
    """Normaliza un intervalo asegurando end > start."""
    start_utc = as_utc(start)
    end_utc = as_utc(end)
    if start_utc is None and end_utc is None:
        return None
    if start_utc is None:
        start_utc = end_utc - timedelta(minutes=default_minutes)  # type: ignore[operator]
    if end_utc is None or end_utc <= start_utc:
        end_utc = start_utc + timedelta(minutes=max(1, int(default_minutes)))
    return start_utc, end_utc


async def get_account_timezone(db: AsyncSession, account_id: str) -> str:
    account_uuid = _to_uuid(account_id)
    if account_uuid is None:
        return "UTC"
    try:
        account = await db.get(Account, account_uuid)
        tz_name = getattr(account, "timezone", None) if account else None
        if tz_name:
            pytz.timezone(tz_name)  # valida
            return str(tz_name)
    except Exception as exc:
        logger.debug("[schedule_guard] No se pudo obtener zona horaria: %s", exc)
    return "UTC"


def local_to_utc(
    value: datetime,
    tz_name: Optional[str] = None,
) -> datetime:
    tz = get_tz(tz_name)
    if value.tzinfo is None:
        return tz.localize(value).astimezone(timezone.utc)
    return value.astimezone(timezone.utc)


def parse_datetime_value(
    value: Optional[str],
    *,
    tz_name: Optional[str] = "UTC",
    base_date: Optional[date] = None,
) -> Optional[datetime]:
    """Parsea texto natural/ISO a UTC. Si es solo hora HH:MM usa base_date."""
    raw = (value or "").strip()
    if not raw:
        return None
    tz = get_tz(tz_name)
    # Hora sola (HH:MM) combinada con la fecha base.
    if len(raw) <= 5 and ":" in raw:
        if base_date is None:
            base_date = datetime.now(tz).date()
        try:
            hour_s, minute_s = raw.split(":", 1)
            local_dt = tz.localize(
                datetime.combine(base_date, time(int(hour_s), int(minute_s)))
            )
            return local_dt.astimezone(timezone.utc)
        except Exception:
            return None
    # ISO 8601 directo
    try:
        iso_candidate = raw.replace("Z", "+00:00")
        parsed_iso = datetime.fromisoformat(iso_candidate)
        if parsed_iso.tzinfo is None:
            parsed_iso = tz.localize(parsed_iso)
        return parsed_iso.astimezone(timezone.utc)
    except Exception:
        pass
    try:
        import dateparser

        base = datetime.now(tz)
        if base_date is not None:
            base = tz.localize(datetime.combine(base_date, time(12, 0)))
        parsed = dateparser.parse(
            raw,
            settings={
                "RELATIVE_BASE": base,
                "PREFER_DATES_FROM": "future",
                "RETURN_AS_TIMEZONE_AWARE": True,
                "TIMEZONE": tz.zone,
                "TO_TIMEZONE": "UTC",
            },
        )
        if parsed is None:
            return None
        if parsed.tzinfo is None:
            parsed = tz.localize(parsed)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


def parse_date_value(
    value: Optional[str],
    *,
    tz_name: Optional[str] = "UTC",
) -> Optional[date]:
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        return datetime.strptime(raw[:10], "%Y-%m-%d").date()
    except Exception:
        pass
    parsed = parse_datetime_value(raw, tz_name=tz_name)
    if parsed is None:
        return None
    return parsed.astimezone(get_tz(tz_name)).date()


def day_bounds_utc(local_day: date, tz_name: Optional[str] = "UTC") -> Tuple[datetime, datetime]:
    tz = get_tz(tz_name)
    start_local = tz.localize(datetime.combine(local_day, time(0, 0)))
    end_local = tz.localize(datetime.combine(local_day + timedelta(days=1), time(0, 0)))
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


async def find_free_slots(
    db: AsyncSession,
    account_id: str,
    start_date: date,
    *,
    days: int = 7,
    duration_minutes: int = DEFAULT_SLOT_MINUTES,
    work_start_hour: int = DEFAULT_WORK_START_HOUR,
    work_end_hour: int = DEFAULT_WORK_END_HOUR,
    tz_name: Optional[str] = "UTC",
    step_minutes: int = DEFAULT_STEP_MINUTES,
    include_all_workspaces: bool = True,
    skip_weekends: bool = True,
    max_slots: int = 20,
    not_before: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """Devuelve huecos libres en [start_date, start_date + days) sin solapamientos."""
    days = max(1, min(int(days or 1), 60))
    duration_minutes = max(1, min(int(duration_minutes or DEFAULT_SLOT_MINUTES), 720))
    step_minutes = max(1, min(int(step_minutes or DEFAULT_STEP_MINUTES), 120))
    work_start_hour = max(0, min(int(work_start_hour), 23))
    work_end_hour = max(work_start_hour + 1, min(int(work_end_hour), 24))
    tz = get_tz(tz_name)
    not_before_utc = as_utc(not_before)

    last_day = start_date + timedelta(days=days - 1)
    range_start_utc, _ = day_bounds_utc(start_date, tz_name)
    _, range_end_utc = day_bounds_utc(last_day, tz_name)
    entries = await _collect_schedule_entries(
        db,
        account_id,
        range_start_utc,
        range_end_utc,
        include_all_workspaces=include_all_workspaces,
    )

    slots: List[Dict[str, Any]] = []
    for offset in range(days):
        current_day = start_date + timedelta(days=offset)
        if skip_weekends and current_day.weekday() >= 5:
            continue
        day_start_local = tz.localize(
            datetime.combine(current_day, time(hour=work_start_hour, minute=0))
        )
        day_end_local = tz.localize(
            datetime.combine(current_day, time(hour=work_end_hour, minute=0))
        )
        cursor = day_start_local
        while cursor + timedelta(minutes=duration_minutes) <= day_end_local:
            slot_start_utc = cursor.astimezone(timezone.utc)
            slot_end_utc = (cursor + timedelta(minutes=duration_minutes)).astimezone(timezone.utc)
            if not_before_utc is not None and slot_start_utc < not_before_utc:
                cursor = cursor + timedelta(minutes=step_minutes)
                continue
            busy = any(
                intervals_overlap(
                    entry["start_dt"],
                    entry["end_dt"],
                    slot_start_utc,
                    slot_end_utc,
                )
                for entry in entries
            )
            if not busy:
                slot_end_local = cursor + timedelta(minutes=duration_minutes)
                slots.append(
                    {
                        "date": current_day.isoformat(),
                        "start_local": cursor.strftime("%Y-%m-%d %H:%M"),
                        "end_local": slot_end_local.strftime("%Y-%m-%d %H:%M"),
                        "start": slot_start_utc.isoformat(),
                        "end": slot_end_utc.isoformat(),
                        "duration_minutes": duration_minutes,
                        "timezone": tz.zone,
                    }
                )
                if len(slots) >= max_slots:
                    return slots
            cursor = cursor + timedelta(minutes=step_minutes)
    return slots


async def find_next_free_slot(
    db: AsyncSession,
    account_id: str,
    preferred_date: date,
    *,
    duration_minutes: int = DEFAULT_SLOT_MINUTES,
    days_ahead: int = 14,
    work_start_hour: int = DEFAULT_WORK_START_HOUR,
    work_end_hour: int = DEFAULT_WORK_END_HOUR,
    tz_name: Optional[str] = "UTC",
    include_all_workspaces: bool = True,
    skip_weekends: bool = True,
    not_before: Optional[datetime] = None,
) -> Optional[Dict[str, Any]]:
    slots = await find_free_slots(
        db,
        account_id,
        preferred_date,
        days=days_ahead,
        duration_minutes=duration_minutes,
        work_start_hour=work_start_hour,
        work_end_hour=work_end_hour,
        tz_name=tz_name,
        include_all_workspaces=include_all_workspaces,
        skip_weekends=skip_weekends,
        max_slots=1,
        not_before=not_before,
    )
    return slots[0] if slots else None


def format_conflicts_lines(
    conflicts: Iterable[Dict[str, Any]],
    tz_name: Optional[str] = "UTC",
) -> List[str]:
    tz = get_tz(tz_name)
    lines: List[str] = []
    for item in conflicts:
        try:
            start_dt = datetime.fromisoformat(item["start"]).astimezone(tz)
            end_dt = datetime.fromisoformat(item["end"]).astimezone(tz)
        except Exception:
            continue
        kind = item.get("type") or ("Tarea" if item.get("kind") == "task" else "Evento")
        workspace = item.get("workspace_name") or "Personal"
        title = str(item.get("title") or "").strip()
        if len(title) > 140:
            title = title[:137] + "..."
        lines.append(
            f"- [{kind}] ID {item.get('id')} | {start_dt.strftime('%Y-%m-%d %H:%M')}–"
            f"{end_dt.strftime('%H:%M')} | Workspace: {workspace} | {title}"
        )
    return lines


def format_slots_lines(slots: Iterable[Dict[str, Any]]) -> List[str]:
    lines: List[str] = []
    for slot in slots:
        duration = slot.get("duration_minutes")
        suffix = f" ({duration} min)" if duration else ""
        lines.append(f"- {slot.get('start_local')} → {slot.get('end_local')}{suffix}")
    return lines


def format_items_lines(
    items: Iterable[Dict[str, Any]],
    tz_name: Optional[str] = "UTC",
) -> List[str]:
    """Formatea tareas/eventos agendados en hora local para mostrarlos al agente."""
    tz = get_tz(tz_name)
    lines: List[str] = []
    for item in items:
        try:
            start_dt = datetime.fromisoformat(item["start"]).astimezone(tz)
            end_dt = datetime.fromisoformat(item["end"]).astimezone(tz)
        except Exception:
            continue
        kind = item.get("type") or ("Tarea" if item.get("kind") == "task" else "Evento")
        workspace = item.get("workspace_name") or "Personal"
        title = str(item.get("title") or "").strip().replace("\n", " ")
        if len(title) > 180:
            title = title[:177] + "..."
        same_day = start_dt.date() == end_dt.date()
        end_fmt = "%H:%M" if same_day else "%Y-%m-%d %H:%M"
        lines.append(
            f"- [{kind}] ID {item.get('id')} | "
            f"{start_dt.strftime('%Y-%m-%d %H:%M')}–{end_dt.strftime(end_fmt)} | "
            f"Workspace: {workspace} | {title}"
        )
    return lines


def build_conflict_message(
    *,
    conflicts: List[Dict[str, Any]],
    tz_name: Optional[str] = "UTC",
    free_slots: Optional[List[Dict[str, Any]]] = None,
    prefix: str = "❌ SUPERPOSICIÓN DETECTADA: no se guardó el cambio.",
) -> str:
    lines = [prefix]
    if conflicts:
        lines.append("Horario(s) ya ocupado(s) en la agenda de TODOS los workspaces:")
        lines.extend(format_conflicts_lines(conflicts, tz_name))
    if free_slots:
        lines.append("Huecos libres sugeridos:")
        lines.extend(format_slots_lines(free_slots[:8]))
    lines.append(
        "Elige otro horario/hueco libre; está prohibido agendar tareas o eventos superpuestos."
    )
    return "\n".join(lines)
