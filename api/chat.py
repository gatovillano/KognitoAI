# api/chat.py

import logging
import uuid
import re
import json
import asyncio
import os
from pathlib import Path
from typing import Annotated, Optional, AsyncGenerator, Any, List, Dict, Union
from io import BytesIO
import httpx
from fastapi import (
    APIRouter,
    HTTPException,
    Depends,
    status,
    Form,
    File,
    UploadFile,
    Query,
)
from fastapi import BackgroundTasks, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from langchain_community.chat_message_histories import PostgresChatMessageHistory
from langchain_core.messages import HumanMessage, AIMessage
from datetime import datetime, timezone  # Importar datetime y timezone

from sqlalchemy import update, Integer, cast, func, text


from utils.audio_transcriber import (
    transcribe_audio_file,
    StreamingTranscriber,
    get_whisper_model,
    AudioTranscriptionError,
    InvalidAudioFileError,
)
from utils.postgres_chat_history import (
    close_postgres_chat_message_history,
    get_postgres_history_connection_url,
)
from core.tts_manager import (
    generate_speech_streaming,
    get_tts_client,
    ELEVENLABS_DEFAULT_API_BASE,
    ELEVENLABS_DEFAULT_VOICES,
    ELEVENLABS_MODELS,
)  # Importar desde el nuevo módulo
from core.repositories.secret_repository import SecretRepository
from utils.security import (
    get_current_account_id,
    get_current_user,
    get_current_user_from_websocket_query_param,
    decode_access_token,
    oauth2_scheme_optional,
)  # Añadido decode_access_token
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, and_
from core.database import (
    SessionLocal,
    ChatThread,
    settings,
    Workspace,
    Account,
    ChatTask,
)
from core.llm_manager import get_main_llm
from skills.rag_skill.scripts.add_web_to_rag_tool import AddWebToRAGTool
from skills.search_and_research_skill.scripts.ddg_search_tool import (
    create_ddg_search_tool,
)
from core.websocket_manager import send_personal_message
from langchain_core.runnables import RunnableConfig  # Importar RunnableConfig
from core.dependencies import get_db_session  # Importar dependencia centralizada
from utils.db_session import DBSession  # Importar DBSession para tareas en background

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

router = APIRouter()

# Global registry for active chat tasks to allow cancellation
active_chat_tasks: Dict[str, Dict[str, Any]] = {}

def normalize_image_url(url_or_base64: Optional[str]) -> str:
    if not url_or_base64:
        return ""
    url_str = str(url_or_base64).strip()
    if not url_str:
        return ""
    if url_str.startswith("http://") or url_str.startswith("https://") or url_str.startswith("data:"):
        return url_str
    if url_str.startswith("iVBORw0KGgo"):
        mime = "image/png"
    elif url_str.startswith("/9j/"):
        mime = "image/jpeg"
    elif url_str.startswith("R0lGOD"):
        mime = "image/gif"
    elif url_str.startswith("UklGR"):
        mime = "image/webp"
    else:
        mime = "image/jpeg"
    return f"data:{mime};base64,{url_str}"


def persist_chat_images(account_id: str, images_data: List[str]) -> List[Dict[str, str]]:
    """
    Guarda las imágenes recibidas en el chat en disco de forma persistente.
    Retorna una lista de diccionarios con info de cada archivo:
    [{"path": "/abs/path/to/img.png", "filename": "img.png", "url": "/media/chat_images/.../img.png"}]
    """
    import base64
    from core.config import settings

    saved_images: List[Dict[str, str]] = []
    if not images_data:
        return saved_images

    chat_images_dir = Path(settings.media_root) / "chat_images" / str(account_id)
    chat_images_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

    for idx, raw_img in enumerate(images_data, start=1):
        if not raw_img or not str(raw_img).strip():
            continue

        raw_str = str(raw_img).strip()
        # Determinar extensión y extraer bytes Base64 limpios
        ext = "png"
        clean_b64 = raw_str

        if raw_str.startswith("data:"):
            # Formato data:image/png;base64,...
            header, _, body = raw_str.partition(",")
            clean_b64 = body
            if "image/jpeg" in header or "image/jpg" in header:
                ext = "jpg"
            elif "image/webp" in header:
                ext = "webp"
            elif "image/gif" in header:
                ext = "gif"
            elif "image/png" in header:
                ext = "png"
        elif raw_str.startswith("/9j/"):
            ext = "jpg"
        elif raw_str.startswith("UklGR"):
            ext = "webp"
        elif raw_str.startswith("R0lGOD"):
            ext = "gif"

        try:
            img_bytes = base64.b64decode(clean_b64)
            file_uuid = uuid.uuid4().hex[:8]
            filename = f"chat_{timestamp}_{file_uuid}_{idx}.{ext}"
            file_path = chat_images_dir / filename
            file_path.write_bytes(img_bytes)

            saved_images.append({
                "path": str(file_path.resolve()),
                "filename": filename,
                "url": f"/media/chat_images/{account_id}/{filename}"
            })
            logger.info(f"💾 Imagen del chat persistida con éxito en: {file_path}")
        except Exception as err:
            logger.warning(f"No se pudo guardar imagen del chat en disco: {err}")

    return saved_images

# get_db eliminado en favor de core.dependencies.get_db_session


# --- Modelos para el Chat ---
from core.citation_models import Source


class ChatRequest(BaseModel):
    """Define la estructura de datos para una solicitud de mensaje de chat al agente."""

    thread_id: str
    account_id: str
    telegram_id: Optional[int] = None  # Hacemos telegram_id opcional
    user_message: Optional[str] = None
    image_base64: Optional[str] = None
    images_base64: Optional[List[str]] = None
    document_url: Optional[str] = None  # Campo para URL de documentos
    mode: Optional[str] = None
    rag_context: Optional[str] = (
        None  # Contexto seleccionado por el usuario: [{'type': 'document', 'id': '...', 'name': '...', 'file_name': '...'}]
    )
    workspace_id: Optional[str] = None  # Campo para el ID del workspace
    context: Optional[Dict[str, Any]] = (
        None  # Contexto específico: {"type": "table", "id": "...", "snapshot": {...}}
    )
    engine: Optional[str] = None  # Motor de agente: native | antigravity | opencode
    engine_model: Optional[str] = None  # Modelo opcional para el motor ACP


class ToolExecutionRequest(BaseModel):
    tool_name: str
    query: str
    account_id: str
    workspace_id: Optional[str] = None


class ChatResponse(BaseModel):
    """Define la estructura de datos para la respuesta del agente de chat."""

    response_text: str
    sources: Optional[List[Source]] = None  # Lista de fuentes citadas
    image_base64: Optional[str] = None  # Campo para imágenes en base64
    document_url: Optional[str] = None  # Campo para URL de documentos
    tool_code: Optional[str] = None
    rag_context: Optional[List[Dict[str, str]]] = None


class Message(BaseModel):
    text: str
    sender: str
    created_at: datetime  # Cambiado a datetime
    image_base64: Optional[str] = None
    images_base64: Optional[List[str]] = None
    document_url: Optional[str] = None
    sources: Optional[List[Source]] = None  # Añadido para incluir las fuentes
    reasoning: Optional[str] = None  # Añadido para persistir el pensamiento del LLM
    model_name: Optional[str] = None
    content_parts: Optional[List[Dict[str, Any]]] = None
    pty_session: Optional[Dict[str, Any]] = None


class PaginatedChatMessagesResponse(BaseModel):
    total: int
    messages: List[Message]


class TextToSpeechRequest(BaseModel):
    """Define la estructura de datos para una solicitud de conversión de texto a voz."""

    text: str
    voice: Optional[str] = None  # Voz opcional para la conversión
    provider: str = "google"  # Nuevo campo para el proveedor de TTS
    speed: Optional[float] = None  # Velocidad del habla
    model: Optional[str] = (
        None  # Modelo opcional para la conversión (OpenAI/Compatible)
    )
    region: Optional[str] = None  # Región para Azure TTS


class PinThreadRequest(BaseModel):
    """Define la estructura de datos para una solicitud de fijar/desfijar un hilo de chat."""

    isPinned: bool


class DeleteThreadMessageRequest(BaseModel):
    """Define la estructura para eliminar un mensaje individual de un hilo."""

    sender: str
    created_at: Optional[str] = None
    text: Optional[str] = None
    allow_fallback_latest: bool = True


class CreateThreadRequest(BaseModel):
    """Define la estructura de datos para crear un nuevo hilo de chat."""

    title: str = "Nuevo Chat"
    platform: str = "web"
    workspace_id: Optional[str] = None
    context: Optional[Dict[str, Any]] = None
    persistent_rag_context: Optional[List[Dict[str, Any]]] = None


class ChatThreadResponse(BaseModel):
    id: str
    title: str
    isPinned: bool
    platform: Optional[str]
    workspace_id: Optional[str]
    created_at: Optional[datetime]
    hidden_from_sidebar: Optional[bool] = False


class PaginatedThreadsResponse(BaseModel):
    total: int
    threads: List[ChatThreadResponse]


@router.post("/threads", summary="Crear un nuevo hilo de chat")
async def create_thread(
    request: CreateThreadRequest,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Endpoint para crear un nuevo hilo de chat.
    """
    try:
        new_thread_id = uuid.uuid4()
        initial_persistent_rag = request.persistent_rag_context or []
        if not initial_persistent_rag and request.context:
            if request.context.get("type") == "note":
                snap = request.context.get("snapshot") or {}
                note_id = str(request.context.get("id") or "")
                note_title = snap.get("title") or request.title
                note_content = snap.get("content") or request.context.get("full_text") or ""
                initial_persistent_rag = [
                    {
                        "type": "note",
                        "id": note_id,
                        "name": note_title,
                        "title": note_title,
                        "content": note_content,
                    }
                ]

        new_thread = ChatThread(
            id=new_thread_id,
            title=request.title,
            account_id=uuid.UUID(current_account_id),
            platform=request.platform,
            workspace_id=uuid.UUID(request.workspace_id)
            if request.workspace_id
            else None,
            persistent_rag_context=initial_persistent_rag,
            created_at=datetime.now(timezone.utc),
        )
        db.add(new_thread)
        await db.commit()
        await db.refresh(new_thread)
        logger.info(
            f"Nuevo hilo creado: {new_thread.id} para la cuenta {current_account_id}"
        )
        # Nota: NO lanzamos generación de título aquí porque el thread recién creado
        # no tiene mensajes. El título se generará automáticamente tras el primer
        # intercambio de mensajes (condición: título == 'Nuevo Chat' y message_count >= 3).
        return {
            "id": str(new_thread.id),
            "title": new_thread.title,
            "isPinned": new_thread.is_pinned,
            "platform": new_thread.platform,
            "workspace_id": str(new_thread.workspace_id)
            if new_thread.workspace_id
            else None,
        }
    except ValueError:
        logger.error(
            f"El account_id o workspace_id proporcionado no es un UUID válido."
        )
        raise HTTPException(
            status_code=400,
            detail="El account_id o workspace_id proporcionado no tiene un formato válido.",
        )
    except Exception as e:
        logger.error(
            f"Error al crear un nuevo hilo para la cuenta {current_account_id}: {e}",
            exc_info=True,
        )
        await db.rollback()
        raise HTTPException(
            status_code=500, detail="Ocurrió un error al crear el hilo de chat."
        )


@router.get(
    "/threads",
    response_model=PaginatedThreadsResponse,
    summary="Obtener lista de hilos de chat con paginación",
)
async def get_threads(
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
    workspace_id: Optional[str] = Query(
        None, description="Filtrar hilos por workspace ID"
    ),
    skip: int = Query(0, ge=0, description="Número de hilos a omitir"),
    limit: int = Query(
        8, ge=1, le=100, description="Número máximo de hilos a devolver"
    ),
):
    """
    Endpoint para obtener la lista de hilos de chat del usuario autenticado,
    con opción de filtrar por workspace y con paginación. Excluye hilos ocultos y del sistema.
    """
    try:
        account_uuid = uuid.UUID(current_account_id)

        # Base query — excluir hilos de sistema (heartbeat/system) y ocultos del sidebar
        base_query = select(ChatThread).where(
            ChatThread.account_id == account_uuid,
            ChatThread.platform != "heartbeat",
            ChatThread.platform != "system",
            ChatThread.hidden_from_sidebar == False,
        )

        # Filter by workspace_id if provided
        if workspace_id:
            if str(workspace_id).lower() == "none":
                base_query = base_query.where(ChatThread.workspace_id == None)
            else:
                base_query = base_query.where(
                    ChatThread.workspace_id == uuid.UUID(str(workspace_id))
                )

        # Consulta para el total de hilos
        total_stmt = select(func.count(ChatThread.id)).select_from(
            base_query.alias()
        )  # Corregido: func.count(ChatThread.id)
        total_result = await db.execute(total_stmt)
        total_threads = total_result.scalar_one()

        # Consulta para los hilos paginados
        threads_stmt = (
            base_query.order_by(ChatThread.created_at.desc()).offset(skip).limit(limit)
        )
        result = await db.execute(threads_stmt)
        thread_list = result.scalars().all()

        # Format response
        threads_response = [
            ChatThreadResponse(
                id=str(thread.id),
                title=thread.title,
                isPinned=thread.is_pinned,
                platform=thread.platform,
                workspace_id=str(thread.workspace_id) if thread.workspace_id else None,
                created_at=thread.created_at,
                hidden_from_sidebar=thread.hidden_from_sidebar,
            )
            for thread in thread_list
        ]

        return PaginatedThreadsResponse(total=total_threads, threads=threads_response)

    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="El ID de la cuenta o del workspace no es un UUID válido.",
        )
    except Exception as e:
        logger.error(
            f"Error al obtener la lista de hilos para la cuenta {current_account_id}: {e}",
            exc_info=True,
        )
        raise HTTPException(
            status_code=500,
            detail="Ocurrió un error al obtener la lista de hilos de chat.",
        )


@router.get(
    "/threads/system",
    response_model=PaginatedThreadsResponse,
    summary="Obtener hilos de sistema (heartbeats) con paginación",
)
async def get_system_threads(
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
    skip: int = Query(0, ge=0, description="Número de hilos a omitir"),
    limit: int = Query(
        20, ge=1, le=100, description="Número máximo de hilos a devolver"
    ),
):
    """
    Endpoint para obtener la lista de hilos de sistema (heartbeats) del usuario autenticado,
    con paginación.
    """
    try:
        account_uuid = uuid.UUID(current_account_id)

        # Base query — obtener solo hilos de sistema (heartbeats)
        base_query = select(ChatThread).where(
            ChatThread.account_id == account_uuid,
            ChatThread.platform == "system",
        )

        # Consulta para el total de hilos
        total_stmt = select(func.count(ChatThread.id)).select_from(base_query.alias())
        total_result = await db.execute(total_stmt)
        total_threads = total_result.scalar_one()

        # Consulta para los hilos paginados
        threads_stmt = (
            base_query.order_by(ChatThread.created_at.desc()).offset(skip).limit(limit)
        )
        result = await db.execute(threads_stmt)
        thread_list = result.scalars().all()

        # Format response
        threads_response = [
            ChatThreadResponse(
                id=str(thread.id),
                title=thread.title,
                isPinned=thread.is_pinned,
                platform=thread.platform,
                workspace_id=str(thread.workspace_id) if thread.workspace_id else None,
                created_at=thread.created_at,
                hidden_from_sidebar=thread.hidden_from_sidebar,
            )
            for thread in thread_list
        ]

        return PaginatedThreadsResponse(total=total_threads, threads=threads_response)

    except ValueError:
        raise HTTPException(
            status_code=400, detail="El ID de la cuenta no es un UUID válido."
        )
    except Exception as e:
        logger.error(
            f"Error al obtener la lista de hilos de sistema para la cuenta {current_account_id}: {e}",
            exc_info=True,
        )
        raise HTTPException(
            status_code=500,
            detail="Ocurrió un error al obtener la lista de hilos de sistema.",
        )


@router.get(
    "/threads/{thread_id}/messages",
    response_model=PaginatedChatMessagesResponse,
    summary="Obtener mensajes de un hilo de chat con paginación",
)
async def get_messages_for_thread(
    thread_id: str,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
    skip: int = Query(0, ge=0, description="Número de mensajes a omitir"),
    limit: Optional[int] = Query(
        None, ge=1, description="Número máximo de mensajes a devolver. Si es None, devuelve todos los mensajes."
    ),
):
    try:
        # Verificar que el hilo existe y pertenece al usuario
        thread = await db.scalar(
            select(ChatThread).where(
                ChatThread.id == uuid.UUID(thread_id),
                ChatThread.account_id == uuid.UUID(current_account_id),
            )
        )
        if not thread:
            raise HTTPException(status_code=404, detail="Hilo de chat no encontrado.")

        db_sync_url = get_postgres_history_connection_url(settings.database_url)

        # Robustez: Intentar inicializar el historial con reintentos
        chat_message_history = None
        for attempt in range(3):
            try:
                chat_message_history = PostgresChatMessageHistory(
                    connection_string=db_sync_url,
                    session_id=thread_id,
                    table_name="langchain_chat_history",
                )
                all_messages = await chat_message_history.aget_messages()
                break
            except Exception as e:
                logger.warning(
                    f"⚠️ Intento {attempt + 1} fallido al obtener mensajes del hilo {thread_id}: {e}"
                )
                if attempt == 2:
                    logger.error(
                        f"❌ No se pudo conectar con el historial del hilo {thread_id}: {e}"
                    )
                    raise HTTPException(
                        status_code=500,
                        detail="Error al recuperar el historial de mensajes.",
                    )
                await asyncio.sleep(1)

        # Filtrar mensajes que no son de tipo "summary"
        real_messages = []
        for msg in all_messages:
            if not (
                hasattr(msg, "additional_kwargs")
                and msg.additional_kwargs.get("role") == "summary"
            ):
                text_content = ""
                image_contents = []

                if isinstance(msg.content, list):
                    # Handle multimodal content
                    for part in msg.content:
                        if isinstance(part, dict):
                            if part.get("type") == "text":
                                text_content += part.get("text", "")
                            elif part.get("type") == "image_url":
                                image_url_data = part.get("image_url")
                                if isinstance(image_url_data, dict):
                                    image_contents.append(image_url_data.get("url"))
                        else:
                            text_content += str(part)
                else:
                    text_content = str(msg.content)

                # Extraer sources si existen en additional_kwargs
                message_sources = msg.additional_kwargs.get("sources", [])
                message_model_name = (
                    msg.additional_kwargs.get("model_name")
                    or msg.additional_kwargs.get("agent_engine_model")
                )
                message_content_parts = msg.additional_kwargs.get("content_parts")
                message_pty_session = msg.additional_kwargs.get("pty_session")

                real_messages.append(
                    Message(
                        text=text_content,
                        sender="user" if isinstance(msg, HumanMessage) else "ai",
                        created_at=msg.additional_kwargs.get(
                            "created_at", datetime.now(timezone.utc)
                        ),
                        image_base64=image_contents[0] if image_contents else None,
                        images_base64=image_contents
                        if len(image_contents) > 1
                        else None,
                        sources=message_sources,  # Asignar las fuentes extraídas
                        reasoning=msg.additional_kwargs.get("reasoning")
                        or msg.additional_kwargs.get("think"),  # Extraer razonamiento
                        model_name=message_model_name,
                        content_parts=message_content_parts,
                        pty_session=message_pty_session,
                    )
                )

        # Sort messages by created_at in ascending order
        real_messages.sort(key=lambda msg: msg.created_at)

        total_messages = len(real_messages)
        if limit is not None:
            if skip > 0:
                paginated_messages = real_messages[skip : skip + limit]
            else:
                paginated_messages = (
                    real_messages[-limit:]
                    if total_messages > limit
                    else real_messages
                )
        else:
            paginated_messages = real_messages[skip:]

        return PaginatedChatMessagesResponse(
            total=total_messages, messages=paginated_messages
        )

    except ValueError:
        raise HTTPException(
            status_code=400, detail="El thread_id proporcionado no es un UUID válido."
        )
    except Exception as e:
        logger.error(
            f"Error al obtener mensajes para el hilo {thread_id}: {e}", exc_info=True
        )
        raise HTTPException(
            status_code=500, detail="Ocurrió un error al obtener los mensajes del chat."
        )


async def search_chat_messages(
    query: str,
    account_id: str,
    db: AsyncSession,
    workspace_id: Optional[str] = None,
    skip: int = 0,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """
    Busca en los títulos de los hilos y en los mensajes de chat de un usuario.
    """
    logger.info(
        f"Buscando '{query}' en chats para la cuenta {account_id} y workspace {workspace_id}"
    )
    results = []

    # Optimization: Use direct SQL queries instead of iterating over all threads and messages

    # 1. Search in thread titles
    thread_query = select(ChatThread).where(
        ChatThread.account_id == uuid.UUID(account_id),
        ChatThread.title.ilike(f"%{query}%"),
    )
    if workspace_id:
        if str(workspace_id).lower() == "none":
            thread_query = thread_query.where(ChatThread.workspace_id == None)
        else:
            thread_query = thread_query.where(
                ChatThread.workspace_id == uuid.UUID(str(workspace_id))
            )

    thread_results = await db.execute(thread_query)
    threads = thread_results.scalars().all()

    for thread in threads:
        results.append(
            {
                "type": "chat_thread",
                "id": str(thread.id),
                "title": thread.title,
                "created_at": thread.created_at.isoformat()
                if thread.created_at
                else None,
            }
        )

    # 2. Search in messages (joining with ChatThread for permission)
    # We use raw SQL because langchain_chat_history is not a mapped model in our codebase
    # We cast message to text to search within the JSONB
    message_sql = """
        SELECT ct.id, ct.title, lch.message
        FROM langchain_chat_history lch
        JOIN chat_threads ct ON lch.session_id = ct.id::text
        WHERE ct.account_id = :account_id
        AND lch.message::text ILIKE :query
    """
    params = {"account_id": account_id, "query": f"%{query}%"}

    if workspace_id:
        if str(workspace_id).lower() == "none":
            message_sql += " AND ct.workspace_id IS NULL"
        else:
            message_sql += " AND ct.workspace_id = :workspace_id"
            params["workspace_id"] = workspace_id

    message_results = await db.execute(text(message_sql), params)
    rows = message_results.fetchall()

    for row in rows:
        thread_id_str, thread_title, message_json = row

        # Parse message content
        # message_json is a dict (JSONB)
        text_content = ""
        sender = "unknown"
        created_at = datetime.now(timezone.utc)

        try:
            if isinstance(message_json, str):
                message_data = json.loads(message_json)
            else:
                message_data = message_json

            # LangChain message structure: {"type": "human", "data": {"content": ...}} or direct keys
            msg_type = message_data.get("type")
            if msg_type == "human":
                sender = "user"
            elif msg_type == "ai":
                sender = "ai"

            # Extract content
            if "data" in message_data and isinstance(message_data["data"], dict):
                content = message_data["data"].get("content")
                additional_kwargs = message_data["data"].get("additional_kwargs", {})
            else:
                content = message_data.get("content")
                additional_kwargs = message_data.get("additional_kwargs", {})

            if additional_kwargs:
                created_at_str = additional_kwargs.get("created_at")
                if created_at_str:
                    try:
                        created_at = datetime.fromisoformat(created_at_str)
                    except:
                        pass

            if isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "text":
                        text_content += part.get("text", "")
            else:
                text_content = str(content) if content else ""

        except Exception as e:
            logger.warning(f"Error parsing message for search: {e}")
            continue

        # Double check query match in extracted text (since SQL match was on raw JSON)
        if query.lower() in text_content.lower():
            results.append(
                {
                    "type": "chat_message",
                    "id": str(thread_id_str),  # Added for frontend compatibility
                    "thread_id": str(thread_id_str),
                    "thread_title": thread_title,
                    "content": text_content,
                    "sender": sender,
                    "reasoning": additional_kwargs.get("reasoning")
                    or additional_kwargs.get("think"),
                    "created_at": created_at.isoformat(),
                }
            )

    # Aplicar paginación a los resultados finales
    return results[skip : skip + limit]


@router.get("/threads/{thread_id}", summary="Obtener detalles de un hilo de chat")
async def get_thread(
    thread_id: str,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Endpoint para obtener los detalles de un hilo de chat específico.
    """
    try:
        thread = await db.scalar(
            select(ChatThread).where(
                ChatThread.id == uuid.UUID(thread_id),
                ChatThread.account_id == uuid.UUID(current_account_id),
            )
        )
        if not thread:
            raise HTTPException(status_code=404, detail="Hilo de chat no encontrado.")
        return {
            "id": str(thread.id),
            "title": thread.title,
            "isPinned": thread.is_pinned,
            "platform": thread.platform,
            "workspace_id": str(thread.workspace_id) if thread.workspace_id else None,
        }
    except ValueError:
        logger.error(f"El thread_id proporcionado no es un UUID válido: {thread_id}")
        raise HTTPException(
            status_code=400,
            detail="El thread_id proporcionado no tiene un formato válido.",
        )
    except HTTPException:
        # Re-raise HTTPExceptions (like 404) without modification
        raise
    except Exception as e:
        logger.error(
            f"Error al obtener detalles del hilo {thread_id} para la cuenta {current_account_id}: {e}",
            exc_info=True,
        )
        raise HTTPException(
            status_code=500,
            detail="Ocurrió un error al obtener los detalles del hilo de chat.",
        )


@router.put("/threads/{thread_id}/pin", summary="Fijar o desfijar un hilo de chat")
async def pin_thread(
    thread_id: str,
    request: PinThreadRequest,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Endpoint para fijar o desfijar un hilo de chat específico.
    """
    try:
        thread = await db.scalar(
            select(ChatThread).where(
                ChatThread.id == uuid.UUID(thread_id),
                ChatThread.account_id == uuid.UUID(current_account_id),
            )
        )
        if not thread:
            raise HTTPException(status_code=404, detail="Hilo de chat no encontrado.")
        await db.execute(
            update(ChatThread)
            .where(ChatThread.id == uuid.UUID(thread_id))
            .values(is_pinned=request.isPinned)
        )
        await db.commit()
        return {"id": str(thread.id), "isPinned": request.isPinned}
    except ValueError:
        logger.error(f"El thread_id proporcionado no es un UUID válido: {thread_id}")
        raise HTTPException(
            status_code=400,
            detail="El thread_id proporcionado no tiene un formato válido.",
        )
    except Exception as e:
        logger.error(
            f"Error al actualizar el estado de fijado del hilo {thread_id} para la cuenta {current_account_id}: {e}",
            exc_info=True,
        )
        await db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Ocurrió un error al actualizar el estado de fijado del hilo de chat.",
        )


@router.delete("/threads/{thread_id}", summary="Eliminar un hilo de chat")
async def delete_thread(
    thread_id: str,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Endpoint para eliminar un hilo de chat específico.
    """
    try:
        thread = await db.scalar(
            select(ChatThread).where(
                ChatThread.id == uuid.UUID(thread_id),
                ChatThread.account_id == uuid.UUID(current_account_id),
            )
        )
        if not thread:
            raise HTTPException(status_code=404, detail="Hilo de chat no encontrado.")
        await db.delete(thread)
        await db.commit()
        return {"id": thread_id, "deleted": True}
    except ValueError:
        logger.error(f"El thread_id proporcionado no es un UUID válido: {thread_id}")
        raise HTTPException(
            status_code=400,
            detail="El thread_id proporcionado no tiene un formato válido.",
        )
    except Exception as e:
        logger.error(
            f"Error al eliminar el hilo {thread_id} para la cuenta {current_account_id}: {e}",
            exc_info=True,
        )
        await db.rollback()
        raise HTTPException(
            status_code=500, detail="Ocurrió un error al eliminar el hilo de chat."
        )


@router.delete(
    "/threads/{thread_id}/messages", summary="Eliminar un mensaje individual de un hilo"
)
async def delete_thread_message(
    thread_id: str,
    request: DeleteThreadMessageRequest,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Elimina un mensaje específico de `langchain_chat_history` dentro del hilo indicado.
    Busca por `sender` y opcionalmente `created_at` y `text`, eliminando el match más reciente.
    """
    try:
        # Verificar que el hilo existe y pertenece al usuario autenticado
        thread = await db.scalar(
            select(ChatThread).where(
                ChatThread.id == uuid.UUID(thread_id),
                ChatThread.account_id == uuid.UUID(current_account_id),
            )
        )
        if not thread:
            raise HTTPException(status_code=404, detail="Hilo de chat no encontrado.")

        sender_normalized = (request.sender or "").strip().lower()
        sender_to_message_type = {
            "user": "human",
            "human": "human",
            "ai": "ai",
            "assistant": "ai",
        }
        message_type = sender_to_message_type.get(sender_normalized)
        if not message_type:
            raise HTTPException(
                status_code=400, detail="Sender inválido. Use 'user' o 'ai'."
            )

        filters = [
            "session_id = :session_id",
            "message->>'type' = :message_type",
        ]
        params: Dict[str, Any] = {
            "session_id": thread_id,
            "message_type": message_type,
        }

        if request.created_at:
            filters.append(
                "COALESCE(message #>> '{data,additional_kwargs,created_at}', message #>> '{additional_kwargs,created_at}', '') = :created_at"
            )
            params["created_at"] = request.created_at

        if request.text is not None:
            filters.append(
                "COALESCE(message #>> '{data,content}', message #>> '{content}', '') = :message_text"
            )
            params["message_text"] = request.text

        where_clause = " AND ".join(filters)
        select_stmt = text(f"""
            SELECT id
            FROM langchain_chat_history
            WHERE {where_clause}
            ORDER BY id DESC
            LIMIT 1
        """)
        result = await db.execute(select_stmt, params)
        row = result.first()

        if not row and request.allow_fallback_latest:
            logger.warning(
                f"⚠️ No se encontró coincidencia exacta para borrar mensaje en hilo {thread_id}. "
                "Aplicando fallback al mensaje más reciente del mismo remitente."
            )
            fallback_result = await db.execute(
                text("""
                    SELECT id
                    FROM langchain_chat_history
                    WHERE session_id = :session_id
                      AND message->>'type' = :message_type
                    ORDER BY id DESC
                    LIMIT 1
                """),
                {
                    "session_id": thread_id,
                    "message_type": message_type,
                },
            )
            row = fallback_result.first()

        if not row:
            raise HTTPException(
                status_code=404,
                detail="No se encontró un mensaje que coincida con los criterios.",
            )

        message_id = row[0]
        await db.execute(
            text("DELETE FROM langchain_chat_history WHERE id = :message_id"),
            {"message_id": message_id},
        )
        await db.commit()

        return {
            "deleted": True,
            "thread_id": thread_id,
            "message_id": message_id,
        }
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="El thread_id proporcionado no tiene un formato válido.",
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            f"Error al eliminar mensaje del hilo {thread_id} para la cuenta {current_account_id}: {e}",
            exc_info=True,
        )
        await db.rollback()
        raise HTTPException(
            status_code=500, detail="Ocurrió un error al eliminar el mensaje."
        )


@router.post(
    "/threads/{thread_id}/generate-title",
    summary="Generar un título para un hilo de chat",
)
async def generate_thread_title(
    thread_id: str,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Endpoint para generar un título para un hilo de chat específico basado en su contenido.
    """
    try:
        thread = await db.scalar(
            select(ChatThread).where(
                ChatThread.id == uuid.UUID(thread_id),
                ChatThread.account_id == uuid.UUID(current_account_id),
            )
        )
        if not thread:
            raise HTTPException(status_code=404, detail="Hilo de chat no encontrado.")
        from core.agent import force_update_thread_title

        await force_update_thread_title(thread_id)
        updated_thread = await db.scalar(
            select(ChatThread).where(ChatThread.id == uuid.UUID(thread_id))
        )
        if not updated_thread:
            raise HTTPException(status_code=404, detail="Hilo de chat no encontrado.")
        return {"id": thread_id, "title": updated_thread.title}
    except ValueError:
        logger.error(f"El thread_id proporcionado no es un UUID válido: {thread_id}")
        raise HTTPException(
            status_code=400,
            detail="El thread_id proporcionado no tiene un formato válido.",
        )
    except Exception as e:
        logger.error(
            f"Error al generar título para el hilo {thread_id} para la cuenta {current_account_id}: {e}",
            exc_info=True,
        )
        raise HTTPException(
            status_code=500,
            detail="Ocurrió un error al generar el título del hilo de chat.",
        )


@router.post(
    "/threads/{thread_id}/summarize",
    summary="Resumir una conversación y guardarla como memoria para el grafo",
)
async def summarize_thread_endpoint(
    thread_id: str,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Genera un resumen estructurado con LLM de la conversación indicada y lo guarda
    como `chat_summary` en memoria vectorial (pendiente de procesar al grafo).
    """
    try:
        thread = await db.scalar(
            select(ChatThread).where(
                ChatThread.id == uuid.UUID(thread_id),
                ChatThread.account_id == uuid.UUID(current_account_id),
            )
        )
        if not thread:
            raise HTTPException(status_code=404, detail="Hilo de chat no encontrado.")

        from core.llm_manager import get_fast_llm, get_llm_for_user
        from core.memory_manager import add_memory_to_vector_db

        db_sync_url = get_postgres_history_connection_url(settings.database_url)
        history = PostgresChatMessageHistory(
            session_id=thread_id,
            connection_string=db_sync_url,
            table_name="langchain_chat_history",
        )
        try:
            messages = history.messages or []
        finally:
            close_postgres_chat_message_history(history, logger)
        if not messages:
            raise HTTPException(status_code=400, detail="La conversación no tiene mensajes para resumir.")

        lines: List[str] = []
        for msg in messages[-60:]:
            role = getattr(msg, "type", "message")
            speaker = "Usuario" if role in ("human", "user") else "Asistente"
            content = getattr(msg, "content", "")
            if isinstance(content, list):
                content = " ".join(
                    str(part.get("text") or "") for part in content if isinstance(part, dict)
                )
            text_clean = " ".join(str(content or "").split()).strip()
            if text_clean:
                lines.append(f"{speaker}: {text_clean[:600]}")

        if not lines:
            raise HTTPException(status_code=400, detail="No se encontró texto útil para resumir.")

        transcript = "\n".join(lines)[:12000]
        thread_title = (thread.title or "Conversación").strip()

        llm = None
        try:
            llm = get_fast_llm()
        except Exception:
            pass
        if llm is None:
            llm = await get_llm_for_user(current_account_id)
        if llm is None:
            raise HTTPException(status_code=503, detail="No hay modelo LLM disponible para resumir.")

        prompt = f"""Resume la siguiente conversación de forma clara, densa y estructurada para integrarla en un grafo de conocimiento.

Título de la conversación: {thread_title}

Incluye explícitamente:
- Tema principal y contexto.
- Entidades clave mencionadas (personas, proyectos, herramientas, tecnologías, organizaciones).
- Decisiones tomadas, preferencias, metas o acuerdos concretos.
- Conclusiones o próximos pasos relevantes.

Reglas:
- Sé fiel al texto; no inventes información.
- Máximo 250 palabras, en español, texto plano bien redactado (sin bloques de código).

Conversación:
{transcript}
"""
        response = await llm.ainvoke(prompt)
        summary_text = str(getattr(response, "content", response) or "").strip()
        if not summary_text:
            raise HTTPException(status_code=500, detail="El modelo devolvió un resumen vacío.")

        ws_id = str(thread.workspace_id) if getattr(thread, "workspace_id", None) else None
        rendered = f"[Resumen de conversación: {thread_title}]\n{summary_text}"
        await add_memory_to_vector_db(
            account_id=str(current_account_id),
            content=rendered,
            type="chat_summary",
            workspace_id=ws_id,
            topic=thread_title[:80] or "Conversación",
            category="context",
            thread_id=thread_id,
        )

        return {
            "success": True,
            "thread_id": thread_id,
            "title": thread_title,
            "summary": summary_text,
        }
    except HTTPException:
        raise
    except ValueError:
        raise HTTPException(status_code=400, detail="El thread_id proporcionado no es un UUID válido.")
    except Exception as e:
        logger.error(f"Error al resumir la conversación {thread_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post(
    "/threads/generate-all-titles",
    summary="Generar títulos para todos los hilos de chat",
)
async def generate_all_thread_titles(
    background_tasks: BackgroundTasks,
    current_account_id: str = Depends(get_current_account_id),
):
    """
    Inicia una tarea en segundo plano para generar títulos para todos los hilos de chat del usuario.
    """
    try:
        from core.agent import force_update_all_thread_titles

        logger.info(
            f"Iniciando tarea en segundo plano para generar todos los títulos para la cuenta {current_account_id}"
        )
        background_tasks.add_task(force_update_all_thread_titles, current_account_id)
        return {
            "message": "El proceso de nombrar todas las conversaciones ha comenzado en segundo plano."
        }
    except Exception as e:
        logger.error(
            f"Error al iniciar la generación de todos los títulos para la cuenta {current_account_id}: {e}",
            exc_info=True,
        )
        raise HTTPException(
            status_code=500, detail="Ocurrió un error al iniciar el proceso."
        )


def _split_text_into_chunks(text: str, max_length: int = 1500) -> List[str]:
    """
    Splits a long text into smaller chunks of a maximum length.
    Tries to split at natural sentence breaks like '.', '?', '!', or newlines.
    """
    if not text or not text.strip():
        return []

    if len(text) <= max_length:
        return [text]

    chunks = []
    while len(text) > 0:
        if len(text) <= max_length:
            chunks.append(text)
            break

        # Find the best split point by searching backwards from max_length
        split_pos = -1
        # Prioritize sentence-ending punctuation
        for delimiter in [".", "?", "!"]:
            pos = text.rfind(delimiter, 0, max_length)
            if pos != -1:
                split_pos = pos + 1
                break

        # If not found, try newlines or other punctuation
        if split_pos == -1:
            for delimiter in ["\n", ";", ","]:
                pos = text.rfind(delimiter, 0, max_length)
                if pos != -1:
                    split_pos = pos + 1
                    break

        # If still no natural break found, hard split at a space
        if split_pos == -1:
            pos = text.rfind(" ", 0, max_length)
            if pos != -1:
                split_pos = pos + 1
            else:
                # Absolute last resort: hard split at max_length
                split_pos = max_length

        chunk = text[:split_pos]
        text = text[split_pos:]
        chunks.append(chunk)

    return [c.strip() for c in chunks if c.strip()]


@router.post("/text-to-speech", summary="Generar audio desde texto")
async def text_to_speech(
    request: TextToSpeechRequest,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Recibe texto, lo envía al servicio TTS configurado (del usuario o por defecto)
    y devuelve el audio como un stream. Maneja textos largos dividiéndolos en
    fragmentos y utiliza caché para evitar regeneraciones.
    """
    if not request.text.strip():
        raise HTTPException(status_code=400, detail="El texto no puede estar vacío.")

    # Cargar configuración por defecto del usuario
    account = await db.get(Account, uuid.UUID(current_account_id))

    # Valores de la solicitud (si vienen) o de la cuenta (si existen) o valores por defecto
    effective_provider = request.provider
    effective_voice = request.voice
    effective_speed = request.speed
    effective_model = request.model
    effective_region = request.region
    effective_api_base = None

    if account:
        if not effective_provider:
            effective_provider = account.tts_provider or "google"
            logger.info(
                f"🎤 [TTS Trace] Provider en cuenta: {account.tts_provider}, Usando efectivo: {effective_provider}"
            )
        if not effective_voice:
            effective_voice = account.tts_voice
        if (
            effective_speed is None
        ):  # Comprobar None específicamente porque 0.0 es un valor válido aunque raro
            effective_speed = (
                account.tts_speed if account.tts_speed is not None else 1.0
            )
        if not effective_region:
            effective_region = account.tts_region
        if not effective_model:
            effective_model = account.tts_model
        effective_api_base = account.tts_api_base
    else:
        # Fallback total si no hay cuenta ni datos en request
        effective_provider = effective_provider or "google"
        effective_speed = effective_speed if effective_speed is not None else 1.0

    # Kokoro/Coqui cargan su propio modelo en el servicio; el campo `model` de
    # TTS pertenece a otros proveedores (p. ej. ElevenLabs). Ignorarlo evita
    # arrastrar un modelo incompatible (eleven_multilingual_v2, etc.) al usar
    # Kokoro y que termine contaminando logs/caché.
    if effective_provider and effective_provider.lower() in ["kokoro", "coquitts", "coqui"]:
        effective_model = None

    logger.info(
        f"🎤 [TTS Trace] Config: provider={effective_provider}, voice={effective_voice}, model={effective_model}, base={effective_api_base}"
    )

    # Asegurarnos de que tenemos una voz por defecto si sigue siendo None.
    # Solo para Google/Azure: el resto de proveedores (p. ej. ElevenLabs, con
    # IDs de voz propios) usan su DEFAULT_VOICE cuando la voz viene vacía.
    if not effective_voice and effective_provider.lower() in ["google", "azure"]:
        effective_voice = "es-MX-DaliaNeural"

    # Pre-procesar el texto para eliminar elementos no deseados
    text_to_speak = request.text
    # 1. Eliminar bloques de código cercados (```...```)
    text_to_speak = re.sub(r"```.*?```", "", text_to_speak, flags=re.DOTALL)
    # 2. Eliminar código en línea (`...`)
    text_to_speak = re.sub(r"`[^`]*`", "", text_to_speak)
    # 3. Eliminar encabezados de markdown (#, ##, etc.)
    text_to_speak = re.sub(r"#+\s*", "", text_to_speak)
    # 4. Limpiar enlaces de markdown: [texto](url) -> texto
    text_to_speak = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", text_to_speak)
    # 5. Eliminar otros caracteres de puntuación de markdown (*, _, ~, >)
    text_to_speak = re.sub(r"[*_~>]", "", text_to_speak)
    # 6. Limpiar espacios en blanco múltiples
    text_to_speak = re.sub(r"\s+", " ", text_to_speak).strip()

    if not text_to_speak:
        return StreamingResponse(BytesIO(), media_type="audio/mpeg")

    # Para Kokoro y Coqui, no dividimos el texto en fragmentos porque devuelven WAV.
    # Concatenar múltiples WAVs con cabeceras rompe la reproducción en el navegador.
    if effective_provider.lower() in ["kokoro", "coquitts", "coqui"]:
        text_chunks = [text_to_speak]
    else:
        text_chunks = _split_text_into_chunks(text_to_speak)

    async def generate_audio_stream():
        """Genera el stream de audio usando el servicio TTS configurado para cada fragmento."""
        try:
            async for audio_chunk in generate_speech_streaming(
                text_chunks=text_chunks,
                provider=effective_provider,
                voice=effective_voice,
                speaking_rate=effective_speed,
                audio_format="mp3",
                use_cache=True,
                region=effective_region,  # Pasar la región para Azure TTS
                account_id=uuid.UUID(
                    current_account_id
                ),  # Pasar account_id para recuperar secretos
                api_base=effective_api_base,  # Pasar la URL base para servicios TTS locales/OpenAI
                model=effective_model,  # Pasar el modelo para servicios compatibles
            ):
                yield audio_chunk
        except Exception as e:
            logger.error(
                f"❌ Error generando audio con el proveedor {effective_provider} TTS: {e}"
            )
            # Si el error es un NameError sobre 'model', registramos más detalles para depuración
            if "name 'model' is not defined" in str(e):
                logger.error(
                    f"DEBUG TTS: provider={effective_provider}, model_val={effective_model}"
                )
            # La respuesta HTTP ya se envió (las cabeceras del stream salieron
            # al primer chunk o al iniciar). Lanzar HTTPException aquí provoca
            # "Caught handled exception, but response already started" en
            # Starlette. Se corta el stream y el error queda en el log; los
            # fallos de configuración se detectan antes (ver warm-up abajo).
            return

    # Determinar el tipo de medio según el proveedor
    media_type = "audio/mpeg"
    if effective_provider.lower() in ["coquitts", "coqui", "kokoro"]:
        media_type = "audio/wav"

    # Resolver el cliente antes de abrir el stream: así los errores de
    # configuración (proveedor no soportado, API key ausente) se devuelven como
    # una respuesta HTTP limpia en lugar de romper una respuesta ya iniciada.
    try:
        await get_tts_client(
            provider=effective_provider,
            region=effective_region,
            account_id=uuid.UUID(current_account_id),
            api_base=effective_api_base,
            model=effective_model,
        )
    except ValueError as e:
        logger.error(
            f"❌ Configuración de TTS inválida para {effective_provider}: {e}"
        )
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(
            f"❌ Error inicializando el cliente TTS {effective_provider}: {e}"
        )
        raise HTTPException(
            status_code=500, detail=f"Error al generar audio: {str(e)}"
        )

    # Kokoro/Coqui devuelven un solo bloque; el servicio :8011 puede responder MP3
    # (voces Edge como es-MX-DaliaNeural) o WAV (voces Kokoro). Detectar el formato
    # real por magic bytes para no etiquetar MP3 como WAV (el navegador lo rechaza).
    if effective_provider.lower() in ["kokoro", "coquitts", "coqui"]:
        stream = generate_audio_stream()
        first_chunk = b""
        async for chunk in stream:
            first_chunk = chunk
            break
        if not first_chunk:
            raise HTTPException(
                status_code=502,
                detail=f"El servicio TTS ({effective_provider}) no devolvió audio.",
            )
        if first_chunk[:4] == b"RIFF":
            media_type = "audio/wav"
        elif first_chunk[:3] == b"ID3" or (
            len(first_chunk) > 1 and first_chunk[0] == 0xFF and (first_chunk[1] & 0xE0) == 0xE0
        ):
            media_type = "audio/mpeg"
        elif first_chunk[:4] == b"OggS":
            media_type = "audio/ogg"

        async def _prefixed():
            yield first_chunk
            async for chunk in stream:
                yield chunk

        return StreamingResponse(_prefixed(), media_type=media_type)

    return StreamingResponse(generate_audio_stream(), media_type=media_type)


@router.get(
    "/text-to-speech/cache-stats", summary="Obtener estadísticas del caché de TTS"
)
async def get_tts_cache_stats(
    provider: str = Query(
        "google", description="Proveedor de TTS para obtener estadísticas del caché"
    ),
):
    """
    Endpoint para obtener estadísticas del caché de audios TTS para un proveedor específico.
    """
    try:
        client = await get_tts_client(provider=provider)
        stats = client.get_cache_stats()

        if stats:
            return {"success": True, "stats": stats}
        else:
            return {
                "success": True,
                "message": "El caché está deshabilitado o no disponible para este proveedor",
                "stats": None,
            }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(
            f"Error obteniendo estadísticas del caché TTS para el proveedor {provider}: {e}"
        )
        raise HTTPException(
            status_code=500, detail=f"Error al obtener estadísticas: {str(e)}"
        )


@router.post("/text-to-speech/clear-cache", summary="Limpiar caché de TTS")
async def clear_tts_cache(
    provider: str = Query(
        "google", description="Proveedor de TTS para limpiar el caché"
    ),
):
    """
    Endpoint para limpiar las entradas expiradas del caché de TTS para un proveedor específico.
    """
    try:
        client = await get_tts_client(provider=provider)
        client.clear_cache()

        return {
            "success": True,
            "message": f"Caché de TTS para {provider} limpiado exitosamente",
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error limpiando caché TTS para el proveedor {provider}: {e}")
        raise HTTPException(status_code=500, detail=f"Error al limpiar caché: {str(e)}")


async def _resolve_elevenlabs_api_key(token: Optional[str] = None) -> Optional[str]:
    """API key de ElevenLabs del usuario (secreto cifrado) o, si no tiene token
    o no guardó ninguna, la del entorno del servidor como fallback."""
    if token:
        payload = decode_access_token(token)
        account_id = payload.get("sub") if payload else None
        if account_id:
            try:
                async with SessionLocal() as db:
                    secret_repo = SecretRepository(db)
                    api_key = await secret_repo.get_decrypted_secret(
                        uuid.UUID(account_id), "ELEVENLABS_API_KEY"
                    )
                    if api_key:
                        return api_key
            except Exception as e:
                logger.debug(f"No se pudo resolver la API key de ElevenLabs del usuario: {e}")
    return os.getenv("ELEVENLABS_API_KEY") or None


def _elevenlabs_base(api_base: Optional[str]) -> str:
    return (
        api_base
        or os.getenv("ELEVENLABS_API_BASE")
        or ELEVENLABS_DEFAULT_API_BASE
    ).rstrip("/")


@router.get(
    "/text-to-speech/models", summary="Obtener modelos disponibles para un proveedor"
)
async def get_tts_models(
    provider: str = Query(..., description="Proveedor de TTS"),
    api_base: Optional[str] = Query(None, description="URL base opcional"),
    token: Optional[str] = Depends(oauth2_scheme_optional),
):
    """
    Intenta obtener la lista de modelos disponibles para un proveedor de TTS.
    Útil para OpenAI-compatible APIs locales.
    """
    if provider.lower() in ["elevenlabs", "eleven-labs"]:
        base = _elevenlabs_base(api_base)
        api_key = await _resolve_elevenlabs_api_key(token)
        if api_key:
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.get(
                        f"{base}/models", headers={"xi-api-key": api_key}
                    )
                    if resp.status_code == 200:
                        model_ids = [
                            m.get("model_id")
                            for m in resp.json().get("models", [])
                            if isinstance(m, dict) and m.get("model_id")
                        ]
                        if model_ids:
                            return {"models": model_ids}
            except Exception as e:
                logger.debug(f"No se pudieron descubrir modelos de ElevenLabs: {e}")
        return {"models": list(ELEVENLABS_MODELS)}
    if provider not in ["openai", "openai-compatible", "kokoro", "coquitts"]:
        # Por ahora solo soportamos descubrimiento automático para OpenAI/Compatibles/Kokoro/Coqui
        return {"models": []}

    if not api_base:
        if provider == "kokoro":
            # Para Kokoro, intentar detectar si estamos en Docker
            import os

            if os.path.exists("/.dockerenv"):
                url = "http://kokoro-tts:8011"
            else:
                url = "http://localhost:8011"
        else:
            url = "https://api.openai.com/v1"
    else:
        url = api_base

    # Si estamos en Docker y el usuario pone localhost, lo traducimos a host.docker.internal
    if "localhost" in url or "127.0.0.1" in url:
        import os

        if os.path.exists("/.dockerenv"):
            url = url.replace("localhost", "host.docker.internal").replace(
                "127.0.0.1", "host.docker.internal"
            )
            logger.info(
                f"🔄 Traduciendo localhost/127.0.0.1 a host.docker.internal para descubrimiento de modelos TTS: {url}"
            )

    if not url.endswith("/"):
        url += "/"

    import httpx

    try:
        async with httpx.AsyncClient() as client:
            # Probamos varios endpoints e incluyendo varios niveles de profundidad
            model_endpoints = ["models", "v1/models"]
            for endpoint in model_endpoints:
                try:
                    full_url = f"{url}{endpoint}"
                    logger.info(f"Intentando obtener modelos de: {full_url}")
                    response = await client.get(full_url, timeout=5.0)
                    if response.status_code == 200:
                        data = response.json()
                        # El servidor Kokoro devuelve {"models": [...]}
                        models = data.get("models", [])
                        if not models:
                            # Si no hay "models", probar "data" (OpenAI style)
                            items = (
                                data.get("data", []) if isinstance(data, dict) else data
                            )
                            models = [
                                m["id"] if isinstance(m, dict) else m
                                for m in items
                                if isinstance(m, (dict, str))
                            ]

                        # Filtrar modelos que parezcan TTS
                        tts_models = [
                            m
                            for m in models
                            if "tts" in str(m).lower() or "kokoro" in str(m).lower()
                        ]

                        if tts_models:
                            return {"models": tts_models}
                        elif models:
                            return {"models": models}
                except Exception as e:
                    logger.debug(f"Error en endpoint de modelos {endpoint}: {e}")
                    continue

            # Si no se encontraron modelos pero el api_base sugiere Kokoro o es local,
            # devolver "kokoro" como fallback si al menos responde /voices (verificado en frontend)
            return {"models": ["kokoro"]}
    except Exception as e:
        logger.error(f"Error conectando con {url} para obtener modelos: {e}")
        return {"models": []}


@router.get(
    "/text-to-speech/voices", summary="Obtener voces disponibles para un proveedor"
)
async def get_tts_voices(
    provider: str = Query(..., description="Proveedor de TTS"),
    api_base: Optional[str] = Query(None, description="URL base opcional"),
    token: Optional[str] = Depends(oauth2_scheme_optional),
):
    """
    Intenta obtener la lista de voces disponibles para un proveedor de TTS.
    Útil para Kokoro u otras APIs locales.
    """
    if provider.lower() in ["elevenlabs", "eleven-labs"]:
        base = _elevenlabs_base(api_base)
        api_key = await _resolve_elevenlabs_api_key(token)
        if api_key:
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.get(
                        f"{base}/voices", headers={"xi-api-key": api_key}
                    )
                    if resp.status_code == 200:
                        voice_ids = [
                            v.get("voice_id")
                            for v in resp.json().get("voices", [])
                            if isinstance(v, dict) and v.get("voice_id")
                        ]
                        if voice_ids:
                            return {"voices": voice_ids}
            except Exception as e:
                logger.debug(f"No se pudieron descubrir voces de ElevenLabs: {e}")
        return {"voices": list(ELEVENLABS_DEFAULT_VOICES)}
    if provider not in ["openai", "openai-compatible", "kokoro", "coquitts"]:
        return {"voices": []}

    if not api_base:
        if provider == "kokoro":
            # Para Kokoro, intentar detectar si estamos en Docker
            import os

            if os.path.exists("/.dockerenv"):
                url = "http://kokoro-tts:8011"
            else:
                url = "http://localhost:8011"
        else:
            url = "https://api.openai.com/v1"
    else:
        url = api_base

    # Si estamos en Docker y el usuario pone localhost, lo traducimos a host.docker.internal
    if "localhost" in url or "127.0.0.1" in url:
        import os

        if os.path.exists("/.dockerenv"):
            url = url.replace("localhost", "host.docker.internal").replace(
                "127.0.0.1", "host.docker.internal"
            )
            logger.info(
                f"🔄 Traduciendo localhost/127.0.0.1 a host.docker.internal para descubrimiento de voces: {url}"
            )

    if not url.endswith("/"):
        url += "/"

    import httpx

    try:
        async with httpx.AsyncClient() as client:
            # Intentar llamar al endpoint de voces (común en implementaciones locales como Kokoro)
            # Probamos varios endpoints comunes
            voice_endpoints = ["voices", "v1/voices"]

            for endpoint in voice_endpoints:
                try:
                    full_url = f"{url}{endpoint}"
                    logger.info(f"Intentando obtener voces de: {full_url}")
                    response = await client.get(full_url, timeout=5.0)
                    if response.status_code == 200:
                        data = response.json()
                        # Kokoro-fastapi o este servidor Kokoro suelen devolver {"voices": [...]}
                        if isinstance(data, dict):
                            if "voices" in data:
                                return {"voices": data["voices"]}
                            elif "speakers" in data:
                                return {"voices": data["speakers"]}
                            elif "data" in data:
                                return {"voices": data["data"]}
                        elif isinstance(data, list):
                            return {"voices": data}

                        logger.warning(
                            f"Formato de respuesta de voces no reconocido de {full_url}: {data}"
                        )
                except Exception as inner_e:
                    logger.debug(f"Error al intentar endpoint {endpoint}: {inner_e}")
                    continue

            return {"voices": []}
    except Exception as e:
        logger.error(f"Error conectando con {url} para obtener voces: {e}")
        return {"voices": []}


@router.post("/transcribe-audio")
async def transcribe_audio(file: UploadFile = File(...)):
    """
    Endpoint para transcribir un archivo de audio utilizando Faster Whisper.
    """
    try:
        audio_file_io = BytesIO(await file.read())

        # Extraer el formato del nombre del archivo
        file_format = file.filename.split(".")[-1] if file.filename else "webm"

        logger.info(f"Recibida solicitud para transcribir el archivo: {file.filename}")
        transcription = await transcribe_audio_file(audio_file_io, file_format)

        return {"transcription": transcription}
    except InvalidAudioFileError as e:
        logger.warning(f"Archivo de audio inválido recibido para transcripción: {e}")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except AudioTranscriptionError as e:
        logger.error(
            f"Error controlado en la transcripción de audio: {e}", exc_info=True
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se pudo transcribir el audio.",
        )
    except Exception as e:
        logger.error(f"Error en la transcripción de audio: {e}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error interno del servidor: {e}",
        )


class SystemMessageRequest(BaseModel):
    text: str
    created_at: Optional[datetime] = None


@router.post(
    "/threads/{thread_id}/messages/system",
    status_code=status.HTTP_201_CREATED,
    summary="Guardar un mensaje de sistema/AI en el historial de chat",
)
async def save_system_message(
    thread_id: str,
    request: SystemMessageRequest,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Endpoint para guardar un mensaje de sistema o de la IA en el historial de chat.
    Esto permite que mensajes generados por el frontend (como notificaciones de vectorización)
    sean persistidos y considerados por el LLM en futuras interacciones.
    """
    try:
        thread = await db.scalar(
            select(ChatThread).where(
                ChatThread.id == uuid.UUID(thread_id),
                ChatThread.account_id == uuid.UUID(current_account_id),
            )
        )
        if not thread:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Hilo de chat no encontrado.",
            )

        db_sync_url = get_postgres_history_connection_url(settings.database_url)
        chat_message_history = PostgresChatMessageHistory(
            connection_string=db_sync_url,
            session_id=thread_id,
            table_name="langchain_chat_history",
        )

        # Crear un AIMessage para guardar en el historial
        ai_message = AIMessage(
            content=sanitize_json_content(request.text),
            additional_kwargs={
                "created_at": request.created_at or datetime.now(timezone.utc)
            },
        )
        await chat_message_history.aadd_messages([ai_message])
        logger.info(
            f"Mensaje de sistema guardado en el hilo {thread_id}: {request.text}"
        )
        return {"message": "Mensaje de sistema guardado exitosamente."}
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El thread_id proporcionado no es un UUID válido.",
        )
    except Exception as e:
        logger.error(
            f"Error al guardar mensaje de sistema en el hilo {thread_id}: {e}",
            exc_info=True,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Ocurrió un error al guardar el mensaje de sistema.",
        )


@router.post(
    "/chat",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Procesar Mensaje de Chat en Segundo Plano",
)
async def handle_chat(
    background_tasks: BackgroundTasks,
    request: ChatRequest,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Acepta una solicitud de chat, inicia una tarea en segundo plano para procesarla
    y devuelve inmediatamente una respuesta 202 Accepted. Los resultados se envían
    a través de WebSocket.
    """
    task_id = str(uuid.uuid4())

    # Parse rag_context if provided
    parsed_rag_context = None
    if request.rag_context:
        try:
            parsed_rag_context = json.loads(request.rag_context)
            if not isinstance(parsed_rag_context, list):
                raise ValueError("rag_context no es una lista válida.")
        except (json.JSONDecodeError, ValueError) as e:
            logger.error(f"Error al parsear rag_context: {e}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Formato de rag_context inválido.",
            )

    logger.info(
        f"Petición de chat recibida de la cuenta: {request.account_id} con modo: {request.mode}. Task ID: {task_id}"
    )

    # Obtener el workspace_id del payload si está presente, de lo contrario obtenerlo del hilo
    workspace_id = request.workspace_id if request.workspace_id else None

    if not workspace_id:
        # Si no se proporcionó workspace_id en el payload, obtenerlo del hilo
        thread = await db.scalar(
            select(ChatThread).where(
                ChatThread.id == uuid.UUID(request.thread_id),
                ChatThread.account_id == uuid.UUID(current_account_id),
            )
        )
        if not thread:
            logger.warning(
                f"No se encontró el hilo {request.thread_id} para la cuenta {current_account_id}."
            )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Hilo de chat con id {request.thread_id} no encontrado.",
            )
        workspace_id = str(thread.workspace_id) if thread.workspace_id else None

    # Crear registro de ChatTask para seguimiento de cancelación
    try:
        chat_task = ChatTask(
            id=uuid.UUID(task_id),
            account_id=uuid.UUID(current_account_id),
            thread_id=uuid.UUID(request.thread_id),
            cancelled=False,
            status="running",
        )
        db.add(chat_task)
        await db.commit()
    except Exception as e:
        logger.error(f"Error creando ChatTask: {e}")
        await db.rollback()
        # Continuar de todos modos, la cancelación vía DB no funcionará pero el chat puede continuar

    logger.debug(
        f"DEBUG (api/chat.py): Llamando create_and_run_agent_streaming con thread_id: {request.thread_id}"
    )  # <--- NUEVO LOG
    # Crear y registrar la tarea para permitir cancelación
    task = asyncio.create_task(
        create_and_run_agent_streaming(
            account_id=request.account_id,
            thread_id=request.thread_id,
            task_id=task_id,
            telegram_id=request.telegram_id,
            user_message=request.user_message,
            image_base64=request.image_base64,
            images_base64=request.images_base64,
            document_url=request.document_url,
            mode=request.mode,
            rag_context=parsed_rag_context,
            background_tasks=background_tasks,
            workspace_id=workspace_id,
            context=request.context,  # Pasar el contexto
            engine=request.engine,
            engine_model=request.engine_model,
        )
    )
    # Registrar la tarea
    active_chat_tasks[task_id] = {
        "task": task,
        "account_id": request.account_id,
        "thread_id": request.thread_id,
    }
    # Limpiar registro cuando la tarea termine
    task.add_done_callback(lambda t: active_chat_tasks.pop(task_id, None))

    # Devolver una respuesta inmediata
    return {"thread_id": request.thread_id, "taskId": task_id}


@router.post(
    "/chat-form",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Procesar Mensaje de Chat con FormData",
)
async def handle_chat_form(
    background_tasks: BackgroundTasks,
    thread_id: str = Form(...),
    account_id: str = Form(...),
    telegram_id: Optional[int] = Form(None),
    user_message: Optional[str] = Form(None),
    image_base64: Optional[str] = Form(None),
    images_base64: Optional[List[str]] = Form(None),
    document_url: Optional[str] = Form(None),
    mode: Optional[str] = Form(None),
    rag_context: Optional[str] = Form(None),
    workspace_id: Optional[str] = Form(None),
    context: Optional[str] = Form(None),  # Nuevo campo en FormData
    engine: Optional[str] = Form(None),  # Motor de agente: native | antigravity | opencode
    engine_model: Optional[str] = Form(None),  # Modelo opcional para el motor ACP
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Acepta una solicitud de chat con FormData, inicia una tarea en segundo plano para procesarla
    y devuelve inmediatamente una respuesta 202 Accepted. Los resultados se envían
    a través de WebSocket.
    """
    task_id = str(uuid.uuid4())

    # Parse context if provided
    parsed_context = None
    if context:
        try:
            parsed_context = json.loads(context)
        except json.JSONDecodeError:
            logger.error(f"Error al parsear context JSON: {context}")

    # Parse rag_context if provided
    parsed_rag_context = None
    if rag_context:
        try:
            parsed_rag_context = json.loads(rag_context)
            if not isinstance(parsed_rag_context, list):
                raise ValueError("rag_context no es una lista válida.")
        except (json.JSONDecodeError, ValueError) as e:
            logger.error(f"Error al parsear rag_context: {e}")
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Formato de rag_context inválido.",
            )

    logger.info(
        f"Petición de chat recibida de la cuenta: {account_id} con modo: {mode}. Task ID: {task_id}"
    )

    # Obtener el workspace_id del payload si está presente, de lo contrario obtenerlo del hilo
    final_workspace_id = workspace_id if workspace_id else None

    if not final_workspace_id:
        # Si no se proporcionó workspace_id en el payload, obtenerlo del hilo
        thread = await db.scalar(
            select(ChatThread).where(
                ChatThread.id == uuid.UUID(thread_id),
                ChatThread.account_id == uuid.UUID(current_account_id),
            )
        )
        if not thread:
            logger.warning(
                f"No se encontró el hilo {thread_id} para la cuenta {current_account_id}."
            )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Hilo de chat con id {thread_id} no encontrado.",
            )
        final_workspace_id = str(thread.workspace_id) if thread.workspace_id else None

    # Crear registro de ChatTask para seguimiento de cancelación
    try:
        chat_task = ChatTask(
            id=uuid.UUID(task_id),
            account_id=uuid.UUID(current_account_id),
            thread_id=uuid.UUID(thread_id),
            cancelled=False,
            status="running",
        )
        db.add(chat_task)
        await db.commit()
    except Exception as e:
        logger.error(f"Error creando ChatTask: {e}")
        await db.rollback()
        # Continuar de todos modos, la cancelación vía DB no funcionará pero el chat puede continuar

    logger.debug(
        f"DEBUG (api/chat.py): Llamando create_and_run_agent_streaming con thread_id: {thread_id}"
    )  # <--- NUEVO LOG
    # Crear y registrar la tarea para permitir cancelación
    task = asyncio.create_task(
        create_and_run_agent_streaming(
            account_id=account_id,
            thread_id=thread_id,
            task_id=task_id,
            telegram_id=telegram_id,
            user_message=user_message,
            image_base64=image_base64,
            images_base64=images_base64,
            document_url=document_url,
            mode=mode,
            rag_context=parsed_rag_context,
            background_tasks=background_tasks,
            workspace_id=final_workspace_id,
            context=parsed_context,  # Pasar el contexto parseado
            engine=engine,
            engine_model=engine_model,
        )
    )
    active_chat_tasks[task_id] = {
        "task": task,
        "account_id": account_id,
        "thread_id": thread_id,
    }
    task.add_done_callback(lambda t: active_chat_tasks.pop(task_id, None))

    # Devolver una respuesta inmediata
    return {"thread_id": thread_id, "taskId": task_id}


INTERRUPTED_SUFFIX = "\n\n[⚠️ Respuesta interrumpida — contenido parcial guardado para conservar contexto]"


async def _persist_interrupted_message(
    *,
    thread_id: str,
    task_id: str,
    status: str,
    error_message: Optional[str] = None,
    chat_message_history: Optional[Any] = None,
    human_message_pending: Optional[Any] = None,
) -> Dict[str, Any]:
    """Persiste en el historial el mensaje parcial de una tarea interrumpida.

    Garantiza que:
    1. El HumanMessage del usuario quede guardado (si aún no lo estaba).
    2. El AIMessage parcial (texto + reasoning + trazas de tools) quede guardado,
       aunque sea con un marcador, para que el siguiente turno tenga contexto.
    3. Nunca lanza: los fallos de persistencia solo se loguean.
    Devuelve {"saved_text": str, "saved_reasoning": str}.
    """
    from core.websocket_manager import pop_partial
    from core.agent import sanitize_json_content
    from langchain_core.messages import AIMessage

    saved_text = ""
    saved_reasoning = ""
    try:
        partial_text, partial_reasoning, tool_traces = pop_partial(task_id)

        # Reconstruir historial si no existe (el error pudo ocurrir antes de init).
        history = chat_message_history
        if history is None:
            try:
                db_sync_url = get_postgres_history_connection_url(
                    settings.database_url
                )
                history = PostgresChatMessageHistory(
                    connection_string=db_sync_url,
                    session_id=thread_id,
                    table_name="langchain_chat_history",
                )
            except Exception as hist_err:
                logger.error(
                    f"Error creando historial de fallback para interrupción {task_id}: {hist_err}"
                )
                history = None

        if history is not None:
            # 1. Asegurar mensaje del usuario (evita perder el turno completo
            # si la interrupción ocurrió antes del aadd_messages inicial).
            if human_message_pending is not None:
                try:
                    existing = await history.aget_messages()
                    has_user_turn = any(
                        getattr(m, "type", "") == "human"
                        and str(getattr(m, "content", ""))[:200]
                        == str(getattr(human_message_pending, "content", ""))[:200]
                        for m in existing[-3:]
                    )
                    if not has_user_turn:
                        await history.aadd_messages([human_message_pending])
                except Exception as hum_err:
                    logger.warning(
                        f"No se pudo verificar/guardar HumanMessage en interrupción: {hum_err}"
                    )
                    try:
                        await history.aadd_messages([human_message_pending])
                    except Exception:
                        pass

            # 2. Construir texto parcial con trazas de herramientas para contexto.
            parts: List[str] = []
            if partial_text and partial_text.strip():
                parts.append(partial_text)
            else:
                # Sin tokens: dejar constancia de que el turno existió y por qué se cortó.
                parts.append(
                    "[Respuesta interrumpida antes de generar contenido. "
                    "El usuario pidió algo y el agente fue detenido por "
                    f"{'el usuario' if status == 'cancelled' else 'un error'}; "
                    "continuar desde aquí.]"
                )
            if tool_traces:
                trace_block = "\n".join(f"- {t}" for t in tool_traces[-10:])
                parts.append(f"[Herramientas ejecutadas antes de la interrupción]\n{trace_block}")
            if error_message and status == "error":
                parts.append(f"[Error: {error_message[:500]}]")
            saved_text = "\n\n".join(parts)
            # Sufijo explícito solo si hubo contenido real (no duplica el marcador).
            if partial_text and partial_text.strip() and INTERRUPTED_SUFFIX not in saved_text:
                saved_text = saved_text + INTERRUPTED_SUFFIX
            saved_reasoning = partial_reasoning or ""

            final_kwargs: Dict[str, Any] = {"status": status}
            if saved_reasoning:
                final_kwargs["reasoning"] = saved_reasoning
            content_parts = []
            if saved_reasoning:
                content_parts.append({"type": "reasoning", "content": saved_reasoning})
            if saved_text:
                content_parts.append({"type": "text", "content": saved_text})
            if content_parts:
                final_kwargs["content_parts"] = content_parts

            ai_msg = AIMessage(
                content=sanitize_json_content(saved_text),
                additional_kwargs=sanitize_json_content(final_kwargs),
            )
            await history.aadd_messages([ai_msg])
            logger.info(
                f"Mensaje parcial persistido. thread_id={thread_id} task_id={task_id} "
                f"status={status} chars={len(saved_text)}"
            )
    except Exception as save_err:
        logger.error(f"Error salvando mensaje parcial ({status}): {save_err}", exc_info=True)
    return {"saved_text": saved_text, "saved_reasoning": saved_reasoning}


async def _mark_chat_task_status(task_id: str, status: str) -> None:
    """Actualiza el estado del ChatTask en DB sin romper el flujo ante fallos."""
    try:
        async with SessionLocal() as db:
            await db.execute(
                update(ChatTask)
                .where(ChatTask.id == uuid.UUID(task_id))
                .values(status=status, cancelled=(status == "cancelled"))
            )
            await db.commit()
    except Exception as e:
        logger.warning(f"No se pudo actualizar estado de ChatTask {task_id}: {e}")


async def create_and_run_agent_streaming(
    account_id: str,
    thread_id: str,
    task_id: str,  # Nuevo taskId para seguimiento
    telegram_id: Optional[int],
    user_message: Optional[str],
    image_base64: Optional[str] = None,
    images_base64: Optional[List[str]] = None,
    document_url: Optional[str] = None,
    mode: Optional[str] = None,
    rag_context: Optional[List[Dict[str, str]]] = None,
    background_tasks: Optional[Any] = None,
    workspace_id: Optional[str] = None,
    context: Optional[Dict[str, Any]] = None,  # Nuevo parámetro
    k: int = 5,
    db_session: Optional[
        Any
    ] = None,  # DB session opcional para actualización de estado
    engine: Optional[str] = None,
    engine_model: Optional[str] = None,
):
    """
    Ejecuta el motor de agente seleccionado (Nativo, Antigravity ACP u OpenCode ACP)
    y transmite los resultados a través de WebSockets.
    """
    from core.agent import (
        AgentState,
        sanitize_json_content,
    )
    from core.agent_engines import get_agent_runner
    from langchain_core.messages import HumanMessage, AIMessage, ToolMessage
    from langchain_community.chat_message_histories import PostgresChatMessageHistory
    from core.config import settings
    from core.database import LangchainPgEmbedding
    from sqlalchemy.future import select
    from sqlalchemy.orm import selectinload
    from core.websocket_manager import (
        send_personal_message,
    )  # Asegurarse de que esté importado aquí también si es necesario

    logger.info(
        f"--- Iniciando agente LangGraph para account_id: {account_id}, thread_id: {thread_id} ---"
    )

    should_check_cancellation = db_session is not None
    chunk_count = 0
    cancellation_check_interval = 10  # Check every 10 chunks to avoid DB overload

    try:
        # Determinar el destinatario y el tipo de conexión
        target_account_id = "telegram_bot_service" if telegram_id else account_id
        conn_type = (
            "chat" if telegram_id else None
        )  # El cliente de Telegram se conecta como 'chat'

        # Enviar mensaje de inicio de stream
        stream_start_payload: Dict[str, Any] = {
            "type": "stream_start",
            "thread_id": thread_id,
            "taskId": task_id,
        }
        if engine_model:
            stream_start_payload["model_name"] = engine_model
        await send_personal_message(
            target_account_id,
            stream_start_payload,
            connection_type=conn_type,
        )

        # --- Preparación Inicial ---
        # Si no vino motor explícito (ej. desde Telegram), usar la preferencia guardada del usuario
        if not engine:
            try:
                async with SessionLocal() as db_pref:
                    account_pref = await db_pref.scalar(
                        select(Account).where(Account.id == uuid.UUID(account_id))
                    )
                    if account_pref and account_pref.agent_engine:
                        engine = account_pref.agent_engine
                        if not engine_model and account_pref.agent_engine_model:
                            engine_model = account_pref.agent_engine_model
                        logger.info(
                            f"⚙️ Usando motor de agente guardado para {account_id}: "
                            f"engine={engine}, model={engine_model}"
                        )
            except Exception as pref_err:
                logger.warning(
                    f"⚠️ No se pudo leer preferencia de motor de agente para {account_id}: {pref_err}"
                )

        # Seleccionar motor de agente (native | antigravity | opencode)
        agent_app = get_agent_runner(engine=engine, model=engine_model)
        db_sync_url = get_postgres_history_connection_url(settings.database_url)

        # Robustez: Intentar inicializar el historial con reintentos en caso de fallo de conexión
        chat_message_history = None
        for attempt in range(3):
            try:
                chat_message_history = PostgresChatMessageHistory(
                    connection_string=db_sync_url,
                    session_id=thread_id,
                    table_name="langchain_chat_history",
                )
                # Forzar una pequeña operación para verificar la conexión
                history_messages = await chat_message_history.aget_messages()
                break
            except Exception as e:
                logger.warning(
                    f"⚠️ Intento {attempt + 1} fallido al conectar con el historial de chat: {e}"
                )
                if attempt == 2:
                    logger.error(
                        f"❌ No se pudo inicializar el historial de chat tras 3 intentos: {e}"
                    )
                    raise HTTPException(
                        status_code=500,
                        detail="Error de conexión con la base de datos de historial.",
                    )
                await asyncio.sleep(1)

        # Si rag_context no viene en la request, intentar recuperarlo del hilo (persistent_rag_context)
        if not rag_context:
            try:
                async with SessionLocal() as db_ctx:
                    thread_obj = await db_ctx.scalar(
                        select(ChatThread).where(ChatThread.id == uuid.UUID(thread_id))
                    )
                    if thread_obj and thread_obj.persistent_rag_context:
                        rag_context = thread_obj.persistent_rag_context
                        logger.info(
                            f"Cargado persistent_rag_context del hilo: {len(rag_context)} items."
                        )
            except Exception as e:
                logger.warning(f"Error al cargar persistent_rag_context: {e}")

        # Si context no viene en la request pero rag_context tiene una nota, reconstruir context
        if not context and rag_context:
            for item in rag_context:
                if str(item.get("type") or "").lower() == "note":
                    snap_title = item.get("title") or item.get("name") or "Nota"
                    snap_content = item.get("content") or ""
                    context = {
                        "type": "note",
                        "id": str(item.get("id") or ""),
                        "snapshot": {
                            "title": snap_title,
                            "content": snap_content,
                        },
                        "full_text": f"Título: {snap_title}\n\nContenido:\n{snap_content}",
                    }
                    break

        # Inyección Automática de Contexto de OnlyOffice
        # Leemos el contenido actualizado del documento y lo inyectamos directamente en el rag_context
        # Esto permite que el agente "vea" el documento en cada turno, incluyendo los cambios que acaba de hacer.
        if rag_context:
            onlyoffice_docs = [
                item
                for item in rag_context
                if item.get("type") == "document"
                and "OnlyOffice" in (item.get("topic") or item.get("name") or "")
            ]
            if onlyoffice_docs:
                try:
                    from skills.onlyoffice_skill.scripts.read_onlyoffice_document_tool import (
                        ReadOnlyOfficeDocumentTool,
                    )

                    reader = ReadOnlyOfficeDocumentTool(account_id=account_id)

                    # Crear una copia del rag_context para modificarlo en memoria sin afectar la DB
                    new_rag_context = list(rag_context)

                    # OPTIMIZACIÓN: Cargar documentos OnlyOffice en paralelo para reducir latencia
                    async def _load_onlyoffice_doc(doc_item):
                        content = await reader._arun(document_id=doc_item["id"])
                        return doc_item, content

                    onlyoffice_load_tasks = [_load_onlyoffice_doc(doc) for doc in onlyoffice_docs]
                    onlyoffice_results = await asyncio.gather(*onlyoffice_load_tasks, return_exceptions=True)

                    for result in onlyoffice_results:
                        if isinstance(result, Exception):
                            logger.error(f"Error cargando documento OnlyOffice: {result}")
                            continue
                        doc_to_inject, doc_content = result
                        if doc_content:
                            if isinstance(doc_content, list):
                                text_parts = [
                                    b["text"] for b in doc_content
                                    if isinstance(b, dict) and b.get("type") == "text"
                                ]
                                doc_text = "\n".join(text_parts)
                            else:
                                doc_text = str(doc_content)

                            if "--- CONTENIDO" in doc_text:
                                logger.info(
                                    f"Cargando contenido en vivo del documento OnlyOffice: {doc_to_inject.get('id')}"
                                )
                                idx = new_rag_context.index(doc_to_inject)
                                new_doc = dict(doc_to_inject)
                                new_doc["content"] = (
                                    f"DOCUMENTO ACTUAL ABIERTO POR EL USUARIO:\n\n{doc_text}\n\nRECUERDA: Tienes herramientas para editar este documento directamente si el usuario lo pide."
                                )
                                new_rag_context[idx] = new_doc

                    rag_context = new_rag_context
                    logger.info(
                        "Contenido de los documentos inyectado exitosamente en rag_context."
                    )
                except Exception as e:
                    logger.error(
                        f"Error en la inyección automática de documento en vivo: {e}"
                    )



        # El user_message se mantiene sin modificar aquí.

        # --- Construcción del Mensaje Multimodal y Persistencia de Imágenes ---
        # Si el usuario envía imágenes en base64, las persistimos en disco local para que las herramientas
        # (OnlyOffice, etc.) puedan manipularlas, e inyectamos sus rutas físicas en el prompt.
        raw_images_list: List[str] = []
        if image_base64:
            raw_images_list.append(image_base64)
        if images_base64:
            raw_images_list.extend(images_base64)

        saved_chat_images = persist_chat_images(account_id, raw_images_list)
        image_info_text = ""
        if saved_chat_images:
            lines = [
                "\n\n[📷 IMÁGENES SUBIDAS POR EL USUARIO EN ESTE MENSAJE]:",
                "Puedes usarlas en herramientas de documentos (OnlyOffice edit_onlyoffice_document con 'insert_image') usando su 'image_path':"
            ]
            for s_img in saved_chat_images:
                lines.append(f"- Archivo: {s_img['filename']} | Ruta física local: {s_img['path']}")
            image_info_text = "\n".join(lines)

        safe_user_message = (user_message if user_message is not None else "") + image_info_text
        content_parts: List[Union[str, Dict[str, Any]]] = [
            {"type": "text", "text": safe_user_message}
        ]
        if image_base64:
            logger.info("Adjuntando imagen al mensaje para el LLM.")
            content_parts.append(
                {
                    "type": "image_url",
                    "image_url": {"url": normalize_image_url(image_base64)},
                }
            )
        if images_base64:
            logger.info(
                f"Adjuntando {len(images_base64)} imágenes al mensaje para el LLM."
            )
            for image in images_base64:
                content_parts.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": normalize_image_url(image)},
                    }
                )

        initial_human_message = HumanMessage(
            content=content_parts,
            additional_kwargs={"saved_images": saved_chat_images} if saved_chat_images else {}
        )
        # --- Fin Construcción ---

        initial_state: AgentState = {
            "messages": history_messages + [initial_human_message],
            "account_id": account_id,
            "task_id": task_id,
            "telegram_id": telegram_id,
            "workspace_id": workspace_id,
            "rag_context": rag_context,
            "sources": [],
            "thread_id": thread_id,  # Añadir thread_id al estado inicial
            "context": context,  # Inyectar el contexto
            "loop_count": 0,  # Inicializar contador de bucles
        }

        # Asegurarse de que el historial de mensajes se inicialice con el mensaje del usuario
        # Sanitizar el contenido del mensaje antes de guardarlo
        sanitized_human_message = HumanMessage(
            content=sanitize_json_content(initial_human_message.content),
            additional_kwargs=sanitize_json_content(
                initial_human_message.additional_kwargs
            ),
        )
        await chat_message_history.aadd_messages([sanitized_human_message])

        config: RunnableConfig = {
            "configurable": {"thread_id": thread_id},
            "recursion_limit": 100,
        }  # Castear a RunnableConfig con límite aumentado
        final_graph_state = None
        full_response_text = ""

        async for chunk_data in agent_app.astream(initial_state, config=config):
            final_graph_state = chunk_data
            # Las actualizaciones de streaming (stream_chunk) ahora se manejan directamente
            # desde los nodos en core/agent.py para mayor tiempo real y evitar duplicaciones.

            # Periodic cancellation check
            if should_check_cancellation:
                chunk_count += 1
                if chunk_count % cancellation_check_interval == 0:
                    try:
                        # Query the ChatTask to check cancelled flag
                        stmt = select(ChatTask).where(ChatTask.id == uuid.UUID(task_id))
                        result = await db_session.execute(stmt)
                        chat_task = result.scalars().first()
                        if chat_task and chat_task.cancelled:
                            logger.info(f"Chat task {task_id} cancelled via DB flag.")
                            raise asyncio.CancelledError()
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:
                        logger.warning(f"Error checking cancellation status: {e}")
                        # Continue processing; don't fail just because cancellation check failed

        # El estado final es un diccionario con el nombre del último nodo ejecutado como clave.
        if not final_graph_state or "generateResponse" not in final_graph_state:
            logger.error("El grafo no produjo una salida de 'generateResponse' válida.")
            raise ValueError(
                "El grafo no produjo una salida de 'generateResponse' válida."
            )

        final_node_output = final_graph_state.get("generateResponse", {})
        final_messages = final_node_output.get("messages", [])

        if not final_messages:
            logger.error("La salida final del grafo no contenía mensajes.")
            raise ValueError("La salida final del grafo no contenía mensajes.")

        def _extract_text_content(message: AIMessage) -> str:
            if isinstance(message.content, str):
                return message.content
            if isinstance(message.content, list):
                text = ""
                for part in message.content:
                    if isinstance(part, dict) and part.get("type") == "text":
                        text += part.get("text", "")
                return text
            return ""

        # Buscar primero el último AIMessage con contenido textual para evitar respuestas finales vacías.
        final_ai_message = next(
            (
                msg
                for msg in reversed(final_messages)
                if isinstance(msg, AIMessage) and _extract_text_content(msg).strip()
            ),
            None,
        )

        # Fallback: si ninguno tiene texto, usar el último AIMessage disponible.
        if not final_ai_message:
            final_ai_message = next(
                (msg for msg in reversed(final_messages) if isinstance(msg, AIMessage)),
                None,
            )

        if not final_ai_message:
            logger.error("El grafo no produjo un AIMessage en su estado final.")
            raise ValueError("El grafo no produjo un AIMessage en su estado final.")

        # Extraer el texto final para el evento stream_end
        full_response_text = _extract_text_content(final_ai_message)

        # Guardar el AIMessage final completo en el historial
        logger.info(
            f"DEBUG (create_and_run_agent_streaming): Guardando respuesta final en historial. thread_id: {thread_id}, task_id: {task_id}"
        )

        # Reconstruir content_parts para persistencia en base de datos
        ai_content_parts: List[Dict[str, Any]] = []

        # 1. Extraer razonamiento si existe
        reasoning_text = final_ai_message.additional_kwargs.get(
            "reasoning"
        ) or final_ai_message.additional_kwargs.get("think")
        if reasoning_text:
            ai_content_parts.append({"type": "reasoning", "content": reasoning_text})

        # 2. Identificar el último HumanMessage para procesar solo el turno actual
        last_human_idx = -1
        for idx in range(len(final_messages) - 1, -1, -1):
            if isinstance(final_messages[idx], HumanMessage):
                last_human_idx = idx
                break

        # 3. Extraer mensajes intermedios del turno actual
        intermediate_messages = []
        if last_human_idx != -1:
            intermediate_messages = final_messages[last_human_idx + 1 : -1]

        # 4. Agrupar resultados de herramientas
        tool_results = {}
        for msg in intermediate_messages:
            if isinstance(msg, ToolMessage):
                tool_results[msg.tool_call_id] = msg

        # 5. Parsear llamadas de herramientas
        for msg in intermediate_messages:
            if isinstance(msg, AIMessage) and msg.tool_calls:
                for tool_call in msg.tool_calls:
                    tool_call_id = tool_call.get("id")
                    tool_name = tool_call.get("name")

                    tool_msg = tool_results.get(tool_call_id)
                    status = "end"
                    content = f"Usando {tool_name}..."
                    pty_session = None

                    if tool_msg:
                        content = str(tool_msg.content)
                        if tool_name == "terminal_executor":
                            import re

                            match = re.search(r'data-session-id="([^"]+)"', content)
                            if match:
                                pty_session = {"session_id": match.group(1)}
                                match_cmd = re.search(r'data-cmd="([^"]+)"', content)
                                if match_cmd:
                                    import html

                                    pty_session["command"] = html.unescape(
                                        match_cmd.group(1)
                                    )
                    else:
                        status = "error"

                    ai_content_parts.append(
                        {
                            "type": "tool_call",
                            "content": content,
                            "tool_name": tool_name,
                            "status": status,
                            "pty_session": pty_session,
                            "id": tool_call_id,
                        }
                    )

        # 6. Extraer texto final del AI
        final_text = _extract_text_content(final_ai_message)
        if final_text:
            ai_content_parts.append({"type": "text", "content": final_text})

        # 7. Obtener la sesión PTY para el nivel raíz si aplica
        root_pty_session = None
        for part in ai_content_parts:
            if part.get("type") == "tool_call" and part.get("pty_session"):
                root_pty_session = part["pty_session"]
                break

        # 8. Modificar additional_kwargs
        additional_kwargs = dict(final_ai_message.additional_kwargs)
        additional_kwargs["content_parts"] = ai_content_parts
        if root_pty_session:
            additional_kwargs["pty_session"] = root_pty_session

        resolved_model_name = (
            additional_kwargs.get("model_name")
            or additional_kwargs.get("agent_engine_model")
            or engine_model
        )
        if resolved_model_name:
            additional_kwargs["model_name"] = resolved_model_name

        final_sources = (
            final_ai_message.additional_kwargs.get("sources")
            or final_node_output.get("sources")
            or []
        )
        if final_sources:
            additional_kwargs["sources"] = final_sources

        final_referenced_sources = (
            final_ai_message.additional_kwargs.get("referenced_sources")
            or final_node_output.get("referenced_sources")
            or []
        )
        if final_referenced_sources:
            additional_kwargs["referenced_sources"] = final_referenced_sources

        # Sanitizar el contenido del mensaje antes de guardarlo
        sanitized_additional_kwargs = sanitize_json_content(additional_kwargs)
        sanitized_ai_message = AIMessage(
            content=sanitize_json_content(final_ai_message.content),
            tool_calls=final_ai_message.tool_calls,
            additional_kwargs=sanitized_additional_kwargs,
        )
        await chat_message_history.aadd_messages([sanitized_ai_message])

        # El resto de la lógica para actualizar el título y enviar el evento final
        # Optimization: Calculate message count locally to avoid fetching all messages again
        # Calcular si corresponde renombrar el hilo (aplica siempre, con o sin background_tasks)
        previous_real_messages = [
            m
            for m in history_messages
            if not (
                hasattr(m, "additional_kwargs")
                and m.additional_kwargs.get("role") == "summary"
            )
        ]
        message_count = len(previous_real_messages) + 2  # +1 User, +1 AI

        async with DBSession(SessionLocal) as db:
            thread = await db.get(ChatThread, uuid.UUID(thread_id))
            current_title = thread.title if thread else ""

        should_rename = (current_title == "Nuevo Chat" and message_count >= 2) or (
            message_count >= 10 and message_count % 10 == 0
        )

        if should_rename:
            from core.agent import force_update_thread_title

            logger.info(
                f"[AUTO-TÍTULO] Hilo {thread_id} cumple condición para nombrar/renombrar con {message_count} mensajes. Título actual: '{current_title}'"
            )
            # Siempre usar asyncio.create_task ya que esta función corre dentro de un asyncio.Task
            # (background_tasks de FastAPI puede no ser válido en este contexto)
            import asyncio as _asyncio

            _asyncio.create_task(force_update_thread_title(thread_id))

        # --- Extracción periódica de memorias conversacionales hacia el Grafo de Conocimiento ---
        is_heartbeat_thread = bool(
            thread
            and (
                (thread.platform or "").startswith("heartbeat")
                or (thread.title or "").lower().startswith("heartbeat")
            )
        )
        turn_count = message_count // 2
        if not is_heartbeat_thread:
            from core.conversational_memory_extractor import (
                extract_and_save_conversational_memories,
                should_extract_conversational_memories,
            )

            if should_extract_conversational_memories(turn_count):
                effective_workspace_id = workspace_id or (
                    str(thread.workspace_id)
                    if thread and thread.workspace_id
                    else None
                )
                all_real_messages = list(previous_real_messages) + [
                    sanitized_human_message,
                    sanitized_ai_message,
                ]
                logger.info(
                    f"[AUTO-MEMORY] Hilo {thread_id} alcanzó turno {turn_count}. "
                    f"Programando extracción de memorias hacia el Grafo de Conocimiento."
                )
                asyncio.create_task(
                    extract_and_save_conversational_memories(
                        account_id=str(account_id),
                        thread_id=str(thread_id),
                        messages=all_real_messages,
                        turn_count=turn_count,
                        workspace_id=effective_workspace_id,
                        telegram_id=str(telegram_id) if telegram_id is not None else None,
                    )
                )

        # --- Lógica de Extracción de Fuentes Finales ---
        final_reasoning = final_ai_message.additional_kwargs.get("reasoning", "")
        final_model_name = (
            additional_kwargs.get("model_name")
            or final_ai_message.additional_kwargs.get("model_name")
            or final_ai_message.additional_kwargs.get("agent_engine_model")
            or engine_model
        )

        logger.info(
            f"DEBUG (create_and_run_agent_streaming): Fuentes finales extraídas del AIMessage: {len(final_sources)} fuentes"
        )

        await send_personal_message(
            target_account_id,
            {
                "type": "stream_end",
                "thread_id": thread_id,
                "taskId": task_id,
                "text": full_response_text,
                "reasoning": final_reasoning,
                "sources": final_sources,
                "referenced_sources": final_referenced_sources,
                "model_name": final_model_name,
            },
            connection_type=conn_type,
        )
        await _mark_chat_task_status(task_id, "completed")

    except asyncio.CancelledError:
        logger.info(
            f"Chat task {task_id} cancelled by user. Guardando mensaje parcial."
        )
        _hist = locals().get("chat_message_history")
        _human = locals().get("sanitized_human_message")
        _tgt = locals().get("target_account_id", account_id)
        _conn = locals().get("conn_type")
        saved = await _persist_interrupted_message(
            thread_id=thread_id,
            task_id=task_id,
            status="cancelled",
            chat_message_history=_hist,
            human_message_pending=_human,
        )
        await _mark_chat_task_status(task_id, "cancelled")
        # Avisar al frontend con el parcial para que lo renderice en vez de descartarlo.
        try:
            await send_personal_message(
                _tgt,
                {
                    "type": "stream_end",
                    "thread_id": thread_id,
                    "taskId": task_id,
                    "text": saved.get("saved_text", ""),
                    "reasoning": saved.get("saved_reasoning", ""),
                    "sources": [],
                    "interrupted": True,
                    "status": "cancelled",
                },
                connection_type=_conn,
            )
        except Exception as notify_err:
            logger.warning(f"No se pudo notificar stream_end interrumpido: {notify_err}")

        raise  # Re-raise to ensure task is marked as cancelled
    except Exception as e:
        logger.error(f"Error en streaming agent LangGraph: {e}", exc_info=True)
        _hist = locals().get("chat_message_history")
        _human = locals().get("sanitized_human_message")
        _tgt = locals().get("target_account_id", account_id)
        _conn = locals().get("conn_type")
        saved = await _persist_interrupted_message(
            thread_id=thread_id,
            task_id=task_id,
            status="error",
            error_message=str(e),
            chat_message_history=_hist,
            human_message_pending=_human,
        )
        await _mark_chat_task_status(task_id, "failed")

        await send_personal_message(
            _tgt,
            {
                "type": "error",
                "thread_id": thread_id,
                "taskId": task_id,
                "message": str(e),
                # Incluir el parcial para que el frontend lo conserve y el
                # siguiente turno tenga contexto aunque haya fallado.
                "partial_text": saved.get("saved_text", ""),
                "partial_reasoning": saved.get("saved_reasoning", ""),
                "interrupted": True,
            },
            connection_type=_conn,
        )


@router.post("/tasks/{task_id}/cancel")
async def cancel_chat_task(
    task_id: str,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Cancela una tarea de chat en ejecución.
    Marca el flag en DB (para workers en otro proceso) y cancela la
    tarea asyncio local si existe. El parcial ya acumulado se persiste
    en el historial vía _persist_interrupted_message.
    """
    # 1. Marcar cancelación en DB aunque la tarea no esté en este proceso.
    try:
        await db.execute(
            update(ChatTask)
            .where(ChatTask.id == uuid.UUID(task_id))
            .values(cancelled=True, status="cancelled")
        )
        await db.commit()
    except Exception as e:
        logger.warning(f"No se pudo marcar ChatTask {task_id} como cancelada: {e}")
        try:
            await db.rollback()
        except Exception:
            pass

    if task_id not in active_chat_tasks:
        # La tarea puede estar en otro worker; el flag DB la detendrá en el
        # próximo chequeo de cancelación. Se devuelve 202, no 404, para que el
        # frontend no lo trate como error.
        return {"status": "cancellation_requested", "task_id": task_id}

    task_info = active_chat_tasks[task_id]
    if task_info["account_id"] != current_account_id:
        raise HTTPException(
            status_code=403, detail="Not authorized to cancel this task"
        )

    task = task_info["task"]
    if task.done():
        raise HTTPException(status_code=400, detail="Task already completed")

    task.cancel()
    # The task's done callback will clean up the registry
    return {"status": "cancelled", "task_id": task_id}
