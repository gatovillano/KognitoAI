"""Gestión de adjuntos y menciones remotas (Base de Conocimientos y Nube OnlyOffice)."""

from __future__ import annotations

import asyncio
import re
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

if TYPE_CHECKING:
    from kai_cli.client import AsyncKognitoClient

# Prefijos soportados para menciones inline:
#   @kb:documento.pdf | @kb:"Documento con espacios.pdf"
#   @cloud:archivo.docx | @cloud:"Archivo con espacios.docx" | @oo:archivo.docx
REMOTE_MENTION_RE = re.compile(
    r'(?<!\S)@(kb|cloud|oo):(?:"([^"]+)"|\'([^\']+)\'|([^\s]+))',
    re.IGNORECASE,
)

REMOTE_PREFIXES = ("kb:", "cloud:", "oo:")

# Extensiones que OnlyOffice puede abrir y que `read_onlyoffice_document` sabe leer.
# Coincide con ONLYOFFICE_EXTENSIONS de src/app/(dashboard)/documents/page.tsx.
# Excluye artefactos de carpetas sincronizadas (xml, wav, nka, mid, log, etc.).
CLOUD_DOCUMENT_EXTENSIONS = frozenset(
    {"docx", "xlsx", "pptx", "doc", "xls", "ppt", "txt", "csv", "md", "pdf", "odt", "ods", "odp", "rtf"}
)


def _cloud_extension(doc: Dict[str, Any]) -> str:
    ext = str(doc.get("extension") or "").strip().lower().lstrip(".")
    if not ext:
        name = str(doc.get("file_name") or doc.get("filename") or doc.get("name") or "")
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return ext


def is_attachable_cloud_doc(doc: Dict[str, Any]) -> bool:
    """Indica si un archivo de la nube es un documento ofimático adjuntable (no un artefacto de sync)."""
    return _cloud_extension(doc) in CLOUD_DOCUMENT_EXTENSIONS


def normalize_source(raw: Optional[str]) -> Optional[str]:
    """Normaliza alias de origen ('kb', 'cloud', 'oo', 'onlyoffice', 'rag')."""
    if not raw:
        return None
    val = raw.strip().lower()
    if val in ("kb", "rag", "doc", "docs", "conocimiento"):
        return "kb"
    if val in ("cloud", "oo", "onlyoffice", "nube"):
        return "cloud"
    return None


def normalize_kb_doc(doc: Dict[str, Any]) -> Dict[str, Any]:
    """Normaliza un documento devuelto por `/api/documents/list-documents`."""
    file_name = str(doc.get("file_name") or doc.get("title") or "").strip()
    title = str(doc.get("title") or file_name or "Documento").strip()
    doc_id = str(doc.get("document_id") or doc.get("id") or file_name).strip()
    return {
        "source": "kb",
        "id": doc_id,
        "name": title,
        "title": title,
        "file_name": file_name or title,
        "topic": str(doc.get("topic") or "").strip(),
        "workspace_id": doc.get("workspace_id"),
    }


def normalize_cloud_doc(doc: Dict[str, Any]) -> Dict[str, Any]:
    """Normaliza un documento devuelto por `/api/onlyoffice/list`."""
    filename = str(doc.get("filename") or doc.get("name") or "Archivo").strip()
    return {
        "source": "cloud",
        "id": str(doc.get("id") or "").strip(),
        "name": filename,
        "title": filename,
        "file_name": filename,
        "extension": str(doc.get("extension") or "").strip(),
        "workspace_id": doc.get("workspace_id"),
        "workspace_name": str(doc.get("workspace_name") or "").strip(),
        "updated_at": doc.get("updated_at"),
    }


def to_rag_context_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """Convierte un adjunto normalizado al formato `rag_context` esperado por `/api/chat`."""
    source = item.get("source", "kb")
    file_name = item.get("file_name") or item.get("name") or ""
    title = item.get("title") or file_name

    if source == "cloud":
        # Mantiene compatibilidad total con api/chat.py (inyección en vivo OnlyOffice),
        # core/agent.py (carga de onlyoffice_skill) y core/prompt_manager.py.
        return {
            "type": "document",
            "id": str(item.get("id") or ""),
            "name": f"[OnlyOffice] {file_name}",
            "title": title,
            "topic": "OnlyOffice",
            "file_name": file_name,
        }

    payload: Dict[str, Any] = {
        "type": "document",
        "id": str(item.get("id") or file_name),
        "name": item.get("name") or title,
        "title": title,
        "file_name": file_name,
    }
    if item.get("topic"):
        payload["topic"] = item["topic"]
    return payload


def is_remote_mention_token(raw_token: str) -> bool:
    """Indica si un token capturado tras `@` corresponde a una mención remota (`kb:`, `cloud:`, `oo:`)."""
    return raw_token.lower().startswith(REMOTE_PREFIXES)


def parse_remote_mentions(message: str) -> List[Tuple[str, str]]:
    """Extrae menciones `@kb:...`, `@cloud:...` y `@oo:...` de un mensaje.

    Devuelve una lista de tuplas `(source, query)` donde `source` es `'kb'` o `'cloud'`.
    """
    mentions: List[Tuple[str, str]] = []
    for match in REMOTE_MENTION_RE.finditer(message):
        prefix = match.group(1).lower()
        source = "cloud" if prefix in ("cloud", "oo") else "kb"
        quoted_double, quoted_single, bare = match.group(2), match.group(3), match.group(4)
        if quoted_double is not None:
            query = quoted_double.strip()
        elif quoted_single is not None:
            query = quoted_single.strip()
        else:
            # Limpiar signos de puntuación de cierre en prosa (ej: "@kb:manual.pdf, revisa")
            query = (bare or "").rstrip(",;:!?)")
        if query:
            mentions.append((source, query))
    return mentions


def format_mention_token(item: Dict[str, Any]) -> str:
    """Formatea un adjunto como token `@kb:...` o `@cloud:...` (con comillas si tiene espacios)."""
    prefix = "cloud" if item.get("source") == "cloud" else "kb"
    label = item.get("file_name") or item.get("name") or item.get("id") or ""
    if any(ch.isspace() for ch in label):
        escaped = label.replace('"', '\\"')
        return f'@{prefix}:"{escaped}"'
    return f"@{prefix}:{label}"


def format_attachment_badge(item: Dict[str, Any]) -> str:
    """Devuelve una etiqueta legible corta para mostrar en consola."""
    label = item.get("file_name") or item.get("name") or item.get("id", "")[:8]
    if item.get("source") == "cloud":
        return f"☁️ {label} (OnlyOffice)"
    return f"📄 {label} (KB)"


def merge_attachments(
    base: List[Dict[str, Any]],
    extra: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Combina dos listas de adjuntos eliminando duplicados por `(source, id)`."""
    merged: List[Dict[str, Any]] = []
    seen: set[Tuple[str, str]] = set()
    for item in [*base, *extra]:
        key = (str(item.get("source") or "kb"), str(item.get("id") or item.get("file_name") or ""))
        if key in seen:
            continue
        seen.add(key)
        merged.append(item)
    return merged


class RemoteFileCatalog:
    """Catálogo en memoria de documentos de la Base de Conocimientos y de la Nube OnlyOffice."""

    def __init__(
        self,
        kb_docs: Optional[List[Dict[str, Any]]] = None,
        cloud_docs: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        self.kb_docs: List[Dict[str, Any]] = list(kb_docs or [])
        self.cloud_docs: List[Dict[str, Any]] = list(cloud_docs or [])
        self.loaded: bool = bool(kb_docs is not None or cloud_docs is not None)
        self.active_workspace_id: Optional[str] = None

    async def refresh(
        self,
        client: AsyncKognitoClient,
        workspace_id: Optional[str] = None,
    ) -> Tuple[int, int]:
        """Actualiza el catálogo consultando KB y OnlyOffice en paralelo."""
        self.active_workspace_id = workspace_id
        kb_raw, cloud_raw = await asyncio.gather(
            client.get_kb_documents(),
            client.get_cloud_documents(),
            return_exceptions=True,
        )

        if isinstance(kb_raw, list):
            normalized_kb = [normalize_kb_doc(d) for d in kb_raw if isinstance(d, dict)]
            normalized_kb.sort(
                key=lambda d: (
                    0 if workspace_id and d.get("workspace_id") == workspace_id else 1,
                    (d.get("file_name") or d.get("name") or "").lower(),
                )
            )
            self.kb_docs = normalized_kb

        if isinstance(cloud_raw, list):
            normalized_cloud = [
                normalize_cloud_doc(d)
                for d in cloud_raw
                if isinstance(d, dict) and is_attachable_cloud_doc(d)
            ]
            # Workspace activo primero, luego los más recientes
            normalized_cloud.sort(key=lambda d: str(d.get("updated_at") or ""), reverse=True)
            normalized_cloud.sort(
                key=lambda d: 0 if workspace_id and d.get("workspace_id") == workspace_id else 1
            )
            self.cloud_docs = normalized_cloud

        self.loaded = True
        return len(self.kb_docs), len(self.cloud_docs)

    def list_items(self, source: Optional[str] = None) -> List[Dict[str, Any]]:
        norm = normalize_source(source) if source else None
        if norm == "kb":
            return list(self.kb_docs)
        if norm == "cloud":
            return list(self.cloud_docs)
        return [*self.kb_docs, *self.cloud_docs]

    def search(self, query: str, source: Optional[str] = None) -> List[Dict[str, Any]]:
        """Busca documentos por ID, prefijo de ID, nombre exacto o coincidencia parcial."""
        q = query.strip()
        items = self.list_items(source)
        if not q:
            return items

        q_lower = q.lower()
        exact: List[Dict[str, Any]] = []
        prefix: List[Dict[str, Any]] = []
        contains: List[Dict[str, Any]] = []

        for item in items:
            item_id = str(item.get("id") or "")
            item_id_lower = item_id.lower()
            file_name = str(item.get("file_name") or "").lower()
            name = str(item.get("name") or "").lower()
            topic = str(item.get("topic") or "").lower()

            if q_lower in (item_id_lower, file_name, name):
                exact.append(item)
            elif (len(q_lower) >= 4 and item_id_lower.startswith(q_lower)) or file_name.startswith(q_lower) or name.startswith(q_lower):
                prefix.append(item)
            elif q_lower in file_name or q_lower in name or (topic and q_lower in topic):
                contains.append(item)

        return [*exact, *prefix, *contains]

    def resolve_one(
        self,
        query: str,
        source: Optional[str] = None,
    ) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
        """Resuelve una referencia a un único documento.

        Devuelve `(match, candidates)`:
        - Si hay coincidencia exacta única (por ID o nombre) o único candidato, `match` es ese dict.
        - Si hay ambigüedad o no se encuentra, `match` es `None` y `candidates` trae las opciones.
        """
        candidates = self.search(query, source=source)
        if not candidates:
            return None, []
        if len(candidates) == 1:
            return candidates[0], candidates

        q_lower = query.strip().lower()
        exact_matches = [
            item
            for item in candidates
            if q_lower in (
                str(item.get("id") or "").lower(),
                str(item.get("file_name") or "").lower(),
                str(item.get("name") or "").lower(),
            )
        ]
        if len(exact_matches) == 1:
            return exact_matches[0], exact_matches

        return None, candidates

    async def resolve_all_references(
        self,
        client: AsyncKognitoClient,
        message: str,
        extra_kb: Optional[List[str]] = None,
        extra_cloud: Optional[List[str]] = None,
        workspace_id: Optional[str] = None,
    ) -> Tuple[List[Dict[str, Any]], List[str]]:
        """Resuelve menciones inline y flags `--kb`/`--cloud` devolviendo `(adjuntos, avisos)`."""
        requests: List[Tuple[str, str]] = []
        for ref in extra_kb or []:
            if ref.strip():
                requests.append(("kb", ref.strip()))
        for ref in extra_cloud or []:
            if ref.strip():
                requests.append(("cloud", ref.strip()))
        requests.extend(parse_remote_mentions(message))

        if not requests:
            return [], []

        if not self.loaded:
            await self.refresh(client, workspace_id=workspace_id)

        resolved: List[Dict[str, Any]] = []
        warnings: List[str] = []
        refreshed_once = False

        for source, query in requests:
            match, candidates = self.resolve_one(query, source=source)
            if match is None and not refreshed_once:
                await self.refresh(client, workspace_id=workspace_id)
                refreshed_once = True
                match, candidates = self.resolve_one(query, source=source)

            if match is not None:
                resolved = merge_attachments(resolved, [match])
            elif candidates:
                names = ", ".join(
                    f"{c.get('file_name') or c.get('name')} ({str(c.get('id', ''))[:8]})"
                    for c in candidates[:4]
                )
                warnings.append(
                    f"Referencia ambigua '@{source}:{query}'. Coincidencias: {names}"
                )
            else:
                src_label = "Nube OnlyOffice" if source == "cloud" else "Base de Conocimientos"
                warnings.append(f"No se encontró '{query}' en {src_label}.")

        return resolved, warnings
