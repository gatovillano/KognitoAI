# api/auth.py

import os
import logging
import uuid
import random
import json
import hmac
import hashlib
import time
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any

from fastapi import APIRouter, HTTPException, Depends, status, Form, Request
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field, EmailStr
import httpx

from core.api_key_service import ensure_default_beta_api_key
from core.config import settings
from core.database import SessionLocal, Account, PlatformIdentity, VerificationCode, is_first_real_account
from core.repositories.account_repository import AccountRepository
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from utils.security import get_password_hash, verify_password, create_access_token, get_current_account_id, get_current_active_account, oauth2_scheme
from core.dependencies import get_db_session
from utils.limiter import limiter
from api.invitations import redeem_invitation, require_valid_invite_token

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

router = APIRouter()

# get_db eliminado en favor de core.dependencies.get_db_session

api_key_header = APIKeyHeader(name="X-Internal-API-Key", auto_error=False) # type: ignore

async def get_internal_api_key(
    x_internal_api_key: Optional[str] = Depends(api_key_header)
) -> str:
    """
    Dependencia para validar una clave API interna para comunicación entre servicios.
    Requiere que la clave 'X-Internal-API-Key' coincida en tiempo constante con
    'settings.internal_api_key_for_bot'. Fail-closed si la clave configurada está vacía.
    """
    expected_key = settings.internal_api_key_for_bot
    if (
        expected_key
        and x_internal_api_key
        and hmac.compare_digest(x_internal_api_key, expected_key)
    ):
        return x_internal_api_key
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Clave API Interna inválida o ausente."
    )

def _validate_telegram_init_data(init_data: str) -> Optional[Dict[str, Any]]:
    """Valida los datos de inicialización de una Telegram WebApp."""
    if not settings.telegram_bot_token: return None
    try:
        decoded_data = unquote(init_data)
        parsed_data = parse_qs(decoded_data)
        if "hash" not in parsed_data: return None

        data_check_string_parts = []
        for key, value in sorted(parsed_data.items()):
            if key != "hash":
                data_check_string_parts.append(f"{key}={value[0]}")
        data_check_string = "\n".join(data_check_string_parts)

        secret_key = hmac.new("WebAppData".encode(), settings.telegram_bot_token.encode(), hashlib.sha256).digest()
        calculated_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()

        if hmac.compare_digest(calculated_hash, parsed_data["hash"][0]):
            user_str = parsed_data.get("user", [None])[0]
            if user_str:
                return json.loads(user_str)
        return None
    except Exception as e:
        logger.error(f"Error validando initData: {e}")
        return None

async def get_validated_user_id(initData: str = Form(...)) -> int:
    """Dependencia para obtener el ID de usuario de Telegram validado desde `initData`."""
    user_data = _validate_telegram_init_data(initData)
    if not user_data:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Datos de inicialización inválidos o ausentes.")
    return int(user_data["id"])

class RegisterRequest(BaseModel):
    """Define la estructura de datos para una solicitud de registro."""
    email: EmailStr
    password: str = Field(..., min_length=8)
    name: Optional[str] = None
    # Beta cerrada: requerido si ALLOW_OPEN_REGISTRATION=false. Nunca se loguea.
    invite_token: Optional[str] = None

class LoginRequest(BaseModel):
    """Define la estructura de datos para una solicitud de inicio de sesión."""
    email: EmailStr
    password: str

class TokenResponse(BaseModel):
    """Define la estructura de datos para la respuesta del token de autenticación."""
    access_token: str
    token_type: str = "bearer"

class RegisterResponse(TokenResponse):
    """Define la estructura de datos para la respuesta de registro, incluyendo un mensaje."""
    message: str
    api_key: Optional[str] = None
    beta_api_key_created: Optional[bool] = None

class TelegramLoginRequest(BaseModel):
    """Define la estructura de datos para una solicitud de login de Telegram."""
    id: int
    first_name: str
    last_name: Optional[str] = None
    username: Optional[str] = None
    photo_url: Optional[str] = None
    auth_date: int
    hash: str


# --- Endpoints de Email/Pass y Social Login ---
@router.post("/auth/register", response_model=RegisterResponse, status_code=status.HTTP_201_CREATED, summary="Registrar con email/pass")
@limiter.limit("5/minute")
async def register_user(request: Request, register_data: RegisterRequest, db: AsyncSession = Depends(get_db_session)):
    """Registra una nueva cuenta de usuario con email y contraseña.

    Beta cerrada: si ALLOW_OPEN_REGISTRATION=false se exige invitación
    single-use válida para el mismo email, excepto para la primera cuenta
    real del sistema, que nace administradora sin invitación (no hay
    asistente de instalación). El token se consume en la misma transacción
    que crea la cuenta (redeem atómico); si falla, rollback + 403 genérico
    (sin enumerar el motivo).
    """
    existing_account_result = await db.execute(select(Account).where(Account.email == register_data.email))
    if existing_account_result.scalars().first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Ya existe una cuenta con este correo electrónico.")

    # Primera cuenta real = administradora. El advisory lock serializa
    # las altas concurrentes dentro de esta misma transacción.
    is_first = await is_first_real_account(db)
    invite_required = not settings.allow_open_registration and not is_first
    if invite_required:
        require_valid_invite_token(register_data.invite_token)

    new_account = Account(
        email=register_data.email,
        hashed_password=get_password_hash(register_data.password),
        name=register_data.name or register_data.email.split('@')[0],
        username=register_data.name or register_data.email.split('@')[0], # Usar el nombre proporcionado o parte del email como username
        is_admin=is_first
    )
    db.add(new_account)
    await db.flush()

    if invite_required:
        redeemed = await redeem_invitation(
            db,
            token_plain=register_data.invite_token,
            email=register_data.email,
            account_id=new_account.id,
        )
        if not redeemed:
            await db.rollback()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invitación inválida o expirada.",
            )

    provisioned_api_key = await ensure_default_beta_api_key(db, new_account.id)

    await db.commit()
    await db.refresh(new_account)
    access_token = create_access_token(data={"sub": str(new_account.id)})
    resp_kwargs: Dict[str, Any] = {
        "access_token": access_token,
        "message": "¡Registro exitoso! Ya puedes iniciar sesión.",
    }
    if provisioned_api_key is not None:
        resp_kwargs["api_key"] = provisioned_api_key
        resp_kwargs["beta_api_key_created"] = True
    return RegisterResponse(**resp_kwargs)

@router.post(
    "/auth/login",
    response_model=TokenResponse,
    summary="Iniciar sesión con email/pass",
    openapi_extra={
        "requestBody": {
            "content": {
                "application/json": {
                    "schema": {
                        "properties": {
                            "email": {"type": "string", "format": "email"},
                            "username": {"type": "string"},
                            "password": {"type": "string"}
                        },
                        "required": ["password"]
                    }
                },
                "application/x-www-form-urlencoded": {
                    "schema": {
                        "properties": {
                            "email": {"type": "string"},
                            "username": {"type": "string"},
                            "password": {"type": "string"}
                        },
                        "required": ["password"]
                    }
                }
            }
        }
    }
)
@limiter.limit("10/minute")
async def login_for_access_token(request: Request, db: AsyncSession = Depends(get_db_session)):
    """Inicia sesión con email/username y contraseña, soportando JSON y Form data."""
    content_type = request.headers.get("content-type", "")
    email = None
    username = None
    password = None

    if "application/x-www-form-urlencoded" in content_type:
        form_data = await request.form()
        email = form_data.get("email")
        username = form_data.get("username")
        password = form_data.get("password")
    else:
        try:
            body = await request.json()
            if isinstance(body, dict):
                email = body.get("email")
                username = body.get("username")
                password = body.get("password")
        except Exception:
            pass

    login_identifier = email or username

    if not login_identifier or not password:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Se requiere correo electrónico (o nombre de usuario) y contraseña."
        )

    # Buscar por email o username
    account_result = await db.execute(
        select(Account).where(
            (Account.email == login_identifier) | (Account.username == login_identifier)
        )
    )
    account = account_result.scalars().first()
    
    if not account or not account.hashed_password or not verify_password(password, account.hashed_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Email/username o contraseña incorrectos.")

    access_token = create_access_token(data={"sub": str(account.id)})
    return TokenResponse(access_token=access_token)

def verify_telegram_hash(data: TelegramLoginRequest, bot_token: str) -> bool:
    """Verifica el hash de los datos de login de Telegram (método Login Widget oficial)."""
    data_dict = data.dict(exclude={'hash'})
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(data_dict.items()) if v is not None)
    # Para Telegram Login Widget oficial, la clave secreta es SHA256 del bot token
    secret_key = hashlib.sha256(bot_token.encode()).digest()
    calculated_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(calculated_hash, data.hash)





@router.post("/auth/telegram/callback", response_model=TokenResponse, summary="Callback de autenticación de Telegram")
@limiter.limit("10/minute")
async def handle_telegram_login(request: Request, login_data: TelegramLoginRequest, db: AsyncSession = Depends(get_db_session)):
    """Maneja el callback de autenticación social de Telegram, crea o vincula la cuenta y devuelve un token."""
    logger.warning("--- /api/auth/telegram/callback endpoint has been hit! ---")
    if not settings.telegram_bot_token: raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Autenticación de Telegram no configurada.")

    logger.info("Telegram login callback recibido (telegram_id=%s)", login_data.id)
    data_dict = login_data.dict(exclude={'hash'})
    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(data_dict.items()) if v is not None)
    secret_key = hashlib.sha256(settings.telegram_bot_token.encode()).digest()
    calculated_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()

    if not verify_telegram_hash(login_data, settings.telegram_bot_token): raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Hash de Telegram inválido.")
    if time.time() - login_data.auth_date > 300: raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Datos de autenticación expirados.")

    repo = AccountRepository(db)
    account = await repo.get_account_by_telegram_id(login_data.id)
    if account is None:
        # Beta cerrada (fail-closed): Telegram nunca crea cuentas. La cuenta
        # se crea solo con correo + invitación; Telegram se enlaza después
        # desde Configuración > Seguridad. Solo con registro abierto
        # (desarrollo local) se mantiene el alta automática histórica.
        if not settings.allow_open_registration:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Primero crea tu cuenta con correo electrónico e invitación, luego enlaza Telegram desde Configuración > Seguridad.",
            )
        account, _ = await repo.get_or_create_account_from_platform_id(
            platform='telegram',
            platform_user_id=str(login_data.id),
            first_name=login_data.first_name,
            last_name=login_data.last_name,
            username=login_data.username
        )

    access_token = create_access_token(data={"sub": str(account.id)})
    return TokenResponse(access_token=access_token)

class TelegramLinkStatusResponse(BaseModel):
    """Estado del enlace de Telegram de la cuenta autenticada."""
    linked: bool
    telegram_id: Optional[str] = None


@router.get("/auth/telegram/status", response_model=TelegramLinkStatusResponse, summary="Estado del enlace de Telegram")
async def telegram_link_status(
    current_account: Account = Depends(get_current_active_account),
    db: AsyncSession = Depends(get_db_session),
):
    """Indica si la cuenta actual ya tiene Telegram enlazado."""
    stmt = select(PlatformIdentity).where(
        PlatformIdentity.platform == 'telegram',
        PlatformIdentity.account_id == current_account.id,
    )
    identity = (await db.execute(stmt)).scalars().first()
    if identity:
        return TelegramLinkStatusResponse(linked=True, telegram_id=str(identity.platform_user_id))
    return TelegramLinkStatusResponse(linked=False)


@router.post("/auth/telegram/link", response_model=TelegramLinkStatusResponse, summary="Enlazar Telegram a la cuenta actual")
@limiter.limit("5/minute")
async def link_telegram(
    request: Request,
    login_data: TelegramLoginRequest,
    current_account: Account = Depends(get_current_active_account),
    db: AsyncSession = Depends(get_db_session),
):
    """Enlaza el Telegram verificado (Login Widget) a la cuenta con sesión.

    Requiere sesión iniciada: un Telegram sin cuenta no se enlaza a nada y
    un Telegram ya enlazado a otra cuenta responde 409. Reenlazar el mismo
    Telegram a la misma cuenta es idempotente.
    """
    if not settings.telegram_bot_token:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Autenticación de Telegram no configurada.")
    if not verify_telegram_hash(login_data, settings.telegram_bot_token):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Hash de Telegram inválido.")
    if time.time() - login_data.auth_date > 300:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Datos de autenticación expirados. Vuelve a intentarlo.")

    stmt = select(PlatformIdentity).where(
        PlatformIdentity.platform == 'telegram',
        PlatformIdentity.platform_user_id == str(login_data.id),
    )
    identity = (await db.execute(stmt)).scalars().first()
    if identity:
        if str(identity.account_id) != str(current_account.id):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Este Telegram ya está enlazado a otra cuenta.")
        return TelegramLinkStatusResponse(linked=True, telegram_id=str(identity.platform_user_id))

    db.add(PlatformIdentity(
        account_id=current_account.id,
        platform='telegram',
        platform_user_id=str(login_data.id),
    ))
    await db.commit()
    return TelegramLinkStatusResponse(linked=True, telegram_id=str(login_data.id))


# --- Endpoints de Login con Código (Legado y Específico de Telegram) ---
class AuthRequestCode(BaseModel):
    """Define la estructura para solicitar un código de verificación."""
    identifier: str

class AuthVerifyCode(BaseModel):
    """Define la estructura para verificar un código y obtener un token."""
    identifier: str
    code: str



@router.post("/auth/request-code", summary="Solicitar código de verificación")
@limiter.limit("3/minute")
async def request_verification_code(request: Request, request_data: AuthRequestCode, db: AsyncSession = Depends(get_db_session)):
    """Busca al usuario, genera un código, lo guarda en la BD y lo envía a Telegram vía HTTP."""
    repo = AccountRepository(db)
    identity = await repo.find_telegram_identity(request_data.identifier)
    if not identity:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"No se encontró usuario con identificador '{request_data.identifier}'.")
    
    telegram_id = int(identity.platform_user_id)
    account_id = identity.account_id

    # Genera el código y la fecha de expiración
    code = str(random.randint(100000, 999999))
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=10)

    # Guarda el código en la base de datos primero
    new_code = VerificationCode(account_id=account_id, code=code, expires_at=expires_at)
    db.add(new_code)
    await db.commit()

    # Ahora, intenta enviar el mensaje haciendo una llamada HTTP al servicio del bot
    telegram_service_url = f"{settings.telegram_bot_url}/internal/send-message"
    message_payload = {
        "chat_id": telegram_id,
        "text": f"Tu código de acceso para Kognito es: <b>{code}</b>"
    }

    try:
        async with httpx.AsyncClient() as client:
            headers = {
                "X-Internal-API-Key": settings.internal_api_key_for_bot,
                "Content-Type": "application/json"
            }
            response = await client.post(telegram_service_url, json=message_payload, headers=headers, timeout=10)
            response.raise_for_status()  # Lanza un error para respuestas 4xx o 5xx
        
        logger.info(f"Petición de envío de código a {telegram_service_url} exitosa para chat_id {telegram_id}")
        return {"message": "Código de verificación enviado a tu chat de Telegram."}
    
    except httpx.RequestError as e:
        logger.error(f"Error de red al contactar el servicio de Telegram en '{telegram_service_url}': {e}", exc_info=True)
        raise HTTPException(status_code=503, detail="Servicio de mensajería no disponible.")
    except httpx.HTTPStatusError as e:
        logger.error(f"El servicio de Telegram devolvió un error {e.response.status_code}: {e.response.text}", exc_info=True)
        raise HTTPException(status_code=500, detail="Fallo al enviar el mensaje a través del servicio interno.")

@router.post("/auth/verify-code", response_model=TokenResponse, summary="Verificar código")
@limiter.limit("10/minute")
async def verify_code_and_get_token(request: Request, request_data: AuthVerifyCode, db: AsyncSession = Depends(get_db_session)):
    """Verifica un código contra la BD y devuelve un token si es válido."""
    repo = AccountRepository(db)
    identity = await repo.find_telegram_identity(request_data.identifier)
    if not identity:
        raise HTTPException(status_code=404, detail="No se pudo encontrar la cuenta asociada.")

    # Busca el código en la base de datos
    stmt = select(VerificationCode).where(
        VerificationCode.account_id == identity.account_id,
        VerificationCode.code == request_data.code,
        VerificationCode.expires_at > datetime.now(timezone.utc)
    ).order_by(VerificationCode.created_at.desc())
    
    result = await db.execute(stmt)
    valid_code = result.scalars().first()

    if not valid_code:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Código incorrecto o expirado.")

    # Si el código es válido, lo eliminamos para que no se pueda reusar
    await db.delete(valid_code)
    await db.commit()

    # Creamos el token de acceso
    access_token = create_access_token(data={"sub": str(identity.account_id)})

    # DEBUG: Log token generation
    if settings.debug_mode:
        logger.warning(f"🔑 Token generado para account_id: {identity.account_id}")

        # Verificar inmediatamente el token generado
        from utils.security import decode_access_token
        test_decode = decode_access_token(access_token)

    return TokenResponse(access_token=access_token)

@router.post("/auth/refresh-token", response_model=TokenResponse, summary="Refrescar token")
async def refresh_token(current_account_id: str = Depends(get_current_account_id)):
    """Genera un nuevo token para el usuario actual (útil cuando hay problemas de JWT)."""
    access_token = create_access_token(data={"sub": current_account_id})
    return TokenResponse(access_token=access_token)

def _verify_debug_access(request: Request):
    """Verifica que debug_mode esté activado y la IP esté en la lista blanca (solo localhost/VPN)."""
    if not settings.debug_mode:
        raise HTTPException(status_code=404, detail="Endpoint no disponible")
    
    client_ip = request.client.host if request.client else ""
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        client_ip = forwarded.split(",")[0].strip()
    
    allowed_ips = os.getenv("DEBUG_ALLOWED_IPS", "127.0.0.1,::1,localhost").split(",")
    allowed_ips = [ip.strip() for ip in allowed_ips if ip.strip()]
    
    if client_ip not in allowed_ips:
        raise HTTPException(status_code=404, detail="Endpoint no disponible")

@router.get("/auth/debug-token", summary="Debug token (solo en modo debug)")
async def debug_token(request: Request, token: str = Depends(oauth2_scheme)):
    """Endpoint para debuggear problemas de JWT (solo disponible en modo debug)."""
    _verify_debug_access(request)

    try:
        from utils.security import decode_access_token
        account_id = decode_access_token(token)
        return {
            "token_valid": account_id is not None,
            "account_id": account_id,
            "jwt_secret_key_prefix": (settings.jwt_secret_key[:10] + "...") if settings.jwt_secret_key else "None",
            "debug_mode": settings.debug_mode
        }
    except Exception as e:
        return {
            "token_valid": False,
            "error": str(e),
            "jwt_secret_key_prefix": (settings.jwt_secret_key[:10] + "...") if settings.jwt_secret_key else "None",
            "debug_mode": settings.debug_mode
        }

@router.post("/auth/emergency-token", response_model=TokenResponse, summary="Token de emergencia (solo debug)")
async def emergency_token(request: Request, telegram_id: str, db: AsyncSession = Depends(get_db_session)):
    """Genera un token de emergencia para un usuario de Telegram (solo en modo debug)."""
    _verify_debug_access(request)

    try:
        # Buscar la cuenta de Telegram
        repo = AccountRepository(db)
        account = await repo.get_account_by_telegram_id(int(telegram_id)) # Se necesita Account, no PlatformIdentity

        if not account:
            raise HTTPException(status_code=404, detail="Usuario de Telegram no encontrado")

        # Generar nuevo token
        access_token = create_access_token(data={"sub": str(account.id)})
        return TokenResponse(access_token=access_token)

    except Exception as e:
        logger.error(f"Error generando token de emergencia: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Error generando token")

@router.get("/auth/clear-tokens", summary="Limpiar tokens del frontend (solo debug)")
async def clear_frontend_tokens(request: Request):
    """Endpoint para indicar al frontend que limpie sus tokens (solo en modo debug)."""
    _verify_debug_access(request)

    return {
        "action": "clear_tokens",
        "message": "Limpia localStorage.removeItem('authToken') y localStorage.removeItem('access_token')",
        "jwt_secret_prefix": (settings.jwt_secret_key[:10] + "...") if settings.jwt_secret_key else "None",
        "timestamp": datetime.now(timezone.utc).isoformat()
    }

@router.post("/get-system-prompt")
async def get_system_prompt(user_id: int = Depends(get_validated_user_id), db: AsyncSession = Depends(get_db_session)):
    """
    Obtiene el prompt de sistema personalizado para un usuario de Telegram.
    Protegido por `initData` de Telegram.
    """
    repo = AccountRepository(db)
    account = await repo.get_account_by_telegram_id(user_id)
    if not account:
        return {"prompt": settings.default_system_prompt, "is_custom": False}

    # Asumimos que profile está cargado o accedemos directamente al atributo.
    # El atributo custom_system_prompt ahora está directamente en el modelo Account
    prompt = account.custom_system_prompt if account.custom_system_prompt else settings.default_system_prompt
    is_custom = account.custom_system_prompt is not None

    return {"prompt": prompt, "is_custom": is_custom}

@router.post("/save-system-prompt")
async def save_system_prompt(user_id: int = Depends(get_validated_user_id), system_prompt: str = Form(""), db: AsyncSession = Depends(get_db_session)):
    """
    Guarda el prompt de sistema personalizado para un usuario de Telegram.
    Protegido por `initData` de Telegram.
    """
    repo = AccountRepository(db)
    account = await repo.get_account_by_telegram_id(user_id)
    if not account:
        raise HTTPException(status_code=404, detail="No se pudo encontrar la cuenta para guardar el prompt.")

    account.custom_system_prompt = system_prompt.strip() if system_prompt.strip() else None
    await db.commit()
    return {"message": "Prompt del sistema actualizado."}