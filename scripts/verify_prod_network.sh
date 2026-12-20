#!/usr/bin/env bash
# verify_prod_network.sh — Evidencia ejecutable Candado 1 (red prod + memoria Neo4j)
# Uso:  bash scripts/verify_prod_network.sh
#       ENV_FILE=.env.prod bash scripts/verify_prod_network.sh
# Exit 0 = OK. Exit 1 = FAIL (detalle en stdout).
set -u
cd "$(dirname "$0")/.." || exit 1
ENV_FILE="${ENV_FILE:-.env.prod}"
FAIL=0
say() { printf '%s\n' "$*"; }
fail() { say "FAIL: $*"; FAIL=1; }
ok()   { say "OK:   $*"; }

say "== 1) docker-compose.prod.yml: solo proxy publica 80/443 =="
if [ ! -f "$ENV_FILE" ]; then
  say "WARN: $ENV_FILE no existe; uso .env.prod.example para validar estructura"
  ENV_FILE=".env.prod.example"
fi
RESOLVED=$(ENV_FILE="$ENV_FILE" GHCR_OWNER=check IMAGE_TAG=check \
  docker compose -f docker-compose.prod.yml --env-file "$ENV_FILE" config 2>/dev/null)
if [ -z "$RESOLVED" ]; then fail "docker compose config (prod) no resolvio"; fi
PUB=$(printf '%s\n' "$RESOLVED" | grep -E '^\s+published:' | sort -u)
say "Puertos publicados (prod): $PUB"
BAD=$(printf '%s\n' "$PUB" | grep -vE 'published: "(80|443)"' || true)
[ -z "$BAD" ] && ok "prod solo publica 80/443" || fail "prod publica puertos extra: $BAD"
printf '%s\n' "$RESOLVED" > /tmp/.kognito_prod_resolved.yml
if python3 -c "
import yaml, sys
d = yaml.safe_load(open('/tmp/.kognito_prod_resolved.yml'))
svcs = d.get('services', {})
bad = []
for name in ('db', 'redis', 'neo4j'):
    ports = svcs.get(name, {}).get('ports') or []
    print('  prod ' + name + ': ports=' + (str(ports) if ports else '(ninguno)'))
    if ports: bad.append(name)
sys.exit(1 if bad else 0)
"; then ok "db/redis/neo4j sin puertos publicados en prod"; else fail "db/redis/neo4j publican puertos en prod"; fi

say "== 2) docker-compose.yml (local): todo en 127.0.0.1 =="
LOCAL=$(docker compose config 2>/dev/null)
HOSTIPS=$(printf '%s\n' "$LOCAL" | grep -E '^\s+host_ip:' | sort -u)
say "host_ip (local): $HOSTIPS"
BADIP=$(printf '%s\n' "$HOSTIPS" | grep -v '127.0.0.1' || true)
[ -z "$BADIP" ] && ok "local solo escucha en 127.0.0.1" || fail "local expone fuera de localhost: $BADIP"

say "== 3) Memoria Neo4j (prod + local) =="
printf '%s\n' "$RESOLVED" | grep -E 'NEO4J_(server_memory|dbms_memory)' | sed 's/^/  prod /'
printf '%s\n' "$LOCAL" | grep -E 'NEO4J_(server_memory|dbms_memory)' | sed 's/^/  local /'
for v in $(printf '%s\n' "$RESOLVED" "$LOCAL" | grep -oE 'transaction_total_max: [0-9]+[GgMm]' | awk '{print $2}'); do
  case "$v" in 6G|6g) fail "transaction_total_max=$v (incompatible VPS 8 GB)";; esac
done
[ "$FAIL" = 0 ] && ok "sin transaction_total_max 6G" || true

say "== 4) Runtime (si hay contenedores): binds reales =="
if docker ps >/dev/null 2>&1; then
  docker ps --format '{{.Names}} {{.Ports}}' | grep -E 'kognito_(db|redis|neo4j)' || say "  (sin contenedores kognito_* corriendo)"
  EXT=$(docker ps --format '{{.Names}} {{.Ports}}' | grep -E 'kognito_(db|redis|neo4j)' | grep -E '0\.0\.0\.0:|\[::\]:' || true)
  [ -z "$EXT" ] && ok "runtime: db/redis/neo4j no expuestos en 0.0.0.0" || fail "runtime expone: $EXT"
else
  say "WARN: docker no disponible en este host"
fi

say "== 5) .dockerignore / .gitignore =="
grep -q '^\.env$' .dockerignore && ok ".dockerignore excluye .env" || fail ".dockerignore sin .env"
grep -q '^\.env\.\*$' .dockerignore && ok ".dockerignore excluye .env.*" || fail ".dockerignore sin .env.*"
git check-ignore -q .env.prod && ok ".env.prod ignorado por git" || fail ".env.prod NO ignorado por git"
git check-ignore -q docker-compose.override.yml && ok "override ignorado por git" || fail "override NO ignorado por git"

say "== RESULTADO: $([ "$FAIL" = 0 ] && echo PASS || echo FAIL) =="
exit "$FAIL"
