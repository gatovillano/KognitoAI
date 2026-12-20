"""
Utilidades para resolver y crear rutas de carpetas de OnlyOffice.

Permite que las herramientas del agente acepten una ruta tipo "A/B/C"
y creen automáticamente las carpetas que no existan.
"""

from __future__ import annotations

import logging
import uuid
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import DocumentFolder

logger = logging.getLogger(__name__)


def normalize_folder_path(path: str) -> list[str]:
    """Normaliza una ruta de carpetas y la divide en segmentos."""
    if not path:
        return []
    # Soportar separadores Windows y Unix
    normalized = path.replace("\\", "/").strip()
    # Quitar slashes iniciales/finales repetidos
    parts = [p.strip() for p in normalized.split("/") if p.strip()]
    # Ignorar segmentos triviales
    cleaned: list[str] = []
    for part in parts:
        if part in (".", ".."):
            # No permitimos traversal; lo ignoramos de forma segura
            continue
        cleaned.append(part)
    return cleaned


async def resolve_or_create_folder_path(
    db: AsyncSession,
    *,
    account_id: uuid.UUID,
    folder_path: str,
    workspace_id: Optional[uuid.UUID] = None,
    parent_id: Optional[uuid.UUID] = None,
    create_missing: bool = True,
) -> Optional[uuid.UUID]:
    """
    Resuelve una ruta de carpetas, creando los segmentos que no existan.

    Args:
        db: Sesión de base de datos.
        account_id: Cuenta propietaria.
        folder_path: Ruta tipo "Proyectos/2026/Reportes".
        workspace_id: Workspace destino (opcional). Si no se da y hay parent_id,
            se hereda del padre.
        parent_id: Carpeta raíz desde la cual resolver (opcional).
        create_missing: Si es True, crea carpetas faltantes. Si es False, devuelve None
            cuando algún segmento no existe.

    Returns:
        UUID de la carpeta final, o None si la ruta está vacía o no se pudo resolver.
    """
    segments = normalize_folder_path(folder_path)
    if not segments:
        return parent_id

    current_parent_id = parent_id
    current_workspace_id = workspace_id

    # Si hay padre y no se especificó workspace, heredar del padre
    if current_parent_id and not current_workspace_id:
        parent_folder = await db.get(DocumentFolder, current_parent_id)
        if parent_folder:
            current_workspace_id = parent_folder.workspace_id

    for segment in segments:
        stmt = select(DocumentFolder).where(
            DocumentFolder.account_id == account_id,
            DocumentFolder.name == segment,
        )
        if current_parent_id:
            stmt = stmt.where(DocumentFolder.parent_id == current_parent_id)
        else:
            stmt = stmt.where(DocumentFolder.parent_id.is_(None))
            if current_workspace_id:
                stmt = stmt.where(DocumentFolder.workspace_id == current_workspace_id)

        result = await db.execute(stmt)
        folder = result.scalars().first()

        if not folder:
            if not create_missing:
                return None
            folder = DocumentFolder(
                account_id=account_id,
                workspace_id=current_workspace_id,
                parent_id=current_parent_id,
                name=segment,
            )
            db.add(folder)
            await db.flush()  # obtener id sin cerrar transacción
            logger.info(
                "Carpeta OnlyOffice creada automáticamente: '%s' (parent=%s, workspace=%s)",
                segment,
                current_parent_id,
                current_workspace_id,
            )

        # Heredar workspace del folder encontrado/creado si aún no lo tenemos
        if not current_workspace_id and folder.workspace_id:
            current_workspace_id = folder.workspace_id

        current_parent_id = folder.id

    return current_parent_id


def split_path_and_name(name: str) -> tuple[str, str]:
    """
    Si `name` contiene separadores de ruta, los separa en (folder_path, filename).

    Ejemplos:
        "report.docx" -> ("", "report.docx")
        "Reports/2026/report.docx" -> ("Reports/2026", "report.docx")
    """
    if not name:
        return "", name
    normalized = name.replace("\\", "/")
    if "/" not in normalized:
        return "", name.strip()
    parts = [p for p in normalized.split("/") if p.strip()]
    if not parts:
        return "", name
    if len(parts) == 1:
        return "", parts[0]
    return "/".join(parts[:-1]), parts[-1]
