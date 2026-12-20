import logging
from typing import Dict, Any, Optional, List
from fastapi import APIRouter, HTTPException, Depends, Body, BackgroundTasks
from pydantic import BaseModel
from core.dependencies import get_db_session
from sqlalchemy.ext.asyncio import AsyncSession
from utils.security import get_current_user
from core.skill_manager import get_skill_manager

logger = logging.getLogger(__name__)

router = APIRouter()

@router.get("/available", summary="Listar todas las habilidades disponibles")
async def list_available_skills(
    workspace_name: Optional[str] = None,
    force_refresh: bool = False,
    current_user: dict = Depends(get_current_user)
):
    """
    Lista todas las habilidades (Skills) descubiertas por el SkillManager.
    Devuelve sus nombres, descripciones y tipos extraídos de los archivos .md.
    """
    try:
        skill_manager = get_skill_manager()
        skills_info = await skill_manager.get_skills_metadata(
            account_id=current_user.get("account_id"),
            workspace_name=workspace_name,
            force_refresh=force_refresh
        )
        return {"skills": skills_info}
    except Exception as e:
        logger.error(f"Error listando habilidades disponibles: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/reload", summary="Recargar e invalidar la caché de habilidades")
async def reload_skills(
    workspace_name: Optional[str] = None,
    current_user: dict = Depends(get_current_user)
):
    """
    Invalida el caché de skills y vuelve a escanear todos los directorios.
    """
    try:
        skill_manager = get_skill_manager()
        skills_info = await skill_manager.get_skills_metadata(
            account_id=current_user.get("account_id"),
            workspace_name=workspace_name,
            force_refresh=True
        )
        return {
            "status": "success",
            "message": "Skills reloaded successfully",
            "count": len(skills_info),
            "skills": skills_info
        }
    except Exception as e:
        logger.error(f"Error recargando habilidades: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))

class ToolRunRequest(BaseModel):
    tool_name: str
    action: Optional[str] = None
    dataset_name: Optional[str] = None
    documents: Optional[List[Dict[str, Any]]] = None
    workspace_id: Optional[str] = None
    # Allow extra fields
    class Config:
        extra = "allow"

@router.post("/run", summary="Ejecutar una habilidad")
async def run_skill(
    background_tasks: BackgroundTasks,
    request: Dict[str, Any] = Body(...),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session)
):
    """
    Endpoint genérico para ejecutar habilidades (skills).
    """
    tool_name = request.get("tool_name")
    if not tool_name:
        raise HTTPException(status_code=400, detail="tool_name es requerido")

    logger.info(f"Solicitud de ejecución de habilidad: {tool_name} por usuario {current_user.get('user_id')}")

    try:
        skill_manager = get_skill_manager()
        
        # Cargar las habilidades disponibles para el contexto actual
        loaded_skills = await skill_manager.load_skills(
            account_id=current_user.get('account_id'),
            workspace_id=request.get("workspace_id")
        )
        
        # Encontrar la habilidad solicitada
        target_skill = next((skill for skill in loaded_skills if skill.name == tool_name), None)

        if not target_skill:
            raise HTTPException(status_code=404, detail=f"Habilidad '{tool_name}' no encontrada o no disponible.")

        # Preparar los argumentos para la habilidad
        args = request.copy()
        if "tool_name" in args:
            del args["tool_name"]
            
        # Añadir db_session si la habilidad lo requiere
        if hasattr(target_skill, 'db_session'):
             args['db_session'] = db

        # Lógica para ejecutar en segundo plano (ejemplo)
        # Una mejor aproximación sería tener un flag en la metadata de la skill
        if tool_name == "add_web_to_rag":
             background_tasks.add_task(target_skill._arun, **args)
             return {"status": "success", "message": f"La habilidad '{tool_name}' ha comenzado en segundo plano."}
        else:
            result = await target_skill._arun(**args)
            response_data = {"result": result, "status": "success"}
            
            # Si el resultado contiene un task_id, promoverlo al nivel superior para consistencia
            if isinstance(result, dict) and "task_id" in result:
                response_data["task_id"] = result["task_id"]
                
            return response_data

    except Exception as e:
        logger.error(f"Error ejecutando la habilidad {tool_name}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Error interno ejecutando la habilidad: {str(e)}")
