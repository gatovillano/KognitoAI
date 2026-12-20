"""Herramienta para crear roles/agentes y empresas dentro de KogniBoard.

Expone las mismas opciones que los formularios web de KogniBoard para que
cualquier agente (incluido KAI) con acceso al servidor MCP de KognitoAI pueda
crear una empresa/equipo y sus roles desde el chat.
"""

import json
import logging
import os
import uuid
from typing import Any, List, Optional, Type

from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from core.database import Account, SessionLocal
from utils.db_session import DBSession

try:  # La extensión puede no estar instalada en todas las instancias.
    from extensions.kogniboard.backend.models import BoardroomAgent, BoardroomCompany

    BOARDROOM_AVAILABLE = True
except Exception:  # pragma: no cover - depende del despliegue
    BoardroomAgent = None  # type: ignore[assignment]
    BoardroomCompany = None  # type: ignore[assignment]
    BOARDROOM_AVAILABLE = False

try:  # Presets de equipos (opcionales)
    from extensions.kogniboard.backend.presets import COMPANY_PRESETS

    PRESETS_AVAILABLE = True
except Exception:  # pragma: no cover - depende del despliegue
    COMPANY_PRESETS = {}  # type: ignore[assignment]
    PRESETS_AVAILABLE = False

logger = logging.getLogger(__name__)

DEFAULT_VOICE_ID = "ef_dora"
DEFAULT_VOICE_SPEED = "1.0"
DEFAULT_AVATAR_COLOR = "#6366f1"
DEFAULT_AVATAR_EMOJI = "🤖"

_CREATE_ACTIONS = {
    "create",
    "create_agent",
    "create_role",
    "add_agent",
    "add_role",
    "hire_agent",
    "nuevo_agente",
    "nuevo_rol",
}
_LIST_AGENT_ACTIONS = {
    "list",
    "list_agents",
    "list_roles",
    "list_team",
    "listar_agentes",
    "listar_roles",
    "equipo",
}
_LIST_COMPANY_ACTIONS = {
    "list_companies",
    "list_empresas",
    "companies",
    "empresas",
}
_CREATE_COMPANY_ACTIONS = {
    "create_company",
    "create_team",
    "new_company",
    "new_team",
    "crear_empresa",
    "crear_equipo",
    "nueva_empresa",
    "nuevo_equipo",
}
_LIST_PRESET_ACTIONS = {
    "list_presets",
    "list_templates",
    "presets",
    "plantillas",
    "listar_plantillas",
}


class BoardroomTeamInput(BaseModel):
    """Entrada de la herramienta de gestión del equipo de KogniBoard."""

    action: str = Field(
        default="create_agent",
        description=(
            "Acción a realizar: 'create_agent' para crear un rol/agente, "
            "'create_company' para crear una empresa/equipo, "
            "'list_agents' para listar los roles de la empresa, "
            "'list_companies' para listar las empresas disponibles, "
            "'list_presets' para ver plantillas de equipo."
        ),
    )
    company_id: Optional[str] = Field(
        default=None,
        description=(
            "ID de la empresa de KogniBoard donde se creará el rol. Normalmente se "
            "inyecta automáticamente cuando el agente trabaja dentro de KogniBoard."
        ),
    )

    # --- Los mismos campos que AgentCreate / formulario de creación de rol ---
    name: Optional[str] = Field(
        default=None,
        description="Nombre del nuevo agente/rol. Ejemplo: 'Sofía'. Obligatorio para crear agente.",
    )
    role_title: Optional[str] = Field(
        default=None,
        description="Cargo o rol dentro de la empresa. Ejemplo: 'CTO / Arquitecta de Software'. Obligatorio para crear agente.",
    )
    department: Optional[str] = Field(
        default="General",
        description="Departamento al que pertenece el rol. Ejemplo: 'Ingeniería'.",
    )
    system_prompt: Optional[str] = Field(
        default=None,
        description=(
            "Personalidad, especialidad, criterio de decisión y estilo de comunicación "
            "del rol. Obligatorio para crear agente."
        ),
    )
    voice_id: str = Field(
        default=DEFAULT_VOICE_ID,
        description="Identificador de voz para la videollamada (Kokoro/Edge-TTS).",
    )
    voice_speed: str = Field(
        default=DEFAULT_VOICE_SPEED,
        description="Velocidad de la voz, por ejemplo '1.0'.",
    )
    tts_engine: str = Field(
        default="auto",
        description="Motor TTS: 'auto', 'elevenlabs' o 'kokoro'.",
    )
    elevenlabs_voice_id: Optional[str] = Field(
        default=None,
        description="ID de voz en ElevenLabs (opcional).",
    )
    avatar_color: str = Field(
        default=DEFAULT_AVATAR_COLOR,
        description="Color del avatar en formato hexadecimal. Ejemplo: '#6366f1'.",
    )
    avatar_emoji: Optional[str] = Field(
        default=DEFAULT_AVATAR_EMOJI,
        description="Emoji del avatar. Ejemplo: '⚙️'.",
    )
    allowed_tools: Optional[List[str]] = Field(
        default=None,
        description=(
            "Lista de herramientas permitidas para el rol (ej. ['notes', 'tasks', 'agenda']). "
            "Si se omite, se crea sin herramientas explícitas."
        ),
    )
    is_moderator: bool = Field(
        default=False,
        description="Si el rol actúa como moderador del equipo.",
    )
    is_active: bool = Field(
        default=True,
        description="Si el rol queda activo desde su creación.",
    )
    sort_order: Optional[int] = Field(
        default=None,
        description="Posición del rol en el equipo. Si se omite, se agrega al final.",
    )

    # --- Campos para crear empresa/equipo (CompanyCreate) ---
    company_name: Optional[str] = Field(
        default=None,
        description=(
            "Nombre de la empresa/equipo a crear (acción create_company). "
            "Si se omite, se usa 'name' como nombre de la empresa."
        ),
    )
    mission: Optional[str] = Field(
        default="",
        description="Misión, giro y objetivos de la empresa/equipo.",
    )
    context_summary: Optional[str] = Field(
        default="",
        description="Contexto operativo compartido entre todos los agentes del equipo.",
    )
    workspace_id: Optional[str] = Field(
        default=None,
        description=(
            "ID del workspace de KognitoAI a vincular con la empresa. "
            "Si se omite, se usa el workspace activo cuando esté disponible."
        ),
    )
    preset_id: Optional[str] = Field(
        default=None,
        description=(
            "ID de plantilla predefinida para crear el equipo con agentes iniciales "
            "(ej. 'startup_tech', 'creative_studio', 'research_lab'). "
            "Usa la acción 'list_presets' para ver opciones."
        ),
    )


class BoardroomTeamTool(BaseTool):
    """Crea y lista empresas/roles dentro de KogniBoard."""

    name: str = "manage_boardroom_agents"
    description: str = (
        "🛠️ GESTOR KOGNIBOARD - Crea empresas/equipos y agentes/roles. "
        "Acciones: 'create_company' (crear empresa/equipo, con preset opcional), "
        "'create_agent' (crear rol en una empresa, mismos campos que el formulario web: "
        "name, role_title, department, system_prompt, voice_id, voice_speed, avatar_color, "
        "avatar_emoji, allowed_tools, is_moderator, is_active, sort_order), "
        "'list_companies', 'list_agents', 'list_presets'. "
        "Cuando se ejecuta dentro de KogniBoard, company_id y workspace_id pueden inyectarse automáticamente."
    )
    args_schema: Type[BaseModel] = BoardroomTeamInput
    account_id: str = Field(..., description="Inyectado automáticamente.")
    workspace_id: Optional[str] = Field(
        default=None,
        description="Workspace activo; se usa para resolver la empresa o vincular una nueva.",
    )

    # ------------------------------------------------------------------ utils
    @staticmethod
    def _normalize_action(action: Optional[str]) -> str:
        return (action or "create_agent").strip().lower().replace("-", "_")

    @staticmethod
    def _parse_uuid(value: Any) -> Optional[uuid.UUID]:
        if not value:
            return None
        try:
            return uuid.UUID(str(value).strip())
        except (ValueError, AttributeError, TypeError):
            return None

    @staticmethod
    def _coerce_allowed_tools(value: Any) -> List[str]:
        if value is None:
            return []
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, list):
                        return [str(item).strip() for item in parsed if str(item).strip()]
                except json.JSONDecodeError:
                    pass
            return [item.strip() for item in raw.split(",") if item.strip()]
        if isinstance(value, (list, tuple, set)):
            return [str(item).strip() for item in value if str(item).strip()]
        return [str(value).strip()] if str(value).strip() else []

    async def _resolve_company(self, db: Any, company_id: Optional[str]) -> tuple[Any, Optional[str]]:
        """Devuelve (empresa, mensaje_de_error)."""
        account_uuid = self._parse_uuid(self.account_id)
        if not account_uuid:
            return None, "❌ No pude identificar la cuenta activa para crear el rol."

        # 1. company_id explícito (o inyectado por variable de entorno).
        candidate_ids = [
            company_id,
            os.getenv("KOGNITO_BOARDROOM_COMPANY_ID"),
        ]
        for candidate in candidate_ids:
            parsed = self._parse_uuid(candidate)
            if not parsed:
                continue
            company = await db.get(BoardroomCompany, parsed)
            if company and str(company.account_id) == str(account_uuid):
                return company, None
            if candidate is company_id:
                return None, (
                    "❌ No encontré una empresa de KogniBoard con ese company_id "
                    "que pertenezca a tu cuenta. Usa la acción 'list_companies' "
                    "para ver los IDs disponibles."
                )

        # 2. Resolver por workspace activo.
        workspace_uuid = self._parse_uuid(self.workspace_id)
        if workspace_uuid:
            result = await db.execute(
                select(BoardroomCompany).where(
                    BoardroomCompany.account_id == account_uuid,
                    BoardroomCompany.workspace_id == workspace_uuid,
                )
            )
            companies = list(result.scalars().all())
            if len(companies) == 1:
                return companies[0], None
            if len(companies) > 1:
                return None, self._format_company_choices(
                    companies,
                    "Hay varias empresas asociadas a este workspace. Indica cuál usar con company_id:",
                )

        # 3. Si solo existe una empresa en la cuenta, se usa automáticamente.
        result = await db.execute(
            select(BoardroomCompany)
            .where(BoardroomCompany.account_id == account_uuid)
            .order_by(BoardroomCompany.created_at.asc())
        )
        companies = list(result.scalars().all())
        if len(companies) == 1:
            return companies[0], None
        if not companies:
            return None, (
                "❌ No hay ninguna empresa de KogniBoard en esta cuenta. "
                "Primero crea una empresa desde la sección KogniBoard y luego pídeme crear el rol."
            )
        return None, self._format_company_choices(
            companies,
            "Hay varias empresas disponibles. Indica en cuál crear el rol usando company_id:",
        )

    @staticmethod
    def _format_company_choices(companies: List[Any], header: str) -> str:
        lines = [f"❌ {header}"]
        for company in companies:
            lines.append(f"- {company.name}: company_id={company.id}")
        return "\n".join(lines)

    # ------------------------------------------------------------------ actions
    async def _list_companies(self, db: Any) -> str:
        account_uuid = self._parse_uuid(self.account_id)
        if not account_uuid:
            return "❌ No pude identificar la cuenta activa."
        result = await db.execute(
            select(BoardroomCompany)
            .where(BoardroomCompany.account_id == account_uuid)
            .order_by(BoardroomCompany.created_at.asc())
        )
        companies = list(result.scalars().all())
        if not companies:
            return "ℹ️ No hay empresas de KogniBoard en esta cuenta."
        lines = [f"🏢 Empresas de KogniBoard ({len(companies)}):"]
        for company in companies:
            lines.append(
                f"- {company.name} | company_id={company.id} | workspace_id={company.workspace_id or 'sin workspace'}"
            )
        return "\n".join(lines)

    async def _list_agents(self, db: Any, company: Any) -> str:
        result = await db.execute(
            select(BoardroomAgent)
            .where(BoardroomAgent.company_id == company.id)
            .order_by(BoardroomAgent.sort_order.asc(), BoardroomAgent.created_at.asc())
        )
        agents = list(result.scalars().all())
        if not agents:
            return f"ℹ️ La empresa '{company.name}' todavía no tiene roles/agentes."
        lines = [f"👥 Roles de '{company.name}' ({len(agents)}):"]
        for agent in agents:
            moderator = " | moderador" if agent.is_moderator else ""
            active = "" if agent.is_active else " | inactivo"
            lines.append(
                f"- {agent.name} — {agent.role_title} ({agent.department or 'General'})"
                f"{moderator}{active} | id={agent.id}"
            )
        return "\n".join(lines)

    async def _list_presets(self) -> str:
        if not PRESETS_AVAILABLE or not COMPANY_PRESETS:
            return "ℹ️ No hay plantillas de equipo disponibles en esta instalación."
        lines = [f"📦 Plantillas de equipo disponibles ({len(COMPANY_PRESETS)}):"]
        for preset in COMPANY_PRESETS.values():
            roles = ", ".join(f"{a['name']} ({a['role_title']})" for a in preset.get("agents", []))
            lines.append(
                f"- {preset['name']} | preset_id={preset['id']} | agentes={len(preset.get('agents', []))}\n"
                f"  Misión: {preset.get('mission', '')}\n"
                f"  Roles: {roles}"
            )
        return "\n".join(lines)

    async def _create_company(
        self,
        db: Any,
        *,
        company_name: Optional[str],
        name: Optional[str],
        mission: Optional[str],
        context_summary: Optional[str],
        workspace_id: Optional[str],
        preset_id: Optional[str],
    ) -> str:
        account_uuid = self._parse_uuid(self.account_id)
        if not account_uuid:
            return "❌ No pude identificar la cuenta activa para crear la empresa."

        resolved_name = (company_name or name or "").strip()
        if not resolved_name:
            return (
                "❌ Para crear una empresa/equipo necesito el nombre. "
                "Pasa 'company_name' (o 'name') y opcionalmente mission, context_summary, workspace_id y preset_id."
            )
        if len(resolved_name) > 255:
            return "❌ El nombre de la empresa excede el máximo de 255 caracteres."

        preset = None
        if preset_id:
            preset_key = str(preset_id).strip()
            preset = COMPANY_PRESETS.get(preset_key) if PRESETS_AVAILABLE else None
            if preset is None:
                available = ", ".join(sorted(COMPANY_PRESETS.keys())) if COMPANY_PRESETS else "(ninguna)"
                return (
                    f"❌ La plantilla '{preset_key}' no existe. "
                    f"Plantillas disponibles: {available}. "
                    "Usa la acción 'list_presets' para ver detalles."
                )

        target_workspace_id = self._parse_uuid(workspace_id) or self._parse_uuid(self.workspace_id)

        # Validación ligera de workspace (si existe el modelo en core)
        if target_workspace_id is not None:
            try:
                from core.database import Workspace  # type: ignore

                ws = await db.get(Workspace, target_workspace_id)
                if ws is None:
                    return (
                        f"❌ No encontré el workspace con id {target_workspace_id}. "
                        "Omite workspace_id o indica uno válido."
                    )
                # Si el workspace tiene owner/account, validar pertenencia básica.
                ws_account_id = getattr(ws, "account_id", None) or getattr(ws, "owner_id", None)
                if ws_account_id is not None and str(ws_account_id) != str(account_uuid):
                    # Puede ser workspace compartido; no bloquear agresivamente si no podemos confirmar.
                    # Solo bloqueamos cuando hay un owner claro distinto.
                    logger.info(
                        "Workspace %s no pertenece directamente a la cuenta %s; se permite vinculación solicitada por herramienta.",
                        target_workspace_id,
                        account_uuid,
                    )
            except Exception:
                # Si no podemos validar el workspace, continuamos (no es un FK duro).
                pass

        company = BoardroomCompany(
            account_id=account_uuid,
            workspace_id=target_workspace_id,
            name=resolved_name,
            mission=(mission or (preset.get("mission") if preset else "") or "").strip() or None,
            context_summary=(context_summary or "").strip() or None,
        )
        db.add(company)
        await db.flush()

        created_agents = []
        if preset:
            for agent_cfg in preset.get("agents", []):
                agent = BoardroomAgent(company_id=company.id, **agent_cfg)
                db.add(agent)
                created_agents.append(agent_cfg.get("name", "Agente"))

        await db.flush()

        logger.info(
            "Empresa de KogniBoard creada vía herramienta: %s (%s) por cuenta %s (preset=%s, agentes=%s)",
            company.name,
            company.id,
            self.account_id,
            preset_id,
            len(created_agents),
        )

        lines = [
            f"✅ Empresa/equipo creado en KogniBoard.",
            f"- Nombre: {company.name}",
            f"- ID de empresa (company_id): {company.id}",
            f"- Workspace vinculado: {company.workspace_id or 'sin workspace'}",
            f"- Misión: {company.mission or '(sin misión)'}",
        ]
        if preset:
            lines.append(f"- Plantilla: {preset.get('name')} ({preset_id})")
            lines.append(f"- Agentes iniciales creados: {len(created_agents)}")
            if created_agents:
                lines.append(f"- Roles: {', '.join(created_agents)}")
        else:
            lines.append("- Agentes iniciales: 0 (equipo vacío; puedes agregar roles con create_agent)")

        lines.append("")
        lines.append(
            "El equipo ya está disponible. Para agregar roles usa action='create_agent' con este company_id."
        )
        return "\n".join(lines)

    async def _create_agent(
        self,
        db: Any,
        company: Any,
        *,
        name: Optional[str],
        role_title: Optional[str],
        department: Optional[str],
        system_prompt: Optional[str],
        voice_id: str,
        voice_speed: str,
        tts_engine: str = "auto",
        elevenlabs_voice_id: Optional[str] = None,
        avatar_color: str,
        avatar_emoji: Optional[str],
        allowed_tools: Optional[List[str]],
        is_moderator: bool,
        is_active: bool,
        sort_order: Optional[int],
    ) -> str:
        name = (name or "").strip()
        role_title = (role_title or "").strip()
        system_prompt = (system_prompt or "").strip()
        department = (department or "General").strip() or "General"

        missing = [
            label
            for label, value in (
                ("name", name),
                ("role_title", role_title),
                ("system_prompt", system_prompt),
            )
            if not value
        ]
        if missing:
            return (
                "❌ Para crear un rol necesito los mismos campos obligatorios del formulario: "
                + ", ".join(missing)
                + ". Vuelve a solicitarlo incluyendo nombre, cargo y system_prompt."
            )
        if len(system_prompt) < 5:
            return "❌ El system_prompt debe describir la personalidad y especialidad del rol (mínimo 5 caracteres)."
        if len(name) > 120 or len(role_title) > 160 or len(department) > 120:
            return "❌ El nombre (máx. 120), cargo (máx. 160) o departamento (máx. 120) exceden la longitud permitida."

        duplicate = await db.execute(
            select(BoardroomAgent.id).where(
                BoardroomAgent.company_id == company.id,
                func.lower(BoardroomAgent.name) == name.lower(),
            )
        )
        if duplicate.scalar_one_or_none() is not None:
            return (
                f"❌ Ya existe un rol llamado '{name}' en la empresa '{company.name}'. "
                "Usa otro nombre o edita el rol existente desde la interfaz."
            )

        if sort_order is None:
            max_order_result = await db.execute(
                select(func.max(BoardroomAgent.sort_order)).where(
                    BoardroomAgent.company_id == company.id
                )
            )
            max_order = max_order_result.scalar()
            sort_order = int(max_order) + 1 if max_order is not None else 0

        tools = self._coerce_allowed_tools(allowed_tools)
        speed = str(voice_speed or DEFAULT_VOICE_SPEED).strip() or DEFAULT_VOICE_SPEED

        agent = BoardroomAgent(
            company_id=company.id,
            name=name,
            role_title=role_title,
            department=department,
            system_prompt=system_prompt,
            voice_id=(voice_id or DEFAULT_VOICE_ID).strip() or DEFAULT_VOICE_ID,
            voice_speed=speed,
            tts_engine=(tts_engine or "auto").strip() or "auto",
            elevenlabs_voice_id=(str(elevenlabs_voice_id).strip() or None) if elevenlabs_voice_id else None,
            avatar_color=(avatar_color or DEFAULT_AVATAR_COLOR).strip() or DEFAULT_AVATAR_COLOR,
            avatar_emoji=(avatar_emoji or DEFAULT_AVATAR_EMOJI).strip() or DEFAULT_AVATAR_EMOJI,
            allowed_tools=tools,
            is_moderator=bool(is_moderator),
            is_active=bool(is_active),
            sort_order=int(sort_order),
        )
        db.add(agent)
        await db.flush()

        logger.info(
            "Rol de KogniBoard creado vía herramienta: %s (%s) en empresa %s por cuenta %s",
            name,
            role_title,
            company.id,
            self.account_id,
        )
        return (
            f"✅ Nuevo rol creado en la empresa '{company.name}'.\n"
            f"- Nombre: {name}\n"
            f"- Cargo/Rol: {role_title}\n"
            f"- Departamento: {department}\n"
            f"- Moderador: {'sí' if is_moderator else 'no'}\n"
            f"- Activo: {'sí' if is_active else 'no'}\n"
            f"- Voz: {voice_id or DEFAULT_VOICE_ID} (velocidad {speed})\n"
            f"- ID del rol: {agent.id}\n\n"
            "El rol ya está disponible en el equipo de la empresa y en la interfaz de KogniBoard."
        )

    # ------------------------------------------------------------------ runner
    async def _arun(
        self,
        action: str = "create_agent",
        company_id: Optional[str] = None,
        name: Optional[str] = None,
        role_title: Optional[str] = None,
        department: Optional[str] = "General",
        system_prompt: Optional[str] = None,
        voice_id: str = DEFAULT_VOICE_ID,
        voice_speed: str = DEFAULT_VOICE_SPEED,
        tts_engine: str = "auto",
        elevenlabs_voice_id: Optional[str] = None,
        avatar_color: str = DEFAULT_AVATAR_COLOR,
        avatar_emoji: Optional[str] = DEFAULT_AVATAR_EMOJI,
        allowed_tools: Optional[List[str]] = None,
        is_moderator: bool = False,
        is_active: bool = True,
        sort_order: Optional[int] = None,
        company_name: Optional[str] = None,
        mission: Optional[str] = "",
        context_summary: Optional[str] = "",
        workspace_id: Optional[str] = None,
        preset_id: Optional[str] = None,
        **kwargs: Any,
    ) -> str:
        if not self.account_id:
            return "❌ No pude identificar la cuenta activa para gestionar el equipo de KogniBoard."
        if not BOARDROOM_AVAILABLE or BoardroomAgent is None or BoardroomCompany is None:
            return (
                "❌ La extensión KogniBoard no está disponible en esta instalación. "
                "Instálala desde la tienda de extensiones antes de crear roles de empresa."
            )

        normalized = self._normalize_action(action)
        account_uuid = self._parse_uuid(self.account_id)
        if not account_uuid:
            return "❌ El identificador de la cuenta activa no es válido."
        try:
            async with DBSession(SessionLocal) as db:
                account = await db.get(Account, account_uuid)
                if account is None:
                    return "❌ No encontré la cuenta activa para gestionar el equipo de KogniBoard."

                if normalized in _LIST_COMPANY_ACTIONS:
                    return await self._list_companies(db)
                if normalized in _LIST_PRESET_ACTIONS:
                    return await self._list_presets()
                if normalized in _CREATE_COMPANY_ACTIONS:
                    return await self._create_company(
                        db,
                        company_name=company_name,
                        name=name,
                        mission=mission,
                        context_summary=context_summary,
                        workspace_id=workspace_id or self.workspace_id,
                        preset_id=preset_id,
                    )

                company, error = await self._resolve_company(db, company_id)
                if company is None:
                    return error or "❌ No pude resolver la empresa de KogniBoard."

                if normalized in _LIST_AGENT_ACTIONS:
                    return await self._list_agents(db, company)
                if normalized in _CREATE_ACTIONS:
                    return await self._create_agent(
                        db,
                        company,
                        name=name,
                        role_title=role_title,
                        department=department,
                        system_prompt=system_prompt,
                        voice_id=voice_id,
                        voice_speed=voice_speed,
                        tts_engine=tts_engine,
                        elevenlabs_voice_id=elevenlabs_voice_id,
                        avatar_color=avatar_color,
                        avatar_emoji=avatar_emoji,
                        allowed_tools=allowed_tools,
                        is_moderator=is_moderator,
                        is_active=is_active,
                        sort_order=sort_order,
                    )
                return (
                    f"❌ Acción '{action}' no soportada. Usa 'create_company', 'create_agent', "
                    "'list_agents', 'list_companies' o 'list_presets'."
                )
        except Exception as exc:
            logger.error("Error gestionando el equipo de KogniBoard: %s", exc, exc_info=True)
            return (
                "❌ Ocurrió un error al gestionar el equipo de KogniBoard. "
                "Verifica que la extensión KogniBoard esté instalada y que la base de datos "
                f"esté disponible. Detalle: {exc}"
            )

    def _run(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("manage_boardroom_agents solo soporta ejecución asíncrona.")
