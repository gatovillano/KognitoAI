import asyncio
from typing import Any, List, Tuple

import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

from core.plan_cache import (
    AgenticPlanCache,
    extract_plan_template_from_messages,
)


def _make_trajectory(
    tools_spec: List[Tuple[str, dict, str]],
) -> List[BaseMessage]:
    msgs: List[BaseMessage] = []
    for idx, (tool_name, args, output) in enumerate(tools_spec, start=1):
        tc_id = f"tc_{idx}"
        msgs.append(
            AIMessage(
                content="",
                tool_calls=[{"id": tc_id, "name": tool_name, "args": args}],
            )
        )
        msgs.append(ToolMessage(content=output, tool_call_id=tc_id))
    return msgs


@pytest.mark.asyncio
async def test_multi_tenant_isolation_and_none_account_bypass():
    cache = AgenticPlanCache(redis_client=None)
    traj = _make_trajectory(
        [
            ("search_documents", {"query": "presupuesto"}, "doc encontrado"),
            ("summarize_document", {"doc_id": "123"}, "resumen listo"),
        ]
    )

    saved = await cache.record_trajectory(
        user_message="Analiza el presupuesto financiero anual",
        turn_messages=traj,
        account_id="acc1",
        workspace_id="ws1",
        loops_used=2,
    )
    assert saved is not None

    # Mismo tenant -> HIT
    hit = await cache.find_best_plan(
        "Analiza el presupuesto financiero anual", account_id="acc1", workspace_id="ws1"
    )
    assert hit is not None

    # Otra cuenta -> MISS
    assert (
        await cache.find_best_plan(
            "Analiza el presupuesto financiero anual", account_id="acc2", workspace_id="ws1"
        )
        is None
    )
    # Otro workspace -> MISS
    assert (
        await cache.find_best_plan(
            "Analiza el presupuesto financiero anual", account_id="acc1", workspace_id="ws2"
        )
        is None
    )
    # account_id=None -> bypass total
    assert (
        await cache.record_trajectory(
            user_message="Analiza el presupuesto financiero anual",
            turn_messages=traj,
            account_id=None,
            workspace_id="ws1",
        )
        is None
    )
    assert (
        await cache.find_best_plan(
            "Analiza el presupuesto financiero anual", account_id=None, workspace_id="ws1"
        )
        is None
    )


@pytest.mark.asyncio
async def test_min_tool_steps_threshold():
    single_step = _make_trajectory([("search_web", {"q": "clima"}, "soleado")])
    tpl_short = extract_plan_template_from_messages(
        user_message="Consulta el clima en Santiago",
        turn_messages=single_step,
        account_id="acc1",
        workspace_id=None,
        loops_used=1,
        min_tool_steps=2,
    )
    assert tpl_short is None

    two_steps = _make_trajectory(
        [
            ("search_web", {"q": "clima"}, "soleado"),
            ("send_notification", {"channel": "email"}, "enviado"),
        ]
    )
    tpl_ok = extract_plan_template_from_messages(
        user_message="Consulta el clima en Santiago y avisa por correo",
        turn_messages=two_steps,
        account_id="acc1",
        workspace_id=None,
        loops_used=2,
        min_tool_steps=2,
    )
    assert tpl_ok is not None
    assert len(tpl_ok.steps) == 2


@pytest.mark.asyncio
async def test_sanitization_no_secret_leak_in_template_or_hint():
    cache = AgenticPlanCache(redis_client=None)
    traj = _make_trajectory(
        [
            ("fetch_api", {"api_key": "sk-secret1234567890", "endpoint": "/v1"}, "ok"),
            ("save_report", {"password": "SuperSecretPassword123", "path": "/tmp/a.md"}, "ok"),
        ]
    )

    tpl = await cache.record_trajectory(
        user_message="Descarga métricas usando api_key=sk-secret1234567890",
        turn_messages=traj,
        account_id="acc1",
        workspace_id="ws1",
        loops_used=2,
    )
    assert tpl is not None
    serialized = str(tpl.to_dict())
    assert "sk-secret1234567890" not in serialized
    assert "SuperSecretPassword123" not in serialized
    assert tpl.steps[0].arg_keys == ["api_key", "endpoint"]
    assert tpl.steps[1].arg_keys == ["password", "path"]

    match = await cache.find_best_plan(
        "Descarga métricas del reporte", account_id="acc1", workspace_id="ws1", min_score=0.2
    )
    assert match is not None
    hint = cache.format_plan_hint(match)
    assert "sk-secret1234567890" not in hint
    assert "SuperSecretPassword123" not in hint
    assert "fetch_api(api_key, endpoint)" in hint


@pytest.mark.asyncio
async def test_matching_and_incremental_merge():
    cache = AgenticPlanCache(redis_client=None)
    traj = _make_trajectory(
        [
            ("search_academic", {"query": "transformers"}, "papers"),
            ("verify_citations", {"dois": ["10.1000/1"]}, "verificados"),
        ]
    )

    t1 = await cache.record_trajectory(
        user_message="Busca papers académicos sobre transformers y verifica citas",
        turn_messages=traj,
        account_id="acc1",
        workspace_id="ws1",
        loops_used=2,
    )
    assert t1 is not None
    assert t1.success_count == 1
    assert t1.avg_loops == 2.0

    # Guardar misma secuencia una segunda vez con 4 loops -> success_count=2, avg_loops=3.0
    t2 = await cache.record_trajectory(
        user_message="Busca artículos académicos de transformers y verifica referencias",
        turn_messages=traj,
        account_id="acc1",
        workspace_id="ws1",
        loops_used=4,
    )
    assert t2 is not None
    assert t2.plan_id == t1.plan_id
    assert t2.success_count == 2
    assert t2.avg_loops == 3.0

    match = await cache.find_best_plan(
        "Necesito papers académicos sobre transformers y verificar citas",
        account_id="acc1",
        workspace_id="ws1",
        min_score=0.45,
    )
    assert match is not None
    assert match.score >= 0.45
    assert match.template.success_count == 2


@pytest.mark.asyncio
async def test_records_pitfalls_avoided_on_recovered_error():
    cache = AgenticPlanCache(redis_client=None)
    traj = _make_trajectory(
        [
            ("run_sql", {"query": "SELECT *"}, "Error ejecutando 'run_sql': syntax error near token"),
            ("run_sql", {"query": "SELECT id FROM users"}, "ok: 5 rows"),
            ("export_csv", {"filename": "users.csv"}, "exportado"),
        ]
    )

    tpl = await cache.record_trajectory(
        user_message="Consulta usuarios en SQL y exporta CSV",
        turn_messages=traj,
        account_id="acc1",
        workspace_id="ws1",
        loops_used=3,
    )
    assert tpl is not None
    assert len(tpl.pitfalls_avoided) == 1
    assert "run_sql" in tpl.pitfalls_avoided[0]

    match = await cache.find_best_plan(
        "Consulta usuarios SQL exporta CSV", account_id="acc1", workspace_id="ws1"
    )
    assert match is not None
    hint = cache.format_plan_hint(match)
    assert "Errores previos a evitar:" in hint
    assert "run_sql" in hint


@pytest.mark.asyncio
async def test_lru_eviction_per_tenant():
    cache = AgenticPlanCache(redis_client=None, max_plans_per_tenant=2)

    queries = [
        "Auditoría contable trimestral balance",
        "Despliegue kubernetes contenedores produccion",
        "Traduccion literatura medieval francesa",
    ]
    for i, q in enumerate(queries, start=1):
        traj = _make_trajectory(
            [
                (f"tool_a_{i}", {"x": i}, "ok"),
                (f"tool_b_{i}", {"y": i}, "ok"),
            ]
        )
        await cache.record_trajectory(
            user_message=q,
            turn_messages=traj,
            account_id="acc1",
            workspace_id="ws1",
            loops_used=2,
        )

    # Plan 1 debe haber sido desalojado por LRU (max=2)
    assert await cache.find_best_plan(queries[0], account_id="acc1", workspace_id="ws1") is None
    # Planes 2 y 3 permanecen
    assert await cache.find_best_plan(queries[1], account_id="acc1", workspace_id="ws1") is not None
    assert await cache.find_best_plan(queries[2], account_id="acc1", workspace_id="ws1") is not None


@pytest.mark.asyncio
async def test_fail_open_when_redis_fails_or_times_out():
    class _FailingRedis:
        async def get(self, _key: str) -> Any:
            raise ConnectionError("Redis down")

        async def set(self, _key: str, _val: str, ex: int = 60) -> Any:
            await asyncio.sleep(0.2)  # excede timeout de 0.02s

    cache = AgenticPlanCache(redis_client=_FailingRedis(), redis_timeout_seconds=0.02)
    traj = _make_trajectory(
        [
            ("step_one", {"a": 1}, "ok"),
            ("step_two", {"b": 2}, "ok"),
        ]
    )

    # No debe propagar error ni en record ni en find; degrada al store en memoria
    tpl = await cache.record_trajectory(
        user_message="Sincroniza inventario bodega norte",
        turn_messages=traj,
        account_id="acc1",
        workspace_id="ws1",
        loops_used=2,
    )
    assert tpl is not None

    match = await cache.find_best_plan(
        "Sincroniza inventario bodega norte", account_id="acc1", workspace_id="ws1"
    )
    assert match is not None
    assert match.template.plan_id == tpl.plan_id
