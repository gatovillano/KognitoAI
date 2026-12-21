# telegram_bot/database.py

"""
Módulo de Base de Datos y Modelos ORM.

Este módulo define la estructura de la base de datos de la aplicación utilizando
SQLAlchemy. Es el núcleo de la persistencia de datos.

La arquitectura de la base de datos ha sido rediseñada para soportar una
identidad de usuario universal, desacoplada de cualquier plataforma específica.

Arquitectura de Identidad:
-   **Account:** La tabla central que representa a un usuario único en el sistema.
    Utiliza un UUID como clave primaria (`account_id`) para garantizar un
    identificador universal.
-   **PlatformIdentity:** Una tabla de enlace que conecta una `Account` con sus
    diferentes identidades en las plataformas (ej. un ID de Telegram, un número
    de WhatsApp, una sesión web).
-   **Modelos de Datos (Nota, Perfil, etc.):** Todas las tablas que almacenan
    datos del usuario (notas, perfil, eventos) ahora se relacionan directamente
    con la tabla `Account` a través del `account_id`.

Este diseño permite que un usuario sea reconocido y que sus datos sean accesibles
de manera consistente, sin importar si interactúa con el asistente a través de
Telegram, una aplicación web u otra futura integración.
"""

import logging
import asyncio
import uuid
import json
from datetime import datetime
from typing import Any, Dict, Optional, Tuple, List, AsyncIterator
import pytz
from sqlalchemy.dialects.postgresql import JSONB, UUID, ARRAY, TSVECTOR

# --- Importaciones de SQLAlchemy ---
from sqlalchemy import (
    Column, String, DateTime, Text, ForeignKey, BigInteger, Integer, Boolean,
    UniqueConstraint, select, text, Float, Index, Table
)
from sqlalchemy.orm import sessionmaker, relationship, selectinload, backref
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.sql import func
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
try:
    from sqlalchemy import inspect
except ImportError:
    from sqlalchemy.inspection import inspect # Para compatibilidad con versiones anteriores

# --- Importaciones de pgvector y del proyecto ---
from pgvector.sqlalchemy import Vector
from core.config import settings
from utils.db_session import DBSession
from utils.sanitization import remove_null_bytes
from sqlalchemy import event
from sqlalchemy.engine import Engine

# --- Patch para langchain_postgres con asyncpg ---
try:
    import langchain_postgres.vectorstores
    def _fixed_create_vector_extension(conn):
        conn.execute(text("SELECT pg_advisory_xact_lock(1573678846307946496);"))
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector;"))
        conn.commit()
    langchain_postgres.vectorstores._create_vector_extension = _fixed_create_vector_extension
except Exception as patch_err:
    pass

# ... (other imports)

# --- Configuración del Logger e Instancias de SQLAlchemy ---
logger = logging.getLogger(__name__)

# Serializador JSON seguro que elimina bytes nulos para evitar errores en PostgreSQL
def safe_json_serializer(obj):
    cleaned = remove_null_bytes(obj)
    return json.dumps(cleaned, ensure_ascii=False)

# Escucha global de consultas para limpiar bytes nulos de parámetros de texto
@event.listens_for(Engine, "before_cursor_execute", retval=True)
def receive_before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    if parameters is None:
        return statement, parameters

    def clean_param(value):
        if isinstance(value, str):
            return value.replace('\x00', '')
        return value

    if isinstance(parameters, dict):
        parameters = {k: clean_param(v) for k, v in parameters.items()}
    elif isinstance(parameters, (list, tuple)):
        if executemany and isinstance(parameters[0], dict):
            parameters = [{k: clean_param(v) for k, v in p.items()} for p in parameters]
        else:
            parameters = tuple(clean_param(p) for p in parameters)

    return statement, parameters

# Motor de base de datos asíncrono
database_url = settings.database_url
if database_url is None:
    raise ValueError("DATABASE_URL no está configurado en las settings.")
engine = create_async_engine(
    database_url,
    echo=False,  # Poner en True para depurar las queries SQL
    pool_pre_ping=True,
    pool_recycle=3600,  # Recicla conexiones cada hora
    pool_size=30,       # Aumentar el número de conexiones persistentes
    max_overflow=60,    # Aumentar el número de conexiones adicionales
    pool_timeout=120,    # Aumentar el tiempo de espera para adquirir una conexión
    json_serializer=safe_json_serializer,
    json_deserializer=json.loads
)

# Fábrica de sesiones asíncronas
SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,  # type: ignore
    class_=AsyncSession,
    expire_on_commit=False
)

# Base declarativa para los modelos ORM
Base = declarative_base()


# ==============================================================================
# SECCIÓN 1: MODELOS DE DATOS (ORM)
# ==============================================================================


# Tabla de asociación para la relación muchos a muchos entre AgendaEvent y Account (para asistentes)
agenda_event_attendees_association = Table(
    "agenda_event_attendees_association",
    Base.metadata,
    Column("agenda_event_id", Integer, ForeignKey("agenda_events.id"), primary_key=True),
    Column("account_id", UUID(as_uuid=True), ForeignKey("accounts.id"), primary_key=True)
)


# --- Nuevos Modelos de Identidad Universal ---
class Account(Base):
    """
    Representa una cuenta de usuario universal en el sistema.
    Esta es la tabla principal a la que se vinculan todos los datos del usuario.
    """
    __tablename__ = "accounts"

    # Clave primaria universal, no depende de ninguna plataforma.
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    
    name = Column(String(255), nullable=True, comment="Nombre principal de la cuenta, puede ser establecido por el usuario.")
    email = Column(String(255), unique=True, nullable=True, index=True, comment="Email opcional para inicio de sesión o notificaciones.")
    hashed_password = Column(String(255), nullable=True)
    username = Column(String(255), unique=True, nullable=True, index=True) 
    timezone = Column(String(255), nullable=True, default="UTC", comment="Zona horaria preferida de la cuenta.")
    custom_system_prompt = Column(Text, nullable=True, comment="Prompt de sistema específico para la IA de esta cuenta.")
    is_admin = Column(Boolean, default=False, nullable=False, comment="Indica si esta cuenta tiene privilegios de administrador.")
    is_active = Column(Boolean, default=True, nullable=False, comment="Indica si esta cuenta está activa y puede usar el sistema.")
    
    # Nuevos campos para configuración de usuario
    phone = Column(String(255), nullable=True, comment="Número de teléfono del usuario.")
    bio = Column(Text, nullable=True, comment="Biografía o descripción personal del usuario.")
    last_login_at = Column(DateTime(timezone=True), nullable=True, comment="Fecha y hora de inicio de sesión")
    last_active_at = Column(DateTime(timezone=True), nullable=True, comment="Fecha y hora de última actividad")
    
    # Toggles para módulos
    profiles_enabled = Column(Boolean, default=False, nullable=False, comment="Indica si el módulo de perfiles está habilitado para la cuenta.")
    galleries_enabled = Column(Boolean, default=False, nullable=False, comment="Indica si el módulo de galerías está habilitado para la cuenta.")
    forms_enabled = Column(Boolean, default=False, nullable=False, comment="Indica si el módulo de formularios está habilitado para la cuenta.")
    skills_enabled = Column(Boolean, default=True, nullable=False, comment="Indica si el módulo de skills está habilitado para la cuenta.")
    heartbeat_enabled = Column(Boolean, default=True, nullable=False, comment="Indica si el módulo de heartbeat está habilitado para la cuenta.")

    # Configuraciones adicionales
    theme = Column(String(50), nullable=False, default="system", comment="Tema de la interfaz de usuario (e.g., 'light', 'dark', 'system').")
    notifications_email = Column(Boolean, default=True, nullable=False, comment="Indica si las notificaciones por correo electrónico están habilitadas.")
    notifications_push = Column(Boolean, default=True, nullable=False, comment="Indica si las notificaciones push están habilitadas.")
    language = Column(String(10), nullable=False, default="en", comment="Idioma preferido de la interfaz de usuario (e.g., 'en', 'es').")
    privacy_data_sharing = Column(Boolean, default=False, nullable=False, comment="Indica si el usuario permite compartir datos para mejoras del servicio.")
    custom_heartbeat_instructions = Column(Text, nullable=True, comment="Instrucciones personalizadas para el heartbeat autónomo de este usuario.")
    custom_heartbeat_interval_minutes = Column(Integer, nullable=True, default=60, comment="Frecuencia en minutos para el heartbeat personalizado.")
    custom_heartbeat_allowed_tools = Column(JSONB, nullable=True, server_default=text("'[]'::jsonb"), comment="Lista de IDs/nombres de herramientas permitidas para el heartbeat personalizado.")

    
    # Configuraciones de LLM Personalizadas
    llm_provider = Column(String(50), nullable=True, comment="Proveedor de LLM preferido (openai, google, anthropic, etc.).")
    llm_model = Column(String(255), nullable=True, comment="Modelo de LLM principal preferido.")
    llm_temperature = Column(Float, nullable=True, default=0.7, comment="Temperatura para la generación de texto.")
    llm_api_base = Column(String(255), nullable=True, comment="URL base opcional para la API del LLM (ej. Ollama, Local).")
    fast_llm_model = Column(String(255), nullable=True, comment="Modelo de LLM para tareas rápidas.")
    fast_llm_provider = Column(String(50), nullable=True, comment="Proveedor de LLM para tareas rápidas.")
    vision_llm_model = Column(String(255), nullable=True, comment="Modelo de LLM para tareas de visión.")
    vision_llm_provider = Column(String(50), nullable=True, comment="Proveedor de LLM para tareas de visión.")
    use_prompt_tooling = Column(Boolean, default=False, nullable=False, comment="Si es True, fuerza el uso de documentación de herramientas en el prompt en lugar de Function Calling nativo.")
    agent_engine = Column(String(50), nullable=True, default="native", comment="Motor de agente preferido (native, antigravity, opencode).")
    agent_engine_model = Column(String(255), nullable=True, comment="Modelo preferido para el motor de agente ACP.")

    # Configuraciones de TTS Personalizadas
    tts_provider = Column(String(50), nullable=True, comment="Proveedor de TTS preferido (e.g., 'openai', 'elevenlabs').")
    tts_model = Column(String(255), nullable=True, comment="Modelo de TTS preferido.")
    tts_voice = Column(String(255), nullable=True, comment="Voz de TTS preferida.")
    tts_speed = Column(Float, nullable=True, default=1.0, comment="Velocidad de la generación de voz (e.g., 1.0).")
    tts_region = Column(String(50), nullable=True, comment="Región del servicio de TTS (e.g., 'eastus' para Azure).")
    tts_api_base = Column(String(255), nullable=True, comment="URL base opcional para un servicio de TTS local o custom.")
    
    # Configuraciones de Embeddings Personalizadas
    embedding_provider = Column(String(50), nullable=True, comment="Proveedor de Embeddings preferido (e.g., 'ollama', 'openai', 'google').")
    embedding_model = Column(String(255), nullable=True, comment="Modelo de Embeddings preferido.")
    embedding_api_key_name = Column(String(255), nullable=True, comment="Nombre de la clave API en UserSecret para el proveedor de Embeddings.")
    embedding_api_base = Column(String(255), nullable=True, comment="URL base opcional para la API de Embeddings (ej. Ollama, Local).")
    
    # Configuraciones de Reranker Personalizadas
    reranker_provider = Column(String(50), nullable=True, comment="Proveedor de Reranker preferido (e.g., 'local', 'openrouter', 'cohere').")
    reranker_model = Column(String(255), nullable=True, comment="Modelo de Reranker preferido.")
    reranker_api_base = Column(String(255), nullable=True, comment="URL base opcional para la API de Reranker.")
    disabled_skills = Column(JSONB, nullable=True, server_default=text("'[]'::jsonb"), comment="Lista de IDs de skills desactivadas por el usuario.")
    installed_extensions = Column(JSONB, nullable=True, server_default=text("'[]'::jsonb"), comment="Lista de IDs de extensiones instaladas y activas.")

    # Configuración de Acceso Remoto / SSH (para local_file_navigator)
    ssh_host = Column(String(255), nullable=True, comment="Hostname o IP del servidor SSH (o localhost para Docker host).")
    ssh_port = Column(String(10), nullable=True, default="22", comment="Puerto SSH, por defecto 22.")
    ssh_user = Column(String(255), nullable=True, comment="Usuario SSH.")
    local_base_path = Column(String(512), nullable=True, comment="Directorio raíz al que se restringe el acceso SSH.")
    cloud_storage_path = Column(String(512), nullable=True, comment="Ruta local elegida por el usuario para guardar archivos de la nube (fotos y documentos).")

    # Campos para MFA
    mfa_enabled = Column(Boolean, default=False, nullable=False, comment="Indica si el usuario tiene MFA habilitado.")
    mfa_secret = Column(String(255), nullable=True, comment="Secreto TOTP para MFA.")

    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))

    # --- Relaciones con otros modelos ---
    # Una cuenta puede tener múltiples identidades de plataforma.
    platform_identities = relationship("PlatformIdentity", back_populates="account", cascade="all, delete-orphan")
    
    # Cada cuenta tiene un único perfil.
    profile = relationship("Perfil", uselist=False, back_populates="account", cascade="all, delete-orphan")
    
    # Relación con perfiles de contacto
    contact_profiles = relationship("ContactProfile", back_populates="account", cascade="all, delete-orphan")
    
    # Relaciones uno a muchos con los datos del usuario.
    workspaces = relationship("Workspace", back_populates="account", cascade="all, delete-orphan")
    # ELIMINADO: La tabla 'Memory' se eliminará, por lo que esta relación ya no es necesaria.
    # memories = relationship("Memory", back_populates="account", cascade="all, delete-orphan")
    notas = relationship("Nota", back_populates="account", cascade="all, delete-orphan")
    recordatorios = relationship("Recordatorio", back_populates="account", cascade="all, delete-orphan")
    agenda_events = relationship("AgendaEvent", back_populates="account", cascade="all, delete-orphan")
    agenda_events_attended = relationship( # Nueva relación para eventos a los que asiste
        "AgendaEvent",
        secondary=agenda_event_attendees_association,
        back_populates="attendees"
    )
    chat_threads = relationship("ChatThread", back_populates="account", cascade="all, delete-orphan")
    proactive_insights = relationship(
        "ProactiveInsight",
        back_populates="account",
        cascade="all, delete-orphan"
    )
    # AÑADIDO: Relación con la nueva tabla de temas/colecciones de documentos definidos por el usuario
    user_document_topics = relationship("UserDocumentTopic", back_populates="account", cascade="all, delete-orphan")

    # NUEVO: Relaciones con las tablas de análisis y tareas
    analysis_tasks = relationship("AnalysisTask", back_populates="account", cascade="all, delete-orphan")
    mindmap_tasks = relationship("MindmapTask", back_populates="account", cascade="all, delete-orphan")
    upload_tasks = relationship("UploadTask", back_populates="account", cascade="all, delete-orphan")
    tasks = relationship("Task", back_populates="account", cascade="all, delete-orphan")
    forms = relationship("Form", back_populates="account", cascade="all, delete-orphan")
    workspace_permissions = relationship("WorkspacePermission", back_populates="account", cascade="all, delete-orphan") # NUEVA RELACIÓN
    gap_development_analysis = relationship("GapDevelopmentAnalysis", back_populates="account", cascade="all, delete-orphan")
    custom_heartbeats = relationship("CustomHeartbeat", back_populates="account", cascade="all, delete-orphan")
    mcp_servers = relationship("MCPServer", back_populates="account", cascade="all, delete-orphan")
    api_keys = relationship("ApiKey", back_populates="account", cascade="all, delete-orphan")
    beta_feedbacks = relationship("BetaFeedback", back_populates="account", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Account(id={self.id}, name='{self.name}')>"

# ------------------------------------------------------------------------------
# Registro de modelos ORM definidos en módulos externos
# ------------------------------------------------------------------------------
# Algunos modelos (p.ej. ApiKey) viven fuera de este archivo pero declaran
# relaciones string contra Account ("ApiKey"). Si el módulo no se importa antes
# de configurar los mappers, SQLAlchemy falla con:
#   expression 'ApiKey' failed to locate a name ('ApiKey')
# Importamos aquí (al final, con Base ya definido) para registrar el mapper.
try:
    import core.api_key_model  # noqa: F401
except Exception:
    # No romper la importación de core.database si el módulo opcional falla;
    # el error real de mapeo aparecerá solo si se usa la relación.
    pass



# --- Primera cuenta real = administradora (sin asistente de instalación) ---
# La cuenta interna de sistema (SYSTEM_ACCOUNT_ID) no es una persona: tiene
# is_admin=True e is_active=False y se crea sola para guardar secretos
# globales. Por eso "primera cuenta" siempre excluye ese UUID.
SYSTEM_ACCOUNT_ID = uuid.UUID("00000000-0000-0000-0000-000000000000")
FIRST_REAL_ACCOUNT_LOCK_KEY = 4242424242424242


async def is_first_real_account(db_session) -> bool:
    """True si aún no existe ninguna cuenta real (distinta de la de sistema).

    Debe llamarse dentro de la misma transacción que crea la cuenta y antes
    del commit. El advisory lock transaccional de Postgres serializa las
    altas concurrentes: dos registros simultáneos en una base vacía no
    pueden ganar ambos la condición de primera cuenta. El lock se libera
    solo al commit/rollback, así que el conteo y la inserción quedan en la
    misma sección crítica.
    """
    await db_session.execute(
        text("SELECT pg_advisory_xact_lock(:lock_key)"),
        {"lock_key": FIRST_REAL_ACCOUNT_LOCK_KEY},
    )
    result = await db_session.execute(
        select(func.count(Account.id)).where(Account.id != SYSTEM_ACCOUNT_ID)
    )
    count = result.scalar_one_or_none() or 0
    return count == 0



class PlatformIdentity(Base):
    """
    Representa la identidad de un usuario en una plataforma específica (Telegram, web, etc.)
    y la enlaza a una cuenta universal.
    """
    __tablename__ = "platform_identities"

    id = Column(Integer, primary_key=True)
    # Clave foránea que enlaza esta identidad a una cuenta universal.
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)
    
    platform = Column(String(50), nullable=False, comment="Nombre de la plataforma, ej: 'telegram', 'whatsapp', 'web'.")
    platform_user_id = Column(String(255), nullable=False, index=True, comment="ID del usuario en esa plataforma, ej: el ID numérico de Telegram.")
    
    # Relación inversa para navegar desde una identidad a su cuenta principal.
    account = relationship("Account", back_populates="platform_identities")

    # Restricción para asegurar que no se puede enlazar el mismo ID de plataforma dos veces.
    __table_args__ = (UniqueConstraint('platform', 'platform_user_id', name='_platform_user_id_uc'),)

    def __repr__(self):
        return f"<PlatformIdentity(platform='{self.platform}', platform_user_id='{self.platform_user_id}')>"


class MCPServer(Base):
    """
    Representa un servidor MCP (Model Context Protocol) conectado por el usuario.
    """
    __tablename__ = "mcp_servers"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)
    name = Column(String(255), nullable=False, comment="Nombre amigable para el servidor MCP")
    status = Column(String(50), default="disconnected", nullable=False, comment="connected, disconnected, error")
    transport_type = Column(String(50), nullable=False, comment="stdio, sse, http/streamable-http")
    command = Column(String(512), nullable=True, comment="Comando a ejecutar para transporte stdio")
    args = Column(JSONB, nullable=True, comment="Argumentos JSON para el comando stdio")
    url = Column(String(512), nullable=True, comment="URL para transporte SSE/HTTP")
    env = Column(JSONB, nullable=True, comment="Variables de entorno JSON para el proceso stdio (ej. WP_URL, API keys)")
    headers = Column(JSONB, nullable=True, comment="Headers HTTP JSON para transporte sse/http (ej. Authorization)")
    
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relación inversa
    account = relationship("Account", back_populates="mcp_servers")

    def __repr__(self):
        return f"<MCPServer(id={self.id}, name='{self.name}', transport='{self.transport_type}')>"


class BetaFeedback(Base):
    """
    Representa un reporte de feedback o error enviado por un usuario Beta.
    """
    __tablename__ = "beta_feedback"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)
    feedback_type = Column(String(50), nullable=False, default="ux_experience", comment="bug, suggestion, ux_experience")
    title = Column(String(255), nullable=False, comment="Título o asunto breve del feedback")
    description = Column(Text, nullable=False, comment="Detalles del reporte o sugerencia")
    attachment_path = Column(String(512), nullable=True, comment="Ruta local a la captura/pantalla adjunta")
    system_metadata = Column(JSONB, nullable=True, comment="Metadatos automáticos: URL, navegador, resolución, etc.")
    status = Column(String(50), nullable=False, default="new", index=True, comment="new, in_review, resolved, archived")
    admin_notes = Column(Text, nullable=True, comment="Notas o respuestas internas del administrador")

    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relación inversa con Account
    account = relationship("Account", back_populates="beta_feedbacks")

    def __repr__(self):
        return f"<BetaFeedback(id={self.id}, type='{self.feedback_type}', status='{self.status}')>"


class InvitationToken(Base):
    """
    Invitación single-use para registro en beta cerrada.

    Solo se persiste el hash SHA-256 del token (nunca el plaintext).
    El consumo es atómico en api/invitations.py:redeem_invitation.
    """
    __tablename__ = "invitation_tokens"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String(255), nullable=False, index=True, comment="Email invitado (normalizado en minúsculas al crear y al consumir).")
    token_hash = Column(String(64), unique=True, nullable=False, index=True, comment="SHA-256 hex del token opaco; nunca el plaintext.")
    created_by = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, comment="Admin que creó la invitación.")
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used_at = Column(DateTime(timezone=True), nullable=True)
    used_by = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))

    def __repr__(self):
        return f"<InvitationToken(id={self.id}, email='{self.email}', used={self.used_at is not None})>"


# --- Modelo de Espacio de Trabajo ---
class Workspace(Base):
    """
    Representa un espacio de trabajo para separar proyectos y lógicas.
    Cada espacio de trabajo puede tener su propio prompt de sistema.
    """
    __tablename__ = "workspaces"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    system_prompt = Column(Text, nullable=True, comment="Prompt de sistema específico para este espacio de trabajo.")
    color = Column(String(7), nullable=True, default="#007bff", comment="Color asociado al workspace (ej. #RRGGBB).") # NEW COLUMN
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))

    # Relaciones
    account = relationship("Account", back_populates="workspaces")
    chat_threads = relationship("ChatThread", back_populates="workspace", cascade="all, delete-orphan")
    # ELIMINADO: La relación 'collection_associations' ya no es necesaria.
    # collection_associations = relationship("WorkspaceCollectionAssociation", back_populates="workspace", cascade="all, delete-orphan")
    # AÑADIDO: Relación con la nueva tabla de temas/colecciones de documentos definidos para este workspace
    user_document_topics = relationship("UserDocumentTopic", back_populates="workspace", cascade="all, delete-orphan")
    tasks = relationship("Task", back_populates="workspace", cascade="all, delete-orphan")
    agenda_events = relationship("AgendaEvent", back_populates="workspace", cascade="all, delete-orphan")
    recordatorios = relationship("Recordatorio", back_populates="workspace", cascade="all, delete-orphan")
    permissions = relationship("WorkspacePermission", back_populates="workspace", cascade="all, delete-orphan") # NUEVA RELACIÓN

    def __repr__(self):
        return f"<Workspace(id={self.id}, name='{self.name}')>"


class WorkspacePermission(Base):
    """
    Gestiona los permisos de acceso de los usuarios a los workspaces.
    """
    __tablename__ = "workspace_permissions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete='CASCADE'), nullable=False, index=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete='CASCADE'), nullable=False, index=True)
    role = Column(String(50), nullable=False, comment="Nivel de permiso (owner, editor, viewer).")
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relaciones
    workspace = relationship("Workspace", back_populates="permissions")
    account = relationship("Account", back_populates="workspace_permissions")

    __table_args__ = (
        UniqueConstraint('workspace_id', 'account_id', name='_workspace_account_permission_uc'),
        Index('ix_workspace_permission_workspace_id', workspace_id),
        Index('ix_workspace_permission_account_id', account_id),
    )

    def __repr__(self):
        return f"<WorkspacePermission(id={self.id}, workspace_id={self.workspace_id}, account_id={self.account_id}, role='{self.role}')>"


class LangchainPgCollection(Base):
    """
    Mapea la tabla 'langchain_pg_collection' de LangChain para poder consultarla.
    Esta tabla almacena macrocolecciones que permiten mapear a que usuario pertenecen, que elementos de la tabla langchain_pg_embedding
    """
    __tablename__ = "langchain_pg_collection"

    uuid = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4) # Cambiado 'id' a 'uuid'
    name = Column(String(255), unique=True, nullable=False)
    cmetadata = Column(JSONB, nullable=True) # Metadatos de la colección, si los hay
    
    # ELIMINADO: La relación 'workspace_associations' ya no es necesaria.
    # workspace_associations = relationship("WorkspaceCollectionAssociation", back_populates="langchain_collection", cascade="all, delete-orphan")
    
    def __repr__(self):
        return f"<LangchainPgCollection(uuid={self.uuid}, name='{self.name}')>"


class LangchainPgEmbedding(Base):
    """
    Mapea la tabla 'langchain_pg_embedding' de LangChain.
    Esta tabla almacena todos los embeddings vectoriales con columnas optimizadas para búsquedas directas.
    """
    __tablename__ = "langchain_pg_embedding"

    id = Column(String, primary_key=True)
    collection_id = Column(UUID(as_uuid=True), nullable=True)
    embedding = Column(Vector(), nullable=True) # El tamaño del vector se infiere o se especifica en la configuración
    document = Column(String, nullable=True)
    cmetadata = Column(JSONB, nullable=True)
    custom_id = Column(String, nullable=True)
    uuid = Column(UUID(as_uuid=True), default=uuid.uuid4, nullable=True)
    account_id = Column(UUID(as_uuid=True), nullable=True, index=True) # ⭐ COLUMNA DIRECTA
    content_type = Column(String(50), nullable=True) # ⭐ COLUMNA DIRECTA
    workspace_id = Column(UUID(as_uuid=True), nullable=True, index=True) # ⭐ COLUMNA DIRECTA
    topic = Column(String(100), nullable=True) # ⭐ COLUMNA DIRECTA
    category = Column(String(50), nullable=True) # ⭐ COLUMNA DIRECTA
    telegram_id = Column(BigInteger, nullable=True, index=True) # ⭐ COLUMNA DIRECTA
    thread_id = Column(UUID(as_uuid=True), nullable=True, index=True) # ⭐ COLUMNA DIRECTA
    text_search_vector = Column(TSVECTOR, nullable=True) # ⭐ COLUMNA DIRECTA para FTS
    is_graph_processed = Column(Boolean, default=False, nullable=False, server_default=text("false")) # ⭐ Flag para Knowledge Graph

    # Índices adicionales para las columnas directas
    __table_args__ = (
        Index('idx_langchain_pg_embedding_account_id', account_id),
        Index('idx_langchain_pg_embedding_workspace_id', workspace_id),
        Index('idx_langchain_pg_embedding_is_graph_proc', account_id, is_graph_processed),
        Index('ix_cmetadata_gin', cmetadata, postgresql_using="gin"),
    )

    def __repr__(self):
        return f"<LangchainPgEmbedding(id={self.id}, account_id={self.account_id}, topic='{self.topic}')>"

# ELIMINADO: La clase 'WorkspaceCollectionAssociation' ya no es necesaria y se elimina por completo.
# class WorkspaceCollectionAssociation(Base):
#     """
#     Tabla de unión para asociar colecciones de LangChain (topics) con Workspaces.
#     Permite que una colección (topic) esté en múltiples workspaces.
#     """
#     __tablename__ = "workspace_collection_associations"
#     id = Column(Integer, primary_key=True, autoincrement=True)
#     workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete='CASCADE'), nullable=False, index=True)
#     langchain_collection_id = Column(UUID(as_uuid=True), ForeignKey("langchain_pg_collection.uuid", ondelete='CASCADE'), nullable=False, index=True)
#     created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
#     workspace = relationship("Workspace", back_populates="collection_associations")
#     langchain_collection = relationship("LangchainPgCollection", back_populates="workspace_associations")
#     __table_args__ = (UniqueConstraint('workspace_id', 'langchain_collection_id', name='_workspace_langchain_collection_uc'),)
#     def __repr__(self):
#         return f"<WorkspaceCollectionAssociation(workspace_id={self.workspace_id}, langchain_collection_id={self.langchain_collection_id})>"


# --- AÑADIDO: NUEVA TABLA para almacenar las colecciones/temas definidas por el usuario ---
class UserDocumentTopic(Base):
    """
    Representa una colección o tema de documentos definido por el usuario.
    Permite crear colecciones "vacías" antes de que se les asignen documentos.
    """
    __tablename__ = "user_document_topics"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)
    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete='CASCADE'), nullable=True, index=True)
    parent_id = Column(UUID(as_uuid=True), ForeignKey("user_document_topics.id", ondelete='CASCADE'), nullable=True, index=True)
    position = Column(Integer, nullable=True, default=0)
    item_type = Column(String(50), nullable=False, default='collection')  # 'collection' or 'folder'

    name = Column(String(255), nullable=False, comment="El nombre del tema/colección (corresponde al 'topic' en cmetadata).")
    description = Column(Text, nullable=True, comment="Descripción opcional de la colección.")
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relaciones
    account = relationship("Account", back_populates="user_document_topics")
    workspace = relationship("Workspace", back_populates="user_document_topics")

    contact_profiles = relationship(
        "ContactProfile",
        secondary="user_document_topic_contact_profiles_association",
        back_populates="user_document_topics"
    )

    # Restricciones para asegurar que un usuario/workspace no tenga dos colecciones con el mismo nombre
    __table_args__ = (
        Index('ix_account_workspace_parent_name', 'account_id', 'workspace_id', 'parent_id', 'name', unique=True, postgresql_where=text("workspace_id IS NOT NULL")),
        Index('ix_account_personal_parent_name', 'account_id', 'parent_id', 'name', unique=True, postgresql_where=text("workspace_id IS NULL")),
    )

    def __repr__(self):
        return f"<UserDocumentTopic(id={self.id}, name='{self.name}', account_id={self.account_id})>"


# --- ELIMINADO: La clase 'Memory' ya no es necesaria si todo va a langchain_pg_embedding ---
# class Memory(Base):
#     """Almacena memorias vectoriales para RAG."""
#     __tablename__ = "memories"
#     id = Column(Integer, primary_key=True, autoincrement=True)
#     account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False)
#     team_id = Column(UUID(as_uuid=True), ForeignKey("teams.id"), nullable=True, index=True)
#     content = Column(Text, nullable=False)
#     embedding = Column(Vector(384), nullable=False)
#     type = Column(String, default="general_memory")
#     created_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"))
#     account = relationship("Account", back_populates="memories")
#     team = relationship("Team", back_populates="memories")
#     def __repr__(self):
#         return f"<Memory(id={self.id}, type='{self.type}', content='{self.content[:50]}...')>"


# --- Modelos de Datos Refactorizados (ahora vinculados a Account y opcionalmente a Team) ---

class Perfil(Base):
    """Modelo para el perfil estructurado del usuario."""
    __tablename__ = "profiles"

    id = Column(Integer, primary_key=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete='CASCADE'), nullable=False, unique=True)
    
    nombre = Column(String(255), nullable=True)
    gustos = Column(String, nullable=True)
    intereses = Column(String, nullable=True)
    otros_datos = Column(String, nullable=True)
    
    # CORREGIDO: Añadimos la columna 'system_prompt' que faltaba.
    system_prompt = Column(String, nullable=True)

    account = relationship("Account", back_populates="profile")


class ContactProfile(Base):
    """
    Representa un perfil de contacto, vinculado a una cuenta de usuario.
    """
    __tablename__ = "contact_profiles"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)
    
    name = Column(String(255), nullable=True, comment="Nombre del contacto.")
    email = Column(String(255), nullable=True, comment="Email del contacto.")
    phone = Column(String(255), nullable=True, comment="Número de teléfono del contacto.")
    tags = Column(ARRAY(String), nullable=True, comment="Etiquetas asociadas al contacto.")
    category = Column(String(255), nullable=True, comment="Categoría del contacto.")
    custom_fields = Column(JSONB, nullable=True, comment="Campos personalizados para el contacto.")
    
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relación con Account
    account = relationship("Account", back_populates="contact_profiles")

    notas = relationship(
        "Nota",
        secondary="note_contact_profiles_association",
        back_populates="contact_profiles"
    )

    user_document_topics = relationship(
        "UserDocumentTopic",
        secondary="user_document_topic_contact_profiles_association",
        back_populates="contact_profiles"
    )

    agenda_events = relationship(
        "AgendaEvent",
        secondary="agenda_event_contact_profiles_association",
        back_populates="contact_profiles"
    )

    tasks = relationship(
        "Task",
        secondary="task_contact_profiles_association",
        back_populates="contact_profiles"
    )

    albums = relationship("Album", secondary="contact_profile_album_association", back_populates="contact_profiles")
 
    forms = relationship(
        "Form",
        secondary="form_contact_profiles_association",
        back_populates="contact_profiles"
    )

    def __repr__(self):
        return f"<ContactProfile(id={self.id}, name='{self.name}', account_id={self.account_id})>"


class Form(Base):
    """
    Representa un formulario dinámico creado por el usuario.
    """
    __tablename__ = "forms"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)

    name = Column(String(255), nullable=False, comment="Nombre del formulario.")
    description = Column(Text, nullable=True, comment="Descripción del formulario.")
    schema = Column(JSONB, nullable=False, comment="Esquema JSON del formulario.")
    is_public = Column(Boolean, default=False, nullable=False, comment="Indica si el formulario es accesible públicamente.")

    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete='CASCADE'), nullable=True, index=True)

    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relación con Account
    account = relationship("Account", back_populates="forms")
    workspace = relationship("Workspace", backref="forms")

    contact_profiles = relationship(
        "ContactProfile",
        secondary="form_contact_profiles_association",
        back_populates="forms"
    )

    def __repr__(self):
        return f"<Form(id={self.id}, name='{self.name}', account_id={self.account_id})>"


class FormContactProfileAssociation(Base):
    """
    Tabla de asociación para la relación muchos a muchos entre Form y ContactProfile.
    """
    __tablename__ = "form_contact_profiles_association"

    form_id = Column(UUID(as_uuid=True), ForeignKey("forms.id"), primary_key=True, nullable=False)
    contact_profile_id = Column(UUID(as_uuid=True), ForeignKey("contact_profiles.id"), primary_key=True, nullable=False)

    def __repr__(self):
        return f"<FormContactProfileAssociation(form_id={self.form_id}, contact_profile_id={self.contact_profile_id})>"


class FormResponse(Base):
    """
    Representa una respuesta enviada a un formulario dinámico.
    """
    __tablename__ = "form_responses"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    form_id = Column(UUID(as_uuid=True), ForeignKey("forms.id"), nullable=False, index=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=True, index=True) # Quien envió la respuesta
    contact_profile_id = Column(UUID(as_uuid=True), ForeignKey("contact_profiles.id"), nullable=True, index=True) # Si la respuesta está asociada a un perfil de contacto

    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete='CASCADE'), nullable=True, index=True)

    answers = Column(JSONB, nullable=False, comment="Respuestas en formato JSONB (campo_id: valor).")

    submitted_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))

    # Relaciones
    form = relationship("Form", backref="responses")
    account = relationship("Account", backref="form_responses")
    workspace = relationship("Workspace", backref="form_responses")
    contact_profile = relationship("ContactProfile", backref="form_responses", uselist=False)

    def __repr__(self):
        return f"<FormResponse(id={self.id}, form_id={self.form_id}, account_id={self.account_id})>"


class Nota(Base):
    """Almacena las notas de un usuario o equipo."""
    __tablename__ = "notas"
    id = Column(Integer, primary_key=True, autoincrement=True)
    # Refactorizado: Se vincula a account_id
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False)
    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id"), nullable=True, index=True)
    
    title = Column(String, nullable=True)
    content = Column(Text, nullable=False)
    visual_content = Column(Text, nullable=True, comment="Contenido HTML generado preservando el diseño visual.")
    category = Column(String, default="General")
    is_starred = Column(Boolean, default=False, nullable=False, server_default=text('false'))
    is_agent_message = Column(Boolean, default=False, nullable=False, server_default=text('false'), index=True)
    created_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))
    etag = Column(String, nullable=True)
    embedding = Column(Vector(768), nullable=True)
    text_search_vector = Column(TSVECTOR, nullable=True)

    contact_profiles = relationship(
        "ContactProfile",
        secondary="note_contact_profiles_association",
        back_populates="notas"
    )

    account = relationship("Account", back_populates="notas")
    workspace = relationship("Workspace", backref="notas")

    __table_args__ = (
        Index('ix_notas_text_search_vector', text_search_vector, postgresql_using='gin'),
    )

    def __repr__(self):
        return f"<Nota(id={self.id}, title='{self.title}', account_id={self.account_id})>"


# --- Modelos para Galerías y Fotos ---

class Album(Base):
    __tablename__ = 'albums'
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey('accounts.id'), nullable=False)
    workspace_id = Column(UUID(as_uuid=True), ForeignKey('workspaces.id', ondelete='CASCADE'), nullable=True, index=True)
    cover_photo_id = Column(UUID(as_uuid=True), ForeignKey('photos.id', use_alter=True, name='fk_album_cover_photo'), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    owner = relationship("Account")
    workspace = relationship("Workspace", backref="albums")
    cover_photo = relationship("Photo", foreign_keys=[cover_photo_id], post_update=True)
    photos = relationship("Photo",
                          back_populates="album",
                          cascade="all, delete-orphan",
                          foreign_keys="[Photo.album_id]")
    contact_profiles = relationship("ContactProfile", secondary="contact_profile_album_association", back_populates="albums")


class Photo(Base):
    __tablename__ = 'photos'
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    album_id = Column(UUID(as_uuid=True), ForeignKey('albums.id'), nullable=False)
    file_path = Column(String, nullable=False)
    thumbnail_path = Column(String, nullable=True) # NEW COLUMN
    is_favorite = Column(Boolean, default=False)
    uploaded_at = Column(DateTime, default=datetime.utcnow)
    order = Column(Integer, nullable=False, default=0) # NUEVA COLUMNA PARA EL ORDEN

    album = relationship("Album", back_populates="photos", foreign_keys=[album_id])


# --- Model for Shared Album Links ---
class SharedAlbumLink(Base):
    __tablename__ = 'shared_album_links'
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    album_id = Column(UUID(as_uuid=True), ForeignKey('albums.id'), nullable=False)
    token = Column(String, unique=True, nullable=False, index=True)
    password_hash = Column(String, nullable=True)
    expiry_date = Column(DateTime, nullable=True) # NUEVA COLUMNA
    created_at = Column(DateTime, default=datetime.utcnow) # NUEVA COLUMNA
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    allow_download = Column(Boolean, default=True, nullable=False) # NUEVA COLUMNA

    album = relationship("Album")


contact_profile_album_association = Table('contact_profile_album_association', Base.metadata,
    Column('contact_profile_id', UUID(as_uuid=True), ForeignKey('contact_profiles.id'), primary_key=True),
    Column('album_id', UUID(as_uuid=True), ForeignKey('albums.id'), primary_key=True)
)


class AgendaEvent(Base):
    """Modelo para los eventos de la agenda del usuario o equipo."""
    __tablename__ = "agenda_events"

    id = Column(Integer, primary_key=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)
    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id"), nullable=True, index=True)
    summary = Column(String, nullable=False, comment="Resumen conciso del evento.")
    description = Column(Text, nullable=True, comment="Descripción detallada del evento.")
    location = Column(String(255), nullable=True, comment="Ubicación del evento.")
    event_datetime_utc = Column(DateTime(timezone=True), nullable=False)
    external_attendees = Column(ARRAY(String), nullable=True, comment="Nombres de asistentes no registrados.")
    is_active = Column(Boolean, default=True, nullable=False)
    job_name = Column(String, nullable=True, unique=True) # Para poder cancelar los jobs de Telegram
    etag = Column(String, nullable=True)
    duration_minutes = Column(Integer, nullable=True)
    status = Column(String(50), nullable=False, default="Pendiente", comment="Estado del evento para tableros Kanban (ej. Pendiente, En Progreso, Completado).")
    end_date = Column(DateTime(timezone=True), nullable=True) # Nuevo campo para la fecha de finalización
    is_private = Column(Boolean, default=False, nullable=False, comment="Indica si el evento es privado (solo visible para el creador).")
    caldav_uid = Column(String(255), nullable=True, index=True, comment="UID específico para sincronización CalDAV.")

    contact_profiles = relationship(
        "ContactProfile",
        secondary="agenda_event_contact_profiles_association",
        back_populates="agenda_events"
    )
    
    attendees = relationship(
        "Account",
        secondary=agenda_event_attendees_association,
        back_populates="agenda_events_attended"
    )

    account = relationship("Account", back_populates="agenda_events")
    workspace = relationship("Workspace", back_populates="agenda_events")

    def to_dict(self, timezone_str: str | None = "UTC") -> Dict[str, Any]:
        """Convierte el objeto a un diccionario para su uso en APIs."""
        try:
            user_tz = pytz.timezone(timezone_str) if timezone_str else pytz.utc
        except pytz.UnknownTimeZoneError:
            user_tz = pytz.utc
        local_datetime = self.event_datetime_utc.astimezone(user_tz)
        local_end_datetime = self.end_date.astimezone(user_tz) if self.end_date else None
        
        workspace_name = None
        workspace_color = None
        if self.workspace:
            workspace_name = self.workspace.name
            workspace_color = self.workspace.color

        creator_name = "Desconocido"
        if self.account:
            creator_name = self.account.name or self.account.email or "Usuario"

        return {
            "id": self.id,
            "account_id": str(self.account_id),
            "creator_name": creator_name, # Nuevo campo
            "workspace_id": str(self.workspace_id) if self.workspace_id else None,
            "workspace_name": workspace_name,
            "workspace_color": workspace_color,
            "summary": self.summary,
            "description": self.description,
            "location": self.location,
            "event_datetime_utc": self.event_datetime_utc.isoformat(),
            "event_datetime_local": local_datetime.isoformat(),
            "end_date": local_end_datetime.isoformat() if local_end_datetime else None,
            "user_timezone": str(user_tz),
            "is_active": self.is_active,
            "is_private": self.is_private, # Nuevo campo
            "attendees": [str(att.id) for att in self.attendees],
            "external_attendees": self.external_attendees if self.external_attendees else [],
            "duration_minutes": self.duration_minutes,
            "status": self.status,
            "etag": self.etag
        }


class NoteContactProfileAssociation(Base):
    """
    Tabla de asociación para la relación muchos a muchos entre Nota y ContactProfile.
    """
    __tablename__ = "note_contact_profiles_association"

    note_id = Column(Integer, ForeignKey("notas.id"), primary_key=True, nullable=False)
    contact_profile_id = Column(UUID(as_uuid=True), ForeignKey("contact_profiles.id"), primary_key=True, nullable=False)

    def __repr__(self):
        return f"<NoteContactProfileAssociation(note_id={self.note_id}, contact_profile_id={self.contact_profile_id})>"


class AgendaEventContactProfileAssociation(Base):
    """
    Tabla de asociación para la relación muchos a muchos entre AgendaEvent y ContactProfile.
    """
    __tablename__ = "agenda_event_contact_profiles_association"

    agenda_event_id = Column(Integer, ForeignKey("agenda_events.id"), primary_key=True, nullable=False)
    contact_profile_id = Column(UUID(as_uuid=True), ForeignKey("contact_profiles.id"), primary_key=True, nullable=False)

    def __repr__(self):
        return f"<AgendaEventContactProfileAssociation(agenda_event_id={self.agenda_event_id}, contact_profile_id={self.contact_profile_id})>"





class Recordatorio(Base):
    """Almacena recordatorios simples."""
    __tablename__ = "recordatorios"
    id = Column(Integer, primary_key=True, index=True)
    # Refactorizado: Se vincula a account_id
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)
    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id"), nullable=True, index=True)
    thread_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    
    message = Column(Text, nullable=False)
    due_datetime = Column(DateTime(timezone=True), nullable=False)
    is_active = Column(Boolean, default=True, index=True)
    job_name = Column(String(255), unique=True, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))

    account = relationship("Account", back_populates="recordatorios")
    workspace = relationship("Workspace", back_populates="recordatorios")

class ChatThread(Base):
    __tablename__ = "chat_threads"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)
    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id"), nullable=True, index=True)

    title = Column(String, default="Nuevo Chat")
    platform = Column(String, default="web", nullable=False, comment="Plataforma de origen: 'web', 'telegram'")
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    is_pinned = Column(Boolean, default=False, nullable=False)
    # Si es True, el hilo no debe mostrarse en el sidebar del cliente
    hidden_from_sidebar = Column(Boolean, default=False, nullable=False, server_default=text('false'))
    # Usamos JSONB para almacenar una lista flexible de etiquetas.
    tags = Column(JSONB, nullable=True)
    persistent_rag_context = Column(JSONB, nullable=True, default=[])

    account = relationship("Account", back_populates="chat_threads")
    workspace = relationship("Workspace", back_populates="chat_threads")

class ProactiveInsight(Base):
    __tablename__ = "proactive_insights"

    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)
    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete='CASCADE'), nullable=True, index=True)
    type = Column(String(50), nullable=False)
    title = Column(String(255), nullable=True)  # Título del insight para referencia rápida
    insight_message = Column(Text, nullable=False)
    confidence_score = Column(Float, nullable=False)
    action_suggestion = Column(Text, nullable=True)
    innovation_potential = Column(Text, nullable=True)  # Potencial de innovación o mejora transformadora
    related_items = Column(JSONB, nullable=True)  # Se almacena la lista de ítems como JSON (incluye tool_used en metadata)
    status = Column(String(50), nullable=False, default="pending") # pending, accepted, rejected
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False)

    account = relationship("Account", back_populates="proactive_insights")
    workspace = relationship("Workspace")


class VerificationCode(Base):
    __tablename__ = "verification_codes"

    id = Column(Integer, primary_key=True)
    # Usamos el account_id para vincular el código a una cuenta
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)
    code = Column(String(6), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))

    account = relationship("Account")


class CustomHeartbeat(Base):
    __tablename__ = "custom_heartbeats"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    instructions = Column(Text, nullable=False)
    schedule_type = Column(String(50), nullable=False, default="interval", comment="interval, daily, weekly")
    interval_minutes = Column(Integer, nullable=True, default=60)
    hour = Column(Integer, nullable=True) # 0-23
    minute = Column(Integer, nullable=True, default=0) # 0-59
    day_of_week = Column(Integer, nullable=True) # 0-6 (0=Lunes, 6=Domingo)
    allowed_tools = Column(JSONB, nullable=True, server_default=text("'[]'::jsonb"))
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    account = relationship("Account", back_populates="custom_heartbeats")


class AnalysisTask(Base):
    """Guarda el estado y resultado de las tareas de análisis de documentos."""
    __tablename__ = "analysis_tasks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)

    file_name = Column(String, nullable=False) # Guardamos el nombre del archivo analizado
    analysis_type = Column(String, nullable=False, default="document", index=True) # NUEVO: Tipo de análisis (document, collection, semantic, code, etc.)
    status = Column(String, default="pending", index=True, nullable=False) # pending, processing, completed, failed

    result_payload = Column(JSONB, nullable=True) # Aquí guardamos el JSON completo del análisis (incluye tool_used en metadata)
    error_message = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relación con Account
    account = relationship("Account", back_populates="analysis_tasks")


class MindmapTask(Base):
    """Guarda el estado y resultado de las tareas de generación de mapas mentales."""
    __tablename__ = "mindmap_tasks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)

    topic = Column(String, nullable=False) # Tema central del mapa mental
    ideas_input = Column(Text, nullable=True) # Ideas iniciales proporcionadas por el usuario
    document_name = Column(String, nullable=True) # Nombre del documento del cual extraer conceptos
    concept_query = Column(String, nullable=True) # Tipo de información a extraer del documento
    status = Column(String, default="pending", index=True, nullable=False) # pending, processing, completed, failed

    result_payload = Column(JSONB, nullable=True) # Aquí guardamos el resultado del mapa mental (incluye tool_used en metadata)
    error_message = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relación con Account
    account = relationship("Account", back_populates="mindmap_tasks")


class UploadTask(Base):
    """Guarda el estado y resultado de las tareas de subida de documentos."""
    __tablename__ = "upload_tasks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)

    file_names = Column(JSONB, nullable=False)  # Lista de nombres de archivos
    topic = Column(String, nullable=False)  # Colección de destino
    workspace_id = Column(String, nullable=True)  # ID del workspace si aplica
    status = Column(String, default="pending", index=True, nullable=False)  # pending, processing, completed, failed
    progress = Column(Integer, default=0)  # Progreso en porcentaje (0-100)

    result_payload = Column(JSONB, nullable=True)  # Resultado de la subida
    error_message = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relación con Account
    account = relationship("Account", back_populates="upload_tasks")


class UserDocumentTopicContactProfileAssociation(Base):
    """
    Tabla de asociación para la relación muchos a muchos entre UserDocumentTopic y ContactProfile.
    """
    __tablename__ = "user_document_topic_contact_profiles_association"

    user_document_topic_id = Column(UUID(as_uuid=True), ForeignKey("user_document_topics.id"), primary_key=True, nullable=False)
    contact_profile_id = Column(UUID(as_uuid=True), ForeignKey("contact_profiles.id"), primary_key=True, nullable=False)

    def __repr__(self):
        return f"<UserDocumentTopicContactProfileAssociation(user_document_topic_id={self.user_document_topic_id}, contact_profile_id={self.contact_profile_id})>"


class TaskContactProfileAssociation(Base):
    """
    Tabla de asociación para la relación muchos a muchos entre Task y ContactProfile.
    """
    __tablename__ = "task_contact_profiles_association"

    task_id = Column(UUID(as_uuid=True), ForeignKey("tasks.id"), primary_key=True, nullable=False)
    contact_profile_id = Column(UUID(as_uuid=True), ForeignKey("contact_profiles.id"), primary_key=True, nullable=False)

    def __repr__(self):
        return f"<TaskContactProfileAssociation(task_id={self.task_id}, contact_profile_id={self.contact_profile_id})>"


class Task(Base):
    """

    Representa una tarea en el sistema, que puede estar asociada a una cuenta,
    o un espacio de trabajo.
    """
    __tablename__ = "tasks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), index=True, nullable=False)
    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id"), index=True, nullable=True)
    
    description = Column(Text, nullable=False)
    is_completed = Column(Boolean, default=False, nullable=False)
    due_date = Column(DateTime(timezone=True), nullable=True)
    start_date = Column(DateTime(timezone=True), nullable=True) # Nuevo campo para la fecha de inicio
    end_date = Column(DateTime(timezone=True), nullable=True) # Nuevo campo para la fecha de finalización
    status = Column(String(50), nullable=False, default="Pendiente", comment="Estado de la tarea para tableros Kanban (ej. Pendiente, En Progreso, Completado).")
    caldav_uid = Column(String(255), nullable=True, index=True, comment="UID específico para sincronización CalDAV.")
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relaciones
    account = relationship("Account", back_populates="tasks")
    workspace = relationship("Workspace", back_populates="tasks")

    contact_profiles = relationship(
        "ContactProfile",
        secondary="task_contact_profiles_association",
        back_populates="tasks"
    )

    @property
    def workspace_name(self):
        # Solo si la relación ya está cargada: evita lazy-load (peligroso en async).
        workspace = self.__dict__.get("workspace")
        return workspace.name if workspace else None

    @property
    def workspace_color(self):
        workspace = self.__dict__.get("workspace")
        return workspace.color if workspace else None

    def __repr__(self):
        return f"<Task(id={self.id}, description='{self.description[:50]}...', is_completed={self.is_completed})>"


class ChatTask(Base):
    """
    Guarda el estado de las tareas de chat para permitir cancelación between processes.
    """
    __tablename__ = "chat_tasks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)
    thread_id = Column(UUID(as_uuid=True), nullable=False, index=True)

    cancelled = Column(Boolean, default=False, nullable=False, index=True)
    status = Column(String(50), default="running", nullable=False, index=True)  # running, completed, cancelled, failed

    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relación con Account (opcional, para navegación)
    account = relationship("Account", backref="chat_tasks")


class GitHubDocument(Base):
    """
    Representa un documento individual de un repositorio de GitHub almacenado como conocimiento.
    Permite rastrear el path y el SHA para actualizaciones.
    """
    __tablename__ = "github_documents"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    repo_url = Column(String, nullable=False, index=True, comment="URL del repositorio de GitHub.")
    file_path = Column(String, nullable=False, comment="Ruta del archivo dentro del repositorio.")
    sha = Column(String, nullable=False, comment="SHA del contenido del archivo para detección de cambios.")
    content = Column(Text, nullable=False, comment="Contenido del archivo.")

    # Opcional: vincular a un workspace o a una cuenta general
    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete='CASCADE'), nullable=True, index=True)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=True, index=True)
    topic = Column(String, nullable=True, comment="Tema o categoría asociada al documento para colecciones RAG.")

    # Columna de embedding para búsquedas semánticas o análisis
    embedding = Column(Vector(384), nullable=True, comment="Embedding vectorial del contenido del documento para búsquedas semánticas.")

    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relaciones (opcionales, dependiendo de cómo se use)
    workspace = relationship("Workspace", backref="github_documents")
    account = relationship("Account", backref="github_documents")

    __table_args__ = (UniqueConstraint('repo_url', 'file_path', name='_github_repo_file_uc'), {'extend_existing': True})

    def __repr__(self):
        return f"<GitHubDocument(repo_url='{self.repo_url}', file_path='{self.file_path}')>"


class AnalyzedPair(Base):
    """
    Almacena pares de IDs de documentos que ya han sido analizados para evitar re-análisis redundantes.
    Los document_id_a y document_id_b se almacenan en orden lexicográfico para asegurar unicidad.
    """
    __tablename__ = "analyzed_pairs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)
    document_id_a = Column(String, nullable=False, index=True)
    document_id_b = Column(String, nullable=False, index=True)
    last_analyzed_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))
    
    __table_args__ = (
        UniqueConstraint('account_id', 'document_id_a', 'document_id_b', name='_account_document_pair_uc'), {'extend_existing': True}
    )

    def __repr__(self):
        return f"<AnalyzedPair(account_id={self.account_id}, doc_a={self.document_id_a}, doc_b={self.document_id_b})>"


class GapDevelopmentAnalysis(Base):
    """
    Almacena los resultados de las investigaciones profundas sobre brechas de conocimiento.
    """
    __tablename__ = "gap_development_analysis"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    gap_id = Column(UUID(as_uuid=True), nullable=False, index=True, comment="ID de la brecha de conocimiento")
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)
    
    status = Column(String(50), nullable=False, default="pending", index=True,
                   comment="Estado de la investigación: pending, processing, completed, failed")
    
    report = Column(JSONB, nullable=True, comment="Informe estructurado con hallazgos, fuentes y recomendaciones")
    
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relación con Account
    account = relationship("Account", back_populates="gap_development_analysis")

    def __repr__(self):
        return f"<GapDevelopmentAnalysis(id={self.id}, gap_id={self.gap_id}, status='{self.status}')>"


class UserTable(Base):
    """
    Representa una tabla personalizada creada por un usuario.
    """
    __tablename__ = "user_tables"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)
    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete='CASCADE'), nullable=True, index=True)

    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    
    # Estructura de columnas: [{"name": "col1", "type": "string", "required": true}, ...]
    columns = Column(JSONB, nullable=False, default=[])
    
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relaciones
    account = relationship("Account", backref="user_tables")
    workspace = relationship("Workspace", backref="user_tables")
    rows = relationship("UserTableRow", back_populates="table", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<UserTable(id={self.id}, name='{self.name}', account_id={self.account_id})>"


class UserTableRow(Base):
    """
    Representa una fila de datos dentro de una UserTable.
    """
    __tablename__ = "user_table_rows"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    table_id = Column(UUID(as_uuid=True), ForeignKey("user_tables.id", ondelete='CASCADE'), nullable=False, index=True)
    
    # Datos de la fila: {"col1": "valor1", "col2": 123, ...}
    data = Column(JSONB, nullable=False, default={})
    
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relaciones
    table = relationship("UserTable", back_populates="rows")

    def __repr__(self):
        return f"<UserTableRow(id={self.id}, table_id={self.table_id})>"


class UserSecret(Base):
    """
    Almacena secretos del usuario (API Keys, tokens externos) cifrados en la base de datos usando pgcrypto.
    """
    __tablename__ = "user_secrets"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False, index=True)
    key_name = Column(String(255), nullable=False, comment="Nombre de la clave (ej. OPENAI_API_KEY)")
    
    # Almacenamos el valor cifrado. Pgcrypto con pgp_sym_encrypt devuelve un string (armored) si no se especifica lo contrario.
    # Usaremos Text para almacenar el resultado de pgp_sym_encrypt.
    encrypted_value = Column(Text, nullable=False, comment="Valor cifrado con pgcrypto")
    
    description = Column(Text, nullable=True, comment="Descripción opcional del secreto")
    
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relaciones
    account = relationship("Account", backref="secrets")

    __table_args__ = (
        UniqueConstraint('account_id', 'key_name', name='_account_key_uc'),
    )

    def __repr__(self):
        return f"<UserSecret(id={self.id}, account_id={self.account_id}, key_name='{self.key_name}')>"


# --- Model for Shared Analysis Links ---
class SharedAnalysisLink(Base):
    """
    Almacena enlaces compartidos para informes de análisis.
    Permite compartir un análisis con usuarios que no tienen cuenta en la plataforma.
    """
    __tablename__ = 'shared_analysis_links'

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    analysis_id = Column(UUID(as_uuid=True), nullable=False, index=True, comment="ID del análisis compartido")
    token = Column(String(64), unique=True, nullable=False, index=True, comment="Token único para el enlace compartido")
    password_hash = Column(String(255), nullable=True, comment="Hash de contraseña si el enlace está protegido")
    expiry_date = Column(DateTime(timezone=True), nullable=True, comment="Fecha de expiración del enlace")
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False)
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"), nullable=False)
    allow_download = Column(Boolean, default=True, nullable=False, comment="Permitir descargar PDF del análisis")

    def __repr__(self):
        return f"<SharedAnalysisLink(id={self.id}, analysis_id={self.analysis_id}, token='{self.token[:16]}...' )>"


# --- Model for Shared Conversation Links ---
class SharedConversationLink(Base):
    """
    Almacena enlaces compartidos para conversaciones (hilos de chat).
    Permite compartir un chat completo con usuarios que no tienen cuenta en la plataforma.
    """
    __tablename__ = 'shared_conversation_links'

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    thread_id = Column(UUID(as_uuid=True), ForeignKey('chat_threads.id'), nullable=False, index=True, comment="ID del hilo compartido")
    token = Column(String(64), unique=True, nullable=False, index=True, comment="Tokenúnico para el enlace compartido")
    password_hash = Column(String(255), nullable=True, comment="Hash de contraseña si el enlace está protegido")
    expiry_date = Column(DateTime(timezone=True), nullable=True, comment="Fecha de expiración del enlace")
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False)
    updated_at = Column(DateTime(timezone=True), default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"), nullable=False)
    allow_reply = Column(Boolean, default=False, nullable=False, comment="Permitir responder al hilo compartido")

    thread = relationship("ChatThread")

    def __repr__(self):
        return f"<SharedConversationLink(id={self.id}, thread_id={self.thread_id}, token='{self.token[:16]}...' )>"


class OnlyOfficeDocumentShare(Base):
    """
    Permite compartir documentos de OnlyOffice con enlaces publicos o con cuentas especificas.
    """
    __tablename__ = "onlyoffice_document_shares"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id = Column(UUID(as_uuid=True), ForeignKey("onlyoffice_documents.id", ondelete='CASCADE'), nullable=False, index=True)
    owner_account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete='CASCADE'), nullable=False, index=True)
    shared_with_account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete='CASCADE'), nullable=True, index=True)

    is_public = Column(Boolean, default=False, nullable=False, index=True)
    can_edit = Column(Boolean, default=True, nullable=False)
    token = Column(String(64), unique=True, nullable=True, index=True)

    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False)

    document = relationship("Document", backref=backref("share_entries", cascade="all, delete-orphan", passive_deletes=True))
    owner_account = relationship("Account", foreign_keys=[owner_account_id])
    shared_with_account = relationship("Account", foreign_keys=[shared_with_account_id])

    __table_args__ = (
        UniqueConstraint('document_id', 'shared_with_account_id', name='_onlyoffice_document_private_share_uc'),
    )


class OnlyOfficeFolderShare(Base):
    """
    Permite compartir carpetas de OnlyOffice con enlaces publicos o con cuentas especificas.
    """
    __tablename__ = "onlyoffice_folder_shares"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    folder_id = Column(UUID(as_uuid=True), ForeignKey("onlyoffice_folders.id", ondelete='CASCADE'), nullable=False, index=True)
    owner_account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete='CASCADE'), nullable=False, index=True)
    shared_with_account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete='CASCADE'), nullable=True, index=True)

    is_public = Column(Boolean, default=False, nullable=False, index=True)
    can_edit = Column(Boolean, default=True, nullable=False)
    token = Column(String(64), unique=True, nullable=True, index=True)

    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False)

    folder = relationship("DocumentFolder", backref=backref("share_entries", cascade="all, delete-orphan", passive_deletes=True))
    owner_account = relationship("Account", foreign_keys=[owner_account_id])
    shared_with_account = relationship("Account", foreign_keys=[shared_with_account_id])

    __table_args__ = (
        UniqueConstraint('folder_id', 'shared_with_account_id', name='_onlyoffice_folder_private_share_uc'),
    )



class OnlyOfficeDocumentChat(Base):
    """
    Mapea un documento de OnlyOffice a un hilo persistente para chat colaborativo.
    """
    __tablename__ = "onlyoffice_document_chats"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id = Column(UUID(as_uuid=True), ForeignKey("onlyoffice_documents.id", ondelete='CASCADE'), nullable=False, unique=True, index=True)
    thread_id = Column(UUID(as_uuid=True), ForeignKey("chat_threads.id", ondelete='CASCADE'), nullable=False, unique=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False)

    document = relationship("Document", backref=backref("document_chat", cascade="all, delete-orphan", passive_deletes=True))
    thread = relationship("ChatThread")


# ==============================================================================
# SECCIÓN 2: FUNCIONES AUXILIARES DE LA BASE DE DATOS
# ==============================================================================
from contextlib import asynccontextmanager
import logging


async def create_tables():
    """
    Crea la extensión pgvector y todas las tablas definidas en los modelos
    si no existen en la base de datos. Incluye reintentos para robustez.
    """
    max_retries = 5
    retry_delay = 5  # segundos
    for attempt in range(max_retries):
        try:
            logger.info(f"Verificando y creando tablas (intento {attempt + 1}/{max_retries})...")
            async with engine.begin() as conn:
                # Asegura que las extensiones de pgvector y pgcrypto estén habilitadas
                await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
                await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pgcrypto"))
                logger.info("Extensiones pgvector y pgcrypto verificadas/creadas.")
                
                # Asegura que los modelos de módulos nativos estén registrados en Base.metadata
                import api.email_management.models  # noqa: F401

                # Crea todas las tablas que heredan de Base
                await conn.run_sync(Base.metadata.create_all)
                logger.info("✅ Tablas de la base de datos verificadas/creadas exitosamente.")

                # ── Migraciones seguras: añadir columnas nuevas a tablas existentes ──
                migrations = [
                    "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS cloud_storage_path VARCHAR",
                    "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS local_base_path VARCHAR",
                    "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS agent_engine VARCHAR(50) DEFAULT 'native'",
                    "ALTER TABLE accounts ADD COLUMN IF NOT EXISTS agent_engine_model VARCHAR(255)",
                    "ALTER TABLE langchain_pg_embedding ADD COLUMN IF NOT EXISTS is_graph_processed BOOLEAN NOT NULL DEFAULT false",
                    "UPDATE accounts SET installed_extensions = installed_extensions - 'email_management' WHERE installed_extensions ? 'email_management'",
                    "ALTER TABLE user_email_configs ADD COLUMN IF NOT EXISTS id UUID DEFAULT gen_random_uuid()",
                    "UPDATE user_email_configs SET id = gen_random_uuid() WHERE id IS NULL",
                    "ALTER TABLE user_email_configs ALTER COLUMN id SET NOT NULL",
                    """
                    DO $$
                    DECLARE
                        pk_name TEXT;
                        pk_cols TEXT;
                    BEGIN
                        SELECT c.conname, string_agg(a.attname, ',' ORDER BY a.attnum)
                        INTO pk_name, pk_cols
                        FROM pg_constraint c
                        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey)
                        WHERE c.conrelid = 'user_email_configs'::regclass AND c.contype = 'p'
                        GROUP BY c.conname;

                        IF pk_name IS NOT NULL AND pk_cols = 'account_id' THEN
                            EXECUTE format('ALTER TABLE user_email_configs DROP CONSTRAINT %I', pk_name);
                            ALTER TABLE user_email_configs ADD PRIMARY KEY (id);
                        ELSIF pk_name IS NULL THEN
                            ALTER TABLE user_email_configs ADD PRIMARY KEY (id);
                        END IF;
                    END $$;
                    """,
                    "CREATE INDEX IF NOT EXISTS ix_user_email_configs_account_id ON user_email_configs (account_id)",
                    "ALTER TABLE user_email_configs ADD COLUMN IF NOT EXISTS label VARCHAR(100) NOT NULL DEFAULT 'Principal'",
                    "ALTER TABLE user_email_configs ADD COLUMN IF NOT EXISTS color VARCHAR(20) NOT NULL DEFAULT '#6366f1'",
                    "ALTER TABLE user_email_configs ADD COLUMN IF NOT EXISTS is_default BOOLEAN NOT NULL DEFAULT false",
                    "ALTER TABLE user_email_configs ADD COLUMN IF NOT EXISTS allow_agent_autonomous_send BOOLEAN NOT NULL DEFAULT false",
                    "ALTER TABLE user_email_configs ADD COLUMN IF NOT EXISTS autonomous_send_authorized_at TIMESTAMPTZ",
                    """
                    UPDATE user_email_configs u
                    SET is_default = true
                    WHERE u.id IN (
                        SELECT DISTINCT ON (account_id) id
                        FROM user_email_configs
                        WHERE account_id NOT IN (
                            SELECT account_id FROM user_email_configs WHERE is_default = true
                        )
                        ORDER BY account_id, created_at ASC
                    )
                    """,
                ]
                for migration_sql in migrations:
                    try:
                        await conn.execute(text(migration_sql))
                    except Exception as migration_err:
                        logger.warning(f"⚠️ Migración omitida (ya existe o error): {migration_err}")
                logger.info("✅ Migraciones de esquema verificadas/aplicadas.")

                # Crear índices manualmente con IF NOT EXISTS
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_analyzed_pairs_account_id ON analyzed_pairs (account_id)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_analyzed_pairs_document_ids ON analyzed_pairs (document_id_a, document_id_b)"))
                await conn.execute(text("CREATE INDEX IF NOT EXISTS idx_langchain_pg_embedding_is_graph_proc ON langchain_pg_embedding (account_id, is_graph_processed)"))
                logger.info("✅ Índices verificados/creados exitosamente.")

                return  # Salir de la función si tiene éxito
        except Exception as e:
            logger.error(f"❌ Error al crear tablas en el intento {attempt + 1}: {e}")
            if attempt < max_retries - 1:
                logger.info(f"Reintentando en {retry_delay} segundos...")
                await asyncio.sleep(retry_delay)
            else:
                logger.error("❌ ERROR CRÍTICO: No se pudieron crear las tablas de la base de datos después de varios reintentos.")
                raise



from sqlalchemy import delete

async def delete_accounts_by_ids(db_session: AsyncSession, account_ids: list[uuid.UUID]) -> int:
    """
    Elimina cuentas de la base de datos por sus IDs, asegurando que todas las
    dependencias se eliminen primero para evitar errores de ForeignKeyViolation.
    """
    try:
        logger.info(f"Iniciando eliminación completa de cuentas y dependencias para IDs: {account_ids}")

        # --- Fase 1: Eliminar dependencias complejas y de asociación ---
        
        # Eliminar de tablas de asociación
        await db_session.execute(delete(agenda_event_attendees_association).where(agenda_event_attendees_association.c.account_id.in_(account_ids)))
        
        # Eliminar WorkspacePermissions antes que Workspaces
        await db_session.execute(delete(WorkspacePermission).where(WorkspacePermission.account_id.in_(account_ids)))
        
        # La tabla TeamMember ha sido eliminada.
        # await db_session.execute(delete(TeamMember).where(TeamMember.account_id.in_(account_ids)))

        # Eliminar FormResponses (que pueden depender de la cuenta o del formulario)
        form_ids_stmt = select(Form.id).where(Form.account_id.in_(account_ids))
        form_ids_result = await db_session.execute(form_ids_stmt)
        form_ids = form_ids_result.scalars().all()
        if form_ids:
            await db_session.execute(delete(FormResponse).where(FormResponse.form_id.in_(form_ids)))
        await db_session.execute(delete(FormResponse).where(FormResponse.account_id.in_(account_ids)))
            
        # Eliminar Photos y SharedAlbumLinks antes que Albums
        album_ids_stmt = select(Album.id).where(Album.account_id.in_(account_ids))
        album_ids_result = await db_session.execute(album_ids_stmt)
        album_ids = album_ids_result.scalars().all()
        if album_ids:
            await db_session.execute(delete(SharedAlbumLink).where(SharedAlbumLink.album_id.in_(album_ids)))
            await db_session.execute(delete(Photo).where(Photo.album_id.in_(album_ids)))

        # --- Fase 2: Eliminar entidades que dependen directamente de Account ---
        
        direct_dependents = [
            PlatformIdentity, Perfil, ContactProfile, Form, Nota, Album,
            AgendaEvent, Recordatorio, ProactiveInsight, VerificationCode,
            AnalysisTask, MindmapTask, UploadTask, Task, GitHubDocument,
            UserDocumentTopic, ChatThread, LangchainPgEmbedding, Workspace,
            AnalyzedPair, GapDevelopmentAnalysis, UserSecret, ChatTask
        ]
        for model in direct_dependents:
            if hasattr(model, 'account_id'):
                await db_session.execute(delete(model).where(model.account_id.in_(account_ids)))


        # --- Fase 3: Eliminar la cuenta principal ---
        logger.info("Eliminando las cuentas principales...")
        delete_accounts_stmt = delete(Account).where(Account.id.in_(account_ids))
        result = await db_session.execute(delete_accounts_stmt)
        
        await db_session.commit()
        logger.info(f"✅ Eliminadas {result.rowcount} cuentas y todas sus dependencias con IDs: {account_ids}")
        return result.rowcount
    except Exception as e:
        logger.error(f"❌ Error al eliminar cuentas con IDs {account_ids}: {e}", exc_info=True)
        await db_session.rollback()
        raise


# Al final de core/database.py

async def find_telegram_identity(db_session, identifier: str) -> Optional[PlatformIdentity]:
    """
    Busca una identidad de Telegram por su ID numérico o su nombre de usuario.
    """
    # Intentar buscar por ID numérico primero
    if identifier.isdigit():
        stmt = select(PlatformIdentity).where(
            PlatformIdentity.platform == 'telegram',
            PlatformIdentity.platform_user_id == identifier
        )
    else:
        # Si no es un número, buscar por nombre de usuario (ignorando mayúsculas/minúsculas)
        # Necesitamos unir con la tabla Account para obtener el username.
        stmt = select(PlatformIdentity).join(Account).where(
            PlatformIdentity.platform == 'telegram',
            Account.username.ilike(identifier) # ilike es case-insensitive
        )

    result = await db_session.execute(stmt)
    return result.scalars().first()

async def get_or_create_account_from_platform_id(
    platform: str,
    platform_user_id: str,
    first_name: Optional[str] = None,
    last_name: Optional[str] = None,
    username: Optional[str] = None
) -> Optional[Tuple[Account, bool]]:
    """
    Busca o crea una cuenta de usuario basada en una identidad de plataforma.

    Args:
        platform: Nombre de la plataforma (ej. 'telegram')
        platform_user_id: ID del usuario en esa plataforma
        first_name: Nombre del usuario (opcional)
        last_name: Apellido del usuario (opcional)
        username: Nombre de usuario (opcional)

    Returns:
        Tupla (Account, bool) donde bool indica si la cuenta fue creada (True) o ya existía (False),
        o None si hubo un error.
    """
    async with DBSession(SessionLocal) as db_session:
        try:
            # Buscar identidad existente
            stmt = select(PlatformIdentity).where(
                PlatformIdentity.platform == platform,
                PlatformIdentity.platform_user_id == platform_user_id
            ).options(selectinload(PlatformIdentity.account).selectinload(Account.profile))

            result = await db_session.execute(stmt)
            identity = result.scalars().first()

            if identity and identity.account:
                # Actualizar información si está vacía
                if identity.account.name is None and first_name:
                    identity.account.name = first_name
                if identity.account.username is None and username:
                    identity.account.username = username
                if first_name or username:
                    await db_session.commit()
                return (identity.account, False)

            # Crear nueva cuenta. Si es la primera cuenta real del sistema,
            # nace administradora (sin asistente de instalación).
            is_first = await is_first_real_account(db_session)
            # Fail-closed (beta cerrada): sin registro abierto, una identidad
            # de plataforma nunca crea cuentas; debe enlazarse a una cuenta
            # creada con correo + invitación. La primera cuenta real es la
            # única excepción (bootstrap administradora).
            try:
                from core.config import settings as _settings
                _open_registration = bool(getattr(_settings, "allow_open_registration", False))
            except Exception:
                _open_registration = False
            if not _open_registration and not is_first:
                logger.warning("Alta por plataforma bloqueada: registro cerrado (fail-closed).")
                return None
            new_account = Account(
                name=first_name, username=username, is_admin=is_first
            )
            db_session.add(new_account)
            await db_session.flush()

            # Crear identidad de plataforma
            new_identity = PlatformIdentity(
                account_id=new_account.id,
                platform=platform,
                platform_user_id=platform_user_id
            )
            db_session.add(new_identity)

            # Crear perfil vacío
            new_profile = Perfil(account_id=new_account.id)
            db_session.add(new_profile)

            await db_session.commit()
            return (new_account, True)

        except Exception as e:
            logger.error(f"Error en get_or_create_account_from_platform_id: {e}", exc_info=True)
            await db_session.rollback()
            return None

async def log_pool_status():
    """
    Registra el estado actual del pool de conexiones para monitorear su uso.
    """
    # NOTE: `engine.pool.status()` es un método síncrono, por lo que **no** debe usarse con `await`.
    # Mantener la función como async permite llamarla desde código async sin bloquear el bucle de eventos.
    try:
        pool_status = engine.pool.status()
        logger.debug(f"Estado del pool de conexiones: {pool_status}")
    except Exception as e:
        logger.error(f"Error al obtener el estado del pool: {e}", exc_info=True)

class DocumentFolder(Base):
    """
    Representa una carpeta para organizar documentos de OnlyOffice.
    """
    __tablename__ = "onlyoffice_folders"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete='CASCADE'), nullable=False, index=True)
    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete='CASCADE'), nullable=True, index=True)
    parent_id = Column(UUID(as_uuid=True), ForeignKey("onlyoffice_folders.id", ondelete='CASCADE'), nullable=True, index=True)
    
    name = Column(String(255), nullable=False)
    
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relaciones
    account = relationship("Account", backref="onlyoffice_folders")
    workspace = relationship("Workspace", backref="onlyoffice_folders")
    subfolders = relationship("DocumentFolder", backref=backref("parent", remote_side=[id]), cascade="all, delete-orphan")

class Document(Base):
    """
    Representa un documento editable (Word, Excel, PPT) gestionado con OnlyOffice.
    """
    __tablename__ = "onlyoffice_documents"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete='CASCADE'), nullable=False, index=True)
    workspace_id = Column(UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete='CASCADE'), nullable=True, index=True)
    folder_id = Column(UUID(as_uuid=True), ForeignKey("onlyoffice_folders.id", ondelete='SET NULL'), nullable=True, index=True)
    
    filename = Column(String(255), nullable=False)
    extension = Column(String(10), nullable=False)
    file_path = Column(String(1024), nullable=False)
    
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relaciones
    account = relationship("Account", backref="onlyoffice_docs")
    workspace = relationship("Workspace", backref="onlyoffice_docs")
    folder = relationship("DocumentFolder", backref="documents")

    def __repr__(self):
        return f"<Document(id={self.id}, filename='{self.filename}')>"


class SystemSettings(Base):
    """
    Tabla de configuraciones persistentes del sistema.
    Almacena pares clave-valor para configuraciones de administración que
    deben sobrevivir reinicios del servidor.
    """
    __tablename__ = "system_settings"

    key = Column(String(255), primary_key=True, comment="Clave de la configuración")
    value = Column(Text, nullable=True, comment="Valor de la configuración (serializado como texto/JSON)")
    updated_at = Column(
        DateTime(timezone=True),
        server_default=text("CURRENT_TIMESTAMP"),
        onupdate=text("CURRENT_TIMESTAMP"),
        comment="Última actualización"
    )

    def __repr__(self):
        return f"<SystemSettings(key='{self.key}', value='{self.value}')>"


class AnalyticsEvent(Base):
    """
    Tabla para el registro de eventos de uso y tráfico web.
    Permite evaluar el tráfico de la web de presentación y el software central.
    """
    __tablename__ = "analytics_events"

    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(String(255), nullable=False, index=True, comment="ID único de sesión web")
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True, index=True, comment="Usuario que ejecuta el evento (opcional)")
    event_type = Column(String(50), nullable=False, index=True, comment="Tipo de evento (pageview, click, form_submit, action)")
    path = Column(String(255), nullable=False, index=True, comment="Ruta/URL de la página")
    referrer = Column(String(255), nullable=True, comment="Referidor externo de origen")
    user_agent = Column(Text, nullable=True, comment="User agent del navegador")
    ip_address = Column(String(100), nullable=True, comment="Dirección IP (para unicidad geográfica/proveedor)")
    event_metadata = Column(JSONB, nullable=True, comment="Metadatos estructurados del evento")
    timestamp = Column(
        DateTime(timezone=True),
        server_default=text("CURRENT_TIMESTAMP"),
        index=True,
        comment="Fecha y hora del evento"
    )

    account = relationship("Account", backref=backref("analytics_events", lazy="dynamic"))

    def __repr__(self):
        return f"<AnalyticsEvent(id={self.id}, type='{self.event_type}', path='{self.path}')>"


# --- Al final del archivo, asegúrate de que todos los modelos estén definidos antes de exportar ---

# ==============================================================================
# SECCIÓN: MODELOS DE CORREO ELECTRÓNICO (Email Inbox Module)
# ==============================================================================

class EmailAccount(Base):
    """
    Representa una cuenta de correo electrónico configurada por el usuario.
    Soporta autenticación IMAP/SMTP, OAuth2 (Gmail, Outlook), y App Passwords.
    """
    __tablename__ = "email_accounts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete='CASCADE'), nullable=False, index=True)
    
    # Información básica
    name = Column(String(255), nullable=False, comment="Nombre amigable para la cuenta (ej. 'Personal Gmail')")
    email_address = Column(String(255), nullable=False, index=True, comment="Dirección de correo electrónico")
    provider = Column(String(50), nullable=True, comment="Proveedor: gmail, outlook, yahoo, disroot, generic")
    
    # Configuración IMAP
    imap_host = Column(String(255), nullable=True, comment="Host IMAP")
    imap_port = Column(Integer, nullable=True, default=993, comment="Puerto IMAP")
    imap_use_ssl = Column(Boolean, default=True, nullable=False, comment="Usar SSL/TLS para IMAP")
    
    # Configuración SMTP
    smtp_host = Column(String(255), nullable=True, comment="Host SMTP")
    smtp_port = Column(Integer, nullable=True, default=587, comment="Puerto SMTP")
    smtp_use_tls = Column(Boolean, default=True, nullable=False, comment="Usar STARTTLS para SMTP")
    smtp_use_ssl = Column(Boolean, default=False, nullable=False, comment="Usar SSL para SMTP (puerto 465)")
    
    # Autenticación
    auth_type = Column(String(50), nullable=False, default="password", comment="Tipo de auth: password, oauth2, app_password")
    username = Column(String(255), nullable=True, comment="Usuario IMAP/SMTP (puede ser diferente al email)")
    
    # Credenciales cifradas (usando pgcrypto como UserSecret)
    encrypted_password = Column(Text, nullable=True, comment="Contraseña o App Password cifrada con pgcrypto")
    
    # OAuth2 tokens (cifrados)
    encrypted_access_token = Column(Text, nullable=True, comment="OAuth2 access token cifrado")
    encrypted_refresh_token = Column(Text, nullable=True, comment="OAuth2 refresh token cifrado")
    token_expires_at = Column(DateTime(timezone=True), nullable=True, comment="Expiración del access token")
    oauth_scopes = Column(JSONB, nullable=True, comment="Scopes OAuth2 concedidos")
    
    # Estado y configuración
    is_active = Column(Boolean, default=True, nullable=False, comment="Cuenta activa para sincronización")
    is_default = Column(Boolean, default=False, nullable=False, comment="Cuenta por defecto para enviar")
    sync_enabled = Column(Boolean, default=True, nullable=False, comment="Sincronización automática habilitada")
    sync_interval_minutes = Column(Integer, default=15, nullable=False, comment="Intervalo de sincronización en minutos")
    last_sync_at = Column(DateTime(timezone=True), nullable=True, comment="Última sincronización exitosa")
    last_sync_error = Column(Text, nullable=True, comment="Error de la última sincronización")
    
    # Carpetas sincronizadas (JSON con nombres de carpetas IMAP)
    synced_folders = Column(JSONB, nullable=True, server_default=text("'[]'::jsonb"), comment="Lista de carpetas a sincronizar")
    
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relaciones
    account = relationship("Account", backref=backref("email_accounts", cascade="all, delete-orphan"))
    emails = relationship("Email", back_populates="email_account", cascade="all, delete-orphan")
    folders = relationship("EmailFolder", back_populates="email_account", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint('account_id', 'email_address', name='_account_email_uc'),
    )

    def __repr__(self):
        return f"<EmailAccount(id={self.id}, email={self.email_address}, provider={self.provider})>"


class EmailFolder(Base):
    """
    Representa una carpeta/label IMAP (INBOX, Sent, Drafts, Spam, etc.)
    """
    __tablename__ = "email_folders"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email_account_id = Column(UUID(as_uuid=True), ForeignKey("email_accounts.id", ondelete='CASCADE'), nullable=False, index=True)
    
    # Información de la carpeta IMAP
    imap_name = Column(String(255), nullable=False, comment="Nombre real en IMAP (ej. 'INBOX', '[Gmail]/Sent Mail')")
    display_name = Column(String(255), nullable=False, comment="Nombre para mostrar en UI")
    folder_type = Column(String(50), nullable=True, comment="Tipo: inbox, sent, drafts, spam, trash, archive, custom")
    
    # Estado
    is_subscribed = Column(Boolean, default=True, nullable=False, comment="Suscrita en IMAP")
    is_selectable = Column(Boolean, default=True, nullable=False, comment="Se puede seleccionar (no es solo contenedor)")
    message_count = Column(Integer, default=0, nullable=False, comment="Número de mensajes")
    unseen_count = Column(Integer, default=0, nullable=False, comment="Número de mensajes no leídos")
    
    # Jerarquía
    parent_id = Column(UUID(as_uuid=True), ForeignKey("email_folders.id", ondelete='CASCADE'), nullable=True, index=True)
    delimiter = Column(String(10), nullable=True, comment="Delimitador IMAP (ej. '/', '.')")
    
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relaciones
    email_account = relationship("EmailAccount", back_populates="folders")
    emails = relationship("Email", back_populates="folder")
    subfolders = relationship("EmailFolder", backref=backref("parent", remote_side=[id]), cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint('email_account_id', 'imap_name', name='_account_folder_imap_name_uc'),
    )

    def __repr__(self):
        return f"<EmailFolder(id={self.id}, name={self.display_name}, type={self.folder_type})>"


class Email(Base):
    """
    Representa un mensaje de correo electrónico individual.
    """
    __tablename__ = "emails"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email_account_id = Column(UUID(as_uuid=True), ForeignKey("email_accounts.id", ondelete='CASCADE'), nullable=False, index=True)
    folder_id = Column(UUID(as_uuid=True), ForeignKey("email_folders.id", ondelete='SET NULL'), nullable=True, index=True)
    
    # Identificadores IMAP
    imap_uid = Column(String(255), nullable=False, index=True, comment="UID IMAP del mensaje")
    message_id = Column(String(512), nullable=True, index=True, comment="Message-ID header (global unique)")
    in_reply_to = Column(String(512), nullable=True, index=True, comment="In-Reply-To header para threading")
    references = Column(JSONB, nullable=True, comment="References header como array para threading")
    
    # Cabeceras principales
    subject = Column(Text, nullable=True, comment="Asunto del correo")
    from_address = Column(String(512), nullable=True, comment="Remitente (From header)")
    from_name = Column(String(255), nullable=True, comment="Nombre del remitente")
    to_addresses = Column(JSONB, nullable=True, comment="Destinatarios To como array de {email, name}")
    cc_addresses = Column(JSONB, nullable=True, comment="Destinatarios CC como array")
    bcc_addresses = Column(JSONB, nullable=True, comment="Destinatarios BCC como array (solo salientes)")
    reply_to = Column(String(512), nullable=True, comment="Reply-To header")
    
    # Fechas
    date_sent = Column(DateTime(timezone=True), nullable=True, index=True, comment="Fecha del header Date")
    date_received = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), index=True, comment="Fecha de recepción en nuestro sistema")
    
    # Contenido
    body_text = Column(Text, nullable=True, comment="Cuerpo en texto plano")
    body_html = Column(Text, nullable=True, comment="Cuerpo en HTML")
    snippet = Column(Text, nullable=True, comment="Vista previa corta para lista")
    
    # Flags/Estado
    is_read = Column(Boolean, default=False, nullable=False, index=True, comment="Marcado como leído")
    is_flagged = Column(Boolean, default=False, nullable=False, comment="Marcado con bandera/estrella")
    is_answered = Column(Boolean, default=False, nullable=False, comment="Respondido")
    is_draft = Column(Boolean, default=False, nullable=False, comment="Es borrador")
    is_deleted = Column(Boolean, default=False, nullable=False, comment="Marcado para eliminación (IMAP \\Deleted)")
    is_spam = Column(Boolean, default=False, nullable=False, comment="Marcado como spam")
    
    # Adjuntos
    has_attachments = Column(Boolean, default=False, nullable=False, comment="Tiene adjuntos")
    attachment_count = Column(Integer, default=0, nullable=False, comment="Número de adjuntos")
    total_attachment_size = Column(Integer, default=0, nullable=False, comment="Tamaño total adjuntos en bytes")
    
    # Threading
    thread_id = Column(String(512), nullable=True, index=True, comment="ID de hilo para agrupación")
    
    # Tamaño
    size_bytes = Column(Integer, nullable=True, comment="Tamaño del mensaje en bytes")
    
    # Metadatos adicionales
    headers = Column(JSONB, nullable=True, comment="Cabeceras completas como JSON")
    labels = Column(JSONB, nullable=True, comment="Labels/Gmail categories (Promotions, Social, etc.)")
    
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))
    updated_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    # Relaciones
    email_account = relationship("EmailAccount", back_populates="emails")
    folder = relationship("EmailFolder", back_populates="emails")
    attachments = relationship("EmailAttachment", back_populates="email", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint('email_account_id', 'imap_uid', name='_account_imap_uid_uc'),
        Index('ix_emails_account_folder', email_account_id, folder_id),
    )

    def __repr__(self):
        return f"<Email(id={self.id}, subject={self.subject[:50] if self.subject else 'None'}, from={self.from_address})>"


class EmailAttachment(Base):
    """
    Representa un archivo adjunto de un correo electrónico.
    """
    __tablename__ = "email_attachments"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email_id = Column(UUID(as_uuid=True), ForeignKey("emails.id", ondelete='CASCADE'), nullable=False, index=True)
    
    # Información del adjunto
    filename = Column(String(512), nullable=True, comment="Nombre del archivo")
    content_type = Column(String(255), nullable=True, comment="MIME type (ej. application/pdf)")
    content_id = Column(String(512), nullable=True, comment="Content-ID para inline images (cid:)")
    content_disposition = Column(String(50), nullable=True, comment="attachment o inline")
    
    # Tamaño
    size_bytes = Column(Integer, nullable=True, comment="Tamaño en bytes")
    
    # Almacenamiento
    storage_path = Column(String(1024), nullable=True, comment="Ruta local o S3 donde se guarda el archivo")
    is_inline = Column(Boolean, default=False, nullable=False, comment="Es imagen inline (cid:)")
    
    # Hash para deduplicación
    content_hash = Column(String(64), nullable=True, comment="SHA256 del contenido")
    
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"))

    # Relaciones
    email = relationship("Email", back_populates="attachments")

    __table_args__ = (
        Index('ix_email_attachments_content_hash', content_hash),
    )

    def __repr__(self):
        return f"<EmailAttachment(id={self.id}, filename={self.filename}, size={self.size_bytes})>"


# Import models defined in separate files at the bottom to ensure they are registered with SQLAlchemy
# --- Al final del archivo, asegúrate de que todos los modelos estén definidos antes de exportar ---

# ApiKey se registra importando core.api_key_model explicitamente
# (api/public_api.py, core/api_key_service.py, scripts/seed_beta_qa.py).
# No importar aqui: api_key_model -> database -> api_key_model es circular.


class EpisodicMemory(Base):
    """
    Tabla de Memoria Episódica en PostgreSQL con pgvector.
    Almacena experiencias, eventos de chat, tareas y decisiones con estampa temporal
    y vector de embeddings para recuperación híbrida (semántica + recencia).
    """
    __tablename__ = "episodic_memory"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_id = Column(UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=True, index=True)
    workspace_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    event_text = Column(Text, nullable=False)
    embedding = Column(Vector(768), nullable=True)
    occurred_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), index=True)

    episode_type = Column(String(50), default="chat", index=True)
    extra_metadata = Column(JSONB, nullable=True)

    account = relationship("Account", backref=backref("episodic_memories", cascade="all, delete-orphan"))


    __table_args__ = (
        Index('ix_episodic_memory_recency', account_id, occurred_at.desc()),
        Index('ix_episodic_memory_type', account_id, episode_type),
    )

    def __repr__(self):
        return f"<EpisodicMemory(id={self.id}, account_id={self.account_id}, type={self.episode_type})>"


class PTYAuditLog(Base):
    """
    Registra comandos ejecutados en sesiones PTY para trazabilidad de auditoría.
    """
    __tablename__ = "pty_audit_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(String(255), nullable=False, index=True)
    command = Column(Text, nullable=False)
    exit_code = Column(Integer, nullable=True)
    timestamp = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), index=True)
    session_id = Column(String(255), nullable=True, index=True)
    ip_address = Column(String(100), nullable=True)

    __table_args__ = (
        Index('ix_pty_audit_user_time', 'user_id', 'timestamp'),
    )

    def __repr__(self):
        return f"<PTYAuditLog(id={self.id}, user_id={self.user_id}, command={self.command[:30]})>"




# ==============================================================================
# MODELO: BetaLead (Candado 4 - Persistencia de formulario de postulación)
# ==============================================================================
class BetaLead(Base):
    """
    Registro de postulación a la beta cerrada de Kognito AI.
    Persiste en Postgres (tabla beta_leads creada por migración c4d5e6f7a8b9).
    Nunca almacena secretos ni claves API.
    """
    __tablename__ = "beta_leads"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    nombre = Column(String(255), nullable=False, comment="Nombre completo del postulante.")
    organizacion = Column(String(255), nullable=False, default="", comment="Organización o empresa del postulante.")
    email = Column(String(255), nullable=False, index=True, comment="Email de contacto del postulante.")
    categoria = Column(String(100), nullable=False, default="beta_tester", comment="Categoría del postulante (beta_tester, estudio_juridico, consultora, etc.).")
    mensaje = Column(Text, nullable=False, default="", comment="Mensaje libre del postulante.")
    dark_social_source = Column(String(255), nullable=False, default="", comment="Fuente de descubrimiento (Instagram, LinkedIn, boca a boca, etc.).")
    utm_source = Column(String(255), nullable=False, default="")
    utm_medium = Column(String(255), nullable=False, default="")
    utm_campaign = Column(String(255), nullable=False, default="")
    utm_content = Column(String(255), nullable=False, default="")
    utm_term = Column(String(255), nullable=False, default="")
    referrer = Column(String(500), nullable=False, default="", comment="URL de referencia.")
    consent_accepted = Column(Boolean, nullable=False, comment="El postulante aceptó los términos y política de privacidad.")
    policy_version = Column(String(50), nullable=False, comment="Versión de la política de privacidad aceptada.")
    accepted_at = Column(DateTime(timezone=True), nullable=False, comment="Fecha y hora de aceptación del consentimiento.")
    created_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False)
    # Revisión administrativa / invitación beta (migración a7b8c9d0e1f2).
    status = Column(String(20), nullable=False, default="pending", server_default=text("'pending'"), comment="pending | approved | rejected")
    admin_notes = Column(Text, nullable=True, comment="Notas internas del administrador; nunca se envían al postulante.")
    reviewed_by = Column(UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=True, comment="Admin que aprobó o rechazó la solicitud.")
    reviewed_at = Column(DateTime(timezone=True), nullable=True)
    invitation_token_id = Column(UUID(as_uuid=True), ForeignKey("invitation_tokens.id"), nullable=True, comment="Invitación single-use emitida al aprobar.")
    email_status = Column(String(20), nullable=True, comment="pending | sent | failed")
    email_sent_at = Column(DateTime(timezone=True), nullable=True)
    email_error = Column(String(255), nullable=True, comment="Código de error sanitizado del envío; nunca incluye secretos.")
    updated_at = Column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), onupdate=text("CURRENT_TIMESTAMP"))

    __table_args__ = (
        Index("ix_beta_leads_email", "email"),
        Index("ix_beta_leads_created_at", "created_at"),
        Index("ix_beta_leads_status_created_at", "status", "created_at"),
        Index("ix_beta_leads_invitation_token_id", "invitation_token_id"),
    )

    def __repr__(self):
        return f"<BetaLead(id={self.id}, email='{self.email}', nombre='{self.nombre}')>"
