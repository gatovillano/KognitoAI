"""Contratos de seguridad H-03:
1. api/public_api.py no tiene get_account_id_from_api_key ni impersonación por X-Internal-API-Key.
2. POST /v1/chat/completions con X-Internal-API-Key (incluso coincidente con settings.internal_api_key_for_bot)
   y sin JWT/API-key de usuario responde 401, nunca 200 como admin.
3. verify_api_key() usa secrets.compare_digest (tiempo constante).
4. api/auth.py get_internal_api_key() usa hmac.compare_digest y es fail-closed si
   settings.internal_api_key_for_bot está vacío o None.
"""

import asyncio
import inspect
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import api.auth as auth_module
import api.public_api as public_api_module
from core.dependencies import get_db_session


def test_public_api_has_no_internal_key_impersonation():
    assert not hasattr(public_api_module, "get_account_id_from_api_key")
    src = inspect.getsource(public_api_module)
    assert "internal_api_key_for_bot" not in src
    assert "Account.is_admin" not in src


def test_verify_api_key_uses_constant_time_compare():
    src = inspect.getsource(public_api_module.verify_api_key)
    assert "secrets.compare_digest" in src

    plain = "sk-kaito-test-key-123456"
    hashed = public_api_module.hash_api_key(plain)
    assert public_api_module.verify_api_key(plain, hashed) is True
    assert public_api_module.verify_api_key("sk-kaito-wrong", hashed) is False
    assert public_api_module.verify_api_key("", hashed) is False
    assert public_api_module.verify_api_key(plain, "") is False


def test_get_internal_api_key_uses_hmac_compare_digest_and_fail_closed(monkeypatch):
    src = inspect.getsource(auth_module.get_internal_api_key)
    assert "hmac.compare_digest" in src

    # Fail-closed cuando settings.internal_api_key_for_bot está vacío o None
    for empty_val in ("", None):
        monkeypatch.setattr(auth_module.settings, "internal_api_key_for_bot", empty_val, raising=False)
        for candidate in ("", None, "any-key"):
            with pytest.raises(HTTPException) as exc:
                asyncio.run(auth_module.get_internal_api_key(candidate))
            assert exc.value.status_code == 401

    # Con clave configurada: rechaza inválida/ausente y acepta exacta
    monkeypatch.setattr(auth_module.settings, "internal_api_key_for_bot", "secret-bot-key-xyz", raising=False)
    with pytest.raises(HTTPException) as exc_missing:
        asyncio.run(auth_module.get_internal_api_key(None))
    assert exc_missing.value.status_code == 401

    with pytest.raises(HTTPException) as exc_wrong:
        asyncio.run(auth_module.get_internal_api_key("wrong-key"))
    assert exc_wrong.value.status_code == 401

    assert asyncio.run(auth_module.get_internal_api_key("secret-bot-key-xyz")) == "secret-bot-key-xyz"


def test_chat_completions_rejects_internal_api_key_with_401(monkeypatch):
    monkeypatch.setattr(auth_module.settings, "internal_api_key_for_bot", "test-internal-secret-key", raising=False)

    test_app = FastAPI()
    test_app.include_router(public_api_module.router)

    async def _fake_db():
        yield MagicMock()

    test_app.dependency_overrides[get_db_session] = _fake_db
    client = TestClient(test_app)

    resp = client.post(
        "/v1/chat/completions",
        headers={"X-Internal-API-Key": "test-internal-secret-key"},
        json={"model": "default", "messages": [{"role": "user", "content": "hola"}]},
    )
    assert resp.status_code == 401
