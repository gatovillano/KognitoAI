#!/usr/bin/env bash
# Bateria runtime Candados 1-6 (beta-local) — Rodrigo / Depto 7
# Uso:  bash scripts/bateria-candados.sh [logdir]
# Requiere (tras OK Sebastian): stack beta-local UP + cuentas A/B + clave beta + allowlist DB.
# Sin positivos C3/C5 la bateria corre igual y los marca SKIP (no inventa 200).
set -u
LOGDIR="${1:-/tmp/bateria-$(date +%Y%m%d-%H%M%S)}"; mkdir -p "$LOGDIR"
API="http://127.0.0.1:8890"; FRONT="http://127.0.0.1:3006"
DB="docker exec kognito_beta_db sh -c"
echo "== Bateria $(date -Is) HEAD=$(git rev-parse HEAD 2>/dev/null) ==" | tee "$LOGDIR/00-head.txt"
git status --short | tee -a "$LOGDIR/00-head.txt"
code(){ curl -s -o /dev/null -w "%{http_code}" "$@"; }

echo "===== C1 infra/localhost/.dockerignore =====" | tee "$LOGDIR/c1.txt"
{ env -u NEXT_PUBLIC_API_URL -u NEXT_PUBLIC_MVP_HIDDEN_MODULES docker compose -f docker-compose.beta-local.yml --env-file .env.beta-local config 2>&1 | grep -E "host_ip:|published:"; echo "compose_exit:${PIPESTATUS[0]}"; } | tee -a "$LOGDIR/c1.txt"
{ ss -tlnp 2>/dev/null | grep -E ':(3006|8890|5433|6380|7475|7688) ' || ss -tln | grep -E ':(3006|8890|5433|6380|7475|7688) '; } | tee -a "$LOGDIR/c1.txt"
{ grep -nE "POSTGRES_PASSWORD|GRAFANA_ADMIN_PASSWORD|ONLYOFFICE_JWT_SECRET" docker-compose.yml docker-compose.prod.yml docker-compose.beta-local.yml | grep -E ":\?|:-" ; grep -nE ":-postgres|sQc6rBGk" docker-compose.yml docker-compose.prod.yml docker-compose.beta-local.yml && echo FAIL_DEFAULT_SECRETO || echo OK_SIN_DEFAULTS_INSEGUROS; } | tee -a "$LOGDIR/c1.txt"
{ grep -nE "^\.env" .dockerignore; echo "dockerignore_exit:$?"; } | tee -a "$LOGDIR/c1.txt"
printf "" > /tmp/empty.env
{ env -u NEXT_PUBLIC_API_URL -u NEXT_PUBLIC_MVP_HIDDEN_MODULES docker compose -f docker-compose.beta-local.yml --env-file /tmp/empty.env config >/dev/null 2>&1; echo "sin_vars_exit:$? (esperado !=0)"; } | tee -a "$LOGDIR/c1.txt"
echo "BUILD C1 (largo, manual si timeout): docker build -f Dockerfile.core.prod -t kognito-c1-test . && docker run --rm kognito-c1-test sh -c 'test ! -f .env && echo OK_NO_ENV || echo FAIL_ENV_PRESENT'" | tee -a "$LOGDIR/c1.txt"

echo "===== C2 admin + aislamiento (requiere TOK_A/TOK_B) =====" | tee "$LOGDIR/c2.txt"
venv/bin/python -m pytest tests/security/test_admin_and_workspace_contracts.py tests/security/test_beta_model_allowlist.py tests/security/test_no_secret_logging.py tests/security/test_installed_extensions_contract.py tests/security/test_invitations_admin_contract.py -v 2>&1 | tee "$LOGDIR/c2-pytest.txt"; echo "pytest_exit:${PIPESTATUS[0]}" | tee -a "$LOGDIR/c2.txt"
{ grep -rn "fdde7eb8" api/ && echo FAIL_UUID || echo OK_NO_HARDCODED_UUID; } | tee -a "$LOGDIR/c2.txt"
for u in "/api/forms" "/api/workspaces" "/api/knowledge-graph/status" "/api/extensions/available" "/api-keys" "/v1/models" "/api/admin/beta-gateway"; do printf "sin-auth %s -> %s\n" "$u" "$(code "$API$u")"; done | tee -a "$LOGDIR/c2.txt"
printf "extensions/install sin-auth -> %s (esperado 401)\n" "$(code -X POST "$API/api/extensions/install" -H 'Content-Type: application/json' -d '{"extension_id":"x"}')" | tee -a "$LOGDIR/c2.txt"
if [ -n "${TOK_A:-}" ] && [ -n "${TOK_B:-}" ] && [ -n "${WS_A:-}" ] && [ -n "${FORM_A:-}" ]; then
  printf "B sobre WS_A -> %s (esperado 403)\n" "$(code -H "Authorization: Bearer $TOK_B" "$API/api/workspaces/$WS_A")" | tee -a "$LOGDIR/c2.txt"
  printf "A sobre WS_A -> %s (esperado 200)\n" "$(code -H "Authorization: Bearer $TOK_A" "$API/api/workspaces/$WS_A")" | tee -a "$LOGDIR/c2.txt"
  printf "B sobre FORM_A -> %s (esperado 404)\n" "$(code -H "Authorization: Bearer $TOK_B" "$API/api/forms/$FORM_A")" | tee -a "$LOGDIR/c2.txt"
  printf "A sobre FORM_A -> %s (esperado 200)\n" "$(code -H "Authorization: Bearer $TOK_A" "$API/api/forms/$FORM_A")" | tee -a "$LOGDIR/c2.txt"
  printf "B linked-profiles FORM_A -> %s (esperado 404)\n" "$(code -H "Authorization: Bearer $TOK_B" "$API/api/forms/$FORM_A/linked-profiles")" | tee -a "$LOGDIR/c2.txt"
  printf "B admin beta-gateway -> %s (esperado 403)\n" "$(code -H "Authorization: Bearer $TOK_B" "$API/api/admin/beta-gateway")" | tee -a "$LOGDIR/c2.txt"
  printf "B extensions/install -> %s (esperado 403)\n" "$(code -X POST -H "Authorization: Bearer $TOK_B" -H 'Content-Type: application/json' -d '{"extension_id":"gallery_selection_panel"}' "$API/api/extensions/install")" | tee -a "$LOGDIR/c2.txt"
  printf "KG data B (workspace A) -> %s ; KG data A -> %s (revisar que B no vea nodos de A)\n" "$(code -H "Authorization: Bearer $TOK_B" "$API/api/knowledge-graph/data?workspace_id=$WS_A")" "$(code -H "Authorization: Bearer $TOK_A" "$API/api/knowledge-graph/data?workspace_id=$WS_A")" | tee -a "$LOGDIR/c2.txt"
  printf "KG B body contiene Secret QA A -> %s (esperado 0)\n" "$(curl -s -H "Authorization: Bearer $TOK_B" "$API/api/knowledge-graph/data?workspace_id=$WS_A&dataset_name=IsolationTestQA" | grep -c "Secret QA A" || true)" | tee -a "$LOGDIR/c2.txt"
  printf "KG A body contiene Secret QA A -> %s (esperado >=1)\n" "$(curl -s -H "Authorization: Bearer $TOK_A" "$API/api/knowledge-graph/data?workspace_id=$WS_A&dataset_name=IsolationTestQA" | grep -c "Secret QA A" || true)" | tee -a "$LOGDIR/c2.txt"
else echo "SKIP HTTP 2-cuentas: exporta TOK_A TOK_B WS_A FORM_A (ver setup en reporte)" | tee -a "$LOGDIR/c2.txt"; fi

echo "===== C3 clave beta / cuota (requiere BETA_KEY) =====" | tee "$LOGDIR/c3.txt"
{ grep -nE "get_main_llm|get_fast_llm|gemini-2" api/public_api.py && echo FAIL_FALLBACK || echo OK_NO_FALLBACK; } | tee -a "$LOGDIR/c3.txt"
printf "models sin clave -> %s (esperado 401)\n" "$(code "$API/v1/models")" | tee -a "$LOGDIR/c3.txt"
printf "models clave invalida -> %s (esperado 401)\n" "$(code -H 'Authorization: Bearer sk-kaito-invalid' "$API/v1/models")" | tee -a "$LOGDIR/c3.txt"
printf "chat sin clave -> %s (esperado 401)\n" "$(code -X POST "$API/v1/chat/completions" -H 'Content-Type: application/json' -d '{"model":"kognito-agent","messages":[{"role":"user","content":"hola"}]}')" | tee -a "$LOGDIR/c3.txt"
if [ -n "${BETA_KEY:-}" ]; then
  printf "models con clave -> %s (esperado 200)\n" "$(code -H "Authorization: Bearer $BETA_KEY" "$API/v1/models")" | tee -a "$LOGDIR/c3.txt"
  $DB 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "SELECT daily_quota,daily_usage,usage_date FROM api_keys WHERE is_active AND NOT is_revoked ORDER BY created_at DESC LIMIT 3;"' | tee -a "$LOGDIR/c3.txt"
else echo "SKIP positivos C3: exporta BETA_KEY (hoy api_keys activas=0)" | tee -a "$LOGDIR/c3.txt"; fi

echo "===== C4 formulario Postgres =====" | tee "$LOGDIR/c4.txt"
timeout 30 docker exec kognito_beta_core alembic current 2>&1 | tail -n 5 | tee -a "$LOGDIR/c4.txt"
TS=$(date +%s); curl -s -w "\nHTTP:%{http_code}\n" -X POST "$FRONT/api/contacto" -H 'Content-Type: application/json' -d "{\"nombre\":\"Bateria C4\",\"email\":\"bateria-$TS@test.local\",\"organizacion\":\"QA\",\"categoria\":\"beta_tester\",\"mensaje\":\"bateria candados\",\"consent_accepted\":true}" | tee "$LOGDIR/c4-post.txt"
$DB "psql -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -Atc \"SELECT id,email,created_at FROM beta_leads WHERE email='bateria-$TS@test.local';\"" | tee -a "$LOGDIR/c4.txt"

echo "===== C5 allowlist T3 (requiere BETA_KEY + modelo permitido) =====" | tee "$LOGDIR/c5.txt"
{ grep -rnE "BETA_ALLOWED_MODELS|beta_allowed_models|resolve_beta_model" core/beta_model_allowlist.py core/beta_gateway_config.py api/public_api.py | head -n 20; } | tee -a "$LOGDIR/c5.txt"
if [ -n "${BETA_KEY:-}" ] && [ -n "${MODEL_OK:-}" ]; then
  printf "chat modelo permitido -> %s (esperado 200 si Kilo configurado; 502/503 fail-closed si no, nunca fallback global)\n" "$(code -X POST -H "Authorization: Bearer $BETA_KEY" -H 'Content-Type: application/json' -d "{\"model\":\"$MODEL_OK\",\"messages\":[{\"role\":\"user\",\"content\":\"hola\"}]}" "$API/v1/chat/completions")" | tee -a "$LOGDIR/c5.txt"
  printf "chat modelo fuera de allowlist -> %s (sin allowlist beta: se honra via Kilo; esperado 200/502/503 segun Kilo, NUNCA 400 por allowlist ni fallback global; Candado5 NO cerrado por esto)\n" "$(code -X POST -H "Authorization: Bearer $BETA_KEY" -H 'Content-Type: application/json' -d '{"model":"modelo-no-permitido-xyz","messages":[{"role":"user","content":"hola"}]}' "$API/v1/chat/completions")" | tee -a "$LOGDIR/c5.txt"
else echo "SKIP C5 runtime: exporta BETA_KEY MODEL_OK (sin modelo/Kilo = 503 fail-closed anti-fallback; allowlist sigue pendiente)" | tee -a "$LOGDIR/c5.txt"; fi

echo "===== C6 logging sin secretos =====" | tee "$LOGDIR/c6.txt"
docker logs kognito_beta_core --tail 200 > "$LOGDIR/c6-logs.txt" 2>&1; echo "log_lines:$(wc -l < "$LOGDIR/c6-logs.txt")" | tee -a "$LOGDIR/c6.txt"
{ grep -iE "sk-kaito-[0-9a-f]{8,}|AIza[0-9A-Za-z_-]{20,}|Bearer [A-Za-z0-9._-]{20,}|eyJ[A-Za-z0-9_-]{8,}\.eyJ" "$LOGDIR/c6-logs.txt" && echo FAIL_SECRETO_EN_LOG || echo OK_NO_SECRETS; } | tee -a "$LOGDIR/c6.txt"
echo "NOTA C6: formato actual texto redactado (no JSON). jq solo si Horacio exige JSON: head -5 $LOGDIR/c6-logs.txt | jq . 2>&1 | head" | tee -a "$LOGDIR/c6.txt"
echo "== FIN -> $LOGDIR =="
