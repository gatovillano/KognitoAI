"""Tests del conversor híbrido HTML+CSS -> DOCX (captura visual + contenido editable)."""

import os
from types import SimpleNamespace

from backend.html_to_docx import (
    append_html_to_docx,
    extract_title_from_content,
    is_html_snapshot_enabled,
    looks_like_raw_html,
    split_markdown_and_html,
)


class _FakeFont:
    def __init__(self):
        self.name = None
        self.size = None
        self.color = SimpleNamespace(rgb=None)


class _FakeRun:
    def __init__(self, text: str):
        self.text = text
        self.bold = False
        self.italic = False
        self.underline = False
        self.font = _FakeFont()


class _FakeParagraph:
    def __init__(self, style=None):
        self.style = style
        self.runs = []

    def add_run(self, text: str):
        r = _FakeRun(text)
        self.runs.append(r)
        return r

    @property
    def text(self) -> str:
        return "".join(r.text for r in self.runs)


class _FakeCell:
    def __init__(self):
        self.text = ""
        self.paragraphs = [_FakeParagraph()]


class _FakeTable:
    def __init__(self, rows: int, cols: int):
        self.style = None
        self._grid = [[_FakeCell() for _ in range(cols)] for _ in range(rows)]

    def cell(self, r: int, c: int) -> _FakeCell:
        return self._grid[r][c]


class _FakeDoc:
    def __init__(self):
        self.headings = []
        self.paragraphs = []
        self.tables = []
        self.pictures = []

    def add_heading(self, text: str, level: int = 1):
        self.headings.append((level, text))
        return _FakeParagraph()

    def add_paragraph(self, style=None):
        p = _FakeParagraph(style=style)
        self.paragraphs.append(p)
        return p

    def add_table(self, rows: int, cols: int):
        t = _FakeTable(rows, cols)
        self.tables.append(t)
        return t

    def add_picture(self, stream, width=None):
        self.pictures.append((stream.read(), width))


def test_split_fenced_html_and_markdown():
    content = (
        "## Introducción\nTexto previo.\n\n"
        "```html\n<style>.x{color:red}</style><div class='x'>Hola</div>\n```\n\n"
        "Conclusión final."
    )
    segs = split_markdown_and_html(content)
    assert len(segs) == 3
    assert segs[0][0] == "markdown" and "Introducción" in segs[0][1]
    assert segs[1][0] == "html" and "<style>" in segs[1][1]
    assert segs[2][0] == "markdown" and "Conclusión final." in segs[2][1]


def test_split_raw_html_without_fence():
    raw = "<style>.card{padding:8px}</style><div class='card'><h2>KPIs</h2><p>Ventas: 120%</p></div>"
    assert looks_like_raw_html(raw)
    segs = split_markdown_and_html(raw)
    assert segs == [("html", raw)]


def test_split_pure_markdown():
    md = "# Título\n\n- Punto 1\n- Punto 2"
    assert not looks_like_raw_html(md)
    assert split_markdown_and_html(md) == [("markdown", md)]


def test_append_html_strips_style_and_script_and_builds_native_elements():
    html = """
    <style>
      .card { background: #111; color: #fff; }
    </style>
    <script>alert('xss')</script>
    <div class="card">
      <h1>Resumen Trimestral</h1>
      <p>Crecimiento de <strong>+24%</strong> frente a <em>Q3</em> usando <code>ARR</code>.</p>
      <table>
        <thead><tr><th>Métrica</th><th>Valor</th></tr></thead>
        <tbody>
          <tr><td>Ingresos</td><td>$120k</td></tr>
          <tr><td>Churn</td><td>2.1%</td></tr>
        </tbody>
      </table>
      <ul>
        <li>Expandir canal enterprise</li>
        <li>Automatizar onboarding</li>
      </ul>
      <details>
        <summary>Detalles técnicos</summary>
        <p>Migración completada sin downtime.</p>
      </details>
    </div>
    """
    doc = _FakeDoc()
    embedded = append_html_to_docx(doc, html, embed_visual_snapshot=False)

    assert embedded is False
    assert doc.headings == [(1, "Resumen Trimestral")]

    all_text = "\n".join(p.text for p in doc.paragraphs)
    assert ".card" not in all_text
    assert "background" not in all_text
    assert "alert" not in all_text
    assert "<div" not in all_text

    # Inline formatting preserved
    assert any(
        any(r.bold and "+24%" in r.text for r in p.runs)
        for p in doc.paragraphs
    )
    assert any(
        any(r.italic and "Q3" in r.text for r in p.runs)
        for p in doc.paragraphs
    )
    assert any(
        any(r.font.name == "Courier New" and "ARR" in r.text for r in p.runs)
        for p in doc.paragraphs
    )

    # Table converted natively
    assert len(doc.tables) == 1
    tbl = doc.tables[0]
    assert tbl.cell(0, 0).paragraphs[0].text.strip() == "Métrica"
    assert tbl.cell(0, 0).paragraphs[0].runs[0].bold is True
    assert tbl.cell(1, 1).paragraphs[0].text.strip() == "$120k"
    assert tbl.cell(2, 1).paragraphs[0].text.strip() == "2.1%"

    # Lists converted natively
    bullets = [p.text.strip() for p in doc.paragraphs if p.style == "List Bullet"]
    assert bullets == ["Expandir canal enterprise", "Automatizar onboarding"]

    # Details unfolded
    assert "Detalles técnicos" in all_text
    assert "Migración completada sin downtime." in all_text


def test_snapshot_env_toggle(monkeypatch):
    monkeypatch.delenv("KOGNIBOARD_DOCX_HTML_SNAPSHOT", raising=False)
    assert is_html_snapshot_enabled() is True
    monkeypatch.setenv("KOGNIBOARD_DOCX_HTML_SNAPSHOT", "false")
    assert is_html_snapshot_enabled() is False


def test_snapshot_graceful_fallback_when_browser_unavailable(monkeypatch):
    import backend.html_to_docx as mod

    monkeypatch.setattr(mod, "render_html_snapshot_png", lambda html, timeout_sec=12: None)
    doc = _FakeDoc()
    embedded = append_html_to_docx(doc, "<h2>Solo texto</h2><p>Hola</p>", embed_visual_snapshot=True)

    assert embedded is False
    assert doc.pictures == []
    assert doc.headings == [(2, "Solo texto")]


def test_full_html_document_with_meta_and_link_void_tags_is_not_empty():
    """Regresión: <meta> y <link> son void elements sin cierre; no deben dejar _skip_depth > 0."""
    full_doc = """<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <link rel="stylesheet" href="none.css">
  <title>Informe</title>
  <style>body { font-family: sans-serif; }</style>
</head>
<body>
  <h1>Plan Comercial 2026</h1>
  <p>Objetivo principal: <strong>duplicar ARR</strong>.</p>
  <ul><li>Canal directo</li><li>Partners</li></ul>
</body>
</html>"""
    doc = _FakeDoc()
    append_html_to_docx(doc, full_doc, embed_visual_snapshot=False)

    assert doc.headings == [(1, "Plan Comercial 2026")]
    all_text = "\n".join(p.text for p in doc.paragraphs)
    assert "Objetivo principal:" in all_text
    assert "duplicar ARR" in all_text
    assert "Canal directo" in all_text
    assert "Partners" in all_text
    assert "font-family" not in all_text


def test_extract_title_from_html_and_markdown():
    html_artifact = (
        "```html\n<style>h1 { color: #333; }</style>"
        "<div class='wrap'><h1>Presupuesto <span>Q4</span> &amp; Metas</h1></div>\n```"
    )
    assert extract_title_from_content(html_artifact) == "Presupuesto Q4 & Metas"

    doc_with_title_only = "<html><head><title>Roadmap Producto 2026</title></head><body><p>Hola</p></body></html>"
    assert extract_title_from_content(doc_with_title_only) == "Roadmap Producto 2026"

    md_artifact = "## Análisis de Competencia\nContenido..."
    assert extract_title_from_content(md_artifact) == "Análisis de Competencia"
