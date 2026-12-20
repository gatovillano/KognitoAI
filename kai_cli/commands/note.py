"""Comandos CLI para gestionar notas."""

import click
from rich.box import ROUNDED
from rich.markdown import Markdown
from rich.panel import Panel

from kai_cli.client import make_sync_request, resolve_workspace_id_sync
from kai_cli.ui import console, format_datetime, render_notes_table


@click.group()
def note() -> None:
    """📝 Gestionar notas."""


@note.command(name="list")
@click.option("--workspace", help="Filtrar por ID o prefijo de workspace")
@click.option("--search", help="Buscar por término de texto en título o contenido")
@click.option("--category", help="Filtrar por categoría")
@click.option("--limit", default=10, type=int, help="Número máximo de notas")
def note_list(workspace: str | None, search: str | None, category: str | None, limit: int) -> None:
    """Listar tus notas."""
    params: dict = {"limit": limit}
    if workspace:
        params["workspace_id"] = resolve_workspace_id_sync(workspace)
    if search:
        params["search"] = search
    if category:
        params["category"] = category

    data = make_sync_request("GET", "/api/notes", params=params)
    if data is not None:
        notes = data.get("notes", []) if isinstance(data, dict) else data
        console.print(render_notes_table(notes))


@note.command(name="create")
@click.argument("content")
@click.option("--title", help="Título de la nota")
@click.option("--category", help="Categoría de la nota")
@click.option("--workspace", help="ID o prefijo del workspace")
def note_create(content: str, title: str | None, category: str | None, workspace: str | None) -> None:
    """Crear una nueva nota."""
    payload: dict = {"content": content}
    if title:
        payload["title"] = title
    if category:
        payload["category"] = category
    if workspace:
        payload["workspace_id"] = resolve_workspace_id_sync(workspace)

    data = make_sync_request("POST", "/api/notes", json_data=payload)
    if data:
        console.print(f"[success]✅ Nota creada con ID: {data['id']} ({data.get('title')})[/success]")


@note.command(name="show")
@click.argument("note_id", type=int)
def note_show(note_id: int) -> None:
    """Mostrar el contenido completo de una nota en Markdown."""
    data = make_sync_request("GET", f"/api/notes/{note_id}")
    if data:
        header = (
            f"[bold cyan]ID:[/bold cyan] {data['id']} | "
            f"[bold cyan]Cat:[/bold cyan] {data.get('category', '-')} | "
            f"[bold cyan]Actualizado:[/bold cyan] {format_datetime(data.get('updated_at'))}\n\n"
        )
        console.print(
            Panel(
                Markdown(header + (data.get("content") or "")),
                title=f"📝 {data.get('title', 'Nota')}",
                border_style="green",
                box=ROUNDED,
                padding=(1, 2),
            )
        )


@note.command(name="update")
@click.argument("note_id", type=int)
@click.option("--title", help="Nuevo título")
@click.option("--content", help="Nuevo contenido")
@click.option("--category", help="Nueva categoría")
@click.option("--star/--unstar", default=None, help="Marcar como favorita / quitar favorita")
def note_update(note_id: int, title: str | None, content: str | None, category: str | None, star: bool | None) -> None:
    """Actualizar una nota existente."""
    payload: dict = {}
    if title is not None:
        payload["title"] = title
    if content is not None:
        payload["content"] = content
    if category is not None:
        payload["category"] = category
    if star is not None:
        payload["is_starred"] = star

    if not payload:
        console.print("[warning]No se proporcionaron campos para actualizar.[/warning]")
        return

    data = make_sync_request("PATCH", f"/api/notes/{note_id}", json_data=payload)
    if data:
        console.print(f"[success]✅ Nota {note_id} actualizada.[/success]")


@note.command(name="delete")
@click.argument("note_id", type=int)
def note_delete(note_id: int) -> None:
    """Eliminar una nota por su ID."""
    if click.confirm(f"¿Eliminar la nota #{note_id}?"):
        res = make_sync_request("DELETE", f"/api/notes/{note_id}")
        if res is not None:
            console.print(f"[success]✅ Nota #{note_id} eliminada.[/success]")


@note.command(name="pdf")
@click.argument("note_id", type=int)
@click.option("--output", help="Ruta del archivo PDF de salida")
def note_pdf(note_id: int, output: str | None) -> None:
    """Exportar una nota a PDF."""
    content = make_sync_request("GET", f"/api/notes/{note_id}/pdf", is_binary=True)
    if content:
        filename = output or f"nota_{note_id}.pdf"
        with open(filename, "wb") as fh:
            fh.write(content)
        console.print(f"[success]✅ Nota exportada exitosamente a '{filename}'.[/success]")
