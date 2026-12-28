'use client';

import React, { useEffect, useRef, useState, useCallback } from 'react';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Card } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
  DialogDescription,
} from '@/components/ui/dialog';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { KogniBoardCitedContent } from './KogniBoardCitations';
import {
  ArrowLeft,
  Send,
  Loader2,
  Trash2,
  Volume2,
  Square,
  CheckCircle2,
  Copy,
  Check,
  Crown,
  MessageSquare,
  Sparkles,
  Building2,
  CloudUpload,
  ExternalLink,
  Wrench,
  Mic,
  MicOff,
  Paperclip,
  X,
  FileText,
  AlertTriangle,
  UserPlus,
  Users,
  Plus,
  MessagesSquare,
  RefreshCw,
  Handshake,
  Video,
} from 'lucide-react';
import { toast } from 'sonner';
import apiClient from '@/lib/api';
import { ContextSelectorButton } from '@/components/ContextSelectorButton';
import { SelectedContextItem } from '@/types/context';
import {
  AgentConsultationItem,
  BoardroomAgent,
  BoardroomCompany,
  BoardroomMeeting,
  ChatAttachmentItem,
  ChatThreadItem,
  DirectMessage,
  ToolCallInfo,
  TurnQueueItem,
} from './types';
import {
  AgentMessageContent,
  extractChatArtifact,
  extractTitleFromContent,
  splitTextForTTS,
  stripContentForTTS,
} from './HtmlBubbleRenderer';
import { SkillSlashMenu, useSkillSlashMenu } from './SkillSlashMenu';
import {
  ComposerAttachmentsBar,
  MessageAttachments,
  parseMessageAttachments,
} from './AttachmentPreview';

interface AgentDirectChatProps {
  company: BoardroomCompany;
  initialAgent: BoardroomAgent;
  initialThreadId?: string | null;
  mediaOnline?: boolean;
  onStartVideoCall?: (meeting: BoardroomMeeting) => void;
  onExit: () => void;
}

interface ActiveConsultState {
  from_agent_name: string;
  to_agent_name: string;
  to_agent_role: string;
  to_agent_emoji?: string;
  message: string;
}

interface ThreadRuntimeState {
  sending: boolean;
  streamingText: string;
  streamingAgentId: string | null;
  turnQueue: TurnQueueItem[];
  isReasoning: boolean;
  activeTools: ToolCallInfo[];
  activeConsult: ActiveConsultState | null;
  recentConsultations: AgentConsultationItem[];
  unread: boolean;
  agentId: string;
}

const EMPTY_RUNTIME: ThreadRuntimeState = {
  sending: false,
  streamingText: '',
  streamingAgentId: null,
  turnQueue: [],
  isReasoning: false,
  activeTools: [],
  activeConsult: null,
  recentConsultations: [],
  unread: false,
  agentId: '',
};

const QUICK_PROMPTS = [
  '¿Cuáles deberían ser las 3 prioridades principales desde tu área esta semana?',
  'Dame un diagnóstico honesto de riesgos y oportunidades según tu rol.',
  'Ayúdame a armar un plan de acción concreto con pasos y métricas.',
];

const TOOL_STATUS_LABEL: Record<string, string> = {
  running: 'En ejecución',
  done: 'Completada',
  error: 'Error',
};

/**
 * Chips de herramientas usadas por el agente. Son clickeables: abren un
 * diálogo con la salida de la herramienta. Se usan tanto en la burbuja en
 * vivo como en los mensajes ya persistidos (etiquetas persistentes).
 */
const ToolCallChips: React.FC<{
  tools: ToolCallInfo[];
  onOpen: (tool: ToolCallInfo) => void;
}> = ({ tools, onOpen }) => {
  if (!Array.isArray(tools) || tools.length === 0) return null;
  return (
    <div className="flex flex-wrap gap-1.5">
      {tools.map((tool, i) => (
        <button
          key={`${tool.name}-${i}`}
          type="button"
          onClick={() => onOpen(tool)}
          title={
            tool.output
              ? `Ver salida de ${tool.name}`
              : `Ver detalle de ${tool.name}`
          }
          className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-medium transition-opacity hover:opacity-75 cursor-pointer ${
            tool.status === 'running'
              ? 'bg-amber-500/10 text-amber-500 border-amber-500/30'
              : tool.status === 'error'
              ? 'bg-destructive/10 text-destructive border-destructive/30'
              : 'bg-emerald-500/10 text-emerald-500 border-emerald-500/30'
          }`}
        >
          {tool.status === 'running' ? (
            <Loader2 className="h-2.5 w-2.5 animate-spin" />
          ) : (
            <Wrench className="h-2.5 w-2.5" />
          )}
          {tool.name}
        </button>
      ))}
    </div>
  );
};

const getHeartbeatDisplayTitle = (title: string) => {
  const raw = (title || '').trim();
  if (!raw) return 'Sin título';
  if (/heartbeat/i.test(raw)) {
    const cleaned = raw
      .replace(/^🤝\s*/u, '')
      .replace(/^heartbeat\s*[-:–—]\s*/i, '')
      .replace(/^heartbeat\b\s*/i, '')
      .trim();
    return cleaned || 'Ejecución automática';
  }
  return raw;
};

export const AgentDirectChat: React.FC<AgentDirectChatProps> = ({
  company,
  initialAgent,
  initialThreadId = null,
  mediaOnline = false,
  onStartVideoCall,
  onExit,
}) => {
  const [selectedAgentId, setSelectedAgentId] = useState<string>(initialAgent.id);
  const [threadsByAgent, setThreadsByAgent] = useState<Record<string, ChatThreadItem[]>>({});
  const [companyCollabThreads, setCompanyCollabThreads] = useState<ChatThreadItem[]>([]);
  const [activeThreadByAgent, setActiveThreadByAgent] = useState<Record<string, string>>(() =>
    initialThreadId ? { [initialAgent.id]: initialThreadId } : {}
  );
  const [messagesByThread, setMessagesByThread] = useState<Record<string, DirectMessage[]>>({});
  const [runtimeByThread, setRuntimeByThread] = useState<Record<string, ThreadRuntimeState>>({});
  const [loadingHistory, setLoadingHistory] = useState<boolean>(true);
  const [creatingThread, setCreatingThread] = useState<boolean>(false);
  const [showInviteMenu, setShowInviteMenu] = useState<boolean>(false);
  const [inputText, setInputText] = useState<string>('');
  const [clearing, setClearing] = useState<boolean>(false);
  const [generatingActa, setGeneratingActa] = useState<boolean>(false);
  const [generatedActaModal, setGeneratedActaModal] = useState<{
    title: string;
    summary_markdown: string;
    created_tasks: any[];
  } | null>(null);
  // Diálogo con la salida de una herramienta (chips clickeables del chat)
  const [toolDialog, setToolDialog] = useState<ToolCallInfo | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  // Visor de artefactos [[ARTEFACTO]] (mismo patrón que la videollamada)
  const [selectedArtifactMsgId, setSelectedArtifactMsgId] = useState<string | null>(null);
  const [copiedArtifactId, setCopiedArtifactId] = useState<string | null>(null);
  const [savingArtifactId, setSavingArtifactId] = useState<string | null>(null);
  const [savedArtifacts, setSavedArtifacts] = useState<Record<string, { document_id?: string; filename: string; folder_path: string }>>({});
  const [speakingMsgId, setSpeakingMsgId] = useState<string | null>(null);
  const [savingMsgId, setSavingMsgId] = useState<string | null>(null);
  const [savedMsgMap, setSavedMsgMap] = useState<Record<string, { document_id?: string; filename: string; folder_path: string }>>({});
  const [isRecording, setIsRecording] = useState<boolean>(false);
  const [isTranscribing, setIsTranscribing] = useState<boolean>(false);
  const [attachments, setAttachments] = useState<ChatAttachmentItem[]>([]);
  const [uploadingFile, setUploadingFile] = useState<boolean>(false);
  const [selectedContext, setSelectedContext] = useState<SelectedContextItem[]>([]);
  const [visionWarning, setVisionWarning] = useState<string | null>(null);

  // Escalar chat a videollamada de equipo
  const [showEscalateModal, setShowEscalateModal] = useState<boolean>(false);
  const [escalateTitle, setEscalateTitle] = useState<string>('');
  const [escalateAgenda, setEscalateAgenda] = useState<string>('');
  const [escalateScope, setEscalateScope] = useState<'all' | 'selected'>('all');
  const [escalateAgentIds, setEscalateAgentIds] = useState<string[]>([]);
  const [escalateIncludeHistory, setEscalateIncludeHistory] = useState<boolean>(true);
  const [escalating, setEscalating] = useState<boolean>(false);

  const audioRef = useRef<HTMLAudioElement | null>(null);
  // Generación de la reproducción TTS: al parar se incrementa y la secuencia
  // de fragmentos en curso (handleSpeak) se aborta sin seguir sonando.
  const speechGenRef = useRef(0);
  // Aviso único por reproducción cuando ElevenLabs cae a Kokoro (ver handleSpeak).
  const fallbackWarnedRef = useRef(false);
  const abortControllersRef = useRef<Record<string, AbortController>>({});
  const loadedThreadsRef = useRef<Set<string>>(new Set());
  const activeThreadIdRef = useRef<string | null>(null);
  const clientIdRef = useRef<string>(
    typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
      ? crypto.randomUUID()
      : `web-${Date.now()}-${Math.random().toString(36).slice(2)}`
  );
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const recordedChunksRef = useRef<Blob[]>([]);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);
  const inviteMenuRef = useRef<HTMLDivElement | null>(null);

  const agents = company.agents || [];
  const activeAgent = agents.find((a) => a.id === selectedAgentId) || initialAgent;
  const activeAgentThreads = threadsByAgent[activeAgent.id] || [];
  const activeThreadId =
    activeThreadByAgent[activeAgent.id] || activeAgentThreads[0]?.id || null;
  const activeThread =
    activeAgentThreads.find((t) => t.id === activeThreadId) || activeAgentThreads[0] || null;

  useEffect(() => {
    activeThreadIdRef.current = activeThreadId;
    if (activeThreadId) {
      setRuntimeByThread((prev) => {
        const cur = prev[activeThreadId];
        if (!cur || !cur.unread) return prev;
        return { ...prev, [activeThreadId]: { ...cur, unread: false } };
      });
    }
  }, [activeThreadId]);

  const messages: DirectMessage[] = activeThreadId ? messagesByThread[activeThreadId] || [] : [];
  const activeRuntime: ThreadRuntimeState =
    (activeThreadId ? runtimeByThread[activeThreadId] : null) || EMPTY_RUNTIME;
  const sending = activeRuntime.sending;
  const streamingText = activeRuntime.streamingText;
  const isReasoning = activeRuntime.isReasoning;
  const activeTools = activeRuntime.activeTools;
  const streamingAgent =
    (activeRuntime.streamingAgentId
      ? agents.find((a) => a.id === activeRuntime.streamingAgentId)
      : null) || activeAgent;

  const invitedAgentIds = activeThread?.invited_agent_ids || [];
  const threadOtherIds = Array.from(
    new Set([
      ...(activeThread && activeThread.agent_id !== activeAgent.id ? [activeThread.agent_id] : []),
      ...invitedAgentIds,
    ])
  );
  const invitedAgents = threadOtherIds
    .map((id) => agents.find((a) => a.id === id))
    .filter((a): a is BoardroomAgent => Boolean(a && a.id !== activeAgent.id));
  const participants: BoardroomAgent[] = [activeAgent, ...invitedAgents];
  const isGroupChat = invitedAgents.length > 0;

  const chatTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const skillSlash = useSkillSlashMenu({
    value: inputText,
    onChange: setInputText,
    workspaceName: company.name,
    textareaRef: chatTextareaRef,
  });
  const isInterAgentThread = Boolean(activeThread?.title?.startsWith('🤝'));

  const runningBackgroundEntries = Object.entries(runtimeByThread).filter(
    ([tid, st]) => st.sending && tid !== activeThreadId
  );
  const totalRunningCount = Object.values(runtimeByThread).filter((st) => st.sending).length;

  const updateThreadRuntime = useCallback(
    (
      threadId: string,
      agentId: string,
      updater: (prev: ThreadRuntimeState) => ThreadRuntimeState
    ) => {
      setRuntimeByThread((prev) => {
        const current = prev[threadId] || { ...EMPTY_RUNTIME, agentId };
        return { ...prev, [threadId]: updater(current) };
      });
    },
    []
  );

  const getMessageSpeaker = useCallback(
    (msg: DirectMessage): BoardroomAgent => {
      const targetId = msg.speaker_agent_id || msg.agent_id;
      return agents.find((a) => a.id === targetId) || activeAgent;
    },
    [agents, activeAgent]
  );

  const updateActiveThreadInvited = useCallback(
    async (nextIds: string[]) => {
      if (!activeThread) return;
      const tid = activeThread.id;
      const aid = activeAgent.id;
      setThreadsByAgent((prev) => ({
        ...prev,
        [aid]: (prev[aid] || []).map((t) =>
          t.id === tid ? { ...t, invited_agent_ids: nextIds } : t
        ),
      }));
      try {
        await apiClient.patch(`/api/kogniboard/threads/${tid}`, {
          invited_agent_ids: nextIds,
        });
      } catch (err) {
        console.warn('No se pudo persistir invitados del hilo:', err);
      }
    },
    [activeThread, activeAgent.id]
  );

  const toggleInviteAgent = useCallback(
    (agentToToggle: BoardroomAgent) => {
      if (agentToToggle.id === activeAgent.id || !activeThread) return;
      const exists = invitedAgentIds.includes(agentToToggle.id);
      const next = exists
        ? invitedAgentIds.filter((id) => id !== agentToToggle.id)
        : [...invitedAgentIds, agentToToggle.id];
      updateActiveThreadInvited(next);
      toast.success(
        exists
          ? `${agentToToggle.name} salió del hilo grupal`
          : `${agentToToggle.name} (${agentToToggle.role_title}) se unió a este hilo`
      );
    },
    [activeAgent.id, activeThread, invitedAgentIds, updateActiveThreadInvited]
  );

  const inviteAllAgents = useCallback(() => {
    const allOthers = agents.filter((a) => a.id !== activeAgent.id).map((a) => a.id);
    updateActiveThreadInvited(allOthers);
    toast.success(`Equipo completo en este hilo (${allOthers.length + 1} agentes)`);
  }, [agents, activeAgent.id, updateActiveThreadInvited]);

  const clearInvitedAgents = useCallback(() => {
    updateActiveThreadInvited([]);
    setShowInviteMenu(false);
    toast.info(`Este hilo volvió a 1 a 1 con ${activeAgent.name}`);
  }, [activeAgent.name, updateActiveThreadInvited]);

  // Cerrar popover de invitación al hacer clic fuera
  useEffect(() => {
    if (!showInviteMenu) return;
    const onDocClick = (e: MouseEvent) => {
      if (inviteMenuRef.current && !inviteMenuRef.current.contains(e.target as Node)) {
        setShowInviteMenu(false);
      }
    };
    document.addEventListener('mousedown', onDocClick);
    return () => document.removeEventListener('mousedown', onDocClick);
  }, [showInviteMenu]);

  const stopAudio = useCallback(() => {
    speechGenRef.current += 1;
    if (audioRef.current) {
      audioRef.current.pause();
      audioRef.current.currentTime = 0;
      audioRef.current = null;
    }
    setSpeakingMsgId(null);
  }, []);

  const abortThreadStream = useCallback((threadId?: string | null) => {
    const tid = threadId ?? activeThreadIdRef.current;
    if (!tid) return;
    const ctrl = abortControllersRef.current[tid];
    if (ctrl) {
      ctrl.abort();
      delete abortControllersRef.current[tid];
    }
  }, []);

  const loadThreadMessages = useCallback(
    async (agentId: string, threadId: string, force = false) => {
      if (!force && loadedThreadsRef.current.has(threadId)) {
        setLoadingHistory(false);
        return;
      }
      setLoadingHistory(true);
      try {
        const resp = await apiClient.get(`/api/kogniboard/agents/${agentId}/chat`, {
          params: { thread_id: threadId },
        });
        loadedThreadsRef.current.add(threadId);
        setMessagesByThread((prev) => ({ ...prev, [threadId]: resp.data || [] }));
      } catch (err) {
        console.error('Error cargando mensajes del hilo:', err);
        setMessagesByThread((prev) => ({ ...prev, [threadId]: prev[threadId] || [] }));
      } finally {
        setLoadingHistory(false);
      }
    },
    []
  );

  const refreshAgentThreads = useCallback(async (agentId: string) => {
    try {
      const resp = await apiClient.get(`/api/kogniboard/agents/${agentId}/threads`);
      const list: ChatThreadItem[] = resp.data || [];
      setThreadsByAgent((prev) => ({ ...prev, [agentId]: list }));
      return list;
    } catch (err) {
      console.error('Error actualizando hilos del agente:', err);
      return null;
    }
  }, []);

  const refreshCompanyCollabThreads = useCallback(async () => {
    try {
      const resp = await apiClient.get(`/api/kogniboard/companies/${company.id}/agent-threads`);
      setCompanyCollabThreads(resp.data || []);
    } catch (err) {
      console.error('Error cargando hilos de heartbeat y colaboraciones:', err);
    }
  }, [company.id]);

  useEffect(() => {
    refreshCompanyCollabThreads();
  }, [refreshCompanyCollabThreads]);

  const openSharedThread = useCallback(
    async (agentId: string, threadId: string) => {
      setSelectedAgentId(agentId);
      setActiveThreadByAgent((prev) => ({ ...prev, [agentId]: threadId }));
      await refreshAgentThreads(agentId);
      await loadThreadMessages(agentId, threadId, true);
    },
    [refreshAgentThreads, loadThreadMessages]
  );

  // Cargar hilos del agente seleccionado sin abortar ningún hilo en segundo plano
  useEffect(() => {
    let cancelled = false;
    setShowInviteMenu(false);

    const fetchThreads = async () => {
      try {
        const resp = await apiClient.get(`/api/kogniboard/agents/${activeAgent.id}/threads`);
        if (cancelled) return;
        const list: ChatThreadItem[] = resp.data || [];
        setThreadsByAgent((prev) => ({ ...prev, [activeAgent.id]: list }));
        if (list.length > 0) {
          const chosenId =
            activeThreadByAgent[activeAgent.id] &&
            list.some((t) => t.id === activeThreadByAgent[activeAgent.id])
              ? activeThreadByAgent[activeAgent.id]
              : list[0].id;
          setActiveThreadByAgent((prev) => ({ ...prev, [activeAgent.id]: chosenId }));
          await loadThreadMessages(activeAgent.id, chosenId);
        } else {
          setLoadingHistory(false);
        }
      } catch (err) {
        console.error('Error cargando hilos del agente:', err);
        setLoadingHistory(false);
      }
    };

    fetchThreads();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeAgent.id]);

  // Al cambiar de hilo dentro del mismo agente, cargar sus mensajes si aún no están en caché
  useEffect(() => {
    if (!activeThreadId) return;
    loadThreadMessages(activeAgent.id, activeThreadId);
  }, [activeAgent.id, activeThreadId, loadThreadMessages]);

  // Sincronización en tiempo real por WebSocket del hilo activo (Web <-> Android)
  useEffect(() => {
    if (!activeThreadId || typeof window === 'undefined') return;
    let cancelled = false;
    let ws: WebSocket | null = null;
    let pingTimer: ReturnType<typeof setInterval> | null = null;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

    const rawBase = (apiClient.defaults.baseURL || window.location.origin).replace(/\/$/, '');
    const wsBase = rawBase.startsWith('http')
      ? rawBase.replace(/^http/, 'ws')
      : `${window.location.protocol === 'https:' ? 'wss:' : 'ws:'}//${window.location.host}${rawBase}`;
    const wsUrl = `${wsBase}/api/kogniboard/ws/threads/${activeThreadId}`;

    const connect = () => {
      if (cancelled) return;
      try {
        ws = new WebSocket(wsUrl);
      } catch {
        reconnectTimer = setTimeout(connect, 3000);
        return;
      }

      ws.onopen = () => {
        if (pingTimer) clearInterval(pingTimer);
        pingTimer = setInterval(() => {
          if (ws && ws.readyState === WebSocket.OPEN) {
            ws.send('ping');
          }
        }, 25000);
      };

      ws.onmessage = (event) => {
        if (cancelled || typeof event.data !== 'string' || event.data === 'pong') return;
        let ev: any;
        try {
          ev = JSON.parse(event.data);
        } catch {
          return;
        }
        if (!ev || typeof ev !== 'object') return;
        if (ev.origin_client_id && ev.origin_client_id === clientIdRef.current) return;
        if (ev.thread_id && ev.thread_id !== activeThreadId) return;

        if (ev.type === 'thread_updated' && ev.thread) {
          setThreadsByAgent((prev) => ({
            ...prev,
            [activeAgent.id]: (prev[activeAgent.id] || []).map((t) =>
              t.id === ev.thread.id ? { ...t, ...ev.thread } : t
            ),
          }));
        } else if (ev.type === 'user_message' && ev.message) {
          setMessagesByThread((prev) => {
            const list = prev[activeThreadId] || [];
            if (list.some((m) => m.id === ev.message.id)) return prev;
            return { ...prev, [activeThreadId]: [...list, ev.message] };
          });
        } else if (ev.type === 'turn_queue' && Array.isArray(ev.queue)) {
          updateThreadRuntime(activeThreadId, activeAgent.id, (cur) => ({
            ...cur,
            turnQueue: ev.queue,
          }));
        } else if (ev.type === 'agent_start' && ev.agent_id) {
          updateThreadRuntime(activeThreadId, activeAgent.id, (cur) => ({
            ...cur,
            sending: true,
            streamingAgentId: ev.agent_id,
            streamingText: '',
            isReasoning: false,
            activeTools: [],
          }));
        } else if (ev.type === 'reasoning') {
          updateThreadRuntime(activeThreadId, activeAgent.id, (cur) => ({
            ...cur,
            sending: true,
            isReasoning: true,
          }));
        } else if (ev.type === 'tool_start' && ev.tool_name) {
          updateThreadRuntime(activeThreadId, activeAgent.id, (cur) => ({
            ...cur,
            sending: true,
            activeTools: [...cur.activeTools, { name: ev.tool_name, status: 'running' }],
          }));
        } else if (ev.type === 'tool_end' && ev.tool_name) {
          updateThreadRuntime(activeThreadId, activeAgent.id, (cur) => {
            const idx = [...cur.activeTools]
              .reverse()
              .findIndex((t) => t.name === ev.tool_name && t.status === 'running');
            if (idx === -1) return cur;
            const realIdx = cur.activeTools.length - 1 - idx;
            const copy = [...cur.activeTools];
            copy[realIdx] = {
              ...copy[realIdx],
              status: ev.status === 'error' ? 'error' : 'done',
              output: ev.output !== undefined ? ev.output : copy[realIdx].output,
            };
            return { ...cur, activeTools: copy };
          });
        } else if (ev.type === 'delta' && ev.delta) {
          updateThreadRuntime(activeThreadId, activeAgent.id, (cur) => ({
            ...cur,
            sending: true,
            isReasoning: false,
            streamingAgentId: cur.streamingAgentId || ev.agent_id || activeAgent.id,
            streamingText: (cur.streamingText || '') + ev.delta,
          }));
        } else if ((ev.type === 'agent_done' || ev.type === 'done') && ev.agent_message) {
          updateThreadRuntime(activeThreadId, activeAgent.id, (cur) => ({
            ...cur,
            sending: false,
            streamingText: '',
            streamingAgentId: null,
            isReasoning: false,
            activeTools: [],
          }));
          setMessagesByThread((prev) => {
            const list = prev[activeThreadId] || [];
            if (list.some((m) => m.id === ev.agent_message.id)) return prev;
            return { ...prev, [activeThreadId]: [...list, ev.agent_message] };
          });
        } else if (ev.type === 'turn_complete' || ev.type === 'error') {
          updateThreadRuntime(activeThreadId, activeAgent.id, (cur) => ({
            ...cur,
            sending: false,
            streamingText: '',
            streamingAgentId: null,
            turnQueue: [],
            isReasoning: false,
            activeTools: [],
          }));
        }
      };

      const scheduleReconnect = () => {
        if (pingTimer) {
          clearInterval(pingTimer);
          pingTimer = null;
        }
        if (!cancelled) {
          reconnectTimer = setTimeout(connect, 3000);
        }
      };

      ws.onclose = scheduleReconnect;
      ws.onerror = () => {
        try {
          ws?.close();
        } catch {
          // ignore
        }
      };
    };

    connect();

    return () => {
      cancelled = true;
      if (pingTimer) clearInterval(pingTimer);
      if (reconnectTimer) clearTimeout(reconnectTimer);
      try {
        ws?.close();
      } catch {
        // ignore
      }
    };
  }, [activeThreadId, activeAgent.id, updateThreadRuntime]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages.length, sending, streamingText, activeThreadId]);

  useEffect(() => {
    return () => {
      Object.values(abortControllersRef.current).forEach((ctrl) => ctrl.abort());
      abortControllersRef.current = {};
      stopAudio();
    };
  }, [stopAudio]);

  const handleCreateNewThread = async () => {
    if (creatingThread) return;
    setCreatingThread(true);
    try {
      const resp = await apiClient.post(`/api/kogniboard/agents/${activeAgent.id}/threads`, {
        title: 'Nueva conversación',
        invited_agent_ids: [],
      });
      const created: ChatThreadItem = resp.data;
      loadedThreadsRef.current.add(created.id);
      setThreadsByAgent((prev) => ({
        ...prev,
        [activeAgent.id]: [created, ...(prev[activeAgent.id] || [])],
      }));
      setMessagesByThread((prev) => ({ ...prev, [created.id]: [] }));
      setActiveThreadByAgent((prev) => ({ ...prev, [activeAgent.id]: created.id }));
      setLoadingHistory(false);
    } catch (err) {
      console.error('Error creando nuevo hilo:', err);
      toast.error('No se pudo crear un nuevo hilo de conversación');
    } finally {
      setCreatingThread(false);
    }
  };

  const handleDeleteThread = async (threadToDelete: ChatThreadItem) => {
    if (!confirm(`¿Eliminar el hilo "${threadToDelete.title}"?`)) return;
    abortThreadStream(threadToDelete.id);
    try {
      await apiClient.delete(`/api/kogniboard/threads/${threadToDelete.id}`);
      const remaining = (threadsByAgent[activeAgent.id] || []).filter(
        (t) => t.id !== threadToDelete.id
      );
      loadedThreadsRef.current.delete(threadToDelete.id);
      setMessagesByThread((prev) => {
        const copy = { ...prev };
        delete copy[threadToDelete.id];
        return copy;
      });
      setRuntimeByThread((prev) => {
        const copy = { ...prev };
        delete copy[threadToDelete.id];
        return copy;
      });
      if (remaining.length > 0) {
        setThreadsByAgent((prev) => ({ ...prev, [activeAgent.id]: remaining }));
        if (activeThreadId === threadToDelete.id) {
          setActiveThreadByAgent((prev) => ({ ...prev, [activeAgent.id]: remaining[0].id }));
        }
      } else {
        // Crear automáticamente un hilo limpio para que el agente siempre tenga uno activo
        const resp = await apiClient.post(`/api/kogniboard/agents/${activeAgent.id}/threads`, {
          title: 'Nueva conversación',
          invited_agent_ids: [],
        });
        const fresh: ChatThreadItem = resp.data;
        loadedThreadsRef.current.add(fresh.id);
        setThreadsByAgent((prev) => ({ ...prev, [activeAgent.id]: [fresh] }));
        setMessagesByThread((prev) => ({ ...prev, [fresh.id]: [] }));
        setActiveThreadByAgent((prev) => ({ ...prev, [activeAgent.id]: fresh.id }));
      }
    } catch (err) {
      console.error('Error eliminando hilo:', err);
      toast.error('No se pudo eliminar el hilo');
    }
  };

  const handleFileAttach = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files;
    if (!files || files.length === 0) return;
    setUploadingFile(true);
    try {
      for (const file of Array.from(files)) {
        const formData = new FormData();
        formData.append('file', file);
        const resp = await apiClient.post('/api/kogniboard/attachments/parse', formData, {
          headers: { 'Content-Type': 'multipart/form-data' },
        });
        setAttachments((prev) => [
          ...prev,
          {
            id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
            ...resp.data,
          },
        ]);
      }
    } catch (err: any) {
      console.error('Error adjuntando archivo:', err);
      toast.error(err?.response?.data?.detail || 'No se pudo procesar el archivo adjunto.');
    } finally {
      setUploadingFile(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const handleSend = async (overrideText?: string) => {
    const rawText = (overrideText ?? inputText).trim();
    const text =
      rawText ||
      (attachments.length > 0
        ? 'Analiza los archivos adjuntos.'
        : selectedContext.length > 0
        ? 'Analiza el contexto seleccionado.'
        : '');
    if (!text || sending) return;

    const targetAgent = activeAgent;
    let targetThreadId = activeThreadId;
    if (!targetThreadId) {
      try {
        const resp = await apiClient.post(`/api/kogniboard/agents/${targetAgent.id}/threads`, {
          title: 'Nueva conversación',
          invited_agent_ids: invitedAgents.map((a) => a.id),
        });
        const created: ChatThreadItem = resp.data;
        targetThreadId = created.id;
        loadedThreadsRef.current.add(created.id);
        setThreadsByAgent((prev) => ({
          ...prev,
          [targetAgent.id]: [created, ...(prev[targetAgent.id] || [])],
        }));
        setActiveThreadByAgent((prev) => ({ ...prev, [targetAgent.id]: created.id }));
      } catch (err) {
        console.error('No se pudo inicializar el hilo:', err);
        toast.error('No se pudo crear el hilo de conversación');
        return;
      }
    }

    const threadId = targetThreadId;
    const currentAttachments = [...attachments];
    const currentContext = [...selectedContext];
    const currentInvitedIds = invitedAgents.map((a) => a.id);

    if (!overrideText) setInputText('');
    setAttachments([]);
    setVisionWarning(null);
    updateThreadRuntime(threadId, targetAgent.id, () => ({
      sending: true,
      streamingText: '',
      streamingAgentId: targetAgent.id,
      turnQueue: [],
      isReasoning: false,
      activeTools: [],
      activeConsult: null,
      recentConsultations: [],
      unread: false,
      agentId: targetAgent.id,
    }));

    const optimisticId = `temp-${Date.now()}`;
    const optimisticMsg: DirectMessage = {
      id: optimisticId,
      company_id: company.id,
      agent_id: targetAgent.id,
      thread_id: threadId,
      role: 'user',
      content: text,
      attachments: currentAttachments,
      created_at: new Date().toISOString(),
    };
    loadedThreadsRef.current.add(threadId);
    setMessagesByThread((prev) => ({
      ...prev,
      [threadId]: [...(prev[threadId] || []), optimisticMsg],
    }));

    const controller = new AbortController();
    abortControllersRef.current[threadId] = controller;

    let accumulated = '';
    let receivedDone = false;
    let streamErrorDetail: string | null = null;

    try {
      const selectedEngine =
        typeof window !== 'undefined'
          ? window.localStorage.getItem('kognito_agent_engine') || undefined
          : undefined;
      const selectedEngineModel =
        selectedEngine && typeof window !== 'undefined'
          ? window.localStorage.getItem(`kognito_agent_engine_model_${selectedEngine}`) || undefined
          : undefined;
      const token =
        typeof window !== 'undefined' ? window.localStorage.getItem('authToken') : null;
      const baseURL = (apiClient.defaults.baseURL || '').replace(/\/$/, '');

      const response = await fetch(`${baseURL}/api/kogniboard/agents/${targetAgent.id}/chat/stream`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Accept: 'text/event-stream',
          'X-KogniBoard-Client-Id': clientIdRef.current,
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({
          text,
          engine: selectedEngine,
          engine_model: selectedEngineModel,
          attachments: currentAttachments,
          selected_context: currentContext,
          invited_agent_ids: currentInvitedIds,
          thread_id: threadId,
        }),
        signal: controller.signal,
      });

      if (!response.ok || !response.body) {
        let httpDetail = `HTTP ${response.status}`;
        try {
          const errText = await response.text();
          if (errText) {
            try {
              const errJson = JSON.parse(errText);
              httpDetail = errJson.detail || errJson.message || errText.slice(0, 300);
            } catch {
              httpDetail = errText.slice(0, 300);
            }
          }
        } catch {
          // conservar httpDetail genérico
        }
        throw new Error(httpDetail);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const events = buffer.split('\n\n');
        buffer = events.pop() || '';

        for (const rawEvent of events) {
          const line = rawEvent
            .split('\n')
            .find((l) => l.startsWith('data: '));
          if (!line) continue;
          const jsonStr = line.slice(6).trim();
          if (!jsonStr) continue;

          try {
            const ev = JSON.parse(jsonStr);
            if (ev.type === 'thread_updated' && ev.thread) {
              setThreadsByAgent((prev) => ({
                ...prev,
                [targetAgent.id]: (prev[targetAgent.id] || []).map((t) =>
                  t.id === ev.thread.id ? { ...t, ...ev.thread } : t
                ),
              }));
            } else if (ev.type === 'user_message' && ev.message) {
              const serverMsg: DirectMessage = {
                ...ev.message,
                attachments:
                  Array.isArray(ev.message.attachments) && ev.message.attachments.length > 0
                    ? ev.message.attachments
                    : currentAttachments,
              };
              setMessagesByThread((prev) => ({
                ...prev,
                [threadId]: (prev[threadId] || []).map((m) =>
                  m.id === optimisticId ? serverMsg : m
                ),
              }));
            } else if (ev.type === 'warning' && ev.message) {
              if (activeThreadIdRef.current === threadId) {
                setVisionWarning(ev.message);
              }
              toast.warning(ev.message);
            } else if (ev.type === 'turn_queue' && Array.isArray(ev.queue)) {
              updateThreadRuntime(threadId, targetAgent.id, (cur) => ({
                ...cur,
                turnQueue: ev.queue,
              }));
            } else if (ev.type === 'agent_start' && ev.agent_id) {
              accumulated = '';
              updateThreadRuntime(threadId, targetAgent.id, (cur) => ({
                ...cur,
                streamingAgentId: ev.agent_id,
                streamingText: '',
                isReasoning: false,
                activeTools: [],
              }));
            } else if (ev.type === 'reasoning') {
              updateThreadRuntime(threadId, targetAgent.id, (cur) => ({
                ...cur,
                isReasoning: true,
              }));
            } else if (ev.type === 'tool_start' && ev.tool_name) {
              updateThreadRuntime(threadId, targetAgent.id, (cur) => ({
                ...cur,
                activeTools: [...cur.activeTools, { name: ev.tool_name, status: 'running' }],
              }));
            } else if (ev.type === 'tool_end' && ev.tool_name) {
              updateThreadRuntime(threadId, targetAgent.id, (cur) => {
                const idx = [...cur.activeTools]
                  .reverse()
                  .findIndex((t) => t.name === ev.tool_name && t.status === 'running');
                if (idx === -1) return cur;
                const realIdx = cur.activeTools.length - 1 - idx;
                const copy = [...cur.activeTools];
                copy[realIdx] = {
                  ...copy[realIdx],
                  status: ev.status === 'error' ? 'error' : 'done',
                  output: ev.output !== undefined ? ev.output : copy[realIdx].output,
                };
                return { ...cur, activeTools: copy };
              });
            } else if (ev.type === 'agent_consult_start') {
              updateThreadRuntime(threadId, targetAgent.id, (cur) => ({
                ...cur,
                activeConsult: {
                  from_agent_name: ev.from_agent_name || targetAgent.name,
                  to_agent_name: ev.to_agent_name || 'Colega',
                  to_agent_role: ev.to_agent_role || '',
                  to_agent_emoji: ev.to_agent_emoji || '🤖',
                  message: ev.message || '',
                },
              }));
            } else if (ev.type === 'agent_consult_done' && ev.consultation) {
              const consult: AgentConsultationItem = ev.consultation;
              updateThreadRuntime(threadId, targetAgent.id, (cur) => ({
                ...cur,
                activeConsult: null,
                recentConsultations: [...cur.recentConsultations, consult],
              }));
              toast.info(
                `🤝 ${consult.from_agent_name} coordinó por chat 1 a 1 con ${consult.to_agent_name}`
              );
              refreshAgentThreads(targetAgent.id);
              if (consult.to_agent_id) {
                refreshAgentThreads(consult.to_agent_id);
              }
            } else if (ev.type === 'agent_mention') {
              toast.info(
                `🏷️ ${ev.from_agent_name || 'Un agente'} etiquetó a ${ev.to_agent_name || 'un colega'}: responderá a continuación en este chat`
              );
            } else if (ev.type === 'error') {
              streamErrorDetail =
                ev.detail || ev.message || 'Error del agente al generar la respuesta.';
              console.error('Error reportado por el backend (SSE):', streamErrorDetail);
              toast.error(`Error del agente: ${streamErrorDetail}`);
            } else if (ev.type === 'delta' && ev.delta) {
              accumulated += ev.delta;
              const nextText = accumulated;
              updateThreadRuntime(threadId, targetAgent.id, (cur) => ({
                ...cur,
                isReasoning: false,
                streamingText: nextText,
              }));
            } else if (ev.type === 'agent_done' && ev.agent_message) {
              accumulated = '';
              updateThreadRuntime(threadId, targetAgent.id, (cur) => ({
                ...cur,
                streamingText: '',
                streamingAgentId: null,
                isReasoning: false,
                activeTools: [],
              }));
              setMessagesByThread((prev) => {
                const list = prev[threadId] || [];
                if (list.some((m) => m.id === ev.agent_message.id)) return prev;
                return { ...prev, [threadId]: [...list, ev.agent_message] };
              });
            } else if (ev.type === 'done' && ev.agent_message) {
              receivedDone = true;
              accumulated = '';
              updateThreadRuntime(threadId, targetAgent.id, (cur) => ({
                ...cur,
                sending: false,
                streamingText: '',
                streamingAgentId: null,
                turnQueue: [],
                isReasoning: false,
                activeTools: [],
                activeConsult: null,
              }));
              setMessagesByThread((prev) => {
                const list = prev[threadId] || [];
                if (list.some((m) => m.id === ev.agent_message.id)) return prev;
                return { ...prev, [threadId]: [...list, ev.agent_message] };
              });
            } else if (ev.type === 'turn_complete') {
              receivedDone = true;
              updateThreadRuntime(threadId, targetAgent.id, (cur) => ({
                ...cur,
                sending: false,
                streamingText: '',
                streamingAgentId: null,
                turnQueue: [],
                isReasoning: false,
                activeTools: [],
                activeConsult: null,
              }));
            }
          } catch {
            // ignore malformed SSE chunks
          }
        }
      }

      if (streamErrorDetail) {
        // El backend reportó el error por SSE: recargar el historial real
        // (lo ya persistido, p. ej. la consulta A2A, no se pierde) y
        // dejar constancia visible del detalle.
        await loadThreadMessages(targetAgent.id, threadId, true);
        setMessagesByThread((prev) => ({
          ...prev,
          [threadId]: [
            ...(prev[threadId] || []),
            {
              id: `err-${Date.now()}`,
              company_id: company.id,
              agent_id: targetAgent.id,
              thread_id: threadId,
              role: 'agent',
              content: `⚠️ El agente reportó un error: ${streamErrorDetail}`,
              created_at: new Date().toISOString(),
            },
          ],
        }));
      } else if (!receivedDone && accumulated.trim()) {
        setMessagesByThread((prev) => ({
          ...prev,
          [threadId]: [
            ...(prev[threadId] || []),
            {
              id: `partial-${Date.now()}`,
              company_id: company.id,
              agent_id: targetAgent.id,
              thread_id: threadId,
              role: 'agent',
              content: accumulated,
              created_at: new Date().toISOString(),
            },
          ],
        }));
      } else if (!receivedDone) {
        // Corte sin evento done/error (p. ej. timeout de proxy durante
        // una colaboración A2A): el stream terminó incompleto.
        console.error(
          'Streaming terminó sin done/turn_complete (posible corte de conexión).'
        );
        await loadThreadMessages(targetAgent.id, threadId, true);
        toast.error(
          'La conexión se cortó antes de completar la respuesta. Se recargó el historial del hilo; si el agente estaba colaborando, su avance ya quedó guardado.'
        );
        setMessagesByThread((prev) => ({
          ...prev,
          [threadId]: [
            ...(prev[threadId] || []),
            {
              id: `err-${Date.now()}`,
              company_id: company.id,
              agent_id: targetAgent.id,
              thread_id: threadId,
              role: 'agent',
              content:
                '⚠️ La conexión se cortó antes de completar la respuesta (posible timeout durante la colaboración entre agentes). Se recargó el historial del hilo.',
              created_at: new Date().toISOString(),
            },
          ],
        }));
      }
    } catch (err: any) {
      if (err?.name === 'AbortError') {
        if (accumulated.trim()) {
          setMessagesByThread((prev) => ({
            ...prev,
            [threadId]: [
              ...(prev[threadId] || []),
              {
                id: `aborted-${Date.now()}`,
                company_id: company.id,
                agent_id: targetAgent.id,
                thread_id: threadId,
                role: 'agent',
                content: accumulated,
                created_at: new Date().toISOString(),
              },
            ],
          }));
        }
      } else {
        console.error('Error en streaming de hilo:', err);
        const detail =
          streamErrorDetail ||
          (err?.message ? String(err.message) : 'error de red desconocido');
        // Intentar recuperar lo ya persistido en DB (mensaje del usuario,
        // respuesta inicial y consulta A2A quedan commiteados antes de
        // la síntesis): si el corte fue del proxy, el historial real
        // reemplaza al optimista y no se pierde la colaboración.
        try {
          await loadThreadMessages(targetAgent.id, threadId, true);
        } catch {
          // loadThreadMessages ya registra el fallo; se conserva el estado local.
        }
        toast.error(`No se pudo recibir la respuesta en streaming: ${detail}`);
        setMessagesByThread((prev) => ({
          ...prev,
          [threadId]: [
            ...(prev[threadId] || []),
            {
              id: `err-${Date.now()}`,
              company_id: company.id,
              agent_id: targetAgent.id,
              thread_id: threadId,
              role: 'agent',
              content: `No se pudo recibir la respuesta en streaming: ${detail}. Verifica la conexión con el backend. El historial del hilo fue recargado desde el servidor.`,
              created_at: new Date().toISOString(),
            },
          ],
        }));
      }
    } finally {
      if (abortControllersRef.current[threadId] === controller) {
        delete abortControllersRef.current[threadId];
      }
      const isViewingThisThread = activeThreadIdRef.current === threadId;
      updateThreadRuntime(threadId, targetAgent.id, (cur) => ({
        ...cur,
        sending: false,
        streamingText: '',
        streamingAgentId: null,
        turnQueue: [],
        isReasoning: false,
        activeTools: [],
        activeConsult: null,
        unread: !isViewingThisThread,
      }));
    }
  };

  const handleGenerateThreadActa = async () => {
    if (!activeThreadId || generatingActa || messages.length === 0) return;
    setGeneratingActa(true);
    try {
      const selectedEngine =
        typeof window !== 'undefined'
          ? window.localStorage.getItem('kognito_agent_engine') || undefined
          : undefined;
      const selectedEngineModel =
        selectedEngine && typeof window !== 'undefined'
          ? window.localStorage.getItem(`kognito_agent_engine_model_${selectedEngine}`) || undefined
          : undefined;

      const resp = await apiClient.post(`/api/kogniboard/threads/${activeThreadId}/acta`, {
        engine: selectedEngine,
        engine_model: selectedEngineModel,
      });
      const acta = resp.data?.acta;
      const tasks = resp.data?.created_tasks || [];
      if (acta) {
        toast.success(`Acta generada y vectorizada: "${acta.title}"`);
        setGeneratedActaModal({
          title: acta.title,
          summary_markdown: acta.summary_markdown || '',
          created_tasks: tasks,
        });
      }
    } catch (err: any) {
      console.error('Error generando acta del hilo:', err);
      toast.error(err?.response?.data?.detail || 'No se pudo generar el acta de esta conversación.');
    } finally {
      setGeneratingActa(false);
    }
  };

  const handleClearChat = async () => {
    if (!activeThreadId) return;
    if (!confirm(`¿Limpiar todos los mensajes del hilo "${activeThread?.title || 'actual'}"?`)) return;
    setClearing(true);
    stopAudio();
    abortThreadStream(activeThreadId);
    try {
      await apiClient.delete(`/api/kogniboard/agents/${activeAgent.id}/chat`, {
        params: { thread_id: activeThreadId },
      });
      setMessagesByThread((prev) => ({ ...prev, [activeThreadId]: [] }));
    } catch (err) {
      console.error('Error limpiando historial:', err);
    } finally {
      setClearing(false);
    }
  };

  // Artefacto [[ARTEFACTO]] de un mensaje: el campo separado del backend o,
  // para mensajes antiguos guardados con la etiqueta cruda, la extracción local.
  const getMsgArtifact = (msg: DirectMessage): string | null =>
    msg.artifact_markdown || extractChatArtifact(msg.content).artifact;

  const getMsgDisplayContent = (msg: DirectMessage): string =>
    msg.artifact_markdown ? msg.content : extractChatArtifact(msg.content).content;

  const getArtifactTitle = (msg: DirectMessage, artifact: string): string => {
    const heading = extractTitleFromContent(artifact);
    if (heading) return heading;
    const firstLine = artifact
      .split('\n')
      .map((l) => l.trim())
      .find((l) => l.length > 0 && !l.startsWith('```') && !l.startsWith('|') && !l.startsWith('---'))
      ?.replace(/^[-*>\s]+/, '')
      .replace(/\*\*/g, '')
      .trim();
    if (firstLine) return firstLine.length > 80 ? `${firstLine.slice(0, 77)}...` : firstLine;
    return `Artefacto de ${getMessageSpeaker(msg).name}`;
  };

  const handleCopyArtifact = async (msg: DirectMessage) => {
    const artifact = getMsgArtifact(msg);
    if (!artifact) return;
    try {
      await navigator.clipboard.writeText(artifact);
      setCopiedArtifactId(msg.id);
      toast.success('Artefacto copiado al portapapeles');
      setTimeout(() => {
        setCopiedArtifactId((prev) => (prev === msg.id ? null : prev));
      }, 2000);
    } catch {
      toast.error('No se pudo copiar el artefacto');
    }
  };

  const handleSaveArtifactToCloud = async (msg: DirectMessage) => {
    const artifact = getMsgArtifact(msg);
    if (!artifact || savingArtifactId) return;
    setSavingArtifactId(msg.id);
    const speaker = getMessageSpeaker(msg);
    try {
      const resp = await apiClient.post(`/api/kogniboard/companies/${company.id}/cloud-docs`, {
        title: getArtifactTitle(msg, artifact),
        content_markdown: artifact,
        subfolder: 'Propuestas',
        author_name: speaker.name,
        author_role: speaker.role_title,
      });
      setSavedArtifacts((prev) => ({
        ...prev,
        [msg.id]: {
          document_id: resp.data.document_id,
          filename: resp.data.filename,
          folder_path: resp.data.folder_path,
        },
      }));
    } catch (err) {
      console.error('Error guardando artefacto en OnlyOffice:', err);
      toast.error('No se pudo guardar el artefacto en OnlyOffice');
    } finally {
      setSavingArtifactId(null);
    }
  };

  const handleCopy = async (msg: DirectMessage) => {
    try {
      await navigator.clipboard.writeText(getMsgDisplayContent(msg));
      setCopiedId(msg.id);
      setTimeout(() => setCopiedId((prev) => (prev === msg.id ? null : prev)), 1800);
    } catch {
      // ignore clipboard errors
    }
  };

  const handleSaveToCloud = async (msg: DirectMessage) => {
    if (savingMsgId) return;
    setSavingMsgId(msg.id);
    const speaker = getMessageSpeaker(msg);
    try {
      const displayContent = getMsgDisplayContent(msg);
      const firstHeading = extractTitleFromContent(displayContent);
      const title = firstHeading || `Propuesta de ${speaker.name} (${speaker.role_title})`;
      const resp = await apiClient.post(`/api/kogniboard/companies/${company.id}/cloud-docs`, {
        title,
        content_markdown: displayContent,
        subfolder: 'Propuestas',
        author_name: speaker.name,
        author_role: speaker.role_title,
      });
      setSavedMsgMap((prev) => ({
        ...prev,
        [msg.id]: {
          document_id: resp.data.document_id,
          filename: resp.data.filename,
          folder_path: resp.data.folder_path,
        },
      }));
    } catch (err) {
      console.error('Error guardando propuesta en OnlyOffice:', err);
    } finally {
      setSavingMsgId(null);
    }
  };

  const toggleDictation = async () => {
    if (isTranscribing) return;
    if (isRecording && mediaRecorderRef.current) {
      mediaRecorderRef.current.stop();
      setIsRecording(false);
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      recordedChunksRef.current = [];
      const mimeType = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
        ? 'audio/webm;codecs=opus'
        : MediaRecorder.isTypeSupported('audio/webm')
        ? 'audio/webm'
        : '';
      const recorder = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream);

      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) {
          recordedChunksRef.current.push(ev.data);
        }
      };

      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(recordedChunksRef.current, {
          type: recorder.mimeType || 'audio/webm',
        });
        recordedChunksRef.current = [];
        if (blob.size < 400) return;

        setIsTranscribing(true);
        try {
          const formData = new FormData();
          formData.append('audio', blob, 'dictation.webm');
          const resp = await apiClient.post('/api/kogniboard/stt', formData, {
            headers: { 'Content-Type': 'multipart/form-data' },
          });
          const dictated = (resp.data?.text || '').trim();
          if (dictated) {
            setInputText((prev) => (prev.trim() ? `${prev.trim()} ${dictated}` : dictated));
          }
        } catch (err) {
          console.error('Error transcribiendo dictado 1 a 1:', err);
        } finally {
          setIsTranscribing(false);
        }
      };

      mediaRecorderRef.current = recorder;
      recorder.start();
      setIsRecording(true);
    } catch (err) {
      console.error('No se pudo acceder al micrófono:', err);
      setIsRecording(false);
    }
  };

  const handleSpeak = async (msg: DirectMessage) => {
    if (speakingMsgId === msg.id) {
      stopAudio();
      return;
    }
    stopAudio();
    // Sin recorte: partir en fragmentos y reproducirlos en secuencia. Antes se
    // hacía slice(0, 1200) y el audio se detenía a mitad de los mensajes largos.
    const chunks = splitTextForTTS(stripContentForTTS(msg.content));
    if (!chunks.length) return;

    setSpeakingMsgId(msg.id);
    fallbackWarnedRef.current = false;
    const gen = speechGenRef.current;
    const speaker = getMessageSpeaker(msg);
    const voice = speaker.voice_id || 'ef_dora';
    const speed = parseFloat(speaker.voice_speed || '1.0') || 1.0;

    const fetchChunk = async (text: string): Promise<Blob> => {
      const resp = await apiClient.post(
        '/api/kogniboard/tts/preview',
        {
          text,
          voice,
          speed,
          tts_engine: speaker.tts_engine || 'auto',
          elevenlabs_voice_id: speaker.elevenlabs_voice_id || null,
        },
        { responseType: 'blob' }
      );
      // X-TTS-Engine = motor real usado: avisar una sola vez por reproducción
      // si se esperaba ElevenLabs y el backend cayó a Kokoro.
      if (
        !fallbackWarnedRef.current &&
        resp.headers?.['x-tts-engine'] === 'kokoro' &&
        (speaker.tts_engine === 'elevenlabs' || speaker.elevenlabs_voice_id)
      ) {
        fallbackWarnedRef.current = true;
        toast.warning(
          'ElevenLabs no respondió: se usó Kokoro como respaldo (cuota, enfriamiento o error). Revisa «API ElevenLabs» en el panel principal.'
        );
      }
      return resp.data as Blob;
    };

    try {
      // Precargar el fragmento siguiente mientras suena el actual para que no
      // haya huecos entre un fragmento y el siguiente.
      let nextChunk: Promise<Blob> | null = fetchChunk(chunks[0]);
      // Si se para mientras se precarga, el rechazo no debe quedar sin atrapar.
      nextChunk.catch(() => undefined);
      for (let i = 0; i < chunks.length; i++) {
        if (speechGenRef.current !== gen) return;
        const blob = await nextChunk;
        if (!blob) return;
        nextChunk = i + 1 < chunks.length ? fetchChunk(chunks[i + 1]) : null;
        nextChunk?.catch(() => undefined);
        if (speechGenRef.current !== gen) return;

        const url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        audioRef.current = audio;
        try {
          await new Promise<void>((resolve) => {
            const done = () => resolve();
            audio.onended = done;
            audio.onerror = done;
            // stopAudio() pone pause(): resolver para que el bucle note el
            // cambio de generación y no siga con el resto de fragmentos.
            audio.onpause = done;
            audio.play().catch(done);
          });
        } finally {
          URL.revokeObjectURL(url);
          if (audioRef.current === audio) audioRef.current = null;
        }
        if (speechGenRef.current !== gen) return;
      }
    } catch (err) {
      if (speechGenRef.current === gen) {
        console.warn('Error reproduciendo TTS en chat 1 a 1:', err);
      }
    } finally {
      if (speechGenRef.current === gen) setSpeakingMsgId(null);
    }
  };

  const openEscalateToVideoCall = () => {
    const threadTitle = (activeThread?.title || '').trim();
    const defaultTitle =
      threadTitle && threadTitle.toLowerCase() !== 'nueva conversación'
        ? threadTitle
        : `Videollamada de equipo · ${activeAgent.name}`;
    setEscalateTitle(defaultTitle);
    setEscalateAgenda('');
    setEscalateScope('all');
    setEscalateAgentIds(
      participants.filter((p) => p.is_active).map((p) => p.id)
    );
    setEscalateIncludeHistory(messages.length > 0);
    setShowEscalateModal(true);
  };

  const activeMeetingId = activeThread?.active_meeting_id || null;

  const resumeVideoCall = async () => {
    if (!onStartVideoCall || !activeMeetingId) return;
    try {
      stopAudio();
      const resp = await apiClient.get(`/api/kogniboard/meetings/${activeMeetingId}`);
      onStartVideoCall(resp.data);
    } catch (err: any) {
      console.error('Error reanudando videollamada:', err);
      toast.error(err?.response?.data?.detail || 'No se pudo reanudar la videollamada.');
    }
  };

  const handleConfirmEscalateToVideoCall = async () => {
    if (!onStartVideoCall || escalating) return;
    if (escalateScope === 'selected' && escalateAgentIds.length === 0) {
      toast.warning('Selecciona al menos un agente para la videollamada.');
      return;
    }
    setEscalating(true);
    stopAudio();
    if (activeThreadId) {
      abortThreadStream(activeThreadId);
    }
    try {
      const mode = mediaOnline ? 'webrtc' : 'text';
      const participantIds = escalateScope === 'selected' ? escalateAgentIds : [];
      let resp;
      if (activeThreadId) {
        resp = await apiClient.post(`/api/kogniboard/threads/${activeThreadId}/to-meeting`, {
          title: escalateTitle.trim() || undefined,
          agenda: escalateAgenda.trim(),
          mode,
          participant_agent_ids: participantIds,
          include_history: escalateIncludeHistory,
        });
      } else {
        resp = await apiClient.post('/api/kogniboard/meetings', {
          company_id: company.id,
          title: escalateTitle.trim() || `Videollamada de equipo · ${activeAgent.name}`,
          agenda: escalateAgenda.trim(),
          mode,
          participant_agent_ids: participantIds,
        });
      }
      setShowEscalateModal(false);
      toast.success('Chat transformado en videollamada de equipo');
      onStartVideoCall(resp.data);
    } catch (err: any) {
      console.error('Error transformando chat en videollamada:', err);
      toast.error(
        err?.response?.data?.detail || 'No se pudo transformar el chat en videollamada de equipo.'
      );
    } finally {
      setEscalating(false);
    }
  };

  return (
    <div className="kb-root flex flex-col h-full gap-4">
      {/* Top Bar */}
      <Card className="kb-panel hover:translate-y-0 flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
        <div className="flex items-center gap-2.5">
          <Button size="sm" variant="ghost" className="h-8 gap-1.5 px-2 rounded-lg text-muted-foreground hover:text-foreground" onClick={onExit}>
            <ArrowLeft className="h-4 w-4" /> Volver
          </Button>
          <div className="h-5 w-px bg-border" />
          <div className="flex items-center gap-2">
            <Building2 className="h-4 w-4 text-muted-foreground" />
            <span className="font-semibold text-sm">{company.name}</span>
            <Badge
              variant="outline"
              className="text-[11px] font-normal rounded-md gap-1"
            >
              {isInterAgentThread ? (
                <>
                  <Handshake className="h-3 w-3" />
                  Coordinación entre agentes ({participants.length})
                </>
              ) : isGroupChat ? (
                <>
                  <Users className="h-3 w-3" />
                  Chat Grupal ({participants.length})
                </>
              ) : (
                'Chat 1 a 1'
              )}
            </Badge>
          </div>
        </div>

        <div className="flex items-center gap-2">
          {totalRunningCount > 0 && (
            <Badge
              variant="outline"
              className="h-8 px-2.5 rounded-md text-[11px] font-normal gap-1.5 text-muted-foreground"
              title="Hilos ejecutándose en paralelo"
            >
              <Loader2 className="h-3 w-3 animate-spin text-primary" />
              {runningBackgroundEntries.length > 0
                ? `${totalRunningCount} hilos activos (${runningBackgroundEntries.length} en 2º plano)`
                : '1 hilo activo'}
            </Badge>
          )}
          <Button
            size="sm"
            variant="outline"
            className="h-8 text-xs gap-1.5 rounded-lg"
            disabled={generatingActa || sending || messages.length === 0 || !activeThreadId}
            onClick={handleGenerateThreadActa}
            title="Genera un acta ejecutiva de este chat y la guarda junto al resto de actas vectorizadas"
          >
            {generatingActa ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <FileText className="h-3.5 w-3.5" />
            )}
            {generatingActa ? 'Generando acta...' : 'Generar Acta'}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className="h-8 text-xs gap-1.5 rounded-lg text-muted-foreground hover:text-destructive"
            disabled={clearing || messages.length === 0}
            onClick={handleClearChat}
          >
            {clearing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Trash2 className="h-3.5 w-3.5" />}
            Limpiar
          </Button>
        </div>
      </Card>

      {/* Main Split: Agent Roster + Threads + Chat Pane */}
      <div className="flex-1 grid grid-cols-1 lg:grid-cols-12 gap-4 min-h-0">
        {/* Left Roster: Company Roles + Multi-Thread List */}
        <Card className="kb-panel hover:translate-y-0 lg:col-span-3 p-4 flex flex-col min-h-0 overflow-hidden gap-3">
          {/* Roles */}
          <div className="flex flex-col min-h-0 lg:max-h-[46%]">
            <div className="flex items-center justify-between px-1 pb-2 border-b mb-2 shrink-0">
              <span className="text-xs font-semibold text-muted-foreground uppercase tracking-wider">
                Roles del Equipo
              </span>
              <Badge variant="outline" className="text-[10px]">
                {agents.length}
              </Badge>
            </div>
            <div className="flex lg:flex-col gap-1.5 overflow-x-auto lg:overflow-y-auto pb-1 lg:pb-0">
              {agents.map((agent) => {
                const isSelected = agent.id === activeAgent.id;
                const isInvited = invitedAgentIds.includes(agent.id);
                const agentRunning = Object.values(runtimeByThread).some(
                  (st) => st.agentId === agent.id && st.sending
                );
                const agentUnread = Object.values(runtimeByThread).some(
                  (st) => st.agentId === agent.id && st.unread
                );
                return (
                  <div
                    key={agent.id}
                    className={`flex items-center gap-1.5 p-1.5 rounded-lg transition shrink-0 lg:shrink lg:w-full border ${
                      isSelected
                        ? 'bg-primary/5 border-primary/30'
                        : isInvited
                        ? 'bg-muted/40 border-border'
                        : 'border-transparent hover:bg-muted/50'
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => setSelectedAgentId(agent.id)}
                      className="flex items-center gap-2.5 p-0.5 text-left min-w-0 flex-1"
                    >
                      <div className="relative shrink-0">
                        <div
                          className="h-9 w-9 rounded-full flex items-center justify-center text-base"
                          style={{ backgroundColor: agent.avatar_color }}
                        >
                          {agent.avatar_emoji || '🤖'}
                        </div>
                        {agentRunning && (
                          <span
                            className="absolute -bottom-0.5 -right-0.5 h-3 w-3 rounded-full bg-emerald-500 ring-2 ring-background animate-pulse"
                            title="Generando en segundo plano"
                          />
                        )}
                        {!agentRunning && agentUnread && (
                          <span
                            className="absolute -bottom-0.5 -right-0.5 h-3 w-3 rounded-full bg-sky-500 ring-2 ring-background"
                            title="Respuesta lista en segundo plano"
                          />
                        )}
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1">
                          <span className="font-medium text-xs truncate">{agent.name}</span>
                          {agent.is_moderator && <Crown className="h-3 w-3 text-primary shrink-0" />}
                        </div>
                        <p className="text-[11px] text-muted-foreground truncate">{agent.role_title}</p>
                      </div>
                    </button>
                    {!isSelected && (
                      <Button
                        type="button"
                        size="icon"
                        variant={isInvited ? 'secondary' : 'ghost'}
                        className={`h-7 w-7 rounded-md shrink-0 ${
                          isInvited
                            ? 'bg-primary/10 text-primary hover:bg-destructive/10 hover:text-destructive'
                            : 'text-muted-foreground hover:text-foreground'
                        }`}
                        onClick={(e) => {
                          e.stopPropagation();
                          toggleInviteAgent(agent);
                        }}
                        title={
                          isInvited
                            ? `Quitar a ${agent.name} de este hilo`
                            : `Invitar a ${agent.name} a este hilo grupal`
                        }
                      >
                        {isInvited ? <Check className="h-3.5 w-3.5" /> : <UserPlus className="h-3.5 w-3.5" />}
                      </Button>
                    )}
                  </div>
                );
              })}
              {(() => {
                const activeIds = new Set(activeAgentThreads.map((t) => t.id));
                const otherCollabs = companyCollabThreads.filter((t) => !activeIds.has(t.id));
                if (otherCollabs.length === 0) return null;
                return (
                  <div className="pt-2 mt-2 border-t space-y-1">
                    <div className="px-1 pb-1 text-[10px] font-semibold text-muted-foreground uppercase tracking-wider">
                      Heartbeat y Colaboraciones ({otherCollabs.length})
                    </div>
                    {otherCollabs.map((t) => (
                      <button
                        key={t.id}
                        type="button"
                        onClick={() => openSharedThread(t.agent_id, t.id)}
                        className="w-full flex items-start gap-2 px-2 py-1.5 rounded-xl border border-transparent hover:bg-muted/60 text-left transition"
                      >
                        <MessagesSquare className="h-3.5 w-3.5 mt-0.5 text-muted-foreground shrink-0" />
                        <div className="min-w-0 flex-1">
                          <div className="text-xs font-medium whitespace-normal break-words [overflow-wrap:anywhere] leading-snug">
                            {getHeartbeatDisplayTitle(t.title)}
                          </div>
                          <div className="text-[10px] text-muted-foreground truncate mt-0.5">
                            {(t.invited_agent_ids || []).length > 0
                              ? `${(t.invited_agent_ids || []).length + 1} agentes`
                              : 'Colaboración'}
                          </div>
                        </div>
                      </button>
                    ))}
                  </div>
                );
              })()}
            </div>
          </div>

          {/* Multi-Thread List for Active Agent */}
          <div className="flex flex-col flex-1 min-h-0 border-t pt-2.5">
            <div className="flex items-center justify-between gap-2 px-1 pb-2 shrink-0">
              <span className="text-xs font-semibold text-muted-foreground uppercase tracking-wider flex items-center gap-1.5 truncate">
                <MessagesSquare className="h-3.5 w-3.5 shrink-0 text-primary" />
                Hilos ({activeAgentThreads.length})
              </span>
              <div className="flex items-center gap-1 shrink-0">
                <Button
                  type="button"
                  size="icon"
                  variant="ghost"
                  className="h-6 w-6 rounded-lg"
                  onClick={() => {
                    refreshAgentThreads(activeAgent.id);
                    refreshCompanyCollabThreads();
                    if (activeThreadId) loadThreadMessages(activeAgent.id, activeThreadId, true);
                  }}
                  title="Actualizar hilos y mensajes (incluye coordinaciones de Heartbeat)"
                >
                  <RefreshCw className="h-3 w-3" />
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  className="h-6 px-2 text-[11px] gap-1 rounded-lg shrink-0"
                  disabled={creatingThread}
                  onClick={handleCreateNewThread}
                  title={`Crear un nuevo hilo paralelo con ${activeAgent.name}`}
                >
                  {creatingThread ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <Plus className="h-3 w-3" />
                  )}
                  Nuevo
                </Button>
              </div>
            </div>
            <div className="flex-1 overflow-y-auto space-y-1 pr-0.5">
              {activeAgentThreads.map((t) => {
                const isCurrent = t.id === activeThreadId;
                const rt = runtimeByThread[t.id];
                const isRunning = Boolean(rt?.sending);
                const isUnread = Boolean(rt?.unread);
                const guestCount = (t.invited_agent_ids || []).length;
                return (
                  <div
                    key={t.id}
                    className={`group flex items-start gap-1.5 px-2 py-1.5 rounded-lg border transition ${
                      isCurrent
                        ? 'bg-primary/5 border-primary/30'
                        : 'border-transparent hover:bg-muted/50'
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() =>
                        setActiveThreadByAgent((prev) => ({
                          ...prev,
                          [activeAgent.id]: t.id,
                        }))
                      }
                      className="flex items-start gap-2 min-w-0 flex-1 text-left"
                    >
                      {isRunning ? (
                        <Loader2 className="h-3.5 w-3.5 mt-0.5 animate-spin text-primary shrink-0" />
                      ) : isUnread ? (
                        <span className="h-2.5 w-2.5 mt-1 rounded-full bg-primary shrink-0" />
                      ) : (
                        <MessageSquare className="h-3.5 w-3.5 mt-0.5 text-muted-foreground shrink-0" />
                      )}
                      <div className="min-w-0 flex-1">
                        <div className="text-xs font-medium whitespace-normal break-words [overflow-wrap:anywhere] leading-snug">
                          {getHeartbeatDisplayTitle(t.title)}
                        </div>
                        <div className="flex items-center gap-1.5 text-[10px] text-muted-foreground mt-0.5">
                          {isRunning ? (
                            <span className="text-primary font-medium">En segundo plano…</span>
                          ) : t.title.startsWith('🤝') ? (
                            <span className="inline-flex items-center gap-0.5 text-muted-foreground font-medium">
                              <Handshake className="h-2.5 w-2.5" />
                              {t.title.includes('Heartbeat') ? 'Heartbeat' : 'Entre agentes'}
                            </span>
                          ) : guestCount > 0 ? (
                            <span className="inline-flex items-center gap-0.5 text-muted-foreground">
                              <Users className="h-2.5 w-2.5" /> {guestCount + 1} agentes
                            </span>
                          ) : (
                            <span>1 a 1</span>
                          )}
                        </div>
                      </div>
                    </button>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        handleDeleteThread(t);
                      }}
                      className="opacity-0 group-hover:opacity-100 p-1 rounded-md text-muted-foreground hover:text-destructive transition shrink-0"
                      title="Eliminar hilo"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                );
              })}
              {(() => {
                const activeIds = new Set(activeAgentThreads.map((t) => t.id));
                const otherCollabs = companyCollabThreads.filter((t) => !activeIds.has(t.id));
                if (otherCollabs.length === 0) return null;
                return (
                  <div className="pt-2 mt-2 border-t space-y-1">
                    <div className="px-1 pb-1 text-[10px] font-semibold text-muted-foreground uppercase tracking-wider">
                      Heartbeat y Colaboraciones ({otherCollabs.length})
                    </div>
                    {otherCollabs.map((t) => (
                      <button
                        key={t.id}
                        type="button"
                        onClick={() => openSharedThread(t.agent_id, t.id)}
                        className="w-full flex items-start gap-2 px-2 py-1.5 rounded-xl border border-transparent hover:bg-muted/60 text-left transition"
                      >
                        <MessagesSquare className="h-3.5 w-3.5 mt-0.5 text-muted-foreground shrink-0" />
                        <div className="min-w-0 flex-1">
                          <div className="text-xs font-medium whitespace-normal break-words [overflow-wrap:anywhere] leading-snug">
                            {getHeartbeatDisplayTitle(t.title)}
                          </div>
                          <div className="text-[10px] text-muted-foreground truncate mt-0.5">
                            {(t.invited_agent_ids || []).length > 0
                              ? `${(t.invited_agent_ids || []).length + 1} agentes`
                              : 'Colaboración'}
                          </div>
                        </div>
                      </button>
                    ))}
                  </div>
                );
              })()}
            </div>
          </div>
        </Card>

        {/* Right Chat Area */}
        <Card className="kb-panel hover:translate-y-0 lg:col-span-9 flex flex-col min-h-0 overflow-hidden">
          {/* Active Agent / Group Header */}
          <div className="border-b border-border/70 bg-muted/20">
            <div className="flex items-center justify-between gap-3 px-4 py-3">
              <div className="flex items-center gap-3 min-w-0">
                <div className="flex items-center -space-x-2 shrink-0">
                  {participants.slice(0, 4).map((p) => (
                    <div
                      key={p.id}
                      className="h-9 w-9 rounded-full flex items-center justify-center text-base ring-2 ring-card"
                      style={{ backgroundColor: p.avatar_color }}
                      title={`${p.name} — ${p.role_title}`}
                    >
                      {p.avatar_emoji || '🤖'}
                    </div>
                  ))}
                  {participants.length > 4 && (
                    <div className="h-9 w-9 rounded-full flex items-center justify-center text-xs font-medium bg-muted border border-border ring-2 ring-card">
                      +{participants.length - 4}
                    </div>
                  )}
                </div>
                <div className="min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <h2 className="font-semibold text-sm truncate">
                      {isGroupChat
                        ? participants.map((p) => p.name).join(', ')
                        : activeAgent.name}
                    </h2>
                    <Badge variant="outline" className="text-[10px] font-normal">
                      {isGroupChat
                        ? `Equipo de ${participants.length}`
                        : activeAgent.department || 'General'}
                    </Badge>
                  </div>
                  <p className="text-xs text-muted-foreground truncate">
                    {isGroupChat
                      ? participants.map((p) => p.role_title).join(' · ')
                      : activeAgent.role_title}
                  </p>
                </div>
              </div>

              <div className="flex items-center gap-2 shrink-0">
                {onStartVideoCall && activeMeetingId && (
                  <Button
                    type="button"
                    size="sm"
                    className="h-8 text-xs gap-1.5 rounded-lg"
                    variant="outline"
                    onClick={resumeVideoCall}
                    title="Volver a la videollamada activa de este hilo"
                  >
                    <Video className="h-3.5 w-3.5" />
                    <span className="hidden sm:inline">Volver a la llamada</span>
                    <span className="sm:hidden">Llamada</span>
                  </Button>
                )}
                {onStartVideoCall && (
                  <Button
                    type="button"
                    size="sm"
                    className="kb-cta-primary h-8 text-xs gap-1.5 rounded-lg"
                    onClick={openEscalateToVideoCall}
                    title="Transformar este chat en una videollamada de equipo conservando el contexto"
                  >
                    <Video className="h-3.5 w-3.5" />
                    <span className="hidden sm:inline">Videollamada de equipo</span>
                    <span className="sm:hidden">Videollamada</span>
                  </Button>
                )}

                {agents.length > 1 && (
                  <div className="relative" ref={inviteMenuRef}>
                    <Button
                      type="button"
                      size="sm"
                      variant={isGroupChat ? 'default' : 'outline'}
                      className="h-8 text-xs gap-1.5 rounded-xl"
                      onClick={() => setShowInviteMenu((v) => !v)}
                    >
                      <UserPlus className="h-3.5 w-3.5" />
                      <span>{isGroupChat ? `Equipo (${participants.length})` : 'Invitar agente'}</span>
                    </Button>

                    {showInviteMenu && (
                      <div className="absolute right-0 mt-2 w-72 rounded-xl border bg-popover text-popover-foreground shadow-lg z-30 p-2 space-y-2">
                        <div className="flex items-center justify-between px-1.5 pt-0.5">
                          <span className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">
                            Invitar a este chat
                          </span>
                          <div className="flex items-center gap-1">
                            {invitedAgents.length < agents.length - 1 && (
                              <button
                                type="button"
                                onClick={inviteAllAgents}
                                className="text-[11px] text-primary hover:underline"
                              >
                                Todos
                              </button>
                            )}
                            {isGroupChat && (
                              <button
                                type="button"
                                onClick={clearInvitedAgents}
                                className="text-[11px] text-muted-foreground hover:text-destructive ml-1"
                              >
                                Solo 1 a 1
                              </button>
                            )}
                          </div>
                        </div>

                        <div className="max-h-60 overflow-y-auto space-y-1">
                          {agents
                            .filter((a) => a.id !== activeAgent.id)
                            .map((candidate) => {
                              const isInvited = invitedAgentIds.includes(candidate.id);
                              return (
                                <button
                                  key={candidate.id}
                                  type="button"
                                  onClick={() => toggleInviteAgent(candidate)}
                                  className={`w-full flex items-center gap-2.5 p-2 rounded-lg text-left transition border ${
                                    isInvited
                                      ? 'bg-primary/5 border-primary/30'
                                      : 'border-transparent hover:bg-muted/50'
                                  }`}
                                >
                                  <div
                                    className="h-7 w-7 rounded-full flex items-center justify-center text-sm shrink-0"
                                    style={{ backgroundColor: candidate.avatar_color }}
                                  >
                                    {candidate.avatar_emoji || '🤖'}
                                  </div>
                                  <div className="min-w-0 flex-1">
                                    <div className="text-xs font-medium truncate">{candidate.name}</div>
                                    <div className="text-[10px] text-muted-foreground truncate">
                                      {candidate.role_title}
                                    </div>
                                  </div>
                                  <span
                                    className={`text-[10px] font-medium px-1.5 py-0.5 rounded-md ${
                                      isInvited
                                        ? 'bg-primary/10 text-primary'
                                        : 'bg-muted text-muted-foreground'
                                    }`}
                                  >
                                    {isInvited ? 'En chat' : '+ Invitar'}
                                  </span>
                                </button>
                              );
                            })}
                        </div>
                      </div>
                    )}
                  </div>
                )}

                <div className="hidden md:flex items-center gap-1.5 text-[11px] text-muted-foreground">
                  {isGroupChat ? (
                    <>
                      <Users className="h-3.5 w-3.5 text-emerald-500" />
                      <span>Grupal</span>
                    </>
                  ) : (
                    <>
                      <MessageSquare className="h-3.5 w-3.5 text-emerald-500" />
                      <span>1 a 1</span>
                    </>
                  )}
                </div>
              </div>
            </div>

            {isGroupChat && (
              <div className="flex flex-wrap items-center gap-1.5 px-4 pb-2.5 pt-0.5">
                {participants.map((p) => {
                  const isHost = p.id === activeAgent.id;
                  return (
                    <span
                      key={p.id}
                      className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] ${
                        isHost
                          ? 'bg-primary/5 border-primary/30 text-foreground'
                          : 'bg-muted/30 border-border text-foreground'
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() =>
                          setInputText((prev) =>
                            prev.trim() ? `${prev.trim()} @${p.name} ` : `@${p.name} `
                          )
                        }
                        className="inline-flex items-center gap-1 hover:underline"
                        title={`Mencionar solo a ${p.name}`}
                      >
                        <span>{p.avatar_emoji || '🤖'}</span>
                        <span className="font-medium">{p.name}</span>
                      </button>
                      {!isHost && (
                        <button
                          type="button"
                          onClick={() => toggleInviteAgent(p)}
                          className="ml-0.5 text-muted-foreground hover:text-destructive"
                          title={`Quitar a ${p.name} del chat`}
                        >
                          <X className="h-3 w-3" />
                        </button>
                      )}
                    </span>
                  );
                })}
                <span className="text-[10px] text-muted-foreground ml-1">
                  Clic en un nombre para mencionar con @ · Sin @ responde todo el equipo
                </span>
              </div>
            )}
          </div>

          {/* Messages Stream */}
          <div className="flex-1 overflow-y-auto p-4 space-y-4">
            {loadingHistory ? (
              <div className="flex items-center justify-center h-full text-xs text-muted-foreground gap-2">
                <Loader2 className="h-4 w-4 animate-spin" />
                Cargando conversación con {activeAgent.name}...
              </div>
            ) : messages.length === 0 ? (
              <div className="flex flex-col items-center justify-center h-full text-center max-w-md mx-auto space-y-4 py-6">
                <div
                  className="h-16 w-16 rounded-full flex items-center justify-center text-3xl"
                  style={{ backgroundColor: activeAgent.avatar_color }}
                >
                  {activeAgent.avatar_emoji || '🤖'}
                </div>
                <div>
                  <h3 className="font-semibold text-base">
                    Chatea 1 a 1 con {activeAgent.name}
                  </h3>
                  <p className="text-xs text-muted-foreground mt-1">
                    {activeAgent.role_title} en <strong>{company.name}</strong>. Esta conversación es privada y mantiene su propio historial.
                  </p>
                </div>
                <div className="w-full space-y-2 pt-2">
                  <div className="text-[11px] text-muted-foreground flex items-center justify-center gap-1">
                    <Sparkles className="h-3 w-3" /> Sugerencias rápidas
                  </div>
                  <div className="flex flex-col gap-1.5">
                    {QUICK_PROMPTS.map((prompt, idx) => (
                      <button
                        key={idx}
                        type="button"
                        onClick={() => handleSend(prompt)}
                        className="text-left text-xs rounded-lg border border-border/70 bg-transparent hover:bg-muted/40 px-3 py-2 transition"
                      >
                        {prompt}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            ) : (
              <>
                {messages.map((msg) => {
                  const isUser = msg.role === 'user';
                  const isSpeaking = speakingMsgId === msg.id;
                  const speaker = isUser ? activeAgent : getMessageSpeaker(msg);
                  const msgArtifact = isUser ? null : getMsgArtifact(msg);
                  const displayContent = isUser ? msg.content : getMsgDisplayContent(msg);
                  return (
                    <div
                      key={msg.id}
                      className={`flex gap-3 ${isUser ? 'justify-end' : 'justify-start'}`}
                    >
                      {!isUser && (
                        <div
                          className="h-8 w-8 rounded-full flex items-center justify-center text-sm shrink-0 mt-0.5"
                          style={{ backgroundColor: speaker.avatar_color }}
                        >
                          {speaker.avatar_emoji || '🤖'}
                        </div>
                      )}
                      <div
                        className={`kb-enter max-w-[82%] px-3.5 py-2.5 text-sm space-y-1.5 ${
                          isUser ? 'kb-bubble-user' : 'kb-bubble-agent'
                        }`}
                      >
                        {!isUser && (
                          <div className="flex items-center justify-between gap-3 text-[11px] text-muted-foreground">
                            <span className="font-semibold text-foreground">{speaker.name}</span>
                            <span>{speaker.role_title}</span>
                          </div>
                        )}

                        {isUser ? (
                          (() => {
                            const parsedUser = parseMessageAttachments(msg.content, msg.attachments);
                            return (
                              <div className="space-y-2">
                                {parsedUser.attachments.length > 0 && (
                                  <MessageAttachments attachments={parsedUser.attachments} />
                                )}
                                {parsedUser.cleanContent && (
                                  <p className="whitespace-pre-wrap leading-relaxed text-xs sm:text-sm">
                                    {parsedUser.cleanContent}
                                  </p>
                                )}
                              </div>
                            );
                          })()
                        ) : (
                          <>
                            {Array.isArray(msg.sources) && msg.sources.length > 0 || /\[\d+(?:\s*,\s*\d+)*\]/.test(displayContent || '') ? (
                              <KogniBoardCitedContent
                                content={displayContent}
                                sources={msg.sources}
                              />
                            ) : (
                              <AgentMessageContent content={displayContent} />
                            )}
                            {msgArtifact && (
                              <Button
                                size="sm"
                                variant="link"
                                className="h-auto p-0 text-[11px] text-primary"
                                onClick={() => setSelectedArtifactMsgId(msg.id)}
                              >
                                Ver artefacto adjunto →
                              </Button>
                            )}
                            <ToolCallChips
                              tools={msg.tool_calls || []}
                              onOpen={setToolDialog}
                            />
                          </>
                        )}

                        <div
                          className={`flex items-center gap-1 pt-0.5 ${
                            isUser ? 'justify-end text-muted-foreground' : 'justify-between text-muted-foreground'
                          }`}
                        >
                          <span className="text-[10px] flex items-center gap-1">
                            {msg.channel === 'call' && (
                              <span title="Dicho en videollamada" className="px-1 rounded bg-muted text-muted-foreground">
                                🎙️ videollamada
                              </span>
                            )}
                            {new Date(msg.created_at).toLocaleTimeString([], {
                              hour: '2-digit',
                              minute: '2-digit',
                            })}
                          </span>
                          {!isUser && (
                            <div className="flex items-center gap-0.5">
                              <Button
                                size="icon"
                                variant="ghost"
                                className="h-6 w-6"
                                onClick={() => handleSpeak(msg)}
                                title={isSpeaking ? 'Detener audio' : 'Escuchar con su voz'}
                              >
                                {isSpeaking ? (
                                  <Square className="h-3 w-3 text-primary" />
                                ) : (
                                  <Volume2 className="h-3 w-3" />
                                )}
                              </Button>
                              <Button
                                size="icon"
                                variant="ghost"
                                className="h-6 w-6"
                                onClick={() => handleCopy(msg)}
                                title="Copiar respuesta"
                              >
                                {copiedId === msg.id ? (
                                  <Check className="h-3 w-3 text-emerald-500" />
                                ) : (
                                  <Copy className="h-3 w-3" />
                                )}
                              </Button>
                              {savedMsgMap[msg.id] ? (
                                <a
                                  href={
                                    savedMsgMap[msg.id].document_id
                                      ? `/documents?open=${encodeURIComponent(savedMsgMap[msg.id].document_id!)}`
                                      : '/documents'
                                  }
                                  target="_blank"
                                  rel="noreferrer"
                                  className="inline-flex items-center gap-1 px-1.5 text-[10px] font-medium text-emerald-500 hover:underline"
                                  title={`Guardado en ${savedMsgMap[msg.id].folder_path}`}
                                >
                                  <Check className="h-3 w-3" /> OnlyOffice
                                  <ExternalLink className="h-2.5 w-2.5" />
                                </a>
                              ) : (
                                <Button
                                  size="sm"
                                  variant="ghost"
                                  className="h-6 px-1.5 text-[10px] gap-1"
                                  disabled={savingMsgId === msg.id}
                                  onClick={() => handleSaveToCloud(msg)}
                                  title="Guardar propuesta como documento OnlyOffice en la nube"
                                >
                                  {savingMsgId === msg.id ? (
                                    <Loader2 className="h-3 w-3 animate-spin" />
                                  ) : (
                                    <CloudUpload className="h-3 w-3" />
                                  )}
                                  OnlyOffice
                                </Button>
                              )}
                            </div>
                          )}
                        </div>
                      </div>
                    </div>
                  );
                })}

                {activeRuntime.activeConsult && (
                  <div className="rounded-lg border border-primary/25 bg-primary/5 px-3.5 py-2.5 text-xs space-y-1">
                    <div className="flex items-center gap-2 font-medium text-primary">
                      <Loader2 className="h-3.5 w-3.5 animate-spin shrink-0" />
                      <span>
                        🤝 {activeRuntime.activeConsult.from_agent_name} está coordinando por chat 1 a 1 con{' '}
                        {activeRuntime.activeConsult.to_agent_emoji || '🤖'}{' '}
                        {activeRuntime.activeConsult.to_agent_name}
                        {activeRuntime.activeConsult.to_agent_role
                          ? ` (${activeRuntime.activeConsult.to_agent_role})`
                          : ''}
                        ...
                      </span>
                    </div>
                    {activeRuntime.activeConsult.message && (
                      <p className="text-[11px] text-muted-foreground line-clamp-2 pl-5">
                        “{activeRuntime.activeConsult.message}”
                      </p>
                    )}
                  </div>
                )}

                {activeRuntime.recentConsultations.length > 0 && (
                  <div className="space-y-1.5">
                    {activeRuntime.recentConsultations.map((c, idx) => (
                      <div
                        key={`${c.thread_id}-${idx}`}
                        className="rounded-lg border border-border bg-muted/20 px-3 py-2 text-xs flex items-center justify-between gap-2"
                      >
                        <div className="min-w-0 flex-1 space-y-0.5">
                          <div className="flex items-center gap-1.5 font-medium text-muted-foreground">
                            <Handshake className="h-3.5 w-3.5 shrink-0" />
                            <span className="truncate">
                              {c.from_agent_name} ↔ {c.to_agent_emoji || '🤖'} {c.to_agent_name} ({c.to_agent_role})
                            </span>
                          </div>
                          <p className="text-[11px] text-muted-foreground line-clamp-2">
                            {c.reply}
                          </p>
                        </div>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          className="h-7 px-2 text-[10px] shrink-0 rounded-lg"
                          onClick={() => openSharedThread(c.from_agent_id, c.thread_id)}
                        >
                          Ver hilo 1 a 1
                        </Button>
                      </div>
                    ))}
                  </div>
                )}

                {sending && (activeRuntime.streamingAgentId || streamingText || activeTools.length > 0) && (
                  <div className="flex gap-3 justify-start">
                    <div
                      className="h-8 w-8 rounded-full flex items-center justify-center text-sm shrink-0 mt-0.5"
                      style={{ backgroundColor: streamingAgent.avatar_color }}
                    >
                      {streamingAgent.avatar_emoji || '🤖'}
                    </div>
                    {streamingText || activeTools.length > 0 ? (
                      <div className="max-w-[82%] rounded-lg rounded-tl-sm bg-muted/40 border border-border/70 px-3.5 py-2.5 text-sm space-y-2">
                        <div className="flex items-center justify-between gap-3 text-[11px] text-muted-foreground">
                          <span className="font-semibold text-foreground">
                            {streamingAgent.name}
                            {isGroupChat && (
                              <span className="font-normal text-muted-foreground ml-1.5">
                                ({streamingAgent.role_title})
                              </span>
                            )}
                          </span>
                          <span className="flex items-center gap-1 text-primary">
                            <span className="h-1.5 w-1.5 rounded-full bg-primary animate-pulse" />
                            En vivo
                          </span>
                        </div>
                        {activeTools.length > 0 && (
                          <ToolCallChips tools={activeTools} onOpen={setToolDialog} />
                        )}
                        {streamingText ? (
                          <AgentMessageContent content={extractChatArtifact(streamingText).content} isStreaming />
                        ) : (
                          <div className="text-xs text-muted-foreground flex items-center gap-1.5">
                            <Loader2 className="h-3 w-3 animate-spin" />
                            <span>Consultando herramientas de KognitoAI...</span>
                          </div>
                        )}
                      </div>
                    ) : (
                      <div className="rounded-lg rounded-tl-sm bg-muted/40 border border-border/70 px-3.5 py-2.5 text-xs text-muted-foreground flex items-center gap-2">
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        <span>
                          {isReasoning
                            ? `${streamingAgent.name} está analizando...`
                            : `${streamingAgent.name} está escribiendo...`}
                        </span>
                      </div>
                    )}
                  </div>
                )}

                {activeRuntime.turnQueue.length > 0 && (
                  <div className="rounded-lg border border-primary/25 bg-primary/5 px-3 py-1.5 text-xs flex flex-wrap items-center gap-1.5">
                    <span className="font-medium text-primary shrink-0">Cola de turnos:</span>
                    {activeRuntime.turnQueue.map((item, idx) => (
                      <span
                        key={`${item.agent_id}-${idx}`}
                        className="inline-flex items-center gap-1 rounded-full border border-border/70 bg-background/80 px-2 py-0.5 text-[11px] text-foreground"
                      >
                        <span className="text-muted-foreground font-mono">{idx + 1}.</span>
                        <span>{item.avatar_emoji || '🤖'}</span>
                        <span className="font-medium">{item.agent_name}</span>
                      </span>
                    ))}
                  </div>
                )}

                <div ref={messagesEndRef} />
              </>
            )}
          </div>

          {/* Input Composer */}
          <div className="border-t border-border/70 p-3 space-y-2">
            {visionWarning && (
              <div className="flex items-start justify-between gap-2 rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-500">
                <div className="flex items-start gap-2">
                  <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
                  <span>{visionWarning}</span>
                </div>
                <button
                  type="button"
                  onClick={() => setVisionWarning(null)}
                  className="text-amber-500/80 hover:text-amber-500"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            )}

            {(attachments.length > 0 || selectedContext.length > 0) && (
              <div className="space-y-1.5">
                <ComposerAttachmentsBar
                  attachments={attachments}
                  onRemove={(id) =>
                    setAttachments((prev) => prev.filter((a) => a.id !== id))
                  }
                />
                {selectedContext.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5">
                    {selectedContext.map((ctx) => (
                      <div
                        key={`${ctx.doc_source}-${ctx.id}`}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-primary/30 bg-primary/10 px-2 py-1 text-[11px] text-primary"
                      >
                        <FileText className="h-3 w-3 shrink-0" />
                        <span className="max-w-[160px] truncate">{ctx.name || ctx.title}</span>
                        <button
                          type="button"
                          onClick={() =>
                            setSelectedContext((prev) => prev.filter((c) => c.id !== ctx.id))
                          }
                          className="hover:opacity-70"
                        >
                          <X className="h-3 w-3" />
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept="image/*,.pdf,.docx,.doc,.xlsx,.xls,.pptx,.txt,.md,.csv,.json"
              className="hidden"
              onChange={handleFileAttach}
            />

            <div className="relative flex items-end gap-1.5">
              <SkillSlashMenu
                isOpen={skillSlash.isOpen}
                skills={skillSlash.filteredSkills}
                selectedIndex={skillSlash.selectedIndex}
                isLoading={skillSlash.isLoading}
                onSelect={skillSlash.selectSkill}
                onHover={skillSlash.setSelectedIndex}
                onRefresh={skillSlash.refreshSkills}
              />
              <ContextSelectorButton
                currentContext={selectedContext}
                onContextSelected={setSelectedContext}
                workspaceId={company.workspace_id || undefined}
              />
              <Button
                size="icon"
                variant="outline"
                className="h-[42px] w-[42px] shrink-0"
                disabled={sending || uploadingFile}
                onClick={() => fileInputRef.current?.click()}
                title="Adjuntar documento o imagen"
              >
                {uploadingFile ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Paperclip className="h-4 w-4" />
                )}
              </Button>
              <Textarea
                ref={chatTextareaRef}
                rows={1}
                value={inputText}
                onChange={skillSlash.handleInputChange}
                onKeyDown={(e) => {
                  if (skillSlash.handleKeyDown(e)) return;
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    handleSend();
                  }
                }}
                placeholder={
                  isRecording
                    ? 'Escuchando... pulsa el micrófono para transcribir al cuadro de texto'
                    : isTranscribing
                    ? 'Transcribiendo tu voz...'
                    : isGroupChat
                    ? `Escribe al equipo (${participants.map((p) => p.name).join(', ')}) o usa @Nombre...`
                    : `Escribe o dicta a ${activeAgent.name} (${activeAgent.role_title})...`
                }
                className="min-h-[42px] max-h-32 resize-none text-sm"
                disabled={sending}
              />
              <Button
                size="icon"
                variant={isRecording ? 'destructive' : 'outline'}
                className={`h-[42px] w-[42px] shrink-0 ${isRecording ? 'animate-pulse' : ''}`}
                disabled={sending || isTranscribing}
                onClick={toggleDictation}
                title={isRecording ? 'Detener grabación y transcribir' : 'Dictar por micrófono al cuadro de texto'}
              >
                {isTranscribing ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : isRecording ? (
                  <MicOff className="h-4 w-4" />
                ) : (
                  <Mic className="h-4 w-4" />
                )}
              </Button>
              {sending ? (
                <Button
                  size="icon"
                  variant="destructive"
                  className="h-[42px] w-[42px] shrink-0"
                  onClick={() => abortThreadStream(activeThreadId)}
                  title="Detener generación de este hilo"
                >
                  <Square className="h-4 w-4" />
                </Button>
              ) : (
                <Button
                  size="icon"
                  className="h-[42px] w-[42px] shrink-0"
                  disabled={!inputText.trim() && attachments.length === 0 && selectedContext.length === 0}
                  onClick={() => handleSend()}
                >
                  <Send className="h-4 w-4" />
                </Button>
              )}
            </div>
            <p className="text-[10px] text-muted-foreground mt-1.5 px-1">
              Enter para enviar · Shift+Enter para salto de línea
            </p>
          </div>
        </Card>
      </div>

      {/* Modal: Acta generada desde Chat 1 a 1 */}
      <Dialog
        open={Boolean(generatedActaModal)}
        onOpenChange={(v) => {
          if (!v) setGeneratedActaModal(null);
        }}
      >
        <DialogContent className="max-w-2xl max-h-[85vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2 text-base">
              <FileText className="h-4 w-4 text-primary shrink-0" />
              <span>{generatedActaModal?.title || 'Acta generada'}</span>
            </DialogTitle>
          </DialogHeader>
          <div className="space-y-4">
            <div className="prose prose-sm dark:prose-invert max-w-none text-xs sm:text-sm leading-relaxed bg-muted/40 p-4 rounded-xl border">
              <ReactMarkdown remarkPlugins={[remarkGfm]}>
                {generatedActaModal?.summary_markdown || ''}
              </ReactMarkdown>
            </div>
            {generatedActaModal && generatedActaModal.created_tasks.length > 0 && (
              <div className="space-y-1.5">
                <h4 className="text-xs font-semibold">Tareas creadas en KognitoAI:</h4>
                {generatedActaModal.created_tasks.map((t: any) => (
                  <div
                    key={t.id}
                    className="text-xs flex items-center gap-2 bg-emerald-500/10 text-emerald-500 px-3 py-1.5 rounded-lg"
                  >
                    <Check className="h-3.5 w-3.5 shrink-0" />
                    <span>{t.description}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </DialogContent>
      </Dialog>

      {/* Modal: Salida de una herramienta usada por el agente */}
      <Dialog
        open={Boolean(toolDialog)}
        onOpenChange={(v) => {
          if (!v) setToolDialog(null);
        }}
      >
        <DialogContent className="max-w-2xl max-h-[80vh] flex flex-col">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2 text-base">
              <Wrench className="h-4 w-4 text-primary shrink-0" />
              <span>{toolDialog?.name || 'Herramienta'}</span>
            </DialogTitle>
            <DialogDescription className="text-xs">
              Salida de la herramienta ejecutada por el agente en este mensaje
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 overflow-y-auto pr-1">
            <div className="flex items-center gap-2 text-xs">
              <span className="font-medium text-muted-foreground">Estado:</span>
              <span
                className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-medium ${
                  toolDialog?.status === 'running'
                    ? 'bg-amber-500/10 text-amber-500 border-amber-500/30'
                    : toolDialog?.status === 'error'
                    ? 'bg-destructive/10 text-destructive border-destructive/30'
                    : 'bg-emerald-500/10 text-emerald-500 border-emerald-500/30'
                }`}
              >
                {toolDialog?.status === 'running' && (
                  <Loader2 className="h-2.5 w-2.5 animate-spin" />
                )}
                {TOOL_STATUS_LABEL[toolDialog?.status || ''] || toolDialog?.status || '—'}
              </span>
            </div>
            {toolDialog?.output?.trim() ? (
              <pre className="whitespace-pre-wrap break-words rounded-xl border bg-muted/40 p-3.5 text-[11px] leading-relaxed font-mono max-h-[55vh] overflow-y-auto">
                {toolDialog.output}
              </pre>
            ) : (
              <p className="text-xs text-muted-foreground rounded-xl border bg-muted/30 p-3.5">
                {toolDialog?.status === 'running'
                  ? 'La herramienta sigue en ejecución…'
                  : 'Sin salida registrada para esta herramienta.'}
              </p>
            )}
          </div>
        </DialogContent>
      </Dialog>

      {/* Modal: Transformar chat 1 a 1 en videollamada de equipo */}
      <Dialog open={showEscalateModal} onOpenChange={setShowEscalateModal}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <Video className="h-5 w-5 text-emerald-500" />
              Transformar chat en Videollamada de Equipo
            </DialogTitle>
            <DialogDescription className="text-xs">
              Convoca al equipo en la sala de videollamada llevando la conversación actual como contexto.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-4 py-2">
            <div>
              <label className="text-xs font-medium block mb-1.5">Participantes de la videollamada</label>
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => setEscalateScope('all')}
                  className={`text-left rounded-xl border p-2.5 transition ${
                    escalateScope === 'all'
                      ? 'border-primary bg-primary/10 shadow-sm'
                      : 'border-border/60 hover:bg-muted/50'
                  }`}
                >
                  <div className="flex items-center gap-1.5 text-xs font-semibold">
                    <Users className="h-3.5 w-3.5 text-primary shrink-0" />
                    Todo el equipo
                  </div>
                  <p className="text-[11px] text-muted-foreground mt-0.5">
                    Todos los roles activos ({agents.filter((a) => a.is_active).length})
                  </p>
                </button>
                <button
                  type="button"
                  onClick={() => setEscalateScope('selected')}
                  className={`text-left rounded-xl border p-2.5 transition ${
                    escalateScope === 'selected'
                      ? 'border-primary bg-primary/10 shadow-sm'
                      : 'border-border/60 hover:bg-muted/50'
                  }`}
                >
                  <div className="flex items-center gap-1.5 text-xs font-semibold">
                    <Sparkles className="h-3.5 w-3.5 text-primary shrink-0" />
                    Elegir agentes
                  </div>
                  <p className="text-[11px] text-muted-foreground mt-0.5">
                    Seleccionar roles específicos
                  </p>
                </button>
              </div>
            </div>

            {escalateScope === 'selected' && (
              <div className="space-y-2 rounded-xl border border-border/60 bg-muted/20 p-2.5">
                <div className="flex items-center justify-between px-1">
                  <span className="text-[11px] font-medium text-muted-foreground">
                    Selecciona los agentes ({escalateAgentIds.length} seleccionados)
                  </span>
                  <div className="flex items-center gap-2 text-[11px]">
                    <button
                      type="button"
                      className="text-primary hover:underline"
                      onClick={() =>
                        setEscalateAgentIds(agents.filter((a) => a.is_active).map((a) => a.id))
                      }
                    >
                      Todos
                    </button>
                    <button
                      type="button"
                      className="text-muted-foreground hover:text-foreground"
                      onClick={() =>
                        setEscalateAgentIds(participants.filter((p) => p.is_active).map((p) => p.id))
                      }
                    >
                      Solo este chat
                    </button>
                  </div>
                </div>
                <div className="max-h-40 overflow-y-auto space-y-1 pr-0.5">
                  {agents
                    .filter((a) => a.is_active)
                    .map((agent) => {
                      const checked = escalateAgentIds.includes(agent.id);
                      return (
                        <button
                          key={agent.id}
                          type="button"
                          onClick={() =>
                            setEscalateAgentIds((prev) =>
                              prev.includes(agent.id)
                                ? prev.filter((id) => id !== agent.id)
                                : [...prev, agent.id]
                            )
                          }
                          className={`w-full flex items-center gap-2.5 p-2 rounded-lg text-left transition border ${
                            checked
                              ? 'bg-primary/5 border-primary/30'
                              : 'border-transparent hover:bg-muted/50'
                          }`}
                        >
                          <div
                            className="h-7 w-7 rounded-full flex items-center justify-center text-sm shrink-0"
                            style={{ backgroundColor: agent.avatar_color }}
                          >
                            {agent.avatar_emoji || '🤖'}
                          </div>
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-1 text-xs font-medium truncate">
                              <span>{agent.name}</span>
                              {agent.is_moderator && (
                                <Crown className="h-3 w-3 text-primary shrink-0" />
                              )}
                            </div>
                            <p className="text-[10px] text-muted-foreground truncate">
                              {agent.role_title}
                            </p>
                          </div>
                          <span
                            className={`text-[10px] font-medium px-2 py-0.5 rounded-md ${
                              checked
                                ? 'bg-primary/10 text-primary'
                                : 'bg-muted text-muted-foreground'
                            }`}
                          >
                            {checked ? 'Convocado' : '+ Sumar'}
                          </span>
                        </button>
                      );
                    })}
                </div>
              </div>
            )}

            <div>
              <label className="text-xs font-medium block mb-1">Título de la videollamada</label>
              <Input
                value={escalateTitle}
                onChange={(e) => setEscalateTitle(e.target.value)}
                placeholder="Ej. Revisión de estrategia con el equipo"
              />
            </div>

            <div>
              <label className="text-xs font-medium block mb-1">Agenda / Objetivo adicional (opcional)</label>
              <Textarea
                rows={2}
                value={escalateAgenda}
                onChange={(e) => setEscalateAgenda(e.target.value)}
                placeholder="Ej. Alinear prioridades con el resto del equipo sobre lo que veníamos revisando..."
              />
            </div>

            {messages.length > 0 && (
              <label className="flex items-start gap-2.5 rounded-xl border border-border/60 bg-muted/30 px-3 py-2.5 cursor-pointer">
                <input
                  type="checkbox"
                  checked={escalateIncludeHistory}
                  onChange={(e) => setEscalateIncludeHistory(e.target.checked)}
                  className="mt-0.5"
                />
                <div className="text-xs space-y-0.5">
                  <span className="font-medium block">
                    Incluir historial de este chat ({messages.length}{' '}
                    {messages.length === 1 ? 'mensaje' : 'mensajes'})
                  </span>
                  <span className="text-[11px] text-muted-foreground block">
                    Todo el equipo verá la conversación previa en la transcripción y los documentos largos en Artefactos.
                  </span>
                </div>
              </label>
            )}
          </div>

          <DialogFooter>
            <Button
              variant="ghost"
              disabled={escalating}
              onClick={() => setShowEscalateModal(false)}
            >
              Cancelar
            </Button>
            <Button
              onClick={handleConfirmEscalateToVideoCall}
              disabled={
                escalating ||
                !escalateTitle.trim() ||
                (escalateScope === 'selected' && escalateAgentIds.length === 0)
              }
              className="kb-cta-primary gap-1.5"
            >
              {escalating ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Video className="h-4 w-4" />
              )}
              {escalating ? 'Creando sala...' : 'Iniciar Videollamada'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Artifact full viewer dialog (mismo patrón que la videollamada) */}
      <Dialog
        open={Boolean(selectedArtifactMsgId)}
        onOpenChange={(open) => {
          if (!open) setSelectedArtifactMsgId(null);
        }}
      >
        <DialogContent className="max-w-4xl w-[92vw] max-h-[88vh] flex flex-col overflow-hidden">
          {(() => {
            const artifactMsg = messages.find((m) => m.id === selectedArtifactMsgId) || null;
            if (!artifactMsg) return null;
            const artifact = getMsgArtifact(artifactMsg);
            if (!artifact) return null;
            const speaker = getMessageSpeaker(artifactMsg);
            const savedInfo = savedArtifacts[artifactMsg.id];
            const isSaving = savingArtifactId === artifactMsg.id;
            const isCopied = copiedArtifactId === artifactMsg.id;
            return (
              <>
                <DialogHeader className="border-b pb-3 pr-8 shrink-0">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 space-y-1">
                      <DialogTitle className="flex items-center gap-2 text-base sm:text-lg leading-snug">
                        <FileText className="h-4 w-4 text-primary shrink-0" />
                        <span className="break-words">{getArtifactTitle(artifactMsg, artifact)}</span>
                      </DialogTitle>
                      <DialogDescription className="text-xs flex flex-wrap items-center gap-1.5">
                        <span className="font-medium text-foreground/80">{speaker.name}</span>
                        {speaker.role_title && (
                          <>
                            <span>·</span>
                            <span>{speaker.role_title}</span>
                          </>
                        )}
                        {artifactMsg.created_at && (
                          <>
                            <span>·</span>
                            <span>
                              {new Date(artifactMsg.created_at).toLocaleTimeString([], {
                                hour: '2-digit',
                                minute: '2-digit',
                              })}
                            </span>
                          </>
                        )}
                      </DialogDescription>
                    </div>
                    <div className="flex items-center gap-2 shrink-0">
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7 px-2.5 text-xs gap-1.5"
                        onClick={() => handleCopyArtifact(artifactMsg)}
                      >
                        {isCopied ? (
                          <>
                            <Check className="h-3.5 w-3.5 text-emerald-500" />
                            Copiado
                          </>
                        ) : (
                          <>
                            <Copy className="h-3.5 w-3.5" />
                            Copiar
                          </>
                        )}
                      </Button>
                      {savedInfo ? (
                        <a
                          href={
                            savedInfo.document_id
                              ? `/documents?open=${encodeURIComponent(savedInfo.document_id)}`
                              : '/documents'
                          }
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 text-xs font-medium text-emerald-500 hover:underline px-2 py-1 rounded-md border border-emerald-500/30 bg-emerald-500/10"
                          title={`Guardado en ${savedInfo.folder_path}`}
                        >
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          Abrir en OnlyOffice
                          <ExternalLink className="h-3 w-3" />
                        </a>
                      ) : (
                        <Button
                          size="sm"
                          variant="outline"
                          className="h-7 px-2.5 text-xs gap-1.5"
                          disabled={isSaving}
                          onClick={() => handleSaveArtifactToCloud(artifactMsg)}
                        >
                          {isSaving ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <CloudUpload className="h-3.5 w-3.5" />
                          )}
                          Guardar en OnlyOffice
                        </Button>
                      )}
                    </div>
                  </div>
                </DialogHeader>

                <div className="flex-1 overflow-y-auto pr-1">
                  <div className="prose prose-sm dark:prose-invert max-w-none leading-relaxed bg-muted/30 p-5 rounded-xl border overflow-x-auto [&>table]:w-full [&>pre]:p-3 [&>pre]:rounded-lg [&>pre]:bg-background/90 [&>pre]:overflow-x-auto">
                    {/* El artefacto puede ser Markdown o un bloque visual HTML/CSS:
                        se renderiza igual que en las burbujas del chat. */}
                    <AgentMessageContent content={artifact} />
                  </div>
                </div>
              </>
            );
          })()}
        </DialogContent>
      </Dialog>
    </div>
  );
};
