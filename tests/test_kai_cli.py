"""Tests unitarios para los módulos del CLI de Kognito AI (`cli/`)."""

import base64
import json
import sys
import types
from pathlib import Path

import pytest

from kai_cli import config as cli_config


def test_update_config_preserves_existing_keys(tmp_path, monkeypatch):
    cfg_dir = tmp_path / ".kognito"
    cfg_file = cfg_dir / "config.json"
    monkeypatch.setattr(cli_config, "CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(cli_config, "CONFIG_FILE", cfg_file)

    cli_config.update_config(api_url="http://example.com:8889", token="tok_123")
    cli_config.update_config(default_workspace_name="Trabajo")

    loaded = cli_config.load_config()
    assert loaded["api_url"] == "http://example.com:8889"
    assert loaded["token"] == "tok_123"
    assert loaded["default_workspace_name"] == "Trabajo"

    cli_config.update_config(token=None)
    loaded_after_logout = cli_config.load_config()
    assert "token" not in loaded_after_logout
    assert loaded_after_logout["api_url"] == "http://example.com:8889"


def test_get_account_id_from_jwt(tmp_path, monkeypatch):
    cfg_dir = tmp_path / ".kognito"
    cfg_file = cfg_dir / "config.json"
    monkeypatch.setattr(cli_config, "CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(cli_config, "CONFIG_FILE", cfg_file)

    header = base64.urlsafe_b64encode(b'{"alg":"HS256"}').decode().rstrip("=")
    payload = base64.urlsafe_b64encode(json.dumps({"sub": "acc-42", "exp": 9999999999}).encode()).decode().rstrip("=")
    fake_jwt = f"{header}.{payload}.sig"
    cli_config.update_config(token=fake_jwt)

    assert cli_config.get_account_id() == "acc-42"
    assert cli_config.get_token_expiry() == 9999999999


def test_is_dangerous_command():
    assert cli_config.is_dangerous_command("rm -rf /tmp/test")
    assert cli_config.is_dangerous_command("DROP TABLE users")
    assert not cli_config.is_dangerous_command("ls -la")
    assert not cli_config.is_dangerous_command("git status")


def test_clean_pty_output_strips_ansi_and_handles_cr(monkeypatch):
    # Evitar requerir prompt_toolkit/rich si no estuvieran en este venv
    if "kai_cli.ui" not in sys.modules:
        fake_ui = types.ModuleType("kai_cli.ui")
        fake_ui.console = None
        monkeypatch.setitem(sys.modules, "kai_cli.ui", fake_ui)
    if "kai_cli.client" not in sys.modules:
        fake_client = types.ModuleType("kai_cli.client")
        fake_client.AsyncKognitoClient = object
        monkeypatch.setitem(sys.modules, "kai_cli.client", fake_client)

    from kai_cli.pty_terminal import clean_pty_output

    raw = "\x1b[32mOK\x1b[0m\r\nProgreso 10%\rProgreso 100%\r\n"
    cleaned = clean_pty_output(raw)
    assert cleaned == "OK\nProgreso 100%\n"


def test_parse_remote_mentions_variants():
    from kai_cli.attachments import parse_remote_mentions

    msg = (
        'Compara @kb:manual_2026.pdf, @kb:"Plan Estratégico 2026.pdf" '
        "con @cloud:'Informe Final.docx' y @oo:presupuesto.xlsx además de @./local.txt"
    )
    mentions = parse_remote_mentions(msg)
    assert mentions == [
        ("kb", "manual_2026.pdf"),
        ("kb", "Plan Estratégico 2026.pdf"),
        ("cloud", "Informe Final.docx"),
        ("cloud", "presupuesto.xlsx"),
    ]


def test_to_rag_context_item_formats_kb_and_onlyoffice():
    from kai_cli.attachments import normalize_cloud_doc, normalize_kb_doc, to_rag_context_item

    kb_item = normalize_kb_doc(
        {
            "document_id": "11111111-1111-1111-1111-111111111111",
            "file_name": "arquitectura.pdf",
            "title": "Arquitectura Kognito",
            "topic": "Ingeniería",
        }
    )
    rag_kb = to_rag_context_item(kb_item)
    assert rag_kb == {
        "type": "document",
        "id": "11111111-1111-1111-1111-111111111111",
        "name": "Arquitectura Kognito",
        "title": "Arquitectura Kognito",
        "topic": "Ingeniería",
        "file_name": "arquitectura.pdf",
    }

    cloud_item = normalize_cloud_doc(
        {
            "id": "22222222-2222-2222-2222-222222222222",
            "filename": "Informe Trimestral.docx",
            "extension": "docx",
        }
    )
    rag_cloud = to_rag_context_item(cloud_item)
    assert rag_cloud == {
        "type": "document",
        "id": "22222222-2222-2222-2222-222222222222",
        "name": "[OnlyOffice] Informe Trimestral.docx",
        "title": "Informe Trimestral.docx",
        "topic": "OnlyOffice",
        "file_name": "Informe Trimestral.docx",
    }


def test_remote_file_catalog_search_resolve_and_merge():
    from kai_cli.attachments import RemoteFileCatalog, merge_attachments, normalize_cloud_doc, normalize_kb_doc

    kb_docs = [
        normalize_kb_doc({"document_id": "aaaa1111-0000", "file_name": "contrato_a.pdf", "title": "Contrato A", "topic": "Legal"}),
        normalize_kb_doc({"document_id": "aaaa2222-0000", "file_name": "contrato_b.pdf", "title": "Contrato B", "topic": "Legal"}),
    ]
    cloud_docs = [
        normalize_cloud_doc({"id": "bbbb1111-0000", "filename": "Borrador Final.docx", "extension": "docx"}),
    ]
    catalog = RemoteFileCatalog(kb_docs=kb_docs, cloud_docs=cloud_docs)

    # Resolución única por ID prefix
    match, _ = catalog.resolve_one("aaaa1111", source="kb")
    assert match is not None and match["file_name"] == "contrato_a.pdf"

    # Ambigüedad cuando hay dos contratos
    match_amb, candidates = catalog.resolve_one("contrato", source="kb")
    assert match_amb is None
    assert len(candidates) == 2

    # Resolución exacta en nube OnlyOffice
    match_cloud, _ = catalog.resolve_one("Borrador Final.docx", source="cloud")
    assert match_cloud is not None and match_cloud["id"] == "bbbb1111-0000"

    # Deduplicación al combinar adjuntos
    merged = merge_attachments([match, match_cloud], [match])
    assert len(merged) == 2


def test_is_attachable_cloud_doc_filters_sync_artifacts():
    from kai_cli.attachments import is_attachable_cloud_doc

    assert is_attachable_cloud_doc({"filename": "Informe.docx", "extension": "docx"})
    assert is_attachable_cloud_doc({"filename": "Paper.PDF", "extension": "PDF"})
    assert is_attachable_cloud_doc({"filename": "datos.xlsx"})  # extensión inferida del nombre
    assert not is_attachable_cloud_doc({"filename": "85749D44-76CD-FFE1.xml", "extension": "xml"})
    assert not is_attachable_cloud_doc({"filename": "kick.wav", "extension": "wav"})
    assert not is_attachable_cloud_doc({"filename": "preset.nka", "extension": "nka"})


def test_expand_file_mentions_skips_remote_prefixes(tmp_path):
    pytest.importorskip("prompt_toolkit")
    from kai_cli.chat import expand_file_mentions

    local_file = tmp_path / "notas.txt"
    local_file.write_text("hola mundo", encoding="utf-8")

    enriched, attached = expand_file_mentions(
        f"Revisa @{local_file} junto a @kb:manual.pdf y @cloud:informe.docx"
    )
    assert attached == [str(local_file)]
    assert "hola mundo" in enriched


def test_kai_completer_suggests_remote_kb_and_cloud():
    pytest.importorskip("prompt_toolkit")
    from prompt_toolkit.completion import CompleteEvent
    from prompt_toolkit.document import Document

    from kai_cli.attachments import RemoteFileCatalog, normalize_cloud_doc, normalize_kb_doc
    from kai_cli.chat import KaiCompleter

    catalog = RemoteFileCatalog(
        kb_docs=[normalize_kb_doc({"document_id": "kb-1", "file_name": "Guía Usuario.pdf", "topic": "Docs"})],
        cloud_docs=[normalize_cloud_doc({"id": "oo-1", "filename": "Roadmap 2026.docx", "extension": "docx"})],
    )
    completer = KaiCompleter(catalog=catalog)
    event = CompleteEvent()

    # Al escribir @ sugiere @kb: y @cloud:
    at_texts = [c.text for c in completer.get_completions(Document("@"), event)]
    assert "@kb:" in at_texts
    assert "@cloud:" in at_texts

    # Al escribir @kb: sugiere el documento con comillas por tener espacio
    kb_texts = [c.text for c in completer.get_completions(Document("Analiza @kb:Gu"), event)]
    assert '@kb:"Guía Usuario.pdf"' in kb_texts

    # Al escribir @cloud: sugiere el archivo OnlyOffice
    cloud_texts = [c.text for c in completer.get_completions(Document("Edita @cloud:Road"), event)]
    assert '@cloud:"Roadmap 2026.docx"' in cloud_texts

    # Al escribir /attach cloud sugiere sin el prefijo @cloud:
    attach_texts = [c.text for c in completer.get_completions(Document("/attach cloud Road"), event)]
    assert '"Roadmap 2026.docx"' in attach_texts
