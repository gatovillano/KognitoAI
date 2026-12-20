import uuid
from datetime import datetime
from typing import Optional, List
from pydantic import BaseModel, Field


class UserSummary(BaseModel):
    id: uuid.UUID
    name: Optional[str] = None
    username: Optional[str] = None
    email: Optional[str] = None

    class Config:
        from_attributes = True


class CreateRoomRequest(BaseModel):
    participant_ids: Optional[List[uuid.UUID]] = Field(default=[], description="Lista de IDs de usuarios a incluir en el chat (opcional)")
    name: Optional[str] = Field(None, description="Nombre de la sala (opcional para chats grupales)")
    is_group: bool = Field(False, description="Indica si se trata de un chat de grupo")
    room_type: str = Field("default", description="Tipo de conversación: default, webinar, presentation, voice_room")


class SendMessageRequest(BaseModel):
    content: str = Field(..., min_length=1, description="Contenido del mensaje a enviar")


class PresentationDocRequest(BaseModel):
    document_id: Optional[str] = Field(None, description="ID del documento OnlyOffice a proyectar en la sala")


class LobbyActionRequest(BaseModel):
    action: str = Field(..., description="Acción a realizar: 'admit' o 'reject'")


class CreateSubRoomRequest(BaseModel):
    name: str = Field(..., min_length=1, description="Nombre de la sub-sala (breakout room)")
    room_type: str = Field("default", description="Tipo de conversación de la sub-sala")


class ParticipantResponse(BaseModel):
    account_id: uuid.UUID
    name: Optional[str] = None
    username: Optional[str] = None
    email: Optional[str] = None
    status: str = "active"
    role: str = "participant"
    joined_at: datetime

    class Config:
        from_attributes = True


class MessageResponse(BaseModel):
    id: uuid.UUID
    room_id: uuid.UUID
    sender_id: Optional[uuid.UUID] = None
    sender_name: str
    content: str
    is_kai: bool
    created_at: datetime

    class Config:
        from_attributes = True


class RoomResponse(BaseModel):
    id: uuid.UUID
    name: Optional[str] = None
    is_group: bool
    room_type: str = "default"
    active_document_id: Optional[str] = None
    parent_room_id: Optional[uuid.UUID] = None
    created_by_id: Optional[uuid.UUID] = None
    created_at: datetime
    updated_at: datetime
    participants: List[ParticipantResponse] = []
    last_message: Optional[MessageResponse] = None

    class Config:
        from_attributes = True


class GuestJoinRequest(BaseModel):
    name: str = Field(..., min_length=1, description="Nombre del invitado")


class GuestJoinResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    account_id: uuid.UUID
    name: str
    status: Optional[str] = "active"
    room: RoomResponse
