"""Contratos de seguridad para el candado 2 (admin-only + aislamiento de workspaces).

Estos tests no necesitan base de datos: inspeccionan el código fuente de los
módulos críticos y ejercitan el helper de permisos con un doble de prueba.
Si alguien elimina un guard o reintroduce el UUID compartido, el test falla.
"""

import asyncio
import inspect
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from core.dependencies import check_workspace_permission
import api.forms as forms_module
import api.extensions as extensions_module
import api.knowledge_graph as kg_module


class _FakeResult:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value


class _FakeDB:
    def __init__(self, permission):
        self.permission = permission

    async def execute(self, _stmt):
        return _FakeResult(self.permission)


def _endpoint_source(module, name):
    return inspect.getsource(getattr(module, name))


# ---------------------------------------------------------------------------
# 1. Aislamiento de workspaces: el helper debe negar a no-miembros
# ---------------------------------------------------------------------------
def test_workspace_permission_denies_when_no_permission_row():
    db = _FakeDB(None)
    with pytest.raises(HTTPException) as exc:
        asyncio.run(check_workspace_permission(db, "ws-1", "acc-1", ["owner", "editor", "viewer"]))
    assert exc.value.status_code == 403


def test_workspace_permission_denies_insufficient_role():
    db = _FakeDB(SimpleNamespace(role="viewer"))
    with pytest.raises(HTTPException) as exc:
        asyncio.run(check_workspace_permission(db, "ws-1", "acc-1", ["owner", "editor"]))
    assert exc.value.status_code == 403


def test_workspace_permission_allows_valid_role():
    db = _FakeDB(SimpleNamespace(role="editor"))
    assert asyncio.run(check_workspace_permission(db, "ws-1", "acc-1", ["owner", "editor", "viewer"])) is True


# ---------------------------------------------------------------------------
# 2. Formularios: vincular/desvincular/listar perfiles exige autenticación
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "endpoint",
    ["link_profile_to_form", "unlink_profile_from_form", "get_linked_profiles"],
)
def test_form_profile_endpoints_require_auth(endpoint):
    src = _endpoint_source(forms_module, endpoint)
    assert "get_current_active_account" in src, f"{endpoint} quedó sin autenticación"
    assert "current_user.id" in src, f"{endpoint} no valida propiedad del recurso"


# ---------------------------------------------------------------------------
# 3. Extensiones: instalar/desinstalar exige admin y flag de runtime
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("endpoint", ["install_extension", "uninstall_extension"])
def test_extension_mutations_require_admin(endpoint):
    src = _endpoint_source(extensions_module, endpoint)
    assert "require_admin_for_extensions" in src, f"{endpoint} quedó sin guard de admin"


def test_extension_admin_guard_checks_runtime_flag_and_admin():
    src = _endpoint_source(extensions_module, "require_admin_for_extensions")
    assert "ALLOW_RUNTIME_EXTENSION_INSTALL" in src
    assert "is_admin" in src


# ---------------------------------------------------------------------------
# 4. Grafo: no debe existir el UUID de cuenta compartida hardcodeado
# ---------------------------------------------------------------------------
def test_no_hardcoded_shared_account_uuid():
    src = inspect.getsource(kg_module)
    assert "fdde7eb8-3c4e-405f-aa5e-659259e10268" not in src
    assert "SHARED_GRAPH_ACCOUNT_IDS" in src


# ---------------------------------------------------------------------------
# 5. Inventario dinámico: toda ruta /admin debe tener guard de administrador
# ---------------------------------------------------------------------------
def _flatten_routes(app):
    """Aplana app.routes resolviendo los _IncludedRouter de FastAPI >= 0.116."""
    out = []

    def walk(route, prefix=""):
        name = type(route).__name__
        if name == "_IncludedRouter":
            ctx = getattr(route, "include_context", None)
            ctx_prefix = getattr(ctx, "prefix", "") or ""
            for child in getattr(route.original_router, "routes", []):
                walk(child, prefix + ctx_prefix)
            return
        path = getattr(route, "path", None)
        if path:
            out.append((prefix + path, route))

    for route in app.routes:
        walk(route)
    return out


def _dependency_names(dependant):
    names = set()
    if dependant is None:
        return names
    for dep in getattr(dependant, "dependencies", []):
        call = getattr(dep, "call", None)
        if call is not None:
            names.add(getattr(call, "__name__", type(call).__name__))
        names |= _dependency_names(dep)
    return names


def test_all_admin_routes_require_admin_guard():
    from api.main import app

    # Bootstrap legítimo: solo funciona cuando el sistema no tiene ninguna cuenta.
    bootstrap_allowlist = {"/api/auth/setup-initial-admin"}

    offenders = []
    for path, route in _flatten_routes(app):
        if "admin" not in path.lower() or path in bootstrap_allowlist:
            continue
        names = _dependency_names(getattr(route, "dependant", None))
        if not any("admin" in n for n in names):
            offenders.append(path)

    assert not offenders, f"Rutas admin sin guard: {offenders}"
