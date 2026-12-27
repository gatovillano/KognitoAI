import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from knowledge_graph.memory_graph_processor import (
    MEMORY_NODE_TYPE_MAP,
    SUPPORTED_MEMORY_TYPES,
    _extract_entities_and_relations_from_memories,
    _is_valid_entity_name,
    _resolve_and_filter_relations,
    _resolve_memory_node_type,
    _resolve_memory_source_type,
)
from extensions.kogniboard.backend.memory_bridge import (
    conversation_memory_interval,
    conversation_window_due,
    memory_enabled,
)


def test_is_valid_entity_name_filters_noise_and_keeps_canonical():
    assert _is_valid_entity_name("Neo4j") is True
    assert _is_valid_entity_name("Proyecto Aurora") is True
    assert _is_valid_entity_name("María López") is True

    # Ruido genérico, números/fechas y frases largas
    assert _is_valid_entity_name("Usuario") is False
    assert _is_valid_entity_name("Equipo") is False
    assert _is_valid_entity_name("KogniBoard") is False
    assert _is_valid_entity_name("2026-12-21") is False
    assert _is_valid_entity_name("a") is False
    assert _is_valid_entity_name("esta es una frase demasiado larga para ser entidad") is False


def test_resolve_and_filter_relations_enforces_grounding_and_confidence():
    entities = [
        {"name": "Proyecto Aurora", "type": "PROJECT", "description": ""},
        {"name": "FastAPI", "type": "TECHNOLOGY", "description": ""},
        {"name": "Neo4j", "type": "TECHNOLOGY", "description": ""},
    ]
    raw_rels = [
        # Válida con normalización de mayúsculas
        {"source": "proyecto aurora", "type": "USES", "target": "fastapi", "description": "Backend", "confidence": 0.9},
        # Duplicada
        {"source": "Proyecto Aurora", "type": "USES", "target": "FastAPI", "description": "Dup", "confidence": 0.95},
        # Confianza baja (< 0.6)
        {"source": "Proyecto Aurora", "type": "USES", "target": "Neo4j", "description": "Duda", "confidence": 0.4},
        # Entidad no existente en entities (alucinación / huérfana)
        {"source": "Proyecto Aurora", "type": "USES", "target": "MongoDB", "description": "Inventada", "confidence": 0.95},
        # Auto-relación
        {"source": "FastAPI", "type": "RELATED_TO", "target": "FastAPI", "description": "Self", "confidence": 0.9},
    ]

    rels = _resolve_and_filter_relations(raw_rels, entities)
    assert len(rels) == 1
    assert rels[0]["source"] == "Proyecto Aurora"
    assert rels[0]["target"] == "FastAPI"
    assert rels[0]["type"] == "USES"


@pytest.mark.asyncio
async def test_extract_entities_and_relations_fills_missing_relations_for_existing_entities():
    node = {
        "content": "En KogniBoard decidimos que Proyecto Aurora usará Neo4j para el grafo de conocimientos.",
        "topic": "KogniBoard: Acme",
        "type": "KOGNIBOARD_CONVERSATION",
        "_metadata": {
            "entities": [
                {"name": "Proyecto Aurora", "type": "PROJECT"},
                {"name": "Neo4j", "type": "TECHNOLOGY"},
                {"name": "Usuario", "type": "PERSON"},  # Debe filtrarse por ruido
            ],
            "relations": [],
        },
    }

    fake_llm = AsyncMock()
    fake_llm.ainvoke.return_value = SimpleNamespace(
        content=json.dumps([
            {
                "idx": 1,
                "entities": [
                    {"name": "Proyecto Aurora", "type": "PROJECT", "description": "Proyecto principal"},
                    {"name": "Neo4j", "type": "TECHNOLOGY", "description": "Base de grafos"},
                ],
                "relations": [
                    {
                        "source": "Proyecto Aurora",
                        "type": "USES",
                        "target": "Neo4j",
                        "description": "Usa Neo4j para el grafo",
                        "confidence": 0.92,
                    }
                ],
            }
        ])
    )

    with patch("knowledge_graph.memory_graph_processor._get_fast_or_user_llm", return_value=fake_llm):
        await _extract_entities_and_relations_from_memories([node], account_id="acc-1")

    assert "Usuario" not in node["entity_names"]
    assert set(node["entity_names"]) == {"Proyecto Aurora", "Neo4j"}
    assert len(node["extracted_relations"]) == 1
    assert node["extracted_relations"][0]["source"] == "Proyecto Aurora"
    assert node["extracted_relations"][0]["target"] == "Neo4j"
    assert node["extracted_relations"][0]["type"] == "USES"


def test_kogniboard_types_supported_and_bridge_enabled_by_default(monkeypatch):
    assert "user_memory" in SUPPORTED_MEMORY_TYPES
    assert "user_memory_proactive" in SUPPORTED_MEMORY_TYPES
    assert "user_memory_proactive_llm" in SUPPORTED_MEMORY_TYPES
    assert "user_document" not in SUPPORTED_MEMORY_TYPES
    assert "kogniboard_conversation" in SUPPORTED_MEMORY_TYPES
    assert "kogniboard_meeting" in SUPPORTED_MEMORY_TYPES
    assert MEMORY_NODE_TYPE_MAP["kogniboard_conversation"] == "KOGNIBOARD_CONVERSATION"
    assert MEMORY_NODE_TYPE_MAP["kogniboard_meeting"] == "KOGNIBOARD_MEETING"

    monkeypatch.delenv("KOGNIBOARD_WORKSPACE_MEMORY_ENABLED", raising=False)
    company = SimpleNamespace(workspace_id="ws-123")
    assert memory_enabled(company) is True

    monkeypatch.setenv("KOGNIBOARD_WORKSPACE_MEMORY_ENABLED", "false")
    assert memory_enabled(company) is False

    # Extracción al final de cada mensaje (intervalo = 1 por defecto)
    monkeypatch.delenv("KOGNIBOARD_WORKSPACE_MEMORY_TURN_INTERVAL", raising=False)
    assert conversation_memory_interval() == 1
    assert conversation_window_due(1) is True
    assert conversation_window_due(2) is True

    monkeypatch.delenv("AUTO_MEMORY_TURN_INTERVAL", raising=False)
    monkeypatch.delenv("AUTO_MEMORY_MIN_CHARS", raising=False)
    from core.config import settings
    fresh_settings = type(settings)()
    assert fresh_settings.auto_memory_turn_interval == 1
    assert fresh_settings.auto_memory_min_chars == 20


def test_memory_node_type_uses_semantic_nature_and_keeps_source_type():
    assert _resolve_memory_source_type("user_memory") == "USER_MEMORY"
    assert _resolve_memory_source_type("kogniboard_conversation") == "KOGNIBOARD_CONVERSATION"

    # Categoría semántica explícita prevalece sobre el origen
    assert _resolve_memory_node_type("user_memory", category="decision") == "DECISION"
    assert _resolve_memory_node_type("agent_memory", category="preference") == "PREFERENCE"
    assert _resolve_memory_node_type("kogniboard_conversation", category="goal") == "GOAL"

    # Sin categoría semántica, infiere desde la entidad principal extraída
    assert _resolve_memory_node_type(
        "kogniboard_conversation",
        category="kogniboard",
        extracted_entities=[{"name": "Proyecto Aurora", "type": "PROJECT"}],
    ) == "PROJECT"

    # Fallback semántico limpio si no hay categoría ni entidades
    assert _resolve_memory_node_type("kogniboard_meeting") == "EVENT"
    assert _resolve_memory_node_type("user_memory") == "FACT"
