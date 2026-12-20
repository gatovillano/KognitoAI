import base64
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from backend.orchestrator import _serialize_attachments_for_storage
from backend.schemas import DirectMessageOut, MeetingTurnOut
from backend.unified_thread import (
    chat_message_to_call_turn,
    serialize_call_turn,
    serialize_chat_message,
    turn_to_chat_message,
)


def test_serialize_attachments_for_storage_strips_document_text_and_keeps_image():
    # PNG 1x1 válido en base64
    tiny_png_b64 = (
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    items = _serialize_attachments_for_storage(
        [
            {
                "id": "img-1",
                "kind": "image",
                "filename": "captura.png",
                "mime_type": "image/png",
                "image_base64": tiny_png_b64,
                "size_bytes": len(base64.b64decode(tiny_png_b64)),
            },
            {
                "id": "doc-1",
                "kind": "document",
                "filename": "contrato.pdf",
                "mime_type": "application/pdf",
                "extracted_text": "Texto confidencial largo que no debe ir en el JSON de UI",
                "chars": 55,
                "size_bytes": 12040,
            },
        ]
    )

    assert len(items) == 2
    img = items[0]
    assert img["kind"] == "image"
    assert img["filename"] == "captura.png"
    assert img["image_base64"]
    assert img["mime_type"] == "image/png"

    doc = items[1]
    assert doc["kind"] == "document"
    assert doc["filename"] == "contrato.pdf"
    assert doc["mime_type"] == "application/pdf"
    assert doc["chars"] == 55
    assert doc["size_bytes"] == 12040
    assert "extracted_text" not in doc


def test_schemas_coerce_null_attachments_to_empty_list():
    now = datetime.now(timezone.utc)
    turn_obj = SimpleNamespace(
        id=uuid4(),
        meeting_id=uuid4(),
        speaker_type="user",
        agent_id=None,
        speaker_name="Tú",
        speaker_role="Fundador",
        content="Hola",
        artifact_markdown=None,
        attachments=None,
        voice_id=None,
        channel="call",
        created_at=now,
    )
    turn_out = MeetingTurnOut.model_validate(turn_obj, from_attributes=True)
    assert turn_out.attachments == []

    msg_obj = SimpleNamespace(
        id=uuid4(),
        company_id=uuid4(),
        agent_id=uuid4(),
        thread_id=uuid4(),
        speaker_agent_id=None,
        role="user",
        content="Hola",
        artifact_markdown=None,
        attachments=None,
        channel="chat",
        created_at=now,
    )
    msg_out = DirectMessageOut.model_validate(msg_obj, from_attributes=True)
    assert msg_out.attachments == []


def test_unified_thread_preserves_attachments_across_chat_and_call():
    now = datetime.now(timezone.utc)
    sample_att = [{"id": "a1", "kind": "document", "filename": "presupuesto.xlsx"}]
    thread = SimpleNamespace(id=uuid4(), company_id=uuid4(), agent_id=uuid4())

    msg = SimpleNamespace(
        id=uuid4(),
        company_id=thread.company_id,
        agent_id=thread.agent_id,
        thread_id=thread.id,
        speaker_agent_id=None,
        role="user",
        content="Revisa esto",
        artifact_markdown=None,
        attachments=sample_att,
        created_at=now,
    )
    turn = SimpleNamespace(
        id=uuid4(),
        meeting_id=uuid4(),
        speaker_type="user",
        agent_id=None,
        speaker_name="Tú",
        speaker_role="Fundador",
        content="Revisa esto",
        artifact_markdown=None,
        attachments=sample_att,
        voice_id=None,
        created_at=now,
    )

    assert serialize_chat_message(msg)["attachments"] == sample_att
    assert turn_to_chat_message(turn, thread)["attachments"] == sample_att
    assert serialize_call_turn(turn)["attachments"] == sample_att
    assert chat_message_to_call_turn(msg, turn.meeting_id, {})["attachments"] == sample_att
