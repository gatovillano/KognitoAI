# core/beta_request_review.py
"""Lógica de negocio para revisar solicitudes beta (`beta_leads`).

Flujo:
  pending --approve--> approved + InvitationToken (hash) + correo con código/enlace
  pending --reject---> rejected
  approved --resend--> revoca token anterior, emite uno nuevo y reenvía correo

Garantías:
- Solo se emite token si el correo transaccional está configurado (fail-closed).
- El plaintext del token nunca se guarda en BD ni se loguea; solo viaja al correo.
- La aprobación usa SELECT ... FOR UPDATE para evitar doble emisión.
- Si el correo falla tras aprobar, la solicitud queda approved con
  email_status=failed y puede reintentarse con resend (nuevo token).
- El correo se envía fuera de la transacción para no dejar la BD a medias.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.invitations import (
    create_invitation_token,
    invitation_status,
    revoke_invitation_record,
)
from core.database import Account, BetaLead, InvitationToken
from core.transactional_email import (
    EmailSendResult,
    email_config_missing,
    send_beta_approval_email,
)

logger = logging.getLogger(__name__)

VALID_REVIEW_STATUSES = ("pending", "approved", "rejected")
BETA_LEAD_STATUSES = VALID_REVIEW_STATUSES
MAX_ADMIN_NOTES_LEN = 2000


class BetaReviewError(Exception):
    """Error de negocio con status HTTP sugerido y detalle seguro."""

    def __init__(self, detail: str, status_code: int = 400, code: str = "bad_request"):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code
        self.code = code


@dataclass
class BetaReviewOutcome:
    lead: BetaLead
    invitation: Optional[InvitationToken] = None
    email: Optional[EmailSendResult] = None
    token_plain: Optional[str] = None

    @property
    def email_sent(self) -> bool:
        return bool(self.email and self.email.ok)


def normalize_lead_email(email: Optional[str]) -> str:
    return (email or "").strip().lower()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _require_email_ready() -> None:
    missing = email_config_missing()
    if missing:
        raise BetaReviewError(
            "El envío de correo transaccional no está configurado. "
            f"Faltan variables: {', '.join(missing)}.",
            status_code=503,
            code="email_not_configured",
        )


async def _get_lead_for_update(db: AsyncSession, lead_id: uuid.UUID) -> Optional[BetaLead]:
    result = await db.execute(
        select(BetaLead).where(BetaLead.id == lead_id).with_for_update()
    )
    return result.scalar_one_or_none()


async def _account_exists_for_email(db: AsyncSession, email: str) -> bool:
    result = await db.execute(
        select(Account.id).where(func.lower(Account.email) == email)
    )
    return result.scalars().first() is not None


async def _get_invitation(db: AsyncSession, invitation_id: Optional[uuid.UUID]) -> Optional[InvitationToken]:
    if invitation_id is None:
        return None
    result = await db.execute(
        select(InvitationToken).where(InvitationToken.id == invitation_id)
    )
    return result.scalar_one_or_none()


async def approve_beta_lead(
    db: AsyncSession,
    *,
    lead_id: uuid.UUID,
    admin: Account,
    send_email=send_beta_approval_email,
) -> BetaReviewOutcome:
    """Aprueba una solicitud pending, emite invitación y envía el correo."""
    _require_email_ready()

    lead = await _get_lead_for_update(db, lead_id)
    if lead is None:
        raise BetaReviewError("Solicitud beta no encontrada.", 404, "not_found")
    if (lead.status or "pending") != "pending":
        raise BetaReviewError(
            f"La solicitud ya fue revisada (estado actual: {lead.status}).",
            409,
            "already_reviewed",
        )

    email = normalize_lead_email(lead.email)
    if not email or "@" not in email:
        raise BetaReviewError(
            "La solicitud no tiene un correo válido para invitar.",
            409,
            "invalid_email",
        )
    if await _account_exists_for_email(db, email):
        raise BetaReviewError(
            "Ya existe una cuenta registrada con este correo electrónico.",
            409,
            "account_exists",
        )

    now = _utcnow()
    try:
        invitation, token_plain = await create_invitation_token(
            db,
            email=email,
            created_by=admin.id,
        )
        lead.status = "approved"
        lead.reviewed_by = admin.id
        lead.reviewed_at = now
        lead.invitation_token_id = invitation.id
        lead.email_status = "pending"
        lead.email_error = None
        lead.email_sent_at = None
        lead.updated_at = now
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    # Fuera de la transacción: si SMTP falla, la aprobación ya quedó persistida
    # y el admin puede reintentar con resend (emite nuevo token).
    try:
        email_result = await send_email(
            to_email=email,
            nombre=lead.nombre,
            token_plain=token_plain,
            expires_at=invitation.expires_at,
        )
    except Exception:
        logger.error("Fallo inesperado enviando correo beta (lead_id=%s)", lead.id)
        email_result = EmailSendResult(ok=False, error="smtp_send_failed")

    lead.email_status = "sent" if email_result.ok else "failed"
    lead.email_sent_at = _utcnow() if email_result.ok else None
    lead.email_error = None if email_result.ok else (email_result.error or "smtp_send_failed")
    lead.updated_at = _utcnow()
    await db.commit()

    logger.info(
        "Solicitud beta aprobada (lead_id=%s, admin_id=%s, email_status=%s)",
        lead.id,
        admin.id,
        lead.email_status,
    )
    return BetaReviewOutcome(
        lead=lead,
        invitation=invitation,
        email=email_result,
        token_plain=token_plain,
    )


async def reject_beta_lead(
    db: AsyncSession,
    *,
    lead_id: uuid.UUID,
    admin: Account,
    admin_notes: Optional[str] = None,
) -> BetaReviewOutcome:
    lead = await _get_lead_for_update(db, lead_id)
    if lead is None:
        raise BetaReviewError("Solicitud beta no encontrada.", 404, "not_found")
    if (lead.status or "pending") != "pending":
        raise BetaReviewError(
            f"La solicitud ya fue revisada (estado actual: {lead.status}).",
            409,
            "already_reviewed",
        )

    now = _utcnow()
    lead.status = "rejected"
    lead.reviewed_by = admin.id
    lead.reviewed_at = now
    lead.updated_at = now
    if admin_notes is not None:
        lead.admin_notes = (admin_notes or "").strip()[:MAX_ADMIN_NOTES_LEN] or None
    await db.commit()

    logger.info(
        "Solicitud beta rechazada (lead_id=%s, admin_id=%s)",
        lead.id,
        admin.id,
    )
    return BetaReviewOutcome(lead=lead)


async def resend_beta_approval(
    db: AsyncSession,
    *,
    lead_id: uuid.UUID,
    admin: Account,
    send_email=send_beta_approval_email,
) -> BetaReviewOutcome:
    """Reenvía la invitación de una solicitud aprobada (nuevo token)."""
    _require_email_ready()

    lead = await _get_lead_for_update(db, lead_id)
    if lead is None:
        raise BetaReviewError("Solicitud beta no encontrada.", 404, "not_found")
    if (lead.status or "pending") != "approved":
        raise BetaReviewError(
            "Solo se puede reenviar la invitación de una solicitud aprobada.",
            409,
            "not_approved",
        )

    previous = await _get_invitation(db, lead.invitation_token_id)
    if previous is not None and invitation_status(previous) == "used":
        raise BetaReviewError(
            "La invitación ya fue utilizada; la cuenta ya existe.",
            409,
            "invitation_already_used",
        )

    email = normalize_lead_email(lead.email)
    now = _utcnow()
    try:
        if previous is not None:
            revoke_invitation_record(previous, now=now)
        invitation, token_plain = await create_invitation_token(
            db,
            email=email,
            created_by=admin.id,
        )
        lead.invitation_token_id = invitation.id
        lead.email_status = "pending"
        lead.email_error = None
        lead.email_sent_at = None
        lead.reviewed_by = admin.id
        lead.reviewed_at = now
        lead.updated_at = now
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    try:
        email_result = await send_email(
            to_email=email,
            nombre=lead.nombre,
            token_plain=token_plain,
            expires_at=invitation.expires_at,
        )
    except Exception:
        logger.error("Fallo inesperado reenviando correo beta (lead_id=%s)", lead.id)
        email_result = EmailSendResult(ok=False, error="smtp_send_failed")

    lead.email_status = "sent" if email_result.ok else "failed"
    lead.email_sent_at = _utcnow() if email_result.ok else None
    lead.email_error = None if email_result.ok else (email_result.error or "smtp_send_failed")
    lead.updated_at = _utcnow()
    await db.commit()

    logger.info(
        "Invitación beta reenviada (lead_id=%s, admin_id=%s, email_status=%s)",
        lead.id,
        admin.id,
        lead.email_status,
    )
    return BetaReviewOutcome(
        lead=lead,
        invitation=invitation,
        email=email_result,
        token_plain=token_plain,
    )
