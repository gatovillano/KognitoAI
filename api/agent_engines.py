"""
Endpoints para consultar motores de agente disponibles (Nativo, Antigravity ACP, OpenCode ACP)
y listar modelos disponibles dentro de cada motor ACP.
"""

import logging
import uuid
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from core.agent_engines import list_available_engines, list_engine_models, get_engine_spec
from core.database import Account
from core.dependencies import get_db_session
from utils.security import get_current_account_id

logger = logging.getLogger(__name__)

router = APIRouter()


class AgentEnginePreferenceUpdate(BaseModel):
    engine: str = "native"
    model: Optional[str] = None


@router.get("", summary="Listar motores de agente disponibles")
async def get_agent_engines(
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    selected_engine = "native"
    selected_model: Optional[str] = None
    try:
        account = await db.scalar(
            select(Account).where(Account.id == uuid.UUID(current_account_id))
        )
        if account:
            selected_engine = account.agent_engine or "native"
            selected_model = account.agent_engine_model
    except Exception as e:
        logger.warning(f"No se pudo leer preferencia de motor para {current_account_id}: {e}")

    return {
        "engines": list_available_engines(),
        "selected_engine": selected_engine,
        "selected_model": selected_model,
    }


@router.put("/preference", summary="Guardar motor de agente preferido del usuario")
async def update_agent_engine_preference(
    payload: AgentEnginePreferenceUpdate,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    spec = get_engine_spec(payload.engine)
    normalized_model = (
        (payload.model or "").strip() or None
        if spec.protocol == "acp"
        else None
    )

    account = await db.scalar(
        select(Account).where(Account.id == uuid.UUID(current_account_id))
    )
    if not account:
        raise HTTPException(status_code=404, detail="Cuenta no encontrada")

    account.agent_engine = spec.id
    account.agent_engine_model = normalized_model
    await db.commit()

    return {
        "engine": account.agent_engine,
        "model": account.agent_engine_model,
    }


@router.get("/{engine_id}/models", summary="Listar modelos disponibles en un motor ACP")
async def get_agent_engine_models(
    engine_id: str,
    refresh: bool = Query(False, description="Forzar consulta fresca al agente ACP"),
    current_account_id: str = Depends(get_current_account_id),
):
    try:
        models = await list_engine_models(engine_id, force_refresh=refresh)
        return {"engine": engine_id, "models": models}
    except Exception as e:
        logger.error(f"Error listando modelos del motor ACP '{engine_id}': {e}")
        raise HTTPException(
            status_code=500,
            detail=f"No se pudieron obtener los modelos de '{engine_id}': {e}",
        )
