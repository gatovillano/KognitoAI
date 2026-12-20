import uuid
import logging
import asyncio
from typing import List, Dict, Optional
from datetime import datetime, timezone
from pydantic import BaseModel

from fastapi import APIRouter, Depends, HTTPException, status, WebSocket, WebSocketDisconnect, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, or_, and_, desc
from sqlalchemy.orm import selectinload

from core.dependencies import get_db_session
from core.database import Account
from utils.security import get_current_account_id, create_access_token
from core.config import settings
from core.llm_manager import get_main_llm, get_llm_for_user
import jwt

from .models import KognitoChatRoom, KognitoChatParticipant, KognitoChatMessage
from .schemas import (
    UserSummary,
    CreateRoomRequest,
    SendMessageRequest,
    PresentationDocRequest,
    LobbyActionRequest,
    CreateSubRoomRequest,
    GuestJoinRequest,
    GuestJoinResponse,
    RoomResponse,
    MessageResponse,
    ParticipantResponse,
)

logger = logging.getLogger("kognito_chat")
logger.setLevel(logging.INFO)

router = APIRouter(prefix="/api/kognito-chat", tags=["kognito-chat"])


# --- WebSocket Connection Manager ---
class KognitoChatWSManager:
    def __init__(self):
        self.active_connections: Dict[str, List[WebSocket]] = {}

    async def connect(self, room_id: str, websocket: WebSocket):
        await websocket.accept()
        if room_id not in self.active_connections:
            self.active_connections[room_id] = []
        self.active_connections[room_id].append(websocket)

    def disconnect(self, room_id: str, websocket: WebSocket):
        if room_id in self.active_connections:
            if websocket in self.active_connections[room_id]:
                self.active_connections[room_id].remove(websocket)
            if not self.active_connections[room_id]:
                del self.active_connections[room_id]

    async def broadcast_to_room(self, room_id: str, message_data: dict, exclude_ws: Optional[WebSocket] = None):
        if room_id in self.active_connections:
            disconnected = []
            for ws in list(self.active_connections[room_id]):
                if exclude_ws and ws == exclude_ws:
                    continue
                try:
                    await ws.send_json(message_data)
                except Exception as e:
                    logger.warning(f"Error enviando mensaje por WebSocket a sala {room_id}: {e}")
                    disconnected.append(ws)
            for ws in disconnected:
                self.disconnect(room_id, ws)


ws_manager = KognitoChatWSManager()


# --- Helper Function for KAI Mention ---
async def trigger_kai_response(room_id: uuid.UUID, prompt_trigger: str, sender_account_id: Optional[uuid.UUID]):
    """
    Tarea en segundo plano para procesar la mención a @KAI en una sala de chat con transmisión en tiempo real (streaming).
    """
    from core.database import SessionLocal
    kai_msg_id = uuid.uuid4()
    now_iso = datetime.now(timezone.utc).isoformat()

    # 0. Notificar al frontend que KAI ha comenzado a responder
    start_payload = {
        "type": "kai_stream_start",
        "message": {
            "id": str(kai_msg_id),
            "room_id": str(room_id),
            "sender_id": None,
            "sender_name": "KAI",
            "content": "",
            "is_kai": True,
            "created_at": now_iso,
        },
    }
    await ws_manager.broadcast_to_room(str(room_id), start_payload)

    async with SessionLocal() as db:
        try:
            # 1. Obtener los últimos 20 mensajes de la sala para dar contexto a KAI
            stmt = (
                select(KognitoChatMessage)
                .where(KognitoChatMessage.room_id == room_id)
                .order_by(desc(KognitoChatMessage.created_at))
                .limit(20)
            )
            result = await db.execute(stmt)
            recent_msgs = list(reversed(result.scalars().all()))

            # 2. Formatear el historial como contexto
            conversation_history = []
            for msg in recent_msgs:
                role_label = "KAI" if msg.is_kai else (msg.sender_name or "Usuario")
                conversation_history.append(f"[{role_label}]: {msg.content}")

            context_str = "\n".join(conversation_history)

            # 3. Construir el prompt para la IA
            system_instruction = (
                "Eres KAI, la inteligencia artificial asistente y agente integrado de KognitoAI. "
                "Te han mencionado con @KAI en un chat multiusuario de la plataforma. "
                "Responde a los usuarios con cortesía, claridad y precisión usando formato Markdown. "
                "Si la solicitud pide un resumen ('resume', 'resumen', etc.), sintetiza de forma estructurada "
                "y concisa los puntos principales tratados en la conversación anterior."
            )

            prompt = (
                f"{system_instruction}\n\n"
                f"--- CONTEXTO DE LA CONVERSACIÓN RECIENTE ---\n"
                f"{context_str}\n"
                f"--------------------------------------------\n\n"
                f"Responde ahora al último mensaje o solicitud dirigida a @KAI."
            )

            # 4. Obtener LLM e invocar con streaming
            llm = None
            if sender_account_id:
                try:
                    llm = await get_llm_for_user(str(sender_account_id))
                except Exception as e:
                    logger.warning(f"No se pudo cargar LLM específico de usuario: {e}")
            if not llm:
                llm = get_main_llm()

            kai_reply_text = ""
            if not llm:
                kai_reply_text = "⚠️ KAI no está disponible en este momento. Por favor verifica la configuración de LLM en el sistema."
                chunk_payload = {
                    "type": "kai_stream_chunk",
                    "message_id": str(kai_msg_id),
                    "room_id": str(room_id),
                    "chunk": kai_reply_text,
                }
                await ws_manager.broadcast_to_room(str(room_id), chunk_payload)
            else:
                from langchain_core.messages import SystemMessage, HumanMessage
                messages_to_send = [
                    SystemMessage(content=system_instruction),
                    HumanMessage(content=f"--- CONTEXTO DE LA CONVERSACIÓN RECIENTE ---\n{context_str}\n--------------------------------------------\n\nResponde ahora a la solicitud dirigida a @KAI: {prompt_trigger}")
                ]

                try:
                    async for chunk in llm.astream(messages_to_send):
                        content_chunk = getattr(chunk, "content", str(chunk))
                        if content_chunk:
                            kai_reply_text += content_chunk
                            chunk_payload = {
                                "type": "kai_stream_chunk",
                                "message_id": str(kai_msg_id),
                                "room_id": str(room_id),
                                "chunk": content_chunk,
                            }
                            await ws_manager.broadcast_to_room(str(room_id), chunk_payload)
                except Exception as stream_err:
                    logger.error(f"Error durante streaming de KAI: {stream_err}")
                    try:
                        response = await llm.ainvoke(prompt)
                        kai_reply_text = getattr(response, "content", str(response))
                        chunk_payload = {
                            "type": "kai_stream_chunk",
                            "message_id": str(kai_msg_id),
                            "room_id": str(room_id),
                            "chunk": kai_reply_text,
                        }
                        await ws_manager.broadcast_to_room(str(room_id), chunk_payload)
                    except Exception as llm_err2:
                        logger.error(f"Error en fallback LLM para KAI: {llm_err2}")
                        kai_reply_text = f"⚠️ Ocurrió un error al consultar a KAI: {str(llm_err2)}"
                        chunk_payload = {
                            "type": "kai_stream_chunk",
                            "message_id": str(kai_msg_id),
                            "room_id": str(room_id),
                            "chunk": kai_reply_text,
                        }
                        await ws_manager.broadcast_to_room(str(room_id), chunk_payload)

            # 5. Guardar respuesta final de KAI en la base de datos
            kai_message = KognitoChatMessage(
                id=kai_msg_id,
                room_id=room_id,
                sender_id=None,
                sender_name="KAI",
                content=kai_reply_text,
                is_kai=True,
            )
            db.add(kai_message)

            # Actualizar timestamp de la sala
            room = await db.get(KognitoChatRoom, room_id)
            if room:
                room.updated_at = datetime.now(timezone.utc)

            await db.commit()

            # 6. Transmitir evento final de finalización de streaming
            end_payload = {
                "type": "kai_stream_end",
                "message": {
                    "id": str(kai_message.id),
                    "room_id": str(kai_message.room_id),
                    "sender_id": None,
                    "sender_name": "KAI",
                    "content": kai_reply_text,
                    "is_kai": True,
                    "created_at": kai_message.created_at.isoformat(),
                },
            }
            await ws_manager.broadcast_to_room(str(room_id), end_payload)

        except Exception as e:
            logger.error(f"Error procesando la mención a @KAI en sala {room_id}: {e}", exc_info=True)


# --- REST Endpoints ---

@router.get("/users", response_model=List[UserSummary])
async def list_available_users(
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Lista todos los usuarios activos de la misma instancia para iniciar chats.
    """
    curr_uuid = uuid.UUID(current_account_id)
    stmt = (
        select(Account)
        .where(and_(Account.is_active == True, Account.id != curr_uuid))
        .order_by(Account.name, Account.username)
    )
    result = await db.execute(stmt)
    accounts = result.scalars().all()
    return accounts


@router.get("/rooms", response_model=List[RoomResponse])
async def get_user_rooms(
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Obtiene todas las salas de chat en las que participa el usuario autenticado.
    """
    curr_uuid = uuid.UUID(current_account_id)
    
    # Buscar salas donde el usuario es participante
    stmt = (
        select(KognitoChatRoom)
        .join(KognitoChatParticipant)
        .where(KognitoChatParticipant.account_id == curr_uuid)
        .options(
            selectinload(KognitoChatRoom.participants).selectinload(KognitoChatParticipant.account),
            selectinload(KognitoChatRoom.messages),
        )
        .order_by(desc(KognitoChatRoom.updated_at))
    )
    result = await db.execute(stmt)
    rooms = result.scalars().all()

    response_list = []
    for room in rooms:
        # Participantes
        participants_data = []
        for p in room.participants:
            acc = p.account
            participants_data.append(
                ParticipantResponse(
                    account_id=p.account_id,
                    name=acc.name if acc else None,
                    username=acc.username if acc else None,
                    email=acc.email if acc else None,
                    joined_at=p.joined_at,
                )
            )

        # Último mensaje
        last_msg = room.messages[-1] if room.messages else None
        last_msg_resp = None
        if last_msg:
            last_msg_resp = MessageResponse(
                id=last_msg.id,
                room_id=last_msg.room_id,
                sender_id=last_msg.sender_id,
                sender_name=last_msg.sender_name,
                content=last_msg.content,
                is_kai=last_msg.is_kai,
                created_at=last_msg.created_at,
            )

        response_list.append(
            RoomResponse(
                id=room.id,
                name=room.name,
                is_group=room.is_group,
                room_type=getattr(room, "room_type", "default"),
                active_document_id=getattr(room, "active_document_id", None),
                created_by_id=room.created_by_id,
                created_at=room.created_at,
                updated_at=room.updated_at,
                participants=participants_data,
                last_message=last_msg_resp,
            )
        )

    return response_list


@router.post("/rooms", response_model=RoomResponse, status_code=status.HTTP_201_CREATED)
async def create_or_get_room(
    request: CreateRoomRequest,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Crea una nueva sala de chat especificando el tipo de conversación.
    """
    curr_uuid = uuid.UUID(current_account_id)
    target_ids = set(request.participant_ids)
    target_ids.add(curr_uuid)

    # Si es 1 a 1, verificar si ya existe una sala entre estos 2 usuarios
    if not request.is_group and len(target_ids) == 2:
        other_id = [uid for uid in target_ids if uid != curr_uuid][0]
        stmt = (
            select(KognitoChatRoom)
            .where(KognitoChatRoom.is_group == False)
            .join(KognitoChatParticipant)
            .where(KognitoChatParticipant.account_id.in_([curr_uuid, other_id]))
            .options(
                selectinload(KognitoChatRoom.participants).selectinload(KognitoChatParticipant.account),
                selectinload(KognitoChatRoom.messages),
            )
        )
        res = await db.execute(stmt)
        candidate_rooms = res.scalars().all()
        for r in candidate_rooms:
            room_pids = {p.account_id for p in r.participants}
            if room_pids == {curr_uuid, other_id}:
                # Ya existe la sala 1 a 1
                participants_data = [
                    ParticipantResponse(
                        account_id=p.account_id,
                        name=p.account.name if p.account else None,
                        username=p.account.username if p.account else None,
                        email=p.account.email if p.account else None,
                        joined_at=p.joined_at,
                    )
                    for p in r.participants
                ]
                last_msg = r.messages[-1] if r.messages else None
                return RoomResponse(
                    id=r.id,
                    name=r.name,
                    is_group=r.is_group,
                    room_type=getattr(r, "room_type", "default"),
                    active_document_id=getattr(r, "active_document_id", None),
                    created_by_id=r.created_by_id,
                    created_at=r.created_at,
                    updated_at=r.updated_at,
                    participants=participants_data,
                    last_message=MessageResponse.model_validate(last_msg) if last_msg else None,
                )

    # Auto-generar nombre si no se especificó y es grupo o sala sin otros invitados
    room_name = request.name
    if not room_name and (request.is_group or len(target_ids) == 1):
        type_names = {
            "default": "Reunión de Chat",
            "webinar": "Webinar Público",
            "presentation": "Sala de Presentación",
            "voice_room": "Voice Room",
        }
        room_name = type_names.get(request.room_type, "Reunión rápida")

    # Crear nueva sala
    new_room = KognitoChatRoom(
        name=room_name,
        is_group=request.is_group or len(target_ids) == 1,
        room_type=request.room_type or "default",
        created_by_id=curr_uuid,
    )
    db.add(new_room)
    await db.flush()

    # Agregar participantes
    participants_list = []
    for uid in target_ids:
        role_val = "host" if uid == curr_uuid else "participant"
        part = KognitoChatParticipant(room_id=new_room.id, account_id=uid, role=role_val, status="active")
        db.add(part)
        participants_list.append(part)

    await db.commit()

    # Recargar relaciones
    stmt_reload = (
        select(KognitoChatRoom)
        .where(KognitoChatRoom.id == new_room.id)
        .options(
            selectinload(KognitoChatRoom.participants).selectinload(KognitoChatParticipant.account),
            selectinload(KognitoChatRoom.messages),
        )
    )
    reloaded = (await db.execute(stmt_reload)).scalar_one()

    participants_data = [
        ParticipantResponse(
            account_id=p.account_id,
            name=p.account.name if p.account else None,
            username=p.account.username if p.account else None,
            email=p.account.email if p.account else None,
            status=getattr(p, "status", "active"),
            role=getattr(p, "role", "participant"),
            joined_at=p.joined_at,
        )
        for p in reloaded.participants
    ]

    return RoomResponse(
        id=reloaded.id,
        name=reloaded.name,
        is_group=reloaded.is_group,
        room_type=getattr(reloaded, "room_type", "default"),
        active_document_id=getattr(reloaded, "active_document_id", None),
        parent_room_id=getattr(reloaded, "parent_room_id", None),
        created_by_id=reloaded.created_by_id,
        created_at=reloaded.created_at,
        updated_at=reloaded.updated_at,
        participants=participants_data,
        last_message=None,
    )


@router.get("/rooms/{room_id}", response_model=RoomResponse)
async def get_room_by_id(
    room_id: uuid.UUID,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Obtiene los detalles completos de una sala de chat específica por su ID.
    """
    curr_uuid = uuid.UUID(current_account_id)

    stmt = (
        select(KognitoChatRoom)
        .where(KognitoChatRoom.id == room_id)
        .options(
            selectinload(KognitoChatRoom.participants).selectinload(KognitoChatParticipant.account),
            selectinload(KognitoChatRoom.messages),
        )
    )
    result = await db.execute(stmt)
    room = result.scalar_one_or_none()

    if not room:
        raise HTTPException(status_code=404, detail="Sala no encontrada")

    # Verificar que el usuario solicitante es participante
    is_part = any(p.account_id == curr_uuid for p in room.participants)
    if not is_part:
        raise HTTPException(status_code=403, detail="No tienes acceso a esta sala")

    participants_data = [
        ParticipantResponse(
            account_id=p.account_id,
            name=p.account.name if p.account else None,
            username=p.account.username if p.account else None,
            email=p.account.email if p.account else None,
            status=getattr(p, "status", "active"),
            role=getattr(p, "role", "participant"),
            joined_at=p.joined_at,
        )
        for p in room.participants
    ]

    last_msg = room.messages[-1] if room.messages else None

    return RoomResponse(
        id=room.id,
        name=room.name,
        is_group=room.is_group,
        room_type=getattr(room, "room_type", "default"),
        active_document_id=getattr(room, "active_document_id", None),
        parent_room_id=getattr(room, "parent_room_id", None),
        created_by_id=room.created_by_id,
        created_at=room.created_at,
        updated_at=room.updated_at,
        participants=participants_data,
        last_message=MessageResponse.model_validate(last_msg) if last_msg else None,
    )


# --- Endpoint público: info básica de sala (sin autenticación) ---

@router.get("/rooms/{room_id}/public")
async def get_room_public_info(
    room_id: uuid.UUID,
    db: AsyncSession = Depends(get_db_session),
):
    """
    Devuelve información pública de una sala de chat sin requerir autenticación.
    Permite mostrar la pantalla de bienvenida del enlace de invitación.
    """
    room = await db.get(KognitoChatRoom, room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Sala no encontrada")

    return {
        "id": str(room.id),
        "name": room.name,
        "room_type": getattr(room, "room_type", "default"),
        "is_group": room.is_group,
        "created_at": room.created_at.isoformat() if room.created_at else None,
    }


@router.post("/rooms/{room_id}/guest-join", response_model=GuestJoinResponse)
async def guest_join_room(
    room_id: uuid.UUID,
    request: GuestJoinRequest,
    db: AsyncSession = Depends(get_db_session),
):
    """
    Permite a un usuario sin cuenta unirse como invitado con su nombre.
    Crea una cuenta de invitado temporal y devuelve un token JWT.
    """
    room = await db.get(KognitoChatRoom, room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Sala no encontrada")

    guest_uuid = uuid.uuid4()
    guest_name = f"{request.name.strip()} (Invitado)"
    guest_username = f"guest_{guest_uuid.hex[:8]}"

    guest_account = Account(
        id=guest_uuid,
        name=guest_name,
        username=guest_username,
        email=f"{guest_username}@kognito.guest",
        is_active=True,
    )
    db.add(guest_account)
    await db.flush()

    is_webinar = getattr(room, "room_type", "default") == "webinar"
    initial_status = "waiting_in_lobby" if is_webinar else "active"

    new_participant = KognitoChatParticipant(
        room_id=room_id,
        account_id=guest_uuid,
        status=initial_status,
        role="participant",
    )
    db.add(new_participant)
    await db.commit()

    if initial_status == "waiting_in_lobby":
        await ws_manager.broadcast_to_room(
            str(room_id),
            {
                "type": "lobby_user_joined",
                "room_id": str(room_id),
                "account_id": str(guest_uuid),
                "name": guest_name,
            },
        )

    # Generar token JWT de acceso para el invitado
    access_token = create_access_token({"sub": str(guest_uuid)})

    # Recargar sala con relaciones
    stmt_reload = (
        select(KognitoChatRoom)
        .where(KognitoChatRoom.id == room_id)
        .options(
            selectinload(KognitoChatRoom.participants).selectinload(KognitoChatParticipant.account),
            selectinload(KognitoChatRoom.messages),
        )
    )
    reloaded = (await db.execute(stmt_reload)).scalar_one()

    participants_data = [
        ParticipantResponse(
            account_id=p.account_id,
            name=p.account.name if p.account else None,
            username=p.account.username if p.account else None,
            email=p.account.email if p.account else None,
            status=getattr(p, "status", "active"),
            role=getattr(p, "role", "participant"),
            joined_at=p.joined_at,
        )
        for p in reloaded.participants
    ]

    last_msg = reloaded.messages[-1] if reloaded.messages else None

    room_resp = RoomResponse(
        id=reloaded.id,
        name=reloaded.name,
        is_group=reloaded.is_group,
        room_type=getattr(reloaded, "room_type", "default"),
        active_document_id=getattr(reloaded, "active_document_id", None),
        parent_room_id=getattr(reloaded, "parent_room_id", None),
        created_by_id=reloaded.created_by_id,
        created_at=reloaded.created_at,
        updated_at=reloaded.updated_at,
        participants=participants_data,
        last_message=MessageResponse.model_validate(last_msg) if last_msg else None,
    )

    return GuestJoinResponse(
        access_token=access_token,
        token_type="bearer",
        account_id=guest_uuid,
        name=guest_name,
        status=initial_status,
        room=room_resp,
    )


@router.post("/rooms/{room_id}/join", response_model=RoomResponse)
async def join_room_by_link(
    room_id: uuid.UUID,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Permite a un usuario unirse a una sala existente mediante enlace.
    En salas de tipo 'webinar', los invitados ingresan a la Sala de Espera (Lobby).
    """
    curr_uuid = uuid.UUID(current_account_id)
    room = await db.get(KognitoChatRoom, room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Sala no encontrada")

    # Verificar si el usuario ya es participante
    stmt = select(KognitoChatParticipant).where(
        KognitoChatParticipant.room_id == room_id,
        KognitoChatParticipant.account_id == curr_uuid,
    )
    existing_participant = (await db.execute(stmt)).scalar_one_or_none()

    # Si es webinar y no es el creador, entra a la sala de espera
    is_webinar = getattr(room, "room_type", "default") == "webinar"
    is_creator = room.created_by_id == curr_uuid
    initial_status = "waiting_in_lobby" if (is_webinar and not is_creator) else "active"
    initial_role = "host" if is_creator else "participant"

    if not existing_participant:
        new_part = KognitoChatParticipant(
            room_id=room_id,
            account_id=curr_uuid,
            status=initial_status,
            role=initial_role,
        )
        db.add(new_part)
        await db.commit()

        # Notificar al anfitrión si entra a la sala de espera
        if initial_status == "waiting_in_lobby":
            curr_account = await db.get(Account, curr_uuid)
            user_name = curr_account.name or curr_account.username if curr_account else "Participante"
            await ws_manager.broadcast_to_room(
                str(room_id),
                {
                    "type": "lobby_user_joined",
                    "room_id": str(room_id),
                    "account_id": str(curr_uuid),
                    "name": user_name,
                },
            )

    # Recargar sala con relaciones
    stmt_reload = (
        select(KognitoChatRoom)
        .where(KognitoChatRoom.id == room_id)
        .options(
            selectinload(KognitoChatRoom.participants).selectinload(KognitoChatParticipant.account),
            selectinload(KognitoChatRoom.messages),
        )
    )
    reloaded = (await db.execute(stmt_reload)).scalar_one()

    participants_data = [
        ParticipantResponse(
            account_id=p.account_id,
            name=p.account.name if p.account else None,
            username=p.account.username if p.account else None,
            email=p.account.email if p.account else None,
            status=getattr(p, "status", "active"),
            role=getattr(p, "role", "participant"),
            joined_at=p.joined_at,
        )
        for p in reloaded.participants
    ]

    last_msg = reloaded.messages[-1] if reloaded.messages else None

    return RoomResponse(
        id=reloaded.id,
        name=reloaded.name,
        is_group=reloaded.is_group,
        room_type=getattr(reloaded, "room_type", "default"),
        active_document_id=getattr(reloaded, "active_document_id", None),
        parent_room_id=getattr(reloaded, "parent_room_id", None),
        created_by_id=reloaded.created_by_id,
        created_at=reloaded.created_at,
        updated_at=reloaded.updated_at,
        participants=participants_data,
        last_message=MessageResponse.model_validate(last_msg) if last_msg else None,
    )


@router.get("/rooms/{room_id}/messages", response_model=List[MessageResponse])
async def get_room_messages(
    room_id: uuid.UUID,
    limit: int = Query(50, ge=1, le=200),
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Obtiene el historial de mensajes de una sala de chat.
    """
    curr_uuid = uuid.UUID(current_account_id)

    # Verificar que el usuario pertenece a la sala
    part_stmt = select(KognitoChatParticipant).where(
        and_(KognitoChatParticipant.room_id == room_id, KognitoChatParticipant.account_id == curr_uuid)
    )
    part_res = await db.execute(part_stmt)
    if not part_res.scalar_one_or_none():
        raise HTTPException(status_code=403, detail="No tienes acceso a esta sala de chat.")

    stmt = (
        select(KognitoChatMessage)
        .where(KognitoChatMessage.room_id == room_id)
        .order_by(desc(KognitoChatMessage.created_at))
        .limit(limit)
    )
    result = await db.execute(stmt)
    messages = list(reversed(result.scalars().all()))

    return [
        MessageResponse(
            id=m.id,
            room_id=m.room_id,
            sender_id=m.sender_id,
            sender_name=m.sender_name,
            content=m.content,
            is_kai=m.is_kai,
            created_at=m.created_at,
        )
        for m in messages
    ]


@router.post("/rooms/{room_id}/messages", response_model=MessageResponse, status_code=status.HTTP_201_CREATED)
async def send_room_message(
    room_id: uuid.UUID,
    request: SendMessageRequest,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Envía un mensaje a la sala de chat e involucra a @KAI si se encuentra mencionado en el texto.
    """
    curr_uuid = uuid.UUID(current_account_id)

    # Verificar participante
    part_stmt = select(KognitoChatParticipant).where(
        and_(KognitoChatParticipant.room_id == room_id, KognitoChatParticipant.account_id == curr_uuid)
    )
    part_res = await db.execute(part_stmt)
    if not part_res.scalar_one_or_none():
        raise HTTPException(status_code=403, detail="No tienes acceso a esta sala de chat.")

    # Cargar cuenta del usuario remitente
    curr_account = await db.get(Account, curr_uuid)
    sender_name = curr_account.name or curr_account.username or "Usuario"

    # Guardar mensaje del usuario
    user_msg = KognitoChatMessage(
        room_id=room_id,
        sender_id=curr_uuid,
        sender_name=sender_name,
        content=request.content,
        is_kai=False,
    )
    db.add(user_msg)

    # Actualizar sala
    room = await db.get(KognitoChatRoom, room_id)
    if room:
        room.updated_at = datetime.now(timezone.utc)

    await db.commit()
    await db.refresh(user_msg)

    # Transmitir por WebSocket mensaje del usuario
    msg_payload = {
        "type": "new_message",
        "message": {
            "id": str(user_msg.id),
            "room_id": str(user_msg.room_id),
            "sender_id": str(user_msg.sender_id),
            "sender_name": user_msg.sender_name,
            "content": user_msg.content,
            "is_kai": False,
            "created_at": user_msg.created_at.isoformat(),
        },
    }
    await ws_manager.broadcast_to_room(str(room_id), msg_payload)

    # Detectar si se menciona a @KAI
    if "@KAI" in request.content.upper() or "@kai" in request.content.lower():
        asyncio.create_task(trigger_kai_response(room_id, request.content, curr_uuid))

    return MessageResponse(
        id=user_msg.id,
        room_id=user_msg.room_id,
        sender_id=user_msg.sender_id,
        sender_name=user_msg.sender_name,
        content=user_msg.content,
        is_kai=user_msg.is_kai,
        created_at=user_msg.created_at,
    )


@router.post("/rooms/{room_id}/presentation-doc")
async def set_room_presentation_doc(
    room_id: uuid.UUID,
    request: PresentationDocRequest,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Asigna o borra el documento OnlyOffice proyectado en la sala de presentación.
    """
    room = await db.get(KognitoChatRoom, room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Sala no encontrada")

    room.active_document_id = request.document_id
    room.updated_at = datetime.now(timezone.utc)
    await db.commit()

    # Transmitir por WebSocket la actualización del documento proyectado
    await ws_manager.broadcast_to_room(
        str(room_id),
        {
            "type": "presentation_doc_updated",
            "room_id": str(room_id),
            "document_id": request.document_id,
        },
    )

    return {"status": "success", "document_id": request.document_id}


# --- Moderación de Sala de Espera (Lobby) ---

@router.post("/rooms/{room_id}/lobby/{participant_account_id}")
async def moderate_lobby_participant(
    room_id: uuid.UUID,
    participant_account_id: uuid.UUID,
    request: LobbyActionRequest,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Admite o rechaza a un usuario en la Sala de Espera (Lobby) del Webinar.
    """
    curr_uuid = uuid.UUID(current_account_id)
    room = await db.get(KognitoChatRoom, room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Sala no encontrada")

    if room.created_by_id != curr_uuid:
        raise HTTPException(status_code=403, detail="Solo el anfitrión puede moderar la sala de espera")

    stmt = select(KognitoChatParticipant).where(
        and_(
            KognitoChatParticipant.room_id == room_id,
            KognitoChatParticipant.account_id == participant_account_id,
        )
    )
    participant = (await db.execute(stmt)).scalar_one_or_none()

    if not participant:
        raise HTTPException(status_code=404, detail="Participante no encontrado")

    if request.action == "admit":
        participant.status = "active"
        await db.commit()
        await ws_manager.broadcast_to_room(
            str(room_id),
            {
                "type": "lobby_user_admitted",
                "room_id": str(room_id),
                "account_id": str(participant_account_id),
            },
        )
        return {"status": "admitted"}
    elif request.action == "reject":
        participant.status = "rejected"
        await db.commit()
        await ws_manager.broadcast_to_room(
            str(room_id),
            {
                "type": "lobby_user_rejected",
                "room_id": str(room_id),
                "account_id": str(participant_account_id),
            },
        )
        return {"status": "rejected"}
    else:
        raise HTTPException(status_code=400, detail="Acción no válida")


# --- Sub-salas (Breakout Rooms) ---

@router.post("/rooms/{room_id}/subrooms", response_model=RoomResponse, status_code=status.HTTP_201_CREATED)
async def create_subroom(
    room_id: uuid.UUID,
    request: CreateSubRoomRequest,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Crea una sub-sala (breakout room) vinculada a una sala principal.
    """
    curr_uuid = uuid.UUID(current_account_id)
    parent_room = await db.get(KognitoChatRoom, room_id)
    if not parent_room:
        raise HTTPException(status_code=404, detail="Sala principal no encontrada")

    new_subroom = KognitoChatRoom(
        name=request.name,
        is_group=True,
        room_type=request.room_type or "default",
        parent_room_id=room_id,
        created_by_id=curr_uuid,
    )
    db.add(new_subroom)
    await db.flush()

    part = KognitoChatParticipant(room_id=new_subroom.id, account_id=curr_uuid, role="host", status="active")
    db.add(part)
    await db.commit()

    await ws_manager.broadcast_to_room(
        str(room_id),
        {
            "type": "subroom_created",
            "parent_room_id": str(room_id),
            "subroom_id": str(new_subroom.id),
            "name": new_subroom.name,
        },
    )

    stmt_reload = (
        select(KognitoChatRoom)
        .where(KognitoChatRoom.id == new_subroom.id)
        .options(
            selectinload(KognitoChatRoom.participants).selectinload(KognitoChatParticipant.account),
            selectinload(KognitoChatRoom.messages),
        )
    )
    reloaded = (await db.execute(stmt_reload)).scalar_one()

    participants_data = [
        ParticipantResponse(
            account_id=p.account_id,
            name=p.account.name if p.account else None,
            username=p.account.username if p.account else None,
            email=p.account.email if p.account else None,
            status=getattr(p, "status", "active"),
            role=getattr(p, "role", "participant"),
            joined_at=p.joined_at,
        )
        for p in reloaded.participants
    ]

    return RoomResponse(
        id=reloaded.id,
        name=reloaded.name,
        is_group=reloaded.is_group,
        room_type=getattr(reloaded, "room_type", "default"),
        active_document_id=getattr(reloaded, "active_document_id", None),
        parent_room_id=reloaded.parent_room_id,
        created_by_id=reloaded.created_by_id,
        created_at=reloaded.created_at,
        updated_at=reloaded.updated_at,
        participants=participants_data,
        last_message=None,
    )


@router.get("/rooms/{room_id}/subrooms", response_model=List[RoomResponse])
async def get_subrooms(
    room_id: uuid.UUID,
    current_account_id: str = Depends(get_current_account_id),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Obtiene todas las sub-salas (breakout rooms) pertenecientes a una sala principal.
    """
    stmt = (
        select(KognitoChatRoom)
        .where(KognitoChatRoom.parent_room_id == room_id)
        .options(
            selectinload(KognitoChatRoom.participants).selectinload(KognitoChatParticipant.account),
            selectinload(KognitoChatRoom.messages),
        )
        .order_by(desc(KognitoChatRoom.created_at))
    )
    result = await db.execute(stmt)
    subrooms = result.scalars().all()

    response_list = []
    for r in subrooms:
        participants_data = [
            ParticipantResponse(
                account_id=p.account_id,
                name=p.account.name if p.account else None,
                username=p.account.username if p.account else None,
                email=p.account.email if p.account else None,
                status=getattr(p, "status", "active"),
                role=getattr(p, "role", "participant"),
                joined_at=p.joined_at,
            )
            for p in r.participants
        ]
        response_list.append(
            RoomResponse(
                id=r.id,
                name=r.name,
                is_group=r.is_group,
                room_type=getattr(r, "room_type", "default"),
                active_document_id=getattr(r, "active_document_id", None),
                parent_room_id=r.parent_room_id,
                created_by_id=r.created_by_id,
                created_at=r.created_at,
                updated_at=r.updated_at,
                participants=participants_data,
                last_message=None,
            )
        )

    return response_list


# --- WebSocket Endpoint ---

@router.websocket("/ws/{room_id}")
async def chat_websocket_endpoint(
    websocket: WebSocket,
    room_id: str,
    token: Optional[str] = Query(None),
):
    """
    Endpoint de WebSocket para mensajería en tiempo real en salas de KognitoChat.
    """
    if not token:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    try:
        payload = jwt.decode(token, settings.jwt_secret_key, algorithms=["HS256"], leeway=60)
        account_id = payload.get("sub")
        if not account_id:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return
    except Exception as e:
        logger.warning(f"Autenticación fallida en WebSocket KognitoChat: {e}")
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await ws_manager.connect(room_id, websocket)
    try:
        while True:
            # Escuchar pings o mensajes de señalización WebRTC del cliente
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_text("pong")
            else:
                try:
                    import json
                    parsed = json.loads(data)
                    msg_type = parsed.get("type")
                    if msg_type in ["call_initiate", "webrtc_signal", "call_end", "call_accept", "call_reject"]:
                        # Relayea el mensaje de señalización WebRTC al resto de clientes de la sala
                        parsed["sender_account_id"] = account_id
                        await ws_manager.broadcast_to_room(room_id, parsed, exclude_ws=websocket)
                except Exception as json_err:
                    pass
    except WebSocketDisconnect:
        ws_manager.disconnect(room_id, websocket)
    except Exception as e:
        logger.error(f"Excepción en WebSocket de KognitoChat para sala {room_id}: {e}")
        ws_manager.disconnect(room_id, websocket)
