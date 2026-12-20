"""Cliente HTTP unificado (síncrono y asíncrono) para la API de Kognito AI."""

import sys
from typing import Any, Dict, List, Optional

import httpx

from kai_cli.config import get_api_url, get_token, get_ws_base_url
from kai_cli.ui import console


class APIError(Exception):
    """Error controlado de la API de Kognito."""

    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"HTTP {status_code}: {detail}")


def _extract_error_detail(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict):
            return str(data.get("detail") or data.get("message") or resp.text)
    except Exception:
        pass
    return resp.text or f"Error HTTP {resp.status_code}"


def make_sync_request(
    method: str,
    path: str,
    json_data: Optional[Dict[str, Any]] = None,
    params: Optional[Dict[str, Any]] = None,
    is_binary: bool = False,
    exit_on_auth_error: bool = True,
) -> Any:
    """Ejecuta una petición HTTP síncrona autenticada contra la API."""
    api_url = get_api_url()
    token = get_token()
    if not token:
        console.print("[warning]⚠️ No has iniciado sesión. Ejecuta 'kai login' primero.[/warning]")
        if exit_on_auth_error:
            sys.exit(1)
        return None

    headers = {"Authorization": f"Bearer {token}"}
    with httpx.Client() as client:
        try:
            resp = client.request(
                method,
                f"{api_url}{path}",
                headers=headers,
                json=json_data,
                params=params,
                timeout=30,
            )
            if resp.status_code in (401, 403):
                console.print("[error]❌ Error de autenticación. Inicia sesión con 'kai login'.[/error]")
                if exit_on_auth_error:
                    sys.exit(1)
                return None
            if resp.status_code >= 400:
                detail = _extract_error_detail(resp)
                console.print(f"[error]❌ Error en la API ({resp.status_code}): {detail}[/error]")
                return None
            return resp.content if is_binary else resp.json()
        except httpx.RequestError as exc:
            console.print(f"[error]❌ Error de conexión con {api_url}: {exc}[/error]")
            if exit_on_auth_error:
                sys.exit(1)
            return None


class AsyncKognitoClient:
    """Cliente asíncrono reutilizable para el modo chat y operaciones concurrentes."""

    def __init__(self, api_url: Optional[str] = None, token: Optional[str] = None):
        self.api_url = (api_url or get_api_url()).rstrip("/")
        self.token = token or get_token()

    @property
    def headers(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"} if self.token else {}

    def ws_chat_url(self, account_id: str) -> str:
        ws_base = get_ws_base_url().replace("https://", "wss://").replace("http://", "ws://")
        return f"{ws_base}/ws/{account_id}?token={self.token}"

    def ws_terminal_url(self, account_id: str, session_id: Optional[str] = None) -> str:
        ws_base = get_ws_base_url().replace("https://", "wss://").replace("http://", "ws://")
        base = f"{ws_base}/ws/terminal/{account_id}?token={self.token}"
        return f"{base}&session_id={session_id}" if session_id else base

    async def request(
        self,
        method: str,
        path: str,
        json_data: Optional[Dict[str, Any]] = None,
        params: Optional[Dict[str, Any]] = None,
        timeout: float = 30.0,
    ) -> Any:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.request(
                method,
                f"{self.api_url}{path}",
                headers=self.headers,
                json=json_data,
                params=params,
            )
            if resp.status_code >= 400:
                raise APIError(resp.status_code, _extract_error_detail(resp))
            if not resp.content:
                return {}
            return resp.json()

    async def get_workspaces(self) -> List[Dict[str, Any]]:
        data = await self.request("GET", "/api/workspaces")
        return data if isinstance(data, list) else data.get("workspaces", [])

    async def get_threads(self, limit: int = 10) -> List[Dict[str, Any]]:
        data = await self.request("GET", "/api/threads", params={"limit": limit})
        return data.get("threads", []) if isinstance(data, dict) else []

    async def get_thread_messages(self, thread_id: str, limit: int = 10) -> List[Dict[str, Any]]:
        data = await self.request("GET", f"/api/threads/{thread_id}/messages", params={"limit": limit})
        return data.get("messages", []) if isinstance(data, dict) else []

    async def get_kb_documents(
        self,
        workspace_id: Optional[str] = None,
        topic: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        params: Dict[str, Any] = {}
        if workspace_id:
            params["workspace_id"] = workspace_id
        if topic:
            params["topic"] = topic
        data = await self.request("GET", "/api/documents/list-documents", params=params or None)
        return data if isinstance(data, list) else []

    async def get_cloud_documents(
        self,
        workspace_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        params: Dict[str, Any] = {}
        if workspace_id:
            params["workspace_id"] = workspace_id
        data = await self.request("GET", "/api/onlyoffice/list", params=params or None)
        return data if isinstance(data, list) else []


def resolve_workspace_id_sync(prefix_or_name: Optional[str]) -> Optional[str]:
    """Resuelve un ID completo, prefijo o nombre de workspace de forma síncrona."""
    if not prefix_or_name:
        return None
    if len(prefix_or_name) >= 32:
        return prefix_or_name
    workspaces = make_sync_request("GET", "/api/workspaces")
    if isinstance(workspaces, list):
        for w in workspaces:
            if w["id"].startswith(prefix_or_name) or w["name"].lower() == prefix_or_name.lower():
                return w["id"]
    return prefix_or_name
