import asyncio
import copy
import threading
import time
import uuid
from typing import Any, AsyncIterator, Dict, Iterator, List, Optional

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
)
from langchain_core.messages.tool import ToolCallChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from pydantic import BaseModel, ConfigDict, Field

from core.llm_cache import (
    CachedChatModel,
    LLMCacheConfig,
    LoopBoundRedisBackend,
    build_cache_key,
    normalize_system_prompt_time,
    register_cache_backend,
    reset_active_workspace_id,
    reset_cache_account_id,
    set_active_workspace_id,
    set_cache_account_id,
    unregister_cache_backend,
    wrap_llm_with_cache,
)


# ---------------------------------------------------------------------------
# Fakes ligeros (simulan ChatLiteLLM / OllamaDirect / Antigravity y Redis)
# ---------------------------------------------------------------------------
class _FakeAsyncRedis:
    """Fake Redis async con lock interno (no deepcopyable) para validar seguridad."""

    def __init__(
        self,
        store: Optional[Dict[str, str]] = None,
        *,
        delay_s: float = 0.0,
        fail_with: Optional[Exception] = None,
    ) -> None:
        self.store = store if store is not None else {}
        self.delay_s = delay_s
        self.fail_with = fail_with
        self.get_calls = 0
        self.set_calls = 0
        self.closed = False
        self._non_copyable_lock = threading.Lock()

    async def get(self, key: str) -> Optional[str]:
        self.get_calls += 1
        if self.delay_s > 0:
            await asyncio.sleep(self.delay_s)
        if self.fail_with is not None:
            raise self.fail_with
        return self.store.get(key)

    async def set(self, key: str, value: str, ex: Optional[int] = None) -> bool:
        self.set_calls += 1
        if self.delay_s > 0:
            await asyncio.sleep(self.delay_s)
        if self.fail_with is not None:
            raise self.fail_with
        self.store[key] = value
        return True

    async def aclose(self) -> None:
        self.closed = True


class _StubChatModel(BaseChatModel):
    model_name: str = Field(default="openrouter/google/gemini-2.5-flash")
    custom_llm_provider: str = Field(default="openrouter")
    api_base: str = Field(default="https://openrouter.ai/api/v1")
    temperature: Optional[float] = Field(default=0.2)
    streaming: bool = Field(default=True)
    extra_body: Dict[str, Any] = Field(default_factory=lambda: {"include_reasoning": True})

    reply_text: str = Field(default="Respuesta de prueba")
    reply_reasoning: str = Field(default="")
    reply_tool_calls: List[Dict[str, Any]] = Field(default_factory=list)
    stream_tool_call_chunks: bool = Field(default=False)
    fail_mid_stream: bool = Field(default=False)

    invoke_count: int = Field(default=0)
    stream_count: int = Field(default=0)
    last_kwargs: Dict[str, Any] = Field(default_factory=dict)

    model_config = ConfigDict(arbitrary_types_allowed=True)

    @property
    def _llm_type(self) -> str:
        return "stub-chat"

    def _generate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.invoke_count += 1
        self.last_kwargs = dict(kwargs)
        add_kwargs: Dict[str, Any] = {}
        if self.reply_reasoning:
            add_kwargs["reasoning_content"] = self.reply_reasoning
        msg = AIMessage(
            content=self.reply_text,
            additional_kwargs=add_kwargs,
            tool_calls=list(self.reply_tool_calls),
            usage_metadata={"input_tokens": 120, "output_tokens": 45, "total_tokens": 165},
            response_metadata={"token_usage": {"prompt_tokens": 120, "completion_tokens": 45, "total_tokens": 165}},
        )
        return ChatResult(generations=[ChatGeneration(message=msg)])

    async def _agenerate(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        return self._generate(messages, stop=stop, run_manager=run_manager, **kwargs)

    def _stream(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        self.stream_count += 1
        self.last_kwargs = dict(kwargs)
        yield ChatGenerationChunk(message=AIMessageChunk(content=self.reply_text))

    async def _astream(
        self,
        messages: List[BaseMessage],
        stop: Optional[List[str]] = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        self.stream_count += 1
        self.last_kwargs = dict(kwargs)

        if self.reply_reasoning:
            for part in (self.reply_reasoning[:6], self.reply_reasoning[6:]):
                if part:
                    yield ChatGenerationChunk(
                        message=AIMessageChunk(
                            content="",
                            additional_kwargs={"thinking": part},
                        )
                    )

        if self.reply_text:
            mid = max(1, len(self.reply_text) // 2)
            yield ChatGenerationChunk(message=AIMessageChunk(content=self.reply_text[:mid]))
            if self.fail_mid_stream:
                raise RuntimeError("Conexión cortada a mitad del stream")
            if self.reply_text[mid:]:
                yield ChatGenerationChunk(message=AIMessageChunk(content=self.reply_text[mid:]))

        if self.reply_tool_calls:
            if self.stream_tool_call_chunks:
                for idx, tc in enumerate(self.reply_tool_calls):
                    yield ChatGenerationChunk(
                        message=AIMessageChunk(
                            content="",
                            tool_call_chunks=[
                                ToolCallChunk(
                                    name=tc["name"],
                                    args='{"query":',
                                    id=tc["id"],
                                    index=idx,
                                )
                            ],
                        )
                    )
                    yield ChatGenerationChunk(
                        message=AIMessageChunk(
                            content="",
                            tool_call_chunks=[
                                ToolCallChunk(
                                    name=None,
                                    args=' "kognito"}',
                                    id=None,
                                    index=idx,
                                )
                            ],
                        )
                    )
            else:
                yield ChatGenerationChunk(
                    message=AIMessageChunk(content="", tool_calls=list(self.reply_tool_calls))
                )


def _register_fake_backend(
    *,
    store: Optional[Dict[str, str]] = None,
    delay_s: float = 0.0,
    fail_with: Optional[Exception] = None,
    timeout_ms: int = 50,
    circuit_breaker_seconds: float = 30.0,
    max_payload_bytes: int = 524_288,
    cache_tool_calls: bool = False,
) -> tuple[str, LoopBoundRedisBackend, List[_FakeAsyncRedis]]:
    name = f"test_{uuid.uuid4().hex[:10]}"
    shared_store = store if store is not None else {}
    created_clients: List[_FakeAsyncRedis] = []

    def _factory(_cfg: LLMCacheConfig) -> _FakeAsyncRedis:
        client = _FakeAsyncRedis(shared_store, delay_s=delay_s, fail_with=fail_with)
        created_clients.append(client)
        return client

    cfg = LLMCacheConfig(
        enabled=True,
        ttl_seconds=300,
        timeout_ms=timeout_ms,
        circuit_breaker_seconds=circuit_breaker_seconds,
        max_payload_bytes=max_payload_bytes,
        cache_tool_calls=cache_tool_calls,
    )
    backend = LoopBoundRedisBackend(config=cfg, client_factory=_factory, name="fake-redis")
    register_cache_backend(name, backend)
    return name, backend, created_clients


# ---------------------------------------------------------------------------
# 1. Bypass obligatorio sin account_id y aislamiento multi-tenant
# ---------------------------------------------------------------------------
def test_bypass_when_account_id_missing():
    backend_name, _, clients = _register_fake_backend()
    try:
        stub = _StubChatModel(reply_text="Sin cuenta")
        cached = CachedChatModel(inner=stub, backend_name=backend_name)

        async def _run():
            r1 = await cached.ainvoke([HumanMessage(content="Hola")])
            r2 = await cached.ainvoke([HumanMessage(content="Hola")])
            return r1, r2

        r1, r2 = asyncio.run(_run())
        assert stub.invoke_count == 2
        assert clients == []  # Ni siquiera tocó Redis
        assert r1.response_metadata["kognito_cache"] == {
            "hit": False,
            "bypass": True,
            "reason": "missing_account_id",
        }
        assert r2.response_metadata["kognito_cache"]["reason"] == "missing_account_id"
    finally:
        unregister_cache_backend(backend_name)


def test_multi_tenant_and_workspace_isolation():
    backend_name, _, _ = _register_fake_backend()
    try:
        stub = _StubChatModel(reply_text="Respuesta aislada")
        cached = CachedChatModel(inner=stub, backend_name=backend_name)

        async def _run():
            # Cuenta A, workspace 1
            t_acc = set_cache_account_id("acc-A")
            t_ws = set_active_workspace_id("ws-1")
            try:
                r1 = await cached.ainvoke([HumanMessage(content="¿Cuál es la política?")])
                r1_hit = await cached.ainvoke([HumanMessage(content="¿Cuál es la política?")])
            finally:
                reset_active_workspace_id(t_ws)
                reset_cache_account_id(t_acc)

            # Cuenta A, workspace 2 -> debe ser MISS (distinto workspace)
            t_acc = set_cache_account_id("acc-A")
            t_ws = set_active_workspace_id("ws-2")
            try:
                r2 = await cached.ainvoke([HumanMessage(content="¿Cuál es la política?")])
            finally:
                reset_active_workspace_id(t_ws)
                reset_cache_account_id(t_acc)

            # Cuenta B, workspace 1 -> debe ser MISS (distinto tenant)
            t_acc = set_cache_account_id("acc-B")
            t_ws = set_active_workspace_id("ws-1")
            try:
                r3 = await cached.ainvoke([HumanMessage(content="¿Cuál es la política?")])
            finally:
                reset_active_workspace_id(t_ws)
                reset_cache_account_id(t_acc)

            return r1, r1_hit, r2, r3

        r1, r1_hit, r2, r3 = asyncio.run(_run())
        assert stub.invoke_count == 3
        assert r1.response_metadata["kognito_cache"]["hit"] is False
        assert r1_hit.response_metadata["kognito_cache"]["hit"] is True
        assert r2.response_metadata["kognito_cache"]["hit"] is False
        assert r3.response_metadata["kognito_cache"]["hit"] is False
        assert ":acc-A:ws-1:" in r1_hit.response_metadata["kognito_cache"]["key"]
        assert ":acc-A:ws-2:" in r2.response_metadata["kognito_cache"]["key"]
        assert ":acc-B:ws-1:" in r3.response_metadata["kognito_cache"]["key"]
    finally:
        unregister_cache_backend(backend_name)


# ---------------------------------------------------------------------------
# 2. Metadata kognito_cache + tokens en 0 para T6 + latencia <50ms
# ---------------------------------------------------------------------------
def test_hit_sets_t6_zero_tokens_metadata_and_under_50ms():
    backend_name, _, _ = _register_fake_backend()
    try:
        stub = _StubChatModel(reply_text="Resumen ejecutivo verificado")
        cached = CachedChatModel(
            inner=stub,
            account_id="acc-t6",
            workspace_id="ws-t6",
            backend_name=backend_name,
        )

        async def _run():
            miss_res = await cached.ainvoke([HumanMessage(content="Resume el acta")])
            t0 = time.perf_counter()
            hit_res = await cached.ainvoke([HumanMessage(content="Resume el acta")])
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return miss_res, hit_res, elapsed_ms

        miss_res, hit_res, elapsed_ms = asyncio.run(_run())
        assert stub.invoke_count == 1
        # En MISS conserva los tokens reales del proveedor
        assert miss_res.usage_metadata["total_tokens"] == 165
        assert miss_res.response_metadata["kognito_cache"]["hit"] is False
        assert miss_res.response_metadata["kognito_cache"]["stored"] is True

        # En HIT imputa 0 tokens y metadata de auditoría T6
        assert hit_res.content == "Resumen ejecutivo verificado"
        assert hit_res.usage_metadata == {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
        }
        assert hit_res.response_metadata["token_usage"] == {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        }
        meta = hit_res.response_metadata["kognito_cache"]
        assert meta["hit"] is True
        assert meta["bypass"] is False
        assert meta["backend"] == "fake-redis"
        assert meta["latency_ms"] < 50.0
        assert elapsed_ms < 50.0
    finally:
        unregister_cache_backend(backend_name)


# ---------------------------------------------------------------------------
# 3. Singleton por event loop
# ---------------------------------------------------------------------------
def test_singleton_client_per_event_loop():
    backend_name, backend, clients = _register_fake_backend()
    try:
        async def _use_twice():
            c1 = backend.get_loop_client()
            c2 = backend.get_loop_client()
            assert c1 is c2
            return id(c1)

        loop1_client_id = asyncio.run(_use_twice())
        loop2_client_id = asyncio.run(_use_twice())

        assert len(clients) == 2
        assert loop1_client_id != loop2_client_id
    finally:
        unregister_cache_backend(backend_name)


# ---------------------------------------------------------------------------
# 4. Regex preservando la fecha y bypass temporal
# ---------------------------------------------------------------------------
def test_system_prompt_time_normalization_preserves_date():
    sys_t1 = (
        "Eres KAI.\n"
        "<b>📅 FECHA Y HORA ACTUAL:</b>\n"
        "Hoy es lunes, 7 de diciembre de 2026 y son las 01:30:23.\n"
        "Usa esta información."
    )
    sys_t2 = (
        "Eres KAI.\n"
        "<b>📅 FECHA Y HORA ACTUAL:</b>\n"
        "Hoy es lunes, 7 de diciembre de 2026 y son las 19:45:59.\n"
        "Usa esta información."
    )
    sys_next_day = (
        "Eres KAI.\n"
        "<b>📅 FECHA Y HORA ACTUAL:</b>\n"
        "Hoy es martes, 8 de diciembre de 2026 y son las 01:30:23.\n"
        "Usa esta información."
    )

    assert "lunes, 7 de diciembre de 2026" in normalize_system_prompt_time(sys_t1)
    assert normalize_system_prompt_time(sys_t1) == normalize_system_prompt_time(sys_t2)
    assert normalize_system_prompt_time(sys_t1) != normalize_system_prompt_time(sys_next_day)

    stub = _StubChatModel()
    k1, r1 = build_cache_key(
        account_id="acc-1",
        workspace_id="ws-1",
        llm=stub,
        messages=[SystemMessage(content=sys_t1), HumanMessage(content="Explica RAG 2.0")],
    )
    k2, r2 = build_cache_key(
        account_id="acc-1",
        workspace_id="ws-1",
        llm=stub,
        messages=[SystemMessage(content=sys_t2), HumanMessage(content="Explica RAG 2.0")],
    )
    k3, r3 = build_cache_key(
        account_id="acc-1",
        workspace_id="ws-1",
        llm=stub,
        messages=[SystemMessage(content=sys_next_day), HumanMessage(content="Explica RAG 2.0")],
    )
    assert r1 is None and r2 is None and r3 is None
    assert k1 == k2
    assert k1 != k3

    # Pregunta temporal -> bypass obligatorio
    k_temp, reason_temp = build_cache_key(
        account_id="acc-1",
        workspace_id="ws-1",
        llm=stub,
        messages=[SystemMessage(content=sys_t1), HumanMessage(content="¿Qué hora es ahora mismo?")],
    )
    assert k_temp is None
    assert reason_temp == "temporal_query"


# ---------------------------------------------------------------------------
# 5. astream con reasoning_content, bind(tools=...) y tool_calls
# ---------------------------------------------------------------------------
def test_astream_preserves_reasoning_and_zero_tokens_on_hit():
    backend_name, _, _ = _register_fake_backend()
    try:
        stub = _StubChatModel(
            reply_reasoning="Paso 1: analizar contexto.",
            reply_text="Respuesta final clara.",
        )
        cached = CachedChatModel(
            inner=stub,
            account_id="acc-stream",
            workspace_id="ws-stream",
            backend_name=backend_name,
        )
        tools = [
            {"type": "function", "function": {"name": "search_notes", "parameters": {"type": "object"}}}
        ]
        bound = cached.bind(tools=tools, tool_choice="auto")

        async def _collect():
            chunks = []
            async for ch in bound.astream([HumanMessage(content="Analiza mis notas")]):
                chunks.append(ch)
            return chunks

        miss_chunks = asyncio.run(_collect())
        hit_chunks = asyncio.run(_collect())

        assert stub.stream_count == 1
        assert len(miss_chunks) >= 2

        # En HIT: chunk 0 = reasoning, chunk 1 = texto + metadata T6
        hit_reasoning = "".join(
            (c.additional_kwargs.get("reasoning_content") or "") for c in hit_chunks
        )
        hit_text = "".join(c.content for c in hit_chunks if isinstance(c.content, str))
        assert hit_reasoning == "Paso 1: analizar contexto."
        assert hit_text == "Respuesta final clara."
        last = hit_chunks[-1]
        assert last.response_metadata["kognito_cache"]["hit"] is True
        assert last.usage_metadata == {
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
        }
    finally:
        unregister_cache_backend(backend_name)


def test_tool_calls_bypass_by_default_and_fresh_ids_when_enabled():
    # A) Por defecto cache_tool_calls=False -> no cachea respuestas con tool_call_chunks
    backend_a, _, clients_a = _register_fake_backend(cache_tool_calls=False)
    try:
        stub_a = _StubChatModel(
            reply_text="",
            reply_tool_calls=[{"name": "search_notes", "args": {"query": "kognito"}, "id": "call_orig_1"}],
            stream_tool_call_chunks=True,
        )
        cached_a = CachedChatModel(
            inner=stub_a, account_id="acc-tc", workspace_id="ws-tc", backend_name=backend_a
        )

        async def _stream_once(model):
            return [c async for c in model.astream([HumanMessage(content="Busca kognito")])]

        asyncio.run(_stream_once(cached_a))
        asyncio.run(_stream_once(cached_a))
        assert stub_a.stream_count == 2
        assert clients_a[0].set_calls == 0
    finally:
        unregister_cache_backend(backend_a)

    # B) Con cache_tool_calls=True -> cachea y regenera IDs frescos en HIT
    backend_b, _, _ = _register_fake_backend(cache_tool_calls=True)
    try:
        stub_b = _StubChatModel(
            reply_text="",
            reply_tool_calls=[{"name": "search_notes", "args": {"query": "kognito"}, "id": "call_orig_1"}],
            stream_tool_call_chunks=True,
        )
        cached_b = CachedChatModel(
            inner=stub_b, account_id="acc-tc", workspace_id="ws-tc", backend_name=backend_b
        )

        async def _run_b():
            c1 = [c async for c in cached_b.astream([HumanMessage(content="Busca kognito")])]
            c2 = [c async for c in cached_b.astream([HumanMessage(content="Busca kognito")])]
            return c1, c2

        _, hit_chunks = asyncio.run(_run_b())
        assert stub_b.stream_count == 1
        restored_tcs = hit_chunks[-1].tool_calls
        assert len(restored_tcs) == 1
        assert restored_tcs[0]["name"] == "search_notes"
        assert restored_tcs[0]["args"] == {"query": "kognito"}
        assert restored_tcs[0]["id"] != "call_orig_1"
    finally:
        unregister_cache_backend(backend_b)


def test_interrupted_stream_never_writes_partial_cache():
    backend_name, _, clients = _register_fake_backend()
    try:
        stub = _StubChatModel(reply_text="Texto parcial que falla", fail_mid_stream=True)
        cached = CachedChatModel(
            inner=stub, account_id="acc-err", workspace_id="ws-err", backend_name=backend_name
        )

        async def _consume():
            async for _ in cached.astream([HumanMessage(content="Genera algo")]):
                pass

        with pytest.raises(RuntimeError, match="Conexión cortada"):
            asyncio.run(_consume())

        assert clients[0].set_calls == 0
    finally:
        unregister_cache_backend(backend_name)


# ---------------------------------------------------------------------------
# 6. Canonización de tools, with_structured_output y deepcopy seguro
# ---------------------------------------------------------------------------
def test_tools_order_canonicalization_and_subset_isolation():
    stub = _StubChatModel()
    t_a = {"type": "function", "function": {"name": "alpha", "parameters": {"type": "object"}}}
    t_b = {"type": "function", "function": {"name": "beta", "parameters": {"type": "object"}}}

    k_ab, _ = build_cache_key(
        account_id="acc-1",
        workspace_id="ws-1",
        llm=stub,
        messages=[HumanMessage(content="Hola")],
        kwargs={"tools": [t_a, t_b], "tool_choice": "auto"},
    )
    k_ba, _ = build_cache_key(
        account_id="acc-1",
        workspace_id="ws-1",
        llm=stub,
        messages=[HumanMessage(content="Hola")],
        kwargs={"tools": [t_b, t_a], "tool_choice": "auto"},
    )
    k_only_a, _ = build_cache_key(
        account_id="acc-1",
        workspace_id="ws-1",
        llm=stub,
        messages=[HumanMessage(content="Hola")],
        kwargs={"tools": [t_a], "tool_choice": "auto"},
    )
    assert k_ab == k_ba
    assert k_ab != k_only_a


def test_with_structured_output_json_mode_is_cached():
    class _Summary(BaseModel):
        title: str
        score: int

    backend_name, _, _ = _register_fake_backend()
    try:
        stub = _StubChatModel(reply_text='{"title": "MVP Cloud", "score": 10}')
        cached = CachedChatModel(
            inner=stub, account_id="acc-so", workspace_id="ws-so", backend_name=backend_name
        )
        structured = cached.with_structured_output(_Summary, method="json_mode")

        async def _run():
            r1 = await structured.ainvoke([HumanMessage(content="Evalúa MVP")])
            r2 = await structured.ainvoke([HumanMessage(content="Evalúa MVP")])
            return r1, r2

        r1, r2 = asyncio.run(_run())
        assert stub.invoke_count == 1
        assert isinstance(r1, _Summary) and isinstance(r2, _Summary)
        assert r1 == r2 == _Summary(title="MVP Cloud", score=10)
    finally:
        unregister_cache_backend(backend_name)


def test_deepcopy_and_attribute_proxies_compatible_with_heartbeat_and_utils():
    backend_name, _, _ = _register_fake_backend()
    try:
        stub = _StubChatModel(
            model_name="openrouter/anthropic/claude-3.5-sonnet",
            custom_llm_provider="openrouter",
            api_base="https://openrouter.ai/api/v1",
            streaming=True,
        )
        cached = wrap_llm_with_cache(
            stub, account_id="acc-cp", workspace_id="ws-cp", backend_name=backend_name
        )
        # Evita doble wrapping
        assert wrap_llm_with_cache(cached) is cached

        # Inicializar cliente Redis fake con lock no-copiable en el loop
        asyncio.run(cached.ainvoke([HumanMessage(content="Warmup")]))

        # Simula core/autonomous_heartbeat.py:120-129 (_clone_llm_without_streaming)
        cloned = copy.deepcopy(cached)
        cloned.streaming = False
        assert cloned.streaming is False
        assert cached.streaming is True  # Mutación aislada en el clon
        assert cloned.model_name == "openrouter/anthropic/claude-3.5-sonnet"
        assert cloned.custom_llm_provider == "openrouter"
        assert cloned.api_base == "https://openrouter.ai/api/v1"

        # También validar Pydantic v2 model_copy(deep=True)
        cloned_v2 = cached.model_copy(deep=True)
        cloned_v2.streaming = False
        assert cloned_v2.streaming is False
        assert cached.streaming is True
    finally:
        unregister_cache_backend(backend_name)


def test_default_backend_fails_open_when_redis_package_absent(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def _blocked_redis_import(name, *args, **kwargs):
        if name == "redis" or name.startswith("redis."):
            raise ImportError("No module named 'redis'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _blocked_redis_import)

    name = f"no_redis_{uuid.uuid4().hex[:8]}"
    backend = LoopBoundRedisBackend(config=LLMCacheConfig(enabled=True), name="redis")
    register_cache_backend(name, backend)
    try:
        stub = _StubChatModel(reply_text="Sin redis funciona igual")
        cached = CachedChatModel(
            inner=stub, account_id="acc-nr", workspace_id="ws-nr", backend_name=name
        )
        res = asyncio.run(cached.ainvoke([HumanMessage(content="Hola")]))
        assert res.content == "Sin redis funciona igual"
        assert stub.invoke_count == 1
        assert res.response_metadata["kognito_cache"]["hit"] is False
        assert res.response_metadata["kognito_cache"]["stored"] is False
    finally:
        unregister_cache_backend(name)


def test_resolves_account_id_from_core_llm_manager_module(monkeypatch):
    import sys
    from types import SimpleNamespace

    backend_name, _, _ = _register_fake_backend()
    fake_mod = SimpleNamespace(get_active_account_id=lambda: "acc-from-llm-manager")
    monkeypatch.setitem(sys.modules, "core.llm_manager", fake_mod)
    try:
        stub = _StubChatModel(reply_text="OK via llm_manager")
        cached = CachedChatModel(inner=stub, backend_name=backend_name)

        async def _run():
            r1 = await cached.ainvoke([HumanMessage(content="Ping")])
            r2 = await cached.ainvoke([HumanMessage(content="Ping")])
            return r1, r2

        r1, r2 = asyncio.run(_run())
        assert stub.invoke_count == 1
        assert r1.response_metadata["kognito_cache"]["hit"] is False
        assert r2.response_metadata["kognito_cache"]["hit"] is True
        assert ":acc-from-llm-manager:default:" in r2.response_metadata["kognito_cache"]["key"]
    finally:
        unregister_cache_backend(backend_name)


# ---------------------------------------------------------------------------
# 7. Fail-open (timeout >50ms, circuit breaker y payload oversize)
# ---------------------------------------------------------------------------
def test_fail_open_timeout_and_circuit_breaker():
    backend_name, backend, clients = _register_fake_backend(
        delay_s=0.12,  # Supera el budget de 30ms
        timeout_ms=30,
        circuit_breaker_seconds=10.0,
    )
    try:
        stub = _StubChatModel(reply_text="Fail-open OK")
        cached = CachedChatModel(
            inner=stub, account_id="acc-fo", workspace_id="ws-fo", backend_name=backend_name
        )

        async def _run():
            r1 = await cached.ainvoke([HumanMessage(content="Consulta lenta")])
            r2 = await cached.ainvoke([HumanMessage(content="Consulta lenta")])
            return r1, r2

        r1, r2 = asyncio.run(_run())
        assert r1.content == "Fail-open OK"
        assert r2.content == "Fail-open OK"
        assert stub.invoke_count == 2
        # El circuit breaker evitó un segundo intento bloqueante contra Redis
        assert clients[0].get_calls == 1
        assert backend._is_circuit_open() is True
    finally:
        unregister_cache_backend(backend_name)


def test_payload_too_large_bypasses_redis():
    backend_name, _, clients = _register_fake_backend(max_payload_bytes=1024)
    try:
        stub = _StubChatModel(reply_text="Imagen analizada")
        cached = CachedChatModel(
            inner=stub, account_id="acc-mm", workspace_id="ws-mm", backend_name=backend_name
        )
        big_b64 = "A" * 2048
        msg = HumanMessage(
            content=[
                {"type": "text", "text": "Describe esto"},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{big_b64}"}},
            ]
        )

        res = asyncio.run(cached.ainvoke([msg]))
        assert res.content == "Imagen analizada"
        assert res.response_metadata["kognito_cache"] == {
            "hit": False,
            "bypass": True,
            "reason": "payload_too_large",
        }
        assert clients == []
    finally:
        unregister_cache_backend(backend_name)


# ---------------------------------------------------------------------------
# 8. Hardening Fase 1 (default disabled, temperature <=0.3, output cap, bypass)
# ---------------------------------------------------------------------------
def test_env_defaults_disabled_and_max_temperature_0_3(monkeypatch):
    monkeypatch.delenv("LLM_CACHE_ENABLED", raising=False)
    monkeypatch.delenv("LLM_CACHE_MAX_TEMPERATURE", raising=False)
    cfg = LLMCacheConfig.from_env()
    assert cfg.enabled is False
    assert cfg.max_temperature == pytest.approx(0.3)


def test_temperature_threshold_allows_0_0_and_0_3_bypasses_0_7():
    backend_name, _, _ = _register_fake_backend()
    try:
        # temperature=0.0 -> HIT
        stub_0 = _StubChatModel(temperature=0.0, reply_text="Determinista")
        c0 = CachedChatModel(
            inner=stub_0, account_id="acc-t", workspace_id="ws-t", backend_name=backend_name
        )
        # temperature=0.3 -> HIT (límite inclusivo)
        stub_03 = _StubChatModel(temperature=0.3, reply_text="RAG preciso")
        c03 = CachedChatModel(
            inner=stub_03, account_id="acc-t", workspace_id="ws-t", backend_name=backend_name
        )
        # temperature=0.7 -> BYPASS automático
        stub_07 = _StubChatModel(temperature=0.7, reply_text="Creativo")
        c07 = CachedChatModel(
            inner=stub_07, account_id="acc-t", workspace_id="ws-t", backend_name=backend_name
        )

        async def _run():
            await c0.ainvoke([HumanMessage(content="Pregunta A")])
            hit0 = await c0.ainvoke([HumanMessage(content="Pregunta A")])

            await c03.ainvoke([HumanMessage(content="Pregunta B")])
            hit03 = await c03.ainvoke([HumanMessage(content="Pregunta B")])

            b1 = await c07.ainvoke([HumanMessage(content="Pregunta C")])
            b2 = await c07.ainvoke([HumanMessage(content="Pregunta C")])

            # Override puntual por kwarg >0.3 sobre modelo 0.0 -> BYPASS
            b_kw = await c0.ainvoke([HumanMessage(content="Pregunta A")], temperature=0.8)
            return hit0, hit03, b1, b2, b_kw

        hit0, hit03, b1, b2, b_kw = asyncio.run(_run())
        assert stub_0.invoke_count == 2  # 1 miss + 1 kwarg bypass
        assert hit0.response_metadata["kognito_cache"]["hit"] is True
        assert stub_03.invoke_count == 1
        assert hit03.response_metadata["kognito_cache"]["hit"] is True
        assert stub_07.invoke_count == 2
        assert b1.response_metadata["kognito_cache"]["reason"] == "temperature_above_threshold"
        assert b2.response_metadata["kognito_cache"]["reason"] == "temperature_above_threshold"
        assert b_kw.response_metadata["kognito_cache"]["reason"] == "temperature_above_threshold"
    finally:
        unregister_cache_backend(backend_name)


def test_output_payload_too_large_skips_redis_set():
    backend_name, _, clients = _register_fake_backend(max_payload_bytes=1024)
    try:
        stub = _StubChatModel(reply_text="X" * 2048)
        cached = CachedChatModel(
            inner=stub, account_id="acc-out", workspace_id="ws-out", backend_name=backend_name
        )

        async def _run():
            r1 = await cached.ainvoke([HumanMessage(content="Genera texto largo")])
            r2 = await cached.ainvoke([HumanMessage(content="Genera texto largo")])
            return r1, r2

        r1, r2 = asyncio.run(_run())
        assert stub.invoke_count == 2
        assert r1.response_metadata["kognito_cache"]["stored"] is False
        assert r2.response_metadata["kognito_cache"]["hit"] is False
        assert clients[0].set_calls == 0
    finally:
        unregister_cache_backend(backend_name)


def test_runnable_config_cache_bypass_and_live_state_intent():
    backend_name, _, _ = _register_fake_backend()
    try:
        stub = _StubChatModel(reply_text="Fresco")
        cached = CachedChatModel(
            inner=stub, account_id="acc-bp", workspace_id="ws-bp", backend_name=backend_name
        )

        async def _run():
            await cached.ainvoke([HumanMessage(content="Resumen estable")])
            r_bp = await cached.ainvoke(
                [HumanMessage(content="Resumen estable")],
                config={"configurable": {"cache_bypass": True}},
            )
            chunks_bp = [
                c
                async for c in cached.astream(
                    [HumanMessage(content="Resumen estable")],
                    config={"configurable": {"cache_bypass": True}},
                )
            ]
            r_live = await cached.ainvoke([HumanMessage(content="Revisa mis correos pendientes")])
            return r_bp, chunks_bp, r_live

        r_bp, chunks_bp, r_live = asyncio.run(_run())
        assert stub.invoke_count == 3  # 1 miss + 1 config bypass + 1 live-state bypass
        assert stub.stream_count == 1
        assert len(chunks_bp) >= 1
        assert r_bp.response_metadata["kognito_cache"]["reason"] == "explicit_bypass"
        assert r_live.response_metadata["kognito_cache"]["reason"] == "temporal_query"
    finally:
        unregister_cache_backend(backend_name)


def test_custom_inner_with_structured_output_preserved():
    class _CustomStructuredStub(_StubChatModel):
        custom_so_called: int = Field(default=0)

        def with_structured_output(self, schema: Any, **kwargs: Any) -> Any:
            self.custom_so_called += 1
            return "custom-structured-runnable"

    class _Item(BaseModel):
        name: str

    stub = _CustomStructuredStub()
    cached = CachedChatModel(inner=stub, account_id="acc-cs", workspace_id="ws-cs")
    result = cached.with_structured_output(_Item)
    assert result == "custom-structured-runnable"
    assert stub.custom_so_called == 1


def test_step2_llm_manager_and_invoke_llm_cached_wiring():
    from core import llm_manager

    backend_name, _, _ = _register_fake_backend()
    try:
        stub = _StubChatModel(temperature=0.0, reply_text="Desde _invoke_llm_cached")
        wrapped = CachedChatModel(
            inner=stub,
            account_id="acc-step2",
            backend_name=backend_name,
        )

        async def _run():
            tok = llm_manager.set_active_workspace_id("ws-step2")
            try:
                assert llm_manager.get_active_workspace_id() == "ws-step2"
                r1 = await llm_manager._invoke_llm_cached(wrapped, "Pregunta fija")
                r2 = await llm_manager._invoke_llm_cached(wrapped, "Pregunta fija")
                return r1, r2
            finally:
                llm_manager.reset_active_workspace_id(tok)

        r1, r2 = asyncio.run(_run())
        assert stub.invoke_count == 1
        assert r1.response_metadata["kognito_cache"]["hit"] is False
        assert r2.response_metadata["kognito_cache"]["hit"] is True
        assert ":acc-step2:ws-step2:" in r2.response_metadata["kognito_cache"]["key"]
    finally:
        unregister_cache_backend(backend_name)


# ---------------------------------------------------------------------------
# 9. Integración real contra kognito_redis (localhost:6379) <50ms
# ---------------------------------------------------------------------------
def test_live_redis_integration_under_50ms_and_tenant_isolation():
    import redis.asyncio as aioredis

    prefix = f"kognito:llm_cache:test:{uuid.uuid4().hex[:8]}"
    backend_name = f"live_redis_{uuid.uuid4().hex[:8]}"
    cfg = LLMCacheConfig(
        enabled=True,
        redis_url="redis://localhost:6379/0",
        ttl_seconds=60,
        timeout_ms=50,
        max_temperature=0.3,
        key_prefix=prefix,
    )
    backend = LoopBoundRedisBackend(config=cfg, name="redis-live")
    register_cache_backend(backend_name, backend)

    try:
        async def _run_live():
            probe = aioredis.from_url("redis://localhost:6379/0", socket_timeout=0.5)
            try:
                pong = await probe.ping()
                assert pong is True
            finally:
                await probe.aclose()

            stub = _StubChatModel(
                temperature=0.2,
                reply_reasoning="Verificación en Redis real.",
                reply_text="Respuesta verificada desde kognito_redis",
            )
            cached = CachedChatModel(
                inner=stub,
                account_id="acc-live-1",
                workspace_id="ws-live-1",
                backend_name=backend_name,
            )

            # 1) ainvoke: MISS -> HIT <50ms
            miss_res = await cached.ainvoke([HumanMessage(content="¿Qué es Kognito Cloud?")])
            t0 = time.perf_counter()
            hit_res = await cached.ainvoke([HumanMessage(content="¿Qué es Kognito Cloud?")])
            hit_elapsed_ms = (time.perf_counter() - t0) * 1000.0

            # 2) astream: HIT <50ms con reasoning + 0 tokens
            t1 = time.perf_counter()
            stream_chunks = [
                c async for c in cached.astream([HumanMessage(content="¿Qué es Kognito Cloud?")])
            ]
            stream_hit_ms = (time.perf_counter() - t1) * 1000.0

            # 3) Verificar TTL > 0 directamente en Redis real
            hit_key = hit_res.response_metadata["kognito_cache"]["key"]
            ttl_probe = aioredis.from_url("redis://localhost:6379/0", decode_responses=True)
            try:
                live_ttl = await ttl_probe.ttl(hit_key)
            finally:
                await ttl_probe.aclose()

            # 4) Aislamiento cross-tenant real en Redis
            other_tenant = CachedChatModel(
                inner=stub,
                account_id="acc-live-2",
                workspace_id="ws-live-1",
                backend_name=backend_name,
            )
            other_res = await other_tenant.ainvoke([HumanMessage(content="¿Qué es Kognito Cloud?")])

            # Limpiar claves de prueba y cerrar cliente del loop
            cleanup = aioredis.from_url("redis://localhost:6379/0", decode_responses=True)
            try:
                keys = [k async for k in cleanup.scan_iter(f"{prefix}:*")]
                if keys:
                    await cleanup.delete(*keys)
            finally:
                await cleanup.aclose()
            await backend.aclose_current_loop()

            return stub, miss_res, hit_res, hit_elapsed_ms, stream_chunks, stream_hit_ms, other_res, live_ttl

        stub, miss_res, hit_res, hit_elapsed_ms, stream_chunks, stream_hit_ms, other_res, live_ttl = (
            asyncio.run(_run_live())
        )

        assert stub.invoke_count == 2  # 1 acc-live-1 + 1 acc-live-2
        assert stub.stream_count == 0  # astream servido directo desde Redis
        assert miss_res.response_metadata["kognito_cache"]["hit"] is False
        assert miss_res.response_metadata["kognito_cache"]["stored"] is True
        assert hit_res.response_metadata["kognito_cache"]["hit"] is True
        assert hit_res.usage_metadata == {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        assert hit_elapsed_ms < 50.0
        assert stream_hit_ms < 50.0
        assert stream_chunks[-1].response_metadata["kognito_cache"]["hit"] is True
        assert 0 < live_ttl <= 60
        assert other_res.response_metadata["kognito_cache"]["hit"] is False
    finally:
        unregister_cache_backend(backend_name)


# ---------------------------------------------------------------------------
# 10. api_base_hash, redacción de credenciales, asyncio.gather y fail-open real
# ---------------------------------------------------------------------------
def test_api_base_hash_separates_endpoints_and_redacts_credentials_in_logs(caplog):
    import logging
    from core.llm_cache import _extract_model_identity, _redact_url_credentials

    stub_local = _StubChatModel(
        model_name="llama3.2",
        custom_llm_provider="ollama",
        api_base="http://localhost:11434/v1/",
    )
    stub_cloud = _StubChatModel(
        model_name="llama3.2",
        custom_llm_provider="ollama",
        api_base="https://ollama.cloud.internal/v1",
    )

    id_local = _extract_model_identity(stub_local)
    id_cloud = _extract_model_identity(stub_cloud)
    assert id_local["api_base_hash"] and len(id_local["api_base_hash"]) == 16
    assert id_cloud["api_base_hash"] and len(id_cloud["api_base_hash"]) == 16
    assert id_local["api_base_hash"] != id_cloud["api_base_hash"]
    assert "ollama.cloud.internal" not in str(id_cloud)

    k1, _ = build_cache_key(
        account_id="acc-1",
        workspace_id="ws-1",
        llm=stub_local,
        messages=[HumanMessage(content="Hola")],
    )
    k2, _ = build_cache_key(
        account_id="acc-1",
        workspace_id="ws-1",
        llm=stub_cloud,
        messages=[HumanMessage(content="Hola")],
    )
    assert k1 != k2

    # Redacción de credenciales en helper y en _trip_circuit
    assert (
        _redact_url_credentials("Error en redis://admin:s3cr3t@10.0.0.2:6379/0")
        == "Error en redis://***@10.0.0.2:6379/0"
    )
    assert (
        _redact_url_credentials("Fallo rediss://:p@ssword123@redis.local:6379/0")
        == "Fallo rediss://***@redis.local:6379/0"
    )

    backend_name, _, _ = _register_fake_backend(
        fail_with=ConnectionError("Auth failed for redis://kognito:TopSecret99@127.0.0.1:6379/0")
    )
    try:
        cached = CachedChatModel(
            inner=stub_local, account_id="acc-red", workspace_id="ws-red", backend_name=backend_name
        )
        with caplog.at_level(logging.WARNING, logger="core.llm_cache"):
            asyncio.run(cached.ainvoke([HumanMessage(content="Test redaction")]))

        joined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
        assert "TopSecret99" not in joined_logs
        assert "kognito:TopSecret99" not in joined_logs
        assert "redis://***@127.0.0.1:6379/0" in joined_logs
    finally:
        unregister_cache_backend(backend_name)


def test_asyncio_gather_isolation_and_context_reset_after_exception():
    from core.llm_cache import get_active_workspace_id

    backend_name, _, _ = _register_fake_backend()
    try:
        class _RaisingOnFlagStub(_StubChatModel):
            async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
                await asyncio.sleep(0.01)
                if any("BOOM" in str(m.content) for m in messages):
                    raise RuntimeError("Fallo simulado en tarea concurrente")
                return self._generate(messages, stop=stop, run_manager=run_manager, **kwargs)

        stub = _RaisingOnFlagStub(temperature=0.0, reply_text="OK concurrente")
        cached = CachedChatModel(inner=stub, backend_name=backend_name)

        async def _worker(acc: str, ws: str, prompt: str):
            t_acc = set_cache_account_id(acc)
            t_ws = set_active_workspace_id(ws)
            try:
                await asyncio.sleep(0.005)
                res = await cached.ainvoke([HumanMessage(content=prompt)])
                return res.response_metadata["kognito_cache"]["key"]
            finally:
                reset_active_workspace_id(t_ws)
                reset_cache_account_id(t_acc)

        async def _run():
            results = await asyncio.gather(
                _worker("acc-c1", "ws-c1", "Consulta compartida"),
                _worker("acc-c2", "ws-c2", "Consulta compartida"),
                _worker("acc-err", "ws-err", "BOOM dispara excepcion"),
                return_exceptions=True,
            )
            # Verificar que el contexto padre quedó limpio tras éxito y excepción
            return results, get_active_workspace_id()

        results, ws_after = asyncio.run(_run())
        assert isinstance(results[0], str) and ":acc-c1:ws-c1:" in results[0]
        assert isinstance(results[1], str) and ":acc-c2:ws-c2:" in results[1]
        assert results[0] != results[1]
        assert isinstance(results[2], RuntimeError)
        assert ws_after is None
    finally:
        unregister_cache_backend(backend_name)


def test_live_redis_fail_open_closed_port_and_credential_redaction(caplog):
    import logging
    import socket

    # Obtener un puerto local efímero garantizado cerrado
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        closed_port = s.getsockname()[1]

    backend_name = f"live_closed_{uuid.uuid4().hex[:8]}"
    cfg = LLMCacheConfig(
        enabled=True,
        redis_url=f"redis://kognito_user:SuperSecretPwd@127.0.0.1:{closed_port}/0",
        ttl_seconds=60,
        timeout_ms=50,
        circuit_breaker_seconds=30.0,
        max_temperature=0.3,
    )
    backend = LoopBoundRedisBackend(config=cfg, name="redis-closed")
    register_cache_backend(backend_name, backend)
    try:
        stub = _StubChatModel(temperature=0.0, reply_text="Degradación elegante OK")
        cached = CachedChatModel(
            inner=stub, account_id="acc-closed", workspace_id="ws-closed", backend_name=backend_name
        )

        async def _run():
            t0 = time.perf_counter()
            r1 = await cached.ainvoke([HumanMessage(content="Hola con Redis caído")])
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            r2 = await cached.ainvoke([HumanMessage(content="Hola con Redis caído")])
            await backend.aclose_current_loop()
            return r1, r2, elapsed_ms

        with caplog.at_level(logging.WARNING, logger="core.llm_cache"):
            r1, r2, elapsed_ms = asyncio.run(_run())

        assert r1.content == "Degradación elegante OK"
        assert r2.content == "Degradación elegante OK"
        assert stub.invoke_count == 2
        assert backend._is_circuit_open() is True
        assert elapsed_ms < 250.0  # fail-open inmediato sin bloquear el request
        joined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
        assert "SuperSecretPwd" not in joined_logs
    finally:
        unregister_cache_backend(backend_name)
