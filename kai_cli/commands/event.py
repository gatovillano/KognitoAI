"""Comandos CLI para gestionar agenda y eventos."""

import click

from kai_cli.client import make_sync_request, resolve_workspace_id_sync
from kai_cli.ui import console, render_events_table


@click.group()
def event() -> None:
    """📅 Gestionar eventos y agenda."""


@event.command(name="list")
@click.option("--workspace", help="Filtrar por ID o prefijo de workspace")
@click.option("--past", is_flag=True, help="Incluir eventos pasados")
def event_list(workspace: str | None, past: bool) -> None:
    """Listar próximos eventos de la agenda."""
    params: dict = {}
    if workspace:
        params["workspace_id"] = resolve_workspace_id_sync(workspace)
    if past:
        params["include_past"] = True

    data = make_sync_request("GET", "/api/events", params=params)
    if data is not None:
        events = data.get("events", []) if isinstance(data, dict) else data
        console.print(render_events_table(events))


@event.command(name="create")
@click.argument("summary")
@click.argument("date")
@click.argument("time")
@click.option("--desc", default="", help="Descripción del evento")
@click.option("--end-date", help="Fecha de fin (YYYY-MM-DD)")
@click.option("--end-time", help="Hora de fin (HH:MM)")
@click.option("--location", help="Ubicación física o digital")
@click.option("--workspace", help="ID o prefijo del workspace")
def event_create(
    summary: str,
    date: str,
    time: str,
    desc: str,
    end_date: str | None,
    end_time: str | None,
    location: str | None,
    workspace: str | None,
) -> None:
    """Programar un nuevo evento en la agenda (DATE=YYYY-MM-DD, TIME=HH:MM)."""
    payload: dict = {
        "summary": summary,
        "start_date_str": date,
        "start_time_str": time,
        "description": desc,
    }
    if end_date:
        payload["end_date_str"] = end_date
    if end_time:
        payload["end_time_str"] = end_time
    if location:
        payload["location"] = location
    if workspace:
        payload["workspace_id"] = resolve_workspace_id_sync(workspace)

    data = make_sync_request("POST", "/api/events", json_data=payload)
    if data:
        console.print(f"[success]✅ Evento '{summary}' agendado para el {date} a las {time}.[/success]")


@event.command(name="cancel")
@click.argument("event_id", type=int)
def event_cancel(event_id: int) -> None:
    """Cancelar/eliminar un evento por su ID."""
    if click.confirm(f"¿Cancelar el evento #{event_id}?"):
        res = make_sync_request("DELETE", f"/api/events/{event_id}")
        if res is not None:
            console.print(f"[success]✅ Evento #{event_id} cancelado.[/success]")
