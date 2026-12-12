# core/beta_gateway_config.py
"""Configuración runtime del gateway público beta (Candados 3 y 5).

Dos fuentes, en orden de precedencia:
1. Base de datos (SystemSettings + secreto cifrado del sistema): editable
   desde la cuenta administradora en el frontend, sin reiniciar.
2. Variables de entorno (.env / Docker Secrets): BETA_KILOCODE_API_KEY,
   BETA_LLM_MODEL, BETA_ALLOWED_MODELS, BETA_DAILY_QUOTA_DEFAULT.
3. Cuenta administradora activa en Kilo Code: su llm_model y su secreto
   KILOCODE_API_KEY (mismo origen que la app interna). Es el default de
   la beta: Sebastián ya lo configuró en su cuenta.

Proveedor fijo: Kilo Code (modelos gratuitos). Fail-closed: si no hay
clave Kilo efectiva, modelo beta o allowlist efectiva, el gateway
responde 503. Nunca se usa la clave global de Google ni el modelo
global del sistema como fallback. Este módulo nunca registra el valor
de la clave: solo su presencia y una máscara con los últimos 4.
"""

import json
import logging
import os
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from core.beta_model_allowlist import normalize_beta_model_id, parse_beta_allowed_models
from core.config import settings

logger = logging.getLogger(__name__)

BETA_GATEWAY_SETTINGS_KEY = "beta_gateway_settings"
BETA_KILOCODE_API_KEY_SECRET_NAME = "BETA_KILOCODE_API_KEY"
# Nombre histórico (solo lectura heredada; ya no se escribe).
BETA_GOOGLE_API_KEY_SECRET_NAME = "BETA_GOOGLE_API_KEY"
DEFAULT_BETA_DAILY_QUOTA = 100
MAX_BETA_DAILY_QUOTA = 100000


@dataclass
class BetaGatewayConfig:
    llm_model: str = ""
    allowed_models: Tuple[str, ...] = ()
    daily_quota_default: int = DEFAULT_BETA_DAILY_QUOTA
    api_key: Optional[str] = field(default=None, repr=False)
    source: str = "none"

    @property
    def has_api_key(self) -> bool:
        return bool(self.api_key and self.api_key.strip())

    @property
    def is_configured(self) -> bool:
        return bool(
            self.has_api_key
            and self.llm_model
            and self.allowed_models
            and self.llm_model in self.allowed_models
        )

    @property
    def missing(self) -> List[str]:
        missing = []
        if not self.has_api_key:
            missing.append("BETA_KILOCODE_API_KEY")
        if not self.llm_model:
            missing.append("BETA_LLM_MODEL")
        if not self.allowed_models:
            missing.append("BETA_ALLOWED_MODELS")
        elif self.llm_model and self.llm_model not in self.allowed_models:
            missing.append("BETA_LLM_MODEL fuera de BETA_ALLOWED_MODELS")
        return missing


def mask_beta_api_key(value: Optional[str]) -> Optional[str]:
    """Máscara segura para mostrar en UI/logs: nunca revela la clave."""
    if not value:
        return None
    value = value.strip()
    if len(value) <= 4:
        return "****"
    return f"••••{value[-4:]}"


def _safe_int(value, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if 1 <= parsed <= MAX_BETA_DAILY_QUOTA else default


def _env_raw() -> dict:
    return {
        "llm_model": normalize_beta_model_id(
            getattr(settings, "beta_llm_model", None) or os.getenv("BETA_LLM_MODEL")
        ),
        "allowed_models_raw": getattr(settings, "beta_allowed_models", None)
        or os.getenv("BETA_ALLOWED_MODELS"),
        "daily_quota_default": _safe_int(
            getattr(settings, "beta_daily_quota_default", None)
            or os.getenv("BETA_DAILY_QUOTA_DEFAULT"),
            DEFAULT_BETA_DAILY_QUOTA,
        ),
        "api_key": (getattr(settings, "beta_kilocode_api_key", None) or "").strip() or None,
    }


async def _read_db_settings(db) -> Optional[dict]:
    if db is None:
        return None
    try:
        from sqlalchemy import select

        from core.database import SystemSettings

        result = await db.execute(
            select(SystemSettings).where(SystemSettings.key == BETA_GATEWAY_SETTINGS_KEY)
        )
        row = result.scalar_one_or_none()
        if row and row.value:
            data = json.loads(row.value)
            return data if isinstance(data, dict) else None
    except Exception as e:
        logger.warning("No se pudo leer la configuración beta desde DB (se usa entorno): %s", e)
    return None


async def _read_db_api_key(db) -> Optional[str]:
    """Clave beta dedicada guardada por un admin (almacén del sistema)."""
    if db is None:
        return None
    try:
        from core.llm_manager import SYSTEM_ACCOUNT_ID
        from core.repositories.secret_repository import SecretRepository

        repo = SecretRepository(db)
        value = await repo.get_decrypted_secret(
            SYSTEM_ACCOUNT_ID, BETA_KILOCODE_API_KEY_SECRET_NAME
        )
        return value.strip() if value and value.strip() else None
    except Exception as e:
        logger.warning("No se pudo leer la clave beta desde el almacén de secretos: %s", e)
        return None


async def _read_admin_kilo(db) -> Tuple[str, Optional[str]]:
    """(modelo, clave) de la cuenta administradora activa en Kilo.

    Solo lectura de presencia: devuelve el modelo normalizado y la clave
    KILOCODE_API_KEY guardada en esa cuenta. Nunca la clave de Google.
    """
    if db is None:
        return "", None
    try:
        from sqlalchemy import select

        from core.database import Account
        from core.repositories.secret_repository import SecretRepository

        result = await db.execute(
            select(Account)
            .where(Account.is_admin == True, Account.is_active == True)  # noqa: E712
            .order_by(Account.created_at.asc())
        )
        for cand in result.scalars().all():
            cand_provider = str(getattr(cand, "llm_provider", "") or "").strip().lower()
            cand_model = str(getattr(cand, "llm_model", "") or "").strip()
            if cand_provider == "kilocode" or cand_model.lower().startswith("kilocode/"):
                repo = SecretRepository(db)
                key = await repo.get_decrypted_secret(cand.id, "KILOCODE_API_KEY")
                return normalize_beta_model_id(cand_model), (key.strip() if key and key.strip() else None)
    except Exception as e:
        logger.warning("No se pudo leer la cuenta administradora Kilo para el gateway beta: %s", e)
    return "", None


async def load_beta_gateway_config(db=None) -> BetaGatewayConfig:
    """Carga la configuración efectiva: DB (admin) > entorno (.env).

    La clave dedicada se toma del entorno/Docker Secret si existe; si no,
    del almacén cifrado de secretos del sistema (cargada por un admin).
    Nunca cae a la clave global.
    """
    env = _env_raw()
    db_data = await _read_db_settings(db)
    admin_model, admin_key = await _read_admin_kilo(db)

    llm_model = env["llm_model"] or admin_model
    allowed_raw = env["allowed_models_raw"]
    quota = env["daily_quota_default"]
    if env["llm_model"] or allowed_raw or env["api_key"]:
        source = "environment"
    elif admin_model or admin_key:
        source = "admin_account"
    else:
        source = "none"

    if db_data:
        db_model = normalize_beta_model_id(db_data.get("llm_model"))
        if db_model:
            llm_model = db_model
        if db_data.get("allowed_models"):
            allowed_raw = db_data.get("allowed_models")
        if db_data.get("daily_quota_default") is not None:
            quota = _safe_int(db_data.get("daily_quota_default"), quota)
        source = "database"

    allowed = parse_beta_allowed_models(allowed_raw) or parse_beta_allowed_models(llm_model)
    api_key = env["api_key"] or await _read_db_api_key(db) or admin_key

    return BetaGatewayConfig(
        llm_model=llm_model,
        allowed_models=allowed,
        daily_quota_default=quota,
        api_key=api_key,
        source=source,
    )


def apply_beta_gateway_config(config: BetaGatewayConfig) -> BetaGatewayConfig:
    """Aplica la configuración efectiva al singleton `settings` en runtime.

    El gateway (api/public_api.py) y get_beta_llm() leen estos atributos
    en cada request, por lo que un cambio desde el panel admin surte
    efecto sin reiniciar el proceso.
    """
    settings.beta_llm_model = config.llm_model or None
    settings.beta_allowed_models = ",".join(config.allowed_models) or None
    settings.beta_daily_quota_default = config.daily_quota_default
    settings.beta_kilocode_api_key = config.api_key or None
    return config


async def refresh_beta_gateway_config(db=None) -> BetaGatewayConfig:
    config = await load_beta_gateway_config(db)
    apply_beta_gateway_config(config)
    return config


def validate_beta_gateway_payload(llm_model, allowed_models_raw, daily_quota_default):
    """Valida y normaliza el payload de actualización (admin).

    Devuelve (modelo, allowlist_tuple, cuota). Lanza ValueError con un
    mensaje seguro (sin secretos) si la configuración es inválida.
    """
    model = normalize_beta_model_id(llm_model)
    if not model:
        raise ValueError("El modelo beta (BETA_LLM_MODEL) es obligatorio.")
    if len(model) > 128 or any(c.isspace() for c in model):
        raise ValueError("El modelo beta tiene un formato inválido.")
    allowed = parse_beta_allowed_models(allowed_models_raw) or (model,)
    if model not in allowed:
        raise ValueError(
            "El modelo beta debe estar incluido en la allowlist (BETA_ALLOWED_MODELS)."
        )
    quota = _safe_int(daily_quota_default, -1)
    if quota < 1:
        raise ValueError(f"La cuota diaria debe estar entre 1 y {MAX_BETA_DAILY_QUOTA}.")
    return model, allowed, quota


def validate_beta_api_key_value(value: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise ValueError("La clave beta no puede estar vacía.")
    if len(cleaned) < 10 or len(cleaned) > 512 or any(c.isspace() for c in cleaned):
        raise ValueError("La clave beta tiene un formato inválido.")
    return cleaned


def beta_gateway_status(config: BetaGatewayConfig) -> dict:
    """Vista segura para la API/UI: jamás incluye el valor de la clave."""
    return {
        "configured": config.is_configured,
        "has_api_key": config.has_api_key,
        "api_key_masked": mask_beta_api_key(config.api_key),
        "llm_model": config.llm_model or None,
        "allowed_models": list(config.allowed_models),
        "daily_quota_default": config.daily_quota_default,
        "source": config.source,
        "missing": config.missing,
    }
