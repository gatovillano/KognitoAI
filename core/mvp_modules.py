"""Guard de módulos MVP (beta cerrada) — sin fork.

Si un módulo está listado en ``MVP_DISABLED_MODULES`` (CSV, leído en cada
llamada para permitir cambios sin reiniciar en tests), sus rutas responden
403 ``MVP_MODULE_DISABLED``. Vacío = todos los módulos activos (dev local).

Módulos conocidos: ``forms``, ``galleries``, ``extensions_runtime``.
La postulación pública beta NO vive en ``api/forms.py`` (es
``src/app/api/contacto/route.ts`` -> tabla ``beta_leads``), por lo que este
guard no la afecta.
"""

import os
from typing import Callable

from fastapi import HTTPException, status

MVP_DISABLED_MODULES_ENV = "MVP_DISABLED_MODULES"


def get_mvp_disabled_modules() -> set[str]:
    raw = os.getenv(MVP_DISABLED_MODULES_ENV, "") or ""
    return {m.strip().lower() for m in raw.split(",") if m.strip()}


def is_mvp_module_disabled(module: str) -> bool:
    return module.strip().lower() in get_mvp_disabled_modules()


def require_mvp_module_enabled(module: str) -> Callable:
    """Factory de dependencia FastAPI: 403 si el módulo está deshabilitado en MVP."""

    async def _guard() -> None:
        if is_mvp_module_disabled(module):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "MVP_MODULE_DISABLED",
                    "message": "Este módulo está en preparación y no está disponible en la beta cerrada.",
                },
            )

    _guard.__name__ = f"require_mvp_module_enabled_{module}"
    return _guard
