import asyncio
import errno
import logging
from pathlib import Path

import pytest

from core import extension_updater


def test_save_and_load_state_falls_back_on_read_only_fs(tmp_path, monkeypatch, caplog):
    ro_state = tmp_path / "ro_extensions" / ".updater_state.json"
    storage_state = tmp_path / "storage" / "extension_updater_state.json"
    tmp_state = tmp_path / "tmp" / "kognito_extension_updater_state.json"

    monkeypatch.delenv("EXTENSION_UPDATER_STATE_FILE", raising=False)
    monkeypatch.setattr(extension_updater, "STATE_FILE", ro_state)
    monkeypatch.setattr(extension_updater, "STORAGE_STATE_FILE", storage_state)
    monkeypatch.setattr(extension_updater, "TMP_STATE_FILE", tmp_state)
    monkeypatch.setattr(extension_updater, "_active_state_file", None)

    orig_write_text = Path.write_text

    def fake_write_text(self, *args, **kwargs):
        if self.parent == ro_state.parent:
            raise OSError(errno.EROFS, "Read-only file system", str(self))
        return orig_write_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fake_write_text)

    payload = {"extensions": {"demo": {"name": "Demo"}}, "events": []}
    with caplog.at_level(logging.WARNING, logger="core.extension_updater"):
        extension_updater._save_state(payload)

    assert not caplog.records
    assert storage_state.is_file()
    assert extension_updater._active_state_file == storage_state
    assert extension_updater._load_state() == payload


def test_start_extension_auto_updater_skips_when_mvp_module_disabled(monkeypatch):
    monkeypatch.setenv("MVP_DISABLED_MODULES", "forms,galleries,extensions_runtime")
    monkeypatch.setattr(extension_updater, "_updater_task", None)

    called = False

    async def fake_check(**kwargs):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(extension_updater, "run_extension_update_check", fake_check)

    asyncio.run(extension_updater.start_extension_auto_updater())

    assert not called
    assert extension_updater._updater_task is None
