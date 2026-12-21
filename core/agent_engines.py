"""
Registro de motores de agente de KognitoAI y adaptador ACPAgentRunner.

Permite seleccionar por turno / conversación entre:
  - `native`: Agente nativo de KognitoAI (`NativeAgentRunner` en `core/agent.py`)
  - `antigravity`: Agente Google Antigravity vía ACP (`agy acp --stdio`)
  - `opencode`: Agente OpenCode vía ACP (`opencode acp`)

`ACPAgentRunner` expone exactamente la misma interfaz (`astream` / `ainvoke`) y
los mismos eventos WebSocket que `NativeAgentRunner`, de modo que `api/chat.py`
funciona sin cambios estructurales (historial, streaming, razonamiento, tools,
cancelación y persistencia ante interrupciones).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import shutil
import uuid
from dataclasses import dataclass
from typing import Any, AsyncIterator, Dict, List, Optional

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableConfig

from core.acp_client import ACPError, acp_pool, resolve_acp_binary

logger = logging.getLogger("kognito_agent_engines")


@dataclass(frozen=True)
class AgentEngineSpec:
    id: str
    name: str
    short_name: str
    description: str
    protocol: str  # "native" | "acp"
    binary: Optional[str] = None
    binary_env_override: Optional[str] = None
    command: Optional[List[str]] = None
    icon: str = "sparkles"


def _build_engine_registry() -> Dict[str, AgentEngineSpec]:
    agy_flags = os.environ.get(
        "KOGNITO_AGY_ACP_ARGS", "--stdio --dangerously-skip-permissions"
    ).split()
    opencode_flags = os.environ.get("KOGNITO_OPENCODE_ACP_ARGS", "").split()

    return {
        "native": AgentEngineSpec(
            id="native",
            name="KognitoAI Nativo",
            short_name="Kognito",
            description="Motor nativo de KognitoAI con herramientas locales, RAG y proveedores LLM.",
            protocol="native",
            icon="sparkles",
        ),
        "antigravity": AgentEngineSpec(
            id="antigravity",
            name="Antigravity (ACP)",
            short_name="Antigravity",
            description="Agente completo Google Antigravity conectado vía JSON-RPC ACP + MCP de KognitoAI.",
            protocol="acp",
            binary="agy",
            binary_env_override="KOGNITO_AGY_BIN",
            command=["agy", "acp", *agy_flags],
            icon="orbit",
        ),
        "opencode": AgentEngineSpec(
            id="opencode",
            name="OpenCode (ACP)",
            short_name="OpenCode",
            description="Agente completo OpenCode conectado vía JSON-RPC ACP + MCP de KognitoAI.",
            protocol="acp",
            binary="opencode",
            binary_env_override="KOGNITO_OPENCODE_BIN",
            command=["opencode", "acp", *opencode_flags],
            icon="terminal",
        ),
    }


AGENT_ENGINES: Dict[str, AgentEngineSpec] = _build_engine_registry()


def get_engine_spec(engine_id: Optional[str]) -> AgentEngineSpec:
    normalized = (engine_id or "native").strip().lower()
    if normalized not in AGENT_ENGINES:
        logger.warning(
            f"Motor de agente desconocido '{engine_id}', usando 'native' por defecto."
        )
        return AGENT_ENGINES["native"]
    return AGENT_ENGINES[normalized]


def _resolve_engine_command(spec: AgentEngineSpec) -> Optional[List[str]]:
    if spec.protocol != "acp" or not spec.command or not spec.binary:
        return None
    resolved = resolve_acp_binary(spec.binary, env_override=spec.binary_env_override)
    if not resolved:
        return None
    return [resolved, *spec.command[1:]]


def list_available_engines() -> List[Dict[str, Any]]:
    result: List[Dict[str, Any]] = []
    for spec in AGENT_ENGINES.values():
        resolved_bin = (
            None
            if spec.protocol == "native"
            else (
                resolve_acp_binary(spec.binary, env_override=spec.binary_env_override)
                if spec.binary
                else None
            )
        )
        available = True if spec.protocol == "native" else bool(resolved_bin)
        result.append(
            {
                "id": spec.id,
                "name": spec.name,
                "short_name": spec.short_name,
                "description": spec.description,
                "protocol": spec.protocol,
                "available": available,
                "icon": spec.icon,
                "binary": resolved_bin or spec.binary,
            }
        )
    return result


async def list_engine_models(
    engine_id: str, force_refresh: bool = False
) -> List[Dict[str, Any]]:
    spec = get_engine_spec(engine_id)
    cmd = _resolve_engine_command(spec)
    if not cmd:
        return []
    return await acp_pool.list_models(
        engine_id=spec.id, command=cmd, force_refresh=force_refresh
    )


def _extract_user_prompt_blocks(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Convierte el último HumanMessage + rag_context/context en bloques ACP."""
    messages = state.get("messages") or []
    last_human: Optional[HumanMessage] = None
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage):
            last_human = msg
            break

    text_parts: List[str] = []
    image_blocks: List[Dict[str, Any]] = []

    # 1. Contexto RAG adjunto por el usuario
    rag_context = state.get("rag_context")
    if isinstance(rag_context, list) and rag_context:
        ctx_lines = ["[CONTEXTO ADJUNTO POR EL USUARIO EN KOGNITOAI]:"]
        for item in rag_context:
            if not isinstance(item, dict):
                continue
            item_type = item.get("type", "item")
            item_name = item.get("name") or item.get("title") or item.get("id") or "sin_nombre"
            item_content = item.get("content")
            if item_content:
                ctx_lines.append(
                    f"- ({item_type}) {item_name}:\n{str(item_content)[:8000]}"
                )
            else:
                ctx_lines.append(
                    f"- ({item_type}) {item_name} (id={item.get('id', '')})"
                )
        text_parts.append("\n".join(ctx_lines))

    # 2. Contexto de vista activa (nota/tabla/documento)
    context_obj = state.get("context")
    if isinstance(context_obj, dict) and context_obj:
        full_text = context_obj.get("full_text")
        if full_text:
            text_parts.append(f"[CONTEXTO ACTIVO]:\n{str(full_text)[:8000]}")

    # 3. Mensaje del usuario (texto + imágenes)
    if last_human is not None:
        content = last_human.content
        if isinstance(content, str):
            if content.strip():
                text_parts.append(content)
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                ptype = part.get("type")
                if ptype == "text" and part.get("text"):
                    text_parts.append(str(part["text"]))
                elif ptype == "image_url":
                    url = (part.get("image_url") or {}).get("url", "")
                    if isinstance(url, str) and url.startswith("data:") and ";base64," in url:
                        header, b64_data = url.split(";base64,", 1)
                        mime_type = header.replace("data:", "").strip() or "image/png"
                        image_blocks.append(
                            {
                                "type": "image",
                                "mimeType": mime_type,
                                "data": b64_data,
                            }
                        )

    final_text = "\n\n".join(p for p in text_parts if p and p.strip()).strip()
    blocks: List[Dict[str, Any]] = []
    if final_text:
        blocks.append({"type": "text", "text": final_text})
    blocks.extend(image_blocks)

    if not blocks:
        blocks.append({"type": "text", "text": "Hola"})
    return blocks


def _build_history_primer(messages: List[Any], max_turns: int = 8) -> Optional[str]:
    """Si la sesión ACP es nueva pero el hilo ya tiene historial previo, inyecta un resumen."""
    # Excluir el último HumanMessage (es el turno actual)
    prior = messages[:-1] if len(messages) > 1 else []
    if not prior:
        return None
    recent = prior[-(max_turns * 2) :]
    lines = [
        "[HISTORIAL PREVIO DE ESTA CONVERSACIÓN EN KOGNITOAI — USA ESTO COMO CONTEXTO]:"
    ]
    for msg in recent:
        role = "Usuario" if isinstance(msg, HumanMessage) else "Asistente"
        raw = getattr(msg, "content", "")
        if isinstance(raw, list):
            txt = " ".join(
                str(p.get("text", ""))
                for p in raw
                if isinstance(p, dict) and p.get("type") == "text"
            )
        else:
            txt = str(raw)
        txt = txt.strip()
        if txt:
            lines.append(f"{role}: {txt[:1200]}")
    if len(lines) <= 1:
        return None
    return "\n".join(lines)


def _extract_last_user_text(messages: List[Any]) -> str:
    """Extrae el texto plano del último HumanMessage para búsqueda semántica y skills."""
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage):
            raw = getattr(msg, "content", "")
            if isinstance(raw, str):
                return raw.strip()
            if isinstance(raw, list):
                parts = [
                    str(p.get("text", ""))
                    for p in raw
                    if isinstance(p, dict) and p.get("type") in ("text", "input_text")
                ]
                return "\n".join(parts).strip()
            return str(raw or "").strip()
    return ""


async def _build_acp_kai_system_prompt(
    state: Dict[str, Any], user_message_text: str
) -> Optional[str]:
    """
    Construye el prompt de sistema completo de KAI (perfil de usuario, workspace,
    memorias relevantes, skills procedimentales e identidad KAI) para inyectarlo
    al iniciar una sesión ACP (Antigravity / OpenCode).
    """
    if os.environ.get("KOGNITO_ACP_INJECT_SYSTEM_PROMPT", "true").lower() in (
        "0",
        "false",
        "no",
    ):
        return None

    try:
        from core.agent import fetch_relevant_procedural_skills
        from core.citation_models import Source, format_context_with_sources
        from core.config import settings
        from core.database import SessionLocal, Workspace
        from core.memory_manager import get_relevant_memories, get_user_profile
        from core.prompt_manager import PromptManager
        from utils.db_session import DBSession
    except Exception as e:
        logger.warning(f"[ACP] No se pudieron importar dependencias del prompt KAI: {e}")
        return None

    account_id = str(state.get("account_id") or "")
    telegram_id = state.get("telegram_id")
    workspace_id = state.get("workspace_id")
    rag_context = state.get("rag_context")

    explicit_doc_ids: List[str] = []
    if isinstance(rag_context, list):
        for item in rag_context:
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type") or "").lower()
            item_topic = str(item.get("topic") or "").lower()
            item_name = str(item.get("name") or "")
            is_onlyoffice = (
                item_type in ("onlyoffice", "onlyoffice_document")
                or item_topic == "onlyoffice"
                or item_name.startswith("[OnlyOffice]")
            )
            if not is_onlyoffice and item_type == "document" and item.get("id"):
                explicit_doc_ids.append(str(item["id"]))

    # 1. Cargar workspace si aplica
    workspace_name: Optional[str] = None
    workspace_prompt: Optional[str] = None
    if workspace_id:
        try:
            async with DBSession(SessionLocal) as db:
                ws = await db.get(Workspace, uuid.UUID(str(workspace_id)))
                if ws:
                    workspace_name = ws.name
                    if ws.system_prompt:
                        workspace_prompt = str(ws.system_prompt)
        except Exception as e:
            logger.warning(f"[ACP] Error cargando workspace {workspace_id}: {e}")

    # 2. Cargar perfil, skills y memorias relevantes en paralelo
    async def _noop():
        return None

    profile_task = get_user_profile(account_id) if account_id else _noop()
    skills_task = (
        fetch_relevant_procedural_skills(
            user_message_text, account_id=account_id, workspace_name=workspace_name
        )
        if user_message_text
        else _noop()
    )
    rag_task = (
        get_relevant_memories(
            account_id=account_id,
            query=user_message_text,
            workspace_id=workspace_id,
            explicit_document_ids=explicit_doc_ids or None,
            k=8,
        )
        if account_id and (explicit_doc_ids or len(user_message_text.strip()) > 10)
        else _noop()
    )

    user_profile, relevant_skills, rag_output = await asyncio.gather(
        profile_task, skills_task, rag_task, return_exceptions=True
    )

    if isinstance(user_profile, Exception):
        logger.warning(f"[ACP] Error cargando perfil de usuario: {user_profile}")
        user_profile = None
    if isinstance(relevant_skills, Exception) or not relevant_skills:
        relevant_skills = []
    if isinstance(rag_output, Exception):
        logger.warning(f"[ACP] Error cargando memorias relevantes: {rag_output}")
        rag_output = None

    relevant_memories_text = ""
    if rag_output and hasattr(rag_output, "sources") and rag_output.sources:
        parsed_sources: List[Source] = []
        for s in rag_output.sources:
            try:
                if isinstance(s, Source):
                    parsed_sources.append(s)
                elif hasattr(s, "model_dump"):
                    parsed_sources.append(Source(**s.model_dump()))
                elif hasattr(s, "dict"):
                    parsed_sources.append(Source(**s.dict()))
                elif isinstance(s, dict):
                    parsed_sources.append(Source(**s))
            except Exception:
                continue
        if parsed_sources:
            relevant_memories_text = format_context_with_sources(parsed_sources)

    custom_prompt = (
        str(user_profile.system_prompt)
        if user_profile and getattr(user_profile, "system_prompt", None)
        else None
    )

    prompt_manager = PromptManager(
        settings={"default_system_prompt": settings.default_system_prompt}
    )
    # Nota: rag_context y context activo ya se inyectan por turno en _extract_user_prompt_blocks,
    # así que aquí se omiten para evitar duplicar contenido extenso en el primer turno.
    system_prompt_content = prompt_manager.build_system_prompt(
        user_profile=user_profile,
        relevant_memories=relevant_memories_text
        or "No se encontraron memorias específicas.",
        summary_string="",
        custom_prompt_from_profile=custom_prompt,
        workspace_prompt=workspace_prompt,
        tools=[],
        account_id=account_id,
        telegram_id=telegram_id,
        user_message=user_message_text,
        has_explicit_rag_context=False,
        explicit_rag_context_items=None,
        context=None,
        relevant_skills=relevant_skills,
    )

    return (
        "[INSTRUCCIONES DE SISTEMA DE KAI (KOGNITOAI) — ADOPTA ESTA IDENTIDAD, "
        "CONTEXTO Y REGLAS DURANTE TODA LA SESIÓN]\n"
        "Nota de integración ACP: Estás operando como KAI dentro de KognitoAI mediante ACP.\n\n"
        "PRIORIDAD OBLIGATORIA DE HERRAMIENTAS (KOGNITOAI MCP):\n"
        "- Para consultar o modificar notas, documentos RAG, documentos OnlyOffice, memoria, "
        "grafos de conocimiento, agenda, análisis, búsqueda web, investigación profunda, "
        "fuentes académicas o cualquier dato del usuario, USA SIEMPRE PRIMERO las herramientas "
        "del servidor MCP `kognitoai`.\n"
        "- NO uses tus herramientas nativas equivalentes (búsqueda web propia, lectura de archivos "
        "locales, navegación propia, etc.) cuando exista una herramienta de KognitoAI capaz de "
        "resolverlo. Usa herramientas nativas solo si la herramienta de KognitoAI falla o no cubre "
        "la necesidad.\n"
        "- Las herramientas de KognitoAI devuelven contexto con etiquetas de fuente como "
        "`Contexto [N] (...)`. Cuando uses información de ese contexto, DEBES citarla al final de "
        "la oración o párrafo con el formato exacto [N] (ejemplo: \"... según el documento [2].\").\n"
        "- Si combinas varias fuentes, cita cada una por separado: [1] [2] [3].\n"
        "- NO inventes números de cita ni cites fuentes que no aparezcan en el contexto recibido.\n"
        "- Si una respuesta se basa en resultados de herramientas MCP de KognitoAI, la cita es obligatoria.\n\n"
        f"{system_prompt_content}\n"
        "[FIN DE INSTRUCCIONES DE SISTEMA DE KAI]"
    )


class ACPAgentRunner:
    """Runner compatible con `NativeAgentRunner` respaldado por un agente ACP."""

    def __init__(self, engine_id: str, model_id: Optional[str] = None):
        self.spec = get_engine_spec(engine_id)
        if self.spec.protocol != "acp" or not self.spec.command:
            raise ValueError(f"El motor '{engine_id}' no es un motor ACP válido.")
        self.model_id = model_id

    async def ainvoke(
        self, state: Dict[str, Any], config: Optional[RunnableConfig] = None
    ) -> Dict[str, Any]:
        final_state: Dict[str, Any] = {}
        async for chunk in self.astream(state, config=config):
            if "generateResponse" in chunk:
                final_state = chunk["generateResponse"]
        return final_state

    async def astream(
        self, state: Dict[str, Any], config: Optional[RunnableConfig] = None
    ) -> AsyncIterator[Dict[str, Any]]:
        from core.websocket_manager import (
            send_personal_message,
            track_partial_chunk,
        )

        account_id = str(state.get("account_id") or "")
        thread_id = str(state.get("thread_id") or "default")
        task_id = state.get("task_id")
        telegram_id = state.get("telegram_id")
        workspace_id = state.get("workspace_id")
        messages = list(state.get("messages") or [])

        target_account_id = "telegram_bot_service" if telegram_id else account_id
        conn_type = "chat" if telegram_id else None

        def notify_ws_async(payload: Dict[str, Any]) -> None:
            if not target_account_id:
                return
            asyncio.create_task(
                send_personal_message(
                    target_account_id, payload, connection_type=conn_type
                )
            )

        prompt_blocks = _extract_user_prompt_blocks(state)
        # Recordatorio por turno: refuerza prioridad de herramientas MCP KognitoAI y citación.
        reminder = (
            "[RECORDATORIO KOGNITOAI MCP] Prioriza SIEMPRE las herramientas del servidor MCP "
            "`kognitoai` sobre herramientas nativas equivalentes (búsqueda web, lectura de archivos, etc.). "
            "Si usas resultados de herramientas de KognitoAI, cita con el formato [N] indicado en su contexto."
        )
        if prompt_blocks and prompt_blocks[0].get("type") == "text":
            prompt_blocks[0]["text"] = reminder + "\n\n" + (prompt_blocks[0].get("text") or "")
        else:
            prompt_blocks.insert(0, {"type": "text", "text": reminder})

        # Preparar store de fuentes: mantener catálogo acumulado y marcar inicio del turno.
        previous_turn_sources: List[Dict[str, Any]] = []
        try:
            from core.acp_source_store import reset_turn_sources, get_previous_turn_sources, get_cumulative_sources, seed_sources_if_empty

            # Sembrar desde historial si el store está vacío (primera ejecución/migración).
            if thread_id and not get_cumulative_sources(thread_id):
                _hist_sources = []
                for _msg in messages:
                    if not isinstance(_msg, AIMessage):
                        continue
                    _prev = (getattr(_msg, "additional_kwargs", {}) or {}).get("sources") or []
                    if isinstance(_prev, list):
                        _hist_sources.extend([s for s in _prev if isinstance(s, dict)])
                if _hist_sources:
                    seed_sources_if_empty(thread_id, _hist_sources)

            reset_turn_sources(thread_id, task_id=str(task_id) if task_id else None)
            previous_turn_sources = get_previous_turn_sources(thread_id)
        except Exception as _src_reset_err:
            logger.debug(f"[ACP] No se pudo preparar store de fuentes: {_src_reset_err}")

        # Catálogo compacto de fuentes anteriores para que el LLM pueda citarlas por ID global.
        if previous_turn_sources:
            _prev_lines = [
                "[FUENTES DE TURNOS ANTERIORES — CITABLES POR ID GLOBAL]",
                "Puedes citar estas fuentes si son relevantes. No inventes IDs nuevos.",
            ]
            for _ps in previous_turn_sources[-40:]:
                if not isinstance(_ps, dict):
                    continue
                _pid = _ps.get("id", "")
                _st = _ps.get("type", "fuente")
                _title = str(_ps.get("title") or "Fuente")[:140]
                _url = str(_ps.get("url") or "")[:180]
                _prev_lines.append(f"[{_pid}] ({_st}) {_title}" + (f" — {_url}" if _url else ""))
            _prev_lines.append("Las fuentes nuevas de este turno tendrán IDs nuevos y vendrán en el contexto de herramientas MCP.")
            _prev_catalog = "\n".join(_prev_lines)
            if prompt_blocks and prompt_blocks[0].get("type") == "text":
                prompt_blocks[0]["text"] = _prev_catalog + "\n\n" + (prompt_blocks[0].get("text") or "")
            else:
                prompt_blocks.insert(0, {"type": "text", "text": _prev_catalog})

        thread_lock = acp_pool.get_thread_lock(self.spec.id, thread_id)

        full_text = ""
        full_reasoning = ""
        tool_traces: List[Dict[str, Any]] = []
        acp_session_id = ""
        usage_info: Optional[Dict[str, Any]] = None

        async with thread_lock:
            resolved_cmd = _resolve_engine_command(self.spec)
            if not resolved_cmd:
                raise ACPError(
                    f"El ejecutable '{self.spec.binary}' para '{self.spec.name}' no se encontró."
                )
            client, acp_session_id, is_new_session = await acp_pool.ensure_session(
                engine_id=self.spec.id,
                command=resolved_cmd,
                thread_id=thread_id,
                account_id=account_id,
                workspace_id=workspace_id,
                extra_env={"KOGNITO_THREAD_ID": thread_id} if thread_id else None,
            )

            # Si el usuario eligió un modelo específico dentro del motor ACP, aplicarlo
            if self.model_id:
                await client.set_model(acp_session_id, self.model_id)

            # Si es sesión nueva, inyectar el prompt de sistema de KAI y (si aplica) historial previo
            if is_new_session:
                prefix_parts: List[str] = []

                user_message_text = _extract_last_user_text(messages)
                kai_system_prompt = await _build_acp_kai_system_prompt(
                    state, user_message_text
                )
                if kai_system_prompt:
                    prefix_parts.append(kai_system_prompt)
                    logger.info(
                        f"[ACP:{self.spec.id}] Prompt de sistema KAI inyectado "
                        f"({len(kai_system_prompt)} chars) en sesión nueva {acp_session_id}"
                    )

                primer = _build_history_primer(messages)
                if primer:
                    prefix_parts.append(primer)

                if prefix_parts:
                    prefix_block = "\n\n".join(prefix_parts)
                    if prompt_blocks and prompt_blocks[0].get("type") == "text":
                        prompt_blocks[0]["text"] = (
                            f"{prefix_block}\n\n[MENSAJE ACTUAL DEL USUARIO]:\n"
                            f"{prompt_blocks[0]['text']}"
                        )
                    else:
                        prompt_blocks.insert(
                            0,
                            {
                                "type": "text",
                                "text": f"{prefix_block}\n\n[MENSAJE ACTUAL DEL USUARIO]:",
                            },
                        )

            logger.info(
                f"[ACP:{self.spec.id}] Ejecutando turno thread={thread_id} "
                f"acp_session={acp_session_id} model={self.model_id or 'default'}"
            )

            async for event in client.prompt_stream(acp_session_id, prompt_blocks):
                if event.kind == "thought_delta" and event.text:
                    full_reasoning += event.text
                    track_partial_chunk(
                        str(task_id) if task_id else None,
                        reasoning_delta=event.text,
                    )
                    notify_ws_async(
                        {
                            "type": "reasoning_chunk",
                            "thread_id": thread_id,
                            "taskId": task_id,
                            "chunk": event.text,
                            "full_reasoning": full_reasoning,
                        }
                    )

                elif event.kind == "text_delta" and event.text:
                    full_text += event.text
                    track_partial_chunk(
                        str(task_id) if task_id else None,
                        text_delta=event.text,
                    )
                    notify_ws_async(
                        {
                            "type": "stream_chunk",
                            "thread_id": thread_id,
                            "taskId": task_id,
                            "chunk": event.text,
                            "full_text": full_text,
                        }
                    )

                elif event.kind == "tool_start":
                    tname = event.tool_name or "acp_tool"
                    track_partial_chunk(
                        str(task_id) if task_id else None,
                        tool_trace=f"{tname} (start)",
                    )
                    notify_ws_async(
                        {
                            "type": "tool_start",
                            "taskId": task_id,
                            "tool_name": tname,
                            "thread_id": thread_id,
                        }
                    )

                elif event.kind == "tool_end":
                    tname = event.tool_name or "acp_tool"
                    tstatus = event.tool_status or "success"
                    tresult = event.tool_result or ""
                    tool_traces.append(
                        {
                            "tool_name": tname,
                            "status": tstatus,
                            "result": tresult[:1000],
                        }
                    )
                    notify_ws_async(
                        {
                            "type": "tool_end",
                            "taskId": task_id,
                            "tool_name": tname,
                            "thread_id": thread_id,
                            "status": tstatus,
                            "result": tresult[:2000],
                            "error": tstatus == "error",
                        }
                    )

                elif event.kind == "usage" and event.usage:
                    usage_info = event.usage

                elif event.kind == "done":
                    if event.usage:
                        usage_info = event.usage

        # Cargar fuentes citadas en este turno (pueden venir de turnos anteriores).
        turn_sources: List[Dict[str, Any]] = []
        referenced_sources: List[Dict[str, Any]] = []
        try:
            import re as _re
            from core.acp_source_store import get_cumulative_sources

            all_known = get_cumulative_sources(thread_id)
            cited_nums = set(_re.findall(r"\[(\d+)\]", full_text or ""))
            if cited_nums:
                cited_sources = [
                    s for s in all_known
                    if isinstance(s, dict) and str(s.get("id")) in cited_nums
                ]
            else:
                cited_sources = []
            turn_sources = cited_sources
            referenced_sources = cited_sources
        except Exception as _src_load_err:
            logger.debug(f"[ACP] No se pudieron cargar fuentes del turno: {_src_load_err}")

        additional_kwargs: Dict[str, Any] = {
            "agent_engine": self.spec.id,
            "acp_session_id": acp_session_id,
        }
        if self.model_id:
            additional_kwargs["agent_engine_model"] = self.model_id
            additional_kwargs["model_name"] = self.model_id
        elif self.spec.short_name:
            additional_kwargs["model_name"] = self.model_id or self.spec.short_name
        if full_reasoning:
            additional_kwargs["reasoning"] = full_reasoning
        if tool_traces:
            additional_kwargs["acp_tool_traces"] = tool_traces
        if usage_info:
            additional_kwargs["usage"] = usage_info
        if turn_sources:
            additional_kwargs["sources"] = turn_sources
        if referenced_sources:
            additional_kwargs["referenced_sources"] = referenced_sources

        final_ai_msg = AIMessage(
            content=full_text or "(Sin respuesta textual del agente ACP)",
            additional_kwargs=additional_kwargs,
        )

        yield {
            "generateResponse": {
                "messages": messages + [final_ai_msg],
                "sources": turn_sources,
                "referenced_sources": referenced_sources,
            }
        }


def get_agent_runner(
    engine: Optional[str] = None,
    model: Optional[str] = None,
) -> Any:
    """Factory unificada: devuelve NativeAgentRunner o ACPAgentRunner según `engine`.

    Si el motor ACP solicitado no está disponible en el servidor (ej. falta el binario
    'agy' o 'opencode' o viene un valor obsoleto en localStorage), cae automáticamente
    al motor nativo de KognitoAI para usar el modelo LLM configurado (usuario o global).
    """
    spec = get_engine_spec(engine)
    if spec.protocol == "native":
        from core.agent import get_langgraph_agent

        return get_langgraph_agent()

    if not _resolve_engine_command(spec):
        logger.warning(
            f"Motor ACP '{spec.id}' ('{spec.name}') solicitado pero el ejecutable "
            f"'{spec.binary}' no está disponible. Usando motor nativo ('native') "
            f"con el modelo LLM configurado."
        )
        from core.agent import get_langgraph_agent

        return get_langgraph_agent()

    return ACPAgentRunner(engine_id=spec.id, model_id=model)


async def shutdown_acp_pool() -> None:
    """Cierra limpiamente todos los procesos ACP al detener el servidor."""
    await acp_pool.shutdown()
