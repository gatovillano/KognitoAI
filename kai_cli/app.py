"""Ensamblaje principal del CLI de Kognito AI (`kai`)."""

import asyncio
import sys
from typing import Tuple

import click
from rich.panel import Panel

from kai_cli.chat import CommandExecutor, interactive_chat, one_shot_ask
from kai_cli.client import AsyncKognitoClient
from kai_cli.commands.auth import config, login, logout, status, whoami
from kai_cli.commands.event import event
from kai_cli.commands.files import cloud, kb
from kai_cli.commands.memory import memory
from kai_cli.commands.note import note
from kai_cli.commands.task import task
from kai_cli.commands.thread import thread
from kai_cli.commands.workspace import workspace
from kai_cli.config import get_account_id, get_api_url, get_token
from kai_cli.pty_terminal import run_interactive_terminal
from kai_cli.ui import console


@click.group()
def cli() -> None:
    """🧠 Kognito AI CLI - Tu exocerebro en la terminal."""


@cli.command()
def chat() -> None:
    """💬 Iniciar sesión de chat interactivo con KAI (streaming + PTY)."""
    asyncio.run(interactive_chat())


@cli.command()
@click.argument("prompt", nargs=-1)
@click.option("-f", "--file", "files", multiple=True, help="Adjuntar archivo(s) locales como contexto")
@click.option("--kb", "kb_files", multiple=True, help="Adjuntar documento(s) de la Base de Conocimientos (nombre o ID)")
@click.option("--cloud", "cloud_files", multiple=True, help="Adjuntar archivo(s) de la Nube OnlyOffice (nombre o ID)")
@click.option("-t", "--thread", "thread_id", default=None, help="ID del hilo a utilizar")
@click.option("-w", "--workspace", "workspace_ref", default=None, help="Nombre o ID del workspace")
@click.option("--raw", is_flag=True, help="Salida sin formato Rich (ideal para pipes)")
def ask(
    prompt: Tuple[str, ...],
    files: Tuple[str, ...],
    kb_files: Tuple[str, ...],
    cloud_files: Tuple[str, ...],
    thread_id: str | None,
    workspace_ref: str | None,
    raw: bool,
) -> None:
    """⚡ Consulta rápida one-shot a KAI (soporta stdin, @archivo, @kb:... y @cloud:...)."""
    parts = list(prompt)
    stdin_text = ""
    if not sys.stdin.isatty():
        stdin_text = sys.stdin.read().strip()

    full_prompt = " ".join(parts).strip()
    if stdin_text and full_prompt:
        full_prompt = f"{full_prompt}\n\n```text\n{stdin_text}\n```"
    elif stdin_text:
        full_prompt = stdin_text

    if not full_prompt:
        console.print("[warning]Uso: kai ask \"tu pregunta\" (o pasa contenido por stdin).[/warning]")
        return

    asyncio.run(
        one_shot_ask(
            prompt=full_prompt,
            files=list(files),
            kb_refs=list(kb_files),
            cloud_refs=list(cloud_files),
            thread_id=thread_id,
            workspace_ref=workspace_ref,
            raw=raw,
        )
    )


@cli.command()
@click.argument("command_str")
def run(command_str: str) -> None:
    """🖥️ Ejecuta un comando en la terminal local."""
    executor = CommandExecutor()
    console.print(Panel(f"[info]Ejecutando:[/info] [cmd]{command_str}[/cmd]", border_style="spring_green3"))
    try:
        for output in executor.execute(command_str):
            console.print(output)
    except Exception as exc:
        console.print(f"[error]Error ejecutando comando: {exc}[/error]")
    console.print()


@cli.command()
def terminal() -> None:
    """💻 Abre una sesión de terminal PTY remota interactiva con el servidor."""
    account_id = get_account_id()
    token = get_token()
    if not account_id or not token:
        console.print("[error]❌ No has iniciado sesión. Ejecuta 'kai login' primero.[/error]")
        return
    client = AsyncKognitoClient(get_api_url(), token)
    asyncio.run(run_interactive_terminal(client, account_id))


# Registrar comandos y grupos
cli.add_command(login)
cli.add_command(logout)
cli.add_command(status)
cli.add_command(whoami)
cli.add_command(config)
cli.add_command(workspace)
cli.add_command(note)
cli.add_command(task)
cli.add_command(event)
cli.add_command(memory)
cli.add_command(thread)
cli.add_command(kb)
cli.add_command(cloud)
