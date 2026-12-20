"""
KogniBoard Media Worker — Servidor WebRTC Full-Duplex (Costo $0 / CPU-friendly).
Pipeline: WebRTC Audio (aiortc) -> VAD (Silero/RMS) -> Faster-Whisper (int8)
          -> KognitoAI Orchestrator -> Kokoro/Edge TTS -> WebRTC Audio Track (con barge-in).
"""

import asyncio
import io
import logging
import os
import time
from fractions import Fraction
from typing import Dict, Any, Optional, List
from urllib.parse import urlparse

import av
import httpx
import numpy as np
from aiortc import (
    RTCConfiguration,
    RTCIceServer,
    RTCPeerConnection,
    RTCSessionDescription,
    MediaStreamTrack,
)
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel
from pydub import AudioSegment

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("kogniboard.media")

KOGNITO_API_URL = os.getenv("KOGNITO_API_URL", "http://127.0.0.1:8889").rstrip("/")


def _resolve_api_url(candidate: Optional[str]) -> str:
    """Permite enrutar callbacks por sesión hacia instancias locales/beta en loopback."""
    raw = (candidate or "").strip().rstrip("/")
    if not raw:
        return KOGNITO_API_URL
    parsed = urlparse(raw)
    if parsed.scheme in ("http", "https") and parsed.hostname in ("127.0.0.1", "localhost"):
        return raw
    logger.warning(f"callback_api_url ignorado por seguridad (solo loopback): {raw}")
    return KOGNITO_API_URL
KOKORO_TTS_URL = os.getenv("KOKORO_TTS_URL", "http://127.0.0.1:8011")
WORKER_SECRET = os.getenv("KOGNIBOARD_WORKER_SECRET", "kogniboard-local-dev-secret")
WHISPER_MODEL_NAME = os.getenv("WHISPER_MODEL", "small")
_raw_whisper_lang = (os.getenv("WHISPER_LANGUAGE", "auto") or "").strip().lower()
WHISPER_LANGUAGE = None if _raw_whisper_lang in ("", "auto", "none") else _raw_whisper_lang
WHISPER_CPU_THREADS = int(os.getenv("WHISPER_CPU_THREADS", "6"))
RTC_ICE_URLS = os.getenv("RTC_ICE_URLS", "stun:stun.l.google.com:19302,stun:stun1.l.google.com:19302")
RTC_TURN_URL = os.getenv("RTC_TURN_URL", "").strip()
RTC_TURN_USERNAME = os.getenv("RTC_TURN_USERNAME", "").strip()
RTC_TURN_CREDENTIAL = os.getenv("RTC_TURN_CREDENTIAL", "").strip()


def _build_rtc_configuration() -> RTCConfiguration:
    servers: List[RTCIceServer] = []
    stun_urls = [u.strip() for u in RTC_ICE_URLS.split(",") if u.strip()]
    if stun_urls:
        servers.append(RTCIceServer(urls=stun_urls))
    if RTC_TURN_URL:
        servers.append(
            RTCIceServer(
                urls=[RTC_TURN_URL],
                username=RTC_TURN_USERNAME or None,
                credential=RTC_TURN_CREDENTIAL or None,
            )
        )
    return RTCConfiguration(iceServers=servers)

app = FastAPI(title="KogniBoard WebRTC Media Worker")

# Estado global de modelos (lazy loaded para arranque instantáneo)
_whisper_model = None
_pcs: Dict[str, RTCPeerConnection] = {}


def get_whisper_model():
    global _whisper_model
    if _whisper_model is None:
        from faster_whisper import WhisperModel

        logger.info(f"Cargando Faster-Whisper ({WHISPER_MODEL_NAME}, int8, {WHISPER_CPU_THREADS} hilos)...")
        _whisper_model = WhisperModel(
            WHISPER_MODEL_NAME,
            device="cpu",
            compute_type="int8",
            cpu_threads=WHISPER_CPU_THREADS,
        )
        logger.info("Faster-Whisper listo.")
    return _whisper_model


class OutgoingTTSAudioTrack(MediaStreamTrack):
    """Track WebRTC saliente (48kHz mono, frames de 20ms) con soporte instantáneo de barge-in."""

    kind = "audio"

    def __init__(self):
        super().__init__()
        self.sample_rate = 48000
        self.samples_per_frame = 960  # 20ms @ 48kHz
        self._queue: asyncio.Queue[np.ndarray] = asyncio.Queue()
        self._pts = 0
        self._start_time: Optional[float] = None
        self.is_speaking = False

    def clear(self):
        """Barge-in: corta inmediatamente el audio en reproducción."""
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        self.is_speaking = False

    async def enqueue_audio_bytes(self, raw_bytes: bytes, content_type: str = "audio/wav"):
        fmt = "mp3" if "mpeg" in content_type or "mp3" in content_type else "wav"
        seg = AudioSegment.from_file(io.BytesIO(raw_bytes), format=fmt)
        seg = seg.set_frame_rate(self.sample_rate).set_channels(1).set_sample_width(2)
        samples = np.frombuffer(seg.raw_data, dtype=np.int16)

        self.is_speaking = True
        for i in range(0, len(samples), self.samples_per_frame):
            chunk = samples[i : i + self.samples_per_frame]
            if len(chunk) < self.samples_per_frame:
                chunk = np.pad(chunk, (0, self.samples_per_frame - len(chunk)), mode="constant")
            await self._queue.put(chunk)

    async def recv(self) -> av.AudioFrame:
        if self._start_time is None:
            self._start_time = time.time()
        else:
            target = self._start_time + (self._pts / self.sample_rate)
            wait = target - time.time()
            if wait > 0:
                await asyncio.sleep(wait)

        try:
            pcm = self._queue.get_nowait()
        except asyncio.QueueEmpty:
            self.is_speaking = False
            pcm = np.zeros(self.samples_per_frame, dtype=np.int16)

        frame = av.AudioFrame.from_ndarray(pcm.reshape(1, -1), format="s16", layout="mono")
        frame.sample_rate = self.sample_rate
        frame.pts = self._pts
        frame.time_base = Fraction(1, self.sample_rate)
        self._pts += self.samples_per_frame
        return frame


async def emit_ui_event(meeting_id: str, payload: Dict[str, Any], api_url: Optional[str] = None):
    base_url = _resolve_api_url(api_url)
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            await client.post(
                f"{base_url}/api/kogniboard/internal/meetings/{meeting_id}/event",
                json=payload,
                headers={"X-Boardroom-Worker-Secret": WORKER_SECRET},
            )
    except Exception:
        pass


async def transcribe_utterance(audio_16k: np.ndarray) -> str:
    """Transcribe la frase del usuario con faster-whisper (VAD integrado) sin cancelar respuestas en curso."""
    loop = asyncio.get_running_loop()

    def _transcribe():
        model = get_whisper_model()
        segments, _ = model.transcribe(
            audio_16k,
            language=WHISPER_LANGUAGE,
            task="transcribe",
            vad_filter=True,
            beam_size=1,
        )
        return " ".join(seg.text.strip() for seg in segments).strip()

    return await loop.run_in_executor(None, _transcribe)


async def _fetch_interim(meeting_id: str, after_seq: int, api_url: Optional[str] = None) -> List[Dict[str, Any]]:
    """Anuncios en vivo (`agent_interim`) posteriores a `after_seq` (polling interno)."""
    base_url = _resolve_api_url(api_url)
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(
                f"{base_url}/api/kogniboard/internal/meetings/{meeting_id}/interim",
                params={"after_seq": after_seq},
                headers={"X-Boardroom-Worker-Secret": WORKER_SECRET},
            )
            if resp.status_code == 200:
                return resp.json().get("events", []) or []
    except Exception:
        pass
    return []


async def execute_turn_and_speak(
    meeting_id: str,
    text: str,
    out_track: OutgoingTTSAudioTrack,
    api_url: Optional[str] = None,
):
    """Envía texto al orquestador paso a paso y HABLA EN VIVO mientras trabaja.

    En paralelo al POST del turno (que no responde hasta el final), un poller
    recoge los anuncios `agent_interim` del agente ("voy a revisar…", antes
    de cada herramienta) y los sintetiza al instante. Así se escucha al agente
    anunciar, trabajar y volver a hablar, sin esperar al cierre del turno.
    """
    base_url = _resolve_api_url(api_url)
    logger.info(f"[{meeting_id}] Usuario dijo: {text}")

    # Un solo _speak a la vez: el poller (anuncios) y el bucle principal
    # (respuestas finales) comparten el track; sin lock se pisarían colas.
    speak_lock = asyncio.Lock()

    async def _speak_locked(meeting_id_: str, agent_id: str, spoken_text: str, voice_id: str,
                            voice_speed: float, tts_engine: str, elevenlabs_voice_id):
        async with speak_lock:
            await _speak(meeting_id_, agent_id, spoken_text, voice_id, voice_speed,
                         tts_engine, elevenlabs_voice_id)

    async def _speak(meeting_id_: str, agent_id: str, spoken_text: str, voice_id: str,
                     voice_speed: float, tts_engine: str, elevenlabs_voice_id):
        await emit_ui_event(meeting_id_, {"type": "agent_speaking_start", "agent_id": agent_id}, api_url=base_url)
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                # La síntesis (ElevenLabs → Kokoro) vive en el backend: la API key
                # y el contador de cuota no salen del host KognitoAI.
                tts_resp = await client.post(
                    f"{base_url}/api/kogniboard/internal/tts",
                    json={
                        "text": spoken_text,
                        "voice": voice_id,
                        "speed": voice_speed,
                        "tts_engine": tts_engine,
                        "elevenlabs_voice_id": elevenlabs_voice_id,
                        "meeting_id": meeting_id_,
                    },
                    headers={"X-Boardroom-Worker-Secret": WORKER_SECRET},
                )
                if tts_resp.status_code == 200:
                    ctype = tts_resp.headers.get("content-type", "audio/wav")
                    await out_track.enqueue_audio_bytes(tts_resp.content, ctype)
                    # Esperar a que termine la reproducción antes de continuar
                    while not out_track._queue.empty() or out_track.is_speaking:
                        await asyncio.sleep(0.08)
        except asyncio.CancelledError:
            out_track.clear()
            raise
        except Exception as exc:
            logger.error(f"Error TTS para {agent_id}: {exc}")
        finally:
            await emit_ui_event(meeting_id_, {"type": "agent_speaking_end", "agent_id": agent_id}, api_url=base_url)

    # Cursor inicial: descartar anuncios retenidos de turnos anteriores.
    cursor = 0
    initial = await _fetch_interim(meeting_id, 0, api_url=base_url)
    if initial:
        cursor = int(initial[-1].get("seq", 0))
    stop_poller = asyncio.Event()

    async def _interim_poller():
        nonlocal cursor
        while not stop_poller.is_set():
            events = await _fetch_interim(meeting_id, cursor, api_url=base_url)
            if not events:
                await asyncio.sleep(0.3)
                continue
            for ev in events:
                cursor = int(ev.get("seq", cursor))
                content = (ev.get("content") or "").strip()
                if not content:
                    continue
                logger.info(f"[{meeting_id}] Anuncio en vivo de {ev.get('speaker_name')}: {content}")
                await _speak_locked(
                    meeting_id,
                    str(ev.get("agent_id") or ""),
                    content,
                    ev.get("voice_id", "ef_dora"),
                    float(ev.get("voice_speed", 1.0)),
                    ev.get("tts_engine", "auto"),
                    ev.get("elevenlabs_voice_id"),
                )
        # Drenaje final: todo anuncio emitido antes de cerrar ya está retenido.
        events = await _fetch_interim(meeting_id, cursor, api_url=base_url)
        for ev in events:
            cursor = int(ev.get("seq", cursor))
            content = (ev.get("content") or "").strip()
            if content:
                await _speak_locked(
                    meeting_id,
                    str(ev.get("agent_id") or ""),
                    content,
                    ev.get("voice_id", "ef_dora"),
                    float(ev.get("voice_speed", 1.0)),
                    ev.get("tts_engine", "auto"),
                    ev.get("elevenlabs_voice_id"),
                )

    poller = asyncio.create_task(_interim_poller(), name="kogniboard-interim-poller")
    try:
        MAX_STEPS = 4
        next_agent_id: Optional[str] = None
        spoken_agent_ids: List[str] = []

        for step in range(MAX_STEPS):
            payload: Dict[str, Any] = {
                "text": text if step == 0 else "__continuation__",
                "voice_mode": True,
                "single_step": True,
                "is_continuation": step > 0,
                "chain_step": step,
                "spoken_agent_ids": spoken_agent_ids,
            }
            if next_agent_id:
                payload["target_agent_id"] = next_agent_id

            try:
                async with httpx.AsyncClient(timeout=120.0) as client:
                    resp = await client.post(
                        f"{base_url}/api/kogniboard/internal/meetings/{meeting_id}/turn",
                        json=payload,
                        headers={"X-Boardroom-Worker-Secret": WORKER_SECRET},
                    )
                    if resp.status_code != 200:
                        logger.error(f"Error en orquestador KognitoAI: {resp.status_code} {resp.text}")
                        return
                    data = resp.json()
            except asyncio.CancelledError:
                logger.info(f"[{meeting_id}] Turno anterior cancelado por nueva intervención real del usuario.")
                raise
            except Exception as exc:
                logger.error(f"Fallo conectando a KognitoAI: {exc}")
                return

            replies = data.get("replies", [])
            if not replies:
                return

            for reply in replies:
                agent_id = reply["agent_id"]
                spoken_agent_ids.append(agent_id)
                await _speak_locked(
                    meeting_id,
                    agent_id,
                    reply["spoken_text"],
                    reply.get("voice_id", "ef_dora"),
                    float(reply.get("voice_speed", 1.0)),
                    reply.get("tts_engine", "auto"),
                    reply.get("elevenlabs_voice_id"),
                )

            next_agent_id = data.get("next_agent_id")
            if not next_agent_id:
                break
            # Pausa breve y natural antes de que el siguiente agente tome la palabra
            await asyncio.sleep(0.25)
    except asyncio.CancelledError:
        poller.cancel()
        raise
    finally:
        # Esperar a que el poller drene los últimos anuncios ANTES de cerrar:
        # garantiza que ningún anuncio se encole después de la respuesta final.
        stop_poller.set()
        try:
            await asyncio.wait_for(asyncio.shield(poller), timeout=30.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            poller.cancel()


async def consume_incoming_audio(
    meeting_id: str,
    track: MediaStreamTrack,
    out_track: OutgoingTTSAudioTrack,
    api_url: Optional[str] = None,
):
    """Consume audio WebRTC entrante, aplica VAD + barge-in y dispara transcripción por frase."""
    base_url = _resolve_api_url(api_url)
    resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
    speech_buffer: List[np.ndarray] = []
    speaking = False
    silence_frames = 0
    speech_frames = 0

    # Umbrales calibrados para voz humana en 16kHz int16 (~20ms/frame)
    RMS_THRESHOLD = 650.0
    RMS_THRESHOLD_WHILE_SPEAKING = 1200.0  # Umbral mayor mientras habla el agente para evitar eco
    MIN_SPEECH_FRAMES = 14   # ~280ms mínimo para evitar clics
    END_SILENCE_FRAMES = 32  # ~640ms de silencio para cerrar frase
    MAX_UTTERANCE_FRAMES = 750  # ~15 segundos máximo por turno continuo

    async def _process_audio_chunk(audio_16k: np.ndarray):
        text = await transcribe_utterance(audio_16k)
        # Ignorar ruido / silencio filtrado por VAD
        if not text or len(text) < 2:
            return
        logger.info(f"[{meeting_id}] Transcripción dictada al input: {text}")
        await emit_ui_event(
            meeting_id,
            {"type": "user_transcript_draft", "text": text},
            api_url=base_url,
        )

    try:
        while True:
            frame = await track.recv()
            resampled = resampler.resample(frame)
            if not isinstance(resampled, list):
                resampled = [resampled]

            for rf in resampled:
                arr = rf.to_ndarray().flatten().astype(np.float32)
                if arr.size == 0:
                    continue
                rms = float(np.sqrt(np.mean(arr * arr)))
                threshold = RMS_THRESHOLD_WHILE_SPEAKING if out_track.is_speaking else RMS_THRESHOLD

                if rms > threshold:
                    if not speaking:
                        speaking = True
                        speech_frames = 0
                        silence_frames = 0
                    speech_frames += 1
                    silence_frames = 0
                    speech_buffer.append(arr / 32768.0)
                elif speaking:
                    silence_frames += 1
                    speech_buffer.append(arr / 32768.0)
                    if silence_frames >= END_SILENCE_FRAMES or len(speech_buffer) >= MAX_UTTERANCE_FRAMES:
                        if speech_frames >= MIN_SPEECH_FRAMES:
                            audio_16k = np.concatenate(speech_buffer).astype(np.float32)
                            asyncio.create_task(_process_audio_chunk(audio_16k))
                        speech_buffer = []
                        speaking = False
                        speech_frames = 0
                        silence_frames = 0
    except Exception as exc:
        logger.info(f"[{meeting_id}] Track de audio entrante cerrado: {exc}")


class OfferRequest(BaseModel):
    sdp: str
    type: str = "offer"
    meeting_id: str
    company_name: Optional[str] = None
    callback_api_url: Optional[str] = None
    agents: List[Dict[str, Any]] = []


@app.get("/health")
async def health():
    return {
        "status": "online",
        "whisper_model": WHISPER_MODEL_NAME,
        "whisper_loaded": _whisper_model is not None,
        "active_peers": len(_pcs),
    }


@app.post("/offer")
async def handle_offer(
    req: OfferRequest,
    x_boardroom_worker_secret: Optional[str] = Header(default=None),
):
    if x_boardroom_worker_secret != WORKER_SECRET:
        raise HTTPException(status_code=403, detail="Invalid worker secret")

    old_pc = _pcs.pop(req.meeting_id, None)
    if old_pc is not None:
        try:
            await old_pc.close()
        except Exception:
            pass

    pc = RTCPeerConnection(configuration=_build_rtc_configuration())
    _pcs[req.meeting_id] = pc
    out_track = OutgoingTTSAudioTrack()
    pc.addTrack(out_track)

    session_api_url = _resolve_api_url(req.callback_api_url)

    @pc.on("track")
    def on_track(track):
        if track.kind == "audio":
            logger.info(f"[{req.meeting_id}] Audio entrante conectado vía WebRTC (callback={session_api_url}).")
            asyncio.create_task(consume_incoming_audio(req.meeting_id, track, out_track, api_url=session_api_url))

    @pc.on("connectionstatechange")
    async def on_state_change():
        logger.info(f"[{req.meeting_id}] WebRTC state -> {pc.connectionState}")
        if pc.connectionState in ("failed", "closed"):
            if _pcs.get(req.meeting_id) is pc:
                _pcs.pop(req.meeting_id, None)
            await pc.close()
        elif pc.connectionState == "disconnected":
            # Dar un margen de recuperación ICE antes de cerrar (redes móviles).
            async def _delayed_close():
                await asyncio.sleep(8.0)
                if pc.connectionState in ("disconnected", "failed", "closed"):
                    if _pcs.get(req.meeting_id) is pc:
                        _pcs.pop(req.meeting_id, None)
                    await pc.close()

            asyncio.create_task(_delayed_close())

    await pc.setRemoteDescription(RTCSessionDescription(sdp=req.sdp, type=req.type))
    answer = await pc.createAnswer()
    await pc.setLocalDescription(answer)

    return {"sdp": pc.localDescription.sdp, "type": pc.localDescription.type}
