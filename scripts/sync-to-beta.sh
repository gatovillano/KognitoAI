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
DIFF_FILE="$(mktemp /tmp/sync-to-beta.diff.XXXXXX)"; STAGE=""
trap 'rm -f "$DIFF_FILE" "$DIFF_FILE.items" "$DIFF_FILE.list"; [ -n "$STAGE" ] && rm -rf "$STAGE" "$STAGE.list"' EXIT
# gen_diff ROOT LISTFILE: diff unificado (DST -> ROOT) de los paths relativos listados
gen_diff() {
  local root="$1" list="$2" f
  : > "$DIFF_FILE"
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    [ -d "$root/$f" ] && continue
    case "$f" in *.tsbuildinfo) continue;; esac
    diff -uN --label "beta/$f" --label "src/$f" "$DST/$f" "$root/$f" 2>/dev/null | cut -c1-300 >> "$DIFF_FILE" || true
  done < "$list"
}
# show_diff: imprime el diff (truncado a DIFF_MAX_LINES, default 500); el diff completo va a BETA_SNAPSHOT_INFO.txt al aplicar
show_diff() {
  local n max="${DIFF_MAX_LINES:-500}"; n=$(wc -l < "$DIFF_FILE"); echo "=== DIFF de cambios ($n lineas) ==="
  head -n "$max" "$DIFF_FILE"
  if [ "$n" -gt "$max" ]; then echo "... diff truncado (DIFF_MAX_LINES=$max)"; fi
  return 0
}
if [ "$COMMITTED" = "1" ]; then
  echo "Modo committed: git archive HEAD -> $DST (luego se restaura .env.beta-local si existia)"
  [ -f "$DST/.env.beta-local" ] && cp -p "$DST/.env.beta-local" /tmp/.env.beta-local.keep && chmod 600 /tmp/.env.beta-local.keep || true
  STAGE="$(mktemp -d)"; git -C "$SRC" archive HEAD | tar -x -C "$STAGE"
  (cd "$STAGE" && find . -type f -printf '%P\n') > "$STAGE.list"
  gen_diff "$STAGE" "$STAGE.list"
  if [ "$MODE" = "dry-run" ]; then echo "[dry-run] git archive HEAD (primeros 50):"; git -C "$SRC" archive HEAD | tar -tvf - | head -n 50; show_diff; echo "[dry-run] no se escribio nada"; exit 0; fi
  show_diff
  git -C "$SRC" archive HEAD | tar -x -C "$DST"
  [ -f /tmp/.env.beta-local.keep ] && cp -p /tmp/.env.beta-local.keep "$DST/.env.beta-local" && chmod 600 "$DST/.env.beta-local" && rm -f /tmp/.env.beta-local.keep
else
  echo "Modo worktree: rsync SRC/ -> DST/ (con --delete, sin --delete-excluded: .env.beta-local queda protegido)"
  rsync -a --dry-run --itemize-changes --delete "${EXCLUDES[@]}" "$SRC"/ "$DST"/ > "$DIFF_FILE.items"
  sed -En 's/^[<>c]f[^ ]* //p; s/^\*deleting +//p' "$DIFF_FILE.items" > "$DIFF_FILE.list"
  gen_diff "$SRC" "$DIFF_FILE.list"
  if [ "$MODE" = "dry-run" ]; then head -n 200 "$DIFF_FILE.items"; show_diff; echo "[dry-run] no se escribio nada. Para aplicar: scripts/sync-to-beta.sh --apply"; exit 0; fi
  show_diff
  rsync -a --delete "${EXCLUDES[@]}" "$SRC"/ "$DST"/
fi
{ echo "--- sync $(date -Is) mode=$MODE committed=$COMMITTED ---"; echo "SRC=$SRC DST=$DST"; git -C "$SRC" rev-parse HEAD 2>/dev/null || true; git -C "$SRC" status --short 2>/dev/null || true; echo "--- diff aplicado ---"; cat "$DIFF_FILE"; } >> "$DST/BETA_SNAPSHOT_INFO.txt"
echo "Sync OK. Beta NO recreada todavia."
if [ "$BUILD" = "1" ]; then
  echo "Construyendo imagenes DESDE beta (no recrea contenedores):"
  cd "$DST" && env -u NEXT_PUBLIC_API_URL -u NEXT_PUBLIC_MVP_HIDDEN_MODULES -u NEXT_PUBLIC_JITSI_DOMAIN docker compose -f docker-compose.beta-local.yml --env-file .env.beta-local build frontend core
  echo "Verificando URL incrustada en frontend beta (esperado api.kognitoai.cloud, NO apibase):"
  cd "$DST" && env -u NEXT_PUBLIC_API_URL docker compose -f docker-compose.beta-local.yml --env-file .env.beta-local config 2>/dev/null | grep -E "NEXT_PUBLIC_API_URL:" | sort -u
  echo "Build OK. Para recrear contenedores beta: cd $DST && docker compose -f docker-compose.beta-local.yml --env-file .env.beta-local up -d frontend core"
fi
