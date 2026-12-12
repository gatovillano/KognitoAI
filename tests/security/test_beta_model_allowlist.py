"""Contratos de seguridad para el candado 5 (allowlist T3 del gateway beta).

Sin base de datos ni red: ejercita el resolver puro de allowlist y el
orden de validación del endpoint (allowlist antes que cuota y LLM).
Si alguien reintroduce el eco del modelo del cliente o un fallback al
modelo global, estos tests fallan.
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


def test_resolve_rejects_non_allowlisted_model():
    with pytest.raises(BetaModelNotAllowed):
        resolve_beta_model(
            "gpt-4o",
            allowed_models=["gemini-2.0-flash"],
            configured_model="gemini-2.0-flash",
        )


def test_resolve_rejects_other_allowlisted_but_not_configured_model():
    # Estar en la lista no basta: el servido es siempre el configurado.
    with pytest.raises(BetaModelNotAllowed):
        resolve_beta_model(
            "gemini-2.5-flash",
            allowed_models=["gemini-2.0-flash", "gemini-2.5-flash"],
            configured_model="gemini-2.0-flash",
        )


def test_resolve_fail_closed_without_allowlist():
    with pytest.raises(BetaModelNotConfigured):
        resolve_beta_model(
            "gemini-2.0-flash", allowed_models=[], configured_model="gemini-2.0-flash"
        )
    with pytest.raises(BetaModelNotConfigured):
        resolve_beta_model(
            "gemini-2.0-flash",
            allowed_models=["gemini-2.5-flash"],
            configured_model="gemini-2.0-flash",
        )
    with pytest.raises(BetaModelNotConfigured):
        resolve_beta_model(
            "gemini-2.0-flash", allowed_models=["gemini-2.0-flash"], configured_model=""
        )


def test_effective_allowlist_defaults_to_configured_beta_model(monkeypatch):
    monkeypatch.setattr(public_api_module.settings, "beta_allowed_models", None, raising=False)
    monkeypatch.setattr(public_api_module.settings, "beta_llm_model", "gemini-2.0-flash", raising=False)
    assert get_beta_allowed_models() == ("gemini-2.0-flash",)


def test_effective_allowlist_empty_when_no_beta_model(monkeypatch):
    monkeypatch.setattr(public_api_module.settings, "beta_allowed_models", None, raising=False)
    monkeypatch.setattr(public_api_module.settings, "beta_llm_model", None, raising=False)
    assert get_beta_allowed_models() == ()


# ---------------------------------------------------------------------------
# 3. Endpoint: la allowlist se valida ANTES de cuota y de construir el LLM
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

def test_chat_completions_rejects_disallowed_model_before_quota_and_llm():
    quota = AsyncMock()
    get_llm = AsyncMock(side_effect=AssertionError("get_beta_llm_for_admin no debió llamarse"))
    with patch.object(public_api_module, "_consume_daily_quota", quota), patch.object(
        public_api_module, "get_beta_llm_for_admin", get_llm
    ), _patch_cfg(_fake_beta_cfg()), patch.object(
        public_api_module,
        "resolve_beta_model",
        side_effect=BetaModelNotAllowed("gpt-4o"),
    ):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(
                public_api_module.chat_completions(_request("gpt-4o"), _beta_key(), MagicMock())
            )
    assert exc.value.status_code == 400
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
    # Modelo aprobado + sin clave beta: consume cuota y responde 503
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
# 4. /v1/models: solo allowlist efectiva; sin lista -> 503
# ---------------------------------------------------------------------------
def test_list_models_only_allowlisted_plus_alias():
    with patch.object(
        public_api_module, "get_beta_allowed_models", return_value=("gemini-2.0-flash",)
    ), _patch_cfg(_fake_beta_cfg()):
        result = asyncio.run(public_api_module.list_models(_beta_key(), MagicMock()))
    ids = [m["id"] for m in result["data"]]
    assert ids == ["gemini-2.0-flash", "kognito-agent"]


def test_list_models_503_without_allowlist():
    with patch.object(public_api_module, "get_beta_allowed_models", return_value=()), _patch_cfg(
        _fake_beta_cfg(model="", allowed=())
    ):
        with pytest.raises(HTTPException) as exc:
            asyncio.run(public_api_module.list_models(_beta_key(), MagicMock()))
    assert exc.value.status_code == 503


# ---------------------------------------------------------------------------
# 5. Fuente: sin eco del modelo del cliente ni fallback al modelo global
# ---------------------------------------------------------------------------
def test_gateway_source_has_no_client_echo_or_global_fallback():
    src = inspect.getsource(public_api_module)
    assert "or request.model" not in src
    assert "get_main_llm" not in src
    assert "get_fast_llm" not in src
    assert "resolve_beta_model" in src
    assert "BetaModelNotConfigured" in src


def test_beta_llm_source_has_no_global_model_fallback():
    from core.llm_manager import get_beta_llm

    src = inspect.getsource(get_beta_llm)
    # Sin fallback al modelo global: nada de getattr(settings, "llm_model")
    # ni de la cadena "or getattr(settings, \"llm_model\")".
    assert 'getattr(settings, "llm_model"' not in src
    assert "resolve_beta_model" in src
