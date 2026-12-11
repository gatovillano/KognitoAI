import asyncio
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from skills.email_skill.scripts.email_tools import (
    MAX_EMAIL_BODY_CHARS,
    ListEmailFoldersTool,
    ListEmailsTool,
    ReadEmailTool,
    SendEmailTool,
)


class _DummyDBSession:
    def __init__(self, _session_factory):
        self.db = MagicMock()

    async def __aenter__(self):
        return self.db

    async def __aexit__(self, exc_type, exc, tb):
        return False


def _make_config(label: str = "Gmail Personal", provider: str = "google", allow_autonomous: bool = False):
    return SimpleNamespace(
        id=uuid.uuid4(),
        account_id=uuid.uuid4(),
        label=label,
        color="#ea4335" if provider == "google" else "#6366f1",
        is_default=True,
        provider=provider,
        imap_server="imap.gmail.com" if provider == "google" else "imap.work.com",
        imap_port=993,
        imap_ssl=True,
        imap_user="user@gmail.com" if provider == "google" else "user@work.com",
        smtp_server="smtp.gmail.com" if provider == "google" else "smtp.work.com",
        smtp_port=465,
        smtp_ssl=True,
        smtp_user="user@gmail.com" if provider == "google" else "user@work.com",
        allow_agent_autonomous_send=allow_autonomous,
    )


def test_send_email_blocked_when_autonomous_disabled():
    account_id = str(uuid.uuid4())
    tool = SendEmailTool(account_id=account_id)
    config = _make_config(label="Trabajo", provider="custom", allow_autonomous=False)

    with (
        patch("skills.email_skill.scripts.email_tools.DBSession", _DummyDBSession),
        patch(
            "skills.email_skill.scripts.email_tools.resolve_email_config_by_selector",
            new=AsyncMock(return_value=config),
        ),
        patch(
            "skills.email_skill.scripts.email_tools.EmailClient.send_email"
        ) as mock_send,
    ):
        result = asyncio.run(
            tool._arun(
                to_email="dest@example.com",
                subject="Propuesta",
                body="Hola, te comparto la propuesta.",
                from_account="trabajo",
            )
        )

    mock_send.assert_not_called()
    assert "bloqueado" in result.lower()
    assert "Trabajo" in result
    assert "Correo → Configuración" in result
    assert "dest@example.com" in result


def test_send_email_succeeds_when_autonomous_enabled():
    account_id = str(uuid.uuid4())
    tool = SendEmailTool(account_id=account_id)
    config = _make_config(label="Gmail Personal", provider="google", allow_autonomous=True)

    with (
        patch("skills.email_skill.scripts.email_tools.DBSession", _DummyDBSession),
        patch(
            "skills.email_skill.scripts.email_tools.resolve_email_config_by_selector",
            new=AsyncMock(return_value=config),
        ),
        patch(
            "skills.email_skill.scripts.email_tools.resolve_email_auth",
            new=AsyncMock(return_value=(None, "fake-access-token")),
        ),
        patch(
            "skills.email_skill.scripts.email_tools.EmailClient.send_email"
        ) as mock_send,
    ):
        result = asyncio.run(
            tool._arun(
                to_email="dest@example.com",
                subject="Confirmación",
                body="Nos vemos mañana.",
                cc_emails=["cc@example.com"],
                from_account=str(config.id),
            )
        )

    mock_send.assert_called_once_with(
        config,
        None,
        "dest@example.com",
        ["cc@example.com"],
        "Confirmación",
        "Nos vemos mañana.",
        "fake-access-token",
    )
    assert "enviado exitosamente" in result.lower()
    assert "Gmail Personal" in result
    assert "fake-access-token" not in result


def test_list_emails_unified_returns_account_label_and_config_id():
    account_id = str(uuid.uuid4())
    tool = ListEmailsTool(account_id=account_id)
    cfg_gmail = _make_config(label="Gmail Personal", provider="google")
    cfg_work = _make_config(label="Trabajo", provider="custom")

    def fake_fetch(cfg, *args, **kwargs):
        if cfg.id == cfg_gmail.id:
            return [
                {
                    "uid": "101",
                    "subject": "Correo Gmail antiguo",
                    "from": "a@gmail.com",
                    "to": "user@gmail.com",
                    "date": "Mon, 5 Oct 2026 09:00:00 +0000",
                }
            ]
        return [
            {
                "uid": "202",
                "subject": "Correo Trabajo reciente",
                "from": "boss@work.com",
                "to": "user@work.com",
                "date": "Mon, 5 Oct 2026 12:00:00 +0000",
            }
        ]

    with (
        patch("skills.email_skill.scripts.email_tools.DBSession", _DummyDBSession),
        patch(
            "skills.email_skill.scripts.email_tools.list_user_email_configs",
            new=AsyncMock(return_value=[cfg_gmail, cfg_work]),
        ),
        patch(
            "skills.email_skill.scripts.email_tools.resolve_email_auth",
            new=AsyncMock(return_value=(None, "fake-access-token")),
        ),
        patch(
            "skills.email_skill.scripts.email_tools.EmailClient.fetch_messages",
            side_effect=fake_fetch,
        ),
    ):
        result = asyncio.run(tool._arun(folder="INBOX", limit=10, account_filter="all"))

    assert "Cuenta: Trabajo" in result
    assert f"config_id: {cfg_work.id}" in result
    assert "Cuenta: Gmail Personal" in result
    assert result.index("Correo Trabajo reciente") < result.index("Correo Gmail antiguo")


def test_read_email_truncates_large_body_and_lists_attachments():
    account_id = str(uuid.uuid4())
    tool = ReadEmailTool(account_id=account_id)
    config = _make_config()
    huge_text = "A" * (MAX_EMAIL_BODY_CHARS + 500)
    sample_detail = {
        "uid": "101",
        "subject": "Reporte extenso",
        "from": "boss@acme.com",
        "to": "user@gmail.com",
        "date": "Mon, 5 Oct 2026 11:00:00 +0000",
        "text": huge_text,
        "html": "",
        "attachments": [{"filename": "reporte.pdf", "content_type": "application/pdf", "size": 1024}],
    }

    with (
        patch("skills.email_skill.scripts.email_tools.DBSession", _DummyDBSession),
        patch(
            "skills.email_skill.scripts.email_tools.resolve_email_config_by_selector",
            new=AsyncMock(return_value=config),
        ),
        patch(
            "skills.email_skill.scripts.email_tools.resolve_email_auth",
            new=AsyncMock(return_value=(None, "fake-access-token")),
        ),
        patch(
            "skills.email_skill.scripts.email_tools.EmailClient.fetch_message_detail",
            return_value=sample_detail,
        ),
    ):
        result = asyncio.run(tool._arun(message_uid="101", folder="INBOX", config_id=str(config.id)))

    assert "Reporte extenso" in result
    assert "reporte.pdf" in result
    assert "Contenido truncado" in result
    assert len(result) < MAX_EMAIL_BODY_CHARS + 1000


def test_list_email_folders_returns_formatted_list():
    account_id = str(uuid.uuid4())
    tool = ListEmailFoldersTool(account_id=account_id)
    config = _make_config(label="Gmail Personal")

    with (
        patch("skills.email_skill.scripts.email_tools.DBSession", _DummyDBSession),
        patch(
            "skills.email_skill.scripts.email_tools.resolve_email_config_by_selector",
            new=AsyncMock(return_value=config),
        ),
        patch(
            "skills.email_skill.scripts.email_tools.resolve_email_auth",
            new=AsyncMock(return_value=(None, "fake-access-token")),
        ),
        patch(
            "skills.email_skill.scripts.email_tools.EmailClient.fetch_folders",
            return_value=["INBOX", "[Gmail]/Sent Mail"],
        ),
    ):
        result = asyncio.run(tool._arun(account_filter="gmail"))

    assert "INBOX" in result
    assert "[Gmail]/Sent Mail" in result
