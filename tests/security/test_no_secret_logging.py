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
    "telegram_gateway/websocket_client.py": [r"\{self\.uri\}"],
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


def test_uvicorn_access_redacts_websocket_jwt_in_args():
    """C6: uvicorn.access pasa full_path con ?token=<JWT> en record.args; no debe filtrarse."""
    import logging
    import logging.config
    from core.utils.log_redaction import (
        SecretRedactingFilter,
        build_uvicorn_log_config,
        install_log_redaction,
    )

    fake_jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJhZG1pbi1pZCJ9.c2VjcmV0c2lnbmF0dXJlMTIz"

    # 1. Verificar que build_uvicorn_log_config() inyecta el filtro en uvicorn.access y su handler
    cfg = build_uvicorn_log_config()
    assert "secret_redaction" in cfg["filters"]
    assert "secret_redaction" in cfg["handlers"]["access"]["filters"]
    assert "secret_redaction" in cfg["loggers"]["uvicorn.access"]["filters"]

    # 2. Simular emisión real de uvicorn.access con tupla de args (como AccessFormatter)
    captured = []

    class _ListHandler(logging.Handler):
        def emit(self, record):
            captured.append(self.format(record))

    test_logger = logging.getLogger("uvicorn.access.test_redaction")
    test_logger.handlers.clear()
    test_logger.propagate = False
    test_logger.setLevel(logging.INFO)
    handler = _ListHandler()
    test_logger.addHandler(handler)
    install_log_redaction(("uvicorn.access.test_redaction",))

    test_logger.info(
        '%s - "%s %s HTTP/%s" %d',
        "127.0.0.1:54321",
        "GET",
        f"/ws/account-123?token={fake_jwt}&mode=live",
        "1.1",
        101,
    )

    assert len(captured) == 1
    out = captured[0]
    assert fake_jwt not in out
    assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" not in out
    assert "token=[REDACTED]" in out
    assert "/ws/account-123" in out
    assert "mode=live" in out


def test_websocket_client_uri_redaction_and_wiring():
    """C6: telegram_gateway/websocket_client.py redacta el token de la URI y run_api/main cablean el filtro."""
    from core.utils.log_redaction import redact_url

    fake_jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJib3QifQ.c2lnbmF0dXJlOTg3NjU0"
    uri = f"ws://127.0.0.1:8889/ws/acct-uuid?token={fake_jwt}"
    redacted = redact_url(uri)
    assert fake_jwt not in redacted
    assert redacted == "ws://127.0.0.1:8889/ws/acct-uuid?token=[REDACTED]"

    run_api_src = (ROOT / "run_api.py").read_text(encoding="utf-8")
    assert "log_config=build_uvicorn_log_config()" in run_api_src

    main_src = (ROOT / "api/main.py").read_text(encoding="utf-8")
    assert "install_log_redaction()" in main_src

