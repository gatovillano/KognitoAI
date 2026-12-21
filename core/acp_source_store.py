"""
Almacén ligero de fuentes ACP por hilo/tarea.

Permite que el servidor MCP (proceso separado) y el ACPAgentRunner compartan
las fuentes citables de un turno ACP usando el filesystem local.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.citation_models import Source, format_context_with_sources, remap_citation_labels_in_text

ROOT_DIR = Path(__file__).resolve().parent.parent
STORE_DIR = ROOT_DIR / ".kognito_tmp" / "acp_sources"


def _safe_name(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9_.-]+", "_", str(value or "default"))[:120] or "default"


def _store_path(thread_id: str) -> Path:
    return STORE_DIR / f"{_safe_name(thread_id)}.json"


def _source_dedup_key(source: Source) -> str:
    url = str(source.url or "").strip().lower()
    title = str(source.title or "").strip().lower()
    snippet_prefix = re.sub(r"\s+", " ", str(source.snippet or "").strip())[:120].lower()
    stype = source.type.value if hasattr(source.type, "value") else str(source.type)
    return f"{stype}::{url}::{title}::{snippet_prefix}"


def _load(thread_id: str) -> Dict[str, Any]:
    path = _store_path(thread_id)
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("sources", [])
                data.setdefault("seen_keys", [])
                return data
    except Exception:
        pass
    return {"sources": [], "seen_keys": []}


def _save(thread_id: str, data: Dict[str, Any]) -> None:
    path = _store_path(thread_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def reset_turn_sources(thread_id: str, task_id: Optional[str] = None) -> None:
    """Inicia un nuevo turno ACP manteniendo el catálogo acumulado de la conversación.

    Las fuentes previas siguen siendo citables por ID global, pero `get_turn_sources`
    devolverá solo las fuentes nuevas de este turno (para el indicador UI).
    """
    if not thread_id:
        return
    data = _load(thread_id)
    sources = data.get("sources") if isinstance(data.get("sources"), list) else []
    seen_keys = data.get("seen_keys") if isinstance(data.get("seen_keys"), list) else []
    _save(
        thread_id,
        {
            "task_id": task_id,
            "sources": sources,
            "seen_keys": seen_keys,
            "turn_start_index": len(sources),
        },
    )


def get_turn_sources(thread_id: str) -> List[Dict[str, Any]]:
    """Devuelve solo las fuentes nuevas del turno actual (indicador UI)."""
    if not thread_id:
        return []
    data = _load(thread_id)
    sources = data.get("sources")
    if not isinstance(sources, list):
        return []
    start = data.get("turn_start_index", 0)
    try:
        start_idx = max(0, int(start))
    except Exception:
        start_idx = 0
    cleaned: List[Dict[str, Any]] = []
    for s in sources[start_idx:]:
        if isinstance(s, dict):
            cleaned.append({k: v for k, v in s.items() if not str(k).startswith("_")})
    return cleaned


def get_cumulative_sources(thread_id: str) -> List[Dict[str, Any]]:
    """Devuelve todas las fuentes acumuladas de la conversación (catálogo citable)."""
    if not thread_id:
        return []
    data = _load(thread_id)
    sources = data.get("sources")
    if not isinstance(sources, list):
        return []
    cleaned: List[Dict[str, Any]] = []
    for s in sources:
        if isinstance(s, dict):
            cleaned.append({k: v for k, v in s.items() if not str(k).startswith("_")})
    return cleaned


def get_previous_turn_sources(thread_id: str) -> List[Dict[str, Any]]:
    """Devuelve fuentes acumuladas de turnos anteriores (excluye el turno actual)."""
    if not thread_id:
        return []
    data = _load(thread_id)
    sources = data.get("sources")
    if not isinstance(sources, list):
        return []
    start = data.get("turn_start_index", len(sources))
    try:
        start_idx = max(0, int(start))
    except Exception:
        start_idx = len(sources)
    cleaned: List[Dict[str, Any]] = []
    for s in sources[:start_idx]:
        if isinstance(s, dict):
            cleaned.append({k: v for k, v in s.items() if not str(k).startswith("_")})
    return cleaned

def seed_sources_if_empty(thread_id: str, sources: List[Any]) -> None:
    """Inicializa el store con fuentes históricas si aún no tiene catálogo."""
    if not thread_id or not sources:
        return
    data = _load(thread_id)
    if data.get("sources"):
        return
    stored_sources: List[Dict[str, Any]] = []
    seen_keys: List[str] = []
    seen_set = set()
    for raw in sources:
        try:
            src = raw if isinstance(raw, Source) else Source(**(raw.model_dump() if hasattr(raw, "model_dump") else raw))
        except Exception:
            continue
        key = _source_dedup_key(src)
        if key in seen_set:
            continue
        seen_set.add(key)
        d = src.model_dump(mode="json")
        d["_dedup_key"] = key
        stored_sources.append(d)
        seen_keys.append(key)
    if stored_sources:
        _save(thread_id, {"sources": stored_sources, "seen_keys": seen_keys, "turn_start_index": len(stored_sources)})



def register_sources(
    thread_id: str,
    sources: List[Any],
    context_text: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], str]:
    """Registra fuentes en el store global del turno y devuelve (sources_globales, contexto_remapeado).

    - Deduplica por URL/título/snippet/tipo.
    - Asigna IDs globales secuenciales.
    - Remapea etiquetas [n] en context_text (soporta IDs locales y posición 1-based).
    """
    if not thread_id:
        # Sin thread_id no hay store compartido; devolver tal cual.
        normalized: List[Dict[str, Any]] = []
        for s in sources or []:
            try:
                normalized.append(s.model_dump(mode="json") if hasattr(s, "model_dump") else dict(s))
            except Exception:
                pass
        return normalized, context_text or ""

    data = _load(thread_id)
    stored_sources: List[Dict[str, Any]] = data.get("sources") if isinstance(data.get("sources"), list) else []
    seen_keys: List[str] = data.get("seen_keys") if isinstance(data.get("seen_keys"), list) else []
    seen_set = set(seen_keys)

    source_id_map: Dict[str, str] = {}
    position_id_map: Dict[str, str] = {}
    registered: List[Dict[str, Any]] = []

    for pos, raw in enumerate(sources or [], start=1):
        try:
            src = raw if isinstance(raw, Source) else Source(**(raw.model_dump() if hasattr(raw, "model_dump") else raw))
        except Exception:
            continue

        old_id = str(getattr(src, "id", "") or "")
        key = _source_dedup_key(src)
        if key in seen_set:
            # Reusar ID global existente
            existing = next((s for s in stored_sources if s.get("_dedup_key") == key), None)
            assigned = existing.get("id") if existing else None
            if assigned is None:
                assigned = len(stored_sources) + 1
        else:
            assigned = len(stored_sources) + 1
            src_dict = src.model_dump(mode="json") if hasattr(src, "model_dump") else dict(src)
            src_dict["id"] = assigned
            src_dict["_dedup_key"] = key
            stored_sources.append(src_dict)
            seen_keys.append(key)
            seen_set.add(key)

        assigned_str = str(assigned)
        if old_id:
            source_id_map[old_id] = assigned_str
        position_id_map[str(pos)] = assigned_str

        # devolver copia sin _dedup_key
        stored_copy = next((s for s in stored_sources if str(s.get("id")) == assigned_str), None)
        if stored_copy:
            clean = {k: v for k, v in stored_copy.items() if k != "_dedup_key"}
            if clean not in registered:
                registered.append(clean)

    data["sources"] = stored_sources
    data["seen_keys"] = seen_keys
    _save(thread_id, data)

    remapped_context = context_text or ""
    if remapped_context and (source_id_map or position_id_map):
        remapped_context = remap_citation_labels_in_text(remapped_context, source_id_map, position_id_map)

    return registered, remapped_context


def format_registered_sources(thread_id: str) -> str:
    """Devuelve el contexto formateado de todas las fuentes acumuladas del turno."""
    sources = get_turn_sources(thread_id)
    if not sources:
        return ""
    src_objs: List[Source] = []
    for s in sources:
        try:
            clean = {k: v for k, v in s.items() if k != "_dedup_key"}
            src_objs.append(Source(**clean))
        except Exception:
            continue
    return format_context_with_sources(src_objs)
