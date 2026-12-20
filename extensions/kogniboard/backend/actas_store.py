"""
Almacenamiento y búsqueda vectorial de Actas de KogniBoard (Videollamadas + Chats 1 a 1).

- Persiste cada acta completa (sin truncar) en `boardroom_actas` con un título descriptivo del tema.
- Vectoriza el contenido por fragmentos en `boardroom_acta_embeddings` usando `pgvector` y `core.embedding_manager`.
- Expone herramientas para que los agentes puedan:
  1. Listar todas las actas con su título, fecha, origen e ID.
  2. Buscar semánticamente en las actas vectorizadas (con fallback léxico automático).
  3. Recuperar el contenido completo de un acta específica por ID o título.
"""

import asyncio
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import (
    BoardroomActa,
    BoardroomActaEmbedding,
    BoardroomCompany,
    BoardroomMeeting,
)

logger = logging.getLogger("kogniboard.actas")

# Protege la inicialización perezosa del servicio de embeddings ante llamadas concurrentes.
_EMBEDDING_INIT_LOCK: Optional[asyncio.Lock] = None


def _embedding_init_lock() -> asyncio.Lock:
    global _EMBEDDING_INIT_LOCK
    if _EMBEDDING_INIT_LOCK is None:
        _EMBEDDING_INIT_LOCK = asyncio.Lock()
    return _EMBEDDING_INIT_LOCK


async def _ensure_embedding_service(account_id: Optional[UUID] = None) -> None:
    """Inicializa los servicios de embeddings si no están listos, sin romper la búsqueda."""
    async with _embedding_init_lock():
        # Servicio propio de KognitoAI `core.embedding_manager`.
        try:
            from core.embedding_manager import get_embedding_service

            await get_embedding_service()
        except Exception as exc:
            logger.warning(f"[KogniBoard Actas] No se pudo inicializar core.embedding_manager: {exc}")

        # Servicio global usado por NotesManager / `utils.embeddings`.
        try:
            from utils.embeddings import get_embedding_service as get_utils_embedding_service
            from utils.embeddings import initialize_embeddings

            if get_utils_embedding_service() is None:
                await initialize_embeddings(account_id=account_id)
        except Exception as exc:
            logger.warning(f"[KogniBoard Actas] No se pudo inicializar utils.embeddings: {exc}")


async def _fresh_internal_embedding_service():
    """Crea un servicio interno fresco, forzando la carga del modelo si hace falta."""
    from core.embedding_manager import KognitoInternalEmbeddingService

    return KognitoInternalEmbeddingService(
        model_name=KognitoInternalEmbeddingService.DEFAULT_MODEL_NAME
    )


def _is_not_initialized_error(exc: BaseException) -> bool:
    msg = str(exc or "").lower()
    return "inicializado" in msg or "not initialized" in msg or "no inicializado" in msg


async def _aembed_query(text: str, account_id: Optional[UUID] = None) -> Optional[List[float]]:
    """Embedding para una consulta, asegurando inicialización y reintentando si el modelo no está listo."""
    await _ensure_embedding_service(account_id)
    try:
        from core.embedding_manager import aembed_query

        return await aembed_query(text, account_id=account_id)
    except ValueError as exc:
        if not _is_not_initialized_error(exc):
            raise
        service = await _fresh_internal_embedding_service()
        return await service.aembed_query(text)


async def _aembed_documents(texts: List[str], account_id: Optional[UUID] = None) -> Optional[List[List[float]]]:
    """Embeddings para documentos, asegurando inicialización y reintentando si el modelo no está listo."""
    await _ensure_embedding_service(account_id)
    try:
        from core.embedding_manager import aembed_documents

        return await aembed_documents(texts, account_id=account_id)
    except ValueError as exc:
        if not _is_not_initialized_error(exc):
            raise
        service = await _fresh_internal_embedding_service()
        return await service.aembed_documents(texts)



def extract_topic_title_from_markdown(markdown: str, fallback: str = "Acta de reunión") -> str:
    """Extrae un título limpio del primer encabezado Markdown si existe."""
    for line in (markdown or "").splitlines():
        s = line.strip()
        if s.startswith("#"):
            cleaned = re.sub(r"^#+\s*", "", s).replace("**", "").strip()
            cleaned = re.sub(r"^acta\s*[:\-–—]\s*", "", cleaned, flags=re.IGNORECASE).strip()
            if len(cleaned) >= 4:
                return cleaned[:240]
    return (fallback or "Acta de reunión").strip()[:240]


def chunk_acta_text(
    title: str,
    markdown: str,
    chunk_size: int = 1000,
    overlap: int = 160,
) -> List[str]:
    """Divide un acta en fragmentos solapados preservando el título en cada bloque para mejorar el embedding."""
    text = (markdown or "").strip()
    if not text:
        return []

    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    chunks: List[str] = []
    current = ""
    header = f"Título del acta: {title.strip()}\n\n"

    for para in paragraphs:
        if len(current) + len(para) + 2 <= chunk_size:
            current = f"{current}\n\n{para}".strip() if current else para
        else:
            if current:
                chunks.append(header + current)
                tail = current[-overlap:].strip() if overlap > 0 and len(current) > overlap else ""
                current = f"{tail}\n\n{para}".strip() if tail else para
            else:
                # Párrafo más largo que chunk_size: partir por tamaño fijo
                step = max(200, chunk_size - overlap)
                for i in range(0, len(para), step):
                    piece = para[i : i + chunk_size].strip()
                    if piece:
                        chunks.append(header + piece)
                current = ""

    if current:
        chunks.append(header + current)

    return chunks or [header + text[:chunk_size]]


async def index_acta_embeddings(
    db: AsyncSession,
    acta: BoardroomActa,
) -> int:
    """Calcula y guarda los embeddings vectoriales de un acta en `boardroom_acta_embeddings`."""
    await db.execute(
        delete(BoardroomActaEmbedding).where(BoardroomActaEmbedding.acta_id == acta.id)
    )

    chunks = chunk_acta_text(acta.title, acta.summary_markdown)
    if not chunks:
        await db.flush()
        return 0

    vectors: List[Optional[List[float]]] = [None] * len(chunks)
    try:
        computed = await _aembed_documents(chunks, account_id=acta.account_id)
        if isinstance(computed, list) and len(computed) == len(chunks):
            vectors = [list(v) if v is not None else None for v in computed]
    except Exception as exc:
        logger.warning(f"[KogniBoard Actas] No se pudieron calcular embeddings para acta {acta.id}: {exc}")

    for idx, chunk_text in enumerate(chunks):
        db.add(
            BoardroomActaEmbedding(
                acta_id=acta.id,
                company_id=acta.company_id,
                account_id=acta.account_id,
                chunk_index=idx,
                chunk_text=chunk_text,
                embedding=vectors[idx],
            )
        )

    await db.flush()
    return len(chunks)


async def create_and_index_acta(
    db: AsyncSession,
    *,
    company_id: UUID,
    account_id: UUID,
    title: str,
    summary_markdown: str,
    source_type: str = "meeting",
    meeting_id: Optional[UUID] = None,
    thread_id: Optional[UUID] = None,
    participants: Optional[List[str]] = None,
    note_id: Optional[int] = None,
    created_tasks_count: int = 0,
    created_at: Optional[datetime] = None,
) -> BoardroomActa:
    """Crea un acta en `boardroom_actas` y la vectoriza en `boardroom_acta_embeddings`."""
    clean_title = (title or "").strip()[:255] or extract_topic_title_from_markdown(summary_markdown)
    acta = BoardroomActa(
        company_id=company_id,
        account_id=account_id,
        source_type=source_type,
        meeting_id=meeting_id,
        thread_id=thread_id,
        title=clean_title,
        summary_markdown=(summary_markdown or "").strip(),
        participants=list(participants or []),
        note_id=note_id,
        created_tasks_count=created_tasks_count,
        created_at=created_at or datetime.now(timezone.utc),
    )
    db.add(acta)
    await db.flush()
    await index_acta_embeddings(db, acta)
    return acta


async def sync_legacy_meeting_actas(
    db: AsyncSession,
    company_id: UUID,
) -> int:
    """Backfill idempotente: migra y vectoriza actas previas de `boardroom_meetings` que aún no estén en `boardroom_actas`."""
    meetings_stmt = (
        select(BoardroomMeeting)
        .where(
            BoardroomMeeting.company_id == company_id,
            BoardroomMeeting.status == "ended",
            BoardroomMeeting.summary_markdown.isnot(None),
        )
        .order_by(BoardroomMeeting.started_at.desc())
        .limit(50)
    )
    ended_meetings = [
        m
        for m in (await db.execute(meetings_stmt)).scalars().all()
        if (m.summary_markdown or "").strip()
    ]
    if not ended_meetings:
        return 0

    existing_stmt = select(BoardroomActa.meeting_id).where(
        BoardroomActa.company_id == company_id,
        BoardroomActa.meeting_id.isnot(None),
    )
    existing_meeting_ids = {row[0] for row in (await db.execute(existing_stmt)).all()}

    created_count = 0
    for m in ended_meetings:
        if m.id in existing_meeting_ids:
            continue
        topic_title = extract_topic_title_from_markdown(m.summary_markdown or "", fallback=m.title)
        await create_and_index_acta(
            db,
            company_id=m.company_id,
            account_id=m.account_id,
            title=topic_title,
            summary_markdown=m.summary_markdown or "",
            source_type="meeting",
            meeting_id=m.id,
            note_id=m.summary_note_id,
            created_tasks_count=m.created_tasks_count or 0,
            created_at=m.ended_at or m.started_at,
        )
        created_count += 1

    if created_count > 0:
        await db.commit()
    return created_count


def serialize_acta(acta: BoardroomActa, include_full: bool = True) -> Dict[str, Any]:
    data: Dict[str, Any] = {
        "id": str(acta.id),
        "company_id": str(acta.company_id),
        "source_type": acta.source_type,
        "meeting_id": str(acta.meeting_id) if acta.meeting_id else None,
        "thread_id": str(acta.thread_id) if acta.thread_id else None,
        "title": acta.title,
        "participants": list(acta.participants or []),
        "note_id": acta.note_id,
        "created_tasks_count": acta.created_tasks_count or 0,
        "created_at": acta.created_at.isoformat() if acta.created_at else datetime.now(timezone.utc).isoformat(),
    }
    if include_full:
        data["summary_markdown"] = acta.summary_markdown
    return data


async def list_company_actas(
    db: AsyncSession,
    company_id: UUID,
    limit: int = 50,
    include_full: bool = False,
) -> List[Dict[str, Any]]:
    """Lista las actas de la empresa (videollamadas y chats 1 a 1) ordenadas de la más reciente a la más antigua."""
    await sync_legacy_meeting_actas(db, company_id)
    stmt = (
        select(BoardroomActa)
        .where(BoardroomActa.company_id == company_id)
        .order_by(BoardroomActa.created_at.desc())
        .limit(max(1, min(limit, 100)))
    )
    actas = list((await db.execute(stmt)).scalars().all())
    return [serialize_acta(a, include_full=include_full) for a in actas]


async def get_company_acta_full(
    db: AsyncSession,
    company_id: UUID,
    identifier: str,
) -> Optional[Dict[str, Any]]:
    """Recupera el acta completa (sin truncar) por UUID exacto, prefijo de UUID o coincidencia de título."""
    await sync_legacy_meeting_actas(db, company_id)
    token = (identifier or "").strip().strip('"').strip("'")
    if not token:
        return None

    # 1. Intentar UUID exacto
    try:
        uid = UUID(token)
        stmt = select(BoardroomActa).where(
            BoardroomActa.company_id == company_id,
            BoardroomActa.id == uid,
        )
        found = (await db.execute(stmt)).scalar_one_or_none()
        if found:
            return serialize_acta(found, include_full=True)
    except Exception:
        pass

    # 2. Buscar entre las actas de la empresa por prefijo de ID o coincidencia de título
    stmt = (
        select(BoardroomActa)
        .where(BoardroomActa.company_id == company_id)
        .order_by(BoardroomActa.created_at.desc())
        .limit(100)
    )
    actas = list((await db.execute(stmt)).scalars().all())
    tok_low = token.lower()

    for a in actas:
        if str(a.id).lower().startswith(tok_low):
            return serialize_acta(a, include_full=True)

    for a in actas:
        if tok_low == (a.title or "").lower():
            return serialize_acta(a, include_full=True)

    for a in actas:
        t_low = (a.title or "").lower()
        if tok_low in t_low or t_low in tok_low:
            return serialize_acta(a, include_full=True)

    # 3. Coincidencia por palabras clave del título
    words = [w for w in re.findall(r"[a-z0-9áéíóúñ]{3,}", tok_low)]
    if words:
        best_acta = None
        best_hits = 0
        for a in actas:
            t_low = (a.title or "").lower()
            hits = sum(1 for w in words if w in t_low)
            if hits > best_hits:
                best_hits = hits
                best_acta = a
        if best_acta and best_hits > 0:
            return serialize_acta(best_acta, include_full=True)

    return None


async def reindex_actas_missing_embeddings(
    db: AsyncSession,
    company_id: UUID,
) -> int:
    """Re-vectoriza actas sin embeddings válidos (p. ej. guardadas cuando el modelo no estaba inicializado)."""
    actas = list(
        (await db.execute(select(BoardroomActa).where(BoardroomActa.company_id == company_id)))
        .scalars()
        .all()
    )
    if not actas:
        return 0
    ready_rows = (
        await db.execute(
            select(BoardroomActaEmbedding.acta_id)
            .where(
                BoardroomActaEmbedding.company_id == company_id,
                BoardroomActaEmbedding.embedding.isnot(None),
            )
            .distinct()
        )
    ).scalars().all()
    ready_ids = {row for row in ready_rows}
    reindexed = 0
    for acta in actas:
        if acta.id in ready_ids:
            continue
        try:
            await index_acta_embeddings(db, acta)
            reindexed += 1
        except Exception as exc:
            logger.warning(f"[KogniBoard Actas] No se pudo re-vectorizar acta {acta.id}: {exc}")
    await db.flush()
    return reindexed


async def search_company_actas(
    db: AsyncSession,
    company_id: UUID,
    account_id: UUID,
    query: str,
    limit: int = 5,
    workspace_id: Optional[UUID] = None,
) -> List[Dict[str, Any]]:
    """Búsqueda semántica en `boardroom_acta_embeddings` (pgvector) con fallback léxico si no hay embeddings."""
    await sync_legacy_meeting_actas(db, company_id)
    q = (query or "").strip()
    if not q:
        return []

    top_k = max(1, min(limit, 10))
    results: List[Dict[str, Any]] = []

    # Re-vectoriza actas previas guardadas sin embeddings (p. ej. si el modelo no estaba inicializado).
    try:
        await reindex_actas_missing_embeddings(db, company_id)
    except Exception as exc:
        logger.warning(f"[KogniBoard Actas] Re-vectorización previa falló, continuando: {exc}")

    # 1. Búsqueda vectorial con pgvector
    try:
        q_vec = await _aembed_query(q, account_id=account_id)
        if q_vec:
            dist_col = BoardroomActaEmbedding.embedding.cosine_distance(q_vec).label("distance")
            stmt = (
                select(BoardroomActaEmbedding, BoardroomActa, dist_col)
                .join(BoardroomActa, BoardroomActa.id == BoardroomActaEmbedding.acta_id)
                .where(
                    BoardroomActaEmbedding.company_id == company_id,
                    BoardroomActaEmbedding.embedding.isnot(None),
                )
                .order_by(dist_col.asc())
                .limit(top_k * 3)
            )
            if workspace_id is not None:
                stmt = stmt.join(
                    BoardroomCompany,
                    BoardroomCompany.id == BoardroomActaEmbedding.company_id,
                ).where(BoardroomCompany.workspace_id == workspace_id)
            rows = (await db.execute(stmt)).all()
            seen_acta_ids: set[UUID] = set()
            for emb_row, acta_row, dist in rows:
                if acta_row.id in seen_acta_ids:
                    continue
                seen_acta_ids.add(acta_row.id)
                similarity = round(max(0.0, 1.0 - float(dist or 0.0)), 4)
                results.append(
                    {
                        "acta_id": str(acta_row.id),
                        "title": acta_row.title,
                        "source_type": acta_row.source_type,
                        "participants": list(acta_row.participants or []),
                        "created_at": acta_row.created_at.isoformat() if acta_row.created_at else "",
                        "score": similarity,
                        "matched_excerpt": emb_row.chunk_text,
                    }
                )
                if len(results) >= top_k:
                    break
            if results:
                return results
    except Exception as exc:
        logger.warning(f"[KogniBoard Actas] Búsqueda vectorial falló, usando fallback léxico: {exc}")

    # 2. Fallback léxico (título + contenido completo)
    stmt = (
        select(BoardroomActa)
        .where(BoardroomActa.company_id == company_id)
        .order_by(BoardroomActa.created_at.desc())
        .limit(80)
    )
    if workspace_id is not None:
        stmt = stmt.join(
            BoardroomCompany,
            BoardroomCompany.id == BoardroomActa.company_id,
        ).where(BoardroomCompany.workspace_id == workspace_id)
    actas = list((await db.execute(stmt)).scalars().all())
    terms = [w for w in re.findall(r"[a-z0-9áéíóúñ]{3,}", q.lower())] or [q.lower()]
    scored = []
    for a in actas:
        haystack = f"{a.title}\n{a.summary_markdown}".lower()
        hits = sum(2 if t in (a.title or "").lower() else 1 for t in terms if t in haystack)
        if hits > 0:
            scored.append((hits, a))
    scored.sort(key=lambda x: x[0], reverse=True)
    for hits, a in scored[:top_k]:
        results.append(
            {
                "acta_id": str(a.id),
                "title": a.title,
                "source_type": a.source_type,
                "participants": list(a.participants or []),
                "created_at": a.created_at.isoformat() if a.created_at else "",
                "score": round(min(1.0, hits / max(1, len(terms) * 2)), 4),
                "matched_excerpt": (a.summary_markdown or "")[:700],
            }
        )
    return results
