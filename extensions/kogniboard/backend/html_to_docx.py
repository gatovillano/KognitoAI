"""Conversor híbrido de artefactos HTML+CSS a elementos nativos de Word (.docx).

Combina dos capas para que los artefactos visuales generados en videollamadas
o chats se vean correctamente al abrirlos en OnlyOffice / LibreOffice:

1. **Captura visual opcional (PNG):** Si hay un navegador headless disponible
   (Playwright, Chromium/Chrome o Firefox) y `KOGNIBOARD_DOCX_HTML_SNAPSHOT` no
   está desactivado, renderiza el HTML+CSS a PNG y lo incrusta en el `.docx`
   para preservar dashboards, tarjetas KPI, colores y SVGs tal cual se veían.
2. **Contenido nativo editable (determinista):** Parsea el HTML con
   `html.parser` (stdlib) y genera encabezados, tablas, listas, párrafos y
   formatos inline nativos de `python-docx`, eliminando `<style>` y `<script>`
   para que nunca quede código HTML/CSS en bruto en el documento.
"""

from __future__ import annotations

import html as html_lib
import io
import logging
import os
import re
import shutil
import subprocess
import tempfile
from html.parser import HTMLParser
from typing import Any, List, Optional, Tuple

logger = logging.getLogger("kogniboard.html_to_docx")

# Bloques ```html ... ``` o ```htm ... ```
_FENCED_HTML_RE = re.compile(
    r"```(?:html|htm)\s*\n(.*?)```",
    re.IGNORECASE | re.DOTALL,
)

# Etiquetas HTML estructurales que indican contenido HTML directo (sin fence)
_RAW_HTML_SIGNAL_RE = re.compile(
    r"<\s*(?:!DOCTYPE\s+html|html|head|body|style|div|section|article|table|header|main|details|h[1-6]|ul|ol)\b",
    re.IGNORECASE,
)


def extract_title_from_content(content: str, max_len: int = 85) -> Optional[str]:
    """Extrae un título legible de un artefacto HTML+CSS o Markdown.

    Prioridad:
    1. Primer `<h1>`..`<h3>` en HTML (ignorando `<style>` y `<script>`).
    2. `<title>` en HTML.
    3. Primer encabezado Markdown `# .. ####`.
    """
    raw = (content or "").strip()
    if not raw:
        return None

    without_style_script = re.sub(
        r"<(style|script)\b[^>]*>.*?</\1>",
        "",
        raw,
        flags=re.IGNORECASE | re.DOTALL,
    )

    m = re.search(
        r"<h[1-3]\b[^>]*>(.*?)</h[1-3]>",
        without_style_script,
        flags=re.IGNORECASE | re.DOTALL,
    ) or re.search(
        r"<title\b[^>]*>(.*?)</title>",
        without_style_script,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if m:
        txt = re.sub(r"<[^>]+>", " ", m.group(1))
        txt = html_lib.unescape(txt)
        txt = re.sub(r"\s+", " ", txt).strip()
        if txt:
            return txt[:max_len].rstrip(" .") if len(txt) > max_len else txt

    for line in without_style_script.splitlines():
        s = line.strip()
        hm = re.match(r"^#{1,4}\s+(.*)$", s)
        if hm:
            txt = hm.group(1).replace("**", "").strip()
            if txt:
                return txt[:max_len].rstrip(" .") if len(txt) > max_len else txt

    return None


def is_html_snapshot_enabled() -> bool:
    raw = os.environ.get("KOGNIBOARD_DOCX_HTML_SNAPSHOT", "true").strip().lower()
    return raw not in ("0", "false", "no", "off")


def looks_like_raw_html(text: str) -> bool:
    """Detecta si un bloque de texto es HTML directo (no envuelto en ```html)."""
    stripped = (text or "").strip()
    if not stripped:
        return False
    # Debe tener al menos una etiqueta estructural y un cierre de etiqueta
    if _RAW_HTML_SIGNAL_RE.search(stripped) and re.search(r"</\s*[a-zA-Z][a-zA-Z0-9]*\s*>", stripped):
        return True
    return False


def split_markdown_and_html(content: str) -> List[Tuple[str, str]]:
    """Divide contenido mixto en segmentos ordenados de ('markdown', txt) y ('html', html).

    Soporta:
    - Bloques cercados con ```html ... ``` mezclados con Markdown.
    - Documentos o fragmentos HTML directos sin fence.
    - Markdown puro (devuelve [('markdown', content)]).
    """
    text = content or ""
    if not text.strip():
        return []

    segments: List[Tuple[str, str]] = []
    pos = 0
    found_fence = False

    for match in _FENCED_HTML_RE.finditer(text):
        found_fence = True
        before = text[pos : match.start()]
        if before.strip():
            segments.append(("markdown", before))
        html_body = match.group(1).strip()
        if html_body:
            segments.append(("html", html_body))
        pos = match.end()

    if found_fence:
        after = text[pos:]
        if after.strip():
            segments.append(("markdown", after))
        return segments

    if looks_like_raw_html(text):
        return [("html", text.strip())]

    return [("markdown", text)]


def _wrap_html_document(html_fragment: str) -> str:
    """Envuelve un fragmento HTML en un documento completo limpio para renderizar."""
    lower = html_fragment.lstrip().lower()
    if lower.startswith("<!doctype") or lower.startswith("<html"):
        return html_fragment
    return (
        "<!DOCTYPE html>\n"
        "<html lang=\"es\">\n"
        "<head>\n"
        "<meta charset=\"utf-8\">\n"
        "<style>\n"
        "html, body { margin: 0; padding: 16px; background: #ffffff; color: #1e293b; "
        "font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; "
        "line-height: 1.5; }\n"
        "</style>\n"
        "</head>\n"
        f"<body>{html_fragment}</body>\n"
        "</html>\n"
    )


def render_html_snapshot_png(html_content: str, timeout_sec: int = 12) -> Optional[bytes]:
    """Renderiza HTML+CSS a PNG usando el primer navegador headless disponible.

    Orden de intento:
    1. Playwright (si está instalado en el entorno Python)
    2. Chromium / Google Chrome headless
    3. Firefox headless

    Si ninguno está disponible o falla, devuelve None sin lanzar excepción.
    """
    if not is_html_snapshot_enabled():
        return None
    if not (html_content or "").strip():
        return None

    full_html = _wrap_html_document(html_content)

    # 1. Intentar con Playwright si está disponible
    try:
        from playwright.sync_api import sync_playwright  # type: ignore

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": 1000, "height": 700})
                page.set_content(full_html, wait_until="load", timeout=timeout_sec * 1000)
                png_bytes = page.screenshot(full_page=True, type="png")
                if png_bytes:
                    return png_bytes
            finally:
                browser.close()
    except ImportError:
        pass
    except Exception as exc:
        logger.debug(f"Playwright snapshot fallback: {exc}")

    # 2. Intentar con CLI de Chromium / Chrome / Firefox headless
    with tempfile.TemporaryDirectory(prefix="kogniboard_html_snap_") as tmpdir:
        html_path = os.path.join(tmpdir, "artifact.html")
        png_path = os.path.join(tmpdir, "artifact.png")
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(full_html)
        file_url = f"file://{html_path}"

        # 2a. Chromium / Google Chrome
        for browser_bin in ("chromium", "chromium-browser", "google-chrome"):
            bin_path = shutil.which(browser_bin)
            if not bin_path:
                continue
            try:
                subprocess.run(
                    [
                        bin_path,
                        "--headless",
                        "--disable-gpu",
                        "--no-sandbox",
                        "--window-size=1000,1200",
                        f"--screenshot={png_path}",
                        file_url,
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=timeout_sec,
                    check=False,
                )
                if os.path.isfile(png_path) and os.path.getsize(png_path) > 0:
                    with open(png_path, "rb") as pf:
                        return pf.read()
            except Exception as exc:
                logger.debug(f"{browser_bin} snapshot fallback: {exc}")

        # 2b. Firefox headless
        firefox_bin = shutil.which("firefox")
        if firefox_bin:
            try:
                env = os.environ.copy()
                env.setdefault("MOZ_HEADLESS", "1")
                subprocess.run(
                    [
                        firefox_bin,
                        "--headless",
                        "--window-size=1000,1200",
                        f"--screenshot={png_path}",
                        file_url,
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=timeout_sec,
                    env=env,
                    check=False,
                )
                if os.path.isfile(png_path) and os.path.getsize(png_path) > 0:
                    with open(png_path, "rb") as pf:
                        return pf.read()
            except Exception as exc:
                logger.debug(f"Firefox snapshot fallback: {exc}")

    return None


class _DocxHTMLParser(HTMLParser):
    """Parser determinista de HTML a elementos nativos de python-docx."""

    SKIP_TAGS = {"style", "script", "head", "noscript", "svg", "title"}
    VOID_TAGS = {"meta", "link", "base", "area", "col", "embed", "input", "param", "source", "track", "wbr", "img"}
    HEADING_TAGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 4, "h6": 4}
    BLOCK_BREAK_TAGS = {
        "p", "div", "section", "article", "header", "footer", "main", "aside", "nav",
        "details", "summary", "blockquote", "figure", "figcaption",
    }

    def __init__(self, doc: Any) -> None:
        super().__init__(convert_charrefs=True)
        self.doc = doc
        self._skip_depth = 0

        # Estado de formato inline
        self._bold = 0
        self._italic = 0
        self._underline = 0
        self._code = 0
        self._in_pre = False
        self._in_blockquote = False
        self._in_summary = False
        self._current_href: Optional[str] = None

        # Párrafo / encabezado activo
        self._current_p: Any = None
        self._heading_level: Optional[int] = None
        self._heading_buf: List[str] = []
        self._pre_buf: List[str] = []

        # Listas
        self._list_stack: List[str] = []  # 'ul' | 'ol'
        self._in_li = False

        # Tablas
        self._in_table = False
        self._table_rows: List[List[Tuple[bool, List[Tuple[str, bool, bool, bool, bool]]]]] = []
        self._current_row: Optional[List[Tuple[bool, List[Tuple[str, bool, bool, bool, bool]]]]] = None
        self._current_cell_is_header = False
        self._current_cell_runs: Optional[List[Tuple[str, bool, bool, bool, bool]]] = None

    def _flush_paragraph(self) -> None:
        self._current_p = None

    def _ensure_paragraph(self) -> Any:
        if self._current_p is None:
            if self._in_li and self._list_stack:
                style = "List Number" if self._list_stack[-1] == "ol" else "List Bullet"
                try:
                    self._current_p = self.doc.add_paragraph(style=style)
                except Exception:
                    self._current_p = self.doc.add_paragraph()
            else:
                self._current_p = self.doc.add_paragraph()
        return self._current_p

    def _append_run(self, text: str) -> None:
        if not text:
            return
        if self._current_cell_runs is not None:
            self._current_cell_runs.append(
                (
                    text,
                    self._bold > 0 or self._current_cell_is_header,
                    self._italic > 0 or self._in_blockquote,
                    self._underline > 0,
                    self._code > 0,
                )
            )
            return

        p = self._ensure_paragraph()
        run = p.add_run(text)
        if self._bold > 0 or self._in_summary:
            run.bold = True
        if self._italic > 0 or self._in_blockquote:
            run.italic = True
        if self._underline > 0:
            run.underline = True
        if self._code > 0:
            run.font.name = "Courier New"

    def _flush_table(self) -> None:
        rows = [r for r in self._table_rows if r]
        self._table_rows = []
        self._current_row = None
        self._current_cell_runs = None
        if not rows:
            return

        num_cols = max(len(r) for r in rows)
        if num_cols == 0:
            return

        table = self.doc.add_table(rows=len(rows), cols=num_cols)
        try:
            table.style = "Table Grid"
        except Exception:
            pass

        for r_idx, row in enumerate(rows):
            for c_idx in range(num_cols):
                cell = table.cell(r_idx, c_idx)
                cell.text = ""
                if c_idx >= len(row):
                    continue
                is_header, runs = row[c_idx]
                p = cell.paragraphs[0]
                for txt, is_bold, is_italic, is_underline, is_code in runs:
                    r = p.add_run(txt)
                    if is_bold or is_header:
                        r.bold = True
                    if is_italic:
                        r.italic = True
                    if is_underline:
                        r.underline = True
                    if is_code:
                        r.font.name = "Courier New"

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        if t in self.VOID_TAGS:
            return
        if t in self.SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return

        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if t in self.HEADING_TAGS:
            self._flush_paragraph()
            self._heading_level = self.HEADING_TAGS[t]
            self._heading_buf = []
            return

        if t == "pre":
            self._flush_paragraph()
            self._in_pre = True
            self._pre_buf = []
            return

        if t == "table":
            self._flush_paragraph()
            self._in_table = True
            self._table_rows = []
            return

        if self._in_table:
            if t == "tr":
                self._current_row = []
            elif t in ("th", "td"):
                self._current_cell_is_header = t == "th"
                self._current_cell_runs = []
            elif t == "br" and self._current_cell_runs is not None:
                self._current_cell_runs.append(("\n", False, False, False, False))
            elif t in ("b", "strong"):
                self._bold += 1
            elif t in ("i", "em"):
                self._italic += 1
            elif t == "u":
                self._underline += 1
            elif t == "code":
                self._code += 1
            return

        if t in ("ul", "ol"):
            self._flush_paragraph()
            self._list_stack.append(t)
            return

        if t == "li":
            self._flush_paragraph()
            self._in_li = True
            return

        if t == "blockquote":
            self._flush_paragraph()
            self._in_blockquote = True
            return

        if t == "summary":
            self._flush_paragraph()
            self._in_summary = True
            return

        if t in self.BLOCK_BREAK_TAGS:
            self._flush_paragraph()
            return

        if t == "br":
            if self._current_p is not None:
                self._current_p.add_run("\n")
            return

        if t == "hr":
            self._flush_paragraph()
            p = self.doc.add_paragraph()
            run = p.add_run("─" * 40)
            try:
                from docx.shared import RGBColor
                run.font.color.rgb = RGBColor(0xCB, 0xD5, 0xE1)
            except Exception:
                pass
            self._flush_paragraph()
            return

        if t in ("b", "strong"):
            self._bold += 1
        elif t in ("i", "em"):
            self._italic += 1
        elif t == "u":
            self._underline += 1
        elif t == "code":
            self._code += 1
        elif t == "a":
            self._current_href = attr_map.get("href") or None

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self.SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth > 0:
            return

        if t in self.HEADING_TAGS and self._heading_level is not None:
            heading_text = re.sub(r"\s+", " ", "".join(self._heading_buf)).strip()
            if heading_text:
                self.doc.add_heading(heading_text, level=self._heading_level)
            self._heading_level = None
            self._heading_buf = []
            return

        if t == "pre" and self._in_pre:
            code_text = "".join(self._pre_buf).strip("\n")
            if code_text:
                p = self.doc.add_paragraph()
                run = p.add_run(code_text)
                run.font.name = "Courier New"
                try:
                    from docx.shared import Pt
                    run.font.size = Pt(9)
                except Exception:
                    pass
            self._in_pre = False
            self._pre_buf = []
            self._flush_paragraph()
            return

        if self._in_table:
            if t in ("th", "td"):
                if self._current_row is not None and self._current_cell_runs is not None:
                    self._current_row.append((self._current_cell_is_header, self._current_cell_runs))
                self._current_cell_runs = None
                self._current_cell_is_header = False
            elif t == "tr":
                if self._current_row is not None:
                    self._table_rows.append(self._current_row)
                self._current_row = None
            elif t == "table":
                self._flush_table()
                self._in_table = False
            elif t in ("b", "strong"):
                self._bold = max(0, self._bold - 1)
            elif t in ("i", "em"):
                self._italic = max(0, self._italic - 1)
            elif t == "u":
                self._underline = max(0, self._underline - 1)
            elif t == "code":
                self._code = max(0, self._code - 1)
            return

        if t in ("ul", "ol"):
            if self._list_stack:
                self._list_stack.pop()
            self._flush_paragraph()
            return

        if t == "li":
            self._in_li = False
            self._flush_paragraph()
            return

        if t == "blockquote":
            self._in_blockquote = False
            self._flush_paragraph()
            return

        if t == "summary":
            self._in_summary = False
            self._flush_paragraph()
            return

        if t in self.BLOCK_BREAK_TAGS:
            self._flush_paragraph()
            return

        if t in ("b", "strong"):
            self._bold = max(0, self._bold - 1)
        elif t in ("i", "em"):
            self._italic = max(0, self._italic - 1)
        elif t == "u":
            self._underline = max(0, self._underline - 1)
        elif t == "code":
            self._code = max(0, self._code - 1)
        elif t == "a":
            if self._current_href and self._current_href.startswith(("http://", "https://")):
                self._append_run(f" ({self._current_href})")
            self._current_href = None

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_pre:
            self._pre_buf.append(data)
            return
        if self._heading_level is not None:
            self._heading_buf.append(data)
            return

        cleaned = re.sub(r"\s+", " ", data)
        if not cleaned.strip():
            # Preservar un espacio simple si ya hay texto en el párrafo/celda
            if cleaned and (self._current_p is not None or self._current_cell_runs):
                self._append_run(" ")
            return

        if self._current_p is None and self._current_cell_runs is None:
            cleaned = cleaned.lstrip()
        self._append_run(cleaned)


def append_html_to_docx(
    doc: Any,
    html_content: str,
    embed_visual_snapshot: bool = True,
) -> bool:
    """Agrega un bloque HTML+CSS a un documento `python-docx`.

    Si `embed_visual_snapshot=True` y hay un navegador headless disponible,
    incrusta primero una captura PNG renderizada del artefacto y luego el
    contenido estructurado editable (encabezados, tablas, listas, párrafos).

    Devuelve True si se incrustó la captura visual PNG, False en caso contrario.
    """
    snapshot_embedded = False

    if embed_visual_snapshot:
        png_bytes = render_html_snapshot_png(html_content)
        if png_bytes:
            try:
                from docx.shared import Inches, Pt, RGBColor

                doc.add_picture(io.BytesIO(png_bytes), width=Inches(6.2))
                cap = doc.add_paragraph()
                cap_run = cap.add_run("Vista visual renderizada del artefacto")
                cap_run.italic = True
                cap_run.font.size = Pt(8.5)
                cap_run.font.color.rgb = RGBColor(0x64, 0x74, 0x8B)
                snapshot_embedded = True
            except Exception as exc:
                logger.warning(f"No se pudo incrustar captura PNG en DOCX: {exc}")

    parser = _DocxHTMLParser(doc)
    parser.feed(html_content or "")
    parser.close()
    return snapshot_embedded
