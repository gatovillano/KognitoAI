"""Puente MCP local: delega servidores MCP stdio a la PC del usuario.

Diseño (fail-closed):
- El servidor NUNCA lanza el comando stdio de un usuario beta. Solo guarda
  la definición (command/args/env) en la fila MCPServer.
- El agente local (en la PC del usuario) abre una conexión WebSocket
  saliente hacia /api/mcp-bridge/ws, autenticada solo con el JWT de la
  cuenta (aislamiento por cuenta; sin token compartido entre usuarios).
- Protocolo de mensajes tipados (JSON), correlacionado por `id`:
    servidor -> agente: {"id", "method": "mcp/open"|"mcp/list_tools"|"mcp/call_tool"|"mcp/close", "params": {...}}
    agente -> servidor: {"id", "result": {...}}  o  {"id", "error": "..."}
  El agente ejecuta el proceso MCP localmente con SU propia configuración
  (allowlist definida en la PC del usuario) y responde con el resultado
  MCP ya parseado (tools / content). El servidor nunca envía comandos
  arbitrarios de shell, solo mensajes MCP tipados.
- Si no hay puente conectado para la cuenta, el stdio falla cerrado con
  un error claro (no se cae al proceso local del servidor).

No depende de langchain-mcp-adapters (incompatible con mcp 2.x): las
herramientas se construyen como StructuredTool locales que reenvían la
llamada al agente por el puente.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import uuid
from typing import Any, Dict, List, Optional

from fastapi import WebSocket, WebSocketDisconnect
from sqlalchemy import select

from core.config import settings
from core.database import MCPServer, SessionLocal
from utils.security import decode_access_token

logger = logging.getLogger(__name__)

BRIDGE_TIMEOUT_DEFAULT = 150


def _bridge_timeout() -> float:
    try:
        return float(getattr(settings, "mcp_bridge_timeout", BRIDGE_TIMEOUT_DEFAULT) or BRIDGE_TIMEOUT_DEFAULT)
    except Exception:
        return float(BRIDGE_TIMEOUT_DEFAULT)


def _parse_json_field(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return value
    return value


class BridgeNotConnected(RuntimeError):
    """No hay agente local conectado para esta cuenta/servidor."""


class _BridgeConnection:
    """Una conexión WebSocket del agente local de un usuario."""

    def __init__(self, websocket: WebSocket, account_id: str):
        self.websocket = websocket
        self.account_id = account_id
        self._pending: Dict[str, asyncio.Future] = {}
        self._lock = asyncio.Lock()
        self.alive = True

    async def request(self, method: str, params: Optional[dict] = None, timeout: Optional[float] = None) -> Any:
        if not self.alive:
            raise BridgeNotConnected("El agente local no está conectado.")
        req_id = uuid.uuid4().hex
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        async with self._lock:
            self._pending[req_id] = fut
        payload = {"id": req_id, "method": method, "params": params or {}}
        try:
            await self.websocket.send_json(payload)
        except Exception as exc:
            async with self._lock:
                self._pending.pop(req_id, None)
            self.alive = False
            raise BridgeNotConnected(f"No se pudo enviar la orden al agente local: {exc}") from exc
        try:
            return await asyncio.wait_for(fut, timeout=timeout or _bridge_timeout())
        except asyncio.TimeoutError as exc:
            async with self._lock:
                self._pending.pop(req_id, None)
            raise TimeoutError(f"El agente local no respondió a '{method}' a tiempo.") from exc

    def resolve(self, req_id: str, result: Any) -> None:
        fut = self._pending.pop(req_id, None)
        if fut is not None and not fut.done():
            fut.set_result(result)

    def fail(self, req_id: str, error: Any) -> None:
        fut = self._pending.pop(req_id, None)
        if fut is not None and not fut.done():
            fut.set_exception(RuntimeError(str(error)))

    def fail_all(self, exc: BaseException) -> None:
        self.alive = False
        pending = list(self._pending.values())
        self._pending.clear()
        for fut in pending:
            if not fut.done():
                fut.set_exception(exc)


class BridgeRegistry:
    """Registro en memoria: account_id -> conexión del agente local."""

    def __init__(self) -> None:
        self._by_account: Dict[str, _BridgeConnection] = {}
        self._lock = asyncio.Lock()

    async def register(self, conn: _BridgeConnection) -> None:
        async with self._lock:
            old = self._by_account.get(conn.account_id)
            self._by_account[conn.account_id] = conn
        if old is not None and old is not conn:
            old.fail_all(BridgeNotConnected("Reemplazado por una nueva conexión del agente local."))
            try:
                await old.websocket.close(code=4000, reason="Reemplazado por nueva conexión del agente")
            except Exception:
                pass

    async def unregister(self, conn: _BridgeConnection) -> None:
        async with self._lock:
            if self._by_account.get(conn.account_id) is conn:
                del self._by_account[conn.account_id]
        conn.fail_all(BridgeNotConnected("El agente local se desconectó."))

    def get(self, account_id: str) -> Optional[_BridgeConnection]:
        conn = self._by_account.get(str(account_id))
        if conn is not None and conn.alive:
            return conn
        return None

    def is_connected(self, account_id: str) -> bool:
        return self.get(account_id) is not None


bridge_registry = BridgeRegistry()


async def _resolve_account_id(websocket: WebSocket) -> Optional[str]:
    """Autentica el WebSocket del puente solo con el JWT de la cuenta.

    Acepta Authorization: Bearer <JWT> o ?token=<JWT>. El `sub` del JWT
    identifica la cuenta exacta y se verifica que exista y esté activa.
    Sin credencial válida -> None (fail-closed). No existe token dedicado
    compartido: compartiría la identidad de una cuenta entre PCs.
    """
    auth = websocket.headers.get("authorization", "")
    token = ""
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
    if not token:
        token = websocket.query_params.get("token", "") or ""
    if not token:
        return None
    payload = decode_access_token(token)
    if not payload or not payload.get("sub"):
        return None
    account_id = str(payload["sub"])
    try:
        from core.database import Account

        async with SessionLocal() as db:
            stmt = select(Account.id).where(
                Account.id == account_id, Account.is_active.is_(True)
            )
            row = (await db.execute(stmt)).first()
            if row is None:
                return None
    except Exception as exc:  # pragma: no cover - defensivo
        logger.warning("Puente MCP: no se pudo verificar la cuenta del JWT: %s", exc)
        return None
    return account_id


async def handle_bridge_websocket(websocket: WebSocket) -> None:
    """Endpoint WS del puente. Montar en /api/mcp-bridge/ws."""
    account_id = await _resolve_account_id(websocket)
    if not account_id:
        await websocket.close(code=4401, reason="Credenciales del puente inválidas o ausentes")
        return
    await websocket.accept()
    conn = _BridgeConnection(websocket, account_id)
    await bridge_registry.register(conn)
    logger.info("Puente MCP local conectado para cuenta %s", account_id)
    try:
        await websocket.send_json({"type": "hello", "account_id": account_id})
        while True:
            msg = await websocket.receive_json()
            if not isinstance(msg, dict):
                continue
            if msg.get("type") == "ping":
                await websocket.send_json({"type": "pong"})
                continue
            req_id = msg.get("id")
            if req_id:
                if msg.get("error"):
                    conn.fail(str(req_id), msg["error"])
                else:
                    conn.resolve(str(req_id), msg.get("result"))
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # pragma: no cover - defensivo
        logger.warning("Puente MCP: error en conexión de cuenta %s: %s", account_id, exc)
    finally:
        await bridge_registry.unregister(conn)
        logger.info("Puente MCP local desconectado para cuenta %s", account_id)


def _server_definition(server: MCPServer) -> dict:
    raw_args = _parse_json_field(server.args) or []
    if isinstance(raw_args, str):
        raw_args = [raw_args]
    raw_env = _parse_json_field(getattr(server, "env", None)) or {}
    if not isinstance(raw_env, dict):
        raw_env = {}
    return {
        "server_id": str(server.id),
        "name": server.name,
        "command": server.command,
        "args": list(raw_args),
        "env": {str(k): str(v) for k, v in raw_env.items()},
    }


async def bridge_open(server: MCPServer) -> Any:
    """Pide al agente local que abra el proceso MCP. Falla cerrado si no hay puente."""
    conn = bridge_registry.get(str(server.account_id))
    if conn is None:
        raise BridgeNotConnected(
            "No hay agente local conectado para esta cuenta. Instala el puente "
            "Kognito en tu computadora (Configuración > Servidores MCP) para "
            "ejecutar este MCP stdio en tu máquina; el servidor nunca lo ejecuta."
        )
    return await conn.request("mcp/open", _server_definition(server))


async def bridge_list_tools(server: MCPServer) -> List[dict]:
    conn = bridge_registry.get(str(server.account_id))
    if conn is None:
        raise BridgeNotConnected("El agente local no está conectado.")
    result = await conn.request("mcp/list_tools", {"server_id": str(server.id)})
    if isinstance(result, dict):
        tools = result.get("tools") or []
    elif isinstance(result, list):
        tools = result
    else:
        tools = []
    return [t for t in tools if isinstance(t, dict)]


async def bridge_call_tool(server: MCPServer, tool_name: str, arguments: dict) -> Any:
    conn = bridge_registry.get(str(server.account_id))
    if conn is None:
        raise BridgeNotConnected("El agente local no está conectado.")
    return await conn.request(
        "mcp/call_tool",
        {"server_id": str(server.id), "name": tool_name, "arguments": arguments or {}},
    )


async def bridge_close(server: MCPServer) -> None:
    conn = bridge_registry.get(str(server.account_id))
    if conn is None:
        return
    try:
        await conn.request("mcp/close", {"server_id": str(server.id)}, timeout=10)
    except Exception:
        pass


def build_bridge_tools(server: MCPServer, tool_defs: List[dict]):
    """Construye StructuredTool de LangChain que reenvían al agente local.

    Sin langchain-mcp-adapters: cada herramienta llama a bridge_call_tool
    y devuelve el contenido MCP tal cual (texto/JSON), para que el agente
    principal lo consuma igual que una herramienta MCP remota.
    """
    from langchain_core.tools import StructuredTool

    tools = []
    for tdef in tool_defs:
        name = tdef.get("name")
        if not name:
            continue
        description = tdef.get("description") or f"Herramienta MCP local {name} ({server.name})"
        schema = tdef.get("inputSchema") or tdef.get("input_schema") or {"type": "object", "properties": {}}

        def _make(n=name, srv=server):
            async def _coro(**kwargs: Any) -> Any:
                result = await bridge_call_tool(srv, n, kwargs)
                return _format_call_result(result)
            return _coro

        try:
            tools.append(
                StructuredTool.from_function(
                    coroutine=_make(),
                    name=name,
                    description=description,
                    args_schema=_schema_to_pydantic(name, schema),
                )
            )
        except Exception as exc:  # pragma: no cover - defensivo
            logger.warning("Puente MCP: no se pudo construir herramienta %s: %s", name, exc)
    return tools


def _schema_to_pydantic(tool_name: str, schema: dict):
    """Convierte un inputSchema MCP simple a un modelo pydantic permisivo."""
    from pydantic import create_model

    props = {}
    if isinstance(schema, dict):
        props = schema.get("properties") or {}
    fields: Dict[str, Any] = {}
    for fname, fspec in (props.items() if isinstance(props, dict) else []):
        ftype: Any = str
        if isinstance(fspec, dict):
            t = fspec.get("type")
            ftype = {"string": str, "integer": int, "number": float, "boolean": bool}.get(t, str)
        fields[fname] = (Optional[ftype], None)
    # Permite argumentos extra no declarados (los MCP reales suelen tenerlos).
    model = create_model(f"BridgeTool_{tool_name}", __config__=None, **fields) if fields else create_model(f"BridgeTool_{tool_name}")
    try:
        model.model_config["extra"] = "allow"
    except Exception:
        pass
    return model


def _format_call_result(result: Any) -> Any:
    """Normaliza el resultado MCP del agente a algo consumible por el LLM."""
    if result is None:
        return ""
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        if result.get("isError"):
            content = result.get("content") or result.get("error") or "Error en la herramienta MCP local."
            return f"Error: {content}"
        content = result.get("content")
        if content is not None:
            parts: List[str] = []
            for item in content if isinstance(content, list) else [content]:
                if isinstance(item, dict):
                    if item.get("type") == "text" and "text" in item:
                        parts.append(str(item["text"]))
                    else:
                        parts.append(json.dumps(item, ensure_ascii=False))
                else:
                    parts.append(str(item))
            return "\n".join(parts)
        if "structuredContent" in result and result["structuredContent"] is not None:
            return json.dumps(result["structuredContent"], ensure_ascii=False)
        return json.dumps(result, ensure_ascii=False)
    return str(result)
