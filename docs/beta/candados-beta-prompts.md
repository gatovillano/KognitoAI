# Candados de apertura de la Beta gratuita — Prompts para agentes codificadores + checklist de cierre

**Autor del marco:** Horacio (Supervisor de Ejecución Técnica) · **Auditoría de código:** 2026-12-10
**Regla de oro:** cada candado se cierra con **evidencia ejecutable pegada en el acta**. Sin evidencia no hay GO.
**Veredicto actual:** BLOQUEADO (NO-GO). Hay 2 candados ya resueltos en código, 1 a medias y 3 abiertos.

---

## 0. Estado real verificado en el repositorio

| # | Candado | Estado real en código | Acción |
|---|---------|----------------------|--------|
| 1 | Infra solo localhost + dockerignore | **PARCIAL**: `.dockerignore` ya excluye `.env*`, `*.pem`, `*.key`… pero `docker-compose.yml` publica `db` en `5432:5432` (línea 13) y `neo4j` en `7474:7474` / `7687:7687` (línea 50). Redis sí está en `127.0.0.1:6379` (línea 121). `docker-compose.prod.yml` repite el patrón. | Cerrar binds |
| 2 | Rutas admin solo admin + aislamiento de workspaces | **CERRADO (2026-12-10)**: auditadas las 31 rutas admin; única excepción es el bootstrap `setup-initial-admin` (solo corre con 0 cuentas). Se corrigieron 3 agujeros: formularios sin auth, instalación de extensiones sin admin y UUID de cuenta compartida hardcodeado en el grafo. Tests en `tests/security/test_admin_and_workspace_contracts.py` (11 en verde). | Verificar |
| 3 | Clave beta con techo + cuota diaria, sin fallback a clave global | **ABIERTO**: no existe el concepto de clave beta ni cuota. `api/public_api.py:373-382` hace fallback silencioso a `get_fast_llm()`/`get_main_llm()` e incluso a `gemini-2.0-flash` con la API key global. | Implementar |
| 4 | Formulario de postulación persiste en Postgres | **CERRADO en código**: `src/app/api/contacto/route.ts` inserta en `beta_leads` y loguea sin PII. Falta solo la evidencia. | Verificar únicamente |
| 5 | Lista blanca de modelos T3 en el gateway | **ABIERTO**: `core/llm_manager.get_llm_for_user()` acepta cualquier `llm_model`/`model` del cliente (`current_client_llm_override`). No hay allowlist. | Implementar |
| 6 | Logging estructurado T6 sin secretos | **ABIERTO**: `logging.basicConfig(...)` en texto plano en 10+ módulos, sin redacción de secretos. | Implementar |

**Orden recomendado:** 1 → 2 → 4 (evidencia) → 3 → 5 → 6.
Rodrigo implementa, Valeria audita en paralelo, Horacio firma.

---

## 1. Candado 1 — Infra solo localhost y dockerignore que no filtra secretos

### Prompt para el agente codificador (copiar/pegar)

```
Repo: KognitoAI (raíz). NO cambies credenciales, variables de entorno ni lógica de negocio.

Objetivo:
1) En docker-compose.yml y docker-compose.prod.yml, ningún servicio de datos o de
   infraestructura debe quedar publicado en la red pública. Aplica bind explícito
   a loopback en TODOS los puertos publicados:
   - db (Postgres):        "127.0.0.1:5432:5432"
   - neo4j:                "127.0.0.1:7474:7474" y "127.0.0.1:7687:7687"
   - redis:                ya está en 127.0.0.1, respétalo
   - kokoro-tts:           "127.0.0.1:8011:8011"
   - prometheus:           "127.0.0.1:9090:9090"
   - grafana:              "127.0.0.1:3001:3000"
   - postgres_exporter:    "127.0.0.1:9187:9187"
   - redis_exporter:       "127.0.0.1:9121:9121"
   - onlyoffice:           "127.0.0.1:8081:80"
   Si un puerto no necesita salir del host, elimina el bloque `ports` y déjalo
   solo en `networks` (los servicios se hablan por nombre de contenedor).
2) En neo4j, cambia las direcciones de escucha internas de 0.0.0.0 a 127.0.0.1
   SOLO si el contenedor no necesita ser alcanzado desde otros contenedores;
   si otros servicios lo consumen por la red docker, deja 0.0.0.0 DENTRO del
   contenedor y limita la exposición con el bind de `ports` (preferido).
3) Verifica que .dockerignore excluya .env, .env.*, *.pem, *.key, *.p12, *.pfx,
   *.crt, credentials/ y certs/. Si falta algo, agrégalo. No borres exclusiones
   existentes.

Entregable: diff de docker-compose.yml, docker-compose.prod.yml, .dockerignore.
No toques nada más.
```

### Evidencia que exige Horacio

```bash
docker compose config | grep -E 'published|host_ip|target'
docker compose ps
ss -ltnp | grep -E ':(5432|6379|7474|7687|8011|9090|3001|8081|9187|9121)\b'
grep -nE '(^\.env|\.env\.|\.pem|\.key|credentials|certs)' .dockerignore
# Prueba de que .env NO entra al contexto de build:
docker build -f Dockerfile.core.prod -t kognito:audit . 2>&1 | tail -5
docker run --rm kognito:audit sh -c 'ls -la /app | grep -E "\.env" || echo "OK: sin .env"'
```

Criterio de cierre: **todos** los puertos de la lista aparecen en `127.0.0.1` y el último comando imprime `OK: sin .env`.

---

## 2. Candado 2 — Rutas de administración solo para admin + aislamiento real entre workspaces

### Prompt para el agente codificador (copiar/pegar)

```
Repo: KognitoAI. Objetivo: garantizar que NINGUNA ruta administrativa sea accesible
por un usuario autenticado normal, y demostrar aislamiento entre workspaces.

1) Inventario: lista todos los routers/endpoints en api/ que sean administrativos
   (nombres con admin_, o que muten configuración global, secretos, pipelines,
   logs, extensiones, gap_development, analytics global). Para cada uno verifica
   que dependa de `get_current_admin_account` (api/admin_llm.py) o equivalente que
   compruebe `account.is_admin`.
2) Donde falte, aplica el guard. No dupliques lógica: reutiliza el dependency
   existente o muévelo a un módulo compartido (p.ej. api/dependencies_admin.py).
3) Aislamiento: en api/workspaces.py y en los routers que aceptan workspace_id,
   confirma que toda consulta filtra por WorkspacePermission del account actual.
   Si algún endpoint acepta workspace_id sin comprobar permiso, ciérralo.
4) Escribe tests de integración en tests/:
   - usuario NO admin recibe 403 en cada endpoint admin.
   - usuario A no puede leer/editar/borrar un workspace de usuario B (404/403).
   - usuario A no ve documentos/notas de B pasando el workspace_id de B.

Entregable: diff + tests ejecutables + salida de pytest.
```

### Evidencia que exige Horacio

```bash
grep -rn "APIRouter" api/ | grep -iE "admin|pipeline|extension|gap|logs"
# Lista de endpoints admin y su dependency:
grep -rn "Depends(get_current_admin_account)" api/ | wc -l
pytest tests/ -k "admin or workspace" -v
```

Criterio de cierre: **0 endpoints admin sin guard** y **todos los tests de aislamiento en verde**.

---

## 3. Candado 3 — Clave beta con techo y cuota diaria, sin fallback silencioso

### Prompt para el agente codificador (copiar/pegar)

```
Repo: KognitoAI. Objetivo: que el acceso a la beta use una CLAVE BETA dedicada con
límite de gasto y cuota diaria, y que NUNCA caiga en silencio a la clave global.

1) Modelo de datos (Alembic migration, no CREATE TABLE en runtime):
   tabla `beta_keys`: id, key_hash, account_id, activa, daily_request_limit,
   daily_requests_used, daily_reset_at, monthly_budget_usd, monthly_spent_usd,
   created_at, revoked_at.
2) Validación de la clave en el gateway: hashea la clave recibida, busca la beta_key
   activa, comprueba cuota diaria y presupuesto. Si excede, responde 429 con
   mensaje claro (no degrade a otra clave).
3) ELIMINA el fallback silencioso en api/public_api.py (líneas ~373-382): si el LLM
   del usuario falla, devuelve error explícito 502/503 con código
   `BETA_KEY_UPSTREAM_ERROR`. PROHIBIDO usar get_main_llm()/get_fast_llm() o la
   GOOGLE_API_KEY global para atender una request de beta.
4) Contabiliza cada request consumida de forma atómica (UPDATE ... WHERE
   daily_requests_used < daily_request_limit RETURNING) para evitar carreras.
5) Configura por .env: BETA_DAILY_REQUEST_LIMIT, BETA_MONTHLY_BUDGET_USD,
   sin valores por defecto peligrosos (si no están definidos, la beta se rechaza).

Entregable: migración Alembic + cambios en gateway + tests + .env.example actualizado.
```

### Evidencia que exige Horacio

```bash
alembic upgrade head
pytest tests/ -k "beta_key or quota" -v
# Sin fallback: simular fallo del LLM del usuario y verificar 502/503, no 200
curl -s -o /dev/null -w "%{http_code}\n" -X POST localhost:8889/v1/chat/completions \
  -H "Authorization: Bearer <beta_key_agotada>" -d '{"model":"x","messages":[]}'
git diff api/public_api.py | grep -c "get_main_llm\|get_fast_llm\|google_api_key"   # debe ser 0
```

Criterio de cierre: cuota agotada → 429; fallo upstream → 502/503; **cero** referencias a claves globales en el camino beta.

---

## 4. Candado 4 — Formulario de postulación persistido en Postgres (YA CERRADO, solo evidencia)

Código actual: `src/app/api/contacto/route.ts` crea `beta_leads` y hace `INSERT`
con consentimiento, policy_version y UTMs. Log sanitizado sin PII.

Recomendación única de Valeria: mover el `CREATE TABLE IF NOT EXISTS` en runtime a
una **migración Alembic** (`beta_leads`) para que el esquema sea versionado, y añadir
índice único en `email` si se quiere evitar duplicados.

### Evidencia que exige Horacio

```bash
# 1 request real al endpoint y comprobar la fila:
curl -s -X POST localhost:3000/api/contacto -H 'Content-Type: application/json' \
  -d '{"nombre":"Test","email":"test@example.com","consent":true}'
psql "$DATABASE_URL" -c "SELECT email, categoria, policy_version, created_at FROM beta_leads ORDER BY created_at DESC LIMIT 3;"
```

Criterio de cierre: la fila aparece en Postgres con consentimiento y versión de política.

---

## 5. Candado 5 — Lista blanca de modelos T3 en el gateway

### Prompt para el agente codificador (copiar/pegar)

```
Repo: KognitoAI. Objetivo: solo modelos aprobados (T3) pueden ejecutarse desde el
gateway; cualquier modelo fuera de la lista se rechaza antes de llamar al proveedor.

1) Define la allowlist en un único lugar (p.ej. core/model_policy.py):
   ALLOWED_MODELS_T3 = { ... ids exactos aprobados ... }
   con mapeo explícito proveedor/modelo. Sin comodines por prefijo salvo que se
   documente el motivo.
2) En core/llm_manager.get_llm_for_user() y en el resto de factories (get_main_llm,
   get_fast_llm, get_fallback_llm, overrides de cliente), valida el modelo resuelto
   contra ALLOWED_MODELS_T3; si no está, lanza ModelNotAllowedError.
3) En api/public_api.py valida request.model contra la allowlist ANTES de instanciar
   el LLM y devuelve 400 con código `MODEL_NOT_ALLOWED`.
4) Pruebas: modelo permitido → 200; modelo no permitido → 400; override malicioso de
   cliente → 400. Añade un test que garantice que la allowlist no está vacía.

Entregable: módulo de política + validaciones + tests + documentación de la lista T3.
```

### Evidencia que exige Horacio

```bash
pytest tests/ -k "model_policy or allowlist" -v
curl -s -o /dev/null -w "%{http_code}\n" -X POST localhost:8889/v1/chat/completions \
  -H "Authorization: Bearer <beta_key>" -d '{"model":"modelo-no-aprobado","messages":[{"role":"user","content":"hi"}]}'   # 400
grep -rn "ALLOWED_MODELS_T3" core api | wc -l   # >0 y un solo origen de verdad
```

---

## 6. Candado 6 — Logging estructurado T6 sin secretos

### Prompt para el agente codificador (copiar/pegar)

```
Repo: KognitoAI. Objetivo: logs JSON estructurados y garantía de que no filtran
secretos (API keys, tokens, passwords, cookies, Authorization, .env values).

1) Crea core/logging_config.py con un formatter JSON (timestamp, level, logger,
   msg, request_id, account_id si aplica) y una función setup_logging() idempotente.
2) Sustituye los logging.basicConfig(...) dispersos (api/main.py, api/chat.py,
   api/auth.py, api/users.py, api/notes.py, api/teams.py, api/workspaces.py,
   api/agenda.py, api/documents.py, api/collections.py, api/analysis.py) por
   setup_logging().
3) Añade un logging.Filter de redacción que enmascare claves cuyo nombre coincida con
   (api_key|apikey|token|secret|password|authorization|cookie|bearer) y valores que
   parezcan claves (sk-..., AIza..., ghp_..., xoxb-...). Enmascara a `***REDACTED***`.
4) Un test que loguee un dict con una API key y verifique que la salida NO contiene
   el valor y SÍ contiene REDACTED.

Entregable: módulo + reemplazos + test + ejemplo de línea de log.
```

### Evidencia que exige Horacio

```bash
pytest tests/ -k "logging or redact" -v
# Muestra una línea real del log y confirma que es JSON válido:
tail -n 1 logs/*.log | python -c 'import sys,json; json.loads(sys.stdin.readline()); print("JSON OK")'
grep -rn "basicConfig" api/ core/ | wc -l   # 0 (o solo dentro de logging_config)
```

---

## 7. Checklist global de firma (Horacio)

- [ ] Candado 1: `ss -ltnp` sin puertos de datos en `0.0.0.0`; `.env` ausente de la imagen.
- [ ] Candado 2: 0 endpoints admin sin guard; tests de aislamiento entre workspaces en verde.
- [ ] Candado 3: cuota beta activa (429 al agotar), sin fallback a clave global.
- [ ] Candado 4: fila real en `beta_leads` tras un POST a `/api/contacto`.
- [ ] Candado 5: modelo fuera de allowlist → 400; allowlist con una sola fuente de verdad.
- [ ] Candado 6: logs JSON válidos y test de redacción de secretos en verde.
- [ ] Todo commiteado con su test; sin `TODO` pendientes en el diff.

**GO** solo si los seis están marcados con su salida pegada en el acta.
