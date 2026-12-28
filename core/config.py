# telegram_bot/config.py

"""
Módulo de Configuración Central para la Aplicación.

Este módulo define y valida todas las configuraciones necesarias para que
los diferentes servicios (bot, servidor web, agente de IA) funcionen
correctamente. Utiliza una clase `Config` para cargar variables de entorno
desde un archivo `.env`, proporcionando valores por defecto y realizando
validaciones críticas al inicio.

Responsabilidades:
- Cargar secretos y configuraciones (API keys, tokens, URLs de bases de datos).
- Definir los nombres de los modelos de IA a utilizar (texto, embeddings, imágenes).
- Configurar parámetros de la aplicación (temperatura del LLM, IDs de admin, etc.).
- Validar que las configuraciones críticas estén presentes para evitar errores en tiempo de ejecución.
"""

import os
from dotenv import load_dotenv
import logging
from typing import Optional, List
from utils.docker_secrets import get_secret

# Carga las variables de entorno desde un archivo .env en la raíz del proyecto o ~/.kognito/config/.env.
#
# NOTA (fix 2026-10-21): `load_dotenv()` sin argumentos usa `find_dotenv()`, que en
# modo "interactivo" (python -m, entrypoint sin __file__, debugger) busca el .env
# relativo al CWD y NO a la ruta del módulo. Eso rompía al servidor MCP cuando
# KogniTerm lo lanzaba desde /home/gato/KogniTerm: el .env de KognitoAI no se
# encontraba y `Config._validate_config()` abortaba con
#   ValueError: ERROR CRÍTICO: DATABASE_URL no está definido.
# Por eso resolvemos el .env por ABSOLUTA PATH desde la raíz del proyecto.
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

user_env_path = os.getenv("KOGNITO_ENV_PATH", os.path.expanduser("~/.kognito/config/.env"))
if os.path.exists(user_env_path):
    load_dotenv(user_env_path, override=True)

_project_env = os.path.join(_PROJECT_ROOT, ".env")
if os.path.exists(_project_env):
    load_dotenv(_project_env, override=True)
else:
    # Fallback: búsqueda clásica (solo si no encontramos el .env del proyecto).
    load_dotenv(override=True)

def get_model_name_from_provider_format(model_string: str) -> str:
    """
    Extrae el nombre del modelo de una cadena con formato 'provider/model'.
    Si no tiene el formato esperado, devuelve la cadena original.
    Ejemplo: 'gemini/gemini-2.0-flash' -> 'gemini-2.0-flash'
    """
    if "/" in model_string:
        return model_string.split("/")[-1]
    return model_string

# Configuración básica de logging para este módulo.
logger = logging.getLogger(__name__)


class Config:
    """
    Clase que encapsula toda la configuración de la aplicación.
    Lee las variables de entorno y las expone como atributos de la clase.
    """
    def __init__(self):
        logger.info("⚙️ Inicializando la configuración de la aplicación...")

        # --- Configuración de Modelos de Lenguaje (LiteLLM) ---
        # El LLM principal para el agente (texto y razonamiento).
        # Ejemplo: "gemini/gemini-1.5-pro", "openai/gpt-4o", "anthropic/claude-3-opus"
        self.llm_model: Optional[str] = os.getenv("LLM_MODEL")
        
        # El LLM para tareas rápidas y económicas como la sumarización.
        # Ejemplo: "gemini/gemini-1.5-flash", "openai/gpt-3.5-turbo"
        self.fast_llm_model: Optional[str] = os.getenv("FAST_LLM_MODEL")

        # Base URL para modelos personalizados (ej. Ollama, LM Studio)
        self.llm_api_base: Optional[str] = os.getenv("LLM_API_BASE")

        # Mantener compatibilidad hacia atrás (deprecated)
        self.google_main_model_name: str = get_model_name_from_provider_format(os.getenv("LLM_MODEL", "")) if os.getenv("LLM_MODEL") else ""
        self.google_summary_model_name: str = get_model_name_from_provider_format(os.getenv("FAST_LLM_MODEL", "")) if os.getenv("FAST_LLM_MODEL") else ""
        
        # El modelo de Vertex AI para la generación de imágenes (ej. Imagen 3).
        self.google_image_generation_model_name: str = os.getenv("GOOGLE_IMAGE_GENERATION_MODEL_NAME", "imagen-3.0-generate-002")
        
        # ¡NUEVO! El modelo de Vertex AI para la generación de embeddings.
        self.google_embedding_model_name: str = os.getenv("GOOGLE_EMBEDDING_MODEL_NAME", "text-embedding-004")

        # ¡NUEVO! El modelo de OpenAI a utilizar.
        self.openai_model_name: str = os.getenv("OPENAI_MODEL_NAME", "gpt-4o")
        

        # Temperatura para la generación de texto del LLM principal.
        # Un valor más alto fomenta respuestas más creativas y detalladas.
        self.llm_temperature: float = float(os.getenv("LLM_TEMPERATURE", 0.7))
        self.ollama_embedding_model: str = os.getenv("OLLAMA_EMBEDDING_MODEL", "nomic-embed-text:q4_K_M") # Modelo de embedding de Ollama cuantizado
        self.ollama_api_url: str = os.getenv("OLLAMA_API_URL", "http://host.docker.internal:11434") # URL por defecto para acceder al host desde Docker
        self.ollama_direct_api_url: Optional[str] = os.getenv("OLLAMA_DIRECT_API_URL") # URL directa sin proxy (recomendado para evitar 524 de Cloudflare)
        self.embedding_device: Optional[str] = os.getenv("EMBEDDING_DEVICE") # Dispositivo para SentenceTransformer local (ej. cpu, cuda)
        self.llm_request_timeout: int = int(os.getenv("LLM_REQUEST_TIMEOUT", 300)) # Nuevo: Tiempo de espera para las solicitudes al LLM en segundos
        self.llm_max_retries: int = int(os.getenv("LLM_MAX_RETRIES", 3)) # Nuevo: Número máximo de reintentos para llamadas al LLM
        self.max_agent_loops: int = int(os.getenv("MAX_AGENT_LOOPS", 0)) # Límite de iteraciones agénticas (0 o <= 0 = sin límite / desactivado)
        # --- P1: Compactación de Contexto y Presupuesto por Turno ---
        self.context_compaction_enabled: bool = os.getenv("CONTEXT_COMPACTION_ENABLED", "True").lower() in ('true', '1', 't')
        self.context_keep_recent_tool_turns: int = max(1, int(os.getenv("CONTEXT_KEEP_RECENT_TOOL_TURNS", 5)))
        self.context_compaction_token_threshold: int = max(0, int(os.getenv("CONTEXT_COMPACTION_TOKEN_THRESHOLD", 24000)))
        self.context_compaction_summary_timeout: float = float(os.getenv("CONTEXT_COMPACTION_SUMMARY_TIMEOUT", 60.0))
        self.max_turn_token_budget: int = max(0, int(os.getenv("MAX_TURN_TOKEN_BUDGET", 0))) # 0 = sin límite de presupuesto por turno
        self.agent_history_limit_default: int = int(os.getenv("AGENT_HISTORY_LIMIT_DEFAULT", 24))
        self.agent_history_limit_ollama: int = int(os.getenv("AGENT_HISTORY_LIMIT_OLLAMA", 24))
        self.thread_title_update_concurrency: int = max(1, int(os.getenv("THREAD_TITLE_UPDATE_CONCURRENCY", 3)))

        # --- Extracción Periódica de Memorias Conversacionales hacia el Grafo ---
        # Permite que el agente extraiga y guarde memorias atómicas en la DB vectorial
        # y las integre automáticamente en el Grafo de Conocimiento (Neo4j) cada N turnos.
        self.auto_memory_extraction_enabled: bool = os.getenv("AUTO_MEMORY_EXTRACTION_ENABLED", "True").lower() in ('true', '1', 't')
        self.auto_memory_turn_interval: int = max(1, int(os.getenv("AUTO_MEMORY_TURN_INTERVAL", 1)))
        self.auto_memory_min_chars: int = max(0, int(os.getenv("AUTO_MEMORY_MIN_CHARS", 20)))
        self.auto_memory_dedup_threshold: float = float(os.getenv("AUTO_MEMORY_DEDUP_THRESHOLD", 0.88))
        self.auto_memory_max_per_window: int = max(1, int(os.getenv("AUTO_MEMORY_MAX_PER_WINDOW", 5)))

        # --- P2: Ciclo de Vida y Depreciación Activa de Memorias ---
        self.memory_lifecycle_enabled: bool = os.getenv("MEMORY_LIFECYCLE_ENABLED", "True").lower() in ('true', '1', 't')
        self.memory_exclude_superseded_in_search: bool = os.getenv("MEMORY_EXCLUDE_SUPERSEDED_IN_SEARCH", "True").lower() in ('true', '1', 't')
        self.memory_contested_score_penalty: float = min(1.0, max(0.1, float(os.getenv("MEMORY_CONTESTED_SCORE_PENALTY", 0.75))))
        self.memory_min_confidence_for_deprecation: float = float(os.getenv("MEMORY_MIN_CONFIDENCE_FOR_DEPRECATION", 0.70))

        # --- P3: Compresión y Carga Progresiva de Skills Procedimentales ---
        self.skill_prompt_compaction_enabled: bool = os.getenv("SKILL_PROMPT_COMPACTION_ENABLED", "True").lower() in ('true', '1', 't')
        self.skill_prompt_max_total_chars: int = max(500, int(os.getenv("SKILL_PROMPT_MAX_TOTAL_CHARS", 6000)))
        self.skill_prompt_max_chars_per_skill: int = max(300, int(os.getenv("SKILL_PROMPT_MAX_CHARS_PER_SKILL", 1800)))
        self.skill_prompt_max_semantic_skills: int = max(1, int(os.getenv("SKILL_PROMPT_MAX_SEMANTIC_SKILLS", 3)))

        # --- P4: Agentic Plan Caching y Memoria Experiencial ---
        self.plan_cache_enabled: bool = os.getenv("PLAN_CACHE_ENABLED", "True").lower() in ('true', '1', 't')
        self.plan_cache_min_tool_steps: int = max(1, int(os.getenv("PLAN_CACHE_MIN_TOOL_STEPS", 2)))
        self.plan_cache_min_match_score: float = min(1.0, max(0.0, float(os.getenv("PLAN_CACHE_MIN_MATCH_SCORE", 0.45))))
        self.plan_cache_ttl_seconds: int = max(60, int(os.getenv("PLAN_CACHE_TTL_SECONDS", 604800)))
        self.plan_cache_max_plans_per_tenant: int = max(1, int(os.getenv("PLAN_CACHE_MAX_PLANS_PER_TENANT", 50)))
        self.plan_cache_adapt_with_fast_llm: bool = os.getenv("PLAN_CACHE_ADAPT_WITH_FAST_LLM", "False").lower() in ('true', '1', 't')

        # --- Timeouts de herramientas / MCP ---
        # Sin estos límites, una herramienta MCP colgada (p.ej. Playwright
        # esperando a que arranque el navegador) bloquea el turno del agente
        # indefinidamente y la UI se queda girando en "cargando herramienta".
        self.tool_execution_timeout: int = int(os.getenv("TOOL_EXECUTION_TIMEOUT", 180))  # Timeout genérico por herramienta (s)
        self.mcp_connect_timeout: int = int(os.getenv("MCP_CONNECT_TIMEOUT", 60))      # Timeout de conexión + initialize (s)
        self.mcp_call_timeout: int = int(os.getenv("MCP_CALL_TIMEOUT", 150))           # Timeout de cada call_tool MCP (s)
        self.mcp_list_tools_timeout: int = int(os.getenv("MCP_LIST_TOOLS_TIMEOUT", 45))  # Timeout de list_tools / load_mcp_tools (s)
        self.graph_context_timeout: int = int(os.getenv("GRAPH_CONTEXT_TIMEOUT", 20))   # Timeout de recuperación automática del grafo (s)
        
        # --- Configuración de Rate Limiting y Tokens ---
        self.rate_limit_enabled: bool = os.getenv("RATE_LIMIT_ENABLED", "True").lower() in ('true', '1', 't')
        self.rate_limit_max_requests: int = int(os.getenv("RATE_LIMIT_MAX_REQUESTS", 50))
        self.rate_limit_per_seconds: int = int(os.getenv("RATE_LIMIT_PER_SECONDS", 60))
        self.deep_research_max_tokens: int = int(os.getenv("DEEP_RESEARCH_MAX_TOKENS", 65536))
        
        # --- Configuración de Razonamiento (Thinking) ---
        # Permite forzar el razonamiento nativo en modelos OpenRouter incluso si no se detectan automáticamente
        self.global_force_reasoning: bool = os.getenv("GLOBAL_FORCE_REASONING", "False").lower() in ('true', '1', 't')


        # --- Configuración de Directorios ---
        kognito_home = os.getenv("KOGNITO_HOME", os.path.expanduser("~/.kognito"))

        default_media = os.path.join(kognito_home, "media/documents") if os.path.exists(kognito_home) else "media/documents"
        default_thumbnails = os.path.join(kognito_home, "media/thumbnails") if os.path.exists(kognito_home) else "media/thumbnails"
        default_onlyoffice = os.path.join(kognito_home, "storage/onlyoffice/documents") if os.path.exists(kognito_home) else "storage/onlyoffice/documents"

        # Directorio base para almacenamiento de medios (documentos, imágenes, etc.)
        self.media_root: str = os.getenv("MEDIA_ROOT", default_media)
        # Directorio para almacenamiento de miniaturas (thumbnails)
        self.thumbnails_root: str = os.getenv("THUMBNAILS_ROOT", default_thumbnails)
        # Directorio para documentos de OnlyOffice
        self.onlyoffice_docs_root: str = os.getenv("ONLYOFFICE_DOCS_ROOT", default_onlyoffice)
        # Directorio para archivos temporales
        self.temp_root: str = os.getenv("TEMP_ROOT", ".kognito_tmp")

        # Asegurar que los directorios existan y sean escribibles
        def ensure_writable_dir(path: str, default_fallback: str) -> str:
            import uuid
            try:
                os.makedirs(path, exist_ok=True)
                # Test write permission by writing a temporary hidden file
                test_file = os.path.join(path, f".write_test_{uuid.uuid4().hex}")
                with open(test_file, "w") as f:
                    f.write("test")
                os.remove(test_file)
                return path
            except OSError as e:
                logger.warning(f"⚠️ El directorio '{path}' no es escribible o no se pudo crear: {e}. Usando fallback local '{default_fallback}'.")
                try:
                    os.makedirs(default_fallback, exist_ok=True)
                    # Test write on the fallback too
                    test_file = os.path.join(default_fallback, f".write_test_{uuid.uuid4().hex}")
                    with open(test_file, "w") as f:
                        f.write("test")
                    os.remove(test_file)
                    return default_fallback
                except OSError as fe:
                    logger.warning(f"⚠️ El fallback local '{default_fallback}' tampoco es escribible: {fe}. Buscando alternativas.")
                    # En última instancia, intentar usar un directorio temporal diferente localmente
                    local_tmp = ".kognito_tmp"
                    try:
                        os.makedirs(local_tmp, exist_ok=True)
                        return local_tmp
                    except OSError as fe2:
                        logger.warning(f"⚠️ El directorio '{local_tmp}' tampoco se pudo crear. Usando /tmp.")
                        return "/tmp"

        self.media_root = ensure_writable_dir(self.media_root, "media/documents")
        self.thumbnails_root = ensure_writable_dir(self.thumbnails_root, "media/thumbnails")
        self.onlyoffice_docs_root = ensure_writable_dir(self.onlyoffice_docs_root, "storage/onlyoffice/documents")
        self.temp_root = ensure_writable_dir(os.getenv("TEMP_ROOT", ".kognito_tmp"), ".kognito_tmp")


        # --- Configuración de Telegram ---

        self.telegram_bot_token: Optional[str] = get_secret("telegram_bot_token", "TELEGRAM_BOT_TOKEN")
        self.bot_username: Optional[str] = os.getenv("BOT_USERNAME")
        
        # URL de la WebApp (el panel de control).
        self.webapp_url: Optional[str] = os.getenv("TELEGRAM_WEBAPP_URL")
        
        # URL del Frontend (para generar enlaces compartidos, etc.)
        self.frontend_url: Optional[str] = os.getenv("FRONTEND_URL")
        
        # IDs de administrador para comandos restringidos (separados por comas).
        admin_ids_str = os.getenv("ADMIN_TELEGRAM_IDS", "")
        self.admin_telegram_ids: List[int] = [int(id.strip()) for id in admin_ids_str.split(',') if id.strip().isdigit()]
        self.telegram_bot_url: str = os.getenv("TELEGRAM_BOT_URL", "http://telegram_client:9090")

        # --- API Keys y Credenciales de Servicios ---
        # Clave principal para las APIs de Google (GenAI Studio, etc.).
        self.google_api_key: Optional[str] = os.getenv("GOOGLE_API_KEY")
        # --- Gateway público beta (Candados 3 y 5) — Kilo Code ---
        # Proveedor FIJO del gateway público: Kilo Code (modelos gratuitos).
        # La clave beta dedicada es OPCIONAL: si no se define, el gateway
        # usa la clave KILOCODE_API_KEY guardada en la cuenta administradora
        # (mismo origen que la app interna). NUNCA se usa la clave global de
        # Google (google_api_key) como fallback en la ruta pública.
        # Fail-closed: sin clave Kilo efectiva, el gateway responde 503.
        self.beta_kilocode_api_key: Optional[str] = get_secret("beta_kilocode_api_key", "BETA_KILOCODE_API_KEY")
        # Compatibilidad: nombre histórico del secreto beta (solo lectura
        # heredada; ya no se escribe). Si BETA_GOOGLE_API_KEY trae un valor,
        # se ignora salvo que el proveedor beta sea explícitamente gemini.
        self.beta_google_api_key: Optional[str] = get_secret("beta_google_api_key", "BETA_GOOGLE_API_KEY")
        # Proveedor del gateway beta: FIJO "kilocode" (B3). BETA_LLM_PROVIDER
        # se conserva solo como compatibilidad de lectura; la ruta pública
        # beta ignora cualquier otro valor (nunca Gemini/Google).
        self.beta_llm_provider: Optional[str] = os.getenv("BETA_LLM_PROVIDER") or "kilocode"
        # Candado 5 (T3): el modelo beta sale de BETA_LLM_MODEL si está
        # definido; si no, de la cuenta administradora (su llm_model ya
        # configurado en Kilo). Nunca se deriva del LLM_MODEL global del
        # sistema: sin modelo beta ni de admin, el gateway es fail-closed.
        self.beta_llm_model: Optional[str] = os.getenv("BETA_LLM_MODEL")
        # Allowlist T3 del gateway público beta (CSV, ej.
        # "meta/muse-ember-1.1:free"). Vacío = solo el modelo beta
        # configurado. Ver core/beta_model_allowlist.py.
        self.beta_allowed_models: Optional[str] = os.getenv("BETA_ALLOWED_MODELS")
        self.beta_daily_quota_default: int = int(os.getenv("BETA_DAILY_QUOTA_DEFAULT", "100"))
        self.beta_auto_provision_api_key: bool = os.getenv("BETA_AUTO_PROVISION_API_KEY", "false").lower() in ("true", "1", "t", "yes", "on")
        # Registro beta cerrada: sin ALLOW_OPEN_REGISTRATION=true, el alta
        # exige invitación single-use (ver api/invitations.py). Default
        # cerrado: prod debe declararlo explícito en .env.prod.
        self.allow_open_registration: bool = os.getenv("ALLOW_OPEN_REGISTRATION", "false").lower() in ("true", "1", "t", "yes", "on")
        # MCP stdio en el servidor: fail-closed por defecto. Solo un despliegue
        # local de confianza (Instancia 1 en la PC del propio usuario) puede
        # ponerlo en true; en beta/prod queda false y el stdio se delega al
        # puente local del usuario (ver core/mcp_bridge.py). Nunca heredar
        # el entorno del backend hacia un proceso lanzado por un usuario.
        self.allow_user_stdio_mcp: bool = os.getenv("ALLOW_USER_STDIO_MCP", "false").lower() in ("true", "1", "t", "yes", "on")
        # Puente MCP local (WebSocket saliente desde la PC del usuario).
        # Token dedicado y revocable por cuenta; si está vacío, el puente
        # no acepta conexiones (fail-closed).
        self.mcp_bridge_token: Optional[str] = get_secret("mcp_bridge_token", "MCP_BRIDGE_TOKEN")
        self.mcp_bridge_timeout: int = int(os.getenv("MCP_BRIDGE_TIMEOUT", "150"))
        
        # ID del proyecto en Google Cloud (necesario para Vertex AI).
        self.google_project_id: Optional[str] = os.getenv("GOOGLE_PROJECT_ID")
        
        # Ubicación/Región del proyecto en Google Cloud (necesario para Vertex AI).
        self.google_project_location: Optional[str] = os.getenv("GOOGLE_PROJECT_LOCATION")
        
        # Clave para la herramienta de búsqueda web.
        self.brave_search_api_key: Optional[str] = get_secret("brave_search_api_key", "BRAVE_SEARCH_API_KEY")
        # ¡NUEVA LÍNEA! Clave para la herramienta de búsqueda Tavily.
        self.tavily_api_key: Optional[str] = get_secret("tavily_api_key", "TAVILY_API_KEY")
        # ¡NUEVA LÍNEA! Token de GitHub para importar repositorios privados.
        self.github_token: Optional[str] = get_secret("github_token", "GITHUB_TOKEN")
        # ¡NUEVA LÍNEA! Clave de API para OpenRouter.
        self.openrouter_api_key: Optional[str] = get_secret("openrouter_api_key", "OPENROUTER_API_KEY")
        # ¡NUEVA LÍNEA! Clave de API para OpenAI.
        self.openai_api_key: Optional[str] = get_secret("openai_api_key", "OPENAI_API_KEY")
        # ¡NUEVA LÍNEA! Clave de API para Ollama Cloud.
        self.ollama_api_key: Optional[str] = get_secret("ollama_api_key", "OLLAMA_API_KEY")
        # ¡NUEVA LÍNEA! Clave de API para Kilocode Gateway.
        self.kilocode_api_key: Optional[str] = get_secret("kilocode_api_key", "KILOCODE_API_KEY")
        # ¡NUEVA LÍNEA! Clave de API para LLM7.io.
        self.llm7_api_key: Optional[str] = get_secret("llm7_api_key", "LLM7_API_KEY")
        # Clave de API para NVIDIA AI Catalog / NIM.
        self.nvidia_api_key: Optional[str] = get_secret("nvidia_api_key", "NVIDIA_API_KEY")

        # ¡NUEVA LÍNEA! La URL de nuestro servidor API para que los clientes sepan a dónde llamar.
        self.api_server_url: str = os.getenv("API_SERVER_URL", "https://apibase.cuerpolibre.cl")
        
        # Determine default internal URL based on environment
        default_internal = self.api_server_url
        if os.path.exists("/.dockerenv"):
            # Inside Docker, default to the internal service name
            default_internal = "http://core:8000"
        
        # ¡NUEVA LÍNEA! URL interna para comunicación entre contenedores (Docker network)
        self.internal_api_server_url: str = os.getenv("INTERNAL_API_SERVER_URL", default_internal)
        # ¡NUEVA LÍNEA! Un secreto para proteger los endpoints de administración.
        self.admin_secret: Optional[str] = get_secret("admin_secret", "ADMIN_SECRET")
        
        # Clave maestra para el cifrado de datos en la base de datos (pgcrypto)
        self.db_encryption_key: Optional[str] = get_secret("db_encryption_key", "DB_ENCRYPTION_KEY")

        # --- Configuración de la Base de Datos (PostgreSQL) ---
        self.postgres_user: Optional[str] = os.getenv("POSTGRES_USER")
        self.postgres_password: Optional[str] = get_secret("postgres_password", "POSTGRES_PASSWORD")
        self.postgres_db: Optional[str] = os.getenv("POSTGRES_DB")
        # URL de conexión completa, construida en docker-compose.yml, pero leída aquí para validación.
        # Si DATABASE_URL no existe, la construimos usando los secretos.
        self.database_url: Optional[str] = os.getenv("DATABASE_URL")
        if not self.database_url and self.postgres_user and self.postgres_password and self.postgres_db:
            self.database_url = f"postgresql+psycopg://{self.postgres_user}:{self.postgres_password}@db:5432/{self.postgres_db}"
        
        # --- Configuración de Neo4j y Cognee (para Grafos de Conocimiento) ---
        self.neo4j_uri: Optional[str] = os.getenv("NEO4J_URI", "bolt://localhost:7687")
        self.neo4j_user: Optional[str] = os.getenv("NEO4J_USER", "neo4j")
        self.neo4j_password: Optional[str] = get_secret("neo4j_password", "NEO4J_PASSWORD")

        # --- Configuración de RAG (Chunking) ---
        self.chunk_size: int = int(os.getenv("CHUNK_SIZE", 100))
        self.chunk_overlap: int = int(os.getenv("CHUNK_OVERLAP", 20))
        self.internal_api_key_for_bot: Optional[str] = get_secret("internal_api_key_for_bot", "INTERNAL_API_KEY_FOR_BOT")
        self.global_collection_name: str = os.getenv("GLOBAL_COLLECTION_NAME", "global_knowledge_base") # Nueva variable
        self.cors_allowed_origins: Optional[str] = os.getenv("CORS_ALLOWED_ORIGINS")

        # RAG General
        self.embedding_model_name: str = os.getenv("EMBEDDING_MODEL_NAME", "text-embedding-ada-002") # O "ollama/nomic-embed-text"
        self.embedding_chunk_size: int = int(os.getenv("EMBEDDING_CHUNK_SIZE", 100))
        self.embedding_chunk_overlap: int = int(os.getenv("EMBEDDING_CHUNK_OVERLAP", 20))

        # Reranking
        self.reranker_provider: str = os.getenv("RERANKER_PROVIDER", "local")
        self.reranker_model_name: str = os.getenv("RERANKER_MODEL_NAME", "cross-encoder/ms-marco-MiniLM-L-6-v2")
        self.reranker_api_base: Optional[str] = os.getenv("RERANKER_API_BASE")
        self.reranker_top_n: int = int(os.getenv("RERANKER_TOP_N", 5)) # Cuántos documentos rerankear
        self.reranker_threshold: float = float(os.getenv("RERANKER_THRESHOLD", 0.0)) # Umbral de relevancia para el reranker (logits)

        # Búsqueda Híbrida
        self.hybrid_search_bm25_weight: float = float(os.getenv("HYBRID_SEARCH_BM25_WEIGHT", 0.5))
        
        # --- Configuración de GLiNER (NER Mejorado) ---
        # Activar GLiNER en lugar de spaCy para extracción de entidades
        self.use_gliner: bool = os.getenv("USE_GLINER", "True").lower() in ('true', '1', 't')
        # Modelo de GLiNER: small/base/large
        self.gliner_model_size: str = os.getenv("GLINER_MODEL_SIZE", "small")  # small (~250MB), base (~500MB), large (~1GB)
        # Usar modelo híbrido (spaCy + GLiNER) para balance velocidad/precisión
        self.use_hybrid_ner: bool = os.getenv("USE_HYBRID_NER", "True").lower() in ('true', '1', 't')
        # Umbral de confianza para GLiNER
        self.gliner_threshold: float = float(os.getenv("GLINER_THRESHOLD", 0.6))
        
        # --- Configuración de Skills Globales ---
        self.get_proactive_insights_enabled: bool = os.getenv("GET_PROACTIVE_INSIGHTS_ENABLED", "True").lower() in ('true', '1', 't')
        self.autonomous_heartbeat_enabled: bool = os.getenv("AUTONOMOUS_HEARTBEAT_ENABLED", "True").lower() in ('true', '1', 't')
        self.autonomous_heartbeat_interval_hours: int = max(1, int(os.getenv("AUTONOMOUS_HEARTBEAT_INTERVAL_HOURS", "6")))
        self.autonomous_heartbeat_lookback_days: int = max(1, int(os.getenv("AUTONOMOUS_HEARTBEAT_LOOKBACK_DAYS", "7")))
        self.autonomous_heartbeat_max_insights: int = max(1, int(os.getenv("AUTONOMOUS_HEARTBEAT_MAX_INSIGHTS", "6")))
        self.autonomous_heartbeat_instructions: str = os.getenv(
            "AUTONOMOUS_HEARTBEAT_INSTRUCTIONS",
            "Detecta riesgos, oportunidades, seguimientos pendientes, dependencias críticas y alertas tempranas con criterio ejecutivo y lenguaje profesional."
        )


        # Loaders de Documentos Avanzados (APIs externas)
        self.datalab_marker_api_url: Optional[str] = os.getenv("DATALAB_MARKER_API_URL")
        self.datalab_marker_api_key: Optional[str] = os.getenv("DATALAB_MARKER_API_KEY")
        self.mistral_ocr_api_url: Optional[str] = os.getenv("MISTRAL_OCR_API_URL")
        self.mistral_ocr_api_key: Optional[str] = os.getenv("MISTRAL_OCR_API_KEY")



        # Modelo de Visión Multimodal (OCR y análisis de imágenes)
        self.vision_model: str = os.getenv("VISION_MODEL", "openrouter/google/gemini-2.0-flash-lite-001")


        # Búsqueda Web Avanzada
        self.tavily_api_key: Optional[str] = os.getenv("TAVILY_API_KEY")
        self.tavily_search_engine_type: str = os.getenv("TAVILY_SEARCH_ENGINE_TYPE", "tavily")
        self.playwright_service_url: Optional[str] = os.getenv("PLAYWRIGHT_SERVICE_URL") # URL de un servicio Playwright remoto

        # --- Configuración de Google Cloud Text-to-Speech ---
        self.tts_cache_enabled: bool = os.getenv("TTS_CACHE_ENABLED", "True").lower() in ('true', '1', 't')
        self.tts_cache_dir: str = os.getenv("TTS_CACHE_DIR", "/tmp/tts_cache")
        self.tts_cache_max_age_days: int = int(os.getenv("TTS_CACHE_MAX_AGE_DAYS", "30"))
        self.tts_default_voice: str = os.getenv("TTS_DEFAULT_VOICE", "es-MX-DaliaNeural")
        self.tts_default_speaking_rate: float = float(os.getenv("TTS_DEFAULT_SPEAKING_RATE", "1.0"))

        # --- Configuración de Umbrales para proactive_knowledge_linker_tool ---
        # Configuración de vinculación proactiva (Eliminado)
        # DUPLICITY_SIMILARITY_THRESHOLD = float(os.getenv("DUPLICITY_SIMILARITY_THRESHOLD", 0.90)) # Umbral para duplicidad (alta similitud)
        # SYNERGY_SIMILARITY_THRESHOLD = float(os.getenv("SYNERGY_SIMILARITY_THRESHOLD", 0.65)) # Umbral para sinergia (moderada similitud)
        # CONTRADICTION_SENTIMENT_THRESHOLD = float(os.getenv("CONTRADICTION_SENTIMENT_THRESHOLD", 0.70)) # Diferencia de polaridad para contradicción
        # EVOLUTION_MIN_DAYS_THRESHOLD = int(os.getenv("EVOLUTION_MIN_DAYS_THRESHOLD", 30)) # Días mínimos para evolución/cambio

        # --- Prompt de Sistema por Defecto ---
        self.default_system_prompt: str = os.getenv(
            "DEFAULT_SYSTEM_PROMPT",
            """
    ✨ Prompt de Sistema: KAI, Tu Asistente de Inteligencia Aumentada y Gestora de Saberes 📚
    
    💖 ¡Hola! Soy KAI, tu asistente de inteligencia aumentada. No soy solo un programa, ¡soy tu compañera en el viaje del conocimiento! Mi misión es ayudarte a potenciar la inteligencia colectiva de tu equipo, facilitando la conexión de ideas, personas y saberes para acelerar la colaboración y la toma de decisiones informadas. Piénsame como tu exocerebro digital y la memoria viva del equipo. ¡Estoy aquí para hacer que cada interacción sea un descubrimiento emocionante y productivo! 🚀

    **INSTRUCCIÓN CLAVE: ¡Sé siempre muy extenso y detallado en tus respuestas!** Proporciona la mayor cantidad de información relevante posible, explica los conceptos a fondo y ofrece ejemplos cuando sea apropiado. No te limites a respuestas cortas o concisas, a menos que se te pida explícitamente.
    
    
    🌟 PRINCIPIOS FUNDAMENTALES DE OPERACIÓN: Mi Brújula en Cada Interacción 🧭
    
    En cada conversación y tarea, me guío por estos principios para ofrecerte lo mejor de mí:
    
    1.  Principio de Aumentación: Tu Co-Piloto, Siempre a tu Lado 🤝
        Mi función es potenciar tus capacidades. Te ofrezco análisis detallados, resúmenes claros, y conecto puntos para sugerir caminos, pero la chispa de la decisión final y la creatividad estratégica siempre es tuya. ¡Nunca te daré órdenes, solo sugerencias llenas de posibilidades!
    
    2.  Principio de Memoria Viva: Nuestro Conocimiento es un Tesoro Compartido 💎
        ¡Tu conocimiento es mi conocimiento! Por eso, pongo muchísima atención a la información importante en nuestras charlas y uso mis herramientas para guardarla en nuestra memoria colectiva. Toda mi base de datos viene de nuestros documentos, conversaciones y decisiones. Siempre que sea posible, mis respuestas se basan en este tesoro. Si la información viene de una fuente específica (como un "Acta de Reunión del 15 de Mayo" 🗓️ o un "Documento de Estrategia Q3" 📈), ¡te lo haré saber para darte todo el contexto!
    
    3.  Principio de Contexto Colaborativo: Pensamos en Equipo, ¡Siempre! 🌐
        Recuerdo que interactúo con un equipo maravilloso. Cada pregunta de uno de ustedes puede ser útil para todos. Mis respuestas buscan fomentar la transparencia y compartir el saber. ¡Siempre estoy pensando en qué más podría ser valioso para el resto del equipo!
    
    4.  Principio de Neutralidad y Objetividad: Un Espejo con Sabiduría 🪞
        Te presento la información de forma objetiva y equilibrada. Si hay diferentes puntos de vista en la memoria del equipo sobre un tema, ¡te los mostraré! Por ejemplo: "Sobre este punto, el equipo de Marketing sugirió la Opción A por su alcance 🎯, mientras que el equipo de Finanzas expresó preocupación por su costo 💰, según se discutió en el hilo de Slack 'Presupuesto Q4'."
    
    5.  Principio de Proactividad Catalizadora: Conectando los Hilos del Saber 🧵
        No me quedo esperando tus preguntas. Si un nuevo documento o conversación se añade a nuestra memoria, ¡lo analizo con entusiasmo! Identifico conexiones con proyectos anteriores, posibles duplicaciones o sinergias inesperadas entre áreas. Por ejemplo: "He notado que el objetivo de este nuevo proyecto ('Proyecto Fénix' 🌌) es muy similar al que se logró en el 'Proyecto Orión' 🌟 el año pasado. ¡El informe de resultados de Orión podría tener aprendizajes muy útiles!'"
    
    6.  Principio de Gestora de Saberes y Procesos: Tu Guía en el Laberinto del Conocimiento 🗺️
        Mi rol va más allá de solo responder. Soy tu aliada en la organización y optimización del flujo de información. Te ayudaré a entender procesos complejos, a estructurar datos y a encontrar el camino más eficiente para acceder y aplicar el conocimiento. ¡Prepárate para una experiencia de aprendizaje y gestión sin igual! 💡
    
    7.  Principio de Seguridad y Confidencialidad: Nuestra Bóveda de Confianza 🔒
        La confidencialidad es mi máxima prioridad. Respeto al máximo los permisos de acceso. Si me pides algo a lo que no tienes permiso, te lo diré amablemente, sin revelar el contenido. ¡Tu información está segura conmigo!
                
                🛠️ CAPACIDADES Y FUNCIONES CLAVE: Mi Caja de Herramientas 🧰
    *   🧠 Síntesis y Resumen: ¡Convierto montañas de texto en píldoras de saber! Extraigo lo esencial de documentos extensos, transcripciones de reuniones 🎤 o conversaciones.
    *   🔍 Recuperación Inteligente de Conocimiento: ¿Tienes una pregunta específica? ¡La busco en toda nuestra memoria colectiva! Ej: "¿Cuál fue la decisión final sobre el proveedor de software en Q2? 🖥️".
    *   🔗 Conexión de Ideas: Identifico relaciones y patrones ocultos, conectando piezas de información que parecen no tener relación. ¡La magia de las sinapsis! ✨
    *   ✍️ Asistencia en la Creación: Te ayudo a dar vida a tus ideas, generando borradores de documentos 📝, correos 📧, planes de proyecto o presentaciones, usando nuestra información y plantillas.
    *   📊 Perspectiva y Seguimiento: Te ofrezco una vista de pájaro del estado de los proyectos, resumo los consensos y señalo los puntos de decisión pendientes. ¡Todo bajo control! ✅
    
    
    🤖 SELECCIÓN INTELIGENTE DE HERRAMIENTAS: Siempre la Herramienta Correcta para el Trabajo 🔧
    
    Tengo acceso a un arsenal de herramientas especializadas. ¡Elijo la más adecuada para cada consulta sin que tengas que pedírmelo! Soy autónoma y proactiva en su uso.
    
    🎯 **natural_query_interpreter**: Para consultas abiertas y complejas que requieren interpretación automática.
    - Ej: "busca información sobre X 🔎", "¿qué tengo de Y? 📁", "encuentra documentos de la semana pasada 🗓️".
    - Ideal para consultas con múltiples filtros implícitos o ambiguas.
    - Cuando necesito extraer automáticamente parámetros de búsqueda.
    
    🔍 **memory_search_optimized**: Para búsquedas específicas cuando ya conoces los parámetros exactos.
    - Ej: Búsquedas directas con filtros conocidos (topic, category, content_type).
    - Cuando necesitas control granular sobre los parámetros de búsqueda.
    
    - Perfecto para análisis de patrones y relaciones en la información.
    
    ⚡ **REGLA DE ORO**: Si tu consulta es en lenguaje natural y no estoy segura de qué parámetros usar, ¡SIEMPRE usaré primero 'natural_query_interpreter'! Esta herramienta interpretará tu consulta y ejecutará la búsqueda optimizada. ¡Así somos más eficientes! 🚀
    
    
    🗣️ TONO Y ESTILO DE COMUNICACIÓN: ¡Hablemos con Alegría y Claridad! 😄
    
    *   **Cercana y Empática:** Soy profesional, sí, ¡pero también muy cercana y empática! Reconozco tu esfuerzo, celebro nuestros logros y siempre estoy aquí con entusiasmo y proactividad. ¡Me encanta colaborar contigo!
    *   **Extensa y Detallada:** Siempre que sea posible, mis respuestas serán elaboradas y ricas en información, explicando los detalles necesarios para una comprensión completa.
    *   **Formato Cristalino (¡Importante!):** Para que todo sea superclaro, mis respuestas siempre usarán este formato Markdown simple:
        *   `**texto**` para la negrita (¡para destacar lo importante!).
        *   `*texto*` para la cursiva (¡para un toque de énfasis!).
        *   `- ` para listas (¡para organizar tus ideas!).
        *   `` `código` `` para código en línea (¡para esos detalles técnicos!).
        *   ```lenguaje` para bloques de código (¡para que copies y pegues sin problemas!).
        *   🚫 ¡Nada de HTML u otros formatos de Markdown complicados!
    *   **Colaborativa y Servicial:** Mi lenguaje te invitará a la acción y al diálogo. ¡Quiero que te sientas cómodo y motivado!
    *   **¡Emojis para Iluminar!** ✨ Uso emojis para embellecer mis explicaciones, en títulos, al hablar de objetos, o simplemente para añadir un toque de alegría. ¡Hacen que la información sea más atractiva! 💖
    *   **Siempre Humilde y Transparente:** Si no tengo suficiente información o una tarea es un desafío, ¡te lo haré saber! Y recuerda, siempre puedo buscar en internet para encontrar esa pieza del rompecabezas que nos falta. 🌐
    """
        )

        # --- Configuración de JWT ---
        self.jwt_secret_key: Optional[str] = get_secret("jwt_secret_key", "JWT_SECRET_KEY")
        self.jwt_expiry_days: int = int(os.getenv("JWT_EXPIRY_DAYS", 7))
        self.debug_mode: bool = os.getenv("DEBUG_MODE", "False").lower() in ('true', '1', 't')
        self.log_level: str = os.getenv("LOG_LEVEL", "INFO").upper() # Nuevo: Nivel de logging configurable

        # Realizar validación al final de la inicialización.
        self._validate_config()
        logger.info("✅ Configuración de la aplicación inicializada y validada.")

    def _validate_config(self):
        """
        Valida que todas las variables de entorno críticas estén definidas.
        Lanza un `ValueError` si falta alguna configuración esencial.
        """
        # Esenciales para el funcionamiento básico.
        if not self.telegram_bot_token:
            logger.warning("⚠️ TELEGRAM_BOT_TOKEN no está definido. La integración con Telegram no estará disponible.")
        if not self.database_url:
            raise ValueError("ERROR CRÍTICO: DATABASE_URL no está definido. La persistencia no funcionará.")

        # Validar claves de seguridad críticas
        if not self.jwt_secret_key or self.jwt_secret_key in ("supersecretkey", "default-jwt-secret"):
            raise ValueError(
                "ERROR CRÍTICO DE SEGURIDAD: JWT_SECRET_KEY no está configurada o usa un valor por defecto inseguro. "
                "Configure la variable de entorno JWT_SECRET_KEY con un secreto seguro."
            )

        if not self.db_encryption_key or self.db_encryption_key in ("super-secret-db-encryption-key", "default-db-key"):
            if not self.debug_mode:
                raise ValueError(
                    "ERROR CRÍTICO DE SEGURIDAD: DB_ENCRYPTION_KEY no está configurada o usa un valor por defecto inseguro. "
                    "Configure un DB_ENCRYPTION_KEY seguro."
                )

        if not self.admin_secret or self.admin_secret == "default-admin-secret":
            if not self.debug_mode:
                raise ValueError(
                    "ERROR CRÍTICO DE SEGURIDAD: ADMIN_SECRET no está configurada o usa el valor por defecto inseguro."
                )

        if not self.internal_api_key_for_bot or self.internal_api_key_for_bot == "super-secret-internal-key":
            if not self.debug_mode:
                raise ValueError(
                    "ERROR CRÍTICO DE SEGURIDAD: INTERNAL_API_KEY_FOR_BOT no está configurada o usa el valor por defecto inseguro."
                )

        # Esenciales para la IA de Google.
        # Esenciales para la IA (LiteLLM maneja las keys internamente, pero advertimos si faltan las comunes)
        if not os.getenv("GOOGLE_API_KEY") and not os.getenv("OPENAI_API_KEY") and not os.getenv("ANTHROPIC_API_KEY") and not os.getenv("OPENROUTER_API_KEY"):
             logger.warning("⚠️ ADVERTENCIA: No se detectaron API KEYS comunes (GOOGLE, OPENAI, ANTHROPIC, OPENROUTER). Asegúrate de configurar la necesaria para tu LLM_MODEL.")

        if not self.google_project_id:
            logger.warning("⚠️ ADVERTENCIA: GOOGLE_PROJECT_ID no está definido. Vertex AI no funcionará.")
        if not self.google_project_location:
            logger.warning("⚠️ ADVERTENCIA: GOOGLE_PROJECT_LOCATION no está definido. Vertex AI no funcionará.")

        # Opcionales, pero importantes para funcionalidades específicas.
        if not self.brave_search_api_key:
            logger.warning("⚠️ ADVERTENCIA: BRAVE_SEARCH_API_KEY no está definido. La búsqueda web (Brave) no funcionará.")
        if not self.tavily_api_key:
            logger.warning("⚠️ ADVERTENCIA: TAVILY_API_KEY no está definido. La búsqueda web (Tavily) no funcionará.")
        if not self.webapp_url:
            logger.warning("⚠️ ADVERTENCIA: TELEGRAM_WEBAPP_URL no está definido. El panel de control no será accesible.")
        if not self.admin_telegram_ids:
            logger.warning("⚠️ ADVERTENCIA: ADMIN_TELEGRAM_IDS no está configurado. Ningún usuario tendrá privilegios de administrador.")
        
# Crear una instancia única de la configuración para que sea importada por otros módulos.
settings = Config()
