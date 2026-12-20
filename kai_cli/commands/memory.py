"""Comandos CLI para gestionar memorias del exocerebro."""

import click

from kai_cli.client import make_sync_request
from kai_cli.ui import console, render_memories_table


@click.group()
def memory() -> None:
    """🧠 Gestionar memorias a largo plazo en tu exocerebro."""


@memory.command(name="list")
def memory_list() -> None:
    """Listar todas las memorias almacenadas."""
    data = make_sync_request("GET", "/api/memories")
    if data is not None:
        memories = data.get("memories", []) if isinstance(data, dict) else data
        console.print(render_memories_table(memories))


@memory.command(name="create")
@click.argument("content")
@click.option("--title", help="Título o tema representativo de la memoria")
@click.option("--type", "mem_type", default="general_memory", help="Tipo de memoria (ej: general_memory, user_memory)")
def memory_create(content: str, title: str | None, mem_type: str) -> None:
    """Guardar un nuevo dato o recuerdo en el exocerebro."""
    payload: dict = {"content": content, "type": mem_type}
    if title:
        payload["title"] = title
    data = make_sync_request("POST", "/api/memories", json_data=payload)
    if data:
        console.print("[success]✅ Memoria guardada en tu exocerebro.[/success]")


@memory.command(name="delete")
@click.argument("memory_id")
def memory_delete(memory_id: str) -> None:
    """Eliminar una memoria por ID o prefijo."""
    target_id = memory_id
    if len(memory_id) < 32:
        data = make_sync_request("GET", "/api/memories")
        memories = data.get("memories", []) if isinstance(data, dict) else (data or [])
        match = next((m["id"] for m in memories if str(m.get("id", "")).startswith(memory_id)), None)
        if match:
            target_id = match

    if click.confirm(f"¿Eliminar la memoria {target_id[:8]}?"):
        res = make_sync_request("DELETE", f"/api/memories/{target_id}")
        if res is not None:
            console.print(f"[success]✅ Memoria {target_id[:8]} eliminada.[/success]")
