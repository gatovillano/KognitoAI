# knowledge_graph/memory_graph_processor.py

"""
Módulo para procesar memorias del agente en un grafo de conocimiento.
Las memorias se procesan con una metodología inteligente dedicada:
  - Cada memoria es un nodo atómico con tipo correcto (USER_MEMORY, AGENT_MEMORY, etc.)
  - Extracción estructurada de entidades canónicas (PERSON, PROJECT, TECHNOLOGY, etc.)
    y relaciones explícitas entre entidades desde el contenido de las memorias
  - Resolución y reutilización de entidades existentes en Neo4j dentro del mismo workspace
    (conectando conversaciones con documentos y memorias previas vía hubs semánticos)
  - Relaciones semánticas entre memorias tanto intra-lote como cross-lote contra memorias
    históricas en pgvector, combinando similitud vectorial + entidades compartidas +
    señales léxicas/metadatos y clasificación LLM con filtro de falsos positivos (NONE)
"""

import asyncio
import hashlib
import json
import logging
import re
import unicodedata
from datetime import datetime
from math import sqrt
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import bindparam, text

from core.config import settings
from core.database import SessionLocal
from knowledge_graph.graph_database import GraphDB
from knowledge_graph.graph_integration import GraphIntegration
from core.memory_taxonomy import (
    VALID_ENTITY_TYPES,
    format_entity_types_prompt,
    format_relation_types_prompt,
    normalize_entity_type,
    normalize_relation_type,
)
from knowledge_graph.neo4j_adapter import Neo4jAdapter
from utils.db_session import DBSession
from utils.embeddings import get_embedding_model

# Vocabulario controlado de relaciones entre memorias.
# Todos con prefijo MEMORY_ para distinguirlos de relaciones de documentos.
MEMORY_RELATION_TYPES = {
    "MEMORY_COMPLEMENTA":        "Las memorias se complementan mutuamente y aportan piezas distintas de un mismo contexto o sistema",
    "MEMORY_REFUERZA":           "Una memoria refuerza, confirma o corrobora lo afirmado en la otra",
    "MEMORY_ACTUALIZA":          "Una memoria actualiza, refina o reemplaza una decisión, preferencia o estado previo de la otra",
    "MEMORY_CONTRADICE":         "Las memorias presentan información contradictoria o en tensión",
    "MEMORY_CAUSA":              "Una memoria describe la causa o motivación de lo que relata la otra",
    "MEMORY_CONSECUENCIA":       "Una memoria describe el efecto o consecuencia de lo relatado en la otra",
    "MEMORY_SECUENCIA":          "Las memorias describen eventos o pasos en secuencia temporal",
    "MEMORY_CONTEXTO":           "Una memoria provee contexto general o marco para entender la otra",
    "MEMORY_PREGUNTA_RESPUESTA": "Una memoria plantea una incógnita/problema que la otra resuelve",
    "MEMORY_MISMO_TEMA":         "Las memorias abordan el mismo proyecto, entidad o tema desde distintos ángulos",
    "MEMORY_RELATED":            "Relación semántica relevante general cuando no aplica una más específica",
}

SUPPORTED_MEMORY_TYPES: Tuple[str, ...] = (
    "user_memory",
    "user_memory_proactive_llm",
    "agent_memory",
    "chat_summary",
    "thread_summary",
    "general_memory",
    "user_memories",
)

VALID_EXTRACTED_ENTITY_TYPES: Set[str] = set(VALID_ENTITY_TYPES)

# Stopwords básicas ES/EN para filtrado léxico de entidades y palabras clave
_STOPWORDS: Set[str] = {
    "para", "como", "este", "esta", "esto", "estos", "estas", "pero", "porque",
    "cuando", "donde", "sobre", "entre", "desde", "hasta", "hacia", "según",
    "tiene", "tienen", "hacer", "hace", "puede", "pueden", "debe", "deben",
    "usuario", "user", "asistente", "assistant", "memoria", "memory", "general",
    "conversación", "conversacion", "resumen", "tema", "datos", "información",
    "informacion", "sistema", "proyecto", "prefiere", "quiere", "usa", "usar",
    "with", "that", "this", "from", "have", "will", "about", "into", "their",
    "todo", "toda", "todos", "todas", "cada", "otro", "otra", "otros", "otras",
    "mismo", "misma", "algo", "nada", "muy", "más", "menos", "también", "tambien",
}

# Configuración del logger
logger = logging.getLogger(__name__)

# Umbral de memorias para procesar en un lote
MEMORY_PROCESSING_THRESHOLD = 1

# Tamaño de lote por iteración
MEMORY_BATCH_LIMIT = 100

# Máximo de enlaces MEMORY_* nuevos por memoria para mantener topología limpia (sin hairballs)
MAX_MEMORY_LINKS_PER_NODE = 5

# Lock para evitar condiciones de carrera al procesar lotes
processing_lock = asyncio.Lock()

MEMORY_NODE_TYPE_MAP = {
    "user_memory": "USER_MEMORY",
    "user_memories": "USER_MEMORY",
    "user_memory_proactive_llm": "USER_MEMORY_PROACTIVE_LLM",
    "agent_memory": "AGENT_MEMORY",
    "chat_summary": "CHAT_SUMMARY",
    "thread_summary": "CHAT_SUMMARY",
    "general_memory": "GENERAL_MEMORY",
}


def _parse_metadata_dict(raw_meta: Any) -> Dict[str, Any]:
    if isinstance(raw_meta, dict):
        return raw_meta
    if isinstance(raw_meta, str) and raw_meta.strip():
        try:
            parsed = json.loads(raw_meta)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}
    return {}


def _normalize_workspace_id(ws_id: Any) -> str:
    if ws_id is None:
        return ""
    val = str(ws_id).strip()
    if not val or val.lower() in {"none", "null", "undefined"}:
        return ""
    return val


def _strip_accents(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def _normalize_entity_key(name: str) -> str:
    """Clave canónica insensible a mayúsculas/acentos/puntuación para resolución de entidades."""
    folded = _strip_accents((name or "").strip().lower())
    folded = re.sub(r"[^\w\s]", " ", folded)
    folded = re.sub(r"\s+", " ", folded).strip()
    return folded


def _slugify_entity_name(name: str) -> str:
    key = _normalize_entity_key(name)
    slug = re.sub(r"\s+", "_", key).strip("_")
    return slug or "unknown"


def _build_scoped_entity_id(name: str, account_id: str, workspace_id: str) -> str:
    """
    Genera un ID determinístico para una entidad, aislado por cuenta y workspace.
    Evita que MERGE sobre (id, account_id) pise workspace_id entre distintos workspaces.
    """
    slug = _slugify_entity_name(name)
    acc_prefix = f"user_{account_id}_" if account_id else ""
    ws_clean = _normalize_workspace_id(workspace_id)
    if ws_clean:
        ws_hash = hashlib.sha1(ws_clean.encode("utf-8")).hexdigest()[:10]
        return f"{acc_prefix}ws_{ws_hash}_entity_{slug}"
    return f"{acc_prefix}entity_{slug}"


def _extract_significant_keywords(text_value: str) -> Set[str]:
    folded = _strip_accents((text_value or "").lower())
    tokens = re.findall(r"[a-z0-9_]{4,}", folded)
    return {tok for tok in tokens if tok not in _STOPWORDS and not tok.isdigit()}


def _resolve_memory_node_type(memory_type: str) -> str:
    normalized_type = (memory_type or "").strip().lower()
    return MEMORY_NODE_TYPE_MAP.get(normalized_type, "USER_MEMORY")


def _build_memory_node_title(memory: Dict[str, Any]) -> str:
    metadata = _parse_metadata_dict(memory.get("cmetadata"))
    raw_content = (memory.get("document") or "").strip()
    topic = (metadata.get("topic") or "").strip()
    provided_title = (
        metadata.get("title")
        or metadata.get("memory_title")
        or metadata.get("file_name")
    )

    if isinstance(provided_title, str) and provided_title.strip() and provided_title.strip().lower() != "memory":
        return provided_title.strip()

    if topic and topic.lower() != "general":
        return topic

    if raw_content:
        compact_content = " ".join(raw_content.split())
        max_length = 80
        return compact_content[:max_length] + ("..." if len(compact_content) > max_length else "")

    mem_id = memory.get("id") or memory.get("uuid") or "mem"
    return f"Memoria {str(mem_id)[:8]}"


def _build_memory_similarity_text(memory_doc: Dict[str, Any]) -> str:
    metadata = _parse_metadata_dict(memory_doc.get("metadata"))
    entity_names = memory_doc.get("entity_names") or [
        e.get("name") for e in (metadata.get("entities") or []) if isinstance(e, dict) and e.get("name")
    ]
    entities_line = ", ".join(str(x) for x in entity_names if x) if entity_names else ""
    parts = [
        memory_doc.get("title"),
        metadata.get("topic"),
        metadata.get("category"),
        entities_line,
        memory_doc.get("content"),
    ]
    return "\n".join(str(part).strip() for part in parts if isinstance(part, str) and part.strip())


def _cosine_similarity(vector_a: Sequence[float], vector_b: Sequence[float]) -> float:
    if not vector_a or not vector_b or len(vector_a) != len(vector_b):
        return 0.0

    dot_product = sum(a * b for a, b in zip(vector_a, vector_b))
    norm_a = sqrt(sum(a * a for a in vector_a))
    norm_b = sqrt(sum(b * b for b in vector_b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot_product / (norm_a * norm_b)


def _extract_entity_keys_from_doc(doc: Dict[str, Any]) -> Set[str]:
    keys: Set[str] = set()
    for name in doc.get("entity_names") or []:
        if isinstance(name, str):
            norm = _normalize_entity_key(name)
            if len(norm) >= 2 and norm not in _STOPWORDS:
                keys.add(norm)
    meta = _parse_metadata_dict(doc.get("metadata"))
    for ent in meta.get("entities") or []:
        if isinstance(ent, dict) and ent.get("name"):
            norm = _normalize_entity_key(str(ent["name"]))
            if len(norm) >= 2 and norm not in _STOPWORDS:
                keys.add(norm)
        elif isinstance(ent, str):
            norm = _normalize_entity_key(ent)
            if len(norm) >= 2 and norm not in _STOPWORDS:
                keys.add(norm)
    return keys


def _calculate_metadata_bonus(
    metadata_a: Dict[str, Any],
    metadata_b: Dict[str, Any],
    doc_a: Optional[Dict[str, Any]] = None,
    doc_b: Optional[Dict[str, Any]] = None,
) -> Tuple[float, List[str]]:
    """
    Calcula un bono multi-señal entre dos memorias a partir de:
      - Entidades canónicas compartidas (señal estructural fuerte)
      - Coincidencia exacta o léxica de topic
      - Mismo hilo conversacional (thread_id)
      - Misma categoría semántica
      - Solapamiento de palabras clave poco frecuentes
    """
    bonus = 0.0
    shared_signals: List[str] = []

    # 1. Entidades compartidas
    if doc_a is not None and doc_b is not None:
        ents_a = _extract_entity_keys_from_doc(doc_a)
        ents_b = _extract_entity_keys_from_doc(doc_b)
        shared_ents = sorted(ents_a & ents_b)
        if shared_ents:
            ent_bonus = 0.18 if len(shared_ents) == 1 else min(0.30, 0.18 + 0.07 * (len(shared_ents) - 1))
            bonus += ent_bonus
            for ent_key in shared_ents[:3]:
                shared_signals.append(f"entity:{ent_key}")

    # 2. Topic exacto o solapamiento parcial de tokens en topic
    topic_a = str(metadata_a.get("topic") or "").strip().lower()
    topic_b = str(metadata_b.get("topic") or "").strip().lower()
    if topic_a and topic_b and topic_a != "general" and topic_b != "general":
        if topic_a == topic_b:
            bonus += 0.10
            shared_signals.append(f"topic:{topic_a}")
        else:
            t_kw_a = _extract_significant_keywords(topic_a)
            t_kw_b = _extract_significant_keywords(topic_b)
            overlap_t = t_kw_a & t_kw_b
            if overlap_t:
                bonus += 0.06
                shared_signals.append(f"topic_kw:{next(iter(sorted(overlap_t)))}")

    # 3. Mismo thread conversacional
    thread_a = str(metadata_a.get("thread_id") or "").strip()
    thread_b = str(metadata_b.get("thread_id") or "").strip()
    if thread_a and thread_a == thread_b:
        bonus += 0.10
        shared_signals.append("thread")

    # 4. Misma categoría
    category_a = str(metadata_a.get("category") or "").strip().lower()
    category_b = str(metadata_b.get("category") or "").strip().lower()
    if category_a and category_a == category_b and category_a != "general":
        bonus += 0.04
        shared_signals.append(f"category:{category_a}")

    # 5. Solapamiento léxico de palabras clave relevantes en contenido
    if doc_a is not None and doc_b is not None:
        kw_a = _extract_significant_keywords(str(doc_a.get("content") or ""))
        kw_b = _extract_significant_keywords(str(doc_b.get("content") or ""))
        shared_kw = kw_a & kw_b
        if len(shared_kw) >= 2:
            kw_bonus = min(0.08, 0.03 * len(shared_kw))
            bonus += kw_bonus
            shared_signals.append(f"keywords:{len(shared_kw)}")

    return round(min(0.45, bonus), 4), shared_signals


async def _get_fast_or_user_llm(account_id: Optional[str] = None) -> Any:
    llm = None
    try:
        if account_id:
            from core.llm_manager import get_llm_for_user
            llm = await get_llm_for_user(account_id, purpose="fast")
        if not llm:
            from core.llm_manager import get_fast_llm
            llm = get_fast_llm()
    except Exception:
        pass
    return llm


def _heuristic_extract_entities_from_text(
    content: str,
    topic: str = "",
) -> List[Dict[str, str]]:
    """
    Fallback NER liviano determinístico (sin LLM):
    detecta nombres propios capitalizados, términos CamelCase/técnicos, siglas y temas específicos.
    """
    found: List[Dict[str, str]] = []
    seen: Set[str] = set()

    def _add(candidate_name: str, ent_type: str = "CONCEPT"):
        cleaned = " ".join(candidate_name.split()).strip(".,;:()[]{}\"'")
        if len(cleaned) < 2 or len(cleaned) > 60:
            return
        norm = _normalize_entity_key(cleaned)
        if not norm or len(norm) < 2 or norm in _STOPWORDS or norm in seen:
            return
        seen.add(norm)
        found.append({"name": cleaned, "type": ent_type})

    if topic and topic.strip().lower() not in {"general", "memory", "memoria"}:
        _add(topic.strip(), normalize_entity_type(None, name=topic.strip(), context=content or ""))

    text_body = content or ""

    # 1. Términos técnicos CamelCase / mixtos (ej. KognitoAI, FastAPI, Neo4j, PostgreSQL, pgvector, LangGraph)
    for match in re.finditer(r"\b(?:[A-Z][a-z0-9]+[A-Z][A-Za-z0-9]*|[A-Z][A-Za-z]+[0-9]+[A-Za-z0-9]*|pgvector|PostgreSQL|FastAPI|Neo4j|Docker|Telegram|Next\.js|React|Python|TypeScript)\b", text_body):
        _add(match.group(0), normalize_entity_type(None, name=match.group(0), context=text_body))

    # 2. Frases nominales capitalizadas en medio de oración o nombres propios compuestos
    sentences = re.split(r"(?<=[.!?])\s+|\n+", text_body)
    for sent in sentences:
        sent_stripped = sent.strip()
        if not sent_stripped:
            continue
        # Buscar secuencias de palabras capitalizadas (ignorando la primera palabra si es solo 1 palabra común)
        tokens = re.findall(r"[A-ZÁÉÍÓÚÑ][a-záéíóúñ0-9_-]+(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ0-9_-]+)*", sent_stripped)
        for idx, phrase in enumerate(tokens):
            words = phrase.split()
            if idx == 0 and len(words) == 1:
                # Primera palabra de la oración: solo conservar si no es verbo/artículo común y tiene >=4 letras
                if _normalize_entity_key(phrase) in {
                    "el", "la", "los", "las", "un", "una", "se", "en", "con", "por",
                    "usar", "usa", "prefiere", "decidio", "trabajo", "trabaja", "migrar",
                }:
                    continue
                if len(phrase) < 4:
                    continue
            _add(phrase, normalize_entity_type(None, name=phrase, context=text_body))

    return found[:5]


async def _extract_entities_and_relations_from_memories(
    memory_nodes: List[Dict[str, Any]],
    account_id: Optional[str] = None,
) -> None:
    """
    Enriquece in-place cada nodo de `memory_nodes` con:
      - `extracted_entities`: List[{"name": str, "type": str, "description": str}]
      - `extracted_relations`: List[{"source": str, "type": str, "target": str, "description": str}]
      - `entity_names`: List[str]
    Reutiliza las entidades ya extraídas en `cmetadata` cuando existen y ejecuta un batch LLM
    rápido únicamente para las memorias que aún no tienen entidades estructuradas.
    """
    if not memory_nodes:
        return

    nodes_needing_llm: List[Tuple[int, Dict[str, Any]]] = []

    for idx, node in enumerate(memory_nodes):
        meta = _parse_metadata_dict(node.get("_metadata"))
        raw_ents = meta.get("entities") if isinstance(meta.get("entities"), list) else []
        raw_rels = meta.get("relations") if isinstance(meta.get("relations"), list) else []

        clean_ents: List[Dict[str, str]] = []
        seen_keys: Set[str] = set()
        for ent in raw_ents:
            if isinstance(ent, dict) and ent.get("name"):
                name = " ".join(str(ent["name"]).split()).strip()
                desc = str(ent.get("description") or "").strip()[:200]
                ent_type = normalize_entity_type(
                    ent.get("type"),
                    name=name,
                    context=f"{desc} {node.get('content') or ''}",
                )
            elif isinstance(ent, str):
                name = " ".join(ent.split()).strip()
                desc = ""
                ent_type = normalize_entity_type(None, name=name, context=node.get("content") or "")
            else:
                continue
            key = _normalize_entity_key(name)
            if len(key) < 2 or key in _STOPWORDS or key in seen_keys:
                continue
            seen_keys.add(key)
            clean_ents.append({"name": name, "type": ent_type, "description": desc})

        clean_rels: List[Dict[str, str]] = []
        for rel in raw_rels:
            if not isinstance(rel, dict):
                continue
            src = " ".join(str(rel.get("source") or "").split()).strip()
            tgt = " ".join(str(rel.get("target") or "").split()).strip()
            rtype = normalize_relation_type(rel.get("type"))
            rdesc = " ".join(str(rel.get("description") or "").split()).strip()[:200]
            if len(src) >= 2 and len(tgt) >= 2 and _normalize_entity_key(src) != _normalize_entity_key(tgt):
                clean_rels.append({"source": src, "type": rtype, "target": tgt, "description": rdesc})

        node["extracted_entities"] = clean_ents
        node["extracted_relations"] = clean_rels
        node["entity_names"] = [e["name"] for e in clean_ents]

        if not clean_ents and len((node.get("content") or "").strip()) >= 12:
            nodes_needing_llm.append((idx, node))

    if not nodes_needing_llm:
        return

    llm = await _get_fast_or_user_llm(account_id)
    chunk_size = 15

    if llm:
        for start in range(0, len(nodes_needing_llm), chunk_size):
            batch_slice = nodes_needing_llm[start : start + chunk_size]
            items_text = "\n".join(
                f"Memoria {local_i + 1} [topic={n.get('topic', 'general')}]: \"{(n.get('content') or '')[:350]}\""
                for local_i, (_, n) in enumerate(batch_slice)
            )
            prompt = f"""Extrae las entidades canónicas clave y las relaciones semánticas directas entre entidades de cada memoria.

Tipos de entidad válidos (usa EXACTAMENTE uno):
{format_entity_types_prompt()}

Tipos de relación válidos (usa EXACTAMENTE uno; source y target deben existir en `entities`):
{format_relation_types_prompt()}

Reglas:
- Extrae entre 1 y 8 entidades concretas por memoria (nombres propios, proyectos, productos, herramientas, tecnologías, organizaciones, lugares, metas, decisiones, preferencias o conceptos específicos).
- Clasifica cada entidad por lo que realmente es; evita CONCEPT si aplica un tipo más preciso.
- NO incluyas "Usuario", "Asistente" ni palabras genéricas vacías.
- Normaliza nombres canónicos (ej. "Neo4j", "FastAPI", "Proyecto Aurora").
- Si una memoria afirma una relación explícita entre dos entidades extraídas, agrégala en `relations` usando el tipo más específico; evita RELATED_TO salvo que ninguna otra relación aplique.

Memorias:
{items_text}

Responde SOLO con JSON válido con esta estructura exacta:
[
  {{
    "idx": 1,
    "entities": [{{"name": "Nombre", "type": "PROJECT", "description": "Breve contexto"}}],
    "relations": [{{"source": "NombreA", "type": "USES", "target": "NombreB", "description": "Breve relación"}}]
  }}
]
"""
            try:
                response = await llm.ainvoke(prompt)
                raw_out = str(getattr(response, "content", response)).strip()
                json_match = re.search(r"\[[\s\S]*\]", raw_out)
                if json_match:
                    parsed_items = json.loads(json_match.group(0))
                    if isinstance(parsed_items, list):
                        for p_item in parsed_items:
                            if not isinstance(p_item, dict):
                                continue
                            local_idx = p_item.get("idx")
                            if not isinstance(local_idx, int) or not (1 <= local_idx <= len(batch_slice)):
                                continue
                            _, target_node = batch_slice[local_idx - 1]
                            seen_keys = set()
                            ents_list: List[Dict[str, str]] = []
                            for ent in p_item.get("entities") or []:
                                if not isinstance(ent, dict) or not ent.get("name"):
                                    continue
                                name = " ".join(str(ent["name"]).split()).strip()
                                key = _normalize_entity_key(name)
                                if len(key) < 2 or key in _STOPWORDS or key in seen_keys:
                                    continue
                                seen_keys.add(key)
                                desc = str(ent.get("description") or "").strip()[:200]
                                ent_type = normalize_entity_type(
                                    ent.get("type"),
                                    name=name,
                                    context=f"{desc} {target_node.get('content') or ''}",
                                )
                                ents_list.append(
                                    {
                                        "name": name,
                                        "type": ent_type,
                                        "description": desc,
                                    }
                                )
                            rels_list: List[Dict[str, str]] = []
                            for rel in p_item.get("relations") or []:
                                if not isinstance(rel, dict):
                                    continue
                                src = " ".join(str(rel.get("source") or "").split()).strip()
                                tgt = " ".join(str(rel.get("target") or "").split()).strip()
                                rtype = normalize_relation_type(rel.get("type"))
                                if (
                                    len(src) >= 2
                                    and len(tgt) >= 2
                                    and _normalize_entity_key(src) != _normalize_entity_key(tgt)
                                    and _normalize_entity_key(src) not in _STOPWORDS
                                    and _normalize_entity_key(tgt) not in _STOPWORDS
                                ):
                                    rels_list.append(
                                        {
                                            "source": src,
                                            "type": rtype,
                                            "target": tgt,
                                            "description": str(rel.get("description") or "").strip()[:200],
                                        }
                                    )
                            if ents_list:
                                target_node["extracted_entities"] = ents_list[:8]
                                target_node["entity_names"] = [e["name"] for e in target_node["extracted_entities"]]
                            if rels_list:
                                target_node["extracted_relations"] = rels_list[:6]
            except Exception as exc:
                logger.warning(f"⚠️ Error extrayendo entidades de memorias con LLM: {exc}")

    # Fallback heurístico para cualquier nodo que siga sin entidades
    for _, node in nodes_needing_llm:
        if not node.get("extracted_entities"):
            fallback_ents = _heuristic_extract_entities_from_text(
                content=node.get("content") or "",
                topic=node.get("topic") or "",
            )
            node["extracted_entities"] = [
                {"name": e["name"], "type": e["type"], "description": ""} for e in fallback_ents
            ]
            node["entity_names"] = [e["name"] for e in fallback_ents]


async def _classify_memory_relationships_with_llm(
    candidates: List[Dict[str, Any]],
    account_id: Optional[str] = None,
) -> Dict[int, Dict[str, str]]:
    """
    Clasifica el tipo de relación entre pares de memorias usando un LLM en lotes.
    Soporta `NONE` para descartar coincidencias superficiales sin relación real.
    """
    if not candidates:
        return {}

    llm = await _get_fast_or_user_llm(account_id)
    if not llm:
        logger.warning("⚠️ LLM no disponible para clasificar relaciones. Aplicando reglas conservadoras.")
        return {}

    tipos_validos = "\n".join(f"  - {k}: {v}" for k, v in MEMORY_RELATION_TYPES.items())
    tipos_validos += "\n  - NONE: No existe relación sustantiva real; coincidencia superficial o temas inconexos"

    valid_types = set(MEMORY_RELATION_TYPES.keys()) | {"NONE"}
    result: Dict[int, Dict[str, str]] = {}
    batch_size = 25

    for start in range(0, len(candidates), batch_size):
        chunk = candidates[start : start + batch_size]
        pares_str = "\n".join(
            f"Par {c['idx']}:\n"
            f"  A: \"{c['source_title']}\" — {c['source_content'][:240]}\n"
            f"  B: \"{c['target_title']}\" — {c['target_content'][:240]}\n"
            f"  Similitud semántica: {c['similarity']:.2f}"
            + (f" | Señales compartidas: {', '.join(c['shared_signals'])}" if c.get("shared_signals") else "")
            for c in chunk
        )

        prompt = f"""Analiza los siguientes pares de memorias de usuario y determina el tipo de relación más preciso entre cada par.

**Tipos de relación válidos** (usa EXACTAMENTE uno de estos nombres):
{tipos_validos}

**Criterios:**
- Prefiere tipos específicos (`MEMORY_COMPLEMENTA`, `MEMORY_ACTUALIZA`, `MEMORY_CAUSA`, `MEMORY_CONSECUENCIA`, `MEMORY_CONTRADICE`, `MEMORY_SECUENCIA`, `MEMORY_CONTEXTO`, `MEMORY_REFUERZA`, `MEMORY_MISMO_TEMA`) cuando la conexión sea clara.
- Usa `NONE` si las dos memorias tratan asuntos distintos sin vínculo real (evita crear ruido en el grafo).
- Usa `MEMORY_RELATED` solo si sí están genuinamente relacionadas pero no encajan en otro subtipo.

**Pares a clasificar:**
{pares_str}

**Responde SOLO con un JSON válido** con esta estructura exacta, sin texto adicional:
[
  {{"idx": 1, "type": "TIPO_EXACTO", "description": "Una frase concisa explicando el vínculo concreto"}}
]
"""
        try:
            response = await llm.ainvoke(prompt)
            raw = str(getattr(response, "content", response)).strip()
            json_match = re.search(r"\[[\s\S]*\]", raw)
            if not json_match:
                logger.warning("⚠️ LLM no devolvió JSON válido para un lote de clasificación de relaciones.")
                continue

            parsed: List[Dict[str, Any]] = json.loads(json_match.group())
            for item in parsed:
                if not isinstance(item, dict):
                    continue
                idx = item.get("idx")
                rel_type = str(item.get("type") or "MEMORY_RELATED").strip().upper()
                rel_type = re.sub(r"[^A-Z0-9_]", "_", rel_type)
                if rel_type not in valid_types:
                    rel_type = "MEMORY_RELATED"
                result[idx] = {
                    "type": rel_type,
                    "description": str(item.get("description") or "").strip()[:300],
                }
        except Exception as e:
            logger.warning(f"⚠️ Error clasificando lote de relaciones con LLM: {e}")

    logger.info(f"✅ LLM evaluó {len(result)}/{len(candidates)} pares candidatos entre memorias.")
    return result


async def _fetch_cross_batch_candidate_memories(
    memory_nodes: List[Dict[str, Any]],
    account_id: str,
    top_k_per_memory: int = 8,
) -> Tuple[List[Dict[str, Any]], Dict[Tuple[str, str], float]]:
    """
    Recupera desde `langchain_pg_embedding` las memorias históricas ya procesadas
    (`is_graph_processed = true`) más cercanas semánticamente o que comparten entidades/tema
    con las memorias nuevas del lote, respetando estrictamente el aislamiento por `workspace_id`.

    Returns:
        (historical_docs, precomputed_similarities[(source_memory_id, target_memory_id)])
    """
    if not memory_nodes:
        return [], {}

    current_uuids = {str(n.get("original_uuid") or "") for n in memory_nodes if n.get("original_uuid")}
    historical_by_id: Dict[str, Dict[str, Any]] = {}
    precomputed_sims: Dict[Tuple[str, str], float] = {}

    try:
        async with DBSession(SessionLocal) as db:
            for mem in memory_nodes:
                mem_graph_id = mem["id"]
                ws_id = _normalize_workspace_id(mem.get("workspace_id"))
                mem_emb = mem.get("embedding")

                ws_filter_sql = (
                    "AND (workspace_id = CAST(:ws_id AS uuid) OR cmetadata->>'workspace_id' = :ws_id)"
                    if ws_id
                    else "AND workspace_id IS NULL AND COALESCE(cmetadata->>'workspace_id', '') = ''"
                )

                # 1. Búsqueda vectorial ANN en pgvector contra memorias ya procesadas
                if mem_emb and isinstance(mem_emb, list):
                    vec_str = "[" + ",".join(f"{float(x):.6f}" for x in mem_emb) + "]"
                    sim_query = text(f"""
                        SELECT
                            id,
                            document,
                            cmetadata,
                            topic,
                            category,
                            workspace_id,
                            1 - (embedding <=> CAST(:query_embedding AS vector)) AS sim
                        FROM langchain_pg_embedding
                        WHERE (
                            account_id = CAST(:account_id AS uuid)
                            OR cmetadata->>'account_id' = CAST(:account_id AS text)
                        )
                          AND is_graph_processed = true
                          AND cmetadata->>'type' IN :supported_types
                          AND embedding IS NOT NULL
                          {ws_filter_sql}
                        ORDER BY embedding <=> CAST(:query_embedding AS vector) ASC
                        LIMIT :top_k
                    """).bindparams(bindparam("supported_types", value=list(SUPPORTED_MEMORY_TYPES), expanding=True))

                    params: Dict[str, Any] = {
                        "account_id": str(account_id),
                        "query_embedding": vec_str,
                        "top_k": top_k_per_memory + len(current_uuids),
                    }
                    if ws_id:
                        params["ws_id"] = ws_id

                    res = await db.execute(sim_query, params)
                    kept_for_node = 0
                    for row in res.mappings().all():
                        row_uuid = str(row["id"])
                        if row_uuid in current_uuids:
                            continue
                        sim_val = float(row["sim"] or 0.0)
                        if sim_val < 0.35:
                            continue
                        hist_graph_id = f"memory_{row_uuid}"
                        meta = _parse_metadata_dict(row.get("cmetadata"))
                        if row.get("topic") and not meta.get("topic"):
                            meta["topic"] = row["topic"]
                        if row.get("category") and not meta.get("category"):
                            meta["category"] = row["category"]
                        if hist_graph_id not in historical_by_id:
                            title = _build_memory_node_title(
                                {"id": row_uuid, "document": row["document"], "cmetadata": meta}
                            )
                            historical_by_id[hist_graph_id] = {
                                "document_id": hist_graph_id,
                                "title": title,
                                "content": (row["document"] or "").strip(),
                                "workspace_id": ws_id,
                                "workspace": mem.get("workspace") or "",
                                "metadata": meta,
                                "is_historical": True,
                            }
                        pair_key = tuple(sorted((mem_graph_id, hist_graph_id)))
                        precomputed_sims[pair_key] = max(precomputed_sims.get(pair_key, 0.0), sim_val)
                        kept_for_node += 1
                        if kept_for_node >= top_k_per_memory:
                            break

                # 2. Búsqueda complementaria por entidades/tema compartido (captura conexiones con distinto fraseo)
                entity_terms = [
                    e.strip()
                    for e in (mem.get("entity_names") or [])
                    if isinstance(e, str) and len(e.strip()) >= 3
                ][:3]
                if entity_terms:
                    like_clauses = " OR ".join(f"document ILIKE :term_{k}" for k in range(len(entity_terms)))
                    lex_query = text(f"""
                        SELECT id, document, cmetadata, topic, category, workspace_id
                        FROM langchain_pg_embedding
                        WHERE (
                            account_id = CAST(:account_id AS uuid)
                            OR cmetadata->>'account_id' = CAST(:account_id AS text)
                        )
                          AND is_graph_processed = true
                          AND cmetadata->>'type' IN :supported_types
                          {ws_filter_sql}
                          AND ({like_clauses})
                        ORDER BY cmetadata->>'created_at' DESC
                        LIMIT 5
                    """).bindparams(bindparam("supported_types", value=list(SUPPORTED_MEMORY_TYPES), expanding=True))
                    lex_params: Dict[str, Any] = {"account_id": str(account_id)}
                    if ws_id:
                        lex_params["ws_id"] = ws_id
                    for k, term in enumerate(entity_terms):
                        lex_params[f"term_{k}"] = f"%{term}%"

                    lex_res = await db.execute(lex_query, lex_params)
                    for row in lex_res.mappings().all():
                        row_uuid = str(row["id"])
                        if row_uuid in current_uuids:
                            continue
                        hist_graph_id = f"memory_{row_uuid}"
                        if hist_graph_id not in historical_by_id:
                            meta = _parse_metadata_dict(row.get("cmetadata"))
                            if row.get("topic") and not meta.get("topic"):
                                meta["topic"] = row["topic"]
                            if row.get("category") and not meta.get("category"):
                                meta["category"] = row["category"]
                            title = _build_memory_node_title(
                                {"id": row_uuid, "document": row["document"], "cmetadata": meta}
                            )
                            historical_by_id[hist_graph_id] = {
                                "document_id": hist_graph_id,
                                "title": title,
                                "content": (row["document"] or "").strip(),
                                "workspace_id": ws_id,
                                "workspace": mem.get("workspace") or "",
                                "metadata": meta,
                                "is_historical": True,
                            }

    except Exception as exc:
        logger.debug(f"ℹ️ Búsqueda cross-lote de memorias históricas omitida o parcial: {exc}")

    return list(historical_by_id.values()), precomputed_sims


def _is_candidate_memory_pair(
    semantic_similarity: float,
    combined_score: float,
    shared_signals: List[str],
) -> bool:
    """
    Regla multi-señal de admisión de pares candidatos para clasificación relacional:
      1. Similitud semántica pura alta (>= 0.70)
      2. Similitud semántica moderada (>= 0.48) respaldada por señales combinadas (>= 0.60)
      3. Al menos una entidad canónica compartida (`entity:...`) con similitud mínima (>= 0.36)
    """
    has_shared_entity = any(sig.startswith("entity:") for sig in shared_signals)
    if semantic_similarity >= 0.70:
        return True
    if semantic_similarity >= 0.48 and combined_score >= 0.60:
        return True
    if has_shared_entity and semantic_similarity >= 0.36:
        return True
    return False


async def _create_memory_to_memory_relationships(
    memory_documents: List[Dict[str, Any]],
    graph_integration: GraphIntegration,
    account_id: str,
    historical_documents: Optional[List[Dict[str, Any]]] = None,
    precomputed_similarities: Optional[Dict[Tuple[str, str], float]] = None,
) -> int:
    """
    Crea relaciones tipadas `MEMORY_*` entre memorias nuevas del lote (intra-lote)
    y entre memorias nuevas y memorias históricas ya procesadas (cross-lote).
    """
    hist_docs = historical_documents or []
    all_docs = list(memory_documents) + [
        h for h in hist_docs
        if (h.get("document_id") or h.get("id")) not in {
            (d.get("document_id") or d.get("id")) for d in memory_documents
        }
    ]
    if len(all_docs) < 2 or not memory_documents:
        return 0

    precomputed = precomputed_similarities or {}
    embeddings_model = get_embedding_model()

    # Filtrar documentos válidos (relajado a >= 10 chars para memorias concisas)
    valid_new_docs: List[Dict[str, Any]] = []
    for doc in memory_documents:
        doc_id = doc.get("document_id") or doc.get("id")
        text_repr = _build_memory_similarity_text(doc)
        if doc_id and len(text_repr.strip()) >= 10:
            valid_new_docs.append(doc)

    valid_hist_docs: List[Dict[str, Any]] = []
    new_ids = {(d.get("document_id") or d.get("id")) for d in valid_new_docs}
    for doc in hist_docs:
        doc_id = doc.get("document_id") or doc.get("id")
        text_repr = _build_memory_similarity_text(doc)
        if doc_id and doc_id not in new_ids and len(text_repr.strip()) >= 10:
            valid_hist_docs.append(doc)

    if len(valid_new_docs) + len(valid_hist_docs) < 2 or not valid_new_docs:
        return 0

    # Resolver embeddings: reutilizar `doc["embedding"]` cuando ya viene calculado y solo
    # llamar al modelo de embeddings para aquellos documentos que aún no tengan vector ni similitud precomputada.
    embeddings_by_id: Dict[str, List[float]] = {}
    docs_missing_emb: List[Dict[str, Any]] = []
    texts_missing_emb: List[str] = []

    for doc in valid_new_docs + valid_hist_docs:
        doc_id = str(doc.get("document_id") or doc.get("id"))
        if isinstance(doc.get("embedding"), list) and doc["embedding"]:
            embeddings_by_id[doc_id] = doc["embedding"]
        else:
            # Si es histórico y ya tenemos similitud precomputada con todos los nuevos necesarios,
            # sólo necesitamos embeberlo si no está en `precomputed`
            needs_vector = not doc.get("is_historical") or not any(
                tuple(sorted((doc_id, str(nd.get("document_id") or nd.get("id"))))) in precomputed
                for nd in valid_new_docs
            )
            if needs_vector:
                docs_missing_emb.append(doc)
                texts_missing_emb.append(_build_memory_similarity_text(doc)[:2000])

    if docs_missing_emb:
        if not embeddings_model:
            if not precomputed:
                logger.warning("⚠️ No hay modelo de embeddings disponible para enlazar memorias entre sí.")
                return 0
        else:
            try:
                computed_vecs = await embeddings_model.aembed_documents(texts_missing_emb)
                for doc, vec in zip(docs_missing_emb, computed_vecs):
                    doc_id = str(doc.get("document_id") or doc.get("id"))
                    embeddings_by_id[doc_id] = vec
            except Exception as exc:
                logger.error(f"❌ Error generando embeddings para relaciones entre memorias: {exc}", exc_info=True)
                if not precomputed:
                    return 0

    # ── Paso 1: evaluar pares (nuevo ↔ nuevo) y (nuevo ↔ histórico) ──────────
    raw_pairs: List[Dict[str, Any]] = []
    combined_pool = valid_new_docs + valid_hist_docs

    for i, source_doc in enumerate(valid_new_docs):
        source_metadata = _parse_metadata_dict(source_doc.get("metadata"))
        source_workspace_id = _normalize_workspace_id(
            source_doc.get("workspace_id") or source_metadata.get("workspace_id")
        )
        source_id = str(source_doc.get("document_id") or source_doc.get("id"))
        source_title = source_doc.get("title") or source_doc.get("name") or source_id
        source_workspace = source_doc.get("workspace") or source_metadata.get("workspace")

        # Comparar con los demás nuevos (j > i) y con todos los históricos
        for j in range(i + 1, len(combined_pool)):
            target_doc = combined_pool[j]
            target_metadata = _parse_metadata_dict(target_doc.get("metadata"))
            target_workspace_id = _normalize_workspace_id(
                target_doc.get("workspace_id") or target_metadata.get("workspace_id")
            )

            # Aislamiento estricto por workspace
            if source_workspace_id != target_workspace_id:
                continue

            target_id = str(target_doc.get("document_id") or target_doc.get("id"))
            if source_id == target_id:
                continue

            pair_key = tuple(sorted((source_id, target_id)))
            if pair_key in precomputed:
                semantic_similarity = precomputed[pair_key]
            elif source_id in embeddings_by_id and target_id in embeddings_by_id:
                semantic_similarity = _cosine_similarity(
                    embeddings_by_id[source_id], embeddings_by_id[target_id]
                )
            else:
                semantic_similarity = 0.0

            metadata_bonus, shared_signals = _calculate_metadata_bonus(
                source_metadata,
                target_metadata,
                doc_a=source_doc,
                doc_b=target_doc,
            )
            combined_score = semantic_similarity + metadata_bonus

            if not _is_candidate_memory_pair(semantic_similarity, combined_score, shared_signals):
                continue

            target_title = target_doc.get("title") or target_doc.get("name") or target_id
            raw_pairs.append(
                {
                    "source_id": source_id,
                    "target_id": target_id,
                    "source_title": source_title,
                    "target_title": target_title,
                    "source_content": source_doc.get("content") or "",
                    "target_content": target_doc.get("content") or "",
                    "combined_score": combined_score,
                    "semantic_similarity": semantic_similarity,
                    "shared_signals": shared_signals,
                    "metadata_bonus": metadata_bonus,
                    "workspace_id": source_workspace_id or None,
                    "workspace": source_workspace or None,
                }
            )

    if not raw_pairs:
        logger.info("ℹ️ No se encontraron pares candidatos de memorias relacionadas.")
        return 0

    # Ordenar por relevancia combinada y limitar grado máximo por memoria nueva
    raw_pairs.sort(key=lambda p: p["combined_score"], reverse=True)
    degree_counter: Dict[str, int] = {}
    selected_pairs: List[Dict[str, Any]] = []
    for pair in raw_pairs:
        s_id = pair["source_id"]
        t_id = pair["target_id"]
        if (
            degree_counter.get(s_id, 0) >= MAX_MEMORY_LINKS_PER_NODE
            or (t_id in new_ids and degree_counter.get(t_id, 0) >= MAX_MEMORY_LINKS_PER_NODE)
        ):
            continue
        degree_counter[s_id] = degree_counter.get(s_id, 0) + 1
        if t_id in new_ids:
            degree_counter[t_id] = degree_counter.get(t_id, 0) + 1
        selected_pairs.append(pair)

    llm_candidates: List[Dict[str, Any]] = []
    pair_meta: List[Dict[str, Any]] = []
    for idx, pair in enumerate(selected_pairs, start=1):
        pair_with_idx = {**pair, "idx": idx}
        pair_meta.append(pair_with_idx)
        llm_candidates.append(
            {
                "idx": idx,
                "source_title": pair["source_title"],
                "source_content": pair["source_content"],
                "target_title": pair["target_title"],
                "target_content": pair["target_content"],
                "similarity": pair["semantic_similarity"],
                "shared_signals": pair["shared_signals"],
            }
        )

    # ── Paso 2: clasificar tipos de relación con LLM (con descarte NONE) ─────
    logger.info(f"🤖 Clasificando {len(llm_candidates)} pares de memorias con LLM...")
    llm_classifications = await _classify_memory_relationships_with_llm(
        candidates=llm_candidates,
        account_id=account_id,
    )
    llm_available = bool(llm_classifications)

    # ── Paso 3: construir relaciones enriquecidas ────────────────────────────
    relationships = []
    discarded_none = 0
    for meta in pair_meta:
        idx = meta["idx"]
        classification = llm_classifications.get(idx)

        if classification:
            rel_type = classification.get("type") or "MEMORY_RELATED"
            if rel_type == "NONE":
                discarded_none += 1
                continue
            llm_desc = classification.get("description") or ""
        else:
            # Fallback sin LLM: solo persistir pares de alta confianza para no introducir ruido
            has_shared_ent = any(s.startswith("entity:") for s in meta["shared_signals"])
            if meta["combined_score"] < 0.70 and not (has_shared_ent and meta["semantic_similarity"] >= 0.48):
                continue
            rel_type = "MEMORY_MISMO_TEMA" if has_shared_ent else "MEMORY_RELATED"
            llm_desc = ""

        signal_suffix = f" | señales: {', '.join(meta['shared_signals'])}" if meta["shared_signals"] else ""
        base_desc = (
            f"'{meta['source_title']}' ↔ '{meta['target_title']}'"
            f" | similitud={meta['semantic_similarity']:.2f}"
            f" | score={meta['combined_score']:.2f}{signal_suffix}"
        )
        full_desc = f"{llm_desc} [{base_desc}]" if llm_desc else base_desc

        relationships.append(
            {
                "source_id": meta["source_id"],
                "target_id": meta["target_id"],
                "type": rel_type,
                "description": full_desc,
                "importance": round(min(1.0, meta["combined_score"]), 3),
                "category": "memory_relationship",
                "extraction_method": "semantic_llm_memory_linking" if llm_available else "semantic_heuristic_memory_linking",
                "confidence": round(min(1.0, meta["combined_score"]), 3),
                "shared_signals": meta["shared_signals"],
                "similarity_score": round(meta["semantic_similarity"], 3),
                "metadata_score": round(meta["metadata_bonus"], 3),
                "llm_classified": bool(classification),
                "workspace_id": meta.get("workspace_id"),
                "workspace": meta.get("workspace"),
            }
        )

    if discarded_none:
        logger.info(f"🧹 LLM descartó {discarded_none} pares candidatos sin relación sustantiva (NONE).")

    if not relationships:
        return 0

    await graph_integration.hybrid_adapter.create_conceptual_relationships(
        relationships=relationships,
        account_id=account_id,
        workspace_id=None,
    )

    type_summary: Dict[str, int] = {}
    for r in relationships:
        type_summary[r["type"]] = type_summary.get(r["type"], 0) + 1
    logger.info(f"🔗 {len(relationships)} relaciones creadas entre memorias: {type_summary}")

    # ── P2: Ciclo de vida y depreciación activa (MEMORY_ACTUALIZA / MEMORY_CONTRADICE) ──
    if getattr(settings, "memory_lifecycle_enabled", True):
        try:
            from core.memory_lifecycle import (
                MEMORY_STATUS_CONTESTED,
                MEMORY_STATUS_SUPERSEDED,
                apply_neo4j_lifecycle_transitions,
                apply_pgvector_lifecycle_transitions,
                plan_lifecycle_transitions,
            )

            memories_by_id: Dict[str, Dict[str, Any]] = {}
            for doc in valid_new_docs:
                doc_id = str(doc.get("document_id") or doc.get("id") or "")
                if doc_id:
                    meta = _parse_metadata_dict(doc.get("metadata"))
                    memories_by_id[doc_id] = {
                        "created_at": doc.get("created_at") or meta.get("created_at"),
                        "cmetadata": meta,
                        "is_historical": False,
                    }
            for doc in valid_hist_docs:
                doc_id = str(doc.get("document_id") or doc.get("id") or "")
                if doc_id and doc_id not in memories_by_id:
                    meta = _parse_metadata_dict(doc.get("metadata"))
                    memories_by_id[doc_id] = {
                        "created_at": doc.get("created_at") or meta.get("created_at"),
                        "cmetadata": meta,
                        "is_historical": True,
                    }

            min_conf = getattr(settings, "memory_min_confidence_for_deprecation", 0.70)
            transitions = plan_lifecycle_transitions(
                relationships=relationships,
                memories_by_id=memories_by_id,
                min_confidence=min_conf,
            )
            if transitions:
                await apply_pgvector_lifecycle_transitions(
                    transitions=transitions,
                    account_id=account_id,
                )
                neo4j_adapter = getattr(
                    getattr(graph_integration, "hybrid_adapter", None),
                    "neo4j_adapter",
                    None,
                )
                neo4j_graph_db = getattr(neo4j_adapter, "graph_db", None)
                await apply_neo4j_lifecycle_transitions(
                    transitions=transitions,
                    account_id=account_id,
                    graph_db=neo4j_graph_db,
                )
                sup_count = sum(1 for t in transitions if t.target_status == MEMORY_STATUS_SUPERSEDED)
                con_count = sum(1 for t in transitions if t.target_status == MEMORY_STATUS_CONTESTED)
                logger.info(
                    f"♻️ Ciclo de vida de memoria: {sup_count} superseded, "
                    f"{con_count} contested (account={account_id})"
                )
        except Exception as lifecycle_err:
            logger.warning(
                f"⚠️ Error aplicando ciclo de vida de memoria (fail-open): {lifecycle_err}"
            )

    return len(relationships)


async def get_unprocessed_memories_count(account_id: str) -> int:
    """Cuenta las memorias no procesadas para un usuario."""
    async with DBSession(SessionLocal) as db:
        query = text("""
            SELECT COUNT(*) FROM langchain_pg_embedding
            WHERE (account_id = CAST(:account_id AS uuid) OR cmetadata->>'account_id' = CAST(:account_id AS text))
            AND (is_graph_processed = false OR is_graph_processed IS NULL)
            AND cmetadata->>'type' IN :supported_types
        """).bindparams(bindparam("supported_types", value=list(SUPPORTED_MEMORY_TYPES), expanding=True))
        result = await db.execute(query, {"account_id": str(account_id)})
        return result.scalar_one_or_none() or 0


async def get_unprocessed_memories(account_id: str, limit: int) -> List[Dict[str, Any]]:
    """Obtiene las memorias no procesadas de la base de datos."""
    async with DBSession(SessionLocal) as db:
        query = text("""
            SELECT id, document, cmetadata FROM langchain_pg_embedding
            WHERE (account_id = CAST(:account_id AS uuid) OR cmetadata->>'account_id' = CAST(:account_id AS text))
            AND (is_graph_processed = false OR is_graph_processed IS NULL)
            AND cmetadata->>'type' IN :supported_types
            ORDER BY cmetadata->>'created_at' ASC
            LIMIT :limit
        """).bindparams(bindparam("supported_types", value=list(SUPPORTED_MEMORY_TYPES), expanding=True))
        result = await db.execute(query, {"account_id": str(account_id), "limit": limit})
        rows = result.mappings().all()
        return [dict(row) for row in rows]


async def reset_memories_processed_flag(account_id: str) -> int:
    """
    Resetea is_graph_processed = false para todas las memorias del usuario.
    Útil para forzar un reprocesamiento completo.
    """
    async with DBSession(SessionLocal) as db:
        query = text("""
            UPDATE langchain_pg_embedding
            SET is_graph_processed = false
            WHERE (account_id = CAST(:account_id AS uuid) OR cmetadata->>'account_id' = CAST(:account_id AS text))
              AND cmetadata->>'type' IN :supported_types
        """).bindparams(bindparam("supported_types", value=list(SUPPORTED_MEMORY_TYPES), expanding=True))
        result = await db.execute(query, {"account_id": str(account_id)})
        await db.commit()
        return result.rowcount


async def mark_memories_as_processed(memory_ids: List[str]):
    """Marca una lista de memorias como procesadas en la base de datos."""
    if not memory_ids:
        return
    async with DBSession(SessionLocal) as db:
        query = text("""
            UPDATE langchain_pg_embedding
            SET is_graph_processed = true
            WHERE id = ANY(:memory_ids)
        """)
        await db.execute(query, {"memory_ids": memory_ids})
        await db.commit()


async def schedule_memory_graph_processing(account_id: str):
    """
    Verifica si hay suficientes memorias pendientes y, de ser así,
    dispara la tarea de procesamiento en lotes.
    """
    try:
        logger.info(f"Verificando si se debe procesar el grafo de memorias para la cuenta {account_id}...")
        unprocessed_count = await get_unprocessed_memories_count(account_id)

        if unprocessed_count >= MEMORY_PROCESSING_THRESHOLD:
            logger.info(f"Umbral de {MEMORY_PROCESSING_THRESHOLD} memorias alcanzado. Programando procesamiento en lote.")
            asyncio.create_task(process_memory_batches(account_id=account_id))
        else:
            logger.info(f"Aún no se alcanza el umbral de procesamiento. Memorias pendientes: {unprocessed_count}")
    except Exception as e:
        logger.error(f"Error al programar el procesamiento del grafo de memoria: {e}", exc_info=True)


# ─────────────────────────────────────────────────────────────────────────────
# PIPELINE DEDICADO PARA MEMORIAS
# ─────────────────────────────────────────────────────────────────────────────

async def _build_memory_graph_nodes(
    memories: List[Dict[str, Any]],
    account_id: str,
    workspace_names: Optional[Dict[str, str]] = None,
) -> List[Dict[str, Any]]:
    """
    Transforma las filas de BD al formato de nodo de grafo para memorias,
    enriquece sus entidades canónicas y genera embeddings en batch.
    """
    embeddings_model = get_embedding_model()
    nodes: List[Dict[str, Any]] = []

    for mem in memories:
        mem_id = mem.get("id") or mem.get("uuid")
        if not mem_id:
            continue
        meta = _parse_metadata_dict(mem.get("cmetadata"))
        raw_content = (mem.get("document") or "").strip()
        node_type = _resolve_memory_node_type(meta.get("type", "user_memory"))
        name = _build_memory_node_title(mem)

        ws_id = _normalize_workspace_id(meta.get("workspace_id"))
        ws_name = ""
        if workspace_names and ws_id:
            ws_name = workspace_names.get(ws_id) or ""

        nodes.append(
            {
                "id": f"memory_{mem_id}",
                "name": name,
                "content": raw_content,
                "topic": meta.get("topic") or "general",
                "category": meta.get("category") or "",
                "memory_type": meta.get("type") or "user_memory",
                "node_type": node_type,
                "workspace_id": ws_id,
                "workspace": ws_name,
                "thread_id": meta.get("thread_id") or "",
                "account_id": account_id,
                "original_uuid": str(mem_id),
                "created_at": meta.get("created_at") or datetime.now().isoformat(),
                "embedding": None,
                "extracted_entities": [],
                "extracted_relations": [],
                "entity_names": [],
                "_metadata": meta,
            }
        )

    # Extraer entidades y relaciones canónicas antes de generar el texto de similitud
    await _extract_entities_and_relations_from_memories(nodes, account_id=account_id)

    contents: List[str] = []
    for node in nodes:
        entities_str = ", ".join(node.get("entity_names") or [])
        sim_text = "\n".join(
            filter(
                None,
                [
                    node.get("name"),
                    node.get("topic"),
                    node.get("category"),
                    entities_str,
                    node.get("content"),
                ],
            )
        )
        contents.append(sim_text[:2000])

    # Generar embeddings en batch
    if embeddings_model and contents:
        try:
            embeddings = await embeddings_model.aembed_documents(contents)
            for node, emb in zip(nodes, embeddings):
                node["embedding"] = emb
        except Exception as exc:
            logger.warning(f"⚠️ No se pudieron generar embeddings para memorias: {exc}")

    return nodes


def _entity_mentioned_lexically(entity_name: str, memory_text_folded: str, memory_entity_keys: Set[str]) -> bool:
    """
    Determina si el nombre de una entidad existente aparece explícitamente en una memoria
    (por coincidencia con entidades extraídas o como frase completa con límites de palabra).
    """
    norm_ent = _normalize_entity_key(entity_name)
    if not norm_ent or len(norm_ent) < 3 or norm_ent in _STOPWORDS:
        return False
    if norm_ent in memory_entity_keys:
        return True
    pattern = rf"(?<!\w){re.escape(norm_ent)}(?!\w)"
    return bool(re.search(pattern, memory_text_folded))


async def _link_memories_to_existing_entities(
    memory_nodes: List[Dict[str, Any]],
    neo4j_adapter: Neo4jAdapter,
    account_id: str,
    similarity_threshold: float = 0.70,
) -> int:
    """
    Conecta cada memoria nueva con entidades del grafo (y persiste como hubs `:Entity`
    las entidades canónicas extraídas de las propias memorias que aún no existan en
    ese workspace, junto con sus relaciones entidad↔entidad):
      1. Resolución canónica contra entidades existentes del mismo workspace (sin exigir `e.embedding`)
      2. Creación de nodos `:Entity` nuevos en `Agent Memories` + relaciones explícitas entre entidades
      3. Enlace `MEMORY_MENTIONS` por:
         a) Entidades extraídas de la memoria
         b) Coincidencia léxica exacta/frase con entidades existentes del workspace
         c) Similitud semántica de embeddings (usando `e.embedding` o embeddings calculados al vuelo)
    """
    if not memory_nodes:
        return 0

    workspace_ids = {_normalize_workspace_id(mem.get("workspace_id")) for mem in memory_nodes}
    existing_by_workspace: Dict[str, List[Dict[str, Any]]] = {}
    name_index_by_workspace: Dict[str, Dict[str, str]] = {}

    for ws_key in workspace_ids:
        existing_ents = await neo4j_adapter.get_existing_entity_ids_for_account(
            account_id,
            limit=800,
            workspace_id=ws_key or None,
            restrict_workspace=True,
            require_embedding=False,
        )
        existing_by_workspace[ws_key] = existing_ents
        ws_name_map: Dict[str, str] = {}
        for ent in existing_ents:
            ent_id = ent.get("id")
            ent_name = ent.get("name") or ""
            norm_key = _normalize_entity_key(ent_name)
            if ent_id and norm_key and norm_key not in ws_name_map:
                ws_name_map[norm_key] = str(ent_id)
        name_index_by_workspace[ws_key] = ws_name_map

    # ── 1. Persistir nuevas entidades canónicas y relaciones extraídas de las memorias ──
    new_entities_by_ws: Dict[str, Dict[str, Dict[str, Any]]] = {ws: {} for ws in workspace_ids}
    entity_rels_by_ws: Dict[str, List[Dict[str, Any]]] = {ws: [] for ws in workspace_ids}
    resolved_entity_ids_per_memory: Dict[str, Set[str]] = {mem["id"]: set() for mem in memory_nodes}

    for mem in memory_nodes:
        ws_key = _normalize_workspace_id(mem.get("workspace_id"))
        ws_name = mem.get("workspace") or None
        ws_name_map = name_index_by_workspace.setdefault(ws_key, {})

        for ent in mem.get("extracted_entities") or []:
            ent_name = (ent.get("name") or "").strip()
            norm_key = _normalize_entity_key(ent_name)
            if not norm_key or len(norm_key) < 2 or norm_key in _STOPWORDS:
                continue

            if norm_key in ws_name_map:
                ent_id = ws_name_map[norm_key]
            else:
                ent_id = _build_scoped_entity_id(ent_name, account_id, ws_key)
                ws_name_map[norm_key] = ent_id
                new_entities_by_ws[ws_key][ent_id] = {
                    "id": ent_id,
                    "name": ent_name,
                    "type": normalize_entity_type(
                        ent.get("type"),
                        name=ent_name,
                        context=f"{ent.get('description') or ''} {mem.get('content') or ''}",
                    ),
                    "description": ent.get("description") or f"Entidad extraída de memoria: {ent_name}",
                    "confidence": 0.85,
                    "source_document": "agent_memory",
                    "extraction_method": "memory_entity_extraction",
                    "dataset_name": "Agent Memories",
                    "workspace_id": ws_key or None,
                    "workspace": ws_name,
                }
            resolved_entity_ids_per_memory[mem["id"]].add(ent_id)

        # Resolver tripletas entidad↔entidad dentro del mismo workspace
        for rel in mem.get("extracted_relations") or []:
            src_name = (rel.get("source") or "").strip()
            tgt_name = (rel.get("target") or "").strip()
            src_key = _normalize_entity_key(src_name)
            tgt_key = _normalize_entity_key(tgt_name)
            if not src_key or not tgt_key or src_key == tgt_key:
                continue

            for ename, ekey in ((src_name, src_key), (tgt_name, tgt_key)):
                if ekey not in ws_name_map and ekey not in _STOPWORDS:
                    eid = _build_scoped_entity_id(ename, account_id, ws_key)
                    ws_name_map[ekey] = eid
                    new_entities_by_ws[ws_key][eid] = {
                        "id": eid,
                        "name": ename,
                        "type": normalize_entity_type(None, name=ename, context=mem.get("content") or ""),
                        "description": f"Entidad extraída de memoria: {ename}",
                        "confidence": 0.80,
                        "source_document": "agent_memory",
                        "extraction_method": "memory_entity_extraction",
                        "dataset_name": "Agent Memories",
                        "workspace_id": ws_key or None,
                        "workspace": ws_name,
                    }
                    resolved_entity_ids_per_memory[mem["id"]].add(eid)

            src_id = ws_name_map.get(src_key)
            tgt_id = ws_name_map.get(tgt_key)
            if src_id and tgt_id and src_id != tgt_id:
                entity_rels_by_ws[ws_key].append(
                    {
                        "source_id": src_id,
                        "target_id": tgt_id,
                        "type": normalize_relation_type(rel.get("type")),
                        "description": rel.get("description") or f"Extraído de memoria: {mem.get('name', '')}",
                        "confidence": 0.82,
                        "source_document": mem["id"],
                        "extraction_method": "memory_entity_relation",
                        "dataset_name": "Agent Memories",
                        "workspace_id": ws_key or None,
                        "workspace": ws_name,
                    }
                )

    # Guardar en Neo4j las nuevas entidades y sus relaciones por workspace
    if hasattr(neo4j_adapter, "add_cognee_results_to_graph"):
        for ws_key in workspace_ids:
            new_ents_list = list(new_entities_by_ws.get(ws_key, {}).values())
            new_rels_list = entity_rels_by_ws.get(ws_key, [])
            if new_ents_list or new_rels_list:
                ws_name_sample = next(
                    (
                        m.get("workspace")
                        for m in memory_nodes
                        if _normalize_workspace_id(m.get("workspace_id")) == ws_key and m.get("workspace")
                    ),
                    None,
                )
                try:
                    await neo4j_adapter.add_cognee_results_to_graph(
                        entities=new_ents_list,
                        relationships=new_rels_list,
                        workspace_id=ws_key or None,
                        account_id=account_id,
                        dataset_name="Agent Memories",
                        workspace=ws_name_sample,
                    )
                except Exception as exc:
                    logger.warning(f"⚠️ No se pudieron persistir entidades extraídas de memorias: {exc}")

    # ── 2. Calcular embeddings al vuelo para entidades existentes sin `embedding` ──
    embeddings_model = get_embedding_model()
    any_mem_has_emb = any(mem.get("embedding") for mem in memory_nodes)
    if embeddings_model and any_mem_has_emb:
        for ws_key, ents in existing_by_workspace.items():
            missing_emb_ents = [
                e for e in ents
                if not e.get("embedding") and len((e.get("name") or "").strip()) >= 3
            ][:150]
            if missing_emb_ents:
                ent_texts = [
                    f"{e.get('name', '')}: {(e.get('description') or '')[:200]}".strip(": ")
                    for e in missing_emb_ents
                ]
                try:
                    computed_ent_embs = await embeddings_model.aembed_documents(ent_texts)
                    for ent, vec in zip(missing_emb_ents, computed_ent_embs):
                        ent["embedding"] = vec
                except Exception as exc:
                    logger.debug(f"ℹ️ Embeddings al vuelo para entidades omitidos: {exc}")

    # ── 3. Enlazar cada memoria con entidades (extraídas + léxicas + semánticas) ──
    total_links = 0
    for mem in memory_nodes:
        ws_key = _normalize_workspace_id(mem.get("workspace_id"))
        matched_ids: Set[str] = set(resolved_entity_ids_per_memory.get(mem["id"], set()))
        mem_emb = mem.get("embedding")

        mem_full_text_folded = _normalize_entity_key(
            " ".join(
                filter(
                    None,
                    [mem.get("name"), mem.get("topic"), mem.get("content")],
                )
            )
        )
        mem_entity_keys = {_normalize_entity_key(n) for n in (mem.get("entity_names") or []) if n}

        for ent in existing_by_workspace.get(ws_key, []):
            ent_id = ent.get("id")
            if not ent_id or ent_id in matched_ids:
                continue
            ent_name = ent.get("name") or ""

            # A) Coincidencia léxica exacta por frase/nombre
            if ent_name and _entity_mentioned_lexically(ent_name, mem_full_text_folded, mem_entity_keys):
                matched_ids.add(str(ent_id))
                continue

            # B) Similitud semántica vectorial
            if mem_emb and ent.get("embedding"):
                sim = _cosine_similarity(mem_emb, ent["embedding"])
                if sim >= similarity_threshold:
                    matched_ids.add(str(ent_id))

        if matched_ids:
            created = await neo4j_adapter.link_memories_to_entities(
                memory_id=mem["id"],
                entity_ids=sorted(matched_ids),
                account_id=account_id,
            )
            total_links += created

    logger.info(f"🔗 {total_links} relaciones MEMORY_MENTIONS creadas hacia entidades del grafo.")
    return total_links


async def _resolve_workspace_names(memories_raw: List[Dict[str, Any]]) -> Dict[str, str]:
    workspace_ids = set()
    for mem in memories_raw:
        meta = _parse_metadata_dict(mem.get("cmetadata"))
        ws_id = _normalize_workspace_id(meta.get("workspace_id"))
        if ws_id:
            workspace_ids.add(ws_id)

    workspace_names: Dict[str, str] = {}
    if not workspace_ids:
        return workspace_names

    try:
        import uuid
        from sqlalchemy import select
        from core.database import Workspace

        uuid_ids = []
        for wid in workspace_ids:
            try:
                uuid_ids.append(uuid.UUID(wid) if isinstance(wid, str) else wid)
            except ValueError:
                continue
        if uuid_ids:
            async with SessionLocal() as db_session:
                stmt = select(Workspace).where(Workspace.id.in_(uuid_ids))
                res = await db_session.execute(stmt)
                for ws in res.scalars().all():
                    workspace_names[str(ws.id)] = ws.name
            logger.info(f"💼 Resolved workspace names for memory batch: {workspace_names}")
    except Exception as e:
        logger.error(f"Error resolviendo nombres de workspace en process_memory_batches: {e}")

    return workspace_names


async def process_memory_batches(account_id: str, task_id: Optional[str] = None, force: bool = False):
    """
    Pipeline inteligente dedicado para integrar memorias en el grafo de conocimiento:
      1. Construye nodos atómicos `:MEMORY` con subtipo específico y extrae entidades/relaciones
      2. Persiste nodos `:MEMORY` en Neo4j (`dataset_name = 'Agent Memories'`)
      3. Enlaza memorias entre sí tanto intra-lote como cross-lote (contra memorias históricas
         en pgvector) usando scoring multi-señal + clasificación LLM con filtro `NONE`
      4. Persiste/resuelve hubs `:Entity` y enlaza `MEMORY_MENTIONS` (léxico + semántico + NER)
      5. Drena todos los lotes pendientes si hay más de 100 memorias (ej. `force=True`)
    """
    if processing_lock.locked():
        logger.info(f"El procesamiento de memorias para {account_id} ya está en curso. Esperando turno...")
    await processing_lock.acquire()

    from knowledge_graph.progress_tracker import ProcessingPhase, create_progress_tracker

    tracker = create_progress_tracker(
        task_id=task_id,
        processing_mode="memory",
        total_phases=5,
    )

    graph_db: Optional[GraphDB] = None
    try:
        logger.info(f"🧠 [Memory Pipeline] Iniciando procesamiento para cuenta {account_id}.")
        tracker.update_phase(ProcessingPhase.INITIALIZING, "Buscando memorias pendientes...", 5)

        if force:
            reset_count = await reset_memories_processed_flag(account_id)
            logger.info(f"🔄 force=True: {reset_count} memorias marcadas para reprocesar.")
            tracker.update_sub_progress(f"Reseteando {reset_count} memorias...", 50)

        total_persisted = 0
        total_related = 0
        total_cross_links = 0
        processed_ids_in_run: Set[str] = set()
        max_batches = 50
        batch_num = 0

        while batch_num < max_batches:
            memories_raw = await get_unprocessed_memories(account_id, limit=MEMORY_BATCH_LIMIT)
            raw_fetched_count = len(memories_raw) if memories_raw else 0

            # Filtrar IDs ya vistos en esta corrida para seguridad idempotente
            memories_batch = [
                m for m in (memories_raw or [])
                if str(m.get("id") or m.get("uuid") or "") not in processed_ids_in_run
            ]

            if not memories_batch:
                if batch_num == 0:
                    logger.info("ℹ️ No hay memorias pendientes para procesar.")
                    tracker.complete("ℹ️ No hay memorias pendientes para procesar.")
                    return
                break

            batch_num += 1
            logger.info(f"📦 [Lote {batch_num}] {len(memories_batch)} memorias a procesar.")
            tracker.update_phase(
                ProcessingPhase.FETCHING_DOCUMENTS,
                f"Extrayendo entidades y embeddings para {len(memories_batch)} memorias (lote {batch_num})...",
                15,
                {"documents_processed": total_persisted + len(memories_batch)},
            )

            workspace_names = await _resolve_workspace_names(memories_batch)

            # ── Paso 1: Construir nodos con entidades y embeddings ──────────
            memory_nodes = await _build_memory_graph_nodes(memories_batch, account_id, workspace_names)
            if not memory_nodes:
                logger.warning("⚠️ No se pudieron construir nodos de memoria.")
                if batch_num == 1:
                    tracker.set_error("No se pudieron construir nodos de memoria.")
                    return
                break

            # ── Paso 2: Persistir nodos en Neo4j ────────────────────────────
            tracker.update_phase(
                ProcessingPhase.SAVING_TO_NEO4J,
                f"Persistiendo {len(memory_nodes)} nodos de memoria en Neo4j...",
                35,
            )
            if graph_db is None:
                graph_db = GraphDB(
                    uri=str(settings.neo4j_uri),
                    user=str(settings.neo4j_user),
                    password=str(settings.neo4j_password),
                )
                graph_db.connect()
            adapter = Neo4jAdapter(graph_db)

            persisted = await adapter.create_memory_nodes(memory_nodes)
            total_persisted += persisted
            logger.info(f"✅ {persisted} nodos de memoria persistidos en Neo4j.")

            # ── Paso 3: Relaciones semánticas intra-lote y cross-lote ───────
            tracker.update_phase(
                ProcessingPhase.HYBRID_SEMANTIC_RELATIONSHIPS,
                "Enlazando memorias entre sí (intra-lote y cross-lote)...",
                55,
                {"entities_count": total_persisted},
            )
            historical_docs, precomputed_sims = await _fetch_cross_batch_candidate_memories(
                memory_nodes=memory_nodes,
                account_id=account_id,
            )

            doc_format = [
                {
                    "document_id": n["id"],
                    "title": n["name"],
                    "content": n["content"],
                    "workspace_id": n.get("workspace_id"),
                    "workspace": n.get("workspace"),
                    "embedding": n.get("embedding"),
                    "entity_names": n.get("entity_names", []),
                    "metadata": n.get("_metadata", {}),
                }
                for n in memory_nodes
            ]
            graph_integration = GraphIntegration(graph_db)
            graph_integration.hybrid_adapter = adapter

            related = await _create_memory_to_memory_relationships(
                memory_documents=doc_format,
                graph_integration=graph_integration,
                account_id=account_id,
                historical_documents=historical_docs,
                precomputed_similarities=precomputed_sims,
            )
            total_related += related
            logger.info(f"🔗 {related} relaciones MEMORY_* creadas (intra + cross-lote).")

            # ── Paso 4: Hubs de entidades y relaciones MEMORY_MENTIONS ──────
            tracker.update_phase(
                ProcessingPhase.HYBRID_LLM_ENRICHMENT,
                "Extrayendo y enlazando entidades del grafo...",
                75,
                {"relationships_count": total_related},
            )
            cross_links = await _link_memories_to_existing_entities(
                memory_nodes=memory_nodes,
                neo4j_adapter=adapter,
                account_id=account_id,
            )
            total_cross_links += cross_links
            logger.info(f"🔗 {cross_links} relaciones MEMORY_MENTIONS creadas hacia entidades del grafo.")

            # ── Paso 5: Marcar como procesadas y poblar memoria episódica ───
            tracker.update_phase(
                ProcessingPhase.SAVING_TO_NEO4J,
                "Marcando memorias como procesadas y guardando memoria episódica...",
                90,
                {"relationships_count": total_related + total_cross_links},
            )
            batch_ids = [
                m.get("id") if m.get("id") is not None else m.get("uuid")
                for m in memories_batch
                if (m.get("id") is not None or m.get("uuid") is not None)
            ]
            for bid in batch_ids:
                processed_ids_in_run.add(str(bid))
            await mark_memories_as_processed(batch_ids)

            try:
                from core.enhanced_memory_manager import EnhancedMemoryManager
                emm = EnhancedMemoryManager()
                for mem_node in memory_nodes:
                    text_content = mem_node.get("content") or mem_node.get("name", "")
                    if text_content and account_id:
                        await emm.add_episodic_memory(
                            event_text=text_content,
                            user_id=str(account_id),
                            workspace_id=str(mem_node.get("workspace_id")) if mem_node.get("workspace_id") else None,
                            episode_type="chat",
                            extra_metadata={"memory_id": mem_node.get("id")},
                        )
            except Exception as ep_err:
                logger.warning(f"⚠️ No se pudo poblar memoria episódica en Postgres: {ep_err}")

            # Limpiar embeddings temporales en Neo4j (ya residen en pgvector)
            await adapter.strip_memory_embeddings(account_id)

            # Si el lote traía menos que el límite, ya no quedan memorias pendientes
            if raw_fetched_count < MEMORY_BATCH_LIMIT:
                break

        if graph_db is not None:
            adapter = Neo4jAdapter(graph_db)
            deleted_orphans = await adapter.cleanup_orphaned_memory_documents(account_id)
            if deleted_orphans > 0:
                logger.info(f"🗑️ {deleted_orphans} nodos DOCUMENT huérfanos eliminados durante limpieza.")

        tracker.complete(
            f"✅ {total_persisted} memorias integradas al grafo | "
            f"{total_related} relaciones entre memorias | {total_cross_links} enlaces a entidades"
        )
        logger.info(
            f"🎉 [Memory Pipeline] Completado: {total_persisted} nodos | "
            f"{total_related} MEMORY_* | {total_cross_links} MEMORY_MENTIONS"
        )

    except Exception as e:
        logger.error(
            f"❌ [Memory Pipeline] Error procesando memorias para {account_id}: {e}",
            exc_info=True,
        )
        tracker.set_error(str(e))
    finally:
        processing_lock.release()
