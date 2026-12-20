'use client';

import React, { useEffect, useRef, useState, useCallback } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { KogniBoardCitedContent } from './KogniBoardCitations';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Textarea } from '@/components/ui/textarea';
import { Card } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  Mic,
  MicOff,
  Video,
  VideoOff,
  PhoneOff,
  Send,
  Square,
  Volume2,
  VolumeX,
  FileText,
  Monitor,
  Loader2,
  Sparkles,
  CheckCircle2,
  Radio,
  Camera,
  CloudUpload,
  ExternalLink,
  Paperclip,
  X,
  AlertTriangle,
  ChevronRight,
  Copy,
  Check,
  ListTodo,
  Plus,
  Calendar,
  Wrench,
  UserPlus,
  MessageSquare,
  PanelRightOpen,
  PanelRightClose,
} from 'lucide-react';
import { toast } from 'sonner';
import apiClient from '@/lib/api';
import { ContextSelectorButton } from '@/components/ContextSelectorButton';
import { SelectedContextItem } from '@/types/context';
import {
  BoardroomAgent,
  BoardroomCompany,
  BoardroomMeeting,
  BoardroomTurn,
  TurnQueueItem,
  ChatAttachmentItem,
  CompanyPendingTask,
} from './types';
import { AgentAvatarCard } from './AgentAvatarCard';
import { AgentMessageContent } from './HtmlBubbleRenderer';
import { SkillSlashMenu, useSkillSlashMenu } from './SkillSlashMenu';
import {
  ComposerAttachmentsBar,
  MessageAttachments,
  parseMessageAttachments,
} from './AttachmentPreview';

/** Renderiza contenido markdown (GFM) dentro de una burbuja de chat. */
const ChatMarkdown: React.FC<{ content: string }> = ({ content }) => (
  <div
    className="prose prose-sm dark:prose-invert max-w-none text-xs leading-relaxed break-words
      [&_p]:my-1.5 [&_p]:leading-relaxed
      [&_ul]:my-1.5 [&_ul]:pl-4 [&_ol]:my-1.5 [&_ol]:pl-4 [&_li]:my-0.5
      [&_h1]:my-1.5 [&_h1]:text-sm [&_h2]:my-1.5 [&_h2]:text-sm
      [&_h3]:my-1.5 [&_h3]:text-xs [&_h4]:my-1.5 [&_h4]:text-xs
      [&_blockquote]:my-1.5 [&_blockquote]:pl-3
      [&_pre]:my-1.5 [&_pre]:p-2.5 [&_pre]:rounded-lg [&_pre]:bg-background/80 [&_pre]:overflow-x-auto [&_pre]:text-[11px]
      [&_code]:text-[11px]
      [&_table]:my-1.5 [&_table]:w-full [&_table]:text-[11px]
      [&_th]:px-2 [&_th]:py-1 [&_td]:px-2 [&_td]:py-1
      [&_img]:my-1.5 [&_img]:max-w-full [&_img]:rounded-lg
      [&_a]:text-primary [&_a]:underline [&_a]:underline-offset-2
      [&_p:first-child]:mt-0 [&_p:last-child]:mb-0"
  >
    <ReactMarkdown remarkPlugins={[remarkGfm]}>{content || ''}</ReactMarkdown>
  </div>
);

interface BoardroomCallProps {
  company: BoardroomCompany;
  meeting: BoardroomMeeting;
  mediaOnline: boolean;
  onExit: (endedSummary?: { summary_markdown: string; created_tasks: any[] }) => void;
  /** Cortar audio y volver al chat del mismo hilo SIN terminar la reunión. */
  onContinueChat?: () => void;
}

export const BoardroomCall: React.FC<BoardroomCallProps> = ({
  company,
  meeting,
  mediaOnline,
  onExit,
  onContinueChat,
}) => {
  const [turns, setTurns] = useState<BoardroomTurn[]>(meeting.turns || []);
  const [participantIds, setParticipantIds] = useState<string[]>(meeting.participant_agent_ids || []);
  const [showInviteMenu, setShowInviteMenu] = useState(false);
  const [invitingAgentId, setInvitingAgentId] = useState<string | null>(null);
  const [inputText, setInputText] = useState('');
  const callTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const skillSlash = useSkillSlashMenu({
    value: inputText,
    onChange: setInputText,
    workspaceName: company.name,
    textareaRef: callTextareaRef,
  });
  const [targetAgentId, setTargetAgentId] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [ending, setEnding] = useState(false);

  // Estados por agente para avatares reactivos
  const [thinkingAgentId, setThinkingAgentId] = useState<string | null>(null);
  const [thinkingToolName, setThinkingToolName] = useState<string | null>(null);
  const [activeTools, setActiveTools] = useState<
    { name: string; status: 'running' | 'done' | 'error' }[]
  >([]);
  const [speakingAgentId, setSpeakingAgentId] = useState<string | null>(null);
  const [turnQueue, setTurnQueue] = useState<TurnQueueItem[]>([]);
  const [audioLevel, setAudioLevel] = useState<number>(0);

  // Controles multimedia
  const [webrtcState, setWebrtcState] = useState<'disconnected' | 'connecting' | 'connected'>('disconnected');
  const [isMicOn, setIsMicOn] = useState(true);
  const [isCameraOn, setIsCameraOn] = useState(false);
  const [isScreenOn, setIsScreenOn] = useState(false);
  const [autoSpeakFallback, setAutoSpeakFallback] = useState(true);
  const [isSidebarOpen, setIsSidebarOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<'transcript' | 'artifacts' | 'tasks'>('transcript');
  const [assignedTasks, setAssignedTasks] = useState<CompanyPendingTask[]>([]);
  const [taskAgentId, setTaskAgentId] = useState<string>('');
  const [taskDescription, setTaskDescription] = useState<string>('');
  const [taskDueDate, setTaskDueDate] = useState<string>('');
  const [assigningTask, setAssigningTask] = useState<boolean>(false);
  const [selectedArtifactTurnId, setSelectedArtifactTurnId] = useState<string | null>(null);
  const [copiedArtifactId, setCopiedArtifactId] = useState<string | null>(null);
  const [savingArtifactId, setSavingArtifactId] = useState<string | null>(null);
  const [savedArtifacts, setSavedArtifacts] = useState<Record<string, { document_id?: string; filename: string; folder_path: string }>>({});
  const [attachments, setAttachments] = useState<ChatAttachmentItem[]>([]);
  const [uploadingFile, setUploadingFile] = useState<boolean>(false);
  const [selectedContext, setSelectedContext] = useState<SelectedContextItem[]>([]);
  const [visionWarning, setVisionWarning] = useState<string | null>(null);

  const localVideoRef = useRef<HTMLVideoElement | null>(null);
  const remoteAudioRef = useRef<HTMLAudioElement | null>(null);
  const pcRef = useRef<RTCPeerConnection | null>(null);
  const localStreamRef = useRef<MediaStream | null>(null);
  const screenStreamRef = useRef<MediaStream | null>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const animFrameRef = useRef<number | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const inviteMenuRef = useRef<HTMLDivElement | null>(null);
  const transcriptEndRef = useRef<HTMLDivElement | null>(null);
  // Espejo para el handler WS (registrado una sola vez por meeting): la voz
  // en vivo de los anuncios (`agent_interim`) suena por el fallback del
  // navegador siempre que la voz automática esté activa.
  const autoSpeakRef = useRef(true);
  useEffect(() => {
    autoSpeakRef.current = autoSpeakFallback;
  }, [autoSpeakFallback]);

  const hasSyncedContextRef = useRef(false);
  useEffect(() => {
    if (!hasSyncedContextRef.current) {
      hasSyncedContextRef.current = true;
      if (selectedContext.length === 0) return;
    }
    apiClient
      .put(`/api/kogniboard/meetings/${meeting.id}/context`, {
        selected_context: selectedContext,
      })
      .catch((err) => {
        console.warn('No se pudo sincronizar el contexto seleccionado de la videollamada:', err);
      });
  }, [meeting.id, selectedContext]);
  const speechQueueRef = useRef<Promise<void>>(Promise.resolve());
  const interimSpeechRef = useRef<((msg: any) => Promise<void>) | null>(null);
  const turnAbortRef = useRef<AbortController | null>(null);
  const ttsAbortRef = useRef<AbortController | null>(null);
  const activeAudioRef = useRef<HTMLAudioElement | null>(null);
  const activeAudioResolveRef = useRef<(() => void) | null>(null);
  const stopEpochRef = useRef<number>(0);

  const isAgentsBusy = sending || Boolean(thinkingAgentId) || Boolean(speakingAgentId);

  const handleStopAgents = useCallback(() => {
    stopEpochRef.current += 1;

    if (turnAbortRef.current) {
      turnAbortRef.current.abort();
      turnAbortRef.current = null;
    }
    if (ttsAbortRef.current) {
      ttsAbortRef.current.abort();
      ttsAbortRef.current = null;
    }
    if (activeAudioRef.current) {
      try {
        activeAudioRef.current.pause();
        activeAudioRef.current.currentTime = 0;
        activeAudioRef.current.src = '';
      } catch {
        // ignorar errores al detener audio
      }
      activeAudioRef.current = null;
    }
    if (activeAudioResolveRef.current) {
      const resolveAudio = activeAudioResolveRef.current;
      activeAudioResolveRef.current = null;
      resolveAudio();
    }
    speechQueueRef.current = Promise.resolve();

    setSending(false);
    setThinkingAgentId(null);
    setThinkingToolName(null);
    setTurnQueue([]);
    setActiveTools([]);
    setSpeakingAgentId(null);
    setAudioLevel(0);
  }, []);

  // Sincronizar el vídeo local después de montar/actualizar el recuadro.
  useEffect(() => {
    const video = localVideoRef.current;
    if (!video) return;

    const stream = isScreenOn
      ? screenStreamRef.current
      : isCameraOn
      ? localStreamRef.current
      : null;

    if (!stream) {
      video.srcObject = null;
      return;
    }

    if (video.srcObject !== stream) video.srcObject = stream;
    void video.play().catch((err) => {
      console.warn('No se pudo reproducir el vídeo local:', err);
    });
  }, [isCameraOn, isScreenOn]);

  useEffect(() => {
    setParticipantIds(meeting.participant_agent_ids || []);
  }, [meeting.id, meeting.participant_agent_ids]);

  useEffect(() => {
    if (!showInviteMenu) return;
    const handleClickOutside = (event: MouseEvent) => {
      if (inviteMenuRef.current && !inviteMenuRef.current.contains(event.target as Node)) {
        setShowInviteMenu(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, [showInviteMenu]);

  const allActiveAgents = (company.agents || []).filter((a) => a.is_active);
  const selectedParticipantIds = participantIds;
  const isWorkMeetingSubset =
    selectedParticipantIds.length > 0 && selectedParticipantIds.length < allActiveAgents.length;
  const activeAgents =
    selectedParticipantIds.length > 0
      ? allActiveAgents.filter((a) => selectedParticipantIds.includes(a.id))
      : allActiveAgents;
  const missingAgents = isWorkMeetingSubset
    ? allActiveAgents.filter((a) => !selectedParticipantIds.includes(a.id))
    : [];
  const artifacts = turns.filter((t) => t.artifact_markdown);

  useEffect(() => {
    if (!taskAgentId && activeAgents.length > 0) {
      const nonMod = activeAgents.find((a) => !a.is_moderator) || activeAgents[0];
      setTaskAgentId(nonMod.id);
    }
  }, [activeAgents, taskAgentId]);

  const loadCompanyPendingTasks = useCallback(async () => {
    try {
      const resp = await apiClient.get(`/api/kogniboard/companies/${company.id}/heartbeat`);
      setAssignedTasks(resp.data?.pending_tasks || []);
    } catch {
      // silencioso si falla carga inicial
    }
  }, [company.id]);

  useEffect(() => {
    loadCompanyPendingTasks();
  }, [loadCompanyPendingTasks]);
  const selectedArtifact = selectedArtifactTurnId
    ? artifacts.find((t) => t.id === selectedArtifactTurnId) || null
    : null;

  const getArtifactTitle = (turn: BoardroomTurn): string => {
    const raw = (turn.artifact_markdown || '').trim();
    if (!raw) return `Propuesta de ${turn.speaker_name} - ${meeting.title}`;

    // 1. Si el artefacto contiene HTML, extraer <h1>..<h3> o <title> (ignorando <style>/<script>)
    const withoutStyleScript = raw
      .replace(/<style\b[^>]*>[\s\S]*?<\/style>/gi, '')
      .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, '');
    const htmlHeadingMatch =
      withoutStyleScript.match(/<h[1-3]\b[^>]*>([\s\S]*?)<\/h[1-3]>/i) ||
      withoutStyleScript.match(/<title\b[^>]*>([\s\S]*?)<\/title>/i);
    if (htmlHeadingMatch?.[1]) {
      const cleanedHtmlTitle = htmlHeadingMatch[1]
        .replace(/<[^>]+>/g, ' ')
        .replace(/&nbsp;/gi, ' ')
        .replace(/&amp;/gi, '&')
        .replace(/&lt;/gi, '<')
        .replace(/&gt;/gi, '>')
        .replace(/&quot;/gi, '"')
        .replace(/\s+/g, ' ')
        .trim();
      if (cleanedHtmlTitle) {
        return cleanedHtmlTitle.length > 80
          ? `${cleanedHtmlTitle.slice(0, 77)}...`
          : cleanedHtmlTitle;
      }
    }

    // 2. Markdown heading (# .. ####)
    const lines = withoutStyleScript.split('\n').map((l) => l.trim());
    const firstHeading = lines
      .find((l) => /^#{1,4}\s+/.test(l))
      ?.replace(/^#+\s*/, '')
      .replace(/\*\*/g, '')
      .trim();
    if (firstHeading) return firstHeading;

    // 3. Primera línea de texto legible (sin etiquetas HTML ni fences)
    const firstTextLine = lines
      .find(
        (l) =>
          l.length > 0 &&
          !l.startsWith('```') &&
          !l.startsWith('|') &&
          !l.startsWith('---') &&
          !l.startsWith('<')
      )
      ?.replace(/^[-*>\s]+/, '')
      .replace(/\*\*/g, '')
      .trim();
    if (firstTextLine) {
      return firstTextLine.length > 80 ? `${firstTextLine.slice(0, 77)}...` : firstTextLine;
    }

    return `Propuesta de ${turn.speaker_name} - ${meeting.title}`;
  };

  const handleCopyArtifact = async (turn: BoardroomTurn) => {
    if (!turn.artifact_markdown) return;
    try {
      await navigator.clipboard.writeText(turn.artifact_markdown);
      setCopiedArtifactId(turn.id);
      toast.success('Artefacto copiado al portapapeles');
      setTimeout(() => {
        setCopiedArtifactId((prev) => (prev === turn.id ? null : prev));
      }, 2000);
    } catch {
      toast.error('No se pudo copiar el artefacto');
    }
  };

  useEffect(() => {
    transcriptEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [turns, thinkingAgentId, activeTools]);

  // Analizador WebAudio para animar el avatar activo según amplitud real
  const attachAudioMeter = useCallback((stream: MediaStream) => {
    try {
      const AudioCtx = window.AudioContext || (window as any).webkitAudioContext;
      const ctx = audioCtxRef.current || new AudioCtx();
      audioCtxRef.current = ctx;
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      source.connect(analyser);
      const data = new Uint8Array(analyser.frequencyBinCount);

      const tick = () => {
        analyser.getByteFrequencyData(data);
        let sum = 0;
        for (let i = 0; i < data.length; i++) sum += data[i];
        const avg = sum / data.length / 255;
        setAudioLevel(Math.min(1, avg * 2.4));
        animFrameRef.current = requestAnimationFrame(tick);
      };
      tick();
    } catch (err) {
      console.warn('No se pudo iniciar AudioAnalyser:', err);
    }
  }, []);

  // WebSocket de eventos en vivo de la reunión con reconexión automática
  useEffect(() => {
    let closedByCleanup = false;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let pingTimer: ReturnType<typeof setInterval> | null = null;

    const connectWs = () => {
      if (closedByCleanup) return;
      const apiBase = (apiClient.defaults.baseURL || window.location.origin).replace(/^http/, 'ws');
      const ws = new WebSocket(`${apiBase}/api/kogniboard/ws/${meeting.id}`);
      wsRef.current = ws;

      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === 'agent_thinking') {
            setThinkingAgentId(msg.agent_id);
            setThinkingToolName(null);
            setActiveTools([]);
          } else if (msg.type === 'turn_queue' && Array.isArray(msg.queue)) {
            setTurnQueue(msg.queue);
          } else if (msg.type === 'agent_mention') {
            toast.info(
              `🏷️ ${msg.from_agent_name || 'Un agente'} etiquetó a ${msg.to_agent_name || 'un colega'} en la cola de turnos`
            );
          } else if (msg.type === 'agent_tool_start') {
            setThinkingAgentId(msg.agent_id);
            setThinkingToolName(msg.tool_name || null);
            if (msg.tool_name) {
              setActiveTools((prev) => [
                ...prev,
                { name: String(msg.tool_name), status: 'running' },
              ]);
            }
          } else if (msg.type === 'agent_tool_end') {
            setThinkingToolName(null);
            if (msg.tool_name) {
              setActiveTools((prev) => {
                const revIdx = [...prev]
                  .reverse()
                  .findIndex((t) => t.name === msg.tool_name && t.status === 'running');
                if (revIdx === -1) return prev;
                const realIdx = prev.length - 1 - revIdx;
                const copy = [...prev];
                copy[realIdx] = {
                  ...copy[realIdx],
                  status: msg.error || msg.status === 'error' ? 'error' : 'done',
                };
                return copy;
              });
            }
          } else if (msg.type === 'agent_speaking_start') {
            setThinkingAgentId(null);
            setThinkingToolName(null);
            setActiveTools([]);
            setSpeakingAgentId(msg.agent_id);
          } else if (msg.type === 'agent_speaking_end') {
            setSpeakingAgentId((prev) => (prev === msg.agent_id ? null : prev));
            setAudioLevel(0);
          } else if (msg.type === 'warning' && msg.message) {
            setVisionWarning(msg.message);
            toast.warning(msg.message);
          } else if (msg.type === 'user_transcript_draft' && msg.text) {
            const dictated = String(msg.text).trim();
            if (dictated) {
              setInputText((prev) => (prev.trim() ? `${prev.trim()} ${dictated}` : dictated));
            }
          } else if (msg.type === 'user_turn') {
            setTurns((prev) => {
              const incomingAtts: ChatAttachmentItem[] = Array.isArray(msg.attachments)
                ? msg.attachments
                : [];
              const existingIdx = prev.findIndex((t) => t.id === msg.turn_id);
              if (existingIdx !== -1) {
                if (incomingAtts.length > 0 && !(prev[existingIdx].attachments?.length)) {
                  const copy = [...prev];
                  copy[existingIdx] = { ...copy[existingIdx], attachments: incomingAtts };
                  return copy;
                }
                return prev;
              }
              return [
                ...prev,
                {
                  id: msg.turn_id,
                  meeting_id: meeting.id,
                  speaker_type: 'user',
                  speaker_name: 'Tú',
                  speaker_role: 'Fundador / Director',
                  content: msg.content,
                  attachments: incomingAtts,
                  created_at: new Date().toISOString(),
                },
              ];
            });
          } else if (msg.type === 'task_assigned' && msg.task) {
            const newTask: CompanyPendingTask = msg.task;
            setAssignedTasks((prev) => {
              if (prev.some((t) => t.id === newTask.id)) return prev;
              return [newTask, ...prev];
            });
            toast.success(
              `Tarea asignada a ${newTask.assigned_agent_name || 'Equipo'}: ${
                newTask.clean_description || newTask.description
              }`
            );
          } else if (msg.type === 'participants_updated') {
            setParticipantIds(
              Array.isArray(msg.participant_agent_ids) ? msg.participant_agent_ids : []
            );
            if (msg.system_turn) {
              const sysTurn: BoardroomTurn = msg.system_turn;
              setTurns((prev) => (prev.some((t) => t.id === sysTurn.id) ? prev : [...prev, sysTurn]));
            }
          } else if (msg.type === 'agent_interim' && msg.content) {
            // Anuncio en vivo del agente mientras trabaja ("voy a revisar…"):
            // burbuja inmediata + voz al instante, sin esperar al final del turno.
            const interimId =
              msg.turn_id || `interim-${msg.agent_id}-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
            setThinkingAgentId(msg.agent_id);
            setTurns((prev) => {
              if (prev.some((t) => t.id === interimId)) return prev;
              return [
                ...prev,
                {
                  id: interimId,
                  meeting_id: meeting.id,
                  speaker_type: 'agent',
                  agent_id: msg.agent_id,
                  speaker_name: msg.speaker_name,
                  speaker_role: msg.speaker_role,
                  content: msg.content,
                  voice_id: msg.voice_id,
                  created_at: new Date().toISOString(),
                },
              ];
            });
            // OJO: no suprimir por tener WebRTC conectado. En el flujo real el
            // media worker solo transcribe (su track de salida nunca recibe
            // audio); quien habla es este fallback del navegador, también
            // en modo WebRTC. Suprimirlo aquí dejó los anuncios mudos.
            if (autoSpeakRef.current) {
              void interimSpeechRef.current?.(msg);
            }
          } else if (msg.type === 'agent_reply') {
            setThinkingAgentId(null);
            setThinkingToolName(null);
            setActiveTools([]);
            setTurns((prev) => {
              if (prev.some((t) => t.id === msg.turn_id)) return prev;
              return [
                ...prev,
                {
                  id: msg.turn_id,
                  meeting_id: meeting.id,
                  speaker_type: 'agent',
                  agent_id: msg.agent_id,
                  speaker_name: msg.speaker_name,
                  speaker_role: msg.speaker_role,
                  content: msg.content,
                  artifact_markdown: msg.artifact_markdown,
                  sources: Array.isArray(msg.sources) ? msg.sources : [],
                  voice_id: msg.voice_id,
                  created_at: new Date().toISOString(),
                },
              ];
            });
          }
        } catch {
          // ignorar pong/texto no json
        }
      };

      ws.onclose = () => {
        if (!closedByCleanup) {
          reconnectTimer = setTimeout(connectWs, 2000);
        }
      };
    };

    connectWs();

    pingTimer = setInterval(() => {
      if (wsRef.current?.readyState === WebSocket.OPEN) {
        wsRef.current.send('ping');
      }
    }, 20000);

    return () => {
      closedByCleanup = true;
      if (reconnectTimer) clearTimeout(reconnectTimer);
      if (pingTimer) clearInterval(pingTimer);
      wsRef.current?.close();
    };
  }, [meeting.id]);

  // Conectar WebRTC Full-Duplex con kogniboard-media (Pipecat)
  const connectWebRTC = async () => {
    if (webrtcState === 'connecting' || webrtcState === 'connected') return;
    setWebrtcState('connecting');
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
        video: isCameraOn,
      });
      localStreamRef.current = stream;
      if (localVideoRef.current && isCameraOn && !isScreenOn) {
        localVideoRef.current.srcObject = stream;
      }

      const pc = new RTCPeerConnection({
        iceServers: [{ urls: 'stun:stun.l.google.com:19302' }],
      });
      pcRef.current = pc;

      stream.getTracks().forEach((track) => pc.addTrack(track, stream));

      pc.ontrack = (event) => {
        // aiortc puede enviar el track sin MediaStream explícito; crear uno si event.streams está vacío
        const remoteStream =
          event.streams && event.streams.length > 0
            ? event.streams[0]
            : new MediaStream([event.track]);
        if (remoteAudioRef.current) {
          remoteAudioRef.current.srcObject = remoteStream;
          remoteAudioRef.current.muted = false;
          remoteAudioRef.current.volume = 1.0;
          remoteAudioRef.current.play().catch((err) => {
            console.warn('Autoplay de audio WebRTC bloqueado:', err);
          });
          attachAudioMeter(remoteStream);
        }
      };

      pc.onconnectionstatechange = () => {
        if (pc.connectionState === 'connected') setWebrtcState('connected');
        if (['failed', 'disconnected', 'closed'].includes(pc.connectionState)) {
          setWebrtcState('disconnected');
        }
      };

      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);

      // Esperar breve recolección ICE para SDP completo
      await new Promise<void>((resolve) => {
        if (pc.iceGatheringState === 'complete') return resolve();
        const timeout = setTimeout(resolve, 1500);
        pc.onicegatheringstatechange = () => {
          if (pc.iceGatheringState === 'complete') {
            clearTimeout(timeout);
            resolve();
          }
        };
      });

      const resp = await apiClient.post('/api/kogniboard/webrtc/offer', {
        meeting_id: meeting.id,
        sdp: pc.localDescription?.sdp,
        type: pc.localDescription?.type || 'offer',
      });

      await pc.setRemoteDescription(new RTCSessionDescription(resp.data));
      setWebrtcState('connected');
    } catch (err) {
      console.error('Error conectando WebRTC:', err);
      setWebrtcState('disconnected');
      alert('No se pudo conectar la llamada WebRTC. Verifica que el worker kogniboard-media esté activo en :8015 o usa el modo chat + voz.');
    }
  };

  const disconnectWebRTC = useCallback(() => {
    if (animFrameRef.current) cancelAnimationFrame(animFrameRef.current);
    pcRef.current?.close();
    pcRef.current = null;
    localStreamRef.current?.getTracks().forEach((t) => t.stop());
    localStreamRef.current = null;
    screenStreamRef.current?.getTracks().forEach((t) => t.stop());
    screenStreamRef.current = null;
    setWebrtcState('disconnected');
  }, []);

  useEffect(() => {
    return () => {
      handleStopAgents();
      disconnectWebRTC();
    };
  }, [disconnectWebRTC, handleStopAgents]);

  // Hilo común: refrescar el historial fusionado (chat + llamada) del backend
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const resp = await apiClient.get(`/api/kogniboard/meetings/${meeting.id}`);
        if (!cancelled && Array.isArray(resp.data?.turns)) {
          setTurns(resp.data.turns);
        }
      } catch (err) {
        console.warn('No se pudo refrescar el historial unificado de la reunión', err);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [meeting.id]);

  const toggleMic = () => {
    const next = !isMicOn;
    setIsMicOn(next);
    localStreamRef.current?.getAudioTracks().forEach((t) => (t.enabled = next));
  };

  const toggleCamera = async () => {
    if (isCameraOn) {
      localStreamRef.current?.getVideoTracks().forEach((t) => t.stop());
      setIsCameraOn(false);
    } else {
      try {
        const cam = await navigator.mediaDevices.getUserMedia({ video: true });
        localStreamRef.current = cam;
        setIsCameraOn(true);
      } catch (err) {
        console.error('Error activando cámara:', err);
      }
    }
  };

  const toggleScreen = async () => {
    if (isScreenOn) {
      screenStreamRef.current?.getTracks().forEach((t) => t.stop());
      screenStreamRef.current = null;
      setIsScreenOn(false);
    } else {
      try {
        const scr = await navigator.mediaDevices.getDisplayMedia({ video: true });
        screenStreamRef.current = scr;
        const screenVideoTrack = scr.getVideoTracks()[0];
        if (screenVideoTrack) {
          screenVideoTrack.onended = () => {
            if (screenStreamRef.current !== scr) return;
            screenStreamRef.current = null;
            setIsScreenOn(false);
          };
        }
        setIsScreenOn(true);
      } catch (err) {
        console.error('Error compartiendo pantalla:', err);
      }
    }
  };

  // Capturar frame actual de cámara o pantalla para visión multimodal bajo demanda
  const captureVideoFrame = (): string | undefined => {
    const video = localVideoRef.current;
    if (!video || (!isCameraOn && !isScreenOn) || video.videoWidth === 0) return undefined;
    const canvas = document.createElement('canvas');
    canvas.width = Math.min(video.videoWidth, 960);
    canvas.height = Math.round((canvas.width / video.videoWidth) * video.videoHeight);
    const ctx = canvas.getContext('2d');
    if (!ctx) return undefined;
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL('image/jpeg', 0.75).split(',')[1];
  };

  // Reproducción TTS de respaldo cuando el usuario escribe en el chat sin WebRTC activo
  const playReplyAudioNow = async (
    agentId: string,
    text: string,
    voice: string,
    speed: number,
    ttsEngine?: string,
    elevenlabsVoiceId?: string | null,
    epoch: number = stopEpochRef.current
  ) => {
    if (epoch !== stopEpochRef.current) return;
    setSpeakingAgentId(agentId);
    let animId: number | null = null;
    const ttsController = new AbortController();
    ttsAbortRef.current = ttsController;
    try {
      const resp = await apiClient.post(
        '/api/kogniboard/tts/preview',
        { text, voice, speed, tts_engine: ttsEngine || 'auto', elevenlabs_voice_id: elevenlabsVoiceId || null },
        { responseType: 'blob', signal: ttsController.signal }
      );
      if (epoch !== stopEpochRef.current || ttsController.signal.aborted) return;
      // X-TTS-Engine = motor real usado; si se esperaba ElevenLabs y el
      // backend cayó a Kokoro (cuota/cooldown/error), hacerlo visible.
      if (
        resp.headers?.['x-tts-engine'] === 'kokoro' &&
        (ttsEngine === 'elevenlabs' || elevenlabsVoiceId)
      ) {
        toast.warning(
          'ElevenLabs no respondió: se usó Kokoro como respaldo (cuota, enfriamiento o error). Revisa «API ElevenLabs» en el panel principal.'
        );
      }
      const url = URL.createObjectURL(resp.data);
      const audio = new Audio(url);
      activeAudioRef.current = audio;
      // Simular pulso suave si el navegador bloquea MediaElementSource por CORS
      const pulse = () => {
        setAudioLevel(0.35 + Math.random() * 0.45);
        animId = requestAnimationFrame(pulse);
      };
      audio.onplay = () => pulse();
      await new Promise<void>((resolve) => {
        const finish = () => {
          if (activeAudioResolveRef.current === finish) {
            activeAudioResolveRef.current = null;
          }
          if (activeAudioRef.current === audio) {
            activeAudioRef.current = null;
          }
          resolve();
        };
        activeAudioResolveRef.current = finish;
        audio.onended = finish;
        audio.onerror = finish;
        audio.play().catch(finish);
      });
      URL.revokeObjectURL(url);
    } catch (err: any) {
      if (
        err?.name === 'AbortError' ||
        err?.name === 'CanceledError' ||
        err?.code === 'ERR_CANCELED' ||
        epoch !== stopEpochRef.current
      ) {
        return;
      }
      console.warn('TTS fallback error:', err);
      toast.error('No se pudo reproducir la voz del agente (TTS). Revisa Kokoro/ElevenLabs en el backend.');
    } finally {
      if (ttsAbortRef.current === ttsController) {
        ttsAbortRef.current = null;
      }
      if (animId) cancelAnimationFrame(animId);
      setAudioLevel(0);
      setSpeakingAgentId((prev) => (prev === agentId ? null : prev));
    }
  };

  // Cola secuencial de voz: los anuncios en vivo (`agent_interim`, vía WS)
  // y las respuestas finales comparten la misma cola para que nunca se pisen
  // entre sí, aunque el anuncio llegue mientras el turno HTTP sigue en curso.
  const playReplyAudio = (
    agentId: string,
    text: string,
    voice: string,
    speed: number,
    ttsEngine?: string,
    elevenlabsVoiceId?: string | null
  ): Promise<void> => {
    const epoch = stopEpochRef.current;
    const run = () => playReplyAudioNow(agentId, text, voice, speed, ttsEngine, elevenlabsVoiceId, epoch);
    const p = speechQueueRef.current.then(run, run);
    speechQueueRef.current = p.catch(() => undefined);
    return p;
  };

  interimSpeechRef.current = async (msg: any) => {
    await playReplyAudio(
      msg.agent_id,
      msg.content,
      msg.voice_id || 'ef_dora',
      msg.voice_speed || 1.0,
      msg.tts_engine,
      msg.elevenlabs_voice_id
    );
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
      console.error('Error adjuntando archivo en reunión:', err);
      toast.error(err?.response?.data?.detail || 'No se pudo procesar el archivo adjunto.');
    } finally {
      setUploadingFile(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const handleSendText = async (withVision = false) => {
    const rawText = inputText.trim();
    const text =
      rawText ||
      (attachments.length > 0
        ? 'Analicen los archivos adjuntos.'
        : selectedContext.length > 0
        ? 'Analicen el contexto seleccionado.'
        : '');
    if (!text || sending) return;

    const currentAttachments = [...attachments];
    const currentContext = [...selectedContext];

    setInputText('');
    setAttachments([]);
    setVisionWarning(null);
    setSending(true);
    const runEpoch = stopEpochRef.current;
    const controller = new AbortController();
    turnAbortRef.current = controller;
    try {
      const image_base64 = withVision ? captureVideoFrame() : undefined;
      const selectedEngine =
        typeof window !== 'undefined'
          ? window.localStorage.getItem('kognito_agent_engine') || undefined
          : undefined;
      const selectedEngineModel =
        selectedEngine && typeof window !== 'undefined'
          ? window.localStorage.getItem(`kognito_agent_engine_model_${selectedEngine}`) || undefined
          : undefined;

      const MAX_STEPS = Math.min(12, Math.max(8, activeAgents.length + 2));
      let nextAgentId: string | null = targetAgentId;
      let pendingQueue: TurnQueueItem[] = [];
      const spokenAgentIds: string[] = [];

      for (let step = 0; step < MAX_STEPS; step++) {
        if (controller.signal.aborted || runEpoch !== stopEpochRef.current) break;

        const resp = await apiClient.post(
          `/api/kogniboard/meetings/${meeting.id}/turn`,
          {
            text: step === 0 ? text : '__continuation__',
            target_agent_id: nextAgentId,
            voice_mode: true,
            image_base64: step === 0 ? image_base64 : undefined,
            attachments: step === 0 ? currentAttachments : [],
            selected_context: step === 0 ? currentContext : [],
            engine: selectedEngine,
            engine_model: selectedEngineModel,
            single_step: true,
            is_continuation: step > 0,
            chain_step: step,
            spoken_agent_ids: spokenAgentIds,
            pending_agent_ids: pendingQueue.map((q) => q.agent_id),
          },
          { signal: controller.signal }
        );

        if (controller.signal.aborted || runEpoch !== stopEpochRef.current) break;

        if (resp.data?.warning) {
          setVisionWarning(resp.data.warning);
          toast.warning(resp.data.warning);
        }

        const replies = resp.data?.replies || [];
        const userTurnId = resp.data?.user_turn_id;
        const resolvedUserAttachments: ChatAttachmentItem[] =
          Array.isArray(resp.data?.user_attachments) && resp.data.user_attachments.length > 0
            ? resp.data.user_attachments
            : currentAttachments;
        setTurns((prev) => {
          const next = [...prev];
          if (step === 0 && userTurnId) {
            const existingIdx = next.findIndex((t) => t.id === userTurnId);
            if (existingIdx === -1) {
              next.push({
                id: userTurnId,
                meeting_id: meeting.id,
                speaker_type: 'user',
                speaker_name: 'Tú',
                speaker_role: 'Fundador / Director',
                content: text,
                attachments: resolvedUserAttachments,
                created_at: new Date().toISOString(),
              });
            } else if (
              resolvedUserAttachments.length > 0 &&
              !(next[existingIdx].attachments?.length)
            ) {
              next[existingIdx] = {
                ...next[existingIdx],
                attachments: resolvedUserAttachments,
              };
            }
          }
          for (const r of replies) {
            if (!next.some((t) => t.id === r.turn_id)) {
              next.push({
                id: r.turn_id,
                meeting_id: meeting.id,
                speaker_type: 'agent',
                agent_id: r.agent_id,
                speaker_name: r.speaker_name,
                speaker_role: r.speaker_role,
                content: r.spoken_text,
                artifact_markdown: r.artifact_markdown,
                voice_id: r.voice_id,
                created_at: new Date().toISOString(),
              });
            }
          }
          return next;
        });
        setThinkingAgentId(null);

        const newlyAssigned: CompanyPendingTask[] = resp.data?.assigned_tasks || [];
        if (newlyAssigned.length > 0) {
          setAssignedTasks((prev) => {
            const existingIds = new Set(prev.map((t) => t.id));
            const fresh = newlyAssigned.filter((t) => !existingIds.has(t.id));
            return fresh.length > 0 ? [...fresh, ...prev] : prev;
          });
        }

        for (const r of replies) {
          if (controller.signal.aborted || runEpoch !== stopEpochRef.current) break;
          spokenAgentIds.push(r.agent_id);
          // Esperar a que termine completamente el audio de este agente antes de pasar al siguiente
          if (autoSpeakFallback) {
            await playReplyAudio(r.agent_id, r.spoken_text, r.voice_id, r.voice_speed || 1.0, r.tts_engine, r.elevenlabs_voice_id);
          }
        }

        if (controller.signal.aborted || runEpoch !== stopEpochRef.current) break;

        const nextQueue: TurnQueueItem[] = Array.isArray(resp.data?.pending_queue)
          ? resp.data.pending_queue
          : [];
        pendingQueue = nextQueue;
        setTurnQueue(nextQueue);
        nextAgentId =
          nextQueue.length > 0
            ? nextQueue[0].agent_id
            : resp.data?.next_agent_id || null;
        if (!nextAgentId) break;
        await new Promise((resolve) => setTimeout(resolve, 250));
      }
    } catch (err: any) {
      if (
        err?.name !== 'AbortError' &&
        err?.name !== 'CanceledError' &&
        err?.code !== 'ERR_CANCELED'
      ) {
        console.error('Error enviando turno:', err);
      }
    } finally {
      if (turnAbortRef.current === controller) {
        turnAbortRef.current = null;
      }
      setTurnQueue([]);
      setSending(false);
    }
  };

  const handleSaveArtifactToCloud = async (turn: BoardroomTurn) => {
    if (!turn.artifact_markdown || savingArtifactId) return;
    setSavingArtifactId(turn.id);
    try {
      const title = getArtifactTitle(turn);
      const resp = await apiClient.post(`/api/kogniboard/companies/${company.id}/cloud-docs`, {
        title,
        content_markdown: turn.artifact_markdown,
        subfolder: 'Propuestas',
        author_name: turn.speaker_name,
        author_role: turn.speaker_role || undefined,
      });
      setSavedArtifacts((prev) => ({
        ...prev,
        [turn.id]: {
          document_id: resp.data.document_id,
          filename: resp.data.filename,
          folder_path: resp.data.folder_path,
        },
      }));
    } catch (err) {
      console.error('Error guardando artefacto en OnlyOffice:', err);
    } finally {
      setSavingArtifactId(null);
    }
  };

  const handleAssignTaskManual = async (e: React.FormEvent) => {
    e.preventDefault();
    const desc = taskDescription.trim();
    if (!desc || assigningTask) return;
    setAssigningTask(true);
    try {
      const resp = await apiClient.post(`/api/kogniboard/meetings/${meeting.id}/tasks`, {
        agent_id: taskAgentId || null,
        description: desc,
        due_date: taskDueDate || null,
      });
      const created: CompanyPendingTask | undefined = resp.data?.task;
      if (created) {
        setAssignedTasks((prev) => {
          if (prev.some((t) => t.id === created.id)) return prev;
          return [created, ...prev];
        });
        toast.success(
          `Tarea asignada a ${created.assigned_agent_name || 'Equipo'} para Heartbeat Autónomo`
        );
      }
      setTaskDescription('');
      setTaskDueDate('');
    } catch (err: any) {
      console.error('Error asignando tarea en reunión:', err);
      toast.error(err?.response?.data?.detail || 'No se pudo asignar la tarea.');
    } finally {
      setAssigningTask(false);
    }
  };

  const handleInviteAgent = async (agent: BoardroomAgent) => {
    if (invitingAgentId) return;
    setInvitingAgentId(agent.id);
    try {
      const nextIds = Array.from(new Set([...selectedParticipantIds, agent.id]));
      const resp = await apiClient.patch(`/api/kogniboard/meetings/${meeting.id}/participants`, {
        participant_agent_ids: nextIds,
      });
      const updatedIds: string[] = Array.isArray(resp.data?.participant_agent_ids)
        ? resp.data.participant_agent_ids
        : nextIds;
      setParticipantIds(updatedIds);
      const sysTurn: BoardroomTurn | null = resp.data?.system_turn || null;
      if (sysTurn) {
        setTurns((prev) => (prev.some((t) => t.id === sysTurn.id) ? prev : [...prev, sysTurn]));
      }
      toast.success(`${agent.name} (${agent.role_title}) se unió a la reunión`);
      if (updatedIds.length === 0 || updatedIds.length >= allActiveAgents.length) {
        setShowInviteMenu(false);
      }
    } catch (err: any) {
      console.error('Error invitando agente a la reunión:', err);
      toast.error(err?.response?.data?.detail || 'No se pudo invitar al agente.');
    } finally {
      setInvitingAgentId(null);
    }
  };

  const handleInviteAllAgents = async () => {
    if (invitingAgentId) return;
    setInvitingAgentId('__all__');
    try {
      const resp = await apiClient.patch(`/api/kogniboard/meetings/${meeting.id}/participants`, {
        participant_agent_ids: [],
      });
      const updatedIds: string[] = Array.isArray(resp.data?.participant_agent_ids)
        ? resp.data.participant_agent_ids
        : [];
      setParticipantIds(updatedIds);
      const sysTurn: BoardroomTurn | null = resp.data?.system_turn || null;
      if (sysTurn) {
        setTurns((prev) => (prev.some((t) => t.id === sysTurn.id) ? prev : [...prev, sysTurn]));
      }
      toast.success(`Todo el equipo se unió a la reunión (${allActiveAgents.length} agentes)`);
      setShowInviteMenu(false);
    } catch (err: any) {
      console.error('Error invitando a todo el equipo:', err);
      toast.error(err?.response?.data?.detail || 'No se pudo invitar al resto del equipo.');
    } finally {
      setInvitingAgentId(null);
    }
  };

  const handleContinueChat = () => {
    // Cortar audio/WebRTC pero NO terminar la reunión; el hilo común mantiene el historial.
    disconnectWebRTC();
    if (remoteAudioRef.current) {
      remoteAudioRef.current.pause();
      remoteAudioRef.current.srcObject = null;
    }
    onContinueChat?.();
  };

  const handleEndMeeting = async () => {
    setEnding(true);
    disconnectWebRTC();
    try {
      const resp = await apiClient.post(`/api/kogniboard/meetings/${meeting.id}/end`);
      onExit({
        summary_markdown: resp.data.summary_markdown,
        created_tasks: resp.data.created_tasks || [],
      });
    } catch (err) {
      console.error('Error cerrando reunión:', err);
      onExit();
    } finally {
      setEnding(false);
    }
  };

  const targetedAgent = activeAgents.find((a) => a.id === targetAgentId);

  return (
    <div className="kb-root flex flex-col h-full gap-3">
      <audio ref={remoteAudioRef} autoPlay className="hidden" />

      {/* Top bar */}
      <Card className="kb-panel hover:translate-y-0 overflow-visible z-20 flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
        <div className="flex items-center gap-2.5">
          <div className="flex items-center gap-2">
            <span
              className={`h-2 w-2 rounded-full ${
                webrtcState === 'connected' ? 'bg-emerald-500' : 'bg-amber-400'
              }`}
            />
            <span className="font-semibold text-sm">{meeting.title}</span>
          </div>
          <Badge variant="outline" className="text-[11px] font-normal">
            {company.name}
          </Badge>
          {isWorkMeetingSubset && (
            <Badge
              variant="outline"
              className="text-[11px] font-normal"
              title="Reunión de trabajo con agentes seleccionados"
            >
              Reunión · {activeAgents.length}/{allActiveAgents.length}
            </Badge>
          )}
          {missingAgents.length > 0 && (
            <div className="relative" ref={inviteMenuRef}>
              <Button
                type="button"
                size="sm"
                variant="outline"
                className="h-7 text-xs gap-1.5"
                disabled={invitingAgentId !== null}
                onClick={() => setShowInviteMenu((v) => !v)}
              >
                {invitingAgentId !== null ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <UserPlus className="h-3.5 w-3.5 text-muted-foreground" />
                )}
                Invitar agente
              </Button>

              {showInviteMenu && (
                <div className="absolute left-0 mt-2 w-72 rounded-xl border bg-popover text-popover-foreground shadow-lg z-30 p-2 space-y-2">
                  <div className="flex items-center justify-between px-1.5 pt-0.5">
                    <span className="text-[11px] font-semibold text-muted-foreground uppercase tracking-wider">
                      Invitar a la reunión
                    </span>
                    {missingAgents.length > 1 && (
                      <button
                        type="button"
                        disabled={invitingAgentId !== null}
                        onClick={handleInviteAllAgents}
                        className="text-[11px] text-primary hover:underline disabled:opacity-50"
                      >
                        Todos ({missingAgents.length})
                      </button>
                    )}
                  </div>

                  <div className="max-h-60 overflow-y-auto space-y-1">
                    {missingAgents.map((candidate) => {
                      const isInvitingThis = invitingAgentId === candidate.id;
                      return (
                        <button
                          key={candidate.id}
                          type="button"
                          disabled={invitingAgentId !== null}
                          onClick={() => handleInviteAgent(candidate)}
                          className="w-full flex items-center gap-2.5 p-2 rounded-lg text-left transition border border-transparent hover:bg-muted/70 disabled:opacity-50"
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
                          <span className="text-[10px] font-medium px-1.5 py-0.5 rounded-md bg-muted text-muted-foreground shrink-0">
                            {isInvitingThis ? '...' : '+ Invitar'}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>
          )}
          {webrtcState === 'connected' ? (
            <Badge variant="outline" className="text-[11px] font-normal gap-1.5 text-muted-foreground">
              <Radio className="h-3 w-3 text-emerald-500" /> WebRTC activo
            </Badge>
          ) : (
            <Button
              size="sm"
              variant="outline"
              className="h-7 text-xs gap-1.5"
              disabled={webrtcState === 'connecting'}
              onClick={connectWebRTC}
            >
              {webrtcState === 'connecting' ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Mic className="h-3.5 w-3.5 text-emerald-500" />
              )}
              {mediaOnline ? 'Conectar voz' : 'Intentar WebRTC (:8015)'}
            </Button>
          )}
        </div>

        <div className="flex items-center gap-1">
          <Button
            size="icon"
            variant="ghost"
            className={`h-8 w-8 rounded-lg ${isMicOn ? 'text-muted-foreground' : 'bg-destructive/10 text-destructive'}`}
            onClick={toggleMic}
            title="Micrófono"
          >
            {isMicOn ? <Mic className="h-4 w-4" /> : <MicOff className="h-4 w-4" />}
          </Button>
          <Button
            size="icon"
            variant="ghost"
            className={`h-8 w-8 rounded-lg ${isCameraOn ? 'bg-primary/10 text-primary' : 'text-muted-foreground'}`}
            onClick={toggleCamera}
            title="Cámara"
          >
            {isCameraOn ? <Video className="h-4 w-4" /> : <VideoOff className="h-4 w-4" />}
          </Button>
          <Button
            size="icon"
            variant="ghost"
            className={`h-8 w-8 rounded-lg ${isScreenOn ? 'bg-primary/10 text-primary' : 'text-muted-foreground'}`}
            onClick={toggleScreen}
            title="Compartir pantalla"
          >
            <Monitor className="h-4 w-4" />
          </Button>
          <Button
            size="icon"
            variant="ghost"
            className={`h-8 w-8 rounded-lg ${autoSpeakFallback ? 'bg-primary/10 text-primary' : 'text-muted-foreground'}`}
            onClick={() => setAutoSpeakFallback((v) => !v)}
            title={autoSpeakFallback ? 'Voz automática activada' : 'Voz automática silenciada'}
          >
            {autoSpeakFallback ? <Volume2 className="h-4 w-4" /> : <VolumeX className="h-4 w-4" />}
          </Button>
          <Button
            size="icon"
            variant="ghost"
            className={`h-8 w-8 rounded-lg ${isSidebarOpen ? 'bg-primary/10 text-primary' : 'text-muted-foreground'}`}
            onClick={() => setIsSidebarOpen((v) => !v)}
            title={isSidebarOpen ? 'Ocultar panel de chat, docs y tareas' : 'Mostrar panel de chat, docs y tareas'}
          >
            {isSidebarOpen ? <PanelRightClose className="h-4 w-4" /> : <PanelRightOpen className="h-4 w-4" />}
          </Button>
          {onContinueChat && (
            <Button
              size="sm"
              variant="ghost"
              className="h-8 gap-1.5 rounded-lg text-muted-foreground hover:text-foreground"
              onClick={handleContinueChat}
              title="Cortar el audio y continuar por chat sin terminar la reunión"
            >
              <MessageSquare className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Continuar por chat</span>
            </Button>
          )}
          <Button
            size="sm"
            variant="destructive"
            className="h-8 gap-1.5 ml-1 rounded-lg"
            disabled={ending}
            onClick={handleEndMeeting}
          >
            {ending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <PhoneOff className="h-3.5 w-3.5" />}
            Finalizar y Generar Acta
          </Button>
        </div>
      </Card>

      {/* Main layout: Stage + Side Panel */}
      <div className="flex-1 grid grid-cols-1 lg:grid-cols-12 gap-3 min-h-0">
        {/* Stage: Agents Grid + Local Video */}
        <div
          className={`kb-stage-bg kb-panel ${
            isSidebarOpen ? 'lg:col-span-8' : 'lg:col-span-12'
          } flex flex-col gap-3 min-h-0 overflow-y-auto p-3`}
        >
          {(isCameraOn || isScreenOn) && (
            <div className="relative rounded-xl overflow-hidden border bg-black aspect-video max-h-64">
              <video ref={localVideoRef} autoPlay muted playsInline className="w-full h-full object-contain" />
              <Badge className="absolute top-2 left-2 bg-black/60 text-white text-xs">
                {isScreenOn ? 'Tu pantalla compartida' : 'Tu cámara'}
              </Badge>
            </div>
          )}

          <div
            className={`grid grid-cols-1 sm:grid-cols-2 ${
              isSidebarOpen ? 'xl:grid-cols-3' : 'lg:grid-cols-3 xl:grid-cols-4'
            } gap-3`}
          >
            {activeAgents.map((agent) => {
              const st =
                speakingAgentId === agent.id
                  ? 'speaking'
                  : thinkingAgentId === agent.id
                  ? 'thinking'
                  : 'idle';
              return (
                <AgentAvatarCard
                  key={agent.id}
                  agent={agent}
                  state={st}
                  activeToolName={thinkingAgentId === agent.id ? thinkingToolName : null}
                  audioLevel={st === 'speaking' ? audioLevel : 0}
                  isTargeted={targetAgentId === agent.id}
                  onSelectTarget={(id) => setTargetAgentId((prev) => (prev === id ? null : id))}
                />
              );
            })}
          </div>
        </div>

        {/* Right Panel: Live Transcript, Artifacts & Assigned Tasks */}
        {isSidebarOpen && (
        <Card className="kb-panel hover:translate-y-0 lg:col-span-4 flex flex-col min-h-0 overflow-hidden">
          <div className="flex items-center border-b border-border/70 px-2 py-2 gap-1">
            <Button
              size="sm"
              variant={activeTab === 'transcript' ? 'secondary' : 'ghost'}
              className="h-7 text-[11px] flex-1 px-2 rounded-md font-normal"
              onClick={() => setActiveTab('transcript')}
            >
              Chat ({turns.length})
            </Button>
            <Button
              size="sm"
              variant={activeTab === 'artifacts' ? 'secondary' : 'ghost'}
              className="h-7 text-[11px] flex-1 gap-1 px-2 rounded-md font-normal"
              onClick={() => setActiveTab('artifacts')}
            >
              <FileText className="h-3 w-3" /> Docs ({artifacts.length})
            </Button>
            <Button
              size="sm"
              variant={activeTab === 'tasks' ? 'secondary' : 'ghost'}
              className="h-7 text-[11px] flex-1 gap-1 px-2 rounded-md font-normal"
              onClick={() => setActiveTab('tasks')}
            >
              <ListTodo className="h-3 w-3" /> Tareas ({assignedTasks.length})
            </Button>
            <Button
              size="icon"
              variant="ghost"
              className="h-7 w-7 shrink-0 rounded-md text-muted-foreground hover:text-foreground"
              onClick={() => setIsSidebarOpen(false)}
              title="Ocultar panel"
            >
              <PanelRightClose className="h-3.5 w-3.5" />
            </Button>
          </div>

          <div className="flex-1 overflow-y-auto p-3 space-y-3">
            {activeTab === 'transcript' ? (
              <>
                {turns.length === 0 && (
                  <div className="text-center text-xs text-muted-foreground py-8 space-y-2">
                    <Sparkles className="h-6 w-6 mx-auto opacity-50" />
                    <p>Habla por WebRTC o escribe abajo para iniciar la reunión con {company.name}.</p>
                    <p className="opacity-75">Tip: nombra a un asistente (ej. &quot;{activeAgents[0]?.name}&quot;) para dirigirte a él.</p>
                  </div>
                )}
                {turns.map((t) =>
                  t.speaker_type === 'system' ? (
                    <div
                      key={t.id}
                      className="rounded-lg border border-dashed border-border bg-muted/20 px-3 py-2 text-[11px] text-muted-foreground text-center space-y-0.5"
                    >
                      <div className="font-medium text-muted-foreground flex items-center justify-center gap-1.5">
                        <Video className="h-3 w-3 shrink-0" />
                        <span>{t.speaker_role || 'Sistema'}</span>
                      </div>
                      <p className="leading-relaxed">{t.content}</p>
                    </div>
                  ) : (
                    <div
                      key={t.id}
                      className={`kb-enter p-3 text-xs space-y-1.5 ${
                        t.speaker_type === 'user'
                          ? 'kb-bubble-user ml-8'
                          : 'kb-bubble-agent mr-6'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold">{t.speaker_name}</span>
                        <span className="flex items-center gap-1">
                          {t.channel === 'chat' && (
                            <span className="text-[9px] px-1 rounded bg-sky-500/15 text-sky-600" title="Dicho por chat">💬 chat</span>
                          )}
                          {t.speaker_role && <span className="text-[10px] text-muted-foreground">{t.speaker_role}</span>}
                        </span>
                      </div>
                      {t.speaker_type === 'user' ? (
                        (() => {
                          const parsedTurn = parseMessageAttachments(t.content, t.attachments);
                          return (
                            <div className="space-y-1.5">
                              {parsedTurn.attachments.length > 0 && (
                                <MessageAttachments attachments={parsedTurn.attachments} compact />
                              )}
                              {parsedTurn.cleanContent && (
                                <ChatMarkdown content={parsedTurn.cleanContent} />
                              )}
                            </div>
                          );
                        })()
                      ) : Array.isArray(t.sources) && t.sources.length > 0 || /\[\d+(?:\s*,\s*\d+)*\]/.test(t.content || '') ? (
                        <KogniBoardCitedContent content={t.content} sources={t.sources} className="text-xs" />
                      ) : (
                        <ChatMarkdown content={t.content} />
                      )}
                      {t.artifact_markdown && (
                        <Button
                          size="sm"
                          variant="link"
                          className="h-auto p-0 text-[11px] text-primary"
                          onClick={() => setSelectedArtifactTurnId(t.id)}
                        >
                          Ver artefacto adjunto →
                        </Button>
                      )}
                    </div>
                  )
                )}
                {(() => {
                  const thinkingAgent = thinkingAgentId
                    ? company.agents.find((a) => a.id === thinkingAgentId)
                    : null;
                  if (!thinkingAgent) return null;
                  return (
                    <div className="kb-enter kb-bubble-agent mr-6 p-3 text-xs space-y-2">
                      <div className="flex items-center justify-between gap-2 text-[11px] text-muted-foreground">
                        <span className="font-semibold text-foreground flex items-center gap-1.5">
                          <span
                            className="h-5 w-5 rounded-full inline-flex items-center justify-center text-[11px] shrink-0"
                            style={{ backgroundColor: thinkingAgent.avatar_color }}
                          >
                            {thinkingAgent.avatar_emoji || '🤖'}
                          </span>
                          <span>{thinkingAgent.name}</span>
                        </span>
                        <span className="flex items-center gap-1 text-primary">
                          <span className="h-1.5 w-1.5 rounded-full bg-primary animate-pulse" />
                          En vivo
                        </span>
                      </div>
                      {activeTools.length > 0 && (
                        <div className="flex flex-wrap gap-1.5">
                          {activeTools.map((tool, i) => (
                            <span
                              key={`${tool.name}-${i}`}
                              className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-medium ${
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
                            </span>
                          ))}
                        </div>
                      )}
                      <div className="text-[11px] text-muted-foreground flex items-center gap-1.5">
                        <Loader2 className="h-3 w-3 animate-spin shrink-0" />
                        <span>
                          {activeTools.length > 0
                            ? 'Consultando herramientas de KognitoAI...'
                            : `${thinkingAgent.name} está analizando...`}
                        </span>
                      </div>
                    </div>
                  );
                })()}
                {turnQueue.length > 0 && (
                  <div className="rounded-lg border border-primary/25 bg-primary/5 px-2.5 py-1.5 text-[11px] flex flex-wrap items-center gap-1.5">
                    <span className="font-medium text-primary shrink-0">Cola de turnos:</span>
                    {turnQueue.map((item, idx) => (
                      <span
                        key={`${item.agent_id}-${idx}`}
                        className="inline-flex items-center gap-1 rounded-full border border-border/70 bg-background/80 px-2 py-0.5 text-[10px] text-foreground"
                      >
                        <span className="text-muted-foreground font-mono">{idx + 1}.</span>
                        <span>{item.avatar_emoji || '🤖'}</span>
                        <span className="font-medium">{item.agent_name}</span>
                      </span>
                    ))}
                  </div>
                )}
                <div ref={transcriptEndRef} />
              </>
            ) : activeTab === 'artifacts' ? (
              <>
                {artifacts.length === 0 ? (
                  <p className="text-center text-xs text-muted-foreground py-8">
                    Cuando un asistente genere una tabla, código o informe extenso, aparecerá aquí.
                  </p>
                ) : (
                  <div className="space-y-2">
                    {artifacts.map((t, idx) => {
                      const title = getArtifactTitle(t);
                      const savedInfo = savedArtifacts[t.id];
                      const isSelected = selectedArtifactTurnId === t.id;
                      return (
                        <button
                          key={t.id}
                          type="button"
                          onClick={() => setSelectedArtifactTurnId(t.id)}
                          className={`w-full text-left group rounded-lg border p-3 transition-colors hover:bg-muted/40 hover:border-primary/30 ${
                            isSelected ? 'bg-primary/5 border-primary/30' : 'bg-muted/20 border-border/70'
                          }`}
                        >
                          <div className="flex items-start justify-between gap-2">
                            <div className="flex items-start gap-2 min-w-0">
                              <FileText className="h-4 w-4 text-primary shrink-0 mt-0.5" />
                              <div className="min-w-0 space-y-1">
                                <p className="text-xs font-semibold leading-snug group-hover:text-primary transition-colors line-clamp-2">
                                  {title}
                                </p>
                                <div className="flex flex-wrap items-center gap-1.5 text-[10px] text-muted-foreground">
                                  <span className="font-medium text-foreground/80">{t.speaker_name}</span>
                                  {t.speaker_role && (
                                    <>
                                      <span>·</span>
                                      <span className="truncate max-w-[140px]">{t.speaker_role}</span>
                                    </>
                                  )}
                                  <span>·</span>
                                  <span>#{idx + 1}</span>
                                </div>
                                {savedInfo && (
                                  <span className="inline-flex items-center gap-1 text-[10px] font-medium text-emerald-500">
                                    <CheckCircle2 className="h-3 w-3" />
                                    Guardado en OnlyOffice
                                  </span>
                                )}
                              </div>
                            </div>
                            <ChevronRight className="h-4 w-4 text-muted-foreground group-hover:text-primary group-hover:translate-x-0.5 transition-all shrink-0 mt-0.5" />
                          </div>
                        </button>
                      );
                    })}
                  </div>
                )}
              </>
            ) : (
              <div className="space-y-3">
                <form
                  onSubmit={handleAssignTaskManual}
                  className="rounded-lg border border-border/70 bg-muted/20 p-2.5 space-y-2"
                >
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-semibold flex items-center gap-1.5">
                      <ListTodo className="h-3.5 w-3.5 text-primary" />
                      Asignar acuerdo / tarea
                    </span>
                    <span className="text-[10px] text-muted-foreground">Heartbeat</span>
                  </div>
                  <div className="grid grid-cols-2 gap-1.5">
                    <select
                      value={taskAgentId}
                      onChange={(e) => setTaskAgentId(e.target.value)}
                      className="h-7 rounded-md border bg-background px-2 text-[11px]"
                      disabled={assigningTask}
                    >
                      {activeAgents.map((a) => (
                        <option key={a.id} value={a.id}>
                          {a.avatar_emoji || '🤖'} {a.name} ({a.role_title})
                        </option>
                      ))}
                    </select>
                    <div className="relative flex items-center">
                      <Calendar className="h-3 w-3 text-muted-foreground absolute left-2 pointer-events-none" />
                      <input
                        type="date"
                        value={taskDueDate}
                        onChange={(e) => setTaskDueDate(e.target.value)}
                        className="w-full h-7 rounded-md border bg-background pl-6 pr-1.5 text-[11px]"
                        disabled={assigningTask}
                        title="Fecha objetivo (opcional)"
                      />
                    </div>
                  </div>
                  <Textarea
                    rows={2}
                    value={taskDescription}
                    onChange={(e) => setTaskDescription(e.target.value)}
                    placeholder="Ej. Redactar propuesta técnica de arquitectura..."
                    className="min-h-[48px] text-xs resize-none"
                    disabled={assigningTask}
                  />
                  <Button
                    type="submit"
                    size="sm"
                    className="w-full h-7 text-xs gap-1"
                    disabled={assigningTask || !taskDescription.trim()}
                  >
                    {assigningTask ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Plus className="h-3 w-3" />
                    )}
                    Asignar tarea al agente
                  </Button>
                </form>

                <div className="space-y-1.5">
                  <div className="flex items-center justify-between text-[11px] text-muted-foreground px-0.5">
                    <span>Cola para Heartbeat Autónomo</span>
                    <span>{assignedTasks.length}</span>
                  </div>
                  {assignedTasks.length === 0 ? (
                    <p className="text-center text-xs text-muted-foreground py-6">
                      Aún no hay tareas pendientes. El moderador puede asignarlas automáticamente según los acuerdos o puedes crearlas arriba.
                    </p>
                  ) : (
                    <div className="space-y-1.5">
                      {assignedTasks.map((t) => (
                        <div
                          key={t.id}
                          className="rounded-xl border border-border/50 bg-muted/40 p-2.5 text-xs space-y-1"
                        >
                          <p className="leading-snug text-[11px]">
                            {t.clean_description || t.description}
                          </p>
                          <div className="flex flex-wrap items-center justify-between gap-1 text-[10px] text-muted-foreground">
                            <span className="text-primary font-medium inline-flex items-center gap-1">
                              {t.assigned_agent_emoji || '🤖'} {t.assigned_agent_name || 'Equipo'}
                              {t.assigned_agent_role ? ` · ${t.assigned_agent_role}` : ''}
                            </span>
                            {t.due_date && (
                              <span className="inline-flex items-center gap-1">
                                <Calendar className="h-2.5 w-2.5" /> {t.due_date}
                              </span>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>

          {/* Input bar */}
          <div className="border-t p-2.5 space-y-1.5">
            {visionWarning && (
              <div className="flex items-start justify-between gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-500">
                <div className="flex items-start gap-1.5">
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
                  <span>{visionWarning}</span>
                </div>
                <button
                  type="button"
                  onClick={() => setVisionWarning(null)}
                  className="text-amber-500/80 hover:text-amber-500"
                >
                  <X className="h-3 w-3" />
                </button>
              </div>
            )}
            {targetedAgent && (
              <div className="flex items-center justify-between text-[11px] bg-amber-500/10 text-amber-500 px-2 py-1 rounded-md">
                <span>Dirigido a: <strong>{targetedAgent.name}</strong></span>
                <button onClick={() => setTargetAgentId(null)} className="underline">Quitar</button>
              </div>
            )}
            {(attachments.length > 0 || selectedContext.length > 0) && (
              <div className="space-y-1.5">
                <ComposerAttachmentsBar
                  attachments={attachments}
                  onRemove={(id) =>
                    setAttachments((prev) => prev.filter((a) => a.id !== id))
                  }
                  compact
                />
                {selectedContext.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1">
                    {selectedContext.map((ctx) => (
                      <div
                        key={`${ctx.doc_source}-${ctx.id}`}
                        className="inline-flex items-center gap-1 rounded-md border border-primary/30 bg-primary/10 px-1.5 py-0.5 text-[10px] text-primary"
                      >
                        <FileText className="h-2.5 w-2.5 shrink-0" />
                        <span className="max-w-[120px] truncate">{ctx.name || ctx.title}</span>
                        <button
                          type="button"
                          onClick={() => setSelectedContext((prev) => prev.filter((c) => c.id !== ctx.id))}
                        >
                          <X className="h-2.5 w-2.5" />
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
              <div className="flex flex-col gap-1 shrink-0">
                <ContextSelectorButton
                  currentContext={selectedContext}
                  onContextSelected={setSelectedContext}
                  workspaceId={company.workspace_id || undefined}
                />
                <Button
                  size="icon"
                  variant="outline"
                  className="h-8 w-8 shrink-0"
                  disabled={sending || uploadingFile}
                  onClick={() => fileInputRef.current?.click()}
                  title="Adjuntar documento o imagen"
                >
                  {uploadingFile ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Paperclip className="h-3.5 w-3.5" />
                  )}
                </Button>
              </div>
              <Textarea
                ref={callTextareaRef}
                rows={2}
                value={inputText}
                onChange={skillSlash.handleInputChange}
                onKeyDown={(e) => {
                  if (skillSlash.handleKeyDown(e)) return;
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault();
                    handleSendText(false);
                  }
                }}
                placeholder={
                  webrtcState === 'connected'
                    ? 'Habla para transcribir aquí o escribe... (Enter para enviar)'
                    : 'Escribe o conecta el micrófono para dictar...'
                }
                className="min-h-[42px] max-h-28 resize-none text-xs"
                disabled={sending}
              />
              {(isCameraOn || isScreenOn) && (
                <Button
                  size="icon"
                  variant="outline"
                  className="h-9 w-9 shrink-0"
                  disabled={sending || (!inputText.trim() && attachments.length === 0 && selectedContext.length === 0)}
                  onClick={() => handleSendText(true)}
                  title="Enviar junto con captura actual de cámara/pantalla"
                >
                  <Camera className="h-4 w-4" />
                </Button>
              )}
              {isAgentsBusy ? (
                <Button
                  size="icon"
                  variant="destructive"
                  className="h-9 w-9 shrink-0 rounded-xl"
                  onClick={handleStopAgents}
                  title="Detener agentes y audio"
                >
                  <Square className="h-4 w-4" />
                </Button>
              ) : (
                <Button
                  size="icon"
                  className="h-9 w-9 shrink-0 rounded-xl"
                  disabled={!inputText.trim() && attachments.length === 0 && selectedContext.length === 0}
                  onClick={() => handleSendText(false)}
                  title="Enviar mensaje al equipo"
                >
                  <Send className="h-4 w-4" />
                </Button>
              )}
            </div>
          </div>
        </Card>
        )}
      </div>

      {/* Artifact full viewer dialog */}
      <Dialog
        open={Boolean(selectedArtifact)}
        onOpenChange={(open) => {
          if (!open) setSelectedArtifactTurnId(null);
        }}
      >
        <DialogContent className="max-w-4xl w-[92vw] max-h-[88vh] flex flex-col overflow-hidden">
          {selectedArtifact && (() => {
            const savedInfo = savedArtifacts[selectedArtifact.id];
            const isSaving = savingArtifactId === selectedArtifact.id;
            const isCopied = copiedArtifactId === selectedArtifact.id;
            return (
              <>
                <DialogHeader className="border-b pb-3 pr-8 shrink-0">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 space-y-1">
                      <DialogTitle className="flex items-center gap-2 text-base sm:text-lg leading-snug">
                        <FileText className="h-4 w-4 text-primary shrink-0" />
                        <span className="break-words">{getArtifactTitle(selectedArtifact)}</span>
                      </DialogTitle>
                      <DialogDescription className="text-xs flex flex-wrap items-center gap-1.5">
                        <span className="font-medium text-foreground/80">{selectedArtifact.speaker_name}</span>
                        {selectedArtifact.speaker_role && (
                          <>
                            <span>·</span>
                            <span>{selectedArtifact.speaker_role}</span>
                          </>
                        )}
                        {selectedArtifact.created_at && (
                          <>
                            <span>·</span>
                            <span>
                              {new Date(selectedArtifact.created_at).toLocaleTimeString([], {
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
                        onClick={() => handleCopyArtifact(selectedArtifact)}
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
                          onClick={() => handleSaveArtifactToCloud(selectedArtifact)}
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
                    {/* El artefacto puede ser Markdown o un bloque visual HTML/CSS
                        (formato preferente en respuestas largas): se renderiza igual
                        que en las burbujas del chat. */}
                    <AgentMessageContent content={selectedArtifact.artifact_markdown || ''} />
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
