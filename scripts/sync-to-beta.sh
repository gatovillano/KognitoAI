#!/usr/bin/env bash
# sync-to-beta.sh — Promueve codigo desde KognitoAI (local) a KognitoAI-beta (snapshot beta)
# Uso:
#   scripts/sync-to-beta.sh --dry-run     # muestra que cambiaria, no toca nada (default seguro)
#   scripts/sync-to-beta.sh --apply       # sincroniza worktree actual -> beta
#   scripts/sync-to-beta.sh --apply --committed  # sincroniza solo HEAD commiteado (git archive)
#   scripts/sync-to-beta.sh --apply --build      # tras sync, construye imagenes desde beta (no recrea contenedores)
# Protecciones: nunca copia .env local, nunca borra .env.beta-local de beta, excluye venv/node_modules/.next/.git
set -euo pipefail
SRC="${SRC:-/home/gato/Proyectos/KognitoAI}"
DST="${DST:-/home/gato/Proyectos/KognitoAI-beta}"
MODE="dry-run"; COMMITTED=0; BUILD=0
for a in "$@"; do case "$a" in
  --dry-run) MODE="dry-run";;
  --apply) MODE="apply";;
  --committed) COMMITTED=1;;
  --worktree) COMMITTED=0;;
  --build) BUILD=1;;
  -h|--help) sed -n '2,10p' "$0"; exit 0;;
  *) echo "Arg desconocido: $a" >&2; exit 2;;
esac; done
[ -d "$SRC" ] || { echo "SRC no existe: $SRC" >&2; exit 1; }
mkdir -p "$DST"
EXCLUDES=(
  --exclude='.git/' --exclude='.next/' --exclude='.next.prev-boardroom/'
  --exclude='node_modules/' --exclude='venv/' --exclude='venv_host/' --exclude='.venv/' --exclude='env/'
  --exclude='__pycache__/' --exclude='**/__pycache__/' --exclude='*.pyc' --exclude='.pytest_cache/'
  --exclude='.kognito_tmp/' --exclude='logs/' --exclude='backups_c1_gate/' --exclude='backups/'
  --exclude='desktop/' --exclude='Kontakt 8/' --exclude='Helper/' --exclude='Libraries/' --exclude='UserData/'
  --exclude='altero/' --exclude='cyberpunk-neon-cursors/' --exclude='data-gym-cache/' --exclude='torchinductor_gato/'
  --exclude='storage/' --exclude='media/' --exclude='.env' --exclude='.env.bak.*' --exclude='.env.beta-local'
  --exclude='Install.exe' --exclude='*.bak' --exclude='*.bak-*' --exclude='.cache/' --exclude='thumbnails/' --exclude='scratch/' --exclude='BETA_SNAPSHOT_INFO.txt'
)
echo "SRC=$SRC"; echo "DST=$DST"; echo "MODE=$MODE COMMITTED=$COMMITTED BUILD=$BUILD"
if [ "$COMMITTED" = "1" ]; then
  echo "Modo committed: git archive HEAD -> $DST (luego se restaura .env.beta-local si existia)"
  [ -f "$DST/.env.beta-local" ] && cp -p "$DST/.env.beta-local" /tmp/.env.beta-local.keep && chmod 600 /tmp/.env.beta-local.keep || true
  if [ "$MODE" = "dry-run" ]; then echo "[dry-run] git -C $SRC archive HEAD | tar -tvf - | head"; git -C "$SRC" archive HEAD | tar -tvf - | head -n 50; echo "[dry-run] no se escribio nada"; exit 0; fi
  git -C "$SRC" archive HEAD | tar -x -C "$DST"
  [ -f /tmp/.env.beta-local.keep ] && cp -p /tmp/.env.beta-local.keep "$DST/.env.beta-local" && chmod 600 "$DST/.env.beta-local" && rm -f /tmp/.env.beta-local.keep
else
  echo "Modo worktree: rsync SRC/ -> DST/ (con --delete, sin --delete-excluded: .env.beta-local queda protegido)"
  if [ "$MODE" = "dry-run" ]; then rsync -a --dry-run --itemize-changes --delete "${EXCLUDES[@]}" "$SRC"/ "$DST"/ | head -n 200; echo "[dry-run] no se escribio nada. Para aplicar: scripts/sync-to-beta.sh --apply"; exit 0; fi
  rsync -a --delete "${EXCLUDES[@]}" "$SRC"/ "$DST"/
fi
{ echo "--- sync $(date -Is) mode=$MODE committed=$COMMITTED ---"; echo "SRC=$SRC DST=$DST"; git -C "$SRC" rev-parse HEAD 2>/dev/null || true; git -C "$SRC" status --short 2>/dev/null || true; } >> "$DST/BETA_SNAPSHOT_INFO.txt"
echo "Sync OK. Beta NO recreada todavia."
if [ "$BUILD" = "1" ]; then
  echo "Construyendo imagenes DESDE beta (no recrea contenedores):"
  cd "$DST" && env -u NEXT_PUBLIC_API_URL -u NEXT_PUBLIC_MVP_HIDDEN_MODULES -u NEXT_PUBLIC_JITSI_DOMAIN docker compose -f docker-compose.beta-local.yml --env-file .env.beta-local build frontend core
  echo "Verificando URL incrustada en frontend beta (esperado api.kognitoai.cloud, NO apibase):"
  cd "$DST" && env -u NEXT_PUBLIC_API_URL docker compose -f docker-compose.beta-local.yml --env-file .env.beta-local config 2>/dev/null | grep -E "NEXT_PUBLIC_API_URL:" | sort -u
  echo "Build OK. Para recrear contenedores beta: cd $DST && docker compose -f docker-compose.beta-local.yml --env-file .env.beta-local up -d frontend core"
fi
