'use client';

import React, { useEffect, useRef, useState, useCallback } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from '@/components/ui/dialog';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import {
  Building2,
  Plus,
  Video,
  Users,
  Trash2,
  Edit3,
  Crown,
  Volume2,
  Radio,
  FileText,
  Sparkles,
  CheckCircle2,
  MessageSquare,
  CloudUpload,
  FolderOpen,
  ExternalLink,
  Loader2,
  Activity,
  Play,
  Clock,
  Layers,
  Search,
  ChevronDown,
  ChevronUp,
  KeyRound,
  Share2,
  Smartphone,
  Download,
} from 'lucide-react';
import { toast } from 'sonner';
import { QRCodeSVG } from 'qrcode.react';
import apiClient from '@/lib/api';
import {
  BoardroomActaItem,
  BoardroomAgent,
  BoardroomCompany,
  BoardroomMeeting,
  CloudDocumentItem,
  CompanyPendingTask,
  CompanyPreset,
  HeartbeatConfig,
  HeartbeatRun,
  VoiceOption,
  ElevenLabsStatus,
  WorkspaceOption,
} from './types';
import { AgentEditorModal } from './AgentEditorModal';
import { ElevenLabsSettingsModal } from './ElevenLabsSettingsModal';
import { BoardroomCall } from './BoardroomCall';
import { AgentDirectChat } from './AgentDirectChat';
import { GoogleMeetModal } from './GoogleMeetModal';
import { ShareCompanyModal } from './ShareCompanyModal';

const PROMPT_CLAMP_LINES = 3;
const COMPANY_MISSION_CLAMP_LINES = 30;

/**
 * Muestra el prompt del agente truncado por espacio (3 líneas) y permite
 * expandirlo para leerlo completo. Detecta si realmente hay desbordamiento
 * según el ancho disponible de la tarjeta.
 */
const AgentPrompt: React.FC<{ text: string }> = ({ text }) => {
  const [expanded, setExpanded] = useState(false);
  const [overflowing, setOverflowing] = useState(false);
  const textRef = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    const el = textRef.current;
    if (!el) return;

    const measure = () => {
      if (expanded) return;
      setOverflowing(el.scrollHeight > el.clientHeight + 1);
    };

    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [text, expanded]);

  if (!text) return null;

  return (
    <div className="space-y-1">
      <p
        ref={textRef}
        className="text-xs text-muted-foreground leading-relaxed whitespace-pre-wrap break-words"
        style={
          expanded
            ? undefined
            : {
                display: '-webkit-box',
                WebkitBoxOrient: 'vertical',
                WebkitLineClamp: PROMPT_CLAMP_LINES,
                overflow: 'hidden',
              }
        }
      >
        {text}
      </p>
      {(overflowing || expanded) && (
        <button
          type="button"
          onClick={() => setExpanded((prev) => !prev)}
          className="inline-flex items-center gap-1 text-[11px] font-medium text-primary hover:underline"
          aria-expanded={expanded}
        >
          {expanded ? (
            <>
              <ChevronUp className="h-3 w-3" /> Ver menos
            </>
          ) : (
            <>
              <ChevronDown className="h-3 w-3" /> Ver más
            </>
          )}
        </button>
      )}
    </div>
  );
};

/**
 * Contenido Markdown (GFM) truncado a una altura equivalente a un número
 * máximo de líneas; permite expandir para leerlo completo y volver a contraerlo.
 * Detecta si hay desbordamiento real según el ancho disponible.
 */
const ClampedMarkdown: React.FC<{ text: string; maxLines?: number; className?: string }> = ({
  text,
  maxLines = COMPANY_MISSION_CLAMP_LINES,
  className,
}) => {
  const [expanded, setExpanded] = useState(false);
  const [overflowing, setOverflowing] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const measure = () => {
      if (expanded) return;
      setOverflowing(el.scrollHeight > el.clientHeight + 1);
    };

    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [text, expanded, maxLines]);

  if (!text) return null;

  return (
    <div className="space-y-1">
      <div
        ref={containerRef}
        className={
          className ||
          'prose prose-sm dark:prose-invert max-w-none text-xs sm:text-sm text-muted-foreground leading-relaxed break-words ' +
            '[&_p]:my-1.5 [&_p]:leading-relaxed ' +
            '[&_ul]:my-1.5 [&_ul]:pl-4 [&_ol]:my-1.5 [&_ol]:pl-4 [&_li]:my-0.5 ' +
            '[&_h1]:my-1.5 [&_h1]:text-base [&_h1]:font-semibold [&_h1]:text-foreground ' +
            '[&_h2]:my-1.5 [&_h2]:text-sm [&_h2]:font-semibold [&_h2]:text-foreground ' +
            '[&_h3]:my-1.5 [&_h3]:text-xs [&_h3]:font-semibold [&_h3]:text-foreground ' +
            '[&_h4]:my-1.5 [&_h4]:text-xs [&_h4]:font-semibold [&_h4]:text-foreground ' +
            '[&_strong]:text-foreground ' +
            '[&_blockquote]:my-1.5 [&_blockquote]:pl-3 [&_blockquote]:border-l-2 [&_blockquote]:border-border ' +
            '[&_pre]:my-1.5 [&_pre]:p-2.5 [&_pre]:rounded-lg [&_pre]:bg-muted/60 [&_pre]:overflow-x-auto [&_pre]:text-[11px] ' +
            '[&_code]:text-[11px] [&_code]:bg-muted/60 [&_code]:px-1 [&_code]:py-0.5 [&_code]:rounded ' +
            '[&_pre_code]:bg-transparent [&_pre_code]:p-0 ' +
            '[&_table]:my-1.5 [&_table]:w-full [&_table]:text-xs ' +
            '[&_th]:px-2 [&_th]:py-1 [&_td]:px-2 [&_td]:py-1 ' +
            '[&_a]:text-primary [&_a]:underline [&_a]:underline-offset-2 ' +
            '[&_p:first-child]:mt-0 [&_p:last-child]:mb-0'
        }
        style={
          expanded
            ? undefined
            : {
                maxHeight: `${maxLines * 1.625}em`,
                overflow: 'hidden',
              }
        }
      >
        <ReactMarkdown remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown>
      </div>
      {(overflowing || expanded) && (
        <button
          type="button"
          onClick={() => setExpanded((prev) => !prev)}
          className="inline-flex items-center gap-1 text-[11px] font-medium text-primary hover:underline"
          aria-expanded={expanded}
        >
          {expanded ? (
            <>
              <ChevronUp className="h-3 w-3" /> Ver menos
            </>
          ) : (
            <>
              <ChevronDown className="h-3 w-3" /> Ver más
            </>
          )}
        </button>
      )}
    </div>
  );
};

export const BoardroomHub: React.FC = () => {
  const [companies, setCompanies] = useState<BoardroomCompany[]>([]);
  const [selectedCompanyId, setSelectedCompanyId] = useState<string | null>(null);
  const [meetings, setMeetings] = useState<BoardroomMeeting[]>([]);
  const [actas, setActas] = useState<BoardroomActaItem[]>([]);
  const [actaSearchQuery, setActaSearchQuery] = useState<string>('');
  const [actaSearchResults, setActaSearchResults] = useState<any[] | null>(null);
  const [searchingActas, setSearchingActas] = useState<boolean>(false);
  const [cloudDocs, setCloudDocs] = useState<CloudDocumentItem[]>([]);
  const [cloudFolderPath, setCloudFolderPath] = useState<string>('');
  const [savingActaToCloud, setSavingActaToCloud] = useState<boolean>(false);
  const [savedActaPath, setSavedActaPath] = useState<string | null>(null);
  const [heartbeatConfig, setHeartbeatConfig] = useState<HeartbeatConfig | null>(null);
  const [heartbeatRunning, setHeartbeatRunning] = useState<boolean>(false);
  const [pendingTasks, setPendingTasks] = useState<CompanyPendingTask[]>([]);
  const [heartbeatRuns, setHeartbeatRuns] = useState<HeartbeatRun[]>([]);
  const [savingHeartbeat, setSavingHeartbeat] = useState<boolean>(false);
  const [presets, setPresets] = useState<CompanyPreset[]>([]);
  const [voices, setVoices] = useState<VoiceOption[]>([]);
  const [elevenlabsVoices, setElevenlabsVoices] = useState<VoiceOption[]>([]);
  const [elevenlabsStatus, setElevenlabsStatus] = useState<ElevenLabsStatus | null>(null);
  const [elevenlabsSettingsOpen, setElevenlabsSettingsOpen] = useState(false);
  const [showAppDownload, setShowAppDownload] = useState(false);
  const [appDownloadUrl, setAppDownloadUrl] = useState('/api/kogniboard/app-download');
  const [workspaces, setWorkspaces] = useState<WorkspaceOption[]>([]);
  const [updatingWorkspace, setUpdatingWorkspace] = useState<boolean>(false);
  const [mediaOnline, setMediaOnline] = useState(false);
  const [ttsOnline, setTtsOnline] = useState(false);
  const [loading, setLoading] = useState(true);

  // Active Call & 1-on-1 Direct Chat
  const [activeMeeting, setActiveMeeting] = useState<BoardroomMeeting | null>(null);
  const [activeChatAgent, setActiveChatAgent] = useState<BoardroomAgent | null>(null);
  const [activeChatThreadId, setActiveChatThreadId] = useState<string | null>(null);
  const [lastSummary, setLastSummary] = useState<{ summary_markdown: string; created_tasks: any[] } | null>(null);

  // Modals
  const [showNewCompany, setShowNewCompany] = useState(false);
  const [newCompanyName, setNewCompanyName] = useState('');
  const [newCompanyMission, setNewCompanyMission] = useState('');
  const [newCompanyWorkspaceId, setNewCompanyWorkspaceId] = useState<string>('');
  const [selectedPresetId, setSelectedPresetId] = useState<string>('startup_tech');

  const [showEditCompany, setShowEditCompany] = useState(false);
  const [editCompanyName, setEditCompanyName] = useState('');
  const [editCompanyMission, setEditCompanyMission] = useState('');
  const [editCompanyContextSummary, setEditCompanyContextSummary] = useState('');
  const [editCompanyWorkspaceId, setEditCompanyWorkspaceId] = useState<string>('');
  const [savingCompany, setSavingCompany] = useState(false);

  const [showNewMeeting, setShowNewMeeting] = useState(false);
  const [meetingTitle, setMeetingTitle] = useState('Reunión de Directorio');
  const [meetingAgenda, setMeetingAgenda] = useState('');
  const [meetingScope, setMeetingScope] = useState<'all' | 'selected'>('all');
  const [selectedMeetingAgentIds, setSelectedMeetingAgentIds] = useState<string[]>([]);

  const [agentModalOpen, setAgentModalOpen] = useState(false);
  const [editingAgent, setEditingAgent] = useState<BoardroomAgent | null>(null);
  const [meetModalOpen, setMeetModalOpen] = useState(false);
  const [shareModalOpen, setShareModalOpen] = useState(false);

  const selectedCompany = companies.find((c) => c.id === selectedCompanyId) || null;
  const canEditSelectedCompany =
    !selectedCompany?.access_role ||
    selectedCompany.access_role === 'owner' ||
    selectedCompany.access_role === 'editor';
  const sharedMembersCount =
    (selectedCompany?.direct_shares_count || 0) +
    (selectedCompany?.workspace_members_count || 0);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [compResp, presetsResp, voicesResp, mediaResp, wsResp] = await Promise.all([
        apiClient.get('/api/kogniboard/companies'),
        apiClient.get('/api/kogniboard/presets'),
        apiClient.get('/api/kogniboard/voices'),
        apiClient.get('/api/kogniboard/media-status'),
        apiClient.get('/api/workspaces').catch(() => ({ data: { workspaces: [] } })),
      ]);
      const list: BoardroomCompany[] = compResp.data || [];
      setCompanies(list);
      setPresets(presetsResp.data?.presets || []);
      setVoices(voicesResp.data?.voices || []);
      setElevenlabsVoices(voicesResp.data?.elevenlabs_voices || []);
      setElevenlabsStatus(voicesResp.data?.elevenlabs || null);
      setWorkspaces(wsResp.data?.workspaces || []);
      setTtsOnline(Boolean(voicesResp.data?.tts_online));
      setMediaOnline(Boolean(mediaResp.data?.online));
      if (list.length > 0 && !selectedCompanyId) {
        setSelectedCompanyId(list[0].id);
      }
    } catch (err) {
      console.error('Error cargando KogniBoard:', err);
    } finally {
      setLoading(false);
    }
  }, [selectedCompanyId]);

  const loadMeetings = useCallback(async (companyId: string) => {
    try {
      const [meetResp, docsResp, hbResp, actasResp] = await Promise.all([
        apiClient.get(`/api/kogniboard/companies/${companyId}/meetings`),
        apiClient.get(`/api/kogniboard/companies/${companyId}/cloud-docs`),
        apiClient.get(`/api/kogniboard/companies/${companyId}/heartbeat`),
        apiClient.get(`/api/kogniboard/companies/${companyId}/actas`).catch(() => ({ data: [] })),
      ]);
      setMeetings(meetResp.data || []);
      setCloudDocs(docsResp.data?.documents || []);
      setCloudFolderPath(docsResp.data?.folder_path || '');
      setHeartbeatConfig(hbResp.data?.config || null);
      setHeartbeatRunning(Boolean(hbResp.data?.is_running));
      setPendingTasks(hbResp.data?.pending_tasks || []);
      setHeartbeatRuns(hbResp.data?.runs || []);
      setActas(actasResp.data || []);
    } catch (err) {
      console.error('Error cargando reuniones/documentos/heartbeat:', err);
    }
  }, []);

  const handleSearchActas = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (!selectedCompanyId) return;
    const q = actaSearchQuery.trim();
    if (!q) {
      setActaSearchResults(null);
      return;
    }
    setSearchingActas(true);
    try {
      const resp = await apiClient.get(
        `/api/kogniboard/companies/${selectedCompanyId}/actas/search`,
        { params: { q, limit: 6 } }
      );
      setActaSearchResults(resp.data?.results || []);
    } catch (err) {
      console.error('Error buscando en actas:', err);
      toast.error('No se pudo buscar en las actas.');
    } finally {
      setSearchingActas(false);
    }
  };

  const handleOpenActaById = async (actaId: string) => {
    const local = actas.find((a) => a.id === actaId);
    if (local?.summary_markdown) {
      setLastSummary({ summary_markdown: local.summary_markdown, created_tasks: [] });
      return;
    }
    try {
      const resp = await apiClient.get(`/api/kogniboard/actas/${actaId}`);
      if (resp.data?.summary_markdown) {
        setLastSummary({ summary_markdown: resp.data.summary_markdown, created_tasks: [] });
      }
    } catch (err) {
      console.error('Error cargando acta completa:', err);
      toast.error('No se pudo abrir el acta.');
    }
  };

  useEffect(() => {
    if (!heartbeatRunning || !selectedCompanyId) return;
    const timer = setInterval(() => {
      loadMeetings(selectedCompanyId);
    }, 4000);
    return () => clearInterval(timer);
  }, [heartbeatRunning, selectedCompanyId, loadMeetings]);

  const handleUpdateHeartbeat = async (patch: Partial<HeartbeatConfig>) => {
    if (!selectedCompanyId || savingHeartbeat) return;
    setSavingHeartbeat(true);
    try {
      const resp = await apiClient.put(
        `/api/kogniboard/companies/${selectedCompanyId}/heartbeat`,
        patch
      );
      setHeartbeatConfig(resp.data);
    } catch (err) {
      console.error('Error actualizando heartbeat:', err);
    } finally {
      setSavingHeartbeat(false);
    }
  };

  const handleRunHeartbeatNow = async () => {
    if (!selectedCompanyId || heartbeatRunning) return;
    try {
      const selectedEngine =
        typeof window !== 'undefined'
          ? window.localStorage.getItem('kognito_agent_engine') || undefined
          : undefined;
      const selectedEngineModel =
        selectedEngine && typeof window !== 'undefined'
          ? window.localStorage.getItem(`kognito_agent_engine_model_${selectedEngine}`) || undefined
          : undefined;

      setHeartbeatRunning(true);
      await apiClient.post(`/api/kogniboard/companies/${selectedCompanyId}/heartbeat/run`, {
        engine: selectedEngine,
        engine_model: selectedEngineModel,
      });
    } catch (err) {
      console.error('Error disparando heartbeat:', err);
      setHeartbeatRunning(false);
    }
  };

  useEffect(() => {
    loadData();
  }, [loadData]);

  useEffect(() => {
    if (selectedCompanyId) loadMeetings(selectedCompanyId);
  }, [selectedCompanyId, loadMeetings]);

  const handleCreateCompany = async () => {
    if (!newCompanyName.trim()) return;
    try {
      const resp = await apiClient.post('/api/kogniboard/companies', {
        name: newCompanyName.trim(),
        mission: newCompanyMission.trim(),
        workspace_id: newCompanyWorkspaceId || null,
        preset_id: selectedPresetId || null,
      });
      setShowNewCompany(false);
      setNewCompanyName('');
      setNewCompanyMission('');
      setNewCompanyWorkspaceId('');
      await loadData();
      setSelectedCompanyId(resp.data.id);
    } catch (err) {
      console.error('Error creando equipo:', err);
    }
  };

  const openEditCompany = () => {
    if (!selectedCompany) return;
    setEditCompanyName(selectedCompany.name || '');
    setEditCompanyMission(selectedCompany.mission || '');
    setEditCompanyContextSummary(selectedCompany.context_summary || '');
    setEditCompanyWorkspaceId(selectedCompany.workspace_id || '');
    setShowEditCompany(true);
  };

  const handleUpdateCompany = async () => {
    if (!selectedCompany) return;
    const name = editCompanyName.trim();
    if (!name) return;
    setSavingCompany(true);
    try {
      const resp = await apiClient.patch(`/api/kogniboard/companies/${selectedCompany.id}`, {
        name,
        mission: editCompanyMission.trim(),
        context_summary: editCompanyContextSummary.trim(),
        workspace_id: editCompanyWorkspaceId || null,
      });
      setCompanies((prev) =>
        prev.map((c) => (c.id === selectedCompany.id ? resp.data : c))
      );
      setShowEditCompany(false);
      toast.success('Equipo actualizado.');
    } catch (err) {
      console.error('Error actualizando equipo:', err);
      toast.error('No se pudo actualizar el equipo.');
    } finally {
      setSavingCompany(false);
    }
  };

  const handleChangeCompanyWorkspace = async (workspaceId: string) => {
    if (!selectedCompany || updatingWorkspace) return;
    setUpdatingWorkspace(true);
    try {
      const resp = await apiClient.patch(`/api/kogniboard/companies/${selectedCompany.id}`, {
        workspace_id: workspaceId || null,
      });
      const updated: BoardroomCompany = resp.data;
      setCompanies((prev) => prev.map((c) => (c.id === selectedCompany.id ? updated : c)));
      const wsName = workspaces.find((w) => w.id === workspaceId)?.name;
      const wsMembers = updated.workspace_members_count || 0;
      toast.success(
        wsName
          ? wsMembers > 0
            ? `Equipo vinculado al workspace "${wsName}". Accesible automáticamente para ${wsMembers} miembro${wsMembers === 1 ? '' : 's'} del workspace.`
            : `Equipo vinculado al workspace "${wsName}". Documentos, notas y tareas sincronizados.`
          : 'Equipo cambiado a modo Global (sin workspace).'
      );
    } catch (err) {
      console.error('Error actualizando workspace del equipo:', err);
      toast.error('No se pudo actualizar el workspace del equipo.');
    } finally {
      setUpdatingWorkspace(false);
    }
  };

  const handleStartMeeting = async () => {
    if (!selectedCompany || !meetingTitle.trim()) return;
    if (meetingScope === 'selected' && selectedMeetingAgentIds.length === 0) {
      toast.warning('Selecciona al menos un agente para la reunión de trabajo.');
      return;
    }
    try {
      const resp = await apiClient.post('/api/kogniboard/meetings', {
        company_id: selectedCompany.id,
        title: meetingTitle.trim(),
        agenda: meetingAgenda.trim(),
        mode: mediaOnline ? 'webrtc' : 'text',
        participant_agent_ids: meetingScope === 'selected' ? selectedMeetingAgentIds : [],
      });
      setShowNewMeeting(false);
      setActiveMeeting(resp.data);
    } catch (err) {
      console.error('Error iniciando reunión:', err);
    }
  };

  const handleDeleteAgent = async (agentId: string) => {
    if (!confirm('¿Eliminar este asistente del equipo?')) return;
    await apiClient.delete(`/api/kogniboard/agents/${agentId}`);
    loadData();
  };

  // Si estamos en llamada activa, mostrar vista de sala completa (tiene prioridad sobre Chat 1 a 1)
  if (activeMeeting && selectedCompany) {
    return (
      <BoardroomCall
        company={selectedCompany}
        meeting={activeMeeting}
        mediaOnline={mediaOnline}
        onExit={(summary) => {
          setActiveMeeting(null);
          if (summary) setLastSummary(summary);
          if (selectedCompanyId) loadMeetings(selectedCompanyId);
        }}
        onContinueChat={async () => {
          // Volver o abrir el chat del mismo hilo sin terminar la reunión.
          const currentMeeting = activeMeeting;
          try {
            const resp = await apiClient.post(
              `/api/kogniboard/meetings/${currentMeeting.id}/thread`
            );
            const thread = resp.data;
            const ownerAgent =
              selectedCompany.agents.find((a) => a.id === thread.agent_id) ||
              activeChatAgent ||
              selectedCompany.agents[0] ||
              null;
            if (ownerAgent) {
              setActiveChatAgent(ownerAgent);
              setActiveChatThreadId(thread.id);
            }
          } catch (err) {
            console.error('Error abriendo el hilo de chat de la reunión:', err);
            const fallbackAgent = activeChatAgent || selectedCompany.agents[0] || null;
            if (fallbackAgent) {
              setActiveChatAgent(fallbackAgent);
              if (currentMeeting.thread_id) {
                setActiveChatThreadId(currentMeeting.thread_id);
              }
            }
          } finally {
            setActiveMeeting(null);
          }
        }}
      />
    );
  }

  // Si estamos en chat 1 a 1 con un agente, mostrar vista dedicada
  if (activeChatAgent && selectedCompany) {
    return (
      <AgentDirectChat
        company={selectedCompany}
        initialAgent={activeChatAgent}
        initialThreadId={activeChatThreadId}
        mediaOnline={mediaOnline}
        onStartVideoCall={(meeting) => {
          // Cambiar de vista SIN perder el hilo: mantener agente + hilo de chat.
          setActiveMeeting(meeting);
        }}
        onExit={() => {
          setActiveChatAgent(null);
          setActiveChatThreadId(null);
          if (selectedCompanyId) loadMeetings(selectedCompanyId);
        }}
      />
    );
  }

  const totalAgents = companies.reduce((n, c) => n + (c.agents?.length || 0), 0);

  return (
    <div className="kb-root flex flex-col h-full gap-6 overflow-y-auto pb-8 px-1">
      {/* Header / Hero */}
      <header className="kb-hero kb-enter shrink-0 px-6 py-6 sm:px-8 sm:py-7">
        <div className="relative z-10 flex flex-col lg:flex-row lg:items-center justify-between gap-6">
          <div className="max-w-2xl">
            <span className="kb-eyebrow">
              <span className={`kb-dot ${mediaOnline ? 'kb-dot--on' : 'kb-dot--warn'}`} />
              Sala de Dirección · Executive Boardroom
            </span>
            <h1 className="text-3xl sm:text-4xl font-semibold tracking-tight mt-2.5 leading-none">
              Kogni<span className="kb-title-gradient">Board</span>
            </h1>
            <p className="text-sm text-muted-foreground mt-2.5 leading-relaxed max-w-xl">
              Tu equipo ejecutivo de IA: chatea 1 a 1, reúnelos en videollamada WebRTC
              y convierte cada sesión en actas, tareas y entregables automáticos.
            </p>
            <div className="flex flex-wrap items-center gap-x-6 gap-y-2 mt-5 text-sm">
              <span className="text-muted-foreground">
                <strong className="font-semibold text-foreground">{companies.length}</strong>{' '}
                equipo{companies.length === 1 ? '' : 's'}
              </span>
              <span className="text-muted-foreground">
                <strong className="font-semibold text-foreground">{totalAgents}</strong> agentes
              </span>
              <span className="text-muted-foreground">
                <strong className="font-semibold text-foreground">{selectedCompany?.agents.length || 0}</strong>{' '}
                en la sala activa
              </span>
            </div>
          </div>

          <div className="flex flex-col items-start lg:items-end gap-3 shrink-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="kb-status" title="Worker de medios WebRTC (:8015)">
                <span className={`kb-dot ${mediaOnline ? 'kb-dot--on' : 'kb-dot--warn'}`} />
                <Radio className="h-3.5 w-3.5" />
                WebRTC {mediaOnline ? 'online' : 'offline'}
              </span>
              <span
                className="kb-status"
                title={
                  elevenlabsStatus?.configured
                    ? `ElevenLabs activo (fallback Kokoro) · ${elevenlabsStatus.chars_used_month ?? 0}/${elevenlabsStatus.monthly_char_budget ?? '∞'} caracteres este mes`
                    : 'Motor de voz (Kokoro / Edge-TTS). ElevenLabs no configurado: define ELEVENLABS_API_KEY en el backend'
                }
              >
                <span className={`kb-dot ${ttsOnline || elevenlabsStatus?.configured ? 'kb-dot--on' : 'kb-dot--warn'}`} />
                <Volume2 className="h-3.5 w-3.5" />
                Voz {elevenlabsStatus?.configured ? 'ElevenLabs + Kokoro' : ttsOnline ? 'online' : 'fallback'}
              </span>
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button className="kb-cta-primary gap-1.5 rounded-lg px-3.5">
                    Acciones
                    <ChevronDown className="h-4 w-4 opacity-80" />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end" className="w-52">
                  <DropdownMenuItem
                    onClick={() => setShowNewCompany(true)}
                    className="gap-2 cursor-pointer"
                  >
                    <Plus className="h-4 w-4" />
                    Nuevo Equipo
                  </DropdownMenuItem>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    onClick={() => setElevenlabsSettingsOpen(true)}
                    className="gap-2 cursor-pointer"
                  >
                    <KeyRound className="h-4 w-4" />
                    API ElevenLabs
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    onClick={() => {
                      setAppDownloadUrl(`${window.location.origin}/api/kogniboard/app-download`);
                      setShowAppDownload(true);
                    }}
                    className="gap-2 cursor-pointer"
                  >
                    <Smartphone className="h-4 w-4" />
                    App Android
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          </div>
        </div>
      </header>

      {/* Selector de equipos */}
      {companies.length > 0 && (
        <div className="flex shrink-0 items-center gap-1 overflow-x-auto border-b border-border/70 pb-1">
          {companies.map((c) => (
            <Button
              key={c.id}
              size="sm"
              variant={c.id === selectedCompanyId ? 'secondary' : 'ghost'}
              onClick={() => setSelectedCompanyId(c.id)}
              className={`h-9 gap-2 shrink-0 rounded-lg px-3 font-normal ${
                c.id === selectedCompanyId
                  ? 'text-foreground'
                  : 'text-muted-foreground hover:text-foreground'
              }`}
            >
              <Building2 className="h-3.5 w-3.5 opacity-70" />
              {c.name}
              {c.is_shared && (
                <Share2
                  className="h-3 w-3 text-primary/80"
                  aria-label="Equipo compartido"
                />
              )}
              <Badge variant="outline" className="ml-0.5 h-5 px-1.5 text-[10px] font-normal rounded-md">
                {c.agents.length}
              </Badge>
            </Button>
          ))}
        </div>
      )}

      {/* Empty state */}
      {!loading && companies.length === 0 && (
        <Card className="hover:translate-y-0 border-dashed bg-transparent my-6 shadow-none">
          <CardContent className="p-12 text-center space-y-4">
            <div className="mx-auto h-14 w-14 rounded-xl border border-border bg-muted/30 flex items-center justify-center">
              <Sparkles className="h-6 w-6 text-muted-foreground" />
            </div>
            <div>
              <h2 className="text-lg font-semibold">Crea tu primer equipo de asistentes</h2>
              <p className="text-sm text-muted-foreground max-w-md mx-auto mt-1.5 leading-relaxed">
                Puedes partir con una plantilla lista (COO, CTO, Producto, Finanzas) o armar tu equipo desde cero y personalizar sus voces y roles.
              </p>
            </div>
            <Button size="lg" onClick={() => setShowNewCompany(true)} className="gap-2 rounded-lg">
              <Plus className="h-4 w-4" /> Crear Equipo ahora
            </Button>
          </CardContent>
        </Card>
      )}

      {/* Company Detail */}
      {selectedCompany && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
          {/* Organigrama de Agentes */}
          <div className="lg:col-span-8 space-y-5">
            <Card className="kb-panel hover:translate-y-0 shadow-none">
              <CardHeader className="pb-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <CardTitle className="text-xl flex items-center flex-wrap gap-2.5 font-semibold min-w-0">
                    <div className="h-9 w-9 rounded-lg bg-muted/40 border border-border flex items-center justify-center shrink-0">
                      <Building2 className="h-5 w-5 text-muted-foreground" />
                    </div>
                    <span>{selectedCompany.name}</span>
                    {selectedCompany.access_role && selectedCompany.access_role !== 'owner' && (
                      <Badge variant="secondary" className="text-[11px] font-normal gap-1">
                        <Share2 className="h-3 w-3" />
                        {selectedCompany.access_source === 'workspace'
                          ? 'Vía Workspace'
                          : 'Compartido'}
                        {' · '}
                        {selectedCompany.access_role === 'editor' ? 'Editor' : 'Lector'}
                      </Badge>
                    )}
                  </CardTitle>
                  <div className="flex items-center gap-1.5 flex-wrap">
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-8 gap-1.5 rounded-lg px-2.5"
                      onClick={() => setShareModalOpen(true)}
                      title="Compartir este equipo con otros usuarios o ver miembros con acceso"
                    >
                      <Share2 className="h-3.5 w-3.5" />
                      Compartir
                      {sharedMembersCount > 0 && (
                        <Badge variant="secondary" className="ml-0.5 h-4 px-1 text-[10px]">
                          {sharedMembersCount}
                        </Badge>
                      )}
                    </Button>
                    {canEditSelectedCompany && (
                      <>
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-8 gap-1.5 rounded-lg px-2.5 text-muted-foreground hover:text-foreground"
                          onClick={openEditCompany}
                        >
                          <Edit3 className="h-3.5 w-3.5" /> Editar
                        </Button>
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-8 gap-1.5 rounded-lg px-2.5 text-muted-foreground hover:text-foreground"
                          onClick={() => {
                            setEditingAgent(null);
                            setAgentModalOpen(true);
                          }}
                        >
                          <Plus className="h-3.5 w-3.5" /> Rol
                        </Button>
                      </>
                    )}
                    {selectedCompany.agents.length > 0 && (
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-8 gap-1.5 rounded-lg"
                        onClick={() => setActiveChatAgent(selectedCompany.agents[0])}
                      >
                        <MessageSquare className="h-3.5 w-3.5" /> Chat
                      </Button>
                    )}
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-8 gap-1.5 rounded-lg"
                      onClick={() => setMeetModalOpen(true)}
                    >
                      <Video className="h-3.5 w-3.5" /> Google Meet
                    </Button>
                    <Button
                      size="sm"
                      className="kb-cta-primary h-8 gap-1.5 rounded-lg px-3"
                      onClick={() => {
                        setMeetingScope('all');
                        setSelectedMeetingAgentIds([]);
                        setMeetingTitle('Reunión de Directorio');
                        setShowNewMeeting(true);
                      }}
                    >
                      <Video className="h-3.5 w-3.5" /> Videollamada
                    </Button>
                  </div>
                </div>
                <div className="w-full text-xs sm:text-sm text-muted-foreground">
                  <ClampedMarkdown
                    text={selectedCompany.mission || 'Sin misión definida aún.'}
                    maxLines={COMPANY_MISSION_CLAMP_LINES}
                  />
                </div>
                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <Layers className="h-3.5 w-3.5 text-primary shrink-0" />
                  <span className="text-xs text-muted-foreground">Workspace:</span>
                  <select
                    value={selectedCompany.workspace_id || ''}
                    disabled={updatingWorkspace || !canEditSelectedCompany}
                    onChange={(e) => handleChangeCompanyWorkspace(e.target.value)}
                    className="h-8 rounded-lg border border-border bg-background px-2.5 text-xs max-w-[230px] disabled:opacity-60"
                  >
                    <option value="">Global (Sin workspace)</option>
                    {workspaces.map((w) => (
                      <option key={w.id} value={w.id}>
                        {w.name}
                      </option>
                    ))}
                  </select>
                  {(selectedCompany.workspace_members_count || 0) > 0 && (
                    <span className="text-[11px] text-muted-foreground inline-flex items-center gap-1">
                      <Users className="h-3 w-3 text-primary" />
                      Compartido con {selectedCompany.workspace_members_count} miembro
                      {selectedCompany.workspace_members_count === 1 ? '' : 's'} del workspace
                    </span>
                  )}
                </div>
              </CardHeader>
            </Card>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 sm:gap-5">
              {selectedCompany.agents.map((agent, agentIdx) => (
                <Card
                  key={agent.id}
                  className="kb-agent-card kb-enter group flex flex-col justify-between hover:translate-y-0"
                  style={
                    {
                      '--kb-agent-color': agent.avatar_color || 'hsl(var(--primary))',
                      animationDelay: `${Math.min(agentIdx, 8) * 50}ms`,
                    } as React.CSSProperties
                  }
                >
                  <CardHeader className="pb-2.5">
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex items-center gap-3 min-w-0">
                        <div
                          className="kb-agent-avatar h-11 w-11 rounded-lg border flex items-center justify-center text-xl shrink-0"
                          style={{
                            backgroundColor: `${agent.avatar_color}1a`,
                            borderColor: `${agent.avatar_color}40`,
                          }}
                        >
                          {agent.avatar_emoji || '🤖'}
                        </div>
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <h3 className="font-semibold text-base truncate">
                              {agent.name}
                            </h3>
                            {agent.is_moderator && (
                              <Crown className="h-3.5 w-3.5 text-primary shrink-0" />
                            )}
                          </div>
                          <p className="text-xs text-muted-foreground truncate">{agent.role_title}</p>
                        </div>
                      </div>

                      <div className="flex gap-0.5 opacity-100 sm:opacity-0 sm:group-hover:opacity-100 focus-within:opacity-100 transition-opacity">
                        <Button
                          size="icon"
                          variant="ghost"
                          className="h-7 w-7 rounded-md text-muted-foreground hover:text-foreground"
                          onClick={() => {
                            setEditingAgent(agent);
                            setAgentModalOpen(true);
                          }}
                          title="Editar agente"
                        >
                          <Edit3 className="h-3.5 w-3.5" />
                        </Button>
                        <Button
                          size="icon"
                          variant="ghost"
                          className="h-7 w-7 rounded-md text-muted-foreground hover:text-destructive hover:bg-destructive/10"
                          onClick={() => handleDeleteAgent(agent.id)}
                          title="Eliminar agente"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    </div>
                  </CardHeader>

                  <CardContent className="pb-3 space-y-3">
                    <AgentPrompt text={agent.system_prompt} />
                    <div className="flex items-center justify-between text-[11px] text-muted-foreground pt-2.5 border-t border-border/60">
                      <span className="inline-flex items-center gap-1.5">
                        <span className="h-1.5 w-1.5 rounded-full bg-muted-foreground/40" />
                        {agent.department || 'General'}
                      </span>
                      <span className="flex items-center gap-1 truncate max-w-[140px]">
                        <Volume2 className="h-3 w-3 shrink-0" /> {agent.voice_id}
                      </span>
                    </div>
                  </CardContent>

                  <CardFooter className="pt-0">
                    <Button
                      size="sm"
                      variant="outline"
                      className="w-full h-9 rounded-lg text-xs gap-1.5 hover:border-primary/40 hover:bg-primary/5"
                      onClick={() => setActiveChatAgent(agent)}
                    >
                      <MessageSquare className="h-3.5 w-3.5" />
                      Chatear 1 a 1
                    </Button>
                  </CardFooter>
                </Card>
              ))}
            </div>
          </div>

          {/* Columna derecha: Heartbeat Autónomo + Historial de Reuniones + Documentos en la Nube */}
          <div className="lg:col-span-4 space-y-5 h-fit">
          {/* Heartbeat Autónomo de Empresa */}
          <Card className="kb-panel hover:translate-y-0">
            <CardHeader className="pb-3">
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="text-base flex items-center gap-2">
                  <Activity className={`h-4 w-4 ${heartbeatConfig?.enabled ? 'text-emerald-500' : 'text-primary'}`} />
                  Heartbeat Autónomo
                </CardTitle>
                <Button
                  size="sm"
                  variant={heartbeatConfig?.enabled ? 'default' : 'outline'}
                  className="h-7 px-3 text-[11px] rounded-full"
                  disabled={savingHeartbeat || !heartbeatConfig}
                  onClick={() =>
                    handleUpdateHeartbeat({ enabled: !heartbeatConfig?.enabled })
                  }
                >
                  {heartbeatConfig?.enabled ? 'Activo' : 'Inactivo'}
                </Button>
              </div>
              <CardDescription className="text-xs">
                Ejecuta tareas pendientes con cada rol, permite coordinarse entre agentes por Chat 1 a 1 y guarda entregables .docx en OnlyOffice.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">

            {heartbeatConfig && (
              <div className="grid grid-cols-2 gap-2 text-[11px]">
                <label className="space-y-1">
                  <span className="text-muted-foreground flex items-center gap-1">
                    <Clock className="h-3 w-3" /> Intervalo
                  </span>
                  <select
                    value={heartbeatConfig.interval_hours}
                    disabled={savingHeartbeat}
                    onChange={(e) =>
                      handleUpdateHeartbeat({ interval_hours: Number(e.target.value) })
                    }
                    className="w-full h-7 rounded-md border bg-background px-2 text-xs"
                  >
                    <option value={1}>Cada 1 hora</option>
                    <option value={3}>Cada 3 horas</option>
                    <option value={6}>Cada 6 horas</option>
                    <option value={12}>Cada 12 horas</option>
                    <option value={24}>Cada 24 horas</option>
                  </select>
                </label>

                <label className="space-y-1">
                  <span className="text-muted-foreground">Tareas / ciclo</span>
                  <select
                    value={heartbeatConfig.max_tasks_per_run}
                    disabled={savingHeartbeat}
                    onChange={(e) =>
                      handleUpdateHeartbeat({ max_tasks_per_run: Number(e.target.value) })
                    }
                    className="w-full h-7 rounded-md border bg-background px-2 text-xs"
                  >
                    <option value={1}>Máx. 1</option>
                    <option value={3}>Máx. 3</option>
                    <option value={5}>Máx. 5</option>
                  </select>
                </label>

                <label className="col-span-2 flex items-center gap-2 pt-1 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={heartbeatConfig.auto_save_onlyoffice}
                    disabled={savingHeartbeat}
                    onChange={(e) =>
                      handleUpdateHeartbeat({ auto_save_onlyoffice: e.target.checked })
                    }
                  />
                  <span>Guardar entregables en OnlyOffice automáticamente</span>
                </label>

                <label className="col-span-2 flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={heartbeatConfig.auto_complete_tasks}
                    disabled={savingHeartbeat}
                    onChange={(e) =>
                      handleUpdateHeartbeat({ auto_complete_tasks: e.target.checked })
                    }
                  />
                  <span>Marcar tareas como completadas al entregar</span>
                </label>
              </div>
            )}

            <Button
              size="sm"
              className="w-full h-8 text-xs gap-1.5"
              disabled={heartbeatRunning}
              onClick={handleRunHeartbeatNow}
            >
              {heartbeatRunning ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  Ejecutando tareas con el equipo...
                </>
              ) : (
                <>
                  <Play className="h-3.5 w-3.5" />
                  Ejecutar Heartbeat ahora ({pendingTasks.length} pendientes)
                </>
              )}
            </Button>

            {pendingTasks.length > 0 && (
              <div className="space-y-1.5 pt-1 border-t">
                <span className="text-[11px] font-medium text-muted-foreground">
                  Cola de tareas pendientes:
                </span>
                <div className="space-y-1 max-h-36 overflow-y-auto">
                  {pendingTasks.slice(0, 6).map((t) => (
                    <div key={t.id} className="rounded-lg bg-muted/40 px-2.5 py-1.5 text-[11px] space-y-0.5">
                      <p className="line-clamp-2">{t.description}</p>
                      {t.assigned_agent_name && (
                        <span className="text-[10px] text-primary inline-flex items-center gap-1">
                          {t.assigned_agent_emoji || '🤖'} {t.assigned_agent_name} ({t.assigned_agent_role})
                        </span>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}

            {heartbeatRuns.length > 0 && (
              <div className="space-y-1.5 pt-1 border-t">
                <span className="text-[11px] font-medium text-muted-foreground">
                  Últimas ejecuciones:
                </span>
                <div className="space-y-1">
                  {heartbeatRuns.slice(0, 3).map((r) => {
                    const runCollabs: any[] = (r.results_json || []).flatMap(
                      (item: any) => (Array.isArray(item?.collaborations) ? item.collaborations : [])
                    );
                    const firstCollab = runCollabs[0];
                    return (
                      <div
                        key={r.id}
                        className="flex flex-col gap-1.5 rounded-lg border px-2.5 py-1.5 text-[11px]"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="min-w-0">
                            <span className="font-medium">
                              {r.tasks_processed} tareas · {r.docs_created} docs
                              {runCollabs.length > 0 ? ` · 🤝 ${runCollabs.length} coord.` : ''}
                            </span>
                            <p className="text-[10px] text-muted-foreground">
                              {new Date(r.started_at).toLocaleString([], {
                                day: '2-digit',
                                month: '2-digit',
                                hour: '2-digit',
                                minute: '2-digit',
                              })}
                            </p>
                          </div>
                          <div className="flex items-center gap-1 shrink-0">
                            {firstCollab?.thread_id && selectedCompany && (
                              <Button
                                size="sm"
                                variant="outline"
                                className="h-6 px-2 text-[10px] rounded-md"
                                onClick={() => {
                                  const targetAgent =
                                    selectedCompany.agents.find(
                                      (a) => a.id === firstCollab.from_agent_id
                                    ) || selectedCompany.agents[0];
                                  if (targetAgent) {
                                    setActiveChatThreadId(firstCollab.thread_id);
                                    setActiveChatAgent(targetAgent);
                                  }
                                }}
                                title="Abrir el chat 1 a 1 donde coordinaron los agentes"
                              >
                                🤝 Chat
                              </Button>
                            )}
                            {r.summary_markdown && (
                              <Button
                                size="sm"
                                variant="ghost"
                                className="h-6 px-2 text-[10px]"
                                onClick={() =>
                                  setLastSummary({
                                    summary_markdown: r.summary_markdown || '',
                                    created_tasks: [],
                                  })
                                }
                              >
                                Ver reporte
                              </Button>
                            )}
                          </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
            </CardContent>
          </Card>

          <Card className="kb-panel hover:translate-y-0">
            <CardHeader className="pb-3 space-y-2">
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="text-base flex items-center gap-2">
                  <FileText className="h-4 w-4 text-primary" />
                  Reuniones y Actas ({actas.length})
                </CardTitle>
              </div>
              <form onSubmit={handleSearchActas} className="flex items-center gap-1.5">
                <Input
                  value={actaSearchQuery}
                  onChange={(e) => {
                    setActaSearchQuery(e.target.value);
                    if (!e.target.value.trim()) setActaSearchResults(null);
                  }}
                  placeholder="Buscar semánticamente en actas..."
                  className="h-7 text-xs rounded-lg"
                />
                <Button
                  type="submit"
                  size="icon"
                  variant="outline"
                  className="h-7 w-7 shrink-0 rounded-lg"
                  disabled={searchingActas}
                  title="Buscar en actas vectorizadas"
                >
                  {searchingActas ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Search className="h-3.5 w-3.5" />
                  )}
                </Button>
              </form>
            </CardHeader>
            <CardContent className="space-y-2.5">
            {actaSearchResults !== null ? (
              <div className="space-y-2">
                <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                  <span>Resultados para “{actaSearchQuery}” ({actaSearchResults.length})</span>
                  <button
                    type="button"
                    className="text-primary hover:underline"
                    onClick={() => {
                      setActaSearchQuery('');
                      setActaSearchResults(null);
                    }}
                  >
                    Limpiar
                  </button>
                </div>
                {actaSearchResults.length === 0 ? (
                  <p className="text-xs text-muted-foreground py-3 text-center">
                    No se encontraron actas relacionadas.
                  </p>
                ) : (
                  actaSearchResults.map((hit: any) => (
                    <div
                      key={hit.acta_id}
                      className="rounded-xl border border-primary/30 bg-primary/5 p-2.5 text-xs space-y-1"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold truncate">{hit.title}</span>
                        <Badge variant="outline" className="text-[9px] rounded-full shrink-0">
                          {hit.source_type === 'chat' ? 'Chat 1 a 1' : 'Video'}
                        </Badge>
                      </div>
                      <p className="text-[11px] text-muted-foreground line-clamp-2">
                        {hit.matched_excerpt}
                      </p>
                      <Button
                        size="sm"
                        variant="ghost"
                        className="w-full h-6 text-[11px] rounded-lg"
                        onClick={() => handleOpenActaById(hit.acta_id)}
                      >
                        Ver acta completa
                      </Button>
                    </div>
                  ))
                )}
              </div>
            ) : (
              <>
                {meetings.filter((m) => m.status === 'active').length > 0 && (
                  <div className="space-y-2">
                    {meetings
                      .filter((m) => m.status === 'active')
                      .map((m) => (
                        <div key={m.id} className="rounded-lg border border-primary/30 bg-primary/5 p-3 text-xs space-y-1.5">
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-medium truncate">{m.title}</span>
                            <Badge variant="outline" className="text-[10px] rounded-md border-primary/30 text-primary">
                              Activa
                            </Badge>
                          </div>
                          <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                            <span className="flex items-center gap-1.5">
                              {new Date(m.started_at).toLocaleDateString()}
                              {m.participant_agent_ids && m.participant_agent_ids.length > 0 && (
                                <Badge variant="outline" className="text-[9px] px-1.5 py-0 rounded-full">
                                  <Users className="h-2.5 w-2.5 mr-0.5" /> {m.participant_agent_ids.length}
                                </Badge>
                              )}
                            </span>
                          </div>
                          <Button
                            size="sm"
                            variant="outline"
                            className="w-full h-7 text-xs mt-1 rounded-xl"
                            onClick={async () => {
                              const detail = await apiClient.get(`/api/kogniboard/meetings/${m.id}`);
                              setActiveMeeting(detail.data);
                            }}
                          >
                            Reingresar a la sala
                          </Button>
                        </div>
                      ))}
                  </div>
                )}

                {actas.length === 0 && meetings.filter((m) => m.status === 'active').length === 0 ? (
                  <p className="text-xs text-muted-foreground py-4 text-center">
                    Aún no hay actas registradas. Finaliza una videollamada o genera un acta desde el Chat 1 a 1.
                  </p>
                ) : (
                  <div className="space-y-2 max-h-80 overflow-y-auto pr-0.5">
                    {actas.map((a) => (
                      <div key={a.id} className="rounded-lg border border-border/70 bg-background/40 p-3 text-xs space-y-1.5">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-medium truncate" title={a.title}>{a.title}</span>
                          <Badge
                            variant={a.source_type === 'chat' ? 'outline' : 'secondary'}
                            className="text-[10px] rounded-full shrink-0"
                          >
                            {a.source_type === 'chat' ? 'Chat 1 a 1' : 'Videollamada'}
                          </Badge>
                        </div>
                        <div className="flex items-center justify-between text-[11px] text-muted-foreground">
                          <span>{new Date(a.created_at).toLocaleDateString()}</span>
                          {a.created_tasks_count > 0 && (
                            <span className="text-emerald-500 flex items-center gap-1">
                              <CheckCircle2 className="h-3 w-3" /> {a.created_tasks_count} tareas
                            </span>
                          )}
                        </div>
                        <Button
                          size="sm"
                          variant="ghost"
                          className="w-full h-7 text-xs rounded-xl"
                          onClick={() => handleOpenActaById(a.id)}
                        >
                          Ver acta completa
                        </Button>
                      </div>
                    ))}
                  </div>
                )}
              </>
            )}
            </CardContent>
          </Card>

          {/* Documentos OnlyOffice en la Nube del Equipo */}
          <Card className="kb-panel hover:translate-y-0">
            <CardHeader className="pb-3">
              <div className="flex items-center justify-between gap-2">
                <CardTitle className="text-base flex items-center gap-2">
                  <FolderOpen className="h-4 w-4 text-primary" />
                  Nube OnlyOffice
                </CardTitle>
                <a
                  href="/documents"
                  className="text-[11px] text-primary hover:underline inline-flex items-center gap-1"
                >
                  Abrir <ExternalLink className="h-3 w-3" />
                </a>
              </div>
              {cloudFolderPath && (
                <CardDescription className="text-[11px] truncate" title={cloudFolderPath}>
                  Carpeta: {cloudFolderPath}
                </CardDescription>
              )}
            </CardHeader>
            <CardContent className="space-y-2">
            {cloudDocs.length === 0 ? (
              <p className="text-xs text-muted-foreground py-3 text-center">
                Aún no hay propuestas ni actas guardadas en OnlyOffice para este equipo.
              </p>
            ) : (
              <div className="space-y-1.5 max-h-60 overflow-y-auto">
                {cloudDocs.map((doc) => (
                  <a
                    key={doc.id}
                    href={`/documents?open=${encodeURIComponent(doc.id)}`}
                    target="_blank"
                    rel="noreferrer"
                    className="flex items-center justify-between gap-2 rounded-lg border border-border/70 bg-background/40 p-2.5 text-xs hover:bg-muted/40 transition"
                  >
                    <div className="min-w-0 flex-1">
                      <p className="font-medium truncate">{doc.filename}</p>
                      <p className="text-[10px] text-muted-foreground">
                        {doc.subfolder || 'General'}
                        {doc.created_at ? ` · ${new Date(doc.created_at).toLocaleDateString()}` : ''}
                      </p>
                    </div>
                    <ExternalLink className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                  </a>
                ))}
              </div>
            )}
            </CardContent>
          </Card>
          </div>
        </div>
      )}

      {/* Modal: Nuevo Equipo */}
      <Dialog open={showNewCompany} onOpenChange={setShowNewCompany}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>Crear Equipo de Asistentes IA</DialogTitle>
          </DialogHeader>
          <div className="space-y-4 py-2">
            <div>
              <label className="text-xs font-medium">Nombre del Equipo / Proyecto</label>
              <Input
                value={newCompanyName}
                onChange={(e) => setNewCompanyName(e.target.value)}
                placeholder="Ej. Equipo de Investigación IA"
              />
            </div>
            <div>
              <label className="text-xs font-medium">Descripción / Misión principal (opcional, soporta Markdown)</label>
              <Textarea
                rows={3}
                value={newCompanyMission}
                onChange={(e) => setNewCompanyMission(e.target.value)}
                placeholder="Qué construye, investiga o resuelve este equipo..."
              />
            </div>
            <div>
              <label className="text-xs font-medium block mb-1">Workspace de KognitoAI asociado (opcional)</label>
              <select
                value={newCompanyWorkspaceId}
                onChange={(e) => setNewCompanyWorkspaceId(e.target.value)}
                className="w-full h-9 rounded-md border bg-background px-3 text-xs"
              >
                <option value="">Global (Sin workspace específico)</option>
                {workspaces.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.name}
                  </option>
                ))}
              </select>
              <p className="text-[11px] text-muted-foreground mt-1">
                Los documentos OnlyOffice, actas, tareas, eventos y contexto RAG se vincularán a este workspace.
              </p>
            </div>
            <div>
              <label className="text-xs font-medium block mb-1.5">Conformación Inicial</label>
              <div className="space-y-2">
                <button
                  type="button"
                  onClick={() => setSelectedPresetId('')}
                  className={`w-full text-left rounded-xl border p-3 transition ${
                    selectedPresetId === '' ? 'border-primary bg-primary/5' : 'hover:bg-muted/50'
                  }`}
                >
                  <div className="flex items-center justify-between">
                    <span className="font-semibold text-xs">Desde cero (Equipo manual)</span>
                    <Badge variant="outline" className="text-[10px]">
                      0 roles iniciales
                    </Badge>
                  </div>
                  <p className="text-[11px] text-muted-foreground mt-0.5">
                    Crea el equipo vacío y agrega cada asistente manualmente con su rol, prompt y voz.
                  </p>
                </button>
                {presets.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => setSelectedPresetId(p.id)}
                    className={`w-full text-left rounded-xl border p-3 transition ${
                      selectedPresetId === p.id ? 'border-primary bg-primary/5' : 'hover:bg-muted/50'
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-xs">{p.name}</span>
                      <Badge variant="secondary" className="text-[10px]">
                        <Users className="h-3 w-3 mr-1" /> {p.agents_count} roles
                      </Badge>
                    </div>
                    <p className="text-[11px] text-muted-foreground mt-0.5">{p.description}</p>
                  </button>
                ))}
              </div>
            </div>
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setShowNewCompany(false)}>Cancelar</Button>
            <Button onClick={handleCreateCompany} disabled={!newCompanyName.trim()}>Crear Equipo</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Modal: Editar Equipo */}
      <Dialog open={showEditCompany} onOpenChange={setShowEditCompany}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <Edit3 className="h-4 w-4 text-primary" /> Editar Equipo de Asistentes IA
            </DialogTitle>
          </DialogHeader>
          <div className="space-y-4 py-2">
            <div>
              <label className="text-xs font-medium">Nombre del Equipo / Proyecto</label>
              <Input
                value={editCompanyName}
                onChange={(e) => setEditCompanyName(e.target.value)}
                placeholder="Ej. Equipo de Investigación IA"
              />
            </div>
            <div>
              <label className="text-xs font-medium">Descripción / Misión principal (opcional, soporta Markdown)</label>
              <Textarea
                rows={4}
                value={editCompanyMission}
                onChange={(e) => setEditCompanyMission(e.target.value)}
                placeholder="Qué construye, investiga o resuelve este equipo..."
              />
            </div>
            <div>
              <label className="text-xs font-medium">Contexto operativo (opcional)</label>
              <Textarea
                rows={3}
                value={editCompanyContextSummary}
                onChange={(e) => setEditCompanyContextSummary(e.target.value)}
                placeholder="Notas, reglas, convenciones o contexto compartido por todos los asistentes..."
              />
              <p className="text-[11px] text-muted-foreground mt-1">
                Contexto adicional que se inyecta a todos los roles en reuniones, chat 1 a 1 y Heartbeat.
              </p>
            </div>
            <div>
              <label className="text-xs font-medium block mb-1">Workspace de KognitoAI asociado (opcional)</label>
              <select
                value={editCompanyWorkspaceId}
                onChange={(e) => setEditCompanyWorkspaceId(e.target.value)}
                className="w-full h-9 rounded-md border bg-background px-3 text-xs"
              >
                <option value="">Global (Sin workspace específico)</option>
                {workspaces.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.name}
                  </option>
                ))}
              </select>
              <p className="text-[11px] text-muted-foreground mt-1">
                Los documentos OnlyOffice, actas, tareas, eventos y contexto RAG se vincularán a este workspace.
              </p>
            </div>
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setShowEditCompany(false)} disabled={savingCompany}>
              Cancelar
            </Button>
            <Button onClick={handleUpdateCompany} disabled={savingCompany || !editCompanyName.trim()}>
              {savingCompany ? 'Guardando...' : 'Guardar Cambios'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Modal: Iniciar Reunión */}
      <Dialog open={showNewMeeting} onOpenChange={setShowNewMeeting}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>Nueva Videollamada</DialogTitle>
          </DialogHeader>
          <div className="space-y-4 py-2">
            <div>
              <label className="text-xs font-medium block mb-1.5">Participantes de la reunión</label>
              <div className="grid grid-cols-2 gap-2">
                <button
                  type="button"
                  onClick={() => {
                    setMeetingScope('all');
                    if (meetingTitle === 'Reunión de Trabajo') {
                      setMeetingTitle('Reunión de Directorio');
                    }
                  }}
                  className={`text-left rounded-xl border p-2.5 transition ${
                    meetingScope === 'all'
                      ? 'border-primary bg-primary/10 shadow-sm'
                      : 'border-border/60 hover:bg-muted/50'
                  }`}
                >
                  <div className="flex items-center gap-1.5 text-xs font-semibold">
                    <Users className="h-3.5 w-3.5 text-primary shrink-0" />
                    Todo el equipo
                  </div>
                  <p className="text-[11px] text-muted-foreground mt-0.5">
                    Todos los roles activos ({(selectedCompany?.agents || []).filter((a) => a.is_active).length})
                  </p>
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setMeetingScope('selected');
                    if (meetingTitle === 'Reunión de Directorio') {
                      setMeetingTitle('Reunión de Trabajo');
                    }
                  }}
                  className={`text-left rounded-xl border p-2.5 transition ${
                    meetingScope === 'selected'
                      ? 'border-primary bg-primary/10 shadow-sm'
                      : 'border-border/60 hover:bg-muted/50'
                  }`}
                >
                  <div className="flex items-center gap-1.5 text-xs font-semibold">
                    <Sparkles className="h-3.5 w-3.5 text-primary shrink-0" />
                    Reunión de trabajo
                  </div>
                  <p className="text-[11px] text-muted-foreground mt-0.5">
                    Elegir solo algunos agentes
                  </p>
                </button>
              </div>
            </div>

            {meetingScope === 'selected' && selectedCompany && (
              <div className="space-y-2 rounded-xl border border-border/60 bg-muted/20 p-2.5">
                <div className="flex items-center justify-between px-1">
                  <span className="text-[11px] font-medium text-muted-foreground">
                    Selecciona los agentes ({selectedMeetingAgentIds.length} seleccionados)
                  </span>
                  <div className="flex items-center gap-2 text-[11px]">
                    <button
                      type="button"
                      className="text-primary hover:underline"
                      onClick={() =>
                        setSelectedMeetingAgentIds(
                          (selectedCompany.agents || [])
                            .filter((a) => a.is_active)
                            .map((a) => a.id)
                        )
                      }
                    >
                      Todos
                    </button>
                    <button
                      type="button"
                      className="text-muted-foreground hover:text-foreground"
                      onClick={() => setSelectedMeetingAgentIds([])}
                    >
                      Limpiar
                    </button>
                  </div>
                </div>
                <div className="max-h-44 overflow-y-auto space-y-1 pr-0.5">
                  {(selectedCompany.agents || [])
                    .filter((a) => a.is_active)
                    .map((agent) => {
                      const checked = selectedMeetingAgentIds.includes(agent.id);
                      return (
                        <button
                          key={agent.id}
                          type="button"
                          onClick={() =>
                            setSelectedMeetingAgentIds((prev) =>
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
              <label className="text-xs font-medium">Título de la reunión</label>
              <Input value={meetingTitle} onChange={(e) => setMeetingTitle(e.target.value)} />
            </div>
            <div>
              <label className="text-xs font-medium">Agenda / Tema principal</label>
              <Textarea
                rows={3}
                value={meetingAgenda}
                onChange={(e) => setMeetingAgenda(e.target.value)}
                placeholder="Ej. Definir roadmap Q1, revisar arquitectura y presupuesto..."
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setShowNewMeeting(false)}>Cancelar</Button>
            <Button
              onClick={handleStartMeeting}
              disabled={
                !meetingTitle.trim() ||
                (meetingScope === 'selected' && selectedMeetingAgentIds.length === 0)
              }
              className="kb-cta-primary gap-1.5"
            >
              <Video className="h-4 w-4" /> Entrar a la Sala
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Modal: Acta generada */}
      <Dialog
        open={Boolean(lastSummary)}
        onOpenChange={(v) => {
          if (!v) {
            setLastSummary(null);
            setSavedActaPath(null);
          }
        }}
      >
        <DialogContent className="max-w-2xl max-h-[85vh] overflow-y-auto">
          <DialogHeader>
            <div className="flex items-center justify-between gap-2 pr-6">
              <DialogTitle>Acta Ejecutiva de la Reunión</DialogTitle>
              {selectedCompany && lastSummary?.summary_markdown && (
                savedActaPath ? (
                  <a
                    href="/documents"
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-xs font-medium text-emerald-500 hover:underline"
                    title={`Guardado en ${savedActaPath}`}
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" /> Abrir en OnlyOffice
                    <ExternalLink className="h-3 w-3" />
                  </a>
                ) : (
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-7 text-xs gap-1.5"
                    disabled={savingActaToCloud}
                    onClick={async () => {
                      setSavingActaToCloud(true);
                      try {
                        const firstHeading = lastSummary.summary_markdown
                          .split('\n')
                          .map((l) => l.trim())
                          .find((l) => l.startsWith('#'))
                          ?.replace(/^#+\s*/, '');
                        const resp = await apiClient.post(
                          `/api/kogniboard/companies/${selectedCompany.id}/cloud-docs`,
                          {
                            title: firstHeading || `Acta ${selectedCompany.name}`,
                            content_markdown: lastSummary.summary_markdown,
                            subfolder: 'Actas',
                            author_name: 'KogniBoard',
                            author_role: 'Secretaría Ejecutiva',
                          }
                        );
                        setSavedActaPath(resp.data.folder_path);
                        loadMeetings(selectedCompany.id);
                      } catch (err) {
                        console.error('Error guardando acta en OnlyOffice:', err);
                      } finally {
                        setSavingActaToCloud(false);
                      }
                    }}
                  >
                    {savingActaToCloud ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <CloudUpload className="h-3.5 w-3.5" />
                    )}
                    Guardar en OnlyOffice
                  </Button>
                )
              )}
            </div>
          </DialogHeader>
          <div className="space-y-4">
            <div className="prose prose-sm dark:prose-invert max-w-none text-xs sm:text-sm leading-relaxed bg-muted/40 p-4 rounded-xl border">
              <ReactMarkdown remarkPlugins={[remarkGfm]}>
                {lastSummary?.summary_markdown || ''}
              </ReactMarkdown>
            </div>
            {lastSummary && lastSummary.created_tasks.length > 0 && (
              <div className="space-y-1.5">
                <h4 className="text-xs font-semibold">Tareas creadas en KognitoAI:</h4>
                {lastSummary.created_tasks.map((t) => (
                  <div key={t.id} className="text-xs flex items-center gap-2 bg-emerald-500/10 text-emerald-500 px-3 py-1.5 rounded-lg">
                    <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                    <span>{t.description}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </DialogContent>
      </Dialog>

      {/* Modal: Crear/Editar Agente */}
      {selectedCompany && (
        <AgentEditorModal
          open={agentModalOpen}
          onClose={() => setAgentModalOpen(false)}
          companyId={selectedCompany.id}
          voices={voices}
          elevenlabsVoices={elevenlabsVoices}
          elevenlabsStatus={elevenlabsStatus}
          initialAgent={editingAgent}
          onSaved={loadData}
        />
      )}

      {/* Modal: Descargar app Android */}
      <Dialog open={showAppDownload} onOpenChange={setShowAppDownload}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <Smartphone className="h-5 w-5" />
              App Android de KogniBoard
            </DialogTitle>
          </DialogHeader>
          <div className="space-y-5">
            <p className="text-sm text-muted-foreground leading-relaxed">
              Instala KogniBoard en tu teléfono Android para entrar a la sala de
              dirección desde el móvil. Escanea el código QR o descarga el APK
              directamente.
            </p>

            <div className="flex justify-center">
              <div className="rounded-2xl border bg-white p-4 shadow-sm">
                <QRCodeSVG
                  value={appDownloadUrl}
                  size={200}
                  level="M"
                  includeMargin={false}
                  bgColor="#FFFFFF"
                  fgColor="#111111"
                />
              </div>
            </div>

            <p className="text-[11px] text-center text-muted-foreground break-all px-2">
              {appDownloadUrl}
            </p>
            {(appDownloadUrl.includes('localhost') || appDownloadUrl.includes('127.0.0.1')) && (
              <p className="text-[11px] text-amber-600 dark:text-amber-400 text-center leading-relaxed px-2">
                Estás en localhost: para instalar desde tu teléfono, abre esta página
                usando la IP local de este equipo o el dominio público y vuelve a escanear el QR.
              </p>
            )}

            <div className="flex flex-col sm:flex-row gap-2">
              <Button asChild className="flex-1 gap-2">
                <a href={appDownloadUrl} download="kogniboard.apk">
                  <Download className="h-4 w-4" />
                  Descargar APK
                </a>
              </Button>
              <Button
                variant="outline"
                className="flex-1"
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(appDownloadUrl);
                    toast.success('Enlace copiado');
                  } catch {
                    toast.error('No se pudo copiar el enlace');
                  }
                }}
              >
                Copiar enlace
              </Button>
            </div>

            <p className="text-[11px] text-muted-foreground leading-relaxed">
              Nota: Android puede pedirte permitir la instalación desde esta fuente
              (ajuste de &quot;Instalar apps desconocidas&quot;). La descarga sirve el
              APK actual de KogniBoard.
            </p>
          </div>
        </DialogContent>
      </Dialog>

      {/* Modal: API key de ElevenLabs (voz) */}
      <ElevenLabsSettingsModal
        open={elevenlabsSettingsOpen}
        onClose={() => setElevenlabsSettingsOpen(false)}
        onSaved={loadData}
      />

      {/* Modal: Compartir Equipo */}
      <ShareCompanyModal
        open={shareModalOpen}
        onClose={() => setShareModalOpen(false)}
        company={selectedCompany}
        onSharesChanged={loadData}
      />

      {/* Modal: Google Meet (Calendar API + Bot Self-Hosted) */}
      {selectedCompany && (
        <GoogleMeetModal
          open={meetModalOpen}
          onOpenChange={setMeetModalOpen}
          company={selectedCompany}
          onOpenMeetingRoom={(meeting) => setActiveMeeting(meeting)}
          onSummaryGenerated={(summary) => {
            setSavedActaPath(null);
            setLastSummary(summary);
            loadMeetings(selectedCompany.id);
          }}
        />
      )}
    </div>
  );
};
