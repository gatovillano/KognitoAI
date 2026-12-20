# tests/test_memory_graph_processor.py

import asyncio
import importlib.util
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import AIMessage


def _load_real_kg_module(mod_name: str, rel_path: str):
    """Carga el módulo real de knowledge_graph evitando el auto-mock de tests/conftest.py."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    full_path = os.path.join(root, rel_path)
    spec = importlib.util.spec_from_file_location(mod_name, full_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


_real_neo4j_adapter = _load_real_kg_module(
    "real_neo4j_adapter_mod",
    os.path.join("knowledge_graph", "neo4j_adapter.py"),
)
mgp = _load_real_kg_module(
    "real_memory_graph_processor_mod",
    os.path.join("knowledge_graph", "memory_graph_processor.py"),
)


def test_neo4j_adapter_memory_nodes_null_workspace_and_entity_query():
    """
    Verifica que:
      1. create_memory_nodes guarda workspace_id=None (NULL en Neo4j) cuando no hay workspace,
         permitiendo consultas en global_context (`workspace_id IS NULL`).
      2. get_existing_entity_ids_for_account(..., require_embedding=False) no filtra por
         `e.embedding IS NOT NULL`, recuperando entidades de documentos y conceptos.
    """
    fake_db = MagicMock()
    fake_db._driver = MagicMock(closed=False)
    fake_db.execute_query = AsyncMock(return_value=[{"created": 1}])

    adapter = _real_neo4j_adapter.Neo4jAdapter(fake_db)
    count = asyncio.run(
        adapter.create_memory_nodes(
            [
                {
                    "id": "memory_1",
                    "name": "Memoria Global",
                    "content": "Hecho global del usuario",
                    "workspace_id": "",
                    "account_id": "acc-1",
                    "entity_names": ["KognitoAI"],
                }
            ]
        )
    )
    assert count == 1
    sent_nodes = fake_db.execute_query.call_args.args[1]["nodes"]
    assert sent_nodes[0]["workspace_id"] is None
    assert sent_nodes[0]["entities"] == ["KognitoAI"]

    fake_db.execute_query = AsyncMock(return_value=[{"id": "ent_1", "name": "KognitoAI", "embedding": None}])
    ents = asyncio.run(
        adapter.get_existing_entity_ids_for_account(
            account_id="acc-1",
            workspace_id=None,
            restrict_workspace=True,
            require_embedding=False,
        )
    )
    assert len(ents) == 1
    executed_cypher = fake_db.execute_query.call_args.args[0]
    assert "e.embedding IS NOT NULL" not in executed_cypher


def test_schedule_does_not_trigger_if_below_threshold():
    with (
        patch.object(
            mgp,
            "get_unprocessed_memories_count",
            new=AsyncMock(return_value=mgp.MEMORY_PROCESSING_THRESHOLD - 1),
        ) as mock_count,
        patch.object(mgp.asyncio, "create_task") as mock_create_task,
    ):
        asyncio.run(mgp.schedule_memory_graph_processing(account_id="test_account"))
        mock_count.assert_awaited_once_with("test_account")
        mock_create_task.assert_not_called()


def test_schedule_triggers_if_at_or_above_threshold():
    def _consume_coro(coro):
        coro.close()
        return MagicMock()

    with (
        patch.object(
            mgp,
            "get_unprocessed_memories_count",
            new=AsyncMock(return_value=mgp.MEMORY_PROCESSING_THRESHOLD),
        ) as mock_count,
        patch.object(mgp.asyncio, "create_task", side_effect=_consume_coro) as mock_create_task,
    ):
        asyncio.run(mgp.schedule_memory_graph_processing(account_id="test_account"))
        mock_count.assert_awaited_once_with("test_account")
        mock_create_task.assert_called_once()


def test_process_memory_batches_does_nothing_if_no_memories():
    with (
        patch.object(
            mgp,
            "get_unprocessed_memories",
            new=AsyncMock(return_value=[]),
        ) as mock_get,
        patch.object(
            mgp,
            "mark_memories_as_processed",
            new=AsyncMock(),
        ) as mock_mark,
        patch.object(mgp, "GraphDB") as mock_graph_db,
    ):
        asyncio.run(mgp.process_memory_batches(account_id="acc_empty"))
        mock_get.assert_awaited_once_with("acc_empty", limit=mgp.MEMORY_BATCH_LIMIT)
        mock_graph_db.assert_not_called()
        mock_mark.assert_not_awaited()


def test_cross_batch_linking_for_single_new_memory():
    """
    Una sola memoria nueva en el lote debe poder enlazarse con una memoria histórica
    (cross-lote) combinando similitud moderada + entidad compartida + clasificación LLM.
    """
    new_docs = [
        {
            "document_id": "memory_new_1",
            "title": "Migración de Aurora",
            "content": "Se decidió migrar el backend de Proyecto Aurora a FastAPI.",
            "workspace_id": "ws-1",
            "workspace": "Aurora WS",
            "embedding": [0.8, 0.6, 0.0],
            "entity_names": ["Proyecto Aurora", "FastAPI"],
            "metadata": {"topic": "Backend Aurora", "category": "decision"},
        }
    ]
    historical_docs = [
        {
            "document_id": "memory_hist_1",
            "title": "Liderazgo Aurora",
            "content": "Juan lidera Proyecto Aurora usando Neo4j como base de grafos.",
            "workspace_id": "ws-1",
            "workspace": "Aurora WS",
            "entity_names": ["Juan", "Proyecto Aurora", "Neo4j"],
            "metadata": {
                "topic": "Grafo Aurora",
                "category": "project",
                "entities": [{"name": "Proyecto Aurora", "type": "PROJECT"}],
            },
            "is_historical": True,
        }
    ]
    # Similitud moderada (0.52) que antes se descartaba (< 0.78), pero comparte "Proyecto Aurora"
    precomputed = {("memory_hist_1", "memory_new_1"): 0.52}

    fake_llm = MagicMock()
    fake_llm.ainvoke = AsyncMock(
        return_value=AIMessage(
            content='[{"idx": 1, "type": "MEMORY_COMPLEMENTA", "description": "Ambas definen la arquitectura técnica de Proyecto Aurora"}]'
        )
    )

    fake_adapter = MagicMock()
    fake_adapter.create_conceptual_relationships = AsyncMock()
    fake_graph_integration = MagicMock()
    fake_graph_integration.hybrid_adapter = fake_adapter

    with patch.object(
        mgp,
        "_get_fast_or_user_llm",
        new=AsyncMock(return_value=fake_llm),
    ):
        created = asyncio.run(
            mgp._create_memory_to_memory_relationships(
                memory_documents=new_docs,
                graph_integration=fake_graph_integration,
                account_id="acc-1",
                historical_documents=historical_docs,
                precomputed_similarities=precomputed,
            )
        )

    assert created == 1
    fake_adapter.create_conceptual_relationships.assert_awaited_once()
    rels = fake_adapter.create_conceptual_relationships.call_args.kwargs["relationships"]
    assert len(rels) == 1
    assert rels[0]["source_id"] == "memory_new_1"
    assert rels[0]["target_id"] == "memory_hist_1"
    assert rels[0]["type"] == "MEMORY_COMPLEMENTA"
    assert any(sig.startswith("entity:proyecto aurora") for sig in rels[0]["shared_signals"])


def test_llm_none_discards_spurious_memory_pair():
    """
    Si el LLM clasifica un par candidato como NONE, no se debe persistir ninguna arista ruidosa.
    """
    docs = [
        {
            "document_id": "memory_1",
            "title": "Café",
            "content": "El usuario prefiere tomar café expreso por la mañana.",
            "workspace_id": "",
            "embedding": [0.9, 0.4, 0.0],
            "entity_names": [],
            "metadata": {"topic": "Bebidas", "category": "preference"},
        },
        {
            "document_id": "memory_2",
            "title": "Horario",
            "content": "El usuario prefiere programar reuniones por la mañana.",
            "workspace_id": "",
            "embedding": [0.88, 0.45, 0.0],
            "entity_names": [],
            "metadata": {"topic": "Agenda", "category": "preference"},
        },
    ]

    fake_llm = MagicMock()
    fake_llm.ainvoke = AsyncMock(
        return_value=AIMessage(
            content='[{"idx": 1, "type": "NONE", "description": "Sin relación sustantiva"}]'
        )
    )

    fake_adapter = MagicMock()
    fake_adapter.create_conceptual_relationships = AsyncMock()
    fake_graph_integration = MagicMock()
    fake_graph_integration.hybrid_adapter = fake_adapter

    with patch.object(
        mgp,
        "_get_fast_or_user_llm",
        new=AsyncMock(return_value=fake_llm),
    ):
        created = asyncio.run(
            mgp._create_memory_to_memory_relationships(
                memory_documents=docs,
                graph_integration=fake_graph_integration,
                account_id="acc-1",
            )
        )

    assert created == 0
    fake_adapter.create_conceptual_relationships.assert_not_awaited()


def test_entity_extraction_reuses_existing_without_embedding_and_creates_new_hubs():
    """
    Verifica que:
      1. Las entidades existentes en Neo4j SIN `embedding` (ej. entidades de documentos)
         se enlazan léxica/canónicamente reutilizando su ID exacto.
      2. Las entidades nuevas extraídas de la memoria crean nodos `:Entity` aislados por workspace
         y relaciones entidad↔entidad.
      3. Se crean enlaces `MEMORY_MENTIONS` hacia ambas entidades.
    """
    memory_nodes = [
        {
            "id": "memory_abc",
            "name": "Stack de KognitoAI",
            "content": "El proyecto KognitoAI utiliza Neo4j y FastAPI para el grafo.",
            "topic": "Arquitectura KognitoAI",
            "workspace_id": "ws-alpha",
            "workspace": "Alpha",
            "embedding": [0.5, 0.5, 0.5],
            "extracted_entities": [
                {"name": "KognitoAI", "type": "PROJECT", "description": "Plataforma IA"},
                {"name": "FastAPI", "type": "TECHNOLOGY", "description": "Framework API"},
            ],
            "extracted_relations": [
                {"source": "KognitoAI", "type": "USES", "target": "FastAPI", "description": "API backend"}
            ],
            "entity_names": ["KognitoAI", "FastAPI"],
        }
    ]

    # En Neo4j ya existen "KognitoAI" (de un PDF previo) y "Neo4j" (mencionado en el texto), AMBOS sin embedding
    existing_neo4j_entities = [
        {"id": "doc_entity_kognitoai", "name": "KognitoAI", "type": "PROJECT", "description": "", "embedding": None},
        {"id": "doc_entity_neo4j", "name": "Neo4j", "type": "TECHNOLOGY", "description": "", "embedding": None},
    ]

    fake_adapter = MagicMock()
    fake_adapter.get_existing_entity_ids_for_account = AsyncMock(return_value=existing_neo4j_entities)
    fake_adapter.add_cognee_results_to_graph = AsyncMock(return_value={"entities_added": 1, "relationships_added": 1})
    fake_adapter.link_memories_to_entities = AsyncMock(
        side_effect=lambda memory_id, entity_ids, account_id: len(entity_ids)
    )

    with patch.object(mgp, "get_embedding_model", return_value=None):
        total_links = asyncio.run(
            mgp._link_memories_to_existing_entities(
                memory_nodes=memory_nodes,
                neo4j_adapter=fake_adapter,
                account_id="acc-1",
            )
        )

    assert total_links == 3
    fake_adapter.add_cognee_results_to_graph.assert_awaited_once()
    persisted_call = fake_adapter.add_cognee_results_to_graph.call_args.kwargs

    # Solo FastAPI debe crearse como entidad nueva (KognitoAI reutilizó doc_entity_kognitoai)
    assert len(persisted_call["entities"]) == 1
    fastapi_ent = persisted_call["entities"][0]
    expected_fastapi_id = mgp._build_scoped_entity_id("FastAPI", "acc-1", "ws-alpha")
    assert fastapi_ent["id"] == expected_fastapi_id
    assert fastapi_ent["workspace_id"] == "ws-alpha"

    # La relación KognitoAI -[:USES]-> FastAPI debe conectar doc_entity_kognitoai con expected_fastapi_id
    assert len(persisted_call["relationships"]) == 1
    rel = persisted_call["relationships"][0]
    assert rel["source_id"] == "doc_entity_kognitoai"
    assert rel["target_id"] == expected_fastapi_id
    assert rel["type"] == "USES"

    linked_ids = set(fake_adapter.link_memories_to_entities.call_args.kwargs["entity_ids"])
    assert linked_ids == {"doc_entity_kognitoai", "doc_entity_neo4j", expected_fastapi_id}


def test_strict_workspace_isolation_in_memory_linking():
    """Memorias idénticas en distintos workspaces jamás deben enlazarse entre sí."""
    docs = [
        {
            "document_id": "memory_ws_a",
            "title": "Proyecto Secreto",
            "content": "Proyecto Secreto usa Neo4j y FastAPI.",
            "workspace_id": "ws-a",
            "embedding": [1.0, 0.0, 0.0],
            "entity_names": ["Proyecto Secreto", "Neo4j"],
            "metadata": {"topic": "Secreto", "workspace_id": "ws-a"},
        },
        {
            "document_id": "memory_ws_b",
            "title": "Proyecto Secreto",
            "content": "Proyecto Secreto usa Neo4j y FastAPI.",
            "workspace_id": "ws-b",
            "embedding": [1.0, 0.0, 0.0],
            "entity_names": ["Proyecto Secreto", "Neo4j"],
            "metadata": {"topic": "Secreto", "workspace_id": "ws-b"},
        },
        {
            "document_id": "memory_global",
            "title": "Proyecto Secreto",
            "content": "Proyecto Secreto usa Neo4j y FastAPI.",
            "workspace_id": None,
            "embedding": [1.0, 0.0, 0.0],
            "entity_names": ["Proyecto Secreto", "Neo4j"],
            "metadata": {"topic": "Secreto"},
        },
    ]

    fake_adapter = MagicMock()
    fake_adapter.create_conceptual_relationships = AsyncMock()
    fake_graph_integration = MagicMock()
    fake_graph_integration.hybrid_adapter = fake_adapter

    created = asyncio.run(
        mgp._create_memory_to_memory_relationships(
            memory_documents=docs,
            graph_integration=fake_graph_integration,
            account_id="acc-1",
        )
    )
    assert created == 0
    fake_adapter.create_conceptual_relationships.assert_not_awaited()


def test_process_memory_batches_drains_multiple_batches():
    """
    Cuando hay más de 100 memorias pendientes (ej. force=True), process_memory_batches
    debe drenar todos los lotes hasta terminar.
    """
    batch_1 = [
        {
            "id": f"id-{i}",
            "document": f"Memoria sobre proyecto KognitoAI parte {i}",
            "cmetadata": {
                "type": "user_memory",
                "topic": "KognitoAI",
                "entities": [{"name": "KognitoAI", "type": "PROJECT"}],
            },
        }
        for i in range(mgp.MEMORY_BATCH_LIMIT)
    ]
    batch_2 = [
        {
            "id": f"id-{mgp.MEMORY_BATCH_LIMIT + i}",
            "document": f"Memoria adicional sobre KognitoAI parte {i}",
            "cmetadata": {
                "type": "general_memory",
                "topic": "KognitoAI",
                "entities": [{"name": "KognitoAI", "type": "PROJECT"}],
            },
        }
        for i in range(5)
    ]

    fake_adapter = MagicMock()
    fake_adapter.create_memory_nodes = AsyncMock(side_effect=lambda nodes: len(nodes))
    fake_adapter.strip_memory_embeddings = AsyncMock(return_value=0)
    fake_adapter.cleanup_orphaned_memory_documents = AsyncMock(return_value=0)
    fake_graph_db = MagicMock()

    with (
        patch.object(mgp, "reset_memories_processed_flag", new=AsyncMock(return_value=105)) as mock_reset,
        patch.object(mgp, "get_unprocessed_memories", new=AsyncMock(side_effect=[batch_1, batch_2])) as mock_get,
        patch.object(mgp, "mark_memories_as_processed", new=AsyncMock()) as mock_mark,
        patch.object(mgp, "get_embedding_model", return_value=None),
        patch.object(mgp, "_fetch_cross_batch_candidate_memories", new=AsyncMock(return_value=([], {}))),
        patch.object(mgp, "_create_memory_to_memory_relationships", new=AsyncMock(return_value=3)),
        patch.object(mgp, "_link_memories_to_existing_entities", new=AsyncMock(return_value=4)),
        patch.object(mgp, "GraphDB", return_value=fake_graph_db),
        patch.object(mgp, "Neo4jAdapter", return_value=fake_adapter),
    ):
        asyncio.run(mgp.process_memory_batches(account_id="acc-multi", force=True))

        mock_reset.assert_awaited_once_with("acc-multi")
        assert mock_get.await_count == 2
        assert mock_mark.await_count == 2
        marked_total = len(mock_mark.call_args_list[0].args[0]) + len(mock_mark.call_args_list[1].args[0])
        assert marked_total == mgp.MEMORY_BATCH_LIMIT + 5
