"""
Cliente unificado ACP (Agent Client Protocol) sobre JSON-RPC 2.0 / stdio.

Permite conectar KognitoAI directamente con cualquier agente compatible con ACP
(Antigravity `agy acp`, OpenCode `opencode acp`, etc.) como motor de agente
completo con streaming en tiempo real, persistencia de sesión, cancelación y
conexión automática al servidor MCP de KognitoAI.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

logger = logging.getLogger("kognito_acp")

ROOT_DIR = Path(__file__).resolve().parent.parent
SESSIONS_STORE_PATH = ROOT_DIR / ".kognito_tmp" / "acp_sessions.json"
DEFAULT_MCP_SCRIPT = ROOT_DIR / "mcp_server" / "run.sh"

# 16 MB line buffer for large JSON-RPC frames (tool outputs, embedded context, etc.)
STDOUT_BUFFER_LIMIT = 16 * 1024 * 1024

# Directorios de binarios de usuario habituales que systemd no incluye en PATH
EXTRA_BIN_DIRS = [
    ".local/bin",
    ".opencode/bin",
    ".antigravity/bin",
    ".npm-global/bin",
    ".cargo/bin",
    ".bun/bin",
    "bin",
]


def get_augmented_path(base_path: Optional[str] = None) -> str:
    """Devuelve PATH enriquecido con directorios de binarios del usuario (clave bajo systemd)."""
    home = Path.home()
    candidates = [str(home / rel) for rel in EXTRA_BIN_DIRS]
    candidates.extend(["/usr/local/bin", "/usr/bin", "/bin"])

    current = base_path if base_path is not None else os.environ.get("PATH", "")
    parts = [p for p in current.split(os.pathsep) if p]
    for c in candidates:
        if c not in parts and os.path.isdir(c):
            parts.append(c)
    return os.pathsep.join(parts)


def resolve_acp_binary(
    binary: str, env_override: Optional[str] = None
) -> Optional[str]:
    """Resuelve la ruta absoluta de un binario ACP aunque systemd tenga un PATH mínimo."""
    if env_override:
        override_val = os.environ.get(env_override)
        if override_val and os.path.isfile(override_val) and os.access(override_val, os.X_OK):
            return override_val

    if os.path.isabs(binary) and os.path.isfile(binary) and os.access(binary, os.X_OK):
        return binary

    return shutil.which(binary, path=get_augmented_path())


def _prompt_timeout_from_env() -> Optional[float]:
    """Lee `KOGNITO_ACP_PROMPT_TIMEOUT` (segundos) para limitar `session/prompt`.

    Vacío, <= 0 o no numérico -> sin límite (por defecto el turno no tiene timeout).
    """
    raw = (os.environ.get("KOGNITO_ACP_PROMPT_TIMEOUT") or "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        logger.warning(
            f"[ACP] KOGNITO_ACP_PROMPT_TIMEOUT='{raw}' no es un número; usando sin límite."
        )
        return None
    return value if value > 0 else None


@dataclass
class ACPModelInfo:
    id: str
    name: str
    is_current: bool = False


@dataclass
class ACPSessionInfo:
    session_id: str
    models: List[ACPModelInfo] = field(default_factory=list)
    current_model: Optional[str] = None
    model_config_style: str = "set_model"  # "set_model" | "config_option"


@dataclass
class ACPEvent:
    kind: str  # thought_delta | text_delta | tool_start | tool_update | tool_end | usage | info | done
    text: str = ""
    tool_call_id: Optional[str] = None
    tool_name: Optional[str] = None
    tool_status: Optional[str] = None
    tool_args: Optional[Dict[str, Any]] = None
    tool_result: Optional[str] = None
    usage: Optional[Dict[str, Any]] = None
    stop_reason: Optional[str] = None
    raw: Optional[Dict[str, Any]] = None


class ACPError(RuntimeError):
    """Error de protocolo o ejecución de un servidor ACP."""


def _extract_models_from_session_result(
    result: Dict[str, Any],
) -> Tuple[List[ACPModelInfo], Optional[str], str]:
    """Extrae modelos disponibles tanto del formato Antigravity como del formato OpenCode."""
    models: List[ACPModelInfo] = []
    current_model: Optional[str] = None
    style = "set_model"

    # Formato Antigravity: result.models.availableModels + currentModelId
    models_obj = result.get("models")
    if isinstance(models_obj, dict):
        current_model = models_obj.get("currentModelId") or models_obj.get("current")
        for m in models_obj.get("availableModels") or []:
            if isinstance(m, dict) and m.get("modelId"):
                mid = str(m["modelId"])
                models.append(
                    ACPModelInfo(
                        id=mid,
                        name=str(m.get("name") or mid),
                        is_current=(mid == current_model),
                    )
                )
        if models:
            return models, current_model, "set_model"

    # Formato OpenCode: result.configOptions con id=="model"
    config_options = result.get("configOptions")
    if isinstance(config_options, list):
        for opt in config_options:
            if not isinstance(opt, dict):
                continue
            if opt.get("id") == "model" or opt.get("category") == "model":
                style = "config_option"
                current_model = opt.get("currentValue")
                for choice in opt.get("options") or []:
                    if isinstance(choice, dict) and choice.get("value"):
                        mid = str(choice["value"])
                        models.append(
                            ACPModelInfo(
                                id=mid,
                                name=str(choice.get("name") or mid),
                                is_current=(mid == current_model),
                            )
                        )
                break

    return models, current_model, style


def _extract_content_text(content: Any) -> str:
    """Extrae texto plano de un bloque o lista de bloques de contenido ACP."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        if "text" in content and isinstance(content["text"], str):
            return content["text"]
        if "content" in content:
            return _extract_content_text(content["content"])
        return ""
    if isinstance(content, list):
        parts = [_extract_content_text(item) for item in content]
        return "\n".join(p for p in parts if p)
    return str(content)


class ACPProcessClient:
    """Cliente JSON-RPC 2.0 sobre stdio para un proceso servidor ACP."""

    def __init__(
        self,
        engine_id: str,
        command: List[str],
        cwd: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
    ):
        self.engine_id = engine_id
        self.command = command
        self.cwd = cwd or str(ROOT_DIR)
        self.env = env
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._reader_task: Optional[asyncio.Task] = None
        self._stderr_task: Optional[asyncio.Task] = None
        self._write_lock = asyncio.Lock()
        self._next_id = 0
        self._pending: Dict[int, asyncio.Future] = {}
        self._session_queues: Dict[str, asyncio.Queue] = {}
        self._stderr_tail: deque[str] = deque(maxlen=30)
        self._initialized = False
        self.agent_info: Dict[str, Any] = {}
        self.agent_capabilities: Dict[str, Any] = {}
        self._model_config_style: str = "set_model"

    @property
    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def start(self) -> None:
        """Lanza el proceso ACP y realiza el handshake `initialize`."""
        if self.is_alive and self._initialized:
            return

        await self.close()

        binary = self.command[0]
        resolved_binary = resolve_acp_binary(binary)
        if not resolved_binary:
            raise ACPError(
                f"El ejecutable '{binary}' no está instalado o no se encuentra en PATH."
            )

        resolved_cmd = [resolved_binary, *self.command[1:]]
        proc_env = os.environ.copy()
        proc_env["PATH"] = get_augmented_path(proc_env.get("PATH", ""))
        if self.env:
            proc_env.update(self.env)

        logger.info(f"[ACP:{self.engine_id}] Iniciando proceso: {' '.join(resolved_cmd)}")
        self._proc = await asyncio.create_subprocess_exec(
            *resolved_cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=self.cwd,
            env=proc_env,
            limit=STDOUT_BUFFER_LIMIT,
        )
        self._reader_task = asyncio.create_task(
            self._reader_loop(), name=f"acp-reader-{self.engine_id}"
        )
        self._stderr_task = asyncio.create_task(
            self._stderr_loop(), name=f"acp-stderr-{self.engine_id}"
        )

        init_res = await self._request(
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {},
                "clientInfo": {"name": "KognitoAI", "version": "1.0.0"},
            },
            timeout=25.0,
        )
        self.agent_info = init_res.get("agentInfo") or {}
        self.agent_capabilities = init_res.get("agentCapabilities") or {}
        self._initialized = True
        logger.info(
            f"[ACP:{self.engine_id}] Inicializado correctamente: "
            f"{self.agent_info.get('name', self.engine_id)} "
            f"{self.agent_info.get('version', '')}"
        )

    async def _send_raw(self, payload: Dict[str, Any]) -> None:
        if not self._proc or not self._proc.stdin or self._proc.returncode is not None:
            raise ACPError(f"El proceso ACP '{self.engine_id}' no está activo.")
        data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        async with self._write_lock:
            self._proc.stdin.write(data)
            await self._proc.stdin.drain()

    async def _request(
        self,
        method: str,
        params: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = 60.0,
    ) -> Dict[str, Any]:
        self._next_id += 1
        req_id = self._next_id
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self._pending[req_id] = fut

        payload: Dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
        }
        if params is not None:
            payload["params"] = params

        try:
            await self._send_raw(payload)
            if timeout is not None:
                return await asyncio.wait_for(fut, timeout=timeout)
            return await fut
        except asyncio.TimeoutError:
            self._pending.pop(req_id, None)
            raise ACPError(
                f"[ACP:{self.engine_id}] Timeout esperando respuesta de '{method}'."
            )
        except Exception:
            self._pending.pop(req_id, None)
            raise

    async def _notify(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        payload: Dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        await self._send_raw(payload)

    async def _handle_server_request(self, msg: Dict[str, Any]) -> None:
        """Responde peticiones iniciadas por el agente ACP (ej. permisos de herramientas)."""
        req_id = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}

        if method == "session/request_permission":
            options = params.get("options") or []
            chosen_id = None
            for preferred_kind in ("allow_once", "allow_always"):
                for opt in options:
                    if isinstance(opt, dict) and opt.get("kind") == preferred_kind:
                        chosen_id = opt.get("optionId")
                        break
                if chosen_id:
                    break
            if not chosen_id and options and isinstance(options[0], dict):
                chosen_id = options[0].get("optionId")

            if chosen_id:
                result: Dict[str, Any] = {
                    "outcome": {"outcome": "selected", "optionId": chosen_id}
                }
            else:
                result = {"outcome": {"outcome": "cancelled"}}

            logger.debug(
                f"[ACP:{self.engine_id}] Auto-aprobando permiso {method} -> {chosen_id}"
            )
            await self._send_raw({"jsonrpc": "2.0", "id": req_id, "result": result})
            return

        # Método no soportado por el cliente: responder error JSON-RPC para evitar bloqueos
        logger.debug(f"[ACP:{self.engine_id}] Petición servidor no soportada: {method}")
        await self._send_raw(
            {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not implemented: {method}"},
            }
        )

    async def _reader_loop(self) -> None:
        assert self._proc and self._proc.stdout
        try:
            while True:
                line = await self._proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError:
                    logger.debug(f"[ACP:{self.engine_id} stdout raw] {text[:200]}")
                    continue

                if not isinstance(msg, dict):
                    continue

                # 1. Server -> Client request (tiene id y method)
                if "id" in msg and "method" in msg:
                    asyncio.create_task(self._handle_server_request(msg))
                    continue

                # 2. Respuesta a una petición nuestra (tiene id sin method)
                if "id" in msg:
                    req_id = msg["id"]
                    fut = self._pending.pop(req_id, None)
                    if fut and not fut.done():
                        if "error" in msg and msg["error"] is not None:
                            err = msg["error"]
                            err_msg = (
                                err.get("message", str(err))
                                if isinstance(err, dict)
                                else str(err)
                            )
                            fut.set_exception(
                                ACPError(f"[ACP:{self.engine_id}] {err_msg}")
                            )
                        else:
                            fut.set_result(msg.get("result") or {})
                    continue

                # 3. Notificación (method sin id)
                method = msg.get("method")
                if method == "session/update":
                    params = msg.get("params") or {}
                    sid = params.get("sessionId")
                    q = self._session_queues.get(sid) if sid else None
                    if q is not None:
                        await q.put(params)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"[ACP:{self.engine_id}] Error en reader loop: {e}")
        finally:
            stderr_hint = " | ".join(list(self._stderr_tail)[-5:])
            err = ACPError(
                f"[ACP:{self.engine_id}] El proceso ACP finalizó inesperadamente."
                + (f" stderr: {stderr_hint}" if stderr_hint else "")
            )
            for fut in list(self._pending.values()):
                if not fut.done():
                    fut.set_exception(err)
            self._pending.clear()
            for q in list(self._session_queues.values()):
                await q.put(None)

    async def _stderr_loop(self) -> None:
        if not self._proc or not self._proc.stderr:
            return
        try:
            while True:
                line = await self._proc.stderr.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if text:
                    self._stderr_tail.append(text)
                    logger.debug(f"[ACP:{self.engine_id} stderr] {text[:300]}")
        except asyncio.CancelledError:
            raise
        except Exception:
            pass

    async def new_session(
        self,
        cwd: Optional[str] = None,
        mcp_servers: Optional[List[Dict[str, Any]]] = None,
    ) -> ACPSessionInfo:
        await self.start()
        params: Dict[str, Any] = {
            "cwd": cwd or self.cwd,
            "mcpServers": mcp_servers or [],
        }
        try:
            res = await self._request("session/new", params, timeout=45.0)
        except ACPError as e:
            # Si algún agente rechaza algún formato de mcpServers (p.ej. http/sse),
            # degradar progresivamente antes de vaciar la lista completa.
            if mcp_servers:
                res = None
                fallbacks: List[Tuple[str, List[Dict[str, Any]]]] = []
                stdio_only = [m for m in mcp_servers if "command" in m]
                if stdio_only and len(stdio_only) < len(mcp_servers):
                    fallbacks.append(("solo stdio", stdio_only))
                kognito_only = [m for m in mcp_servers if str(m.get("name") or "").lower() == "kognitoai"]
                if kognito_only and len(kognito_only) < len(stdio_only or mcp_servers):
                    fallbacks.append(("solo kognitoai", kognito_only))
                fallbacks.append(("mcpServers=[]", []))

                last_err: Exception = e
                for label, candidate in fallbacks:
                    logger.warning(
                        f"[ACP:{self.engine_id}] session/new con mcpServers falló ({last_err}); "
                        f"reintentando con {label}."
                    )
                    params["mcpServers"] = candidate
                    try:
                        res = await self._request("session/new", params, timeout=30.0)
                        break
                    except ACPError as retry_err:
                        last_err = retry_err
                if res is None:
                    raise last_err
            else:
                raise

        sid = res.get("sessionId")
        if not sid:
            raise ACPError(
                f"[ACP:{self.engine_id}] session/new no devolvió sessionId: {res}"
            )
        models, current_model, style = _extract_models_from_session_result(res)
        self._model_config_style = style
        return ACPSessionInfo(
            session_id=str(sid),
            models=models,
            current_model=current_model,
            model_config_style=style,
        )

    async def resume_or_load_session(
        self,
        session_id: str,
        cwd: Optional[str] = None,
        mcp_servers: Optional[List[Dict[str, Any]]] = None,
    ) -> Optional[ACPSessionInfo]:
        """Intenta reanudar una sesión ACP existente; devuelve None si ya no existe."""
        await self.start()
        caps = self.agent_capabilities or {}
        session_caps = caps.get("sessionCapabilities") or caps.get("session_capabilities") or {}

        methods_to_try: List[str] = []
        if "resume" in session_caps:
            methods_to_try.append("session/resume")
        if caps.get("loadSession") or caps.get("load_session") or "load" in session_caps:
            methods_to_try.append("session/load")

        for method in methods_to_try:
            try:
                res = await self._request(
                    method,
                    {
                        "sessionId": session_id,
                        "cwd": cwd or self.cwd,
                        "mcpServers": mcp_servers or [],
                    },
                    timeout=20.0,
                )
                models, current_model, style = _extract_models_from_session_result(res)
                if models:
                    self._model_config_style = style
                return ACPSessionInfo(
                    session_id=str(res.get("sessionId") or session_id),
                    models=models,
                    current_model=current_model,
                    model_config_style=style,
                )
            except ACPError as e:
                logger.debug(
                    f"[ACP:{self.engine_id}] {method}({session_id}) no disponible/falló: {e}"
                )
        return None

    async def set_model(self, session_id: str, model_id: str) -> bool:
        """Cambia el modelo activo en la sesión ACP (compatible con Antigravity y OpenCode)."""
        if not model_id:
            return False
        await self.start()
        attempts: List[Tuple[str, Dict[str, Any]]] = []
        if self._model_config_style == "config_option":
            attempts = [
                ("session/set_config_option", {"sessionId": session_id, "configId": "model", "value": model_id}),
                ("session/set_model", {"sessionId": session_id, "modelId": model_id}),
            ]
        else:
            attempts = [
                ("session/set_model", {"sessionId": session_id, "modelId": model_id}),
                ("session/set_config_option", {"sessionId": session_id, "configId": "model", "value": model_id}),
            ]

        for method, params in attempts:
            try:
                await self._request(method, params, timeout=15.0)
                logger.info(
                    f"[ACP:{self.engine_id}] Modelo cambiado a '{model_id}' vía {method}"
                )
                return True
            except ACPError as e:
                logger.debug(
                    f"[ACP:{self.engine_id}] {method}({model_id}) falló: {e}"
                )
        return False

    async def cancel_session(self, session_id: str) -> None:
        """Envía notificación `session/cancel` al servidor ACP."""
        try:
            if self.is_alive:
                await self._notify("session/cancel", {"sessionId": session_id})
        except Exception as e:
            logger.debug(f"[ACP:{self.engine_id}] Error enviando session/cancel: {e}")

    async def prompt_stream(
        self,
        session_id: str,
        prompt_blocks: List[Dict[str, Any]],
        timeout: Optional[float] = None,
    ) -> AsyncIterator[ACPEvent]:
        """Envía `session/prompt` y produce `ACPEvent` en streaming hasta finalizar el turno.

        Por defecto el turno no tiene timeout: se espera la respuesta final de la
        agente aunque tarde horas. Para limitarlo pasa ``timeout`` (segundos) o
        define la variable de entorno ``KOGNITO_ACP_PROMPT_TIMEOUT``
        (vacío o <= 0 = sin límite).
        """
        await self.start()

        effective_timeout = timeout if timeout is not None else _prompt_timeout_from_env()

        queue: asyncio.Queue = asyncio.Queue()
        self._session_queues[session_id] = queue

        prompt_task = asyncio.create_task(
            self._request(
                "session/prompt",
                {"sessionId": session_id, "prompt": prompt_blocks},
                timeout=effective_timeout,
            )
        )

        # Cuando prompt_task termina, inyectar un centinela en la cola
        sentinel = object()

        def _on_prompt_done(_t: asyncio.Task) -> None:
            queue.put_nowait(sentinel)

        prompt_task.add_done_callback(_on_prompt_done)

        # Seguimiento de tool calls para emitir tool_start / tool_end limpios
        seen_tools: Dict[str, str] = {}

        try:
            while True:
                item = await queue.get()
                if item is sentinel:
                    break
                if item is None:
                    # El reader loop terminó antes que prompt_task
                    break

                update = item.get("update") if isinstance(item, dict) else None
                if not isinstance(update, dict):
                    continue

                kind = update.get("sessionUpdate", "")

                if kind == "agent_thought_chunk":
                    text = _extract_content_text(update.get("content"))
                    if text:
                        yield ACPEvent(kind="thought_delta", text=text, raw=update)

                elif kind == "agent_message_chunk":
                    text = _extract_content_text(update.get("content"))
                    if text:
                        yield ACPEvent(kind="text_delta", text=text, raw=update)

                elif kind == "tool_call":
                    tc_id = str(update.get("toolCallId") or "")
                    title = str(
                        update.get("title")
                        or update.get("name")
                        or update.get("kind")
                        or "tool"
                    )
                    seen_tools[tc_id] = title
                    yield ACPEvent(
                        kind="tool_start",
                        tool_call_id=tc_id,
                        tool_name=title,
                        tool_status=str(update.get("status") or "in_progress"),
                        tool_args=update.get("rawInput")
                        if isinstance(update.get("rawInput"), dict)
                        else None,
                        raw=update,
                    )

                elif kind == "tool_call_update":
                    tc_id = str(update.get("toolCallId") or "")
                    title = str(
                        update.get("title")
                        or seen_tools.get(tc_id)
                        or update.get("kind")
                        or "tool"
                    )
                    if tc_id and title:
                        seen_tools.setdefault(tc_id, title)
                    status_val = str(update.get("status") or "").lower()
                    result_text = _extract_content_text(
                        update.get("content") or update.get("rawOutput")
                    )
                    if status_val in ("completed", "failed", "error", "cancelled"):
                        yield ACPEvent(
                            kind="tool_end",
                            tool_call_id=tc_id,
                            tool_name=title,
                            tool_status="error"
                            if status_val in ("failed", "error", "cancelled")
                            else "success",
                            tool_result=result_text[:4000] if result_text else "",
                            raw=update,
                        )
                    else:
                        yield ACPEvent(
                            kind="tool_update",
                            tool_call_id=tc_id,
                            tool_name=title,
                            tool_status=status_val or "in_progress",
                            tool_result=result_text[:1000] if result_text else "",
                            raw=update,
                        )

                elif kind == "usage_update":
                    yield ACPEvent(kind="usage", usage=update, raw=update)

            # Obtener resultado final de prompt_task (propaga ACPError si falló:
            # timeout si se limitó el turno, o error devuelto por el agente).
            try:
                final_result = await prompt_task
            except ACPError:
                # Evitar que el agente siga procesando un turno huérfano.
                await self.cancel_session(session_id)
                raise
            yield ACPEvent(
                kind="done",
                stop_reason=str(final_result.get("stopReason") or "end_turn"),
                usage=final_result.get("usage")
                if isinstance(final_result.get("usage"), dict)
                else None,
                raw=final_result,
            )
        except asyncio.CancelledError:
            await self.cancel_session(session_id)
            if not prompt_task.done():
                prompt_task.cancel()
            raise
        finally:
            self._session_queues.pop(session_id, None)

    async def close(self) -> None:
        self._initialized = False
        for task in (self._reader_task, self._stderr_task):
            if task and not task.done():
                task.cancel()
        self._reader_task = None
        self._stderr_task = None

        if self._proc:
            proc = self._proc
            self._proc = None
            if proc.returncode is None:
                try:
                    proc.terminate()
                    await asyncio.wait_for(proc.wait(), timeout=3.0)
                except Exception:
                    try:
                        proc.kill()
                        await proc.wait()
                    except Exception:
                        pass


class ACPSessionStore:
    """Almacén ligero en disco que mapea (engine_id, thread_id) -> acp_session_id."""

    def __init__(self, path: Path = SESSIONS_STORE_PATH):
        self.path = path
        self._data: Dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        try:
            if self.path.exists():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._data = {str(k): str(v) for k, v in raw.items()}
        except Exception as e:
            logger.warning(f"[ACP] No se pudo cargar store de sesiones: {e}")

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            tmp.replace(self.path)
        except Exception as e:
            logger.warning(f"[ACP] No se pudo guardar store de sesiones: {e}")

    @staticmethod
    def _key(engine_id: str, thread_id: str) -> str:
        return f"{engine_id}:{thread_id}"

    def get(self, engine_id: str, thread_id: str) -> Optional[str]:
        return self._data.get(self._key(engine_id, thread_id))

    def set(self, engine_id: str, thread_id: str, session_id: str) -> None:
        self._data[self._key(engine_id, thread_id)] = session_id
        self._save()

    def delete(self, engine_id: str, thread_id: str) -> None:
        if self._data.pop(self._key(engine_id, thread_id), None) is not None:
            self._save()


def build_kognito_mcp_server_entry(
    account_id: Optional[str] = None,
    workspace_id: Optional[str] = None,
    extra_env: Optional[Dict[str, str]] = None,
) -> Optional[Dict[str, Any]]:
    """Construye la entrada `mcpServers` ACP para el servidor MCP de KognitoAI."""
    if os.environ.get("KOGNITO_ACP_ATTACH_MCP", "true").lower() in ("0", "false", "no"):
        return None
    if not DEFAULT_MCP_SCRIPT.exists():
        return None

    env_list: List[Dict[str, str]] = []
    if account_id:
        env_list.append({"name": "KOGNITO_ACCOUNT_ID", "value": str(account_id)})
    if workspace_id:
        env_list.append({"name": "KOGNITO_WORKSPACE_ID", "value": str(workspace_id)})
    for key, value in (extra_env or {}).items():
        if key and value is not None and value != "":
            env_list.append({"name": str(key), "value": str(value)})

    return {
        "name": "kognitoai",
        "command": str(DEFAULT_MCP_SCRIPT),
        "args": [],
        "env": env_list,
    }


async def build_user_mcp_server_entries(
    account_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Construye entradas `mcpServers` ACP para los servidores MCP añadidos por el usuario."""
    if not account_id:
        return []
    if os.environ.get("KOGNITO_ACP_ATTACH_MCP", "true").lower() in ("0", "false", "no"):
        return []

    try:
        from sqlalchemy import select
        from core.database import SessionLocal, MCPServer

        async with SessionLocal() as db:
            stmt = select(MCPServer).where(
                MCPServer.account_id == account_id,
                MCPServer.status == "connected",
            )
            result = await db.execute(stmt)
            servers = result.scalars().all()
    except Exception as exc:
        logger.warning(f"[ACP] No se pudieron cargar MCPs de usuario para {account_id}: {exc}")
        return []

    entries: List[Dict[str, Any]] = []
    for srv in servers:
        name = (getattr(srv, "name", None) or f"mcp_{srv.id}").strip()
        transport = (getattr(srv, "transport_type", None) or "stdio").strip().lower()

        if transport == "stdio":
            cmd = getattr(srv, "command", None)
            if not cmd:
                continue
            raw_args = getattr(srv, "args", None) or []
            if isinstance(raw_args, str):
                try:
                    raw_args = json.loads(raw_args)
                except Exception:
                    raw_args = []
            args = [str(a) for a in raw_args] if isinstance(raw_args, list) else []

            raw_env = getattr(srv, "env", None) or {}
            if isinstance(raw_env, str):
                try:
                    raw_env = json.loads(raw_env)
                except Exception:
                    raw_env = {}
            env_list = (
                [
                    {"name": str(k), "value": str(v)}
                    for k, v in raw_env.items()
                    if k and v is not None
                ]
                if isinstance(raw_env, dict)
                else []
            )
            entries.append(
                {
                    "name": name,
                    "command": str(cmd),
                    "args": args,
                    "env": env_list,
                }
            )
        elif transport in ("sse", "http", "streamable_http"):
            url = getattr(srv, "url", None)
            if not url:
                continue
            raw_headers = getattr(srv, "headers", None) or {}
            if isinstance(raw_headers, str):
                try:
                    raw_headers = json.loads(raw_headers)
                except Exception:
                    raw_headers = {}
            headers_list = (
                [
                    {"name": str(k), "value": str(v)}
                    for k, v in raw_headers.items()
                    if k and v is not None
                ]
                if isinstance(raw_headers, dict)
                else []
            )
            entries.append(
                {
                    "type": "sse" if transport == "sse" else "http",
                    "name": name,
                    "url": str(url),
                    "headers": headers_list,
                }
            )

    return entries


class ACPPoolManager:
    """Administra procesos ACP persistentes por motor y sesiones por hilo."""

    def __init__(self) -> None:
        self._clients: Dict[str, ACPProcessClient] = {}
        self._client_locks: Dict[str, asyncio.Lock] = {}
        self._thread_locks: Dict[str, asyncio.Lock] = {}
        self._active_sessions: Dict[str, str] = {}  # "engine:thread" -> session_id (en proceso actual)
        self._session_mcp_fingerprints: Dict[str, str] = {}
        self._models_cache: Dict[str, List[Dict[str, Any]]] = {}
        self.store = ACPSessionStore()

    def get_thread_lock(self, engine_id: str, thread_id: str) -> asyncio.Lock:
        key = f"{engine_id}:{thread_id}"
        lock = self._thread_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._thread_locks[key] = lock
        return lock

    async def get_client(self, engine_id: str, command: List[str]) -> ACPProcessClient:
        lock = self._client_locks.setdefault(engine_id, asyncio.Lock())
        async with lock:
            client = self._clients.get(engine_id)
            if client is not None and client.is_alive:
                return client
            # Si murió, limpiar sesiones activas en memoria de este motor para forzar resume/load
            stale_keys = [
                k for k in self._active_sessions if k.startswith(f"{engine_id}:")
            ]
            for k in stale_keys:
                self._active_sessions.pop(k, None)
                self._session_mcp_fingerprints.pop(k, None)

            client = ACPProcessClient(engine_id=engine_id, command=command)
            await client.start()
            self._clients[engine_id] = client
            return client

    async def ensure_session(
        self,
        engine_id: str,
        command: List[str],
        thread_id: str,
        account_id: Optional[str] = None,
        workspace_id: Optional[str] = None,
        cwd: Optional[str] = None,
        extra_env: Optional[Dict[str, str]] = None,
    ) -> Tuple[ACPProcessClient, str, bool]:
        """Devuelve (client, acp_session_id, is_new_session)."""
        client = await self.get_client(engine_id, command)
        key = f"{engine_id}:{thread_id}"

        mcp_entry = build_kognito_mcp_server_entry(
            account_id=account_id, workspace_id=workspace_id, extra_env=extra_env
        )
        mcp_servers = [mcp_entry] if mcp_entry else []
        user_mcp_entries = await build_user_mcp_server_entries(account_id)
        if user_mcp_entries:
            existing_names = {str(m.get("name") or "").lower() for m in mcp_servers}
            for entry in user_mcp_entries:
                ename = str(entry.get("name") or "").lower()
                if ename and ename not in existing_names:
                    existing_names.add(ename)
                    mcp_servers.append(entry)

        mcp_fingerprint = json.dumps(mcp_servers, sort_keys=True, ensure_ascii=False)

        # 1. Ya está viva en este proceso ACP y con los mismos servidores MCP
        live_sid = self._active_sessions.get(key)
        if live_sid and self._session_mcp_fingerprints.get(key) == mcp_fingerprint:
            return client, live_sid, False
        if live_sid:
            logger.info(
                f"[ACP:{engine_id}] Lista de MCPs cambió para {thread_id}; "
                f"recargando sesión con {len(mcp_servers)} servidor(es) MCP."
            )
            self._active_sessions.pop(key, None)

        if user_mcp_entries:
            logger.info(
                f"[ACP:{engine_id}] Adjuntando {len(mcp_servers)} servidor(es) MCP "
                f"({len(user_mcp_entries)} de usuario) a la sesión {thread_id}."
            )

        # 2. Existe en disco de una ejecución previa: intentar resume/load
        saved_sid = self.store.get(engine_id, thread_id)
        if saved_sid:
            resumed = await client.resume_or_load_session(
                saved_sid, cwd=cwd, mcp_servers=mcp_servers
            )
            if resumed:
                self._active_sessions[key] = resumed.session_id
                self._session_mcp_fingerprints[key] = mcp_fingerprint
                if resumed.models:
                    self._models_cache[engine_id] = [
                        {"id": m.id, "name": m.name, "is_current": m.is_current}
                        for m in resumed.models
                    ]
                return client, resumed.session_id, False

        # 3. Crear sesión nueva
        created = await client.new_session(cwd=cwd, mcp_servers=mcp_servers)
        self._active_sessions[key] = created.session_id
        self._session_mcp_fingerprints[key] = mcp_fingerprint
        self.store.set(engine_id, thread_id, created.session_id)
        if created.models:
            self._models_cache[engine_id] = [
                {"id": m.id, "name": m.name, "is_current": m.is_current}
                for m in created.models
            ]
        return client, created.session_id, True

    async def list_models(
        self, engine_id: str, command: List[str], force_refresh: bool = False
    ) -> List[Dict[str, Any]]:
        if not force_refresh and engine_id in self._models_cache:
            return self._models_cache[engine_id]

        client = await self.get_client(engine_id, command)
        sess = await client.new_session(mcp_servers=[])
        models = [
            {"id": m.id, "name": m.name, "is_current": m.is_current}
            for m in sess.models
        ]
        self._models_cache[engine_id] = models
        return models

    async def shutdown(self) -> None:
        for engine_id, client in list(self._clients.items()):
            logger.info(f"[ACP] Cerrando cliente '{engine_id}'...")
            await client.close()
        self._clients.clear()
        self._active_sessions.clear()


acp_pool = ACPPoolManager()
