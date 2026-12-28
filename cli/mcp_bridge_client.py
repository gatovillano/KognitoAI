"""Cliente integrado de puente MCP local para Kognito Sync.

Se conecta por WebSocket saliente a /api/mcp-bridge/ws del servidor Kognito
usando el JWT de la cuenta autenticada en Kognito Sync. Recibe mensajes MCP
tipados (mcp/open, mcp/list_tools, mcp/call_tool, mcp/close) y ejecuta el
proceso MCP stdio localmente en la PC del usuario bajo una allowlist estricta.

Seguridad (fail-closed):
- Solo ejecuta comandos cuyo nombre base esté listado en `mcp-allowlist.json`.
- Si el archivo no existe, se crea vacío (`{"commands": []}`) y no ejecuta nada
  hasta que el usuario autorice explícitamente los ejecutables en los que confía.
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Callable, Optional

try:
    import websockets
except ImportError:  # pragma: no cover
    websockets = None  # type: ignore

try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
except Exception:  # pragma: no cover
    ClientSession = None  # type: ignore
    StdioServerParameters = None  # type: ignore
    stdio_client = None  # type: ignore


def ensure_allowlist_file(allowlist_path: str | Path) -> Path:
    """Crea un archivo de allowlist vacío (fail-closed) si aún no existe."""
    path = Path(allowlist_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(
            json.dumps({"commands": []}, indent=2) + "\n",
            encoding="utf-8",
        )
    return path


def load_allowlist(allowlist_path: Path) -> set[str]:
    """Devuelve el conjunto de ejecutables permitidos (minúsculas). Vacío = nada permitido."""
    try:
        data = json.loads(allowlist_path.read_text(encoding="utf-8"))
        cmds = data.get("commands", []) if isinstance(data, dict) else data
        return {str(c).strip().lower() for c in cmds if str(c).strip()}
    except Exception:
        return set()


def _exe_name(command: str) -> str:
    return Path(str(command)).name.lower()


def _definition_key(definition: dict) -> tuple:
    """Huella estable de una definición MCP para no reabrir si no cambió."""
    d = definition or {}
    env = d.get("env") or {}
    if not isinstance(env, dict):
        env = {}
    return (
        str(d.get("command") or ""),
        tuple(str(a) for a in (d.get("args") or [])),
        tuple(sorted((str(k), str(v)) for k, v in env.items())),
    )


def check_allowed(command: str, allowlist_path: Path) -> None:
    allowed = load_allowlist(allowlist_path)
    name = _exe_name(command)
    if name not in allowed:
        raise PermissionError(
            f"Comando '{command}' no está en la allowlist local ({allowlist_path}). "
            f"Agrega '{name}' a ese archivo si confías en este servidor MCP."
        )


class LocalMcpSession:
    """Una sesión MCP stdio abierta localmente en la PC del usuario."""

    def __init__(self, definition: dict, allowlist_path: Path):
        self.definition = definition
        self.allowlist_path = allowlist_path
        self._stack: Optional[AsyncExitStack] = None
        self.session: Optional[ClientSession] = None
        self._lock = asyncio.Lock()

    def definition_key(self) -> tuple:
        return _definition_key(self.definition)

    async def open(self) -> None:
        if stdio_client is None or StdioServerParameters is None or ClientSession is None:
            raise RuntimeError(
                "Falta la dependencia 'mcp' en Kognito Sync. Reinstala o actualiza las dependencias."
            )
        command = str(self.definition.get("command") or "")
        if not command:
            raise ValueError("La definición del servidor no trae command.")
        check_allowed(command, self.allowlist_path)
        args = [str(a) for a in (self.definition.get("args") or [])]
        env = {str(k): str(v) for k, v in dict(self.definition.get("env") or {}).items()}
        params = StdioServerParameters(command=command, args=args, env=env or None)

        self._stack = AsyncExitStack()
        try:
            read, write = await self._stack.enter_async_context(stdio_client(params))
            self.session = await self._stack.enter_async_context(ClientSession(read, write))
            await self.session.initialize()
        except BaseException:
            # Si el comando no existe (p. ej. ruta de pipx inválida) o falla
            # initialize(), cerrar lo ya abierto para no filtrar el subproceso.
            await self.close()
            raise

    async def list_tools(self) -> list[dict]:
        async with self._lock:
            if self.session is None:
                raise RuntimeError("Sesión MCP local no abierta.")
            result = await self.session.list_tools()
            tools = []
            for t in result.tools:
                tools.append({
                    "name": t.name,
                    "description": t.description or "",
                    "inputSchema": t.inputSchema if isinstance(t.inputSchema, dict) else {},
                })
            return tools

    async def call_tool(self, name: str, arguments: dict) -> dict:
        async with self._lock:
            if self.session is None:
                raise RuntimeError("Sesión MCP local no abierta.")
            result = await self.session.call_tool(name, arguments or {})
            content = []
            for item in result.content or []:
                if hasattr(item, "text"):
                    content.append({"type": "text", "text": item.text})
                else:
                    content.append({"type": "text", "text": str(item)})
            return {"content": content, "isError": bool(getattr(result, "isError", False))}

    async def is_healthy(self, timeout: float = 10.0) -> bool:
        """Comprueba con ping MCP que la sesión y su subproceso siguen vivos."""
        session = self.session
        if session is None:
            return False
        if self._lock.locked():
            # Hay una operación en curso: la sesión está en uso y viva.
            return True
        try:
            await asyncio.wait_for(session.send_ping(), timeout=timeout)
            return True
        except Exception as exc:
            # Algunos servidores no implementan ping (-32601): siguen vivos.
            error = getattr(exc, "error", None)
            if getattr(error, "code", None) == -32601:
                return True
            return False

    async def close(self) -> None:
        if self._stack is not None:
            try:
                await self._stack.aclose()
            except Exception:
                pass
            self._stack = None
            self.session = None


class MCPBridgeAgent:
    """Cliente WebSocket persistente para el puente MCP local."""

    def __init__(
        self,
        server_url: str,
        token_provider: Callable[[], Optional[str]],
        allowlist_path: Path,
        on_log: Optional[Callable[[str], None]] = None,
        on_status: Optional[Callable[[str, str], None]] = None,
    ):
        self.server_url = server_url.rstrip("/")
        self.token_provider = token_provider
        self.allowlist_path = ensure_allowlist_file(allowlist_path)
        self._on_log = on_log
        self._on_status = on_status
        self.sessions: dict[str, LocalMcpSession] = {}
        self._session_locks: dict[str, asyncio.Lock] = {}
        self._bg_tasks: set[asyncio.Task] = set()
        self._stop_event: Optional[asyncio.Event] = None

    def _session_lock(self, sid: str) -> asyncio.Lock:
        lock = self._session_locks.get(sid)
        if lock is None:
            lock = asyncio.Lock()
            self._session_locks[sid] = lock
        return lock

    def _log(self, msg: str) -> None:
        if self._on_log:
            try:
                self._on_log(msg)
            except Exception:
                pass

    def _status(self, text: str, color: str) -> None:
        if self._on_status:
            try:
                self._on_status(text, color)
            except Exception:
                pass

    def ws_url(self) -> str:
        base = self.server_url
        if base.startswith("https://"):
            base = "wss://" + base[len("https://"):]
        elif base.startswith("http://"):
            base = "ws://" + base[len("http://"):]
        return f"{base}/api/mcp-bridge/ws"

    async def handle(self, msg: dict) -> dict:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "mcp/open":
            sid = str(params.get("server_id") or "")
            async with self._session_lock(sid):
                existing = self.sessions.get(sid)
                if (
                    existing is not None
                    and existing.definition_key() == _definition_key(params)
                    and await existing.is_healthy()
                ):
                    # Ya está activo con la misma definición: no reiniciar el
                    # proceso (p. ej. tras un reconectar del WebSocket).
                    return {"status": "open", "server_id": sid, "reused": True}
                if existing is not None:
                    self.sessions.pop(sid, None)
                    await existing.close()
                sess = LocalMcpSession(params, self.allowlist_path)
                try:
                    await sess.open()
                except BaseException:
                    self.sessions.pop(sid, None)
                    raise
                self.sessions[sid] = sess
                self._log(f"[Puente MCP] Servidor abierto localmente: {params.get('name') or sid}")
                return {"status": "open", "server_id": sid}
        if method == "mcp/list_tools":
            sid = str(params.get("server_id") or "")
            sess = self.sessions.get(sid)
            if sess is None:
                raise RuntimeError("Sesión MCP local no abierta para este servidor.")
            return {"tools": await sess.list_tools()}
        if method == "mcp/call_tool":
            sid = str(params.get("server_id") or "")
            sess = self.sessions.get(sid)
            if sess is None:
                raise RuntimeError("Sesión MCP local no abierta para este servidor.")
            return await sess.call_tool(str(params.get("name") or ""), dict(params.get("arguments") or {}))
        if method == "mcp/close":
            sid = str(params.get("server_id") or "")
            async with self._session_lock(sid):
                sess = self.sessions.pop(sid, None)
                if sess is not None:
                    await sess.close()
                    self._log(f"[Puente MCP] Servidor cerrado: {sid}")
            return {"status": "closed", "server_id": sid}
        raise ValueError(f"Método de puente no soportado: {method}")

    async def _reopen_session(self, sid: str) -> None:
        """Reabre una sesión local caída conservando su definición original."""
        async with self._session_lock(sid):
            old = self.sessions.pop(sid, None)
            definition = old.definition if old is not None else None
            if old is not None:
                await old.close()
            if definition is None:
                return
            sess = LocalMcpSession(definition, self.allowlist_path)
            try:
                await sess.open()
            except Exception as exc:
                self._log(f"[Puente MCP] No se pudo reabrir {definition.get('name') or sid}: {exc}")
                return
            self.sessions[sid] = sess
            self._log(f"[Puente MCP] Sesión reabierta: {definition.get('name') or sid}")

    async def _keepalive_loop(self) -> None:
        try:
            interval = float(os.environ.get("KOGNITO_MCP_KEEPALIVE_INTERVAL", "30") or "30")
        except ValueError:
            interval = 30.0
        if interval <= 0:
            return
        while True:
            await asyncio.sleep(interval)
            snapshot = list(self.sessions.items())

            async def _check(sid: str, sess: LocalMcpSession):
                try:
                    return sid, sess, await sess.is_healthy()
                except Exception:
                    return sid, sess, False

            results = await asyncio.gather(*(_check(sid, sess) for sid, sess in snapshot))
            for sid, sess, healthy in results:
                if self.sessions.get(sid) is not sess:
                    continue
                if not healthy:
                    self._log(f"[Puente MCP] Sesión {sid} sin respuesta; reabriendo...")
                    await self._reopen_session(sid)

    async def close_all_sessions(self) -> None:
        for sid in list(self.sessions.keys()):
            sess = self.sessions.pop(sid, None)
            if sess is not None:
                await sess.close()

    async def run_once(self) -> None:
        if websockets is None:
            raise RuntimeError("Falta el paquete 'websockets' para el puente MCP.")
        token = self.token_provider()
        if not token:
            raise RuntimeError("Sin token de sesión activo para el puente MCP.")

        url = self.ws_url()
        headers = {"Authorization": f"Bearer {token}"}
        async with websockets.connect(url, additional_headers=headers) as ws:
            self._log(f"[Puente MCP] Conectado a {url}")
            self._status("Puente MCP: Conectado", "green")
            send_lock = asyncio.Lock()

            async def _dispatch(msg: dict) -> None:
                req_id = msg.get("id")
                if not req_id:
                    return
                try:
                    result = await self.handle(msg)
                    payload = {"id": req_id, "result": result}
                except Exception as exc:
                    self._log(f"[Puente MCP] Error en {msg.get('method')}: {exc}")
                    payload = {"id": req_id, "error": str(exc)}
                try:
                    async with send_lock:
                        await ws.send(json.dumps(payload))
                except Exception:
                    # Conexión caída mientras respondíamos; run_forever reconecta.
                    pass

            async for raw in ws:
                if self._stop_event and self._stop_event.is_set():
                    break
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if not isinstance(msg, dict) or msg.get("type") in ("hello", "pong"):
                    continue
                if not msg.get("id"):
                    continue
                # Atender en paralelo: preabrir varios MCP o una llamada lenta
                # no debe bloquear el resto de mensajes del puente.
                task = asyncio.create_task(_dispatch(msg))
                self._bg_tasks.add(task)
                task.add_done_callback(self._bg_tasks.discard)

    async def run_forever(self, stop_event: asyncio.Event) -> None:
        self._stop_event = stop_event
        backoff = 2
        keepalive_task = asyncio.create_task(self._keepalive_loop())
        try:
            while not stop_event.is_set():
                try:
                    await self.run_once()
                    backoff = 2
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    if stop_event.is_set():
                        break
                    self._log(f"[Puente MCP] Conexión caída: {exc}; reintentando en {backoff}s")
                    self._status("Puente MCP: Reconectando...", "orange")
                    try:
                        await asyncio.wait_for(stop_event.wait(), timeout=backoff)
                    except asyncio.TimeoutError:
                        pass
                    backoff = min(backoff * 2, 60)
        finally:
            keepalive_task.cancel()
            try:
                await keepalive_task
            except BaseException:
                pass
            for task in list(self._bg_tasks):
                task.cancel()
            if self._bg_tasks:
                await asyncio.gather(*list(self._bg_tasks), return_exceptions=True)
            await self.close_all_sessions()
            self._status("Puente MCP: Inactivo", "gray")


class MCPBridgeRunner:
    """Ejecuta MCPBridgeAgent en un hilo en segundo plano con su propio loop asyncio."""

    def __init__(
        self,
        server_url: str,
        token_provider: Callable[[], Optional[str]],
        allowlist_path: str | Path,
        on_log: Optional[Callable[[str], None]] = None,
        on_status: Optional[Callable[[str, str], None]] = None,
    ):
        env_override = os.environ.get("KOGNITO_AGENT_ALLOWLIST", "").strip()
        resolved_path = Path(env_override) if env_override else Path(allowlist_path)
        self.agent = MCPBridgeAgent(
            server_url=server_url,
            token_provider=token_provider,
            allowlist_path=resolved_path,
            on_log=on_log,
            on_status=on_status,
        )
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._task: Optional[asyncio.Task] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="KognitoMCPBridge")
        self._thread.start()

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        self._stop_event = asyncio.Event()
        self._task = loop.create_task(self.agent.run_forever(self._stop_event))
        try:
            loop.run_until_complete(self._task)
        except asyncio.CancelledError:
            pass
        finally:
            loop.close()
            self._loop = None

    def stop(self) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            def _cancel():
                if self._stop_event is not None:
                    self._stop_event.set()
                if self._task is not None and not self._task.done():
                    self._task.cancel()
            try:
                loop.call_soon_threadsafe(_cancel)
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self._thread = None
