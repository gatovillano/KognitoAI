import pytest

from core.conversational_memory_extractor import _parse_extracted_memories
from core.memory_taxonomy import (
    VALID_ENTITY_TYPES,
    VALID_RELATION_TYPES,
    normalize_entity_type,
    normalize_memory_category,
    normalize_relation_type,
)


def test_entity_type_normalization_and_aliases():
    assert normalize_entity_type("PROYECTO") == "PROJECT"
    assert normalize_entity_type("Framework") == "TECHNOLOGY"
    assert normalize_entity_type("PERSONA_INDIVIDUAL") == "PERSON"
    assert normalize_entity_type("empresa") == "ORGANIZATION"
    assert normalize_entity_type("desconocido", name="Neo4j") == "TECHNOLOGY"
    assert normalize_entity_type(None, name="Santiago", context="ciudad") == "LOCATION"
    assert normalize_entity_type("???") == "CONCEPT"
    assert "PREFERENCE" in VALID_ENTITY_TYPES
    assert "DECISION" in VALID_ENTITY_TYPES


def test_relation_type_normalization_and_aliases():
    assert normalize_relation_type("utiliza") == "USES"
    assert normalize_relation_type("depende_de") == "DEPENDS_ON"
    assert normalize_relation_type("lidera") == "LEADS"
    # "se decidió" contains the DECIDIO alias as a suffix token -> normalized to DECIDED
    assert normalize_relation_type("se decidió") == "DECIDED"
    assert normalize_relation_type("DECIDIÓ") == "DECIDED"
    assert normalize_relation_type(None) == "RELATED_TO"
    assert normalize_relation_type("algo_raro_sin_match") == "RELATED_TO"
    assert "USES" in VALID_RELATION_TYPES
    assert "PREFERS" in VALID_RELATION_TYPES


def test_memory_category_normalization():
    assert normalize_memory_category("preferencia") == "preference"
    assert normalize_memory_category("DECISIÓN") == "decision"
    assert normalize_memory_category("unknown_cat") == "general"
    assert normalize_memory_category(None) == "general"


def test_parse_extracted_memories_uses_rich_taxonomy():
    raw = """```json
    {
      "memories": [
        {
          "title": "Arquitectura de Aurora",
          "content": "Juan lidera el proyecto Aurora, que usa Neo4j y FastAPI.",
          "topic": "Proyecto Aurora",
          "category": "proyecto",
          "memory_type": "user_memory_proactive_llm",
          "entities": [
            {"name": "Juan", "type": "persona", "description": "Líder técnico"},
            {"name": "Aurora", "type": "PROYECTO", "description": "Iniciativa principal"},
            {"name": "Neo4j", "type": "base de datos"},
            {"name": "FastAPI", "type": "framework"}
          ],
          "relations": [
            {"source": "Juan", "type": "lidera", "target": "Aurora", "description": "Lidera el proyecto"},
            {"source": "Aurora", "type": "utiliza", "target": "Neo4j", "description": "Usa Neo4j"}
          ]
        }
      ]
    }
    ```"""
    parsed = _parse_extracted_memories(raw, max_items=5)
    assert len(parsed) == 1
    mem = parsed[0]
    assert mem["title"] == "Arquitectura de Aurora"
    assert mem["category"] == "project"
    by_name = {e["name"]: e for e in mem["entities"]}
    assert by_name["Juan"]["type"] == "PERSON"
    assert by_name["Juan"]["description"] == "Líder técnico"
    assert by_name["Aurora"]["type"] == "PROJECT"
    assert by_name["Neo4j"]["type"] == "TECHNOLOGY"
    assert by_name["FastAPI"]["type"] == "TECHNOLOGY"
    assert mem["relations"][0]["type"] == "LEADS"
    assert mem["relations"][1]["type"] == "USES"
