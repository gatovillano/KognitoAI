"""Contratos del flujo admin de solicitudes beta e invitaciones por correo.

Sin DB ni SMTP reales: inspecciona guards/esquemas y ejercita la lógica de
negocio con dobles de prueba. Si alguien expone el token en API/UI/logs,
quita el guard admin o permite aprobar sin configuración de correo, falla.
"""

import inspect
import logging
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import api.admin_beta_requests as admin_beta_module
import api.forms as forms_module
import core.beta_request_review as review_module
import core.transactional_email as email_module


# ---------------------------------------------------------------------------
# Dobles de prueba
# ---------------------------------------------------------------------------


class _FakeScalars:
    def __init__(self, values):
        self._values = list(values)

    def first(self):
        return self._values[0] if self._values else None

    def all(self):
        return list(self._values)


class _FakeResult:
    def __init__(self, *, one=None, values=None):
        self._one = one
        self._values = values or []

    def scalar_one_or_none(self):
        return self._one

    def scalars(self):
        return _FakeScalars(self._values)


class _FakeDB:
    """Sesión async mínima que responde a los SELECT del flujo."""

    def __init__(self, *, lead=None, invitation=None, account_exists=False):
        self.lead = lead
        self.invitations = [invitation] if invitation is not None else []
        self.account_exists = account_exists
        self.added = []
        self.commits = 0
        self.rollbacks = 0

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        self.rollbacks += 1

    async def refresh(self, _obj):
        return None

    async def execute(self, stmt):
        sql = str(stmt)
        if "FROM beta_leads" in sql:
            return _FakeResult(one=self.lead)
        if "FROM accounts" in sql:
            return _FakeResult(values=[uuid.uuid4()] if self.account_exists else [])
        if "FROM invitation_tokens" in sql:
            # Buscar por id si el WHERE lo incluye; si no, devolver todas.
            if self.lead is not None and getattr(self.lead, "invitation_token_id", None):
                match = [i for i in self.invitations if i.id == self.lead.invitation_token_id]
                if match:
                    return _FakeResult(one=match[0], values=match)
            return _FakeResult(values=self.invitations)
        return _FakeResult()


def _lead(**kw):
    now = datetime.now(timezone.utc)
    base = dict(
        id=uuid.uuid4(),
        nombre="Ana Postulante",
        organizacion="Estudio",
        email="ana@example.test",
        categoria="beta_tester",
        mensaje="Quiero probar",
        dark_social_source="",
        utm_source="",
        utm_medium="",
        utm_campaign="",
        utm_content="",
        utm_term="",
        referrer="",
        consent_accepted=True,
        policy_version="v1",
        accepted_at=now,
        created_at=now,
        updated_at=now,
        status="pending",
        admin_notes=None,
        reviewed_by=None,
        reviewed_at=None,
        invitation_token_id=None,
        email_status=None,
        email_sent_at=None,
        email_error=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _admin():
    return SimpleNamespace(id=uuid.uuid4(), email="admin@example.test", is_admin=True)


def _invitation(**kw):
    now = datetime.now(timezone.utc)
    base = dict(
        id=uuid.uuid4(),
        email="ana@example.test",
        token_hash="a" * 64,
        created_by=uuid.uuid4(),
        created_at=now,
        expires_at=now + timedelta(days=7),
        used_at=None,
        revoked_at=None,
        used_by=None,
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _clear_email_env(monkeypatch):
    for name in (
        "SMTP_HOST",
        "SMTP_PORT",
        "SMTP_USERNAME",
        "SMTP_PASSWORD",
        "SMTP_FROM_EMAIL",
        "SMTP_FROM_NAME",
        "SMTP_USE_TLS",
        "SMTP_USE_SSL",
        "SMTP_TIMEOUT",
        "PUBLIC_APP_URL",
        "FRONTEND_URL",
    ):
        monkeypatch.delenv(name, raising=False)


def _set_email_env(monkeypatch):
    monkeypatch.setenv("PUBLIC_APP_URL", "https://beta.kognito.test")
    monkeypatch.setenv("SMTP_HOST", "smtp.kognito.test")
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("SMTP_FROM_EMAIL", "no-reply@kognito.test")
    monkeypatch.setenv("SMTP_FROM_NAME", "Kognito AI")
    monkeypatch.setenv("SMTP_USE_TLS", "true")
    monkeypatch.setenv("SMTP_USE_SSL", "false")


# ---------------------------------------------------------------------------
# 1. Guard admin y superficie sin secretos
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "endpoint",
    [
        "list_beta_requests",
        "get_beta_request",
        "approve_beta_request",
        "resend_beta_request",
        "reject_beta_request",
    ],
)
def test_beta_admin_endpoints_require_admin_guard(endpoint):
    src = inspect.getsource(getattr(admin_beta_module, endpoint))
    assert "get_current_admin_account" in src


def test_beta_admin_schemas_never_expose_token_fields():
    fields = set(admin_beta_module.BetaRequestItem.model_fields.keys())
    action_fields = set(admin_beta_module.BetaRequestActionResponse.model_fields.keys())
    for forbidden in ("token_plain", "invite_token", "token_hash", "invitation_token"):
        assert forbidden not in fields
        assert forbidden not in action_fields
    assert {"id", "email", "status", "email_status"} <= fields
    assert {"ok", "id", "status", "message"} <= action_fields


def test_beta_admin_module_does_not_reference_plaintext_token():
    src = inspect.getsource(admin_beta_module)
    assert "token_plain" not in src
    assert "token_hash" not in src
    assert "invite_token" not in src


def test_forms_beta_leads_listing_is_admin_only():
    src = inspect.getsource(forms_module.list_beta_leads)
    assert "get_current_admin_account" in src
    # El endpoint público de postulación no debe pedir auth.
    create_src = inspect.getsource(forms_module.create_beta_lead)
    assert "get_current_admin_account" not in create_src


def test_admin_beta_routes_registered_in_app():
    from api.main import app

    schema = app.openapi()
    paths = schema.get("paths") or {}
    base = "/api/admin/beta-requests"
    assert base in paths
    assert f"{base}/{{lead_id}}" in paths
    for action in ("approve", "resend", "reject"):
        assert f"{base}/{{lead_id}}/{action}" in paths


# ---------------------------------------------------------------------------
# 2. Correo transaccional: composición, fail-closed y sin fugas en logs
# ---------------------------------------------------------------------------


def test_email_config_missing_fails_closed_without_env(monkeypatch):
    _clear_email_env(monkeypatch)
    missing = email_module.email_config_missing()
    assert "SMTP_HOST" in missing
    assert "SMTP_FROM_EMAIL" in missing
    assert "PUBLIC_APP_URL" in missing
    assert email_module.is_email_configured() is False


def test_email_config_ok_with_env(monkeypatch):
    _clear_email_env(monkeypatch)
    _set_email_env(monkeypatch)
    assert email_module.email_config_missing() == []
    assert email_module.is_email_configured() is True


def test_compose_beta_approval_email_contains_code_and_link(monkeypatch):
    _clear_email_env(monkeypatch)
    monkeypatch.setenv("PUBLIC_APP_URL", "https://beta.kognito.test/")
    token = "tok_ABC-123_xyz"
    expires = datetime.now(timezone.utc) + timedelta(days=7)
    subject, text, body_html = email_module.compose_beta_approval_email(
        nombre="Ana <script>",
        email="ana@example.test",
        token_plain=token,
        expires_at=expires,
    )
    expected_link = f"https://beta.kognito.test/register?invite={token}"
    assert "beta cerrada" in subject.lower()
    assert token in text
    assert expected_link in text
    assert token in body_html
    assert expected_link in body_html
    assert "<script>" not in body_html
    assert "&lt;script&gt;" in body_html
    assert "ana@example.test" in text


@pytest.mark.asyncio
async def test_send_email_not_configured_returns_fail_closed(monkeypatch):
    _clear_email_env(monkeypatch)

    def _boom(**kwargs):
        raise AssertionError("no debe intentar SMTP sin configuración")

    monkeypatch.setattr(email_module, "_send_sync", _boom)
    result = await email_module.send_beta_approval_email(
        to_email="ana@example.test",
        nombre="Ana",
        token_plain="tok_secret",
    )
    assert result.ok is False
    assert result.error == "smtp_not_configured"


def test_send_sync_builds_message_and_does_not_log_secrets(monkeypatch, caplog):
    _clear_email_env(monkeypatch)
    _set_email_env(monkeypatch)
    monkeypatch.setenv("SMTP_USERNAME", "smtp-user")
    monkeypatch.setenv("SMTP_PASSWORD", "smtp-password-secret")

    sent = {}

    class _FakeSMTP:
        def __init__(self, host, port, timeout=None):
            sent["host"] = host
            sent["port"] = port

        def starttls(self):
            sent["tls"] = True

        def login(self, username, password):
            sent["login"] = (username, password)

        def send_message(self, msg):
            sent["from"] = msg["From"]
            sent["to"] = msg["To"]
            sent["subject"] = msg["Subject"]
            sent["msg"] = msg

        def quit(self):
            sent["quit"] = True

    monkeypatch.setattr(email_module.smtplib, "SMTP", _FakeSMTP)

    token = "tok_plain_secret_value"
    subject, body_text, body_html = email_module.compose_beta_approval_email(
        nombre="Ana",
        email="ana@example.test",
        token_plain=token,
    )
    cfg = email_module.smtp_settings()
    with caplog.at_level(logging.DEBUG):
        result = email_module._send_sync(
            to_email="ana@example.test",
            subject=subject,
            body_text=body_text,
            body_html=body_html,
            cfg=cfg,
        )
    assert result.ok is True
    assert sent["host"] == "smtp.kognito.test"
    assert sent["port"] == 587
    assert sent["tls"] is True
    assert sent["login"] == ("smtp-user", "smtp-password-secret")
    plain_body = sent["msg"].get_body(preferencelist=("plain",)).get_content()
    html_body = sent["msg"].get_body(preferencelist=("html",)).get_content()
    assert token in plain_body
    assert "https://beta.kognito.test/register?invite=" in plain_body
    assert token in html_body
    assert sent["quit"] is True
    assert token not in caplog.text
    assert "smtp-password-secret" not in caplog.text


def test_send_sync_failure_logs_exception_type_not_secrets(monkeypatch, caplog):
    _clear_email_env(monkeypatch)
    _set_email_env(monkeypatch)
    monkeypatch.setenv("SMTP_USERNAME", "smtp-user")
    monkeypatch.setenv("SMTP_PASSWORD", "smtp-password-secret")

    class _FailingSMTP:
        def __init__(self, *args, **kwargs):
            pass

        def starttls(self):
            raise OSError("token=tok_secret smtp-password-secret")

    monkeypatch.setattr(email_module.smtplib, "SMTP", _FailingSMTP)
    cfg = email_module.smtp_settings()
    with caplog.at_level(logging.DEBUG):
        result = email_module._send_sync(
            to_email="ana@example.test",
            subject="s",
            body_text="tok_secret",
            body_html="<p>tok_secret</p>",
            cfg=cfg,
        )
    assert result.ok is False
    assert result.error == "smtp_error:OSError"
    assert "tok_secret" not in caplog.text
    assert "smtp-password-secret" not in caplog.text


def test_review_and_email_modules_never_log_plaintext_token():
    for module in (review_module, email_module, admin_beta_module):
        for lineno, line in enumerate(inspect.getsource(module).splitlines(), 1):
            stripped = line.strip()
            if "logger." in stripped or "print(" in stripped:
                assert "token_plain" not in stripped, f"{module.__name__}:{lineno}"
                assert "token_hash" not in stripped, f"{module.__name__}:{lineno}"


# ---------------------------------------------------------------------------
# 3. Lógica de revisión: fail-closed, approve, reject, resend
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_approve_fails_closed_when_email_not_configured(monkeypatch):
    _clear_email_env(monkeypatch)
    lead = _lead()
    db = _FakeDB(lead=lead)

    with pytest.raises(review_module.BetaReviewError) as exc:
        await review_module.approve_beta_lead(db, lead_id=lead.id, admin=_admin())

    assert exc.value.status_code == 503
    assert "SMTP_HOST" in exc.value.detail
    # No se tocó la BD ni se emitió token.
    assert lead.status == "pending"
    assert lead.invitation_token_id is None
    assert db.added == []
    assert db.commits == 0


@pytest.mark.asyncio
async def test_approve_creates_hashed_invitation_and_sends_email(monkeypatch):
    _clear_email_env(monkeypatch)
    _set_email_env(monkeypatch)
    lead = _lead()
    db = _FakeDB(lead=lead)
    admin = _admin()
    captured = {}

    async def fake_send(**kwargs):
        captured.update(kwargs)
        return email_module.EmailSendResult(ok=True)

    outcome = await review_module.approve_beta_lead(
        db, lead_id=lead.id, admin=admin, send_email=fake_send
    )

    assert outcome.lead is lead
    assert lead.status == "approved"
    assert lead.reviewed_by == admin.id
    assert lead.reviewed_at is not None
    assert lead.invitation_token_id == outcome.invitation.id
    assert lead.email_status == "sent"
    assert lead.email_error is None
    assert outcome.email.ok is True
    assert outcome.email_sent is True
    assert len(db.added) == 1
    invitation = db.added[0]
    assert invitation.token_hash != outcome.token_plain
    from api.invitations import hash_invite_token

    assert invitation.token_hash == hash_invite_token(outcome.token_plain)
    assert invitation.email == "ana@example.test"
    assert captured["to_email"] == "ana@example.test"
    assert captured["token_plain"] == outcome.token_plain
    assert captured["expires_at"] == invitation.expires_at
    assert db.commits == 2


@pytest.mark.asyncio
async def test_approve_marks_email_failed_but_keeps_approved(monkeypatch):
    _clear_email_env(monkeypatch)
    _set_email_env(monkeypatch)
    lead = _lead()
    db = _FakeDB(lead=lead)

    async def fake_send(**kwargs):
        return email_module.EmailSendResult(ok=False, error="smtp_error:OSError")

    outcome = await review_module.approve_beta_lead(
        db, lead_id=lead.id, admin=_admin(), send_email=fake_send
    )
    assert lead.status == "approved"
    assert lead.email_status == "failed"
    assert lead.email_sent_at is None
    assert lead.email_error == "smtp_error:OSError"
    assert outcome.email.ok is False
    assert outcome.email_sent is False


@pytest.mark.asyncio
async def test_approve_rejects_already_reviewed_and_existing_account(monkeypatch):
    _clear_email_env(monkeypatch)
    _set_email_env(monkeypatch)

    reviewed = _lead(status="approved")
    with pytest.raises(review_module.BetaReviewError) as exc:
        await review_module.approve_beta_lead(
            _FakeDB(lead=reviewed), lead_id=reviewed.id, admin=_admin()
        )
    assert exc.value.status_code == 409

    pending = _lead()
    with pytest.raises(review_module.BetaReviewError) as exc:
        await review_module.approve_beta_lead(
            _FakeDB(lead=pending, account_exists=True), lead_id=pending.id, admin=_admin()
        )
    assert exc.value.status_code == 409
    assert pending.status == "pending"


@pytest.mark.asyncio
async def test_reject_sets_status_and_notes_and_blocks_double_review():
    import core.beta_request_review as mod

    lead = _lead()
    db = _FakeDB(lead=lead)
    admin = _admin()
    outcome = await mod.reject_beta_lead(
        db, lead_id=lead.id, admin=admin, admin_notes="  Perfil fuera de alcance  "
    )
    assert outcome.lead is lead
    assert lead.status == "rejected"
    assert lead.admin_notes == "Perfil fuera de alcance"
    assert lead.reviewed_by == admin.id
    assert db.commits == 1

    with pytest.raises(mod.BetaReviewError) as exc:
        await mod.reject_beta_lead(db, lead_id=lead.id, admin=admin)
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_resend_revokes_previous_and_emits_new_token(monkeypatch):
    _clear_email_env(monkeypatch)
    _set_email_env(monkeypatch)
    previous = _invitation()
    lead = _lead(status="approved", invitation_token_id=previous.id)
    db = _FakeDB(lead=lead, invitation=previous)
    sent = []

    async def fake_send(**kwargs):
        sent.append(kwargs)
        return email_module.EmailSendResult(ok=True)

    outcome = await review_module.resend_beta_approval(
        db, lead_id=lead.id, admin=_admin(), send_email=fake_send
    )
    assert previous.revoked_at is not None
    assert lead.invitation_token_id == outcome.invitation.id
    assert lead.invitation_token_id != previous.id
    assert outcome.invitation.token_hash != outcome.token_plain
    assert lead.email_status == "sent"
    assert len(sent) == 1
    assert sent[0]["token_plain"] == outcome.token_plain


@pytest.mark.asyncio
async def test_resend_blocks_used_invitation_and_non_approved(monkeypatch):
    _clear_email_env(monkeypatch)
    _set_email_env(monkeypatch)

    used_prev = _invitation(used_at=datetime.now(timezone.utc))
    lead = _lead(status="approved", invitation_token_id=used_prev.id)
    with pytest.raises(review_module.BetaReviewError) as exc:
        await review_module.resend_beta_approval(
            _FakeDB(lead=lead, invitation=used_prev),
            lead_id=lead.id,
            admin=_admin(),
            send_email=lambda **kwargs: None,
        )
    assert exc.value.status_code == 409

    pending = _lead(status="pending")
    with pytest.raises(review_module.BetaReviewError) as exc:
        await review_module.resend_beta_approval(
            _FakeDB(lead=pending),
            lead_id=pending.id,
            admin=_admin(),
            send_email=lambda **kwargs: None,
        )
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_resend_fails_closed_when_email_not_configured(monkeypatch):
    _clear_email_env(monkeypatch)
    lead = _lead(status="approved")
    with pytest.raises(review_module.BetaReviewError) as exc:
        await review_module.resend_beta_approval(
            _FakeDB(lead=lead), lead_id=lead.id, admin=_admin()
        )
    assert exc.value.status_code == 503
