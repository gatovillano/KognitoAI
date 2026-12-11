#!/usr/bin/env python3
"""
Backfill de memorias conversacionales hacia el Grafo de Conocimiento (Neo4j).

Recorre hilos de chat existentes en PostgreSQL, divide cada conversación en
ventanas de N turnos, extrae memorias atómicas con el LLM rápido (con
deduplicación semántica) y al final integra los lotes pendientes en Neo4j.

Ejemplos de uso:
  # Simulación (no llama al LLM ni escribe nada)
  ./venv/bin/python scripts/backfill_conversational_memories.py --dry-run

  # Probar con los 5 hilos más recientes de una cuenta
  ./venv/bin/python scripts/backfill_conversational_memories.py --account-id <UUID> --limit 5

  # Procesar todas las conversaciones existentes cada 5 turnos (reanudable)
  ./venv/bin/python scripts/backfill_conversational_memories.py --turn-interval 5

  # Procesar un hilo puntual
  ./venv/bin/python scripts/backfill_conversational_memories.py --thread-id <UUID> --force
"""

import argparse
import asyncio
import logging
import os
import sys
import uuid
from typing import Dict, List, Optional, Sequence, Set, Tuple

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from sqlalchemy import select, text

# Asegurar que la raíz del proyecto esté en sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.config import settings
from core.conversational_memory_extractor import (
    extract_and_save_conversational_memories,
)
from core.database import ChatThread, SessionLocal
from utils.db_session import DBSession

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("backfill_conversational_memories")


def _filter_real_messages(messages: Sequence[BaseMessage]) -> List[BaseMessage]:
    """Filtra únicamente mensajes reales de conversación (Human/AI, sin resúmenes)."""
    return [
        m
        for m in messages
        if isinstance(m, (HumanMessage, AIMessage))
        and not (
            hasattr(m, "additional_kwargs")
            and isinstance(m.additional_kwargs, dict)
            and m.additional_kwargs.get("role") == "summary"
        )
    ]


def compute_thread_windows(
    real_messages: Sequence[BaseMessage],
    turn_interval: int,
    min_turns: int = 2,
    include_remainder: bool = True,
) -> List[Tuple[int, List[BaseMessage]]]:
    """
    Divide el historial real de un hilo en ventanas consecutivas de `turn_interval` turnos.

    Returns:
        Lista de tuplas `(turn_count_al_cierre, mensajes_de_la_ventana)`.
    """
    if turn_interval <= 0:
        return []

    total_msgs = len(real_messages)
    total_turns = total_msgs // 2
    if total_turns < min_turns:
        return []

    window_msgs = turn_interval * 2
    windows: List[Tuple[int, List[BaseMessage]]] = []

    cursor = 0
    while cursor + window_msgs <= total_msgs:
        end = cursor + window_msgs
        windows.append((end // 2, list(real_messages[cursor:end])))
        cursor = end

    if include_remainder and cursor < total_msgs:
        rem_msgs = list(real_messages[cursor:])
        rem_turns = len(rem_msgs) // 2
        if rem_turns >= min_turns:
            windows.append((total_turns, rem_msgs))

    return windows


async def _get_already_processed_thread_ids(account_id: Optional[str] = None) -> Set[str]:
    """Retorna IDs de hilos que ya tienen memorias conversacionales extraídas."""
    async with DBSession(SessionLocal) as db:
        if account_id:
            query = text(
                """
                SELECT DISTINCT COALESCE(thread_id::text, cmetadata->>'thread_id') AS tid
                FROM langchain_pg_embedding
                WHERE (
                    account_id = CAST(:account_id AS uuid)
                    OR cmetadata->>'account_id' = CAST(:account_id AS text)
                )
                  AND cmetadata->>'type' IN ('user_memory_proactive_llm', 'agent_memory')
                  AND (thread_id IS NOT NULL OR cmetadata->>'thread_id' IS NOT NULL)
                """
            )
            res = await db.execute(query, {"account_id": str(account_id)})
        else:
            query = text(
                """
                SELECT DISTINCT COALESCE(thread_id::text, cmetadata->>'thread_id') AS tid
                FROM langchain_pg_embedding
                WHERE cmetadata->>'type' IN ('user_memory_proactive_llm', 'agent_memory')
                  AND (thread_id IS NOT NULL OR cmetadata->>'thread_id' IS NOT NULL)
                """
            )
            res = await db.execute(query)
        return {str(row[0]) for row in res.fetchall() if row[0]}


async def _fetch_candidate_threads(
    account_id: Optional[str] = None,
    thread_id: Optional[str] = None,
    limit: Optional[int] = None,
    include_heartbeats: bool = False,
) -> List[ChatThread]:
    """Obtiene los hilos candidatos ordenados del más reciente al más antiguo."""
    async with DBSession(SessionLocal) as db:
        stmt = select(ChatThread).order_by(ChatThread.created_at.desc())

        if thread_id:
            stmt = stmt.where(ChatThread.id == uuid.UUID(thread_id))
        if account_id:
            stmt = stmt.where(ChatThread.account_id == uuid.UUID(account_id))
        if not include_heartbeats:
            stmt = stmt.where(~ChatThread.platform.like("heartbeat%"))
            stmt = stmt.where(
                (ChatThread.title.is_(None)) | (~ChatThread.title.ilike("Heartbeat%"))
            )
        if limit and limit > 0:
            stmt = stmt.limit(limit)

        res = await db.execute(stmt)
        return list(res.scalars().all())


async def _flush_graph_for_accounts(account_ids: Set[str]) -> Dict[str, int]:
    """Ejecuta `process_memory_batches` por cuenta hasta vaciar pendientes."""
    from knowledge_graph.memory_graph_processor import (
        get_unprocessed_memories_count,
        process_memory_batches,
    )

    batches_per_account: Dict[str, int] = {}
    for acc_id in sorted(account_ids):
        batches = 0
        while True:
            pending = await get_unprocessed_memories_count(acc_id)
            if pending <= 0:
                break
            logger.info(
                f"🕸️ [GRAPH] Cuenta {acc_id}: procesando lote ({pending} memorias pendientes)..."
            )
            await process_memory_batches(account_id=acc_id)
            batches += 1
            # Salvaguarda contra loops si alguna memoria falla al marcarse procesada
            new_pending = await get_unprocessed_memories_count(acc_id)
            if new_pending >= pending:
                logger.warning(
                    f"⚠️ [GRAPH] Cuenta {acc_id}: las pendientes no bajaron ({new_pending}). Deteniendo."
                )
                break
        batches_per_account[acc_id] = batches
    return batches_per_account


async def run_backfill(args: argparse.Namespace) -> None:
    from core.agent import _load_thread_history_messages

    turn_interval = args.turn_interval or settings.auto_memory_turn_interval
    logger.info(
        f"🚀 Iniciando backfill de memorias conversacionales "
        f"(intervalo={turn_interval} turnos, min_turns={args.min_turns}, "
        f"dry_run={args.dry_run}, force={args.force})"
    )

    if not args.dry_run:
        from utils.embeddings import get_embedding_model, initialize_embeddings

        acc_uuid = uuid.UUID(args.account_id) if args.account_id else None
        await initialize_embeddings(account_id=acc_uuid)
        if not get_embedding_model():
            logger.error(
                "❌ No se pudo inicializar el modelo de embeddings. Abortando backfill para no gastar llamadas LLM en vano."
            )
            return

    threads = await _fetch_candidate_threads(
        account_id=args.account_id,
        thread_id=args.thread_id,
        limit=args.limit,
        include_heartbeats=args.include_heartbeats,
    )
    if not threads:
        logger.info("ℹ️ No se encontraron hilos para procesar.")
        return

    already_processed: Set[str] = set()
    if not args.force:
        already_processed = await _get_already_processed_thread_ids(args.account_id)
        logger.info(
            f"📋 Hilos encontrados: {len(threads)} | "
            f"Hilos con memorias previas (se omitirán): {len(already_processed)}"
        )
    else:
        logger.info(f"📋 Hilos encontrados: {len(threads)} (modo --force activado)")

    stats = {
        "threads_scanned": 0,
        "threads_skipped_existing": 0,
        "threads_skipped_short": 0,
        "windows_evaluated": 0,
        "memories_saved": 0,
    }
    accounts_with_new_memories: Set[str] = set()

    for idx, thread in enumerate(threads, start=1):
        tid = str(thread.id)
        acc_id = str(thread.account_id)
        ws_id = str(thread.workspace_id) if thread.workspace_id else None
        title = (thread.title or "Sin título")[:50]

        if not args.force and tid in already_processed:
            stats["threads_skipped_existing"] += 1
            continue

        stats["threads_scanned"] += 1
        raw_messages = await _load_thread_history_messages(tid)
        if not raw_messages:
            stats["threads_skipped_short"] += 1
            continue

        real_messages = _filter_real_messages(raw_messages)
        windows = compute_thread_windows(
            real_messages=real_messages,
            turn_interval=turn_interval,
            min_turns=args.min_turns,
            include_remainder=not args.no_remainder,
        )
        if not windows:
            stats["threads_skipped_short"] += 1
            continue

        logger.info(
            f"[{idx}/{len(threads)}] Hilo '{title}' ({tid[:8]}...) — "
            f"{len(real_messages)} msgs -> {len(windows)} ventana(s)"
        )

        if args.dry_run:
            stats["windows_evaluated"] += len(windows)
            continue

        for turn_mark, window_msgs in windows:
            stats["windows_evaluated"] += 1
            saved = await extract_and_save_conversational_memories(
                account_id=acc_id,
                thread_id=tid,
                messages=window_msgs,
                turn_count=turn_mark,
                workspace_id=ws_id,
                turn_interval=max(1, len(window_msgs) // 2),
                trigger_graph=False,  # Se integra en lote al final por cuenta
            )
            if saved > 0:
                stats["memories_saved"] += saved
                accounts_with_new_memories.add(acc_id)
            if args.delay > 0:
                await asyncio.sleep(args.delay)

    graph_batches: Dict[str, int] = {}
    if not args.dry_run and not args.skip_graph and accounts_with_new_memories:
        logger.info(
            f"🕸️ Integrando memorias al Grafo de Conocimiento para "
            f"{len(accounts_with_new_memories)} cuenta(s)..."
        )
        graph_batches = await _flush_graph_for_accounts(accounts_with_new_memories)

    logger.info("=" * 60)
    logger.info("✅ RESUMEN BACKFILL DE MEMORIAS CONVERSACIONALES")
    logger.info(f"   Hilos escaneados:              {stats['threads_scanned']}")
    logger.info(f"   Hilos omitidos (ya procesados):{stats['threads_skipped_existing']}")
    logger.info(f"   Hilos omitidos (muy cortos):   {stats['threads_skipped_short']}")
    logger.info(f"   Ventanas evaluadas:            {stats['windows_evaluated']}")
    logger.info(f"   Memorias nuevas guardadas:     {stats['memories_saved']}")
    if graph_batches:
        logger.info(f"   Lotes integrados en Neo4j:     {sum(graph_batches.values())}")
    elif args.dry_run:
        logger.info("   (Modo --dry-run: no se llamó al LLM ni se modificaron datos)")
    logger.info("=" * 60)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extrae memorias de conversaciones existentes y las integra al Grafo de Conocimiento."
    )
    parser.add_argument(
        "--account-id",
        type=str,
        default=None,
        help="UUID de una cuenta específica (por defecto procesa todas).",
    )
    parser.add_argument(
        "--thread-id",
        type=str,
        default=None,
        help="UUID de un hilo específico.",
    )
    parser.add_argument(
        "--turn-interval",
        type=int,
        default=None,
        help=f"Cantidad de turnos por ventana (por defecto: {settings.auto_memory_turn_interval}).",
    )
    parser.add_argument(
        "--min-turns",
        type=int,
        default=2,
        help="Mínimo de turnos para evaluar un hilo o ventana final (por defecto: 2).",
    )
    parser.add_argument(
        "--no-remainder",
        action="store_true",
        help="No procesar la ventana final incompleta si no llega a turn-interval.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Máximo de hilos a procesar en esta ejecución.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Reprocesar incluso hilos que ya tienen memorias extraídas.",
    )
    parser.add_argument(
        "--include-heartbeats",
        action="store_true",
        help="Incluir hilos de plataforma heartbeat (omitidos por defecto).",
    )
    parser.add_argument(
        "--skip-graph",
        action="store_true",
        help="Guardar en PostgreSQL/pgvector sin disparar el procesamiento en Neo4j al final.",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=1.5,
        help="Pausa en segundos entre ventanas para evitar rate limits del LLM (por defecto: 1.5).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Solo muestra qué hilos y ventanas se procesarían, sin llamar al LLM ni escribir en BD.",
    )
    return parser


if __name__ == "__main__":
    parser = build_parser()
    cli_args = parser.parse_args()
    asyncio.run(run_backfill(cli_args))
