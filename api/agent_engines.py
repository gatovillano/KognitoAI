"""
Endpoints para consultar motores de agente disponibles (Nativo, Antigravity ACP, OpenCode ACP)
y listar modelos disponibles dentro de cada motor ACP.
"""

import logging
from fastapi import APIRouter, Depends, HTTPException, Query

from core.agent_engines import list_available_engines, list_engine_models
from utils.security import get_current_account_id

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("", summary="Listar motores de agente disponibles")
async def get_agent_engines(
    current_account_id: str = Depends(get_current_account_id),
):
    return {"engines": list_available_engines()}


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
