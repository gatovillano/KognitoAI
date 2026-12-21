"""
Ciclo de vida y depreciación activa de memorias (P2).

Módulo desacoplado para gestionar transiciones no destructivas (soft-deprecation)
cuando el procesador de grafo detecta relaciones `MEMORY_ACTUALIZA` o
`MEMORY_CONTRADICE` entre memorias:
- `superseded`: la memoria cronológicamente más antigua se marca como obsoleta
  en PostgreSQL (`langchain_pg_embedding.cmetadata`) y en Neo4j (`is_current = false`,
  `valid_to`, `superseded_by`).
- `contested`: la memoria previa se marca como en tensión/conflicto (`contradicted_by`,
  `contested_at`) y recibe una penalización configurable en recuperación.
- Cero borrado destructivo, aislamiento multi-tenant por `account_id`, y *fail-open* absoluto.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from langchain_core.documents import Document as LCDocument
from sqlalchemy import text

logger = logging.getLogger(__name__)

MEMORY_STATUS_ACTIVE = "active"
MEMORY_STATUS_SUPERSEDED = "superseded"
MEMORY_STATUS_CONTESTED = "contested"

_LIFECYCLE_RELATION_TYPES = {"MEMORY_ACTUALIZA", "MEMORY_CONTRADICE"}
_CONTESTED_WARNING = "Memoria en posible contradicción con información más reciente."


@dataclass
class LifecycleTransition:
    """Transición planificada de ciclo de vida para una memoria."""

    older_id: str
    newer_id: str
    relation_type: str
    target_status: str
    confidence: float
    reason: str
    transitioned_at: str


def _normalize_pg_memory_id(memory_id: str) -> str:
    """Normaliza un ID de nodo de memoria (`memory_<uuid>` -> `<uuid>`) para PostgreSQL."""
    raw = str(memory_id or "").strip()
    if raw.startswith("memory_"):
        return raw[len("memory_"):]
    return raw


def _parse_iso_datetime(value: Any) -> Optional[datetime]:
    """Parsea fechas ISO-8601 de forma tolerante a timezone (normalizando a UTC)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _extract_created_at(mem_info: Optional[Dict[str, Any]]) -> Optional[datetime]:
    if not isinstance(mem_info, dict):
        return None
    dt = _parse_iso_datetime(mem_info.get("created_at"))
    if dt is not None:
        return dt
    cmeta = mem_info.get("cmetadata") or mem_info.get("metadata")
    if isinstance(cmeta, str):
        try:
            cmeta = json.loads(cmeta)
        except Exception:
            cmeta = {}
    if isinstance(cmeta, dict):
        return _parse_iso_datetime(cmeta.get("created_at"))
    return None


def resolve_temporal_order(
    id_a: str,
    mem_a: Optional[Dict[str, Any]],
    id_b: str,
    mem_b: Optional[Dict[str, Any]],
) -> Tuple[str, str, bool]:
    """
    Determina el orden cronológico entre dos memorias.
    Retorna `(older_id, newer_id, is_ambiguous)`.
    """
    dt_a = _extract_created_at(mem_a)
    dt_b = _extract_created_at(mem_b)

    if dt_a is not None and dt_b is not None and dt_a != dt_b:
        if dt_a < dt_b:
            return id_a, id_b, False
        return id_b, id_a, False

    hist_a = bool((mem_a or {}).get("is_historical", False))
    hist_b = bool((mem_b or {}).get("is_historical", False))
    if hist_a != hist_b:
        if hist_a:
            return id_a, id_b, False
        return id_b, id_a, False

    # Orden ambiguo: no podemos afirmar con certeza cuál es más antigua
    return id_a, id_b, True


def plan_lifecycle_transitions(
    relationships: Sequence[Dict[str, Any]],
    memories_by_id: Dict[str, Dict[str, Any]],
    *,
    min_confidence: float = 0.70,
    now_iso: Optional[str] = None,
) -> List[LifecycleTransition]:
    """
    Planifica transiciones de ciclo de vida (`superseded` / `contested`) a partir
    de relaciones `MEMORY_ACTUALIZA` y `MEMORY_CONTRADICE`.
    - Filtra por `confidence >= min_confidence`.
    - Aplica dirección cronológica estricta (nunca deprecia la más reciente).
    - Si el orden es ambiguo, degrada `MEMORY_ACTUALIZA` a `contested`.
    - Deduplica por `older_id` dando precedencia a `superseded` sobre `contested`.
    """
    transitioned_at = now_iso or datetime.now(timezone.utc).isoformat()
    planned_by_older: Dict[str, LifecycleTransition] = {}

    for rel in relationships:
        rel_type = str(rel.get("type") or "").strip().upper()
        if rel_type not in _LIFECYCLE_RELATION_TYPES:
            continue

        try:
            confidence = float(rel.get("confidence", 0.0))
        except (TypeError, ValueError):
            confidence = 0.0
        if confidence < min_confidence:
            continue

        source_id = str(rel.get("source_id") or "").strip()
        target_id = str(rel.get("target_id") or "").strip()
        if not source_id or not target_id or source_id == target_id:
            continue

        older_id, newer_id, is_ambiguous = resolve_temporal_order(
            source_id,
            memories_by_id.get(source_id),
            target_id,
            memories_by_id.get(target_id),
        )

        if rel_type == "MEMORY_ACTUALIZA":
            target_status = MEMORY_STATUS_CONTESTED if is_ambiguous else MEMORY_STATUS_SUPERSEDED
        else:
            target_status = MEMORY_STATUS_CONTESTED

        reason = str(rel.get("reason") or rel.get("description") or rel_type).strip()[:500]
        candidate = LifecycleTransition(
            older_id=older_id,
            newer_id=newer_id,
            relation_type=rel_type,
            target_status=target_status,
            confidence=confidence,
            reason=reason,
            transitioned_at=transitioned_at,
        )

        existing = planned_by_older.get(older_id)
        if existing is None:
            planned_by_older[older_id] = candidate
        else:
            # Precedencia: superseded > contested; a igual estado, mayor confianza
            if (
                existing.target_status != MEMORY_STATUS_SUPERSEDED
                and candidate.target_status == MEMORY_STATUS_SUPERSEDED
            ):
                planned_by_older[older_id] = candidate
            elif (
                existing.target_status == candidate.target_status
                and candidate.confidence > existing.confidence
            ):
                planned_by_older[older_id] = candidate

    return list(planned_by_older.values())


async def apply_pgvector_lifecycle_transitions(
    transitions: Sequence[LifecycleTransition],
    account_id: str,
    db_session: Optional[Any] = None,
) -> int:
    """
    Aplica transiciones de ciclo de vida de forma no destructiva en
    `langchain_pg_embedding.cmetadata` (PostgreSQL), con aislamiento por `account_id`.
    Retorna el número de transiciones aplicadas (fail-open ante errores).
    """
    if not transitions or not account_id:
        return 0

    async def _run_on_session(session: Any) -> int:
        applied = 0
        for tr in transitions:
            pg_older_id = _normalize_pg_memory_id(tr.older_id)
            pg_newer_id = _normalize_pg_memory_id(tr.newer_id)

            if tr.target_status == MEMORY_STATUS_SUPERSEDED:
                patch = {
                    "memory_status": MEMORY_STATUS_SUPERSEDED,
                    "is_current": False,
                    "superseded_by": pg_newer_id,
                    "superseded_at": tr.transitioned_at,
                    "valid_to": tr.transitioned_at,
                    "lifecycle_reason": tr.reason,
                }
                sql = text("""
                    UPDATE langchain_pg_embedding
                    SET cmetadata = COALESCE(cmetadata, '{}'::jsonb) || CAST(:patch AS jsonb)
                    WHERE (id::text = :memory_id OR cmetadata->>'memory_id' = :memory_id)
                      AND (account_id = CAST(:account_id AS uuid) OR cmetadata->>'account_id' = CAST(:account_id AS text))
                """)
            else:
                patch = {
                    "memory_status": MEMORY_STATUS_CONTESTED,
                    "contradicted_by": pg_newer_id,
                    "contested_at": tr.transitioned_at,
                    "lifecycle_reason": tr.reason,
                }
                # No sobreescribir si ya estaba superseded
                sql = text("""
                    UPDATE langchain_pg_embedding
                    SET cmetadata = COALESCE(cmetadata, '{}'::jsonb) || CAST(:patch AS jsonb)
                    WHERE (id::text = :memory_id OR cmetadata->>'memory_id' = :memory_id)
                      AND (account_id = CAST(:account_id AS uuid) OR cmetadata->>'account_id' = CAST(:account_id AS text))
                      AND COALESCE(cmetadata->>'memory_status', 'active') != 'superseded'
                """)

            try:
                await session.execute(
                    sql,
                    {
                        "patch": json.dumps(patch, ensure_ascii=False),
                        "memory_id": pg_older_id,
                        "account_id": str(account_id),
                    },
                )
                applied += 1
            except Exception as err:
                logger.warning(
                    f"⚠️ [MemoryLifecycle] Error actualizando cmetadata en PG para memory_id={pg_older_id}: {err}"
                )
        try:
            await session.commit()
        except Exception as commit_err:
            logger.warning(f"⚠️ [MemoryLifecycle] Error en commit PG: {commit_err}")
        return applied

    try:
        if db_session is not None:
            return await _run_on_session(db_session)

        from core.database import SessionLocal
        from utils.db_session import DBSession

        async with DBSession(SessionLocal) as session:
            return await _run_on_session(session)
    except Exception as exc:
        logger.warning(f"⚠️ [MemoryLifecycle] Fail-open en apply_pgvector_lifecycle_transitions: {exc}")
        return 0


async def apply_neo4j_lifecycle_transitions(
    transitions: Sequence[LifecycleTransition],
    account_id: str,
    graph_db: Optional[Any] = None,
) -> int:
    """
    Sincroniza transiciones de ciclo de vida en nodos de memoria en Neo4j
    respetando aislamiento por `account_id` y convenciones bitemporales (`is_current`, `valid_to`).
    Fail-open si Neo4j no está disponible o falla.
    """
    if not transitions or not account_id:
        return 0

    try:
        db = graph_db
        if db is None:
            from knowledge_graph.graph_database import GraphDB
            db = GraphDB()

        applied = 0
        for tr in transitions:
            raw_older = str(tr.older_id)
            uuid_older = _normalize_pg_memory_id(raw_older)
            raw_newer = str(tr.newer_id)

            if tr.target_status == MEMORY_STATUS_SUPERSEDED:
                cypher = """
                    MATCH (m)
                    WHERE (m.id = $older_id OR m.original_uuid = $older_uuid)
                      AND m.account_id = $account_id
                    SET m.memory_status = 'superseded',
                        m.is_current = false,
                        m.valid_to = $valid_to,
                        m.superseded_by = $newer_id,
                        m.lifecycle_reason = $reason
                    RETURN count(m) AS updated
                """
                params = {
                    "older_id": raw_older,
                    "older_uuid": uuid_older,
                    "account_id": str(account_id),
                    "valid_to": tr.transitioned_at,
                    "newer_id": raw_newer,
                    "reason": tr.reason,
                }
            else:
                cypher = """
                    MATCH (m)
                    WHERE (m.id = $older_id OR m.original_uuid = $older_uuid)
                      AND m.account_id = $account_id
                    SET m.memory_status = CASE
                            WHEN m.memory_status = 'superseded' THEN 'superseded'
                            ELSE 'contested'
                        END,
                        m.contradicted_by = $newer_id,
                        m.contested_at = $contested_at,
                        m.lifecycle_reason = $reason
                    RETURN count(m) AS updated
                """
                params = {
                    "older_id": raw_older,
                    "older_uuid": uuid_older,
                    "account_id": str(account_id),
                    "newer_id": raw_newer,
                    "contested_at": tr.transitioned_at,
                    "reason": tr.reason,
                }

            try:
                await db.execute_query(cypher, params)
                applied += 1
            except Exception as err:
                logger.warning(
                    f"⚠️ [MemoryLifecycle] Error actualizando nodo Neo4j {raw_older}: {err}"
                )
        return applied
    except Exception as exc:
        logger.warning(f"⚠️ [MemoryLifecycle] Fail-open en apply_neo4j_lifecycle_transitions: {exc}")
        return 0


def apply_lifecycle_postprocessing(
    results: Union[Sequence[Tuple[LCDocument, float]], Sequence[LCDocument]],
    *,
    exclude_superseded: bool = True,
    contested_score_penalty: float = 0.75,
) -> Union[List[Tuple[LCDocument, float]], List[LCDocument]]:
    """
    Post-procesa resultados de recuperación (semántica `(LCDocument, score)` o FTS `LCDocument`):
    - Excluye `memory_status == "superseded"` si `exclude_superseded=True` (nunca afecta a `user_documents`).
    - Penaliza el score de memorias `contested` multiplicando por `contested_score_penalty`
      y añade `metadata["lifecycle_warning"]`, reordenando por score descendente.
    - Deja intactas las memorias legacy sin `memory_status`.
    """
    if not results:
        return []

    penalty = min(1.0, max(0.1, float(contested_score_penalty)))
    first = results[0]
    is_scored_tuples = isinstance(first, tuple) and len(first) == 2

    if is_scored_tuples:
        processed_scored: List[Tuple[LCDocument, float]] = []
        for doc, score in results:  # type: ignore[misc]
            meta = dict(getattr(doc, "metadata", None) or {})
            content_type = meta.get("content_type") or meta.get("type")
            status = str(meta.get("memory_status") or MEMORY_STATUS_ACTIVE).lower()

            if exclude_superseded and status == MEMORY_STATUS_SUPERSEDED and content_type != "user_documents":
                continue

            adj_score = float(score)
            if status == MEMORY_STATUS_CONTESTED and content_type != "user_documents":
                adj_score = adj_score * penalty
                meta["lifecycle_warning"] = _CONTESTED_WARNING
                doc = LCDocument(page_content=doc.page_content, metadata=meta)

            processed_scored.append((doc, adj_score))

        processed_scored.sort(key=lambda item: item[1], reverse=True)
        return processed_scored

    # Caso FTS: List[LCDocument] con `rank_score` opcional en metadata
    processed_docs: List[Tuple[LCDocument, float]] = []
    for idx, doc in enumerate(results):  # type: ignore[arg-type]
        meta = dict(getattr(doc, "metadata", None) or {})
        content_type = meta.get("content_type") or meta.get("type")
        status = str(meta.get("memory_status") or MEMORY_STATUS_ACTIVE).lower()

        if exclude_superseded and status == MEMORY_STATUS_SUPERSEDED and content_type != "user_documents":
            continue

        raw_rank = meta.get("rank_score")
        has_rank = isinstance(raw_rank, (int, float))
        adj_rank = float(raw_rank) if has_rank else float(len(results) - idx)

        if status == MEMORY_STATUS_CONTESTED and content_type != "user_documents":
            adj_rank = adj_rank * penalty
            if has_rank:
                meta["rank_score"] = adj_rank
            meta["lifecycle_warning"] = _CONTESTED_WARNING
            doc = LCDocument(page_content=doc.page_content, metadata=meta)

        processed_docs.append((doc, adj_rank))

    processed_docs.sort(key=lambda item: item[1], reverse=True)
    return [doc for doc, _ in processed_docs]
