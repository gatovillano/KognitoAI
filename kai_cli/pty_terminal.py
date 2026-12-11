"""Soporte de terminal PTY en tiempo real (embebida en chat y modo shell interactivo)."""

import asyncio
import json
import os
import re
import shutil
import signal
import sys
import termios
import tty
from typing import Callable, Optional

import websockets

from kai_cli.client import AsyncKognitoClient
from kai_cli.ui import console

# Secuencias ANSI CSI / OSC / escapes simples para limpiar salida en paneles Rich
_ANSI_ESCAPE_RE = re.compile(
    r"(?:\x1B[@-Z\\-_]|\x1B\[[0-?]*[ -/]*[@-~]|\x1B\][^\x07\x1B]*(?:\x07|\x1B\\))"
)


def clean_pty_output(raw_text: str) -> str:
    """Limpia secuencias ANSI y normaliza retornos de carro para visualización en panel."""
    if not raw_text:
        return ""
    cleaned = _ANSI_ESCAPE_RE.sub("", raw_text)
    cleaned = cleaned.replace("\r\n", "\n")
    # Simular \r (sobrescritura de línea en barras de progreso)
    lines = []
    for line in cleaned.split("\n"):
        if "\r" in line:
            line = line.split("\r")[-1]
        lines.append(line)
    return "\n".join(lines)


class PtySessionWatcher:
    """Escucha una sesión PTY de `terminal_executor` vía WebSocket y acumula su salida."""

    def __init__(
        self,
        client: AsyncKognitoClient,
        account_id: str,
        session_id: str,
        command: str = "",
        on_update: Optional[Callable[[], None]] = None,
    ):
        self.client = client
        self.account_id = account_id
        self.session_id = session_id
        self.command = command
        self.on_update = on_update
        self.raw_buffer: str = ""
        self.active: bool = True
        self.error: Optional[str] = None
        self._task: Optional[asyncio.Task] = None

    @property
    def text(self) -> str:
        return clean_pty_output(self.raw_buffer)

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._listen())

    async def stop(self) -> None:
        self.active = False
        if self._task and not self._task.done():
            try:
                await asyncio.wait_for(self._task, timeout=1.5)
            except asyncio.TimeoutError:
                self._task.cancel()
            except Exception:
                pass

    async def _listen(self) -> None:
        ws_url = self.client.ws_terminal_url(self.account_id, session_id=self.session_id)
        try:
            async with websockets.connect(ws_url, open_timeout=20) as ws:
                while True:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                    except asyncio.TimeoutError:
                        if not self.active:
                            break
                        continue
                    except websockets.ConnectionClosed:
                        break

                    if raw in ("ping", "pong"):
                        continue

                    try:
                        msg = json.loads(raw)
                    except json.JSONDecodeError:
                        self.raw_buffer += str(raw)
                        if self.on_update:
                            self.on_update()
                        continue

                    msg_session = msg.get("session_id")
                    if msg_session and msg_session != self.session_id:
                        continue

                    msg_type = msg.get("type")
                    if msg_type == "output":
                        self.raw_buffer += msg.get("data", "")
                        if len(self.raw_buffer) > 120_000:
                            self.raw_buffer = self.raw_buffer[-100_000:]
                        if self.on_update:
                            self.on_update()
                    elif msg_type == "error":
                        self.error = msg.get("data", "Error en sesión PTY")
                        self.raw_buffer += f"\n[PTY Error: {self.error}]\n"
                        if self.on_update:
                            self.on_update()
                        break
        except Exception as exc:
            self.error = str(exc)
        finally:
            self.active = False
            if self.on_update:
                self.on_update()


async def run_interactive_terminal(client: AsyncKognitoClient, account_id: str) -> None:
    """Abre una terminal PTY interactiva remota en modo raw sobre WebSocket."""
    if not sys.stdin.isatty():
        console.print("[error]❌ La terminal interactiva requiere un TTY.[/error]")
        return

    ws_url = client.ws_terminal_url(account_id)
    cols, rows = shutil.get_terminal_size((120, 36))
    console.print("[info]💻 Conectando a la terminal PTY remota... (Ctrl+] o 'exit' para volver)[/info]")

    stdin_fd = sys.stdin.fileno()
    old_tty_attrs = termios.tcgetattr(stdin_fd)
    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()

    try:
        async with websockets.connect(ws_url, open_timeout=20) as ws:
            await ws.send(json.dumps({"type": "resize", "cols": cols, "rows": rows}))

            tty.setraw(stdin_fd)

            def _on_resize() -> None:
                c, r = shutil.get_terminal_size((120, 36))
                asyncio.create_task(ws.send(json.dumps({"type": "resize", "cols": c, "rows": r})))

            try:
                loop.add_signal_handler(signal.SIGWINCH, _on_resize)
            except NotImplementedError:
                pass

            async def _read_stdin() -> None:
                while not stop_event.is_set():
                    data = await loop.run_in_executor(None, os.read, stdin_fd, 1024)
                    if not data:
                        stop_event.set()
                        break
                    # Ctrl+] (0x1d) cierra localmente la sesión PTY
                    if b"\x1d" in data:
                        stop_event.set()
                        break
                    await ws.send(json.dumps({"type": "input", "data": data.decode("utf-8", errors="replace")}))

            async def _read_ws() -> None:
                try:
                    async for raw in ws:
                        if raw in ("ping", "pong"):
                            continue
                        try:
                            msg = json.loads(raw)
                        except json.JSONDecodeError:
                            sys.stdout.write(str(raw))
                            sys.stdout.flush()
                            continue

                        msg_type = msg.get("type")
                        if msg_type == "output":
                            sys.stdout.write(msg.get("data", ""))
                            sys.stdout.flush()
                        elif msg_type == "error":
                            sys.stdout.write(f"\r\n\x1b[31m[PTY] {msg.get('data', '')}\x1b[0m\r\n")
                            sys.stdout.flush()
                            break
                except websockets.ConnectionClosed:
                    pass
                finally:
                    stop_event.set()

            stdin_task = asyncio.create_task(_read_stdin())
            ws_task = asyncio.create_task(_read_ws())
            await stop_event.wait()
            stdin_task.cancel()
            ws_task.cancel()
    except Exception as exc:
        console.print(f"\n[error]❌ Error conectando a la terminal PTY: {exc}[/error]")
    finally:
        try:
            loop.remove_signal_handler(signal.SIGWINCH)
        except Exception:
            pass
        termios.tcsetattr(stdin_fd, termios.TCSADRAIN, old_tty_attrs)
        console.print("\n[system]💻 Sesión de terminal PTY cerrada.[/system]\n")
