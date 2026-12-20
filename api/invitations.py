# api/invitations.py
"""Invitaciones single-use para registro en beta cerrada.

Token opaco (>=256 bits de entropía vía secrets.token_urlsafe(32)).
Solo se persiste el hash SHA-256; el plaintext se devuelve una sola vez
al crear y jamás se loguea (solo invitation_id).

Endpoints (solo admin, vía get_current_admin_account):
  GET    /admin/invitations          -> lista metadatos (sin token ni hash)
  POST   /admin/invitations          -> crea; devuelve plaintext una vez
  DELETE /admin/invitations/{id}     -> revoca (revoked_at)

Consumo: redeem_invitation() hace un UPDATE atómico condicionado
(email + hash + no usado + no revocado + no expirado) dentro de la
misma transacción que crea la cuenta en api/auth.py:register_user.
rowcount==1 => OK; rowcount==0 => rollback + 403 genérico.
"""

import hashlib
import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from api.admin_llm import get_current_admin_account
from core.database import Account, InvitationToken
from core.dependencies import get_db_session

logger = logging.getLogger(__name__)
router = APIRouter()

INVITATION_TTL_DAYS = 7
_GENERIC_403_DETAIL = "Invitación inválida o expirada."


def hash_invite_token(token_plain: str) -> str:
    """SHA-256 hex del token. Válido por alta entropía (lookup por hash)."""
    return hashlib.sha256(token_plain.encode("utf-8")).hexdigest()


def normalize_invite_email(email: str) -> str:
    return (email or "").strip().lower()


def require_valid_invite_token(token_plain: Optional[str]) -> str:
    """Gate barato previo a tocar BD: token presente y no vacío.

    Lanza el mismo 403 genérico que el redeem para no enumerar motivos.
    Devuelve el token tal cual (sin strip: el hash debe ser exacto).
    """
    if not token_plain or not token_plain.strip():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=_GENERIC_403_DETAIL,
        )
    return token_plain


async def redeem_invitation(
    db: AsyncSession,
    *,
    token_plain: Optional[str],
    email: str,
    account_id: uuid.UUID,
) -> bool:
    """Consume la invitación de forma atómica. True si rowcount==1.

    No commitea: el caller (register) commitea cuenta + consumo juntos.
    Si devuelve False, el caller debe hacer rollback.
    """
    token = require_valid_invite_token(token_plain)
    token_hash = hash_invite_token(token)
    now = datetime.now(timezone.utc)
    stmt = (
        update(InvitationToken)
        .where(
            InvitationToken.token_hash == token_hash,
            InvitationToken.email == normalize_invite_email(email),
            InvitationToken.used_at.is_(None),
            InvitationToken.revoked_at.is_(None),
            InvitationToken.expires_at > now,
        )
        .values(used_at=now, used_by=account_id)
    )
    result = await db.execute(stmt)
    redeemed = (result.rowcount or 0) == 1
    if redeemed:
        logger.info("Invitación consumida (account_id=%s)", account_id)
    return redeemed



async def create_invitation_token(
    db: AsyncSession,
    *,
    email: str,
    created_by: uuid.UUID,
    ttl_days: int = INVITATION_TTL_DAYS,
) -> tuple[InvitationToken, str]:
    """Agrega una invitación single-use a la sesión actual y hace flush.

    NO commitea: el caller controla la transacción (p. ej. aprobación de
    solicitud beta + vínculo en la misma tx). Devuelve (modelo, plaintext);
    el plaintext nunca debe persistirse ni loguearse.
    """
    token_plain = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    invitation = InvitationToken(
        email=normalize_invite_email(email),
        token_hash=hash_invite_token(token_plain),
        created_by=created_by,
        expires_at=now + timedelta(days=ttl_days),
    )
    db.add(invitation)
    await db.flush()
    return invitation, token_plain


def revoke_invitation_record(invitation: InvitationToken, now: Optional[datetime] = None) -> bool:
    """Marca revoked_at si aún no estaba revocada. Devuelve True si cambió."""
    if invitation.revoked_at is None:
        invitation.revoked_at = now or datetime.now(timezone.utc)
        return True
    return False


def invitation_status(invitation, now: Optional[datetime] = None) -> str:
    """Estado derivado para UI admin: used | revoked | expired | pending.

    Nunca incluye el token: solo metadatos seguros para listar.
    """
    now = now or datetime.now(timezone.utc)
    if getattr(invitation, "used_at", None) is not None:
        return "used"
    if getattr(invitation, "revoked_at", None) is not None:
        return "revoked"
    expires_at = getattr(invitation, "expires_at", None)
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= now:
            return "expired"
    return "pending"

class CreateInvitationRequest(BaseModel):
    email: EmailStr


class CreateInvitationResponse(BaseModel):
    id: uuid.UUID
    email: str
    invite_token: str = Field(
        ..., description="Plaintext del token. Se muestra UNA sola vez; solo se guarda el hash."
    )
    expires_at: datetime



class InvitationListItem(BaseModel):
    """Metadatos para el panel admin. Sin token_hash ni plaintext."""

    id: uuid.UUID
    email: str
    status: str
    created_at: Optional[datetime] = None
    expires_at: datetime
    used_at: Optional[datetime] = None
    revoked_at: Optional[datetime] = None
    created_by: Optional[uuid.UUID] = None


class RevokeInvitationResponse(BaseModel):
    id: uuid.UUID
    revoked: bool



@router.get(
    "/admin/invitations",
    response_model=List[InvitationListItem],
    summary="Listar invitaciones (solo admin, sin tokens)",
)
async def list_invitations(
    admin_account: Account = Depends(get_current_admin_account),
    db: AsyncSession = Depends(get_db_session),
    limit: int = 100,
):
    safe_limit = max(1, min(int(limit or 100), 200))
    result = await db.execute(
        select(InvitationToken)
        .order_by(InvitationToken.created_at.desc())
        .limit(safe_limit)
    )
    invitations = result.scalars().all()
    now = datetime.now(timezone.utc)
    return [
        InvitationListItem(
            id=inv.id,
            email=inv.email,
            status=invitation_status(inv, now=now),
            created_at=inv.created_at,
            expires_at=inv.expires_at,
            used_at=inv.used_at,
            revoked_at=inv.revoked_at,
            created_by=inv.created_by,
        )
        for inv in invitations
    ]


@router.post(
    "/admin/invitations",
    response_model=CreateInvitationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Crear invitación single-use (solo admin)",
)
async def create_invitation(
    payload: CreateInvitationRequest,
    admin_account: Account = Depends(get_current_admin_account),
    db: AsyncSession = Depends(get_db_session),
):
    invitation, token_plain = await create_invitation_token(
        db,
        email=payload.email,
        created_by=admin_account.id,
    )
    await db.commit()
    await db.refresh(invitation)
    # Nunca loguear token_plain: solo el id.
    logger.info("Invitación creada (invitation_id=%s)", invitation.id)
    return CreateInvitationResponse(
        id=invitation.id,
        email=invitation.email,
        invite_token=token_plain,
        expires_at=invitation.expires_at,
    )


@router.delete(
    "/admin/invitations/{invitation_id}",
    response_model=RevokeInvitationResponse,
    summary="Revocar invitación (solo admin)",
)
async def revoke_invitation(
    invitation_id: uuid.UUID,
    admin_account: Account = Depends(get_current_admin_account),
    db: AsyncSession = Depends(get_db_session),
):
    result = await db.execute(
        select(InvitationToken).where(InvitationToken.id == invitation_id)
    )
    invitation = result.scalar_one_or_none()
    if invitation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invitación no encontrada.",
        )
    if revoke_invitation_record(invitation):
        await db.commit()
    logger.info("Invitación revocada (invitation_id=%s)", invitation.id)
    return RevokeInvitationResponse(id=invitation.id, revoked=True)
