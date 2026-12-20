import asyncio
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from core.autonomous_heartbeat import (
    _extract_item_references,
    _merge_insight_related_items,
    _normalize_insight_key,
    _save_autonomous_heartbeat_insights,
    _score_insight_similarity,
    format_short_insight_title,
)


class _FakeScalarsResult:
    def __init__(self, items):
        self._items = list(items)

    def scalars(self):
        return self

    def all(self):
        return list(self._items)


class _FakeAsyncSession:
    def __init__(self, existing_insights):
        self.existing_insights = list(existing_insights)
        self.added = []
        self.committed = False

    async def execute(self, _stmt):
        return _FakeScalarsResult(self.existing_insights)

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        self.committed = True


class _FakeDBSessionCtx:
    def __init__(self, session):
        self._session = session

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, exc_type, exc, tb):
        return False


def _make_existing_insight(
    *,
    insight_id=1,
    title="Seguimiento pendiente con Cliente Acme",
    insight_message="El compromiso de enviar la propuesta comercial a Cliente Acme sigue pendiente desde la reunión del lunes.",
    status="pending",
    confidence_score=0.72,
    related_items=None,
    action_suggestion="Enviar propuesta hoy",
    innovation_potential=None,
):
    return SimpleNamespace(
        id=insight_id,
        title=title,
        insight_message=insight_message,
        status=status,
        confidence_score=confidence_score,
        related_items=related_items if related_items is not None else [
            {"kind": "event", "reference": "Reunión Cliente Acme", "reason": "Compromiso acordado"}
        ],
        action_suggestion=action_suggestion,
        innovation_potential=innovation_potential,
        created_at=datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc),
    )


def test_normalize_insight_key_folds_accents_and_punctuation():
    assert _normalize_insight_key("  Reunión: Acción rápida! ") == "reunion accion rapida"


def test_extract_item_references_ignores_metadata_kinds():
    items = [
        {"kind": "event", "reference": "Reunión Cliente Acme"},
        {"kind": "repetition_tracker", "is_repeated": True, "repetition_count": 2},
        {"kind": "suggested_task", "title": "Enviar correo"},
    ]
    refs = _extract_item_references(items)
    assert "event:reunion cliente acme" in refs
    assert "reunion cliente acme" in refs
    assert not any("repetition" in r or "enviar correo" in r for r in refs)


def test_score_insight_similarity_detects_shared_commitment_paraphrase():
    is_similar, reason, score = _score_insight_similarity(
        cand_title="Riesgo de retraso en propuesta Acme",
        cand_message="Aún no se ha despachado la propuesta comercial prometida a Cliente Acme tras la reunión.",
        cand_related_items=[{"kind": "event", "reference": "Reunión Cliente Acme"}],
        cand_embedding=None,
        exist_title="Seguimiento pendiente con Cliente Acme",
        exist_message="El compromiso de enviar la propuesta comercial a Cliente Acme sigue pendiente desde la reunión del lunes.",
        exist_related_items=[{"kind": "event", "reference": "Reunión Cliente Acme"}],
        exist_embedding=None,
    )
    assert is_similar is True
    assert reason in ("shared_reference", "lexical_overlap")
    assert score > 0.3


def test_score_insight_similarity_allows_distinct_insights():
    is_similar, reason, _score = _score_insight_similarity(
        cand_title="Automatizar reportes semanales de métricas",
        cand_message="Existe una oportunidad para consolidar los reportes de métricas con un script programado.",
        cand_related_items=[{"kind": "note", "reference": "Métricas Q4"}],
        cand_embedding=[0.0, 1.0, 0.0],
        exist_title="Seguimiento pendiente con Cliente Acme",
        exist_message="El compromiso de enviar la propuesta comercial a Cliente Acme sigue pendiente.",
        exist_related_items=[{"kind": "event", "reference": "Reunión Cliente Acme"}],
        exist_embedding=[1.0, 0.0, 0.0],
    )
    assert is_similar is False
    assert reason == "none"


def test_merge_insight_related_items_deduplicates_and_increments_tracker():
    existing_items = [
        {"kind": "event", "reference": "Reunión Cliente Acme", "reason": "Original"},
        {"kind": "suggested_task", "title": "Enviar propuesta"},
    ]
    merged, count = _merge_insight_related_items(
        existing_items=existing_items,
        new_items=[
            {"kind": "event", "reference": "Reunión Cliente Acme", "reason": "Duplicado"},
            {"kind": "note", "reference": "Notas Acme", "reason": "Contexto extra"},
        ],
        new_suggested_actions=[
            {"kind": "suggested_task", "title": "Enviar propuesta"},
            {"kind": "suggested_task", "title": "Confirmar recepción"},
        ],
        new_title="Riesgo de retraso en propuesta Acme",
        now_iso="2026-12-17T20:00:00+00:00",
        existing_created_at=datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc),
    )
    assert count == 2
    trackers = [i for i in merged if i.get("kind") == "repetition_tracker"]
    assert len(trackers) == 1
    assert trackers[0]["repetition_count"] == 2
    assert trackers[0]["last_seen_at"] == "2026-12-17T20:00:00+00:00"
    assert "Riesgo de retraso en propuesta Acme" in trackers[0]["consolidated_titles"]

    non_tracker = [i for i in merged if i.get("kind") != "repetition_tracker"]
    assert len(non_tracker) == 4  # original event + original task + new note + new task


def test_save_consolidates_pending_duplicate_instead_of_inserting():
    existing = _make_existing_insight(insight_id=10, confidence_score=0.70)
    fake_session = _FakeAsyncSession([existing])
    account_id = str(uuid.uuid4())
    stats = {}

    candidate = {
        "title": "Riesgo de retraso en propuesta Acme",
        "insight_message": "Todavía falta enviar la propuesta comercial prometida a Cliente Acme luego de la reunión.",
        "confidence_score": 0.88,
        "action_suggestion": "Enviar propuesta hoy",
        "innovation_potential": "Usar plantilla automatizada de propuestas",
        "related_items": [
            {"kind": "event", "reference": "Reunión Cliente Acme", "reason": "Mismo compromiso"},
            {"kind": "note", "reference": "Borrador propuesta", "reason": "Nuevo insumo"},
        ],
        "suggested_actions": [
            {"kind": "suggested_task", "title": "Enviar propuesta a Acme"},
        ],
    }

    with (
        patch("core.autonomous_heartbeat.DBSession", return_value=_FakeDBSessionCtx(fake_session)),
        patch("core.autonomous_heartbeat._compute_insight_embeddings", new=AsyncMock(return_value=[None, None])),
    ):
        created = asyncio.run(
            _save_autonomous_heartbeat_insights(
                account_id=account_id,
                insights=[candidate],
                dedup_stats=stats,
            )
        )

    assert created == []
    assert len(fake_session.added) == 0
    assert fake_session.committed is True
    assert stats == {"created": 0, "consolidated": 1, "suppressed": 0}
    assert existing.confidence_score == 0.88
    assert existing.innovation_potential == "Usar plantilla automatizada de propuestas"
    tracker = next(i for i in existing.related_items if i.get("kind") == "repetition_tracker")
    assert tracker["repetition_count"] == 2


def test_save_suppresses_duplicate_of_rejected_or_accepted_insight():
    rejected = _make_existing_insight(insight_id=20, status="rejected")
    fake_session = _FakeAsyncSession([rejected])
    account_id = str(uuid.uuid4())
    stats = {}

    candidate = {
        "title": "Seguimiento pendiente con Cliente Acme",
        "insight_message": "El compromiso de enviar la propuesta comercial a Cliente Acme sigue pendiente desde la reunión del lunes.",
        "confidence_score": 0.9,
        "related_items": [],
        "suggested_actions": [],
    }

    with (
        patch("core.autonomous_heartbeat.DBSession", return_value=_FakeDBSessionCtx(fake_session)),
        patch("core.autonomous_heartbeat._compute_insight_embeddings", new=AsyncMock(return_value=[None, None])),
    ):
        created = asyncio.run(
            _save_autonomous_heartbeat_insights(
                account_id=account_id,
                insights=[candidate],
                dedup_stats=stats,
            )
        )

    assert created == []
    assert len(fake_session.added) == 0
    assert fake_session.committed is False
    assert stats == {"created": 0, "consolidated": 0, "suppressed": 1}


def test_save_deduplicates_semantic_embedding_and_within_batch_duplicates():
    fake_session = _FakeAsyncSession([])
    account_id = str(uuid.uuid4())
    stats = {}

    candidates = [
        {
            "title": "Bloqueo en entrega del informe financiero",
            "insight_message": "El cierre del informe financiero depende de datos aún no confirmados por contabilidad.",
            "confidence_score": 0.8,
            "related_items": [{"kind": "task", "reference": "Informe financiero"}],
            "suggested_actions": [],
        },
        {
            "title": "Dependencia abierta en reporte contable",
            "insight_message": "Faltan cifras de finanzas para concluir el documento trimestral.",
            "confidence_score": 0.85,
            "related_items": [{"kind": "note", "reference": "Cierre Q4"}],
            "suggested_actions": [],
        },
        {
            "title": "Oportunidad de talleres internos de IA",
            "insight_message": "Varias conversaciones muestran interés del equipo en sesiones prácticas sobre agentes.",
            "confidence_score": 0.75,
            "related_items": [{"kind": "thread", "reference": "Capacitación equipo"}],
            "suggested_actions": [],
        },
    ]

    # Primeros dos candidatos tienen embeddings casi idénticos; el tercero es ortogonal
    mock_embeddings = [
        [0.9, 0.1, 0.0],
        [0.89, 0.12, 0.0],
        [0.0, 0.0, 1.0],
    ]

    with (
        patch("core.autonomous_heartbeat.DBSession", return_value=_FakeDBSessionCtx(fake_session)),
        patch("core.autonomous_heartbeat._compute_insight_embeddings", new=AsyncMock(return_value=mock_embeddings)),
    ):
        created = asyncio.run(
            _save_autonomous_heartbeat_insights(
                account_id=account_id,
                insights=candidates,
                dedup_stats=stats,
            )
        )

    assert len(created) == 2
    assert len(fake_session.added) == 2
    assert fake_session.committed is True
    assert stats == {"created": 2, "consolidated": 1, "suppressed": 0}
    # El primer registro agregado debe haber absorbido el segundo candidato
    first_record = fake_session.added[0]
    assert first_record.confidence_score == 0.85
    assert len(first_record.title.split()) <= 2
    assert "insight" not in first_record.title.lower()
    tracker = next(i for i in first_record.related_items if i.get("kind") == "repetition_tracker")
    assert tracker["repetition_count"] == 2


def test_format_short_insight_title_rules():
    assert format_short_insight_title("Bloqueo técnico") == "Bloqueo técnico"
    assert format_short_insight_title("IA generativa") == "IA generativa"
    assert format_short_insight_title("Insight: Rutina diaria") == "Rutina diaria"
    assert format_short_insight_title("Seguimiento pendiente con Cliente Acme") == "Seguimiento pendiente"
    assert format_short_insight_title(
        "Insight Insight",
        "La consulta sobre IA generativa, agentes y razonamiento se alinea directamente.",
    ) == "Consulta IA"
    assert format_short_insight_title(
        None,
        "El hilo de saludos quedó interrumpido por fallos del ejecutable agy.",
    ) == "Hilo saludos"
    assert format_short_insight_title("", "", "opportunity") == "Oportunidad"
    assert format_short_insight_title("Insight", "", "insight") == "Hallazgo"
