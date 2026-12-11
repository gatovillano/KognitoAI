"""Comandos CLI para explorar documentos de la Base de Conocimientos (KB) y Nube OnlyOffice."""

from typing import Optional

import click

from kai_cli.attachments import is_attachable_cloud_doc, normalize_cloud_doc, normalize_kb_doc
from kai_cli.client import make_sync_request, resolve_workspace_id_sync
from kai_cli.ui import console, render_cloud_documents_table, render_kb_documents_table


@click.group()
def kb() -> None:
    """📚 Explorar documentos de la Base de Conocimientos (RAG)."""


@kb.command(name="list")
@click.option("--workspace", default=None, help="Filtrar por ID, prefijo o nombre de workspace")
@click.option("--topic", default=None, help="Filtrar por colección / topic")
@click.option("--search", default=None, help="Filtrar localmente por texto en nombre, título o topic")
def kb_list(workspace: Optional[str], topic: Optional[str], search: Optional[str]) -> None:
    """Listar documentos disponibles en tu Base de Conocimientos."""
    params: dict = {}
    if workspace:
        params["workspace_id"] = resolve_workspace_id_sync(workspace)
    if topic:
        params["topic"] = topic

    data = make_sync_request("GET", "/api/documents/list-documents", params=params or None)
    if data is None:
        return

    docs = [normalize_kb_doc(d) for d in data if isinstance(d, dict)] if isinstance(data, list) else []
    if search:
        q = search.lower().strip()
        docs = [
            d
            for d in docs
            if q in d["file_name"].lower()
            or q in d["title"].lower()
            or q in d.get("topic", "").lower()
            or d["id"].lower().startswith(q)
        ]

    console.print(render_kb_documents_table(docs))


@click.group()
def cloud() -> None:
    """☁️ Explorar archivos de tu Nube OnlyOffice."""


@cloud.command(name="list")
@click.option("--workspace", default=None, help="Filtrar por ID, prefijo o nombre de workspace")
@click.option("--search", default=None, help="Filtrar localmente por nombre, extensión o ID")
@click.option("--all", "show_all", is_flag=True, help="Incluir todos los archivos (xml, audio, artefactos de sincronización...)")
def cloud_list(workspace: Optional[str], search: Optional[str], show_all: bool) -> None:
    """Listar documentos disponibles en tu Nube OnlyOffice (solo documentos ofimáticos por defecto)."""
    params: dict = {}
    if workspace:
        params["workspace_id"] = resolve_workspace_id_sync(workspace)

    data = make_sync_request("GET", "/api/onlyoffice/list", params=params or None)
    if data is None:
        return

    raw_docs = [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []
    if not show_all:
        raw_docs = [d for d in raw_docs if is_attachable_cloud_doc(d)]
    docs = [normalize_cloud_doc(d) for d in raw_docs]
    docs.sort(key=lambda d: str(d.get("updated_at") or ""), reverse=True)
    if search:
        q = search.lower().strip()
        docs = [
            d
            for d in docs
            if q in d["file_name"].lower()
            or q in d.get("extension", "").lower()
            or q in d.get("workspace_name", "").lower()
            or d["id"].lower().startswith(q)
        ]

    console.print(render_cloud_documents_table(docs))
