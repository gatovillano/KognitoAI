from datetime import datetime
from typing import List, Optional, Dict, Any
from uuid import UUID
from pydantic import BaseModel, Field, field_validator


class AgentBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    role_title: str = Field(..., min_length=1, max_length=160)
    department: Optional[str] = "General"
    system_prompt: str = Field(..., min_length=5)
    voice_id: str = "ef_dora"
    voice_speed: str = "1.0"
    tts_engine: str = "auto"
    elevenlabs_voice_id: Optional[str] = None
    avatar_color: str = "#6366f1"
    avatar_emoji: Optional[str] = "🤖"
    allowed_tools: List[str] = Field(default_factory=list)
    is_moderator: bool = False
    is_active: bool = True
    sort_order: int = 0


class AgentCreate(AgentBase):
    pass


class AgentUpdate(BaseModel):
    name: Optional[str] = None
    role_title: Optional[str] = None
    department: Optional[str] = None
    system_prompt: Optional[str] = None
    voice_id: Optional[str] = None
    voice_speed: Optional[str] = None
    tts_engine: Optional[str] = None
    elevenlabs_voice_id: Optional[str] = None
    avatar_color: Optional[str] = None
    avatar_emoji: Optional[str] = None
    allowed_tools: Optional[List[str]] = None
    is_moderator: Optional[bool] = None
    is_active: Optional[bool] = None
    sort_order: Optional[int] = None


class AgentOut(AgentBase):
    id: UUID
    company_id: UUID
    created_at: datetime

    class Config:
        from_attributes = True


class CompanyCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    mission: Optional[str] = ""
    context_summary: Optional[str] = ""
    workspace_id: Optional[UUID] = None
    preset_id: Optional[str] = None


class CompanyUpdate(BaseModel):
    name: Optional[str] = None
    mission: Optional[str] = None
    context_summary: Optional[str] = None
    workspace_id: Optional[UUID] = None


class CompanyOut(BaseModel):
    id: UUID
    account_id: UUID
    workspace_id: Optional[UUID] = None
    name: str
    mission: Optional[str] = ""
    context_summary: Optional[str] = ""
    created_at: datetime
    updated_at: datetime
    agents: List[AgentOut] = Field(default_factory=list)
    access_role: str = "owner"
    access_source: str = "owner"
    is_shared: bool = False
    owner_email: Optional[str] = None
    owner_name: Optional[str] = None
    direct_shares_count: int = 0
    workspace_members_count: int = 0

    class Config:
        from_attributes = True


class MeetingCreate(BaseModel):
    company_id: UUID
    title: str = Field(..., min_length=1, max_length=255)
    agenda: Optional[str] = ""
    mode: str = "webrtc"
    active_document_id: Optional[str] = None
    participant_agent_ids: List[UUID] = Field(default_factory=list)


class MeetingParticipantsUpdate(BaseModel):
    participant_agent_ids: List[UUID] = Field(default_factory=list)


class MeetingTurnOut(BaseModel):
    id: UUID
    meeting_id: UUID
    speaker_type: str
    agent_id: Optional[UUID] = None
    speaker_name: str
    speaker_role: Optional[str] = None
    content: str
    artifact_markdown: Optional[str] = None
    attachments: List[Dict[str, Any]] = Field(default_factory=list)
    sources: List[Dict[str, Any]] = Field(default_factory=list)
    voice_id: Optional[str] = None
    channel: str = "call"
    created_at: datetime

    @field_validator("attachments", "sources", mode="before")
    @classmethod
    def _coerce_turn_attachments(cls, v: Any) -> List[Dict[str, Any]]:
        return list(v) if isinstance(v, list) else []

    class Config:
        from_attributes = True


class MeetingOut(BaseModel):
    id: UUID
    company_id: UUID
    title: str
    agenda: Optional[str] = ""
    status: str
    mode: str
    participant_agent_ids: List[str] = Field(default_factory=list)
    active_document_id: Optional[str] = None
    thread_id: Optional[UUID] = None
    summary_markdown: Optional[str] = None
    summary_note_id: Optional[int] = None
    created_tasks_count: int = 0
    started_at: datetime
    ended_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class MeetingDetailOut(MeetingOut):
    turns: List[MeetingTurnOut] = Field(default_factory=list)


class TurnQueueItem(BaseModel):
    agent_id: UUID
    agent_name: str
    agent_role: str = ""
    avatar_emoji: Optional[str] = "🤖"
    avatar_color: Optional[str] = "#6366f1"


class UserTurnRequest(BaseModel):
    text: str = Field(..., min_length=1)
    target_agent_id: Optional[UUID] = None
    voice_mode: bool = True
    image_base64: Optional[str] = None
    image_mime_type: Optional[str] = "image/jpeg"
    attachments: List[Dict[str, Any]] = Field(default_factory=list)
    selected_context: List[Dict[str, Any]] = Field(default_factory=list)
    engine: Optional[str] = None
    engine_model: Optional[str] = None
    single_step: bool = False
    is_continuation: bool = False
    chain_step: int = 0
    spoken_agent_ids: List[UUID] = Field(default_factory=list)
    pending_agent_ids: List[UUID] = Field(default_factory=list)


class MeetingContextUpdateRequest(BaseModel):
    selected_context: List[Dict[str, Any]] = Field(default_factory=list)


class AgentReplyItem(BaseModel):
    turn_id: UUID
    agent_id: UUID
    speaker_name: str
    speaker_role: str
    voice_id: str
    voice_speed: float
    tts_engine: str = "auto"
    elevenlabs_voice_id: Optional[str] = None
    spoken_text: str
    artifact_markdown: Optional[str] = None
    sources: List[Dict[str, Any]] = Field(default_factory=list)
    avatar_color: str
    avatar_emoji: Optional[str] = "🤖"


class UserTurnResponse(BaseModel):
    user_turn_id: Optional[UUID] = None
    user_attachments: List[Dict[str, Any]] = Field(default_factory=list)
    routing_reason: str
    replies: List[AgentReplyItem]
    next_agent_id: Optional[UUID] = None
    next_agent_name: Optional[str] = None
    pending_queue: List[TurnQueueItem] = Field(default_factory=list)
    assigned_tasks: List[Dict[str, Any]] = Field(default_factory=list)
    warning: Optional[str] = None


class MeetingTaskAssignRequest(BaseModel):
    agent_id: Optional[UUID] = None
    description: str = Field(..., min_length=2, max_length=1000)
    due_date: Optional[str] = None
    assigned_by: Optional[str] = None


class MeetingTaskAssignResponse(BaseModel):
    task: Dict[str, Any]


class MeetingEndResponse(BaseModel):
    meeting_id: UUID
    summary_markdown: str
    summary_note_id: Optional[int] = None
    created_tasks: List[Dict[str, Any]] = Field(default_factory=list)


class WebRTCOfferRequest(BaseModel):
    meeting_id: UUID
    sdp: str
    type: str = "offer"


class ChatThreadCreateRequest(BaseModel):
    title: Optional[str] = Field(default="Nueva conversación", max_length=200)
    invited_agent_ids: List[UUID] = Field(default_factory=list)


class ChatThreadUpdateRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=200)
    invited_agent_ids: Optional[List[UUID]] = None


class ThreadCallRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=255)
    agenda: Optional[str] = ""
    mode: str = "webrtc"
    participant_agent_ids: List[UUID] = Field(default_factory=list)


class ThreadToMeetingRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=255)
    agenda: Optional[str] = ""
    mode: str = "webrtc"
    participant_agent_ids: List[UUID] = Field(default_factory=list)
    include_history: bool = True
    max_messages: int = Field(default=30, ge=0, le=100)


class ChatThreadOut(BaseModel):
    id: UUID
    company_id: UUID
    agent_id: UUID
    title: str
    invited_agent_ids: List[str] = Field(default_factory=list)
    active_meeting_id: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class DirectMessageOut(BaseModel):
    id: UUID
    company_id: UUID
    agent_id: UUID
    thread_id: Optional[UUID] = None
    speaker_agent_id: Optional[UUID] = None
    role: str
    content: str
    artifact_markdown: Optional[str] = None
    attachments: List[Dict[str, Any]] = Field(default_factory=list)
    sources: List[Dict[str, Any]] = Field(default_factory=list)
    channel: str = "chat"
    created_at: datetime

    @field_validator("attachments", "sources", mode="before")
    @classmethod
    def _coerce_msg_attachments(cls, v: Any) -> List[Dict[str, Any]]:
        return list(v) if isinstance(v, list) else []

    class Config:
        from_attributes = True


class DirectChatSendRequest(BaseModel):
    text: str = Field(..., min_length=1)
    engine: Optional[str] = None
    engine_model: Optional[str] = None
    image_base64: Optional[str] = None
    image_mime_type: Optional[str] = "image/jpeg"
    attachments: List[Dict[str, Any]] = Field(default_factory=list)
    selected_context: List[Dict[str, Any]] = Field(default_factory=list)
    invited_agent_ids: List[UUID] = Field(default_factory=list)
    thread_id: Optional[UUID] = None


class DirectChatSendResponse(BaseModel):
    user_message: DirectMessageOut
    agent_message: DirectMessageOut


class AgentToAgentMessageRequest(BaseModel):
    from_agent_id: UUID
    to_agent_id: UUID
    message: str = Field(..., min_length=1, max_length=4000)
    # Máximo de turnos del diálogo; la conversación puede cerrarse antes con [[CERRAR_CHAT]].
    rounds: int = Field(default=6, ge=1, le=6)
    thread_id: Optional[UUID] = None
    thread_title: Optional[str] = Field(default=None, max_length=200)
    engine: Optional[str] = None
    engine_model: Optional[str] = None


class ChatThreadActaRequest(BaseModel):
    engine: Optional[str] = None
    engine_model: Optional[str] = None


class ActaOut(BaseModel):
    id: UUID
    company_id: UUID
    source_type: str
    meeting_id: Optional[UUID] = None
    thread_id: Optional[UUID] = None
    title: str
    summary_markdown: Optional[str] = None
    participants: List[str] = Field(default_factory=list)
    note_id: Optional[int] = None
    created_tasks_count: int = 0
    created_at: datetime

    class Config:
        from_attributes = True


class SaveCloudDocRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    content_markdown: str = Field(..., min_length=1)
    subfolder: str = Field(default="Propuestas", max_length=100)
    author_name: Optional[str] = None
    author_role: Optional[str] = None


class SaveCloudDocResponse(BaseModel):
    document_id: str
    filename: str
    folder_id: str
    company_folder_id: str
    folder_path: str


class HeartbeatConfigUpdate(BaseModel):
    enabled: Optional[bool] = None
    interval_hours: Optional[int] = Field(default=None, ge=1, le=168)
    max_tasks_per_run: Optional[int] = Field(default=None, ge=1, le=10)
    auto_save_onlyoffice: Optional[bool] = None
    auto_complete_tasks: Optional[bool] = None


class HeartbeatConfigOut(BaseModel):
    company_id: UUID
    enabled: bool
    interval_hours: int
    max_tasks_per_run: int
    auto_save_onlyoffice: bool
    auto_complete_tasks: bool
    last_run_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class HeartbeatRunTriggerRequest(BaseModel):
    engine: Optional[str] = None
    engine_model: Optional[str] = None


class HeartbeatRunOut(BaseModel):
    id: UUID
    company_id: UUID
    trigger: str
    status: str
    tasks_processed: int
    docs_created: int
    summary_markdown: Optional[str] = None
    results_json: List[Dict[str, Any]] = Field(default_factory=list)
    started_at: datetime
    finished_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class ElevenLabsConfigUpdate(BaseModel):
    api_key: str = Field(..., min_length=10, max_length=512)


class ElevenLabsConfigOut(BaseModel):
    configured: bool
    source: Optional[str] = None  # "account" (secreto del usuario) | "env" (ELEVENLABS_API_KEY) | None
    api_key_hint: Optional[str] = None  # últimos 4 caracteres, nunca la key completa
    model_id: str = "eleven_multilingual_v2"
    chars_used_month: int = 0
    monthly_char_budget: Optional[int] = None
    chars_remaining_month: Optional[int] = None
    cooldown_remaining_seconds: int = 0
    voices_count: Optional[int] = None
    message: Optional[str] = None


# =====================================================================
# Google Meet (Calendar API + Bot Self-Hosted)
# =====================================================================

class GoogleMeetOAuthConfigUpdate(BaseModel):
    google_client_id: str = Field(..., min_length=5)
    google_client_secret: str = Field(..., min_length=5)


class GoogleMeetStatusOut(BaseModel):
    has_credentials: bool
    connected: bool
    google_email: Optional[str] = None
    google_client_id: Optional[str] = None
    bot_online: bool
    bot_details: Optional[Dict[str, Any]] = None


class MeetSessionCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    agenda: Optional[str] = ""
    meet_url: Optional[str] = None
    create_calendar_event: bool = False
    scheduled_start: Optional[datetime] = None
    duration_minutes: int = Field(default=30, ge=5, le=240)
    attendees: List[str] = Field(default_factory=list)
    bot_display_name: Optional[str] = None
    join_now: bool = False
    auto_join: bool = True


class MeetSessionOut(BaseModel):
    id: UUID
    company_id: UUID
    meeting_id: Optional[UUID] = None
    title: str
    agenda: Optional[str] = ""
    meet_url: str
    google_event_id: Optional[str] = None
    calendar_html_link: Optional[str] = None
    attendees: List[str] = Field(default_factory=list)
    bot_display_name: str
    status: str
    auto_join: bool
    scheduled_start: Optional[datetime] = None
    scheduled_end: Optional[datetime] = None
    joined_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    last_error: Optional[str] = None
    created_at: datetime

    class Config:
        from_attributes = True


class MeetBotStatusWebhook(BaseModel):
    status: str
    last_error: Optional[str] = None


class CompanyShareCreateRequest(BaseModel):
    email: Optional[str] = None
    identifier: Optional[str] = None
    role: str = Field(default="editor", pattern="^(editor|viewer)$")


class CompanyShareUpdateRequest(BaseModel):
    role: str = Field(..., pattern="^(editor|viewer)$")


class CompanyShareItemOut(BaseModel):
    account_id: UUID
    email: Optional[str] = None
    name: Optional[str] = None
    username: Optional[str] = None
    role: str
    created_at: Optional[datetime] = None


class WorkspaceMemberOut(BaseModel):
    account_id: UUID
    email: Optional[str] = None
    name: Optional[str] = None
    username: Optional[str] = None
    workspace_role: str
    effective_role: str


class CompanySharesOverviewOut(BaseModel):
    company_id: UUID
    company_name: str
    owner_account_id: UUID
    owner_email: Optional[str] = None
    owner_name: Optional[str] = None
    workspace_id: Optional[UUID] = None
    workspace_name: Optional[str] = None
    current_user_role: str
    current_user_access_source: str
    can_manage_shares: bool
    direct_shares: List[CompanyShareItemOut] = Field(default_factory=list)
    workspace_members: List[WorkspaceMemberOut] = Field(default_factory=list)
