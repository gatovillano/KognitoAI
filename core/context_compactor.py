"""
Compactación deslizante de contexto y presupuesto por turno (P1).

Módulo desacoplado (sin dependencias de DB ni Redis) para optimizar bucles
agénticos multi-paso en `NativeAgentRunner`:
- Agrupa bloques atómicos de herramientas: [AIMessage(tool_calls), ToolMessage..., HumanMessage(imágenes sintéticas)].
- Conserva íntegros los últimos K bloques recientes y compacta los más antiguos
  en un resumen incremental estructurado (LLM rápido con fallback extractivo fail-open).
- Preserva citas globales `[N]` y elimina payloads base64 antiguos.
- Controla el presupuesto acumulado de tokens de entrada por turno (`TurnBudgetTracker`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, List, Optional, Sequence, Set, Tuple

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage

try:
    import tiktoken
except ImportError:
    tiktoken = None  # type: ignore

logger = logging.getLogger(__name__)

_TIKTOKEN_ENCODING = None
_CITATION_REGEX = re.compile(r"\[(\d+)\]")
_IMAGE_TOKEN_COST = 1000
_SUMMARY_HEADER = "[MEMORIA COMPACTA DE PASOS ANTERIORES DEL TURNO]"


def _get_encoding():
    global _TIKTOKEN_ENCODING
    if _TIKTOKEN_ENCODING is None and tiktoken is not None:
        try:
            _TIKTOKEN_ENCODING = tiktoken.get_encoding("cl100k_base")
        except Exception:
            _TIKTOKEN_ENCODING = False
    return _TIKTOKEN_ENCODING if _TIKTOKEN_ENCODING else None


def estimate_text_tokens(text: str) -> int:
    """Estima el número de tokens de un texto usando tiktoken o fallback len//4."""
    if not text:
        return 0
    enc = _get_encoding()
    if enc is not None:
        try:
            return len(enc.encode(text))
        except Exception:
            pass
    return max(1, len(text) // 4)


def _estimate_content_tokens(content: Any) -> int:
    """Estima tokens de `msg.content`, asignando costo fijo a imágenes base64."""
    if content is None:
        return 0
    if isinstance(content, str):
        if content.startswith("data:image") and "base64" in content:
            return _IMAGE_TOKEN_COST
        return estimate_text_tokens(content)
    if isinstance(content, list):
        total = 0
        for item in content:
            if isinstance(item, str):
                total += _estimate_content_tokens(item)
            elif isinstance(item, dict):
                item_type = item.get("type")
                if item_type in ("image_url", "image", "ImageContent"):
                    total += _IMAGE_TOKEN_COST
                elif item_type == "text":
                    total += estimate_text_tokens(str(item.get("text", "")))
                else:
                    # Fallback genérico evitando contar data:image base64
                    url = item.get("url")
                    if isinstance(url, str) and url.startswith("data:image") and "base64" in url:
                        total += _IMAGE_TOKEN_COST
                    else:
                        try:
                            total += estimate_text_tokens(json.dumps(item, ensure_ascii=False))
                        except Exception:
                            total += estimate_text_tokens(str(item))
            else:
                total += estimate_text_tokens(str(item))
        return total
    return estimate_text_tokens(str(content))


def estimate_messages_tokens(
    messages: Sequence[BaseMessage],
    system_message: Optional[SystemMessage] = None,
) -> int:
    """Estima el total de tokens de entrada para `system_message + messages`."""
    total = 0
    all_msgs: List[BaseMessage] = []
    if system_message is not None:
        all_msgs.append(system_message)
    all_msgs.extend(messages)

    for msg in all_msgs:
        total += 4  # overhead aproximado por mensaje
        total += _estimate_content_tokens(getattr(msg, "content", ""))
        tool_calls = getattr(msg, "tool_calls", None)
        if tool_calls:
            try:
                total += estimate_text_tokens(json.dumps(tool_calls, ensure_ascii=False))
            except Exception:
                total += estimate_text_tokens(str(tool_calls))
    return total


@dataclass
class ToolTurnBlock:
    """Unidad atómica de iteración de herramientas dentro de un turno."""

    start_idx: int
    end_idx: int
    ai_message: AIMessage
    tool_messages: List[ToolMessage] = field(default_factory=list)
    synthetic_image_messages: List[HumanMessage] = field(default_factory=list)

    @property
    def tool_call_ids(self) -> List[str]:
        ids: List[str] = []
        for tc in getattr(self.ai_message, "tool_calls", None) or []:
            if isinstance(tc, dict) and tc.get("id"):
                ids.append(str(tc["id"]))
        for tm in self.tool_messages:
            tcid = getattr(tm, "tool_call_id", None)
            if tcid and str(tcid) not in ids:
                ids.append(str(tcid))
        return ids

    def to_messages(self) -> List[BaseMessage]:
        return [self.ai_message, *self.tool_messages, *self.synthetic_image_messages]


@dataclass
class CompactionResult:
    """Resultado de una evaluación/ejecución de compactación de turno."""

    messages_for_llm: List[BaseMessage]
    compacted_blocks_count: int
    estimated_tokens_before: int
    estimated_tokens_after: int
    summary_text: str
    used_llm_summary: bool


@dataclass
class TurnBudgetTracker:
    """Rastreador de presupuesto acumulado de tokens de entrada por turno."""

    max_turn_token_budget: int = 120000
    loop_count: int = 0
    cumulative_input_tokens: int = 0
    compactions_performed: int = 0
    total_tokens_saved: int = 0

    def record_iteration(
        self,
        estimated_input_tokens: int,
        *,
        tokens_saved: int = 0,
        compacted: bool = False,
    ) -> None:
        self.loop_count += 1
        self.cumulative_input_tokens += max(0, int(estimated_input_tokens))
        if compacted:
            self.compactions_performed += 1
            self.total_tokens_saved += max(0, int(tokens_saved))

    def should_force_final_answer(self) -> bool:
        if self.max_turn_token_budget <= 0:
            return False
        return self.cumulative_input_tokens >= self.max_turn_token_budget


def _is_synthetic_tool_human_message(
    msg: BaseMessage,
    prev_msg: Optional[BaseMessage] = None,
) -> bool:
    """Detecta HumanMessages sintéticos adjuntados tras resultados de herramientas."""
    if not isinstance(msg, HumanMessage):
        return False
    add_kwargs = getattr(msg, "additional_kwargs", None) or {}
    if add_kwargs.get("role") in ("tool_compaction_summary", "tool_synthetic_images"):
        return True
    if isinstance(prev_msg, ToolMessage):
        content = getattr(msg, "content", None)
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("type") in ("image_url", "image"):
                    return True
                if (
                    isinstance(item, dict)
                    and item.get("type") == "text"
                    and isinstance(item.get("text"), str)
                    and item["text"].startswith("Imágenes adjuntas del resultado de la herramienta")
                ):
                    return True
    return False


def segment_tool_blocks(
    cleaned_history: Sequence[BaseMessage],
) -> Tuple[List[BaseMessage], List[ToolTurnBlock], List[BaseMessage]]:
    """
    Segmenta `cleaned_history` en:
    - `prefix_messages`: historial previo hasta el último `HumanMessage` real del usuario (inclusive).
    - `blocks`: lista de `ToolTurnBlock` dentro del turno activo actual.
    - `trailing_messages`: mensajes sueltos posteriores a los bloques (si existen).
    """
    last_user_idx = -1
    for idx, msg in enumerate(cleaned_history):
        prev_msg = cleaned_history[idx - 1] if idx > 0 else None
        if isinstance(msg, HumanMessage) and not _is_synthetic_tool_human_message(msg, prev_msg):
            last_user_idx = idx

    prefix_messages = list(cleaned_history[: last_user_idx + 1]) if last_user_idx >= 0 else []
    turn_start = last_user_idx + 1

    blocks: List[ToolTurnBlock] = []
    trailing_messages: List[BaseMessage] = []

    i = turn_start
    n = len(cleaned_history)
    while i < n:
        msg = cleaned_history[i]
        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            start_idx = i
            ai_msg = msg
            i += 1

            tool_msgs: List[ToolMessage] = []
            while i < n and isinstance(cleaned_history[i], ToolMessage):
                tool_msgs.append(cleaned_history[i])  # type: ignore[arg-type]
                i += 1

            synth_imgs: List[HumanMessage] = []
            while i < n and _is_synthetic_tool_human_message(
                cleaned_history[i],
                tool_msgs[-1] if tool_msgs else ai_msg,
            ):
                synth_imgs.append(cleaned_history[i])  # type: ignore[arg-type]
                i += 1

            blocks.append(
                ToolTurnBlock(
                    start_idx=start_idx,
                    end_idx=i,
                    ai_message=ai_msg,
                    tool_messages=tool_msgs,
                    synthetic_image_messages=synth_imgs,
                )
            )
        else:
            trailing_messages.append(msg)
            i += 1

    return prefix_messages, blocks, trailing_messages


def _extract_plain_text(content: Any) -> str:
    """Extrae texto legible de un mensaje reemplazando imágenes base64 por una nota breve."""
    if content is None:
        return ""
    if isinstance(content, str):
        if content.startswith("data:image") and "base64" in content:
            return "[Imagen inspeccionada en paso previo]"
        return content
    if isinstance(content, list):
        parts: List[str] = []
        img_count = 0
        for item in content:
            if isinstance(item, str):
                if item.startswith("data:image") and "base64" in item:
                    img_count += 1
                else:
                    parts.append(item)
            elif isinstance(item, dict):
                t = item.get("type")
                if t in ("image_url", "image", "ImageContent"):
                    img_count += 1
                elif t == "text":
                    parts.append(str(item.get("text", "")))
                else:
                    url = item.get("url")
                    if isinstance(url, str) and url.startswith("data:image") and "base64" in url:
                        img_count += 1
                    else:
                        parts.append(str(item))
            else:
                parts.append(str(item))
        if img_count > 0:
            parts.append(f"[Imagen inspeccionada en paso previo x{img_count}]")
        return "\n".join(p for p in parts if p)
    return str(content)


def _extract_citations(text: str) -> List[str]:
    """Extrae etiquetas de cita `[N]` únicas manteniendo el orden de aparición."""
    seen: Set[str] = set()
    ordered: List[str] = []
    for match in _CITATION_REGEX.finditer(text or ""):
        tag = f"[{match.group(1)}]"
        if tag not in seen:
            seen.add(tag)
            ordered.append(tag)
    return ordered


def _tool_name_map(block: ToolTurnBlock) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for tc in getattr(block.ai_message, "tool_calls", None) or []:
        if isinstance(tc, dict) and tc.get("id"):
            mapping[str(tc["id"])] = str(tc.get("name") or "tool")
    return mapping


def _format_blocks_for_llm_prompt(blocks: Sequence[ToolTurnBlock]) -> Tuple[str, List[str]]:
    """Formatea bloques antiguos para el resumidor LLM y devuelve las citas detectadas."""
    lines: List[str] = []
    all_citations: List[str] = []
    seen_cits: Set[str] = set()

    for b_idx, block in enumerate(blocks, start=1):
        name_map = _tool_name_map(block)
        lines.append(f"--- Paso antiguo {b_idx} ---")
        for tm in block.tool_messages:
            tcid = str(getattr(tm, "tool_call_id", ""))
            t_name = name_map.get(tcid) or getattr(tm, "name", None) or "tool"
            txt = _extract_plain_text(tm.content)
            for c in _extract_citations(txt):
                if c not in seen_cits:
                    seen_cits.add(c)
                    all_citations.append(c)
            snippet = txt[:1500] + ("...[truncado]" if len(txt) > 1500 else "")
            lines.append(f"Herramienta `{t_name}`: {snippet}")
        if block.synthetic_image_messages:
            lines.append(
                f"[Imagen inspeccionada en paso previo ({len(block.synthetic_image_messages)} bloque(s) visual(es) omitido(s))]"
            )

    return "\n".join(lines), all_citations


def _build_extractive_summary(
    existing_summary: str,
    new_blocks: Sequence[ToolTurnBlock],
) -> str:
    """Fallback determinista sin LLM: bullets compactos con herramienta, estado, citas y extracto."""
    bullets: List[str] = []
    if existing_summary.strip():
        bullets.append(existing_summary.strip())

    for block in new_blocks:
        name_map = _tool_name_map(block)
        for tm in block.tool_messages:
            tcid = str(getattr(tm, "tool_call_id", ""))
            t_name = name_map.get(tcid) or getattr(tm, "name", None) or "tool"
            txt = _extract_plain_text(tm.content).strip()
            status = "error" if txt.lower().startswith("error") else "ok"
            citations = _extract_citations(txt)
            cit_str = f" | citas: {' '.join(citations)}" if citations else ""
            excerpt = re.sub(r"\s+", " ", txt)[:240]
            bullets.append(f"- [{t_name} | {status}{cit_str}] {excerpt}")
        if block.synthetic_image_messages:
            bullets.append("- [Imagen inspeccionada en paso previo]")

    return "\n".join(bullets)


async def _summarize_blocks_with_llm(
    fast_llm: Any,
    existing_summary: str,
    new_blocks: Sequence[ToolTurnBlock],
    timeout_seconds: float,
) -> str:
    """Actualiza el resumen incremental usando el LLM rápido con timeout estricto."""
    blocks_text, detected_citations = _format_blocks_for_llm_prompt(new_blocks)

    system_prompt = (
        "Eres un compresor de memoria de trabajo para un agente de IA. "
        "Actualiza el resumen acumulado incorporando los nuevos pasos de herramientas. "
        "Reglas estrictas:\n"
        "1. Máximo 450 palabras, formato denso y estructurado.\n"
        "2. Conserva: herramientas ejecutadas y resultado clave, datos numéricos, rutas de archivo, IDs y TODAS las etiquetas de citas exactas como [1], [14].\n"
        "3. Registra errores o caminos ya descartados para evitar bucles repetitivos.\n"
        "4. Indica brevemente el estado actual de la tarea."
    )

    user_prompt_parts = []
    if existing_summary.strip():
        user_prompt_parts.append(f"RESUMEN ACUMULADO PREVIO:\n{existing_summary.strip()}")
    user_prompt_parts.append(f"NUEVOS PASOS A INCORPORAR:\n{blocks_text}")
    user_prompt_parts.append("Devuelve únicamente el resumen actualizado:")

    prompt_messages = [
        SystemMessage(content=system_prompt),
        HumanMessage(content="\n\n".join(user_prompt_parts)),
    ]

    response = await asyncio.wait_for(
        fast_llm.ainvoke(prompt_messages),
        timeout=timeout_seconds,
    )
    summary_text = _extract_plain_text(getattr(response, "content", response)).strip()
    if not summary_text:
        raise ValueError("El LLM rápido devolvió un resumen vacío")

    # Garantizar invariante de citas [N]: si alguna cita se perdió, añadirla explícitamente.
    missing_citations = [c for c in detected_citations if c not in summary_text]
    if missing_citations:
        summary_text += f"\nFuentes citadas preservadas: {' '.join(missing_citations)}"

    return summary_text


async def compact_turn_messages(
    cleaned_history: Sequence[BaseMessage],
    *,
    system_message: Optional[SystemMessage] = None,
    enabled: bool = True,
    keep_recent_tool_turns: int = 5,
    token_threshold: int = 24000,
    summary_timeout: float = 60.0,
    running_summary: str = "",
    compacted_tool_call_ids: Optional[Set[str]] = None,
    fast_llm: Optional[Any] = None,
    fast_llm_getter: Optional[Callable[[], Awaitable[Any]]] = None,
) -> CompactionResult:
    """
    Compacta bloques antiguos de herramientas manteniendo íntegros los últimos `K` bloques.
    No muta `cleaned_history`; devuelve una nueva lista `messages_for_llm`.
    """
    tokens_before = estimate_messages_tokens(cleaned_history, system_message=system_message)

    if not enabled:
        return CompactionResult(
            messages_for_llm=list(cleaned_history),
            compacted_blocks_count=0,
            estimated_tokens_before=tokens_before,
            estimated_tokens_after=tokens_before,
            summary_text=running_summary,
            used_llm_summary=False,
        )

    prefix_messages, blocks, trailing_messages = segment_tool_blocks(cleaned_history)
    k = max(1, int(keep_recent_tool_turns))

    if len(blocks) <= k:
        return CompactionResult(
            messages_for_llm=list(cleaned_history),
            compacted_blocks_count=0,
            estimated_tokens_before=tokens_before,
            estimated_tokens_after=tokens_before,
            summary_text=running_summary,
            used_llm_summary=False,
        )

    old_blocks = blocks[:-k]
    recent_blocks = blocks[-k:]

    tracked_ids: Set[str] = compacted_tool_call_ids if compacted_tool_call_ids is not None else set()

    new_old_blocks: List[ToolTurnBlock] = []
    for block in old_blocks:
        block_ids = block.tool_call_ids
        if not block_ids:
            # Si no tiene IDs explícitos, usar clave posicional estable
            synthetic_key = f"pos:{block.start_idx}:{block.end_idx}"
            if synthetic_key not in tracked_ids:
                new_old_blocks.append(block)
        elif any(tcid not in tracked_ids for tcid in block_ids):
            new_old_blocks.append(block)

    updated_summary = running_summary
    used_llm_summary = False

    if new_old_blocks:
        llm_instance = fast_llm
        if llm_instance is None and fast_llm_getter is not None:
            try:
                llm_instance = await asyncio.wait_for(fast_llm_getter(), timeout=min(5.0, summary_timeout))
            except Exception as llm_get_err:
                logger.warning(f"⚠️ No se pudo obtener fast_llm para compactación: {llm_get_err}")
                llm_instance = None

        if llm_instance is not None:
            try:
                updated_summary = await _summarize_blocks_with_llm(
                    llm_instance,
                    running_summary,
                    new_old_blocks,
                    timeout_seconds=summary_timeout,
                )
                used_llm_summary = True
            except (asyncio.TimeoutError, Exception) as err:
                err_detail = str(err) or type(err).__name__
                logger.warning(
                    f"⚠️ Compactación LLM falló o excedió timeout ({summary_timeout}s): {err_detail}. "
                    "Usando fallback extractivo determinista."
                )
                updated_summary = _build_extractive_summary(running_summary, new_old_blocks)
                used_llm_summary = False
        else:
            updated_summary = _build_extractive_summary(running_summary, new_old_blocks)
            used_llm_summary = False

        for block in new_old_blocks:
            block_ids = block.tool_call_ids
            if block_ids:
                tracked_ids.update(block_ids)
            else:
                tracked_ids.add(f"pos:{block.start_idx}:{block.end_idx}")

    summary_message = HumanMessage(
        content=f"{_SUMMARY_HEADER}\n{updated_summary}",
        additional_kwargs={"role": "tool_compaction_summary"},
    )

    recent_messages: List[BaseMessage] = []
    for block in recent_blocks:
        recent_messages.extend(block.to_messages())

    messages_for_llm: List[BaseMessage] = [
        *prefix_messages,
        summary_message,
        *recent_messages,
        *trailing_messages,
    ]

    tokens_after = estimate_messages_tokens(messages_for_llm, system_message=system_message)

    return CompactionResult(
        messages_for_llm=messages_for_llm,
        compacted_blocks_count=len(old_blocks),
        estimated_tokens_before=tokens_before,
        estimated_tokens_after=tokens_after,
        summary_text=updated_summary,
        used_llm_summary=used_llm_summary,
    )
