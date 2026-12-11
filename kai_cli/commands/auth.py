"""Comandos de autenticación, estado y configuración del CLI."""

import asyncio
import time
from datetime import datetime

import click
import httpx
from rich.box import ROUNDED
from rich.panel import Panel
from rich.status import Status
from rich.table import Table

from kai_cli.config import (
    CONFIG_FILE,
    DEFAULT_API_URL,
    get_account_id,
    get_api_url,
    get_token,
    get_token_expiry,
    load_config,
    update_config,
)
from kai_cli.ui import console


async def _login_telegram(api_url: str) -> None:
    identifier = click.prompt("Alias/ID de Telegram")
    async with httpx.AsyncClient() as client:
        try:
            with Status("[cyan]Solicitando código...", console=console):
                resp = await client.post(f"{api_url}/api/auth/request-code", json={"identifier": identifier})
            if resp.status_code != 200:
                console.print(f"[error]❌ Error:[/error] {resp.json().get('detail', 'Error')}")
                return
            console.print("[success]✅ Código enviado.[/success]")
            code = click.prompt("Introduce el código")
            with Status("[cyan]Verificando...", console=console):
                resp = await client.post(
                    f"{api_url}/api/auth/verify-code",
                    json={"identifier": identifier, "code": code},
                )
            if resp.status_code == 200:
                update_config(token=resp.json().get("access_token", ""))
                console.print(Panel("[bold green]🎉 ¡Sesión iniciada![/bold green]", border_style="green"))
            else:
                console.print("[error]❌ Código inválido.[/error]")
        except Exception as exc:
            console.print(f"[error]❌ Error de conexión:[/error] {exc}")


async def _login_email(api_url: str) -> None:
    email = click.prompt("Email")
    password = click.prompt("Contraseña", hide_input=True)
    async with httpx.AsyncClient() as client:
        try:
            with Status("[cyan]Iniciando sesión...", console=console):
                resp = await client.post(f"{api_url}/api/auth/login", json={"email": email, "password": password})
            if resp.status_code == 200:
                update_config(token=resp.json().get("access_token", ""))
                console.print(Panel("[bold green]🎉 ¡Sesión iniciada![/bold green]", border_style="green"))
            else:
                console.print("[error]❌ Credenciales incorrectas.[/error]")
        except Exception as exc:
            console.print(f"[error]❌ Error de conexión:[/error] {exc}")


@click.command()
@click.option("--url", default=None, help=f"URL de la API de Kognito (por defecto {DEFAULT_API_URL})")
def login(url: str | None) -> None:
    """🔐 Inicia sesión en Kognito AI."""
    target_url = (url or get_api_url() or DEFAULT_API_URL).rstrip("/")
    update_config(api_url=target_url)
    console.print(Panel.fit("🔐 [bold cyan]AUTENTICACIÓN REQUERIDA[/bold cyan]", border_style="cyan", box=ROUNDED))
    method = click.prompt("Método", type=click.Choice(["telegram", "email"]), default="telegram")
    if method == "telegram":
        asyncio.run(_login_telegram(target_url))
    else:
        asyncio.run(_login_email(target_url))


@click.command()
def logout() -> None:
    """🚪 Cierra la sesión local eliminando el token almacenado."""
    update_config(token=None)
    console.print("[success]✅ Sesión cerrada localmente.[/success]")


@click.command()
def status() -> None:
    """🩺 Verifica la conexión con la API, el token y la configuración activa."""
    cfg = load_config()
    api_url = get_api_url()
    token = get_token()
    account_id = get_account_id()
    exp = get_token_expiry()

    api_status = "[error]✖ Sin conexión[/error]"
    latency_str = "-"
    auth_status = "[warning]No autenticado[/warning]"

    start = time.perf_counter()
    try:
        with httpx.Client(timeout=5.0) as client:
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            resp = client.get(f"{api_url}/api/threads?limit=1", headers=headers)
            latency_ms = int((time.perf_counter() - start) * 1000)
            latency_str = f"{latency_ms} ms"
            if resp.status_code == 200:
                api_status = "[success]● En línea[/success]"
                auth_status = "[success]✔ Token válido[/success]"
            elif resp.status_code in (401, 403):
                api_status = "[success]● En línea[/success]"
                auth_status = "[error]✖ Token expirado o inválido[/error]"
            else:
                api_status = f"[warning]● HTTP {resp.status_code}[/warning]"
    except Exception as exc:
        api_status = f"[error]✖ Error ({exc})[/error]"

    exp_str = "-"
    if exp:
        exp_str = datetime.fromtimestamp(exp).strftime("%Y-%m-%d %H:%M")

    table = Table(title="🩺 Estado de Kognito CLI", box=ROUNDED, show_header=False)
    table.add_column("Campo", style="bold cyan")
    table.add_column("Valor", style="white")
    table.add_row("API URL", api_url)
    table.add_row("Conexión API", f"{api_status} ({latency_str})")
    table.add_row("Autenticación", auth_status)
    table.add_row("Account ID", account_id or "-")
    table.add_row("Expira Token", exp_str)
    table.add_row("Workspace activo", cfg.get("default_workspace_name") or "Global")
    table.add_row("Hilo activo", (cfg.get("last_thread_id") or "-")[:8])
    table.add_row("Archivo config", str(CONFIG_FILE))
    console.print(table)


@click.command()
def whoami() -> None:
    """👤 Muestra la identidad de la cuenta autenticada."""
    account_id = get_account_id()
    if not account_id:
        console.print("[warning]⚠️ No hay sesión activa. Ejecuta 'kai login'.[/warning]")
        return
    console.print(f"[info]Account ID:[/info] [bold white]{account_id}[/bold white]")
    console.print(f"[info]API URL:[/info] {get_api_url()}")


@click.group()
def config() -> None:
    """⚙️ Ver o modificar la configuración local de Kognito CLI."""


@config.command(name="list")
def config_list() -> None:
    """Muestra la configuración actual (ocultando el token completo)."""
    cfg = load_config()
    table = Table(title="⚙️ Configuración (~/.kognito/config.json)", box=ROUNDED)
    table.add_column("Clave", style="bold cyan")
    table.add_column("Valor", style="white")
    for k, v in cfg.items():
        if k == "token" and isinstance(v, str) and len(v) > 16:
            display = f"{v[:8]}...{v[-6:]}"
        else:
            display = str(v)
        table.add_row(k, display)
    console.print(table)


@config.command(name="set")
@click.argument("key")
@click.argument("value")
def config_set(key: str, value: str) -> None:
    """Establece una clave de configuración."""
    parsed: object = value
    if value.lower() in ("true", "false"):
        parsed = value.lower() == "true"
    elif value.isdigit():
        parsed = int(value)
    update_config(**{key: parsed})
    console.print(f"[success]✅ {key} = {parsed}[/success]")
