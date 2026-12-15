# core/beta_gateway_config.py
"""Configuración runtime del gateway público beta (Candados 3 y 5).

FUENTE ÚNICA (unificación CEO 2026-12-15): el panel global del
administrador (/admin/llm-settings -> SystemSettings
`global_llm_settings` + secreto del sistema KILOCODE_API_KEY) es la
única fuente de verdad del modelo por defecto y de la clave Kilo.
El gateway público beta la lee directamente: ya no existe una segunda
configuración separada que cargar a mano.

Precedencia efectiva:
1. Override beta explícito en DB (`beta_gateway_settings`): solo
   cuota diaria y, si un admin lo fija, clave beta dedicada
   BETA_KILOCODE_API_KEY. Su `llm_model`/`allowed_models` legacy se
   ignoran (compatibilidad de lectura).
2. Panel global del administrador (modelo + clave Kilo del sistema).
3. Entorno (.env): BETA_KILOCODE_API_KEY / BETA_DAILY_QUOTA_DEFAULT
   como respaldo de arranque. BETA_LLM_MODEL/BETA_ALLOWED_MODELS
   legacy se ignoran.
4. Cuenta administradora activa en Kilo (respaldo histórico).

Sin lista blanca en beta (decisión CEO): `allowed_models` se conserva
solo como campo de compatibilidad (= modelo por defecto) y nunca
bloquea. Fail-closed solo si falta clave Kilo efectiva o no hay
modelo (ni pedido ni global). Nunca se usa la clave global de Google
ni se registra el valor de la clave: solo presencia y máscara.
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
        # Sin lista blanca en beta: basta clave Kilo efectiva + modelo
        # por defecto (global del admin). El modelo pedido por el
        # cliente se honra en resolve_beta_model aunque difiera.
        return bool(self.has_api_key and self.llm_model)

    @property
    def missing(self) -> List[str]:
        missing = []
        if not self.has_api_key:
            missing.append("BETA_KILOCODE_API_KEY")
        if not self.llm_model:
            missing.append("GLOBAL_LLM_MODEL (panel admin /admin/llm-settings)")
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
    # BETA_LLM_MODEL / BETA_ALLOWED_MODELS legacy: se ignoran a propósito
    # (fuente única = panel global). Solo cuota y clave dedicada por env.
    return {
        "llm_model": "",
        "allowed_models_raw": None,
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


async def _read_global_panel(db) -> Tuple[str, Optional[str]]:
    """(modelo, clave Kilo) del panel global del administrador.

    Lee SystemSettings `global_llm_settings` (llm_provider/llm_model)
    y el secreto del sistema KILOCODE_API_KEY. Es la fuente única que
    Sebastián configura en /admin/llm-settings. Nunca la clave Google.
    """
    if db is None:
        return "", None
    try:
        from sqlalchemy import select

        from core.database import SystemSettings
        from core.llm_manager import SYSTEM_ACCOUNT_ID
        from core.repositories.secret_repository import SecretRepository

        result = await db.execute(
            select(SystemSettings).where(SystemSettings.key == "global_llm_settings")
        )
        row = result.scalar_one_or_none()
        data = json.loads(row.value) if row and row.value else {}
        if not isinstance(data, dict):
            data = {}
        provider = str(data.get("llm_provider") or "").strip().lower()
        model = str(data.get("llm_model") or "").strip()
        # Solo Kilo sirve al gateway beta; otro proveedor global no se
        # usa como fallback silencioso (fail-closed -> 503).
        if provider and provider != "kilocode" and not model.lower().startswith("kilocode/"):
            return "", None
        key = await SecretRepository(db).get_decrypted_secret(
            SYSTEM_ACCOUNT_ID, "KILOCODE_API_KEY"
        )
        return normalize_beta_model_id(model), (key.strip() if key and key.strip() else None)
    except Exception as e:
        logger.warning("No se pudo leer el panel global para el gateway beta: %s", e)
        return "", None


async def load_beta_gateway_config(db=None) -> BetaGatewayConfig:
    """Config efectiva con fuente única = panel global del admin.

    Modelo por defecto: panel global (`global_llm_settings`) >
    cuenta admin Kilo (respaldo). El `llm_model` legacy de
    `beta_gateway_settings` se ignora. Clave: BETA_KILOCODE_API_KEY
    dedicada (env o almacén del sistema) > KILOCODE_API_KEY del panel
    global > clave Kilo de la cuenta admin. Cuota: override beta en
    DB > entorno > default 100. Nunca la clave global de Google.
    """
    env = _env_raw()
    db_data = await _read_db_settings(db)
    panel_model, panel_key = await _read_global_panel(db)
    admin_model, admin_key = await _read_admin_kilo(db)

    llm_model = panel_model or admin_model
    quota = env["daily_quota_default"]
    if panel_model or panel_key:
        source = "global_panel"
    elif admin_model or admin_key:
        source = "admin_account"
    elif env["api_key"]:
        source = "environment"
    else:
        source = "none"

    if db_data:
        # Override beta: solo cuota (y clave dedicada vía almacén).
        # llm_model/allowed_models legacy se ignoran deliberadamente.
        if db_data.get("daily_quota_default") is not None:
            quota = _safe_int(db_data.get("daily_quota_default"), quota)
            source = "database"

    # Compatibilidad: allowed_models = solo el modelo por defecto.
    allowed = parse_beta_allowed_models(llm_model)
    api_key = env["api_key"] or await _read_db_api_key(db) or panel_key or admin_key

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
    """Valida el payload admin del gateway beta (sin lista blanca).

    `allowed_models_raw` se acepta por compatibilidad y se ignora:
    en beta no hay lista blanca (decisión CEO 2026-12-15). Devuelve
    (modelo, (modelo,), cuota). Si no viene modelo, se conserva el
    actual (la fuente única es el panel global).
    """
    model = normalize_beta_model_id(llm_model)
    if model and (len(model) > 128 or any(c.isspace() for c in model)):
        raise ValueError("El modelo beta tiene un formato inválido.")
    allowed = (model,) if model else ()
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
