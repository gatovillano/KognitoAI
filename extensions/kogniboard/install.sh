#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KOGNITO_DIR="${1:-$HOME/Proyectos/KognitoAI}"

if [ -x "$KOGNITO_DIR/venv_host/bin/python" ]; then
  PYTHON_BIN="$KOGNITO_DIR/venv_host/bin/python"
else
  PYTHON_BIN="python3"
fi

echo "🚀 Instalando KogniBoard usando $PYTHON_BIN..."
"$PYTHON_BIN" "$SCRIPT_DIR/install.py" --kognito-dir "$KOGNITO_DIR"
