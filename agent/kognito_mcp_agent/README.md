# Kognito MCP Agent (puente local)

Este agente corre **en tu computadora**. Conecta hacia Kognito por
WebSocket saliente y ejecuta ahí los servidores MCP stdio (mouse,
teclado, ventanas, terminal, navegador) que definas en Kognito.
El servidor nunca ejecuta esos comandos ni te envía shell arbitrario:
solo mensajes MCP tipados (`mcp/open`, `mcp/list_tools`,
`mcp/call_tool`, `mcp/close`).

## Seguridad: allowlist local

Nada se ejecuta sin estar en `agent-allowlist.json` (junto a
`agent.py`). Edítalo en tu PC y agrega solo los ejecutables en los
que confías, por ejemplo:

```json
{ "commands": ["python", "node", "npx", "hyprctl"] }
```

## Linux

```bash
bash install-linux.sh
# luego edita ~/.config/kognito-mcp-agent/agent.env con tu URL y token
systemctl --user enable --now kognito-mcp-agent
```

## Windows

```powershell
powershell -ExecutionPolicy Bypass -File .\install-windows.ps1
# luego edita %LOCALAPPDATA%\KognitoMcpAgent\agent.env
```

## Manual (cualquier sistema)

```bash
pip install -r requirements.txt
KOGNITO_SERVER_URL=https://tu-servidor KOGNITO_AGENT_TOKEN=<tu JWT> python agent.py
```

El token es el JWT de tu cuenta Kognito (el mismo de tu sesión web,
guardado en tu navegador como `authToken`).
