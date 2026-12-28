# core/agent.py

"""
Motor Agéntico Nativo Asíncrono de Ultra-Baja Latencia (KAI Fast Agent).

Diseñado para máxima agilidad y velocidad de ejecución de herramientas:
1. Mantiene íntegras todas las capas de memoria:
   - Capa 1: Perfil de usuario e instrucciones personalizadas (User Profile).
   - Capa 2: Historial conversacional y memoria de trabajo inmediata (Working Memory).
   - Capa 3: Memoria semántica episódica y RAG vectorial (Vector DB / pgvector).
   - Capa 4: Grafo de conocimiento y contexto activo estructurado (Knowledge Graph / Neo4j).
   - Capa 5: Memoria procedimental y skills dinámicas (Procedural Skills / SKILL.md).
2. Ejecución de herramientas de alta velocidad:
   - Indexación O(1) directa de herramientas (sin búsquedas lineales).
   - Caché de esquemas OpenAI para evitar overhead de reflexión pydantic repetitiva.
   - Parser de argumentos JSON de una sola pasada (evita re-parseos por token en streaming).
   - Notificaciones WebSocket asíncronas sin bloqueo del pipeline de herramientas.
   - Ejecución concurrente masiva con semáforo configurable.
3. Compatibilidad total 100% hacia atrás con api/chat.py y resto del ecosistema KAI.
"""

import asyncio
import json
import logging
import os
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple, TypedDict, Union

from langchain_community.chat_message_histories import PostgresChatMessageHistory
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool
from sqlalchemy import select, update

# --- LiteLLM Optimization ---
try:
    import litellm

    litellm.set_verbose = False
    litellm.suppress_debug_info = True
    logging.getLogger("litellm").setLevel(logging.WARNING)
except ImportError:
    pass

# --- Módulos del Proyecto ---
from core.citation_models import (
    Source,
    SourceType,
    ToolOutputWithSources,
    create_onlyoffice_source,
    format_context_with_sources,
    remap_citation_labels_in_text,
)
from core.config import settings
from core.context_compactor import (
    TurnBudgetTracker,
    compact_turn_messages,
    estimate_messages_tokens,
)
from core.database import Account, ChatThread, CustomHeartbeat, SessionLocal, Workspace
from core.enhanced_memory_manager import EnhancedMemoryManager
from core.llm_manager import (
    current_active_account_id,
    get_configured_fallback_llm,
    get_fast_llm,
    get_llm_for_user,
    get_main_llm,
    reset_active_workspace_id,
    set_active_account_id,
    set_active_workspace_id,
)
from core.memory_manager import (
    add_memory_to_vector_db,
    get_document_chunks,
    get_relevant_memories,
    get_user_profile,
)
from core.prompt_manager import PromptManager
from core.prompts import SUMMARIZATION_PROMPT, THREAD_TITLE_PROMPT
from core.tools import get_all_langchain_tools
from core.utils.tool_utils import get_tool_by_name
from core.websocket_manager import (
    send_personal_message,
    partial_task_messages,
    partial_task_reasoning,
    partial_task_tools,
    track_partial_chunk,
)
from knowledge_graph.graph_database import GraphDB
from utils.db_session import DBSession
from utils.postgres_chat_history import (
    close_postgres_chat_message_history,
    get_postgres_history_connection_url,
)

logger = logging.getLogger(__name__)

# ==============================================================================
# CONCURRENCIA Y OPTIMIZACIONES GLOBALES
# ==============================================================================

THREAD_TITLE_UPDATE_SEMAPHORE = asyncio.Semaphore(
    getattr(settings, "thread_title_update_concurrency", 3)
)

MAX_PARALLEL_TOOLS = getattr(settings, "max_parallel_tools", 10)
_TOOL_EXECUTION_SEMAPHORE = asyncio.Semaphore(MAX_PARALLEL_TOOLS)

# Red de seguridad global: ninguna ejecución de herramienta puede colgarse para
# siempre. Sin esto, una herramienta MCP que no responde deja el turno (y el
# spinner "cargando herramienta" en la UI) bloqueados indefinidamente.
TOOL_EXECUTION_TIMEOUT = float(getattr(settings, "tool_execution_timeout", 180))

_graph_db_instance: Optional[GraphDB] = None
_enhanced_memory_manager_instance: Optional[EnhancedMemoryManager] = None
_TOOL_SCHEMA_CACHE: Dict[str, Dict[str, Any]] = {}

# Tiempo máximo para la recuperación automática de contexto del grafo.
# Se ejecuta en paralelo con RAG y herramientas para no bloquear el turno.
GRAPH_CONTEXT_TIMEOUT = float(getattr(settings, "graph_context_timeout", 20))

# Palabras clave que activan la indagación automática en el grafo de conocimiento.
# Restaurado del antiguo unified_context_node para volver a inyectar graph_context
# y graph_sources según la consulta del usuario.
_GRAPH_REASONING_KEYWORDS = (
    "relacion",
    "relación",
    "conexion",
    "conexión",
    "conecta",
    "vinculo",
    "vínculo",
    "grafo",
    "mapa",
    "estructura",
    "depende",
    "impacta",
    "quien",
    "quién",
    "historia",
    "contexto",
    "analiza",
    "analisis",
    "análisis",
    "profundo",
    "explic",
    "resum",
    "proyecto",
    "arquitectura",
    "base de datos",
    "sistema",
    "codigo",
    "código",
)


def should_use_graph_context(user_message: str) -> bool:
    """Decide heurísticamente si la consulta amerita razonamiento sobre el grafo."""
    if not user_message:
        return False
    text = user_message.strip()
    if len(text) < 5:
        return False
    lower = text.lower()
    if any(keyword in lower for keyword in _GRAPH_REASONING_KEYWORDS):
        return True
    return len(text.split()) > 6


def _default_graph_dataset(datasets_list: List[str]) -> List[str]:
    """Fallback de dataset cuando el router no selecciona ninguno válido."""
    agent_memory_dataset = "Agent Memories"
    if agent_memory_dataset in datasets_list:
        return [agent_memory_dataset]
    return datasets_list[:1]


async def _select_graph_target_datasets(
    graph_db: GraphDB,
    account_id: Optional[str],
    workspace_id: Optional[str],
    user_message: str,
) -> List[str]:
    """
    Router de datasets del grafo. Usa el LLM rápido para elegir qué datasets
    (memorias del agente vs. conocimiento de documentos) son relevantes para la consulta.
    """
    agent_memory_dataset = "Agent Memories"
    try:
        datasets_info = await graph_db.get_available_datasets(
            account_id, workspace_id=workspace_id
        )
    except Exception as e:
        logger.warning(f"⚠️ No se pudieron obtener datasets del grafo: {e}")
        return [agent_memory_dataset]

    datasets_list = [
        str(d.get("name"))
        for d in (datasets_info or [])
        if isinstance(d, dict) and d.get("name")
    ]
    if not datasets_list:
        return [agent_memory_dataset]
    if len(datasets_list) == 1:
        return datasets_list

    llm = None
    try:
        if account_id:
            llm = await get_llm_for_user(account_id, purpose="fast")
        if not llm:
            llm = get_fast_llm() or get_main_llm()
    except Exception as e:
        logger.warning(f"⚠️ No se pudo obtener LLM rápido para router de grafo: {e}")

    if not llm:
        return _default_graph_dataset(datasets_list)

    prompt = f"""
Analiza la siguiente pregunta del usuario y decide qué datasets del grafo de conocimiento son relevantes para responder con precisión.

**Datasets Disponibles**:
{json.dumps(datasets_list, indent=2)}

**Pregunta del Usuario**: "{user_message}"

**Instrucciones de Clasificación**:
1.  **{agent_memory_dataset}**: Selecciona este dataset si la pregunta es sobre el usuario, sus gustos, su historia personal, sus tareas, sus contactos o cualquier cosa que el asistente deba "recordar" sobre él.
2.  **Datasets de Conocimiento**: Selecciona los nombres de los datasets que correspondan a temas técnicos, documentos específicos o colecciones de información externa que el usuario haya cargado.

**Reglas**:
- Puedes seleccionar varios datasets.
- Si la pregunta es general o ambigua, incluye siempre `{agent_memory_dataset}`.
- Responde ÚNICAMENTE con una lista JSON de los nombres de los datasets relevantes.

**Respuesta (solo JSON)**:
"""
    try:
        response = await llm.ainvoke(prompt)
        content = extract_text_content(getattr(response, "content", response))
        from core.utils.llm_utils import safe_json_loads

        selected = safe_json_loads(content)
        if isinstance(selected, dict):
            selected = selected.get("datasets") or selected.get("target_datasets") or []
        target_datasets = [
            str(d) for d in (selected or []) if str(d) in datasets_list
        ]
        if not target_datasets:
            target_datasets = _default_graph_dataset(datasets_list)
        logger.info(
            f"🎯 Router de Grafo: Datasets seleccionados para indagación: {target_datasets}"
        )
        return target_datasets
    except Exception as e:
        logger.warning(f"⚠️ Error en router de datasets del grafo: {e}")
        return _default_graph_dataset(datasets_list)


async def retrieve_graph_context(
    user_message: str,
    account_id: Optional[str],
    workspace_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Recupera automáticamente contexto y fuentes del grafo de conocimiento para la
    consulta del usuario. Se ejecuta en paralelo con RAG y devuelve las claves
    graph_context / graph_sources / mermaid_diagram producidas por GraphReasoningNode.
    """
    if not should_use_graph_context(user_message):
        return {}

    try:
        graph_db, _ = await get_shared_graph_dependencies()
    except Exception as e:
        logger.warning(f"⚠️ No se pudieron inicializar dependencias del grafo: {e}")
        return {}

    if not graph_db:
        return {}

    try:
        from knowledge_graph.graph_reasoning_node import GraphReasoningNode

        target_datasets = await _select_graph_target_datasets(
            graph_db=graph_db,
            account_id=account_id,
            workspace_id=workspace_id,
            user_message=user_message,
        )
        reasoning_node = GraphReasoningNode(graph_db)
        synthetic_state = {
            "messages": [HumanMessage(content=user_message)],
            "account_id": account_id,
            "workspace_id": workspace_id,
            "target_datasets": target_datasets,
        }
        graph_output = await reasoning_node.ainvoke(
            synthetic_state, target_datasets=target_datasets
        )
        if not graph_output:
            return {}
        logger.info(
            "🕸️ Contexto de grafo recuperado automáticamente: "
            f"{len(graph_output.get('graph_sources') or [])} fuentes"
        )
        return graph_output
    except Exception as e:
        logger.warning(f"⚠️ Error recuperando contexto automático del grafo: {e}")
        return {}


async def get_shared_graph_dependencies() -> Tuple[Optional[GraphDB], Optional[EnhancedMemoryManager]]:
    """
    Retorna instancias compartidas de GraphDB y EnhancedMemoryManager.
    """
    global _graph_db_instance, _enhanced_memory_manager_instance

    if _graph_db_instance and _enhanced_memory_manager_instance:
        return _graph_db_instance, _enhanced_memory_manager_instance

    try:
        if settings.neo4j_uri and settings.neo4j_user and settings.neo4j_password:
            if not _graph_db_instance:
                _graph_db_instance = GraphDB(
                    uri=str(settings.neo4j_uri),
                    user=str(settings.neo4j_user),
                    password=str(settings.neo4j_password),
                )
                _graph_db_instance.connect()
                logger.info("✅ Shared GraphDB instance created and connected.")

            if not _enhanced_memory_manager_instance:
                _enhanced_memory_manager_instance = EnhancedMemoryManager(
                    graph_db=_graph_db_instance
                )
                logger.info("✅ Shared EnhancedMemoryManager instance created.")

            return _graph_db_instance, _enhanced_memory_manager_instance
        else:
            logger.warning(
                "⚠️ Missing Neo4j credentials, graph-based memory will not be available."
            )
            return None, None
    except Exception as e:
        logger.error(
            f"❌ Error initializing shared graph dependencies: {e}", exc_info=True
        )
        return None, None


# ==============================================================================
# CAPA DE MEMORIA PROCEDIMENTAL (SKILLS)
# ==============================================================================


async def fetch_relevant_procedural_skills(
    user_message: str,
    account_id: Optional[str] = None,
    workspace_name: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Recupera las skills procedimentales relevantes para la consulta del usuario,
    combinando etiquetas explícitas con el símbolo '/' y búsqueda semántica en SKILL.md.
    """
    relevant_skills: List[Dict[str, Any]] = []
    seen_ids = set()

    if not user_message or not user_message.strip():
        return relevant_skills

    try:
        from core.skill_manager import get_skill_manager

        skill_mgr = get_skill_manager()

        # 1. Emparejamiento por tags explícitos (/code-review, etc.)
        tagged_matches = re.findall(r"(?:^|\s)/([a-zA-Z0-9_\-]+)", user_message)
        if tagged_matches:
            all_mds = await skill_mgr._load_skill_markdowns(account_id, workspace_name)
            id_to_skill = {}
            for s in all_mds:
                s_id = s.get("id", "")
                s_name = s.get("name", "")
                id_to_skill[s_id.lower()] = s
                id_to_skill[s_name.lower()] = s
                id_to_skill[s_id.replace("_skill", "").replace("-skill", "").lower()] = s

            for tag in tagged_matches:
                tag_clean = tag.lower().strip()
                if tag_clean in id_to_skill:
                    s = id_to_skill[tag_clean]
                    if s.get("id") not in seen_ids:
                        seen_ids.add(s.get("id"))
                        relevant_skills.append({**s, "match_source": "explicit_tag"})

        # 2. Búsqueda semántica
        if len(user_message.strip()) > 3:
            max_semantic = getattr(settings, "skill_prompt_max_semantic_skills", 3)
            semantic_results = await skill_mgr.search_skills_semantic(
                query=user_message,
                top_k=max_semantic,
                account_id=account_id,
                workspace_name=workspace_name,
            )
            for res in semantic_results:
                r_id = res.get("id")
                if r_id and r_id not in seen_ids:
                    seen_ids.add(r_id)
                    relevant_skills.append({**res, "match_source": "semantic"})

        # 3. Emparejamiento directo por palabras clave académicas críticas
        academic_kws = ["cita", "citas", "citar", "bibliograf", "referencia", "paper", "tesina", "coautor", "fuente"]
        if any(kw in user_message.lower() for kw in academic_kws):
            if "academic_research_skill" not in seen_ids and "academic-citation-rigor" not in seen_ids:
                all_mds = await skill_mgr._load_skill_markdowns(account_id, workspace_name)
                for s in all_mds:
                    sid = (s.get("id") or "").lower()
                    sname = (s.get("name") or "").lower()
                    if "academic" in sid or "academic" in sname or "citation" in sid or "citation" in sname:
                        if s.get("id") not in seen_ids:
                            seen_ids.add(s.get("id"))
                            relevant_skills.append({**s, "match_source": "critical_keyword"})
                            break
    except Exception as e:
        logger.warning(f"Error recuperando procedural skills: {e}")

    return relevant_skills


# ==============================================================================
# UTILIDADES DE TEXTO Y CONTENIDO
# ==============================================================================


def is_multimodal_model(model_name: Optional[str]) -> bool:
    """
    Determina si un modelo soporta visión multimodal según su nombre.
    """
    if not model_name:
        return False
    indicators = [
        "gemini", "gpt-4o", "gpt-4-turbo", "gpt-4-vision", "gpt-4.5", "o1", "o3",
        "claude-3", "claude-3-5", "claude-3-7", "claude-4", "vision", "pixtral",
        "llava", "bakllava", "nova-canvas", "nova-pro", "nova-lite", "qwen-vl",
        "qwen2.5-vl", "-vl", "deepseek-vl", "step-", "glm-4v", "phi-3-vision",
        "internvl"
    ]
    name_lower = model_name.lower()
    return any(ind in name_lower for ind in indicators)


def normalize_image_url(url_or_base64: Optional[str]) -> str:
    """
    Normaliza URLs de imagen y datos Base64 asegurando el esquema data: URI.
    """
    if not url_or_base64:
        return ""
    url_str = str(url_or_base64).strip()
    if not url_str or url_str.startswith(("http://", "https://", "data:")):
        return url_str

    if url_str.startswith("iVBORw0KGgo"):
        mime = "image/png"
    elif url_str.startswith("/9j/"):
        mime = "image/jpeg"
    elif url_str.startswith("R0lGOD"):
        mime = "image/gif"
    elif url_str.startswith("UklGR"):
        mime = "image/webp"
    else:
        mime = "image/jpeg"
    return f"data:{mime};base64,{url_str}"


def sanitize_json_content(content: Any) -> Any:
    """
    Sanitiza el contenido para eliminar caracteres Unicode inválidos para PostgreSQL.
    """
    if isinstance(content, str):
        return "".join(c for c in content if ord(c) >= 32 or c in "\t\n\r")
    elif isinstance(content, dict):
        return {k: sanitize_json_content(v) for k, v in content.items()}
    elif isinstance(content, list):
        return [sanitize_json_content(item) for item in content]
    return content


def extract_text_content(content: Any) -> str:
    """
    Extrae texto plano de strings o listas multimodales estructuradas.
    """
    if isinstance(content, str):
        return content
    elif isinstance(content, list):
        text_parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") in {"text", "input_text"}:
                text_parts.append(item.get("text", ""))
            elif isinstance(item, str):
                text_parts.append(item)
        return "\n".join(text_parts).strip()
    return str(content) if content is not None else ""


def get_source_identifier(s: Union[Source, Dict[str, Any]]) -> str:
    """
    Genera una clave de identidad única para una fuente para evitar duplicados.
    """
    if hasattr(s, "model_dump"):
        s_dict = s.model_dump()
    elif hasattr(s, "dict"):
        s_dict = s.dict()
    elif isinstance(s, dict):
        s_dict = s
    else:
        return str(s)
    s_type = str(s_dict.get("type", "web"))
    s_url = str(s_dict.get("url") or s_dict.get("id") or "")
    s_title = str(s_dict.get("title") or "").strip().lower()
    s_snippet = str(s_dict.get("snippet") or "")[:80]
    return f"{s_type}::{s_url}::{s_title}::{s_snippet}"


def should_stop_retrying_tool(
    tool_name: str, tool_error_counts: Dict[str, int], max_retries: int = 3
) -> Tuple[bool, str]:
    """
    Verifica si una herramienta ha fallado demasiadas veces consecutivas.
    """
    count = tool_error_counts.get(tool_name, 0)
    if count >= max_retries:
        return True, f"La herramienta '{tool_name}' falló {count} veces consecutivas. Deteniendo reintentos."
    return False, ""


# ==============================================================================
# DEFINICIÓN DE ESTADO (COMPATIBILIDAD CON API/CHAT.PY)
# ==============================================================================


class AgentState(TypedDict, total=False):
    """
    Estructura del estado del agente compatible con el frontend y api/chat.py.
    """
    messages: List[BaseMessage]
    account_id: str
    telegram_id: Optional[int]
    workspace_id: Optional[str]
    rag_context: Optional[List[Dict[str, Any]]]
    sources: List[Dict[str, Any]]
    task_id: Optional[str]
    thread_id: Optional[str]
    tool_error_counts: Optional[Dict[str, int]]
    graph_db: Optional[GraphDB]
    enhanced_memory_manager: Optional[EnhancedMemoryManager]
    graph_context: Optional[str]
    graph_sources: Optional[List[Dict[str, Any]]]
    mermaid_diagram: Optional[str]
    turn_count: int
    context: Optional[Dict[str, Any]]
    target_datasets: Optional[List[str]]
    loop_count: int


# ==============================================================================
# GESTIÓN DE HILOS, TÍTULOS Y RESÚMENES
# ==============================================================================


async def _load_thread_history_messages(thread_id: str) -> Optional[list]:
    connection_url = get_postgres_history_connection_url(
        settings.database_url or os.getenv("DATABASE_URL")
    )
    if not connection_url:
        return None

    for attempt in range(3):
        history = None
        try:
            history = PostgresChatMessageHistory(
                connection_string=connection_url,
                session_id=thread_id,
                table_name="langchain_chat_history",
            )
            return await history.aget_messages()
        except Exception:
            if attempt == 2:
                return None
            await asyncio.sleep(attempt + 1)
        finally:
            close_postgres_chat_message_history(history, logger=logger)
    return None


async def update_thread_title_if_needed(thread_id: str, messages: list):
    """
    Genera o actualiza el título del hilo si alcanza los umbrales de mensajes.
    """
    if not messages:
        return

    account_id = None
    current_title = None
    async with DBSession(SessionLocal) as db:
        thread = await db.get(ChatThread, uuid.UUID(thread_id))
        if thread:
            current_title = thread.title
            account_id = str(thread.account_id)

    need_update = (current_title == "Nuevo Chat" and len(messages) >= 5) or (
        current_title != "Nuevo Chat" and len(messages) >= 20 and len(messages) % 20 == 0
    )
    if not need_update:
        return

    await _generate_and_save_thread_title(thread_id, messages, account_id)


async def force_update_thread_title(thread_id: str):
    """
    Fuerza la actualización del título de un hilo de chat.
    """
    async with DBSession(SessionLocal) as db:
        thread = await db.get(ChatThread, uuid.UUID(thread_id))
        if not thread:
            return
        account_id = str(thread.account_id)

    messages = await _load_thread_history_messages(thread_id)
    if messages:
        await _generate_and_save_thread_title(thread_id, messages, account_id)


async def _generate_and_save_thread_title(thread_id: str, messages: list, account_id: Optional[str]):
    conversation_text = "\n".join(
        [
            extract_text_content(m.content) if hasattr(m, "content") else str(m)
            for m in messages[-20:]
        ]
    )
    prompt = THREAD_TITLE_PROMPT.format(conversation_text=conversation_text)
    llm = (
        await get_llm_for_user(account_id, purpose="fast")
        if account_id
        else (get_fast_llm() or get_main_llm())
    )
    if not llm:
        return

    try:
        response = await llm.ainvoke(prompt)
        new_title = (
            str(response.content).strip()
            if hasattr(response, "content")
            else str(response).strip()
        ).strip('"\'')
        if len(new_title) > 100:
            new_title = new_title[:97] + "..."

        async with DBSession(SessionLocal) as db:
            await db.execute(
                update(ChatThread)
                .where(ChatThread.id == uuid.UUID(thread_id))
                .values(title=new_title)
            )
            await db.commit()

        if account_id:
            await send_personal_message(
                account_id,
                {
                    "type": "thread_title_updated",
                    "thread_id": thread_id,
                    "new_title": new_title,
                },
            )
    except Exception as e:
        logger.warning(f"Error actualizando título del hilo {thread_id}: {e}")


async def force_update_all_thread_titles(account_id: str):
    """
    Fuerza la actualización de títulos de todos los hilos de una cuenta.
    """
    async with DBSession(SessionLocal) as db:
        threads = (
            await db.execute(
                select(ChatThread).where(ChatThread.account_id == uuid.UUID(account_id))
            )
        ).scalars().all()

    async def _update_one(tid: str):
        async with THREAD_TITLE_UPDATE_SEMAPHORE:
            try:
                await force_update_thread_title(tid)
            except Exception:
                pass

    await asyncio.gather(*[_update_one(str(t.id)) for t in threads])


async def create_thread_for_account(account_id: str, title: str = "Nuevo Chat") -> str:
    async with DBSession(SessionLocal) as db:
        account = await db.get(Account, uuid.UUID(account_id))
        if not account:
            raise ValueError(f"No existe la cuenta {account_id}")
        new_thread = ChatThread(account_id=account.id, title=title)
        db.add(new_thread)
        await db.commit()
        await db.refresh(new_thread)
        return str(new_thread.id)


async def get_or_create_heartbeat_thread(account_id: str) -> str:
    account_uuid = uuid.UUID(account_id)
    async with DBSession(SessionLocal) as db:
        existing = (
            await db.execute(
                select(ChatThread)
                .where(
                    ChatThread.account_id == account_uuid,
                    ChatThread.platform == "heartbeat",
                )
                .order_by(ChatThread.created_at.asc())
                .limit(1)
            )
        ).scalars().first()
        if existing:
            return str(existing.id)

        new_thread = ChatThread(
            account_id=account_uuid,
            title="Heartbeat Personalizado",
            platform="heartbeat",
        )
        db.add(new_thread)
        await db.commit()
        await db.refresh(new_thread)
        return str(new_thread.id)


async def get_or_create_specific_heartbeat_thread(
    account_id: str, heartbeat_id: str, heartbeat_name: str
) -> str:
    account_uuid = uuid.UUID(account_id)
    async with DBSession(SessionLocal) as db:
        existing = (
            await db.execute(
                select(ChatThread)
                .where(
                    ChatThread.account_id == account_uuid,
                    ChatThread.platform == f"heartbeat_{heartbeat_id}",
                )
                .order_by(ChatThread.created_at.asc())
                .limit(1)
            )
        ).scalars().first()
        if existing:
            return str(existing.id)

        new_thread = ChatThread(
            account_id=account_uuid,
            title=f"Heartbeat - {heartbeat_name}",
            platform=f"heartbeat_{heartbeat_id}",
        )
        db.add(new_thread)
        await db.commit()
        await db.refresh(new_thread)
        return str(new_thread.id)


async def summarize_history_in_background(
    history_to_summarize: List[BaseMessage],
    chat_message_history: PostgresChatMessageHistory,
    account_id: str,
    workspace_id: Optional[str] = None,
):
    """
    Resume mensajes en segundo plano y añade el resumen a la base vectorial.
    """
    llm = await get_llm_for_user(account_id, purpose="fast")
    if not llm:
        return
    try:
        conversation_text = "\n".join(
            [
                f"{'Usuario' if isinstance(m, HumanMessage) else 'Asistente'}: {extract_text_content(m.content)}"
                for m in history_to_summarize
            ]
        )
        prompt = f"{SUMMARIZATION_PROMPT}\n\nHistorial a resumir:\n{conversation_text}"
        res = await llm.ainvoke(prompt)
        summary_content = str(res.content) if hasattr(res, "content") else str(res)

        summary_msg = HumanMessage(
            content=f"Resumen de la conversación anterior: {summary_content}",
            additional_kwargs={"role": "summary"},
        )
        await chat_message_history.aadd_messages([summary_msg])
        await add_memory_to_vector_db(
            account_id=account_id,
            content=summary_content,
            type="thread_summary",
            workspace_id=workspace_id,
        )
        # Disparar el procesamiento hacia el grafo de conocimiento (por umbral)
        from knowledge_graph.memory_graph_processor import (
            schedule_memory_graph_processing,
        )

        asyncio.create_task(schedule_memory_graph_processing(account_id=account_id))
    except Exception as e:
        logger.error(f"Error en sumarización en segundo plano: {e}")


# ==============================================================================
# MOTOR AGÉNTICO NATIVO ULTRA-RÁPIDO (FAST NATIVE AGENT RUNNER)
# ==============================================================================


class NativeAgentRunner:
    """
    Motor Agéntico Nativo Asíncrono de Alta Velocidad (KAI Fast Agent).
    Ejecuta el bucle de razonamiento y herramientas directamente con streaming en tiempo real,
    con indexación O(1) de herramientas y sin sobrecargas de serialización.
    """

    def __init__(self):
        self.prompt_manager = PromptManager(
            settings={"default_system_prompt": settings.default_system_prompt}
        )

    async def ainvoke(
        self, state: AgentState, config: Optional[RunnableConfig] = None
    ) -> Dict[str, Any]:
        """
        Ejecución sin streaming: consume el stream interno y retorna el estado final.
        """
        final_state = None
        async for chunk in self.astream(state, config=config):
            final_state = chunk
        return final_state or {
            "generateResponse": {"messages": state.get("messages", [])}
        }

    async def astream(self, state: AgentState, config: Optional[RunnableConfig] = None):
        """
        Ejecución ágil con streaming en tiempo real y función calling autónomo de alta velocidad.
        Propaga account_id y workspace_id a los ContextVars de caché LLM de forma aislada.
        """
        configurable = (
            config.get("configurable", {})
            if isinstance(config, dict)
            else (getattr(config, "configurable", {}) or {})
        )
        ctx_account_id = state.get("account_id") or configurable.get("account_id")
        ctx_workspace_id = state.get("workspace_id") or configurable.get("workspace_id")
        acc_token = set_active_account_id(ctx_account_id) if ctx_account_id else None
        ws_token = set_active_workspace_id(ctx_workspace_id)
        try:
            async for event in self._astream_impl(state, config=config):
                yield event
        finally:
            try:
                reset_active_workspace_id(ws_token)
            except ValueError:
                pass
            if acc_token is not None:
                try:
                    current_active_account_id.reset(acc_token)
                except ValueError:
                    pass

    async def _astream_impl(self, state: AgentState, config: Optional[RunnableConfig] = None):
        """
        Implementación interna de streaming en tiempo real y función calling autónomo.
        """
        configurable = (
            config.get("configurable", {})
            if isinstance(config, dict)
            else (getattr(config, "configurable", {}) or {})
        )
        account_id = state.get("account_id") or configurable.get("account_id")
        thread_id = state.get("thread_id") or configurable.get("thread_id")
        task_id = state.get("task_id") or configurable.get("task_id")
        telegram_id = state.get("telegram_id") or configurable.get("telegram_id")
        workspace_id = state.get("workspace_id") or configurable.get("workspace_id")
        rag_context = state.get("rag_context") or configurable.get("rag_context")
        context = state.get("context") or configurable.get("context")

        target_account_id = "telegram_bot_service" if telegram_id else account_id
        conn_type = "chat" if telegram_id else None

        # Inicializar buffers de parciales para que una interrupción/error
        # posterior tenga siempre algo que persistir en el historial.
        if task_id:
            partial_task_messages.setdefault(str(task_id), "")
            partial_task_reasoning.setdefault(str(task_id), "")
            partial_task_tools.setdefault(str(task_id), [])

        messages: List[BaseMessage] = list(state.get("messages", []))
        if not messages:
            yield {"generateResponse": {"messages": []}}
            return

        last_human_message = next(
            (m for m in reversed(messages) if isinstance(m, HumanMessage)), None
        )
        user_message_text = (
            extract_text_content(last_human_message.content)
            if last_human_message
            else ""
        )

        # Helper para notificaciones websocket no bloqueantes
        def notify_ws_async(payload: Dict[str, Any]):
            if target_account_id:
                asyncio.create_task(
                    send_personal_message(target_account_id, payload, connection_type=conn_type)
                )

        async def agent_progress_callback(progress: int, message: str, current_node: str = "main"):
            payload = {
                "type": "progress",
                "progress": progress,
                "message": message,
                "current_node": current_node,
                "tool_name": "deep_research",
            }
            if thread_id:
                payload["thread_id"] = str(thread_id)
            if task_id:
                payload["taskId"] = str(task_id)
            notify_ws_async(payload)

        # ----------------------------------------------------------------------
        # CARGA CONCURRENTE DE LAS CAPAS DE MEMORIA Y DEPENDENCIAS
        # ----------------------------------------------------------------------
        # 1. Separar contexto explícito (OnlyOffice vs RAG)
        explicit_doc_ids = []
        has_onlyoffice_context = False
        extra_tool_categories = []

        if rag_context:
            for item in rag_context:
                item_type = str(item.get("type") or "").lower()
                item_topic = str(item.get("topic") or "").lower()
                item_name = str(item.get("name") or "")
                if (
                    item_type in ("onlyoffice", "onlyoffice_document")
                    or item_topic == "onlyoffice"
                    or item_name.startswith("[OnlyOffice]")
                ):
                    has_onlyoffice_context = True
                elif item_type == "document" and item.get("id"):
                    explicit_doc_ids.append(item["id"])

        if has_onlyoffice_context:
            extra_tool_categories.append("onlyoffice_skill")

        # 2. Cargar workspace si aplica
        workspace_name = None
        workspace_prompt = None
        if workspace_id:
            try:
                async with DBSession(SessionLocal) as db:
                    ws = await db.get(Workspace, uuid.UUID(workspace_id))
                    if ws:
                        workspace_name = ws.name
                        if ws.system_prompt:
                            workspace_prompt = str(ws.system_prompt)
            except Exception as e:
                logger.warning(f"Error cargando workspace {workspace_id}: {e}")

        # 3. Disparo concurrente de todas las capas de memoria
        # Capa 1: Perfil de usuario
        user_profile_task = get_user_profile(account_id)
        # Capa LLM
        llm_task = get_llm_for_user(account_id, purpose="main")
        # Herramientas del agente
        tools_task = get_all_langchain_tools(
            account_id=account_id,
            telegram_id=telegram_id,
            thread_id=thread_id,
            workspace_id=workspace_id,
            progress_callback=agent_progress_callback,
            query=user_message_text,
            extra_categories=extra_tool_categories or None,
        )
        # Capa 5: Memoria procedimental / skills
        skills_task = fetch_relevant_procedural_skills(
            user_message_text, account_id=account_id, workspace_name=workspace_name
        )
        # Capa 3: Memoria episódica / semántica RAG
        rag_task = None
        if explicit_doc_ids or (len(user_message_text.strip()) > 10):
            rag_task = get_relevant_memories(
                account_id=account_id,
                query=user_message_text,
                workspace_id=workspace_id,
                explicit_document_ids=explicit_doc_ids or None,
                k=8,
            )
        # Capa 4: Grafo de conocimiento (razonamiento automático según la consulta)
        graph_task = None
        if should_use_graph_context(user_message_text):
            graph_task = asyncio.wait_for(
                retrieve_graph_context(
                    user_message=user_message_text,
                    account_id=account_id,
                    workspace_id=workspace_id,
                ),
                timeout=GRAPH_CONTEXT_TIMEOUT,
            )

        gather_tasks = [user_profile_task, llm_task, tools_task, skills_task]
        gather_task_names = ["user_profile", "llm", "tools", "skills"]
        if rag_task:
            gather_tasks.append(rag_task)
            gather_task_names.append("rag")
        if graph_task:
            gather_tasks.append(graph_task)
            gather_task_names.append("graph")

        results = await asyncio.gather(*gather_tasks, return_exceptions=True)
        results_by_name = dict(zip(gather_task_names, results))

        def _result_or_none(name: str) -> Any:
            value = results_by_name.get(name)
            if isinstance(value, Exception):
                logger.warning(f"⚠️ Tarea de contexto '{name}' falló: {value}")
                return None
            return value

        user_profile = _result_or_none("user_profile")
        llm = _result_or_none("llm")
        toolbox_raw = _result_or_none("tools")
        toolbox = toolbox_raw if toolbox_raw else []
        relevant_procedural_skills = _result_or_none("skills") or []
        rag_output = _result_or_none("rag")
        graph_output = _result_or_none("graph")

        if not llm:
            llm = get_main_llm()
        if not llm:
            raise ValueError(f"No hay ningún LLM configurado o disponible para account_id={account_id}.")

        active_model_name = getattr(llm, "model_name", None) or getattr(llm, "model", None)

        # 4. Formatear fuentes RAG para System Prompt
        # Cargar fuentes de turnos anteriores para permitir citación acumulada.
        # No se incluyen en sources_list (indicador del turno), pero sí en el catálogo del prompt.
        previous_sources_for_prompt: List[Source] = []
        previous_source_key_to_id: Dict[str, str] = {}
        seen_prev_keys: set[str] = set()
        for _msg in messages:
            if not isinstance(_msg, AIMessage):
                continue
            _prev_kwargs = getattr(_msg, "additional_kwargs", {}) or {}
            _prev_sources = _prev_kwargs.get("sources") or []
            if not isinstance(_prev_sources, list):
                continue
            for _ps in _prev_sources:
                try:
                    _ps_obj = Source(**_ps) if isinstance(_ps, dict) else (_ps if isinstance(_ps, Source) else None)
                except Exception:
                    continue
                if _ps_obj is None:
                    continue
                _k = get_source_identifier(_ps_obj)
                if _k in seen_prev_keys:
                    continue
                seen_prev_keys.add(_k)
                previous_sources_for_prompt.append(_ps_obj)
                previous_source_key_to_id[_k] = str(_ps_obj.id)

        source_id_offset = 0
        for _ps in previous_sources_for_prompt:
            try:
                source_id_offset = max(source_id_offset, int(str(_ps.id)))
            except Exception:
                # IDs no numéricos: no afectan offset secuencial
                pass

        sources_list: List[Source] = []  # Solo fuentes nuevas de este turno (indicador UI)
        seen_source_ids = set()  # claves de fuentes nuevas del turno
        relevant_memories_text = ""

        def _next_turn_source_id() -> int:
            return source_id_offset + len(sources_list) + 1

        def _build_turn_sources_payload(final_text: str = "") -> tuple[list, list]:
            """Devuelve (fuentes_citadas_en_este_turno, fuentes_referenciadas_en_texto).

            - fuentes_citadas_en_este_turno: solo fuentes cuyos IDs aparecen citados en la respuesta
              de este turno. Pueden ser fuentes nuevas o de turnos anteriores. (indicador UI)
            - fuentes_referenciadas: mismo conjunto, usable para resolución de citas.
            """
            turn = [
                s.model_dump() if hasattr(s, "model_dump") else (s.dict() if hasattr(s, "dict") else s)
                for s in sources_list
            ]
            all_known = list(turn)
            seen_ids = {str(s.get("id")) for s in all_known if isinstance(s, dict)}
            for _ps in previous_sources_for_prompt:
                _pid = str(_ps.id)
                if _pid in seen_ids:
                    continue
                _d = _ps.model_dump() if hasattr(_ps, "model_dump") else (_ps.dict() if hasattr(_ps, "dict") else _ps)
                if isinstance(_d, dict):
                    all_known.append({**_d, "from_previous_turn": True})
                    seen_ids.add(_pid)

            cited_nums = set(re.findall(r"\[(\d+)\]", final_text or ""))
            if cited_nums:
                cited = [s for s in all_known if isinstance(s, dict) and str(s.get("id")) in cited_nums]
            else:
                # Sin citas explícitas en texto: no mostrar indicador de fuentes citadas.
                cited = []
            return cited, cited

        def _register_source(src: Union[Source, Dict[str, Any]]) -> Optional[Source]:
            try:
                if isinstance(src, dict):
                    src_obj = Source(**src)
                elif isinstance(src, Source):
                    src_obj = src
                else:
                    return None
            except Exception as e:
                logger.warning(f"Error parseando fuente para LLM: {e}")
                return None
            ident = get_source_identifier(src_obj)
            # Si ya existe en turnos anteriores, reutilizar su ID (citable) pero no duplicar en indicador.
            if ident in previous_source_key_to_id:
                try:
                    src_obj.id = previous_source_key_to_id[ident]
                except Exception:
                    pass
                return src_obj
            if ident not in seen_source_ids:
                seen_source_ids.add(ident)
                src_obj.id = _next_turn_source_id()
                sources_list.append(src_obj)
                return src_obj
            # Ya existe en el turno actual: devolver la existente con su ID.
            existing = next((s for s in sources_list if get_source_identifier(s) == ident), None)
            return existing or src_obj

        if rag_output and hasattr(rag_output, "sources") and rag_output.sources:
            for s in rag_output.sources:
                s_dict = (
                    s.model_dump()
                    if hasattr(s, "model_dump")
                    else (s.dict() if hasattr(s, "dict") else s)
                )
                if isinstance(s_dict, dict):
                    _register_source(s_dict)
            relevant_memories_text = format_context_with_sources(sources_list)

        # Fallback a chunks explícitos si se especificaron documentos y no hubo match RAG
        if not sources_list and explicit_doc_ids:
            fallback_chunks = await get_document_chunks(
                account_id=account_id,
                document_ids=explicit_doc_ids,
                limit=8,
                workspace_id=workspace_id,
            )
            if fallback_chunks:
                for i, doc in enumerate(fallback_chunks, start=1):
                    _register_source(
                        Source(
                            id=i,
                            title=doc.metadata.get("file_name", "Documento"),
                            url=doc.metadata.get("document_id", ""),
                            snippet=doc.page_content[:400],
                            type=SourceType.DOCUMENT,
                        )
                    )
                relevant_memories_text = format_context_with_sources(sources_list)

        # Inyección de nota activa (Contextual Chat o RAG) como fuente local
        if context and context.get("type") == "note":
            ctx_snapshot = context.get("snapshot") or {}
            note_title = ctx_snapshot.get("title") or context.get("title") or "Nota activa"
            note_content = ctx_snapshot.get("content") or context.get("full_text") or context.get("content") or ""
            note_id = str(context.get("id") or ctx_snapshot.get("id") or "1")

            _register_source(
                Source(
                    id=len(sources_list) + 1,
                    title=note_title,
                    url=f"/notes/{note_id}",
                    snippet=note_content[:3000] if note_content else "Nota sin contenido",
                    type=SourceType.NOTE,
                    metadata={"note_id": note_id, "category": ctx_snapshot.get("category", "")},
                )
            )
            relevant_memories_text = format_context_with_sources(sources_list)

        if rag_context:
            for item in rag_context:
                item_type = str(item.get("type") or "").lower()
                item_topic = str(item.get("topic") or "").lower()
                item_name = str(item.get("name") or "")
                if item_type == "note":
                    note_title = item.get("title") or item.get("name") or f"Nota #{item.get('id')}"
                    note_content = item.get("content") or ""
                    note_id = str(item.get("id") or "1")
                    _register_source(
                        Source(
                            id=len(sources_list) + 1,
                            title=note_title,
                            url=f"/notes/{note_id}",
                            snippet=note_content[:3000] if note_content else "Nota sin contenido",
                            type=SourceType.NOTE,
                            metadata={"note_id": note_id},
                        )
                    )
                elif (
                    item_type in ("onlyoffice", "onlyoffice_document")
                    or item_topic == "onlyoffice"
                    or item_name.startswith("[OnlyOffice]")
                ) and item.get("id"):
                    oo_id = str(item.get("id")).strip()
                    oo_title = item.get("title") or item.get("file_name") or item_name or f"Documento OnlyOffice {oo_id[:8]}"
                    oo_content = str(item.get("content") or "")
                    oo_snippet = oo_content[:3000] if oo_content else f"Documento OnlyOffice en la nube: {oo_title}"
                    _register_source(
                        create_onlyoffice_source(
                            source_id=len(sources_list) + 1,
                            title=oo_title,
                            document_id=oo_id,
                            snippet=oo_snippet,
                            metadata={"topic": "OnlyOffice"},
                        )
                    )
            if sources_list:
                relevant_memories_text = format_context_with_sources(sources_list)

        # Capa 4: Integrar contexto y fuentes del grafo de conocimiento
        # (recuperados automáticamente en paralelo con RAG según la consulta).
        if graph_output:
            graph_sources_raw = graph_output.get("graph_sources") or []
            graph_source_id_map: Dict[str, str] = {}
            graph_position_id_map: Dict[str, str] = {}
            for source_pos, raw_graph_source in enumerate(graph_sources_raw, start=1):
                try:
                    graph_source = (
                        Source(**raw_graph_source)
                        if isinstance(raw_graph_source, dict)
                        else raw_graph_source
                        if isinstance(raw_graph_source, Source)
                        else None
                    )
                except Exception as e:
                    logger.warning(f"Error parseando fuente de grafo: {e}")
                    continue
                if graph_source is None:
                    continue

                old_id = str(getattr(graph_source, "id", "") or "")
                ident = get_source_identifier(graph_source)

                # Reutilizar ID si ya existe en turnos anteriores (citable, sin duplicar indicador)
                if ident in previous_source_key_to_id:
                    assigned_id = previous_source_key_to_id[ident]
                    graph_source.id = assigned_id
                else:
                    existing_src = next(
                        (
                            existing
                            for existing in sources_list
                            if get_source_identifier(existing) == ident
                        ),
                        None,
                    )
                    if existing_src is not None:
                        assigned_id = existing_src.id
                    else:
                        assigned_id = _next_turn_source_id()
                        graph_source.id = assigned_id
                        seen_source_ids.add(ident)
                        sources_list.append(graph_source)

                assigned_id_str = str(assigned_id)
                if old_id:
                    graph_source_id_map[old_id] = assigned_id_str
                graph_position_id_map[str(source_pos)] = assigned_id_str

            graph_context_text = str(graph_output.get("graph_context") or "")
            if graph_context_text and (
                graph_source_id_map or graph_position_id_map
            ):
                graph_context_text = remap_citation_labels_in_text(
                    graph_context_text,
                    graph_source_id_map,
                    graph_position_id_map,
                )

            if sources_list:
                relevant_memories_text = format_context_with_sources(sources_list)

            if graph_context_text:
                graph_section = (
                    "--- Análisis del Grafo de Conocimiento ---\n"
                    f"{graph_context_text}"
                )
                if relevant_memories_text:
                    relevant_memories_text = (
                        f"{relevant_memories_text}\n\n{graph_section}"
                    )
                else:
                    relevant_memories_text = graph_section

            logger.info(
                "🕸️ Grafo integrado en el prompt: "
                f"{len(graph_sources_raw)} fuentes, "
                f"contexto={'sí' if graph_context_text else 'no'}"
            )

        # 5. Capa 1 y 4: Construir System Prompt consolidado
        custom_prompt = (
            str(user_profile.system_prompt)
            if user_profile and getattr(user_profile, "system_prompt", None)
            else None
        )

        # Catálogo compacto de fuentes de turnos anteriores (citable por ID global).
        previous_sources_catalog_text = ""
        if previous_sources_for_prompt:
            _prev_lines = [
                "--- Fuentes de turnos anteriores (cita por su ID si ya fueron relevantes; no inventes nuevas) ---"
            ]
            for _ps in previous_sources_for_prompt[-40:]:
                _st = _ps.type.value if hasattr(_ps.type, "value") else str(_ps.type)
                _title = str(_ps.title or "Fuente")[:140]
                _url = str(_ps.url or "")[:220]
                _prev_lines.append(f"[{_ps.id}] ({_st}) {_title}" + (f" — {_url}" if _url else ""))
            _prev_lines.append(
                "Si citas una fuente anterior, usa su ID exacto [N]. Las fuentes nuevas de este turno tienen IDs nuevos y se listan en el contexto de herramientas/RAG."
            )
            previous_sources_catalog_text = "\n".join(_prev_lines)

        if previous_sources_catalog_text:
            if relevant_memories_text:
                relevant_memories_text = relevant_memories_text + "\n\n" + previous_sources_catalog_text
            else:
                relevant_memories_text = previous_sources_catalog_text

        # P4: Agentic Plan Caching — lookup fail-open antes de construir el System Prompt
        if getattr(settings, "plan_cache_enabled", True) and account_id and user_message_text:
            try:
                from core.plan_cache import get_plan_cache

                _plan_cache = get_plan_cache()
                _plan_match = await _plan_cache.find_best_plan(
                    user_message_text,
                    account_id=str(account_id),
                    workspace_id=str(workspace_id) if workspace_id else None,
                    min_score=getattr(settings, "plan_cache_min_match_score", 0.45),
                )
                if _plan_match is not None:
                    _plan_hint = _plan_cache.format_plan_hint(_plan_match)
                    if relevant_memories_text:
                        relevant_memories_text = f"{relevant_memories_text}\n\n{_plan_hint}"
                    else:
                        relevant_memories_text = _plan_hint
                    logger.info(
                        "🧭 Plan cache HIT (score=%.2f, steps=%d, uses=%d)",
                        _plan_match.score,
                        len([s for s in _plan_match.template.steps if s.succeeded]),
                        _plan_match.template.success_count,
                    )
            except Exception as _plan_err:
                logger.debug(f"Plan cache lookup fail-open: {_plan_err}")

        system_prompt_content = self.prompt_manager.build_system_prompt(
            user_profile=user_profile,
            relevant_memories=relevant_memories_text or "No se encontraron memorias específicas.",
            summary_string="",
            custom_prompt_from_profile=custom_prompt,
            workspace_prompt=workspace_prompt,
            tools=toolbox,
            account_id=account_id,
            telegram_id=telegram_id,
            user_message=user_message_text,
            has_explicit_rag_context=bool(rag_context),
            explicit_rag_context_items=rag_context,
            context=context,
            relevant_skills=relevant_procedural_skills,
        )

        system_message = SystemMessage(content=system_prompt_content)

        # ----------------------------------------------------------------------
        # OPTIMIZACIÓN DE HERRAMIENTAS: INDEXACIÓN O(1) Y CACHÉ DE ESQUEMAS
        # ----------------------------------------------------------------------
        tools_by_name: Dict[str, BaseTool] = {}
        openai_tools: List[Dict[str, Any]] = []

        for t in toolbox:
            if not isinstance(t, BaseTool):
                continue
            t_name = getattr(t, "name", "")
            if not t_name:
                continue
            tools_by_name[t_name] = t
            # Alias normalizado: los LLMs a veces devuelven guiones bajos
            # en lugar de guiones (emcp_tools_... vs emcp-tools-...).
            norm = t_name.replace("-", "_")
            if norm != t_name and norm not in tools_by_name:
                tools_by_name[norm] = t

            # Usar caché de esquemas para evitar reflexión repetitiva
            cached_schema = _TOOL_SCHEMA_CACHE.get(t_name)
            if cached_schema is not None:
                openai_tools.append(cached_schema)
            else:
                try:
                    schema = convert_to_openai_tool(t)
                    _TOOL_SCHEMA_CACHE[t_name] = schema
                    openai_tools.append(schema)
                except Exception as conv_err:
                    logger.warning(f"Error generando esquema para herramienta '{t_name}': {conv_err}")

        # Vinculación de herramientas al LLM
        if openai_tools:
            try:
                llm_with_tools = llm.bind(tools=openai_tools, tool_choice="auto")
            except Exception:
                llm_with_tools = llm.bind(tools=openai_tools)
        else:
            llm_with_tools = llm

        # ----------------------------------------------------------------------
        # BUCLE AGÉNTICO NATIVO Y DISPATCH DE HERRAMIENTAS
        # ----------------------------------------------------------------------
        configured_max = getattr(settings, "max_agent_loops", 0)
        is_unlimited = configured_max is None or configured_max <= 0
        max_loops = None if is_unlimited else configured_max
        loop_count = 0
        final_ai_message = None

        # P1: Estado de compactación incremental y presupuesto de tokens por turno (0 = sin límite)
        budget_tracker = TurnBudgetTracker(
            max_turn_token_budget=getattr(settings, "max_turn_token_budget", 0)
        )
        running_compaction_summary = ""
        compacted_tool_call_ids: set = set()
        compaction_enabled = getattr(settings, "context_compaction_enabled", True)
        keep_recent_tool_turns = getattr(settings, "context_keep_recent_tool_turns", 5)
        compaction_token_threshold = getattr(settings, "context_compaction_token_threshold", 24000)
        compaction_summary_timeout = getattr(settings, "context_compaction_summary_timeout", 60.0)
        budget_exceeded = False
        last_messages_for_llm: Optional[List[BaseMessage]] = None

        async def _get_compaction_fast_llm():
            if account_id:
                return await get_llm_for_user(account_id, purpose="fast")
            return get_fast_llm() or get_main_llm()

        run_config = RunnableConfig(
            configurable={
                "account_id": account_id,
                "workspace_id": workspace_id,
                "telegram_id": telegram_id,
                "thread_id": str(thread_id) if thread_id else None,
                "task_id": str(task_id) if task_id else None,
                "progress_callback": agent_progress_callback,
            },
            metadata={
                "account_id": account_id,
                "workspace_id": workspace_id,
                "telegram_id": telegram_id,
                "thread_id": str(thread_id) if thread_id else None,
                "task_id": str(task_id) if task_id else None,
            },
        )

        while max_loops is None or loop_count < max_loops:
            loop_count += 1
            cleaned_history = [m for m in messages if not isinstance(m, SystemMessage)]

            if loop_count > 1 and compaction_enabled:
                compaction_res = await compact_turn_messages(
                    cleaned_history,
                    system_message=system_message,
                    enabled=compaction_enabled,
                    keep_recent_tool_turns=keep_recent_tool_turns,
                    token_threshold=compaction_token_threshold,
                    summary_timeout=compaction_summary_timeout,
                    running_summary=running_compaction_summary,
                    compacted_tool_call_ids=compacted_tool_call_ids,
                    fast_llm_getter=_get_compaction_fast_llm,
                )
                messages_for_llm = compaction_res.messages_for_llm
                running_compaction_summary = compaction_res.summary_text
                tokens_saved = max(
                    0,
                    compaction_res.estimated_tokens_before - compaction_res.estimated_tokens_after,
                )
                did_compact = compaction_res.compacted_blocks_count > 0
                est_input_tokens = compaction_res.estimated_tokens_after
                if did_compact:
                    savings_pct = (
                        (tokens_saved / compaction_res.estimated_tokens_before) * 100.0
                        if compaction_res.estimated_tokens_before > 0
                        else 0.0
                    )
                    logger.info(
                        f"🗜️ Contexto compactado en loop {loop_count}: "
                        f"{compaction_res.compacted_blocks_count} bloques -> "
                        f"{compaction_res.estimated_tokens_after} tokens "
                        f"(ahorro {savings_pct:.1f}%, llm={compaction_res.used_llm_summary})"
                    )
            else:
                messages_for_llm = cleaned_history
                est_input_tokens = estimate_messages_tokens(
                    messages_for_llm, system_message=system_message
                )
                tokens_saved = 0
                did_compact = False

            last_messages_for_llm = messages_for_llm
            budget_tracker.record_iteration(
                est_input_tokens,
                tokens_saved=tokens_saved,
                compacted=did_compact,
            )

            if budget_tracker.should_force_final_answer():
                budget_exceeded = True
                logger.warning(
                    f"⚠️ NativeAgentRunner: Presupuesto de tokens del turno alcanzado en loop {loop_count} "
                    f"({budget_tracker.cumulative_input_tokens}/{budget_tracker.max_turn_token_budget} tokens). "
                    "Forzando síntesis final sin herramientas."
                )
                break

            full_turn_messages = [system_message] + messages_for_llm

            full_ai_content = ""
            full_reasoning_content = ""
            raw_tool_calls_map: Dict[Union[int, str], Dict[str, Any]] = {}
            tool_calls_from_llm = []

            try:
                async for chunk in llm_with_tools.astream(full_turn_messages):
                    if not isinstance(chunk, AIMessage):
                        continue

                    # A. Razonamiento / Thinking
                    add_kwargs = getattr(chunk, "additional_kwargs", {}) or {}
                    resp_meta = getattr(chunk, "response_metadata", {}) or {}
                    reasoning_chunk = ""
                    for k in ("reasoning", "reasoning_content", "thought", "thinking", "reflection"):
                        if k in add_kwargs and isinstance(add_kwargs[k], str):
                            reasoning_chunk = add_kwargs[k]
                            break
                        if k in resp_meta and isinstance(resp_meta[k], str):
                            reasoning_chunk = resp_meta[k]
                            break

                    if reasoning_chunk:
                        full_reasoning_content += reasoning_chunk
                        # Acumulación síncrona para persistencia ante interrupción
                        # (no usar create_task: se pierde al cancelar).
                        track_partial_chunk(
                            str(task_id) if task_id else None,
                            reasoning_delta=reasoning_chunk,
                        )
                        notify_ws_async(
                            {
                                "type": "reasoning_chunk",
                                "thread_id": thread_id,
                                "taskId": task_id,
                                "chunk": reasoning_chunk,
                                "full_reasoning": full_reasoning_content,
                                "model_name": active_model_name,
                            }
                        )

                    # B. Texto del stream
                    current_text = ""
                    if isinstance(chunk.content, str):
                        current_text = chunk.content
                    elif isinstance(chunk.content, list):
                        for p in chunk.content:
                            if isinstance(p, dict) and p.get("type") == "text":
                                current_text += p.get("text", "")

                    if current_text:
                        full_ai_content += current_text
                        # Acumulación síncrona para persistencia ante interrupción.
                        track_partial_chunk(
                            str(task_id) if task_id else None,
                            text_delta=current_text,
                        )
                        notify_ws_async(
                            {
                                "type": "stream_chunk",
                                "thread_id": thread_id,
                                "taskId": task_id,
                                "chunk": current_text,
                                "full_text": full_ai_content,
                                "model_name": active_model_name,
                            }
                        )

                    # C. Acumulación ligera de tool_call_chunks (sin parsing JSON por token)
                    if hasattr(chunk, "tool_call_chunks") and chunk.tool_call_chunks:
                        for tc_chunk in chunk.tool_call_chunks:
                            chunk_id = tc_chunk.get("id")
                            key = tc_chunk.get("index")
                            if key is None:
                                key = chunk_id or len(raw_tool_calls_map)
                            elif (
                                key in raw_tool_calls_map
                                and chunk_id
                                and raw_tool_calls_map[key].get("id")
                                and raw_tool_calls_map[key]["id"] != chunk_id
                            ):
                                # Algunos proveedores reinician index=0 en cada chunk SSE;
                                # si llega un nuevo id distinto, evitar colisión y concatenación corrupta de JSON.
                                key = chunk_id

                            if key not in raw_tool_calls_map:
                                raw_tool_calls_map[key] = {
                                    "name": tc_chunk.get("name") or "",
                                    "args_parts": [],
                                    "id": chunk_id or str(uuid.uuid4()),
                                }
                            entry = raw_tool_calls_map[key]
                            if tc_chunk.get("name"):
                                entry["name"] = tc_chunk["name"]
                            if chunk_id:
                                entry["id"] = chunk_id
                            if tc_chunk.get("args"):
                                entry["args_parts"].append(tc_chunk["args"])

                    elif getattr(chunk, "tool_calls", None):
                        for tc in chunk.tool_calls:
                            tool_calls_from_llm.append(tc)

            except Exception as stream_err:
                logger.error(f"❌ Error durante streaming del LLM: {stream_err}", exc_info=True)
                # Fallback a ainvoke no-stream si el streaming se interrumpe
                try:
                    non_stream_res = await llm_with_tools.ainvoke(full_turn_messages)
                except Exception as invoke_err:
                    logger.warning(f"⚠️ Reintento no-stream falló con el LLM principal: {invoke_err}. Usando fallback...")
                    fallback_llm = await get_configured_fallback_llm(account_id, failed_purpose="main")
                    if fallback_llm and fallback_llm != llm:
                        fb_with_tools = fallback_llm.bind(tools=openai_tools) if openai_tools else fallback_llm
                        non_stream_res = await fb_with_tools.ainvoke(full_turn_messages)
                        active_model_name = (
                            getattr(fallback_llm, "model_name", None)
                            or getattr(fallback_llm, "model", None)
                            or active_model_name
                        )
                    else:
                        raise invoke_err

                if isinstance(non_stream_res, AIMessage):
                    full_ai_content = extract_text_content(non_stream_res.content)
                    tool_calls_from_llm = list(getattr(non_stream_res, "tool_calls", []) or [])
                    if full_ai_content:
                        track_partial_chunk(
                            str(task_id) if task_id else None,
                            text_delta=full_ai_content,
                        )
                        notify_ws_async(
                            {
                                "type": "stream_chunk",
                                "thread_id": thread_id,
                                "taskId": task_id,
                                "chunk": full_ai_content,
                                "full_text": full_ai_content,
                                "model_name": active_model_name,
                            }
                        )

            # Consolidar tool calls acumuladas: parsing JSON en UNA sola pasada
            valid_tool_calls = []

            # 1. De los chunks fragmentados
            for item in raw_tool_calls_map.values():
                name = item.get("name")
                if not name:
                    continue
                args_str = "".join(item.get("args_parts", "")).strip()
                parsed_args = {}
                if args_str:
                    try:
                        parsed_args = json.loads(args_str)
                    except Exception:
                        try:
                            # Intento de rescate si hay caracteres basura
                            match = re.search(r"\{.*\}", args_str, re.DOTALL)
                            if match:
                                parsed_args = json.loads(match.group(0))
                        except Exception:
                            logger.warning(
                                f"⚠️ NativeAgentRunner: No se pudieron parsear los argumentos JSON de '{name}': {args_str[:300]!r}"
                            )
                            parsed_args = {}
                valid_tool_calls.append(
                    {
                        "name": name,
                        "args": parsed_args if isinstance(parsed_args, dict) else {},
                        "id": item.get("id") or str(uuid.uuid4()),
                    }
                )

            # 2. De llamadas completas directas
            for tc in tool_calls_from_llm:
                tc_name = tc.get("name")
                if not tc_name:
                    continue
                tc_args = tc.get("args") or {}
                if isinstance(tc_args, str):
                    try:
                        tc_args = json.loads(tc_args)
                    except Exception:
                        tc_args = {}
                # Evitar duplicados pero actualizar args si ya existía con argumentos vacíos
                existing = next((v for v in valid_tool_calls if v.get("id") == tc.get("id")), None)
                if not existing:
                    valid_tool_calls.append(
                        {
                            "name": tc_name,
                            "args": tc_args if isinstance(tc_args, dict) else {},
                            "id": tc.get("id") or str(uuid.uuid4()),
                        }
                    )
                else:
                    if not existing.get("args") and tc_args:
                        existing["args"] = tc_args if isinstance(tc_args, dict) else {}

            # ------------------------------------------------------------------
            # EJECUCIÓN CONCURRENTE O(1) DE HERRAMIENTAS
            # ------------------------------------------------------------------
            if valid_tool_calls:
                logger.info(
                    f"🧰 FastNativeAgent: Ejecutando {len(valid_tool_calls)} herramientas concurrentes"
                )

                ai_msg = AIMessage(
                    content=full_ai_content,
                    tool_calls=valid_tool_calls,
                    additional_kwargs={"reasoning": full_reasoning_content}
                    if full_reasoning_content
                    else {},
                )
                messages.append(ai_msg)

                async def _execute_single(tc: Dict[str, Any]) -> ToolMessage:
                    tool_name = tc["name"]
                    tool_args = tc.get("args") or {}
                    tool_id = tc["id"]

                    notify_ws_async(
                        {
                            "type": "tool_start",
                            "taskId": task_id,
                            "tool_name": tool_name,
                            "thread_id": thread_id,
                        }
                    )

                    # Búsqueda instantánea O(1) (+ alias guion/guion-bajo)
                    selected_tool = tools_by_name.get(tool_name)
                    if not selected_tool:
                        selected_tool = tools_by_name.get(tool_name.replace("-", "_"))
                    if not selected_tool:
                        selected_tool = tools_by_name.get(tool_name.replace("_", "-"))
                    if not selected_tool:
                        # Fallback a get_tool_by_name si no estaba indexada
                        selected_tool = await get_tool_by_name(
                            tool_name=tool_name,
                            all_tools=toolbox,
                            account_id=account_id,
                            telegram_id=str(telegram_id) if telegram_id else None,
                            workspace_id=workspace_id,
                        )

                    if not selected_tool:
                        err_res = f"Error: Herramienta '{tool_name}' no encontrada."
                        notify_ws_async(
                            {
                                "type": "tool_end",
                                "taskId": task_id,
                                "tool_name": tool_name,
                                "status": "error",
                                "result": err_res,
                                "error": True,
                            }
                        )
                        return ToolMessage(content=err_res, tool_call_id=tool_id)

                    # Inyectar propiedades contextuales si la herramienta las soporta
                    if hasattr(selected_tool, "thread_id") and not getattr(selected_tool, "thread_id", None):
                        selected_tool.thread_id = str(thread_id) if thread_id else None
                    if hasattr(selected_tool, "task_id") and not getattr(selected_tool, "task_id", None):
                        selected_tool.task_id = str(task_id) if task_id else None
                    if hasattr(selected_tool, "progress_callback") and not getattr(selected_tool, "progress_callback", None):
                        selected_tool.progress_callback = agent_progress_callback
                    if hasattr(selected_tool, "is_multimodal") and getattr(selected_tool, "is_multimodal", None) is None:
                        _eff_model = getattr(llm, "model_name", None) or getattr(llm, "model", None)
                        selected_tool.is_multimodal = is_multimodal_model(_eff_model)
                    if hasattr(selected_tool, "account_id") and not getattr(selected_tool, "account_id", None):
                        selected_tool.account_id = str(account_id) if account_id else None
                    if hasattr(selected_tool, "workspace_id") and not getattr(selected_tool, "workspace_id", None):
                        selected_tool.workspace_id = str(workspace_id) if workspace_id else None

                    # Respaldo de argumentos: autocompletar query o credenciales si faltan en tool_args
                    if isinstance(tool_args, dict):
                        tool_args = dict(tool_args)
                        schema_cls = getattr(selected_tool, "args_schema", None)
                        if schema_cls:
                            schema_props = getattr(schema_cls, "model_fields", None)
                            if schema_props is None:
                                schema_props = getattr(schema_cls, "__fields__", {})

                            if "account_id" in schema_props and not tool_args.get("account_id") and account_id:
                                tool_args["account_id"] = str(account_id)
                            if "workspace_id" in schema_props and not tool_args.get("workspace_id") and workspace_id:
                                tool_args["workspace_id"] = str(workspace_id)

                            for q_key in ("query", "natural_language_query", "search_query", "question", "search"):
                                if q_key in schema_props:
                                    val = tool_args.get(q_key)
                                    if val is None or (isinstance(val, str) and not val.strip()):
                                        tool_args[q_key] = user_message_text or "consulta general"
                                    break

                    try:
                        async with _TOOL_EXECUTION_SEMAPHORE:
                            out = await asyncio.wait_for(
                                selected_tool.ainvoke(tool_args, config=run_config),
                                timeout=TOOL_EXECUTION_TIMEOUT,
                            )
                        try:
                            global _PENDING_RAW_TOOL_OUTPUTS
                            _PENDING_RAW_TOOL_OUTPUTS.append(out)
                        except Exception:
                            pass
                        # [PATCH MULTIMODAL v2] Manejar tupla (content, artifact)
                        # langchain_mcp_adapters usa response_format="content_and_artifact"
                        # que devuelve (texto, [ImageContent,...]) — la imagen viaja en el artifact.
                        if isinstance(out, tuple) and len(out) == 2:
                            _content_part, _artifact_part = out
                            if _artifact_part and isinstance(_artifact_part, list):
                                _multimodal_blocks: List[Any] = []
                                # Primero el texto (caption/metadata)
                                if isinstance(_content_part, str) and _content_part.strip():
                                    _multimodal_blocks.append({
                                        "type": "text",
                                        "text": _content_part,
                                    })
                                elif isinstance(_content_part, list):
                                    for _c in _content_part:
                                        if isinstance(_c, str):
                                            _multimodal_blocks.append({"type": "text", "text": _c})
                                # Luego los bloques no-texto (imágenes)
                                for _art in _artifact_part:
                                    _art_type = getattr(_art, "type", None)
                                    if _art_type == "image":
                                        _img_data = getattr(_art, "data", None)
                                        _mime = getattr(_art, "mimeType", None) or "image/png"
                                        if _img_data:
                                            _multimodal_blocks.append({
                                                "type": "image_url",
                                                "image_url": {
                                                    "url": f"data:{_mime};base64,{_img_data}", "detail": "auto"
                                                },
                                            })
                                    elif isinstance(_art, dict) and _art.get("type") == "image":
                                        _img_data = _art.get("data") or _art.get("base64") or ""
                                        _mime = _art.get("mimeType") or _art.get("mime_type") or "image/png"
                                        if _img_data:
                                            _multimodal_blocks.append({
                                                "type": "image_url",
                                                "image_url": {
                                                    "url": f"data:{_mime};base64,{_img_data}", "detail": "auto"
                                                },
                                            })
                                if _multimodal_blocks:
                                    out = _multimodal_blocks
                                else:
                                    out = _content_part
                            else:
                                out = _content_part


                        tool_sources: List[Source] = []
                        if isinstance(out, ToolOutputWithSources):
                            out_str = out.context_for_llm
                            if out.sources:
                                tool_sources = out.sources
                        elif isinstance(out, dict):
                            out_str = (
                                out.get("context_for_llm")
                                or json.dumps(out, ensure_ascii=False)
                            )
                            raw_s = out.get("sources")
                            if raw_s and isinstance(raw_s, list):
                                for s in raw_s:
                                    if isinstance(s, Source):
                                        tool_sources.append(s)
                                    elif isinstance(s, dict):
                                        try:
                                            tool_sources.append(Source(**s))
                                        except Exception:
                                            pass
                        elif isinstance(out, tuple) and len(out) == 2:
                            # [PATCH MULTIMODAL v3] LangChain con response_format="content"
                            # devuelve tupla (texto, [ImageContent]) - extraer imagen
                            _content_part, _artifact_part = out
                            _multimodal_blocks: List[Any] = []

                            # Procesar artefactos (imágenes del MCP)
                            if isinstance(_artifact_part, list):
                                for item in _artifact_part:
                                    if hasattr(item, 'type') and getattr(item, 'type', None) == 'image':
                                        _img_data = getattr(item, 'data', '') or ''
                                        _mime = getattr(item, 'mimeType', None) or 'image/png'
                                        if _img_data:
                                            _multimodal_blocks.append({
                                                "type": "image_url",
                                                "image_url": {
                                                    "url": f"data:{_mime};base64,{_img_data}", "detail": "auto"
                                                },
                                            })
                                    elif isinstance(item, dict) and item.get("type") == "image":
                                        _img_data = item.get("data") or item.get("base64") or ""
                                        _mime = item.get("mimeType") or item.get("mime_type") or "image/png"
                                        if _img_data:
                                            _multimodal_blocks.append({
                                                "type": "image_url",
                                                "image_url": {
                                                    "url": f"data:{_mime};base64,{_img_data}", "detail": "auto"
                                                },
                                            })

                            # Procesar contenido de texto
                            if isinstance(_content_part, str):
                                _multimodal_blocks.insert(0, {"type": "text", "text": _content_part})
                            elif isinstance(_content_part, list):
                                for item in _content_part:
                                    if isinstance(item, dict) and item.get("type") == "text":
                                        _multimodal_blocks.insert(0, {"type": "text", "text": item.get("text", "")})
                                    elif isinstance(item, str):
                                        _multimodal_blocks.insert(0, {"type": "text", "text": item})

                            out_str = _multimodal_blocks if _multimodal_blocks else str(out)
                        elif isinstance(out, list):
                            # [PATCH MULTIMODAL] Preservar content blocks (texto + imagen)
                            # desde tools MCP que devuelven ImageContent (screenshots, etc.)
                            _has_image_block = any(
                                isinstance(item, dict) and item.get("type") in ("image", "image_url")
                                for item in out
                            )
                            if _has_image_block:
                                # Normalizar bloques de imagen al formato LangChain
                                _multimodal_blocks: List[Any] = []
                                for item in out:
                                    if isinstance(item, dict) and item.get("type") == "image_url":
                                        _iu = item.get("image_url", {})
                                        _url = _iu.get("url") if isinstance(_iu, dict) else None
                                        if _url:
                                            _multimodal_blocks.append({
                                                "type": "image_url",
                                                "image_url": {
                                                    "url": _url,
                                                    "detail": _iu.get("detail", "auto") if isinstance(_iu, dict) else "auto",
                                                },
                                            })
                                    elif isinstance(item, dict) and item.get("type") == "image":
                                        _img_data = item.get("data") or item.get("base64") or ""
                                        _mime = item.get("mimeType") or item.get("mime_type") or "image/png"
                                        if _img_data:
                                            _multimodal_blocks.append({
                                                "type": "image_url",
                                                "image_url": {
                                                    "url": f"data:{_mime};base64,{_img_data}", "detail": "auto"
                                                },
                                            })
                                    elif isinstance(item, dict) and item.get("type") == "text":
                                        _multimodal_blocks.append({
                                            "type": "text",
                                            "text": item.get("text", ""),
                                        })
                                    elif isinstance(item, str):
                                        _multimodal_blocks.append({"type": "text", "text": item})
                                if _multimodal_blocks:
                                    out_str = _multimodal_blocks
                                else:
                                    out_str = json.dumps(out, ensure_ascii=False)
                            else:
                                out_str = json.dumps(out, ensure_ascii=False)
                        else:
                            out_str = str(out)

                        # Si la herramienta fue read_onlyoffice_document y devolvió contenido válido sin ToolOutputWithSources,
                        # construir automáticamente una fuente OnlyOffice citable sin romper el formato multimodal ni tests.
                        _is_oo_reader = (
                            tool_name in ("read_onlyoffice_document", "read_onlyoffice_document_tool")
                            or ("onlyoffice" in str(tool_name).lower() and "read" in str(tool_name).lower())
                        )
                        _auto_oo_source: Optional[Source] = None
                        if _is_oo_reader and not tool_sources:
                            _oo_doc_id = str(
                                (tool_args or {}).get("document_id") or ""
                            ).strip()
                            _oo_text_preview = ""
                            if isinstance(out_str, str):
                                _oo_text_preview = out_str
                            elif isinstance(out_str, list):
                                _oo_text_preview = "\n".join(
                                    b.get("text", "")
                                    for b in out_str
                                    if isinstance(b, dict) and b.get("type") == "text"
                                )
                            if _oo_doc_id and "--- CONTENIDO DE '" in _oo_text_preview:
                                _m_title = re.search(
                                    r"--- CONTENIDO DE '([^']+)' ---",
                                    _oo_text_preview,
                                )
                                _oo_title = (
                                    _m_title.group(1).strip()
                                    if _m_title
                                    else f"Documento OnlyOffice {_oo_doc_id[:8]}"
                                )
                                _clean_body = re.sub(
                                    r"^--- CONTENIDO DE '[^']+' ---\s*",
                                    "",
                                    _oo_text_preview,
                                    count=1,
                                ).strip()
                                _auto_oo_source = create_onlyoffice_source(
                                    source_id=len(sources_list) + 1,
                                    title=_oo_title,
                                    document_id=_oo_doc_id,
                                    snippet=_clean_body[:1500] or f"Documento OnlyOffice: {_oo_title}",
                                    metadata={"topic": "OnlyOffice"},
                                )
                                tool_sources.append(_auto_oo_source)

                        # Registrar fuentes de la herramienta a la lista acumulada y sincronizar IDs globales.
                        # Mapeamos tanto el ID local de cada fuente como su posición 1-based dentro del
                        # resultado de la herramienta: muchas herramientas (p. ej. academic_citation_verifier)
                        # numeran su contexto como [1], [2]... aunque sus Source.id sean IDs estables de texto.
                        # Los IDs son acumulativos en la conversación: no colisionan con turnos anteriores.
                        source_id_map: Dict[str, str] = {}
                        position_id_map: Dict[str, str] = {}
                        for source_pos, s in enumerate(tool_sources, start=1):
                            old_id = str(getattr(s, "id", "") or "")
                            s_dict = (
                                s.model_dump()
                                if hasattr(s, "model_dump")
                                else (s.dict() if hasattr(s, "dict") else s)
                            )
                            ident = get_source_identifier(s_dict)
                            if ident in previous_source_key_to_id:
                                assigned_id = previous_source_key_to_id[ident]
                                s_dict["id"] = assigned_id
                            elif ident in seen_source_ids:
                                existing_src = next(
                                    (existing for existing in sources_list if get_source_identifier(existing) == ident),
                                    None
                                )
                                assigned_id = existing_src.id if existing_src else s_dict.get("id")
                                s_dict["id"] = assigned_id
                            else:
                                seen_source_ids.add(ident)
                                assigned_id = _next_turn_source_id()
                                s_dict["id"] = assigned_id
                                sources_list.append(Source(**s_dict))

                            if hasattr(s, "id"):
                                s.id = assigned_id
                            assigned_id_str = str(assigned_id)
                            if old_id:
                                source_id_map[old_id] = assigned_id_str
                            position_id_map[str(source_pos)] = assigned_id_str

                        # Sincronizar el contenido del ToolMessage (out_str) con los nuevos IDs asignados
                        if _auto_oo_source is not None:
                            _oo_tag = (
                                f"[Contexto [{_auto_oo_source.id}] (Documento OnlyOffice (Nube)) - "
                                f"{_auto_oo_source.title} — cita esta fuente como [{_auto_oo_source.id}]]\n\n"
                            )
                            if isinstance(out_str, str):
                                out_str = _oo_tag + out_str
                            elif isinstance(out_str, list):
                                for _blk in out_str:
                                    if isinstance(_blk, dict) and _blk.get("type") == "text":
                                        _blk["text"] = _oo_tag + str(_blk.get("text") or "")
                                        break
                        elif tool_sources:
                            if isinstance(out, ToolOutputWithSources) and "Contexto [" in getattr(out, "context_for_llm", ""):
                                out_str = format_context_with_sources(tool_sources)
                            elif isinstance(out, dict) and "Contexto [" in str(out.get("context_for_llm", "")):
                                out_str = format_context_with_sources(tool_sources)
                            elif source_id_map or position_id_map:
                                if isinstance(out_str, str):
                                    out_str = remap_citation_labels_in_text(
                                        out_str,
                                        source_id_map,
                                        position_id_map,
                                    )

                        is_doc_reading_tool = (
                            tool_name in (
                                "read_onlyoffice_document",
                                "read_onlyoffice_document_tool",
                                "get_document_content_tool",
                                "get_analysis_detail",
                            )
                            or (
                                tool_name == "local_file_navigator"
                                and str((tool_args or {}).get("action", "")).lower() == "read"
                            )
                            or ("onlyoffice" in str(tool_name).lower() and "read" in str(tool_name).lower())
                        )

                        notify_ws_async(
                            {
                                "type": "tool_end",
                                "taskId": task_id,
                                "tool_name": tool_name,
                                "status": "success",
                                "result": (
                                    (out_str if isinstance(out_str, str) else json.dumps(out_str, ensure_ascii=False))
                                    if is_doc_reading_tool
                                    else (
                                        out_str[:1500]
                                        if isinstance(out_str, str)
                                        else json.dumps(out_str, ensure_ascii=False)[:1500]
                                    )
                                ),
                                "sources": [
                                    s.model_dump() if hasattr(s, "model_dump") else (s.dict() if hasattr(s, "dict") else s)
                                    for s in tool_sources
                                ],
                            }
                        )
                        # Traza síncrona para persistencia ante interrupción:
                        # preserva el workflow de herramientas aunque se corte el stream.
                        try:
                            _trace_txt = (
                                out_str[:500]
                                if isinstance(out_str, str)
                                else json.dumps(out_str, ensure_ascii=False)[:500]
                            )
                        except Exception:
                            _trace_txt = ""
                        track_partial_chunk(
                            str(task_id) if task_id else None,
                            tool_trace=f"[tool:{tool_name}:success] {_trace_txt}",
                        )
                        # [SAFETY] Evitar payload gigante en ToolMessage (base64/texto masivo).
                        # Las herramientas de lectura de documentos (ej. OnlyOffice, RAG) NO deben truncarse
                        # para permitir que el agente analice y procese documentos completos sin pérdida de contenido.
                        if not is_doc_reading_tool:
                            if isinstance(out_str, str) and len(out_str) > 5000:
                                out_str = out_str[:4000] + "\n...[contenido truncado por seguridad de contexto]"
                            elif isinstance(out_str, list):
                                _safe_blocks = []
                                for _b in out_str:
                                    if isinstance(_b, str) and len(_b) > 5000:
                                        _safe_blocks.append(_b[:4000] + "...[truncado]")
                                    elif isinstance(_b, dict) and _b.get("type") == "text" and isinstance(_b.get("text"), str) and len(_b["text"]) > 5000:
                                        _b = dict(_b)
                                        _b["text"] = _b["text"][:4000] + "...[truncado]"
                                        _safe_blocks.append(_b)
                                    else:
                                        _safe_blocks.append(_b)
                                out_str = _safe_blocks
                        logger.error(f"EXEC DEBUG pre-collect type={type(out_str).__name__} len={len(str(out_str))} islist={isinstance(out_str,list)} img_count={sum(1 for x in (out_str if isinstance(out_str,list) else []) if isinstance(x,dict) and x.get('type')=='image_url')}")
                        _collected_image_blocks = []
                        # Recolección amplia: cualquier estructura que contenga image_url / base64
                        def _find_images(obj):
                            found = []
                            if isinstance(obj, dict):
                                if obj.get("type") in ("image", "image_url") or (isinstance(obj.get("url"), str) and "base64" in obj.get("url", "")):
                                    if "url" in obj:
                                        found.append({"type":"image_url","image_url":{"url": obj["url"], "detail":"auto"}})
                                for v in obj.values():
                                    found.extend(_find_images(v))
                            elif isinstance(obj, list) or isinstance(obj, tuple):
                                for it in obj:
                                    found.extend(_find_images(it))
                            elif isinstance(obj, str) and obj.startswith("data:image") and "base64" in obj:
                                found.append({"type":"image_url","image_url":{"url": obj, "detail":"auto"}})
                            return found
                        _collected_image_blocks = _find_images(out_str)
                        _collected_image_blocks = list({id(x): x for x in _collected_image_blocks}.values())
                        if _collected_image_blocks:
                            global _PENDING_SCREENSHOT_IMAGES
                            _PENDING_SCREENSHOT_IMAGES.extend(_collected_image_blocks)
                            # Preservar el contenido de texto y tablas si la herramienta produjo texto además de imágenes
                            _text_parts = []
                            if isinstance(out_str, list):
                                for b in out_str:
                                    if isinstance(b, dict) and b.get("type") == "text":
                                        _text_parts.append(b.get("text", ""))
                                    elif isinstance(b, str) and not b.startswith("data:image"):
                                        _text_parts.append(b)
                            elif isinstance(out_str, str) and not out_str.startswith("data:image"):
                                _text_parts.append(out_str)

                            if _text_parts:
                                out_str = "\n".join(_text_parts) + f"\n\n[Se adjuntaron {len(_collected_image_blocks)} imagen(es) del documento para tu inspección visual]"
                            else:
                                out_str = "[Captura de pantalla o imagen adjunta para análisis visual]"
                        tool_msg = ToolMessage(content=out_str, tool_call_id=tool_id)
                        if _collected_image_blocks:
                            tool_msg.additional_kwargs["image_blocks"] = _collected_image_blocks
                        if tool_sources:
                            tool_msg.additional_kwargs["sources"] = [
                                s.model_dump() if hasattr(s, "model_dump") else (s.dict() if hasattr(s, "dict") else s)
                                for s in tool_sources
                            ]
                        return tool_msg

                    except asyncio.TimeoutError:
                        logger.error(
                            f"Timeout ({TOOL_EXECUTION_TIMEOUT:.0f}s) ejecutando '{tool_name}'"
                        )
                        err_msg = (
                            f"Error ejecutando '{tool_name}': la herramienta superó el límite de "
                            f"{TOOL_EXECUTION_TIMEOUT:.0f}s y fue cancelada. "
                            "Si es una herramienta MCP de navegador (Playwright), revisa que el "
                            "navegador pueda arrancar en este entorno."
                        )
                        track_partial_chunk(
                            str(task_id) if task_id else None,
                            tool_trace=f"[tool:{tool_name}:timeout] {err_msg[:500]}",
                        )
                        notify_ws_async(
                            {
                                "type": "tool_end",
                                "taskId": task_id,
                                "tool_name": tool_name,
                                "status": "error",
                                "result": err_msg,
                                "error": True,
                            }
                        )
                        return ToolMessage(content=err_msg, tool_call_id=tool_id)

                    except Exception as t_err:
                        logger.error(f"Error ejecutando '{tool_name}': {t_err}", exc_info=True)
                        err_msg = f"Error ejecutando '{tool_name}': {str(t_err)}"
                        track_partial_chunk(
                            str(task_id) if task_id else None,
                            tool_trace=f"[tool:{tool_name}:error] {err_msg[:500]}",
                        )
                        notify_ws_async(
                            {
                                "type": "tool_end",
                                "taskId": task_id,
                                "tool_name": tool_name,
                                "status": "error",
                                "result": err_msg,
                                "error": True,
                            }
                        )
                        return ToolMessage(content=err_msg, tool_call_id=tool_id)

                global _PENDING_SCREENSHOT_IMAGES
                try:
                    _PENDING_SCREENSHOT_IMAGES.clear()
                except NameError:
                    _PENDING_SCREENSHOT_IMAGES = []
                global _PENDING_RAW_TOOL_OUTPUTS
                try:
                    _PENDING_RAW_TOOL_OUTPUTS.clear()
                except NameError:
                    _PENDING_RAW_TOOL_OUTPUTS = []
                # Ejecutar todas las herramientas concurrentemente
                tool_results = await asyncio.gather(
                    *[_execute_single(tc) for tc in valid_tool_calls],
                    return_exceptions=False,
                )
                collected_images = []
                for _raw in _PENDING_RAW_TOOL_OUTPUTS:
                    def _find_images2(obj):
                        found = []
                        if isinstance(obj, dict):
                            # MCP ImageContent style
                            if obj.get("type") in ("image", "ImageContent") or (obj.get("type") == "image_url"):
                                data = obj.get("data") or obj.get("base64") or None
                                mu = obj.get("mimeType") or obj.get("mime_type") or "image/png"
                                if data:
                                    found.append({"type":"image_url","image_url":{"url": f"data:{mu};base64,{data}", "detail":"auto"}})
                            url = obj.get("url")
                            if isinstance(url, str) and url.startswith("data:image"):
                                found.append({"type":"image_url","image_url":{"url": url, "detail":"auto"}})
                            for v in obj.values():
                                found.extend(_find_images2(v))
                        elif isinstance(obj, (list, tuple)):
                            for it in obj:
                                found.extend(_find_images2(it))
                        elif isinstance(obj, str) and obj.startswith("data:image") and "base64" in obj:
                            found.append({"type":"image_url","image_url":{"url": obj, "detail":"auto"}})
                        return found
                    collected_images.extend(_find_images2(_raw))
                # Fallback: si no se capturaron imágenes desde las salidas crudas,
                # reutilizar las image_blocks preservadas en ToolMessage.additional_kwargs.
                if not collected_images:
                    for _tr in tool_results:
                        _ak = getattr(_tr, "additional_kwargs", {}) or {}
                        for _blk in _ak.get("image_blocks", []) or []:
                            if isinstance(_blk, dict) and _blk.get("type") == "image_url":
                                collected_images.append(_blk)
                # dedupe
                seen=set(); uniq=[]
                for x in collected_images:
                    u=x.get("image_url",{}).get("url")
                    if u not in seen:
                        seen.add(u); uniq.append(x)
                collected_images=uniq

                for t_res in tool_results:
                    messages.append(t_res)

                logger.error(f"COLLECTED DEBUG n={len(collected_images)} kinds={[type(getattr(t,'content',None)).__name__ for t in tool_results]} ak={ [getattr(t,'additional_kwargs',{}) for t in tool_results]}")
                # Comprimir imágenes (PNG gigantes) a JPEG razonable para el LLM
                for _img in collected_images:
                    try:
                        _iu = _img.get("image_url", {})
                        _url = _iu.get("url", "")
                        if _url.startswith("data:") and ";base64," in _url:
                            _mime, _b64 = _url.split(";base64,", 1)
                            import base64 as _b64mod
                            import io as _io
                            from PIL import Image as _PILImage
                            _raw = _b64mod.b64decode(_b64)
                            _im = _PILImage.open(_io.BytesIO(_raw))
                            _im = _im.convert("RGB")
                            if _im.width > 1280:
                                _ratio = 1280 / _im.width
                                _im = _im.resize((1280, int(_im.height * _ratio)))
                            _buf = _io.BytesIO()
                            _im.save(_buf, format="JPEG", quality=75)
                            _new_b64 = _b64mod.b64encode(_buf.getvalue()).decode("ascii")
                            _iu["url"] = f"data:image/jpeg;base64,{_new_b64}"
                            _iu["detail"] = _iu.get("detail", "auto")
                    except Exception:
                        pass

                if collected_images:
                    _eff_model = getattr(llm, "model_name", None) or getattr(llm, "model", None)
                    if is_multimodal_model(_eff_model):
                        logger.info(f"Enviando {len(collected_images)} imágenes al modelo multimodal ({_eff_model}).")
                        messages.append(
                            HumanMessage(
                                content=[{"type": "text", "text": "Imágenes adjuntas del resultado de la herramienta para tu inspección visual:"}]
                                + collected_images
                            )
                        )
                    else:
                        logger.info(f"Modelo {_eff_model} no es multimodal; omitiendo envío directo de bloques de imagen al contexto.")

                # Siguiente turno para que el LLM sintetice los resultados
                continue

            else:
                # No hay llamadas a herramientas -> Respuesta final completada
                sources_dump, referenced_sources_dump = _build_turn_sources_payload(full_ai_content)
                additional_kwargs: Dict[str, Any] = {}
                if active_model_name:
                    additional_kwargs["model_name"] = active_model_name
                if full_reasoning_content:
                    additional_kwargs["reasoning"] = full_reasoning_content
                if sources_dump:
                    additional_kwargs["sources"] = sources_dump
                if referenced_sources_dump:
                    additional_kwargs["referenced_sources"] = referenced_sources_dump

                final_ai_message = AIMessage(
                    content=full_ai_content,
                    additional_kwargs=additional_kwargs,
                )
                messages.append(final_ai_message)
                break

        # Si se agotaron los loops máximos o el presupuesto de tokens sin mensaje final, forzar síntesis sin herramientas
        if final_ai_message is None:
            if budget_exceeded:
                logger.warning(
                    f"⚠️ NativeAgentRunner: Sintetizando respuesta final tras alcanzar presupuesto "
                    f"({budget_tracker.cumulative_input_tokens}/{budget_tracker.max_turn_token_budget} tokens, "
                    f"compactaciones={budget_tracker.compactions_performed}, tokens_ahorrados={budget_tracker.total_tokens_saved})."
                )
            else:
                logger.warning(
                    f"⚠️ NativeAgentRunner: Se alcanzaron las {max_loops} iteraciones máximas. Forzando síntesis."
                )
            cleaned_history = (
                last_messages_for_llm
                if last_messages_for_llm is not None
                else [m for m in messages if not isinstance(m, SystemMessage)]
            )
            closing_instruction = HumanMessage(
                content=(
                    "Has alcanzado el límite de presupuesto/iteraciones para este turno. "
                    "Sintetiza ahora la mejor respuesta final posible utilizando únicamente la "
                    "evidencia ya recopilada, conservando las citas [N] cuando correspondan y sin invocar más herramientas."
                ),
                additional_kwargs={"role": "turn_budget_closing"},
            )
            synth_messages = [system_message] + cleaned_history + [closing_instruction]
            try:
                synth_ai = await llm.ainvoke(synth_messages)
                if isinstance(synth_ai, AIMessage):
                    _synth_text = extract_text_content(synth_ai.content) or ""
                    sources_dump, referenced_sources_dump = _build_turn_sources_payload(_synth_text)
                    if active_model_name:
                        synth_ai.additional_kwargs["model_name"] = active_model_name
                    if sources_dump:
                        synth_ai.additional_kwargs["sources"] = sources_dump
                    if referenced_sources_dump:
                        synth_ai.additional_kwargs["referenced_sources"] = referenced_sources_dump
                    messages.append(synth_ai)
                    final_ai_message = synth_ai
                    final_text = extract_text_content(synth_ai.content)
                    if final_text:
                        track_partial_chunk(
                            str(task_id) if task_id else None,
                            text_delta=final_text,
                        )
                        notify_ws_async(
                            {
                                "type": "stream_chunk",
                                "thread_id": thread_id,
                                "taskId": task_id,
                                "chunk": final_text,
                                "full_text": final_text,
                                "model_name": active_model_name,
                            }
                        )
            except Exception as synth_err:
                logger.error(f"❌ Error generando síntesis final del agente: {synth_err}")

        _final_text_for_sources = ""
        if final_ai_message:
            _final_text_for_sources = extract_text_content(final_ai_message.content) or ""

        # P4: Registrar trayectoria exitosa en background (cero bloqueo de respuesta)
        if (
            final_ai_message is not None
            and getattr(settings, "plan_cache_enabled", True)
            and account_id
            and user_message_text
        ):
            _last_human_idx = -1
            for _idx, _m in enumerate(messages):
                if isinstance(_m, HumanMessage) and not (getattr(_m, "additional_kwargs", None) or {}).get("role"):
                    _last_human_idx = _idx
            _turn_msgs_snapshot = list(messages[_last_human_idx + 1 :]) if _last_human_idx >= 0 else list(messages)
            _loops_snapshot = max(1, loop_count)
            _min_steps = getattr(settings, "plan_cache_min_tool_steps", 2)

            async def _bg_record_plan_trajectory():
                try:
                    from core.plan_cache import get_plan_cache

                    await get_plan_cache().record_trajectory(
                        user_message=user_message_text,
                        turn_messages=_turn_msgs_snapshot,
                        account_id=str(account_id),
                        workspace_id=str(workspace_id) if workspace_id else None,
                        loops_used=_loops_snapshot,
                        min_tool_steps=_min_steps,
                    )
                except Exception as _rec_err:
                    logger.debug(f"Plan cache background record fail-open: {_rec_err}")

            try:
                asyncio.create_task(_bg_record_plan_trajectory())
            except Exception as _task_err:
                logger.debug(f"No se pudo lanzar tarea de plan cache: {_task_err}")

        sources_dump, referenced_sources_dump = _build_turn_sources_payload(_final_text_for_sources)
        # Emitir estado final estructurado compatible con api/chat.py
        yield {
            "generateResponse": {
                "messages": messages,
                "account_id": account_id,
                "thread_id": thread_id,
                "task_id": task_id,
                "sources": sources_dump,
                "referenced_sources": referenced_sources_dump,
            }
        }


# ==============================================================================
# SINGLETON DEL AGENTE Y PUNTO DE ENTRADA
# ==============================================================================

_native_agent_singleton: Optional[NativeAgentRunner] = None


def get_langgraph_agent() -> NativeAgentRunner:
    """
    Retorna la instancia singleton del agente de KAI.
    Conserva el nombre histórico 'get_langgraph_agent' para compatibilidad total
    con api/chat.py y otros módulos del sistema.
    """
    global _native_agent_singleton
    if _native_agent_singleton is None:
        logger.info("⚡ Inicializando FastNativeAgentRunner...")
        _native_agent_singleton = NativeAgentRunner()
    return _native_agent_singleton


get_native_agent = get_langgraph_agent


# ==============================================================================
# HEARTBEAT PERSONALIZADO DEL USUARIO
# ==============================================================================


async def run_custom_user_heartbeat(
    account_id: str,
    heartbeat_id: Optional[str] = None,
    heartbeat_name: Optional[str] = None,
    instructions: Optional[str] = None,
    workspace_id: Optional[str] = None,
    allowed_tools: Optional[list] = None,
) -> str:
    """
    Ejecuta un ciclo de Heartbeat Personalizado en segundo plano para el usuario.
    Recupera nombre e instrucciones de la base de datos si no se proporcionan directamente.
    """
    # 1. Si tenemos heartbeat_id pero faltan nombre o instrucciones, buscarlos en CustomHeartbeat
    if heartbeat_id and (not heartbeat_name or not instructions):
        try:
            hb_uuid = uuid.UUID(heartbeat_id)
            async with DBSession(SessionLocal) as db:
                hb = await db.get(CustomHeartbeat, hb_uuid)
                if hb:
                    heartbeat_name = heartbeat_name or hb.name
                    instructions = instructions or hb.instructions
                    if allowed_tools is None:
                        allowed_tools = hb.allowed_tools
        except Exception as e:
            logger.warning(f"No se pudo cargar CustomHeartbeat {heartbeat_id}: {e}")

    # 2. Si no hay heartbeat_id ni instrucciones, intentar cargar de la cuenta (modo legacy)
    if not heartbeat_id and not instructions:
        try:
            account_uuid = uuid.UUID(account_id)
            async with DBSession(SessionLocal) as db:
                account = await db.get(Account, account_uuid)
                if account and account.custom_heartbeat_instructions:
                    instructions = account.custom_heartbeat_instructions
                    heartbeat_name = heartbeat_name or "Heartbeat Personalizado"
                    heartbeat_id = f"legacy_{account_id[:8]}"
                    if allowed_tools is None:
                        allowed_tools = account.custom_heartbeat_allowed_tools or []
        except Exception as e:
            logger.warning(f"No se pudo cargar configuración de heartbeat legacy para cuenta {account_id}: {e}")

    if not instructions:
        return "No hay heartbeat personalizado configurado o faltan instrucciones."

    heartbeat_name = heartbeat_name or "Heartbeat Personalizado"
    heartbeat_id = heartbeat_id or f"default_{account_id[:8]}"

    # Si hay herramientas restringidas, anexar regla a las instrucciones
    effective_instructions = instructions
    if allowed_tools:
        effective_instructions += (
            f"\n\nATENCIÓN: Para esta tarea, SOLO tienes permitido utilizar las siguientes herramientas: "
            f"{', '.join(allowed_tools)}. Limita tu ejecución a estas capacidades."
        )

    logger.info(f"Iniciando ciclo de heartbeat '{heartbeat_name}' ({heartbeat_id}) para cuenta {account_id}...")
    agent_app = get_native_agent()

    thread_id = await get_or_create_specific_heartbeat_thread(
        account_id, heartbeat_id, heartbeat_name
    )

    initial_human_message = HumanMessage(
        content=(
            f"--- INSTRUCCIÓN DE HEARTBEAT PERSONALIZADO: '{heartbeat_name}' ---\n"
            f"{effective_instructions}\n"
            f"REGLA: Ejecuta las acciones necesarias proactivamente usando tus herramientas."
        )
    )

    initial_state: AgentState = {
        "messages": [initial_human_message],
        "account_id": account_id,
        "task_id": f"hb_{uuid.uuid4().hex[:8]}",
        "telegram_id": None,
        "workspace_id": workspace_id,
        "rag_context": None,
        "sources": [],
        "thread_id": thread_id,
        "context": {
            "type": "custom_heartbeat",
            "heartbeat_id": heartbeat_id,
            "heartbeat_name": heartbeat_name,
        },
        "loop_count": 0,
        "turn_count": 0,
    }

    try:
        final_state = await agent_app.ainvoke(initial_state)
        final_messages = (
            final_state.get("generateResponse", {}).get("messages", [])
            if final_state
            else []
        )
        final_ai = next(
            (m for m in reversed(final_messages) if isinstance(m, AIMessage)), None
        )
        if final_ai:
            return f"Heartbeat '{heartbeat_name}' completado: {extract_text_content(final_ai.content)[:200]}..."
        return "Heartbeat completado sin respuesta explícita."
    except Exception as e:
        logger.error(f"Error en run_custom_user_heartbeat: {e}", exc_info=True)
        return f"Error: {e}"
