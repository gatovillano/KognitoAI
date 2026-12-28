# core/conversational_memory_extractor.py

"""
Extracción periódica de unidades de conocimiento hacia el Grafo de Conocimiento.

Cada N turnos de una conversación (`settings.auto_memory_turn_interval`), este módulo:
  1. Toma la ventana deslizante de los últimos N turnos (usuario + asistente).
  2. Filtra ventanas triviales (saludos, confirmaciones cortas) para evitar llamadas innecesarias.
  3. Invoca al LLM rápido (`purpose="fast"`) con un prompt estructurado para extraer
     unidades de conocimiento cohesionadas (no micro-hechos aislados): decisiones,
     proyectos, preferencias, relaciones y aprendizajes con su contexto.
  4. Clasifica entidades con una taxonomía rica (PERSON, PROJECT, TECHNOLOGY,
     ORGANIZATION, GOAL, DECISION, PREFERENCE, etc.) y relaciones semánticas
     específicas (USES, DEPENDS_ON, LEADS, DECIDED, PREFERS, PART_OF...).
  5. Deduplica semánticamente contra el propio lote y contra memorias ya existentes en
     PostgreSQL/pgvector (`langchain_pg_embedding`) usando similitud coseno.
  6. Persiste las memorias nuevas mediante `add_memory_to_vector_db(...)`.
  7. Dispara `schedule_memory_graph_processing(account_id)` para crear los nodos `MEMORY`,
     relaciones semánticas `MEMORY_*`, hubs de entidades tipadas y enlaces `MEMORY_MENTIONS`
     en Neo4j.
"""

import asyncio
import json
import logging
import re
from math import sqrt
from typing import Any, Dict, List, Optional, Sequence, Tuple

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from sqlalchemy import text

from core.config import settings
from core.database import SessionLocal
from core.llm_manager import get_llm_for_user
from core.memory_manager import add_memory_to_vector_db
from core.memory_taxonomy import (
    VALID_ENTITY_TYPES,
    VALID_MEMORY_CATEGORIES,
    format_entity_types_prompt,
    format_memory_categories_prompt,
    format_relation_types_prompt,
    normalize_entity_type,
    normalize_memory_category,
    normalize_relation_type,
)
from utils.db_session import DBSession
from utils.embeddings import get_embedding_model

logger = logging.getLogger(__name__)

# Tipos de memoria compatibles con `knowledge_graph/memory_graph_processor.py`
VALID_MEMORY_TYPES = {
    "user_memory_proactive_llm",
    "agent_memory",
    "user_memory",
}

VALID_CATEGORIES = set(VALID_MEMORY_CATEGORIES)

# Lock por hilo para evitar extracciones concurrentes duplicadas en el mismo hilo
_thread_extraction_locks: Dict[str, asyncio.Lock] = {}
# Registro ligero de ventanas ya procesadas: (thread_id, turn_count)
_processed_turn_windows: set[Tuple[str, int]] = set()
_MAX_TRACKED_WINDOWS = 2000


CONVERSATIONAL_MEMORY_EXTRACTION_PROMPT = f"""Eres un arquitecto de conocimiento a largo plazo para un Grafo de Conocimiento personal.
Analiza ÚNICAMENTE la ventana reciente de conversación proporcionada y construye unidades de conocimiento duraderas, cohesionadas y autosuficientes que merezca la pena recordar y conectar en el grafo.

FILOSOFÍA DE EXTRACCIÓN (IMPORTANTE):
- NO fragmentes una misma idea en varios micro-hechos atómicos. Agrupa los hechos relacionados de la conversación en UNA unidad de conocimiento con su contexto, motivación y consecuencias.
- Cada unidad debe tener 2-4 oraciones claras y autosuficientes, con nombres explícitos (evita pronombres ambiguos como "eso", "él", "el sistema").
- Distingue el tipo de conocimiento: hecho estable, preferencia, decisión, objetivo, proyecto, relación entre personas/equipos, aprendizaje técnico o insight de alto nivel.
- Clasifica las entidades según lo que realmente son en el dominio, no como "CONCEPT" genérico si existe un tipo más preciso.
- Conecta las entidades entre sí con relaciones semánticas específicas y direccionales; evita usar RELATED_TO salvo que ninguna otra relación aplique.

Qué SÍ extraer:
- Hechos personales o profesionales relevantes (rol, ubicación, organización, stack, contexto).
- Preferencias, estilos de trabajo y restricciones duraderas.
- Decisiones, acuerdos, objetivos, proyectos, hitos o bloqueos con su contexto.
- Personas, equipos, organizaciones, productos, tecnologías y sus relaciones.
- Aprendizajes técnicos, metodologías, convenciones o insights que expliquen el porqué de algo.

Qué NO extraer:
- Saludos, agradecimientos, frases de relleno ("Hola", "Gracias", "Ok", "Perfecto").
- Preguntas sueltas sin una afirmación o hecho concreto detrás.
- Información efímera o trivial que no aporta valor futuro.
- Explicaciones genéricas de conocimiento público que dio el asistente (salvo decisiones/acuerdos concretos).

Tipos de entidad válidos (usa EXACTAMENTE uno de estos):
{format_entity_types_prompt()}

Tipos de relación válidos (usa EXACTAMENTE uno de estos; source y target deben ser entidades extraídas):
{format_relation_types_prompt()}

Categorías de unidad de conocimiento válidas (usa EXACTAMENTE una de estas):
{format_memory_categories_prompt()}

Reglas estrictas:
1. Máximo {{max_items}} unidades de conocimiento. Si no hay nada memorable, devuelve {{"memories": []}}.
2. Cada unidad debe incluir `title` breve y descriptivo (3-8 palabras), `content` cohesionado y `topic` canónico corto.
3. Incluye entre 1 y 8 entidades por unidad, con nombre canónico, tipo de la taxonomía y una descripción breve cuando aporte contexto.
4. Incluye las relaciones directas y específicas entre esas entidades (máximo 6). Usa el tipo más preciso de la taxonomía; no inventes relaciones que no se deduzcan del contenido.
5. Usa `memory_type`: "user_memory_proactive_llm" para hechos/preferencias/contexto del usuario y "agent_memory" para conocimiento técnico, decisiones o aprendizajes del asistente.
6. No inventes datos que no estén sustentados en la conversación.
7. Responde EXCLUSIVAMENTE con un objeto JSON válido, sin texto adicional:

```json
{{
  "memories": [
    {{
      "title": "Título breve de la unidad de conocimiento",
      "content": "Unidad de conocimiento cohesionada de 2-4 oraciones con contexto y entidades explícitas.",
      "topic": "Tema canónico corto de 2-4 palabras",
      "category": "fact | preference | goal | decision | person | project | technical | context | event | relationship | insight | task | skill | organization | location | metric",
      "memory_type": "user_memory_proactive_llm | agent_memory",
      "entities": [
        {{"name": "Nombre Canónico", "type": "PERSON | PROJECT | TECHNOLOGY | ORGANIZATION | PRODUCT | TOOL | CONCEPT | METHODOLOGY | LOCATION | EVENT | GOAL | TASK | DECISION | PREFERENCE | SKILL | DOCUMENT | METRIC", "description": "Breve contexto de la entidad"}}
      ],
      "relations": [
        {{"source": "Entidad Origen", "type": "USES", "target": "Entidad Destino", "description": "Relación específica y concisa"}}
      ]
    }}
  ]
}}
```
"""


def should_extract_conversational_memories(
    turn_count: int,
    interval: Optional[int] = None,
    enabled: Optional[bool] = None,
) -> bool:
    """Determina si corresponde ejecutar la extracción periódica en este turno."""
    is_enabled = settings.auto_memory_extraction_enabled if enabled is None else enabled
    if not is_enabled:
        return False

    effective_interval = (
        settings.auto_memory_turn_interval if interval is None else interval
    )
    if effective_interval <= 0 or turn_count <= 0:
        return False

    return turn_count % effective_interval == 0


def _extract_message_text(msg: BaseMessage) -> str:
    """Extrae texto plano de un BaseMessage (soporta contenido string o multimodal)."""
    content = getattr(msg, "content", "")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text":
                text_val = item.get("text")
                if isinstance(text_val, str):
                    parts.append(text_val)
        return "\n".join(p.strip() for p in parts if p and p.strip()).strip()
    return str(content).strip() if content else ""


def _build_window_transcript(
    messages: Sequence[BaseMessage],
    turn_interval: int,
    max_chars_per_msg: int = 1200,
) -> Tuple[str, int]:
    """
    Construye el transcript de los últimos `turn_interval` turnos reales
    (HumanMessage / AIMessage, excluyendo resúmenes internos).

    Returns:
        (transcript_text, total_user_chars)
    """
    real_messages = [
        m
        for m in messages
        if isinstance(m, (HumanMessage, AIMessage))
        and not (
            hasattr(m, "additional_kwargs")
            and isinstance(m.additional_kwargs, dict)
            and m.additional_kwargs.get("role") == "summary"
        )
    ]

    window_size = max(2, turn_interval * 2)
    window = real_messages[-window_size:]

    lines: List[str] = []
    total_user_chars = 0

    for msg in window:
        text_val = _extract_message_text(msg)
        if not text_val:
            continue
        if isinstance(msg, HumanMessage):
            total_user_chars += len(text_val)
            speaker = "Usuario"
        else:
            speaker = "Asistente"

        if len(text_val) > max_chars_per_msg:
            text_val = text_val[:max_chars_per_msg].rstrip() + "..."
        lines.append(f"{speaker}: {text_val}")

    return "\n".join(lines), total_user_chars


def _normalize_extracted_entities(
    raw_entities: Any,
    max_entities: int = 8,
    context: str = "",
) -> List[Dict[str, str]]:
    """Normaliza la lista de entidades extraídas por memoria usando la taxonomía rica."""
    if not isinstance(raw_entities, list):
        return []

    entities: List[Dict[str, str]] = []
    seen_names: set[str] = set()
    for ent in raw_entities:
        if len(entities) >= max_entities:
            break
        description = ""
        raw_type = ""
        if isinstance(ent, str):
            name = " ".join(ent.split()).strip()
        elif isinstance(ent, dict):
            name = " ".join(str(ent.get("name") or "").split()).strip()
            raw_type = str(ent.get("type") or "").strip()
            description = " ".join(str(ent.get("description") or "").split()).strip()[:200]
        else:
            continue

        if len(name) < 2 or len(name) > 80:
            continue
        norm_key = name.lower()
        if norm_key in seen_names or norm_key in {"usuario", "user", "asistente", "assistant", "general"}:
            continue
        ent_type = normalize_entity_type(raw_type, name=name, context=f"{description} {context}")
        seen_names.add(norm_key)
        entry: Dict[str, str] = {"name": name, "type": ent_type}
        if description:
            entry["description"] = description
        entities.append(entry)
    return entities


def _normalize_extracted_relations(raw_relations: Any, max_relations: int = 6) -> List[Dict[str, str]]:
    """Normaliza tripletas explícitas entre entidades extraídas de una memoria."""
    if not isinstance(raw_relations, list):
        return []

    relations: List[Dict[str, str]] = []
    seen_triples: set[Tuple[str, str, str]] = set()
    for rel in raw_relations:
        if len(relations) >= max_relations:
            break
        if not isinstance(rel, dict):
            continue
        source = " ".join(str(rel.get("source") or "").split()).strip()
        target = " ".join(str(rel.get("target") or "").split()).strip()
        rel_type = normalize_relation_type(rel.get("type"))
        description = " ".join(str(rel.get("description") or "").split()).strip()[:200]

        if len(source) < 2 or len(target) < 2 or source.lower() == target.lower():
            continue
        if source.lower() in {"usuario", "user", "asistente", "assistant"} or target.lower() in {
            "usuario",
            "user",
            "asistente",
            "assistant",
        }:
            continue

        triple_key = (source.lower(), rel_type, target.lower())
        if triple_key in seen_triples:
            continue
        seen_triples.add(triple_key)
        relations.append(
            {
                "source": source,
                "type": rel_type,
                "target": target,
                "description": description,
            }
        )
    return relations


def _parse_extracted_memories(
    raw_response: str,
    max_items: int = 5,
) -> List[Dict[str, Any]]:
    """
    Parsea la salida JSON del LLM a una lista normalizada de memorias.
    Soporta objetos estructurados y strings simples (compatibilidad con PROACTIVE_MEMORY_PROMPT).
    """
    if not raw_response or not isinstance(raw_response, str):
        return []

    cleaned = raw_response.strip()
    # Remover bloques ```json ... ```
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    parsed: Any = None
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        # Intentar rescatar el primer objeto JSON {...}
        obj_match = re.search(r"\{[\s\S]*\}", cleaned)
        if obj_match:
            try:
                parsed = json.loads(obj_match.group(0))
            except json.JSONDecodeError:
                parsed = None

    if parsed is None:
        logger.warning("[AUTO-MEMORY] No se pudo parsear JSON del LLM extractor.")
        return []

    raw_items: List[Any] = []
    if isinstance(parsed, dict):
        memories_val = parsed.get("memories")
        if isinstance(memories_val, list):
            raw_items = memories_val
    elif isinstance(parsed, list):
        raw_items = parsed

    normalized: List[Dict[str, Any]] = []
    seen_lower: set[str] = set()

    for item in raw_items:
        if len(normalized) >= max_items:
            break

        entities: List[Dict[str, str]] = []
        relations: List[Dict[str, str]] = []

        title = ""
        if isinstance(item, str):
            content = " ".join(item.split()).strip()
            topic = "general"
            category = "fact"
            memory_type = "user_memory_proactive_llm"
        elif isinstance(item, dict):
            content = " ".join(str(item.get("content") or "").split()).strip()
            topic = " ".join(str(item.get("topic") or "general").split()).strip()[:80] or "general"
            category = normalize_memory_category(item.get("category"))
            raw_type = str(item.get("memory_type") or "user_memory_proactive_llm").strip().lower()
            memory_type = raw_type if raw_type in VALID_MEMORY_TYPES else "user_memory_proactive_llm"
            title = " ".join(str(item.get("title") or "").split()).strip()[:120]
            entities = _normalize_extracted_entities(item.get("entities"), context=f"{title} {content}")
            relations = _normalize_extracted_relations(item.get("relations"))
        else:
            continue

        if len(content) < 8:
            continue

        key = content.lower()
        if key in seen_lower:
            continue
        seen_lower.add(key)

        entry: Dict[str, Any] = {
            "content": content,
            "title": title or topic,
            "topic": topic,
            "category": category,
            "memory_type": memory_type,
            "entities": entities,
            "relations": relations,
        }
        normalized.append(entry)

    return normalized


def _cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = sqrt(sum(a * a for a in vec_a))
    norm_b = sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


async def _is_duplicate_in_db(
    account_id: str,
    embedding_vec: Sequence[float],
    threshold: float,
) -> bool:
    """Verifica si ya existe una memoria semánticamente equivalente en pgvector."""
    try:
        vec_str = "[" + ",".join(f"{float(x):.6f}" for x in embedding_vec) + "]"
        async with DBSession(SessionLocal) as db:
            query = text(
                """
                SELECT 1 - (embedding <=> CAST(:query_embedding AS vector)) AS sim
                FROM langchain_pg_embedding
                WHERE (
                    account_id = CAST(:account_id AS uuid)
                    OR cmetadata->>'account_id' = CAST(:account_id AS text)
                )
                  AND cmetadata->>'type' IN (
                    'user_memory',
                    'user_memory_proactive_llm',
                    'agent_memory',
                    'general_memory',
                    'user_memories'
                  )
                  AND embedding IS NOT NULL
                ORDER BY embedding <=> CAST(:query_embedding AS vector) ASC
                LIMIT 1
                """
            )
            res = await db.execute(
                query,
                {
                    "account_id": str(account_id),
                    "query_embedding": vec_str,
                },
            )
            best_sim = res.scalar_one_or_none()
            return best_sim is not None and float(best_sim) >= threshold
    except Exception as e:
        logger.debug(
            f"[AUTO-MEMORY] Deduplicación en pgvector omitida por error: {e}"
        )
        return False


async def _filter_semantic_duplicates(
    account_id: str,
    candidates: List[Dict[str, str]],
    threshold: float,
) -> List[Dict[str, str]]:
    """Filtra duplicados intra-lote y contra memorias ya almacenadas en BD."""
    if not candidates or threshold <= 0 or threshold > 1.0:
        return candidates

    try:
        embeddings_model = get_embedding_model()
        if not embeddings_model:
            return candidates

        texts = [c["content"] for c in candidates]
        if hasattr(embeddings_model, "aembed_documents"):
            vectors = await embeddings_model.aembed_documents(texts)
        else:
            vectors = await asyncio.to_thread(embeddings_model.embed_documents, texts)
    except Exception as e:
        logger.warning(
            f"[AUTO-MEMORY] No se pudieron generar embeddings para deduplicar: {e}"
        )
        return candidates

    kept: List[Dict[str, str]] = []
    kept_vectors: List[Sequence[float]] = []

    for candidate, vec in zip(candidates, vectors):
        # 1. Deduplicación intra-lote
        if any(_cosine_similarity(vec, prev_vec) >= threshold for prev_vec in kept_vectors):
            logger.debug(
                f"[AUTO-MEMORY] Duplicado intra-lote descartado: '{candidate['content'][:60]}'"
            )
            continue

        # 2. Deduplicación contra memorias existentes en BD
        if await _is_duplicate_in_db(account_id, vec, threshold):
            logger.info(
                f"[AUTO-MEMORY] Memoria ya existente (>= {threshold:.2f}) omitida: '{candidate['content'][:60]}'"
            )
            continue

        kept.append(candidate)
        kept_vectors.append(vec)

    return kept


def _get_thread_lock(thread_id: str) -> asyncio.Lock:
    lock = _thread_extraction_locks.get(thread_id)
    if lock is None:
        lock = asyncio.Lock()
        _thread_extraction_locks[thread_id] = lock
    return lock


async def extract_and_save_conversational_memories(
    account_id: str,
    thread_id: str,
    messages: Sequence[BaseMessage],
    turn_count: int,
    workspace_id: Optional[str] = None,
    telegram_id: Optional[str] = None,
    turn_interval: Optional[int] = None,
    trigger_graph: bool = True,
) -> int:
    """
    Extrae memorias atómicas de la ventana de conversación reciente, las guarda en
    la base vectorial y dispara su integración en el Grafo de Conocimiento (Neo4j).

    Returns:
        Número de memorias nuevas guardadas.
    """
    effective_interval = (
        settings.auto_memory_turn_interval if turn_interval is None else turn_interval
    )
    window_key = (str(thread_id), int(turn_count))

    lock = _get_thread_lock(str(thread_id))
    async with lock:
        if window_key in _processed_turn_windows:
            logger.debug(
                f"[AUTO-MEMORY] Ventana {window_key} ya procesada. Omitiendo."
            )
            return 0

        if len(_processed_turn_windows) >= _MAX_TRACKED_WINDOWS:
            _processed_turn_windows.clear()
        _processed_turn_windows.add(window_key)

        try:
            transcript, total_user_chars = _build_window_transcript(
                messages=messages,
                turn_interval=effective_interval,
            )
            if not transcript or total_user_chars < settings.auto_memory_min_chars:
                logger.debug(
                    f"[AUTO-MEMORY] Hilo {thread_id} turno {turn_count}: ventana demasiado breve "
                    f"({total_user_chars} chars usuario < {settings.auto_memory_min_chars}). Omitiendo."
                )
                return 0

            llm = await get_llm_for_user(account_id, purpose="fast")
            if not llm:
                logger.warning(
                    f"[AUTO-MEMORY] No hay LLM rápido disponible para cuenta {account_id}."
                )
                return 0

            prompt = (
                CONVERSATIONAL_MEMORY_EXTRACTION_PROMPT.replace(
                    "{max_items}", str(settings.auto_memory_max_per_window)
                )
                + f"\n\nConversación reciente (últimos {effective_interval} turnos):\n{transcript}"
            )

            logger.info(
                f"[AUTO-MEMORY] Evaluando ventana de {effective_interval} turnos "
                f"(turno {turn_count}) para hilo {thread_id}..."
            )
            res = None
            last_err: Optional[Exception] = None
            for attempt in range(3):
                try:
                    res = await llm.ainvoke(prompt)
                    last_err = None
                    break
                except Exception as invoke_err:
                    last_err = invoke_err
                    err_str = str(invoke_err).lower()
                    is_rate_limit = (
                        "ratelimit" in type(invoke_err).__name__.lower()
                        or "rate limit" in err_str
                        or "429" in err_str
                    )
                    if is_rate_limit and attempt < 2:
                        wait_s = 3 * (attempt + 1) ** 2  # 3s, 12s
                        logger.warning(
                            f"⚠️ [AUTO-MEMORY] Rate limit en hilo {thread_id} (turno {turn_count}). "
                            f"Reintentando en {wait_s}s ({attempt + 1}/3)..."
                        )
                        await asyncio.sleep(wait_s)
                        continue
                    raise

            if last_err is not None or res is None:
                return 0
            raw_text = (
                _extract_message_text(res)
                if isinstance(res, BaseMessage)
                else (str(res.content) if hasattr(res, "content") else str(res))
            )

            candidates = _parse_extracted_memories(
                raw_text,
                max_items=settings.auto_memory_max_per_window,
            )
            if not candidates:
                logger.info(
                    f"[AUTO-MEMORY] Hilo {thread_id} turno {turn_count}: sin memorias relevantes."
                )
                return 0

            unique_memories = await _filter_semantic_duplicates(
                account_id=account_id,
                candidates=candidates,
                threshold=settings.auto_memory_dedup_threshold,
            )
            if not unique_memories:
                logger.info(
                    f"[AUTO-MEMORY] Hilo {thread_id} turno {turn_count}: "
                    f"todas las {len(candidates)} memorias ya existían."
                )
                return 0

            saved_count = 0
            for mem in unique_memories:
                extra_meta: Dict[str, Any] = {}
                if mem.get("title"):
                    extra_meta["title"] = mem["title"]
                if mem.get("entities"):
                    extra_meta["entities"] = mem["entities"]
                if mem.get("relations"):
                    extra_meta["relations"] = mem["relations"]

                add_kwargs: Dict[str, Any] = {
                    "account_id": account_id,
                    "content": mem["content"],
                    "type": mem["memory_type"],
                    "workspace_id": workspace_id,
                    "topic": mem["topic"],
                    "category": mem["category"],
                    "telegram_id": telegram_id,
                    "thread_id": thread_id,
                }
                if extra_meta:
                    add_kwargs["extra_metadata"] = extra_meta

                await add_memory_to_vector_db(**add_kwargs)
                saved_count += 1

            if trigger_graph:
                logger.info(
                    f"🧠 [AUTO-MEMORY] {saved_count} memoria(s) guardada(s) del hilo {thread_id} "
                    f"(turno {turn_count}). Disparando integración al Grafo de Conocimiento..."
                )

                from knowledge_graph.memory_graph_processor import (
                    schedule_memory_graph_processing,
                )

                await schedule_memory_graph_processing(account_id=account_id)
            else:
                logger.info(
                    f"🧠 [AUTO-MEMORY] {saved_count} memoria(s) guardada(s) del hilo {thread_id} "
                    f"(turno {turn_count}) [grafo diferido]."
                )
            return saved_count

        except Exception as e:
            logger.error(
                f"❌ [AUTO-MEMORY] Error extrayendo memorias del hilo {thread_id} "
                f"(turno {turn_count}): {e}",
                exc_info=True,
            )
            return 0
