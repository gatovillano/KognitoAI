"""Redacción centralizada de secretos y tokens en logs (Candado 6 / T6).

Módulo sin dependencias externas (solo stdlib) para ser importado de forma
segura desde run_api.py, api/main.py y telegram_gateway sin acoplar FastAPI
ni SQLAlchemy.

Cubre:
- Query params sensibles en URLs/WebSockets (?token=..., &api_key=..., etc.)
- Tokens JWT completos (header.payload.signature empezando por eyJ...)
- Encabezados Authorization: Bearer <token>
- Claves prefijadas comunes (sk-..., AIza..., kgn_...)
- Tanto record.msg como record.args (crítico para uvicorn.access, que pasa
  client_addr, method, full_path, http_version y status_code en record.args).
"""

from __future__ import annotations

import copy
import logging
import re
from typing import Any, Dict, Iterable, Tuple

_QUERY_SECRET_RE = re.compile(
    r"([?&](?:access_token|refresh_token|invite_token|session_token|token|api_key|apikey|secret|password|authorization|jwt)=)([^&\s\"'<>]+)",
    re.IGNORECASE,
)
_JWT_RE = re.compile(
    r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"
)
_BEARER_RE = re.compile(r"\b(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}\b", re.IGNORECASE)
_PREFIXED_KEY_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{12,}|AIza[0-9A-Za-z_-]{20,}|kgn_[A-Za-z0-9_-]{12,})\b"
)

DEFAULT_REDACTED_LOGGERS: Tuple[str, ...] = (
    "",
    "uvicorn",
    "uvicorn.access",
    "uvicorn.error",
    "api.main",
    "telegram_gateway",
)


def redact_sensitive_text(text: str) -> str:
    """Redacta tokens JWT, query params de credenciales y API keys en un texto."""
    if not text or not isinstance(text, str):
        return text
    redacted = _QUERY_SECRET_RE.sub(r"\1[REDACTED]", text)
    redacted = _JWT_RE.sub("[REDACTED_JWT]", redacted)
    redacted = _BEARER_RE.sub(r"\1[REDACTED]", redacted)
    redacted = _PREFIXED_KEY_RE.sub("[REDACTED_KEY]", redacted)
    return redacted


def redact_url(url: str) -> str:
    """Redacta credenciales en una URL (http/ws) preservando host y ruta."""
    return redact_sensitive_text(url)


def _redact_arg(value: Any) -> Any:
    if isinstance(value, str):
        return redact_sensitive_text(value)
    return value


class SecretRedactingFilter(logging.Filter):
    """Filtro de logging que redacta secretos en record.msg y record.args."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_sensitive_text(record.msg)

        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(_redact_arg(a) for a in record.args)
            elif isinstance(record.args, dict):
                record.args = {k: _redact_arg(v) for k, v in record.args.items()}
            elif isinstance(record.args, str):
                record.args = redact_sensitive_text(record.args)

        return True


def _attach_filter_idempotent(target: Any, flt: SecretRedactingFilter) -> None:
    if not any(isinstance(existing, SecretRedactingFilter) for existing in getattr(target, "filters", [])):
        target.addFilter(flt)


def install_log_redaction(
    logger_names: Iterable[str] = DEFAULT_REDACTED_LOGGERS,
) -> SecretRedactingFilter:
    """Instala SecretRedactingFilter en los loggers indicados y sus handlers."""
    flt = SecretRedactingFilter()
    for name in logger_names:
        lg = logging.getLogger(name)
        _attach_filter_idempotent(lg, flt)
        for handler in lg.handlers:
            _attach_filter_idempotent(handler, flt)
    return flt


def build_uvicorn_log_config() -> Dict[str, Any]:
    """Clona uvicorn.config.LOGGING_CONFIG inyectando SecretRedactingFilter.

    Garantiza que uvicorn.run(..., log_config=build_uvicorn_log_config()) no
    sobrescriba ni omita la redacción en uvicorn.access y uvicorn.error.
    """
    base_cfg: Any = None
    try:
        from uvicorn.config import LOGGING_CONFIG

        if isinstance(LOGGING_CONFIG, dict):
            base_cfg = LOGGING_CONFIG
    except Exception:
        base_cfg = None

    if base_cfg is not None:
        cfg = copy.deepcopy(base_cfg)
    else:
        cfg = {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {
                "default": {"format": "%(levelprefix)s %(message)s"},
                "access": {
                    "format": '%(levelprefix)s %(client_addr)s - "%(request_line)s" %(status_code)s'
                },
            },
            "handlers": {
                "default": {
                    "formatter": "default",
                    "class": "logging.StreamHandler",
                    "stream": "ext://sys.stderr",
                },
                "access": {
                    "formatter": "access",
                    "class": "logging.StreamHandler",
                    "stream": "ext://sys.stdout",
                },
            },
            "loggers": {
                "uvicorn": {"handlers": ["default"], "level": "INFO", "propagate": False},
                "uvicorn.error": {"level": "INFO"},
                "uvicorn.access": {"handlers": ["access"], "level": "INFO", "propagate": False},
            },
        }

    filters = cfg.setdefault("filters", {})
    filters["secret_redaction"] = {
        "()": "core.utils.log_redaction.SecretRedactingFilter",
    }

    for handler_name in ("default", "access"):
        handler_cfg = cfg.get("handlers", {}).get(handler_name)
        if isinstance(handler_cfg, dict):
            handler_filters = handler_cfg.setdefault("filters", [])
            if "secret_redaction" not in handler_filters:
                handler_filters.append("secret_redaction")

    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger_cfg = cfg.get("loggers", {}).get(logger_name)
        if isinstance(logger_cfg, dict):
            logger_filters = logger_cfg.setdefault("filters", [])
            if "secret_redaction" not in logger_filters:
                logger_filters.append("secret_redaction")

    return cfg
