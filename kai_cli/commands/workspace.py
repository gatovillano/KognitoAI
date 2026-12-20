"""Comandos CLI para gestionar espacios de trabajo (workspaces)."""

import click
from rich.box import ROUNDED
from rich.panel import Panel

from kai_cli.client import make_sync_request, resolve_workspace_id_sync
from kai_cli.config import load_config, update_config
from kai_cli.ui import console, format_datetime, render_workspaces_table


@click.group()
def workspace() -> None:
    """🏢 Gestionar espacios de trabajo (workspaces)."""


@workspace.command(name="list")
def workspace_list() -> None:
    """Listar todos los espacios de trabajo."""
    data = make_sync_request("GET", "/api/workspaces")
    if data is not None:
        active_id = load_config().get("default_workspace_id")
        console.print(render_workspaces_table(data, active_id=active_id))


@workspace.command(name="use")
@click.argument("workspace_ref")
def workspace_use(workspace_ref: str) -> None:
    """Establece el workspace activo por defecto (usa 'global' para limpiar)."""
    if workspace_ref.lower() in ("global", "none", "clear"):
        update_config(default_workspace_id=None, default_workspace_name=None)
        console.print("[success]✅ Workspace activo restablecido a Global.[/success]")
        return

    workspaces = make_sync_request("GET", "/api/workspaces") or []
    found = next(
        (w for w in workspaces if w["id"].startswith(workspace_ref) or workspace_ref.lower() in w["name"].lower()),
        None,
    )
    if not found:
        console.print(f"[error]❌ No se encontró el workspace '{workspace_ref}'.[/error]")
        return
    update_config(default_workspace_id=found["id"], default_workspace_name=found["name"])
    console.print(f"[success]✅ Workspace activo: {found['name']} ({found['id'][:8]})[/success]")


@workspace.command(name="create")
@click.argument("name")
@click.option("--prompt", help="Prompt de sistema personalizado para el agente en este workspace.")
@click.option("--color", help="Color representativo en formato hexadecimal (ej: #ff00ff).")
def workspace_create(name: str, prompt: str | None, color: str | None) -> None:
    """Crear un nuevo espacio de trabajo."""
    payload = {"name": name}
    if prompt:
        payload["custom_prompt"] = prompt
    if color:
        payload["color"] = color
    data = make_sync_request("POST", "/api/workspaces", json_data=payload)
    if data:
        console.print(f"[success]✅ Workspace '{data['name']}' creado (ID: {data['id'][:8]}).[/success]")


@workspace.command(name="delete")
@click.argument("workspace_id")
def workspace_delete(workspace_id: str) -> None:
    """Eliminar un espacio de trabajo por ID o prefijo."""
    target_id = resolve_workspace_id_sync(workspace_id)
    if target_id and click.confirm(f"¿Estás seguro de eliminar el workspace {target_id[:8]}?"):
        res = make_sync_request("DELETE", f"/api/workspaces/{target_id}")
        if res is not None:
            console.print("[success]✅ Espacio de trabajo eliminado.[/success]")


@workspace.command(name="show")
@click.argument("workspace_id")
def workspace_show(workspace_id: str) -> None:
    """Ver detalles de un espacio de trabajo."""
    target_id = resolve_workspace_id_sync(workspace_id)
    data = make_sync_request("GET", f"/api/workspaces/{target_id}")
    if data:
        details = (
            f"[bold cyan]Nombre:[/bold cyan] {data['name']}\n"
            f"[bold cyan]ID:[/bold cyan] {data['id']}\n"
            f"[bold cyan]Rol:[/bold cyan] {data.get('role', 'owner')}\n"
            f"[bold cyan]Creado:[/bold cyan] {format_datetime(data.get('created_at'))}\n"
            f"[bold cyan]Prompt Personalizado:[/bold cyan]\n{data.get('custom_prompt') or '[dim]Ninguno[/dim]'}"
        )
        console.print(Panel(details, title=f"🏢 Detalles: {data['name']}", border_style="magenta", box=ROUNDED))


@workspace.command(name="share")
@click.argument("workspace_id")
@click.argument("email")
@click.option("--role", type=click.Choice(["owner", "editor", "viewer"]), default="viewer", help="Rol asignado al usuario")
def workspace_share(workspace_id: str, email: str, role: str) -> None:
    """Invitar a un usuario por email a un workspace."""
    target_id = resolve_workspace_id_sync(workspace_id)
    res = make_sync_request("POST", f"/api/workspaces/{target_id}/members", json_data={"email": email, "role": role})
    if res is not None:
        console.print(f"[success]✅ Invitación enviada a {email} con rol '{role}'.[/success]")
