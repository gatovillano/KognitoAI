"""Tests de contrato y aislamiento de alcance para api/extensions.py.

Verifica con mocks (sin DB real ni subprocess reales) que:
- Los usuarios no administradores nunca disparan DDL (engine.begin / create_all)
  ni subprocess.Popen por ningún camino.
- Solo el administrador con ALLOW_RUNTIME_EXTENSION_INSTALL=true provisiona
  extensiones globales.
- La activación/desactivación personal funciona con el flag en false.
"""
import asyncio
import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from api import extensions as ext_mod


class FakeScalarResult:
    def __init__(self, row):
        self._row = row

    def scalar_one_or_none(self):
        return self._row


class FakeAsyncSession:
    """Sesión AsyncSession en memoria para pruebas unitarias de api/extensions.py."""

    def __init__(self, account, global_exts=None):
        self.account = account
        self._global_row = (
            SimpleNamespace(key=ext_mod.GLOBAL_EXTENSIONS_KEY, value=json.dumps(list(global_exts)))
            if global_exts is not None
            else None
        )
        self.committed = 0
        self.rolled_back = 0

    async def get(self, model, pk):
        if str(pk) == str(self.account.id):
            return self.account
        return None

    async def execute(self, stmt):
        return FakeScalarResult(self._global_row)

    def add(self, obj):
        if getattr(obj, "key", None) == ext_mod.GLOBAL_EXTENSIONS_KEY:
            self._global_row = obj

    async def commit(self):
        self.committed += 1

    async def refresh(self, obj):
        return None

    async def rollback(self):
        self.rolled_back += 1

    def get_global_list(self):
        if not self._global_row or not self._global_row.value:
            return []
        return json.loads(self._global_row.value)


def _make_account(is_admin: bool, installed=None):
    return SimpleNamespace(
        id=uuid.uuid4(),
        is_admin=is_admin,
        installed_extensions=list(installed or []),
    )


def _make_mock_engine():
    conn = MagicMock()
    conn.execute = AsyncMock()
    conn.run_sync = AsyncMock()

    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=conn)
    ctx.__aexit__ = AsyncMock(return_value=None)

    mock_engine = MagicMock()
    mock_engine.begin = MagicMock(return_value=ctx)
    return mock_engine, conn


def _run(coro):
    return asyncio.run(coro)


def test_1_non_admin_anthropological_research_flag_false_no_side_effects(monkeypatch):
    monkeypatch.setenv("ALLOW_RUNTIME_EXTENSION_INSTALL", "false")
    account = _make_account(is_admin=False, installed=[])
    db = FakeAsyncSession(account, global_exts=[])
    mock_engine, conn = _make_mock_engine()

    with patch.object(ext_mod, "engine", mock_engine), \
         patch.object(ext_mod.Base.metadata, "create_all") as mock_create_all, \
         patch.object(ext_mod.subprocess, "Popen") as mock_popen:
        res = _run(
            ext_mod.install_extension(
                ext_mod.ExtensionInstallRequest(extension_id="anthropological_research"),
                account=account,
                db=db,
                _mvp_guard=None,
            )
        )

    assert res["status"] == "success"
    assert res["scope"] == "personal"
    assert "anthropological_research" in account.installed_extensions
    assert db.get_global_list() == []
    mock_engine.begin.assert_not_called()
    conn.run_sync.assert_not_called()
    mock_create_all.assert_not_called()
    mock_popen.assert_not_called()


def test_2_non_admin_growth_not_provisioned_returns_409_no_side_effects(monkeypatch):
    monkeypatch.setenv("ALLOW_RUNTIME_EXTENSION_INSTALL", "true")
    account = _make_account(is_admin=False, installed=[])
    db = FakeAsyncSession(account, global_exts=[])
    mock_engine, conn = _make_mock_engine()

    with patch.object(ext_mod, "engine", mock_engine), \
         patch.object(ext_mod.Base.metadata, "create_all") as mock_create_all, \
         patch.object(ext_mod.subprocess, "Popen") as mock_popen:
        with pytest.raises(HTTPException) as exc_info:
            _run(
                ext_mod.install_extension(
                    ext_mod.ExtensionInstallRequest(extension_id="growth"),
                    account=account,
                    db=db,
                    _mvp_guard=None,
                )
            )

    assert exc_info.value.status_code == 409
    assert "administrador" in exc_info.value.detail.lower()
    assert account.installed_extensions == []
    assert db.get_global_list() == []
    mock_engine.begin.assert_not_called()
    conn.run_sync.assert_not_called()
    mock_create_all.assert_not_called()
    mock_popen.assert_not_called()


def test_3_non_admin_growth_already_global_succeeds_without_provisioning(monkeypatch):
    monkeypatch.setenv("ALLOW_RUNTIME_EXTENSION_INSTALL", "false")
    account = _make_account(is_admin=False, installed=[])
    db = FakeAsyncSession(account, global_exts=["growth"])
    mock_engine, conn = _make_mock_engine()

    with patch.object(ext_mod, "engine", mock_engine), \
         patch.object(ext_mod.Base.metadata, "create_all") as mock_create_all, \
         patch.object(ext_mod.subprocess, "Popen") as mock_popen:
        res = _run(
            ext_mod.install_extension(
                ext_mod.ExtensionInstallRequest(extension_id="growth"),
                account=account,
                db=db,
                _mvp_guard=None,
            )
        )

    assert res["status"] == "success"
    assert res["scope"] == "personal"
    assert "growth" in account.installed_extensions
    assert "growth" in res["installed_extensions"]
    mock_engine.begin.assert_not_called()
    conn.run_sync.assert_not_called()
    mock_create_all.assert_not_called()
    mock_popen.assert_not_called()


def test_4_admin_growth_flag_false_returns_403_zero_effects(monkeypatch):
    monkeypatch.setenv("ALLOW_RUNTIME_EXTENSION_INSTALL", "false")
    account = _make_account(is_admin=True, installed=[])
    db = FakeAsyncSession(account, global_exts=[])
    mock_engine, conn = _make_mock_engine()

    with patch.object(ext_mod, "engine", mock_engine), \
         patch.object(ext_mod.Base.metadata, "create_all") as mock_create_all, \
         patch.object(ext_mod.subprocess, "Popen") as mock_popen:
        with pytest.raises(HTTPException) as exc_info:
            _run(
                ext_mod.install_extension(
                    ext_mod.ExtensionInstallRequest(extension_id="growth"),
                    account=account,
                    db=db,
                    _mvp_guard=None,
                )
            )

    assert exc_info.value.status_code == 403
    assert db.get_global_list() == []
    mock_engine.begin.assert_not_called()
    conn.run_sync.assert_not_called()
    mock_create_all.assert_not_called()
    mock_popen.assert_not_called()


def test_5_admin_growth_flag_true_provisions_once_and_updates_global(monkeypatch):
    monkeypatch.setenv("ALLOW_RUNTIME_EXTENSION_INSTALL", "true")
    account = _make_account(is_admin=True, installed=[])
    db = FakeAsyncSession(account, global_exts=[])
    mock_engine, conn = _make_mock_engine()

    with patch.object(ext_mod, "engine", mock_engine), \
         patch.object(ext_mod.os.path, "exists", return_value=True), \
         patch("builtins.open", MagicMock()), \
         patch.object(ext_mod.subprocess, "Popen") as mock_popen:
        res = _run(
            ext_mod.install_extension(
                ext_mod.ExtensionInstallRequest(extension_id="growth"),
                account=account,
                db=db,
                _mvp_guard=None,
            )
        )

    assert res["status"] == "success"
    assert res["scope"] == "global"
    assert "growth" in db.get_global_list()
    assert "growth" in res["installed_extensions"]
    mock_engine.begin.assert_called_once()
    conn.run_sync.assert_awaited_once_with(ext_mod.Base.metadata.create_all)
    mock_popen.assert_called_once()


def test_6_admin_repeats_global_install_idempotent_no_second_subprocess(monkeypatch):
    monkeypatch.setenv("ALLOW_RUNTIME_EXTENSION_INSTALL", "true")
    account = _make_account(is_admin=True, installed=["growth"])
    db = FakeAsyncSession(account, global_exts=["growth"])
    mock_engine, conn = _make_mock_engine()

    with patch.object(ext_mod, "engine", mock_engine), \
         patch.object(ext_mod.subprocess, "Popen") as mock_popen:
        res = _run(
            ext_mod.install_extension(
                ext_mod.ExtensionInstallRequest(extension_id="growth"),
                account=account,
                db=db,
                _mvp_guard=None,
            )
        )

    assert res["status"] == "success"
    assert res["scope"] == "global"
    assert "growth" in res["installed_extensions"]
    mock_engine.begin.assert_not_called()
    conn.run_sync.assert_not_called()
    mock_popen.assert_not_called()


def test_7_non_admin_uninstall_global_only_extension_returns_403(monkeypatch):
    monkeypatch.setenv("ALLOW_RUNTIME_EXTENSION_INSTALL", "false")
    account = _make_account(is_admin=False, installed=[])
    db = FakeAsyncSession(account, global_exts=["growth"])

    with pytest.raises(HTTPException) as exc_info:
        _run(
            ext_mod.uninstall_extension(
                ext_mod.ExtensionInstallRequest(extension_id="growth"),
                account=account,
                db=db,
                _mvp_guard=None,
            )
        )

    assert exc_info.value.status_code == 403
    assert db.get_global_list() == ["growth"]


def test_8_non_admin_uninstall_personal_with_flag_false_leaves_global_intact(monkeypatch):
    monkeypatch.setenv("ALLOW_RUNTIME_EXTENSION_INSTALL", "false")
    account = _make_account(is_admin=False, installed=["anthropological_research"])
    db = FakeAsyncSession(account, global_exts=["growth"])

    res = _run(
        ext_mod.uninstall_extension(
            ext_mod.ExtensionInstallRequest(extension_id="anthropological_research"),
            account=account,
            db=db,
            _mvp_guard=None,
        )
    )

    assert res["status"] == "success"
    assert account.installed_extensions == []
    assert db.get_global_list() == ["growth"]


def test_9_admin_uninstall_global_removes_global_record(monkeypatch):
    monkeypatch.setenv("ALLOW_RUNTIME_EXTENSION_INSTALL", "false")
    account = _make_account(is_admin=True, installed=["growth"])
    db = FakeAsyncSession(account, global_exts=["growth"])

    res = _run(
        ext_mod.uninstall_extension(
            ext_mod.ExtensionInstallRequest(extension_id="growth"),
            account=account,
            db=db,
            _mvp_guard=None,
        )
    )

    assert res["status"] == "success"
    assert db.get_global_list() == []
    assert account.installed_extensions == []


def test_list_available_extensions_includes_provisioning_and_can_activate_personal():
    account = _make_account(is_admin=False, installed=[])
    db = FakeAsyncSession(account, global_exts=[])

    with patch.object(ext_mod, "is_mvp_module_disabled", return_value=False):
        res = _run(
            ext_mod.list_available_extensions(
                account_id=str(account.id),
                db=db,
            )
        )

    by_id = {e["id"]: e for e in res["extensions"]}
    assert by_id["growth"]["provisioning"] == "not_provisioned"
    assert by_id["growth"]["can_activate_personal"] is False
    assert by_id["anthropological_research"]["provisioning"] == "core_integrated"
    assert by_id["anthropological_research"]["can_activate_personal"] is True
    assert by_id["kogniboard"]["provisioning"] == "core_integrated"
    assert by_id["kogniboard"]["can_activate_personal"] is True

    db_global = FakeAsyncSession(account, global_exts=["growth"])
    with patch.object(ext_mod, "is_mvp_module_disabled", return_value=False):
        res_global = _run(
            ext_mod.list_available_extensions(
                account_id=str(account.id),
                db=db_global,
            )
        )

    by_id_global = {e["id"]: e for e in res_global["extensions"]}
    assert by_id_global["growth"]["provisioning"] == "global"
    assert by_id_global["growth"]["can_activate_personal"] is True
