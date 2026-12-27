import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.dependencies import get_db_session
from core.repositories.secret_repository import SecretRepository
from utils.security import get_current_account_id

from .ai import draft_email_response, summarize_email_body
from .client import EmailClient
from .models import UserEmailConfig
from .oauth import (
    exchange_code_for_tokens,
    fetch_google_user_email,
    get_google_auth_url,
)
from .schemas import (
    AIDraftRequest,
    EmailConfigCreate,
    EmailConfigResponse,
    EmailConfigsListResponse,
    EmailConfigUpdate,
    EmailSendRequest,
)
from .service import (
    EmailConfigError,
    delete_email_config_secrets,
    get_email_secret,
    get_or_create_user_email_config,
    get_user_email_config,
    list_user_email_configs,
    parse_email_timestamp,
    resolve_email_auth,
    set_email_secret,
)

router = APIRouter(prefix="/api/email", tags=["email"])


def _parse_optional_uuid(raw_id: Optional[str]) -> Optional[uuid.UUID]:
    if not raw_id or raw_id == "all":
        return None
    try:
        return uuid.UUID(raw_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="config_id inválido")


async def _serialize_config(
    uid: uuid.UUID, config: UserEmailConfig, repo: SecretRepository
) -> EmailConfigResponse:
    imap_pass = await get_email_secret(repo, uid, config, "IMAP_PASSWORD")
    smtp_pass = await get_email_secret(repo, uid, config, "SMTP_PASSWORD")
    refresh_t = await get_email_secret(repo, uid, config, "GOOGLE_REFRESH_TOKEN")
    client_id = await get_email_secret(repo, uid, config, "GOOGLE_CLIENT_ID")

    return EmailConfigResponse(
        id=str(config.id),
        label=config.label or "Principal",
        color=config.color or "#6366f1",
        is_default=bool(config.is_default),
        provider=config.provider,
        imap_server=config.imap_server,
        imap_port=config.imap_port,
        imap_ssl=bool(config.imap_ssl),
        imap_user=config.imap_user,
        smtp_server=config.smtp_server,
        smtp_port=config.smtp_port,
        smtp_ssl=bool(config.smtp_ssl),
        smtp_user=config.smtp_user,
        has_imap_password=bool(imap_pass),
        has_smtp_password=bool(smtp_pass),
        has_google_oauth=bool(refresh_t),
        google_client_id=client_id,
        allow_agent_autonomous_send=bool(config.allow_agent_autonomous_send),
        autonomous_send_authorized_at=config.autonomous_send_authorized_at,
    )


async def _unset_other_defaults(
    uid: uuid.UUID, keep_config_id: uuid.UUID, db: AsyncSession
) -> None:
    stmt = (
        update(UserEmailConfig)
        .where(
            UserEmailConfig.account_id == uid,
            UserEmailConfig.id != keep_config_id,
        )
        .values(is_default=False)
    )
    await db.execute(stmt)


async def _save_config_secrets(
    uid: uuid.UUID,
    config_id: uuid.UUID,
    repo: SecretRepository,
    imap_password: Optional[str] = None,
    smtp_password: Optional[str] = None,
    google_client_id: Optional[str] = None,
    google_client_secret: Optional[str] = None,
) -> None:
    if imap_password:
        await set_email_secret(
            repo, uid, config_id, "IMAP_PASSWORD", imap_password, "Email IMAP Password"
        )
    if smtp_password:
        await set_email_secret(
            repo, uid, config_id, "SMTP_PASSWORD", smtp_password, "Email SMTP Password"
        )
    if google_client_id:
        await set_email_secret(
            repo,
            uid,
            config_id,
            "GOOGLE_CLIENT_ID",
            google_client_id,
            "Google Client ID for Email",
        )
    if google_client_secret:
        await set_email_secret(
            repo,
            uid,
            config_id,
            "GOOGLE_CLIENT_SECRET",
            google_client_secret,
            "Google Client Secret for Email",
        )


def _enrich_message(msg: Dict[str, Any], config: UserEmailConfig) -> Dict[str, Any]:
    return {
        **msg,
        "config_id": str(config.id),
        "account_label": config.label or "Principal",
        "account_color": config.color or "#6366f1",
        "account_email": config.imap_user or config.smtp_user or "",
        "provider": config.provider or "custom",
        "timestamp": parse_email_timestamp(msg.get("date")),
    }


# ==============================================================================
# CRUD Multi-Cuenta de Correo
# ==============================================================================


@router.get("/configs", response_model=EmailConfigsListResponse)
async def list_configs(
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    uid = uuid.UUID(account_id)
    configs = await list_user_email_configs(uid, db)
    repo = SecretRepository(db)
    serialized = [await _serialize_config(uid, cfg, repo) for cfg in configs]
    return EmailConfigsListResponse(configs=serialized)


@router.post("/configs", response_model=EmailConfigResponse)
async def create_config(
    payload: EmailConfigCreate,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    uid = uuid.UUID(account_id)
    existing = await list_user_email_configs(uid, db)
    should_be_default = payload.is_default or len(existing) == 0

    now_utc = datetime.now(timezone.utc)
    config = UserEmailConfig(
        account_id=uid,
        label=(payload.label or "Principal").strip() or "Principal",
        color=payload.color or "#6366f1",
        is_default=should_be_default,
        provider=payload.provider or "custom",
        imap_server=payload.imap_server,
        imap_port=payload.imap_port if payload.imap_port is not None else 993,
        imap_ssl=payload.imap_ssl,
        imap_user=payload.imap_user,
        smtp_server=payload.smtp_server,
        smtp_port=payload.smtp_port if payload.smtp_port is not None else 465,
        smtp_ssl=payload.smtp_ssl,
        smtp_user=payload.smtp_user,
        allow_agent_autonomous_send=bool(payload.allow_agent_autonomous_send),
        autonomous_send_authorized_at=now_utc if payload.allow_agent_autonomous_send else None,
    )
    db.add(config)
    await db.flush()

    if should_be_default:
        await _unset_other_defaults(uid, config.id, db)

    await db.commit()
    await db.refresh(config)

    repo = SecretRepository(db)
    await _save_config_secrets(
        uid,
        config.id,
        repo,
        imap_password=payload.imap_password,
        smtp_password=payload.smtp_password,
        google_client_id=payload.google_client_id,
        google_client_secret=payload.google_client_secret,
    )

    return await _serialize_config(uid, config, repo)


@router.put("/configs/{config_id}", response_model=EmailConfigResponse)
async def update_config_by_id(
    config_id: str,
    update_data: EmailConfigUpdate,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    uid = uuid.UUID(account_id)
    cfg_uuid = _parse_optional_uuid(config_id)
    config = await get_user_email_config(uid, db, cfg_uuid)
    if not config:
        raise HTTPException(status_code=404, detail="Cuenta de correo no encontrada")

    update_dict = update_data.dict(exclude_unset=True)

    if (
        "allow_agent_autonomous_send" in update_dict
        and update_dict["allow_agent_autonomous_send"] is not None
    ):
        new_autonomous = bool(update_dict["allow_agent_autonomous_send"])
        if new_autonomous and not config.allow_agent_autonomous_send:
            config.autonomous_send_authorized_at = datetime.now(timezone.utc)
        elif not new_autonomous:
            config.autonomous_send_authorized_at = None
        config.allow_agent_autonomous_send = new_autonomous

    make_default = bool(update_dict.get("is_default"))

    for field, val in update_dict.items():
        if field in {
            "allow_agent_autonomous_send",
            "imap_password",
            "smtp_password",
            "google_client_id",
            "google_client_secret",
            "is_default",
        }:
            continue
        if hasattr(config, field):
            setattr(config, field, val)

    if make_default:
        config.is_default = True
        await _unset_other_defaults(uid, config.id, db)

    await db.commit()
    await db.refresh(config)

    repo = SecretRepository(db)
    await _save_config_secrets(
        uid,
        config.id,
        repo,
        imap_password=update_data.imap_password,
        smtp_password=update_data.smtp_password,
        google_client_id=update_data.google_client_id,
        google_client_secret=update_data.google_client_secret,
    )

    return await _serialize_config(uid, config, repo)


@router.delete("/configs/{config_id}")
async def delete_config_by_id(
    config_id: str,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    uid = uuid.UUID(account_id)
    cfg_uuid = _parse_optional_uuid(config_id)
    config = await get_user_email_config(uid, db, cfg_uuid)
    if not config:
        raise HTTPException(status_code=404, detail="Cuenta de correo no encontrada")

    was_default = bool(config.is_default)
    repo = SecretRepository(db)
    await delete_email_config_secrets(repo, uid, config)

    await db.delete(config)
    await db.commit()

    if was_default:
        remaining = await list_user_email_configs(uid, db)
        if remaining:
            remaining[0].is_default = True
            await db.commit()

    return {"status": "success", "message": "Cuenta de correo eliminada"}


# ==============================================================================
# Aliases legacy hacia la cuenta predeterminada
# ==============================================================================


@router.get("/config", response_model=EmailConfigResponse)
async def get_config(
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    uid = uuid.UUID(account_id)
    config = await get_or_create_user_email_config(uid, db)
    repo = SecretRepository(db)
    return await _serialize_config(uid, config, repo)


@router.put("/config", response_model=EmailConfigResponse)
async def update_config(
    update_data: EmailConfigUpdate,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    uid = uuid.UUID(account_id)
    config = await get_or_create_user_email_config(uid, db)
    return await update_config_by_id(str(config.id), update_data, account_id, db)


# ==============================================================================
# Carpetas, Mensajes (Individual y Bandeja Unificada), Detalle, Resumen y Envío
# ==============================================================================


@router.get("/folders")
async def get_folders(
    config_id: Optional[str] = Query(default=None),
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    if config_id == "all":
        return {"folders": ["INBOX"]}

    uid = uuid.UUID(account_id)
    cfg_uuid = _parse_optional_uuid(config_id)
    config = await get_user_email_config(uid, db, cfg_uuid)
    if not config:
        raise HTTPException(status_code=404, detail="Cuenta de correo no encontrada")

    try:
        password, access_token = await resolve_email_auth(uid, config, db, for_smtp=False)
        folders = await asyncio.to_thread(
            EmailClient.fetch_folders, config, password, access_token
        )
        return {"folders": folders}
    except EmailConfigError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch folders: {str(e)}")


@router.get("/messages")
async def get_messages(
    config_id: Optional[str] = Query(default=None),
    folder: str = "INBOX",
    limit: int = 40,
    offset: int = 0,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    uid = uuid.UUID(account_id)

    if config_id == "all":
        configs = await list_user_email_configs(uid, db)
        if not configs:
            return {"messages": [], "account_errors": [], "has_more": False, "offset": offset, "limit": limit}

        account_errors: List[Dict[str, str]] = []
        ready_jobs = []
        per_account_limit = max(offset + limit + 1, 25)

        for cfg in configs:
            try:
                password, access_token = await resolve_email_auth(
                    uid, cfg, db, for_smtp=False
                )
                ready_jobs.append((cfg, password, access_token))
            except EmailConfigError as e:
                account_errors.append(
                    {
                        "config_id": str(cfg.id),
                        "label": cfg.label or "Principal",
                        "error": str(e),
                    }
                )
            except Exception as e:
                account_errors.append(
                    {
                        "config_id": str(cfg.id),
                        "label": cfg.label or "Principal",
                        "error": str(e),
                    }
                )

        if not ready_jobs:
            return {"messages": [], "account_errors": account_errors, "has_more": False, "offset": offset, "limit": limit}

        results = await asyncio.gather(
            *[
                asyncio.to_thread(
                    EmailClient.fetch_messages,
                    cfg,
                    password,
                    folder,
                    per_account_limit,
                    0,
                    access_token,
                )
                for cfg, password, access_token in ready_jobs
            ],
            return_exceptions=True,
        )

        combined: List[Dict[str, Any]] = []
        for (cfg, _, _), res in zip(ready_jobs, results):
            if isinstance(res, Exception):
                account_errors.append(
                    {
                        "config_id": str(cfg.id),
                        "label": cfg.label or "Principal",
                        "error": str(res),
                    }
                )
            else:
                for msg in res:
                    combined.append(_enrich_message(msg, cfg))

        combined.sort(key=lambda m: m.get("timestamp", ""), reverse=True)
        page_slice = combined[offset : offset + limit]
        has_more = len(combined) > offset + limit
        return {
            "messages": page_slice,
            "account_errors": account_errors,
            "has_more": has_more,
            "offset": offset,
            "limit": limit,
        }

    cfg_uuid = _parse_optional_uuid(config_id)
    config = await get_user_email_config(uid, db, cfg_uuid)
    if not config:
        raise HTTPException(status_code=404, detail="Cuenta de correo no encontrada")

    try:
        password, access_token = await resolve_email_auth(uid, config, db, for_smtp=False)
        messages = await asyncio.to_thread(
            EmailClient.fetch_messages,
            config,
            password,
            folder,
            limit + 1,
            offset,
            access_token,
        )
        has_more = len(messages) > limit
        enriched = [_enrich_message(m, config) for m in messages[:limit]]
        return {
            "messages": enriched,
            "account_errors": [],
            "has_more": has_more,
            "offset": offset,
            "limit": limit,
        }
    except EmailConfigError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch emails: {str(e)}")


@router.get("/messages/{message_uid}")
async def get_message_detail(
    message_uid: str,
    folder: str = "INBOX",
    config_id: Optional[str] = Query(default=None),
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    uid = uuid.UUID(account_id)
    cfg_uuid = _parse_optional_uuid(config_id)
    config = await get_user_email_config(uid, db, cfg_uuid)
    if not config:
        raise HTTPException(status_code=404, detail="Cuenta de correo no encontrada")

    try:
        password, access_token = await resolve_email_auth(uid, config, db, for_smtp=False)
        detail = await asyncio.to_thread(
            EmailClient.fetch_message_detail,
            config,
            password,
            folder,
            message_uid,
            access_token,
        )
        return _enrich_message(detail, config)
    except EmailConfigError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch email detail: {str(e)}")


@router.post("/send")
async def send_email(
    req: EmailSendRequest,
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    uid = uuid.UUID(account_id)
    cfg_uuid = _parse_optional_uuid(req.config_id)
    config = await get_user_email_config(uid, db, cfg_uuid)
    if not config:
        raise HTTPException(status_code=404, detail="Cuenta de correo no encontrada")

    try:
        password, access_token = await resolve_email_auth(uid, config, db, for_smtp=True)
        await asyncio.to_thread(
            EmailClient.send_email,
            config,
            password,
            req.to_email,
            req.cc_emails,
            req.subject,
            req.body,
            access_token,
        )
        return {
            "status": "success",
            "message": "Email sent successfully",
            "config_id": str(config.id),
        }
    except EmailConfigError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to send email: {str(e)}")


# ==============================================================================
# OAuth2 por Cuenta
# ==============================================================================


@router.get("/oauth/url")
async def get_oauth_url(
    config_id: Optional[str] = Query(default=None),
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    uid = uuid.UUID(account_id)
    repo = SecretRepository(db)

    cfg_uuid = _parse_optional_uuid(config_id)
    config = await get_user_email_config(uid, db, cfg_uuid) if cfg_uuid else await get_user_email_config(uid, db)

    client_id = None
    if config:
        client_id = await get_email_secret(repo, uid, config, "GOOGLE_CLIENT_ID")
    if not client_id:
        client_id = getattr(settings, "google_email_client_id", None)

    if not client_id:
        raise HTTPException(
            status_code=400, detail="Google Client ID is missing. Configure it first."
        )

    redirect_uri = f"{settings.frontend_url.rstrip('/')}/email/oauth/callback"
    state = f"{account_id}:{config_id}" if config_id else account_id
    auth_url = get_google_auth_url(client_id, redirect_uri, state)
    return {"url": auth_url}


@router.post("/oauth/callback")
async def oauth_callback(
    code: str,
    config_id: Optional[str] = Query(default=None),
    state: Optional[str] = Query(default=None),
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    uid = uuid.UUID(account_id)
    repo = SecretRepository(db)

    resolved_config_id = config_id
    if not resolved_config_id and state and ":" in state:
        parts = state.split(":", 1)
        if parts[0] == account_id and parts[1]:
            resolved_config_id = parts[1]

    cfg_uuid = _parse_optional_uuid(resolved_config_id)
    target_config = await get_user_email_config(uid, db, cfg_uuid) if cfg_uuid else None
    default_config = await get_user_email_config(uid, db)

    client_id = None
    client_secret = None
    if target_config:
        client_id = await get_email_secret(repo, uid, target_config, "GOOGLE_CLIENT_ID")
        client_secret = await get_email_secret(repo, uid, target_config, "GOOGLE_CLIENT_SECRET")
    if not client_id and default_config:
        client_id = await get_email_secret(repo, uid, default_config, "GOOGLE_CLIENT_ID")
    if not client_secret and default_config:
        client_secret = await get_email_secret(repo, uid, default_config, "GOOGLE_CLIENT_SECRET")

    client_id = client_id or getattr(settings, "google_email_client_id", None)
    client_secret = client_secret or getattr(settings, "google_email_client_secret", None)

    if not client_id or not client_secret:
        raise HTTPException(status_code=400, detail="Google Client credentials missing")

    redirect_uri = f"{settings.frontend_url.rstrip('/')}/email/oauth/callback"

    try:
        tokens = await exchange_code_for_tokens(client_id, client_secret, code, redirect_uri)
        refresh_token = tokens.get("refresh_token")
        access_token = tokens.get("access_token")

        if not access_token:
            raise ValueError("Google OAuth response did not include an access_token")

        user_email = await fetch_google_user_email(access_token)

        if target_config is None:
            existing = await list_user_email_configs(uid, db)
            target_config = UserEmailConfig(
                account_id=uid,
                label=f"Gmail ({user_email})",
                color="#ea4335",
                is_default=len(existing) == 0,
                provider="google",
                imap_server="imap.gmail.com",
                imap_port=993,
                imap_ssl=True,
                imap_user=user_email,
                smtp_server="smtp.gmail.com",
                smtp_port=465,
                smtp_ssl=True,
                smtp_user=user_email,
            )
            db.add(target_config)
            await db.flush()
        else:
            target_config.provider = "google"
            target_config.imap_server = "imap.gmail.com"
            target_config.imap_port = 993
            target_config.imap_ssl = True
            target_config.imap_user = user_email
            target_config.smtp_server = "smtp.gmail.com"
            target_config.smtp_port = 465
            target_config.smtp_ssl = True
            target_config.smtp_user = user_email
            if not target_config.label or target_config.label == "Principal":
                target_config.label = f"Gmail ({user_email})"

        await db.commit()
        await db.refresh(target_config)

        if refresh_token:
            await set_email_secret(
                repo,
                uid,
                target_config.id,
                "GOOGLE_REFRESH_TOKEN",
                refresh_token,
                "Google email OAuth Refresh Token",
            )
        await set_email_secret(
            repo,
            uid,
            target_config.id,
            "GOOGLE_ACCESS_TOKEN",
            access_token,
            "Google email OAuth Access Token",
        )
        if client_id:
            await set_email_secret(
                repo,
                uid,
                target_config.id,
                "GOOGLE_CLIENT_ID",
                client_id,
                "Google Client ID for Email",
            )
        if client_secret:
            await set_email_secret(
                repo,
                uid,
                target_config.id,
                "GOOGLE_CLIENT_SECRET",
                client_secret,
                "Google Client Secret for Email",
            )

        return {
            "status": "success",
            "message": "Google Account linked successfully",
            "email": user_email,
            "config_id": str(target_config.id),
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"OAuth exchange failed: {str(e)}")


# ==============================================================================
# IA (Resumen y Redacción)
# ==============================================================================


@router.post("/messages/{message_uid}/ai-summarize")
async def ai_summarize_email(
    message_uid: str,
    folder: str = "INBOX",
    config_id: Optional[str] = Query(default=None),
    account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    uid = uuid.UUID(account_id)
    cfg_uuid = _parse_optional_uuid(config_id)
    config = await get_user_email_config(uid, db, cfg_uuid)
    if not config:
        raise HTTPException(status_code=404, detail="Cuenta de correo no encontrada")

    try:
        password, access_token = await resolve_email_auth(uid, config, db, for_smtp=False)
        detail = await asyncio.to_thread(
            EmailClient.fetch_message_detail,
            config,
            password,
            folder,
            message_uid,
            access_token,
        )

        body_text = detail.get("text", "")
        summary = await summarize_email_body(body_text, uid)
        return {"summary": summary}
    except EmailConfigError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI Summarization failed: {str(e)}")


@router.post("/ai-draft")
async def ai_draft_email(
    req: AIDraftRequest, account_id: str = Depends(get_current_account_id)
):
    try:
        draft = await draft_email_response(
            req.instructions, req.original_body, req.original_subject, uuid.UUID(account_id)
        )
        return {"draft": draft}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI Drafting failed: {str(e)}")
