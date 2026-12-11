"""Comandos CLI para gestionar tareas."""

import click

from kai_cli.client import make_sync_request, resolve_workspace_id_sync
from kai_cli.ui import console, render_tasks_table


@click.group()
def task() -> None:
    """✅ Gestionar tareas pendientes y proyectos."""


@task.command(name="list")
@click.option("--workspace", help="Filtrar por ID o prefijo de workspace")
@click.option("--completed/--pending", default=None, help="Filtrar por tareas completadas o pendientes")
@click.option("--status", help="Filtrar por estado (ej: 'To Do', 'In Progress', 'Done')")
@click.option("--search", help="Buscar por término en la descripción")
def task_list(workspace: str | None, completed: bool | None, status: str | None, search: str | None) -> None:
    """Listar tus tareas."""
    params: dict = {}
    if workspace:
        params["workspace_id"] = resolve_workspace_id_sync(workspace)
    if completed is not None:
        params["is_completed"] = completed
    if status:
        params["status"] = status
    if search:
        params["search"] = search

    data = make_sync_request("GET", "/api/tasks", params=params)
    if data is not None:
        tasks = data.get("tasks", []) if isinstance(data, dict) else data
        console.print(render_tasks_table(tasks))


@task.command(name="create")
@click.argument("description")
@click.option("--start", help="Fecha de inicio (YYYY-MM-DD HH:MM)")
@click.option("--end", help="Fecha de vencimiento (YYYY-MM-DD HH:MM)")
@click.option("--workspace", help="ID o prefijo del workspace")
def task_create(description: str, start: str | None, end: str | None, workspace: str | None) -> None:
    """Crear una nueva tarea."""
    payload: dict = {"description": description}
    if start:
        payload["start_date"] = start.replace(" ", "T")
    if end:
        payload["end_date"] = end.replace(" ", "T")
    if workspace:
        payload["workspace_id"] = resolve_workspace_id_sync(workspace)

    data = make_sync_request("POST", "/api/tasks", json_data=payload)
    if data:
        console.print(f"[success]✅ Tarea creada (ID: {str(data.get('id', ''))[:8]}).[/success]")


def _resolve_task_id(task_id: str) -> str:
    if len(task_id) < 32:
        data = make_sync_request("GET", "/api/tasks")
        tasks = data.get("tasks", []) if isinstance(data, dict) else (data or [])
        match = next((t["id"] for t in tasks if str(t["id"]).startswith(task_id)), None)
        if match:
            return match
    return task_id


@task.command(name="update")
@click.argument("task_id")
@click.option("--description", help="Nueva descripción")
@click.option("--status", help="Nuevo estado de la tarea")
@click.option("--completed/--pending", default=None, help="Marcar como completada o pendiente")
def task_update(task_id: str, description: str | None, status: str | None, completed: bool | None) -> None:
    """Actualizar estado o detalles de una tarea."""
    payload: dict = {}
    if description:
        payload["description"] = description
    if status:
        payload["status"] = status
    if completed is not None:
        payload["is_completed"] = completed

    if not payload:
        console.print("[warning]Indica qué campos actualizar.[/warning]")
        return

    target_id = _resolve_task_id(task_id)
    data = make_sync_request("PATCH", f"/api/tasks/{target_id}", json_data=payload)
    if data:
        console.print(f"[success]✅ Tarea {target_id[:8]} actualizada.[/success]")


@task.command(name="delete")
@click.argument("task_id")
def task_delete(task_id: str) -> None:
    """Eliminar una tarea por ID o prefijo."""
    target_id = _resolve_task_id(task_id)
    if click.confirm(f"¿Eliminar la tarea {target_id[:8]}?"):
        res = make_sync_request("DELETE", f"/api/tasks/{target_id}")
        if res is not None:
            console.print(f"[success]✅ Tarea {target_id[:8]} eliminada.[/success]")
