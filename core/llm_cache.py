"""
Caché Redis agnóstica multi-proveedor (<50ms fail-open) para instancias BaseChatModel.

Diseñada para envolver de forma uniforme los 3 backends de KognitoAI:
- ChatLiteLLM (OpenRouter, OpenAI, Anthropic, Gemini, DeepSeek, Groq, NVIDIA, etc.)
- OllamaDirectChatModel
- AntigravityChatModel

Invariantes de arquitectura (Fase 1 / T1 + T6):
1. Aislamiento multi-tenant estricto: bypass total si no existe `account_id`.
2. Singleton por event loop para `redis.asyncio` (evita errores de loop cerrado/cruzado).
3. Fail-open duro (<50ms timeout + circuit breaker) sin romper el flujo si Redis cae o falta el paquete.
4. Metadata de auditoría `kognito_cache` + `usage_metadata` / `token_usage` en 0 en cache HIT (para ledger T6).
5. Normalización de timestamp `HH:MM:SS` en `SystemMessage` preservando la fecha, con bypass en consultas temporales.
6. Configuración vía variables de entorno (`os.getenv`) sin acoplamiento a archivos modificados.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import os
import re
import sys
import threading
import time
import uuid
import weakref
from contextvars import ContextVar
from dataclasses import dataclass
from typing import (
    Any,
    AsyncIterator,
    Callable,
    Dict,
    Iterator,
    List,
    Optional,
    Protocol,
    Sequence,
    Tuple,
    Union,
    cast,
)

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
)
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# ContextVars para propagación asíncrona de tenant / workspace
# ---------------------------------------------------------------------------
current_active_workspace_id: ContextVar[Optional[str]] = ContextVar(
    "current_active_workspace_id", default=None
)
current_cache_account_id: ContextVar[Optional[str]] = ContextVar(
    "current_cache_account_id", default=None
)


def set_active_workspace_id(workspace_id: Optional[Union[str, uuid.UUID]]) -> Any:
    """Fija el workspace_id activo en el contexto asíncrono actual."""
    cleaned = _clean_id(workspace_id)
    return current_active_workspace_id.set(cleaned)


def get_active_workspace_id() -> Optional[str]:
    """Obtiene el workspace_id activo del contexto asíncrono actual."""
    return current_active_workspace_id.get()


def reset_active_workspace_id(token: Any) -> None:
    """Restaura el token previo de workspace_id."""
    if token is not None:
        current_active_workspace_id.reset(token)


def set_cache_account_id(account_id: Optional[Union[str, uuid.UUID]]) -> Any:
    """Fija el account_id en el ContextVar local del módulo de caché."""
    cleaned = _clean_id(account_id)
    return current_cache_account_id.set(cleaned)


def reset_cache_account_id(token: Any) -> None:
    """Restaura el token previo de account_id local."""
    if token is not None:
        current_cache_account_id.reset(token)


def _clean_id(value: Optional[Any]) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _resolve_active_account_id(
    explicit_account_id: Optional[Any] = None,
    wrapper_account_id: Optional[Any] = None,
) -> Optional[str]:
    """
    Resuelve el `account_id` activo sin importar eagerly `core.llm_manager`
    (evitando ciclos o carga pesada de dependencias en tests aislados).
    """
    for candidate in (explicit_account_id, wrapper_account_id, current_cache_account_id.get()):
        cleaned = _clean_id(candidate)
        if cleaned:
            return cleaned

    llm_manager_mod = sys.modules.get("core.llm_manager")
    if llm_manager_mod is not None:
        getter = getattr(llm_manager_mod, "get_active_account_id", None)
        if callable(getter):
            cleaned = _clean_id(getter())
            if cleaned:
                return cleaned
        ctx_var = getattr(llm_manager_mod, "current_active_account_id", None)
        if ctx_var is not None:
            cleaned = _clean_id(ctx_var.get())
            if cleaned:
                return cleaned

    return None


def _resolve_active_workspace_id(
    explicit_workspace_id: Optional[Any] = None,
    wrapper_workspace_id: Optional[Any] = None,
) -> str:
    """Resuelve el `workspace_id` o retorna `'default'` si es global/ausente."""
    for candidate in (
        explicit_workspace_id,
        wrapper_workspace_id,
        current_active_workspace_id.get(),
    ):
        cleaned = _clean_id(candidate)
        if cleaned:
            return cleaned
    return "default"


# ---------------------------------------------------------------------------
# Configuración vía os.getenv (sin tocar core/config.py)
# ---------------------------------------------------------------------------
def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int, *, minimum: int = 0) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return max(minimum, int(raw.strip()))
    except ValueError:
        return default


def _env_float(name: str, default: float, *, minimum: float = 0.0) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return max(minimum, float(raw.strip()))
    except ValueError:
        return default


@dataclass(frozen=True)
class LLMCacheConfig:
    enabled: bool = False
    redis_url: str = "redis://localhost:6379/0"
    ttl_seconds: int = 3600
    timeout_ms: int = 50
    circuit_breaker_seconds: float = 30.0
    max_payload_bytes: int = 524_288  # 512 KB
    max_temperature: float = 0.3
    cache_tool_calls: bool = False
    key_prefix: str = "kognito:llm_cache:v1"
    normalize_time_prompt: bool = True

    @classmethod
    def from_env(cls) -> "LLMCacheConfig":
        return cls(
            enabled=_env_bool("LLM_CACHE_ENABLED", False),
            redis_url=os.getenv("REDIS_URL", "redis://localhost:6379/0").strip()
            or "redis://localhost:6379/0",
            ttl_seconds=_env_int("LLM_CACHE_TTL_SECONDS", 3600, minimum=1),
            timeout_ms=_env_int("LLM_CACHE_TIMEOUT_MS", 50, minimum=5),
            circuit_breaker_seconds=_env_float(
                "LLM_CACHE_CIRCUIT_BREAKER_SECONDS", 30.0, minimum=0.0
            ),
            max_payload_bytes=_env_int(
                "LLM_CACHE_MAX_PAYLOAD_BYTES", 524_288, minimum=1024
            ),
            max_temperature=_env_float(
                "LLM_CACHE_MAX_TEMPERATURE", 0.3, minimum=0.0
            ),
            cache_tool_calls=_env_bool("LLM_CACHE_TOOL_CALLS", False),
            key_prefix=os.getenv("LLM_CACHE_KEY_PREFIX", "kognito:llm_cache:v1").strip()
            or "kognito:llm_cache:v1",
            normalize_time_prompt=_env_bool("LLM_CACHE_NORMALIZE_TIME_PROMPT", True),
        )


# ---------------------------------------------------------------------------
# Normalización de timestamp (preserva la fecha) y bypass temporal
# ---------------------------------------------------------------------------
# Coincide con core/prompt_manager.py:469:
# "Hoy es lunes, 7 de diciembre de 2026 y son las 01:30:23."
_SYSTEM_TIME_PRESERVE_DATE_RE = re.compile(
    r"(Hoy es [^\n.]+? y son las )\d{1,2}:\d{2}(?::\d{2})?",
    re.IGNORECASE,
)

_TEMPORAL_INTENT_RE = re.compile(
    r"\b("
    r"qu[eé]\s+hora|"
    r"hora\s+actual|"
    r"hora\s+es|"
    r"dime\s+la\s+hora|"
    r"ahora\s+mismo|"
    r"en\s+este\s+momento|"
    r"agenda|"
    r"calendario|"
    r"recordatorio|"
    r"recu[eé]rdame|"
    r"correo|"
    r"correos|"
    r"email|"
    r"emails|"
    r"tareas|"
    r"pendientes|"
    r"noticias|"
    r"clima|"
    r"hoy\s+a\s+las|"
    r"en\s+\d+\s*(?:seg|segundo|segundos|min|minuto|minutos|hora|horas)"
    r")\b",
    re.IGNORECASE,
)

_REASONING_KEYS = ("reasoning", "reasoning_content", "thought", "thinking", "reflection")


def normalize_system_prompt_time(text: str) -> str:
    """
    Reemplaza solo la hora móvil `HH:MM(:SS)` en el bloque de fecha/hora del SystemMessage,
    preservando íntegra la fecha (`Hoy es lunes, 7 de diciembre de 2026 y son las __TIME__`).
    """
    if not text:
        return text
    return _SYSTEM_TIME_PRESERVE_DATE_RE.sub(r"\1__TIME__", text)


def has_temporal_intent(messages: Sequence[BaseMessage]) -> bool:
    """Detecta si el último HumanMessage pide información dependiente de la hora actual."""
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage):
            text = _extract_text_from_content(msg.content)
            return bool(text and _TEMPORAL_INTENT_RE.search(text))
    return False


def _extract_text_from_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
        return "".join(parts)
    return ""


def _extract_reasoning_from_message(msg: Any) -> str:
    add_kwargs = getattr(msg, "additional_kwargs", None) or {}
    resp_meta = getattr(msg, "response_metadata", None) or {}
    for key in _REASONING_KEYS:
        val = add_kwargs.get(key)
        if isinstance(val, str) and val:
            return val
        val = resp_meta.get(key)
        if isinstance(val, str) and val:
            return val
    return ""


# ---------------------------------------------------------------------------
# Serialización canónica y constructor de cache key
# ---------------------------------------------------------------------------
def _canonicalize_tools(tools: Optional[Sequence[Any]]) -> List[Dict[str, Any]]:
    if not tools:
        return []
    normalized: List[Dict[str, Any]] = []
    for tool in tools:
        if isinstance(tool, dict):
            normalized.append(tool)
        else:
            try:
                normalized.append(convert_to_openai_tool(tool))
            except Exception:
                normalized.append({"raw": str(tool)})

    def _tool_sort_key(item: Dict[str, Any]) -> Tuple[str, str]:
        fn = item.get("function") if isinstance(item.get("function"), dict) else {}
        name = str(fn.get("name") or item.get("name") or "")
        return (name, json.dumps(item, sort_keys=True, ensure_ascii=False, default=str))

    return sorted(normalized, key=_tool_sort_key)


def _serialize_messages(
    messages: Sequence[BaseMessage], *, normalize_time_prompt: bool
) -> List[Dict[str, Any]]:
    serialized: List[Dict[str, Any]] = []
    for msg in messages:
        content = msg.content
        if normalize_time_prompt and isinstance(msg, SystemMessage):
            if isinstance(content, str):
                content = normalize_system_prompt_time(content)
            elif isinstance(content, list):
                content = [
                    (
                        {**part, "text": normalize_system_prompt_time(str(part.get("text", "")))}
                        if isinstance(part, dict) and part.get("type") == "text"
                        else part
                    )
                    for part in content
                ]

        entry: Dict[str, Any] = {
            "type": getattr(msg, "type", msg.__class__.__name__),
            "content": content,
        }
        name = getattr(msg, "name", None)
        if name:
            entry["name"] = name
        tool_call_id = getattr(msg, "tool_call_id", None)
        if tool_call_id:
            entry["tool_call_id"] = tool_call_id
        tool_calls = getattr(msg, "tool_calls", None)
        if tool_calls:
            entry["tool_calls"] = tool_calls
        serialized.append(entry)
    return serialized


_URL_CREDENTIALS_RE = re.compile(r"(://)([^/\s]+)@")


def _redact_url_credentials(text: str) -> str:
    """Redacta credenciales embebidas en URLs (`://user:pass@`, `://:pass@`) antes de loguear."""
    if not text:
        return text
    return _URL_CREDENTIALS_RE.sub(r"\1***@", text)


def _extract_model_identity(llm: Any) -> Dict[str, Any]:
    model_name = (
        getattr(llm, "model_name", None)
        or getattr(llm, "model", None)
        or llm.__class__.__name__
    )
    provider = (
        getattr(llm, "provider", None)
        or getattr(llm, "custom_llm_provider", None)
        or getattr(llm, "_llm_type", None)
        or llm.__class__.__name__
    )
    raw_api_base = getattr(llm, "api_base", None) or getattr(llm, "base_url", None)
    api_base_hash: Optional[str] = None
    if isinstance(raw_api_base, str) and raw_api_base.strip():
        normalized_base = raw_api_base.strip().rstrip("/").lower()
        api_base_hash = hashlib.sha256(normalized_base.encode("utf-8")).hexdigest()[:16]
    temperature = getattr(llm, "temperature", None)
    extra_body = getattr(llm, "extra_body", None)
    safe_extra = dict(extra_body) if isinstance(extra_body, dict) else None
    return {
        "provider": str(provider),
        "model": str(model_name),
        "api_base_hash": api_base_hash,
        "temperature": temperature,
        "extra_body": safe_extra,
    }


def build_cache_key(
    *,
    account_id: str,
    workspace_id: str,
    llm: Any,
    messages: Sequence[BaseMessage],
    stop: Optional[Sequence[str]] = None,
    kwargs: Optional[Dict[str, Any]] = None,
    config: Optional[LLMCacheConfig] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """
    Construye una clave SHA-256 determinista con namespace por tenant y workspace.

    Retorna `(cache_key, bypass_reason)`. Si `cache_key` es `None`, el caller debe
    hacer bypass por `bypass_reason`.
    """
    cfg = config or LLMCacheConfig.from_env()
    kw = dict(kwargs or {})

    if cfg.normalize_time_prompt and has_temporal_intent(messages):
        return None, "temporal_query"

    identity = _extract_model_identity(llm)

    effective_temp = (
        kw["temperature"]
        if "temperature" in kw and kw["temperature"] is not None
        else identity.get("temperature")
    )
    if effective_temp is not None:
        try:
            if float(effective_temp) > cfg.max_temperature:
                return None, "temperature_above_threshold"
        except (TypeError, ValueError):
            pass

    tools = _canonicalize_tools(kw.get("tools"))
    tool_choice = kw.get("tool_choice")
    response_format = kw.get("response_format")

    # Filtrar parámetros de ejecución relevantes que alteran la generación
    extra_call_params = {
        k: kw[k]
        for k in (
            "temperature",
            "top_p",
            "max_tokens",
            "seed",
            "presence_penalty",
            "frequency_penalty",
            "extra_body",
        )
        if k in kw and kw[k] is not None
    }

    payload = {
        "v": 1,
        "account_id": account_id,
        "workspace_id": workspace_id,
        "identity": identity,
        "stop": list(stop) if stop else None,
        "tools": tools,
        "tool_choice": tool_choice,
        "response_format": response_format,
        "params": extra_call_params,
        "messages": _serialize_messages(
            messages, normalize_time_prompt=cfg.normalize_time_prompt
        ),
    }

    try:
        serialized = json.dumps(
            payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str
        ).encode("utf-8")
    except Exception:
        return None, "serialization_error"

    if len(serialized) > cfg.max_payload_bytes:
        return None, "payload_too_large"

    digest = hashlib.sha256(serialized).hexdigest()
    safe_acc = account_id.replace(":", "_")
    safe_ws = workspace_id.replace(":", "_")
    return f"{cfg.key_prefix}:{safe_acc}:{safe_ws}:{digest}", None


# ---------------------------------------------------------------------------
# Backend Redis async con singleton por event loop y fail-open <50ms
# ---------------------------------------------------------------------------
class AsyncRedisLike(Protocol):
    async def get(self, key: str) -> Optional[Union[str, bytes]]: ...
    async def set(self, key: str, value: str, ex: Optional[int] = None) -> Any: ...
    async def aclose(self) -> Any: ...


class LoopBoundRedisBackend:
    """
    Administra un singleton `redis.asyncio` por event loop activo.

    - Evita compartir conexiones/futures entre loops (ej. pytest o múltiples workers).
    - Timeout estricto (<50ms por defecto) + circuit breaker fail-open.
    - Degrada limpiamente si el paquete `redis` no está instalado.
    """

    def __init__(
        self,
        config: Optional[LLMCacheConfig] = None,
        *,
        client_factory: Optional[Callable[[LLMCacheConfig], AsyncRedisLike]] = None,
        name: str = "redis",
    ) -> None:
        self._explicit_config = config
        self._client_factory = client_factory
        self.name = name
        self._lock = threading.Lock()
        self._loop_clients: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, AsyncRedisLike]" = (
            weakref.WeakKeyDictionary()
        )
        self._circuit_open_until: float = 0.0
        self._missing_redis_logged: bool = False
        self._error_logged_for_window: bool = False

    @property
    def config(self) -> LLMCacheConfig:
        return self._explicit_config if self._explicit_config is not None else LLMCacheConfig.from_env()

    def _is_circuit_open(self) -> bool:
        now = time.monotonic()
        if now < self._circuit_open_until:
            return True
        if self._circuit_open_until > 0.0:
            self._circuit_open_until = 0.0
            self._error_logged_for_window = False
        return False

    def _trip_circuit(self, exc: Exception, operation: str) -> None:
        cfg = self.config
        self._circuit_open_until = time.monotonic() + cfg.circuit_breaker_seconds
        if not self._error_logged_for_window:
            self._error_logged_for_window = True
            safe_exc = _redact_url_credentials(str(exc))
            logger.warning(
                "⚠️ LLMCache fail-open (%s): %s | circuit abierto por %.1fs",
                operation,
                safe_exc,
                cfg.circuit_breaker_seconds,
            )

    def _create_default_client(self, cfg: LLMCacheConfig) -> Optional[AsyncRedisLike]:
        try:
            import redis.asyncio as aioredis  # type: ignore[import-not-found]
        except ImportError:
            if not self._missing_redis_logged:
                self._missing_redis_logged = True
                logger.warning(
                    "⚠️ Paquete 'redis' no instalado; LLMCache operando en modo fail-open."
                )
            return None

        timeout_s = cfg.timeout_ms / 1000.0
        return aioredis.from_url(
            cfg.redis_url,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=timeout_s,
            socket_timeout=timeout_s,
            retry_on_timeout=False,
        )

    def get_loop_client(self) -> Optional[AsyncRedisLike]:
        loop = asyncio.get_running_loop()
        cfg = self.config
        with self._lock:
            existing = self._loop_clients.get(loop)
            if existing is not None:
                return existing

            if self._client_factory is not None:
                client = self._client_factory(cfg)
            else:
                client = self._create_default_client(cfg)

            if client is not None:
                self._loop_clients[loop] = client
            return client

    async def aget(self, key: str) -> Optional[Dict[str, Any]]:
        if self._is_circuit_open():
            return None

        client = self.get_loop_client()
        if client is None:
            return None

        timeout_s = self.config.timeout_ms / 1000.0
        try:
            raw = await asyncio.wait_for(client.get(key), timeout=timeout_s)
        except Exception as exc:
            self._trip_circuit(exc, "GET")
            return None

        if not raw:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None

    async def aset(
        self, key: str, value: Dict[str, Any], *, ttl_seconds: Optional[int] = None
    ) -> bool:
        if self._is_circuit_open():
            return False

        client = self.get_loop_client()
        if client is None:
            return False

        cfg = self.config
        ttl = ttl_seconds if ttl_seconds is not None else cfg.ttl_seconds
        timeout_s = cfg.timeout_ms / 1000.0
        try:
            serialized = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            encoded_len = len(serialized.encode("utf-8"))
            if encoded_len > cfg.max_payload_bytes:
                logger.debug(
                    "LLMCache skip SET: respuesta excede max_payload_bytes (%d > %d)",
                    encoded_len,
                    cfg.max_payload_bytes,
                )
                return False
            await asyncio.wait_for(client.set(key, serialized, ex=ttl), timeout=timeout_s)
            return True
        except Exception as exc:
            self._trip_circuit(exc, "SET")
            return False

    async def aclose_current_loop(self) -> None:
        loop = asyncio.get_running_loop()
        with self._lock:
            client = self._loop_clients.pop(loop, None)
        if client is not None:
            close_fn = getattr(client, "aclose", None) or getattr(client, "close", None)
            if callable(close_fn):
                res = close_fn()
                if asyncio.iscoroutine(res):
                    await res

    def reset_circuit(self) -> None:
        self._circuit_open_until = 0.0
        self._error_logged_for_window = False


# Registro de backends a nivel de módulo (evita almacenar conexiones en Pydantic)
_BACKEND_REGISTRY_LOCK = threading.Lock()
_BACKEND_REGISTRY: Dict[str, LoopBoundRedisBackend] = {
    "default": LoopBoundRedisBackend(name="redis")
}


def register_cache_backend(name: str, backend: LoopBoundRedisBackend) -> None:
    """Registra un backend de caché por nombre (útil para tests o pools dedicados)."""
    with _BACKEND_REGISTRY_LOCK:
        _BACKEND_REGISTRY[name] = backend


def unregister_cache_backend(name: str) -> None:
    """Elimina un backend registrado (excepto `'default'`)."""
    if name == "default":
        return
    with _BACKEND_REGISTRY_LOCK:
        _BACKEND_REGISTRY.pop(name, None)


def get_cache_backend(name: str = "default") -> LoopBoundRedisBackend:
    with _BACKEND_REGISTRY_LOCK:
        backend = _BACKEND_REGISTRY.get(name)
        if backend is None:
            backend = _BACKEND_REGISTRY["default"]
        return backend


# ---------------------------------------------------------------------------
# Helpers de payload cacheado y consolidación de tool calls
# ---------------------------------------------------------------------------
def _consolidate_tool_calls(
    raw_tool_calls_map: Dict[Union[int, str], Dict[str, Any]],
    direct_tool_calls: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    consolidated: List[Dict[str, Any]] = []
    for item in raw_tool_calls_map.values():
        name = item.get("name")
        if not name:
            continue
        args_str = "".join(item.get("args_parts", [])).strip()
        parsed_args: Dict[str, Any] = {}
        if args_str:
            try:
                loaded = json.loads(args_str)
                if isinstance(loaded, dict):
                    parsed_args = loaded
            except Exception:
                parsed_args = {}
        consolidated.append(
            {
                "name": name,
                "args": parsed_args,
                "id": item.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                "type": "tool_call",
            }
        )

    for tc in direct_tool_calls:
        tc_name = tc.get("name")
        if not tc_name:
            continue
        tc_args = tc.get("args") or {}
        if isinstance(tc_args, str):
            try:
                loaded = json.loads(tc_args)
                tc_args = loaded if isinstance(loaded, dict) else {}
            except Exception:
                tc_args = {}
        tc_id = tc.get("id") or f"call_{uuid.uuid4().hex[:12]}"
        if not any(existing.get("id") == tc_id for existing in consolidated):
            consolidated.append(
                {
                    "name": tc_name,
                    "args": tc_args if isinstance(tc_args, dict) else {},
                    "id": tc_id,
                    "type": "tool_call",
                }
            )
    return consolidated


def _clone_tool_calls_with_fresh_ids(tool_calls: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    fresh: List[Dict[str, Any]] = []
    for tc in tool_calls:
        fresh.append(
            {
                "name": tc["name"],
                "args": copy.deepcopy(tc.get("args") or {}),
                "id": f"call_{uuid.uuid4().hex[:12]}",
                "type": "tool_call",
            }
        )
    return fresh


def _build_hit_metadata(
    *,
    cache_key: str,
    backend_name: str,
    latency_ms: float,
    identity: Dict[str, Any],
) -> Tuple[Dict[str, Any], Dict[str, int]]:
    usage_metadata = {
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
    }
    response_metadata = {
        "kognito_cache": {
            "hit": True,
            "bypass": False,
            "key": cache_key,
            "backend": backend_name,
            "latency_ms": round(latency_ms, 3),
            "provider": identity["provider"],
            "model": identity["model"],
        },
        "token_usage": {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        },
    }
    return response_metadata, usage_metadata


def _attach_cache_meta_to_message(msg: Any, cache_meta: Dict[str, Any]) -> None:
    if msg is None:
        return
    resp_meta = getattr(msg, "response_metadata", None)
    if isinstance(resp_meta, dict):
        resp_meta["kognito_cache"] = cache_meta
    else:
        try:
            msg.response_metadata = {"kognito_cache": cache_meta}
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Wrapper agnóstico CachedChatModel(BaseChatModel)
# ---------------------------------------------------------------------------
class CachedChatModel(BaseChatModel):
    """
    Wrapper BaseChatModel agnóstico con caché Redis multi-tenant y fail-open (<50ms).

    Delega la ejecución real en `self.inner` (ChatLiteLLM, OllamaDirectChatModel,
    AntigravityChatModel o cualquier BaseChatModel) preservando `bind`, `bind_tools`,
    `with_structured_output`, `copy(deep=True)` e introspección de atributos.
    """

    inner: Any = Field(...)
    account_id: Optional[str] = Field(default=None)
    workspace_id: Optional[str] = Field(default=None)
    cache_enabled: Optional[bool] = Field(default=None)
    cache_ttl_seconds: Optional[int] = Field(default=None)
    cache_max_temperature: Optional[float] = Field(default=None)
    cache_tool_calls: Optional[bool] = Field(default=None)
    backend_name: str = Field(default="default")

    model_config = ConfigDict(arbitrary_types_allowed=True)

    # ---- Identidad y propiedades proxy hacia inner ----
    @property
    def _llm_type(self) -> str:
        inner_type = getattr(self.inner, "_llm_type", self.inner.__class__.__name__)
        return f"cached-{inner_type}"

    @property
    def _identifying_params(self) -> Dict[str, Any]:
        params = dict(getattr(self.inner, "_identifying_params", {}) or {})
        params["cached_wrapper"] = True
        params["backend_name"] = self.backend_name
        return params

    @property
    def model_name(self) -> Optional[str]:
        return getattr(self.inner, "model_name", None) or getattr(self.inner, "model", None)

    @property
    def model(self) -> Optional[str]:
        return getattr(self.inner, "model", None) or getattr(self.inner, "model_name", None)

    @property
    def provider(self) -> Optional[str]:
        return getattr(self.inner, "provider", None)

    @property
    def custom_llm_provider(self) -> Optional[str]:
        return getattr(self.inner, "custom_llm_provider", None)

    @property
    def api_base(self) -> Optional[str]:
        return getattr(self.inner, "api_base", None)

    @property
    def base_url(self) -> Optional[str]:
        return getattr(self.inner, "base_url", None)

    @property
    def temperature(self) -> Optional[float]:
        return getattr(self.inner, "temperature", None)

    @property
    def extra_body(self) -> Optional[Dict[str, Any]]:
        return getattr(self.inner, "extra_body", None)

    @property
    def streaming(self) -> bool:
        return bool(getattr(self.inner, "streaming", False))

    @streaming.setter
    def streaming(self, value: bool) -> None:
        if hasattr(self.inner, "streaming"):
            setattr(self.inner, "streaming", bool(value))

    def _effective_config(self) -> LLMCacheConfig:
        base = get_cache_backend(self.backend_name).config
        return LLMCacheConfig(
            enabled=base.enabled if self.cache_enabled is None else self.cache_enabled,
            redis_url=base.redis_url,
            ttl_seconds=base.ttl_seconds
            if self.cache_ttl_seconds is None
            else self.cache_ttl_seconds,
            timeout_ms=base.timeout_ms,
            circuit_breaker_seconds=base.circuit_breaker_seconds,
            max_payload_bytes=base.max_payload_bytes,
            max_temperature=base.max_temperature
            if self.cache_max_temperature is None
            else self.cache_max_temperature,
            cache_tool_calls=base.cache_tool_calls
            if self.cache_tool_calls is None
            else self.cache_tool_calls,
            key_prefix=base.key_prefix,
            normalize_time_prompt=base.normalize_time_prompt,
        )

    def _prepare_cache_context(
        self,
        messages: Sequence[BaseMessage],
        stop: Optional[Sequence[str]],
        kwargs: Dict[str, Any],
    ) -> Tuple[Optional[str], Optional[str], LLMCacheConfig, Dict[str, Any]]:
        """
        Resuelve si la llamada es cacheable y construye la clave.
        Retorna `(cache_key, bypass_reason, cfg, clean_kwargs)`.
        """
        cfg = self._effective_config()
        clean_kwargs = dict(kwargs)
        explicit_bypass = bool(
            clean_kwargs.pop("bypass_llm_cache", False)
            or clean_kwargs.pop("cache_bypass", False)
        )
        explicit_account_id = clean_kwargs.pop("cache_account_id", None)
        explicit_workspace_id = clean_kwargs.pop("cache_workspace_id", None)
        # Evitar fuga de metadata interna de LangChain structured_output hacia backends directos
        clean_kwargs.pop("ls_structured_output_format", None)

        if not cfg.enabled:
            return None, "cache_disabled", cfg, clean_kwargs
        if explicit_bypass:
            return None, "explicit_bypass", cfg, clean_kwargs

        resolved_account = _resolve_active_account_id(
            explicit_account_id=explicit_account_id,
            wrapper_account_id=self.account_id,
        )
        if not resolved_account:
            # Invariante obligatorio: bypass total sin account_id (cero fuga cross-tenant)
            return None, "missing_account_id", cfg, clean_kwargs

        resolved_workspace = _resolve_active_workspace_id(
            explicit_workspace_id=explicit_workspace_id,
            wrapper_workspace_id=self.workspace_id,
        )

        cache_key, reason = build_cache_key(
            account_id=resolved_account,
            workspace_id=resolved_workspace,
            llm=self.inner,
            messages=messages,
            stop=stop,
            kwargs=clean_kwargs,
            config=cfg,
        )
        return cache_key, reason, cfg, clean_kwargs

    # ---- Tool binding y structured output manteniendo el wrapper ----
    def bind_tools(
        self,
        tools: Sequence[Any],
        *,
        tool_choice: Optional[Any] = None,
        **kwargs: Any,
    ) -> Runnable:
        formatted_tools: List[Dict[str, Any]] = []
        for tool in tools:
            if isinstance(tool, dict):
                formatted_tools.append(tool)
            else:
                formatted_tools.append(convert_to_openai_tool(tool))

        binding_kwargs: Dict[str, Any] = {"tools": formatted_tools, **kwargs}
        if tool_choice is not None:
            binding_kwargs["tool_choice"] = tool_choice
        return self.bind(**binding_kwargs)

    def with_structured_output(
        self,
        schema: Union[Dict[str, Any], type],
        *,
        include_raw: bool = False,
        **kwargs: Any,
    ) -> Runnable:
        method = kwargs.get("method")
        if method == "json_mode":
            from langchain_core.output_parsers import JsonOutputParser, PydanticOutputParser

            bound = self.bind(response_format={"type": "json_object"})
            if isinstance(schema, type) and issubclass(schema, BaseModel):
                parser: Any = PydanticOutputParser(pydantic_object=schema)
            else:
                parser = JsonOutputParser()
            if include_raw:
                from operator import itemgetter
                from langchain_core.runnables import RunnableMap, RunnablePassthrough

                return RunnableMap(raw=bound) | RunnablePassthrough.assign(
                    parsed=itemgetter("raw") | parser,
                    parsing_error=lambda _: None,
                )
            return bound | parser

        if method != "json_mode" and (
            type(self.inner).with_structured_output is not BaseChatModel.with_structured_output
        ):
            # Preserva overrides nativos de backends propios (OllamaDirect / Antigravity)
            return self.inner.with_structured_output(
                schema, include_raw=include_raw, **kwargs
            )

        return super().with_structured_output(schema, include_raw=include_raw, **kwargs)

    # ---- Soporte de bypass vía RunnableConfig(configurable={"cache_bypass": True}) ----
    @staticmethod
    def _config_requests_bypass(config: Optional[Any]) -> bool:
        if not isinstance(config, dict):
            return False
        configurable = config.get("configurable")
        if isinstance(configurable, dict) and configurable.get("cache_bypass"):
            return True
        metadata = config.get("metadata")
        if isinstance(metadata, dict) and metadata.get("cache_bypass"):
            return True
        return False

    async def ainvoke(
        self,
        input: Any,
        config: Optional[Any] = None,
        *,
        stop: Optional[List[str]] = None,
        **kwargs: Any,
    ) -> Any:
        if self._config_requests_bypass(config):
            kwargs = {**kwargs, "bypass_llm_cache": True}
        return await super().ainvoke(input, config=config, stop=stop, **kwargs)

    async def astream(
        self,
        input: Any,
        config: Optional[Any] = None,
        *,
        stop: Optional[List[str]] = None,
        **kwargs: Any,
    ) -> AsyncIterator[Any]:
        if self._config_requests_bypass(config):
            kwargs = {**kwargs, "bypass_llm_cache": True}
        async for chunk in super().astream(input, config=config, stop=stop, **kwargs):
            yield chunk

    # ---- Rutas síncronas (delegación transparente sin bloquear event loops) ----
    def _generate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        clean_kwargs = dict(kwargs)
        clean_kwargs.pop("bypass_llm_cache", None)
        clean_kwargs.pop("cache_bypass", None)
        clean_kwargs.pop("cache_account_id", None)
        clean_kwargs.pop("cache_workspace_id", None)
        clean_kwargs.pop("ls_structured_output_format", None)
        result = self.inner._generate(messages, stop=stop, run_manager=run_manager, **clean_kwargs)
        if result.generations:
            _attach_cache_meta_to_message(
                result.generations[0].message,
                {"hit": False, "bypass": True, "reason": "sync_path"},
            )
        return result

    def _stream(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        clean_kwargs = dict(kwargs)
        clean_kwargs.pop("bypass_llm_cache", None)
        clean_kwargs.pop("cache_bypass", None)
        clean_kwargs.pop("cache_account_id", None)
        clean_kwargs.pop("cache_workspace_id", None)
        clean_kwargs.pop("ls_structured_output_format", None)
        yield from self.inner._stream(messages, stop=stop, run_manager=run_manager, **clean_kwargs)

    # ---- Rutas asíncronas principales (_agenerate y _astream) ----
    async def _agenerate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        cache_key, bypass_reason, cfg, clean_kwargs = self._prepare_cache_context(
            messages, stop, kwargs
        )
        backend = get_cache_backend(self.backend_name)
        identity = _extract_model_identity(self.inner)

        if cache_key is not None:
            t0 = time.perf_counter()
            cached = await backend.aget(cache_key)
            if cached is not None:
                latency_ms = (time.perf_counter() - t0) * 1000.0
                response_metadata, usage_metadata = _build_hit_metadata(
                    cache_key=cache_key,
                    backend_name=backend.name,
                    latency_ms=latency_ms,
                    identity=identity,
                )
                reasoning = str(cached.get("reasoning") or "")
                additional_kwargs: Dict[str, Any] = {}
                if reasoning:
                    additional_kwargs["reasoning_content"] = reasoning
                    additional_kwargs["thinking"] = reasoning
                cached_tool_calls = cached.get("tool_calls") or []
                restored_tool_calls = (
                    _clone_tool_calls_with_fresh_ids(cached_tool_calls)
                    if cached_tool_calls
                    else []
                )
                ai_msg = AIMessage(
                    content=cached.get("content", ""),
                    additional_kwargs=additional_kwargs,
                    tool_calls=restored_tool_calls,
                    response_metadata=response_metadata,
                    usage_metadata=cast(Any, usage_metadata),
                )
                return ChatResult(generations=[ChatGeneration(message=ai_msg)])

        result = await self.inner._agenerate(
            messages, stop=stop, run_manager=run_manager, **clean_kwargs
        )

        if not result.generations:
            return result

        ai_msg = result.generations[0].message
        if cache_key is None:
            _attach_cache_meta_to_message(
                ai_msg,
                {"hit": False, "bypass": True, "reason": bypass_reason},
            )
            return result

        content = ai_msg.content if isinstance(ai_msg.content, str) else _extract_text_from_content(ai_msg.content)
        reasoning = _extract_reasoning_from_message(ai_msg)
        tool_calls = list(getattr(ai_msg, "tool_calls", None) or [])

        should_store = bool(content or reasoning or (cfg.cache_tool_calls and tool_calls))
        if tool_calls and not cfg.cache_tool_calls:
            should_store = False

        stored = False
        if should_store:
            entry = {
                "v": 1,
                "content": content,
                "reasoning": reasoning,
                "tool_calls": tool_calls if cfg.cache_tool_calls else [],
                "provider": identity["provider"],
                "model": identity["model"],
                "cached_at": time.time(),
            }
            stored = await backend.aset(cache_key, entry, ttl_seconds=cfg.ttl_seconds)

        _attach_cache_meta_to_message(
            ai_msg,
            {
                "hit": False,
                "bypass": False,
                "stored": stored,
                "key": cache_key,
                "skipped_reason": "tool_calls_disabled" if (tool_calls and not cfg.cache_tool_calls) else None,
            },
        )
        return result

    async def _astream(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        cache_key, bypass_reason, cfg, clean_kwargs = self._prepare_cache_context(
            messages, stop, kwargs
        )
        backend = get_cache_backend(self.backend_name)
        identity = _extract_model_identity(self.inner)

        # 1. Intentar Cache HIT (<50ms)
        if cache_key is not None:
            t0 = time.perf_counter()
            cached = await backend.aget(cache_key)
            if cached is not None:
                latency_ms = (time.perf_counter() - t0) * 1000.0
                response_metadata, usage_metadata = _build_hit_metadata(
                    cache_key=cache_key,
                    backend_name=backend.name,
                    latency_ms=latency_ms,
                    identity=identity,
                )
                reasoning = str(cached.get("reasoning") or "")
                content = str(cached.get("content") or "")
                cached_tool_calls = cached.get("tool_calls") or []
                restored_tool_calls = (
                    _clone_tool_calls_with_fresh_ids(cached_tool_calls)
                    if cached_tool_calls
                    else []
                )

                if reasoning:
                    yield ChatGenerationChunk(
                        message=AIMessageChunk(
                            content="",
                            additional_kwargs={
                                "reasoning_content": reasoning,
                                "thinking": reasoning,
                            },
                        )
                    )

                yield ChatGenerationChunk(
                    message=AIMessageChunk(
                        content=content,
                        tool_calls=restored_tool_calls,
                        response_metadata=response_metadata,
                        usage_metadata=cast(Any, usage_metadata),
                    )
                )
                return

        # 2. Cache MISS o BYPASS: stream real desde inner acumulando limpiamente
        content_parts: List[str] = []
        reasoning_parts: List[str] = []
        raw_tool_calls_map: Dict[Union[int, str], Dict[str, Any]] = {}
        direct_tool_calls: List[Dict[str, Any]] = []
        saw_tool_activity = False
        completed_cleanly = False

        async for chunk in self.inner._astream(
            messages, stop=stop, run_manager=run_manager, **clean_kwargs
        ):
            msg = chunk.message
            if isinstance(msg, AIMessage):
                text_part = _extract_text_from_content(msg.content)
                if text_part:
                    content_parts.append(text_part)

                reasoning_part = _extract_reasoning_from_message(msg)
                if reasoning_part:
                    reasoning_parts.append(reasoning_part)

                tc_chunks = getattr(msg, "tool_call_chunks", None)
                if tc_chunks:
                    saw_tool_activity = True
                    for tc_chunk in tc_chunks:
                        key = tc_chunk.get("index")
                        if key is None:
                            key = tc_chunk.get("id") or len(raw_tool_calls_map)
                        if key not in raw_tool_calls_map:
                            raw_tool_calls_map[key] = {
                                "name": tc_chunk.get("name") or "",
                                "args_parts": [],
                                "id": tc_chunk.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                            }
                        entry = raw_tool_calls_map[key]
                        if tc_chunk.get("name"):
                            entry["name"] = tc_chunk["name"]
                        if tc_chunk.get("id"):
                            entry["id"] = tc_chunk["id"]
                        if tc_chunk.get("args"):
                            entry["args_parts"].append(tc_chunk["args"])
                elif getattr(msg, "tool_calls", None):
                    saw_tool_activity = True
                    direct_tool_calls.extend(list(msg.tool_calls))

            yield chunk

        completed_cleanly = True

        # 3. Persistir solo si completó limpiamente y es elegible
        if not completed_cleanly or cache_key is None:
            return

        full_content = "".join(content_parts)
        full_reasoning = "".join(reasoning_parts)

        if saw_tool_activity and not cfg.cache_tool_calls:
            return

        consolidated_tools = (
            _consolidate_tool_calls(raw_tool_calls_map, direct_tool_calls)
            if (saw_tool_activity and cfg.cache_tool_calls)
            else []
        )

        if not (full_content or full_reasoning or consolidated_tools):
            return

        entry = {
            "v": 1,
            "content": full_content,
            "reasoning": full_reasoning,
            "tool_calls": consolidated_tools,
            "provider": identity["provider"],
            "model": identity["model"],
            "cached_at": time.time(),
        }
        await backend.aset(cache_key, entry, ttl_seconds=cfg.ttl_seconds)


def wrap_llm_with_cache(
    llm: Any,
    *,
    account_id: Optional[Union[str, uuid.UUID]] = None,
    workspace_id: Optional[Union[str, uuid.UUID]] = None,
    cache_enabled: Optional[bool] = None,
    cache_ttl_seconds: Optional[int] = None,
    cache_max_temperature: Optional[float] = None,
    cache_tool_calls: Optional[bool] = None,
    backend_name: str = "default",
) -> Any:
    """
    Envuelve una instancia `BaseChatModel` con `CachedChatModel` evitando doble wrapping.
    """
    if llm is None or isinstance(llm, CachedChatModel):
        return llm
    if not isinstance(llm, BaseChatModel):
        return llm
    return CachedChatModel(
        inner=llm,
        account_id=_clean_id(account_id),
        workspace_id=_clean_id(workspace_id),
        cache_enabled=cache_enabled,
        cache_ttl_seconds=cache_ttl_seconds,
        cache_max_temperature=cache_max_temperature,
        cache_tool_calls=cache_tool_calls,
        backend_name=backend_name,
    )
