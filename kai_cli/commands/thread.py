"""Comandos CLI para gestionar hilos de conversación."""

import click

from kai_cli.client import make_sync_request, resolve_workspace_id_sync
from kai_cli.config import load_config
from kai_cli.ui import console, create_message_panel, format_datetime, render_threads_table


@click.group()
def thread() -> None:
    """💬 Gestionar hilos de conversación (threads)."""


def _resolve_thread_id(thread_id: str) -> str:
    if len(thread_id) < 32:
        data = make_sync_request("GET", "/api/threads", params={"limit": 30})
        threads = data.get("threads", []) if isinstance(data, dict) else []
        match = next((t["id"] for t in threads if t["id"].startswith(thread_id)), None)
        if match:
            return match
    return thread_id


@thread.command(name="list")
@click.option("--limit", default=10, type=int, help="Límite de conversaciones a listar")
def thread_list(limit: int) -> None:
    """Listar tus hilos de conversación recientes."""
    data = make_sync_request("GET", "/api/threads", params={"limit": limit})
    if data is not None:
        threads = data.get("threads", []) if isinstance(data, dict) else []
        active_id = load_config().get("last_thread_id")
        console.print(render_threads_table(threads, active_id=active_id))


@thread.command(name="create")
@click.option("--title", default="Nuevo Chat", help="Título del hilo")
@click.option("--workspace", help="ID o prefijo del workspace")
def thread_create(title: str, workspace: str | None) -> None:
    """Crear un nuevo hilo de conversación."""
    payload: dict = {"title": title}
    if workspace:
        payload["workspace_id"] = resolve_workspace_id_sync(workspace)
    data = make_sync_request("POST", "/api/threads", json_data=payload)
    if data:
        console.print(f"[success]✅ Hilo '{data.get('title')}' creado (ID: {data['id'][:8]}).[/success]")


@thread.command(name="delete")
@click.argument("thread_id")
def thread_delete(thread_id: str) -> None:
    """Eliminar un hilo de conversación por ID o prefijo."""
    target_id = _resolve_thread_id(thread_id)
    if click.confirm(f"¿Eliminar el hilo {target_id[:8]} y todo su historial?"):
        res = make_sync_request("DELETE", f"/api/threads/{target_id}")
        if res is not None:
            console.print(f"[success]✅ Hilo {target_id[:8]} eliminado.[/success]")


@thread.command(name="history")
@click.argument("thread_id")
@click.option("--limit", default=10, type=int, help="Cantidad de mensajes recientes a mostrar")
def thread_history(thread_id: str, limit: int) -> None:
    """Mostrar los últimos mensajes de un hilo."""
    target_id = _resolve_thread_id(thread_id)
    data = make_sync_request("GET", f"/api/threads/{target_id}/messages", params={"limit": limit})
    if data is not None:
        messages = data.get("messages", []) if isinstance(data, dict) else []
        if not messages:
            console.print("[dim]Este hilo aún no tiene mensajes.[/dim]")
            return
        for msg in messages:
            ts = format_datetime(msg.get("created_at"))
            console.print(create_message_panel(msg.get("text", ""), sender=msg.get("sender", "ai"), timestamp_str=ts))
