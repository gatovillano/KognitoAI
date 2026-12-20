# 🏢 KogniBoard — Empresa de Asistentes IA con Videollamada WebRTC para KognitoAI

Extensión independiente e instalable para **KognitoAI** que permite formar equipos de asistentes IA con estructura de empresa y conversar con ellos en **videollamada WebRTC full-duplex** (con interrupciones/*barge-in*, voces diferenciadas en Kokoro/Edge-TTS, avatares reactivos y generación automática de actas y tareas).

## Arquitectura (100% Gratuita / CPU-Friendly)
- **Backend de Extensión (`backend/`):** Router FastAPI (`/api/kogniboard/*`), modelos SQLAlchemy (`boardroom_*`), plantillas ejecutivas, Moderador / Turn Manager y cierre automático conectado a `NotesManager` y `TasksManager` de KognitoAI.
- **Worker de Medios WebRTC (`media_worker/`):** Contenedor Docker Python 3.12 aislado con `aiortc` + VAD + `faster-whisper` (`small`, `int8` CPU) + streaming de voz vía el backend (ElevenLabs → Kokoro, ver abajo).

### Motor de voz: ElevenLabs (opcional) con fallback a Kokoro
La síntesis se centraliza en `backend/tts.py`: si el agente tiene voz de ElevenLabs y hay cuota, se usa ElevenLabs; ante cualquier fallo (cuota agotada, 401/403/429, red) responde **Kokoro/Edge-TTS** automáticamente. La API key solo vive en el backend del host — los workers (`media_worker`, `meet_bot`) llaman a `POST /api/kogniboard/internal/tts` y nunca la ven.

Configuración por agente (Editor de agente): motor `auto` (ElevenLabs → Kokoro), `elevenlabs` (ElevenLabs → Kokoro) o `kokoro`; voz ElevenLabs (se listan las de tu cuenta vía `GET /api/kogniboard/voices`) y voz Kokoro/Edge de fallback.

**API key gráfica (recomendado):** botón «API ElevenLabs» junto al pill de estado de voz en el Hub (`frontend/ElevenLabsSettingsModal.tsx`). Al guardar se valida contra ElevenLabs (`GET /v1/voices`) y se almacena **cifrada en los secretos de tu cuenta** (`SecretRepository`, clave `BOARDROOM_ELEVENLABS_API_KEY`, igual que las credenciales de Google OAuth). Nunca se devuelve completa (solo `••••` + últimos 4). Endpoints: `GET/PUT/DELETE /api/kogniboard/tts/elevenlabs-config`. La cuota mensual se contabiliza **por cuenta**.

Variables de entorno en el `.env`/entorno del proceso backend de KognitoAI:

| Variable | Default | Descripción |
|---|---|---|
| `ELEVENLABS_API_KEY` | — | Fallback global si la cuenta no tiene su key guardada gráficamente. Sin ninguna de las dos, todo el TTS va a Kokoro. |
| `ELEVENLABS_ENABLED` | `true` | Apaga ElevenLabs aunque haya key. |
| `ELEVENLABS_MODEL_ID` | `eleven_multilingual_v2` | Modelo de síntesis. |
| `ELEVENLABS_MONTHLY_CHAR_BUDGET` | `10000` | Guardarraíl local de caracteres/mes (cuota gratuita ≈ 10.000). Al agotarlo se salta ElevenLabs y se usa Kokoro sin consumir cuota. `0` = sin límite local. |
| `ELEVENLABS_MAX_CHARS_PER_REQUEST` | `2500` | Textos más largos van directos a Kokoro. |
| `ELEVENLABS_QUOTA_COOLDOWN_SECONDS` | `3600` | Tras un 401/403/429 no se reintenta ElevenLabs durante este tiempo. |
| `ELEVENLABS_USAGE_FILE` | `backend/.elevenlabs_usage.json` | Contador mensual persistido. |

Las síntesis repetidas (botón «Probar») se sirven de una caché en memoria para no quemar cuota. El estado (configurado, caracteres usados/restantes) se expone en `GET /api/kogniboard/voices` → campo `elevenlabs` y en el pill «Voz» del Hub. Tras actualizar, reinstala la extensión (`./install.sh`) para copiar el código y aplicar la migración `tts_engine`/`elevenlabs_voice_id` en `boardroom_agents`.
- **Frontend (`frontend/`):** Dashboard `/boardroom` + Sala de Videollamada reactiva (WebAudio API + cámara/pantalla compartida bajo demanda).

## Agentes con rol y herramientas MCP
Cuando el motor del agente es **KognitoAI LiteLLM** (motor nativo), KogniBoard conecta automáticamente a los agentes con rol a dos servidores MCP:

- **MCP `kognitoai`**: notas, tareas, documentos, RAG, memoria, calendario, correos, etc. (el mismo servidor que usan Antigravity/OpenCode).
- **MCP `kogniboard`**: herramientas propias de la extensión (`boardroom_search_actas`, `boardroom_list_actas`, `boardroom_get_acta`, `boardroom_list_conversations`, `boardroom_get_conversation`, `boardroom_company_context`, `boardroom_create_task`), servidas por `backend/mcp_server.py` por stdio. `boardroom_list_conversations` lista conversaciones pasadas (chats 1 a 1, grupales, diálogos entre agentes y videollamadas; filtros por agente, tema y origen) y `boardroom_get_conversation` recupera la transcripción completa por ID o título.

Así los agentes usan las mismas herramientas reales que con los motores ACP, en reuniones, chat 1 a 1, conversaciones entre agentes y Heartbeat.

### Permisos de administrador
KogniBoard siempre asocia el MCP `kognitoai` con la cuenta del usuario actual, no con una cuenta global ni con otro `account_id`. Las herramientas de KognitoAI reservadas a administradores — por ejemplo `terminal_executor` — quedan disponibles para agentes de KogniBoard cuando la cuenta actual tiene `Account.is_admin = true`. KognitoAI es la fuente de verdad y vuelve a verificar ese permiso al ejecutar cada herramienta. En el motor nativo, KogniBoard también oculta y bloquea `terminal_executor` para cuentas no administradoras; además, los argumentos `account_id` / `workspace_id` generados por el modelo no pueden sustituir la identidad confiable inyectada por KogniBoard.

Con el motor nativo y MCP activo, el mecanismo antiguo de pseudo-herramientas por etiquetas (`[[BUSCAR_ACTAS: ...]]`, `[[LISTAR_ACTAS]]`, `[[VER_ACTA: ...]]`, `[[ASIGNAR_TAREA: ...]]`) queda **desactivado**: los agentes deben usar el tool-calling real de los MCP. Las etiquetas siguen disponibles solo para motores ACP o si se desactiva `KOGNIBOARD_NATIVE_MCP`.

En los chats **escritos** (grupales y 1 a 1) un agente también puede **etiquetar visiblemente a otro agente** escribiendo `@Nombre` (o `@PrimerNombre`) en su respuesta: el sistema convoca al etiquetado, que interviene a continuación en el mismo chat con su propia burbuja (en grupal debe ser participante; en 1 a 1 entra como invitado de ese turno). Límite anti-bucle: 2 etiquetas por mensaje y 4 invocaciones por turno del usuario. El mecanismo [[MENSAJE_AGENTE]]/[[CEDER_PALABRA]] sigue disponible en paralelo (consulta 1 a 1 oculta / pase de palabra en reuniones).

## Respuestas visuales en HTML + CSS (chats escritos y artefactos)

Las burbujas de chat y los paneles de artefacto renderizan HTML con CSS de forma aislada y segura (`frontend/HtmlBubbleRenderer.tsx`: Shadow DOM + DOMPurify, sin JavaScript ni recursos externos). Para que las respuestas largas no queden como muros de texto, el prompt del sistema ordena por defecto entregarlas como un bloque visual autocontenido (` ```html ` con `<style>` interno): si la respuesta supera ~120 palabras o es estructurada (comparativa, KPIs/presupuesto, plan por fases, cronograma, riesgos…), el agente debe usar tarjetas, tablas, badges, callouts, barras o `<details>` en vez de Markdown plano, con solo 1–2 líneas de introducción y sin repetir el contenido en Markdown. Las respuestas cortas/conversacionales siguen en Markdown breve.

La **app Android (Flutter)** aplica la misma lógica en `android/lib/src/widgets/agent_message_content.dart`: separa los bloques ```html / HTML puro del Markdown, renderiza el Markdown con `flutter_markdown_plus` y cada bloque HTML como widgets nativos con `flutter_widget_from_html_core` (sin WebView: las platform views dentro de la `ListView` animada del chat crasheaban la app con `drawRenderNode called on a context with no surface!`). El HTML se sanitiza igual que en el web (sin `<script>`, `<iframe>`, manejadores `on*` ni `@import`/URLs externas) y el `<style>` del agente se traduce a estilos por elemento (`customStylesBuilder`: clases/descendientes, variables `var(--…)` y `@media`); `display:grid` se degrada a bloque apilado (legible en móvil), mientras que flex, tablas y badges se conservan. Ese mismo widget se usa en las burbujas del chat, en la transcripción de la videollamada (donde el artefacto `[[ARTEFACTO]]` del turno se muestra bajo lo hablado) y en las actas/resúmenes de reuniones recientes.

Detalles por superficie:

- **Chat 1 a 1 y grupal:** el bloque HTML va en el mensaje principal (fuera de `[[ARTEFACTO]]`, que queda para documentos/código Markdown guardables en OnlyOffice).
- **Reunión en texto:** igual, en la intervención escrita.
- **Videollamada con voz:** el HTML va únicamente dentro de `[[ARTEFACTO]]...[[/ARTEFACTO]]` (se ve en el panel de artefactos); lo hablado es un resumen ejecutivo sin etiquetas, para que el TTS no lo lea. El panel de artefactos de la videollamada y el del chat renderizan HTML igual que las burbujas.
- **Voz en vivo mientras trabaja:** en videollamada el agente anuncia en texto/voz qué va a hacer *antes* de cada herramienta (el texto que acompaña a la tool-call se emite como evento `agent_interim` al instante) y puede volver a hablar antes de la siguiente herramienta, sin esperar al final del turno. En modo texto suena por la cola TTS del navegador; con WebRTC, el media worker recoge los anuncios por polling interno (`GET /internal/meetings/{id}/interim`) mientras el turno sigue en curso. Si el modelo no anuncia nada, se cubre el silencio con una frase puente (máx. una cada 20 s).
- **Heartbeat:** el entregable final sigue en Markdown limpio, porque se convierte a documento `.docx` editable en OnlyOffice; la promoción visual no aplica ahí.

Se puede desactivar la promoción por prompt (el renderizador sigue aceptándola si se pide expresamente) con `KOGNIBOARD_VISUAL_HTML_PROMPT=false`.

## Conversaciones 1 a 1 entre agentes (multi-turno)
Los diálogos entre dos agentes pueden continuar hasta que ambos decidan cerrarlos:

- Para pedir otro turno, el agente añade al final de su respuesta:
  `[[CONTINUAR_CHAT: NombreDelColega | Mensaje]]`
  (también se aceptan `[[RESPONDER_AGENTE: ...]]` y `[[MENSAJE_AGENTE: ...]]`).
- Para cerrar el flujo, añade `[[CERRAR_CHAT]]` o `[[FIN_CHAT]]`.
- Si no se emite etiqueta de continuación, el diálogo se detiene.
- En conversaciones iniciadas desde `agent-message`, `run_agent_conversation` y el chat 1 a 1 con colegas existe un tope de seguridad de `MAX_AGENT_DIALOGUE_TURNS` (6 turnos) para evitar bucles infinitos. Pasar `max_turns <= 0` permite ilimitado.
- En **Heartbeat**, el límite de iteraciones está **desactivado por defecto** (`0 = sin límite`). Se puede volver a acotar con:
  - `KOGNIBOARD_HEARTBEAT_MAX_COLLAB_ROUNDS`: máximo de rondas de coordinación del agente principal antes de cerrar el entregable.
  - `KOGNIBOARD_HEARTBEAT_MAX_DIALOGUE_TURNS`: máximo de turnos del diálogo 1 a 1 entre dos agentes.

El endpoint `POST /api/kogniboard/companies/{company_id}/agent-message` acepta `rounds` (1–6) como máximo de turnos y devuelve `exchanges` con toda la conversación, además de `closed`, `stop_reason` y `num_turns`.

Variables de entorno opcionales:

| Variable | Default | Descripción |
|---|---|---|
| `KOGNIBOARD_NATIVE_MCP` | `true` | Activa/desactiva el uso de MCP en el motor nativo. |
| `KOGNIBOARD_MCP_CONNECT_TIMEOUT` | `60` | Segundos para conectar con cada servidor MCP. |
| `KOGNIBOARD_MCP_LIST_TIMEOUT` | `90` | Segundos para listar herramientas MCP. |
| `KOGNIBOARD_MCP_CALL_TIMEOUT` | `150` | Segundos máximos por llamada a herramienta. |
| `KOGNIBOARD_MCP_MAX_ITERATIONS` | `20` | Iteraciones máximas de tool-calling por turno. |
| `KOGNIBOARD_MCP_TOOL_RESULT_LIMIT` | `12000` | Caracteres máximos de resultado por herramienta. |

Si el MCP de la extensión no está instalado o el modelo no soporta tool-calling, KogniBoard degrada automáticamente al comportamiento clásico sin herramientas MCP.

### Memoria adicional del workspace: vectorial y/o grafo

KogniBoard puede reenviar memorias atómicas verificadas de sus **conversaciones y procesos** a la memoria de KognitoAI, con `workspace_id`, procedencia KogniBoard, tema, categoría, participantes e ID de origen. No sustituye ni elimina:

- las conversaciones y transcripciones originales en `boardroom_*`;
- las actas y embeddings propios de KogniBoard en `boardroom_acta_embeddings`;
- las notas, tareas, documentos y memoria que los agentes creen explícitamente con herramientas MCP.

**Integración `dual-write`, desactivada por defecto.** La empresa KogniBoard debe tener `workspace_id`. La memoria vectorial usa el `langchain_pg_embedding` de KognitoAI; `workspace_id` marca `scope=workspace`. La memoria en grafo usa el pipeline existente hacia Neo4j (`MEMORY`, relaciones `MEMORY_*`, `MEMORY_MENTIONS`, etc.), disparado por `schedule_memory_graph_processing`. Hace falta PostgreSQL + `pgvector`, embeddings inicializados y, para grafo, Neo4j; las memorias sólo se envían si el extractor LLM encuentra contenido duradero y no duplicado.

| Variable | Default | Descripción |
|---|---|---|
| `KOGNIBOARD_WORKSPACE_MEMORY_ENABLED` | `false` | Activa el reenvío a memoria workspace. Requiere `workspace_id`. |
| `KOGNIBOARD_WORKSPACE_MEMORY_TARGET` | `both` | `vector`, `graph` o `both`. `graph` y `both` añaden procesamiento Neo4j; `graph` no evita la inserción previa en pgvector, que es la fuente del pipeline. `vector` sólo omite grafo. |
| `KOGNIBOARD_WORKSPACE_MEMORY_TURN_INTERVAL` | `5` | Turnos entre extracciones periódicas en chats 1 a 1/grupales; `0` desactiva sólo esta extracción periódica. El cierre con acta sigue pudiendo alimentar memoria. |
| `KOGNIBOARD_WORKSPACE_MEMORY_MAX_PER_EVENT` | `5` | Máximo de memorias atómicas por evento (máximo 20). |
| `KOGNIBOARD_WORKSPACE_MEMORY_MAX_INPUT_CHARS` | `24000` | Máximo de caracteres por evento enviados al extractor. |
| `KOGNIBOARD_WORKSPACE_MEMORY_DEDUP_THRESHOLD` | `0.88` | Umbral de deduplicación semántica usado por KognitoAI. |

**Fuentes conectadas cuando está activo:**

- `finalize_meeting`: reuniones/videollamadas, transcripción, acta, participantes y resultado del proceso.
- `finalize_chat_thread_acta`: chats 1 a 1, grupales, entre agentes y transcripción, acta y resultados generados.
- `stream_direct_chat_turn`, `run_direct_chat_turn`: extracción periódica en chat 1 a 1 cada N turnos, sin memorizar cada mensaje indiscriminadamente. `stream_direct_chat_turn` también cubre chats grupales.
- `send_agent_to_agent_message`: diálogos completos entre agentes con procedencia y `context_label`.
- `run_company_heartbeat`: ejecuciones Heartbeat, resumen, resultados estructurados, documentos/tareas contabilizados y disparador; incluye ejecuciones con y sin tareas pendientes.

El extractor pide memorias atómicas autosuficientes y concisas, no saludos ni información efímera, no inventa hechos y solicita no guardar secretos, credenciales ni PII innecesaria. Aun así, la activación debe ser **opt-in por despliegue** y conviene revisar permisos, retención, privacidad, procedencia, borrado y aislamiento por workspace. Un fallo de memoria no impide cerrar una conversación, guardar un acta ni completar un proceso KogniBoard.

### Backfill de conversaciones y procesos históricos

`backend.memory_bridge.backfill_company_workspace_memory(...)` reprocesa chats, reuniones, conversaciones entre agentes, actas disponibles en transcripciones y `BoardroomHeartbeatRun`, usando el mismo `source_id`, `source_type`, procedencia, deduplicación, vector/grafo y protección de reintentos. Un evento ya procesado se omite; los errores de un evento no bloquean el resto. Las búsquedas de actas KogniBoard aceptan además filtrado por `workspace_id`; cuando la empresa tiene workspace, router, MCP, herramientas internas y API lo propagan.

CLI:

```bash
KOGNIBOARD_WORKSPACE_MEMORY_ENABLED=true \
PYTHONPATH=/home/gato/Proyectos/KognitoAI \
/home/gato/Proyectos/KognitoAI/venv_host/bin/python \
  scripts/backfill_workspace_memory.py \
  --company-id <UUID_EMPRESA> \
  --conversation-limit 100 \
  --max-messages-per-conversation 1000
```

Opcionales: `--account-id <UUID>`, `--no-heartbeat`. `KOGNIBOARD_WORKSPACE_MEMORY_TARGET=vector|graph|both`. El backfill requiere empresa con `workspace_id`.

## Instalación en KognitoAI
```bash
cd /home/gato/Proyectos/kognito-boardroom
chmod +x install.sh
./install.sh /home/gato/Proyectos/KognitoAI
```

## Activar Videollamada WebRTC (`:8015`) y Bot de Google Meet (`:8016`)
```bash
cd /home/gato/Proyectos/kognito-boardroom
docker compose -f docker-compose.media.yml up -d --build
```

### Integración gratuita con Google Meet
1. **Sin OAuth (inmediato):** Abre **Google Meet** en cualquier empresa de KogniBoard, pega cualquier enlace `https://meet.google.com/...` y pulsa **Enviar Agentes a Google Meet** (admite al bot en la sala).
2. **Con Google Calendar API (100% gratis):** Crea credenciales OAuth en Google Cloud Console habilitando *Google Calendar API*, registra el redirect URI `http://localhost:8889/api/kogniboard/meet/oauth/callback` y conéctala desde la pestaña **Google OAuth (Gratis)** para crear salas de Meet, invitar participantes y auto-unir a tus agentes a la hora programada.

## Desinstalación limpia
```bash
python3 install.py --uninstall --kognito-dir /home/gato/Proyectos/KognitoAI
```
