import uuid
from datetime import datetime, timezone
from sqlalchemy import Column, String, Boolean, DateTime, Text, ForeignKey, Integer, JSON, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
try:
    from pgvector.sqlalchemy import Vector
except Exception:
    Vector = None
from core.database import Base


class BoardroomCompany(Base):
    __tablename__ = "boardroom_companies"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    workspace_id = Column(UUID(as_uuid=True), nullable=True, index=True, comment="Workspace de KognitoAI asociado")
    name = Column(String(255), nullable=False)
    mission = Column(Text, nullable=True, comment="Misión, giro y objetivos de la empresa")
    context_summary = Column(Text, nullable=True, comment="Contexto operativo compartido entre todos los agentes")
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False)

    agents = relationship("BoardroomAgent", back_populates="company", cascade="all, delete-orphan", order_by="BoardroomAgent.sort_order")
    meetings = relationship("BoardroomMeeting", back_populates="company", cascade="all, delete-orphan", order_by="BoardroomMeeting.started_at.desc()")
    shares = relationship("BoardroomCompanyShare", back_populates="company", cascade="all, delete-orphan")


class BoardroomCompanyShare(Base):
    __tablename__ = "boardroom_company_shares"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_companies.id", ondelete="CASCADE"), nullable=False, index=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String(32), nullable=False, default="editor", comment="editor | viewer")
    shared_by_account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False)

    __table_args__ = (
        UniqueConstraint("company_id", "account_id", name="uq_boardroom_company_share_company_account"),
    )

    company = relationship("BoardroomCompany", back_populates="shares")


class BoardroomAgent(Base):
    __tablename__ = "boardroom_agents"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_companies.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(120), nullable=False)
    role_title = Column(String(160), nullable=False)
    department = Column(String(120), nullable=True, default="General")
    system_prompt = Column(Text, nullable=False)
    voice_id = Column(String(120), nullable=False, default="ef_dora", comment="Voz en kokoro-tts (Kokoro ONNX o Edge-TTS); fallback si ElevenLabs no está disponible")
    voice_speed = Column(String(16), nullable=False, default="1.0")
    tts_engine = Column(String(16), nullable=False, default="auto", comment="auto | elevenlabs | kokoro")
    elevenlabs_voice_id = Column(String(120), nullable=True, comment="ID de voz en ElevenLabs (si se configura)")
    avatar_color = Column(String(32), nullable=False, default="#6366f1")
    avatar_emoji = Column(String(16), nullable=True, default="🤖")
    allowed_tools = Column(JSON, nullable=False, default=list)
    is_moderator = Column(Boolean, default=False, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    sort_order = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    company = relationship("BoardroomCompany", back_populates="agents")


class BoardroomMeeting(Base):
    __tablename__ = "boardroom_meetings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_companies.id", ondelete="CASCADE"), nullable=False, index=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    agenda = Column(Text, nullable=True)
    status = Column(String(32), default="active", nullable=False, comment="active | ended")
    mode = Column(String(32), default="webrtc", nullable=False, comment="webrtc | text")
    participant_agent_ids = Column(JSON, nullable=False, default=list, comment="IDs de agentes convocados; vacío = todo el equipo activo")
    active_document_id = Column(String(255), nullable=True, comment="ID del documento OnlyOffice proyectado")
    thread_id = Column(
        UUID(as_uuid=True),
        ForeignKey("boardroom_chat_threads.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="Hilo común (chat 1 a 1 / grupal) que comparte historial con esta videollamada",
    )
    summary_markdown = Column(Text, nullable=True)
    summary_note_id = Column(Integer, nullable=True, comment="ID de la nota creada en NotesManager")
    created_tasks_count = Column(Integer, default=0, nullable=False)
    started_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    ended_at = Column(DateTime(timezone=True), nullable=True)

    company = relationship("BoardroomCompany", back_populates="meetings")
    turns = relationship("BoardroomTurn", back_populates="meeting", cascade="all, delete-orphan", order_by="BoardroomTurn.created_at")


class BoardroomTurn(Base):
    __tablename__ = "boardroom_turns"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    meeting_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_meetings.id", ondelete="CASCADE"), nullable=False, index=True)
    speaker_type = Column(String(20), nullable=False, comment="user | agent | system")
    agent_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_agents.id", ondelete="SET NULL"), nullable=True)
    speaker_name = Column(String(120), nullable=False)
    speaker_role = Column(String(160), nullable=True)
    content = Column(Text, nullable=False, comment="Texto hablado / principal")
    artifact_markdown = Column(Text, nullable=True, comment="Detalle técnico o tabla enviada al panel lateral")
    attachments = Column(JSON, nullable=True, default=list, comment="Metadatos y miniaturas de archivos adjuntos enviados por el usuario")
    sources = Column(JSON, nullable=True, default=list, comment="Fuentes citadas por el agente en este turno")
    voice_id = Column(String(120), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)

    meeting = relationship("BoardroomMeeting", back_populates="turns")


class BoardroomChatThread(Base):
    __tablename__ = "boardroom_chat_threads"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_companies.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_agents.id", ondelete="CASCADE"), nullable=False, index=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(200), nullable=False, default="Nueva conversación")
    invited_agent_ids = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False, index=True)


class BoardroomDirectMessage(Base):
    __tablename__ = "boardroom_direct_messages"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_companies.id", ondelete="CASCADE"), nullable=False, index=True)
    agent_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_agents.id", ondelete="CASCADE"), nullable=False, index=True)
    thread_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_chat_threads.id", ondelete="CASCADE"), nullable=True, index=True)
    speaker_agent_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_agents.id", ondelete="SET NULL"), nullable=True, index=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String(20), nullable=False, comment="user | agent")
    content = Column(Text, nullable=False)
    artifact_markdown = Column(Text, nullable=True, comment="Entregable [[ARTEFACTO]] separado del contenido principal (igual que en videollamada)")
    attachments = Column(JSON, nullable=True, default=list, comment="Metadatos y miniaturas de archivos adjuntos enviados por el usuario")
    sources = Column(JSON, nullable=True, default=list, comment="Fuentes citadas por el agente en este mensaje")
    tool_calls = Column(JSON, nullable=True, default=list, comment="Herramientas MCP usadas en este mensaje [{name,status,output}]")
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)


class BoardroomHeartbeatConfig(Base):
    __tablename__ = "boardroom_heartbeat_configs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_companies.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    enabled = Column(Boolean, default=False, nullable=False)
    interval_hours = Column(Integer, default=6, nullable=False)
    max_tasks_per_run = Column(Integer, default=3, nullable=False)
    auto_save_onlyoffice = Column(Boolean, default=True, nullable=False)
    auto_complete_tasks = Column(Boolean, default=True, nullable=False)
    last_run_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc), nullable=False)


class BoardroomHeartbeatRun(Base):
    __tablename__ = "boardroom_heartbeat_runs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_companies.id", ondelete="CASCADE"), nullable=False, index=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    trigger = Column(String(32), default="manual", nullable=False, comment="scheduled | manual")
    status = Column(String(32), default="running", nullable=False, comment="running | completed | failed")
    tasks_processed = Column(Integer, default=0, nullable=False)
    docs_created = Column(Integer, default=0, nullable=False)
    summary_markdown = Column(Text, nullable=True)
    results_json = Column(JSON, nullable=False, default=list)
    started_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)


class BoardroomMeetSession(Base):
    __tablename__ = "boardroom_meet_sessions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_companies.id", ondelete="CASCADE"), nullable=False, index=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    meeting_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_meetings.id", ondelete="SET NULL"), nullable=True, index=True)
    title = Column(String(255), nullable=False)
    agenda = Column(Text, nullable=True)
    meet_url = Column(String(512), nullable=False)
    google_event_id = Column(String(255), nullable=True, index=True)
    calendar_html_link = Column(String(512), nullable=True)
    attendees = Column(JSON, nullable=False, default=list)
    bot_display_name = Column(String(120), nullable=False, default="KogniBoard (Agentes IA)")
    status = Column(String(32), default="scheduled", nullable=False, comment="scheduled | joining | in_call | ended | failed")
    auto_join = Column(Boolean, default=True, nullable=False)
    scheduled_start = Column(DateTime(timezone=True), nullable=True, index=True)
    scheduled_end = Column(DateTime(timezone=True), nullable=True)
    joined_at = Column(DateTime(timezone=True), nullable=True)
    ended_at = Column(DateTime(timezone=True), nullable=True)
    last_error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)


class BoardroomActa(Base):
    __tablename__ = "boardroom_actas"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    company_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_companies.id", ondelete="CASCADE"), nullable=False, index=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    source_type = Column(String(32), default="meeting", nullable=False, comment="meeting | chat")
    meeting_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_meetings.id", ondelete="SET NULL"), nullable=True, index=True)
    thread_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_chat_threads.id", ondelete="SET NULL"), nullable=True, index=True)
    title = Column(String(255), nullable=False, comment="Título descriptivo referente al tema tratado")
    summary_markdown = Column(Text, nullable=False, comment="Acta ejecutiva completa en Markdown sin truncar")
    participants = Column(JSON, nullable=False, default=list)
    note_id = Column(Integer, nullable=True)
    created_tasks_count = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False, index=True)

    embeddings = relationship("BoardroomActaEmbedding", back_populates="acta", cascade="all, delete-orphan")


class BoardroomActaEmbedding(Base):
    __tablename__ = "boardroom_acta_embeddings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    acta_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_actas.id", ondelete="CASCADE"), nullable=False, index=True)
    company_id = Column(UUID(as_uuid=True), ForeignKey("boardroom_companies.id", ondelete="CASCADE"), nullable=False, index=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    chunk_index = Column(Integer, default=0, nullable=False)
    chunk_text = Column(Text, nullable=False)
    embedding = Column(Vector() if Vector is not None else JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

    acta = relationship("BoardroomActa", back_populates="embeddings")
