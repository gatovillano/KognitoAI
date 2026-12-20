"""Servidor MCP propio de la extensión KogniBoard.

Expone a los agentes con rol las herramientas que pertenecen a la extensión y
que **no** son nativas de KognitoAI: búsqueda semántica de actas, listado y
lectura de actas, revisión de conversaciones pasadas (chats, diálogos entre
agentes y videollamadas), contexto de la empresa y creación de tareas del tablero.

Se ejecuta por stdio (`python -m extensions.kogniboard.backend.mcp_server`) y
recibe el contexto por variables de entorno:

  - ``KOGNITO_ACCOUNT_ID``      cuenta de KognitoAI dueña de la empresa.
  - ``KOGNITO_WORKSPACE_ID``    workspace asociado (opcional).
  - ``KOGNIBOARD_COMPANY_ID``   empresa de KogniBoard cuyas actas se exponen.
"""

import asyncio
import io
import json
import logging
import os
import sys
from typing import Any, Dict, List
from uuid import UUID

# Proteger fd 1 para el transporte JSON-RPC: cualquier print() o log de una
# librería debe ir a stderr y nunca contaminar stdout.
_MCP_STDOUT_FD = os.dup(1)
os.dup2(2, 1)
sys.stdout = sys.stderr
_MCP_STDOUT_STREAM = io.TextIOWrapper(
    os.fdopen(_MCP_STDOUT_FD, "wb", buffering=0),
    encoding="utf-8",
    write_through=True,
)

# Asegurar la raíz de KognitoAI en el path (la extensión vive en extensions/).
ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from mcp.server.lowlevel import Server
from mcp.types import TextContent, Tool
import mcp.server.stdio

from .conversations_store import _get_past_conversation, _list_past_conversations

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - [%(levelname)s] - %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("kogniboard_mcp_server")

ACCOUNT_ID = (
    os.environ.get("KOGNITO_ACCOUNT_ID")
    or os.environ.get("KOGNIBOARD_ACCOUNT_ID")
    or ""
).strip()
WORKSPACE_ID = (os.environ.get("KOGNITO_WORKSPACE_ID") or "").strip() or None
COMPANY_ID = (os.environ.get("KOGNIBOARD_COMPANY_ID") or "").strip()

server = Server("kogniboard")


def _company_uuid() -> UUID:
    if not COMPANY_ID:
        raise ValueError("Falta KOGNIBOARD_COMPANY_ID en el entorno del servidor MCP.")
    return UUID(COMPANY_ID)


def _account_uuid() -> UUID:
    if not ACCOUNT_ID:
        raise ValueError("Falta KOGNITO_ACCOUNT_ID en el entorno del servidor MCP.")
    return UUID(ACCOUNT_ID)


def _text(payload: str) -> List[TextContent]:
    return [TextContent(type="text", text=payload)]


def _json(payload: Any) -> List[TextContent]:
    return _text(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


async def _company_and_agents(db) -> tuple:
    from .models import BoardroomAgent, BoardroomCompany

    company = await db.get(BoardroomCompany, _company_uuid())
    if company is None:
        raise ValueError("No se encontró el equipo de KogniBoard solicitado.")
    from sqlalchemy import select

    agents_stmt = (
        select(BoardroomAgent)
        .where(BoardroomAgent.company_id == company.id)
        .order_by(BoardroomAgent.is_active.desc(), BoardroomAgent.name.asc())
    )
    agents = list((await db.execute(agents_stmt)).scalars().all())
    return company, agents


@server.list_tools()
async def handle_list_tools() -> List[Tool]:
    return [
        Tool(
            name="boardroom_list_actas",
            description=(
                "Lista las actas de reuniones y chats del equipo KogniBoard con su ID, "
                "título, fecha, origen y participantes. Úsala para descubrir qué actas existen."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Máximo de actas a devolver (1-100). Por defecto 50.",
                        "minimum": 1,
                        "maximum": 100,
                    }
                },
            },
        ),
        Tool(
            name="boardroom_search_actas",
            description=(
                "Busca por significado (búsqueda semántica vectorial) en las actas del equipo "
                "KogniBoard y devuelve los fragmentos más relevantes. Úsala para acuerdos previos, "
                "decisiones, presupuestos, plazos, clientes o estrategias tratadas en actas."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Consulta semántica, por ejemplo: 'presupuesto aprobado para marketing'.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Número máximo de resultados (1-10). Por defecto 5.",
                        "minimum": 1,
                        "maximum": 10,
                    },
                },
                "required": ["query"],
            },
        ),
        Tool(
            name="boardroom_get_acta",
            description=(
                "Recupera el contenido COMPLETO y sin truncar de un acta del equipo, "
                "por su ID exacto, prefijo de ID o título."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "identifier": {
                        "type": "string",
                        "description": "ID, prefijo de ID o título del acta.",
                    }
                },
                "required": ["identifier"],
            },
        ),
        Tool(
            name="boardroom_list_conversations",
            description=(
                "Lista conversaciones pasadas del equipo KogniBoard: chats 1 a 1, chats grupales, "
                "diálogos entre agentes, Heartbeat y videollamadas/reuniones, con ID, título, fecha, "
                "participantes y número de mensajes. Úsala para encontrar conversaciones anteriores; "
                "después recupera la transcripción con `boardroom_get_conversation`."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "agent": {
                        "type": "string",
                        "description": "Filtrar por agente: nombre, rol, ID o prefijo de ID del agente.",
                    },
                    "query": {
                        "type": "string",
                        "description": "Filtrar por texto en título, contenido o participantes.",
                    },
                    "source": {
                        "type": "string",
                        "description": "Origen de la conversación.",
                        "enum": ["all", "chat", "meeting"],
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Máximo de conversaciones a devolver (1-100). Por defecto 50.",
                        "minimum": 1,
                        "maximum": 100,
                    },
                },
            },
        ),
        Tool(
            name="boardroom_get_conversation",
            description=(
                "Recupera la transcripción de una conversación pasada del equipo KogniBoard, por su "
                "ID exacto, prefijo de ID o título. Incluye chats (1 a 1, grupales, entre agentes) y "
                "videollamadas/reuniones, con hablante, rol, fecha, contenido y artefactos compartidos. "
                "`offset`/`max_messages` permiten leer conversaciones largas por páginas."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "identifier": {
                        "type": "string",
                        "description": "ID, prefijo de ID o título de la conversación.",
                    },
                    "source": {
                        "type": "string",
                        "description": "Tipo de conversación. Por defecto se buscan ambos.",
                        "enum": ["auto", "chat", "meeting"],
                    },
                    "max_messages": {
                        "type": "integer",
                        "description": "Máximo de mensajes/turnos a devolver (1-1000). Por defecto 200.",
                        "minimum": 1,
                        "maximum": 1000,
                    },
                    "offset": {
                        "type": "integer",
                        "description": "Mensajes/turnos iniciales a omitir (para paginar). Por defecto 0.",
                        "minimum": 0,
                    },
                },
                "required": ["identifier"],
            },
        ),
        Tool(
            name="boardroom_company_context",
            description=(
                "Devuelve el contexto operativo del equipo KogniBoard: misión, contexto "
                "compartido e integrantes con sus roles."
            ),
            inputSchema={"type": "object", "properties": {}},
        ),
        Tool(
            name="boardroom_list_agenda",
            description=(
                "Lista TODAS las tareas y eventos ya agendados en el calendario de TODOS los "
                "workspaces accesibles de la cuenta (no solo el workspace de este equipo), con "
                "fecha/hora local, workspace, ID y título. ÚSALA SIEMPRE antes de crear o mover "
                "cualquier tarea o evento para evitar superposiciones entre workspaces/equipos."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "start_date": {
                        "type": "string",
                        "description": "Fecha inicial en formato YYYY-MM-DD (por defecto hoy en la zona horaria del usuario).",
                    },
                    "end_date": {
                        "type": "string",
                        "description": "Fecha final inclusive en formato YYYY-MM-DD (opcional).",
                    },
                    "days": {
                        "type": "integer",
                        "description": "Número de días a mostrar desde start_date si no se indica end_date (1-60). Por defecto 7.",
                        "minimum": 1,
                        "maximum": 60,
                    },
                },
            },
        ),
        Tool(
            name="boardroom_find_free_slots",
            description=(
                "Devuelve huecos libres en horario laboral sin solaparse con ninguna tarea ni evento "
                "de TODOS los workspaces accesibles. Úsala antes de agendar una tarea o evento para "
                "elegir un horario válido."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "start_date": {
                        "type": "string",
                        "description": "Fecha inicial YYYY-MM-DD (por defecto hoy).",
                    },
                    "days": {
                        "type": "integer",
                        "description": "Número de días a revisar (1-60). Por defecto 7.",
                        "minimum": 1,
                        "maximum": 60,
                    },
                    "duration_minutes": {
                        "type": "integer",
                        "description": "Duración del hueco en minutos (5-720). Por defecto 60.",
                        "minimum": 5,
                        "maximum": 720,
                    },
                    "work_start_hour": {
                        "type": "integer",
                        "description": "Hora laboral de inicio (0-23). Por defecto 9.",
                        "minimum": 0,
                        "maximum": 23,
                    },
                    "work_end_hour": {
                        "type": "integer",
                        "description": "Hora laboral de fin (1-24). Por defecto 18.",
                        "minimum": 1,
                        "maximum": 24,
                    },
                },
            },
        ),
        Tool(
            name="boardroom_create_task",
            description=(
                "Crea una tarea accionable en el tablero del equipo y la asigna al agente "
                "indicado. La tarea quedará disponible para el Heartbeat Autónomo. Antes de usarla "
                "consulta `boardroom_list_agenda`/`boardroom_find_free_slots`. El sistema comprueba "
                "la agenda de TODOS los workspaces: si solo das `due_date`, asigna automáticamente "
                "un hueco libre sin superposiciones; si indicas `start_time`/`end_time` exactos y "
                "se solapan, rechaza la creación y devuelve conflictos y huecos sugeridos."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "assignee": {
                        "type": "string",
                        "description": "Nombre del agente responsable (debe existir en el equipo).",
                    },
                    "description": {
                        "type": "string",
                        "description": "Descripción concreta y accionable de la tarea.",
                    },
                    "due_date": {
                        "type": "string",
                        "description": "Fecha objetivo en formato YYYY-MM-DD (opcional).",
                    },
                    "start_time": {
                        "type": "string",
                        "description": "Hora/datetime de inicio exacto (HH:MM o ISO YYYY-MM-DD HH:MM). Opcional: si se omite, se asigna un hueco libre.",
                    },
                    "end_time": {
                        "type": "string",
                        "description": "Hora/datetime de fin exacto (HH:MM o ISO YYYY-MM-DD HH:MM). Opcional: si se omite se usa duration_minutes.",
                    },
                    "duration_minutes": {
                        "type": "integer",
                        "description": "Duración de la tarea en minutos (5-720). Por defecto 60.",
                        "minimum": 5,
                        "maximum": 720,
                    },
                },
                "required": ["assignee", "description"],
            },
        ),
    ]


@server.call_tool()
async def handle_call_tool(name: str, arguments: Dict[str, Any]) -> List[TextContent]:
    arguments = arguments or {}

    if name == "boardroom_list_actas":
        from core.database import SessionLocal
        from .actas_store import list_company_actas

        limit = int(arguments.get("limit") or 50)
        async with SessionLocal() as db:
            actas = await list_company_actas(db, _company_uuid(), limit=limit, include_full=False)
        if not actas:
            return _text("No hay actas registradas todavía para este equipo.")
        lines = ["### Actas del equipo"]
        for a in actas:
            src = "Chat 1 a 1" if a.get("source_type") == "chat" else "Videollamada"
            participants = ", ".join(a.get("participants") or [])
            suffix = f" | Participantes: {participants}" if participants else ""
            lines.append(f"- ID: `{a['id']}` | **{a['title']}** ({(a.get('created_at') or '')[:10]} · {src}{suffix})")
        return _text("\n".join(lines))

    if name == "boardroom_search_actas":
        from core.database import SessionLocal
        from .actas_store import search_company_actas

        query = str(arguments.get("query") or "").strip()
        if not query:
            return _text("Debes indicar una consulta semántica.")
        limit = int(arguments.get("limit") or 5)
        async with SessionLocal() as db:
            company, _agents = await _company_and_agents(db)
            hits = await search_company_actas(
                db,
                _company_uuid(),
                _account_uuid(),
                query=query,
                limit=limit,
                workspace_id=company.workspace_id,
            )
        if not hits:
            return _text(f"No se encontraron coincidencias en actas para: '{query}'.")
        lines = [f"### Resultados de búsqueda semántica en actas para: '{query}'"]
        for h in hits:
            src = "Chat 1 a 1" if h.get("source_type") == "chat" else "Videollamada"
            lines.append(
                f"- **[{h['acta_id']}] {h['title']}** "
                f"({(h.get('created_at') or '')[:10]} · {src} · relevancia {h.get('score')})\n"
                f"  Fragmento: {h.get('matched_excerpt', '')}"
            )
        return _text("\n".join(lines))

    if name == "boardroom_get_acta":
        from core.database import SessionLocal
        from .actas_store import get_company_acta_full

        identifier = str(arguments.get("identifier") or "").strip()
        if not identifier:
            return _text("Debes indicar el ID o título del acta.")
        async with SessionLocal() as db:
            acta = await get_company_acta_full(db, _company_uuid(), identifier=identifier)
        if not acta:
            return _text(
                f"No se encontró ningún acta con '{identifier}'. "
                "Puedes usar `boardroom_list_actas` para ver los títulos exactos."
            )
        src = "Chat 1 a 1" if acta.get("source_type") == "chat" else "Videollamada"
        created = (acta.get("created_at") or "")[:10]
        return _text(
            f"### ACTA COMPLETA — {acta['title']} "
            f"(ID: `{acta['id']}` · {created} · {src})\n\n{acta['summary_markdown']}"
        )

    if name == "boardroom_list_conversations":
        from core.database import SessionLocal

        agent = str(arguments.get("agent") or "").strip()
        query = str(arguments.get("query") or "").strip()
        source = str(arguments.get("source") or "all").strip().lower() or "all"
        try:
            limit = int(arguments.get("limit") or 50)
        except (TypeError, ValueError):
            limit = 50
        limit = max(1, min(limit, 100))

        async with SessionLocal() as db:
            company, _agents = await _company_and_agents(db)
            conversations = await _list_past_conversations(
                db,
                company.id,
                _account_uuid(),
                agent=agent,
                query=query,
                source=source,
                limit=limit,
            )
        if not conversations:
            detail = ""
            if agent:
                detail += f" con el agente '{agent}'"
            if query:
                detail += f" sobre '{query}'"
            if source != "all":
                detail += f" (origen: {source})"
            return _text(f"No se encontraron conversaciones pasadas{detail}.")
        lines = ["### Conversaciones pasadas del equipo"]
        for c in conversations:
            src = "Videollamada" if c.get("source") == "meeting" else "Chat"
            kind = c.get("kind") or ""
            created = (c.get("created_at") or "")[:10]
            updated = (c.get("updated_at") or "")[:10]
            participants = ", ".join(c.get("participants") or [])
            count = c.get("message_count") or 0
            suffix = f" | Participantes: {participants}" if participants else ""
            date_txt = created or updated
            extra = f" · {kind}" if kind else ""
            lines.append(
                f"- ID: `{c['id']}` | **{c['title']}** "
                f"({date_txt} · {src}{extra} · {count} mensaje(s){suffix})"
            )
        lines.append("")
        lines.append(
            "Usa `boardroom_get_conversation` con el ID (o título) para ver la transcripción."
        )
        return _text("\n".join(lines))

    if name == "boardroom_get_conversation":
        from core.database import SessionLocal

        identifier = str(arguments.get("identifier") or "").strip()
        if not identifier:
            return _text("Debes indicar el ID o título de la conversación.")
        source = str(arguments.get("source") or "auto").strip().lower() or "auto"
        try:
            max_messages = int(arguments.get("max_messages") or 200)
        except (TypeError, ValueError):
            max_messages = 200
        try:
            offset = int(arguments.get("offset") or 0)
        except (TypeError, ValueError):
            offset = 0

        async with SessionLocal() as db:
            company, _agents = await _company_and_agents(db)
            transcript = await _get_past_conversation(
                db,
                company.id,
                _account_uuid(),
                identifier,
                source=source,
                max_messages=max_messages,
                offset=offset,
            )
        if not transcript:
            return _text(
                f"No se encontró ninguna conversación con '{identifier}'. "
                "Puedes usar `boardroom_list_conversations` para ver los títulos e IDs exactos."
            )
        return _text(transcript)

    if name == "boardroom_company_context":
        from core.database import SessionLocal

        async with SessionLocal() as db:
            company, agents = await _company_and_agents(db)
        team = "\n".join(
            f"- {a.name} — {a.role_title} ({a.department or 'General'})"
            f"{'' if a.is_active else ' [inactivo]'}"
            for a in agents
        )
        return _text(
            f"### {company.name}\n"
            f"**Misión:** {company.mission or 'No especificada'}\n"
            f"**Contexto operativo:** {company.context_summary or 'Sin notas adicionales'}\n\n"
            f"**Equipo:**\n{team or 'Sin agentes registrados.'}"
        )

    if name == "boardroom_list_agenda":
        from datetime import datetime, timedelta, timezone

        from core.database import SessionLocal
        from core.schedule_guard import (
            day_bounds_utc,
            format_items_lines,
            get_account_timezone,
            get_scheduled_items,
            get_tz,
            parse_date_value,
        )

        async with SessionLocal() as db:
            account_id = str(_account_uuid())
            tz_name = await get_account_timezone(db, account_id)
            local_tz = get_tz(tz_name)
            today_local = datetime.now(timezone.utc).astimezone(local_tz).date()
            start_raw = str(arguments.get("start_date") or "").strip()
            end_raw = str(arguments.get("end_date") or "").strip()
            start_day = (
                parse_date_value(start_raw, tz_name=tz_name) if start_raw else today_local
            )
            if start_day is None:
                return _text(
                    f"No entendí la fecha inicial '{start_raw}'. Usa formato YYYY-MM-DD."
                )
            if end_raw:
                end_day = parse_date_value(end_raw, tz_name=tz_name)
                if end_day is None:
                    return _text(
                        f"No entendí la fecha final '{end_raw}'. Usa formato YYYY-MM-DD."
                    )
            else:
                try:
                    days = int(arguments.get("days") or 7)
                except (TypeError, ValueError):
                    days = 7
                days = max(1, min(days, 60))
                end_day = start_day + timedelta(days=days - 1)
            if end_day < start_day:
                return _text("La fecha final no puede ser anterior a la fecha inicial.")
            start_utc, _ = day_bounds_utc(start_day, tz_name)
            _, end_utc = day_bounds_utc(end_day, tz_name)
            items = await get_scheduled_items(
                db,
                account_id,
                start_utc,
                end_utc,
                include_all_workspaces=True,
            )
        if not items:
            return _text(
                f"No hay tareas ni eventos agendados del {start_day.isoformat()} al "
                f"{end_day.isoformat()} en ningún workspace accesible ({tz_name})."
            )
        lines = format_items_lines(items, tz_name)
        return _text(
            "### Agenda ocupada (TODOS los workspaces)\n"
            f"Rango: {start_day.isoformat()} → {end_day.isoformat()} | Zona horaria: {tz_name}\n"
            + "\n".join(lines)
            + "\n\nNo agendes ninguna tarea o evento que se solape con estos bloques."
        )

    if name == "boardroom_find_free_slots":
        from datetime import datetime, timezone

        from core.database import SessionLocal
        from core.schedule_guard import (
            find_free_slots,
            format_slots_lines,
            get_account_timezone,
            get_tz,
            parse_date_value,
        )

        async with SessionLocal() as db:
            account_id = str(_account_uuid())
            tz_name = await get_account_timezone(db, account_id)
            local_tz = get_tz(tz_name)
            today_local = datetime.now(timezone.utc).astimezone(local_tz).date()
            start_raw = str(arguments.get("start_date") or "").strip()
            start_day = (
                parse_date_value(start_raw, tz_name=tz_name) if start_raw else today_local
            )
            if start_day is None:
                return _text(
                    f"No entendí la fecha inicial '{start_raw}'. Usa formato YYYY-MM-DD."
                )
            try:
                days = int(arguments.get("days") or 7)
            except (TypeError, ValueError):
                days = 7
            try:
                duration = int(arguments.get("duration_minutes") or 60)
            except (TypeError, ValueError):
                duration = 60
            try:
                work_start = int(arguments.get("work_start_hour") or 9)
            except (TypeError, ValueError):
                work_start = 9
            try:
                work_end = int(arguments.get("work_end_hour") or 18)
            except (TypeError, ValueError):
                work_end = 18
            slots = await find_free_slots(
                db,
                account_id,
                start_day,
                days=max(1, min(days, 60)),
                duration_minutes=max(5, min(duration, 720)),
                work_start_hour=max(0, min(work_start, 23)),
                work_end_hour=max(1, min(work_end, 24)),
                tz_name=tz_name,
                include_all_workspaces=True,
                max_slots=20,
                not_before=datetime.now(timezone.utc),
            )
        if not slots:
            return _text(
                f"No hay huecos libres de {duration} min en los próximos {days} días "
                f"en ningún workspace accesible ({tz_name})."
            )
        lines = format_slots_lines(slots)
        return _text(
            "### Huecos libres (TODOS los workspaces)\n"
            f"Zona horaria: {tz_name} | Duración: {duration} min\n"
            + "\n".join(lines)
            + "\n\nUsa uno de estos huecos para agendar; está prohibido superponer tareas o eventos."
        )

    if name == "boardroom_create_task":
        from core.database import SessionLocal
        from core.schedule_guard import ScheduleConflictError

        assignee = str(arguments.get("assignee") or "").strip()
        description = str(arguments.get("description") or "").strip()
        due_date = str(arguments.get("due_date") or "").strip() or None
        start_time = str(arguments.get("start_time") or "").strip() or None
        end_time = str(arguments.get("end_time") or "").strip() or None
        raw_duration = arguments.get("duration_minutes")
        try:
            duration_minutes = int(raw_duration) if raw_duration is not None else None
        except (TypeError, ValueError):
            duration_minutes = None
        if not description:
            return _text("La descripción de la tarea no puede estar vacía.")

        async with SessionLocal() as db:
            company, agents = await _company_and_agents(db)
            target = None
            if assignee:
                target = next(
                    (a for a in agents if a.name.lower() == assignee.lower()),
                    None,
                )
                if target is None:
                    target = next(
                        (a for a in agents if assignee.lower() in a.name.lower()),
                        None,
                    )
            from .orchestrator import assign_boardroom_task

            try:
                created = await assign_boardroom_task(
                    db=db,
                    account_id=str(_account_uuid()),
                    company=company,
                    target_agent=target,
                    description=description,
                    due_date_str=due_date,
                    assigned_by="MCP KogniBoard",
                    meeting_id=None,
                    fallback_offset_days=1,
                    start_time_str=start_time,
                    end_time_str=end_time,
                    duration_minutes=duration_minutes,
                )
            except ScheduleConflictError as exc:
                return _text(str(exc))
            except ValueError as exc:
                return _text(f"❌ {exc}")
        return _json(created)

    raise ValueError(f"Herramienta desconocida: {name}")


async def main():
    import anyio

    logger.info(
        "Iniciando servidor MCP KogniBoard (empresa=%s, cuenta=%s)...",
        COMPANY_ID or "-",
        ACCOUNT_ID or "-",
    )
    mcp_stdout = anyio.wrap_file(_MCP_STDOUT_STREAM)
    async with mcp.server.stdio.stdio_server(stdout=mcp_stdout) as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
