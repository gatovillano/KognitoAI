"""
Compresión determinista y carga progresiva de skills procedimentales (P3).

Módulo puro (sin llamadas a LLM ni dependencias de DB) para evitar la inflación
del `SystemMessage` en `PromptManager.build_system_prompt`:
- Poda guiada por precisión (*Accuracy-Guarded Pruning*): preserva reglas críticas
  (`MUST`, `DEBES`, `PROHIBIDO`, `NUNCA`, `CRITICAL`, `CRÍTICO`, `MANDATO`,
  `Checklist`, `⚠️`, `🚨`), encabezados y pasos numerados.
- Elimina secciones de relleno (`Licencia`, `Instalación`, `Directory Structure`,
  `Changelog`) y comprime bloques de código largos (>10 líneas).
- Prioriza skills invocadas explícitamente (`explicit_tag`) o críticas
  (`critical_keyword`) sobre las recuperadas por búsqueda semántica (`semantic`),
  pasando las excedentes a un índice de 1 línea (*progressive disclosure*).
- Caché en memoria por `(skill_id, sha256(instructions), max_chars, is_priority)`
  acotado a 512 entradas.
"""

from __future__ import annotations

import hashlib
import re
from collections import OrderedDict
from typing import Any, Dict, List, Sequence, Tuple

_CACHE_MAX_SIZE = 512
_COMPACTION_CACHE: "OrderedDict[Tuple[str, str, int, bool], str]" = OrderedDict()

_LOW_VALUE_HEADING_KEYWORDS = (
    "licencia",
    "license",
    "instalación",
    "instalacion",
    "installation",
    "estructura del framework",
    "directory structure",
    "changelog",
)

_CRITICAL_MARKERS_RE = re.compile(
    r"(?:\b(?:MUST|DEBES|PROHIBIDO|NUNCA|CRITICAL|CR[IÍ]TICO|MANDATO|CHECKLIST)\b|⚠️|🚨)",
    re.IGNORECASE,
)

_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+)$")
_CODE_BLOCK_RE = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)

_PROCEDURAL_HEADER = (
    "\n\n<b>📝 MANUAL DE SKILLS Y PROCEDIMIENTOS RELEVANTES (SOPs):</b>\n"
    "Has recibido pautas de comportamiento y procedimientos adicionales que se adaptan a la consulta del usuario. "
    "DEBES seguirlos estrictamente cuando sea aplicable.\n\n"
    "⚠️ **REGLA CRÍTICA DE EJECUCIÓN PROCEDIMENTAL:**\n"
    "Estas skills son manuales de instrucciones en texto plano (SOPs), NO son funciones JSON. "
    "Para llevar a cabo las acciones que dictan (como instalar paquetes, editar código, navegar por la web o ejecutar scripts), "
    "DEBES usar tus herramientas genéricas existentes (ej. `execute_command` para comandos de terminal, "
    "`advanced_file_editor` para modificar código, etc.). NUNCA intentes invocar el nombre de la skill como si fuera una herramienta JSON."
)


def clear_compaction_cache() -> None:
    """Limpia la caché en memoria de skills compactadas (útil para tests)."""
    _COMPACTION_CACHE.clear()


def _is_critical_line(line: str) -> bool:
    return bool(_CRITICAL_MARKERS_RE.search(line))


def _compress_long_code_blocks(text: str, max_code_lines: int = 10) -> str:
    """Reemplaza bloques de código con más de `max_code_lines` líneas por un marcador compacto."""

    def _repl(match: re.Match) -> str:
        body = match.group(1)
        lines = body.splitlines()
        if len(lines) > max_code_lines:
            return "[bloque de código omitido — consulta manual completo si necesitas el ejemplo]"
        return match.group(0)

    return _CODE_BLOCK_RE.sub(_repl, text)


def _split_markdown_sections(text: str) -> List[Tuple[str, List[str]]]:
    """Divide un documento Markdown en secciones `(heading_line, body_lines)`."""
    sections: List[Tuple[str, List[str]]] = []
    current_heading = ""
    current_lines: List[str] = []

    for line in text.splitlines():
        if _HEADING_RE.match(line.strip()):
            if current_heading or current_lines:
                sections.append((current_heading, current_lines))
            current_heading = line
            current_lines = []
        else:
            current_lines.append(line)

    if current_heading or current_lines:
        sections.append((current_heading, current_lines))
    return sections


def _is_low_value_heading(heading_line: str) -> bool:
    m = _HEADING_RE.match(heading_line.strip())
    if not m:
        return False
    title_lower = m.group(2).strip().lower()
    return any(kw in title_lower for kw in _LOW_VALUE_HEADING_KEYWORDS)


def _truncate_preserving_critical(text: str, max_chars: int, suffix: str) -> str:
    """Recorta `text` a `max_chars` preservando líneas críticas y saltos de línea."""
    budget = max(80, max_chars - len(suffix))
    if len(text) <= budget:
        return text + suffix

    lines = text.splitlines()
    critical_indices = {i for i, ln in enumerate(lines) if _is_critical_line(ln)}

    selected: List[str] = []
    used = 0

    # Primero reservar espacio para líneas críticas
    critical_lines = [lines[i] for i in sorted(critical_indices)]
    critical_cost = sum(len(ln) + 1 for ln in critical_lines)

    if critical_cost >= budget:
        # Solo caben líneas críticas (recortando si una sola línea supera el presupuesto)
        for ln in critical_lines:
            rem = budget - used
            if rem <= 0:
                break
            if len(ln) + 1 <= rem:
                selected.append(ln)
                used += len(ln) + 1
            else:
                selected.append(ln[:rem].rstrip())
                used = budget
                break
        return "\n".join(selected).rstrip() + suffix

    # Incluir en orden natural asegurando que todas las líneas críticas quepan
    non_critical_budget = budget - critical_cost
    non_critical_used = 0
    for idx, ln in enumerate(lines):
        cost = len(ln) + 1
        if idx in critical_indices:
            selected.append(ln)
        elif non_critical_used + cost <= non_critical_budget:
            selected.append(ln)
            non_critical_used += cost
        elif non_critical_used < non_critical_budget and not selected:
            rem = non_critical_budget - non_critical_used
            selected.append(ln[:rem].rstrip())
            non_critical_used = non_critical_budget

    return "\n".join(selected).rstrip() + suffix


def compact_skill_instructions(
    skill_id: str,
    instructions: str,
    max_chars: int,
    is_priority: bool = False,
) -> str:
    """
    Comprime determinísticamente las instrucciones de una skill respetando `max_chars`
    y preservando reglas críticas. Usa caché en memoria por hash SHA-256.
    """
    if not instructions:
        return ""
    if max_chars <= 0 or len(instructions) <= max_chars:
        return instructions

    content_hash = hashlib.sha256(instructions.encode("utf-8", errors="ignore")).hexdigest()
    cache_key = (str(skill_id), content_hash, int(max_chars), bool(is_priority))
    cached = _COMPACTION_CACHE.get(cache_key)
    if cached is not None:
        _COMPACTION_CACHE.move_to_end(cache_key)
        return cached

    # 1. Comprimir bloques de código extensos (>10 líneas)
    working = _compress_long_code_blocks(instructions, max_code_lines=10)

    # 2. Podar secciones de bajo valor operativo (si no es prioritaria o aún excede)
    sections = _split_markdown_sections(working)
    kept_parts: List[str] = []
    for heading, body_lines in sections:
        if heading and _is_low_value_heading(heading) and not is_priority:
            # Si aun así contiene alguna línea crítica, rescatarla
            crit_in_section = [ln for ln in body_lines if _is_critical_line(ln)]
            if crit_in_section:
                kept_parts.append(heading)
                kept_parts.extend(crit_in_section)
            continue
        if heading:
            kept_parts.append(heading)
        kept_parts.extend(body_lines)

    compacted = "\n".join(kept_parts).strip()
    # Colapsar múltiples líneas en blanco
    compacted = re.sub(r"\n{3,}", "\n\n", compacted)

    suffix = f"\n[Manual resumido por presupuesto de contexto; skill_id='{skill_id}'.]"
    if len(compacted) > max_chars:
        compacted = _truncate_preserving_critical(compacted, max_chars=max_chars, suffix=suffix)

    _COMPACTION_CACHE[cache_key] = compacted
    if len(_COMPACTION_CACHE) > _CACHE_MAX_SIZE:
        _COMPACTION_CACHE.popitem(last=False)

    return compacted


def _format_legacy_skills_block(relevant_skills: Sequence[Dict[str, Any]]) -> str:
    parts = [_PROCEDURAL_HEADER]
    for skill in relevant_skills:
        name = skill.get("name") or skill.get("id", "(sin-nombre)")
        desc = skill.get("description", "Sin descripción.")
        instructions = skill.get("instructions", "")
        parts.append(f"\n--- SKILL: {name} ---")
        parts.append(f"Descripción: {desc}")
        if instructions:
            parts.append(f"Instrucciones/Procedimiento:\n{instructions}")
        parts.append("-" * 45)
    return "\n".join(parts) + "\n"


def _skill_priority_rank(skill: Dict[str, Any]) -> int:
    source = str(skill.get("match_source") or "semantic").lower()
    if source == "explicit_tag":
        return 0
    if source == "critical_keyword":
        return 1
    return 2


def format_procedural_skills_block(
    relevant_skills: Sequence[Dict[str, Any]],
    *,
    max_total_chars: int = 6000,
    max_chars_per_skill: int = 1800,
    enabled: bool = True,
    priority_max_chars: int = 3500,
    max_semantic_skills: int = 3,
) -> Tuple[str, Dict[str, Any]]:
    """
    Formatea la sección de skills procedimentales para el `SystemMessage` respetando
    prioridades (`explicit_tag` > `critical_keyword` > `semantic`) y presupuesto global.
    Retorna `(formatted_text, stats_dict)`.
    """
    if not relevant_skills:
        return "", {
            "chars_before": 0,
            "chars_after": 0,
            "saved_pct": 0.0,
            "full_count": 0,
            "compacted_count": 0,
            "indexed_only_count": 0,
        }

    legacy_text = _format_legacy_skills_block(relevant_skills)
    chars_before = len(legacy_text)

    if not enabled:
        return legacy_text, {
            "chars_before": chars_before,
            "chars_after": chars_before,
            "saved_pct": 0.0,
            "full_count": len(relevant_skills),
            "compacted_count": 0,
            "indexed_only_count": 0,
        }

    # Orden estable por prioridad
    ordered_skills = sorted(relevant_skills, key=_skill_priority_rank)

    body_parts: List[str] = []
    index_only_lines: List[str] = []
    remaining_budget = max(0, int(max_total_chars))

    full_count = 0
    compacted_count = 0
    indexed_only_count = 0
    semantic_injected = 0

    for skill in ordered_skills:
        skill_id = str(skill.get("id") or skill.get("name") or "unknown")
        name = str(skill.get("name") or skill_id)
        desc = str(skill.get("description") or "Sin descripción.")
        instructions = str(skill.get("instructions") or "")
        match_source = str(skill.get("match_source") or "semantic").lower()
        is_priority = match_source in ("explicit_tag", "critical_keyword")

        # Si es semántica y ya agotamos el cupo de semánticas o queda poco presupuesto -> índice de 1 línea
        if (not is_priority and semantic_injected >= max_semantic_skills) or remaining_budget < 220:
            index_only_lines.append(f"- {name} ({skill_id}): {desc} [disponible bajo demanda]")
            indexed_only_count += 1
            continue

        header_lines = [
            f"\n--- SKILL: {name} (id: {skill_id}) ---",
            f"Descripción: {desc}",
        ]
        footer_line = "-" * 45
        overhead = sum(len(x) + 1 for x in header_lines) + len(footer_line) + 35

        per_skill_limit = priority_max_chars if is_priority else max_chars_per_skill
        allowed_instr_chars = min(per_skill_limit, max(0, remaining_budget - overhead))

        if instructions and allowed_instr_chars < 120:
            index_only_lines.append(f"- {name} ({skill_id}): {desc} [disponible bajo demanda]")
            indexed_only_count += 1
            continue

        compacted_instr = (
            compact_skill_instructions(
                skill_id=skill_id,
                instructions=instructions,
                max_chars=allowed_instr_chars,
                is_priority=is_priority,
            )
            if instructions
            else ""
        )

        if len(compacted_instr) < len(instructions):
            compacted_count += 1
        else:
            full_count += 1

        if not is_priority:
            semantic_injected += 1

        block_lines = list(header_lines)
        if compacted_instr:
            block_lines.append(f"Instrucciones/Procedimiento:\n{compacted_instr}")
        block_lines.append(footer_line)
        block_text = "\n".join(block_lines)

        body_parts.append(block_text)
        remaining_budget = max(0, remaining_budget - len(block_text) - 1)

    if index_only_lines:
        index_block = "\n--- SKILLS ADICIONALES (DISPONIBLES BAJO DEMANDA) ---\n" + "\n".join(index_only_lines)
        body_parts.append(index_block)

    formatted_text = _PROCEDURAL_HEADER + "\n" + "\n".join(body_parts) + "\n"
    chars_after = len(formatted_text)
    saved_pct = (
        round(((chars_before - chars_after) / chars_before) * 100.0, 2)
        if chars_before > 0 and chars_after < chars_before
        else 0.0
    )

    stats = {
        "chars_before": chars_before,
        "chars_after": chars_after,
        "saved_pct": saved_pct,
        "full_count": full_count,
        "compacted_count": compacted_count,
        "indexed_only_count": indexed_only_count,
    }
    return formatted_text, stats
