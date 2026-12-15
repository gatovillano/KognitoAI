import json
import logging
import os
import sys
import uuid
import subprocess
from typing import List, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import text, select
from sqlalchemy.ext.asyncio import AsyncSession
from core.dependencies import get_db_session
from utils.security import get_current_account_id
from core.database import Base, Account, SystemSettings, engine
from core.mvp_modules import require_mvp_module_enabled, is_mvp_module_disabled

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/extensions", tags=["extensions"])

GLOBAL_EXTENSIONS_KEY = "global_installed_extensions"
CORE_INTEGRATED_EXTENSIONS = {"anthropological_research"}


async def get_global_installed_extensions(db: AsyncSession) -> List[str]:
    """Devuelve las extensiones instaladas globalmente por un administrador."""
    try:
        result = await db.execute(
            select(SystemSettings).where(SystemSettings.key == GLOBAL_EXTENSIONS_KEY)
        )
        row = result.scalar_one_or_none()
        if row and row.value:
            parsed = json.loads(row.value)
            if isinstance(parsed, list):
                return [str(x) for x in parsed]
    except Exception as e:
        logger.warning(f"Error leyendo {GLOBAL_EXTENSIONS_KEY}: {e}")
    return []


async def set_global_installed_extensions(db: AsyncSession, ext_ids: List[str]) -> None:
    """Guarda la lista de extensiones instaladas globalmente."""
    unique_ids = list(dict.fromkeys(ext_ids))
    serialized = json.dumps(unique_ids)
    result = await db.execute(
        select(SystemSettings).where(SystemSettings.key == GLOBAL_EXTENSIONS_KEY)
    )
    row = result.scalar_one_or_none()
    if row:
        row.value = serialized
    else:
        db.add(SystemSettings(key=GLOBAL_EXTENSIONS_KEY, value=serialized))


async def require_authenticated_account(
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
) -> Account:
    """Guard de autenticación para activación/desactivación personal de extensiones."""
    account = await db.get(Account, uuid.UUID(account_id))
    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Cuenta no encontrada.",
        )
    return account


def require_admin_for_extensions(
    account: Account,
    *,
    require_runtime_flag: bool = True,
) -> Account:
    """Guard de administración (+ flag de runtime) para provisión global de extensiones."""
    if not account or not bool(getattr(account, "is_admin", False)):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo administradores pueden provisionar o gestionar extensiones globales.",
        )
    if require_runtime_flag and os.getenv("ALLOW_RUNTIME_EXTENSION_INSTALL", "false").lower() not in {
        "1",
        "true",
        "yes",
        "on",
    }:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="La instalación de extensiones en caliente está deshabilitada.",
        )
    return account


# Lista estática de extensiones disponibles con sus metadatos
AVAILABLE_EXTENSIONS = [
    {
        "id": "gallery_selection_panel",
        "name": "KogniPhotos",
        "category": "UI / Media",
        "description": "Panel de selección colaborativa de fotos al estilo Google Photos.",
        "icon": "ImageIcon",
        "requires_db": True,
    },
    {
        "id": "jitsi_meet",
        "name": "Jitsi Meet",
        "category": "Integration",
        "description": "Videoconferencias integradas, gestión de salas y enlaces de reunión.",
        "icon": "Video",
        "requires_db": True,
    },
    {
        "id": "fediverso",
        "name": "Fediverso",
        "category": "Social / AI",
        "description": "Cliente Mastodon y Fediverse con asistente de IA para redacción y lectura de feeds.",
        "icon": "Globe",
        "requires_db": True,
    },
    {
        "id": "kognito_chat",
        "name": "KognitoChat",
        "category": "Communication / AI",
        "description": "Chat multiusuario en tiempo real entre miembros de la instancia con asistencia del agente @KAI.",
        "icon": "MessageSquare",
        "requires_db": True,
    },
    {
        "id": "anthropological_research",
        "name": "Investigación Antropológica",
        "category": "Research / AI",
        "description": "Deep Researcher etnográfico con marco teórico, codificación cualitativa exhaustiva 1:N y grafo antropológico de conocimiento. Reemplaza KAI-Ethno.",
        "icon": "FlaskConical",
        "requires_db": False,
        "requires_pip": False,
    },
    {
        "id": "growth",
        "name": "KogniGrowth",
        "category": "Growth / AI",
        "description": "Suite de 6 agentes IA para Investigación de Mercado, Copywriting, Outreach, Lanzamiento, Finanzas y Customer Success.",
        "icon": "TrendingUp",
        "requires_db": True,
    },
    {
        "id": "kogniboard",
        "name": "KogniBoard",
        "category": "AI / Communication",
        "description": "Empresa de asistentes IA con roles ejecutivos, videollamada WebRTC full-duplex y actas/tareas automáticas.",
        "icon": "Building2",
        "requires_db": True,
    },
]


class ExtensionInstallRequest(BaseModel):
    extension_id: str


async def _provision_global_extension(ext_id: str, ext_meta: Dict[str, Any]) -> None:
    """Ejecuta efectos globales de provisión (DDL, imports de modelos, scripts install.py).

    Solo puede invocarse desde la rama de administrador con ALLOW_RUNTIME_EXTENSION_INSTALL activo.
    """
    if ext_id == "gallery_selection_panel":
        try:
            import extensions.gallery_selection_panel.backend.models  # noqa: F401
        except ImportError:
            try:
                import api.gallery_selection_panel.models  # noqa: F401
            except ImportError:
                logger.warning("No se pudo importar el modelo de gallery_selection_panel")

        async with engine.begin() as conn:
            try:
                await conn.execute(text("ALTER TABLE albums ADD COLUMN IF NOT EXISTS workspace_id UUID;"))
            except Exception as db_err:
                logger.warning(f"Error al alterar tabla albums: {db_err}")
            await conn.run_sync(Base.metadata.create_all)

    elif ext_id == "jitsi_meet":
        try:
            import extensions.jitsi_meet.backend.models  # noqa: F401
        except ImportError:
            logger.warning("No se pudo importar el modelo de jitsi_meet")

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            try:
                await conn.execute(text("ALTER TABLE jitsi_rooms ALTER COLUMN album_id DROP NOT NULL;"))
            except Exception as db_err:
                logger.warning(f"Error al alterar tabla jitsi_rooms: {db_err}")

    elif ext_id == "fediverso":
        try:
            import extensions.fediverso.backend.models  # noqa: F401
        except ImportError:
            logger.warning("No se pudo importar el modelo de fediverso")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    elif ext_id == "kognito_chat":
        try:
            import extensions.kognito_chat.backend.models  # noqa: F401
        except ImportError:
            logger.warning("No se pudo importar el modelo de kognito_chat")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        api_dir = os.path.dirname(os.path.abspath(__file__))
        project_root = os.path.dirname(api_dir)
        install_script = os.path.join(project_root, "extensions", "kognito_chat", "install.py")
        python_bin = (
            sys.executable
            if (sys.executable and os.path.exists(sys.executable))
            else os.path.join(project_root, "venv_host", "bin", "python")
        )
        if os.path.exists(install_script):
            try:
                subprocess.Popen(
                    [python_bin, install_script],
                    cwd=project_root,
                    stdout=open(os.path.join(project_root, "logs", "kognito_chat_install.log"), "a"),
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
                logger.info("KognitoChat install.py lanzado en segundo plano")
            except Exception as install_err:
                logger.warning(f"No se pudo ejecutar install.py de KognitoChat: {install_err}")

    elif ext_id == "anthropological_research":
        logger.info("Activando extensión Investigación Antropológica (ya integrada en el core)")

    elif ext_id == "growth":
        try:
            import extensions.growth.backend.models  # noqa: F401
        except ImportError:
            logger.warning("No se pudo importar el modelo de growth")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        api_dir = os.path.dirname(os.path.abspath(__file__))
        project_root = os.path.dirname(api_dir)
        install_script = os.path.join(project_root, "extensions", "growth", "install.py")
        python_bin = (
            sys.executable
            if (sys.executable and os.path.exists(sys.executable))
            else os.path.join(project_root, "venv_host", "bin", "python")
        )
        if os.path.exists(install_script):
            try:
                subprocess.Popen(
                    [python_bin, install_script],
                    cwd=project_root,
                    stdout=open(os.path.join(project_root, "logs", "growth_install.log"), "a"),
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
                logger.info("KogniGrowth install.py lanzado en segundo plano")
            except Exception as install_err:
                logger.warning(f"No se pudo ejecutar install.py de KogniGrowth: {install_err}")

    elif ext_id == "kogniboard":
        try:
            import extensions.kogniboard.backend.models  # noqa: F401
        except ImportError:
            logger.warning("No se pudo importar el modelo de kogniboard")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)


@router.get("/available", summary="Listar extensiones disponibles y su estado")
async def list_available_extensions(
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    if is_mvp_module_disabled("extensions_runtime"):
        return {"extensions": []}
    try:
        account = await db.get(Account, uuid.UUID(account_id))
        if not account:
            raise HTTPException(status_code=404, detail="Cuenta no encontrada")

        personal_installed = list(account.installed_extensions or [])
        global_installed = await get_global_installed_extensions(db)
        effective_installed = list(dict.fromkeys(global_installed + personal_installed))
        is_admin = bool(getattr(account, "is_admin", False))

        result = []
        for ext in AVAILABLE_EXTENSIONS:
            ext_id = ext["id"]
            is_global = ext_id in global_installed
            is_personal = ext_id in personal_installed
            is_installed = ext_id in effective_installed
            if is_global:
                provisioning = "global"
            elif ext_id in CORE_INTEGRATED_EXTENSIONS:
                provisioning = "core_integrated"
            else:
                provisioning = "not_provisioned"
            can_activate_personal = bool(is_global or ext_id in CORE_INTEGRATED_EXTENSIONS)
            result.append({
                **ext,
                "is_installed": is_installed,
                "is_active": is_installed,
                "is_global": is_global,
                "is_personal": is_personal,
                "can_uninstall": is_admin if is_global else is_personal,
                "provisioning": provisioning,
                "can_activate_personal": can_activate_personal,
            })
        return {"extensions": result}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error listando extensiones: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/install", summary="Instalar una extensión (global si es admin, personal si es usuario común)")
async def install_extension(
    request: ExtensionInstallRequest,
    account: Account = Depends(require_authenticated_account),
    db: AsyncSession = Depends(get_db_session),
    _mvp_guard: None = Depends(require_mvp_module_enabled("extensions_runtime")),
):
    ext_id = request.extension_id
    ext_meta = next((ext for ext in AVAILABLE_EXTENSIONS if ext["id"] == ext_id), None)
    if not ext_meta:
        raise HTTPException(status_code=404, detail="Extensión no encontrada en la tienda")

    is_admin = bool(getattr(account, "is_admin", False))
    installed = list(account.installed_extensions or [])
    global_installed = await get_global_installed_extensions(db)

    # Rama personal (usuario no administrador): cero DDL, cero subprocess
    if not is_admin:
        if ext_id not in global_installed and ext_id not in CORE_INTEGRATED_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"La extensión '{ext_meta['name']}' aún no está provisionada en esta instancia "
                    "y debe instalarla un administrador."
                ),
            )
        if ext_id not in installed:
            installed.append(ext_id)
            account.installed_extensions = installed
            db.add(account)
            await db.commit()
            await db.refresh(account)

        effective_installed = list(dict.fromkeys(global_installed + list(account.installed_extensions or [])))
        return {
            "status": "success",
            "message": f"Extensión '{ext_meta['name']}' activada correctamente para tu cuenta.",
            "installed_extensions": effective_installed,
            "scope": "personal",
        }

    # Rama global (administrador): exige flag ALLOW_RUNTIME_EXTENSION_INSTALL=true
    require_admin_for_extensions(account, require_runtime_flag=True)

    if ext_id in global_installed:
        effective_installed = list(dict.fromkeys(global_installed + installed))
        return {
            "status": "success",
            "message": f"La extensión '{ext_meta['name']}' ya está instalada globalmente.",
            "installed_extensions": effective_installed,
            "scope": "global",
        }

    try:
        await _provision_global_extension(ext_id, ext_meta)

        if ext_id not in installed:
            installed.append(ext_id)
            account.installed_extensions = installed
            db.add(account)

        global_installed.append(ext_id)
        await set_global_installed_extensions(db, global_installed)

        await db.commit()
        await db.refresh(account)

        effective_installed = list(dict.fromkeys(global_installed + list(account.installed_extensions or [])))
        return {
            "status": "success",
            "message": f"Extensión '{ext_meta['name']}' instalada globalmente para todos los usuarios.",
            "installed_extensions": effective_installed,
            "scope": "global",
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error instalando extensión {ext_id}: {e}", exc_info=True)
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"Error durante la instalación: {str(e)}")


@router.post("/uninstall", summary="Desinstalar una extensión")
async def uninstall_extension(
    request: ExtensionInstallRequest,
    account: Account = Depends(require_authenticated_account),
    db: AsyncSession = Depends(get_db_session),
    _mvp_guard: None = Depends(require_mvp_module_enabled("extensions_runtime")),
):
    ext_id = request.extension_id
    ext_meta = next((ext for ext in AVAILABLE_EXTENSIONS if ext["id"] == ext_id), None)
    if not ext_meta:
        raise HTTPException(status_code=404, detail="Extensión no encontrada")

    is_admin = bool(getattr(account, "is_admin", False))
    installed = list(account.installed_extensions or [])
    global_installed = await get_global_installed_extensions(db)

    if not is_admin:
        if ext_id in global_installed and ext_id not in installed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Esta extensión fue instalada globalmente por un administrador y no puede ser desinstalada por una cuenta común.",
            )
        if ext_id not in installed:
            return {
                "status": "success",
                "message": f"La extensión '{ext_meta['name']}' no estaba instalada.",
                "installed_extensions": list(dict.fromkeys(global_installed + installed)),
            }
        try:
            installed.remove(ext_id)
            account.installed_extensions = installed
            db.add(account)
            await db.commit()
            await db.refresh(account)
            effective_installed = list(dict.fromkeys(global_installed + list(account.installed_extensions or [])))
            return {
                "status": "success",
                "message": f"Extensión '{ext_meta['name']}' desinstalada correctamente.",
                "installed_extensions": effective_installed,
            }
        except Exception as e:
            logger.error(f"Error desinstalando extensión {ext_id}: {e}", exc_info=True)
            await db.rollback()
            raise HTTPException(status_code=500, detail=str(e))

    # Rama administrador: puede quitar global y personal sin DDL ni subprocess
    require_admin_for_extensions(account, require_runtime_flag=False)

    if ext_id not in installed and ext_id not in global_installed:
        return {
            "status": "success",
            "message": f"La extensión '{ext_meta['name']}' no estaba instalada.",
            "installed_extensions": list(dict.fromkeys(global_installed + installed)),
        }

    try:
        if ext_id in installed:
            installed.remove(ext_id)
            account.installed_extensions = installed
            db.add(account)

        if ext_id in global_installed:
            global_installed.remove(ext_id)
            await set_global_installed_extensions(db, global_installed)

        await db.commit()
        await db.refresh(account)

        effective_installed = list(dict.fromkeys(global_installed + list(account.installed_extensions or [])))
        return {
            "status": "success",
            "message": f"Extensión '{ext_meta['name']}' desinstalada correctamente.",
            "installed_extensions": effective_installed,
        }
    except Exception as e:
        logger.error(f"Error desinstalando extensión {ext_id}: {e}", exc_info=True)
        await db.rollback()
        raise HTTPException(status_code=500, detail=str(e))
