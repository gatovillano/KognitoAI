import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, List, Optional, Type

from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field

from api.email_management.client import EmailClient
from api.email_management.service import (
    EmailConfigError,
    list_user_email_configs,
    parse_email_timestamp,
    resolve_email_auth,
    resolve_email_config_by_selector,
)
from core.database import SessionLocal
from utils.db_session import DBSession

logger = logging.getLogger(__name__)

MAX_EMAIL_BODY_CHARS = 12000
IMAP_SMTP_TIMEOUT_SECONDS = 30


# ==============================================================================
# Schemas de entrada
# ==============================================================================


class ListEmailFoldersInput(BaseModel):
    account_filter: Optional[str] = Field(
        default=None,
        description="Cuenta opcional por config_id o etiqueta parcial (ej. 'gmail', 'trabajo'). Si se omite, usa la cuenta principal.",
    )


class ListEmailsInput(BaseModel):
    folder: str = Field(
        default="INBOX",
        description="Nombre de la carpeta del buzón a consultar (por defecto 'INBOX').",
    )
    limit: int = Field(
        default=15,
        ge=1,
        le=50,
        description="Número máximo de correos a devolver (entre 1 y 50, por defecto 15).",
    )
    unread_only: bool = Field(
        default=False,
        description="Si es true, devuelve únicamente correos no leídos (UNSEEN).",
    )
    search_query: Optional[str] = Field(
        default=None,
        description="Texto opcional para filtrar correos por asunto o remitente.",
    )
    account_filter: str = Field(
        default="all",
        description="Filtro de cuenta: 'all' para bandeja unificada de todas las cuentas, un config_id (UUID) o una etiqueta parcial (ej. 'gmail', 'trabajo').",
    )


class ReadEmailInput(BaseModel):
    message_uid: str = Field(
        ...,
        description="UID único del mensaje obtenido previamente con list_emails.",
    )
    folder: str = Field(
        default="INBOX",
        description="Nombre de la carpeta donde se encuentra el correo (por defecto 'INBOX').",
    )
    config_id: Optional[str] = Field(
        default=None,
        description="config_id (UUID) o etiqueta de la cuenta a la que pertenece el correo (obtenido con list_emails). Si se omite, usa la cuenta principal.",
    )


class SendEmailInput(BaseModel):
    to_email: str = Field(
        ...,
        description="Dirección de correo electrónico del destinatario principal.",
    )
    subject: str = Field(
        ...,
        description="Asunto del correo electrónico.",
    )
    body: str = Field(
        ...,
        description="Cuerpo completo del correo en texto plano.",
    )
    cc_emails: Optional[List[str]] = Field(
        default=None,
        description="Lista opcional de direcciones de correo en copia (CC).",
    )
    from_account: Optional[str] = Field(
        default=None,
        description="Cuenta desde la cual enviar (etiqueta parcial o config_id). Si se omite, usa la cuenta principal.",
    )


# ==============================================================================
# Herramientas BaseTool nativas (Multi-Cuenta)
# ==============================================================================


class ListEmailFoldersTool(BaseTool):
    name: str = "list_email_folders"
    description: str = (
        "Lista las carpetas disponibles en una cuenta de correo del usuario "
        "(ej. INBOX, [Gmail]/Sent Mail). Permite especificar account_filter por etiqueta o config_id."
    )
    args_schema: Type[BaseModel] = ListEmailFoldersInput
    account_id: str
    workspace_id: Optional[str] = Field(None, description="ID del espacio de trabajo.")

    async def _arun(self, account_filter: Optional[str] = None, **kwargs: Any) -> str:
        if not self.account_id:
            return "Error: No se identificó la cuenta de usuario."

        try:
            uid = uuid.UUID(self.account_id)
            async with DBSession(SessionLocal) as db:
                config = await resolve_email_config_by_selector(uid, db, account_filter)
                if not config:
                    return "⚠️ No se encontró una cuenta de correo configurada que coincida. Configúrala en Correo → Configuración."
                password, access_token = await resolve_email_auth(
                    uid, config, db, for_smtp=False
                )

            folders = await asyncio.wait_for(
                asyncio.to_thread(
                    EmailClient.fetch_folders, config, password, access_token
                ),
                timeout=IMAP_SMTP_TIMEOUT_SECONDS,
            )

            if not folders:
                return f"No se encontraron carpetas en la cuenta '{config.label}'."

            formatted = "\n".join(f"- {folder}" for folder in folders)
            return f"Carpetas disponibles en '{config.label}' [config_id: {config.id}] ({len(folders)}):\n{formatted}"
        except EmailConfigError as e:
            return f"⚠️ {e}"
        except asyncio.TimeoutError:
            return "⏱️ Tiempo de espera agotado al conectar con el servidor IMAP para listar carpetas."
        except Exception as e:
            logger.error(
                f"Error en list_email_folders para account_id={self.account_id}: {e}",
                exc_info=True,
            )
            return f"Error al listar las carpetas de correo: {e}"

    def _run(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("list_email_folders no soporta ejecución síncrona.")


class ListEmailsTool(BaseTool):
    name: str = "list_emails"
    description: str = (
        "Lista los correos electrónicos más recientes del usuario en una o todas sus cuentas "
        "(account_filter='all' por defecto, o etiqueta/config_id específico). Permite filtrar "
        "solo no leídos (unread_only) o buscar por asunto/remitente (search_query). "
        "Devuelve uid, config_id, cuenta, remitente, destinatario, asunto y fecha."
    )
    args_schema: Type[BaseModel] = ListEmailsInput
    account_id: str
    workspace_id: Optional[str] = Field(None, description="ID del espacio de trabajo.")

    async def _arun(
        self,
        folder: str = "INBOX",
        limit: int = 15,
        unread_only: bool = False,
        search_query: Optional[str] = None,
        account_filter: str = "all",
        **kwargs: Any,
    ) -> str:
        if not self.account_id:
            return "Error: No se identificó la cuenta de usuario."

        try:
            uid = uuid.UUID(self.account_id)
            account_errors: List[str] = []
            ready_jobs = []

            async with DBSession(SessionLocal) as db:
                if (account_filter or "all").strip().lower() == "all":
                    target_configs = await list_user_email_configs(uid, db)
                else:
                    matched = await resolve_email_config_by_selector(
                        uid, db, account_filter
                    )
                    target_configs = [matched] if matched else []

                if not target_configs:
                    return (
                        "⚠️ No se encontraron cuentas de correo configuradas"
                        + (f" para '{account_filter}'" if account_filter != "all" else "")
                        + ". Configúralas en Correo → Configuración."
                    )

                for cfg in target_configs:
                    try:
                        password, access_token = await resolve_email_auth(
                            uid, cfg, db, for_smtp=False
                        )
                        ready_jobs.append((cfg, password, access_token))
                    except EmailConfigError as e:
                        account_errors.append(f"{cfg.label}: {e}")

            if not ready_jobs:
                return "⚠️ No se pudo conectar con ninguna cuenta de correo:\n" + "\n".join(
                    f"- {err}" for err in account_errors
                )

            results = await asyncio.wait_for(
                asyncio.gather(
                    *[
                        asyncio.to_thread(
                            EmailClient.fetch_messages,
                            cfg,
                            password,
                            folder,
                            limit,
                            0,
                            access_token,
                            unread_only,
                            search_query,
                        )
                        for cfg, password, access_token in ready_jobs
                    ],
                    return_exceptions=True,
                ),
                timeout=IMAP_SMTP_TIMEOUT_SECONDS,
            )

            combined = []
            for (cfg, _, _), res in zip(ready_jobs, results):
                if isinstance(res, Exception):
                    account_errors.append(f"{cfg.label}: {res}")
                else:
                    for msg in res:
                        combined.append(
                            {
                                **msg,
                                "config_id": str(cfg.id),
                                "account_label": cfg.label or "Principal",
                                "timestamp": parse_email_timestamp(msg.get("date")),
                            }
                        )

            combined.sort(key=lambda m: m.get("timestamp", ""), reverse=True)
            combined = combined[:limit]

            if not combined:
                filtros = []
                if unread_only:
                    filtros.append("no leídos")
                if search_query:
                    filtros.append(f"coincidencia con '{search_query}'")
                extra = f" ({', '.join(filtros)})" if filtros else ""
                base_msg = f"No se encontraron correos en '{folder}'{extra}."
                if account_errors:
                    base_msg += "\nAvisos de cuentas:\n" + "\n".join(
                        f"- {e}" for e in account_errors
                    )
                return base_msg

            lines = [f"Correos en '{folder}' (mostrando {len(combined)}):"]
            for idx, msg in enumerate(combined, start=1):
                lines.append(
                    f"{idx}. [UID: {msg.get('uid')} | Cuenta: {msg.get('account_label')} | config_id: {msg.get('config_id')}]\n"
                    f"   Asunto: {msg.get('subject') or '(Sin asunto)'}\n"
                    f"   De: {msg.get('from') or '(Desconocido)'} | Para: {msg.get('to') or '-'} | Fecha: {msg.get('date') or '-'}"
                )

            if account_errors:
                lines.append("\n⚠️ Algunas cuentas tuvieron error al consultar:")
                for err in account_errors:
                    lines.append(f"- {err}")

            return "\n".join(lines)
        except asyncio.TimeoutError:
            return "⏱️ Tiempo de espera agotado al consultar los correos en el servidor IMAP."
        except Exception as e:
            logger.error(
                f"Error en list_emails para account_id={self.account_id}: {e}",
                exc_info=True,
            )
            return f"Error al listar los correos electrónicos: {e}"

    def _run(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("list_emails no soporta ejecución síncrona.")


class ReadEmailTool(BaseTool):
    name: str = "read_email"
    description: str = (
        "Lee el contenido completo de un correo electrónico usando su message_uid y "
        "opcionalmente config_id (obtenidos con list_emails) y su carpeta (por defecto INBOX). "
        "Devuelve cuenta, asunto, remitente, destinatario, fecha, texto limpio y nombres de adjuntos."
    )
    args_schema: Type[BaseModel] = ReadEmailInput
    account_id: str
    workspace_id: Optional[str] = Field(None, description="ID del espacio de trabajo.")

    async def _arun(
        self,
        message_uid: str,
        folder: str = "INBOX",
        config_id: Optional[str] = None,
        **kwargs: Any,
    ) -> str:
        if not self.account_id:
            return "Error: No se identificó la cuenta de usuario."

        try:
            uid = uuid.UUID(self.account_id)
            async with DBSession(SessionLocal) as db:
                config = await resolve_email_config_by_selector(uid, db, config_id)
                if not config:
                    return "⚠️ No se encontró la cuenta de correo especificada. Configúrala en Correo → Configuración."
                password, access_token = await resolve_email_auth(
                    uid, config, db, for_smtp=False
                )

            detail = await asyncio.wait_for(
                asyncio.to_thread(
                    EmailClient.fetch_message_detail,
                    config,
                    password,
                    folder,
                    str(message_uid),
                    access_token,
                ),
                timeout=IMAP_SMTP_TIMEOUT_SECONDS,
            )

            body_text = (detail.get("text") or "").strip()
            if not body_text and detail.get("html"):
                body_text = "(Este correo solo contiene formato HTML sin texto plano alternativo.)"

            truncated = False
            if len(body_text) > MAX_EMAIL_BODY_CHARS:
                body_text = body_text[:MAX_EMAIL_BODY_CHARS]
                truncated = True

            attachments = detail.get("attachments") or []
            att_names = (
                ", ".join(att.get("filename", "sin_nombre") for att in attachments)
                if attachments
                else "Ninguno"
            )

            output = (
                f"Cuenta: {config.label} [config_id: {config.id}]\n"
                f"UID: {detail.get('uid', message_uid)}\n"
                f"Carpeta: {folder}\n"
                f"Asunto: {detail.get('subject') or '(Sin asunto)'}\n"
                f"De: {detail.get('from') or '(Desconocido)'}\n"
                f"Para: {detail.get('to') or '-'}\n"
                f"Fecha: {detail.get('date') or '-'}\n"
                f"Adjuntos: {att_names}\n"
                f"--- CONTENIDO ---\n"
                f"{body_text}"
            )
            if truncated:
                output += f"\n\n[Contenido truncado a {MAX_EMAIL_BODY_CHARS} caracteres para proteger el contexto.]"
            return output
        except EmailConfigError as e:
            return f"⚠️ {e}"
        except ValueError as e:
            return f"No se encontró el correo con UID '{message_uid}' en '{folder}': {e}"
        except asyncio.TimeoutError:
            return "⏱️ Tiempo de espera agotado al leer el correo en el servidor IMAP."
        except Exception as e:
            logger.error(
                f"Error en read_email para account_id={self.account_id}: {e}",
                exc_info=True,
            )
            return f"Error al leer el correo electrónico: {e}"

    def _run(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("read_email no soporta ejecución síncrona.")


class SendEmailTool(BaseTool):
    name: str = "send_email"
    description: str = (
        "Envía un correo electrónico o responde un mensaje desde una cuenta configurada "
        "del usuario (parámetro opcional from_account por etiqueta o config_id; por defecto la principal). "
        "Verifica que el usuario haya habilitado el envío autónomo en esa cuenta específica."
    )
    args_schema: Type[BaseModel] = SendEmailInput
    account_id: str
    workspace_id: Optional[str] = Field(None, description="ID del espacio de trabajo.")

    async def _arun(
        self,
        to_email: str,
        subject: str,
        body: str,
        cc_emails: Optional[List[str]] = None,
        from_account: Optional[str] = None,
        **kwargs: Any,
    ) -> str:
        if not self.account_id:
            return "Error: No se identificó la cuenta de usuario."

        try:
            uid = uuid.UUID(self.account_id)
            async with DBSession(SessionLocal) as db:
                config = await resolve_email_config_by_selector(uid, db, from_account)
                if not config:
                    return (
                        "⚠️ No se encontró una cuenta de correo configurada"
                        + (f" que coincida con '{from_account}'" if from_account else "")
                        + ". Configúrala en Correo → Configuración antes de enviar mensajes."
                    )

                if not config.allow_agent_autonomous_send:
                    cc_line = f"CC: {', '.join(cc_emails)}\n" if cc_emails else ""
                    return (
                        f"🔒 Envío bloqueado: el envío autónomo de correos por KAI está desactivado para la cuenta '{config.label}'.\n"
                        "Para permitir que KAI envíe correos sin confirmación desde esta cuenta, "
                        "actívalo una sola vez en **Correo → Configuración → Autonomía del Agente KAI** "
                        "(puedes revocarlo en cualquier momento).\n\n"
                        "--- BORRADOR PROPUESTO ---\n"
                        f"Cuenta origen: {config.label} ({config.smtp_user or config.imap_user or ''})\n"
                        f"Para: {to_email}\n"
                        f"{cc_line}"
                        f"Asunto: {subject}\n"
                        f"Cuerpo:\n{body}"
                    )

                password, access_token = await resolve_email_auth(
                    uid, config, db, for_smtp=True
                )

            await asyncio.wait_for(
                asyncio.to_thread(
                    EmailClient.send_email,
                    config,
                    password,
                    to_email,
                    cc_emails or [],
                    subject,
                    body,
                    access_token,
                ),
                timeout=IMAP_SMTP_TIMEOUT_SECONDS,
            )

            sent_at = datetime.now(timezone.utc).isoformat()
            logger.info(
                "AUDIT send_email | account_id=%s | config_id=%s | label=%r | to=%s | subject=%r | timestamp=%s",
                self.account_id,
                str(config.id),
                config.label,
                to_email,
                subject,
                sent_at,
            )
            return (
                f"✅ Correo enviado exitosamente desde '{config.label}'.\n"
                f"Para: {to_email}\n"
                f"Asunto: {subject}\n"
                f"Fecha (UTC): {sent_at}"
            )
        except EmailConfigError as e:
            return f"⚠️ {e}"
        except asyncio.TimeoutError:
            return "⏱️ Tiempo de espera agotado al conectar con el servidor SMTP para enviar el correo."
        except Exception as e:
            logger.error(
                f"Error en send_email para account_id={self.account_id}: {e}",
                exc_info=True,
            )
            return f"Error al enviar el correo electrónico: {e}"

    def _run(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("send_email no soporta ejecución síncrona.")
