# skills/onlyoffice_skill/scripts/move_onlyoffice_item_tool.py

"""
Herramienta para mover documentos y carpetas entre carpetas del módulo OnlyOffice de KAI.
"""

import logging
import uuid
from typing import Any, Optional, Type

from pydantic import BaseModel, Field
from langchain_core.tools import BaseTool
from sqlalchemy import select

from core.database import (
    ChatThread,
    Document,
    DocumentFolder,
    OnlyOfficeDocumentChat,
    SessionLocal,
)
from skills.onlyoffice_skill.scripts.folder_utils import (
    normalize_folder_path,
    resolve_or_create_folder_path,
)

logger = logging.getLogger(__name__)

_ROOT_ALIASES = {"", "root", "raiz", "raíz", "/", "\\", "null", "none"}


class MoveOnlyOfficeItemInput(BaseModel):
    item_id: str = Field(..., description="UUID del documento o carpeta que se desea mover. Puedes obtenerlo con 'search_onlyoffice_documents' o 'list_onlyoffice_documents'.")
    item_type: Optional[str] = Field(
        None,
        description="Tipo de elemento a mover: 'document' (archivo/documento) o 'folder' (carpeta). Si se omite, se detecta automáticamente por el ID.",
    )
    destination_folder_id: Optional[str] = Field(
        None,
        description="UUID de la carpeta destino. Usa 'root' (o 'raiz', '/' ) para mover a la raíz. Omitir si se usa destination_folder_path.",
    )
    destination_folder_path: Optional[str] = Field(
        None,
        description="Ruta de la carpeta destino (ej: 'Proyectos/2026'). Si se combina con destination_folder_id, la ruta se resuelve dentro de esa carpeta. Usa '/' para la raíz. Las carpetas faltantes se crean si create_missing es True.",
    )
    workspace_id: Optional[str] = Field(
        None,
        description="ID del workspace (opcional) para resolver rutas en la raíz o mover el elemento a otro workspace.",
    )
    create_missing: bool = Field(
        True,
        description="Si es True (por defecto), crea automáticamente las carpetas faltantes de destination_folder_path.",
    )
    new_name: Optional[str] = Field(
        None,
        description="Nombre nuevo opcional para el documento o la carpeta después de moverlo.",
    )


class MoveOnlyOfficeItemTool(BaseTool):
    name: str = "move_onlyoffice_item"
    description: str = (
        "[MÓDULO ONLYOFFICE DE KAI] Mueve un documento (archivo) o una carpeta completa a otra carpeta "
        "dentro del módulo de documentos de KAI (OnlyOffice). Acepta como destino un folder_id o una ruta "
        "(ej: 'Proyectos/2026', o '/' para la raíz). Al mover una carpeta, todo su contenido se mueve con ella. "
        "Úsala cuando el usuario pida mover, trasladar o reorganizar archivos o carpetas en OnlyOffice. "
        "NO mueve archivos del disco local ni documentos de la base de conocimiento RAG."
    )
    args_schema: Type[BaseModel] = MoveOnlyOfficeItemInput

    account_id: str = Field(..., description="ID de cuenta del usuario, inyectado automáticamente.")

    async def _arun(
        self,
        item_id: str,
        item_type: Optional[str] = None,
        destination_folder_id: Optional[str] = None,
        destination_folder_path: Optional[str] = None,
        workspace_id: Optional[str] = None,
        create_missing: bool = True,
        new_name: Optional[str] = None,
        **kwargs: Any,
    ) -> str:
        try:
            acc_id = uuid.UUID(self.account_id)
            item_uuid = uuid.UUID(str(item_id).strip())
            ws_uuid = uuid.UUID(workspace_id) if workspace_id and str(workspace_id).strip().lower() not in ("null", "none", "") else None

            try:
                normalized_type = self._normalize_item_type(item_type)
            except ValueError as e:
                return f"❌ {str(e)}"

            async with SessionLocal() as db:
                # 1. Localizar el elemento a mover y verificar propiedad
                doc: Optional[Document] = None
                folder: Optional[DocumentFolder] = None

                if normalized_type in (None, "document"):
                    candidate = await db.get(Document, item_uuid)
                    if candidate and candidate.account_id == acc_id:
                        doc = candidate
                        normalized_type = "document"
                    elif normalized_type == "document":
                        return f"❌ No se encontró el documento con ID '{item_id}' en tu cuenta."

                if normalized_type in (None, "folder"):
                    candidate_folder = await db.get(DocumentFolder, item_uuid)
                    if candidate_folder and candidate_folder.account_id == acc_id:
                        folder = candidate_folder
                        normalized_type = "folder"
                    elif normalized_type == "folder":
                        return f"❌ No se encontró la carpeta con ID '{item_id}' en tu cuenta."

                if not doc and not folder:
                    return f"❌ No se encontró ningún documento ni carpeta con ID '{item_id}' en tu cuenta."

                if doc:
                    item_name = doc.filename
                    old_parent_id = doc.folder_id
                    source_workspace_id = doc.workspace_id
                    item_label = "Documento"
                else:
                    item_name = folder.name
                    old_parent_id = folder.parent_id
                    source_workspace_id = folder.workspace_id
                    item_label = "Carpeta"

                # 2. Resolver carpeta destino
                if destination_folder_id is None and destination_folder_path is None:
                    return "❌ Debes indicar 'destination_folder_id' o 'destination_folder_path' como destino."

                dest_parent_id: Optional[uuid.UUID] = None
                dest_folder: Optional[DocumentFolder] = None
                dest_explicitly_root = False

                if destination_folder_id is not None:
                    raw_dest_id = str(destination_folder_id).strip()
                    if raw_dest_id.lower() in _ROOT_ALIASES:
                        dest_explicitly_root = True
                    else:
                        dest_uuid = uuid.UUID(raw_dest_id)
                        dest_folder = await db.get(DocumentFolder, dest_uuid)
                        if not dest_folder or dest_folder.account_id != acc_id:
                            return f"❌ No se encontró la carpeta destino con ID '{destination_folder_id}' en tu cuenta."
                        dest_parent_id = dest_folder.id

                if destination_folder_path is not None:
                    raw_path = str(destination_folder_path).strip()
                    segments = normalize_folder_path(raw_path)
                    if not segments:
                        # '/' o cadena vacía: raíz (o la carpeta base si se dio destination_folder_id)
                        if dest_parent_id is None:
                            dest_explicitly_root = True
                    else:
                        ws_for_resolve = ws_uuid or (dest_folder.workspace_id if dest_folder else source_workspace_id)
                        resolved_id = await resolve_or_create_folder_path(
                            db,
                            account_id=acc_id,
                            folder_path="/".join(segments),
                            workspace_id=ws_for_resolve,
                            parent_id=dest_parent_id,
                            create_missing=create_missing,
                        )
                        if not resolved_id:
                            return f"❌ No se encontró la ruta destino '{destination_folder_path}'. Puedes crearla con 'create_onlyoffice_folder' o usar create_missing=true."
                        dest_folder = await db.get(DocumentFolder, resolved_id)
                        if not dest_folder or dest_folder.account_id != acc_id:
                            return f"❌ No se pudo resolver la carpeta destino '{destination_folder_path}'."
                        dest_parent_id = dest_folder.id

                dest_folder_id = None if (dest_explicitly_root and dest_folder is None) else dest_parent_id

                # 3. Validaciones específicas de carpetas (evitar ciclos)
                if folder is not None:
                    if dest_folder_id == folder.id:
                        return "❌ No se puede mover una carpeta dentro de sí misma."
                    if dest_folder_id is not None and await self._is_descendant(db, dest_folder_id, folder.id):
                        return "❌ No se puede mover una carpeta dentro de una de sus subcarpetas."

                # 4. Determinar workspace destino (coherente con la API de OnlyOffice)
                if ws_uuid is not None:
                    target_workspace_id = ws_uuid
                elif dest_folder is not None:
                    target_workspace_id = dest_folder.workspace_id
                else:
                    # Destino raíz sin workspace explícito: conservar el workspace actual
                    target_workspace_id = source_workspace_id

                # 5. Aplicar el movimiento
                renamed = False
                if new_name and str(new_name).strip():
                    clean_new_name = str(new_name).strip()
                    if doc is not None:
                        if "." not in clean_new_name:
                            clean_new_name = f"{clean_new_name}.{doc.extension}"
                        if clean_new_name != doc.filename:
                            doc.filename = clean_new_name
                            renamed = True
                    else:
                        if clean_new_name != folder.name:
                            folder.name = clean_new_name
                            renamed = True

                already_in_place = (
                    old_parent_id == dest_folder_id
                    and source_workspace_id == target_workspace_id
                    and not renamed
                )
                if already_in_place:
                    return (
                        f"ℹ️ El elemento '{item_name}' ya se encuentra en la ubicación destino.\n"
                        f"ID: {item_uuid}\n"
                        f"Carpeta ID: {dest_folder_id}"
                    )

                if doc is not None:
                    doc.folder_id = dest_folder_id
                    if doc.workspace_id != target_workspace_id:
                        doc.workspace_id = target_workspace_id
                    await self._sync_document_chat_workspace(db, doc)
                else:
                    folder.parent_id = dest_folder_id
                    if folder.workspace_id != target_workspace_id:
                        folder.workspace_id = target_workspace_id
                        await self._propagate_workspace_recursive(db, folder.id, target_workspace_id)

                await db.commit()

                # 6. Construir respuesta
                dest_name = dest_folder.name if dest_folder is not None else "raíz"
                dest_id_text = str(dest_folder_id) if dest_folder_id else "None (raíz)"
                dest_path = await self._build_folder_path(db, dest_folder_id)
                extra = "\n(Se movió la carpeta junto con todo su contenido.)" if doc is None else ""
                rename_line = f"\nNuevo nombre: {doc.filename if doc is not None else folder.name}" if renamed else ""
                return (
                    f"✅ {item_label} '{item_name}' movido con éxito a '{dest_path}'.{extra}{rename_line}\n"
                    f"ID: {item_uuid}\n"
                    f"Carpeta destino: {dest_name} (ID: {dest_id_text})\n"
                    f"Workspace ID: {target_workspace_id}"
                )

        except ValueError as e:
            logger.warning(f"ID inválido en MoveOnlyOfficeItemTool: {e}")
            return f"❌ ID inválido: {str(e)}"
        except Exception as e:
            logger.error(f"Error en MoveOnlyOfficeItemTool: {e}", exc_info=True)
            return f"❌ Error al mover el elemento: {str(e)}"

    @staticmethod
    def _normalize_item_type(item_type: Optional[str]) -> Optional[str]:
        if not item_type:
            return None
        value = str(item_type).strip().lower()
        if value in ("document", "documento", "file", "archivo", "doc"):
            return "document"
        if value in ("folder", "carpeta", "directory", "directorio"):
            return "folder"
        if value in ("auto", "any", ""):
            return None
        raise ValueError(
            f"Tipo de elemento '{item_type}' no válido. Usa 'document' o 'folder'."
        )

    @staticmethod
    async def _is_descendant(db, candidate_id: uuid.UUID, ancestor_id: uuid.UUID) -> bool:
        """Devuelve True si candidate_id es la propia ancestor_id o está dentro de ella."""
        current_id: Optional[uuid.UUID] = candidate_id
        visited: set[uuid.UUID] = set()
        while current_id is not None:
            if current_id == ancestor_id:
                return True
            if current_id in visited:
                break
            visited.add(current_id)
            current = await db.get(DocumentFolder, current_id)
            if not current:
                break
            current_id = current.parent_id
        return False

    @staticmethod
    async def _propagate_workspace_recursive(db, folder_id: uuid.UUID, workspace_id: Optional[uuid.UUID]) -> None:
        """Actualiza el workspace de todos los documentos y subcarpetas de una carpeta."""
        docs_result = await db.execute(select(Document).where(Document.folder_id == folder_id))
        for doc in docs_result.scalars().all():
            doc.workspace_id = workspace_id
            await MoveOnlyOfficeItemTool._sync_document_chat_workspace(db, doc)

        sub_result = await db.execute(
            select(DocumentFolder).where(DocumentFolder.parent_id == folder_id)
        )
        for subfolder in sub_result.scalars().all():
            subfolder.workspace_id = workspace_id
            await MoveOnlyOfficeItemTool._propagate_workspace_recursive(db, subfolder.id, workspace_id)

    @staticmethod
    async def _sync_document_chat_workspace(db, doc: Document) -> None:
        """Sincroniza el workspace del hilo de chat asociado al documento si existe."""
        mapping_result = await db.execute(
            select(OnlyOfficeDocumentChat).where(OnlyOfficeDocumentChat.document_id == doc.id)
        )
        mapping = mapping_result.scalars().first()
        if mapping:
            thread = await db.get(ChatThread, mapping.thread_id)
            if thread:
                thread.workspace_id = doc.workspace_id

    @staticmethod
    async def _build_folder_path(db, folder_id: Optional[uuid.UUID]) -> str:
        if folder_id is None:
            return "/"
        parts: list[str] = []
        current_id: Optional[uuid.UUID] = folder_id
        visited: set[uuid.UUID] = set()
        while current_id is not None and current_id not in visited:
            visited.add(current_id)
            current = await db.get(DocumentFolder, current_id)
            if not current:
                break
            parts.append(current.name)
            current_id = current.parent_id
        return "/".join(reversed(parts)) or "/"

    def _run(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("Esta herramienta solo soporta ejecución asíncrona.")
