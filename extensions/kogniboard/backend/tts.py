"""Síntesis de voz de KogniBoard: ElevenLabs (si está configurado) con fallback a Kokoro/Edge.

La cuota gratuita de ElevenLabs es limitada (~10.000 caracteres/mes), así que:
- Se lleva un contador mensual persistido en disco (ELEVENLABS_USAGE_FILE) y no se
  llama a ElevenLabs si el texto no cabe en el presupuesto restante.
- Ante cualquier error de ElevenLabs (401/403/429/cuota agotada/red) se activa un
  enfriamiento (cooldown) y se responde con Kokoro (servicio `kokoro-tts:8011`).
- Las síntesis repetidas (p. ej. el botón "Probar voz") se sirven desde una caché
  en memoria para no quemar cuota.
"""
import asyncio
import hashlib
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx

logger = logging.getLogger("kogniboard.tts")

KOKORO_TTS_URL = os.getenv("KOKORO_TTS_URL", "http://localhost:8011").rstrip("/")

ELEVENLABS_API_BASE = "https://api.elevenlabs.io/v1"
ELEVENLABS_API_KEY = os.getenv("ELEVENLABS_API_KEY", "").strip()
ELEVENLABS_MODEL_ID = os.getenv("ELEVENLABS_MODEL_ID", "eleven_multilingual_v2")
# Voz ElevenLabs por defecto (Rachel, premade pública) cuando el agente no
# tiene una propia pero el motor no es "kokoro" y hay API key configurada.
# Sin esto, un agente sin `elevenlabs_voice_id` caía siempre a Kokoro en
# silencio aunque el usuario hubiera configurado ElevenLabs.
ELEVENLABS_DEFAULT_VOICE_ID = os.getenv("ELEVENLABS_DEFAULT_VOICE_ID", "21m00Tcm4TlvDq8ikWAM")
ELEVENLABS_ENABLED = os.getenv("ELEVENLABS_ENABLED", "true").lower() in ("1", "true", "yes", "on")
# Presupuesto mensual de caracteres (cuota gratuita ≈ 10.000). 0 = sin límite local.
ELEVENLABS_MONTHLY_CHAR_BUDGET = int(os.getenv("ELEVENLABS_MONTHLY_CHAR_BUDGET", "10000"))
ELEVENLABS_MAX_CHARS_PER_REQUEST = int(os.getenv("ELEVENLABS_MAX_CHARS_PER_REQUEST", "2500"))
ELEVENLABS_QUOTA_COOLDOWN_SECONDS = int(os.getenv("ELEVENLABS_QUOTA_COOLDOWN_SECONDS", "3600"))
ELEVENLABS_USAGE_FILE = os.getenv(
    "ELEVENLABS_USAGE_FILE", os.path.join(os.path.dirname(__file__), ".elevenlabs_usage.json")
)

_CACHE_MAX_ENTRIES = 64
_cache: Dict[str, Tuple[bytes, str]] = {}
_cooldown_until = 0.0
_usage_lock = asyncio.Lock()
_voices_cache: Dict[str, Tuple[float, List[Dict[str, str]]]] = {}

GLOBAL_USAGE_ACCOUNT = "global"


def _effective_key(api_key: Optional[str]) -> str:
    """Key explícita (cuenta del usuario) o, si no viene, la del entorno."""
    if api_key:
        return api_key.strip()
    return ELEVENLABS_API_KEY


def _key_fingerprint(api_key: str) -> str:
    return hashlib.sha256((api_key or "").encode("utf-8")).hexdigest()[:12]


def reset_cooldown() -> None:
    global _cooldown_until
    _cooldown_until = 0.0


class TTSUnavailableError(RuntimeError):
    """Ni ElevenLabs ni Kokoro pudieron sintetizar el texto."""


def elevenlabs_configured(api_key: Optional[str] = None) -> bool:
    return bool(ELEVENLABS_ENABLED and _effective_key(api_key))


def _current_month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _load_usage(account: str = GLOBAL_USAGE_ACCOUNT) -> Dict[str, Any]:
    """Uso del mes. Formato actual: {"month", "accounts": {cuenta: chars}};
    el formato legado {"month", "chars"} se interpreta como cuenta global."""
    accounts: Dict[str, int] = {}
    try:
        with open(ELEVENLABS_USAGE_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and data.get("month") == _current_month():
            if isinstance(data.get("accounts"), dict):
                accounts = {
                    str(k): int(v) for k, v in data["accounts"].items() if str(v).isdigit() or isinstance(v, int)
                }
            elif "chars" in data:
                accounts[GLOBAL_USAGE_ACCOUNT] = int(data.get("chars", 0))
    except Exception:
        pass
    return {"month": _current_month(), "accounts": accounts, "chars": accounts.get(account, 0)}


def _load_all_usage() -> Dict[str, Any]:
    return _load_usage()


def _save_usage(usage: Dict[str, Any]) -> None:
    try:
        tmp = f"{ELEVENLABS_USAGE_FILE}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(usage, fh)
        os.replace(tmp, ELEVENLABS_USAGE_FILE)
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"No se pudo persistir el uso de ElevenLabs: {exc}")


async def _charge_usage(chars: int, account: str = GLOBAL_USAGE_ACCOUNT) -> int:
    async with _usage_lock:
        usage = _load_all_usage()
        accounts = usage["accounts"]
        accounts[account] = accounts.get(account, 0) + chars
        _save_usage({"month": usage["month"], "accounts": accounts})
        return accounts[account]


def elevenlabs_status(
    api_key: Optional[str] = None, usage_account: str = GLOBAL_USAGE_ACCOUNT
) -> Dict[str, Any]:
    usage = _load_usage(usage_account)
    budget = ELEVENLABS_MONTHLY_CHAR_BUDGET
    remaining = max(budget - usage["chars"], 0) if budget > 0 else None
    return {
        "configured": elevenlabs_configured(api_key),
        "model_id": ELEVENLABS_MODEL_ID,
        "month": usage["month"],
        "chars_used_month": usage["chars"],
        "monthly_char_budget": budget or None,
        "chars_remaining_month": remaining,
        "cooldown_remaining_seconds": max(int(_cooldown_until - time.time()), 0),
    }


async def list_elevenlabs_voices(
    api_key: Optional[str] = None, *, force_refresh: bool = False
) -> List[Dict[str, str]]:
    """Voces disponibles en la cuenta de ElevenLabs (cacheadas 10 min por key)."""
    effective = _effective_key(api_key)
    cache_id = _key_fingerprint(effective)
    cached_at, cached = _voices_cache.get(cache_id, (0.0, []))
    if cached and not force_refresh and (time.time() - cached_at) < 600:
        return cached
    if not elevenlabs_configured(effective):
        return []
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{ELEVENLABS_API_BASE}/voices",
                headers={"xi-api-key": effective},
            )
            if resp.status_code != 200:
                logger.warning(f"ElevenLabs /voices respondió {resp.status_code}")
                return cached
            voices = []
            for v in resp.json().get("voices", []):
                vid = v.get("voice_id")
                if not vid:
                    continue
                name = v.get("name") or vid
                category = v.get("category")
                label = f"{name} (ElevenLabs{f' · {category}' if category else ''})"
                voices.append({"id": vid, "label": label, "engine": "elevenlabs"})
            _voices_cache[cache_id] = (time.time(), voices)
            return voices
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"Error listando voces de ElevenLabs: {exc}")
        return cached


async def validate_api_key(api_key: str) -> Tuple[bool, str]:
    """Comprueba una API key contra ElevenLabs sin guardarla. (válida, mensaje)"""
    key = (api_key or "").strip()
    if not key:
        return False, "La API key está vacía."
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                f"{ELEVENLABS_API_BASE}/voices",
                headers={"xi-api-key": key},
            )
    except Exception as exc:  # noqa: BLE001
        return False, f"No se pudo contactar con ElevenLabs: {exc}"
    if resp.status_code == 200:
        count = len(resp.json().get("voices", []))
        return True, f"Conexión correcta ({count} voces en tu cuenta)."
    if resp.status_code in (401, 403):
        return False, "ElevenLabs rechazó la API key (401/403). Revisa que sea de la cuenta correcta y esté activa."
    return False, f"ElevenLabs respondió {resp.status_code}: {resp.text[:200]}"


def _want_elevenlabs(
    tts_engine: Optional[str], elevenlabs_voice_id: Optional[str], api_key: Optional[str] = None
) -> bool:
    engine = (tts_engine or "auto").lower()
    if engine == "kokoro":
        return False
    # Sin voz propia del agente se usa ELEVENLABS_DEFAULT_VOICE_ID (ver
    # synthesize_speech): exigir voz por agente hacía que todos los agentes
    # creados antes de configurar ElevenLabs sonaran Kokoro sin aviso.
    return elevenlabs_configured(api_key)


async def _try_elevenlabs(
    text: str,
    voice_id: str,
    speed: float,
    api_key: Optional[str] = None,
    usage_account: str = GLOBAL_USAGE_ACCOUNT,
) -> Optional[bytes]:
    """Intenta sintetizar con ElevenLabs. Devuelve MP3 o None si hay que caer a Kokoro."""
    global _cooldown_until
    effective_key = _effective_key(api_key)
    n_chars = len(text)
    if n_chars > ELEVENLABS_MAX_CHARS_PER_REQUEST:
        logger.info(f"ElevenLabs omitido: texto de {n_chars} caracteres supera el máximo por petición")
        return None
    if time.time() < _cooldown_until:
        return None
    if ELEVENLABS_MONTHLY_CHAR_BUDGET > 0:
        used = _load_usage(usage_account)["chars"]
        if n_chars > ELEVENLABS_MONTHLY_CHAR_BUDGET - used:
            logger.info(
                f"ElevenLabs omitido por presupuesto local ({used}/{ELEVENLABS_MONTHLY_CHAR_BUDGET} caracteres este mes)"
            )
            return None

    cache_key = hashlib.sha256(
        f"el|{_key_fingerprint(effective_key)}|{ELEVENLABS_MODEL_ID}|{voice_id}|{speed:.2f}|{text}".encode("utf-8")
    ).hexdigest()
    cached = _cache.get(cache_key)
    if cached:
        return cached[0]

    payload = {
        "text": text,
        "model_id": ELEVENLABS_MODEL_ID,
        "voice_settings": {
            "stability": 0.5,
            "similarity_boost": 0.75,
            "speed": max(0.7, min(1.2, speed)),
        },
    }
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{ELEVENLABS_API_BASE}/text-to-speech/{voice_id}",
                headers={"xi-api-key": effective_key, "Accept": "audio/mpeg"},
                params={"output_format": "mp3_44100_128"},
                json=payload,
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"ElevenLabs no responde ({exc}); fallback a Kokoro")
        _cooldown_until = time.time() + 300
        return None

    if resp.status_code != 200:
        detail = resp.text[:300]
        logger.warning(f"ElevenLabs respondió {resp.status_code}: {detail}; fallback a Kokoro")
        if resp.status_code in (401, 403, 429):
            _cooldown_until = time.time() + ELEVENLABS_QUOTA_COOLDOWN_SECONDS
        return None

    audio = resp.content
    if not audio:
        return None
    await _charge_usage(n_chars, usage_account)
    if len(_cache) >= _CACHE_MAX_ENTRIES:
        _cache.pop(next(iter(_cache)), None)
    _cache[cache_key] = (audio, "audio/mpeg")
    return audio


async def _synthesize_kokoro(text: str, voice: str, speed: float) -> Tuple[bytes, str]:
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            f"{KOKORO_TTS_URL}/tts",
            json={"text": text, "voice": voice, "speed": speed, "lang": "es"},
        )
    if resp.status_code != 200 or not resp.content:
        raise TTSUnavailableError(
            f"kokoro-tts respondió {resp.status_code}: {resp.text[:200]}"
        )
    content_type = resp.headers.get("content-type", "").split(";")[0].strip()
    if not content_type or content_type == "application/octet-stream":
        content_type = "audio/mpeg" if "-" in voice else "audio/wav"
    return resp.content, content_type


async def synthesize_speech(
    text: str,
    *,
    kokoro_voice: str = "ef_dora",
    elevenlabs_voice_id: Optional[str] = None,
    tts_engine: str = "auto",
    speed: float = 1.0,
    api_key: Optional[str] = None,
    usage_account: str = GLOBAL_USAGE_ACCOUNT,
) -> Tuple[bytes, str, str]:
    """Sintetiza `text` prefiriendo ElevenLabs; ante cualquier problema usa Kokoro/Edge.

    `api_key` es la key de la cuenta dueña de la síntesis (secreto descifrado);
    si no viene se usa la del entorno. Devuelve (audio_bytes, content_type,
    engine_used) con engine_used en {"elevenlabs", "kokoro"}.
    """
    text = (text or "").strip()
    if not text:
        raise TTSUnavailableError("Texto vacío para TTS")
    if _want_elevenlabs(tts_engine, elevenlabs_voice_id, api_key):
        voice_id = elevenlabs_voice_id or ELEVENLABS_DEFAULT_VOICE_ID
        audio = await _try_elevenlabs(text, voice_id, speed, api_key, usage_account)
        if audio:
            return audio, "audio/mpeg", "elevenlabs"
        if (tts_engine or "auto").lower() == "elevenlabs":
            logger.warning(
                "ElevenLabs pedido explícitamente pero no disponible (cuota/cooldown/error); "
                "fallback a Kokoro. Revisa el estado en Ajustes → API ElevenLabs de KogniBoard."
            )
    audio, content_type = await _synthesize_kokoro(text, kokoro_voice or "ef_dora", speed)
    return audio, content_type, "kokoro"
