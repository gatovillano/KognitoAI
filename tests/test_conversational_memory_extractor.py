import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from core.conversational_memory_extractor import (
    _build_window_transcript,
    _parse_extracted_memories,
    _processed_turn_windows,
    extract_and_save_conversational_memories,
    should_extract_conversational_memories,
)


def test_should_extract_conversational_memories():
    assert should_extract_conversational_memories(0, interval=5, enabled=True) is False
    assert should_extract_conversational_memories(1, interval=5, enabled=True) is False
    assert should_extract_conversational_memories(4, interval=5, enabled=True) is False
    assert should_extract_conversational_memories(5, interval=5, enabled=True) is True
    assert should_extract_conversational_memories(10, interval=5, enabled=True) is True
    assert should_extract_conversational_memories(5, interval=5, enabled=False) is False
    assert should_extract_conversational_memories(5, interval=0, enabled=True) is False


def test_build_window_transcript_slices_and_filters():
    messages = [
        SystemMessage(content="system prompt"),
        HumanMessage(content="Mensaje viejo 1"),
        AIMessage(content="Respuesta vieja 1"),
        HumanMessage(
            content="Resumen anterior",
            additional_kwargs={"role": "summary"},
        ),
        HumanMessage(content="Trabajo en el proyecto KognitoAI con Neo4j y FastAPI."),
        AIMessage(content="Entendido, anotado."),
        HumanMessage(
            content=[
                {"type": "text", "text": "Prefiero respuestas cortas y directas."},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc"}},
            ]
        ),
        AIMessage(content="Perfecto, seré conciso."),
    ]

    transcript, user_chars = _build_window_transcript(messages, turn_interval=2)

    assert "Mensaje viejo 1" not in transcript
    assert "Resumen anterior" not in transcript
    assert "system prompt" not in transcript
    assert "Usuario: Trabajo en el proyecto KognitoAI con Neo4j y FastAPI." in transcript
    assert "Usuario: Prefiero respuestas cortas y directas." in transcript
    assert "Asistente: Perfecto, seré conciso." in transcript
    assert user_chars == len("Trabajo en el proyecto KognitoAI con Neo4j y FastAPI.") + len(
        "Prefiero respuestas cortas y directas."
    )


def test_parse_extracted_memories_structured_and_legacy():
    raw_structured = """```json
    {
      "memories": [
        {
          "content": "El usuario desarrolla KognitoAI usando FastAPI y Neo4j.",
          "topic": "Stack KognitoAI",
          "category": "project",
          "memory_type": "user_memory_proactive_llm"
        },
        {
          "content": "El usuario desarrolla KognitoAI usando FastAPI y Neo4j.",
          "topic": "Duplicado exacto",
          "category": "project",
          "memory_type": "user_memory_proactive_llm"
        },
        {
          "content": "Usar pgvector para búsqueda semántica de memorias.",
          "topic": "Arquitectura Vectorial",
          "category": "unknown_cat",
          "memory_type": "invalid_type"
        }
      ]
    }
    ```"""

    parsed = _parse_extracted_memories(raw_structured, max_items=5)
    assert len(parsed) == 2
    assert parsed[0]["topic"] == "Stack KognitoAI"
    assert parsed[0]["category"] == "project"
    assert parsed[0]["memory_type"] == "user_memory_proactive_llm"
    # Invalid category/type fall back safely
    assert parsed[1]["category"] == "general"
    assert parsed[1]["memory_type"] == "user_memory_proactive_llm"

    raw_legacy = '{"memories": ["El usuario vive en Santiago.", "ok"]}'
    parsed_legacy = _parse_extracted_memories(raw_legacy, max_items=5)
    assert len(parsed_legacy) == 1
    assert parsed_legacy[0]["content"] == "El usuario vive en Santiago."
    assert parsed_legacy[0]["memory_type"] == "user_memory_proactive_llm"


def test_extract_and_save_end_to_end():
    _processed_turn_windows.clear()

    messages = [
        HumanMessage(
            content="Hola, estoy liderando el proyecto Aurora en Santiago y usamos Neo4j para el grafo."
        ),
        AIMessage(content="¡Genial! Neo4j es excelente para grafos de conocimiento."),
        HumanMessage(
            content="También prefiero que las migraciones de base de datos siempre sean idempotentes."
        ),
        AIMessage(content="Tomado en cuenta para todas las futuras migraciones."),
    ]

    fake_llm = MagicMock()
    fake_llm.ainvoke = AsyncMock(
        return_value=AIMessage(
            content="""{
                "memories": [
                    {
                        "content": "El usuario lidera el proyecto Aurora en Santiago usando Neo4j.",
                        "topic": "Proyecto Aurora",
                        "category": "project",
                        "memory_type": "user_memory_proactive_llm"
                    },
                    {
                        "content": "El usuario prefiere migraciones de base de datos idempotentes.",
                        "topic": "Migraciones BD",
                        "category": "preference",
                        "memory_type": "agent_memory"
                    }
                ]
            }"""
        )
    )

    mock_add_memory = AsyncMock()
    mock_schedule_graph = AsyncMock()

    with (
        patch(
            "core.conversational_memory_extractor.get_llm_for_user",
            new=AsyncMock(return_value=fake_llm),
        ),
        patch(
            "core.conversational_memory_extractor._filter_semantic_duplicates",
            new=AsyncMock(side_effect=lambda account_id, candidates, threshold: candidates),
        ),
        patch(
            "core.conversational_memory_extractor.add_memory_to_vector_db",
            new=mock_add_memory,
        ),
        patch(
            "knowledge_graph.memory_graph_processor.schedule_memory_graph_processing",
            new=mock_schedule_graph,
        ),
    ):
        saved = asyncio.run(
            extract_and_save_conversational_memories(
                account_id="11111111-1111-1111-1111-111111111111",
                thread_id="22222222-2222-2222-2222-222222222222",
                messages=messages,
                turn_count=5,
                workspace_id="33333333-3333-3333-3333-333333333333",
                turn_interval=2,
            )
        )

        assert saved == 2
        assert mock_add_memory.await_count == 2
        mock_schedule_graph.assert_awaited_once_with(
            account_id="11111111-1111-1111-1111-111111111111"
        )

        # Segunda llamada para la misma ventana (thread_id, turn_count) debe omitirse
        saved_again = asyncio.run(
            extract_and_save_conversational_memories(
                account_id="11111111-1111-1111-1111-111111111111",
                thread_id="22222222-2222-2222-2222-222222222222",
                messages=messages,
                turn_count=5,
                turn_interval=2,
            )
        )
        assert saved_again == 0
        assert fake_llm.ainvoke.await_count == 1


def test_extract_skips_trivial_window():
    _processed_turn_windows.clear()

    messages = [
        HumanMessage(content="Hola"),
        AIMessage(content="¡Hola! ¿En qué te ayudo?"),
        HumanMessage(content="Gracias, ok"),
        AIMessage(content="De nada."),
    ]

    mock_get_llm = AsyncMock()
    with patch(
        "core.conversational_memory_extractor.get_llm_for_user",
        new=mock_get_llm,
    ):
        saved = asyncio.run(
            extract_and_save_conversational_memories(
                account_id="11111111-1111-1111-1111-111111111111",
                thread_id="44444444-4444-4444-4444-444444444444",
                messages=messages,
                turn_count=5,
                turn_interval=2,
            )
        )
        assert saved == 0
        mock_get_llm.assert_not_awaited()


def test_backfill_compute_thread_windows():
    import importlib.util
    import os

    script_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "scripts",
        "backfill_conversational_memories.py",
    )
    spec = importlib.util.spec_from_file_location("backfill_mod", script_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    compute_thread_windows = mod.compute_thread_windows

    # 7 turnos = 14 mensajes
    msgs = []
    for i in range(7):
        msgs.append(HumanMessage(content=f"Pregunta {i}"))
        msgs.append(AIMessage(content=f"Respuesta {i}"))

    # Con intervalo 5 y resto incluido (>=2 turnos) -> 2 ventanas: turnos 1-5 y 6-7
    windows = compute_thread_windows(msgs, turn_interval=5, min_turns=2, include_remainder=True)
    assert len(windows) == 2
    assert windows[0][0] == 5
    assert len(windows[0][1]) == 10
    assert windows[1][0] == 7
    assert len(windows[1][1]) == 4

    # Sin resto -> solo 1 ventana completa
    windows_no_rem = compute_thread_windows(msgs, turn_interval=5, min_turns=2, include_remainder=False)
    assert len(windows_no_rem) == 1
    assert windows_no_rem[0][0] == 5


def test_parse_and_persist_entities_and_relations():
    _processed_turn_windows.clear()

    raw_with_graph = """```json
    {
      "memories": [
        {
          "content": "Juan lidera el proyecto Aurora usando Neo4j y FastAPI.",
          "topic": "Proyecto Aurora",
          "category": "project",
          "memory_type": "user_memory_proactive_llm",
          "entities": [
            {"name": "Juan", "type": "PERSON"},
            {"name": "Aurora", "type": "PROJECT"},
            {"name": "Neo4j", "type": "TECHNOLOGY"},
            {"name": "Usuario", "type": "PERSON"}
          ],
          "relations": [
            {"source": "Juan", "type": "LEADS", "target": "Aurora", "description": "Juan lidera Aurora"},
            {"source": "Aurora", "type": "USES", "target": "Neo4j", "description": "Aurora usa Neo4j"}
          ]
        }
      ]
    }
    ```"""

    parsed = _parse_extracted_memories(raw_with_graph, max_items=5)
    assert len(parsed) == 1
    assert [e["name"] for e in parsed[0]["entities"]] == ["Juan", "Aurora", "Neo4j"]
    assert len(parsed[0]["relations"]) == 2
    assert parsed[0]["relations"][0]["type"] == "LEADS"

    fake_llm = MagicMock()
    fake_llm.ainvoke = AsyncMock(return_value=AIMessage(content=raw_with_graph))
    mock_add_memory = AsyncMock()
    mock_schedule_graph = AsyncMock()

    messages = [
        HumanMessage(
            content="Juan lidera el proyecto Aurora en nuestro equipo de ingeniería y usamos Neo4j junto con FastAPI para toda la capa del grafo."
        ),
        AIMessage(content="Excelente arquitectura para Aurora."),
    ]

    with (
        patch("core.conversational_memory_extractor.get_llm_for_user", new=AsyncMock(return_value=fake_llm)),
        patch(
            "core.conversational_memory_extractor._filter_semantic_duplicates",
            new=AsyncMock(side_effect=lambda account_id, candidates, threshold: candidates),
        ),
        patch("core.conversational_memory_extractor.add_memory_to_vector_db", new=mock_add_memory),
        patch("knowledge_graph.memory_graph_processor.schedule_memory_graph_processing", new=mock_schedule_graph),
    ):
        saved = asyncio.run(
            extract_and_save_conversational_memories(
                account_id="11111111-1111-1111-1111-111111111111",
                thread_id="99999999-9999-9999-9999-999999999999",
                messages=messages,
                turn_count=5,
                workspace_id="33333333-3333-3333-3333-333333333333",
                turn_interval=2,
            )
        )
        assert saved == 1
        call_kwargs = mock_add_memory.call_args.kwargs
        assert "extra_metadata" in call_kwargs
        assert len(call_kwargs["extra_metadata"]["entities"]) == 3
        assert len(call_kwargs["extra_metadata"]["relations"]) == 2


