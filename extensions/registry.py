"""Registro declarativo central de extensiones first-party de KognitoAI.

Cada extensión en ``extensions/<id>/`` declara un archivo ``manifest.py`` con
un objeto ``MANIFEST = ExtensionManifest(...)``. Este módulo descubre todos los
manifiestos automáticamente para:

- Exponer metadatos a ``api/extensions.py`` (``AVAILABLE_EXTENSIONS``,
  ``CORE_INTEGRATED_EXTENSIONS`` y provisión de tablas).
- Montar routers de FastAPI en ``api/main.py`` sin bloques repetidos.
- Registrar modelos SQLAlchemy en ``alembic/env.py`` para migraciones limpias.
"""

from __future__ import annotations

import importlib
import logging
import pkgutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

EXTENSIONS_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True)
class ExtensionManifest:
    id: str
    name: str
    category: str
    description: str
    icon: str
    href: Optional[str] = None
    aliases: Tuple[str, ...] = ()
    router_module: Optional[str] = None
    router_attr: str = "router"
    models_module: Optional[str] = None
    fallback_models_module: Optional[str] = None
    requires_db: bool = True
    requires_pip: bool = False
    core_integrated: bool = True
    mount_in_main: bool = True
    order: int = 100
    post_create_sql: Tuple[str, ...] = ()
    pre_create_sql: Tuple[str, ...] = ()
    extra_meta: Dict[str, Any] = field(default_factory=dict)

    def to_available_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "description": self.description,
            "icon": self.icon,
            "requires_db": self.requires_db,
        }
        if self.href:
            data["href"] = self.href
        if self.aliases:
            data["aliases"] = list(self.aliases)
        if not self.requires_db:
            data["requires_pip"] = self.requires_pip
        if self.extra_meta:
            data.update(self.extra_meta)
        return data


# Extensiones integradas en core o sin carpeta dedicada en extensions/
_BUILTIN_MANIFESTS: Tuple[ExtensionManifest, ...] = (
    ExtensionManifest(
        id="anthropological_research",
        name="Investigación Antropológica",
        category="Research / AI",
        description=(
            "Deep Researcher etnográfico con marco teórico, codificación cualitativa "
            "exhaustiva 1:N y grafo antropológico de conocimiento. Reemplaza KAI-Ethno."
        ),
        icon="FlaskConical",
        requires_db=False,
        requires_pip=False,
        core_integrated=True,
        mount_in_main=False,
        order=50,
    ),
    ExtensionManifest(
        id="growth",
        name="KogniGrowth",
        category="Growth / AI",
        description=(
            "Suite de 6 agentes IA para Investigación de Mercado, Copywriting, Outreach, "
            "Lanzamiento, Finanzas y Customer Success."
        ),
        icon="TrendingUp",
        href="/growth",
        router_module="extensions.growth.backend.router",
        models_module="extensions.growth.backend.models",
        requires_db=True,
        core_integrated=False,
        mount_in_main=True,
        order=60,
    ),
)

_CACHED_MANIFESTS: Optional[Tuple[ExtensionManifest, ...]] = None


def discover_manifests(*, refresh: bool = False) -> Tuple[ExtensionManifest, ...]:
    """Descubre todos los manifiestos de extensiones (carpeta + built-in), ordenados."""
    global _CACHED_MANIFESTS
    if _CACHED_MANIFESTS is not None and not refresh:
        return _CACHED_MANIFESTS

    by_id: Dict[str, ExtensionManifest] = {m.id: m for m in _BUILTIN_MANIFESTS}

    if EXTENSIONS_DIR.is_dir():
        for child in sorted(EXTENSIONS_DIR.iterdir(), key=lambda p: p.name):
            if not child.is_dir() or child.name.startswith((".", "_")):
                continue
            pkg_name = child.name
            manifest_path = child / "manifest.py"
            if not manifest_path.is_file():
                continue
            try:
                mod = importlib.import_module(f"extensions.{pkg_name}.manifest")
                manifest = getattr(mod, "MANIFEST", None)
                if isinstance(manifest, ExtensionManifest):
                    by_id[manifest.id] = manifest
                else:
                    logger.warning(
                        f"[extensions.registry] {pkg_name}/manifest.py no define MANIFEST válido"
                    )
            except Exception as exc:
                logger.warning(
                    f"[extensions.registry] No se pudo cargar manifiesto de '{pkg_name}': {exc}"
                )

    ordered = tuple(sorted(by_id.values(), key=lambda m: (m.order, m.id)))
    _CACHED_MANIFESTS = ordered
    return ordered


def get_manifest(ext_id: str) -> Optional[ExtensionManifest]:
    for m in discover_manifests():
        if m.id == ext_id or ext_id in m.aliases:
            return m
    return None


def get_available_extensions() -> List[Dict[str, Any]]:
    return [m.to_available_dict() for m in discover_manifests()]


def get_core_integrated_extension_ids() -> Set[str]:
    return {m.id for m in discover_manifests() if m.core_integrated}


def iter_extension_routers() -> Iterator[Tuple[ExtensionManifest, Any]]:
    """Itera sobre ``(manifest, router)`` de todas las extensiones con ``mount_in_main=True``."""
    for manifest in discover_manifests():
        if not manifest.mount_in_main or not manifest.router_module:
            continue
        try:
            mod = importlib.import_module(manifest.router_module)
            router = getattr(mod, manifest.router_attr, None)
            if router is not None:
                yield manifest, router
        except Exception as exc:
            logger.warning(
                f"[extensions.registry] No se pudo cargar el router de '{manifest.id}': {exc}"
            )


def load_extension_models(manifest: ExtensionManifest) -> bool:
    """Importa el módulo de modelos SQLAlchemy de una extensión para registrar sus tablas."""
    candidates = [m for m in (manifest.models_module, manifest.fallback_models_module) if m]
    for mod_path in candidates:
        try:
            importlib.import_module(mod_path)
            return True
        except ImportError:
            continue
        except Exception as exc:
            logger.warning(
                f"[extensions.registry] Error importando modelos de '{manifest.id}' ({mod_path}): {exc}"
            )
            return False
    if candidates:
        logger.warning(
            f"[extensions.registry] No se pudo importar el modelo de '{manifest.id}'"
        )
    return False


def load_all_extension_models() -> List[str]:
    """Importa los modelos de todas las extensiones registradas (usado por Alembic)."""
    loaded: List[str] = []
    for manifest in discover_manifests():
        if manifest.models_module or manifest.fallback_models_module:
            if load_extension_models(manifest):
                loaded.append(manifest.id)
    return loaded
