"""Contratos del panel admin de invitaciones beta.

Sin BD: inspecciona fuente y ejercita invitation_status.
Si alguien expone token_hash en el listado o quita el guard admin,
este test debe fallar.
"""

import inspect
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import api.invitations as inv_module


def _inv(**kw):
    base = dict(
        used_at=None,
        revoked_at=None,
        expires_at=datetime.now(timezone.utc) + timedelta(days=7),
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_invitation_status_pending_used_revoked_expired():
    now = datetime.now(timezone.utc)
    assert inv_module.invitation_status(_inv(), now=now) == "pending"
    assert inv_module.invitation_status(_inv(used_at=now), now=now) == "used"
    assert inv_module.invitation_status(_inv(revoked_at=now), now=now) == "revoked"
    past = now - timedelta(days=1)
    assert inv_module.invitation_status(_inv(expires_at=past), now=now) == "expired"
    # used/revoked tienen prioridad sobre expired
    assert inv_module.invitation_status(_inv(used_at=now, expires_at=past), now=now) == "used"


def test_list_endpoint_is_admin_only_and_never_exposes_secrets():
    src = inspect.getsource(inv_module.list_invitations)
    assert "get_current_admin_account" in src
    assert "token_hash" not in src
    assert "invite_token" not in src
    # El modelo de listado tampoco debe declarar campos secretos.
    fields = set(inv_module.InvitationListItem.model_fields.keys())
    assert "token_hash" not in fields
    assert "invite_token" not in fields
    assert {"id", "email", "status", "expires_at"} <= fields


def test_create_and_revoke_remain_admin_only():
    for fn in (inv_module.create_invitation, inv_module.revoke_invitation):
        src = inspect.getsource(fn)
        assert "get_current_admin_account" in src, fn.__name__
