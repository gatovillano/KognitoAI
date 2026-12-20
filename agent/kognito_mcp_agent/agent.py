"""Agente local Kognito MCP Bridge — corre en la PC del usuario.

Se conecta por WebSocket saliente a /api/mcp-bridge/ws del servidor
Kognito, autenticado solo con el JWT de la cuenta del usuario.
Recibe mensajes tipados (mcp/open, mcp/list_tools, mcp/call_tool,
mcp/close) y ejecuta el proceso MCP stdio LOCALMENTE, con la
configuración definida en esta PC (allowlist). El servidor nunca
envía comandos de shell arbitrarios: solo mensajes MCP tipados.

Seguridad (fail-closed):
- Solo ejecuta comandos cuyo ejecutable esté en la allowlist local
  (archivo agent-allowlist.json junto a este script, o variable
  KOGNITO_AGENT_ALLOWLIST). Sin allowlist -> no ejecuta nada.
- El env del proceso hijo = env mínimo del sistema + env definido
  por el usuario en la definición del servidor (nunca el env del
  servidor Kognito).
- Reconexión automática con backoff.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

try:
    import websockets
except ImportError:  # pragma: no cover
    websockets = None  # type: ignore

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent
ALLOWLIST_PATH = Path(os.environ.get("KOGNITO_AGENT_ALLOWLIST", str(HERE / "agent-allowlist.json")))


def load_allowlist() -> set[str]:
    """Ejecutables permitidos (nombres base, minúsculas). Vacío = nada permitido."""
    try:
        data = json.loads(ALLOWLIST_PATH.read_text(encoding="utf-8"))
        cmds = data.get("commands", []) if isinstance(data, dict) else data
        return {str(c).strip().lower() for c in cmds if str(c).strip()}
    except Exception:
        return set()


def _exe_name(command: str) -> str:
    return Path(str(command)).name.lower()


def check_allowed(command: str) -> None:
    allowed = load_allowlist()
    name = _exe_name(command)
    if name not in allowed:
        raise PermissionError(
            f"Comando '{command}' no está en la allowlist local del agente "
            f"({ALLOWLIST_PATH}). Agrega '{name}' a agent-allowlist.json en tu PC "
            "si confías en este servidor MCP."
        )


class LocalMcpSession:
    """Una sesión MCP stdio abierta en esta PC."""

    def __init__(self, definition: dict):
        self.definition = definition
        self._stack = None
        self.session: ClientSession | None = None

    async def open(self) -> None:
        command = str(self.definition.get("command") or "")
        if not command:
            raise ValueError("La definición del servidor no trae command.")
        check_allowed(command)
        args = [str(a) for a in (self.definition.get("args") or [])]
        env = {str(k): str(v) for k, v in dict(self.definition.get("env") or {}).items()}
        params = StdioServerParameters(command=command, args=args, env=env or None)
        from contextlib import AsyncExitStack

        self._stack = AsyncExitStack()
        read, write = await self._stack.enter_async_context(stdio_client(params))
        self.session = await self._stack.enter_async_context(ClientSession(read, write))
        await self.session.initialize()

    async def list_tools(self) -> list[dict]:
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

    async def close(self) -> None:
        if self._stack is not None:
            try:
                await self._stack.aclose()
            except Exception:
                pass
            self._stack = None
            self.session = None


class Agent:
    def __init__(self, server_url: str, token: str):
        self.server_url = server_url.rstrip("/")
        self.token = token
        self.sessions: dict[str, LocalMcpSession] = {}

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
            sess = LocalMcpSession(params)
            await sess.open()
            self.sessions[sid] = sess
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
            sess = self.sessions.pop(sid, None)
            if sess is not None:
                await sess.close()
            return {"status": "closed", "server_id": sid}
        raise ValueError(f"Método de puente no soportado: {method}")

    async def run_once(self) -> None:
        if websockets is None:
            raise RuntimeError("Falta el paquete 'websockets'. Instala dependencias del agente (ver README).")
        url = self.ws_url()
        headers = {"Authorization": f"Bearer {self.token}"}
        async with websockets.connect(url, additional_headers=headers) as ws:
            print(f"[kognito-agent] conectado a {url}", flush=True)
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if not isinstance(msg, dict) or msg.get("type") in ("hello", "pong"):
                    continue
                req_id = msg.get("id")
                if not req_id:
                    continue
                try:
                    result = await self.handle(msg)
                    await ws.send(json.dumps({"id": req_id, "result": result}))
                except Exception as exc:
                    await ws.send(json.dumps({"id": req_id, "error": str(exc)}))

    async def run_forever(self) -> None:
        backoff = 2
        while True:
            try:
                await self.run_once()
                backoff = 2
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"[kognito-agent] conexión caída: {exc}; reintentando en {backoff}s", flush=True)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)


def main() -> None:
    server_url = os.environ.get("KOGNITO_SERVER_URL", "").strip()
    token = os.environ.get("KOGNITO_AGENT_TOKEN", "").strip()
    if len(sys.argv) > 1:
        server_url = sys.argv[1]
    if len(sys.argv) > 2:
        token = sys.argv[2]
    if not server_url or not token:
        print(
            "Uso: KOGNITO_SERVER_URL=https://tu-servidor KOGNITO_AGENT_TOKEN=<JWT> "
            "python agent.py [server_url] [token]\n"
            "El token es el JWT de tu cuenta Kognito (el mismo de tu sesión web).",
            file=sys.stderr,
        )
        raise SystemExit(2)
    asyncio.run(Agent(server_url, token).run_forever())


if __name__ == "__main__":
    main()
