# Instalador Windows del agente puente MCP de Kognito (usuario actual).
$ErrorActionPreference = "Stop"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Dest = Join-Path $env:LOCALAPPDATA "KognitoMcpAgent"
New-Item -ItemType Directory -Force -Path $Dest | Out-Null
Copy-Item (Join-Path $Here "agent.py") $Dest -Force
Copy-Item (Join-Path $Here "requirements.txt") $Dest -Force
if (Test-Path (Join-Path $Here "agent-allowlist.json")) {
  Copy-Item (Join-Path $Here "agent-allowlist.json") $Dest -Force
}
if (-not (Test-Path (Join-Path $Dest "agent-allowlist.json"))) {
  '{"commands": []}' | Set-Content -Encoding UTF8 (Join-Path $Dest "agent-allowlist.json")
}
python -m pip install --user -r (Join-Path $Dest "requirements.txt")
$EnvFile = Join-Path $Dest "agent.env"
if (-not (Test-Path $EnvFile)) {
  @"
KOGNITO_SERVER_URL=https://api.kognitoai.cloud
KOGNITO_AGENT_TOKEN=
"@ | Set-Content -Encoding UTF8 $EnvFile
  Write-Host "Creado $EnvFile - editalo con tu URL y tu JWT de Kognito."
}
$TaskName = "KognitoMcpAgent"
$Action = New-ScheduledTaskAction -Execute "pythonw.exe" -Argument "`"$(Join-Path $Dest 'agent.py')`"" -WorkingDirectory $Dest
$Trigger = New-ScheduledTaskTrigger -AtLogOn
Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Force | Out-Null
Write-Host "Instalado. Edita $EnvFile, agrega comandos a agent-allowlist.json y ejecuta:"
Write-Host "  Start-ScheduledTask -TaskName $TaskName"
