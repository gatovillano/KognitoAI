# api/public_api.py

"""
API Pública KAI - Compatible con OpenAI

Endpoints para uso de API keys y chat completions compatibles con OpenAI.
"""

import logging
import time
import uuid
import json
import secrets
import hashlib
from datetime import datetime, timedelta, timezone
from typing import List, Dict, Any, Optional, Union
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.dependencies import get_db_session
from core.api_key_model import ApiKey
from core.beta_model_allowlist import (
    BETA_MODEL_ALIAS,
    BetaModelNotAllowed,
    BetaModelNotConfigured,
    get_beta_allowed_models,
    resolve_beta_model,
)
from core.llm_manager import get_beta_llm, get_beta_llm_for_admin
from core.beta_gateway_config import load_beta_gateway_config
from core.prompts import KAI_SYSTEM_PROMPT
from utils.security import oauth2_scheme_optional

logger = logging.getLogger(__name__)
router = APIRouter()

# --- API Key Pydantic Models ---

class ApiKeyCreate(BaseModel):
    """Modelo para crear una nueva API Key"""
    name: str = Field(..., min_length=1, max_length=255, description='Nombre descriptivo para la API Key')
    description: Optional[str] = Field(None, max_length=1000, description='Descripción opcional')
    expires_in_days: Optional[int] = Field(None, description='Días hasta expiración (opcional)')
    rate_limit_per_minute: int = Field(60, ge=1, le=1000, description='Límite de requests por minuto')
    rate_limit_per_hour: int = Field(1000, ge=1, le=10000, description='Límite de requests por hora')
    daily_quota: Optional[int] = Field(None, ge=1, le=100000, description='Cuota diaria del gateway beta (None = default beta vigente, nunca ilimitada)')

class ApiKeyResponse(BaseModel):
    """Modelo de respuesta para una API Key"""
    id: str
    name: str
    description: Optional[str]
    created_at: datetime
    expires_at: Optional[datetime]
    is_active: bool
    is_revoked: bool
    rate_limit_per_minute: int
    rate_limit_per_hour: int
    daily_quota: Optional[int] = None
    daily_usage: int = 0
    key: Optional[str] = None

class ApiKeyListResponse(BaseModel):
    """Modelo de respuesta para lista de API Keys"""
    data: List[ApiKeyResponse]
    total: int

# --- OpenAI Compatibility Models ---

class ChatCompletionMessage(BaseModel):
    role: str
    content: str
    name: Optional[str] = None
    tool_calls: Optional[List[Dict[str, Any]]] = None

class ChatCompletionRequest(BaseModel):
    model: str
    messages: List[ChatCompletionMessage]
    temperature: Optional[float] = 0.7
    top_p: Optional[float] = 1.0
    n: Optional[int] = 1
    stream: Optional[bool] = False
    stop: Optional[Union[str, List[str]]] = None
    max_tokens: Optional[int] = None
    presence_penalty: Optional[float] = 0.0
    frequency_penalty: Optional[float] = 0.0
    user: Optional[str] = None

class ChatCompletionChoice(BaseModel):
    index: int
    message: ChatCompletionMessage
    finish_reason: Optional[str] = "stop"

class ChatCompletionUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

class ChatCompletionResponse(BaseModel):
    id: str = Field(default_factory=lambda: f"chatcmpl-{uuid.uuid4()}")
    object: str = "chat.completion"
    created: int = Field(default_factory=lambda: int(time.time()))
    model: str
    choices: List[ChatCompletionChoice]
    usage: Optional[ChatCompletionUsage] = None

# --- Helper Functions ---

def generate_api_key() -> str:
    """
    Genera una API key compatible con OpenAI.
    Formato: sk-kaito-XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX
    """
    random_part = secrets.token_hex(24)
    return f"sk-kaito-{random_part}"

def hash_api_key(api_key: str) -> str:
    """Hash de una API key para almacenamiento seguro"""
    return hashlib.sha256(api_key.encode()).hexdigest()

def verify_api_key(plain_key: str, hashed_key: str) -> bool:
    """Verifica una API key contra su hash"""
    return hashlib.sha256(plain_key.encode()).hexdigest() == hashed_key

# --- Endpoints for API Key management ---

@router.get("/api-keys", response_model=ApiKeyListResponse, summary="Listar API Keys")
async def list_api_keys(
    account_id: str = Depends(oauth2_scheme_optional),
    db: AsyncSession = Depends(get_db_session)
):
    """Lista todas las API Keys del usuario autenticado"""
    if not account_id:
        raise HTTPException(status_code=401, detail="Autenticación requerida")
    
    result = await db.execute(
        select(ApiKey).where(
            ApiKey.account_id == uuid.UUID(account_id),
            ApiKey.is_revoked == False
        )
    )
    keys = result.scalars().all()
    
    data = [
        ApiKeyResponse(
            id=str(k.id),
            name=k.name,
            description=k.description,
            created_at=k.created_at,
            expires_at=k.expires_at,
            is_active=k.is_active,
            is_revoked=k.is_revoked,
            rate_limit_per_minute=k.rate_limit_per_minute,
            rate_limit_per_hour=k.rate_limit_per_hour,
            daily_quota=k.daily_quota,
            daily_usage=k.daily_usage or 0
        )
        for k in keys
    ]
    return ApiKeyListResponse(data=data, total=len(keys))

@router.post("/api-keys", response_model=ApiKeyResponse, summary="Crear API Key")
async def create_api_key(
    key_data: ApiKeyCreate,
    account_id: str = Depends(oauth2_scheme_optional),
    db: AsyncSession = Depends(get_db_session)
):
    """Crea una nueva API Key"""
    if not account_id:
        raise HTTPException(status_code=401, detail="Autenticación requerida")
    
    plain_key = generate_api_key()
    hashed_key = hash_api_key(plain_key)
    
    expires_at = None
    if key_data.expires_in_days:
        expires_at = datetime.now(timezone.utc) + timedelta(days=key_data.expires_in_days)
        
    db_key = ApiKey(
        name=key_data.name,
        hashed_key=hashed_key,
        account_id=uuid.UUID(account_id),
        description=key_data.description,
        expires_at=expires_at,
        rate_limit_per_minute=key_data.rate_limit_per_minute,
        rate_limit_per_hour=key_data.rate_limit_per_hour,
        daily_quota=key_data.daily_quota if key_data.daily_quota is not None else settings.beta_daily_quota_default
    )
    db.add(db_key)
    await db.commit()
    await db.refresh(db_key)
    
    return ApiKeyResponse(
        id=str(db_key.id),
        name=db_key.name,
        description=db_key.description,
        created_at=db_key.created_at,
        expires_at=db_key.expires_at,
        is_active=db_key.is_active,
        is_revoked=db_key.is_revoked,
        rate_limit_per_minute=db_key.rate_limit_per_minute,
        rate_limit_per_hour=db_key.rate_limit_per_hour,
        daily_quota=db_key.daily_quota,
        daily_usage=db_key.daily_usage or 0,
        key=plain_key
    )

@router.delete("/api-keys/{key_id}", summary="Revocar API Key")
async def revoke_api_key(
    key_id: str,
    account_id: str = Depends(oauth2_scheme_optional),
    db: AsyncSession = Depends(get_db_session)
):
    """Revoca una API Key"""
    if not account_id:
        raise HTTPException(status_code=401, detail="Autenticación requerida")
        
    result = await db.execute(
        select(ApiKey).where(
            ApiKey.id == uuid.UUID(key_id),
            ApiKey.account_id == uuid.UUID(account_id)
        )
    )
    api_key = result.scalar_one_or_none()
    
    if not api_key:
        raise HTTPException(status_code=404, detail="API Key no encontrada")
        
    api_key.is_revoked = True
    await db.commit()
    
    return {"message": "API Key revocada exitosamente"}

# --- Dependency: gateway público beta (Candado 3, fail-closed) ---

def _seconds_until_utc_midnight() -> int:
    now = datetime.now(timezone.utc)
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((midnight - now).total_seconds()))


async def _consume_daily_quota(db: AsyncSession, api_key_id, quota_default: Optional[int] = None) -> None:
    """Consume 1 unidad de cuota diaria de forma atómica (Candado 3).

    Debe llamarse ANTES de construir/invocar el LLM. Si la cuota está
    excedida levanta 429 sin tocar el proveedor. El reset diario es por
    fecha UTC persistida en la fila (usage_date), no en memoria.

    B2: una fila legacy con daily_quota NULL NUNCA es ilimitada. Su cuota
    efectiva es coalesce(daily_quota, quota_default) — el default beta
    vigente (config efectiva o settings.beta_daily_quota_default) — y el
    consumo es atómico en un solo UPDATE ... WHERE usage < cuota_efectiva.
    """
    from datetime import date as _date

    today = datetime.now(timezone.utc).date()
    # Reset perezoso si el contador es de otro día (atómico en el UPDATE).
    await db.execute(
        update(ApiKey)
        .where(ApiKey.id == api_key_id, ApiKey.usage_date != today)
        .values(daily_usage=0, usage_date=today)
    )
    # Cuota efectiva acotada (B2): NULL -> default beta, nunca ilimitada.
    _quota_default = quota_default
    if _quota_default is None:
        _quota_default = getattr(settings, "beta_daily_quota_default", None)
    try:
        _quota_default = int(_quota_default) if _quota_default is not None else 100
    except (TypeError, ValueError):
        _quota_default = 100
    if _quota_default < 1:
        _quota_default = 100
    _effective_quota = func.coalesce(ApiKey.daily_quota, _quota_default)
    result = await db.execute(
        update(ApiKey)
        .where(
            ApiKey.id == api_key_id,
            ApiKey.is_revoked == False,
            ApiKey.is_active == True,
            ApiKey.daily_usage < _effective_quota,
        )
        .values(daily_usage=ApiKey.daily_usage + 1, usage_date=today)
        .returning(ApiKey.daily_usage, ApiKey.daily_quota)
    )
    row = result.first()
    if row is None:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Daily quota exceeded for this API key",
            headers={"Retry-After": str(_seconds_until_utc_midnight())},
        )
    await db.commit()


async def get_beta_api_key(
    request: Request,
    token: Optional[str] = Depends(oauth2_scheme_optional),
    db: AsyncSession = Depends(get_db_session),
) -> ApiKey:
    """Autenticación ESTRICTA del gateway público beta.

    Solo acepta ApiKey propia (Bearer sk-... o X-API-Key). Sin JWT, sin
    X-Internal-API-Key y sin fallback a ninguna cuenta del sistema:
    cualquier otro camino es 401/403 y el LLM nunca se invoca.
    Devuelve la fila ApiKey para que el endpoint consuma cuota sobre ella.
    """
    api_key_plain = None
    if token and token.startswith("sk-"):
        api_key_plain = token
    else:
        api_key_plain = request.headers.get("X-API-Key")

    if not api_key_plain:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing API key. Use Authorization: Bearer <api_key> or X-API-Key.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    hashed = hash_api_key(api_key_plain)
    result = await db.execute(
        select(ApiKey).where(
            ApiKey.hashed_key == hashed,
            ApiKey.is_revoked == False,
            ApiKey.is_active == True,
        )
    )
    db_key = result.scalar_one_or_none()
    if db_key is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API key",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if db_key.expires_at and db_key.expires_at < datetime.now(timezone.utc):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="API Key expirada")

    db_key.last_used_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(db_key)
    return db_key


# --- OpenAI Compatibility Endpoints ---

async def openai_streaming_generator(llm, messages, model_name):
    """Generador para streaming OpenAI-compatible"""
    id = f"chatcmpl-{uuid.uuid4()}"
    created = int(time.time())
    
    try:
        async for chunk in llm.astream(messages):
            content = ""
            if hasattr(chunk, "content"):
                content = chunk.content
            elif isinstance(chunk, str):
                content = chunk
                
            if not content:
                continue
                
            delta = {"content": content}
            chunk_resp = {
                "id": id,
                "object": "chat.completion.chunk",
                "created": created,
                "model": model_name,
                "choices": [
                    {
                        "index": 0,
                        "delta": delta,
                        "finish_reason": None
                    }
                ]
            }
            yield f"data: {json.dumps(chunk_resp)}\n\n"
            
        yield "data: [DONE]\n\n"
    except Exception as e:
        logger.error(f"Error in OpenAI streaming: {e}", exc_info=True)
        yield f'data: {{"error": {{"message": "{str(e)}", "type": "internal_error"}}}}\n\n'
        yield "data: [DONE]\n\n"

@router.post("/v1/chat/completions", summary="OpenAI-compatible Chat Completions")
async def chat_completions(
    request: ChatCompletionRequest,
    beta_key: ApiKey = Depends(get_beta_api_key),
    db: AsyncSession = Depends(get_db_session),
):
    """Gateway público beta (Candados 3 y 5): fail-closed, sin fallback.

    Orden obligatorio: 0) allowlist T3 del modelo pedido, 1) cuota
    diaria atómica, 2) proveedor beta, 3) invocación LLM. Si el modelo
    no está aprobado, la cuota se excede o no hay proveedor beta, el
    LLM nunca se construye ni se invoca.
    """
    # 0) Config efectiva + allowlist T3 (Candado 5) ANTES de cuota/LLM.
    #    La config efectiva sale de DB(admin) > entorno > cuenta admin Kilo
    #    (load_beta_gateway_config). Sin modelo/allowlist efectiva -> 503.
    #    Modelo no permitido -> 400 sin consumir cuota ni tocar el proveedor.
    _beta_cfg = await load_beta_gateway_config(db)
    if not _beta_cfg.llm_model or not _beta_cfg.allowed_models:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Beta model allowlist not configured",
        )
    try:
        served_model = resolve_beta_model(
            request.model,
            allowed_models=_beta_cfg.allowed_models,
            configured_model=_beta_cfg.llm_model,
        )
    except BetaModelNotConfigured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Beta model allowlist not configured",
        )
    except BetaModelNotAllowed:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Model not allowed for beta gateway",
        )

    # 1) Cuota diaria ANTES de tocar el LLM (429 si excedida).
    await _consume_daily_quota(db, beta_key.id, quota_default=_beta_cfg.daily_quota_default)

    # 2) Proveedor beta Kilo (dedicado o cuenta administradora).
    #    Sin clave Kilo efectiva -> 503, nunca la clave global de Google.
    llm = await get_beta_llm_for_admin(db, config=_beta_cfg)
    if llm is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Beta LLM provider not configured",
        )

    langchain_messages = []
    has_system = any(m.role == "system" for m in request.messages)
    if not has_system:
        langchain_messages.append(("system", KAI_SYSTEM_PROMPT))

    for msg in request.messages:
        role = msg.role
        if role == "assistant":
            role = "ai"
        elif role == "user":
            role = "human"
        langchain_messages.append((role, msg.content))

    # served_model ya fue resuelto y aprobado por la allowlist T3 (paso 0).

    if request.stream:
        return StreamingResponse(
            openai_streaming_generator(llm, langchain_messages, served_model),
            media_type="text/event-stream",
        )

    try:
        response = await llm.ainvoke(langchain_messages)
    except Exception as e:
        logger.error("Beta LLM invocation failed", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Beta LLM provider error",
        )

    content = response.content if hasattr(response, "content") else str(response)
    return ChatCompletionResponse(
        model=served_model,
        choices=[
            ChatCompletionChoice(
                index=0,
                message=ChatCompletionMessage(role="assistant", content=content)
            )
        ],
        usage=ChatCompletionUsage()
    )


@router.get("/v1/models", summary="OpenAI-compatible Models List")
async def list_models(beta_key: ApiKey = Depends(get_beta_api_key), db: AsyncSession = Depends(get_db_session)):
    """Lista SOLO los modelos aprobados por la allowlist T3 (Candado 5).

    Sin allowlist efectiva responde 503 (fail-closed): nunca se listan
    modelos globales ni preferencias del usuario.
    """
    _beta_cfg = await load_beta_gateway_config(db)
    allowed = _beta_cfg.allowed_models or get_beta_allowed_models()
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Beta model allowlist not configured",
        )
    created = int(time.time())
    models = [
        {
            "id": model_id,
            "object": "model",
            "created": created,
            "owned_by": "kognito-beta",
        }
        for model_id in allowed
    ]
    models.append({
        "id": BETA_MODEL_ALIAS,
        "object": "model",
        "created": created,
        "owned_by": "kognito",
    })
    return {"object": "list", "data": models}
