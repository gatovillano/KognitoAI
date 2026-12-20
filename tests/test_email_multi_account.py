import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from api.email_management.router import (
    create_config,
    get_messages,
    list_configs,
    send_email,
)
from api.email_management.schemas import EmailConfigCreate, EmailSendRequest
from api.email_management.service import EmailConfigError


def _make_cfg(account_id, label, color, provider, is_default=False, email_addr="u@example.com"):
    return SimpleNamespace(
        id=uuid.uuid4(),
        account_id=account_id,
        label=label,
        color=color,
        is_default=is_default,
        provider=provider,
        imap_server="imap.gmail.com" if provider == "google" else "imap.work.com",
        imap_port=993,
        imap_ssl=True,
        imap_user=email_addr,
        smtp_server="smtp.gmail.com" if provider == "google" else "smtp.work.com",
        smtp_port=465,
        smtp_ssl=True,
        smtp_user=email_addr,
        allow_agent_autonomous_send=False,
        autonomous_send_authorized_at=None,
    )


def test_create_two_accounts_and_list_configs():
    account_id = uuid.uuid4()
    stored = []

    class _FakeDB:
        def add(self, obj):
            if getattr(obj, "id", None) is None:
                obj.id = uuid.uuid4()
            stored.append(obj)

        async def flush(self):
            pass

        async def execute(self, stmt):
            return MagicMock()

        async def commit(self):
            pass

        async def refresh(self, obj):
            pass

    db = _FakeDB()
    fake_secrets = {}

    async def fake_set_secret(repo, uid, cfg_id, suffix, val, desc=None):
        fake_secrets[(str(cfg_id), suffix)] = val

    async def fake_get_secret(repo, uid, cfg, suffix):
        return fake_secrets.get((str(cfg.id), suffix))

    async def fake_list_configs(uid, _db):
        return sorted(stored, key=lambda c: (not c.is_default, c.label))

    with (
        patch("api.email_management.router.list_user_email_configs", side_effect=fake_list_configs),
        patch("api.email_management.router.set_email_secret", side_effect=fake_set_secret),
        patch("api.email_management.router.get_email_secret", side_effect=fake_get_secret),
        patch("api.email_management.router._unset_other_defaults", new=AsyncMock()),
    ):
        c1 = asyncio.run(
            create_config(
                EmailConfigCreate(
                    label="Gmail Personal",
                    color="#ea4335",
                    provider="google",
                    imap_user="me@gmail.com",
                    smtp_user="me@gmail.com",
                ),
                account_id=str(account_id),
                db=db,
            )
        )
        c2 = asyncio.run(
            create_config(
                EmailConfigCreate(
                    label="Trabajo",
                    color="#3b82f6",
                    provider="custom",
                    imap_server="imap.work.com",
                    imap_user="me@work.com",
                    imap_password="secret-imap",
                    smtp_server="smtp.work.com",
                    smtp_user="me@work.com",
                    smtp_password="secret-smtp",
                ),
                account_id=str(account_id),
                db=db,
            )
        )
        listed = asyncio.run(list_configs(account_id=str(account_id), db=db))

    assert c1.is_default is True
    assert c2.is_default is False
    assert c2.has_imap_password is True
    assert c2.has_smtp_password is True
    assert len(listed.configs) == 2
    assert listed.configs[0].label == "Gmail Personal"
    assert listed.configs[1].label == "Trabajo"


def test_unified_messages_merges_sorts_and_tolerates_partial_failure():
    account_id = uuid.uuid4()
    cfg_google = _make_cfg(account_id, "Gmail", "#ea4335", "google", True, "me@gmail.com")
    cfg_work = _make_cfg(account_id, "Trabajo", "#3b82f6", "custom", False, "me@work.com")
    cfg_broken = _make_cfg(account_id, "Cuenta Caída", "#f59e0b", "custom", False, "old@broken.com")

    async def fake_resolve_auth(uid, cfg, db, for_smtp=False):
        if cfg.id == cfg_broken.id:
            raise EmailConfigError("Contraseña IMAP vencida")
        return ("pass", None) if cfg.provider == "custom" else (None, "tok")

    def fake_fetch(cfg, password, folder, limit, offset, access_token):
        if cfg.id == cfg_google.id:
            return [
                {
                    "uid": "1",
                    "subject": "Más antiguo",
                    "from": "a@example.com",
                    "to": "me@gmail.com",
                    "date": "Mon, 5 Oct 2026 08:00:00 +0000",
                }
            ]
        return [
            {
                "uid": "2",
                "subject": "Más reciente",
                "from": "b@example.com",
                "to": "me@work.com",
                "date": "Mon, 5 Oct 2026 14:30:00 +0000",
            }
        ]

    with (
        patch(
            "api.email_management.router.list_user_email_configs",
            new=AsyncMock(return_value=[cfg_google, cfg_work, cfg_broken]),
        ),
        patch("api.email_management.router.resolve_email_auth", side_effect=fake_resolve_auth),
        patch("api.email_management.router.EmailClient.fetch_messages", side_effect=fake_fetch),
    ):
        res = asyncio.run(
            get_messages(
                config_id="all",
                folder="INBOX",
                limit=40,
                offset=0,
                account_id=str(account_id),
                db=MagicMock(),
            )
        )

    assert len(res["messages"]) == 2
    assert res["messages"][0]["subject"] == "Más reciente"
    assert res["messages"][0]["account_label"] == "Trabajo"
    assert res["messages"][0]["account_color"] == "#3b82f6"
    assert res["messages"][1]["subject"] == "Más antiguo"
    assert res["messages"][1]["account_label"] == "Gmail"
    assert res["messages"][1]["account_color"] == "#ea4335"
    assert len(res["account_errors"]) == 1
    assert res["account_errors"][0]["label"] == "Cuenta Caída"


def test_send_email_uses_selected_config_id():
    account_id = uuid.uuid4()
    cfg_work = _make_cfg(account_id, "Trabajo", "#3b82f6", "custom", False, "me@work.com")

    req = EmailSendRequest(
        to_email="client@acme.com",
        subject="Hola",
        body="Cuerpo",
        config_id=str(cfg_work.id),
    )

    with (
        patch(
            "api.email_management.router.get_user_email_config",
            new=AsyncMock(return_value=cfg_work),
        ) as mock_get_cfg,
        patch(
            "api.email_management.router.resolve_email_auth",
            new=AsyncMock(return_value=("smtp-pass", None)),
        ),
        patch("api.email_management.router.EmailClient.send_email") as mock_send,
    ):
        res = asyncio.run(
            send_email(
                req,
                account_id=str(account_id),
                db=MagicMock(),
            )
        )

    mock_get_cfg.assert_awaited_once()
    mock_send.assert_called_once_with(
        cfg_work, "smtp-pass", req.to_email, [], "Hola", "Cuerpo", None
    )
    assert res["status"] == "success"
    assert res["config_id"] == str(cfg_work.id)


def test_fetch_messages_uses_single_batch_fetch_and_preserves_newest_first():
    from api.email_management.client import EmailClient

    cfg = _make_cfg(uuid.uuid4(), "Trabajo", "#3b82f6", "custom", True, "me@work.com")
    fake_imap = MagicMock()

    def fake_uid(cmd, *args):
        if cmd == "search":
            return ("OK", [b"10 20 30"])
        if cmd == "fetch":
            # Servidor devuelve en orden ascendente (10, 20, 30) aunque pedimos 30,20,10
            return (
                "OK",
                [
                    (b"1 (UID 10 BODY[HEADER.FIELDS (SUBJECT FROM TO DATE)] {50}", b"Subject: Old\r\nFrom: a@x.com\r\nDate: Mon, 1 Oct 2026 08:00:00 +0000\r\n\r\n"),
                    b")",
                    (b"2 (UID 20 BODY[HEADER.FIELDS (SUBJECT FROM TO DATE)] {50}", b"Subject: Mid\r\nFrom: b@x.com\r\nDate: Mon, 2 Oct 2026 08:00:00 +0000\r\n\r\n"),
                    b")",
                    (b"3 (UID 30 BODY[HEADER.FIELDS (SUBJECT FROM TO DATE)] {50}", b"Subject: New\r\nFrom: c@x.com\r\nDate: Mon, 3 Oct 2026 08:00:00 +0000\r\n\r\n"),
                    b")",
                ],
            )
        return ("NO", [])

    fake_imap.uid.side_effect = fake_uid

    with patch.object(EmailClient, "get_imap_connection", return_value=fake_imap):
        msgs = EmailClient.fetch_messages(cfg, password="pw", folder="INBOX", limit=10)

    fetch_calls = [c for c in fake_imap.uid.call_args_list if c.args[0] == "fetch"]
    assert len(fetch_calls) == 1
    assert b"BODY.PEEK" in fetch_calls[0].args[2].encode("utf-8") if isinstance(fetch_calls[0].args[2], str) else True
    assert [m["uid"] for m in msgs] == ["30", "20", "10"]
    assert [m["subject"] for m in msgs] == ["New", "Mid", "Old"]


def test_fetch_message_detail_handles_none_payload_safely():
    from api.email_management.client import EmailClient

    cfg = _make_cfg(uuid.uuid4(), "Trabajo", "#3b82f6", "custom", True, "me@work.com")
    fake_imap = MagicMock()
    # Mensaje sin payload decodificable (multipart vacío / None)
    raw_msg = b"Subject: Sin cuerpo\r\nFrom: a@x.com\r\nTo: me@work.com\r\nContent-Type: text/plain\r\n\r\n"
    fake_imap.uid.return_value = ("OK", [(b"1 (RFC822 {80}", raw_msg)])

    fake_parsed = MagicMock()
    fake_parsed.get.side_effect = lambda k, d="": {"Subject": "Test <script>", "From": "a@x.com", "To": "me@work.com", "Date": ""}.get(k, d)
    fake_parsed.is_multipart.return_value = False
    fake_parsed.get_payload.return_value = None
    fake_parsed.get_content_charset.return_value = "utf-8"
    fake_parsed.get_content_type.return_value = "text/plain"

    with (
        patch.object(EmailClient, "get_imap_connection", return_value=fake_imap),
        patch("api.email_management.client.email.message_from_bytes", return_value=fake_parsed),
    ):
        detail = EmailClient.fetch_message_detail(cfg, password="pw", folder="INBOX", uid="1")

    assert detail["text"] == ""
    assert detail["subject"] == "Test <script>"


def test_send_email_escapes_html_tags_in_html_part():
    from api.email_management.client import EmailClient

    cfg = _make_cfg(uuid.uuid4(), "Trabajo", "#3b82f6", "custom", True, "me@work.com")
    fake_smtp = MagicMock()

    with patch.object(EmailClient, "get_smtp_connection", return_value=fake_smtp):
        EmailClient.send_email(
            cfg,
            password="pw",
            to="dest@example.com",
            subject="Alerta",
            body="Hola <script>alert('xss')</script>\n<b>Linea 2</b>",
        )

    import email as email_stdlib

    fake_smtp.sendmail.assert_called_once()
    raw_mime = fake_smtp.sendmail.call_args.args[2]
    parsed = email_stdlib.message_from_string(raw_mime)
    html_parts = [
        part.get_payload(decode=True).decode("utf-8")
        for part in parsed.walk()
        if part.get_content_type() == "text/html"
    ]
    assert len(html_parts) == 1
    assert "&lt;script&gt;alert(&#x27;xss&#x27;)&lt;/script&gt;<br>&lt;b&gt;Linea 2&lt;/b&gt;" in html_parts[0]
    assert "<script>" not in html_parts[0]
