from core.citation_models import (
    Source,
    SourceType,
    create_academic_source,
    remap_citation_labels_in_text,
)


def test_remap_academic_tool_local_numbers_to_global_ids():
    # El agente ya tiene 8 fuentes RAG locales; el resultado de la herramienta
    # académica numera sus obras como [1]..[2], pero sus Source.id son estables.
    source_id_map = {
        "academic_abc": "9",
        "academic_def": "10",
    }
    position_id_map = {
        "1": "9",
        "2": "10",
    }
    text = (
        "**[1] Cita APA 7 Oficial Verificada:**\n"
        "> Shevchenko & Kondratenko (2026)\n"
        "**[2] Cita APA 7 Oficial Verificada:**\n"
        "> Molina Mora (2025)\n"
    )

    remapped = remap_citation_labels_in_text(text, source_id_map, position_id_map)

    assert "**[9] Cita APA 7 Oficial Verificada:**" in remapped
    assert "**[10] Cita APA 7 Oficial Verificada:**" in remapped
    assert "**[1]" not in remapped
    assert "**[2]" not in remapped


def test_remap_prefers_explicit_source_id_and_handles_groups():
    source_id_map = {"2": "7"}
    position_id_map = {"1": "6", "2": "8"}
    text = "Ver [2] y [1, 2] y [99]."

    remapped = remap_citation_labels_in_text(text, source_id_map, position_id_map)

    # [2] usa el ID local explícito (7); [1, 2] usa 6 para la posición 1 y 7 para el ID local 2.
    assert remapped == "Ver [7] y [6, 7] y [99]."


def test_academic_sources_are_promoted_even_if_backend_sends_document_type():
    source = Source(
        id=9,
        title="Shevchenko & Kondratenko (2026)",
        url="https://doi.org/10.1234/example",
        snippet="Referencia verificada",
        type=SourceType.DOCUMENT,
        metadata={"academic_verified": True, "source_origin": "academic"},
    )
    assert source.type == SourceType.ACADEMIC

    created = create_academic_source(
        source_id=10,
        title="Molina Mora (2025)",
        url="https://doi.org/10.5678/example",
        snippet="Referencia verificada",
    )
    assert created.type == SourceType.ACADEMIC
    assert created.metadata["academic_verified"] is True
