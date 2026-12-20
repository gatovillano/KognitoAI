"""Contratos del gateway beta tras unificación (fuente única, sin lista blanca).

Sin base de datos ni red: ejercita el resolver (sin lista blanca en
beta: se honra el modelo pedido; alias/vacío -> global del admin) y el
orden del endpoint (resolver antes que cuota y LLM). La fuente única
es el panel global; nunca la clave global de Google.
"""

import asyncio
import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from core.beta_model_allowlist import (
    BetaModelNotAllowed,
    BetaModelNotConfigured,
    get_beta_allowed_models,
    normalize_beta_model_id,
    parse_beta_allowed_models,
    resolve_beta_model,
)
import api.public_api as public_api_module


# ---------------------------------------------------------------------------
# 1. Normalización y parseo de la allowlist
# ---------------------------------------------------------------------------
def test_normalize_strips_gemini_prefix_and_case():
    assert normalize_beta_model_id(" Gemini/Gemini-2.0-Flash ") == "gemini-2.0-flash"
    assert normalize_beta_model_id(None) == ""
    assert normalize_beta_model_id("") == ""


def test_parse_dedupes_and_normalizes():
    assert parse_beta_allowed_models(
        "Gemini/Gemini-2.0-Flash, gemini-2.0-flash, gemini-2.5-flash,"
    ) == ("gemini-2.0-flash", "gemini-2.5-flash")
    assert parse_beta_allowed_models(None) == ()
    assert parse_beta_allowed_models("") == ()
    assert parse_beta_allowed_models(["gemini-2.0-flash"]) == ("gemini-2.0-flash",)


# ---------------------------------------------------------------------------
# 2. Resolver: fail-closed y modelo servido siempre el configurado
# ---------------------------------------------------------------------------
def test_resolve_allows_configured_model():
    assert (
        resolve_beta_model(
            "gemini/gemini-2.0-flash",
            allowed_models=["gemini-2.0-flash"],
            configured_model="gemini-2.0-flash",
        )
        == "gemini-2.0-flash"
    )


def test_resolve_allows_alias_and_empty_request():
    assert (
        resolve_beta_model(
            "kognito-agent",
            allowed_models=["gemini-2.0-flash"],
            configured_model="gemini-2.0-flash",
        )
        == "gemini-2.0-flash"
    )
    assert (
        resolve_beta_model(
            "",
            allowed_models=["gemini-2.0-flash"],
            configured_model="gemini-2.0-flash",
        )
        == "gemini-2.0-flash"
    )
    assert (
        resolve_beta_model(
            None,
            allowed_models=["gemini-2.0-flash"],
            configured_model="gemini-2.0-flash",
        )
        == "gemini-2.0-flash"
    )


def test_resolve_default_alias_maps_to_configured_and_never_literal_default():
    resolved = resolve_beta_model(
        "default",
        allowed_models=["meta/muse-ember-1.1:free"],
        configured_model="meta/muse-ember-1.1:free",
    )
    assert resolved == "meta/muse-ember-1.1:free"
    assert resolved != "default"

    assert (
        resolve_beta_model(
            " DEFAULT ",
            allowed_models=["meta/muse-ember-1.1:free"],
            configured_model="meta/muse-ember-1.1:free",
        )
        == "meta/muse-ember-1.1:free"
    )

    with pytest.raises(BetaModelNotConfigured):
        resolve_beta_model("default", allowed_models=[], configured_model="")


def test_resolve_alias_configured_is_fail_closed_never_literal():
    # Configurado literalmente alias -> fail-closed, nunca upstream.
    for cfg in ("default", "kognito-agent", " DEFAULT ", "Kognito-Agent"):
        for req in ("default", "kognito-agent", "", None):
            with pytest.raises(BetaModelNotConfigured):
                resolve_beta_model(req, allowed_models=[], configured_model=cfg)
    # Control intencional: pedido concreto se honra aunque el
    # configurado sea alias (no hay fuga: nunca se devuelve el alias).
    assert resolve_beta_model(
        "gpt-4o", allowed_models=[], configured_model="default"
    ) == "gpt-4o"


def test_resolve_honors_requested_model_without_allowlist():
    # Decisión CEO 2026-12-15: sin lista blanca en beta, el modelo
    # pedido se honra (normalizado) aunque difiera del global.
    assert (
        resolve_beta_model(
            "gpt-4o",
            allowed_models=["gemini-2.0-flash"],
            configured_model="gemini-2.0-flash",
        )
        == "gpt-4o"
    )


def test_resolve_honors_other_model_even_if_listed():
    assert (
        resolve_beta_model(
            "gemini-2.5-flash",
            allowed_models=["gemini-2.0-flash", "gemini-2.5-flash"],
            configured_model="gemini-2.0-flash",
        )
        == "gemini-2.5-flash"
    )


def test_resolve_fail_closed_only_without_any_model():
    # Sin lista blanca: con modelo pedido basta aunque no haya global.
    assert (
        resolve_beta_model(
            "gemini-2.0-flash", allowed_models=[], configured_model="gemini-2.0-flash"
        )
        == "gemini-2.0-flash"
    )
    assert (
        resolve_beta_model(
            "gemini-2.0-flash",
            allowed_models=["gemini-2.5-flash"],
            configured_model="gemini-2.0-flash",
        )
        == "gemini-2.0-flash"
    )
    # Fail-closed solo si no hay pedido ni configurado.
    with pytest.raises(BetaModelNotConfigured):
        resolve_beta_model(
            "kognito-agent", allowed_models=["gemini-2.0-flash"], configured_model=""
        )
    with pytest.raises(BetaModelNotConfigured):
        resolve_beta_model("", allowed_models=[], configured_model="")


def test_effective_allowlist_defaults_to_configured_beta_model(monkeypatch):
    monkeypatch.setattr(public_api_module.settings, "beta_allowed_models", None, raising=False)
    monkeypatch.setattr(public_api_module.settings, "beta_llm_model", "gemini-2.0-flash", raising=False)
    assert get_beta_allowed_models() == ("gemini-2.0-flash",)


def test_effective_allowlist_empty_when_no_beta_model(monkeypatch):
    monkeypatch.setattr(public_api_module.settings, "beta_allowed_models", None, raising=False)
    monkeypatch.setattr(public_api_module.settings, "beta_llm_model", None, raising=False)
    assert get_beta_allowed_models() == ()


# ---------------------------------------------------------------------------
# 3. Endpoint: el modelo se resuelve ANTES de cuota y de construir el LLM
# ---------------------------------------------------------------------------
def _request(model: str):
    return public_api_module.ChatCompletionRequest(
        model=model,
        messages=[public_api_module.ChatCompletionMessage(role="user", content="hola")],
    )


def _beta_key():
    return SimpleNamespace(id="00000000-0000-0000-0000-000000000001")



def _fake_beta_cfg(model="gemini-2.0-flash", allowed=("gemini-2.0-flash",), api_key="sk-test"):
    return SimpleNamespace(llm_model=model, allowed_models=allowed, api_key=api_key, daily_quota_default=100)


def _patch_cfg(cfg):
    return patch.object(
        public_api_module, "load_beta_gateway_config", AsyncMock(return_value=cfg)
    )

def test_chat_completions_503_without_any_model_before_quota_and_llm():
    quota = AsyncMock()
    get_llm = AsyncMock(side_effect=AssertionError("get_beta_llm_for_admin no debió llamarse"))
    with patch.object(public_api_module, "_consume_daily_quota", quota), patch.object(
        public_api_module, "get_beta_llm_for_admin", get_llm
    ), _patch_cfg(_fake_beta_cfg(model="", allowed=())), patch.object(
        public_api_module,
        "resolve_beta_model",
        side_effect=BetaModelNotConfigured("beta model not configured"),
    ):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(
                public_api_module.chat_completions(_request("kognito-agent"), _beta_key(), MagicMock())
            )
    assert exc.value.status_code == 503
    quota.assert_not_awaited()
    get_llm.assert_not_awaited()


def test_chat_completions_503_when_allowlist_not_configured():
    quota = AsyncMock()
    get_llm = AsyncMock(side_effect=AssertionError("get_beta_llm_for_admin no debió llamarse"))
    with patch.object(public_api_module, "_consume_daily_quota", quota), patch.object(
        public_api_module, "get_beta_llm_for_admin", get_llm
    ), _patch_cfg(_fake_beta_cfg(model="", allowed=())), patch.object(
        public_api_module,
        "resolve_beta_model",
        side_effect=BetaModelNotConfigured("no allowlist"),
    ):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(
                public_api_module.chat_completions(
                    _request("gemini-2.0-flash"), _beta_key(), MagicMock()
                )
            )
    assert exc.value.status_code == 503
    quota.assert_not_awaited()
    get_llm.assert_not_awaited()


def test_chat_completions_allowed_model_consumes_quota_then_503_without_beta_key():
    # Modelo resuelto + sin clave beta: consume cuota y responde 503
    # (Candado 3 intacto: nunca fallback a la clave global).
    quota = AsyncMock()
    with patch.object(public_api_module, "_consume_daily_quota", quota), patch.object(
        public_api_module, "get_beta_llm_for_admin", AsyncMock(return_value=None)
    ), _patch_cfg(_fake_beta_cfg()), patch.object(
        public_api_module, "resolve_beta_model", return_value="gemini-2.0-flash"
    ):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(
                public_api_module.chat_completions(
                    _request("gemini-2.0-flash"), _beta_key(), MagicMock()
                )
            )
    assert exc.value.status_code == 503
    quota.assert_awaited_once()


def test_chat_completions_serves_configured_model_not_request_echo():
    quota = AsyncMock()
    fake_response = SimpleNamespace(content="respuesta ficticia")
    fake_llm = MagicMock()
    fake_llm.ainvoke = AsyncMock(return_value=fake_response)
    with patch.object(public_api_module, "_consume_daily_quota", quota), patch.object(
        public_api_module, "get_beta_llm_for_admin", AsyncMock(return_value=fake_llm)
    ), _patch_cfg(_fake_beta_cfg()), patch.object(
        public_api_module, "resolve_beta_model", return_value="gemini-2.0-flash"
    ):
        result = asyncio.run(
            public_api_module.chat_completions(
                _request("kognito-agent"), _beta_key(), MagicMock()
            )
        )
    assert result.model == "gemini-2.0-flash"
    assert result.choices[0].message.content == "respuesta ficticia"


# ---------------------------------------------------------------------------
# 4. /v1/models: modelo por defecto + alias; sin modelo -> 503
# ---------------------------------------------------------------------------
def test_list_models_default_plus_alias():
    with patch.object(
        public_api_module, "get_beta_allowed_models", return_value=("gemini-2.0-flash",)
    ), _patch_cfg(_fake_beta_cfg()):
        result = asyncio.run(public_api_module.list_models(_beta_key(), MagicMock()))
    ids = [m["id"] for m in result["data"]]
    assert ids == ["gemini-2.0-flash", "kognito-agent"]


def test_list_models_503_without_default_model():
    with patch.object(public_api_module, "get_beta_allowed_models", return_value=()), _patch_cfg(
        _fake_beta_cfg(model="", allowed=())
    ):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(public_api_module.list_models(_beta_key(), MagicMock()))
    assert exc.value.status_code == 503


# ---------------------------------------------------------------------------
# 5. Fuente: sin fallback a la clave global; resolver presente
# ---------------------------------------------------------------------------
def test_gateway_source_has_no_global_key_fallback():
    src = inspect.getsource(public_api_module)
    assert "or request.model" not in src
    assert "get_main_llm" not in src
    assert "get_fast_llm" not in src
    assert "resolve_beta_model" in src
    assert "BetaModelNotConfigured" in src
    assert "Model not allowed for beta gateway" not in src


def test_beta_llm_source_has_no_global_model_fallback():
    from core.llm_manager import get_beta_llm

    src = inspect.getsource(get_beta_llm)
    # Sin fallback al modelo global: nada de getattr(settings, "llm_model")
    # ni de la cadena "or getattr(settings, \"llm_model\")".
    assert 'getattr(settings, "llm_model"' not in src
    assert "resolve_beta_model" in src
