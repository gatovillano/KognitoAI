import pytest

from core.prompt_manager import PromptManager
from core.skill_compactor import (
    _COMPACTION_CACHE,
    _PROCEDURAL_HEADER,
    clear_compaction_cache,
    compact_skill_instructions,
    format_procedural_skills_block,
)


def setup_function():
    clear_compaction_cache()


def test_noop_for_short_skill_and_disabled_mode():
    short_instr = "# Guía rápida\n1. Ejecuta `pytest`.\n2. Revisa los logs."
    compacted = compact_skill_instructions("short_skill", short_instr, max_chars=500)
    assert compacted == short_instr

    skills = [
        {
            "id": "big_skill",
            "name": "Big Skill",
            "description": "Desc",
            "instructions": "X" * 4000,
            "match_source": "semantic",
        }
    ]
    text_disabled, stats = format_procedural_skills_block(
        skills, max_total_chars=500, max_chars_per_skill=300, enabled=False
    )
    assert "X" * 4000 in text_disabled
    assert stats["saved_pct"] == 0.0
    assert stats["compacted_count"] == 0


def test_prunes_low_value_sections_and_long_code_blocks():
    long_code = "\n".join(f"print('line {i}')" for i in range(25))
    short_code = "pytest -q\necho done"
    instructions = (
        "# Procedimiento Principal\n"
        "1. Ejecuta el comando corto:\n"
        f"```bash\n{short_code}\n```\n"
        "2. Ejemplo extenso:\n"
        f"```python\n{long_code}\n```\n\n"
        "## Instalación\n"
        "Pasos largos de instalación que no son necesarios ahora. " * 20
        + "\n\n## Licencia\n"
        "MIT License full text. " * 30
    )

    compacted = compact_skill_instructions("demo_skill", instructions, max_chars=900, is_priority=False)
    assert len(compacted) <= 900
    assert "pytest -q" in compacted
    assert "[bloque de código omitido" in compacted
    assert "MIT License full text" not in compacted
    assert "Pasos largos de instalación" not in compacted


def test_preserves_critical_rules_in_very_long_skill():
    filler = "Texto descriptivo secundario de relleno para pruebas. " * 120
    instructions = (
        "# Manual Extenso\n"
        f"{filler}\n"
        "🚨 PROHIBIDO inventar citas o DOIs sin verificación.\n"
        "⚠️ DEBES verificar cada referencia en Crossref antes de responder.\n"
        f"{filler}\n"
    )

    compacted = compact_skill_instructions("academic-citation-rigor", instructions, max_chars=600)
    assert len(compacted) <= 600
    assert "PROHIBIDO inventar citas" in compacted
    assert "DEBES verificar cada referencia" in compacted
    assert "skill_id='academic-citation-rigor'" in compacted


def test_priority_explicit_and_critical_over_semantic():
    skills = [
        {
            "id": "sem_1",
            "name": "Semántica 1",
            "description": "Skill semántica 1",
            "instructions": "Detalle semántico 1. " * 100,
            "match_source": "semantic",
        },
        {
            "id": "sem_2",
            "name": "Semántica 2",
            "description": "Skill semántica 2",
            "instructions": "Detalle semántico 2. " * 100,
            "match_source": "semantic",
        },
        {
            "id": "explicit_skill",
            "name": "Explícita",
            "description": "Invocada por /explicit",
            "instructions": "⚠️ DEBES ejecutar el protocolo explícito paso a paso. " * 20,
            "match_source": "explicit_tag",
        },
        {
            "id": "critical_skill",
            "name": "Crítica",
            "description": "Palabra clave crítica",
            "instructions": "🚨 PROHIBIDO omitir verificación crítica. " * 20,
            "match_source": "critical_keyword",
        },
    ]

    formatted, stats = format_procedural_skills_block(
        skills,
        max_total_chars=1500,
        max_chars_per_skill=600,
        priority_max_chars=900,
        enabled=True,
    )

    # Explícita y crítica aparecen antes que las semánticas
    assert formatted.index("explicit_skill") < formatted.index("critical_skill")
    assert "DEBES ejecutar el protocolo explícito" in formatted
    assert "PROHIBIDO omitir verificación crítica" in formatted
    # Al menos una semántica sobrante pasa al índice de 1 línea
    assert stats["indexed_only_count"] >= 1
    assert "[disponible bajo demanda]" in formatted


def test_strict_global_budget_is_respected():
    skills = [
        {
            "id": f"skill_{i}",
            "name": f"Skill {i}",
            "description": f"Descripción {i}",
            "instructions": f"Instrucción detallada del paso {i}. " * 200,
            "match_source": "semantic",
        }
        for i in range(6)
    ]

    max_total = 2000
    formatted, stats = format_procedural_skills_block(
        skills,
        max_total_chars=max_total,
        max_chars_per_skill=800,
        enabled=True,
    )

    # Margen acotado para el encabezado fijo + bloque de índice de 1 línea
    assert len(formatted) <= len(_PROCEDURAL_HEADER) + max_total + 800
    assert stats["chars_after"] < stats["chars_before"]
    assert stats["saved_pct"] > 50.0


def test_hash_cache_reuses_and_invalidates_on_content_change():
    clear_compaction_cache()
    base_v1 = "Contenido largo versión 1. " * 80
    base_v2 = "Contenido largo versión 2. " * 80

    out1 = compact_skill_instructions("cached_skill", base_v1, max_chars=400)
    assert len(_COMPACTION_CACHE) == 1

    out1_again = compact_skill_instructions("cached_skill", base_v1, max_chars=400)
    assert out1_again == out1
    assert len(_COMPACTION_CACHE) == 1

    out2 = compact_skill_instructions("cached_skill", base_v2, max_chars=400)
    assert out2 != out1
    assert len(_COMPACTION_CACHE) == 2


def test_prompt_manager_integration_with_empty_and_populated_skills():
    pm = PromptManager()

    base_kwargs = dict(
        user_profile={},
        relevant_memories="",
        summary_string="",
        custom_prompt_from_profile=None,
        workspace_prompt=None,
        tools=[],
        account_id="acc-test",
        telegram_id=None,
        compact_mode=True,
    )

    # Con relevant_skills=None y [] no debe fallar
    prompt_none = pm.build_system_prompt(**base_kwargs, relevant_skills=None)
    prompt_empty = pm.build_system_prompt(**base_kwargs, relevant_skills=[])
    assert isinstance(prompt_none, str) and len(prompt_none) > 0
    assert isinstance(prompt_empty, str) and len(prompt_empty) > 0
    assert "MANUAL DE SKILLS Y PROCEDIMIENTOS RELEVANTES" not in prompt_empty

    # Con skills extensas debe compactar e incluir la sección
    prompt_with_skills = pm.build_system_prompt(
        **base_kwargs,
        relevant_skills=[
            {
                "id": "demo_proc",
                "name": "Demo Proc",
                "description": "Procedimiento de prueba",
                "instructions": "⚠️ DEBES validar el resultado.\n" + ("Relleno " * 800),
                "match_source": "semantic",
            }
        ],
    )
    assert "MANUAL DE SKILLS Y PROCEDIMIENTOS RELEVANTES" in prompt_with_skills
    assert "DEBES validar el resultado" in prompt_with_skills
    assert "skill_id='demo_proc'" in prompt_with_skills
