"""Tests unitarios con mocks para la auto-provisión de API Keys beta.

Verifica sin DB real:
1. Flag false no crea clave ni toca la DB.
2. Flag true crea exactamente 1 ApiKey con cuota no nula y hash != texto plano.
3. Segunda llamada a ensure_default_beta_api_key no duplica.
4. Registro con invitación inválida hace rollback y deja 0 claves.
5. Alta por administrador (create_user_by_admin) también provisiona la clave.
"""
import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from api import auth as auth_mod
from api import users as users_mod
from core import api_key_service as key_svc
from core.api_key_model import ApiKey


class _FakeScalars:
    def __init__(self, items):
        self._items = list(items)

    def first(self):
        return self._items[0] if self._items else None


class _FakeExecuteResult:
    def __init__(self, items):
        self._items = list(items)

    def scalars(self):
        return _FakeScalars(self._items)


class FakeAsyncDB:
    """AsyncSession en memoria para pruebas de auto-provisión de ApiKey."""

    def __init__(self, existing_keys=None):
        self.accounts = []
        self.api_keys = list(existing_keys or [])
        self.pending_accounts = []
        self.pending_keys = []
        self.execute_calls = 0
        self.flush_calls = 0
        self.commit_calls = 0
        self.rollback_calls = 0

    def add(self, obj):
        if isinstance(obj, ApiKey):
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()
            self.pending_keys.append(obj)
        else:
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()
            self.pending_accounts.append(obj)

    async def flush(self):
        self.flush_calls += 1

    async def commit(self):
        self.commit_calls += 1
        self.accounts.extend(self.pending_accounts)
        self.api_keys.extend(self.pending_keys)
        self.pending_accounts.clear()
        self.pending_keys.clear()

    async def rollback(self):
        self.rollback_calls += 1
        self.pending_accounts.clear()
        self.pending_keys.clear()

    async def refresh(self, obj):
        return None

    async def execute(self, stmt):
        self.execute_calls += 1
        stmt_text = str(stmt)
        if "api_keys" in stmt_text:
            active_keys = [
                k for k in (self.api_keys + self.pending_keys)
                if getattr(k, "is_active", True) and not getattr(k, "is_revoked", False)
            ]
            return _FakeExecuteResult(active_keys)
        return _FakeExecuteResult([])


def _run(coro):
    return asyncio.run(coro)


def test_flag_false_does_not_create_key_or_touch_db(monkeypatch):
    monkeypatch.setattr(key_svc.settings, "beta_auto_provision_api_key", False)
    db = FakeAsyncDB()

    result = _run(key_svc.ensure_default_beta_api_key(db, uuid.uuid4()))

    assert result is None
    assert db.execute_calls == 0
    assert db.flush_calls == 0
    assert len(db.pending_keys) == 0
    assert len(db.api_keys) == 0


def test_flag_true_creates_single_key_with_non_null_quota_and_hashed_value(monkeypatch):
    monkeypatch.setattr(key_svc.settings, "beta_auto_provision_api_key", True)
    monkeypatch.setattr(key_svc.settings, "beta_daily_quota_default", 50)
    db = FakeAsyncDB()
    account_id = uuid.uuid4()

    fake_cfg = SimpleNamespace(daily_quota_default=75)
    with patch.object(key_svc, "load_beta_gateway_config", AsyncMock(return_value=fake_cfg)):
        plain = _run(key_svc.ensure_default_beta_api_key(db, account_id))

    assert plain is not None
    assert plain.startswith("sk-kaito-")
    assert db.flush_calls == 1
    assert len(db.pending_keys) == 1

    created = db.pending_keys[0]
    assert created.name == "Beta default"
    assert created.account_id == account_id
    assert created.daily_quota == 75
    assert created.daily_quota is not None
    assert created.hashed_key != plain
    assert created.hashed_key == key_svc.hash_api_key(plain)
    assert created.is_active is True
    assert created.is_revoked is False


def test_second_call_to_ensure_does_not_duplicate(monkeypatch):
    monkeypatch.setattr(key_svc.settings, "beta_auto_provision_api_key", True)
    db = FakeAsyncDB()
    account_id = uuid.uuid4()

    with patch.object(key_svc, "load_beta_gateway_config", AsyncMock(return_value=None)):
        first = _run(key_svc.ensure_default_beta_api_key(db, account_id))
        second = _run(key_svc.ensure_default_beta_api_key(db, account_id))

    assert first is not None
    assert second is None
    assert len(db.pending_keys) == 1


def test_register_with_invalid_invitation_rolls_back_and_leaves_zero_keys(monkeypatch):
    monkeypatch.setattr(key_svc.settings, "beta_auto_provision_api_key", True)
    monkeypatch.setattr(auth_mod.settings, "allow_open_registration", False)
    db = FakeAsyncDB()

    req = MagicMock()
    register_data = auth_mod.RegisterRequest(
        email="invited@example.com",
        password="StrongPassword123!",
        name="Invited User",
        invite_token="bad-token-1234567890",
    )

    with patch.object(auth_mod, "is_first_real_account", AsyncMock(return_value=False)), \
         patch.object(auth_mod, "require_valid_invite_token", MagicMock()), \
         patch.object(auth_mod, "redeem_invitation", AsyncMock(return_value=False)), \
         patch.object(auth_mod, "get_password_hash", return_value="hashed-pw"):
        with pytest.raises(HTTPException) as exc_info:
            _run(auth_mod.register_user(req, register_data, db=db))

    assert exc_info.value.status_code == 403
    assert db.rollback_calls == 1
    assert db.commit_calls == 0
    assert len(db.pending_keys) == 0
    assert len(db.api_keys) == 0


def test_create_user_by_admin_provisions_beta_api_key(monkeypatch):
    monkeypatch.setattr(key_svc.settings, "beta_auto_provision_api_key", True)
    monkeypatch.setattr(key_svc.settings, "beta_daily_quota_default", 100)
    db = FakeAsyncDB()

    admin_account = SimpleNamespace(id=uuid.uuid4(), is_admin=True)
    payload = users_mod.AdminUserCreateRequest(
        email="newuser@example.com",
        username="newuser",
        name="New User",
        password="StrongPassword123!",
        is_admin=False,
    )

    with patch.object(key_svc, "load_beta_gateway_config", AsyncMock(return_value=None)), \
         patch.object(users_mod, "get_password_hash", return_value="hashed-pw"):
        res = _run(users_mod.create_user_by_admin(payload, admin_account=admin_account, db=db))

    assert "api_key" in res
    assert res["api_key"].startswith("sk-kaito-")
    assert db.commit_calls == 1
    assert len(db.api_keys) == 1
    assert db.api_keys[0].daily_quota == 100
    assert db.api_keys[0].hashed_key == key_svc.hash_api_key(res["api_key"])
