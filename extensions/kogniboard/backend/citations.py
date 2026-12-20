"""
Sistema de citación de fuentes para KogniBoard.

Reutiliza los modelos canónicos de `core.citation_models` (`Source`, `SourceType`,
`ToolOutputWithSources`, `CITATION_SYSTEM_PROMPT`) para que los agentes de KogniBoard
puedan citar documentos OnlyOffice en la nube, documentos RAG, notas, análisis y
fuentes web/MCP usando el formato estándar `[1]`, `[2]`, etc.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from core.citation_models import (
    CITATION_SYSTEM_PROMPT,
    Source,
    SourceType,
    ToolOutputWithSources,
    create_document_source,
    create_note_source,
    create_onlyoffice_source,
    format_context_with_sources,
)


def _is_onlyoffice_item(item: Dict[str, Any]) -> bool:
    item_type = str(item.get("type") or "").strip().lower()
    doc_source = str(item.get("doc_source") or "").strip().lower()
    item_topic = str(item.get("topic") or "").strip().lower()
    item_name = str(item.get("name") or item.get("title") or "").strip()
    return (
        item_type in ("onlyoffice", "onlyoffice_document")
        or doc_source == "onlyoffice"
        or item_topic == "onlyoffice"
        or item_name.startswith("[OnlyOffice]")
    )


def _source_dedup_key(source: Source) -> str:
    url = str(source.url or "").strip().lower()
    title = str(source.title or "").strip().lower()
    snippet_prefix = re.sub(r"\s+", " ", str(source.snippet or "").strip())[:80].lower()
    return f"{source.type.value}::{url}::{title}::{snippet_prefix}"


class KogniBoardSourceCollector:
    """Acumulador de fuentes citables por turno en KogniBoard (chat directo y videollamada)."""

    def __init__(self) -> None:
        self._sources: List[Source] = []
        self._key_to_id: Dict[str, int] = {}

    @property
    def sources(self) -> List[Source]:
        return list(self._sources)

    def add_source(self, source: Source) -> int:
        key = _source_dedup_key(source)
        if key in self._key_to_id:
            return self._key_to_id[key]
        assigned_id = len(self._sources) + 1
        data = source.model_dump()
        data["id"] = assigned_id
        normalized = Source(**data)
        self._sources.append(normalized)
        self._key_to_id[key] = assigned_id
        return assigned_id

    def collect_from_selected_context(
        self,
        selected_context: Optional[List[Dict[str, Any]]],
    ) -> str:
        """Registra fuentes del contexto seleccionado (OnlyOffice, Notas, RAG) y devuelve bloque formateado."""
        if not selected_context:
            return ""

        added: List[Source] = []
        for item in selected_context[:15]:
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("id") or "").strip()
            item_type = str(item.get("type") or "").strip().lower()
            item_name = str(
                item.get("title") or item.get("file_name") or item.get("name") or "Documento"
            ).strip()
            content_preview = str(item.get("content") or item.get("snippet") or "").strip()

            src: Optional[Source] = None
            if _is_onlyoffice_item(item) and item_id:
                src = create_onlyoffice_source(
                    source_id=len(self._sources) + 1,
                    title=item_name,
                    document_id=item_id,
                    snippet=content_preview[:1500] or f"Documento OnlyOffice en la nube: {item_name}",
                    metadata={"topic": "OnlyOffice"},
                )
            elif item_type == "note" and item_id:
                src = create_note_source(
                    source_id=len(self._sources) + 1,
                    title=item_name,
                    note_id=item_id,
                    snippet=content_preview[:1500] or f"Nota: {item_name}",
                )
            elif item_type in ("document", "collection"):
                src = create_document_source(
                    source_id=len(self._sources) + 1,
                    title=item_name,
                    file_path=item_id or item_name,
                    snippet=content_preview[:1500] or f"Documento RAG: {item_name}",
                    metadata={
                        "file_name": item.get("file_name") or item_name,
                        "topic": item.get("topic") or "",
                        "document_id": item_id,
                    },
                )

            if src is not None:
                assigned_id = self.add_source(src)
                src.id = assigned_id
                added.append(src)

        if not added:
            return ""
        return format_context_with_sources(added)

    def collect_from_tool_result(
        self,
        tool_name: str,
        tool_args: Dict[str, Any],
        raw_result: Any,
        result_text: str,
    ) -> str:
        """Extrae fuentes citables del resultado de una herramienta MCP/nativa y etiqueta el texto."""
        tool_lower = str(tool_name or "").lower()
        extracted_sources: List[Source] = []

        # 1. ToolOutputWithSources directo o dict estructurado
        if isinstance(raw_result, ToolOutputWithSources):
            extracted_sources.extend(raw_result.sources or [])
        elif isinstance(raw_result, dict) and isinstance(raw_result.get("sources"), list):
            for s in raw_result["sources"]:
                try:
                    extracted_sources.append(s if isinstance(s, Source) else Source(**s))
                except Exception:
                    pass
        elif isinstance(result_text, str) and result_text.lstrip().startswith("{"):
            # Muchas herramientas MCP serializan ToolOutputWithSources como JSON string
            try:
                parsed = json.loads(result_text)
                if isinstance(parsed, dict) and isinstance(parsed.get("sources"), list):
                    for s in parsed["sources"]:
                        try:
                            extracted_sources.append(Source(**s))
                        except Exception:
                            pass
                    if isinstance(parsed.get("context_for_llm"), str) and parsed["context_for_llm"].strip():
                        result_text = parsed["context_for_llm"]
            except Exception:
                pass

        # 2. Lectura de documento OnlyOffice en la nube
        if (
            not extracted_sources
            and (
                tool_lower in ("read_onlyoffice_document", "read_onlyoffice_document_tool")
                or ("onlyoffice" in tool_lower and "read" in tool_lower)
            )
            and "--- CONTENIDO DE '" in (result_text or "")
        ):
            oo_doc_id = str((tool_args or {}).get("document_id") or "").strip()
            if oo_doc_id:
                m_title = re.search(r"--- CONTENIDO DE '([^']+)' ---", result_text)
                oo_title = m_title.group(1).strip() if m_title else f"Documento OnlyOffice {oo_doc_id[:8]}"
                clean_body = re.sub(r"^--- CONTENIDO DE '[^']+' ---\s*", "", result_text, count=1).strip()
                src = create_onlyoffice_source(
                    source_id=len(self._sources) + 1,
                    title=oo_title,
                    document_id=oo_doc_id,
                    snippet=clean_body[:1500] or f"Documento OnlyOffice: {oo_title}",
                    metadata={"topic": "OnlyOffice"},
                )
                assigned_id = self.add_source(src)
                tag = (
                    f"[Contexto [{assigned_id}] (Documento OnlyOffice (Nube)) - "
                    f"{src.title} — cita esta fuente como [{assigned_id}]]\n\n"
                )
                return tag + result_text

        # 3. Lectura de documento RAG por nombre
        if (
            not extracted_sources
            and tool_lower in ("get_document_content_tool", "get_document_content")
            and result_text
            and not result_text.lower().startswith("error")
            and "no encontrado" not in result_text.lower()[:120]
        ):
            file_name = str((tool_args or {}).get("file_name") or "Documento RAG").strip()
            src = create_document_source(
                source_id=len(self._sources) + 1,
                title=file_name,
                file_path=file_name,
                snippet=result_text[:1500],
                metadata={"file_name": file_name},
            )
            assigned_id = self.add_source(src)
            tag = (
                f"[Contexto [{assigned_id}] (Documento Local) - "
                f"{file_name} — cita esta fuente como [{assigned_id}]]\n\n"
            )
            return tag + result_text

        # 4. Remapear IDs locales [1], [2] -> IDs globales del turno
        if extracted_sources:
            id_map: Dict[str, str] = {}
            remapped_sources: List[Source] = []
            for s in extracted_sources:
                old_id = str(getattr(s, "id", "") or "")
                assigned_id = self.add_source(s)
                if old_id:
                    id_map[old_id] = str(assigned_id)
                s_copy = s.model_copy(update={"id": assigned_id})
                remapped_sources.append(s_copy)

            if "Contexto [" in result_text:
                return format_context_with_sources(remapped_sources)
            if id_map:
                def _remap(match: re.Match) -> str:
                    num = match.group(1)
                    return f"[{id_map.get(num, num)}]"
                return re.sub(r"\[(\d+)\]", _remap, result_text)

        return result_text

    def to_dicts(self) -> List[Dict[str, Any]]:
        return [s.model_dump(mode="json") for s in self._sources]


KOGNIBOARD_CITATION_INSTRUCTIONS = (
    "\n\nSISTEMA DE CITACIÓN DE FUENTES:\n"
    + CITATION_SYSTEM_PROMPT.strip()
)
