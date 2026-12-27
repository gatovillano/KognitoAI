"""ElevenLabs → Kokoro: selección de motor, fallback y guardarraíl de cuota (sin red)."""
import asyncio
import time

from backend import tts


def _run(coro):
    return asyncio.run(coro)


def _fake_kokoro(calls):
    async def fake(text, voice, speed):
        calls.append(("kokoro", text, voice, speed))
        return b"KOKORO-AUDIO", "audio/wav"

    return fake


def _fake_elevenlabs(calls, result=b"ELEVENLABS-MP3"):
    async def fake(text, voice_id, speed, *args, **kwargs):
        calls.append(("elevenlabs", text, voice_id, speed))
        return result

    return fake


def _configure(monkeypatch, configured=True):
    monkeypatch.setattr(tts, "ELEVENLABS_ENABLED", True)
    monkeypatch.setattr(tts, "ELEVENLABS_API_KEY", "test-key" if configured else "")


def test_engine_kokoro_never_calls_elevenlabs(monkeypatch):
    _configure(monkeypatch)
    el_calls, ko_calls = [], []
    monkeypatch.setattr(tts, "_try_elevenlabs", _fake_elevenlabs(el_calls))
    monkeypatch.setattr(tts, "_synthesize_kokoro", _fake_kokoro(ko_calls))

    audio, ctype, engine = _run(
        tts.synthesize_speech(
            "Hola", kokoro_voice="ef_dora", elevenlabs_voice_id="el-voice",
            tts_engine="kokoro", speed=1.1,
        )
    )

    assert engine == "kokoro" and audio == b"KOKORO-AUDIO" and ctype == "audio/wav"
    assert el_calls == [] and len(ko_calls) == 1


def test_auto_without_elevenlabs_voice_uses_kokoro(monkeypatch):
    _configure(monkeypatch)
    el_calls, ko_calls = [], []
    monkeypatch.setattr(tts, "_try_elevenlabs", _fake_elevenlabs(el_calls))
    monkeypatch.setattr(tts, "_synthesize_kokoro", _fake_kokoro(ko_calls))

    _, _, engine = _run(
        tts.synthesize_speech("Hola", kokoro_voice="ef_dora", tts_engine="auto")
    )

    assert engine == "kokoro" and el_calls == []


def test_auto_without_api_key_uses_kokoro(monkeypatch):
    _configure(monkeypatch, configured=False)
    el_calls, ko_calls = [], []
    monkeypatch.setattr(tts, "_try_elevenlabs", _fake_elevenlabs(el_calls))
    monkeypatch.setattr(tts, "_synthesize_kokoro", _fake_kokoro(ko_calls))

    _, _, engine = _run(
        tts.synthesize_speech(
            "Hola", kokoro_voice="ef_dora", elevenlabs_voice_id="el-voice", tts_engine="auto"
        )
    )

    assert engine == "kokoro" and el_calls == []


def test_elevenlabs_success_is_used(monkeypatch):
    _configure(monkeypatch)
    el_calls, ko_calls = [], []
    monkeypatch.setattr(tts, "_try_elevenlabs", _fake_elevenlabs(el_calls))
    monkeypatch.setattr(tts, "_synthesize_kokoro", _fake_kokoro(ko_calls))

    audio, ctype, engine = _run(
        tts.synthesize_speech(
            "Hola", kokoro_voice="ef_dora", elevenlabs_voice_id="el-voice",
            tts_engine="auto", speed=1.0,
        )
    )

    assert engine == "elevenlabs" and audio == b"ELEVENLABS-MP3" and ctype == "audio/mpeg"
    assert ko_calls == []


def test_elevenlabs_failure_falls_back_to_kokoro(monkeypatch):
    """Cuota agotada (429), error de red, etc.: _try_elevenlabs devuelve None."""
    _configure(monkeypatch)
    el_calls, ko_calls = [], []
    monkeypatch.setattr(tts, "_try_elevenlabs", _fake_elevenlabs(el_calls, result=None))
    monkeypatch.setattr(tts, "_synthesize_kokoro", _fake_kokoro(ko_calls))

    audio, _, engine = _run(
        tts.synthesize_speech(
            "Hola", kokoro_voice="es-MX-DaliaNeural", elevenlabs_voice_id="el-voice",
            tts_engine="elevenlabs", speed=1.0,
        )
    )

    assert engine == "kokoro" and audio == b"KOKORO-AUDIO"
    assert ko_calls[0][2] == "es-MX-DaliaNeural"


def test_budget_does_not_block_elevenlabs_locally(monkeypatch, tmp_path):
    """El contador mensual es informativo: no bloquea llamadas a ElevenLabs."""
    usage_file = tmp_path / "usage.json"
    usage_file.write_text(
        '{"month": "%s", "chars": 9990}' % tts._current_month(), encoding="utf-8"
    )
    monkeypatch.setattr(tts, "ELEVENLABS_USAGE_FILE", str(usage_file))
    monkeypatch.setattr(tts, "ELEVENLABS_MONTHLY_CHAR_BUDGET", 10000)
    monkeypatch.setattr(tts, "_cooldown_until", 0.0)
    _configure(monkeypatch)

    called = []

    class _FakeResp:
        status_code = 200
        content = b"MP3-DATA"
        text = ""

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, **kwargs):
            called.append(url)
            return _FakeResp()

    monkeypatch.setattr(tts.httpx, "AsyncClient", _FakeClient)

    result = _run(tts._try_elevenlabs("x" * 20, "el-voice", 1.0))

    assert result == b"MP3-DATA"
    assert len(called) == 1


def test_cooldown_skips_elevenlabs_without_network(monkeypatch, tmp_path):
    monkeypatch.setattr(tts, "ELEVENLABS_USAGE_FILE", str(tmp_path / "usage.json"))
    monkeypatch.setattr(tts, "ELEVENLABS_MONTHLY_CHAR_BUDGET", 10000)
    monkeypatch.setattr(tts, "_cooldown_until", time.time() + 3600)

    result = _run(tts._try_elevenlabs("Hola", "el-voice", 1.0))

    assert result is None


def test_overlong_text_skips_elevenlabs(monkeypatch, tmp_path):
    monkeypatch.setattr(tts, "ELEVENLABS_USAGE_FILE", str(tmp_path / "usage.json"))
    monkeypatch.setattr(tts, "_cooldown_until", 0.0)
    monkeypatch.setattr(tts, "ELEVENLABS_MAX_CHARS_PER_REQUEST", 2500)

    result = _run(tts._try_elevenlabs("x" * 2501, "el-voice", 1.0))

    assert result is None


def test_explicit_account_key_used_even_without_env(monkeypatch):
    """La key configurada gráficamente (secreto de la cuenta) llega como `api_key`."""
    _configure(monkeypatch, configured=False)
    el_calls, ko_calls = [], []
    monkeypatch.setattr(tts, "_try_elevenlabs", _fake_elevenlabs(el_calls))
    monkeypatch.setattr(tts, "_synthesize_kokoro", _fake_kokoro(ko_calls))

    _, _, engine = _run(
        tts.synthesize_speech(
            "Hola", kokoro_voice="ef_dora", elevenlabs_voice_id="el-voice",
            tts_engine="auto", api_key="sk-from-ui",
        )
    )

    assert engine == "elevenlabs"
    assert el_calls and el_calls[0][2] == "el-voice"


def test_usage_is_tracked_per_account(monkeypatch, tmp_path):
    usage_file = tmp_path / "usage.json"
    monkeypatch.setattr(tts, "ELEVENLABS_USAGE_FILE", str(usage_file))
    monkeypatch.setattr(tts, "ELEVENLABS_MONTHLY_CHAR_BUDGET", 10000)
    _configure(monkeypatch)

    _run(tts._charge_usage(100, "account-a"))
    _run(tts._charge_usage(5, "account-b"))

    # Formato nuevo por cuentas, y el legado {"chars"} seguiría contando como global.
    assert tts._load_usage("account-a")["chars"] == 100
    assert tts._load_usage("account-b")["chars"] == 5
    assert tts._load_usage()["chars"] == 0
    assert tts.elevenlabs_status(api_key="sk-x", usage_account="account-a")["chars_used_month"] == 100
    assert tts.elevenlabs_status(api_key="sk-x", usage_account="account-a")["configured"] is True


def test_status_reports_local_usage(monkeypatch, tmp_path):
    usage_file = tmp_path / "usage.json"
    usage_file.write_text(
        '{"month": "%s", "chars": 1234}' % tts._current_month(), encoding="utf-8"
    )
    monkeypatch.setattr(tts, "ELEVENLABS_USAGE_FILE", str(usage_file))
    monkeypatch.setattr(tts, "ELEVENLABS_MONTHLY_CHAR_BUDGET", 10000)
    monkeypatch.setattr(tts, "_cooldown_until", 0.0)
    _configure(monkeypatch)

    status = tts.elevenlabs_status()

    assert status["configured"] is True
    assert status["chars_used_month"] == 1234
    assert status["chars_remaining_month"] == 8766
