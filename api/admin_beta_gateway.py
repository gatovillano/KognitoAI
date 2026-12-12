# api/admin_beta_gateway.py
"""Endpoints de administración del gateway público beta (Candados 3 y 5).

Solo rol administrador (get_current_admin_account de api/admin_llm).
La clave beta dedicada se guarda cifrada en el almacén de secretos del
sistema (UserSecret de SYSTEM_ACCOUNT_ID) y nunca se devuelve en
respuestas ni se registra en logs: solo una máscara.

Las variables de entorno (.env) siguen siendo la fuente de arranque;
lo guardado desde aquí tiene precedencia en runtime y sobrevive
reinicios porque al arrancar se recarga desde DB (ver api/main.py).
"""

import json
import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.admin_llm import get_current_admin_account
from core.beta_gateway_config import (
    BETA_GATEWAY_SETTINGS_KEY,
    BETA_KILOCODE_API_KEY_SECRET_NAME,
    BetaGatewayConfig,
    apply_beta_gateway_config,
    beta_gateway_status,
    load_beta_gateway_config,
    validate_beta_api_key_value,
    validate_beta_gateway_payload,
)
from core.database import Account, SystemSettings
from core.dependencies import get_db_session
from core.llm_manager import SYSTEM_ACCOUNT_ID, ensure_system_account
from core.repositories.secret_repository import SecretRepository

logger = logging.getLogger(__name__)
router = APIRouter()


class BetaGatewayUpdateRequest(BaseModel):
    llm_model: Optional[str] = Field(None, description="Modelo beta servido (BETA_LLM_MODEL)")
    allowed_models: Optional[str] = Field(
        None, description="Allowlist T3 en CSV (BETA_ALLOWED_MODELS)"
    )
    daily_quota_default: Optional[int] = Field(None, ge=1, le=100000)
    beta_kilocode_api_key: Optional[str] = Field(
        None, description="Clave Kilo beta dedicada (write-only; vacío = mantener la actual)"
    )
    # Alias retrocompatible: clientes antiguos que enviaban el nombre Google.
    beta_google_api_key: Optional[str] = Field(
        None, description="Alias heredado de beta_kilocode_api_key (write-only)"
    )


class BetaGatewayResponse(BaseModel):
    configured: bool
    has_api_key: bool
    api_key_masked: Optional[str] = None
    llm_model: Optional[str] = None
    allowed_models: List[str] = []
    daily_quota_default: int = 100
    source: str = "none"
    missing: List[str] = []


@router.get(
    "/admin/beta-gateway",
    response_model=BetaGatewayResponse,
    summary="Estado de la configuración del gateway beta",
)
async def get_beta_gateway_config_endpoint(
    admin_account: Account = Depends(get_current_admin_account),
    db: AsyncSession = Depends(get_db_session),
):
    config = await load_beta_gateway_config(db)
    apply_beta_gateway_config(config)
    return BetaGatewayResponse(**beta_gateway_status(config))


@router.put(
    "/admin/beta-gateway",
    response_model=BetaGatewayResponse,
    summary="Actualizar la configuración del gateway beta",
)
async def update_beta_gateway_config_endpoint(
    request: BetaGatewayUpdateRequest,
    admin_account: Account = Depends(get_current_admin_account),
    db: AsyncSession = Depends(get_db_session),
):
    current = await load_beta_gateway_config(db)
    try:
        model, allowed, quota = validate_beta_gateway_payload(
            request.llm_model if request.llm_model is not None else current.llm_model,
            request.allowed_models
            if request.allowed_models is not None
            else ",".join(current.allowed_models),
            request.daily_quota_default
            if request.daily_quota_default is not None
            else current.daily_quota_default,
        )
        new_key = current.api_key
        _incoming_key = request.beta_kilocode_api_key or request.beta_google_api_key
        if _incoming_key and _incoming_key.strip():
            new_key = validate_beta_api_key_value(_incoming_key)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e

    payload = {
        "llm_model": model,
        "allowed_models": ",".join(allowed),
        "daily_quota_default": quota,
    }
    result = await db.execute(
        select(SystemSettings).where(SystemSettings.key == BETA_GATEWAY_SETTINGS_KEY)
    )
    row = result.scalar_one_or_none()
    if row:
        row.value = json.dumps(payload)
    else:
        db.add(SystemSettings(key=BETA_GATEWAY_SETTINGS_KEY, value=json.dumps(payload)))
    await db.commit()

    if new_key and new_key != current.api_key:
        await ensure_system_account(db)
        repo = SecretRepository(db)
        await repo.set_secret(
            account_id=SYSTEM_ACCOUNT_ID,
            key_name=BETA_KILOCODE_API_KEY_SECRET_NAME,
            value=new_key,
            description="Clave Kilo del gateway público beta (Candados 3 y 5)",
        )

    config = BetaGatewayConfig(
        llm_model=model,
        allowed_models=allowed,
        daily_quota_default=quota,
        api_key=new_key,
        source="database",
    )
    apply_beta_gateway_config(config)
    logger.info(
        "Gateway beta actualizado por admin %s: modelo=%s allowlist=%s cuota=%s clave=%s",
        admin_account.id,
        model,
        ",".join(allowed),
        quota,
        "configurada" if config.has_api_key else "no configurada",
    )
    return BetaGatewayResponse(**beta_gateway_status(config))


@router.delete(
    "/admin/beta-gateway/api-key",
    response_model=BetaGatewayResponse,
    summary="Eliminar la clave beta dedicada guardada en DB",
)
async def delete_beta_gateway_api_key_endpoint(
    admin_account: Account = Depends(get_current_admin_account),
    db: AsyncSession = Depends(get_db_session),
):
    """Elimina la clave beta dedicada del almacén cifrado.

    Si BETA_KILOCODE_API_KEY está definida en el entorno (.env/Docker
    Secret) o la cuenta administradora tiene KILOCODE_API_KEY, seguirá
    activa: para desactivarla por completo hay que quitarla también de
    ahí. La respuesta refleja el estado real.
    """
    await ensure_system_account(db)
    repo = SecretRepository(db)
    await repo.delete_secret(SYSTEM_ACCOUNT_ID, BETA_KILOCODE_API_KEY_SECRET_NAME)
    config = await load_beta_gateway_config(db)
    apply_beta_gateway_config(config)
    logger.info(
        "Clave beta dedicada eliminada de DB por admin %s; activa=%s",
        admin_account.id,
        config.has_api_key,
    )
    return BetaGatewayResponse(**beta_gateway_status(config))
