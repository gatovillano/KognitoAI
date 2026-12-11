import uuid
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import List, Optional, Tuple
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.repositories.secret_repository import SecretRepository

from .models import UserEmailConfig
from .oauth import refresh_google_access_token


SECRET_SUFFIXES = (
    "IMAP_PASSWORD",
    "SMTP_PASSWORD",
    "GOOGLE_REFRESH_TOKEN",
    "GOOGLE_ACCESS_TOKEN",
    "GOOGLE_CLIENT_ID",
    "GOOGLE_CLIENT_SECRET",
)


class EmailConfigError(Exception):
    """Error accionable cuando falta configuración o credenciales de correo."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def email_secret_key(config_id: uuid.UUID, suffix: str) -> str:
    return f"EMAIL_{config_id}_{suffix}"


def legacy_email_secret_key(suffix: str) -> str:
    return f"EMAIL_{suffix}"


async def get_email_secret(
    repo: SecretRepository,
    account_id: uuid.UUID,
    config: UserEmailConfig,
    suffix: str,
) -> Optional[str]:
    """Lee el secreto aislado por config.id con fallback a clave legacy para la cuenta default."""
    val = await repo.get_decrypted_secret(
        account_id, email_secret_key(config.id, suffix)
    )
    if val is not None:
        return val
    if config.is_default:
        return await repo.get_decrypted_secret(
            account_id, legacy_email_secret_key(suffix)
        )
    return None


async def set_email_secret(
    repo: SecretRepository,
    account_id: uuid.UUID,
    config_id: uuid.UUID,
    suffix: str,
    value: str,
    description: Optional[str] = None,
) -> None:
    await repo.set_secret(
        account_id,
        email_secret_key(config_id, suffix),
        value,
        description or f"Email secret ({suffix}) for {config_id}",
    )


async def delete_email_config_secrets(
    repo: SecretRepository,
    account_id: uuid.UUID,
    config: UserEmailConfig,
) -> None:
    for suffix in SECRET_SUFFIXES:
        await repo.delete_secret(account_id, email_secret_key(config.id, suffix))


def parse_email_timestamp(date_str: Optional[str]) -> str:
    """Convierte la cabecera Date de un correo a ISO-8601 UTC para ordenamiento fiable."""
    if not date_str:
        return "1970-01-01T00:00:00+00:00"
    try:
        dt = parsedate_to_datetime(date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    except Exception:
        return "1970-01-01T00:00:00+00:00"


async def list_user_email_configs(
    account_id: uuid.UUID, db: AsyncSession
) -> List[UserEmailConfig]:
    stmt = (
        select(UserEmailConfig)
        .where(UserEmailConfig.account_id == account_id)
        .order_by(UserEmailConfig.is_default.desc(), UserEmailConfig.created_at.asc())
    )
    res = await db.execute(stmt)
    return list(res.scalars().all())


async def get_user_email_config(
    account_id: uuid.UUID,
    db: AsyncSession,
    config_id: Optional[uuid.UUID] = None,
) -> Optional[UserEmailConfig]:
    if config_id is not None:
        stmt = select(UserEmailConfig).where(
            UserEmailConfig.id == config_id,
            UserEmailConfig.account_id == account_id,
        )
        res = await db.execute(stmt)
        return res.scalars().first()

    configs = await list_user_email_configs(account_id, db)
    return configs[0] if configs else None


async def get_or_create_user_email_config(
    account_id: uuid.UUID, db: AsyncSession
) -> UserEmailConfig:
    config = await get_user_email_config(account_id, db)
    if not config:
        config = UserEmailConfig(
            account_id=account_id,
            label="Principal",
            color="#6366f1",
            is_default=True,
        )
        db.add(config)
        await db.commit()
        await db.refresh(config)
    return config


async def resolve_email_config_by_selector(
    account_id: uuid.UUID,
    db: AsyncSession,
    selector: Optional[str] = None,
) -> Optional[UserEmailConfig]:
    """
    Resuelve una cuenta de correo por UUID, por etiqueta parcial o email (case-insensitive).
    Si selector es None/vacío, retorna la cuenta predeterminada.
    """
    configs = await list_user_email_configs(account_id, db)
    if not configs:
        return None
    if not selector or not selector.strip():
        return configs[0]

    clean = selector.strip()
    try:
        target_uuid = uuid.UUID(clean)
        for c in configs:
            if c.id == target_uuid:
                return c
    except ValueError:
        pass

    clean_lower = clean.lower()
    for c in configs:
        if (
            clean_lower in (c.label or "").lower()
            or clean_lower in (c.imap_user or "").lower()
            or clean_lower in (c.smtp_user or "").lower()
            or clean_lower == (c.provider or "").lower()
        ):
            return c
    return None


async def resolve_email_auth(
    account_id: uuid.UUID,
    config: Optional[UserEmailConfig],
    db: AsyncSession,
    for_smtp: bool = False,
) -> Tuple[Optional[str], Optional[str]]:
    """
    Resuelve credenciales de autenticación de correo para una cuenta específica.
    Retorna (password, access_token):
    - Google OAuth2: (None, access_token)
    - IMAP/SMTP tradicional: (password, None)
    """
    if not config:
        raise EmailConfigError(
            "No tienes una cuenta de correo configurada. Configúrala en Correo → Configuración."
        )

    repo = SecretRepository(db)
    acct_label = config.label or "Principal"

    if config.provider == "google":
        refresh_token = await get_email_secret(
            repo, account_id, config, "GOOGLE_REFRESH_TOKEN"
        )
        if not refresh_token:
            raise EmailConfigError(
                f"La cuenta '{acct_label}' no está vinculada con Google. Conéctala en Correo → Configuración."
            )

        client_id = await get_email_secret(
            repo, account_id, config, "GOOGLE_CLIENT_ID"
        ) or getattr(settings, "google_email_client_id", None)
        client_secret = await get_email_secret(
            repo, account_id, config, "GOOGLE_CLIENT_SECRET"
        ) or getattr(settings, "google_email_client_secret", None)

        if not client_id or not client_secret:
            raise EmailConfigError(
                f"Faltan las credenciales de Google OAuth para '{acct_label}'. Configúralas en Correo → Configuración."
            )

        if for_smtp and (not config.smtp_server or not config.smtp_user):
            raise EmailConfigError(
                f"La cuenta '{acct_label}' no tiene el usuario/servidor SMTP configurado. Reconéctala en Correo → Configuración."
            )
        if not for_smtp and (not config.imap_server or not config.imap_user):
            raise EmailConfigError(
                f"La cuenta '{acct_label}' no tiene el usuario/servidor IMAP configurado. Reconéctala en Correo → Configuración."
            )

        try:
            access_token = await refresh_google_access_token(
                client_id, client_secret, refresh_token
            )
            if not access_token:
                raise ValueError("Respuesta vacía de Google al renovar el token.")
            return None, access_token
        except Exception:
            raise EmailConfigError(
                f"No se pudo renovar el acceso a Google para '{acct_label}'. Reconéctala en Correo → Configuración.",
                status_code=401,
            )

    if for_smtp:
        if not config.smtp_server or not config.smtp_user:
            raise EmailConfigError(
                f"El servidor o usuario SMTP no está configurado para '{acct_label}'. Configúralo en Correo → Configuración."
            )
        password = await get_email_secret(repo, account_id, config, "SMTP_PASSWORD")
        if not password:
            raise EmailConfigError(
                f"La contraseña SMTP no está configurada para '{acct_label}'. Configúrala en Correo → Configuración."
            )
        return password, None

    if not config.imap_server or not config.imap_user:
        raise EmailConfigError(
            f"El servidor o usuario IMAP no está configurado para '{acct_label}'. Configúralo en Correo → Configuración."
        )
    password = await get_email_secret(repo, account_id, config, "IMAP_PASSWORD")
    if not password:
        raise EmailConfigError(
            f"La contraseña IMAP no está configurada para '{acct_label}'. Configúrala en Correo → Configuración."
        )
    return password, None
