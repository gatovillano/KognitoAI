# skills/onlyoffice_skill/scripts/create_onlyoffice_folder_tool.py

"""
Herramienta para crear carpetas (y rutas de carpetas) en el módulo OnlyOffice de KAI.
"""

import logging
import uuid
from typing import Any, Optional, Type

from pydantic import BaseModel, Field
from langchain_core.tools import BaseTool
from sqlalchemy import select

from core.database import SessionLocal, DocumentFolder
from skills.onlyoffice_skill.scripts.folder_utils import resolve_or_create_folder_path, normalize_folder_path

logger = logging.getLogger(__name__)


class CreateOnlyOfficeFolderInput(BaseModel):
    name: Optional[str] = Field(
        None,
        description="Nombre de la carpeta a crear. También puede ser una ruta (ej: 'Proyectos/2026').",
    )
    path: Optional[str] = Field(
        None,
        description="Ruta de carpetas a crear, ej: 'Proyectos/2026/Reportes'. Alias de name; se crean los segmentos faltantes.",
    )
    workspace_id: Optional[str] = Field(None, description="ID del workspace (opcional).")
    parent_id: Optional[str] = Field(None, description="ID de la carpeta padre (opcional).")


class CreateOnlyOfficeFolderTool(BaseTool):
    name: str = "create_onlyoffice_folder"
    description: str = (
        "[MÓDULO ONLYOFFICE DE KAI] Crea una carpeta o una ruta de carpetas en el módulo de documentos de KAI. "
        "Si la ruta tiene varios segmentos (ej: 'Proyectos/2026/Reportes'), crea automáticamente las carpetas faltantes. "
        "Úsala cuando el usuario pida organizar documentos en carpetas o cuando necesites una carpeta destino antes de crear documentos."
    )
    args_schema: Type[BaseModel] = CreateOnlyOfficeFolderInput

    account_id: str = Field(..., description="ID de cuenta del usuario, inyectado automáticamente.")

    async def _arun(
        self,
        name: Optional[str] = None,
        path: Optional[str] = None,
        workspace_id: Optional[str] = None,
        parent_id: Optional[str] = None,
        **kwargs: Any,
    ) -> str:
        try:
            acc_id = uuid.UUID(self.account_id)
            folder_path = path or name or kwargs.get("folder_path") or kwargs.get("directory")
            if not folder_path or not str(folder_path).strip():
                return "❌ Debes proporcionar 'name' o 'path' con la ruta/nombre de la carpeta a crear."

            ws_uuid = uuid.UUID(workspace_id) if workspace_id and workspace_id != "null" else None
            parent_uuid = uuid.UUID(parent_id) if parent_id and parent_id != "null" else None

            async with SessionLocal() as db:
                # Heredar workspace del padre si aplica
                if parent_uuid and not ws_uuid:
                    parent_folder = await db.get(DocumentFolder, parent_uuid)
                    if parent_folder:
                        ws_uuid = parent_folder.workspace_id

                # Si es una ruta simple de un solo segmento y no existe, igual la resolvemos con el helper
                segments = normalize_folder_path(str(folder_path))
                if not segments:
                    return "❌ La ruta de carpeta está vacía o no es válida."

                # Para reportar si ya existía, comprobamos la carpeta final antes/después
                # (resolve_or_create_folder_path crea las faltantes)
                # Primero localizamos si la ruta completa ya existía.
                existing_id = await self._find_existing_path(db, acc_id, ws_uuid, parent_uuid, segments)
                final_id = await resolve_or_create_folder_path(
                    db,
                    account_id=acc_id,
                    folder_path="/".join(segments),
                    workspace_id=ws_uuid,
                    parent_id=parent_uuid,
                )
                await db.commit()

                final_folder = await db.get(DocumentFolder, final_id) if final_id else None
                final_name = final_folder.name if final_folder else segments[-1]
                status = "ya existía" if existing_id else "creada con éxito"
                return (
                    f"✅ Carpeta '{'/'.join(segments)}' {status}.\n"
                    f"ID: {final_id}\n"
                    f"Nombre: {final_name}\n"
                    f"Padre ID: {parent_uuid}\n"
                    f"Workspace ID: {ws_uuid}"
                )
        except Exception as e:
            logger.error(f"Error en CreateOnlyOfficeFolderTool: {e}", exc_info=True)
            return f"❌ Error al crear carpeta: {str(e)}"

    async def _find_existing_path(
        self,
        db,
        account_id: uuid.UUID,
        workspace_id: Optional[uuid.UUID],
        parent_id: Optional[uuid.UUID],
        segments: list[str],
    ) -> Optional[uuid.UUID]:
        current_parent_id = parent_id
        current_ws = workspace_id
        current_id: Optional[uuid.UUID] = None
        for segment in segments:
            stmt = select(DocumentFolder).where(
                DocumentFolder.account_id == account_id,
                DocumentFolder.name == segment,
            )
            if current_parent_id:
                stmt = stmt.where(DocumentFolder.parent_id == current_parent_id)
            else:
                stmt = stmt.where(DocumentFolder.parent_id.is_(None))
                if current_ws:
                    stmt = stmt.where(DocumentFolder.workspace_id == current_ws)
            result = await db.execute(stmt)
            folder = result.scalars().first()
            if not folder:
                return None
            current_parent_id = folder.id
            current_id = folder.id
            if not current_ws and folder.workspace_id:
                current_ws = folder.workspace_id
        return current_id

    def _run(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("Esta herramienta solo soporta ejecución asíncrona.")
