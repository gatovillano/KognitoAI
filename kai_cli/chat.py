"""Modo chat interactivo, modo one-shot (`ask`), autocompletado y streaming WS + PTY."""

import asyncio
import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import websockets
from prompt_toolkit import PromptSession
from prompt_toolkit.completion import CompleteEvent, Completer, Completion
from prompt_toolkit.document import Document
from prompt_toolkit.history import FileHistory
from prompt_toolkit.formatted_text import HTML
from rich.box import ROUNDED
from rich.console import Group, RenderableType
from rich.live import Live
from rich.panel import Panel
from rich.spinner import Spinner
from rich.status import Status

from kai_cli.attachments import (
    RemoteFileCatalog,
    format_attachment_badge,
    format_mention_token,
    is_remote_mention_token,
    merge_attachments,
    normalize_source,
    to_rag_context_item,
)
from kai_cli.client import APIError, AsyncKognitoClient
from kai_cli.config import HISTORY_FILE, get_account_id, get_api_url, get_token, is_dangerous_command, load_config, update_config
from kai_cli.pty_terminal import PtySessionWatcher, run_interactive_terminal
from kai_cli.ui import (
    confirm_action,
    console,
    create_message_panel,
    create_pty_panel,
    create_reasoning_panel,
    create_tool_timeline,
    format_datetime,
    print_banner,
    pt_style,
    render_attachments_table,
    render_cloud_documents_table,
    render_events_table,
    render_kb_documents_table,
    render_memories_table,
    render_notes_table,
    render_tasks_table,
    render_threads_table,
    render_workspaces_table,
)

try:
    from core.command_executor import CommandExecutor
except ImportError:
    class CommandExecutor:  # type: ignore[no-redef]
        def execute(self, command: str, **kwargs: Any):
            yield "Error: No se pudo importar CommandExecutor de core."


SLASH_COMMANDS: Dict[str, str] = {
    "/help": "Muestra la guía de comandos",
    "/clear": "Limpia la pantalla y refresca el banner",
    "/exit": "Cierra la sesión de chat",
    "/terminal": "Abre una terminal PTY remota interactiva",
    "/reasoning": "Activa/desactiva el panel de razonamiento (on/off)",
    "/history": "Muestra los últimos mensajes del hilo (/history [N])",
    "/export": "Exporta el hilo actual a Markdown (/export [archivo.md])",
    "/ws": "Lista o cambia de workspace (/ws [nombre|create|delete])",
    "/workspace": "Gestiona workspaces (list|create|delete)",
    "/threads": "Lista tus últimos hilos de conversación",
    "/thread": "Gestiona hilos (/thread <id>|create|delete)",
    "/notes": "Lista las notas del workspace activo",
    "/note": "Gestiona notas (list|create|show <id>|delete <id>)",
    "/tasks": "Lista las tareas del workspace activo",
    "/task": "Gestiona tareas (list|create|complete <id>|delete <id>)",
    "/events": "Lista los eventos de agenda",
    "/event": "Gestiona eventos (list|create|cancel <id>)",
    "/memories": "Lista las memorias en tu exocerebro",
    "/memory": "Gestiona memorias (list|add|delete <id>)",
    "/files": "Lista archivos de KB y Nube OnlyOffice (/files [kb|cloud|refresh])",
    "/kb": "Lista o busca documentos de la Base de Conocimientos (/kb [filtro])",
    "/cloud": "Lista o busca archivos de la Nube OnlyOffice (/cloud [filtro])",
    "/attach": "Adjunta archivos de KB o OnlyOffice a la sesión (/attach [kb|cloud] <archivo>|clear)",
    "/detach": "Quita archivos adjuntos de la sesión (/detach <#|nombre|id|all>)",
}

SUBCOMMAND_HINTS: Dict[str, List[str]] = {
    "ws": ["list", "create", "delete", "global"],
    "workspace": ["list", "create", "delete", "global"],
    "thread": ["list", "create", "delete"],
    "note": ["list", "create", "show", "delete"],
    "notes": ["list", "create", "show", "delete"],
    "task": ["list", "create", "complete", "delete"],
    "tasks": ["list", "create", "complete", "delete"],
    "event": ["list", "create", "cancel"],
    "events": ["list", "create", "cancel"],
    "memory": ["list", "add", "create", "delete"],
    "memories": ["list", "add", "create", "delete"],
    "reasoning": ["on", "off"],
    "files": ["kb", "cloud", "refresh"],
    "attach": ["kb", "cloud", "clear", "refresh"],
    "detach": ["all"],
}

MAX_ATTACHED_FILE_BYTES = 64 * 1024
_FILE_MENTION_RE = re.compile(r"(?<!\S)@([A-Za-z0-9_./~-]+)")
_REMOTE_COMPLETION_RE = re.compile(
    r'(?<!\S)@(kb|cloud|oo):(?:"([^"]*)|\'([^\']*)|([^\s]*))$',
    re.IGNORECASE,
)


class KaiCompleter(Completer):
    """Autocompletado para metacomandos `/`, rutas locales `@archivo` y remotos `@kb:` / `@cloud:`."""

    def __init__(
        self,
        catalog: Optional[RemoteFileCatalog] = None,
        state: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.catalog = catalog
        self.state = state

    def _yield_remote_completions(
        self,
        source: str,
        query: str,
        start_position: int,
        as_mention: bool = True,
    ) -> Iterable[Completion]:
        if not self.catalog:
            return
        items = self.catalog.search(query, source=source)
        for item in items[:25]:
            if as_mention:
                completion_text = format_mention_token(item)
            else:
                fname = item.get("file_name") or item.get("name") or ""
                completion_text = f'"{fname}"' if any(ch.isspace() for ch in fname) else fname

            if source == "cloud":
                ext = item.get("extension") or ""
                ws_name = item.get("workspace_name") or ""
                meta_parts = ["☁️ OnlyOffice"]
                if ext:
                    meta_parts.append(f".{ext}")
                if ws_name:
                    meta_parts.append(ws_name)
                meta = " • ".join(meta_parts)
            else:
                topic = item.get("topic") or "General"
                meta = f"📚 KB • {topic}"

            yield Completion(completion_text, start_position=start_position, display_meta=meta)

    def get_completions(self, document: Document, complete_event: CompleteEvent) -> Iterable[Completion]:
        text = document.text_before_cursor

        # Autocompletado de metacomandos `/` al inicio de la línea
        if text.startswith("/"):
            parts = text.split(" ")
            if len(parts) == 1:
                prefix = parts[0].lower()
                for cmd, desc in SLASH_COMMANDS.items():
                    if cmd.startswith(prefix):
                        yield Completion(cmd, start_position=-len(prefix), display_meta=desc)
                return

            base_cmd = parts[0][1:].lower()
            if len(parts) == 2:
                sub_prefix = parts[1].lower()
                for sub in SUBCOMMAND_HINTS.get(base_cmd, []):
                    if sub.startswith(sub_prefix):
                        yield Completion(sub, start_position=-len(sub_prefix))
                if base_cmd == "detach" and self.state:
                    for idx, item in enumerate(self.state.get("attached_context", []), start=1):
                        fname = str(item.get("file_name") or item.get("name") or "")
                        if sub_prefix in fname.lower() or str(idx).startswith(sub_prefix):
                            yield Completion(
                                str(idx),
                                start_position=-len(parts[1]),
                                display_meta=format_attachment_badge(item),
                            )
                return

            if base_cmd == "attach" and len(parts) >= 3:
                src = normalize_source(parts[1])
                if src in ("kb", "cloud"):
                    query = " ".join(parts[2:]).strip().strip('"').strip("'")
                    raw_arg = " ".join(parts[2:])
                    yield from self._yield_remote_completions(
                        source=src,
                        query=query,
                        start_position=-len(raw_arg),
                        as_mention=False,
                    )
            return

        # Autocompletado remoto explícito: @kb:<query> / @cloud:<query> / @oo:<query>
        remote_match = _REMOTE_COMPLETION_RE.search(text)
        if remote_match:
            prefix = remote_match.group(1).lower()
            source = "cloud" if prefix in ("cloud", "oo") else "kb"
            query = remote_match.group(2) or remote_match.group(3) or remote_match.group(4) or ""
            matched_len = len(remote_match.group(0))
            yield from self._yield_remote_completions(
                source=source,
                query=query,
                start_position=-matched_len,
                as_mention=True,
            )
            return

        # Autocompletado de archivos con `@ruta` (+ sugerencia de @kb: y @cloud:)
        word = document.get_word_before_cursor(WORD=True)
        if word.startswith("@"):
            raw_path = word[1:]
            raw_lower = raw_path.lower()
            if "kb:".startswith(raw_lower):
                kb_count = len(self.catalog.kb_docs) if self.catalog else 0
                yield Completion(
                    "@kb:",
                    start_position=-len(word),
                    display_meta=f"📚 Base de Conocimientos ({kb_count} docs)",
                )
            if "cloud:".startswith(raw_lower):
                cloud_count = len(self.catalog.cloud_docs) if self.catalog else 0
                yield Completion(
                    "@cloud:",
                    start_position=-len(word),
                    display_meta=f"☁️ Nube OnlyOffice ({cloud_count} archivos)",
                )

            base_dir = Path(raw_path).parent if "/" in raw_path else Path(".")
            name_prefix = Path(raw_path).name if raw_path and not raw_path.endswith("/") else ""
            if raw_path.endswith("/"):
                base_dir = Path(raw_path)
            try:
                if base_dir.exists() and base_dir.is_dir():
                    for entry in sorted(base_dir.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
                        if entry.name.startswith(".") and not name_prefix.startswith("."):
                            continue
                        if entry.name.lower().startswith(name_prefix.lower()):
                            rel = str(entry) + ("/" if entry.is_dir() else "")
                            yield Completion(f"@{rel}", start_position=-len(word), display_meta="dir" if entry.is_dir() else "file")
            except OSError:
                pass


def expand_file_mentions(message: str, extra_files: Optional[List[str]] = None) -> Tuple[str, List[str]]:
    """Lee archivos locales referenciados con `@ruta` o `--file` y los adjunta como contexto."""
    attached: List[str] = []
    blocks: List[str] = []
    seen_paths: set[Path] = set()

    candidates: List[str] = list(extra_files or [])
    for token in _FILE_MENTION_RE.findall(message):
        if is_remote_mention_token(token):
            continue
        candidates.append(token)

    for raw in candidates:
        path = Path(raw).expanduser()
        if not path.exists() or not path.is_file():
            continue
        resolved = path.resolve()
        if resolved in seen_paths:
            continue
        seen_paths.add(resolved)
        try:
            raw_bytes = path.read_bytes()
            if b"\x00" in raw_bytes[:1024]:
                console.print(f"[warning]⚠️ Archivo binario omitido: {raw}[/warning]")
                continue
            truncated = len(raw_bytes) > MAX_ATTACHED_FILE_BYTES
            text = raw_bytes[:MAX_ATTACHED_FILE_BYTES].decode("utf-8", errors="replace")
            note = " (truncado a 64KB)" if truncated else ""
            blocks.append(f'<attached_file path="{raw}"{note}>\n{text}\n</attached_file>')
            attached.append(raw)
        except OSError as exc:
            console.print(f"[warning]⚠️ No se pudo leer '{raw}': {exc}[/warning]")

    if not blocks:
        return message, []
    enriched = message + "\n\n" + "\n\n".join(blocks)
    return enriched, attached


# --- HELPERS INTERACTIVOS DE CHAT ---

async def _prompt_workspace_create(client: AsyncKognitoClient, session: PromptSession) -> None:
    name = await session.prompt_async("Nombre del Workspace: ")
    if not name.strip():
        return
    prompt = await session.prompt_async("Prompt de sistema (opcional): ")
    try:
        data = await client.request("POST", "/api/workspaces", json_data={"name": name.strip(), "custom_prompt": prompt.strip() or None})
        console.print(f"[success]✅ Workspace '{data['name']}' creado (ID: {data['id'][:8]}).[/success]")
    except APIError as exc:
        console.print(f"[error]❌ Error: {exc.detail}[/error]")


async def _prompt_note_create(client: AsyncKognitoClient, session: PromptSession, workspace_id: Optional[str]) -> None:
    title = await session.prompt_async("Título de la nota: ")
    content = await session.prompt_async("Contenido: ")
    if not content.strip():
        return
    category = await session.prompt_async("Categoría (opcional): ")
    payload: Dict[str, Any] = {"title": title.strip() or "Sin título", "content": content.strip()}
    if category.strip():
        payload["category"] = category.strip()
    if workspace_id:
        payload["workspace_id"] = workspace_id
    try:
        data = await client.request("POST", "/api/notes", json_data=payload)
        console.print(f"[success]✅ Nota creada con ID: {data['id']}.[/success]")
    except APIError as exc:
        console.print(f"[error]❌ Error: {exc.detail}[/error]")


async def _prompt_task_create(client: AsyncKognitoClient, session: PromptSession, workspace_id: Optional[str]) -> None:
    desc = await session.prompt_async("Descripción de la tarea: ")
    if not desc.strip():
        return
    end_date = await session.prompt_async("Vencimiento (YYYY-MM-DD HH:MM, opcional): ")
    payload: Dict[str, Any] = {"description": desc.strip()}
    if end_date.strip():
        payload["end_date"] = end_date.strip().replace(" ", "T")
    if workspace_id:
        payload["workspace_id"] = workspace_id
    try:
        data = await client.request("POST", "/api/tasks", json_data=payload)
        console.print(f"[success]✅ Tarea creada (ID: {str(data.get('id', ''))[:8]}).[/success]")
    except APIError as exc:
        console.print(f"[error]❌ Error: {exc.detail}[/error]")


async def _prompt_event_create(client: AsyncKognitoClient, session: PromptSession, workspace_id: Optional[str]) -> None:
    summary = await session.prompt_async("Título del evento: ")
    if not summary.strip():
        return
    date_str = await session.prompt_async("Fecha (YYYY-MM-DD): ")
    time_str = await session.prompt_async("Hora (HH:MM): ")
    if not date_str.strip() or not time_str.strip():
        return
    desc = await session.prompt_async("Descripción (opcional): ")
    payload: Dict[str, Any] = {
        "summary": summary.strip(),
        "start_date_str": date_str.strip(),
        "start_time_str": time_str.strip(),
        "description": desc.strip(),
    }
    if workspace_id:
        payload["workspace_id"] = workspace_id
    try:
        await client.request("POST", "/api/events", json_data=payload)
        console.print(f"[success]✅ Evento '{summary.strip()}' agendado.[/success]")
    except APIError as exc:
        console.print(f"[error]❌ Error: {exc.detail}[/error]")


async def _prompt_memory_add(client: AsyncKognitoClient, session: PromptSession) -> None:
    title = await session.prompt_async("Título o tema (opcional): ")
    content = await session.prompt_async("Contenido de la memoria: ")
    if not content.strip():
        return
    payload = {"title": title.strip() or None, "content": content.strip(), "type": "general_memory"}
    try:
        await client.request("POST", "/api/memories", json_data=payload)
        console.print("[success]✅ Memoria guardada en tu exocerebro.[/success]")
    except APIError as exc:
        console.print(f"[error]❌ Error: {exc.detail}[/error]")


async def replay_thread_history(client: AsyncKognitoClient, thread_id: str, limit: int = 6) -> None:
    """Carga y muestra los mensajes recientes de un hilo."""
    try:
        messages = await client.get_thread_messages(thread_id, limit=limit)
    except Exception:
        return
    if not messages:
        return
    console.print(f"[system]── Últimos {len(messages)} mensajes del hilo ──[/system]")
    for msg in messages:
        ts = format_datetime(msg.get("created_at"))
        console.print(create_message_panel(msg.get("text", ""), sender=msg.get("sender", "ai"), timestamp_str=ts))
    console.print()


async def export_thread_markdown(client: AsyncKognitoClient, thread_id: str, out_path: Optional[str] = None) -> None:
    """Exporta todo el historial del hilo actual a un archivo Markdown."""
    try:
        messages = await client.get_thread_messages(thread_id, limit=200)
        if not messages:
            console.print("[warning]No hay mensajes para exportar.[/warning]")
            return
        target = Path(out_path or f"kognito_thread_{thread_id[:8]}.md")
        lines = [f"# Conversación Kognito AI ({thread_id})\n"]
        for msg in messages:
            sender = "👤 Tú" if msg.get("sender") in ("user", "human") else "🤖 KAI"
            ts = format_datetime(msg.get("created_at"))
            lines.append(f"## {sender} ({ts})\n\n{msg.get('text', '')}\n")
        target.write_text("\n".join(lines), encoding="utf-8")
        console.print(f"[success]✅ Hilo exportado a '{target}'.[/success]")
    except Exception as exc:
        console.print(f"[error]❌ Error exportando hilo: {exc}[/error]")


def show_help() -> None:
    intro = (
        "[bold magenta]Kognito AI (KAI) v2.0[/bold magenta] es tu [bold cyan]exocerebro[/bold cyan] en la terminal.\n"
        "Soporta streaming completo, razonamiento en vivo, [bold green]terminal PTY embebida[/bold green], "
        "autocompletado con [bold]Tab[/bold] y adjuntos con [bold]@archivo[/bold]."
    )
    commands = """
[bold cyan]Conversación & Terminal:[/bold cyan]
  [metacmd]/help[/metacmd]                  - Muestra esta guía.
  [metacmd]/clear[/metacmd]                 - Limpia la pantalla y refresca la UI.
  [metacmd]/terminal[/metacmd]              - Abre una terminal PTY remota interactiva (Ctrl+] para volver).
  [metacmd]/reasoning [on|off][/metacmd]    - Muestra u oculta el pensamiento en vivo del agente.
  [metacmd]/history [N][/metacmd]           - Recarga los últimos N mensajes del hilo.
  [metacmd]/export [archivo.md][/metacmd]   - Exporta la conversación a Markdown.
  [metacmd]/exit[/metacmd]                  - Cierra el chat.

[bold magenta]Workspaces & Hilos:[/bold magenta]
  [metacmd]/ws [nombre|create|delete][/metacmd]       - Lista, cambia o gestiona workspaces.
  [metacmd]/threads[/metacmd] / [metacmd]/thread <id|create|delete>[/metacmd] - Gestiona conversaciones.

[bold yellow]Tareas, Agenda, Notas & Memorias:[/bold yellow]
  [metacmd]/tasks[/metacmd] / [metacmd]/task <create|complete|delete>[/metacmd]
  [metacmd]/events[/metacmd] / [metacmd]/event <create|cancel>[/metacmd]
  [metacmd]/notes[/metacmd] / [metacmd]/note <create|show|delete>[/metacmd]
  [metacmd]/memories[/metacmd] / [metacmd]/memory <add|delete>[/metacmd]

[bold dodger_blue1]Base de Conocimientos & Nube OnlyOffice:[/bold dodger_blue1]
  [metacmd]/files [kb|cloud|refresh][/metacmd]            - Lista documentos de KB y Nube OnlyOffice.
  [metacmd]/kb [filtro][/metacmd] / [metacmd]/cloud [filtro][/metacmd]         - Busca en tu Base de Conocimientos o Nube.
  [metacmd]/attach [kb|cloud] <nombre|id>[/metacmd]         - Adjunta archivos al contexto de la sesión.
  [metacmd]/attach[/metacmd] / [metacmd]/attach clear[/metacmd]                - Muestra o limpia los archivos adjuntos.
  [metacmd]/detach <#|nombre|id|all>[/metacmd]              - Quita un archivo adjunto de la sesión.

[bold green]Atajos en el Prompt:[/bold green]
  [cmd]@kb:<archivo|id>[/cmd]         - Etiqueta un documento de tu Base de Conocimientos (Tab autocompleta).
  [cmd]@cloud:<archivo|id>[/cmd]      - Etiqueta un archivo de tu Nube OnlyOffice (alias: [cmd]@oo:[/cmd]).
  [cmd]@ruta/archivo[/cmd]            - Adjunta automáticamente el contenido de un archivo local.
  [cmd]!<comando>[/cmd]               - Ejecuta un comando bash local (ej: !git status).
"""
    console.print(
        Group(
            Panel(intro, border_style="magenta", title="🤖 KOGNITO CLI", box=ROUNDED),
            Panel(commands.strip(), border_style="cyan", title="📖 GUÍA DE COMANDOS", box=ROUNDED),
        )
    )


async def process_message(
    client: AsyncKognitoClient,
    account_id: str,
    thread_id: str,
    message: str,
    session: Optional[PromptSession] = None,
    workspace_id: Optional[str] = None,
    state: Optional[Dict[str, Any]] = None,
    raw_mode: bool = False,
    rag_context: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """Envía un mensaje al agente y renderiza el streaming WS completo (incluyendo PTY embebida)."""
    cfg = load_config()
    show_reasoning = bool(cfg.get("show_reasoning", True))
    pty_max_lines = int(cfg.get("pty_max_lines", 18))

    ws_url = client.ws_chat_url(account_id)
    pty_watchers: List[PtySessionWatcher] = []
    pty_by_session: Dict[str, PtySessionWatcher] = {}

    try:
        async with websockets.connect(ws_url, open_timeout=20) as websocket:
            payload: Dict[str, Any] = {
                "thread_id": thread_id,
                "account_id": account_id,
                "user_message": message,
            }
            if workspace_id:
                payload["workspace_id"] = workspace_id
            if rag_context:
                payload["rag_context"] = json.dumps(rag_context, ensure_ascii=False)

            try:
                chat_resp = await client.request("POST", "/api/chat", json_data=payload, timeout=30.0)
            except APIError as exc:
                console.print(create_message_panel(f"Error ({exc.status_code}): {exc.detail}", "system"))
                return
            task_id = chat_resp.get("taskId")

            full_response = ""
            reasoning_text = ""
            progress_text: Optional[str] = None
            current_tool: Optional[str] = None
            tools_timeline: List[Dict[str, str]] = []

            def build_renderable(final: bool = False) -> RenderableType:
                items: List[RenderableType] = []
                if not final:
                    status_label = progress_text or (f"Usando {current_tool}..." if current_tool else "KAI está pensando...")
                    items.append(Spinner("dots", text=f"[dim]{status_label}[/dim]"))

                timeline = create_tool_timeline(tools_timeline)
                if timeline is not None:
                    items.append(timeline)

                if show_reasoning and reasoning_text.strip():
                    items.append(create_reasoning_panel(reasoning_text, active=not final and not full_response))

                for watcher in pty_watchers:
                    items.append(
                        create_pty_panel(
                            watcher.text,
                            command=watcher.command,
                            session_id=watcher.session_id,
                            active=watcher.active and not final,
                            max_lines=pty_max_lines,
                        )
                    )

                if full_response or final:
                    items.append(create_message_panel(full_response or "(sin respuesta)", "kai", None if final else current_tool))

                return Group(*items) if len(items) > 1 else (items[0] if items else Spinner("dots", text="[dim]Conectando...[/dim]"))

            if raw_mode:
                while True:
                    raw_data = await asyncio.wait_for(websocket.recv(), timeout=120.0)
                    if raw_data in ("ping", "pong"):
                        continue
                    data = json.loads(raw_data)
                    if data.get("taskId") and data.get("taskId") != task_id:
                        continue
                    msg_type = data.get("type")
                    if msg_type == "stream_chunk":
                        chunk = data.get("chunk", "")
                        full_response += chunk
                        print(chunk, end="", flush=True)
                    elif msg_type in ("stream_end", "final_response"):
                        print()
                        break
                    elif msg_type == "error":
                        print(f"\nError: {data.get('error_message')}", flush=True)
                        break
                return

            with Live(build_renderable(final=False), refresh_per_second=12, console=console) as live:
                def _refresh() -> None:
                    live.update(build_renderable(final=False))

                while True:
                    try:
                        raw_data = await asyncio.wait_for(websocket.recv(), timeout=90.0)
                    except asyncio.TimeoutError:
                        console.print("[warning]⚠️ Timeout esperando respuesta del servidor.[/warning]")
                        break
                    except websockets.ConnectionClosed:
                        console.print("[warning]⚠️ Conexión WebSocket cerrada por el servidor.[/warning]")
                        break

                    if isinstance(raw_data, str) and raw_data.strip() in ("ping", "pong"):
                        continue

                    try:
                        data = json.loads(raw_data)
                    except json.JSONDecodeError:
                        continue

                    msg_type = data.get("type")
                    if msg_type == "custom_heartbeat":
                        continue

                    if msg_type == "thread_title_updated" and state is not None:
                        if data.get("thread_id") == thread_id and data.get("title"):
                            state["thread_title"] = data["title"]
                        continue

                    if data.get("taskId") and data.get("taskId") != task_id:
                        continue

                    if msg_type == "stream_start":
                        progress_text = "Generando respuesta..."
                    elif msg_type == "reasoning_chunk":
                        reasoning_text += data.get("chunk", "")
                    elif msg_type == "progress":
                        progress_text = data.get("message") or data.get("status") or progress_text
                    elif msg_type == "tool_start":
                        current_tool = data.get("tool_name", "herramienta")
                        tools_timeline.append({"name": current_tool, "status": "running"})
                        pty_info = data.get("pty_session")
                        if current_tool == "terminal_executor" and isinstance(pty_info, dict) and pty_info.get("session_id"):
                            sid = pty_info["session_id"]
                            if sid not in pty_by_session:
                                watcher = PtySessionWatcher(
                                    client=client,
                                    account_id=account_id,
                                    session_id=sid,
                                    command=pty_info.get("command", ""),
                                    on_update=_refresh,
                                )
                                pty_by_session[sid] = watcher
                                pty_watchers.append(watcher)
                                watcher.start()
                    elif msg_type == "tool_end":
                        ended_name = data.get("tool_name") or current_tool
                        for item in reversed(tools_timeline):
                            if item["name"] == ended_name and item["status"] == "running":
                                item["status"] = "done"
                                break
                        pty_info = data.get("pty_session")
                        if isinstance(pty_info, dict) and pty_info.get("session_id") in pty_by_session:
                            await pty_by_session[pty_info["session_id"]].stop()
                        current_tool = None
                    elif msg_type == "request_approval":
                        if session is None:
                            await websocket.send(json.dumps({"type": "approval_response", "taskId": task_id, "approved": False}))
                        else:
                            live.stop()
                            approved = await confirm_action(
                                session,
                                data.get("command", ""),
                                data.get("explanation", ""),
                            )
                            await websocket.send(
                                json.dumps({"type": "approval_response", "taskId": task_id, "approved": approved})
                            )
                            live.start()
                    elif msg_type == "stream_chunk":
                        progress_text = None
                        full_response += data.get("chunk", "")
                    elif msg_type in ("stream_end", "final_response"):
                        for watcher in pty_watchers:
                            await watcher.stop()
                        live.update(build_renderable(final=True))
                        break
                    elif msg_type == "error":
                        for watcher in pty_watchers:
                            await watcher.stop()
                        live.update(create_message_panel(f"❌ Error: {data.get('error_message')}", "system"))
                        break

                    live.update(build_renderable(final=False))
            console.print()
    except Exception as exc:
        console.print(create_message_panel(f"❌ Error WebSocket: {exc}", "system"))
    finally:
        for watcher in pty_watchers:
            await watcher.stop()


async def one_shot_ask(
    prompt: str,
    files: Optional[List[str]] = None,
    kb_refs: Optional[List[str]] = None,
    cloud_refs: Optional[List[str]] = None,
    thread_id: Optional[str] = None,
    workspace_ref: Optional[str] = None,
    raw: bool = False,
) -> None:
    """Ejecuta una consulta única (soporta stdin, archivos locales, @kb:... y @cloud:...)."""
    account_id = get_account_id()
    token = get_token()
    if not account_id or not token:
        console.print("[error]❌ No has iniciado sesión. Ejecuta 'kai login' primero.[/error]")
        return

    client = AsyncKognitoClient(get_api_url(), token)
    workspace_id = None
    if workspace_ref:
        workspaces = await client.get_workspaces()
        match = next(
            (w for w in workspaces if w["id"].startswith(workspace_ref) or workspace_ref.lower() in w["name"].lower()),
            None,
        )
        workspace_id = match["id"] if match else workspace_ref
    else:
        workspace_id = load_config().get("default_workspace_id")

    target_thread = thread_id or load_config().get("last_thread_id")
    if not target_thread:
        threads = await client.get_threads(limit=1)
        if threads:
            target_thread = threads[0]["id"]
        else:
            created = await client.request("POST", "/api/threads", json_data={"title": "CLI Ask"})
            target_thread = created.get("id", "")

    enriched_prompt, attached_local = expand_file_mentions(prompt, extra_files=files)

    catalog = RemoteFileCatalog()
    resolved_remote, remote_warnings = await catalog.resolve_all_references(
        client=client,
        message=prompt,
        extra_kb=kb_refs,
        extra_cloud=cloud_refs,
        workspace_id=workspace_id,
    )
    if not raw:
        for warn in remote_warnings:
            console.print(f"[warning]⚠️ {warn}[/warning]")
        summary_parts: List[str] = list(attached_local)
        summary_parts.extend(format_attachment_badge(item) for item in resolved_remote)
        if summary_parts:
            console.print(f"[system]📎 Adjuntado: {', '.join(summary_parts)}[/system]")

    rag_context = [to_rag_context_item(item) for item in resolved_remote] or None

    await process_message(
        client=client,
        account_id=account_id,
        thread_id=target_thread,
        message=enriched_prompt,
        session=None,
        workspace_id=workspace_id,
        raw_mode=raw,
        rag_context=rag_context,
    )


async def interactive_chat() -> None:
    """Bucle principal del chat interactivo de Kognito CLI."""
    api_url = get_api_url()
    token = get_token()
    account_id = get_account_id()
    if not account_id or not token:
        console.print("[error]❌ Token inválido o ausente. Ejecuta 'kai login' primero.[/error]")
        return

    client = AsyncKognitoClient(api_url, token)
    cfg = load_config()

    state: Dict[str, Any] = {
        "thread_id": cfg.get("last_thread_id"),
        "thread_title": "CLI Chat",
        "workspace_id": cfg.get("default_workspace_id"),
        "workspace_name": cfg.get("default_workspace_name") or "Global",
        "attached_context": [],
    }
    catalog = RemoteFileCatalog()

    try:
        with Status("[dim]Sincronizando con Kognito...", console=console):
            threads = await client.get_threads(limit=5)
            if state["thread_id"]:
                matched = next((t for t in threads if t["id"] == state["thread_id"]), None)
                if matched:
                    state["thread_title"] = matched.get("title") or "Chat"
                else:
                    state["thread_id"] = None

            if not state["thread_id"]:
                if threads:
                    state["thread_id"] = threads[0]["id"]
                    state["thread_title"] = threads[0].get("title") or "Chat"
                else:
                    created = await client.request("POST", "/api/threads", json_data={"title": "CLI Chat"})
                    state["thread_id"] = created.get("id", "")
                    state["thread_title"] = "CLI Chat"
                update_config(last_thread_id=state["thread_id"])

            try:
                await catalog.refresh(client, workspace_id=state["workspace_id"])
            except Exception:
                pass
    except APIError as exc:
        if exc.status_code in (401, 403):
            console.print("[error]❌ Token expirado o inválido. Ejecuta 'kai login' nuevamente.[/error]")
        else:
            console.print(f"[error]❌ Error de API: {exc.detail}[/error]")
        return
    except Exception as exc:
        console.print(f"[error]❌ Error de conexión: {exc}[/error]")
        return

    print_banner()
    console.print(f"[system]Hilo activo: {state['thread_title']} ({state['thread_id'][:8]}) | '/help' para ayuda.[/system]\n")

    replay_limit = int(cfg.get("history_replay", 6))
    if replay_limit > 0:
        await replay_thread_history(client, state["thread_id"], limit=replay_limit)

    session = PromptSession(
        history=FileHistory(str(HISTORY_FILE)),
        completer=KaiCompleter(catalog=catalog, state=state),
    )

    def get_toolbar() -> HTML:
        ws_name = state["workspace_name"]
        t_title = (state["thread_title"] or "")[:24]
        attached_count = len(state["attached_context"])
        attached_part = (
            f' | <style color="#4ade80"><b>📎 {attached_count} adjunto{"s" if attached_count != 1 else ""}</b></style>'
            if attached_count
            else ""
        )
        return HTML(
            f' <b>KAI</b> | 💬 {t_title} ({state["thread_id"][:8]}) | '
            f'WS: <style color="#e879f9"><b>{ws_name}</b></style>{attached_part} | '
            f'<b>Tab</b> autocompletar | <b>@kb:</b> / <b>@cloud:</b> | <b>/help</b> '
        )

    while True:
        try:
            user_input = await session.prompt_async(
                HTML('<style color="#1e90ff"><b>➤ Tú: </b></style>'),
                style=pt_style,
                bottom_toolbar=get_toolbar,
            )
        except (EOFError, KeyboardInterrupt):
            break

        if user_input.lower().strip() in ("salir", "exit", "quit", "/exit"):
            break
        if not user_input.strip():
            continue

        # --- METACOMANDOS (/) ---
        if user_input.startswith("/"):
            parts = user_input[1:].split()
            cmd = parts[0].lower()
            subcmd = parts[1].lower() if len(parts) > 1 else None

            if cmd == "help":
                show_help()
            elif cmd == "clear":
                console.clear()
                print_banner()
            elif cmd == "terminal":
                await run_interactive_terminal(client, account_id)
            elif cmd == "reasoning":
                current = bool(load_config().get("show_reasoning", True))
                new_val = not current if not subcmd else (subcmd in ("on", "true", "1", "si"))
                update_config(show_reasoning=new_val)
                console.print(f"[info]💭 Razonamiento en vivo: {'activado' if new_val else 'desactivado'}.[/info]")
            elif cmd == "history":
                n = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 10
                await replay_thread_history(client, state["thread_id"], limit=n)
            elif cmd == "export":
                out_file = parts[1] if len(parts) > 1 else None
                await export_thread_markdown(client, state["thread_id"], out_file)
            elif cmd in ("ws", "workspace"):
                if subcmd == "create":
                    await _prompt_workspace_create(client, session)
                elif subcmd == "delete" and len(parts) > 2:
                    await client.request("DELETE", f"/api/workspaces/{parts[2]}")
                    console.print(f"[success]✅ Workspace {parts[2][:8]} eliminado.[/success]")
                elif subcmd in ("global", "clear", "none"):
                    state["workspace_id"] = None
                    state["workspace_name"] = "Global"
                    update_config(default_workspace_id=None, default_workspace_name=None)
                    await catalog.refresh(client, workspace_id=None)
                    console.print("[success]✅ Workspace restablecido a Global.[/success]")
                elif not subcmd or subcmd in ("list", "ls"):
                    workspaces = await client.get_workspaces()
                    console.print(render_workspaces_table(workspaces, active_id=state["workspace_id"]))
                else:
                    target = " ".join(parts[1:])
                    workspaces = await client.get_workspaces()
                    found = next((w for w in workspaces if target.lower() in w["name"].lower() or w["id"].startswith(target)), None)
                    if found:
                        state["workspace_id"] = found["id"]
                        state["workspace_name"] = found["name"]
                        update_config(default_workspace_id=found["id"], default_workspace_name=found["name"])
                        await catalog.refresh(client, workspace_id=found["id"])
                        console.print(Panel(f"🏢 Workspace: [bold magenta]{found['name']}[/bold magenta]", border_style="magenta"))
                    else:
                        console.print(f"[error]No se encontró '{target}'.[/error]")
            elif cmd == "threads" or (cmd == "thread" and (not subcmd or subcmd in ("list", "ls"))):
                threads = await client.get_threads(limit=10)
                console.print(render_threads_table(threads, active_id=state["thread_id"]))
            elif cmd == "thread":
                if subcmd == "create":
                    title = " ".join(parts[2:]) if len(parts) > 2 else "Nuevo Chat"
                    payload: Dict[str, Any] = {"title": title}
                    if state["workspace_id"]:
                        payload["workspace_id"] = state["workspace_id"]
                    created = await client.request("POST", "/api/threads", json_data=payload)
                    state["thread_id"] = created["id"]
                    state["thread_title"] = created.get("title", title)
                    update_config(last_thread_id=state["thread_id"])
                    console.print(Panel(f"💬 Nuevo hilo: [bold white]{state['thread_title']}[/bold white]", border_style="cyan"))
                elif subcmd == "delete" and len(parts) > 2:
                    await client.request("DELETE", f"/api/threads/{parts[2]}")
                    console.print(f"[success]✅ Hilo {parts[2][:8]} eliminado.[/success]")
                    if state["thread_id"].startswith(parts[2]):
                        threads = await client.get_threads(limit=1)
                        if threads:
                            state["thread_id"] = threads[0]["id"]
                            state["thread_title"] = threads[0].get("title", "Chat")
                            update_config(last_thread_id=state["thread_id"])
                elif subcmd:
                    threads = await client.get_threads(limit=25)
                    found = next((t for t in threads if t["id"].startswith(subcmd)), None)
                    if found:
                        state["thread_id"] = found["id"]
                        state["thread_title"] = found.get("title") or found["id"][:8]
                        update_config(last_thread_id=state["thread_id"])
                        console.print(Panel(f"💬 Hilo activo: [bold white]{state['thread_title']}[/bold white]", border_style="magenta"))
                        await replay_thread_history(client, state["thread_id"], limit=replay_limit or 6)
                    else:
                        console.print(f"[error]No se encontró el hilo '{subcmd}'.[/error]")
            elif cmd in ("notes", "note"):
                if not subcmd or subcmd in ("list", "ls"):
                    params: Dict[str, Any] = {"limit": 15}
                    if state["workspace_id"]:
                        params["workspace_id"] = state["workspace_id"]
                    data = await client.request("GET", "/api/notes", params=params)
                    console.print(render_notes_table(data.get("notes", []) if isinstance(data, dict) else data))
                elif subcmd == "create":
                    await _prompt_note_create(client, session, state["workspace_id"])
                elif subcmd == "show" and len(parts) > 2:
                    note_data = await client.request("GET", f"/api/notes/{parts[2]}")
                    console.print(create_message_panel(note_data.get("content", ""), sender="kai"))
                elif subcmd == "delete" and len(parts) > 2:
                    await client.request("DELETE", f"/api/notes/{parts[2]}")
                    console.print(f"[success]✅ Nota #{parts[2]} eliminada.[/success]")
            elif cmd in ("tasks", "task"):
                if not subcmd or subcmd in ("list", "ls"):
                    params = {"workspace_id": state["workspace_id"]} if state["workspace_id"] else {}
                    data = await client.request("GET", "/api/tasks", params=params)
                    console.print(render_tasks_table(data.get("tasks", []) if isinstance(data, dict) else data))
                elif subcmd == "create":
                    await _prompt_task_create(client, session, state["workspace_id"])
                elif subcmd == "complete" and len(parts) > 2:
                    await client.request("PATCH", f"/api/tasks/{parts[2]}", json_data={"is_completed": True})
                    console.print(f"[success]✅ Tarea {parts[2][:8]} completada.[/success]")
                elif subcmd == "delete" and len(parts) > 2:
                    await client.request("DELETE", f"/api/tasks/{parts[2]}")
                    console.print(f"[success]✅ Tarea {parts[2][:8]} eliminada.[/success]")
            elif cmd in ("events", "event"):
                if not subcmd or subcmd in ("list", "ls"):
                    params = {"workspace_id": state["workspace_id"]} if state["workspace_id"] else {}
                    data = await client.request("GET", "/api/events", params=params)
                    console.print(render_events_table(data.get("events", []) if isinstance(data, dict) else data))
                elif subcmd == "create":
                    await _prompt_event_create(client, session, state["workspace_id"])
                elif subcmd == "cancel" and len(parts) > 2:
                    await client.request("DELETE", f"/api/events/{parts[2]}")
                    console.print(f"[success]✅ Evento #{parts[2]} cancelado.[/success]")
            elif cmd in ("memories", "memory"):
                if not subcmd or subcmd in ("list", "ls"):
                    data = await client.request("GET", "/api/memories")
                    console.print(render_memories_table(data.get("memories", []) if isinstance(data, dict) else data))
                elif subcmd in ("create", "add"):
                    await _prompt_memory_add(client, session)
                elif subcmd == "delete" and len(parts) > 2:
                    await client.request("DELETE", f"/api/memories/{parts[2]}")
                    console.print(f"[success]✅ Memoria {parts[2][:8]} eliminada.[/success]")
            elif cmd in ("files", "kb", "cloud"):
                if cmd == "files" and subcmd == "refresh":
                    kb_n, cloud_n = await catalog.refresh(client, workspace_id=state["workspace_id"])
                    console.print(f"[success]✅ Catálogo actualizado: {kb_n} docs en KB, {cloud_n} archivos en Nube OnlyOffice.[/success]")
                else:
                    if not catalog.loaded:
                        await catalog.refresh(client, workspace_id=state["workspace_id"])
                    attached_ids = {str(item.get("id") or "") for item in state["attached_context"]}
                    if cmd == "kb":
                        query = " ".join(parts[1:]).strip()
                        docs = catalog.search(query, source="kb") if query else catalog.list_items("kb")
                        console.print(render_kb_documents_table(docs, attached_ids=attached_ids))
                    elif cmd == "cloud":
                        query = " ".join(parts[1:]).strip()
                        docs = catalog.search(query, source="cloud") if query else catalog.list_items("cloud")
                        console.print(render_cloud_documents_table(docs, attached_ids=attached_ids))
                    else:
                        src = normalize_source(subcmd) if subcmd else None
                        query = " ".join(parts[2:]).strip() if src else " ".join(parts[1:]).strip()
                        if src == "kb":
                            docs = catalog.search(query, source="kb") if query else catalog.list_items("kb")
                            console.print(render_kb_documents_table(docs, attached_ids=attached_ids))
                        elif src == "cloud":
                            docs = catalog.search(query, source="cloud") if query else catalog.list_items("cloud")
                            console.print(render_cloud_documents_table(docs, attached_ids=attached_ids))
                        else:
                            kb_docs = catalog.search(query, source="kb") if query else catalog.list_items("kb")
                            cloud_docs = catalog.search(query, source="cloud") if query else catalog.list_items("cloud")
                            console.print(render_kb_documents_table(kb_docs, attached_ids=attached_ids))
                            console.print(render_cloud_documents_table(cloud_docs, attached_ids=attached_ids))
            elif cmd == "attach":
                if not subcmd or subcmd in ("list", "ls"):
                    console.print(render_attachments_table(state["attached_context"]))
                elif subcmd in ("clear", "none"):
                    state["attached_context"] = []
                    console.print("[success]✅ Se limpiaron todos los archivos adjuntos de la sesión.[/success]")
                elif subcmd == "refresh":
                    kb_n, cloud_n = await catalog.refresh(client, workspace_id=state["workspace_id"])
                    console.print(f"[success]✅ Catálogo actualizado: {kb_n} KB, {cloud_n} OnlyOffice.[/success]")
                else:
                    src = normalize_source(subcmd)
                    raw_query = " ".join(parts[2:] if src else parts[1:]).strip().strip('"').strip("'")
                    if not raw_query:
                        console.print("[warning]Uso: /attach [kb|cloud] <nombre o ID>[/warning]")
                    else:
                        if not catalog.loaded:
                            await catalog.refresh(client, workspace_id=state["workspace_id"])
                        match, candidates = catalog.resolve_one(raw_query, source=src)
                        if match is None:
                            await catalog.refresh(client, workspace_id=state["workspace_id"])
                            match, candidates = catalog.resolve_one(raw_query, source=src)
                        if match is not None:
                            state["attached_context"] = merge_attachments(state["attached_context"], [match])
                            console.print(f"[success]✅ Adjuntado a la sesión: {format_attachment_badge(match)}[/success]")
                        elif candidates:
                            console.print(f"[warning]⚠️ Múltiples coincidencias para '{raw_query}'. Especifica origen (kb/cloud) o prefijo de ID:[/warning]")
                            for c in candidates[:8]:
                                console.print(f"  • {format_attachment_badge(c)} [dim](ID: {str(c.get('id', ''))[:8]})[/dim]")
                        else:
                            console.print(f"[error]❌ No se encontró '{raw_query}'. Usa '/files' para listar disponibles.[/error]")
            elif cmd == "detach":
                if not subcmd:
                    console.print(render_attachments_table(state["attached_context"]))
                elif subcmd in ("all", "clear", "*"):
                    state["attached_context"] = []
                    console.print("[success]✅ Se quitaron todos los archivos adjuntos.[/success]")
                else:
                    target = " ".join(parts[1:]).strip().strip('"').strip("'")
                    current_items: List[Dict[str, Any]] = state["attached_context"]
                    removed: Optional[Dict[str, Any]] = None
                    if target.isdigit():
                        idx = int(target) - 1
                        if 0 <= idx < len(current_items):
                            removed = current_items.pop(idx)
                    else:
                        t_lower = target.lower()
                        for idx, item in enumerate(current_items):
                            if (
                                str(item.get("id") or "").lower().startswith(t_lower)
                                or t_lower in str(item.get("file_name") or "").lower()
                                or t_lower in str(item.get("name") or "").lower()
                            ):
                                removed = current_items.pop(idx)
                                break
                    if removed is not None:
                        console.print(f"[success]✅ Quitado de la sesión: {format_attachment_badge(removed)}[/success]")
                    else:
                        console.print(f"[warning]No se encontró ningún adjunto que coincida con '{target}'.[/warning]")
            else:
                console.print(f"[warning]Metacomando '/{cmd}' no reconocido. Usa '/help' para ver opciones.[/warning]")
            continue

        # --- COMANDOS LOCALES (!) ---
        if user_input.startswith("!"):
            local_cmd = user_input[1:].strip()
            if local_cmd:
                if is_dangerous_command(local_cmd) and not await confirm_action(
                    session, local_cmd, "Comando local potencialmente destructivo."
                ):
                    continue
                executor = CommandExecutor()
                console.print(Panel(f"[info]Ejecutando local:[/info] [cmd]{local_cmd}[/cmd]", border_style="spring_green3"))
                try:
                    for output in executor.execute(local_cmd):
                        console.print(output)
                except Exception as exc:
                    console.print(f"[error]Error: {exc}[/error]")
                console.print()
            continue

        # --- MENSAJE AL AGENTE (+ @archivo, @kb:..., @cloud:...) ---
        enriched_msg, attached_local = expand_file_mentions(user_input)
        inline_remote, remote_warnings = await catalog.resolve_all_references(
            client=client,
            message=user_input,
            workspace_id=state["workspace_id"],
        )
        for warn in remote_warnings:
            console.print(f"[warning]⚠️ {warn}[/warning]")

        effective_remote = merge_attachments(state["attached_context"], inline_remote)
        rag_context = [to_rag_context_item(item) for item in effective_remote] or None

        summary_parts: List[str] = list(attached_local)
        summary_parts.extend(format_attachment_badge(item) for item in effective_remote)
        if summary_parts:
            console.print(f"[system]📎 Contexto adjunto: {', '.join(summary_parts)}[/system]")

        await process_message(
            client=client,
            account_id=account_id,
            thread_id=state["thread_id"],
            message=enriched_msg,
            session=session,
            workspace_id=state["workspace_id"],
            state=state,
            rag_context=rag_context,
        )
