"""
Control de acceso y compartición de equipos (BoardroomCompany) en KogniBoard.

Un usuario tiene acceso a un equipo si se cumple al menos una condición:
1. Es el propietario (`BoardroomCompany.account_id == account_id`) -> rol `owner`.
2. Tiene un permiso directo en `boardroom_company_shares` -> rol `editor` o `viewer`.
3. El equipo está vinculado a un `workspace_id` de KognitoAI al cual el usuario
   tiene acceso (como propietario del workspace o vía `workspace_permissions`):
   - `owner` / `editor` en el workspace -> rol efectivo `editor` en el equipo.
   - `viewer` en el workspace -> rol efectivo `viewer` en el equipo.

Si existen múltiples fuentes (ej. directo + workspace), prevalece el rol más alto.
"""

from dataclasses import dataclass
import logging
import uuid
from typing import Dict, List, Optional, Sequence, Set, Tuple

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from .models import BoardroomCompany, BoardroomCompanyShare
from .schemas import (
    AgentOut,
    CompanyOut,
    CompanyShareItemOut,
    CompanySharesOverviewOut,
    WorkspaceMemberOut,
)

logger = logging.getLogger("kogniboard.permissions")

ROLE_RANK: Dict[str, int] = {
    "viewer": 1,
    "editor": 2,
    "owner": 3,
}

_shares_table_ensured = False


def _import_core_models():
    """Importación perezosa de modelos de KognitoAI para tolerar entornos de test aislados."""
    try:
        from core.database import Account, Workspace, WorkspacePermission
        return Account, Workspace, WorkspacePermission
    except Exception:
        return None, None, None


def map_workspace_role_to_company_role(workspace_role: Optional[str]) -> str:
    normalized = (workspace_role or "").strip().lower()
    if normalized in ("owner", "editor", "admin"):
        return "editor"
    return "viewer"


def pick_higher_role(role_a: Optional[str], role_b: Optional[str]) -> Optional[str]:
    if not role_a:
        return role_b
    if not role_b:
        return role_a
    return role_a if ROLE_RANK.get(role_a, 0) >= ROLE_RANK.get(role_b, 0) else role_b


@dataclass
class CompanyAccess:
    company: BoardroomCompany
    role: str  # "owner" | "editor" | "viewer"
    access_source: str  # "owner" | "direct" | "workspace" | "direct+workspace"

    @property
    def is_owner(self) -> bool:
        return self.role == "owner"

    @property
    def can_edit(self) -> bool:
        return self.role in ("owner", "editor")

    @property
    def can_share(self) -> bool:
        return self.role in ("owner", "editor")

    @property
    def can_delete(self) -> bool:
        return self.role == "owner"


async def ensure_company_shares_table(db: AsyncSession) -> None:
    """Asegura que la tabla `boardroom_company_shares` exista (creación idempotente una sola vez)."""
    global _shares_table_ensured
    if _shares_table_ensured:
        return
    try:
        conn = await db.connection()
        await conn.run_sync(
            lambda sync_conn: BoardroomCompanyShare.__table__.create(sync_conn, checkfirst=True)
        )
        _shares_table_ensured = True
    except Exception as exc:
        logger.warning(f"No se pudo verificar/crear tabla boardroom_company_shares: {exc}")


async def get_accessible_workspace_roles(
    db: AsyncSession,
    account_uuid: uuid.UUID,
) -> Dict[uuid.UUID, str]:
    """Devuelve {workspace_id: workspace_role} para todos los workspaces accesibles por la cuenta."""
    _, Workspace, WorkspacePermission = _import_core_models()
    if Workspace is None or WorkspacePermission is None:
        return {}

    roles: Dict[uuid.UUID, str] = {}
    try:
        perm_res = await db.execute(
            select(WorkspacePermission.workspace_id, WorkspacePermission.role).where(
                WorkspacePermission.account_id == account_uuid
            )
        )
        for ws_id, ws_role in perm_res.all():
            if ws_id is not None:
                prev = roles.get(ws_id)
                roles[ws_id] = pick_higher_role(prev, (ws_role or "viewer").lower()) or "viewer"

        own_res = await db.execute(
            select(Workspace.id).where(Workspace.account_id == account_uuid)
        )
        for (ws_id,) in own_res.all():
            if ws_id is not None:
                roles[ws_id] = "owner"
    except Exception as exc:
        logger.warning(f"Error consultando permisos de workspace: {exc}")

    return roles


async def verify_workspace_access(
    db: AsyncSession,
    workspace_id: uuid.UUID,
    account_id: str,
) -> None:
    """Valida que la cuenta tenga acceso al workspace antes de vincularlo a un equipo."""
    _, Workspace, WorkspacePermission = _import_core_models()
    if Workspace is None or WorkspacePermission is None:
        return
    account_uuid = uuid.UUID(account_id)
    ws_roles = await get_accessible_workspace_roles(db, account_uuid)
    if workspace_id not in ws_roles:
        raise HTTPException(
            status_code=403,
            detail="No tienes acceso al workspace seleccionado.",
        )


async def get_company_access(
    db: AsyncSession,
    company_id: uuid.UUID,
    account_id: str,
    required_roles: Optional[Sequence[str]] = None,
) -> CompanyAccess:
    """
    Resuelve el acceso del usuario a `company_id` (propietario, compartido directo o vía workspace).
    Lanza 404 si no existe o no tiene acceso, y 403 si su rol no alcanza `required_roles`.
    """
    await ensure_company_shares_table(db)
    account_uuid = uuid.UUID(account_id)

    stmt = (
        select(BoardroomCompany)
        .options(selectinload(BoardroomCompany.agents))
        .where(BoardroomCompany.id == company_id)
    )
    company = (await db.execute(stmt)).scalar_one_or_none()
    if not company:
        raise HTTPException(status_code=404, detail="Equipo no encontrado")

    access: Optional[CompanyAccess] = None

    if company.account_id == account_uuid:
        access = CompanyAccess(company=company, role="owner", access_source="owner")
    else:
        direct_role: Optional[str] = None
        share_stmt = select(BoardroomCompanyShare.role).where(
            BoardroomCompanyShare.company_id == company.id,
            BoardroomCompanyShare.account_id == account_uuid,
        )
        direct_role = (await db.execute(share_stmt)).scalar_one_or_none()

        ws_effective_role: Optional[str] = None
        if company.workspace_id is not None:
            ws_roles = await get_accessible_workspace_roles(db, account_uuid)
            ws_role = ws_roles.get(company.workspace_id)
            if ws_role:
                ws_effective_role = map_workspace_role_to_company_role(ws_role)

        if direct_role or ws_effective_role:
            final_role = pick_higher_role(direct_role, ws_effective_role) or "viewer"
            if direct_role and ws_effective_role:
                source = "direct+workspace"
            elif direct_role:
                source = "direct"
            else:
                source = "workspace"
            access = CompanyAccess(company=company, role=final_role, access_source=source)

    if access is None:
        raise HTTPException(status_code=404, detail="Equipo no encontrado")

    if required_roles is not None and access.role not in required_roles:
        raise HTTPException(
            status_code=403,
            detail="No tienes permisos suficientes para realizar esta acción en este equipo.",
        )

    return access


async def _load_accounts_map(
    db: AsyncSession,
    account_ids: Set[uuid.UUID],
) -> Dict[uuid.UUID, Tuple[Optional[str], Optional[str], Optional[str]]]:
    """Devuelve {account_id: (email, name, username)}."""
    if not account_ids:
        return {}
    Account, _, _ = _import_core_models()
    if Account is None:
        return {}
    try:
        res = await db.execute(
            select(Account.id, Account.email, Account.name, Account.username).where(
                Account.id.in_(list(account_ids))
            )
        )
        return {row[0]: (row[1], row[2], row[3]) for row in res.all()}
    except Exception as exc:
        logger.warning(f"No se pudieron cargar datos de cuentas: {exc}")
        return {}


async def _count_workspace_other_members(
    db: AsyncSession,
    workspace_ids: Set[uuid.UUID],
    company_owners_by_ws: Optional[Dict[uuid.UUID, Set[uuid.UUID]]] = None,
) -> Dict[uuid.UUID, Set[uuid.UUID]]:
    """Devuelve {workspace_id: set(account_ids con acceso al workspace)}."""
    if not workspace_ids:
        return {}
    _, Workspace, WorkspacePermission = _import_core_models()
    if Workspace is None or WorkspacePermission is None:
        return {}
    members: Dict[uuid.UUID, Set[uuid.UUID]] = {ws_id: set() for ws_id in workspace_ids}
    try:
        perm_res = await db.execute(
            select(WorkspacePermission.workspace_id, WorkspacePermission.account_id).where(
                WorkspacePermission.workspace_id.in_(list(workspace_ids))
            )
        )
        for ws_id, acc_id in perm_res.all():
            if ws_id in members and acc_id is not None:
                members[ws_id].add(acc_id)

        ws_res = await db.execute(
            select(Workspace.id, Workspace.account_id).where(Workspace.id.in_(list(workspace_ids)))
        )
        for ws_id, acc_id in ws_res.all():
            if ws_id in members and acc_id is not None:
                members[ws_id].add(acc_id)
    except Exception as exc:
        logger.warning(f"No se pudieron contar miembros de workspaces: {exc}")
    return members


def _serialize_company(
    company: BoardroomCompany,
    role: str,
    access_source: str,
    owner_info: Optional[Tuple[Optional[str], Optional[str], Optional[str]]],
    direct_shares_count: int,
    workspace_members_count: int,
) -> CompanyOut:
    owner_email = owner_info[0] if owner_info else None
    owner_name = (owner_info[1] or owner_info[2]) if owner_info else None
    is_shared = (
        role != "owner"
        or direct_shares_count > 0
        or workspace_members_count > 0
    )
    return CompanyOut(
        id=company.id,
        account_id=company.account_id,
        workspace_id=company.workspace_id,
        name=company.name,
        mission=company.mission or "",
        context_summary=company.context_summary or "",
        created_at=company.created_at,
        updated_at=company.updated_at,
        agents=[AgentOut.model_validate(a, from_attributes=True) for a in (company.agents or [])],
        access_role=role,
        access_source=access_source,
        is_shared=is_shared,
        owner_email=owner_email,
        owner_name=owner_name,
        direct_shares_count=direct_shares_count,
        workspace_members_count=workspace_members_count,
    )


async def build_company_out(
    db: AsyncSession,
    access: CompanyAccess,
) -> CompanyOut:
    """Construye `CompanyOut` enriquecido con metadatos de acceso y compartición."""
    await ensure_company_shares_table(db)
    company = access.company

    direct_count = int(
        (
            await db.execute(
                select(func.count(BoardroomCompanyShare.id)).where(
                    BoardroomCompanyShare.company_id == company.id
                )
            )
        ).scalar()
        or 0
    )

    ws_other_count = 0
    if company.workspace_id is not None:
        ws_members_map = await _count_workspace_other_members(db, {company.workspace_id})
        ws_set = set(ws_members_map.get(company.workspace_id, set()))
        ws_set.discard(company.account_id)
        ws_other_count = len(ws_set)

    accounts_map = await _load_accounts_map(db, {company.account_id})
    return _serialize_company(
        company=company,
        role=access.role,
        access_source=access.access_source,
        owner_info=accounts_map.get(company.account_id),
        direct_shares_count=direct_count,
        workspace_members_count=ws_other_count,
    )


async def list_accessible_companies_out(
    db: AsyncSession,
    account_id: str,
) -> List[CompanyOut]:
    """
    Lista todos los equipos accesibles por la cuenta:
    - Propios (`BoardroomCompany.account_id == account_id`)
    - Compartidos directamente (`BoardroomCompanyShare`)
    - Asignados a workspaces accesibles por el usuario (`WorkspacePermission` / `Workspace`)
    """
    await ensure_company_shares_table(db)
    account_uuid = uuid.UUID(account_id)

    # 1. Shares directos hacia el usuario
    direct_res = await db.execute(
        select(BoardroomCompanyShare.company_id, BoardroomCompanyShare.role).where(
            BoardroomCompanyShare.account_id == account_uuid
        )
    )
    direct_roles_by_company: Dict[uuid.UUID, str] = {
        row[0]: (row[1] or "viewer") for row in direct_res.all()
    }

    # 2. Workspaces accesibles por el usuario
    ws_roles = await get_accessible_workspace_roles(db, account_uuid)
    ws_ids = list(ws_roles.keys())

    # 3. Consulta unificada de equipos
    conditions = [BoardroomCompany.account_id == account_uuid]
    if direct_roles_by_company:
        conditions.append(BoardroomCompany.id.in_(list(direct_roles_by_company.keys())))
    if ws_ids:
        conditions.append(BoardroomCompany.workspace_id.in_(ws_ids))

    stmt = (
        select(BoardroomCompany)
        .options(selectinload(BoardroomCompany.agents))
        .where(or_(*conditions))
        .order_by(BoardroomCompany.created_at.desc())
    )
    companies = list((await db.execute(stmt)).scalars().all())
    if not companies:
        return []

    company_ids = [c.id for c in companies]
    owner_ids = {c.account_id for c in companies}
    used_ws_ids = {c.workspace_id for c in companies if c.workspace_id is not None}

    # Conteo de shares directos por equipo
    counts_res = await db.execute(
        select(BoardroomCompanyShare.company_id, func.count(BoardroomCompanyShare.id))
        .where(BoardroomCompanyShare.company_id.in_(company_ids))
        .group_by(BoardroomCompanyShare.company_id)
    )
    direct_counts: Dict[uuid.UUID, int] = {row[0]: int(row[1]) for row in counts_res.all()}

    # Miembros por workspace y metadatos de propietarios
    ws_members_map = await _count_workspace_other_members(db, used_ws_ids)
    accounts_map = await _load_accounts_map(db, owner_ids)

    output: List[CompanyOut] = []
    for c in companies:
        if c.account_id == account_uuid:
            role = "owner"
            source = "owner"
        else:
            d_role = direct_roles_by_company.get(c.id)
            ws_role_raw = ws_roles.get(c.workspace_id) if c.workspace_id else None
            ws_eff = map_workspace_role_to_company_role(ws_role_raw) if ws_role_raw else None
            role = pick_higher_role(d_role, ws_eff) or "viewer"
            if d_role and ws_eff:
                source = "direct+workspace"
            elif d_role:
                source = "direct"
            else:
                source = "workspace"

        ws_other_count = 0
        if c.workspace_id is not None:
            ws_set = set(ws_members_map.get(c.workspace_id, set()))
            ws_set.discard(c.account_id)
            ws_other_count = len(ws_set)

        output.append(
            _serialize_company(
                company=c,
                role=role,
                access_source=source,
                owner_info=accounts_map.get(c.account_id),
                direct_shares_count=direct_counts.get(c.id, 0),
                workspace_members_count=ws_other_count,
            )
        )
    return output


async def find_account_by_identifier(
    db: AsyncSession,
    identifier: str,
):
    """Busca una cuenta en KognitoAI por email o username (case-insensitive)."""
    Account, _, _ = _import_core_models()
    if Account is None:
        raise HTTPException(
            status_code=503,
            detail="Modelo de cuentas no disponible en este entorno.",
        )
    needle = (identifier or "").strip().lower()
    if not needle:
        raise HTTPException(
            status_code=400,
            detail="Debes indicar un email o nombre de usuario.",
        )
    stmt = select(Account).where(
        or_(
            func.lower(Account.email) == needle,
            func.lower(Account.username) == needle,
        )
    )
    account = (await db.execute(stmt)).scalar_one_or_none()
    if not account:
        raise HTTPException(
            status_code=404,
            detail=f"Usuario '{identifier.strip()}' no encontrado.",
        )
    return account


async def get_company_shares_overview(
    db: AsyncSession,
    access: CompanyAccess,
) -> CompanySharesOverviewOut:
    """Devuelve el detalle de shares directos y miembros heredados del workspace."""
    await ensure_company_shares_table(db)
    company = access.company

    # 1. Shares directos
    shares_res = await db.execute(
        select(BoardroomCompanyShare)
        .where(BoardroomCompanyShare.company_id == company.id)
        .order_by(BoardroomCompanyShare.created_at.asc())
    )
    direct_rows = list(shares_res.scalars().all())

    account_ids_to_load: Set[uuid.UUID] = {company.account_id}
    for row in direct_rows:
        account_ids_to_load.add(row.account_id)

    # 2. Miembros del workspace vinculado (si existe)
    workspace_name: Optional[str] = None
    ws_member_roles: Dict[uuid.UUID, str] = {}
    _, Workspace, WorkspacePermission = _import_core_models()
    if company.workspace_id is not None and Workspace is not None and WorkspacePermission is not None:
        try:
            ws_obj = (
                await db.execute(select(Workspace).where(Workspace.id == company.workspace_id))
            ).scalar_one_or_none()
            if ws_obj:
                workspace_name = ws_obj.name
                if ws_obj.account_id:
                    ws_member_roles[ws_obj.account_id] = "owner"
                    account_ids_to_load.add(ws_obj.account_id)

            ws_perms = (
                await db.execute(
                    select(WorkspacePermission.account_id, WorkspacePermission.role).where(
                        WorkspacePermission.workspace_id == company.workspace_id
                    )
                )
            ).all()
            for acc_id, ws_role in ws_perms:
                if acc_id is not None:
                    prev = ws_member_roles.get(acc_id)
                    ws_member_roles[acc_id] = (
                        pick_higher_role(prev, (ws_role or "viewer").lower()) or "viewer"
                    )
                    account_ids_to_load.add(acc_id)
        except Exception as exc:
            logger.warning(f"Error consultando miembros del workspace {company.workspace_id}: {exc}")

    accounts_map = await _load_accounts_map(db, account_ids_to_load)
    owner_info = accounts_map.get(company.account_id)

    direct_shares: List[CompanyShareItemOut] = []
    for row in direct_rows:
        info = accounts_map.get(row.account_id)
        direct_shares.append(
            CompanyShareItemOut(
                account_id=row.account_id,
                email=info[0] if info else None,
                name=info[1] if info else None,
                username=info[2] if info else None,
                role=row.role,
                created_at=row.created_at,
            )
        )

    workspace_members: List[WorkspaceMemberOut] = []
    for acc_id, ws_role in ws_member_roles.items():
        if acc_id == company.account_id:
            continue  # El propietario del equipo ya aparece como dueño
        info = accounts_map.get(acc_id)
        workspace_members.append(
            WorkspaceMemberOut(
                account_id=acc_id,
                email=info[0] if info else None,
                name=info[1] if info else None,
                username=info[2] if info else None,
                workspace_role=ws_role,
                effective_role=map_workspace_role_to_company_role(ws_role),
            )
        )
    workspace_members.sort(key=lambda m: (m.email or m.username or str(m.account_id)).lower())

    return CompanySharesOverviewOut(
        company_id=company.id,
        company_name=company.name,
        owner_account_id=company.account_id,
        owner_email=owner_info[0] if owner_info else None,
        owner_name=(owner_info[1] or owner_info[2]) if owner_info else None,
        workspace_id=company.workspace_id,
        workspace_name=workspace_name,
        current_user_role=access.role,
        current_user_access_source=access.access_source,
        can_manage_shares=access.can_share,
        direct_shares=direct_shares,
        workspace_members=workspace_members,
    )
