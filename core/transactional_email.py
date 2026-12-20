"""Correo transaccional del sistema (aprobación de solicitudes beta).

Envío SMTP estándar configurado por entorno. Sin credenciales SMTP o sin
URL pública del frontend, el envío es fail-closed: devuelve ok=False con
error `smtp_not_configured` y el llamador NO debe aprobar la solicitud
(no se pierde el código).

Seguridad (T6): nunca se registran el token, el enlace con token, la
contraseña SMTP ni el cuerpo del correo en logs. Solo ids, estados y el
tipo de excepción.
"""

import asyncio
import html
import logging
import os
import smtplib
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr
from typing import List, Optional
from urllib.parse import quote

logger = logging.getLogger(__name__)

DEFAULT_SMTP_PORT = 587
DEFAULT_SMTP_TIMEOUT = 15


@dataclass
class EmailSendResult:
    ok: bool
    error: Optional[str] = None


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "t", "yes", "on")


def get_public_app_url() -> str:
    """URL base pública del frontend (sin slash final)."""
    raw = (os.getenv("PUBLIC_APP_URL") or os.getenv("FRONTEND_URL") or "").strip()
    return raw.rstrip("/")


def smtp_settings() -> dict:
    return {
        "host": (os.getenv("SMTP_HOST") or "").strip(),
        "port": int(os.getenv("SMTP_PORT") or DEFAULT_SMTP_PORT),
        "username": (os.getenv("SMTP_USERNAME") or "").strip(),
        "password": os.getenv("SMTP_PASSWORD") or "",
        "from_email": (os.getenv("SMTP_FROM_EMAIL") or "").strip(),
        "from_name": (os.getenv("SMTP_FROM_NAME") or "Kognito AI").strip(),
        "use_tls": _env_bool("SMTP_USE_TLS", True),
        "use_ssl": _env_bool("SMTP_USE_SSL", False),
        "timeout": int(os.getenv("SMTP_TIMEOUT") or DEFAULT_SMTP_TIMEOUT),
    }


def email_config_missing() -> List[str]:
    """Variables obligatorias ausentes para enviar la invitación beta.

    Usuario/contraseña no son obligatorios (un relay SMTP local puede no
    requerir auth). Si hay usuario, la contraseña sí se exige.
    """
    cfg = smtp_settings()
    missing: List[str] = []
    if not cfg["host"]:
        missing.append("SMTP_HOST")
    if not cfg["from_email"]:
        missing.append("SMTP_FROM_EMAIL")
    if cfg["username"] and not cfg["password"]:
        missing.append("SMTP_PASSWORD")
    if not get_public_app_url():
        missing.append("PUBLIC_APP_URL")
    return missing


def is_email_configured() -> bool:
    return not email_config_missing()


def build_registration_link(token_plain: str) -> str:
    base = get_public_app_url()
    if not base:
        raise RuntimeError("PUBLIC_APP_URL no configurada")
    return f"{base}/register?invite={quote(token_plain, safe='')}"


def _format_expiry(expires_at: Optional[datetime]) -> str:
    if expires_at is None:
        return ""
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at.astimezone(timezone.utc).strftime("%d-%m-%Y %H:%M UTC")


def compose_beta_approval_email(
    *,
    nombre: str,
    email: str,
    token_plain: str,
    expires_at: Optional[datetime] = None,
) -> tuple[str, str, str]:
    """Devuelve (subject, text, html) del correo de aprobación beta."""
    link = build_registration_link(token_plain)
    expiry_text = _format_expiry(expires_at)
    safe_name = (nombre or "").strip() or "Hola"
    subject = "Tu acceso a la beta cerrada de Kognito AI"
    text = (
        f"Hola {safe_name},\n\n"
        "Tu solicitud a la beta cerrada de Kognito AI fue aprobada.\n\n"
        f"Código de invitación (un solo uso): {token_plain}\n"
        f"Enlace de registro: {link}\n"
    )
    if expiry_text:
        text += f"Vigencia del código: hasta el {expiry_text}\n"
    text += (
        "\nRegístrate en el enlace con el mismo correo al que llegó este mensaje "
        f"({email}).\n"
        "El código es personal y de un solo uso: no lo compartas.\n\n"
        "Si no solicitaste acceso, puedes ignorar este correo.\n\n"
        "Equipo Kognito AI\n"
    )
    safe_name_html = html.escape(safe_name)
    safe_link = html.escape(link, quote=True)
    safe_code = html.escape(token_plain)
    safe_email = html.escape(email)
    expiry_html = (
        f'<p style="margin:0 0 12px 0;color:#4B5563;font-size:13px;">'
        f"Vigencia del código: hasta el {html.escape(expiry_text)}</p>"
        if expiry_text
        else ""
    )
    body_html = f"""<!doctype html>
<html lang="es">
  <body style="margin:0;padding:24px;background:#F6F4EF;font-family:Arial,Helvetica,sans-serif;color:#0A0F1A;">
    <div style="max-width:560px;margin:0 auto;background:#FFFFFF;border:1px solid #CFC8B8;border-radius:14px;padding:28px;">
      <p style="margin:0 0 16px 0;font-size:15px;">Hola {safe_name_html},</p>
      <p style="margin:0 0 16px 0;font-size:15px;line-height:1.5;">
        Tu solicitud a la <strong>beta cerrada de Kognito AI</strong> fue aprobada.
      </p>
      <div style="margin:0 0 16px 0;padding:14px;border-radius:10px;background:#F6F4EF;border:1px solid #CFC8B8;">
        <p style="margin:0 0 6px 0;font-size:12px;color:#5C677A;text-transform:uppercase;letter-spacing:0.04em;">Código de invitación (un solo uso)</p>
        <p style="margin:0;font-family:Menlo,Consolas,monospace;font-size:14px;word-break:break-all;">{safe_code}</p>
      </div>
      <p style="margin:0 0 18px 0;">
        <a href="{safe_link}" style="display:inline-block;background:#2D5BFF;color:#FFFFFF;text-decoration:none;font-weight:700;font-size:14px;padding:12px 18px;border-radius:10px;">Crear mi cuenta en la beta</a>
      </p>
      <p style="margin:0 0 12px 0;font-size:13px;color:#4B5563;line-height:1.5;">
        Regístrate con el mismo correo al que llegó este mensaje (<strong>{safe_email}</strong>).
        Si el botón no funciona, copia y pega este enlace en tu navegador:
      </p>
      <p style="margin:0 0 12px 0;font-size:12px;word-break:break-all;"><a href="{safe_link}" style="color:#2D5BFF;">{safe_link}</a></p>
      {expiry_html}
      <p style="margin:0 0 12px 0;font-size:13px;color:#4B5563;line-height:1.5;">
        El código es personal y de un solo uso: no lo compartas.
      </p>
      <p style="margin:0;font-size:12px;color:#5C677A;">
        Si no solicitaste acceso, puedes ignorar este correo.
      </p>
    </div>
  </body>
</html>"""
    return subject, text, body_html


def _send_sync(
    *,
    to_email: str,
    subject: str,
    body_text: str,
    body_html: str,
    cfg: dict,
) -> EmailSendResult:
    msg = EmailMessage()
    msg["From"] = formataddr((cfg["from_name"], cfg["from_email"]))
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body_text)
    msg.add_alternative(body_html, subtype="html")

    try:
        if cfg["use_ssl"]:
            conn = smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=cfg["timeout"])
        else:
            conn = smtplib.SMTP(cfg["host"], cfg["port"], timeout=cfg["timeout"])
        try:
            if cfg["use_tls"] and not cfg["use_ssl"]:
                conn.starttls()
            if cfg["username"]:
                conn.login(cfg["username"], cfg["password"])
            conn.send_message(msg)
        finally:
            try:
                conn.quit()
            except Exception:
                pass
        return EmailSendResult(ok=True)
    except smtplib.SMTPAuthenticationError:
        logger.error("Envío correo beta falló: autenticación SMTP rechazada")
        return EmailSendResult(ok=False, error="smtp_auth_failed")
    except (smtplib.SMTPException, OSError, TimeoutError) as exc:
        logger.error("Envío correo beta falló: %s", type(exc).__name__)
        return EmailSendResult(ok=False, error=f"smtp_error:{type(exc).__name__}")


async def send_beta_approval_email(
    *,
    to_email: str,
    nombre: str,
    token_plain: str,
    expires_at: Optional[datetime] = None,
) -> EmailSendResult:
    """Envía la invitación beta. Fail-closed si falta configuración.

    No lanza excepciones de red: devuelve EmailSendResult para que el
    llamador marque `email_status`.
    """
    missing = email_config_missing()
    if missing:
        logger.error(
            "Correo beta no configurado; faltan variables: %s",
            ",".join(missing),
        )
        return EmailSendResult(ok=False, error="smtp_not_configured")
    try:
        subject, body_text, body_html = compose_beta_approval_email(
            nombre=nombre,
            email=to_email,
            token_plain=token_plain,
            expires_at=expires_at,
        )
    except Exception as exc:
        logger.error("No se pudo componer correo beta: %s", type(exc).__name__)
        return EmailSendResult(ok=False, error="compose_failed")
    cfg = smtp_settings()
    return await asyncio.to_thread(
        _send_sync,
        to_email=to_email,
        subject=subject,
        body_text=body_text,
        body_html=body_html,
        cfg=cfg,
    )
