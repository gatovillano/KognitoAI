import uuid
from datetime import datetime, timezone
from sqlalchemy import Column, String, Boolean, DateTime, Text, ForeignKey
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from core.database import Base


class KognitoChatRoom(Base):
    __tablename__ = "kognito_chat_rooms"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String(255), nullable=True, comment="Nombre de la sala o nulo para chats 1 a 1")
    is_group = Column(Boolean, default=False, nullable=False, comment="Indica si es un chat grupal")
    room_type = Column(String(50), default="default", nullable=False, comment="Tipo de conversación: default, webinar, presentation, voice_room")
    active_document_id = Column(String(255), nullable=True, comment="ID del documento OnlyOffice actualmente proyectado")
    parent_room_id = Column(UUID(as_uuid=True), ForeignKey("kognito_chat_rooms.id", ondelete="CASCADE"), nullable=True, comment="ID de la sala padre para sub-salas")
    created_by_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False)

    # Relaciones
    participants = relationship("KognitoChatParticipant", back_populates="room", cascade="all, delete-orphan")
    messages = relationship("KognitoChatMessage", back_populates="room", cascade="all, delete-orphan", order_by="KognitoChatMessage.created_at")


class KognitoChatParticipant(Base):
    __tablename__ = "kognito_chat_participants"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    room_id = Column(UUID(as_uuid=True), ForeignKey("kognito_chat_rooms.id", ondelete="CASCADE"), nullable=False, index=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    status = Column(String(50), default="active", nullable=False, comment="Estado: active, waiting_in_lobby, rejected")
    role = Column(String(50), default="participant", nullable=False, comment="Rol: host, participant, listener")
    joined_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    last_read_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    room = relationship("KognitoChatRoom", back_populates="participants")
    account = relationship("Account", lazy="joined")


class KognitoChatMessage(Base):
    __tablename__ = "kognito_chat_messages"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    room_id = Column(UUID(as_uuid=True), ForeignKey("kognito_chat_rooms.id", ondelete="CASCADE"), nullable=False, index=True)
    sender_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True, index=True)
    sender_name = Column(String(255), nullable=False, default="KAI")
    content = Column(Text, nullable=False)
    is_kai = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)

    room = relationship("KognitoChatRoom", back_populates="messages")
    sender = relationship("Account", lazy="joined")
