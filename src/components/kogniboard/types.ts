export interface BoardroomAgent {
  id: string;
  company_id: string;
  name: string;
  role_title: string;
  department: string;
  system_prompt: string;
  voice_id: string;
  voice_speed: string;
  tts_engine?: string;
  elevenlabs_voice_id?: string | null;
  avatar_color: string;
  avatar_emoji: string;
  allowed_tools: string[];
  is_moderator: boolean;
  is_active: boolean;
  sort_order: number;
  created_at: string;
}

export interface BoardroomCompany {
  id: string;
  account_id: string;
  workspace_id?: string | null;
  name: string;
  mission: string;
  context_summary: string;
  created_at: string;
  updated_at: string;
  agents: BoardroomAgent[];
  access_role?: 'owner' | 'editor' | 'viewer' | string;
  access_source?: 'owner' | 'direct' | 'workspace' | 'direct+workspace' | string;
  is_shared?: boolean;
  owner_email?: string | null;
  owner_name?: string | null;
  direct_shares_count?: number;
  workspace_members_count?: number;
}

export interface CompanyShareItem {
  account_id: string;
  email?: string | null;
  name?: string | null;
  username?: string | null;
  role: 'editor' | 'viewer' | string;
  created_at?: string | null;
}

export interface WorkspaceMemberItem {
  account_id: string;
  email?: string | null;
  name?: string | null;
  username?: string | null;
  workspace_role: string;
  effective_role: 'editor' | 'viewer' | string;
}

export interface CompanySharesOverview {
  company_id: string;
  company_name: string;
  owner_account_id: string;
  owner_email?: string | null;
  owner_name?: string | null;
  workspace_id?: string | null;
  workspace_name?: string | null;
  current_user_role: 'owner' | 'editor' | 'viewer' | string;
  current_user_access_source: string;
  can_manage_shares: boolean;
  direct_shares: CompanyShareItem[];
  workspace_members: WorkspaceMemberItem[];
}

export interface BoardroomTurn {
  id: string;
  meeting_id: string;
  speaker_type: 'user' | 'agent' | 'system';
  agent_id?: string | null;
  speaker_name: string;
  speaker_role?: string | null;
  content: string;
  artifact_markdown?: string | null;
  attachments?: ChatAttachmentItem[];
  sources?: any[];
  voice_id?: string | null;
  channel?: 'chat' | 'call' | string;
  created_at: string;
}

export interface TurnQueueItem {
  agent_id: string;
  agent_name: string;
  agent_role?: string;
  avatar_emoji?: string;
  avatar_color?: string;
}

export interface BoardroomMeeting {
  id: string;
  company_id: string;
  title: string;
  agenda?: string;
  status: 'active' | 'ended';
  mode: string;
  participant_agent_ids?: string[];
  active_document_id?: string | null;
  thread_id?: string | null;
  summary_markdown?: string | null;
  summary_note_id?: number | null;
  created_tasks_count: number;
  started_at: string;
  ended_at?: string | null;
  turns?: BoardroomTurn[];
}

export interface BoardroomActaItem {
  id: string;
  company_id: string;
  source_type: 'meeting' | 'chat' | string;
  meeting_id?: string | null;
  thread_id?: string | null;
  title: string;
  summary_markdown?: string;
  participants: string[];
  note_id?: number | null;
  created_tasks_count: number;
  created_at: string;
}

export interface VoiceOption {
  id: string;
  label: string;
  engine: 'kokoro' | 'edge' | 'elevenlabs';
}

export interface ElevenLabsConfig {
  configured: boolean;
  source?: string | null;
  api_key_hint?: string | null;
  model_id?: string;
  chars_used_month?: number;
  monthly_char_budget?: number | null;
  chars_remaining_month?: number | null;
  cooldown_remaining_seconds?: number;
  voices_count?: number | null;
  message?: string | null;
}

export interface ElevenLabsStatus {
  configured: boolean;
  model_id?: string;
  month?: string;
  chars_used_month?: number;
  monthly_char_budget?: number | null;
  chars_remaining_month?: number | null;
  cooldown_remaining_seconds?: number;
}

export interface CompanyPreset {
  id: string;
  name: string;
  description: string;
  mission: string;
  agents_count: number;
  agent_roles: string[];
}

export interface ChatThreadItem {
  id: string;
  company_id: string;
  agent_id: string;
  title: string;
  invited_agent_ids: string[];
  active_meeting_id?: string | null;
  created_at: string;
  updated_at: string;
}

export interface ToolCallInfo {
  name: string;
  status: 'running' | 'done' | 'error' | string;
  output?: string | null;
}

export interface DirectMessage {
  id: string;
  company_id: string;
  agent_id: string;
  thread_id?: string | null;
  speaker_agent_id?: string | null;
  role: 'user' | 'agent';
  content: string;
  artifact_markdown?: string | null;
  attachments?: ChatAttachmentItem[];
  sources?: any[];
  tool_calls?: ToolCallInfo[];
  channel?: 'chat' | 'call' | string;
  created_at: string;
}

export interface AgentExchangeItem {
  thread_id: string;
  thread_title: string;
  from_agent_id: string;
  from_agent_name: string;
  from_agent_role: string;
  from_agent_emoji?: string;
  to_agent_id: string;
  to_agent_name: string;
  to_agent_role: string;
  to_agent_emoji?: string;
  message: string;
  reply: string;
  sender_message_id?: string;
  reply_message_id?: string;
  created_at: string;
  closed?: boolean;
  followup_requested?: boolean;
  followup_message?: string | null;
}

export interface AgentConsultationItem {
  thread_id: string;
  thread_title: string;
  from_agent_id: string;
  from_agent_name: string;
  from_agent_role: string;
  from_agent_emoji?: string;
  to_agent_id: string;
  to_agent_name: string;
  to_agent_role: string;
  to_agent_emoji?: string;
  message: string;
  reply: string;
  sender_message_id?: string;
  reply_message_id?: string;
  created_at: string;
  closed?: boolean;
  stop_reason?: string;
  num_turns?: number;
  exchanges?: AgentExchangeItem[];
}

export interface CloudDocumentItem {
  id: string;
  filename: string;
  extension: string;
  folder_id?: string | null;
  subfolder: string;
  created_at?: string | null;
}

export interface HeartbeatConfig {
  company_id: string;
  enabled: boolean;
  interval_hours: number;
  max_tasks_per_run: number;
  auto_save_onlyoffice: boolean;
  auto_complete_tasks: boolean;
  last_run_at?: string | null;
}

export interface CompanyPendingTask {
  id: string;
  description: string;
  clean_description?: string;
  status: string;
  due_date?: string | null;
  created_at?: string | null;
  assigned_agent_id?: string | null;
  assigned_agent_name?: string | null;
  assigned_agent_role?: string | null;
  assigned_agent_emoji?: string | null;
  assigned_by?: string | null;
}

export interface HeartbeatRun {
  id: string;
  company_id: string;
  trigger: 'scheduled' | 'manual' | string;
  status: 'running' | 'completed' | 'failed' | string;
  tasks_processed: number;
  docs_created: number;
  summary_markdown?: string | null;
  results_json?: any[];
  started_at: string;
  finished_at?: string | null;
}

export interface ChatAttachmentItem {
  id: string;
  kind: 'image' | 'document';
  filename: string;
  mime_type?: string;
  image_base64?: string;
  extracted_text?: string;
  chars?: number;
  size_bytes?: number;
}

export interface WorkspaceOption {
  id: string;
  name: string;
  color?: string | null;
}

export interface GoogleMeetStatus {
  has_credentials: boolean;
  connected: boolean;
  google_email?: string | null;
  google_client_id?: string | null;
  bot_online: boolean;
  bot_details?: Record<string, any> | null;
}

export interface MeetSessionItem {
  id: string;
  company_id: string;
  meeting_id?: string | null;
  title: string;
  agenda?: string;
  meet_url: string;
  google_event_id?: string | null;
  calendar_html_link?: string | null;
  attendees: string[];
  bot_display_name: string;
  status: 'scheduled' | 'joining' | 'waiting_admission' | 'in_call' | 'ended' | 'failed' | string;
  auto_join: boolean;
  scheduled_start?: string | null;
  scheduled_end?: string | null;
  joined_at?: string | null;
  ended_at?: string | null;
  last_error?: string | null;
  created_at: string;
}

export interface GoogleCalendarMeetEvent {
  event_id: string;
  title: string;
  description?: string;
  meet_url: string;
  html_link?: string;
  start?: string;
  end?: string;
  attendees: string[];
}
