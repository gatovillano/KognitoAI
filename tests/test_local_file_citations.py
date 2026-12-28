from pathlib import Path
from core.citation_models import (
    SourceType,
    ToolOutputWithSources,
    create_local_file_source,
    format_context_with_sources,
    remap_citation_labels_in_text,
)
from skills.developer_tools_skill.scripts.local_file_navigator import LocalFileNavigator


def test_create_local_file_source_infers_code_and_document():
    code_src = create_local_file_source(
        source_id=1,
        title="agent.py",
        file_path="/home/gato/Proyectos/KognitoAI/core/agent.py",
        snippet="def run(): pass",
    )
    assert code_src.type == SourceType.CODE
    assert code_src.url == "local:///home/gato/Proyectos/KognitoAI/core/agent.py"
    assert code_src.metadata["source_origin"] == "local_file"
    assert code_src.metadata["file_name"] == "agent.py"

    doc_src = create_local_file_source(
        source_id=2,
        title="README.md",
        file_path="/home/gato/Proyectos/KognitoAI/README.md",
        snippet="# KognitoAI",
    )
    assert doc_src.type == SourceType.DOCUMENT
    assert doc_src.url == "local:///home/gato/Proyectos/KognitoAI/README.md"

    formatted = format_context_with_sources([code_src, doc_src])
    assert "(Archivo Local)" in formatted


def test_local_file_navigator_read_returns_tool_output_with_sources(tmp_path: Path):
    sample_file = tmp_path / "example.py"
    sample_file.write_text("print('hola mundo')\n", encoding="utf-8")

    nav = LocalFileNavigator()
    result = nav._run(action="read", path=str(tmp_path), file_name="example.py")

    assert isinstance(result, ToolOutputWithSources)
    assert len(result.sources) == 1
    src = result.sources[0]
    assert src.title == "example.py"
    assert src.type == SourceType.CODE
    assert src.url == f"local://{sample_file.resolve()}"
    assert "print('hola mundo')" in src.snippet
    assert "cita esta fuente como [1]" in result.context_for_llm
    assert "print('hola mundo')" in result.context_for_llm

    # Verificar que el remapeo de citas en agent.py reescribe [1] al ID global sin perder contenido
    remapped = remap_citation_labels_in_text(result.context_for_llm, {"1": "4"}, {"1": "4"})
    assert "cita esta fuente como [4]" in remapped
    assert "print('hola mundo')" in remapped


def test_local_file_navigator_list_still_returns_string(tmp_path: Path):
    (tmp_path / "a.txt").write_text("hola", encoding="utf-8")
    nav = LocalFileNavigator()
    result = nav._run(action="list", path=str(tmp_path))
    assert isinstance(result, str)
    assert "a.txt" in result
