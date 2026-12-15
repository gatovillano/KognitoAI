#!/usr/bin/env bash
# Instalador Linux del agente puente MCP de Kognito (usuario, sin sudo).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
DEST="${HOME}/.local/share/kognito-mcp-agent"
CONF="${HOME}/.config/kognito-mcp-agent"
mkdir -p "$DEST" "$CONF"
cp -p "$HERE/agent.py" "$HERE/requirements.txt" "$DEST/"
[ -f "$HERE/agent-allowlist.json" ] && cp -p "$HERE/agent-allowlist.json" "$DEST/agent-allowlist.json" || true
[ -f "$DEST/agent-allowlist.json" ] || echo '{"commands": []}' > "$DEST/agent-allowlist.json"
python3 -m pip install --user -r "$DEST/requirements.txt"
if [ ! -f "$CONF/agent.env" ]; then
  cat > "$CONF/agent.env" <<'ENV'
KOGNITO_SERVER_URL=https://api.kognitoai.cloud
KOGNITO_AGENT_TOKEN=
ENV
  chmod 600 "$CONF/agent.env"
  echo "Creado $CONF/agent.env — edítalo con tu URL y tu JWT de Kognito."
fi
cat > "${HOME}/.config/systemd/user/kognito-mcp-agent.service" <<'UNIT'
[Unit]
Description=Kognito MCP Agent (puente local)
After=network-online.target

[Service]
ExecStart=/usr/bin/env python3 %h/.local/share/kognito-mcp-agent/agent.py
EnvironmentFile=%h/.config/kognito-mcp-agent/agent.env
Environment=KOGNITO_AGENT_ALLOWLIST=%h/.local/share/kognito-mcp-agent/agent-allowlist.json
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload || true
echo "Instalado. Edita $CONF/agent.env y luego:"
echo "  systemctl --user enable --now kognito-mcp-agent"
echo "  journalctl --user -u kognito-mcp-agent -f"
