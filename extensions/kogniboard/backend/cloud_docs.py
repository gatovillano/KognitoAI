"""
Integración de KogniBoard con la nube de Documentos y OnlyOffice de KognitoAI.

Crea automáticamente la estructura de carpetas:
  KogniBoard / <Nombre de la Empresa> / <Subcarpeta (Propuestas | Actas)>
y exporta contenido Markdown de artefactos, propuestas 1 a 1 o actas a archivos
.docx reales editables en OnlyOffice.
"""

import logging
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import Account, Document, DocumentFolder
from core.onlyoffice_storage import ensure_onlyoffice_account_dir, resolve_onlyoffice_file_path

from .html_to_docx import append_html_to_docx, extract_title_from_content, split_markdown_and_html
from .models import BoardroomCompany

logger = logging.getLogger("kogniboard.cloud_docs")

ROOT_FOLDER_NAME = "KogniBoard"


def _sanitize_filename(title: str, max_len: int = 90) -> str:
    clean = re.sub(r"[\\/:*?\"<>|\r\n]+", " ", (title or "").strip())
    clean = re.sub(r"\s+", " ", clean).strip(" .")
    if not clean:
        clean = f"Propuesta_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M')}"
    if len(clean) > max_len:
        clean = clean[:max_len].rstrip(" .")
    if not clean.lower().endswith(".docx"):
        clean = f"{clean}.docx"
    return clean


async def _find_or_create_folder(
    db: AsyncSession,
    account_uuid: uuid.UUID,
    name: str,
    parent_id: Optional[uuid.UUID],
    workspace_id: Optional[uuid.UUID],
) -> DocumentFolder:
    stmt = select(DocumentFolder).where(
        DocumentFolder.account_id == account_uuid,
        DocumentFolder.name == name,
        DocumentFolder.parent_id == parent_id if parent_id is not None else DocumentFolder.parent_id.is_(None),
    )
    res = await db.execute(stmt)
    existing = res.scalars().first()
    if existing:
        if parent_id is not None and workspace_id is not None and existing.workspace_id != workspace_id:
            existing.workspace_id = workspace_id
            db.add(existing)
            await db.flush()
        return existing

    folder = DocumentFolder(
        account_id=account_uuid,
        workspace_id=workspace_id,
        parent_id=parent_id,
        name=name,
    )
    db.add(folder)
    await db.flush()
    return folder


async def ensure_company_cloud_folders(
    db: AsyncSession,
    account_id: str,
    company: BoardroomCompany,
    subfolder_name: str = "Propuestas",
) -> Tuple[DocumentFolder, DocumentFolder]:
    """Asegura KogniBoard / <Empresa> / <Subcarpeta> en DocumentFolder de KognitoAI."""
    account_uuid = uuid.UUID(account_id)
    ws_id = company.workspace_id

    root_folder = await _find_or_create_folder(
        db=db,
        account_uuid=account_uuid,
        name=ROOT_FOLDER_NAME,
        parent_id=None,
        workspace_id=ws_id,
    )
    company_folder = await _find_or_create_folder(
        db=db,
        account_uuid=account_uuid,
        name=company.name.strip() or "Empresa KogniBoard",
        parent_id=root_folder.id,
        workspace_id=ws_id,
    )
    sub_name = (subfolder_name or "Propuestas").strip() or "Propuestas"
    target_folder = await _find_or_create_folder(
        db=db,
        account_uuid=account_uuid,
        name=sub_name,
        parent_id=company_folder.id,
        workspace_id=ws_id,
    )
    return company_folder, target_folder


def _add_formatted_runs(paragraph, text: str) -> None:
    """Agrega runs con soporte básico para **negrita**, *cursiva* y `código`."""
    pattern = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`|\*[^*]+\*)")
    pos = 0
    for m in pattern.finditer(text):
        if m.start() > pos:
            paragraph.add_run(text[pos : m.start()])
        token = m.group(0)
        if token.startswith("**") and token.endswith("**"):
            run = paragraph.add_run(token[2:-2])
            run.bold = True
        elif token.startswith("`") and token.endswith("`"):
            run = paragraph.add_run(token[1:-1])
            run.font.name = "Courier New"
        elif token.startswith("*") and token.endswith("*"):
            run = paragraph.add_run(token[1:-1])
            run.italic = True
        pos = m.end()
    if pos < len(text):
        paragraph.add_run(text[pos:])


def _flush_table(doc, table_lines: List[str]) -> None:
    rows: List[List[str]] = []
    for raw in table_lines:
        stripped = raw.strip().strip("|")
        cells = [c.strip() for c in stripped.split("|")]
        # Saltar fila separadora |---|---|
        if all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells if c):
            continue
        rows.append(cells)
    if not rows:
        return
    num_cols = max(len(r) for r in rows)
    if num_cols == 0:
        return
    table = doc.add_table(rows=len(rows), cols=num_cols)
    try:
        table.style = "Table Grid"
    except Exception:
        pass
    for r_idx, row in enumerate(rows):
        for c_idx in range(num_cols):
            val = row[c_idx] if c_idx < len(row) else ""
            cell = table.cell(r_idx, c_idx)
            cell.text = ""
            p = cell.paragraphs[0]
            _add_formatted_runs(p, val)
            if r_idx == 0:
                for run in p.runs:
                    run.bold = True


def _append_markdown_to_docx(doc, markdown_text: str) -> None:
    """Agrega un segmento de Markdown estructurado a un documento python-docx."""
    from docx.shared import Pt

    lines = (markdown_text or "").splitlines()
    in_code_block = False
    code_lines: List[str] = []
    table_buffer: List[str] = []

    def flush_pending_table():
        nonlocal table_buffer
        if table_buffer:
            _flush_table(doc, table_buffer)
            table_buffer = []

    for line in lines:
        stripped = line.strip()

        if stripped.startswith("```"):
            flush_pending_table()
            if in_code_block:
                p = doc.add_paragraph()
                run = p.add_run("\n".join(code_lines))
                run.font.name = "Courier New"
                run.font.size = Pt(9)
                code_lines = []
                in_code_block = False
            else:
                in_code_block = True
            continue

        if in_code_block:
            code_lines.append(line)
            continue

        # Tablas Markdown
        if stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2:
            table_buffer.append(stripped)
            continue
        else:
            flush_pending_table()

        if not stripped:
            continue

        # Regla horizontal
        if re.fullmatch(r"[-*_]{3,}", stripped):
            continue

        # Encabezados # .. ####
        heading_match = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if heading_match:
            level = min(len(heading_match.group(1)), 4)
            doc.add_heading(heading_match.group(2).strip(), level=level)
            continue

        # Listas con viñetas
        bullet_match = re.match(r"^[-*•]\s+(.*)$", stripped)
        if bullet_match:
            p = doc.add_paragraph(style="List Bullet")
            _add_formatted_runs(p, bullet_match.group(1).strip())
            continue

        # Listas numeradas
        num_match = re.match(r"^\d+[.)]\s+(.*)$", stripped)
        if num_match:
            p = doc.add_paragraph(style="List Number")
            _add_formatted_runs(p, num_match.group(1).strip())
            continue

        # Citas
        if stripped.startswith(">"):
            p = doc.add_paragraph()
            run = p.add_run(stripped.lstrip("> ").strip())
            run.italic = True
            continue

        # Párrafo normal
        p = doc.add_paragraph()
        _add_formatted_runs(p, stripped)

    flush_pending_table()
    if code_lines:
        p = doc.add_paragraph()
        run = p.add_run("\n".join(code_lines))
        run.font.name = "Courier New"
        run.font.size = Pt(9)


def build_docx_from_markdown(
    markdown_text: str,
    title: str,
    subtitle: Optional[str] = None,
    embed_visual_snapshot: bool = True,
):
    """Convierte Markdown y/o artefactos HTML+CSS en un documento Word (.docx) limpio para OnlyOffice/LibreOffice."""
    import docx
    from docx.shared import Pt, RGBColor

    doc = docx.Document()

    # Encabezado principal del documento
    doc.add_heading(title.strip() or "Propuesta KogniBoard", level=0)
    if subtitle:
        meta_p = doc.add_paragraph()
        meta_run = meta_p.add_run(subtitle)
        meta_run.italic = True
        meta_run.font.size = Pt(9.5)
        meta_run.font.color.rgb = RGBColor(0x64, 0x74, 0x8B)

    for seg_type, seg_content in split_markdown_and_html(markdown_text or ""):
        if seg_type == "html":
            append_html_to_docx(
                doc,
                seg_content,
                embed_visual_snapshot=embed_visual_snapshot,
            )
        else:
            _append_markdown_to_docx(doc, seg_content)

    return doc


async def save_markdown_as_onlyoffice_doc(
    db: AsyncSession,
    account_id: str,
    company: BoardroomCompany,
    title: str,
    markdown_content: str,
    subfolder: str = "Propuestas",
    author_name: Optional[str] = None,
    author_role: Optional[str] = None,
) -> Dict[str, Any]:
    """Guarda un contenido Markdown como documento .docx real en la nube de OnlyOffice."""
    company_folder, target_folder = await ensure_company_cloud_folders(
        db=db,
        account_id=account_id,
        company=company,
        subfolder_name=subfolder,
    )

    account_uuid = uuid.UUID(account_id)
    account_obj = await db.get(Account, account_uuid)
    cloud_storage_path = getattr(account_obj, "cloud_storage_path", None) if account_obj else None
    user_dir = ensure_onlyoffice_account_dir(account_id, cloud_storage_path=cloud_storage_path)

    effective_title = (title or "").strip()
    if not effective_title or re.match(r"^(?:Propuesta|Artefacto)\s+de\s+", effective_title, re.IGNORECASE):
        inferred_title = extract_title_from_content(markdown_content)
        if inferred_title:
            effective_title = inferred_title

    full_filename = _sanitize_filename(effective_title)
    unique_filename = f"{uuid.uuid4()}.docx"
    file_path = os.path.join(str(user_dir), unique_filename)

    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    author_part = ""
    if author_name:
        author_part = f" | Autor: {author_name}" + (f" ({author_role})" if author_role else "")
    subtitle = f"Equipo: {company.name}{author_part} | Generado en KogniBoard · {date_str}"

    doc = build_docx_from_markdown(
        markdown_text=markdown_content,
        title=full_filename[:-5],
        subtitle=subtitle,
    )
    doc.save(file_path)

    new_doc = Document(
        account_id=account_uuid,
        workspace_id=company.workspace_id,
        folder_id=target_folder.id,
        filename=full_filename,
        extension="docx",
        file_path=os.path.join(account_id, unique_filename),
    )
    db.add(new_doc)
    await db.commit()
    await db.refresh(new_doc)

    return {
        "document_id": str(new_doc.id),
        "filename": new_doc.filename,
        "folder_id": str(target_folder.id),
        "company_folder_id": str(company_folder.id),
        "folder_path": f"{ROOT_FOLDER_NAME} / {company.name} / {target_folder.name}",
    }


async def list_company_cloud_docs(
    db: AsyncSession,
    account_id: str,
    company: BoardroomCompany,
) -> Dict[str, Any]:
    """Lista los documentos OnlyOffice guardados en la carpeta de la empresa en la nube."""
    account_uuid = uuid.UUID(account_id)
    root_res = await db.execute(
        select(DocumentFolder).where(
            DocumentFolder.account_id == account_uuid,
            DocumentFolder.name == ROOT_FOLDER_NAME,
            DocumentFolder.parent_id.is_(None),
        )
    )
    root_folder = root_res.scalars().first()
    if not root_folder:
        return {"company_folder_id": None, "folder_path": f"{ROOT_FOLDER_NAME} / {company.name}", "documents": []}

    comp_res = await db.execute(
        select(DocumentFolder).where(
            DocumentFolder.account_id == account_uuid,
            DocumentFolder.name == (company.name.strip() or "Empresa KogniBoard"),
            DocumentFolder.parent_id == root_folder.id,
        )
    )
    company_folder = comp_res.scalars().first()
    if not company_folder:
        return {"company_folder_id": None, "folder_path": f"{ROOT_FOLDER_NAME} / {company.name}", "documents": []}

    sub_res = await db.execute(
        select(DocumentFolder).where(
            DocumentFolder.account_id == account_uuid,
            DocumentFolder.parent_id == company_folder.id,
        )
    )
    subfolders = list(sub_res.scalars().all())
    folder_names = {company_folder.id: company_folder.name}
    folder_ids = [company_folder.id]
    for sf in subfolders:
        folder_names[sf.id] = sf.name
        folder_ids.append(sf.id)

    docs_res = await db.execute(
        select(Document)
        .where(
            Document.account_id == account_uuid,
            Document.folder_id.in_(folder_ids),
        )
        .order_by(Document.created_at.desc())
        .limit(40)
    )
    docs = list(docs_res.scalars().all())

    return {
        "company_folder_id": str(company_folder.id),
        "folder_path": f"{ROOT_FOLDER_NAME} / {company_folder.name}",
        "documents": [
            {
                "id": str(d.id),
                "filename": d.filename,
                "extension": d.extension,
                "folder_id": str(d.folder_id) if d.folder_id else None,
                "subfolder": folder_names.get(d.folder_id, ""),
                "created_at": d.created_at.isoformat() if d.created_at else None,
            }
            for d in docs
        ],
    }


async def sync_company_cloud_workspace(
    db: AsyncSession,
    account_id: str,
    company: BoardroomCompany,
) -> int:
    """Sincroniza el workspace_id en la carpeta de la empresa, sus subcarpetas y sus documentos OnlyOffice."""
    account_uuid = uuid.UUID(account_id)
    root_res = await db.execute(
        select(DocumentFolder).where(
            DocumentFolder.account_id == account_uuid,
            DocumentFolder.name == ROOT_FOLDER_NAME,
            DocumentFolder.parent_id.is_(None),
        )
    )
    root_folder = root_res.scalars().first()
    if not root_folder:
        return 0

    comp_res = await db.execute(
        select(DocumentFolder).where(
            DocumentFolder.account_id == account_uuid,
            DocumentFolder.name == (company.name.strip() or "Empresa KogniBoard"),
            DocumentFolder.parent_id == root_folder.id,
        )
    )
    company_folder = comp_res.scalars().first()
    if not company_folder:
        return 0

    company_folder.workspace_id = company.workspace_id
    db.add(company_folder)

    sub_res = await db.execute(
        select(DocumentFolder).where(
            DocumentFolder.account_id == account_uuid,
            DocumentFolder.parent_id == company_folder.id,
        )
    )
    subfolders = list(sub_res.scalars().all())
    folder_ids = [company_folder.id]
    for sf in subfolders:
        sf.workspace_id = company.workspace_id
        db.add(sf)
        folder_ids.append(sf.id)

    docs_res = await db.execute(
        select(Document).where(
            Document.account_id == account_uuid,
            Document.folder_id.in_(folder_ids),
        )
    )
    updated_docs = 0
    for doc in docs_res.scalars().all():
        doc.workspace_id = company.workspace_id
        db.add(doc)
        updated_docs += 1

    await db.commit()
    return updated_docs


def _is_onlyoffice_context_item(item: Dict[str, Any]) -> bool:
    doc_source = (item.get("doc_source") or "").lower()
    item_type = (item.get("type") or "").lower()
    topic = (item.get("topic") or "").lower()
    raw_name = str(item.get("name") or item.get("title") or item.get("file_name") or "")
    return (
        doc_source == "onlyoffice"
        or item_type in ("onlyoffice", "onlyoffice_document")
        or topic == "onlyoffice"
        or raw_name.startswith("[OnlyOffice]")
    )


def summarize_selected_context_labels(selected_context: Optional[List[Dict[str, Any]]]) -> str:
    """Devuelve nombres legibles de los contextos seleccionados para el historial."""
    if not selected_context:
        return ""
    labels: List[str] = []
    for item in selected_context[:10]:
        if not isinstance(item, dict):
            continue
        raw_name = str(
            item.get("name")
            or item.get("title")
            or item.get("file_name")
            or item.get("id")
            or "Documento"
        ).replace("[OnlyOffice]", "").strip()
        if raw_name:
            labels.append(raw_name)
    return ", ".join(labels)


def format_selected_context_manifest(
    selected_context: Optional[List[Dict[str, Any]]],
    onlyoffice_metadata: Optional[Dict[str, Dict[str, Any]]] = None,
) -> str:
    """Genera las indicaciones canónicas (sin volcar el contenido) de los documentos adjuntados como contexto."""
    if not selected_context:
        return ""

    meta_map = onlyoffice_metadata or {}
    manifest_lines: List[str] = []

    for item in selected_context[:10]:
        if not isinstance(item, dict):
            continue
        doc_source = (item.get("doc_source") or "").lower()
        item_type = (item.get("type") or "context").lower()
        item_id = item.get("id")
        file_name = item.get("file_name")
        topic = item.get("topic")
        title = item.get("title")
        raw_name = str(item.get("name") or title or file_name or item_id or "Documento")

        if _is_onlyoffice_context_item(item):
            meta = meta_map.get(str(item_id), {}) if item_id else {}
            clean_name = (
                meta.get("filename")
                or raw_name.replace("[OnlyOffice]", "").strip()
                or "Documento OnlyOffice"
            )
            folder_line = (
                f"\n    * Carpeta en nube: \"{meta['folder_path']}\""
                if meta.get("folder_path")
                else ""
            )
            if item_id:
                manifest_lines.append(
                    f"- 📝 [DOCUMENTO ONLYOFFICE (EDITABLE)]: \"{clean_name}\"\n"
                    f"    * ID de Documento (UUID): \"{item_id}\"{folder_line}\n"
                    f"    * Herramienta para leer: `read_onlyoffice_document(document_id=\"{item_id}\")`\n"
                    f"    * Herramienta para editar: `edit_onlyoffice_document(document_id=\"{item_id}\", action=...)`\n"
                    f"    * 🛑 NO busques este archivo en carpetas de la nube ni uses `get_document_content_tool` para leerlo."
                )
            else:
                manifest_lines.append(
                    f"- 📝 [DOCUMENTO ONLYOFFICE (EDITABLE)]: \"{clean_name}\"{folder_line}\n"
                    f"    * 🛑 NO uses `get_document_content_tool` para este archivo; usa herramientas de OnlyOffice."
                )
        elif doc_source == "rag" or item_type == "document":
            exact_file_name = file_name or title or raw_name
            topic_str = f", Topic: \"{topic}\"" if topic else ""
            manifest_lines.append(
                f"- 📄 [DOCUMENTO RAG (BASE DE CONOCIMIENTO)]: \"{raw_name}\"\n"
                f"    * Handle de archivo (file_name): \"{exact_file_name}\"{topic_str}\n"
                f"    * Herramienta para leer texto completo: `get_document_content_tool(file_name=\"{exact_file_name}\")`\n"
                f"    * Herramienta para análisis RAG: `scoped_rag_analysis(query=..., content_types=\"documents\")`\n"
                f"    * 🛑 PROHIBIDO usar `read_onlyoffice_document` para este archivo."
            )
        elif item_type == "collection":
            coll_topic = topic or raw_name
            manifest_lines.append(
                f"- 📚 [COLECCIÓN RAG (BASE DE CONOCIMIENTO)]: \"{raw_name}\"\n"
                f"    * Topic de la colección: \"{coll_topic}\"\n"
                f"    * Herramienta para listar documentos de la colección: `get_document_list_tool(topic=\"{coll_topic}\")`\n"
                f"    * Herramienta para análisis de la colección: `scoped_rag_analysis(topic=\"{coll_topic}\")`"
            )
        elif item_type == "note":
            manifest_lines.append(
                f"- 📝 [NOTA LOCAL (CONTEXTO ACTIVO)]: \"{raw_name}\"\n"
                f"    * ID de Nota: \"{item_id}\""
            )
        else:
            extras = []
            if title and title != raw_name:
                extras.append(f"titulo: {title}")
            if topic:
                extras.append(f"topic: {topic}")
            if item_id:
                extras.append(f"id: {item_id}")
            extra_text = f" ({'; '.join(extras)})" if extras else ""
            manifest_lines.append(f"- 📎 [{item_type.upper()}]: {raw_name}{extra_text}")

    if not manifest_lines:
        return ""

    manifest_body = "\n".join(manifest_lines)
    return (
        "🚨 **CONTEXTO PRIORITARIO SELECCIONADO POR EL USUARIO** 🚨\n"
        "El usuario ha adjuntado EXPLÍCITAMENTE este contexto activo para que sepas de inmediato qué documento(s) revisar:\n"
        f"{manifest_body}\n\n"
        "**INSTRUCCIÓN OBLIGATORIA DE MANEJO DE CONTEXTO Y HERRAMIENTAS:**\n"
        "1. NO busques estos documentos explorando carpetas de la nube local ni listando directorios: ya tienes sus identificadores exactos arriba.\n"
        "2. Para documentos OnlyOffice: usa directamente `read_onlyoffice_document(document_id=UUID)` (o `edit_onlyoffice_document(document_id=UUID, action=...)`). NUNCA uses `get_document_content_tool`.\n"
        "3. Para documentos o colecciones RAG: usa `get_document_content_tool(file_name=...)` o `scoped_rag_analysis`. NUNCA uses `read_onlyoffice_document`.\n"
        "4. El contenido completo del documento NO está volcado aquí: cuando necesites revisarlo, léelo directamente con la herramienta indicada arriba usando su identificador exacto."
    )


async def resolve_selected_context_text(
    db: AsyncSession,
    account_id: str,
    selected_context: List[Dict[str, Any]],
    query_text: str,
) -> str:
    """Resuelve las indicaciones canónicas del contexto elegido en ContextSelectorButton (OnlyOffice y RAG)."""
    if not selected_context:
        return ""

    account_uuid: Optional[uuid.UUID] = None
    try:
        account_uuid = uuid.UUID(str(account_id))
    except Exception:
        account_uuid = None

    onlyoffice_metadata: Dict[str, Dict[str, Any]] = {}
    rag_topics: List[str] = []
    rag_doc_names: List[str] = []

    for item in selected_context[:10]:
        if not isinstance(item, dict):
            continue
        doc_source = (item.get("doc_source") or "").lower()
        item_type = (item.get("type") or "").lower()
        item_id = item.get("id")
        item_name = item.get("name") or item.get("title") or item.get("file_name") or "Documento"

        if _is_onlyoffice_context_item(item) and item_id and db is not None and account_uuid is not None:
            try:
                doc_obj = await db.get(Document, uuid.UUID(str(item_id)))
                if doc_obj and doc_obj.account_id == account_uuid:
                    folder_path = ""
                    if getattr(doc_obj, "folder_id", None):
                        folder_obj = await db.get(DocumentFolder, doc_obj.folder_id)
                        if folder_obj and getattr(folder_obj, "name", None):
                            folder_path = folder_obj.name
                    onlyoffice_metadata[str(item_id)] = {
                        "filename": doc_obj.filename,
                        "folder_path": folder_path,
                    }
            except Exception as exc:
                logger.warning(f"No se pudo consultar metadata OnlyOffice para {item_name}: {exc}")
        elif not _is_onlyoffice_context_item(item) and (
            doc_source == "rag" or item_type in ("collection", "document")
        ):
            topic = item.get("topic") or item_name
            if topic:
                rag_topics.append(str(topic))
            if item.get("file_name"):
                rag_doc_names.append(str(item["file_name"]))

    sections: List[str] = []
    manifest = format_selected_context_manifest(selected_context, onlyoffice_metadata=onlyoffice_metadata)
    if manifest:
        sections.append(manifest)

    # Consultar fragmentos RAG relevantes si se seleccionaron colecciones/documentos RAG
    if rag_topics or rag_doc_names:
        try:
            from core.memory_manager import search_memory

            search_q = f"{query_text} {' '.join(rag_topics[:3])}".strip()
            hits = await search_memory(
                account_id=account_id,
                query=search_q,
                top_k=6,
                topic_filter=rag_topics[0] if len(rag_topics) == 1 else None,
            )
            if isinstance(hits, list) and hits:
                rag_lines = []
                for h in hits[:6]:
                    txt = (
                        h.get("text")
                        or h.get("content")
                        or (h.get("payload", {}).get("text") if isinstance(h.get("payload"), dict) else "")
                        or ""
                    ).strip()
                    src = (
                        h.get("source")
                        or h.get("file_name")
                        or (h.get("payload", {}).get("source") if isinstance(h.get("payload"), dict) else "")
                        or "RAG"
                    )
                    if txt:
                        rag_lines.append(f"- [{src}]: {txt[:1200]}")
                if rag_lines:
                    sections.append(
                        f"### Fragmentos RAG ({', '.join(rag_topics[:4])})\n" + "\n".join(rag_lines)
                    )
        except Exception as exc:
            logger.warning(f"No se pudieron recuperar fragmentos RAG para contexto seleccionado: {exc}")

    return "\n\n".join(sections)
