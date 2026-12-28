import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import core.agent as agent


def test_should_use_graph_context_heuristics():
    assert agent.should_use_graph_context("") is False
    assert agent.should_use_graph_context("hola") is False
    assert agent.should_use_graph_context("hola que tal") is False

    # Palabras clave relacionales
    assert agent.should_use_graph_context("¿Cómo se relaciona X con Y?") is True
    # Consulta larga (>6 palabras) también activa el grafo
    assert agent.should_use_graph_context(
        "necesito un análisis detallado de este asunto"
    ) is True


def test_retrieve_graph_context_skips_when_heuristic_false():
    with patch.object(
        agent, "get_shared_graph_dependencies", new=AsyncMock()
    ) as deps_mock:
        result = asyncio.run(
            agent.retrieve_graph_context("hola", account_id="acc-1")
        )

    assert result == {}
    deps_mock.assert_not_called()


def test_retrieve_graph_context_returns_graph_output():
    fake_graph_db = MagicMock()
    fake_graph_db.get_available_datasets = AsyncMock(
        return_value=[{"name": "Agent Memories"}]
    )
    fake_reasoning_node = MagicMock()
    fake_reasoning_node.ainvoke = AsyncMock(
        return_value={
            "graph_context": "**Nodo del Grafo [1]:** Test",
            "graph_sources": [
                {
                    "id": 1,
                    "title": "Nodo: Test",
                    "url": "graph://node/1",
                    "snippet": "desc",
                    "type": "graph",
                }
            ],
        }
    )

    with patch.object(
        agent,
        "get_shared_graph_dependencies",
        new=AsyncMock(return_value=(fake_graph_db, MagicMock())),
    ), patch(
        "knowledge_graph.graph_reasoning_node.GraphReasoningNode",
        return_value=fake_reasoning_node,
    ) as reasoning_cls:
        result = asyncio.run(
            agent.retrieve_graph_context(
                "¿Cómo se relaciona el grafo con la memoria?",
                account_id="acc-1",
                workspace_id="ws-1",
            )
        )

    assert result["graph_context"].startswith("**Nodo del Grafo [1]:**")
    assert len(result["graph_sources"]) == 1
    reasoning_cls.assert_called_once_with(fake_graph_db)
    fake_reasoning_node.ainvoke.assert_awaited_once()
    assert fake_reasoning_node.ainvoke.await_args.kwargs["target_datasets"] == [
        "Agent Memories"
    ]


def test_select_graph_datasets_uses_fast_llm_router():
    fake_graph_db = MagicMock()
    fake_graph_db.get_available_datasets = AsyncMock(
        return_value=[{"name": "Agent Memories"}, {"name": "Documentos"}]
    )
    fake_llm = MagicMock()
    fake_llm.ainvoke = AsyncMock(return_value=SimpleNamespace(content='["Documentos"]'))

    with patch.object(
        agent, "get_llm_for_user", new=AsyncMock(return_value=fake_llm)
    ):
        datasets = asyncio.run(
            agent._select_graph_target_datasets(
                graph_db=fake_graph_db,
                account_id="acc-1",
                workspace_id="ws-1",
                user_message="consulta sobre documentos",
            )
        )

    assert datasets == ["Documentos"]
    fake_llm.ainvoke.assert_awaited_once()


def test_select_graph_datasets_falls_back_to_agent_memories():
    fake_graph_db = MagicMock()
    fake_graph_db.get_available_datasets = AsyncMock(
        return_value=[{"name": "Agent Memories"}, {"name": "Documentos"}]
    )
    fake_llm = MagicMock()
    fake_llm.ainvoke = AsyncMock(side_effect=RuntimeError("boom"))

    with patch.object(
        agent, "get_llm_for_user", new=AsyncMock(return_value=fake_llm)
    ):
        datasets = asyncio.run(
            agent._select_graph_target_datasets(
                graph_db=fake_graph_db,
                account_id="acc-1",
                workspace_id="ws-1",
                user_message="consulta",
            )
        )

    assert datasets == ["Agent Memories"]
