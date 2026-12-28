'use client';
import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Badge } from '@/components/ui/badge';
import { ScrollArea } from '@/components/ui/scroll-area';
import {
  Folder,
  Inbox,
  Mail,
  MailOpen,
  RefreshCw,
  Settings,
  Sparkles,
  Send,
  PenSquare,
  FileEdit,
  Trash2,
  ShieldAlert,
  Star,
  Archive,
  ChevronLeft,
  ChevronRight,
  Layers,
  AlertTriangle,
  Search,
  X,
  Reply,
  Brain,
  Loader2,
  Paperclip,
  Copy,
  Check,
  CheckSquare,
} from 'lucide-react';
import { EmailSettingsModal, type EmailAccountConfig } from './EmailSettingsModal';
import { EmailComposeModal } from './EmailComposeModal';
import { SafeHtmlViewer } from './SafeHtmlViewer';
import { InlineMarkdownRenderer } from './InlineMarkdownRenderer';
import { useWorkspace } from '@/contexts/WorkspaceContext';
import apiClient from '@/lib/api';
import { toast } from 'sonner';

interface AccountErrorItem {
  config_id: string;
  label: string;
  error: string;
}

const AVATAR_PALETTE = [
  'bg-sky-500/15 text-sky-600 dark:text-sky-300 border-sky-500/25',
  'bg-indigo-500/15 text-indigo-600 dark:text-indigo-300 border-indigo-500/25',
  'bg-emerald-500/15 text-emerald-600 dark:text-emerald-300 border-emerald-500/25',
  'bg-amber-500/15 text-amber-600 dark:text-amber-300 border-amber-500/25',
  'bg-rose-500/15 text-rose-600 dark:text-rose-300 border-rose-500/25',
  'bg-violet-500/15 text-violet-600 dark:text-violet-300 border-violet-500/25',
];

function isAccountReady(cfg: EmailAccountConfig): boolean {
  if (cfg.provider === 'google') {
    return Boolean(cfg.has_google_oauth);
  }
  return Boolean(cfg.imap_server && cfg.imap_user && cfg.has_imap_password);
}

function getFolderIcon(folderName: string) {
  const lower = folderName.toLowerCase();
  if (lower === 'inbox' || lower.endsWith('/inbox')) return Inbox;
  if (lower.includes('sent') || lower.includes('enviado')) return Send;
  if (lower.includes('draft') || lower.includes('borrador')) return FileEdit;
  if (lower.includes('trash') || lower.includes('papelera') || lower.includes('bin')) return Trash2;
  if (lower.includes('spam') || lower.includes('junk')) return ShieldAlert;
  if (lower.includes('star') || lower.includes('destacado')) return Star;
  if (lower.includes('all mail') || lower.includes('todos') || lower.includes('archive') || lower.includes('archivo')) {
    return Archive;
  }
  return Folder;
}

function formatFolderLabel(folderName: string): string {
  const cleaned = folderName.replace(/^\[Gmail\]\//i, '').trim();
  if (cleaned.toUpperCase() === 'INBOX') return 'Recibidos';
  return cleaned || folderName;
}

function parseSenderName(fromRaw: string): string {
  if (!fromRaw) return 'Desconocido';
  const beforeAngle = fromRaw.split('<')[0].replace(/^"|"$/g, '').trim();
  return beforeAngle || fromRaw.trim();
}

function getInitials(name: string): string {
  const parts = name.replace(/[^a-zA-ZáéíóúÁÉÍÓÚñÑ0-9\s]/g, ' ').trim().split(/\s+/);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  return (parts[0]?.slice(0, 2) || '?').toUpperCase();
}

function getAvatarColorClass(seed: string): string {
  let hash = 0;
  for (let i = 0; i < seed.length; i++) {
    hash = (hash * 31 + seed.charCodeAt(i)) | 0;
  }
  return AVATAR_PALETTE[Math.abs(hash) % AVATAR_PALETTE.length];
}

function formatRelativeEmailDate(rawDate?: string, isoTimestamp?: string): string {
  const parsed = isoTimestamp ? new Date(isoTimestamp) : rawDate ? new Date(rawDate) : null;
  if (!parsed || Number.isNaN(parsed.getTime()) || parsed.getFullYear() <= 1971) {
    return rawDate?.split(',')[1]?.split('+')[0]?.trim() || rawDate || '';
  }

  const now = new Date();
  const isSameDay =
    parsed.getDate() === now.getDate() &&
    parsed.getMonth() === now.getMonth() &&
    parsed.getFullYear() === now.getFullYear();

  if (isSameDay) {
    return parsed.toLocaleTimeString('es-ES', { hour: '2-digit', minute: '2-digit' });
  }

  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  const isYesterday =
    parsed.getDate() === yesterday.getDate() &&
    parsed.getMonth() === yesterday.getMonth() &&
    parsed.getFullYear() === yesterday.getFullYear();

  if (isYesterday) return 'Ayer';

  if (parsed.getFullYear() === now.getFullYear()) {
    return parsed.toLocaleDateString('es-ES', { day: 'numeric', month: 'short' });
  }

  return parsed.toLocaleDateString('es-ES', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
  });
}

function formatBytes(bytes?: number): string {
  if (!bytes || bytes <= 0) return '';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function EmailInboxView() {
  const { currentWorkspace } = useWorkspace();
  const [configs, setConfigs] = useState<EmailAccountConfig[]>([]);
  const [selectedAccountId, setSelectedAccountId] = useState<string>('all');
  const [folders, setFolders] = useState<string[]>(['INBOX']);
  const [activeFolder, setActiveFolder] = useState('INBOX');
  const PAGE_SIZE = 40;
  const [messages, setMessages] = useState<any[]>([]);
  const [page, setPage] = useState(1);
  const [hasMore, setHasMore] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [accountErrors, setAccountErrors] = useState<AccountErrorItem[]>([]);
  const [selectedMsg, setSelectedMsg] = useState<any | null>(null);
  const [msgDetail, setMsgDetail] = useState<any | null>(null);
  const [isLoadingMails, setIsLoadingMails] = useState(false);
  const [aiSummary, setAiSummary] = useState('');
  const [isSummarizing, setIsSummarizing] = useState(false);
  const [isCreatingTask, setIsCreatingTask] = useState(false);
  const [copiedSummary, setCopiedSummary] = useState(false);

  const [isSettingsOpen, setIsSettingsOpen] = useState(false);
  const [isComposeOpen, setIsComposeOpen] = useState(false);
  const [isReplyMode, setIsReplyMode] = useState(false);
  const [activeView, setActiveView] = useState<'folders' | 'list' | 'viewer'>('folders');
  const [isCheckingConfig, setIsCheckingConfig] = useState(true);
  const [isConfigured, setIsConfigured] = useState(false);

  const anyAutonomousActive = useMemo(
    () => configs.some(c => c.allow_agent_autonomous_send),
    [configs]
  );

  const filteredMessages = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return messages;
    return messages.filter(m => {
      const subject = (m.subject || '').toLowerCase();
      const from = (m.from || '').toLowerCase();
      const label = (m.account_label || '').toLowerCase();
      return subject.includes(q) || from.includes(q) || label.includes(q);
    });
  }, [messages, searchQuery]);

  const loadFolders = useCallback(async (accountSelector: string) => {
    if (accountSelector === 'all') {
      setFolders(['INBOX']);
      return;
    }
    try {
      const res = await apiClient.get(
        `/api/email/folders?config_id=${encodeURIComponent(accountSelector)}`
      );
      if (res.data.folders && res.data.folders.length > 0) {
        setFolders(res.data.folders);
      } else {
        setFolders(['INBOX']);
      }
    } catch (err) {
      console.error(err);
      setFolders(['INBOX']);
    }
  }, []);

  const loadMails = useCallback(async (accountSelector: string, folder: string, pageNum: number = 1) => {
    setIsLoadingMails(true);
    try {
      const offset = (pageNum - 1) * PAGE_SIZE;
      const res = await apiClient.get(
        `/api/email/messages?config_id=${encodeURIComponent(accountSelector)}&folder=${encodeURIComponent(folder)}&limit=${PAGE_SIZE}&offset=${offset}`
      );
      const fetched = res.data.messages || [];
      setMessages(fetched);
      setPage(pageNum);
      setHasMore(
        typeof res.data.has_more === 'boolean'
          ? res.data.has_more
          : fetched.length === PAGE_SIZE
      );
      setAccountErrors(res.data.account_errors || []);
      setSelectedMsg(null);
      setMsgDetail(null);
      setAiSummary('');
    } catch (err) {
      console.error(err);
      toast.error('Error al cargar la bandeja de entrada.');
    } finally {
      setIsLoadingMails(false);
    }
  }, []);

  const checkConfigsAndLoad = useCallback(async () => {
    setIsCheckingConfig(true);
    try {
      const res = await apiClient.get('/api/email/configs');
      const list: EmailAccountConfig[] = res.data?.configs || [];
      setConfigs(list);
      const ready = list.some(isAccountReady);
      setIsConfigured(ready);

      if (ready) {
        let nextAccount = selectedAccountId;
        if (nextAccount !== 'all' && !list.some(c => c.id === nextAccount)) {
          nextAccount = list.length > 1 ? 'all' : list[0].id;
          setSelectedAccountId(nextAccount);
        }
        const targetFolder = nextAccount === 'all' ? 'INBOX' : activeFolder;
        if (nextAccount === 'all' && activeFolder !== 'INBOX') {
          setActiveFolder('INBOX');
        }
        await loadFolders(nextAccount);
        await loadMails(nextAccount, targetFolder, 1);
      } else {
        setMessages([]);
        setPage(1);
        setHasMore(false);
        setAccountErrors([]);
        setSelectedMsg(null);
        setMsgDetail(null);
      }
    } catch (err) {
      console.error(err);
      setIsConfigured(false);
    } finally {
      setIsCheckingConfig(false);
    }
  }, [activeFolder, loadFolders, loadMails, selectedAccountId]);

  useEffect(() => {
    checkConfigsAndLoad();
  }, []);

  const handleSelectAccount = async (accountId: string) => {
    setSelectedAccountId(accountId);
    const nextFolder = 'INBOX';
    setActiveFolder(nextFolder);
    setSearchQuery('');
    setActiveView('list');
    await loadFolders(accountId);
    await loadMails(accountId, nextFolder, 1);
  };

  const handleSelectFolder = async (folder: string) => {
    setActiveFolder(folder);
    setSearchQuery('');
    setActiveView('list');
    await loadMails(selectedAccountId, folder, 1);
  };

  const handlePageChange = async (nextPage: number) => {
    if (nextPage < 1 || isLoadingMails) return;
    await loadMails(selectedAccountId, activeFolder, nextPage);
  };

  const selectMessage = async (msg: any) => {
    setSelectedMsg(msg);
    setMsgDetail(null);
    setAiSummary('');
    setActiveView('viewer');
    try {
      const cfgQuery = msg.config_id ? `&config_id=${encodeURIComponent(msg.config_id)}` : '';
      const res = await apiClient.get(
        `/api/email/messages/${msg.uid}?folder=${encodeURIComponent(activeFolder)}${cfgQuery}`
      );
      setMsgDetail(res.data);
    } catch (err) {
      console.error(err);
      toast.error('No se pudo abrir el mensaje.');
    }
  };

  const handleSummarize = async () => {
    if (!selectedMsg) return;
    setIsSummarizing(true);
    try {
      const cfgQuery = selectedMsg.config_id
        ? `&config_id=${encodeURIComponent(selectedMsg.config_id)}`
        : '';
      const res = await apiClient.post(
        `/api/email/messages/${selectedMsg.uid}/ai-summarize?folder=${encodeURIComponent(activeFolder)}${cfgQuery}`
      );
      setAiSummary(res.data.summary);
    } catch (err) {
      console.error(err);
      toast.error('No se pudo generar el resumen.');
    } finally {
      setIsSummarizing(false);
    }
  };

  const handleCopySummary = async () => {
    if (!aiSummary) return;
    try {
      await navigator.clipboard.writeText(aiSummary);
      setCopiedSummary(true);
      toast.success('Resumen copiado al portapapeles.');
      setTimeout(() => setCopiedSummary(false), 2000);
    } catch {
      toast.error('No se pudo copiar el resumen.');
    }
  };

  const handleSaveToNotes = async () => {
    if (!msgDetail) return;
    try {
      await apiClient.post('/api/notes', {
        titulo: `Email: ${msgDetail.subject}`,
        contenido: `Remitente: ${msgDetail.from}\nFecha: ${msgDetail.date}\n\n${msgDetail.text}`,
      });
      toast.success('Correo guardado en Notas e indexado en el Cerebro de KAI.');
    } catch (err) {
      console.error(err);
      toast.error('No se pudo guardar la nota.');
    }
  };

  const handleCreateTaskFromEmail = async () => {
    if (!msgDetail) return;
    setIsCreatingTask(true);
    try {
      const header = `[Correo] ${msgDetail.subject || 'Sin Asunto'} — De: ${msgDetail.from || 'Desconocido'}`;
      let excerpt = '';
      if (aiSummary && aiSummary.trim()) {
        excerpt = aiSummary.replace(/\n{2,}/g, '\n').trim().slice(0, 320);
      } else if (msgDetail.text && msgDetail.text.trim()) {
        excerpt = msgDetail.text.replace(/\s+/g, ' ').trim().slice(0, 300);
      }
      const description = excerpt ? `${header}\n${excerpt}` : header;

      await apiClient.post('/api/tasks', {
        description,
        status: 'Pendiente',
        is_completed: false,
        workspace_id: currentWorkspace?.id ?? null,
      });
      toast.success('Tarea creada en tu Agenda a partir del correo');
    } catch (err) {
      console.error(err);
      toast.error('No se pudo crear la tarea desde el correo.');
    } finally {
      setIsCreatingTask(false);
    }
  };

  if (!isCheckingConfig && !isConfigured) {
    return (
      <div className="flex h-[calc(100vh-4.5rem)] w-full items-center justify-center px-4">
        <div className="max-w-md w-full bg-card/60 backdrop-blur-xl border border-border/50 rounded-2xl p-8 text-center flex flex-col items-center gap-4 shadow-sm">
          <div className="h-14 w-14 rounded-2xl bg-primary/10 border border-primary/20 text-primary flex items-center justify-center">
            <Mail className="h-7 w-7" />
          </div>
          <div className="space-y-1.5">
            <h2 className="text-lg font-bold tracking-tight text-foreground">
              Conecta tu primer correo
            </h2>
            <p className="text-sm text-muted-foreground leading-relaxed">
              Vincula Gmail con OAuth2 o conecta tus servidores IMAP/SMTP para gestionar todas tus bandejas en un solo lugar con asistencia de KAI.
            </p>
          </div>
          <Button
            onClick={() => setIsSettingsOpen(true)}
            className="rounded-xl gap-2 px-6 mt-2 text-white bg-[linear-gradient(135deg,hsl(220_100%_60%)_0%,hsl(200_100%_50%)_100%)] hover:opacity-95 shadow-sm"
          >
            <Settings className="h-4 w-4" />
            Configurar correo
          </Button>
        </div>

        <EmailSettingsModal
          isOpen={isSettingsOpen}
          onClose={() => setIsSettingsOpen(false)}
          onSaved={checkConfigsAndLoad}
        />
      </div>
    );
  }

  return (
    <div className="flex h-[calc(100vh-4.5rem)] w-full gap-3.5 overflow-hidden px-3 py-2 lg:pl-0 lg:pr-3">
      {/* Panel 1: Cuentas y Carpetas */}
      <aside
        className={`${
          activeView === 'folders' ? 'flex' : 'hidden'
        } lg:flex w-full lg:w-64 bg-card/60 backdrop-blur-xl border border-border/50 p-3.5 rounded-2xl shadow-sm flex-col gap-3 shrink-0`}
      >
        <Button
          onClick={() => {
            setIsReplyMode(false);
            setIsComposeOpen(true);
          }}
          className="w-full rounded-xl h-10 gap-2 font-semibold text-xs text-white bg-[linear-gradient(135deg,hsl(220_100%_60%)_0%,hsl(200_100%_50%)_100%)] hover:opacity-95 shadow-sm transition-opacity"
        >
          <PenSquare className="h-4 w-4" />
          Redactar
        </Button>

        {/* Sección Cuentas */}
        <div className="space-y-1">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground px-2 py-0.5">
            Cuentas
          </p>
          <Button
            variant={selectedAccountId === 'all' ? 'secondary' : 'ghost'}
            onClick={() => handleSelectAccount('all')}
            className="w-full justify-between rounded-xl h-9 px-2.5 text-xs font-medium"
          >
            <span className="flex items-center gap-2 truncate">
              <Layers className="h-3.5 w-3.5 text-primary shrink-0" />
              <span className="truncate">Todas las cuentas</span>
            </span>
            <Badge variant="outline" className="text-[10px] px-1.5 py-0 h-4 shrink-0 border-border/60">
              {configs.length}
            </Badge>
          </Button>

          <div className="space-y-0.5 max-h-44 overflow-y-auto pr-0.5">
            {configs.map(cfg => (
              <Button
                key={cfg.id}
                variant={selectedAccountId === cfg.id ? 'secondary' : 'ghost'}
                onClick={() => handleSelectAccount(cfg.id)}
                className="w-full justify-between rounded-xl h-auto py-1.5 px-2.5 text-left"
              >
                <div className="flex items-center gap-2 min-w-0">
                  <span
                    className="h-2.5 w-2.5 rounded-full shrink-0"
                    style={{ backgroundColor: cfg.color || '#00aaff' }}
                  />
                  <div className="min-w-0">
                    <div className="text-xs font-medium text-foreground truncate">{cfg.label}</div>
                    {(cfg.imap_user || cfg.smtp_user) && (
                      <div className="text-[10px] text-muted-foreground truncate">
                        {cfg.imap_user || cfg.smtp_user}
                      </div>
                    )}
                  </div>
                </div>
                <Badge
                  variant="outline"
                  className="text-[9px] px-1.5 py-0 h-4 uppercase shrink-0 ml-1 border-border/60 text-muted-foreground"
                >
                  {cfg.provider === 'google' ? 'Gmail' : 'IMAP'}
                </Badge>
              </Button>
            ))}
          </div>
        </div>

        <div className="border-t border-border/50" />

        {/* Sección Carpetas */}
        <div className="flex-1 flex flex-col min-h-0 space-y-1">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground px-2 py-0.5">
            Carpetas
          </p>
          <ScrollArea className="flex-1">
            <div className="space-y-0.5 pr-1">
              {folders.map(f => {
                const FolderIcon = getFolderIcon(f);
                return (
                  <Button
                    key={f}
                    variant={activeFolder === f ? 'secondary' : 'ghost'}
                    onClick={() => handleSelectFolder(f)}
                    className="w-full justify-start rounded-xl h-8 px-2.5 gap-2.5 font-normal text-xs"
                  >
                    <FolderIcon className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                    <span className="truncate">{formatFolderLabel(f)}</span>
                  </Button>
                );
              })}
            </div>
          </ScrollArea>
        </div>

        {/* Footer del Panel 1 */}
        <div className="pt-2 border-t border-border/50 space-y-2 mt-auto">
          {anyAutonomousActive && (
            <div className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl bg-primary/10 border border-primary/20 text-[11px] text-primary font-medium">
              <Sparkles className="h-3 w-3 shrink-0" />
              <span className="truncate">Autonomía KAI activa</span>
            </div>
          )}
          <Button
            variant="ghost"
            onClick={() => setIsSettingsOpen(true)}
            className="w-full justify-start rounded-xl h-8 px-2.5 gap-2 text-xs text-muted-foreground hover:text-foreground"
          >
            <Settings className="h-3.5 w-3.5" />
            <span>Configuración de cuentas</span>
          </Button>
        </div>
      </aside>

      {/* Panel 2: Lista de Correos con Búsqueda Instantánea */}
      <section
        className={`${
          activeView === 'list' ? 'flex' : 'hidden'
        } lg:flex w-full lg:w-[340px] xl:w-[380px] bg-card/60 backdrop-blur-xl border border-border/50 rounded-2xl shadow-sm flex-col overflow-hidden shrink-0`}
      >
        {/* Cabecera sticky */}
        <div className="p-3.5 border-b border-border/50 space-y-2.5 bg-card/40 shrink-0">
          <div className="flex justify-between items-center gap-2">
            <div className="flex items-center gap-2 min-w-0">
              <Button
                size="icon"
                variant="ghost"
                onClick={() => setActiveView('folders')}
                className="lg:hidden h-7 w-7 rounded-lg shrink-0"
              >
                <ChevronLeft className="h-4 w-4 text-muted-foreground" />
              </Button>
              <h2 className="font-bold text-sm tracking-tight text-foreground truncate">
                {selectedAccountId === 'all' ? 'Bandeja Unificada' : formatFolderLabel(activeFolder)}
              </h2>
              <Badge variant="secondary" className="text-[10px] px-1.5 py-0 h-4 shrink-0">
                {filteredMessages.length}
              </Badge>
            </div>
            <Button
              size="icon"
              variant="ghost"
              onClick={() => loadMails(selectedAccountId, activeFolder, page)}
              disabled={isLoadingMails}
              className="h-7 w-7 rounded-lg shrink-0"
              title="Actualizar correos"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 text-muted-foreground ${isLoadingMails ? 'animate-spin' : ''}`}
              />
            </Button>
          </div>

          {/* Barra de búsqueda instantánea */}
          <div className="relative">
            <Search className="h-3.5 w-3.5 text-muted-foreground absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
            <Input
              value={searchQuery}
              onChange={e => setSearchQuery(e.target.value)}
              placeholder="Buscar por asunto, remitente o cuenta..."
              className="h-8 pl-8 pr-7 text-xs rounded-xl bg-muted/40 border-border/40 focus-visible:ring-1"
            />
            {searchQuery && (
              <button
                type="button"
                onClick={() => setSearchQuery('')}
                className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
                aria-label="Limpiar búsqueda"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        </div>

        {/* Banner no bloqueante de errores parciales */}
        {accountErrors.length > 0 && (
          <div className="px-3.5 py-2 bg-amber-500/10 border-b border-amber-500/20 text-[11px] text-amber-700 dark:text-amber-300 flex items-start gap-2 shrink-0">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
            <div className="flex-1 min-w-0 leading-snug">
              <span className="font-semibold">Error en: </span>
              {accountErrors.map(e => e.label).join(', ')}
              <button
                type="button"
                onClick={() => setIsSettingsOpen(true)}
                className="underline ml-1.5 font-medium"
              >
                Configurar
              </button>
            </div>
          </div>
        )}

        {/* Lista / Skeletons / Empty states */}
        <ScrollArea className="flex-1">
          {isLoadingMails ? (
            <div className="divide-y divide-border/30">
              {Array.from({ length: 6 }).map((_, idx) => (
                <div key={idx} className="p-3.5 flex items-start gap-3 animate-pulse">
                  <div className="h-8 w-8 rounded-full bg-muted shrink-0" />
                  <div className="flex-1 space-y-2">
                    <div className="flex justify-between gap-2">
                      <div className="h-3 w-28 rounded bg-muted" />
                      <div className="h-2.5 w-10 rounded bg-muted" />
                    </div>
                    <div className="h-3 w-4/5 rounded bg-muted" />
                    <div className="h-4 w-20 rounded-full bg-muted/70" />
                  </div>
                </div>
              ))}
            </div>
          ) : filteredMessages.length === 0 ? (
            <div className="flex flex-col items-center justify-center text-center px-6 py-14 gap-2 text-muted-foreground">
              <div className="p-3 rounded-2xl bg-muted/50">
                <Inbox className="h-5 w-5 opacity-70" />
              </div>
              <p className="text-xs font-medium text-foreground">
                {searchQuery ? 'Sin resultados para tu búsqueda' : 'Esta carpeta está vacía'}
              </p>
              <p className="text-[11px] text-muted-foreground">
                {searchQuery
                  ? 'Prueba con otro término o limpia el filtro.'
                  : 'Cuando recibas nuevos mensajes aparecerán aquí.'}
              </p>
            </div>
          ) : (
            <div className="divide-y divide-border/30">
              {filteredMessages.map(msg => {
                const msgKey = `${msg.config_id || 'default'}-${msg.uid}`;
                const isSelected =
                  selectedMsg?.uid === msg.uid && selectedMsg?.config_id === msg.config_id;
                const senderName = parseSenderName(msg.from);
                const acctColor = msg.account_color || '#00aaff';

                return (
                  <div
                    key={msgKey}
                    onClick={() => selectMessage(msg)}
                    className={`p-3.5 cursor-pointer transition-colors flex items-start gap-3 hover:bg-accent/40 ${
                      isSelected ? 'bg-primary/10 border-l-2 border-primary' : 'border-l-2 border-transparent'
                    }`}
                  >
                    <div
                      className={`h-8 w-8 rounded-full border text-[11px] font-semibold flex items-center justify-center shrink-0 mt-0.5 ${getAvatarColorClass(
                        senderName
                      )}`}
                    >
                      {getInitials(senderName)}
                    </div>
                    <div className="flex-1 min-w-0 space-y-1">
                      <div className="flex justify-between items-baseline gap-2">
                        <span className="font-semibold text-xs text-foreground truncate">
                          {senderName}
                        </span>
                        <span className="text-[10px] text-muted-foreground shrink-0">
                          {formatRelativeEmailDate(msg.date, msg.timestamp)}
                        </span>
                      </div>
                      <h4 className="text-xs text-foreground/90 font-medium line-clamp-1">
                        {msg.subject || '(Sin asunto)'}
                      </h4>
                      {msg.account_label && (
                        <div className="pt-0.5">
                          <span
                            className="inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[10px] font-medium border max-w-full"
                            style={{
                              backgroundColor: `${acctColor}18`,
                              borderColor: `${acctColor}40`,
                              color: acctColor,
                            }}
                          >
                            <span
                              className="h-1.5 w-1.5 rounded-full shrink-0"
                              style={{ backgroundColor: acctColor }}
                            />
                            <span className="truncate max-w-[120px]">{msg.account_label}</span>
                          </span>
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </ScrollArea>

        {/* Controles de paginación */}
        {(page > 1 || hasMore) && (
          <div className="px-3 py-2 border-t border-border/50 bg-card/40 flex items-center justify-between gap-2 shrink-0">
            <Button
              size="sm"
              variant="ghost"
              onClick={() => handlePageChange(page - 1)}
              disabled={page <= 1 || isLoadingMails}
              className="h-7 px-2 text-xs rounded-lg gap-1"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
              Anterior
            </Button>
            <span className="text-[11px] text-muted-foreground font-medium tabular-nums">
              Página {page}
            </span>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => handlePageChange(page + 1)}
              disabled={!hasMore || isLoadingMails}
              className="h-7 px-2 text-xs rounded-lg gap-1"
            >
              Siguiente
              <ChevronRight className="h-3.5 w-3.5" />
            </Button>
          </div>
        )}
      </section>

      {/* Panel 3: Visor de Correo + Copiloto KAI */}
      <main
        className={`${
          activeView === 'viewer' ? 'flex' : 'hidden'
        } lg:flex flex-1 min-w-0 w-full bg-card/60 backdrop-blur-xl border border-border/50 rounded-2xl shadow-sm flex-col overflow-hidden`}
      >
        {selectedMsg ? (
          msgDetail ? (
            <div className="flex-1 flex flex-col overflow-hidden">
              {/* Cabecera editorial */}
              <div className="p-4 lg:p-5 border-b border-border/50 bg-card/40 space-y-3.5 shrink-0">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-start gap-2 min-w-0 flex-1">
                    <Button
                      size="icon"
                      variant="ghost"
                      onClick={() => setActiveView('list')}
                      className="lg:hidden h-8 w-8 rounded-lg shrink-0"
                    >
                      <ChevronLeft className="h-4 w-4 text-muted-foreground" />
                    </Button>
                    <h1 className="text-lg font-bold tracking-tight text-foreground leading-snug break-words">
                      {msgDetail.subject || '(Sin asunto)'}
                    </h1>
                  </div>
                  <div className="flex items-center gap-1.5 shrink-0">
                    <Button
                      size="sm"
                      onClick={() => {
                        setIsReplyMode(true);
                        setIsComposeOpen(true);
                      }}
                      className="h-8 rounded-xl px-3 text-xs gap-1.5 text-white bg-[linear-gradient(135deg,hsl(220_100%_60%)_0%,hsl(200_100%_50%)_100%)] hover:opacity-95"
                    >
                      <Reply className="h-3.5 w-3.5" />
                      <span className="hidden sm:inline">Responder</span>
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={handleSummarize}
                      disabled={isSummarizing}
                      className="h-8 rounded-xl px-3 text-xs gap-1.5 border-primary/30 bg-primary/5 text-primary hover:bg-primary/10"
                    >
                      {isSummarizing ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      ) : (
                        <Sparkles className="h-3.5 w-3.5" />
                      )}
                      <span className="hidden xl:inline">
                        {isSummarizing ? 'Resumiendo...' : 'Resumir con KAI'}
                      </span>
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={handleSaveToNotes}
                      className="h-8 rounded-xl px-3 text-xs gap-1.5 border-border/60"
                      title="Guardar en el Cerebro de KAI"
                    >
                      <Brain className="h-3.5 w-3.5 text-muted-foreground" />
                      <span className="hidden xl:inline">Guardar en Cerebro</span>
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={handleCreateTaskFromEmail}
                      disabled={isCreatingTask}
                      className="h-8 rounded-xl px-3 text-xs gap-1.5 border-border/60"
                      title="Crear tarea desde este correo"
                    >
                      {isCreatingTask ? (
                        <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" />
                      ) : (
                        <CheckSquare className="h-3.5 w-3.5 text-muted-foreground" />
                      )}
                      <span className="hidden xl:inline">Crear tarea</span>
                    </Button>
                  </div>
                </div>

                {/* Metadata del remitente + pill cuenta */}
                <div className="flex items-center justify-between gap-3 flex-wrap">
                  <div className="flex items-center gap-3 min-w-0">
                    <div
                      className={`h-9 w-9 rounded-full border text-xs font-semibold flex items-center justify-center shrink-0 ${getAvatarColorClass(
                        parseSenderName(msgDetail.from)
                      )}`}
                    >
                      {getInitials(parseSenderName(msgDetail.from))}
                    </div>
                    <div className="min-w-0">
                      <p className="text-xs font-semibold text-foreground truncate">
                        {msgDetail.from}
                      </p>
                      <p className="text-[11px] text-muted-foreground truncate">
                        Para: {msgDetail.to || '-'}
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    {msgDetail.account_label && (
                      <span
                        className="inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11px] font-medium border"
                        style={{
                          backgroundColor: `${msgDetail.account_color || '#00aaff'}18`,
                          borderColor: `${msgDetail.account_color || '#00aaff'}40`,
                          color: msgDetail.account_color || '#00aaff',
                        }}
                      >
                        <span
                          className="h-1.5 w-1.5 rounded-full"
                          style={{ backgroundColor: msgDetail.account_color || '#00aaff' }}
                        />
                        {msgDetail.account_label}
                      </span>
                    )}
                    <span className="text-[11px] text-muted-foreground">
                      {formatRelativeEmailDate(msgDetail.date, msgDetail.timestamp)}
                    </span>
                  </div>
                </div>
              </div>

              {/* Bloque de Resumen Inteligente de KAI */}
              {aiSummary && (
                <div className="mx-4 mt-4 p-4 rounded-2xl border border-primary/25 bg-primary/5 space-y-2 shrink-0">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-primary text-xs font-bold uppercase tracking-wider">
                      <Sparkles className="h-3.5 w-3.5" />
                      Resumen de KAI
                    </div>
                    <div className="flex items-center gap-1">
                      <Button
                        size="icon"
                        variant="ghost"
                        onClick={handleCopySummary}
                        className="h-6 w-6 rounded-lg text-muted-foreground hover:text-foreground"
                        title="Copiar resumen"
                      >
                        {copiedSummary ? <Check className="h-3.5 w-3.5 text-emerald-500" /> : <Copy className="h-3.5 w-3.5" />}
                      </Button>
                      <Button
                        size="icon"
                        variant="ghost"
                        onClick={() => setAiSummary('')}
                        className="h-6 w-6 rounded-lg text-muted-foreground hover:text-foreground"
                        title="Cerrar resumen"
                      >
                        <X className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  </div>
                  <div className="text-xs text-foreground leading-relaxed space-y-1">
                    {aiSummary.split('\n').map((line, i) => (
                      <p key={i} className={line.trim() ? '' : 'h-1.5'}>
                        {line.trim() ? <InlineMarkdownRenderer content={line} /> : null}
                      </p>
                    ))}
                  </div>
                </div>
              )}

              {/* Barra de adjuntos */}
              {msgDetail.attachments && msgDetail.attachments.length > 0 && (
                <div className="mx-4 mt-3 flex items-center gap-2 flex-wrap shrink-0">
                  {msgDetail.attachments.map((att: any, idx: number) => (
                    <div
                      key={`${att.filename}-${idx}`}
                      className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-xl border border-border/50 bg-muted/40 text-xs text-foreground"
                    >
                      <Paperclip className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
                      <span className="font-medium truncate max-w-[180px]">{att.filename}</span>
                      {att.size ? (
                        <span className="text-[10px] text-muted-foreground">
                          ({formatBytes(att.size)})
                        </span>
                      ) : null}
                    </div>
                  ))}
                </div>
              )}

              {/* Cuerpo del mensaje */}
              <div className="flex-1 p-4 overflow-hidden">
                <SafeHtmlViewer htmlContent={msgDetail.html} />
              </div>
            </div>
          ) : (
            <div className="flex-1 p-6 space-y-4 animate-pulse">
              <div className="h-6 w-2/3 rounded-lg bg-muted" />
              <div className="flex items-center gap-3">
                <div className="h-9 w-9 rounded-full bg-muted" />
                <div className="space-y-1.5">
                  <div className="h-3 w-40 rounded bg-muted" />
                  <div className="h-2.5 w-28 rounded bg-muted" />
                </div>
              </div>
              <div className="h-[60%] w-full rounded-xl bg-muted/50" />
            </div>
          )
        ) : (
          <div className="flex-1 flex flex-col justify-center items-center text-center px-6 gap-3 relative">
            <Button
              size="icon"
              variant="ghost"
              onClick={() => setActiveView('list')}
              className="lg:hidden absolute top-4 left-4 h-8 w-8 rounded-lg"
            >
              <ChevronLeft className="h-4 w-4 text-muted-foreground" />
            </Button>
            <div className="bg-muted/50 p-4 rounded-2xl border border-border/40">
              <MailOpen className="h-8 w-8 text-muted-foreground/70" />
            </div>
            <div className="space-y-1">
              <h3 className="text-sm font-semibold text-foreground">Selecciona un correo</h3>
              <p className="text-xs text-muted-foreground max-w-xs">
                Elige un mensaje de la lista para leerlo, resumirlo con KAI o guardarlo en tu Cerebro.
              </p>
            </div>
          </div>
        )}
      </main>

      {/* Modales */}
      <EmailSettingsModal
        isOpen={isSettingsOpen}
        onClose={() => setIsSettingsOpen(false)}
        onSaved={checkConfigsAndLoad}
      />
      <EmailComposeModal
        isOpen={isComposeOpen}
        onClose={() => setIsComposeOpen(false)}
        accounts={configs}
        defaultConfigId={
          isReplyMode
            ? msgDetail?.config_id
            : selectedAccountId !== 'all'
            ? selectedAccountId
            : undefined
        }
        replyToUid={isReplyMode ? selectedMsg?.uid : undefined}
        originalSubject={isReplyMode ? msgDetail?.subject : undefined}
        originalBody={isReplyMode ? msgDetail?.text : undefined}
        originalFrom={isReplyMode ? msgDetail?.from : undefined}
      />
    </div>
  );
}
