"""Configuración persistente, autenticación local y utilidades de seguridad."""

import base64
import json
import re
from pathlib import Path
from typing import Any, Dict, Optional

CONFIG_DIR = Path.home() / ".kognito"
CONFIG_FILE = CONFIG_DIR / "config.json"
HISTORY_FILE = CONFIG_DIR / "history.txt"
DEFAULT_API_URL = "http://localhost:8889"

DEFAULT_SETTINGS: Dict[str, Any] = {
    "api_url": DEFAULT_API_URL,
    "show_reasoning": True,
    "history_replay": 6,
    "pty_max_lines": 18,
}

DANGEROUS_PATTERNS = [
    r"\brm\b",
    r"\bdelete\b",
    r"\bdrop\b",
    r"\btruncate\b",
    r"\bunlink\b",
    r"\b-rf\b",
    r"\bmkfs\b",
    r"\bdd\s+if=",
]

CONFIG_DIR.mkdir(exist_ok=True)


def load_config() -> Dict[str, Any]:
    """Carga la configuración desde ~/.kognito/config.json con valores por defecto."""
    data: Dict[str, Any] = dict(DEFAULT_SETTINGS)
    if CONFIG_FILE.exists():
        try:
            loaded = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data.update(loaded)
        except Exception:
            pass
    return data


def save_config(config: Dict[str, Any]) -> None:
    """Guarda la configuración completa en disco."""
    CONFIG_DIR.mkdir(exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")


def update_config(**updates: Any) -> Dict[str, Any]:
    """Actualiza claves específicas sin sobrescribir el resto de la configuración."""
    config = load_config()
    for key, value in updates.items():
        if value is None:
            config.pop(key, None)
        else:
            config[key] = value
    save_config(config)
    return config


def get_api_url() -> str:
    return str(load_config().get("api_url", DEFAULT_API_URL)).rstrip("/")


def get_ws_base_url() -> str:
    cfg = load_config()
    ws_url = cfg.get("ws_url")
    if ws_url:
        return str(ws_url).rstrip("/")
    return get_api_url()


def get_token() -> Optional[str]:
    return load_config().get("token")


def get_account_id() -> Optional[str]:
    """Extrae el `sub` (account_id) del JWT almacenado."""
    token = get_token()
    if not token:
        return None
    try:
        import jwt  # type: ignore

        payload = jwt.decode(token, options={"verify_signature": False, "verify_exp": True})
        return payload.get("sub")
    except Exception:
        try:
            parts = token.split(".")
            if len(parts) >= 2:
                padded = parts[1] + "=" * (-len(parts[1]) % 4)
                payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
                return payload.get("sub")
        except Exception:
            return None
    return None


def get_token_expiry() -> Optional[int]:
    """Devuelve el timestamp `exp` del JWT si está disponible."""
    token = get_token()
    if not token:
        return None
    try:
        parts = token.split(".")
        if len(parts) >= 2:
            padded = parts[1] + "=" * (-len(parts[1]) % 4)
            payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
            return payload.get("exp")
    except Exception:
        return None
    return None


def is_dangerous_command(command: str) -> bool:
    """Detecta patrones destructivos en comandos locales o remotos."""
    return any(re.search(pattern, command, re.IGNORECASE) for pattern in DANGEROUS_PATTERNS)
