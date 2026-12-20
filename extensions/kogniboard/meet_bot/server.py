"""
KogniBoard Google Meet Bot Worker — 100% Gratuito y Self-Hosted (:8016).
Usa Chromium (Playwright) + PulseAudio virtual + Faster-Whisper (CPU int8)
+ KognitoAI Orchestrator + Kokoro/Edge-TTS para participar en reuniones de Google Meet.
"""

import asyncio
import logging
import os
import re
import shutil
import tempfile
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import httpx
import numpy as np
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("kogniboard.meet_bot")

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
CHROME_PROFILE_DIR = os.getenv("CHROME_PROFILE_DIR", "/data/chrome_profile")
USE_PERSISTENT_CHROME_PROFILE = os.getenv("USE_PERSISTENT_CHROME_PROFILE", "false").lower() in ("1", "true", "yes")
GOOGLE_LOGIN_MARKER = os.path.join(CHROME_PROFILE_DIR, ".google_logged_in")

app = FastAPI(title="KogniBoard Google Meet Bot Worker")

_whisper_model = None
_active_sessions: Dict[str, "MeetBotSession"] = {}
_login_playwright = None
_login_browser_ctx = None


def _has_persistent_google_session() -> bool:
    return USE_PERSISTENT_CHROME_PROFILE or os.path.isfile(GOOGLE_LOGIN_MARKER)


def _clean_chrome_locks(profile_dir: str) -> None:
    os.makedirs(profile_dir, exist_ok=True)
    for lock_name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        lock_path = os.path.join(profile_dir, lock_name)
        if os.path.lexists(lock_path):
            try:
                os.unlink(lock_path)
            except OSError:
                pass


async def _close_login_browser(mark_logged_in: bool = False) -> bool:
    global _login_playwright, _login_browser_ctx
    has_google_auth = False
    if _login_browser_ctx is not None:
        if mark_logged_in:
            try:
                cookies = await _login_browser_ctx.cookies(
                    ["https://google.com", "https://meet.google.com", "https://accounts.google.com"]
                )
                auth_names = {"SID", "HSID", "SSID", "APISID", "SAPISID", "__Secure-1PSID", "__Secure-3PSID"}
                has_google_auth = any(c.get("name") in auth_names for c in cookies)
            except Exception:
                has_google_auth = False
        try:
            await _login_browser_ctx.close()
        except Exception:
            pass
        _login_browser_ctx = None
    if _login_playwright is not None:
        try:
            await _login_playwright.stop()
        except Exception:
            pass
        _login_playwright = None
    if mark_logged_in:
        if has_google_auth:
            os.makedirs(CHROME_PROFILE_DIR, exist_ok=True)
            with open(GOOGLE_LOGIN_MARKER, "w", encoding="utf-8") as f:
                f.write(str(int(time.time())))
        elif os.path.exists(GOOGLE_LOGIN_MARKER):
            try:
                os.unlink(GOOGLE_LOGIN_MARKER)
            except OSError:
                pass
    return has_google_auth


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
        logger.info("Faster-Whisper listo en Meet Bot.")
    return _whisper_model


async def transcribe_pcm_16k(audio_f32: np.ndarray) -> str:
    loop = asyncio.get_running_loop()

    def _run():
        model = get_whisper_model()
        segments, _ = model.transcribe(
            audio_f32,
            language=WHISPER_LANGUAGE,
            task="transcribe",
            vad_filter=True,
            beam_size=1,
        )
        return " ".join(seg.text.strip() for seg in segments).strip()

    return await loop.run_in_executor(None, _run)


async def notify_session_status(
    session_id: str,
    status: str,
    last_error: Optional[str] = None,
    api_url: Optional[str] = None,
):
    base_url = _resolve_api_url(api_url)
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.post(
                f"{base_url}/api/kogniboard/internal/meet-sessions/{session_id}/status",
                json={"status": status, "last_error": last_error},
                headers={"X-Boardroom-Worker-Secret": WORKER_SECRET},
            )
    except Exception as exc:
        logger.debug(f"No se pudo notificar estado {status} para {session_id}: {exc}")


async def emit_meeting_event(meeting_id: str, payload: Dict[str, Any], api_url: Optional[str] = None):
    base_url = _resolve_api_url(api_url)
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            await client.post(
                f"{base_url}/api/kogniboard/internal/meetings/{meeting_id}/event",
                json=payload,
                headers={"X-Boardroom-Worker-Secret": WORKER_SECRET},
            )
    except Exception:
        pass


class JoinSessionRequest(BaseModel):
    session_id: str
    meeting_id: str
    meet_url: str
    bot_display_name: str = "KogniBoard (Agentes IA)"
    company_name: str = "Empresa"
    title: str = "Reunión"
    agenda: str = ""
    callback_api_url: Optional[str] = None
    agents: List[Dict[str, Any]] = []


class MeetBotSession:
    """Gestiona una instancia de Chromium dentro de Google Meet con audio full-duplex."""

    def __init__(self, req: JoinSessionRequest):
        self.req = req
        self.api_url = _resolve_api_url(req.callback_api_url)
        self.status = "joining"
        self.last_error: Optional[str] = None
        self.started_at = time.time()
        self._stop_event = asyncio.Event()
        self._is_speaking = False
        self._task: Optional[asyncio.Task] = None
        self._ffmpeg_capture: Optional[asyncio.subprocess.Process] = None
        self._browser_ctx = None
        self._playwright = None

    def start(self):
        self._task = asyncio.create_task(self._run_lifecycle())

    async def stop(self):
        self._stop_event.set()
        if self._ffmpeg_capture and self._ffmpeg_capture.returncode is None:
            try:
                self._ffmpeg_capture.terminate()
            except Exception:
                pass
        if self._task and not self._task.done():
            try:
                await asyncio.wait_for(self._task, timeout=8.0)
            except Exception:
                self._task.cancel()

    async def _play_tts_to_virtual_mic(self, audio_bytes: bytes, content_type: str = "audio/wav"):
        """Inyecta el audio TTS del agente en meet_mic_sink (micrófono virtual de Chromium)."""
        fmt = "mp3" if ("mpeg" in content_type or "mp3" in content_type) else "wav"
        self._is_speaking = True
        try:
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                fmt,
                "-i",
                "pipe:0",
                "-ar",
                "48000",
                "-ac",
                "1",
                "-f",
                "pulse",
                "meet_mic_sink",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.communicate(input=audio_bytes)
        finally:
            # Breve margen para evitar que el eco final dispare el VAD
            await asyncio.sleep(0.35)
            self._is_speaking = False

    async def _execute_turn_and_speak(self, user_text: str):
        meeting_id = self.req.meeting_id
        logger.info(f"[{meeting_id}] Participante en Meet dijo: {user_text}")
        await emit_meeting_event(meeting_id, {"type": "user_transcript_draft", "text": user_text}, api_url=self.api_url)

        MAX_STEPS = 4
        next_agent_id: Optional[str] = None
        spoken_agent_ids: List[str] = []

        for step in range(MAX_STEPS):
            if self._stop_event.is_set():
                return
            payload: Dict[str, Any] = {
                "text": user_text if step == 0 else "__continuation__",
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
                        f"{self.api_url}/api/kogniboard/internal/meetings/{meeting_id}/turn",
                        json=payload,
                        headers={"X-Boardroom-Worker-Secret": WORKER_SECRET},
                    )
                    if resp.status_code != 200:
                        logger.error(f"Error orquestador ({resp.status_code}): {resp.text}")
                        return
                    data = resp.json()
            except Exception as exc:
                logger.error(f"Error conectando con KognitoAI orchestrator: {exc}")
                return

            replies = data.get("replies", [])
            if not replies:
                return

            for reply in replies:
                if self._stop_event.is_set():
                    return
                agent_id = reply["agent_id"]
                spoken_agent_ids.append(agent_id)
                spoken_text = reply["spoken_text"]
                voice_id = reply.get("voice_id", "ef_dora")
                voice_speed = float(reply.get("voice_speed", 1.0))

                await emit_meeting_event(meeting_id, {"type": "agent_speaking_start", "agent_id": agent_id}, api_url=self.api_url)
                try:
                    async with httpx.AsyncClient(timeout=35.0) as client:
                        # La síntesis (ElevenLabs → Kokoro) vive en el backend: la API key
                        # y el contador de cuota no salen del host KognitoAI.
                        tts_resp = await client.post(
                            f"{self.api_url}/api/kogniboard/internal/tts",
                            json={
                                "text": spoken_text,
                                "voice": voice_id,
                                "speed": voice_speed,
                                "tts_engine": reply.get("tts_engine", "auto"),
                                "elevenlabs_voice_id": reply.get("elevenlabs_voice_id"),
                                "meeting_id": meeting_id,
                            },
                            headers={"X-Boardroom-Worker-Secret": WORKER_SECRET},
                        )
                        if tts_resp.status_code == 200:
                            ctype = tts_resp.headers.get("content-type", "audio/wav")
                            await self._play_tts_to_virtual_mic(tts_resp.content, ctype)
                except Exception as exc:
                    logger.error(f"Error TTS en Meet para {agent_id}: {exc}")
                finally:
                    await emit_meeting_event(meeting_id, {"type": "agent_speaking_end", "agent_id": agent_id}, api_url=self.api_url)

            next_agent_id = data.get("next_agent_id")
            if not next_agent_id:
                break
            await asyncio.sleep(0.25)

    async def _dismiss_popups(self, page) -> None:
        popup_re = re.compile(
            r"^(got it|entendido|dismiss|accept all|aceptar todo|"
            r"continue without camera|continuar sin cámara|"
            r"continue without microphone and camera|continuar sin micrófono ni cámara|"
            r"usar sin cámara)$",
            re.I,
        )
        try:
            btns = page.get_by_role("button", name=popup_re)
            count = min(await btns.count(), 4)
            for idx in range(count):
                btn = btns.nth(idx)
                if await btn.is_visible():
                    await btn.click()
                    await asyncio.sleep(0.35)
        except Exception:
            pass

    async def _click_continue_as_guest(self, page) -> bool:
        guest_re = re.compile(
            r"continue as guest|continuar como invitado|continuar sin acceder|use without an account",
            re.I,
        )
        try:
            btns = page.get_by_role("button", name=guest_re)
            count = min(await btns.count(), 3)
            for idx in range(count):
                btn = btns.nth(idx)
                if await btn.is_visible():
                    await btn.click()
                    return True
        except Exception:
            pass
        return False

    async def _find_name_input(self, page):
        for name_sel in (
            'input[placeholder*="Your name" i]',
            'input[placeholder*="Tu nombre" i]',
            'input[aria-label*="Your name" i]',
            'input[aria-label*="Tu nombre" i]',
            'input[placeholder*="name" i]',
            'input[placeholder*="nombre" i]',
            'input[type="text"]',
        ):
            try:
                loc = page.locator(name_sel)
                count = min(await loc.count(), 3)
                for idx in range(count):
                    inp = loc.nth(idx)
                    if await inp.is_visible():
                        return inp
            except Exception:
                pass
        return None

    async def _find_join_button(self, page):
        join_re = re.compile(
            r"^(ask to join(\s+without.*)?|join now(\s+without.*)?|join anyway|join here too|"
            r"solicitar unirse(\s+sin.*)?|pedir unirse(\s+sin.*)?|unirse ahora(\s+sin.*)?|"
            r"unirse de todos modos|unirse también desde aquí|unirt?e aquí también|unirse)$",
            re.I,
        )
        forbidden_re = re.compile(r"tel[eé]fono|phone|complemento|companion|presentar|present|cast|transmitir", re.I)
        for locator in (
            page.get_by_role("button", name=join_re),
            page.get_by_role("menuitem", name=join_re),
            page.locator("button:visible").filter(has_text=join_re),
        ):
            try:
                count = min(await locator.count(), 5)
                for idx in range(count):
                    btn = locator.nth(idx)
                    if await btn.is_visible():
                        txt = ((await btn.inner_text()) or "") + " " + ((await btn.get_attribute("aria-label")) or "")
                        if forbidden_re.search(txt):
                            continue
                        return btn
            except Exception:
                pass
        return None

    async def _try_join_here_too_menu(self, page):
        """Si el bot usa la misma cuenta Google que ya está en la llamada, abre 'Otras formas de unirse' → 'Unirte aquí también'."""
        switch_re = re.compile(r"(switch here|cambiar aquí)", re.I)
        other_re = re.compile(r"(other ways to join|otras formas de unirse)", re.I)
        join_too_re = re.compile(
            r"(join here too|unirt?e aquí también|unirse también desde aquí|unirte también desde aquí|unirse desde aquí también)",
            re.I,
        )
        try:
            # Si ya está visible el botón de 'Unirte aquí también', devolverlo directamente
            direct = page.locator("button:visible").filter(has_text=join_too_re).first
            if await direct.count() > 0 and await direct.is_visible():
                return direct

            switch_btn = page.locator("button:visible").filter(has_text=switch_re).first
            if await switch_btn.count() == 0 or not await switch_btn.is_visible():
                return None

            other_btn = page.locator("button:visible").filter(has_text=other_re).first
            if await other_btn.count() > 0 and await other_btn.is_visible():
                await other_btn.click()
                await asyncio.sleep(0.7)
                for loc in (
                    page.locator("button:visible").filter(has_text=join_too_re),
                    page.get_by_role("menuitem", name=join_too_re),
                    page.get_by_text(join_too_re),
                ):
                    if await loc.count() > 0 and await loc.first.is_visible():
                        return loc.first
            # Fallback si no existe la opción de unirse también
            return switch_btn
        except Exception:
            return None

    async def _detect_meet_error(self, page) -> Optional[str]:
        try:
            body_text = (await page.inner_text("body")).lower()
        except Exception:
            return None

        error_patterns = (
            (("check your meeting code", "comprueba el código de la reunión", "invalid video call name"),
             "El enlace o código de Google Meet no es válido o ha expirado."),
            (("this meeting has ended", "la reunión ha finalizado", "the video call ended", "la videollamada ha finalizado"),
             "La reunión de Google Meet ya finalizó."),
            (("denied your request", "rechazó tu solicitud", "someone in the call denied"),
             "El anfitrión rechazó la solicitud de entrada del bot en Google Meet."),
            (("you've been removed from the meeting", "te han expulsado de la reunión", "se te quitó de la reunión"),
             "El bot fue expulsado de la reunión de Google Meet."),
            (("you can't join this video call", "no puedes unirte a esta videollamada", "you aren't allowed to join"),
             "Google Meet no permite que el bot se una a esta sala (verifica los permisos para invitados o el enlace)."),
        )
        for needles, message in error_patterns:
            if any(n in body_text for n in needles):
                return message
        return None

    async def _join_google_meet_page(self, page) -> None:
        logger.info(f"[{self.req.session_id}] Abriendo Google Meet: {self.req.meet_url}")
        await page.goto(self.req.meet_url, wait_until="domcontentloaded", timeout=45000)

        # Esperar de forma activa a que Google Meet renderice la pantalla de pre-ingreso (hasta 25s)
        prejoin_deadline = time.time() + 25.0
        clicked_guest = False
        while time.time() < prejoin_deadline and not self._stop_event.is_set():
            err = await self._detect_meet_error(page)
            if err:
                raise RuntimeError(err)

            await self._dismiss_popups(page)

            if not clicked_guest and await self._click_continue_as_guest(page):
                clicked_guest = True
                logger.info(f"[{self.req.session_id}] Clic en 'Continuar como invitado'. Esperando formulario...")
                await asyncio.sleep(1.5)
                continue

            name_inp = await self._find_name_input(page)
            join_btn = await self._find_join_button(page)
            switch_btn = page.locator("button:visible").filter(has_text=re.compile(r"switch here|cambiar aquí", re.I)).first
            has_switch = False
            try:
                has_switch = await switch_btn.count() > 0 and await switch_btn.is_visible()
            except Exception:
                pass
            if name_inp is not None or join_btn is not None or has_switch:
                break

            await asyncio.sleep(0.8)

        if self._stop_event.is_set():
            raise asyncio.CancelledError()

        await self._dismiss_popups(page)

        # Apagar cámara antes de entrar (dejamos micrófono activo para hablar)
        for cam_sel in (
            'button[aria-label*="Turn off camera" i]',
            'button[aria-label*="Desactivar cámara" i]',
            'button[aria-label*="Desactivar la cámara" i]',
            'div[aria-label*="Turn off camera" i]',
            'div[aria-label*="Desactivar cámara" i]',
        ):
            try:
                el = page.locator(cam_sel).first
                if await el.is_visible():
                    await el.click()
                    await asyncio.sleep(0.3)
                    break
            except Exception:
                pass

        # Si entra como invitado (sin cuenta Google logueada), rellenar nombre visible
        name_inp = await self._find_name_input(page)
        if name_inp is not None:
            try:
                await name_inp.click()
                await name_inp.fill(self.req.bot_display_name)
                logger.info(f"[{self.req.session_id}] Nombre de invitado rellenado: {self.req.bot_display_name}")
                await asyncio.sleep(0.6)
            except Exception as exc:
                logger.warning(f"[{self.req.session_id}] No se pudo rellenar nombre de invitado: {exc}")

        # Esperar hasta 10s a que el botón de unirse esté visible y habilitado
        joined_click = False
        join_deadline = time.time() + 10.0
        while time.time() < join_deadline and not self._stop_event.is_set():
            await self._dismiss_popups(page)
            join_btn = await self._find_join_button(page)
            if join_btn is None:
                join_btn = await self._try_join_here_too_menu(page)
            if join_btn is not None:
                try:
                    is_dis = False
                    try:
                        is_dis = await join_btn.is_disabled()
                    except Exception:
                        pass
                    if not is_dis:
                        btn_label = ((await join_btn.inner_text()) or (await join_btn.get_attribute("aria-label")) or "Join").strip()
                        await join_btn.click()
                        joined_click = True
                        logger.info(f"[{self.req.session_id}] Clic en '{btn_label}'. Esperando admisión...")
                        break
                except Exception:
                    pass
            await asyncio.sleep(0.5)

        if not joined_click:
            err = await self._detect_meet_error(page)
            if err:
                raise RuntimeError(err)
            try:
                vis_btns = await page.eval_on_selector_all(
                    "button",
                    "els => els.filter(e => e.offsetParent !== null).map(e => ({text: (e.innerText||'').trim(), aria: e.getAttribute('aria-label'), disabled: e.disabled}))",
                )
                logger.warning(f"[{self.req.session_id}] Botones visibles en Meet al fallar: {vis_btns[:15]}")
            except Exception:
                pass
            raise RuntimeError(
                "No se encontró el botón para unirse a Google Meet. "
                "Verifica que la URL sea válida y que la reunión permita invitados o tenga sesión iniciada."
            )

        # Notificar que ya solicitó unirse y espera que el anfitrión lo admita
        self.status = "waiting_admission"
        await notify_session_status(self.req.session_id, "waiting_admission", api_url=self.api_url)

        # Esperar hasta 180s a que el anfitrión admita al bot en la llamada (o entre directo)
        leave_selectors = [
            'button[aria-label*="Leave call" i]',
            'button[aria-label*="Salir de la llamada" i]',
            'button[aria-label*="Abandonar la llamada" i]',
            'button[aria-label*="Abandonar llamada" i]',
            'button[aria-label*="Finalizar la llamada" i]',
            'button[aria-label*="Finalizar llamada" i]',
            'button[aria-label*="Colgar" i]',
            'button:has-text("call_end")',
        ]
        deadline = time.time() + 180.0
        admitted = False
        while time.time() < deadline and not self._stop_event.is_set():
            for sel in leave_selectors:
                try:
                    if await page.locator(sel).first.is_visible():
                        admitted = True
                        break
                except Exception:
                    pass
            if admitted:
                break

            err = await self._detect_meet_error(page)
            if err:
                raise RuntimeError(err)

            await asyncio.sleep(1.0)

        if self._stop_event.is_set():
            raise asyncio.CancelledError()

        if not admitted:
            raise RuntimeError("Tiempo de espera agotado (3 min) esperando admisión en Google Meet.")

    async def _audio_capture_loop(self, page):
        """Captura audio entrante desde meet_speaker.monitor, aplica VAD y responde con los agentes."""
        self._ffmpeg_capture = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "pulse",
            "-i",
            "meet_speaker.monitor",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "pipe:1",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        assert self._ffmpeg_capture.stdout is not None

        chunk_samples = 320  # 20ms @ 16kHz
        chunk_bytes = chunk_samples * 2
        speech_chunks: List[np.ndarray] = []
        speaking = False
        speech_frames = 0
        silence_frames = 0

        RMS_THRESHOLD = 550.0
        MIN_SPEECH_FRAMES = 15    # ~300ms
        END_SILENCE_FRAMES = 38   # ~760ms de pausa para cerrar intervención
        MAX_UTTERANCE_FRAMES = 750  # ~15s máx

        while not self._stop_event.is_set():
            raw = await self._ffmpeg_capture.stdout.read(chunk_bytes)
            if not raw:
                break
            if len(raw) < chunk_bytes:
                continue

            # Ignorar entrada mientras el bot está hablando para evitar eco
            if self._is_speaking:
                speech_chunks.clear()
                speaking = False
                speech_frames = 0
                silence_frames = 0
                continue

            arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
            rms = float(np.sqrt(np.mean(arr * arr)))

            if rms > RMS_THRESHOLD:
                if not speaking:
                    speaking = True
                    speech_frames = 0
                    silence_frames = 0
                speech_frames += 1
                silence_frames = 0
                speech_chunks.append(arr / 32768.0)
            elif speaking:
                silence_frames += 1
                speech_chunks.append(arr / 32768.0)
                if silence_frames >= END_SILENCE_FRAMES or len(speech_chunks) >= MAX_UTTERANCE_FRAMES:
                    if speech_frames >= MIN_SPEECH_FRAMES:
                        audio_16k = np.concatenate(speech_chunks).astype(np.float32)
                        text = await transcribe_pcm_16k(audio_16k)
                        if text and len(text) >= 2:
                            await self._execute_turn_and_speak(text)
                    speech_chunks.clear()
                    speaking = False
                    speech_frames = 0
                    silence_frames = 0

    async def _run_lifecycle(self):
        from playwright.async_api import async_playwright

        await _close_login_browser(mark_logged_in=False)

        temp_profile = False
        if _has_persistent_google_session() and len(_active_sessions) <= 1:
            profile_dir = CHROME_PROFILE_DIR
            _clean_chrome_locks(profile_dir)
            logger.info(f"[{self.req.session_id}] Usando perfil persistente con sesión de Google: {profile_dir}")
        else:
            # Perfil limpio por sesión: evita cookies de bloqueo/rate-limit de Google Meet para invitados
            profile_dir = tempfile.mkdtemp(prefix=f"kogniboard_meet_{self.req.session_id[:8]}_")
            temp_profile = True

        try:
            self._playwright = await async_playwright().start()
            os.makedirs(profile_dir, exist_ok=True)
            self._browser_ctx = await self._playwright.chromium.launch_persistent_context(
                user_data_dir=profile_dir,
                headless=False,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-dev-shm-usage",
                    "--use-fake-ui-for-media-stream",
                    "--autoplay-policy=no-user-gesture-required",
                    "--disable-blink-features=AutomationControlled",
                    "--window-size=1280,720",
                ],
                permissions=["microphone", "camera"],
                ignore_default_args=["--mute-audio", "--enable-automation"],
            )
            await self._browser_ctx.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
            )
            page = self._browser_ctx.pages[0] if self._browser_ctx.pages else await self._browser_ctx.new_page()

            await self._join_google_meet_page(page)

            self.status = "in_call"
            await notify_session_status(self.req.session_id, "in_call", api_url=self.api_url)
            logger.info(f"[{self.req.session_id}] Bot admitido y activo en Google Meet.")

            await self._audio_capture_loop(page)

            self.status = "ended"
            await notify_session_status(self.req.session_id, "ended", api_url=self.api_url)
        except asyncio.CancelledError:
            self.status = "ended"
            await notify_session_status(self.req.session_id, "ended", api_url=self.api_url)
        except Exception as exc:
            self.status = "failed"
            self.last_error = str(exc)
            logger.error(f"[{self.req.session_id}] Error en Meet Bot: {exc}", exc_info=True)
            await notify_session_status(self.req.session_id, "failed", last_error=str(exc), api_url=self.api_url)
        finally:
            if self._ffmpeg_capture and self._ffmpeg_capture.returncode is None:
                try:
                    self._ffmpeg_capture.terminate()
                except Exception:
                    pass
            if self._browser_ctx is not None:
                try:
                    await self._browser_ctx.close()
                except Exception:
                    pass
            if self._playwright is not None:
                try:
                    await self._playwright.stop()
                except Exception:
                    pass
            if temp_profile and os.path.isdir(profile_dir):
                shutil.rmtree(profile_dir, ignore_errors=True)
            _active_sessions.pop(self.req.session_id, None)


@app.get("/health")
async def health():
    return {
        "status": "online",
        "whisper_model": WHISPER_MODEL_NAME,
        "whisper_loaded": _whisper_model is not None,
        "active_calls": len(_active_sessions),
        "google_logged_in": _has_persistent_google_session(),
        "login_browser_open": _login_browser_ctx is not None,
        "vnc_url": "http://127.0.0.1:6080/vnc.html?autoconnect=true&resize=scale",
    }


@app.api_route("/auth/login-browser/start", methods=["GET", "POST"])
async def start_login_browser(request: Request):
    """Abre Chromium en noVNC (:6080) con /data/chrome_profile para iniciar sesión en Google una sola vez."""
    global _login_playwright, _login_browser_ctx
    from playwright.async_api import async_playwright

    await _close_login_browser(mark_logged_in=False)

    # Si aún no hay sesión de Google marcada, limpiar cookies viejas de invitado antes de loguearse
    if not _has_persistent_google_session() and os.path.isdir(CHROME_PROFILE_DIR):
        for entry in os.listdir(CHROME_PROFILE_DIR):
            path = os.path.join(CHROME_PROFILE_DIR, entry)
            try:
                if os.path.isdir(path) and not os.path.islink(path):
                    shutil.rmtree(path, ignore_errors=True)
                else:
                    os.unlink(path)
            except OSError:
                pass

    _clean_chrome_locks(CHROME_PROFILE_DIR)
    _login_playwright = await async_playwright().start()
    _login_browser_ctx = await _login_playwright.chromium.launch_persistent_context(
        user_data_dir=CHROME_PROFILE_DIR,
        headless=False,
        args=[
            "--no-sandbox",
            "--disable-setuid-sandbox",
            "--disable-dev-shm-usage",
            "--disable-blink-features=AutomationControlled",
            "--window-size=1280,720",
            "--window-position=0,0",
            "--start-maximized",
        ],
        viewport={"width": 1260, "height": 680},
        ignore_default_args=["--enable-automation"],
    )
    await _login_browser_ctx.add_init_script(
        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
    )
    page = _login_browser_ctx.pages[0] if _login_browser_ctx.pages else await _login_browser_ctx.new_page()
    await page.goto("https://accounts.google.com/ServiceLogin?continue=https://meet.google.com/", wait_until="domcontentloaded", timeout=45000)
    logger.info("Navegador de login de Google abierto en noVNC (:6080).")
    vnc_url = "http://127.0.0.1:6080/vnc.html?autoconnect=true&resize=scale"
    if request.method == "GET":
        return RedirectResponse(url=vnc_url, status_code=302)
    return {
        "status": "open",
        "vnc_url": vnc_url,
    }


@app.api_route("/auth/login-browser/stop", methods=["GET", "POST"])
async def stop_login_browser(request: Request, save_session: bool = True):
    """Cierra el navegador de login, verifica cookies reales de Google y guarda el estado."""
    verified = await _close_login_browser(mark_logged_in=save_session)
    logged_in = _has_persistent_google_session()
    logger.info(f"Navegador de login cerrado (google_logged_in={logged_in}, verified={verified}).")
    if request.method == "GET":
        if verified or logged_in:
            return HTMLResponse(
                "<html><body style='font-family:sans-serif;background:#09090b;color:#f4f4f5;padding:32px'>"
                "<h2>✅ Sesión de Google guardada correctamente</h2>"
                "<p>Ya puedes cerrar esta pestaña y enviar a tus agentes a Google Meet desde KogniBoard.</p>"
                "</body></html>"
            )
        return HTMLResponse(
            "<html><body style='font-family:sans-serif;background:#09090b;color:#f4f4f5;padding:32px'>"
            "<h2>⚠️ No se detectó una sesión de Google iniciada</h2>"
            "<p>Vuelve a abrir <a style='color:#38bdf8' href='/auth/login-browser/start'>el navegador de login</a>, "
            "completa el inicio de sesión hasta ver Google Meet y luego vuelve a abrir esta página.</p>"
            "</body></html>",
            status_code=200,
        )
    return {
        "status": "closed",
        "google_logged_in": logged_in,
        "verified_google_cookies": verified,
    }


@app.post("/sessions/join")
async def join_session(
    req: JoinSessionRequest,
    x_boardroom_worker_secret: Optional[str] = Header(default=None),
):
    if x_boardroom_worker_secret != WORKER_SECRET:
        raise HTTPException(status_code=403, detail="Invalid worker secret")

    existing = _active_sessions.get(req.session_id)
    if existing:
        return {"session_id": req.session_id, "status": existing.status}

    sess = MeetBotSession(req)
    _active_sessions[req.session_id] = sess
    sess.start()
    return {"session_id": req.session_id, "status": "joining"}


@app.post("/sessions/{session_id}/leave")
async def leave_session(
    session_id: str,
    x_boardroom_worker_secret: Optional[str] = Header(default=None),
):
    if x_boardroom_worker_secret != WORKER_SECRET:
        raise HTTPException(status_code=403, detail="Invalid worker secret")

    sess = _active_sessions.get(session_id)
    if not sess:
        return {"session_id": session_id, "status": "ended"}
    await sess.stop()
    return {"session_id": session_id, "status": "ended"}


@app.get("/sessions/{session_id}")
async def get_session(
    session_id: str,
    x_boardroom_worker_secret: Optional[str] = Header(default=None),
):
    if x_boardroom_worker_secret != WORKER_SECRET:
        raise HTTPException(status_code=403, detail="Invalid worker secret")

    sess = _active_sessions.get(session_id)
    if not sess:
        return {"session_id": session_id, "status": "not_found"}
    return {
        "session_id": session_id,
        "status": sess.status,
        "last_error": sess.last_error,
        "uptime_sec": int(time.time() - sess.started_at),
    }
