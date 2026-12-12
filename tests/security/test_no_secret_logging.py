"""Candado 6 (fix de fugas): ningun log/print debe emitir material secreto.

Inspecciona el fuente de los modulos criticos. Si alguien reintroduce un
slice de token/api_key o el token completo de un share link en un log,
este test falla. No necesita DB ni red.
"""

import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]

# Archivos auditados: (ruta, patrones prohibidos en lineas de log/print)
AUDITED = {
    "api/auth.py": [r"access_token\[", r"test_decode"],
    "api/onlyoffice.py": [r"share_link\.token"],
    "api/chat_share.py": [r"\{token\}", r"token\[", r"token=\{token\}"],
    "core/llm_manager.py": [r"api_key\[", r"api_key\."],
    "core/test_llm_instance.py": [r"api_key\[", r"__dict__\}"],
}

LOG_LINE = re.compile(r"(logger\.|print\()")


def _log_lines(path: pathlib.Path):
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if LOG_LINE.search(line):
            yield lineno, line


@pytest.mark.parametrize("relpath", sorted(AUDITED))
def test_no_secret_material_in_log_lines(relpath):
    path = ROOT / relpath
    offenders = []
    for lineno, line in _log_lines(path):
        for pat in AUDITED[relpath]:
            if re.search(pat, line):
                offenders.append(f"{relpath}:{lineno}: {line.strip()}")
    assert not offenders, "Material secreto en logs:\n" + "\n".join(offenders)


def test_share_token_still_returned_to_caller():
    """El token sigue llegando al caller por el return; solo salio del log."""
    src = (ROOT / "api/onlyoffice.py").read_text(encoding="utf-8")
    assert '"token": share_link.token' in src
    assert '"share_url": f"/share/chat/{share_link.token}"' in src


def test_access_token_still_returned_to_caller():
    src = (ROOT / "api/auth.py").read_text(encoding="utf-8")
    assert "return TokenResponse(access_token=access_token)" in src


def test_skill_manager_redact_secrets_json():
    """B5/C6: redact_secrets debe cubrir JSON, DATABASE_URL y Bearer/sk."""
    from core.skill_manager import redact_secrets

    assert "hunter2" not in redact_secrets('{"password": "hunter2"}')
    assert "***" in redact_secrets('{"password": "hunter2"}')
    assert "supersecretvalue" not in redact_secrets('{"api_key": "supersecretvalue"}')
    assert "pass123" not in redact_secrets("DATABASE_URL=postgres://user:pass123@host/db")
    assert "sk-abcdefgh12345678" not in redact_secrets("Bearer sk-abcdefgh12345678")
