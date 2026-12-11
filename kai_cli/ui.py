"""Componentes de interfaz de usuario (Rich + PromptToolkit) para Kognito CLI."""

from datetime import datetime
from typing import Any, Dict, List, Optional, Union

from prompt_toolkit import PromptSession
from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.styles import Style as PromptStyle
from rich.box import DOUBLE_EDGE, HEAVY, ROUNDED
from rich.console import Console, Group, RenderableType
from rich.markdown import Markdown
from rich.padding import Padding
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

from kai_cli.config import is_dangerous_command

KOGNITO_THEME = Theme({
    "info": "bold cyan",
    "warning": "bold yellow",
    "error": "bold red",
    "success": "bold green",
    "kai": "bold magenta",
    "user": "bold dodger_blue1",
    "cmd": "bold spring_green3",
    "system": "dim white",
    "timestamp": "dim grey62",
    "border.kai": "magenta",
    "border.user": "dodger_blue1",
    "border.confirm": "bright_yellow",
    "tool": "italic yellow",
    "metacmd": "bold underline cyan",
    "reasoning": "dim italic cyan",
})

console = Console(theme=KOGNITO_THEME)

pt_style = PromptStyle.from_dict({
    "prompt": "bold #1e90ff",
    "command": "italic #32cd32",
    "bottom-toolbar": "bg:#1f2430 #d0d7de",
    "completion-menu.completion": "bg:#1f2430 #d0d7de",
    "completion-menu.completion.current": "bg:#a855f7 #ffffff bold",
    "completion-menu.meta.completion": "bg:#161b22 #8b949e",
    "completion-menu.meta.completion.current": "bg:#7e22ce #ffffff",
})


def print_banner() -> None:
    try:
        from utils.ascii_logo import get_kognito_logo

        console.print(get_kognito_logo())
    except ImportError:
        console.print(
            Panel(
                "[bold magenta]🧠 KOGNITO AI[/bold magenta]\n[dim]Terminal Interface v2.0 • PTY & Streaming[/dim]",
                border_style="magenta",
                box=DOUBLE_EDGE,
            )
        )


def format_datetime(dt_str: Optional[str]) -> str:
    if not dt_str:
        return "-"
    try:
        dt = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
        return dt.strftime("%d %b %Y, %H:%M")
    except Exception:
        return dt_str.split("T")[0] if "T" in dt_str else dt_str


def create_message_panel(
    content: str,
    sender: str = "kai",
    current_tool: Optional[str] = None,
    timestamp_str: Optional[str] = None,
) -> Union[Panel, Padding]:
    timestamp = timestamp_str or datetime.now().strftime("%H:%M")
    if sender in ("kai", "ai", "assistant"):
        tool_info = f" [tool]({current_tool})[/tool]" if current_tool else ""
        title = f"[kai]🤖 KAI[/kai]{tool_info} [timestamp]{timestamp}[/timestamp]"
        renderable = Markdown(content or "...")
        panel = Panel(renderable, title=title, title_align="left", border_style="magenta", box=ROUNDED, padding=(1, 3))
        return Padding(panel, (0, 4, 0, 1))

    if sender in ("user", "human"):
        title = f"[user]👤 TÚ[/user] [timestamp]{timestamp}[/timestamp]"
        renderable = Text(content)
        panel = Panel(renderable, title=title, title_align="right", border_style="dodger_blue1", box=ROUNDED, padding=(0, 2))
        return Padding(panel, (0, 1, 0, 6))

    title = "[system]⚙️ SISTEMA[/system]"
    renderable = Text(content, style="dim")
    return Panel(renderable, title=title, title_align="left", border_style="white", box=ROUNDED, padding=(0, 2))


def create_reasoning_panel(reasoning_text: str, active: bool = True) -> Padding:
    """Renderiza el bloque de pensamiento/razonamiento del agente."""
    trimmed = reasoning_text.strip()
    if len(trimmed) > 900 and active:
        trimmed = "…\n" + trimmed[-900:]
    badge = "💭 Pensando..." if active else "💭 Razonamiento"
    panel = Panel(
        Text(trimmed or "...", style="dim cyan"),
        title=f"[reasoning]{badge}[/reasoning]",
        title_align="left",
        border_style="cyan",
        box=ROUNDED,
        padding=(0, 2),
    )
    return Padding(panel, (0, 4, 0, 1))


def create_pty_panel(
    output_text: str,
    command: Optional[str] = None,
    session_id: Optional[str] = None,
    active: bool = True,
    max_lines: int = 18,
) -> Padding:
    """Renderiza una terminal PTY embebida en tiempo real (estilo ChatMessage.tsx)."""
    lines = output_text.splitlines() if output_text else []
    if len(lines) > max_lines:
        visible = "\n".join(lines[-max_lines:])
        truncated_hint = f"[dim](+{len(lines) - max_lines} líneas anteriores)[/dim]\n"
    else:
        visible = "\n".join(lines)
        truncated_hint = ""

    cmd_label = f" [cmd]{command[:70]}[/cmd]" if command else ""
    state_label = "[bold green]● LIVE[/bold green]" if active else "[dim]■ FINALIZADA[/dim]"
    sid_label = f" [dim]#{session_id[:6]}[/dim]" if session_id else ""
    title = f"💻 [bold white]Terminal PTY[/bold white]{cmd_label}{sid_label} {state_label}"

    body = Text.from_markup(truncated_hint) + Text(visible or ("Esperando salida del PTY..." if active else "(sin salida)"))
    panel = Panel(
        body,
        title=title,
        title_align="left",
        border_style="bright_green" if active else "grey50",
        box=ROUNDED,
        padding=(0, 2),
    )
    return Padding(panel, (0, 4, 0, 1))


def create_tool_timeline(tools: List[Dict[str, str]]) -> Optional[Padding]:
    """Muestra un resumen compacto de las herramientas ejecutadas en el turno."""
    if not tools:
        return None
    parts: List[str] = []
    for item in tools:
        name = item.get("name", "tool")
        status = item.get("status", "done")
        if status == "running":
            parts.append(f"[bold yellow]⏳ {name}[/bold yellow]")
        else:
            parts.append(f"[green]✓ {name}[/green]")
    return Padding(Text.from_markup("  ".join(parts)), (0, 2, 0, 2))


async def confirm_action(session: PromptSession, command: str, explanation: str = "") -> bool:
    is_danger = is_dangerous_command(command)
    title = (
        "🚨 [bold red]¡ALERTA DE ELIMINACIÓN![/bold red]"
        if is_danger
        else "⚠️ [bold yellow]CONFIRMACIÓN REQUERIDA[/bold yellow]"
    )
    content = Group(
        Text("Acción solicitada:", style="bold white"),
        Panel(f"[cmd]{command}[/cmd]", border_style="spring_green3", box=ROUNDED),
        Text(f"\nExplicación: {explanation}" if explanation else "", style="italic grey70"),
    )
    console.print()
    console.print(
        Panel(
            content,
            title=title,
            border_style="red" if is_danger else "bright_yellow",
            box=HEAVY,
            padding=(1, 2),
        )
    )
    while True:
        answer = await session.prompt_async(HTML("<b>¿Confirmar ejecución? (s/n): </b>"), style=pt_style)
        normalized = answer.lower().strip()
        if normalized in ("s", "si", "sí", "y", "yes"):
            return True
        if normalized in ("n", "no"):
            return False


# --- RENDERIZADORES COMPARTIDOS DE TABLAS ---

def render_workspaces_table(workspaces: List[Dict[str, Any]], active_id: Optional[str] = None) -> RenderableType:
    if not workspaces:
        return "[warning]No se encontraron espacios de trabajo.[/warning]"
    table = Table(title="🏢 Espacios de Trabajo", box=ROUNDED, header_style="bold magenta")
    table.add_column("ID", style="dim", width=10)
    table.add_column("Nombre", style="bold white")
    table.add_column("Rol", style="cyan")
    table.add_column("Color", style="dim")
    for ws in workspaces:
        marker = " [bold green]●[/bold green]" if active_id and ws["id"] == active_id else ""
        table.add_row(ws["id"][:8], f"{ws['name']}{marker}", ws.get("role", "owner"), ws.get("color", "-"))
    return table


def render_threads_table(threads: List[Dict[str, Any]], active_id: Optional[str] = None) -> RenderableType:
    if not threads:
        return "[warning]No se encontraron hilos de conversación.[/warning]"
    table = Table(title="💬 Historial de Conversaciones", box=ROUNDED, header_style="bold cyan")
    table.add_column("ID", style="dim", width=10)
    table.add_column("Título", style="bold white")
    table.add_column("Fijado", justify="center")
    table.add_column("Actualizado", style="dim")
    for t in threads:
        marker = " [bold green]●[/bold green]" if active_id and t["id"] == active_id else ""
        pin = "📌" if t.get("isPinned") else "-"
        table.add_row(
            t["id"][:8],
            f"{t.get('title') or 'Sin título'}{marker}",
            pin,
            format_datetime(t.get("updatedAt") or t.get("createdAt")),
        )
    return table


def render_notes_table(notes: List[Dict[str, Any]]) -> RenderableType:
    if not notes:
        return "[warning]No se encontraron notas.[/warning]"
    table = Table(title="📝 Notas", box=ROUNDED, header_style="bold green")
    table.add_column("ID", style="cyan", justify="right")
    table.add_column("Título", style="bold white")
    table.add_column("Categoría", style="magenta")
    table.add_column("Fav", justify="center")
    table.add_column("Actualizado", style="dim")
    for n in notes:
        star = "⭐" if n.get("is_starred") else "-"
        table.add_row(
            str(n["id"]),
            n.get("title") or "Sin título",
            n.get("category") or "-",
            star,
            format_datetime(n.get("updated_at") or n.get("created_at")),
        )
    return table


def render_tasks_table(tasks: List[Dict[str, Any]]) -> RenderableType:
    if not tasks:
        return "[warning]No se encontraron tareas.[/warning]"
    table = Table(title="✅ Tareas", box=ROUNDED, header_style="bold yellow")
    table.add_column("ID", style="dim", width=10)
    table.add_column("Estado", justify="center")
    table.add_column("Descripción", style="bold white")
    table.add_column("Vencimiento", style="dim")
    for t in tasks:
        is_done = t.get("is_completed", False)
        status_str = "[green]✔ Hecho[/green]" if is_done else f"[yellow]○ {t.get('status', 'Pendiente')}[/yellow]"
        desc = t.get("description", "-")
        if len(desc) > 65:
            desc = desc[:62] + "..."
        table.add_row(str(t["id"])[:8], status_str, desc, format_datetime(t.get("end_date")))
    return table


def render_events_table(events: List[Dict[str, Any]]) -> RenderableType:
    if not events:
        return "[warning]No hay eventos programados.[/warning]"
    table = Table(title="📅 Agenda", box=ROUNDED, header_style="bold cyan")
    table.add_column("ID", style="dim", justify="right")
    table.add_column("Evento", style="bold white")
    table.add_column("Inicio", style="green")
    table.add_column("Ubicación", style="dim")
    for e in events:
        table.add_row(
            str(e["id"]),
            e.get("summary", "-"),
            format_datetime(e.get("start_time")),
            e.get("location") or "-",
        )
    return table


def render_memories_table(memories: List[Dict[str, Any]]) -> RenderableType:
    if not memories:
        return "[warning]No se encontraron memorias guardadas.[/warning]"
    table = Table(title="🧠 Memorias en tu Exocerebro", box=ROUNDED, header_style="bold magenta")
    table.add_column("ID", style="dim", width=10)
    table.add_column("Título / Tema", style="bold white")
    table.add_column("Tipo", style="cyan")
    table.add_column("Contenido", style="dim")
    for m in memories:
        content = m.get("content", "")
        if len(content) > 60:
            content = content[:57] + "..."
        table.add_row(str(m.get("id", ""))[:8], m.get("title") or "-", m.get("type") or "general", content)
    return table


def render_kb_documents_table(
    docs: List[Dict[str, Any]],
    attached_ids: Optional[set[str]] = None,
) -> RenderableType:
    if not docs:
        return "[warning]No se encontraron documentos en la Base de Conocimientos.[/warning]"
    table = Table(title="📚 Base de Conocimientos (KB)", box=ROUNDED, header_style="bold cyan")
    table.add_column("ID", style="dim", width=10)
    table.add_column("Archivo", style="bold white")
    table.add_column("Título", style="white")
    table.add_column("Colección / Topic", style="magenta")
    for d in docs:
        doc_id = str(d.get("id") or d.get("document_id") or "")
        file_name = str(d.get("file_name") or d.get("name") or "-")
        title = str(d.get("title") or "-")
        if title == file_name:
            title = "-"
        marker = " [bold green]📎[/bold green]" if attached_ids and doc_id in attached_ids else ""
        table.add_row(doc_id[:8] if doc_id else "-", f"{file_name}{marker}", title, d.get("topic") or "-")
    return table


def render_cloud_documents_table(
    docs: List[Dict[str, Any]],
    attached_ids: Optional[set[str]] = None,
) -> RenderableType:
    if not docs:
        return "[warning]No se encontraron archivos en la Nube OnlyOffice.[/warning]"
    table = Table(title="☁️ Nube OnlyOffice", box=ROUNDED, header_style="bold dodger_blue1")
    table.add_column("ID", style="dim", width=10)
    table.add_column("Archivo", style="bold white")
    table.add_column("Tipo", style="cyan", width=8)
    table.add_column("Workspace", style="magenta")
    table.add_column("Actualizado", style="dim")
    for d in docs:
        doc_id = str(d.get("id") or "")
        fname = str(d.get("file_name") or d.get("filename") or d.get("name") or "-")
        ext = str(d.get("extension") or (fname.rsplit(".", 1)[-1] if "." in fname else "-"))
        marker = " [bold green]📎[/bold green]" if attached_ids and doc_id in attached_ids else ""
        table.add_row(
            doc_id[:8] if doc_id else "-",
            f"{fname}{marker}",
            ext,
            d.get("workspace_name") or "-",
            format_datetime(d.get("updated_at")),
        )
    return table


def render_attachments_table(items: List[Dict[str, Any]]) -> RenderableType:
    if not items:
        return "[system]No hay archivos adjuntos en la sesión actual. Usa '/attach kb <archivo>' o '/attach cloud <archivo>'.[/system]"
    table = Table(title="📎 Contexto Adjunto en la Sesión", box=ROUNDED, header_style="bold green")
    table.add_column("#", style="cyan", justify="right", width=4)
    table.add_column("Origen", style="bold")
    table.add_column("Archivo", style="bold white")
    table.add_column("ID", style="dim", width=10)
    for idx, item in enumerate(items, start=1):
        source = item.get("source", "kb")
        badge = "[dodger_blue1]☁️ OnlyOffice[/dodger_blue1]" if source == "cloud" else "[cyan]📄 KB[/cyan]"
        fname = str(item.get("file_name") or item.get("name") or "-")
        table.add_row(str(idx), badge, fname, str(item.get("id") or "")[:8])
    return table
