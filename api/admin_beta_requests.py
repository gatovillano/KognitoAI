# api/admin_beta_requests.py
"""Panel admin de solicitudes beta (beta_leads) y aprobación con invitación.

Endpoints (todos admin-only vía get_current_admin_account):
  GET  /admin/beta-requests                 -> lista paginada + contadores
  GET  /admin/beta-requests/{lead_id}       -> detalle
  POST /admin/beta-requests/{lead_id}/approve -> aprueba, emite token, envía correo
  POST /admin/beta-requests/{lead_id}/resend  -> revoca token anterior y reenvía
  POST /admin/beta-requests/{lead_id}/reject  -> rechaza con nota interna

Nunca se devuelve el token en texto plano ni el hash; el código y el
enlace de registro viajan solo por correo. El token plaintext se muestra
únicamente dentro del correo transaccional.
"""

import logging
import uuid
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.admin_llm import get_current_admin_account
from api.invitations import invitation_status
from core.beta_request_review import (
    BETA_LEAD_STATUSES,
    BetaReviewError,
    approve_beta_lead,
    reject_beta_lead,
    resend_beta_approval,
)
from core.database import Account, BetaLead, InvitationToken
from core.dependencies import get_db_session
from core.transactional_email import email_config_missing

logger = logging.getLogger(__name__)
router = APIRouter()


class BetaRequestItem(BaseModel):
    """Solicitud beta para panel admin. Sin tokens ni hashes."""
    id: uuid.UUID
    nombre: str
    organizacion: str
    email: str
    categoria: str
    mensaje: str
    dark_social_source: str = ""
    utm_source: str = ""
    utm_medium: str = ""
    utm_campaign: str = ""
    utm_content: str = ""
    utm_term: str = ""
    referrer: str = ""
    consent_accepted: bool
    policy_version: str
    status: str
    admin_notes: Optional[str] = None
    reviewed_by: Optional[uuid.UUID] = None
    reviewed_at: Optional[datetime] = None
    invitation_status: Optional[str] = None
    invitation_expires_at: Optional[datetime] = None
    email_status: Optional[str] = None
    email_sent_at: Optional[datetime] = None
    email_error: Optional[str] = None
    created_at: datetime
    updated_at: Optional[datetime] = None


class BetaRequestListResponse(BaseModel):
    items: List[BetaRequestItem]
    total: int
    page: int
    limit: int
    counts: dict
    email_configured: bool
    missing_email_config: List[str]


class BetaRequestActionResponse(BaseModel):
    ok: bool
    id: uuid.UUID
    status: str
    email_status: Optional[str] = None
    email_error: Optional[str] = None
    email_sent: Optional[bool] = None
    message: str
    invitation_expires_at: Optional[datetime] = None


class BetaRequestRejectRequest(BaseModel):
    admin_notes: Optional[str] = Field(None, max_length=2000)


def _serialize_lead(
    lead: BetaLead,
    invitation: Optional[InvitationToken] = None,
) -> BetaRequestItem:
    inv_status = None
    inv_expires = None
    if invitation is not None:
        inv_status = invitation_status(invitation)
        inv_expires = invitation.expires_at
    return BetaRequestItem(
        id=lead.id,
        nombre=lead.nombre,
        organizacion=lead.organizacion or "",
        email=lead.email,
        categoria=lead.categoria or "beta_tester",
        mensaje=lead.mensaje or "",
        dark_social_source=lead.dark_social_source or "",
        utm_source=lead.utm_source or "",
        utm_medium=lead.utm_medium or "",
        utm_campaign=lead.utm_campaign or "",
        utm_content=lead.utm_content or "",
        utm_term=lead.utm_term or "",
        referrer=lead.referrer or "",
        consent_accepted=bool(lead.consent_accepted),
        policy_version=lead.policy_version or "",
        status=lead.status or "pending",
        admin_notes=lead.admin_notes,
        reviewed_by=lead.reviewed_by,
        reviewed_at=lead.reviewed_at,
        invitation_status=inv_status,
        invitation_expires_at=inv_expires,
        email_status=lead.email_status,
        email_sent_at=lead.email_sent_at,
        email_error=lead.email_error,
        created_at=lead.created_at,
        updated_at=lead.updated_at,
    )


async def _load_invitation_map(
    db: AsyncSession, leads: List[BetaLead]
) -> dict:
    inv_ids = [l.invitation_token_id for l in leads if l.invitation_token_id]
    if not inv_ids:
        return {}
    result = await db.execute(select(InvitationToken).where(InvitationToken.id.in_(inv_ids)))
    return {inv.id: inv for inv in result.scalars().all()}


@router.get(
    "/admin/beta-requests",
    response_model=BetaRequestListResponse,
    summary="Listar solicitudes beta (solo admin)",
)
async def list_beta_requests(
    status_filter: Optional[str] = Query(None, alias="status"),
    page: int = Query(1, ge=1),
    limit: int = Query(25, ge=1, le=100),
    admin_account: Account = Depends(get_current_admin_account),
    db: AsyncSession = Depends(get_db_session),
):
    if status_filter and status_filter not in BETA_LEAD_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Estado inválido. Valores permitidos: {', '.join(BETA_LEAD_STATUSES)}.",
        )

    base = select(BetaLead)
    count_stmt = select(func.count(BetaLead.id))
    if status_filter:
        base = base.where(BetaLead.status == status_filter)
        count_stmt = count_stmt.where(BetaLead.status == status_filter)

    total = int((await db.execute(count_stmt)).scalar_one() or 0)
    result = await db.execute(
        base.order_by(BetaLead.created_at.desc())
        .offset((page - 1) * limit)
        .limit(limit)
    )
    leads = result.scalars().all()
    inv_map = await _load_invitation_map(db, leads)

    counts_rows = await db.execute(
        select(BetaLead.status, func.count(BetaLead.id)).group_by(BetaLead.status)
    )
    counts = {"pending": 0, "approved": 0, "rejected": 0}
    for row in counts_rows.all():
        key = row[0] or "pending"
        counts[key] = int(row[1] or 0)

    missing = email_config_missing()
    return BetaRequestListResponse(
        items=[
            _serialize_lead(lead, inv_map.get(lead.invitation_token_id))
            for lead in leads
        ],
        total=total,
        page=page,
        limit=limit,
        counts=counts,
        email_configured=not missing,
        missing_email_config=missing,
    )


@router.get(
    "/admin/beta-requests/{lead_id}",
    response_model=BetaRequestItem,
    summary="Detalle de una solicitud beta (solo admin)",
)
async def get_beta_request(
    lead_id: uuid.UUID,
    admin_account: Account = Depends(get_current_admin_account),
    db: AsyncSession = Depends(get_db_session),
):
    result = await db.execute(select(BetaLead).where(BetaLead.id == lead_id))
    lead = result.scalar_one_or_none()
    if lead is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Solicitud beta no encontrada.")
    inv_map = await _load_invitation_map(db, [lead])
    return _serialize_lead(lead, inv_map.get(lead.invitation_token_id))


@router.post(
    "/admin/beta-requests/{lead_id}/approve",
    response_model=BetaRequestActionResponse,
    summary="Aprobar solicitud beta y enviar invitación por correo (solo admin)",
)
async def approve_beta_request(
    lead_id: uuid.UUID,
    admin_account: Account = Depends(get_current_admin_account),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        outcome = await approve_beta_lead(db, lead_id=lead_id, admin=admin_account)
    except BetaReviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    lead = outcome.lead
    invitation = outcome.invitation
    email_result = outcome.email
    if email_result.ok:
        message = "Solicitud aprobada. Invitación enviada por correo."
    else:
        message = (
            "Solicitud aprobada, pero el correo falló. "
            "Usa «Reenviar invitación» para reintentar."
        )
    return BetaRequestActionResponse(
        ok=True,
        id=lead.id,
        status=lead.status,
        email_status=lead.email_status,
        email_error=lead.email_error,
        email_sent=bool(email_result.ok),
        message=message,
        invitation_expires_at=invitation.expires_at,
    )


@router.post(
    "/admin/beta-requests/{lead_id}/resend",
    response_model=BetaRequestActionResponse,
    summary="Reenviar invitación beta (revoca token anterior, solo admin)",
)
async def resend_beta_request(
    lead_id: uuid.UUID,
    admin_account: Account = Depends(get_current_admin_account),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        outcome = await resend_beta_approval(db, lead_id=lead_id, admin=admin_account)
    except BetaReviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    lead = outcome.lead
    invitation = outcome.invitation
    email_result = outcome.email
    message = (
        "Invitación reenviada por correo."
        if email_result.ok
        else "No se pudo reenviar el correo. Revisa la configuración SMTP e inténtalo nuevamente."
    )
    return BetaRequestActionResponse(
        ok=bool(email_result.ok),
        id=lead.id,
        status=lead.status,
        email_status=lead.email_status,
        email_error=lead.email_error,
        email_sent=bool(email_result.ok),
        message=message,
        invitation_expires_at=invitation.expires_at,
    )


@router.post(
    "/admin/beta-requests/{lead_id}/reject",
    response_model=BetaRequestActionResponse,
    summary="Rechazar solicitud beta (solo admin)",
)
async def reject_beta_request(
    lead_id: uuid.UUID,
    payload: Optional[BetaRequestRejectRequest] = None,
    admin_account: Account = Depends(get_current_admin_account),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        outcome = await reject_beta_lead(
            db,
            lead_id=lead_id,
            admin=admin_account,
            admin_notes=payload.admin_notes if payload else None,
        )
    except BetaReviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    lead = outcome.lead
    return BetaRequestActionResponse(
        ok=True,
        id=lead.id,
        status=lead.status,
        email_status=lead.email_status,
        email_error=lead.email_error,
        email_sent=None,
        message="Solicitud rechazada.",
        invitation_expires_at=None,
    )
