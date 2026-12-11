"""Endpoints públicos para instalar el CLI `kai` vía `curl | bash`."""

import io
import os
import tarfile
from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse, Response

router = APIRouter()

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PUBLIC_URL = os.environ.get("CLI_PUBLIC_URL", "https://kognitoai.cloud").rstrip("/")


def _resolve_ws_url(base_url: str) -> str:
    ws_url = os.environ.get("CLI_WS_URL") or os.environ.get("NEXT_PUBLIC_API_URL")
    if not ws_url:
        env_file = PROJECT_ROOT / ".env"
        if env_file.exists():
            for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.startswith("NEXT_PUBLIC_API_URL="):
                    ws_url = line.split("=", 1)[1].strip().strip('"').strip("'")
                    break
    return (ws_url or base_url).rstrip("/")

CLI_PYPROJECT_TOML = """[build-system]
requires = ["setuptools>=68.0"]
build-backend = "setuptools.build_meta"

[project]
name = "kognito-cli"
version = "2.0.0"
description = "Kognito AI CLI (kai) - Exocerebro en tu terminal con streaming y PTY"
requires-python = ">=3.10"
dependencies = [
    "click>=8.1.0",
    "httpx>=0.27.0",
    "websockets>=12.0",
    "rich>=13.7.0",
    "prompt_toolkit>=3.0.43",
    "PyJWT>=2.8.0",
]

[project.scripts]
kai = "kai_cli.app:cli"

[tool.setuptools]
py-modules = ["kai"]

[tool.setuptools.packages.find]
include = ["kai_cli*"]
"""


def _resolve_public_url(request: Request, explicit_url: str | None = None) -> str:
    if explicit_url and explicit_url.startswith(("http://", "https://")):
        return explicit_url.rstrip("/")

    fwd_host = request.headers.get("x-forwarded-host")
    fwd_proto = request.headers.get("x-forwarded-proto", "https")
    if fwd_host:
        host = fwd_host.split(",")[0].strip()
        if not host.startswith(("localhost", "127.0.0.1", "backend", "api")):
            return f"{fwd_proto}://{host}".rstrip("/")

    host_hdr = request.headers.get("host", "")
    if host_hdr and not host_hdr.startswith(("localhost", "127.0.0.1", "backend", "api")):
        scheme = request.url.scheme or "https"
        return f"{scheme}://{host_hdr}".rstrip("/")

    return DEFAULT_PUBLIC_URL


def _build_cli_bundle_bytes() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        # 1. pyproject.toml exclusivo del CLI
        pyproject_bytes = CLI_PYPROJECT_TOML.encode("utf-8")
        info = tarfile.TarInfo(name="kognito-cli/pyproject.toml")
        info.size = len(pyproject_bytes)
        tar.addfile(info, io.BytesIO(pyproject_bytes))

        # 2. kai.py
        kai_path = PROJECT_ROOT / "kai.py"
        if kai_path.exists():
            tar.add(kai_path, arcname="kognito-cli/kai.py")

        # 3. Paquete kai_cli/
        cli_dir = PROJECT_ROOT / "kai_cli"
        if cli_dir.exists():
            for file_path in sorted(cli_dir.rglob("*.py")):
                if "__pycache__" in file_path.parts:
                    continue
                rel = file_path.relative_to(PROJECT_ROOT)
                tar.add(file_path, arcname=f"kognito-cli/{rel.as_posix()}")

    buf.seek(0)
    return buf.read()


@router.get("/api/cli/bundle.tar.gz", include_in_schema=False)
async def download_cli_bundle() -> Response:
    """Devuelve el paquete comprimido del CLI `kai` listo para pip install."""
    data = _build_cli_bundle_bytes()
    return Response(
        content=data,
        media_type="application/gzip",
        headers={
            "Content-Disposition": 'attachment; filename="kognito-cli.tar.gz"',
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
        },
    )


@router.get("/api/cli/install.sh", response_class=PlainTextResponse, include_in_schema=False)
async def get_cli_install_script(request: Request, url: str | None = None) -> PlainTextResponse:
    """Genera el script bash instalador de `kai` apuntando al servidor actual."""
    base_url = _resolve_public_url(request, explicit_url=url)
    ws_url = _resolve_ws_url(base_url)

    script = f"""#!/usr/bin/env bash
set -euo pipefail

BASE_URL="{base_url}"
KOGNITO_HOME="$HOME/.kognito"
VENV_DIR="$KOGNITO_HOME/venv"
BIN_DIR="$HOME/.local/bin"
TMP_DIR="$(mktemp -d)"

cleanup() {{
  rm -rf "$TMP_DIR"
}}
trap cleanup EXIT

echo "🧠 Instalando Kognito AI CLI (kai) desde $BASE_URL ..."

if ! command -v python3 >/dev/null 2>&1; then
  echo "❌ Error: python3 no está instalado (se requiere Python 3.10+)."
  exit 1
fi

if ! command -v curl >/dev/null 2>&1; then
  echo "❌ Error: curl no está instalado."
  exit 1
fi

mkdir -p "$KOGNITO_HOME" "$BIN_DIR"

echo "📦 Descargando paquete CLI..."
curl -fsSL "$BASE_URL/api/cli/bundle.tar.gz?v=$(date +%s)" -o "$TMP_DIR/kognito-cli.tar.gz"
tar -xzf "$TMP_DIR/kognito-cli.tar.gz" -C "$TMP_DIR"

if [ ! -d "$VENV_DIR" ]; then
  echo "🐍 Creando entorno virtual aislado en $VENV_DIR ..."
  python3 -m venv "$VENV_DIR"
fi

echo "⚙️ Instalando dependencias de kai..."
"$VENV_DIR/bin/pip" install --quiet --upgrade pip
"$VENV_DIR/bin/pip" uninstall -y kognito-cli >/dev/null 2>&1 || true
"$VENV_DIR/bin/pip" install --quiet --upgrade "$TMP_DIR/kognito-cli"

ln -sf "$VENV_DIR/bin/kai" "$BIN_DIR/kai"
chmod +x "$BIN_DIR/kai"

# Preconfigurar api_url sin sobrescribir token u otras preferencias previas
"$VENV_DIR/bin/python" - <<PY
import json
from pathlib import Path

cfg_path = Path.home() / ".kognito" / "config.json"
data = {{}}
if cfg_path.exists():
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        data = {{}}
data["api_url"] = "{base_url}"
data["ws_url"] = "{ws_url}"
cfg_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
PY

if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
  EXPORT_LINE='export PATH="$HOME/.local/bin:$PATH"'
  for rc in "$HOME/.bashrc" "$HOME/.zshrc"; do
    if [ -f "$rc" ] && ! grep -qF "$BIN_DIR" "$rc"; then
      echo "" >> "$rc"
      echo "# Kognito AI CLI" >> "$rc"
      echo "$EXPORT_LINE" >> "$rc"
    fi
  done
  echo "⚠️  Se añadió $BIN_DIR a tu PATH. Ejecuta 'source ~/.bashrc' (o abre una nueva terminal)."
fi

echo ""
echo "✅ ¡Kognito AI CLI (kai) instalado correctamente!"
echo "👉 Siguiente paso:"
echo "   1. kai login"
echo "   2. kai chat"
"""
    return PlainTextResponse(
        content=script,
        media_type="text/x-shellscript",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
        },
    )
