"""Servicio de generación, hashing y auto-provisión de API Keys beta.

Mantiene la generación/hashing centralizada para evitar imports circulares
entre `api/public_api.py`, `api/auth.py`, `api/users.py` y scripts operativos.
Nunca loguea el texto plano ni el hash de las claves.
"""
import hashlib
import secrets
import uuid
from typing import Optional, Union

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.api_key_model import ApiKey
from core.beta_gateway_config import load_beta_gateway_config
from core.config import settings

MIN_BETA_DAILY_QUOTA = 1
MAX_BETA_DAILY_QUOTA = 100000
DEFAULT_BETA_KEY_NAME = "Beta default"


def generate_api_key() -> str:
    """Genera una API key compatible con OpenAI (sk-kaito-...)."""
    random_part = secrets.token_hex(24)
    return f"sk-kaito-{random_part}"


def hash_api_key(api_key: str) -> str:
    """Calcula el hash SHA-256 de una API key para almacenamiento seguro."""
    return hashlib.sha256(api_key.encode()).hexdigest()


def _clamp_daily_quota(value: Optional[int]) -> int:
    """Acota la cuota diaria al rango [1, 100000]; nunca devuelve None."""
    fallback = getattr(settings, "beta_daily_quota_default", 100)
    raw = value if value is not None else fallback
    try:
        parsed = int(raw)
    except (TypeError, ValueError):
        parsed = 100
    return max(MIN_BETA_DAILY_QUOTA, min(MAX_BETA_DAILY_QUOTA, parsed))


async def ensure_default_beta_api_key(
    db: AsyncSession,
    account_id: Union[uuid.UUID, str],
) -> Optional[str]:
    """Provisiona una API Key beta por defecto si falta y el flag está activo.

    - Si `settings.beta_auto_provision_api_key` es False: retorna None sin tocar la DB.
    - Si la cuenta ya tiene una ApiKey activa y no revocada: retorna None.
    - Si no: crea una ApiKey con `name="Beta default"`, `hashed_key=hash_api_key(plain)`,
      y `daily_quota` efectivo acotado en [1, 100000] (nunca NULL), hace `flush()`
      y retorna el texto plano UNA sola vez.
    """
    if not getattr(settings, "beta_auto_provision_api_key", False):
        return None

    acct_uuid = account_id if isinstance(account_id, uuid.UUID) else uuid.UUID(str(account_id))

    existing_result = await db.execute(
        select(ApiKey.id).where(
            ApiKey.account_id == acct_uuid,
            ApiKey.is_active == True,  # noqa: E712
            ApiKey.is_revoked == False,  # noqa: E712
        )
    )
    if existing_result.scalars().first() is not None:
        return None

    effective_quota: Optional[int] = None
    try:
        beta_cfg = await load_beta_gateway_config(db)
        if beta_cfg is not None:
            effective_quota = getattr(beta_cfg, "daily_quota_default", None)
    except Exception:
        effective_quota = None

    daily_quota = _clamp_daily_quota(effective_quota)

    plain_key = generate_api_key()
    hashed = hash_api_key(plain_key)

    new_key = ApiKey(
        name=DEFAULT_BETA_KEY_NAME,
        hashed_key=hashed,
        account_id=acct_uuid,
        daily_quota=daily_quota,
        is_active=True,
        is_revoked=False,
    )
    db.add(new_key)
    await db.flush()
    return plain_key
