"""Puente MCP para el motor nativo de KognitoAI (LiteLLM).

Los motores ACP (Antigravity / OpenCode) reciben el servidor MCP `kognitoai`
desde `core.acp_client.build_kognito_mcp_server_entry`, así que sus agentes
pueden consultar y modificar notas, tareas, documentos, memoria, calendario,
correos, etc. El motor nativo de KognitoAI (LiteLLM) no pasa por ACP y KogniBoard
solo le ofrecía pseudo-herramientas por etiquetas en el prompt.

Este módulo conecta el motor nativo con **dos** servidores MCP y fusiona sus
herramientas:

  - ``kognitoai``: herramientas nativas de KognitoAI (notas, tareas, RAG,
    memoria, calendario, correos, etc.).
  - ``kogniboard``: herramientas propias de la extensión (búsqueda semántica
    de actas, listado/lectura de actas, revisión de conversaciones pasadas,
    contexto de la empresa, creación de tareas del tablero, etc.).

Así los agentes con rol usan las mismas herramientas reales que cuando el motor
es Antigravity u OpenCode.

La conexión se reutiliza por contexto y se abre en una tarea en segundo plano,
igual que hace `core.mcp_manager.MCPManager`, para que la sesión anyio sobreviva
entre turnos sin reabrir el subproceso MCP cada vez.
"""

import asyncio
import logging
import os
import sys
from contextlib import AsyncExitStack
from datetime import timedelta
from typing import Any, Dict, List, Optional
from uuid import UUID

from langchain_core.tools import BaseTool

logger = logging.getLogger("kogniboard.mcp_bridge")

_DEFAULT_CALL_TIMEOUT = 150.0
_DEFAULT_CONNECT_TIMEOUT = 60.0
_DEFAULT_LIST_TIMEOUT = 90.0

# KognitoAI vuelve a comprobar este permiso dentro de cada herramienta reservada.
# KogniBoard filtra las herramientas para no administradores y siempre asocia
# la sesión MCP con la cuenta actual (nunca con una cuenta global de reserva).
ADMIN_ONLY_TOOL_NAMES = frozenset({"terminal_executor"})


def native_mcp_enabled() -> bool:
    """Indica si el motor nativo debe usar las herramientas de los MCP."""
    value = os.environ.get("KOGNIBOARD_NATIVE_MCP", "true")
    return str(value).strip().lower() not in ("0", "false", "no", "off")


def _float_env(name: str, default: float) -> float:
    try:
        raw = os.environ.get(name)
        return float(raw) if raw not in (None, "") else default
    except (TypeError, ValueError):
        return default


async def _is_account_admin(account_id: Optional[str]) -> bool:
    """Comprueba en KognitoAI si la cuenta actual tiene permisos de administrador."""
    if not account_id:
        return False

    try:
        from core.database import Account, SessionLocal

        account_uuid = UUID(str(account_id))
        async with SessionLocal() as db:
            account = await db.get(Account, account_uuid)
            return bool(account and account.is_admin)
    except (TypeError, ValueError):
        return False
    except Exception as exc:
        # No elevamos permisos si no se puede verificar la cuenta.
        logger.warning(f"[KogniBoard MCP] No se pudieron verificar permisos de administrador: {type(exc).__name__}")
        return False


def _merged_env(extra: Dict[str, Any]) -> Dict[str, str]:
    """Hereda el entorno del backend y aplica variables específicas del servidor MCP."""
    env: Dict[str, str] = {}
    try:
        env.update({str(k): str(v) for k, v in os.environ.items() if v is not None})
    except Exception:
        env = {}
    for key, value in extra.items():
        if value is not None and str(value) != "":
            env[str(key)] = str(value)
    return env


def _build_kognito_connection_spec(
    account_id: str,
    workspace_id: Optional[str],
) -> Optional[Dict[str, Any]]:
    """Reutiliza la misma entrada MCP que usan los motores ACP de KognitoAI."""
    try:
        from core.acp_client import build_kognito_mcp_server_entry
    except Exception as exc:  # pragma: no cover - depende del host KognitoAI
        logger.warning(f"[KogniBoard MCP] No se pudo importar el builder MCP de KognitoAI: {exc}")
        return None

    try:
        entry = build_kognito_mcp_server_entry(
            account_id=account_id,
            workspace_id=workspace_id,
        )
    except Exception as exc:
        logger.warning(f"[KogniBoard MCP] Error construyendo la entrada del servidor MCP: {exc}")
        return None

    if not entry or not entry.get("command"):
        return None

    extra: Dict[str, Any] = {}
    for item in entry.get("env") or []:
        if isinstance(item, dict) and item.get("name"):
            extra[str(item["name"])] = item.get("value")

    env = _merged_env(extra)

    # No heredar otra cuenta (p. ej. KOGNITO_ACCOUNT_ID del entorno global).
    # Las herramientas de administrador deben ver la identidad de este usuario.
    if account_id:
        env["KOGNITO_ACCOUNT_ID"] = str(account_id)
    else:
        env.pop("KOGNITO_ACCOUNT_ID", None)

    return {
        "command": str(entry["command"]),
        "args": list(entry.get("args") or []),
        "env": env,
        "cwd": None,
    }


def _build_boardroom_connection_spec(
    account_id: str,
    workspace_id: Optional[str],
    company_id: str,
) -> Optional[Dict[str, Any]]:
    """Servidor MCP propio de la extensión KogniBoard (herramientas de actas, etc.)."""
    try:
        from core.acp_client import ROOT_DIR as KOGNITO_ROOT
    except Exception:
        KOGNITO_ROOT = os.getcwd()

    root = str(KOGNITO_ROOT)
    backend_dir = os.path.join(root, "extensions", "kogniboard", "backend")
    if not os.path.isdir(backend_dir):
        logger.debug(
            "[KogniBoard MCP] No se encontró extensions/kogniboard instalada; "
            "se omite el MCP propio de la extensión."
        )
        return None

    env = _merged_env(
        {
            "KOGNITO_ACCOUNT_ID": account_id,
            "KOGNITO_WORKSPACE_ID": workspace_id,
            "KOGNIBOARD_ACCOUNT_ID": account_id,
            "KOGNIBOARD_WORKSPACE_ID": workspace_id,
            "KOGNIBOARD_COMPANY_ID": company_id,
            "PYTHONPATH": os.pathsep.join(
                x for x in [root, os.environ.get("PYTHONPATH", "")] if x
            ),
        }
    )

    return {
        "command": sys.executable,
        "args": ["-m", "extensions.kogniboard.backend.mcp_server"],
        "env": env,
        "cwd": root,
    }


def _sanitize_mcp_tools(
    tools: List[BaseTool],
    account_id: str,
    workspace_id: Optional[str],
) -> None:
    """Oculta y fija ``account_id``/``workspace_id`` en las herramientas MCP.

    El servidor MCP de KognitoAI valida el esquema *antes* de inyectar la cuenta,
    así que si el modelo omite ``account_id`` la llamada falla; y si lo inventa
    (por ejemplo con el workspace_id) opera sobre la cuenta equivocada. Aquí se
    quitan esos parámetros del esquema visible y se guarda el valor correcto en
    los metadatos para inyectarlo justo antes de invocar la herramienta.
    """
    trusted = {
        "account_id": str(account_id) if account_id else None,
        "workspace_id": str(workspace_id) if workspace_id else None,
    }

    for tool in tools:
        schema = getattr(tool, "args_schema", None)
        if not isinstance(schema, dict):
            continue
        props = schema.get("properties")
        if not isinstance(props, dict):
            continue

        inject: Dict[str, str] = {}
        for key, value in trusted.items():
            if key not in props:
                continue
            if value:
                inject[key] = value
            props.pop(key, None)

        required = schema.get("required")
        if isinstance(required, list):
            for key in list(required):
                if key in trusted:
                    required.remove(key)

        if inject:
            try:
                metadata = dict(getattr(tool, "metadata", None) or {})
                metadata["kogniboard_inject"] = inject
                tool.metadata = metadata
            except Exception:
                pass


class _Connection:
    """Estado de una sesión MCP persistente en segundo plano."""

    def __init__(self, key: str) -> None:
        self.key = key
        self.ready_event = asyncio.Event()
        self.stop_event = asyncio.Event()
        self.task: Optional[asyncio.Task] = None
        self.session: Any = None
        self.tools: List[BaseTool] = []
        self.error: Optional[BaseException] = None

    def is_alive(self) -> bool:
        if not (self.task and not self.task.done() and self.tools and not self.error):
            return False

        # Verificación barata de salud de los streams anyio (mismo criterio que
        # core.mcp_manager) para detectar subprocesos MCP caídos entre turnos.
        session = self.session
        write_stream = getattr(session, "_write_stream", None)
        if write_stream is not None:
            if getattr(write_stream, "_closed", False):
                return False
            try:
                if write_stream.statistics().open_receive_streams == 0:
                    return False
            except Exception:
                pass
        read_stream = getattr(session, "_read_stream", None)
        if read_stream is not None and getattr(read_stream, "_closed", False):
            return False
        return True


class KognitoNativeMCPBridge:
    """Gestiona las sesiones MCP que consume el motor nativo."""

    def __init__(self) -> None:
        self._connections: Dict[str, _Connection] = {}
        self._locks: Dict[str, asyncio.Lock] = {}

    def _lock(self, key: str) -> asyncio.Lock:
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    async def get_tools(
        self,
        account_id: str,
        workspace_id: Optional[str] = None,
        company_id: Optional[str] = None,
    ) -> List[BaseTool]:
        """Devuelve las herramientas de los MCP disponibles para el contexto dado."""
        if not native_mcp_enabled() or not account_id:
            return []

        tools: List[BaseTool] = []
        seen: set[str] = set()

        servers: List[tuple[str, str, Optional[Dict[str, Any]]]] = []
        kognito_key = f"kognitoai:{account_id}:{workspace_id or '-'}"
        servers.append(
            (
                kognito_key,
                "kognitoai",
                _build_kognito_connection_spec(account_id, workspace_id),
            )
        )
        if company_id:
            boardroom_key = f"boardroom:{account_id}:{workspace_id or '-'}:{company_id}"
            servers.append(
                (
                    boardroom_key,
                    "kogniboard",
                    _build_boardroom_connection_spec(account_id, workspace_id, company_id),
                )
            )

        for key, label, spec in servers:
            if spec is None:
                continue
            try:
                server_tools = await self._tools_for(key, label, spec)
            except Exception as exc:
                logger.warning(f"[KogniBoard MCP] Servidor '{label}' no disponible: {exc}")
                continue
            for tool in server_tools:
                name = getattr(tool, "name", "")
                if name and name in seen:
                    continue
                if name:
                    seen.add(name)
                tools.append(tool)

        return tools

    async def _tools_for(
        self,
        key: str,
        label: str,
        spec: Dict[str, Any],
    ) -> List[BaseTool]:
        async with self._lock(key):
            conn = self._connections.get(key)
            if conn is not None and conn.is_alive():
                return conn.tools

            if conn is not None:
                await self._disconnect(key)

            conn = await self._connect(key, label, spec)
            return conn.tools if conn is not None else []

    async def _connect(
        self,
        key: str,
        label: str,
        spec: Dict[str, Any],
    ) -> Optional[_Connection]:
        conn = _Connection(key)
        self._connections[key] = conn
        conn.task = asyncio.create_task(
            self._session_worker(conn, spec),
            name=f"kogniboard-mcp-{key}",
        )

        connect_timeout = _float_env("KOGNIBOARD_MCP_CONNECT_TIMEOUT", _DEFAULT_CONNECT_TIMEOUT)
        try:
            await asyncio.wait_for(conn.ready_event.wait(), timeout=connect_timeout)
        except asyncio.TimeoutError:
            logger.error(
                f"[KogniBoard MCP] Timeout ({connect_timeout:.0f}s) conectando al servidor MCP '{label}'."
            )
            await self._disconnect(key)
            return None

        if conn.error is not None or not conn.tools:
            logger.warning(
                f"[KogniBoard MCP] El servidor MCP '{label}' no expuso herramientas; "
                "se continuará sin él en este turno."
            )
            await self._disconnect(key)
            return None

        logger.info(
            f"[KogniBoard MCP] {len(conn.tools)} herramientas del servidor '{label}' "
            f"disponibles para el motor nativo (cuenta {spec.get('env', {}).get('KOGNITO_ACCOUNT_ID', '-')})."
        )
        return conn

    async def _session_worker(self, conn: _Connection, spec: Dict[str, Any]) -> None:
        try:
            from langchain_mcp_adapters.tools import load_mcp_tools
            from mcp import ClientSession
            from mcp.client.stdio import StdioServerParameters, stdio_client

            call_timeout = _float_env("KOGNIBOARD_MCP_CALL_TIMEOUT", _DEFAULT_CALL_TIMEOUT)
            connect_timeout = _float_env("KOGNIBOARD_MCP_CONNECT_TIMEOUT", _DEFAULT_CONNECT_TIMEOUT)
            list_timeout = _float_env("KOGNIBOARD_MCP_LIST_TIMEOUT", _DEFAULT_LIST_TIMEOUT)

            params_kwargs: Dict[str, Any] = {
                "command": spec["command"],
                "args": spec["args"],
                "env": spec["env"],
            }
            if spec.get("cwd"):
                params_kwargs["cwd"] = spec["cwd"]

            async with AsyncExitStack() as stack:
                read_stream, write_stream = await stack.enter_async_context(
                    stdio_client(StdioServerParameters(**params_kwargs))
                )
                session = await stack.enter_async_context(
                    ClientSession(
                        read_stream,
                        write_stream,
                        read_timeout_seconds=timedelta(seconds=call_timeout),
                    )
                )
                await asyncio.wait_for(session.initialize(), timeout=connect_timeout)
                tools = await asyncio.wait_for(load_mcp_tools(session), timeout=list_timeout)

                _sanitize_mcp_tools(
                    tools,
                    account_id=str(spec.get("env", {}).get("KOGNITO_ACCOUNT_ID") or ""),
                    workspace_id=spec.get("env", {}).get("KOGNITO_WORKSPACE_ID"),
                )

                for tool in tools:
                    # langchain-mcp-adapters puede devolver (texto, artefactos).
                    # KogniBoard normaliza ese resultado en `_stringify_tool_result`
                    # antes de crear el ToolMessage del turno.
                    if hasattr(tool, "response_format"):
                        try:
                            tool.response_format = "content"
                        except Exception:
                            pass

                conn.session = session
                conn.tools = tools
                conn.ready_event.set()

                await conn.stop_event.wait()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            conn.error = exc
            logger.warning(f"[KogniBoard MCP] Sesión {conn.key} terminó con error: {exc}")
        finally:
            conn.ready_event.set()

    async def _disconnect(self, key: str) -> None:
        conn = self._connections.pop(key, None)
        if conn is None:
            return

        conn.stop_event.set()
        task = conn.task
        if task is not None and not task.done():
            try:
                await asyncio.wait_for(task, timeout=10.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
            except Exception:
                pass

    async def disconnect_all(self) -> None:
        for key in list(self._connections.keys()):
            await self._disconnect(key)


# Instancia global compartida por todos los agentes con rol de KogniBoard.
kognito_mcp_bridge = KognitoNativeMCPBridge()


async def _get_user_mcp_tools(account_id: str) -> List[BaseTool]:
    """Obtiene las herramientas de los servidores MCP añadidos por el usuario en KognitoAI."""
    if not account_id:
        return []
    try:
        from core.database import SessionLocal
        from core.mcp_manager import mcp_manager
    except Exception as exc:
        logger.warning(f"[KogniBoard MCP] No se pudo importar mcp_manager de KognitoAI: {exc}")
        return []

    try:
        async with SessionLocal() as db:
            tools = await mcp_manager.get_tools_for_account(db, account_id)
            tools_list = list(tools or [])
            if tools_list:
                logger.info(
                    f"[KogniBoard MCP] {len(tools_list)} herramientas de MCPs del usuario "
                    f"disponibles para el motor nativo (cuenta {account_id})."
                )
            return tools_list
    except Exception as exc:
        logger.warning(f"[KogniBoard MCP] Error cargando MCPs del usuario ({account_id}): {exc}")
        return []


async def get_kognito_mcp_tools(
    account_id: str,
    workspace_id: Optional[str] = None,
    company_id: Optional[str] = None,
) -> List[BaseTool]:
    """Herramientas MCP (KognitoAI + KogniBoard + MCPs añadidos por el usuario) para el motor nativo."""
    if not native_mcp_enabled() or not account_id:
        return []
    base_tools = await kognito_mcp_bridge.get_tools(
        account_id=account_id,
        workspace_id=workspace_id,
        company_id=company_id,
    )
    user_tools = await _get_user_mcp_tools(account_id)

    seen = {getattr(t, "name", "") for t in base_tools if getattr(t, "name", "")}
    merged = list(base_tools)
    for t in user_tools or []:
        tname = getattr(t, "name", "")
        if tname and tname not in seen:
            seen.add(tname)
            merged.append(t)

    if not await _is_account_admin(account_id):
        merged = [
            tool
            for tool in merged
            if getattr(tool, "name", "") not in ADMIN_ONLY_TOOL_NAMES
        ]

    return merged
