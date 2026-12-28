import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from langchain_core.documents import Document as LCDocument

from core.memory_lifecycle import (
    MEMORY_STATUS_CONTESTED,
    MEMORY_STATUS_SUPERSEDED,
    LifecycleTransition,
    apply_lifecycle_postprocessing,
    apply_neo4j_lifecycle_transitions,
    apply_pgvector_lifecycle_transitions,
    plan_lifecycle_transitions,
)


def test_chronological_direction_memory_actualiza_both_orientations():
    memories = {
        "memory_old": {"created_at": "2025-01-10T10:00:00Z"},
        "memory_new": {"created_at": "2026-02-15T12:00:00+00:00"},
    }

    # Orientación 1: newer -> older
    t1 = plan_lifecycle_transitions(
        relationships=[
            {
                "source_id": "memory_new",
                "target_id": "memory_old",
                "type": "MEMORY_ACTUALIZA",
                "confidence": 0.90,
                "description": "Actualización de preferencia",
            }
        ],
        memories_by_id=memories,
        min_confidence=0.70,
    )
    assert len(t1) == 1
    assert t1[0].older_id == "memory_old"
    assert t1[0].newer_id == "memory_new"
    assert t1[0].target_status == MEMORY_STATUS_SUPERSEDED

    # Orientación 2: older -> newer (invertida) -> NUNCA deprecia memory_new
    t2 = plan_lifecycle_transitions(
        relationships=[
            {
                "source_id": "memory_old",
                "target_id": "memory_new",
                "type": "MEMORY_ACTUALIZA",
                "confidence": 0.85,
            }
        ],
        memories_by_id=memories,
        min_confidence=0.70,
    )
    assert len(t2) == 1
    assert t2[0].older_id == "memory_old"
    assert t2[0].newer_id == "memory_new"
    assert t2[0].target_status == MEMORY_STATUS_SUPERSEDED


def test_tiebreak_is_historical_and_ambiguity_degrades_to_contested():
    # Sin created_at pero una es histórica y la otra es nueva -> histórica pasa a superseded
    t_hist = plan_lifecycle_transitions(
        relationships=[
            {
                "source_id": "mem_incoming",
                "target_id": "mem_hist",
                "type": "MEMORY_ACTUALIZA",
                "confidence": 0.88,
            }
        ],
        memories_by_id={
            "mem_incoming": {"is_historical": False},
            "mem_hist": {"is_historical": True},
        },
    )
    assert len(t_hist) == 1
    assert t_hist[0].older_id == "mem_hist"
    assert t_hist[0].newer_id == "mem_incoming"
    assert t_hist[0].target_status == MEMORY_STATUS_SUPERSEDED

    # Ambas sin created_at y en el mismo lote -> ambiguo -> degrada a contested
    t_amb = plan_lifecycle_transitions(
        relationships=[
            {
                "source_id": "mem_a",
                "target_id": "mem_b",
                "type": "MEMORY_ACTUALIZA",
                "confidence": 0.92,
            }
        ],
        memories_by_id={
            "mem_a": {"is_historical": False},
            "mem_b": {"is_historical": False},
        },
    )
    assert len(t_amb) == 1
    assert t_amb[0].target_status == MEMORY_STATUS_CONTESTED


def test_confidence_threshold_filters_low_confidence_relations():
    memories = {
        "m1": {"created_at": "2025-01-01T00:00:00Z"},
        "m2": {"created_at": "2026-01-01T00:00:00Z"},
    }
    transitions = plan_lifecycle_transitions(
        relationships=[
            {
                "source_id": "m2",
                "target_id": "m1",
                "type": "MEMORY_ACTUALIZA",
                "confidence": 0.65,
            },
            {
                "source_id": "m2",
                "target_id": "m1",
                "type": "MEMORY_CONTRADICE",
                "confidence": 0.69,
            },
        ],
        memories_by_id=memories,
        min_confidence=0.70,
    )
    assert transitions == []


def test_precedence_superseded_over_contested():
    memories = {
        "m_old": {"created_at": "2025-01-01T00:00:00Z"},
        "m_new_1": {"created_at": "2026-01-01T00:00:00Z"},
        "m_new_2": {"created_at": "2026-02-01T00:00:00Z"},
    }
    transitions = plan_lifecycle_transitions(
        relationships=[
            {
                "source_id": "m_new_1",
                "target_id": "m_old",
                "type": "MEMORY_CONTRADICE",
                "confidence": 0.95,
            },
            {
                "source_id": "m_new_2",
                "target_id": "m_old",
                "type": "MEMORY_ACTUALIZA",
                "confidence": 0.80,
            },
        ],
        memories_by_id=memories,
        min_confidence=0.70,
    )
    assert len(transitions) == 1
    assert transitions[0].older_id == "m_old"
    assert transitions[0].target_status == MEMORY_STATUS_SUPERSEDED
    assert transitions[0].newer_id == "m_new_2"


@pytest.mark.asyncio
async def test_pgvector_jsonb_patch_and_neo4j_cypher_no_delete():
    tr = LifecycleTransition(
        older_id="memory_11111111-1111-1111-1111-111111111111",
        newer_id="memory_22222222-2222-2222-2222-222222222222",
        relation_type="MEMORY_ACTUALIZA",
        target_status=MEMORY_STATUS_SUPERSEDED,
        confidence=0.91,
        reason="Nuevo dato reemplaza el anterior",
        transitioned_at="2026-12-21T18:00:00+00:00",
    )

    mock_session = MagicMock()
    mock_session.execute = AsyncMock()
    mock_session.commit = AsyncMock()

    applied_pg = await apply_pgvector_lifecycle_transitions(
        [tr],
        account_id="acc-123",
        db_session=mock_session,
    )
    assert applied_pg == 1
    assert mock_session.execute.await_count == 1
    sql_arg, params_arg = mock_session.execute.call_args.args
    sql_str = str(sql_arg)
    assert "DELETE" not in sql_str.upper()
    assert "UPDATE langchain_pg_embedding" in sql_str
    assert "account_id" in sql_str
    assert params_arg["account_id"] == "acc-123"
    assert params_arg["memory_id"] == "11111111-1111-1111-1111-111111111111"
    patch_dict = json.loads(params_arg["patch"])
    assert patch_dict["memory_status"] == "superseded"
    assert patch_dict["is_current"] is False
    assert patch_dict["superseded_by"] == "22222222-2222-2222-2222-222222222222"
    assert patch_dict["valid_to"] == tr.transitioned_at

    mock_graph_db = MagicMock()
    mock_graph_db.execute_query = AsyncMock(return_value=[{"updated": 1}])

    applied_neo4j = await apply_neo4j_lifecycle_transitions(
        [tr],
        account_id="acc-123",
        graph_db=mock_graph_db,
    )
    assert applied_neo4j == 1
    cypher_str, cypher_params = mock_graph_db.execute_query.call_args.args
    assert "DELETE" not in cypher_str.upper()
    assert "m.is_current = false" in cypher_str
    assert "m.valid_to = $valid_to" in cypher_str
    assert "m.account_id = $account_id" in cypher_str
    assert cypher_params["account_id"] == "acc-123"
    assert cypher_params["valid_to"] == tr.transitioned_at


def test_postprocessing_excludes_superseded_penalizes_contested_and_keeps_legacy():
    doc_superseded = LCDocument(
        page_content="Dato obsoleto",
        metadata={"memory_status": "superseded", "content_type": "user_memories"},
    )
    doc_contested = LCDocument(
        page_content="Dato en conflicto",
        metadata={"memory_status": "contested", "content_type": "user_memories"},
    )
    doc_legacy = LCDocument(
        page_content="Memoria legacy sin memory_status",
        metadata={"content_type": "user_memories"},
    )
    doc_rag = LCDocument(
        page_content="Documento RAG",
        metadata={"memory_status": "superseded", "content_type": "user_documents"},
    )

    scored_input = [
        (doc_superseded, 0.99),
        (doc_contested, 0.90),
        (doc_legacy, 0.80),
        (doc_rag, 0.70),
    ]

    # exclude_superseded=True -> excluye doc_superseded, conserva doc_rag y doc_legacy, penaliza doc_contested (0.90*0.75=0.675 < 0.80)
    filtered = apply_lifecycle_postprocessing(
        scored_input,
        exclude_superseded=True,
        contested_score_penalty=0.75,
    )
    contents = [d.page_content for d, _ in filtered]
    assert "Dato obsoleto" not in contents
    assert "Documento RAG" in contents
    assert contents[0] == "Memoria legacy sin memory_status"
    contested_entry = next((d, s) for d, s in filtered if d.page_content == "Dato en conflicto")
    assert pytest.approx(contested_entry[1], rel=1e-3) == 0.675
    assert "lifecycle_warning" in contested_entry[0].metadata

    # exclude_superseded=False -> conserva doc_superseded
    included = apply_lifecycle_postprocessing(
        scored_input,
        exclude_superseded=False,
        contested_score_penalty=0.75,
    )
    assert any(d.page_content == "Dato obsoleto" for d, _ in included)


@pytest.mark.asyncio
async def test_fail_open_on_db_and_neo4j_exceptions():
    tr = LifecycleTransition(
        older_id="m_old",
        newer_id="m_new",
        relation_type="MEMORY_ACTUALIZA",
        target_status=MEMORY_STATUS_SUPERSEDED,
        confidence=0.90,
        reason="test",
        transitioned_at="2026-12-21T18:00:00+00:00",
    )

    failing_session = MagicMock()
    failing_session.execute = AsyncMock(side_effect=RuntimeError("PG connection lost"))
    failing_session.commit = AsyncMock(side_effect=RuntimeError("PG commit failed"))

    pg_count = await apply_pgvector_lifecycle_transitions(
        [tr], account_id="acc-1", db_session=failing_session
    )
    assert pg_count == 0

    failing_graph_db = MagicMock()
    failing_graph_db.execute_query = AsyncMock(side_effect=RuntimeError("Neo4j timeout"))

    neo4j_count = await apply_neo4j_lifecycle_transitions(
        [tr], account_id="acc-1", graph_db=failing_graph_db
    )
    assert neo4j_count == 0
