"""Actualizador automático de complementos (extensiones) y sus instaladores para KognitoAI.

Detecta cambios en el código de las extensiones instaladas (tanto en repositorios
fuente externos como `../kognito-boardroom` como en `extensions/<ext_id>/`),
sincroniza automáticamente backend, frontend e instaladores (`install.py` / `install.sh`),
y registra eventos de actualización para notificar a los usuarios en la interfaz.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import shutil
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.mvp_modules import is_mvp_module_disabled

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
EXTENSIONS_DIR = PROJECT_ROOT / "extensions"
STATE_FILE = EXTENSIONS_DIR / ".updater_state.json"
STORAGE_STATE_FILE = PROJECT_ROOT / "storage" / "extension_updater_state.json"
TMP_STATE_FILE = Path(tempfile.gettempdir()) / "kognito_extension_updater_state.json"

DEFAULT_INTERVAL_SECONDS = 60
MAX_STORED_EVENTS = 30

# Mapeo por defecto de extensiones con repositorio fuente hermano (opcional).
# Puede sobreescribirse o ampliarse con la variable de entorno KOGNITO_EXTENSION_SOURCES_JSON:
#   {"kogniboard": "/ruta/a/kognito-boardroom"}
DEFAULT_EXTERNAL_SOURCES: Dict[str, Dict[str, Any]] = {
    "kogniboard": {
        "name": "KogniBoard",
        "source_candidates": [
            PROJECT_ROOT.parent / "kognito-boardroom",
        ],
        "frontend_components_dir": PROJECT_ROOT / "src" / "components" / "kogniboard",
        "frontend_page_dst": PROJECT_ROOT / "src" / "app" / "(dashboard)" / "boardroom" / "page.tsx",
    },
}

EXTENSION_DISPLAY_NAMES: Dict[str, str] = {
    "gallery_selection_panel": "KogniPhotos",
    "jitsi_meet": "Jitsi Meet",
    "fediverso": "Fediverso",
    "kognito_chat": "KognitoChat",
    "anthropological_research": "Investigación Antropológica",
    "growth": "KogniGrowth",
    "kogniboard": "KogniBoard",
    "kai_ethno": "KAI-Ethno",
}

_updater_task: Optional[asyncio.Task] = None
_check_lock = asyncio.Lock()
_last_check_at: Optional[str] = None
_active_state_file: Optional[Path] = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_custom_sources() -> Dict[str, Path]:
    raw = (os.getenv("KOGNITO_EXTENSION_SOURCES_JSON") or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return {
                str(k): Path(os.path.expanduser(str(v))).resolve()
                for k, v in parsed.items()
                if v
            }
    except Exception as exc:
        logger.warning("KOGNITO_EXTENSION_SOURCES_JSON inválido: %s", exc)
    return {}


def _resolve_external_source(ext_id: str) -> Optional[Path]:
    custom = _load_custom_sources()
    if ext_id in custom and custom[ext_id].is_dir():
        return custom[ext_id]
    cfg = DEFAULT_EXTERNAL_SOURCES.get(ext_id)
    if not cfg:
        return None
    for candidate in cfg.get("source_candidates", []):
        p = Path(candidate).resolve()
        if p.is_dir() and p != (EXTENSIONS_DIR / ext_id).resolve():
            return p
    return None


def _collect_extension_files(base_dir: Path) -> Dict[str, Path]:
    """Devuelve un mapa relativo -> Path de los archivos relevantes de una extensión."""
    files: Dict[str, Path] = {}
    if not base_dir.is_dir():
        return files

    # Instaladores en la raíz de la extensión
    for installer_name in ("install.py", "install.sh", "manifest.json"):
        p = base_dir / installer_name
        if p.is_file():
            files[installer_name] = p

    # Backend (.py sin .bak)
    backend_dir = base_dir / "backend"
    if backend_dir.is_dir():
        for p in sorted(backend_dir.rglob("*.py")):
            if "__pycache__" in p.parts or ".bak" in p.name:
                continue
            rel = p.relative_to(base_dir).as_posix()
            files[rel] = p

    # Frontend (.ts, .tsx, .css sin .bak)
    frontend_dir = base_dir / "frontend"
    if frontend_dir.is_dir():
        for p in sorted(frontend_dir.rglob("*")):
            if not p.is_file() or ".bak" in p.name or "node_modules" in p.parts:
                continue
            if p.suffix in (".ts", ".tsx", ".css"):
                rel = p.relative_to(base_dir).as_posix()
                files[rel] = p

    return files


def _fingerprint_files(files: Dict[str, Path]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for rel, path in sorted(files.items()):
        try:
            out[rel] = _sha256_file(path)
        except OSError:
            continue
    return out


def _candidate_state_files() -> List[Path]:
    """Devuelve las rutas candidatas para persistir el estado (con fallback si extensions/ es :ro)."""
    env_override = (os.getenv("EXTENSION_UPDATER_STATE_FILE") or "").strip()
    if env_override:
        return [Path(os.path.expanduser(env_override))]
    candidates: List[Path] = []
    if _active_state_file is not None:
        candidates.append(_active_state_file)
    for path in (STATE_FILE, STORAGE_STATE_FILE, TMP_STATE_FILE):
        if path not in candidates:
            candidates.append(path)
    return candidates


def _load_state() -> Dict[str, Any]:
    for state_path in _candidate_state_files():
        if not state_path.is_file():
            continue
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("extensions", {})
                data.setdefault("events", [])
                return data
        except Exception as exc:
            logger.warning("No se pudo leer estado del actualizador de extensiones (%s): %s", state_path, exc)
    return {"extensions": {}, "events": []}


def _save_state(state: Dict[str, Any]) -> None:
    global _active_state_file
    payload = json.dumps(state, ensure_ascii=False, indent=2)
    last_exc: Optional[Exception] = None
    for state_path in _candidate_state_files():
        try:
            state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = state_path.with_suffix(".json.tmp")
            tmp.write_text(payload, encoding="utf-8")
            tmp.replace(state_path)
            if _active_state_file != state_path:
                if state_path != STATE_FILE:
                    logger.info(
                        "[ExtensionUpdater] Usando ruta alternativa escribible para el estado: %s",
                        state_path,
                    )
                _active_state_file = state_path
            return
        except OSError as exc:
            last_exc = exc
            logger.debug(
                "[ExtensionUpdater] No se pudo escribir estado en %s (%s); probando fallback.",
                state_path,
                exc,
            )
        except Exception as exc:
            last_exc = exc
            break
    if last_exc is not None:
        logger.warning("No se pudo guardar estado del actualizador de extensiones: %s", last_exc)


def _sync_external_to_target(
    ext_id: str,
    src_dir: Path,
    changed_rels: List[str],
    all_files: Dict[str, Path],
) -> List[str]:
    """Copia archivos cambiados desde el repo fuente externo hacia KognitoAI-beta."""
    copied: List[str] = []
    ext_dst = EXTENSIONS_DIR / ext_id
    ext_dst.mkdir(parents=True, exist_ok=True)

    ext_init = ext_dst / "__init__.py"
    if not ext_init.exists():
        ext_init.write_text("", encoding="utf-8")

    cfg = DEFAULT_EXTERNAL_SOURCES.get(ext_id, {})
    frontend_components_dir: Optional[Path] = cfg.get("frontend_components_dir")
    frontend_page_dst: Optional[Path] = cfg.get("frontend_page_dst")

    for rel in changed_rels:
        src_file = all_files.get(rel)
        if not src_file or not src_file.is_file():
            continue

        if rel in ("install.py", "install.sh", "manifest.json"):
            dst = ext_dst / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst)
            copied.append(rel)
        elif rel.startswith("backend/"):
            dst = ext_dst / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst)
            copied.append(rel)
        elif rel.startswith("frontend/"):
            fname = Path(rel).name
            if fname == "page.tsx" and frontend_page_dst is not None:
                frontend_page_dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, frontend_page_dst)
                copied.append(rel)
            elif frontend_components_dir is not None:
                frontend_components_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, frontend_components_dir / fname)
                copied.append(rel)
            else:
                dst = ext_dst / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, dst)
                copied.append(rel)

    return copied


def _discover_installed_extension_dirs() -> List[str]:
    found: List[str] = []
    if EXTENSIONS_DIR.is_dir():
        for child in sorted(EXTENSIONS_DIR.iterdir()):
            if child.is_dir() and not child.name.startswith((".", "_")):
                found.append(child.name)
    for ext_id in DEFAULT_EXTERNAL_SOURCES:
        if ext_id not in found and _resolve_external_source(ext_id) is not None:
            found.append(ext_id)
    return found


def _diff_fingerprints(prev: Dict[str, str], curr: Dict[str, str]) -> List[str]:
    changed: List[str] = []
    for rel, digest in curr.items():
        if prev.get(rel) != digest:
            changed.append(rel)
    return sorted(changed)


def check_and_apply_extension_updates(*, silent_initial: bool = True) -> Dict[str, Any]:
    """Escanea extensiones, aplica actualizaciones automáticas y registra notificaciones.

    Si es la primera vez que se registra una extensión (`prev` vacío) y `silent_initial=True`,
    guarda la línea base sin emitir notificación ruidosa (pero si hay repo externo con
    archivos distintos a los instalados en `extensions/<ext_id>`, sí sincroniza y notifica).
    """
    global _last_check_at
    state = _load_state()
    ext_states: Dict[str, Any] = state.setdefault("extensions", {})
    events: List[Dict[str, Any]] = state.setdefault("events", [])
    new_events: List[Dict[str, Any]] = []

    for ext_id in _discover_installed_extension_dirs():
        ext_name = EXTENSION_DISPLAY_NAMES.get(ext_id, ext_id)
        external_src = _resolve_external_source(ext_id)
        local_dir = EXTENSIONS_DIR / ext_id

        if external_src is not None:
            source_mode = "external_repo"
            source_dir = external_src
            src_files = _collect_extension_files(source_dir)
            curr_fp = _fingerprint_files(src_files)

            prev_entry = ext_states.get(ext_id) or {}
            prev_fp: Dict[str, str] = prev_entry.get("files") or {}

            # Si es primera vez, comparar contra lo instalado localmente para detectar drift real
            if not prev_fp:
                local_files = _collect_extension_files(local_dir)
                local_fp = _fingerprint_files(local_files)
                changed = _diff_fingerprints(local_fp, curr_fp)
                if not changed and silent_initial:
                    ext_states[ext_id] = {
                        "name": ext_name,
                        "source_mode": source_mode,
                        "source_path": str(source_dir),
                        "files": curr_fp,
                        "last_synced_at": _now_iso(),
                    }
                    continue
            else:
                changed = _diff_fingerprints(prev_fp, curr_fp)

            if changed:
                copied = _sync_external_to_target(ext_id, source_dir, changed, src_files)
                installer_updated = any(r in ("install.py", "install.sh") for r in copied)
                backend_updated = any(r.startswith("backend/") for r in copied)
                frontend_updated = any(r.startswith("frontend/") for r in copied)
                event = {
                    "id": str(uuid.uuid4()),
                    "extension_id": ext_id,
                    "extension_name": ext_name,
                    "updated_at": _now_iso(),
                    "changed_files": copied,
                    "changed_count": len(copied),
                    "installer_updated": installer_updated,
                    "backend_updated": backend_updated,
                    "frontend_updated": frontend_updated,
                    "requires_restart": backend_updated,
                    "source_mode": source_mode,
                    "summary": (
                        f"{ext_name} actualizado automáticamente "
                        f"({len(copied)} archivo(s)"
                        + (", incluye instalador" if installer_updated else "")
                        + ")."
                    ),
                }
                events.insert(0, event)
                new_events.append(event)
                logger.info("[ExtensionUpdater] %s", event["summary"])

            ext_states[ext_id] = {
                "name": ext_name,
                "source_mode": source_mode,
                "source_path": str(source_dir),
                "files": curr_fp,
                "last_synced_at": _now_iso(),
            }
        else:
            source_mode = "local_extension"
            local_files = _collect_extension_files(local_dir)
            curr_fp = _fingerprint_files(local_files)
            prev_entry = ext_states.get(ext_id) or {}
            prev_fp = prev_entry.get("files") or {}

            if not prev_fp and silent_initial:
                ext_states[ext_id] = {
                    "name": ext_name,
                    "source_mode": source_mode,
                    "source_path": str(local_dir),
                    "files": curr_fp,
                    "last_synced_at": _now_iso(),
                }
                continue

            changed = _diff_fingerprints(prev_fp, curr_fp)
            if changed:
                installer_updated = any(r in ("install.py", "install.sh") for r in changed)
                backend_updated = any(r.startswith("backend/") for r in changed)
                frontend_updated = any(r.startswith("frontend/") for r in changed)
                event = {
                    "id": str(uuid.uuid4()),
                    "extension_id": ext_id,
                    "extension_name": ext_name,
                    "updated_at": _now_iso(),
                    "changed_files": changed,
                    "changed_count": len(changed),
                    "installer_updated": installer_updated,
                    "backend_updated": backend_updated,
                    "frontend_updated": frontend_updated,
                    "requires_restart": backend_updated,
                    "source_mode": source_mode,
                    "summary": (
                        f"Se detectaron cambios en {ext_name} "
                        f"({len(changed)} archivo(s)"
                        + (", incluye instalador" if installer_updated else "")
                        + ")."
                    ),
                }
                events.insert(0, event)
                new_events.append(event)
                logger.info("[ExtensionUpdater] %s", event["summary"])

            ext_states[ext_id] = {
                "name": ext_name,
                "source_mode": source_mode,
                "source_path": str(local_dir),
                "files": curr_fp,
                "last_synced_at": _now_iso(),
            }

    state["events"] = events[:MAX_STORED_EVENTS]
    _last_check_at = _now_iso()
    state["last_check_at"] = _last_check_at
    _save_state(state)

    return {
        "checked_at": _last_check_at,
        "new_updates": new_events,
        "recent_updates": state["events"],
        "tracked_extensions": [
            {
                "extension_id": eid,
                "name": info.get("name", eid),
                "source_mode": info.get("source_mode"),
                "file_count": len(info.get("files") or {}),
                "last_synced_at": info.get("last_synced_at"),
            }
            for eid, info in sorted(ext_states.items())
        ],
    }


async def run_extension_update_check(*, silent_initial: bool = True) -> Dict[str, Any]:
    """Versión async segura con lock y ejecución en hilo para no bloquear el event loop."""
    async with _check_lock:
        return await asyncio.to_thread(
            check_and_apply_extension_updates,
            silent_initial=silent_initial,
        )


def get_extension_update_status(
    installed_extension_ids: Optional[List[str]] = None,
    *,
    is_admin: bool = False,
) -> Dict[str, Any]:
    """Devuelve el estado actual de actualizaciones y notificaciones para el usuario."""
    state = _load_state()
    events: List[Dict[str, Any]] = state.get("events") or []
    if not is_admin and installed_extension_ids is not None:
        allowed = set(installed_extension_ids)
        events = [ev for ev in events if ev.get("extension_id") in allowed]

    ext_states: Dict[str, Any] = state.get("extensions") or {}
    return {
        "last_check_at": _last_check_at or state.get("last_check_at"),
        "updates": events[:15],
        "tracked_extensions": [
            {
                "extension_id": eid,
                "name": info.get("name", eid),
                "source_mode": info.get("source_mode"),
                "file_count": len(info.get("files") or {}),
                "last_synced_at": info.get("last_synced_at"),
            }
            for eid, info in sorted(ext_states.items())
        ],
    }


async def _auto_update_loop(interval_seconds: int) -> None:
    logger.info(
        "[ExtensionUpdater] Auto-actualizador de complementos iniciado (cada %ss).",
        interval_seconds,
    )
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            await run_extension_update_check(silent_initial=True)
        except asyncio.CancelledError:
            break
        except Exception as exc:
            logger.warning("[ExtensionUpdater] Error en ciclo automático: %s", exc)


async def start_extension_auto_updater() -> None:
    """Ejecuta un chequeo inicial al arrancar y lanza el bucle periódico en segundo plano."""
    global _updater_task
    if is_mvp_module_disabled("extensions_runtime"):
        logger.info(
            "[ExtensionUpdater] Deshabilitado porque 'extensions_runtime' está en MVP_DISABLED_MODULES."
        )
        return
    try:
        interval = int(
            os.getenv("EXTENSION_AUTO_UPDATE_INTERVAL_SECONDS", str(DEFAULT_INTERVAL_SECONDS))
        )
    except ValueError:
        interval = DEFAULT_INTERVAL_SECONDS

    if interval <= 0:
        logger.info("[ExtensionUpdater] Deshabilitado por EXTENSION_AUTO_UPDATE_INTERVAL_SECONDS=0.")
        return

    try:
        await run_extension_update_check(silent_initial=True)
    except Exception as exc:
        logger.warning("[ExtensionUpdater] Error en chequeo inicial: %s", exc)

    if _updater_task is None or _updater_task.done():
        _updater_task = asyncio.create_task(_auto_update_loop(interval))


async def stop_extension_auto_updater() -> None:
    """Detiene el bucle de auto-actualización en shutdown."""
    global _updater_task
    if _updater_task is not None and not _updater_task.done():
        _updater_task.cancel()
        try:
            await _updater_task
        except asyncio.CancelledError:
            pass
    _updater_task = None
