"""
Heartbeat Autónomo de Empresa para KogniBoard.

Ejecuta periódicamente (o bajo demanda) las tareas pendientes de cada empresa
registradas en TasksManager de KognitoAI:
  1. Asigna cada tarea al agente cuyo rol/nombre coincide con el tag [Rol].
  2. El agente produce el entregable completo (usando Antigravity ACP o LLM nativo).
  3. Guarda automáticamente el entregable como .docx en OnlyOffice
     (KogniBoard / <Empresa> / Entregables).
  4. Marca la tarea como 'Completado' y guarda un reporte ejecutivo en NotesManager.
"""

import asyncio
import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from langchain_core.messages import HumanMessage, SystemMessage
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from core.database import SessionLocal, Task
from core.notes_manager import NotesManager

from . import memory_bridge
from .cloud_docs import save_markdown_as_onlyoffice_doc
from .models import (
    BoardroomAgent,
    BoardroomChatThread,
    BoardroomCompany,
    BoardroomHeartbeatConfig,
    BoardroomHeartbeatRun,
)
from .orchestrator import (
    ACTA_TOOLS_PROMPT,
    _invoke_acp_engine,
    _invoke_llm_with_fallback,
    _invoke_llm_with_tools,
    _resolve_llm,
    _should_use_acp,
    _tag_tools_enabled,
    execute_acta_tool_calls,
    extract_acta_tool_calls,
    extract_agent_messages,
    format_agent_exchange_transcript,
    load_company_meeting_memory,
    send_agent_to_agent_message,
    strip_acta_tool_tags,
    strip_agent_message_tags,
)

logger = logging.getLogger("kogniboard.heartbeat")


def _env_int(name: str, default: int) -> int:
    """Lee un entero de entorno sin romper si el valor es inválido."""
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        logger.warning(f"[KogniBoard Heartbeat] Valor inválido para {name}={raw!r}; usando {default}.")
        return default


# 0 = sin límite. Se puede ajustar por entorno si se quiere volver a acotar.
# Rondas de coordinación del agente principal antes de cerrar el entregable.
HEARTBEAT_MAX_COLLAB_ROUNDS = _env_int("KOGNIBOARD_HEARTBEAT_MAX_COLLAB_ROUNDS", 0)
# Turnos del diálogo 1 a 1 entre dos agentes durante Heartbeat.
HEARTBEAT_MAX_DIALOGUE_TURNS = _env_int("KOGNIBOARD_HEARTBEAT_MAX_DIALOGUE_TURNS", 0)

# Evitar ejecuciones solapadas para la misma empresa
_running_companies: set[str] = set()
_schedules_initialized = False


def match_agent_for_task(
    task_description: str,
    agents: List[BoardroomAgent],
) -> Optional[BoardroomAgent]:
    """Determina qué agente de la empresa debe ejecutar una tarea según [Rol] o nombre."""
    active_agents = [a for a in (agents or []) if a.is_active]
    if not active_agents:
        return None

    desc = (task_description or "").strip()
    lowered = desc.lower()

    # 1. Buscar tags entre corchetes después de [Empresa], ej. "[MiEmpresa] [CTO] Diseñar API"
    bracket_tags = [t.strip().lower() for t in re.findall(r"\[([^\]]+)\]", desc)]
    # Si el primer tag coincide con el nombre de la empresa, inspeccionar los siguientes; si no, inspeccionar todos
    role_tags = bracket_tags[1:] if len(bracket_tags) > 1 else bracket_tags

    for tag in bracket_tags:
        for a in active_agents:
            first_name = a.name.strip().split()[0].lower()
            if (
                tag == a.name.lower()
                or (len(first_name) >= 3 and re.search(rf"\b{re.escape(first_name)}\b", tag))
                or tag in a.role_title.lower()
                or a.role_title.lower() in tag
            ):
                return a
        for a in active_agents:
            dept = (a.department or "").lower()
            if dept and (tag in dept or dept in tag):
                return a

    # 2. Buscar mención directa de nombre o rol en toda la descripción
    for a in active_agents:
        first_name = a.name.strip().split()[0].lower()
        if len(first_name) >= 3 and re.search(rf"\b{re.escape(first_name)}\b", lowered):
            return a
    for a in active_agents:
        for word in re.findall(r"[a-záéíóúñ]{3,}", (a.role_title or "").lower()):
            if word in ("jefe", "director", "líder", "lider", "general", "area", "área"):
                continue
            if re.search(rf"\b{re.escape(word)}\b", lowered):
                return a

    # 3. Fallback: moderador o primer agente activo
    return next((a for a in active_agents if a.is_moderator), active_agents[0])


async def get_or_create_heartbeat_config(
    db: AsyncSession,
    company: BoardroomCompany,
    account_id: str,
) -> BoardroomHeartbeatConfig:
    stmt = select(BoardroomHeartbeatConfig).where(
        BoardroomHeartbeatConfig.company_id == company.id
    )
    res = await db.execute(stmt)
    cfg = res.scalar_one_or_none()
    if cfg:
        return cfg

    cfg = BoardroomHeartbeatConfig(
        company_id=company.id,
        account_id=uuid.UUID(account_id),
        enabled=False,
        interval_hours=6,
        max_tasks_per_run=3,
        auto_save_onlyoffice=True,
        auto_complete_tasks=True,
    )
    db.add(cfg)
    await db.commit()
    await db.refresh(cfg)
    return cfg


async def list_company_pending_tasks(
    db: AsyncSession,
    account_id: str,
    company: BoardroomCompany,
    limit: int = 30,
) -> List[Dict[str, Any]]:
    """Lista las tareas pendientes en KognitoAI pertenecientes a esta empresa (por prefijo o workspace)."""
    account_uuid = uuid.UUID(account_id)
    prefix = f"[{company.name}]"
    filters = [Task.description.ilike(f"{prefix}%")]
    if company.workspace_id:
        filters.append(Task.workspace_id == company.workspace_id)

    stmt = (
        select(Task)
        .where(
            Task.account_id == account_uuid,
            Task.is_completed == False,  # noqa: E712
            or_(*filters),
        )
        .order_by(Task.created_at.desc())
        .limit(limit)
    )
    res = await db.execute(stmt)
    tasks = list(res.scalars().all())
    agents = list(company.agents or [])

    items: List[Dict[str, Any]] = []
    for t in tasks:
        matched = match_agent_for_task(t.description, agents)
        clean_desc = re.sub(r"^(\[[^\]]+\]\s*)+", "", (t.description or "")).strip()
        items.append(
            {
                "id": str(t.id),
                "description": t.description,
                "clean_description": clean_desc or t.description,
                "status": t.status,
                "due_date": t.due_date.strftime("%Y-%m-%d") if t.due_date else None,
                "created_at": t.created_at.isoformat() if t.created_at else None,
                "assigned_agent_id": str(matched.id) if matched else None,
                "assigned_agent_name": matched.name if matched else None,
                "assigned_agent_role": matched.role_title if matched else None,
                "assigned_agent_emoji": matched.avatar_emoji if matched else "🤖",
            }
        )
    return items


def _detect_relevant_colleagues(
    task_description: str,
    lead_agent: BoardroomAgent,
    agents: List[BoardroomAgent],
) -> List[BoardroomAgent]:
    """Detecta otros colegas mencionados en la descripción de la tarea para sugerir coordinación."""
    desc_low = (task_description or "").lower()
    if not desc_low:
        return []
    relevant: List[BoardroomAgent] = []
    for a in (agents or []):
        if not a.is_active or a.id == lead_agent.id:
            continue
        first_name = a.name.strip().split()[0].lower() if a.name.strip() else ""
        matched = False
        if a.name.lower() in desc_low or (len(first_name) >= 3 and re.search(rf"\b{re.escape(first_name)}\b", desc_low)):
            matched = True
        else:
            for word in re.findall(r"[a-záéíóúñ]{3,}", (a.role_title or "").lower()):
                if word in ("jefe", "director", "líder", "lider", "general", "area", "área"):
                    continue
                if re.search(rf"\b{re.escape(word)}\b", desc_low):
                    matched = True
                    break
        if matched:
            relevant.append(a)
    return relevant[:3]


async def _invoke_agent_text(
    *,
    account_id: str,
    company: BoardroomCompany,
    agent: BoardroomAgent,
    acp_engine_id: Optional[str],
    llm: Any,
    thread_id: str,
    system_content: str,
    user_prompt: str,
    engine_model: Optional[str] = None,
) -> str:
    if acp_engine_id:
        raw = await _invoke_acp_engine(
            engine_id=acp_engine_id,
            thread_id=thread_id,
            account_id=account_id,
            system_content=system_content,
            user_text=user_prompt,
            workspace_id=str(company.workspace_id) if company.workspace_id else None,
            engine_model=engine_model,
        )
    else:
        res = await _invoke_llm_with_tools(
            account_id,
            llm,
            [SystemMessage(content=system_content), HumanMessage(content=user_prompt)],
            workspace_id=str(company.workspace_id) if company.workspace_id else None,
            company_id=str(company.id),
        )
        raw = res.content if hasattr(res, "content") else str(res)
        if isinstance(raw, list):
            raw = "\n".join(
                p.get("text", "") if isinstance(p, dict) else str(p) for p in raw
            )
    return (raw or "").strip()


async def _remember_heartbeat_run(
    *,
    account_id: str,
    company: BoardroomCompany,
    run: BoardroomHeartbeatRun,
    trigger: str,
    extra_metadata: Optional[Dict[str, Any]] = None,
) -> int:
    """Reenvía una ejecución completada a memoria workspace, si está habilitado."""
    if not memory_bridge.memory_enabled(company):
        return 0

    try:
        content = (run.summary_markdown or "").strip()
        if run.results_json:
            try:
                results_json = json.dumps(run.results_json, ensure_ascii=False, default=str, indent=2)
            except Exception:
                results_json = str(run.results_json)
            if results_json.strip() and results_json.strip() != "[]":
                content = f"{content}\n\nRESULTADOS ESTRUCTURADOS:\n{results_json}".strip()
        if not content:
            return 0

        participants = [
            f"{a.name} ({a.role_title})"
            for a in (company.agents or [])
            if getattr(a, "is_active", False) and a.name
        ]
        metadata: Dict[str, Any] = {
            "trigger": trigger,
            "status": run.status,
            "tasks_processed": run.tasks_processed,
            "docs_created": run.docs_created,
        }
        metadata.update(extra_metadata or {})

        return await memory_bridge.ingest_event(
            account_id=account_id,
            company=company,
            source_type="heartbeat",
            source_id=run.id,
            source_title=f"Heartbeat KogniBoard: {company.name}",
            content=content,
            participants=participants,
            occurred_at=run.finished_at,
            extra_metadata=metadata,
        )
    except Exception as exc:
        logger.warning("[KogniBoard Memory] Heartbeat no reenviado a memoria workspace: %s", exc)
        return 0


async def _execute_single_task_with_agent(
    db: AsyncSession,
    account_id: str,
    company: BoardroomCompany,
    agent: BoardroomAgent,
    task_description: str,
    meeting_memory: str = "",
    engine: Optional[str] = None,
    engine_model: Optional[str] = None,
) -> Tuple[str, str, List[Dict[str, Any]]]:
    """Ejecuta una tarea con el agente asignado permitiendo coordinación 1 a 1 con colegas."""
    llm = None
    acp_engine_id = _should_use_acp(engine)
    if not acp_engine_id:
        llm = await _resolve_llm(account_id)
        acp_engine_id = _should_use_acp(engine, llm=llm)
    use_tag_tools = _tag_tools_enabled(acp_engine_id)

    active_agents = [a for a in (company.agents or []) if a.is_active]
    active_colleagues = [a for a in active_agents if a.id != agent.id]
    colleagues = ", ".join(
        f"{a.name} ({a.role_title}, {a.department or 'General'})"
        for a in active_colleagues
    )
    relevant_colleagues = _detect_relevant_colleagues(task_description, agent, active_agents)
    relevant_hint = (
        f"\n- Colegas relacionados con esta tarea: {', '.join(f'{c.name} ({c.role_title})' for c in relevant_colleagues)}. "
        "Te recomendamos coordinar con ellos mediante [[MENSAJE_AGENTE: ...]] antes de cerrar el entregable."
        if relevant_colleagues
        else ""
    )

    memory_block = (
        f"\nMEMORIA DE REUNIONES PREVIAS DEL EQUIPO:\n{meeting_memory}\n"
        if meeting_memory
        else ""
    )

    collab_block = (
        "\n\nCOORDINACIÓN ENTRE AGENTES POR CHAT 1 A 1 (TRABAJO EN CONJUNTO):\n"
        f"- Colegas disponibles para coordinar: {colleagues}.\n"
        "- Si la tarea se beneficia del aporte, validación, datos, diseño técnico, copy o criterio de uno o más colegas, "
        "envíales un mensaje 1 a 1 usando una línea por cada colega con la etiqueta exacta:\n"
        "  [[MENSAJE_AGENTE: NombreDelColega | Tu consulta, solicitud de aporte o propuesta de coordinación]]\n"
        "- Cuando emitas [[MENSAJE_AGENTE: ...]], el sistema entregará tu mensaje en un chat 1 a 1 con ese colega, "
        "recogerá su respuesta real y te la devolverá inmediatamente para que redactes el entregable final integrado.\n"
        "- Si puedes completar la tarea de forma autónoma sin requerir aportes de otros roles, redacta directamente el entregable final."
        f"{relevant_hint}"
        if active_colleagues
        else ""
    )

    base_system_content = (
        f"{agent.system_prompt}\n\n"
        f"TU ROL: {agent.name} — {agent.role_title} ({agent.department or 'General'})\n"
        f"EQUIPO: {company.name}\n"
        f"MISIÓN: {company.mission or 'No especificada'}\n"
        f"CONTEXTO OPERATIVO: {company.context_summary or 'Sin notas adicionales'}\n"
        f"INTEGRANTES: {colleagues or 'Solo tú'}\n"
        f"{memory_block}\n"
        "MODO HEARTBEAT AUTÓNOMO DE EQUIPO:\n"
        "- Estás ejecutando de forma autónoma una tarea pendiente acordada en reunión.\n"
        "- Entrega un documento profesional, concreto y accionable en español con formato Markdown limpio.\n"
        "- Comienza con un título claro en nivel 1 (`# Título del entregable`).\n"
        "- Incluye secciones bien estructuradas (Objetivo, Desarrollo/Propuesta, Recomendaciones, Próximos pasos o Tabla si aplica).\n"
        "- No pidas confirmación ni digas 'cuando quieras lo hago': entrega el trabajo ya redactado y listo para revisión en OnlyOffice."
    )

    clean_task = re.sub(r"^(\[[^\]]+\]\s*)+", "", task_description).strip()
    hb_acp_thread = f"kogniboard-hb-{company.id}-{agent.id}-{uuid.uuid4().hex[:8]}"
    collaborations: List[Dict[str, Any]] = []
    hb_chat_thread: Optional[BoardroomChatThread] = None

    # Por defecto sin límite de rondas (0 = ilimitado). Configurable por entorno.
    max_collab_rounds = HEARTBEAT_MAX_COLLAB_ROUNDS
    current_prompt = (
        f"TAREA ASIGNADA:\n{task_description}\n\n"
        "Evalúa si necesitas coordinar con algún colega mediante [[MENSAJE_AGENTE: Colega | Mensaje]] o desarrolla ahora el entregable completo."
    )
    raw = ""

    round_idx = 0
    while True:
        allow_more_collab = max_collab_rounds <= 0 or round_idx < max_collab_rounds
        sys_prompt = (
            base_system_content
            + (collab_block if (allow_more_collab and active_colleagues) else "")
            + (ACTA_TOOLS_PROMPT if (allow_more_collab and use_tag_tools) else "")
        )

        raw = await _invoke_agent_text(
            account_id=account_id,
            company=company,
            agent=agent,
            acp_engine_id=acp_engine_id,
            llm=llm,
            thread_id=hb_acp_thread,
            system_content=sys_prompt,
            user_prompt=current_prompt,
            engine_model=engine_model,
        )

        if not allow_more_collab:
            break

        acta_calls = extract_acta_tool_calls(raw, max_calls=3) if use_tag_tools else []
        outbound = extract_agent_messages(raw, agent, active_agents, max_messages=3) if active_colleagues else []
        if not outbound and not acta_calls:
            # El agente decidió cerrar: su respuesta ya es el entregable final.
            break

        extra_context_blocks: List[str] = []
        if acta_calls:
            _, acta_md = await execute_acta_tool_calls(db, company.id, account_id, acta_calls)
            if acta_md:
                extra_context_blocks.append(f"RESULTADOS DE CONSULTA EN ACTAS DEL EQUIPO:\n\n{acta_md}")

        if outbound and hb_chat_thread is None:
            hb_chat_thread = BoardroomChatThread(
                company_id=company.id,
                agent_id=agent.id,
                account_id=company.account_id,
                title=f"🤝 Heartbeat: {(clean_task or task_description)[:42]}"[:200],
                invited_agent_ids=[],
            )
            db.add(hb_chat_thread)
            await db.flush()

        round_replies: List[str] = []
        for item in outbound:
            target_col = item["target_agent"]
            try:
                logger.info(
                    f"[KogniBoard Heartbeat:{company.name}] {agent.name} -> {target_col.name} (1 a 1)"
                )
                c_res = await send_agent_to_agent_message(
                    db=db,
                    account_id=account_id,
                    company=company,
                    sender_agent=agent,
                    recipient_agent=target_col,
                    message_text=item["message"],
                    max_turns=HEARTBEAT_MAX_DIALOGUE_TURNS,
                    thread=hb_chat_thread,
                    context_label="heartbeat",
                    meeting_memory=meeting_memory,
                    engine=engine,
                    engine_model=engine_model,
                )
                collaborations.append(c_res)
                round_replies.append(
                    f"### Coordinación con {c_res['to_agent_name']} ({c_res['to_agent_role']})\n"
                    f"{format_agent_exchange_transcript(c_res)}"
                )
            except Exception as col_exc:
                logger.warning(
                    f"[KogniBoard Heartbeat:{company.name}] Falló mensaje a {target_col.name}: {col_exc}"
                )

        if round_replies:
            extra_context_blocks.append(
                "RESPUESTAS DE TUS COLEGAS POR CHAT 1 A 1:\n\n" + "\n\n".join(round_replies)
            )

        if not extra_context_blocks:
            break

        is_last_round = max_collab_rounds > 0 and round_idx + 1 >= max_collab_rounds
        closing_instruction = (
            "Ahora integra toda esta información y redacta el ENTREGABLE FINAL COMPLETO en Markdown "
            "(comenzando con `# Título del entregable`). NO emitas más etiquetas [[MENSAJE_AGENTE]], [[LISTAR_ACTAS]], [[BUSCAR_ACTAS]] ni [[VER_ACTA]]."
            if is_last_round
            else (
                "Integra esta información. Si ya tienes todo lo necesario, redacta el ENTREGABLE FINAL COMPLETO "
                "en Markdown (comenzando con `# Título del entregable`). Si aún necesitas coordinar con algún colega, "
                "puedes emitir otra etiqueta [[MENSAJE_AGENTE: Colega | Mensaje]]."
            )
        )
        current_prompt = (
            f"TAREA ASIGNADA:\n{task_description}\n\n"
            + "\n\n".join(extra_context_blocks)
            + f"\n\n{closing_instruction}"
        )
        round_idx += 1
        logger.info(
            f"[KogniBoard Heartbeat:{company.name}] Ronda de coordinación {round_idx} completada "
            f"para {agent.name}."
        )

    content_md = strip_acta_tool_tags(strip_agent_message_tags(raw))
    if not content_md:
        raise RuntimeError("El motor de IA devolvió un entregable vacío.")

    first_heading = next(
        (
            line.strip().lstrip("#").strip()
            for line in content_md.splitlines()
            if line.strip().startswith("#")
        ),
        None,
    )
    title = first_heading or f"{agent.name} - {clean_task[:65]}"
    return title, content_md, collaborations


async def _run_autonomous_team_checkin(
    db: AsyncSession,
    account_id: str,
    company: BoardroomCompany,
    agents: List[BoardroomAgent],
    meeting_memory: str = "",
    engine: Optional[str] = None,
    engine_model: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Cuando no hay tareas pendientes, permite que el moderador/líder coordine con colegas vía chat 1 a 1."""
    active_agents = [a for a in (agents or []) if a.is_active]
    if len(active_agents) < 2:
        return []

    lead = next((a for a in active_agents if a.is_moderator), active_agents[0])
    colleagues = [a for a in active_agents if a.id != lead.id]
    colleagues_text = ", ".join(f"{a.name} ({a.role_title}, {a.department or 'General'})" for a in colleagues)

    llm = None
    acp_engine_id = _should_use_acp(engine)
    if not acp_engine_id:
        llm = await _resolve_llm(account_id)
        acp_engine_id = _should_use_acp(engine, llm=llm)

    memory_block = (
        f"\nMEMORIA DE REUNIONES PREVIAS DEL EQUIPO:\n{meeting_memory}\n"
        if meeting_memory
        else ""
    )
    system_content = (
        f"{lead.system_prompt}\n\n"
        f"TU ROL: {lead.name} — {lead.role_title} ({lead.department or 'General'})\n"
        f"EQUIPO: {company.name}\n"
        f"MISIÓN: {company.mission or 'No especificada'}\n"
        f"CONTEXTO OPERATIVO: {company.context_summary or 'Sin notas adicionales'}\n"
        f"COLEGAS DISPONIBLES: {colleagues_text}\n"
        f"{memory_block}\n"
        "MODO HEARTBEAT — COORDINACIÓN PROACTIVA ENTRE AGENTES:\n"
        "- No hay tareas pendientes explícitas en cola ahora mismo.\n"
        "- Revisa la misión del equipo, el contexto operativo y las reuniones previas para decidir si conviene "
        "coordinar con 1 o 2 colegas por chat 1 a 1 (ej. alinear prioridades, revisar riesgos, preparar una propuesta conjunta).\n"
        "- Para enviar un mensaje 1 a 1 a un colega, emite una línea por cada colega con la etiqueta exacta:\n"
        "  [[MENSAJE_AGENTE: NombreDelColega | Mensaje concreto de coordinación o propuesta]]\n"
        "- Si realmente no hace falta coordinar nada ahora, responde únicamente: SIN_NOVEDADES."
    )

    try:
        raw = await _invoke_agent_text(
            account_id=account_id,
            company=company,
            agent=lead,
            acp_engine_id=acp_engine_id,
            llm=llm,
            thread_id=f"kogniboard-hb-sync-{company.id}-{lead.id}-{uuid.uuid4().hex[:8]}",
            system_content=system_content,
            user_prompt="Evalúa el estado actual del equipo y coordina por chat 1 a 1 con tus colegas si aporta valor.",
            engine_model=engine_model,
        )
    except Exception as exc:
        logger.warning(f"[KogniBoard Heartbeat:{company.name}] Error en check-in autónomo: {exc}")
        return []

    if "SIN_NOVEDADES" in raw.upper() and "[[MENSAJE_AGENTE" not in raw.upper():
        return []

    outbound = extract_agent_messages(raw, lead, active_agents, max_messages=2)
    if not outbound:
        return []

    sync_thread = BoardroomChatThread(
        company_id=company.id,
        agent_id=lead.id,
        account_id=company.account_id,
        title=f"🤝 Heartbeat Sync ({datetime.now(timezone.utc).strftime('%d/%m %H:%M')})",
        invited_agent_ids=[],
    )
    db.add(sync_thread)
    await db.flush()

    collaborations: List[Dict[str, Any]] = []
    for item in outbound:
        target_col = item["target_agent"]
        try:
            c_res = await send_agent_to_agent_message(
                db=db,
                account_id=account_id,
                company=company,
                sender_agent=lead,
                recipient_agent=target_col,
                message_text=item["message"],
                max_turns=HEARTBEAT_MAX_DIALOGUE_TURNS,
                thread=sync_thread,
                context_label="heartbeat",
                meeting_memory=meeting_memory,
                engine=engine,
                engine_model=engine_model,
            )
            collaborations.append(c_res)
        except Exception as exc:
            logger.warning(
                f"[KogniBoard Heartbeat:{company.name}] Falló check-in hacia {target_col.name}: {exc}"
            )
    return collaborations


async def run_company_heartbeat(
    company_id: uuid.UUID,
    trigger: str = "manual",
    engine: Optional[str] = None,
    engine_model: Optional[str] = None,
) -> Optional[BoardroomHeartbeatRun]:
    """Ejecuta un ciclo de heartbeat autónomo para una empresa."""
    cid_str = str(company_id)
    if cid_str in _running_companies:
        logger.info(f"[KogniBoard Heartbeat] Empresa {cid_str} ya tiene un heartbeat en ejecución.")
        return None

    _running_companies.add(cid_str)
    try:
        async with SessionLocal() as db:
            stmt = (
                select(BoardroomCompany)
                .options(selectinload(BoardroomCompany.agents))
                .where(BoardroomCompany.id == company_id)
            )
            res = await db.execute(stmt)
            company = res.scalar_one_or_none()
            if not company:
                return None

            account_id = str(company.account_id)
            config = await get_or_create_heartbeat_config(db, company, account_id)

            run = BoardroomHeartbeatRun(
                company_id=company.id,
                account_id=company.account_id,
                trigger=trigger,
                status="running",
                tasks_processed=0,
                docs_created=0,
                results_json=[],
            )
            db.add(run)
            await db.commit()
            await db.refresh(run)

            prefix = f"[{company.name}]"
            hb_filters = [Task.description.ilike(f"{prefix}%")]
            if company.workspace_id:
                hb_filters.append(Task.workspace_id == company.workspace_id)
            tasks_stmt = (
                select(Task)
                .where(
                    Task.account_id == company.account_id,
                    Task.is_completed == False,  # noqa: E712
                    or_(*hb_filters),
                )
                .order_by(Task.created_at.asc())
                .limit(max(1, min(config.max_tasks_per_run or 3, 10)))
            )
            tasks_res = await db.execute(tasks_stmt)
            pending_tasks = list(tasks_res.scalars().all())

            agents = list(company.agents or [])
            meeting_memory = await load_company_meeting_memory(db=db, company_id=company.id, limit=5)

            if not pending_tasks:
                sync_collabs = await _run_autonomous_team_checkin(
                    db=db,
                    account_id=account_id,
                    company=company,
                    agents=agents,
                    meeting_memory=meeting_memory,
                    engine=engine,
                    engine_model=engine_model,
                )
                run.status = "completed"
                if sync_collabs:
                    sync_lines = [
                        f"# Heartbeat Autónomo — {company.name}",
                        "",
                        "No había tareas pendientes en cola, pero el equipo realizó coordinaciones proactivas por Chat 1 a 1:",
                        "",
                    ]
                    for c in sync_collabs:
                        sync_lines.append(
                            f"- 🤝 **{c['from_agent_name']} ({c['from_agent_role']}) → {c['to_agent_name']} ({c['to_agent_role']})**: "
                            f"{c['message'][:180]}"
                        )
                    run.summary_markdown = "\n".join(sync_lines)
                    run.results_json = [
                        {
                            "type": "team_checkin",
                            "status": "completed",
                            "collaborations": sync_collabs,
                        }
                    ]
                else:
                    run.summary_markdown = (
                        f"# Heartbeat Autónomo — {company.name}\n\n"
                        "No se encontraron tareas pendientes asignadas a este equipo ni novedades por coordinar."
                    )
                run.finished_at = datetime.now(timezone.utc)
                config.last_run_at = run.finished_at
                db.add(run)
                db.add(config)
                await db.commit()
                await db.refresh(run)
                await _remember_heartbeat_run(
                    account_id=account_id,
                    company=company,
                    run=run,
                    trigger=trigger,
                    extra_metadata={"mode": "no_pending_tasks"},
                )
                return run

            results: List[Dict[str, Any]] = []
            docs_created = 0
            tasks_processed = 0
            total_collaborations = 0

            for task in pending_tasks:
                agent = match_agent_for_task(task.description, agents)
                if not agent:
                    results.append(
                        {
                            "task_id": str(task.id),
                            "task_description": task.description,
                            "status": "skipped",
                            "error": "No hay agentes activos en el equipo.",
                        }
                    )
                    continue

                try:
                    logger.info(
                        f"[KogniBoard Heartbeat:{company.name}] {agent.name} ejecutando tarea {task.id}"
                    )
                    title, deliverable_md, task_collabs = await _execute_single_task_with_agent(
                        db=db,
                        account_id=account_id,
                        company=company,
                        agent=agent,
                        task_description=task.description,
                        meeting_memory=meeting_memory,
                        engine=engine,
                        engine_model=engine_model,
                    )
                    total_collaborations += len(task_collabs)

                    doc_info: Dict[str, Any] = {}
                    if config.auto_save_onlyoffice:
                        doc_info = await save_markdown_as_onlyoffice_doc(
                            db=db,
                            account_id=account_id,
                            company=company,
                            title=title,
                            markdown_content=deliverable_md,
                            subfolder="Entregables",
                            author_name=agent.name,
                            author_role=agent.role_title,
                        )
                        docs_created += 1

                    if config.auto_complete_tasks:
                        task.is_completed = True
                        task.status = "Completado"
                        db.add(task)
                        await db.flush()

                    tasks_processed += 1
                    results.append(
                        {
                            "task_id": str(task.id),
                            "task_description": task.description,
                            "agent_name": agent.name,
                            "agent_role": agent.role_title,
                            "title": title,
                            "document_id": doc_info.get("document_id"),
                            "filename": doc_info.get("filename"),
                            "folder_path": doc_info.get("folder_path"),
                            "collaborations": task_collabs,
                            "status": "completed",
                        }
                    )
                except Exception as exc:
                    logger.error(
                        f"[KogniBoard Heartbeat:{company.name}] Error ejecutando tarea {task.id}: {exc}",
                        exc_info=True,
                    )
                    results.append(
                        {
                            "task_id": str(task.id),
                            "task_description": task.description,
                            "agent_name": agent.name,
                            "agent_role": agent.role_title,
                            "status": "error",
                            "error": str(exc),
                        }
                    )

            # Construir reporte ejecutivo en Markdown
            lines = [
                f"# Reporte de Heartbeat Autónomo — {company.name}",
                "",
                f"- **Disparador:** {'Automático programado' if trigger == 'scheduled' else 'Manual'}",
                f"- **Tareas ejecutadas:** {tasks_processed} / {len(pending_tasks)}",
                f"- **Documentos OnlyOffice creados:** {docs_created}",
                f"- **Coordinaciones entre agentes (Chat 1 a 1):** {total_collaborations}",
                "",
                "## Detalle de Entregables",
                "",
            ]
            for r in results:
                if r.get("status") == "completed":
                    doc_note = (
                        f" → Guardado en OnlyOffice: **{r['filename']}** (`{r['folder_path']}`)"
                        if r.get("filename")
                        else ""
                    )
                    lines.append(
                        f"- ✅ **{r['agent_name']} ({r['agent_role']})**: {r['task_description']}{doc_note}"
                    )
                    for c in (r.get("collaborations") or []):
                        lines.append(
                            f"  - 🤝 Coordinó por Chat 1 a 1 con **{c['to_agent_name']} ({c['to_agent_role']})**: "
                            f"_{c['message'][:140]}_"
                        )
                else:
                    lines.append(
                        f"- ⚠️ **{r.get('agent_name', 'Sin rol')}**: {r['task_description']} — {r.get('error', 'Omitida')}"
                    )

            summary_md = "\n".join(lines)

            # Guardar reporte en NotesManager
            try:
                notes_mgr = NotesManager(db)
                await notes_mgr.add_note(
                    account_id=account_id,
                    title=f"Heartbeat KogniBoard: {company.name} ({datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')})",
                    content=summary_md,
                    category="Heartbeat KogniBoard",
                    workspace_id=str(company.workspace_id) if company.workspace_id else None,
                    is_agent_message=True,
                )
            except Exception as exc:
                logger.warning(f"No se pudo guardar nota de heartbeat en NotesManager: {exc}")

            run.status = "completed"
            run.tasks_processed = tasks_processed
            run.docs_created = docs_created
            run.summary_markdown = summary_md
            run.results_json = results
            run.finished_at = datetime.now(timezone.utc)
            config.last_run_at = run.finished_at
            db.add(run)
            db.add(config)
            await db.commit()
            await db.refresh(run)
            await _remember_heartbeat_run(
                account_id=account_id,
                company=company,
                run=run,
                trigger=trigger,
                extra_metadata={"mode": "tasks_processed", "tasks_pending": len(pending_tasks)},
            )
            return run
    finally:
        _running_companies.discard(cid_str)


def sync_company_heartbeat_schedule(company_id: uuid.UUID, enabled: bool, interval_hours: int) -> None:
    """Registra, actualiza o elimina el job de APScheduler en tool_scheduler de KognitoAI."""
    try:
        from apscheduler.triggers.interval import IntervalTrigger
        from utils.tool_scheduler import tool_scheduler

        job_id = f"kogniboard_heartbeat_{company_id}"
        scheduler = tool_scheduler.scheduler
        existing = scheduler.get_job(job_id)

        if not enabled:
            if existing:
                scheduler.remove_job(job_id)
                logger.info(f"[KogniBoard Heartbeat] Job {job_id} desactivado.")
            return

        if not scheduler.running:
            scheduler.start()

        async def _scheduled_runner(cid: uuid.UUID = company_id):
            await run_company_heartbeat(company_id=cid, trigger="scheduled")

        scheduler.add_job(
            _scheduled_runner,
            trigger=IntervalTrigger(hours=max(1, int(interval_hours or 6))),
            id=job_id,
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )
        logger.info(
            f"[KogniBoard Heartbeat] Job {job_id} programado cada {interval_hours}h."
        )
    except Exception as exc:
        logger.warning(f"[KogniBoard Heartbeat] No se pudo sincronizar scheduler: {exc}")


async def ensure_all_heartbeats_scheduled() -> None:
    """Carga y programa todos los heartbeats activos de KogniBoard una vez tras el arranque."""
    global _schedules_initialized
    if _schedules_initialized:
        return
    _schedules_initialized = True
    try:
        async with SessionLocal() as db:
            stmt = select(BoardroomHeartbeatConfig).where(
                BoardroomHeartbeatConfig.enabled == True  # noqa: E712
            )
            res = await db.execute(stmt)
            configs = list(res.scalars().all())
            for cfg in configs:
                sync_company_heartbeat_schedule(
                    company_id=cfg.company_id,
                    enabled=cfg.enabled,
                    interval_hours=cfg.interval_hours,
                )
            if configs:
                logger.info(
                    f"[KogniBoard Heartbeat] {len(configs)} heartbeats de empresa re-programados."
                )
    except Exception as exc:
        logger.warning(f"[KogniBoard Heartbeat] Error re-programando heartbeats: {exc}")
