#!/usr/bin/env bash
# sync-extensions-to-beta.sh — Sincroniza ÚNICAMENTE extensiones (backend + UI) desde KognitoAI hacia KognitoAI-beta
# Uso:
#   scripts/sync-extensions-to-beta.sh --dry-run   # muestra qué cambiaría (default seguro)
#   scripts/sync-extensions-to-beta.sh --apply     # copia extensiones hacia beta sin tocar el core ni .env.beta-local
#   scripts/sync-extensions-to-beta.sh --apply --build  # además reconstruye frontend y reinicia core en beta
set -euo pipefail

SRC="${SRC:-/home/gato/Proyectos/KognitoAI}"
DST="${DST:-/home/gato/Proyectos/KognitoAI-beta}"
MODE="dry-run"
BUILD=0

for a in "$@"; do
  case "$a" in
    --dry-run) MODE="dry-run" ;;
    --apply) MODE="apply" ;;
    --build) BUILD=1 ;;
    -h|--help) sed -n '2,6p' "$0"; exit 0 ;;
    *) echo "Arg desconocido: $a" >&2; exit 2 ;;
  esac
done

EXCLUDES=(
  --exclude='__pycache__/' --exclude='**/__pycache__/' --exclude='*.pyc'
  --exclude='.pytest_cache/' --exclude='.git/' --exclude='*.bak' --exclude='*.bak-*'
  --exclude='.elevenlabs_usage.json' --exclude='.updater_state.json'
)

PATHS=(
  "extensions/"
  "src/components/kogniboard/"
  "src/app/(dashboard)/boardroom/"
  "src/app/(dashboard)/fediverso/"
  "src/app/(dashboard)/kognito-chat/"
  "src/app/(dashboard)/meet/"
)

RSYNC_FLAGS=(-a --delete "${EXCLUDES[@]}")
[ "$MODE" = "dry-run" ] && RSYNC_FLAGS+=(--dry-run --itemize-changes)

echo "SRC=$SRC -> DST=$DST (MODE=$MODE BUILD=$BUILD)"
for rel in "${PATHS[@]}"; do
  [ -e "$SRC/$rel" ] || continue
  mkdir -p "$DST/$rel"
  echo "→ $rel"
  rsync "${RSYNC_FLAGS[@]}" "$SRC/$rel" "$DST/$rel"
done

if [ "$MODE" = "dry-run" ]; then
  echo "[dry-run] No se escribió nada. Para aplicar: scripts/sync-extensions-to-beta.sh --apply"
  exit 0
fi

echo "✓ Extensiones sincronizadas hacia $DST."
if [ "$BUILD" = "1" ]; then
  echo "→ Reconstruyendo frontend y reiniciando core en beta..."
  cd "$DST"
  env -u NEXT_PUBLIC_API_URL -u NEXT_PUBLIC_MVP_HIDDEN_MODULES -u NEXT_PUBLIC_JITSI_DOMAIN \
    docker compose -f docker-compose.beta-local.yml --env-file .env.beta-local up -d --build frontend
  docker network connect kognito-beta-local_kognito_beta_local_net kokoro-tts 2>/dev/null || true
  docker network connect kognito-beta-local_kognito_beta_local_net kognito_searxng 2>/dev/null || true
  docker compose -f docker-compose.beta-local.yml --env-file .env.beta-local restart core
  echo "✓ Beta actualizada."
fi
