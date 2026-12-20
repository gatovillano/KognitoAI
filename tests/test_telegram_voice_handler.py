import asyncio
import wave
from io import BytesIO
from types import SimpleNamespace

import pytest
from telegram.ext import ApplicationHandlerStop

from telegram_gateway.handlers import message_handlers


def _make_silent_wav_bytes() -> bytes:
    buf = BytesIO()
    with wave.open(buf, "wb") as wav_out:
        wav_out.setnchannels(1)
        wav_out.setsampwidth(2)
        wav_out.setframerate(16000)
        wav_out.writeframes(b"\x00\x00" * 1600)
    return buf.getvalue()


def test_telegram_gateway_pyav_patch_supports_faster_whisper_decode():
    from faster_whisper.audio import decode_audio

    buf = BytesIO(_make_silent_wav_bytes())
    decoded = decode_audio(buf, sampling_rate=16000)
    assert decoded.shape == (1600,)


def test_voice_message_handler_transcribes_voice_and_forwards(monkeypatch):
    captured = {}

    class FakeFile:
        async def download_to_memory(self, out: BytesIO):
            out.write(_make_silent_wav_bytes())

    class FakeVoice:
        async def get_file(self):
            return FakeFile()

    class FakeModel:
        def transcribe(self, audio_io: BytesIO):
            assert len(audio_io.getvalue()) > 0
            return iter([SimpleNamespace(text=" Hola mundo "), SimpleNamespace(text=" desde telegram ")]), SimpleNamespace(language="es")

    async def fake_get_whisper_model():
        return FakeModel()

    async def fake_process_and_get_response(update, context, user_message, image_base64=None):
        captured["user_message"] = user_message

    async def fake_send_chat_action(chat_id, action):
        captured["chat_action"] = (chat_id, action)

    async def fake_reply_text(text):
        captured["reply_text"] = text

    monkeypatch.setattr(message_handlers, "get_whisper_model", fake_get_whisper_model)
    monkeypatch.setattr(message_handlers, "process_and_get_response", fake_process_and_get_response)

    message = SimpleNamespace(
        voice=FakeVoice(),
        audio=None,
        caption=None,
        from_user=SimpleNamespace(id=123),
        chat=SimpleNamespace(type="private"),
        chat_id=123,
        reply_text=fake_reply_text,
    )
    update = SimpleNamespace(message=message)
    context = SimpleNamespace(bot=SimpleNamespace(id=999, username="kognito_bot", send_chat_action=fake_send_chat_action))

    with pytest.raises(ApplicationHandlerStop):
        asyncio.run(message_handlers.voice_message_handler(update, context))

    assert captured["user_message"] == "Hola mundo desde telegram"
    assert "reply_text" not in captured


def test_voice_message_handler_transcribes_audio_attachment_with_caption(monkeypatch):
    captured = {}

    class FakeFile:
        async def download_to_memory(self, out: BytesIO):
            out.write(_make_silent_wav_bytes())

    class FakeAudio:
        async def get_file(self):
            return FakeFile()

    class FakeModel:
        def transcribe(self, audio_io: BytesIO):
            return iter([SimpleNamespace(text="contenido del audio")]), SimpleNamespace(language="es")

    async def fake_get_whisper_model():
        return FakeModel()

    async def fake_process_and_get_response(update, context, user_message, image_base64=None):
        captured["user_message"] = user_message

    async def fake_send_chat_action(chat_id, action):
        pass

    async def fake_reply_text(text):
        captured["reply_text"] = text

    monkeypatch.setattr(message_handlers, "get_whisper_model", fake_get_whisper_model)
    monkeypatch.setattr(message_handlers, "process_and_get_response", fake_process_and_get_response)

    message = SimpleNamespace(
        voice=None,
        audio=FakeAudio(),
        caption="Resume esto:",
        from_user=SimpleNamespace(id=123),
        chat=SimpleNamespace(type="private"),
        chat_id=123,
        reply_text=fake_reply_text,
    )
    update = SimpleNamespace(message=message)
    context = SimpleNamespace(bot=SimpleNamespace(id=999, username="kognito_bot", send_chat_action=fake_send_chat_action))

    with pytest.raises(ApplicationHandlerStop):
        asyncio.run(message_handlers.voice_message_handler(update, context))

    assert captured["user_message"] == "Resume esto:\n\ncontenido del audio"
    assert "reply_text" not in captured
