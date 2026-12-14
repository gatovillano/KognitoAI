'use client';

import React, { useCallback, useEffect, useState } from 'react';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import {
  Calendar,
  CheckCircle2,
  Copy,
  ExternalLink,
  Link2,
  Loader2,
  PhoneOff,
  Play,
  RefreshCw,
  Settings2,
  Trash2,
  Unlink,
  Video,
  AlertCircle,
} from 'lucide-react';
import { toast } from 'sonner';
import apiClient from '@/lib/api';
import {
  BoardroomCompany,
  BoardroomMeeting,
  GoogleCalendarMeetEvent,
  GoogleMeetStatus,
  MeetSessionItem,
} from './types';

interface GoogleMeetModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  company: BoardroomCompany;
  onOpenMeetingRoom?: (meeting: BoardroomMeeting) => void;
  onSummaryGenerated?: (summary: { summary_markdown: string; created_tasks: any[] }) => void;
}

type ModalTab = 'create' | 'sessions' | 'setup';

export const GoogleMeetModal: React.FC<GoogleMeetModalProps> = ({
  open,
  onOpenChange,
  company,
  onOpenMeetingRoom,
  onSummaryGenerated,
}) => {
  const [tab, setTab] = useState<ModalTab>('create');
  const [status, setStatus] = useState<GoogleMeetStatus | null>(null);
  const [sessions, setSessions] = useState<MeetSessionItem[]>([]);
  const [calendarEvents, setCalendarEvents] = useState<GoogleCalendarMeetEvent[]>([]);
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  // Form: crear / unirse
  const [createViaCalendar, setCreateViaCalendar] = useState(false);
  const [title, setTitle] = useState(`Reunión ${company.name}`);
  const [agenda, setAgenda] = useState('');
  const [meetUrl, setMeetUrl] = useState('');
  const [attendeesText, setAttendeesText] = useState('');
  const [scheduledStart, setScheduledStart] = useState('');
  const [durationMinutes, setDurationMinutes] = useState(30);
  const [botDisplayName, setBotDisplayName] = useState(`${company.name} (Agentes IA)`);
  const [joinNow, setJoinNow] = useState(true);
  const [autoJoin, setAutoJoin] = useState(true);

  // Form: OAuth setup
  const [clientId, setClientId] = useState('');
  const [clientSecret, setClientSecret] = useState('');
  const [savingOAuth, setSavingOAuth] = useState(false);

  const loadAll = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const [stResp, sessResp] = await Promise.all([
        apiClient.get('/api/kogniboard/meet/status'),
        apiClient.get(`/api/kogniboard/companies/${company.id}/meet-sessions`),
      ]);
      const st: GoogleMeetStatus = stResp.data;
      setStatus(st);
      setSessions(sessResp.data || []);
      if (st.google_client_id && !clientId) {
        setClientId(st.google_client_id);
      }
      if (st.connected) {
        setCreateViaCalendar((prev) => prev || !meetUrl);
        if (!silent) {
          try {
            const evResp = await apiClient.get('/api/kogniboard/meet/calendar-events');
            setCalendarEvents(evResp.data?.events || []);
          } catch {
            setCalendarEvents([]);
          }
        }
      } else {
        setCalendarEvents([]);
      }
    } catch (err: any) {
      if (!silent) {
        toast.error(err?.response?.data?.detail || 'No se pudo cargar el estado de Google Meet');
      }
    } finally {
      if (!silent) setLoading(false);
    }
  }, [company.id, clientId, meetUrl]);

  useEffect(() => {
    if (open) {
      setTitle(`Reunión ${company.name}`);
      setBotDisplayName(`${company.name} (Agentes IA)`);
      loadAll();
    }
  }, [open, company.name, loadAll]);

  // Auto-actualizar estado en vivo mientras hay sesiones uniéndose, esperando admisión o en llamada
  useEffect(() => {
    if (!open) return;
    const hasLiveSession = sessions.some(
      (s) => s.status === 'joining' || s.status === 'waiting_admission' || s.status === 'in_call'
    );
    if (!hasLiveSession) return;
    const intervalId = window.setInterval(() => {
      loadAll(true);
    }, 3000);
    return () => window.clearInterval(intervalId);
  }, [open, sessions, loadAll]);

  // Escuchar notificación del popup OAuth cuando el usuario autoriza Google
  useEffect(() => {
    const onMessage = (ev: MessageEvent) => {
      if (ev.data?.type === 'kogniboard_google_meet_connected') {
        toast.success('Google Calendar + Meet conectado correctamente');
        loadAll();
      }
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [loadAll]);

  const handleSaveOAuth = async () => {
    if (!clientId.trim() || !clientSecret.trim()) {
      toast.error('Ingresa Client ID y Client Secret de Google Cloud Console');
      return;
    }
    setSavingOAuth(true);
    try {
      await apiClient.put('/api/kogniboard/meet/oauth/config', {
        google_client_id: clientId.trim(),
        google_client_secret: clientSecret.trim(),
      });
      setClientSecret('');
      toast.success('Credenciales Google OAuth guardadas (cifradas)');
      await loadAll();
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Error guardando credenciales');
    } finally {
      setSavingOAuth(false);
    }
  };

  const handleConnectGoogle = async () => {
    try {
      const resp = await apiClient.get('/api/kogniboard/meet/oauth/url');
      const authUrl: string = resp.data?.auth_url;
      if (!authUrl) throw new Error('No se recibió auth_url');
      window.open(authUrl, 'kogniboard_google_oauth', 'width=540,height=680');
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'No se pudo iniciar OAuth con Google');
    }
  };

  const handleDisconnectGoogle = async () => {
    try {
      await apiClient.delete('/api/kogniboard/meet/oauth');
      toast.success('Cuenta de Google desconectada');
      await loadAll();
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Error desconectando Google');
    }
  };

  const handleCreateSession = async () => {
    if (!title.trim()) {
      toast.error('Ingresa un título para la reunión');
      return;
    }
    if (!createViaCalendar && !meetUrl.trim()) {
      toast.error('Pega un enlace de Google Meet o activa "Crear sala con Google Calendar"');
      return;
    }
    setSubmitting(true);
    try {
      const attendees = attendeesText
        .split(/[,;\n]+/)
        .map((s) => s.trim())
        .filter(Boolean);

      const payload: Record<string, any> = {
        title: title.trim(),
        agenda: agenda.trim(),
        create_calendar_event: createViaCalendar,
        meet_url: createViaCalendar ? undefined : meetUrl.trim(),
        duration_minutes: durationMinutes,
        attendees,
        bot_display_name: botDisplayName.trim() || `${company.name} (Agentes IA)`,
        join_now: joinNow,
        auto_join: autoJoin,
      };
      if (scheduledStart) {
        payload.scheduled_start = new Date(scheduledStart).toISOString();
      }

      const resp = await apiClient.post(
        `/api/kogniboard/companies/${company.id}/meet-sessions`,
        payload
      );
      const created: MeetSessionItem = resp.data;
      toast.success(
        joinNow
          ? 'Reunión lista: los agentes se están uniendo a Google Meet'
          : 'Reunión de Google Meet creada y programada'
      );
      setMeetUrl('');
      setAgenda('');
      setTab('sessions');
      await loadAll();
      if (created.meet_url && createViaCalendar) {
        try {
          await navigator.clipboard.writeText(created.meet_url);
          toast.info('Enlace de Google Meet copiado al portapapeles');
        } catch {
          // noop
        }
      }
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'No se pudo crear la sesión de Google Meet');
    } finally {
      setSubmitting(false);
    }
  };

  const handleJoinNow = async (sessionId: string) => {
    try {
      await apiClient.post(`/api/kogniboard/meet-sessions/${sessionId}/join`);
      toast.success('Bot enviando solicitud para unirse a Google Meet (admítelo en la sala)');
      await loadAll();
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'No se pudo unir el bot a Google Meet');
    }
  };

  const handleLeave = async (sessionId: string) => {
    try {
      const resp = await apiClient.post(`/api/kogniboard/meet-sessions/${sessionId}/leave?finalize=true`);
      toast.success('Los agentes salieron de Google Meet y se generó el acta');
      if (resp.data?.summary && onSummaryGenerated) {
        onSummaryGenerated(resp.data.summary);
      }
      await loadAll();
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Error al finalizar la sesión');
    }
  };

  const handleDeleteSession = async (sessionId: string) => {
    try {
      await apiClient.delete(`/api/kogniboard/meet-sessions/${sessionId}`);
      await loadAll();
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'Error eliminando sesión');
    }
  };

  const handleOpenRoom = async (meetingId: string) => {
    if (!onOpenMeetingRoom) return;
    try {
      const resp = await apiClient.get(`/api/kogniboard/meetings/${meetingId}`);
      onOpenChange(false);
      onOpenMeetingRoom(resp.data);
    } catch {
      toast.error('No se pudo abrir la sala de transcripción');
    }
  };

  const handleQuickSendFromCalendar = async (ev: GoogleCalendarMeetEvent) => {
    setSubmitting(true);
    try {
      await apiClient.post(`/api/kogniboard/companies/${company.id}/meet-sessions`, {
        title: ev.title,
        agenda: ev.description || '',
        meet_url: ev.meet_url,
        create_calendar_event: false,
        attendees: ev.attendees || [],
        bot_display_name: `${company.name} (Agentes IA)`,
        join_now: true,
        auto_join: true,
      });
      toast.success(`Agentes uniéndose a "${ev.title}"`);
      await loadAll();
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'No se pudo unir el bot al evento');
    } finally {
      setSubmitting(false);
    }
  };

  const statusBadge = (st: string) => {
    switch (st) {
      case 'in_call':
        return <Badge variant="outline" className="text-[10px] text-emerald-600 dark:text-emerald-400 border-emerald-500/30">En llamada</Badge>;
      case 'waiting_admission':
        return <Badge variant="outline" className="text-[10px] text-primary border-primary/30">Esperando admisión…</Badge>;
      case 'joining':
        return <Badge variant="outline" className="text-[10px] text-amber-600 dark:text-amber-400 border-amber-500/30">Uniéndose…</Badge>;
      case 'scheduled':
        return <Badge variant="secondary" className="text-[10px]">Programada</Badge>;
      case 'failed':
        return <Badge variant="destructive" className="text-[10px]">Error</Badge>;
      default:
        return <Badge variant="outline" className="text-[10px]">Finalizada</Badge>;
    }
  };

  const defaultCallbackUri =
    typeof window !== 'undefined'
      ? `${window.location.origin.replace(':3000', ':8889')}/api/kogniboard/meet/oauth/callback`
      : 'http://localhost:8889/api/kogniboard/meet/oauth/callback';

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl max-h-[88vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center justify-between gap-2 pr-6">
            <span className="flex items-center gap-2">
              <Video className="h-5 w-5 text-emerald-500" />
              Google Meet — {company.name}
            </span>
            <Button size="icon" variant="ghost" className="h-7 w-7" onClick={() => loadAll()} disabled={loading}>
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} />
            </Button>
          </DialogTitle>
        </DialogHeader>

        {/* Estado en vivo de los 2 componentes gratuitos */}
        <div className="flex flex-wrap items-center gap-2 rounded-xl border border-border/60 bg-muted/30 p-3 text-xs">
          <div className="flex items-center gap-1.5">
            <span className={`h-2 w-2 rounded-full ${status?.bot_online ? 'bg-emerald-500' : 'bg-amber-500'}`} />
            <span className="font-medium">Bot Meet Docker (:8016):</span>
            <span className="text-muted-foreground">
              {status?.bot_online
                ? `Online (${status.bot_details?.active_calls ?? 0} activas)`
                : 'Offline'}
            </span>
          </div>
          <span className="text-muted-foreground">·</span>
          <div className="flex items-center gap-1.5">
            <span className={`h-2 w-2 rounded-full ${status?.connected ? 'bg-emerald-500' : 'bg-zinc-400'}`} />
            <span className="font-medium">Google Calendar API:</span>
            <span className="text-muted-foreground">
              {status?.connected ? status.google_email || 'Conectado' : 'Opcional (no conectado)'}
            </span>
          </div>
        </div>

        {!status?.bot_online && (
          <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-3 text-xs space-y-1.5">
            <div className="flex items-center gap-1.5 font-medium text-amber-400">
              <AlertCircle className="h-3.5 w-3.5" />
              Levanta el worker gratuito de Google Meet para que los agentes entren a la llamada:
            </div>
            <div className="flex items-center justify-between gap-2 rounded-lg bg-background/70 px-2.5 py-1.5 font-mono text-[11px]">
              <span className="truncate">docker compose -f docker-compose.media.yml up -d --build kogniboard-meet-bot</span>
              <Button
                size="icon"
                variant="ghost"
                className="h-6 w-6 shrink-0"
                onClick={() => {
                  navigator.clipboard.writeText('docker compose -f docker-compose.media.yml up -d --build kogniboard-meet-bot');
                  toast.success('Comando copiado');
                }}
              >
                <Copy className="h-3 w-3" />
              </Button>
            </div>
          </div>
        )}

        {/* Navegación de pestañas */}
        <div className="flex gap-1.5 border-b border-border/50 pb-2">
          <Button
            size="sm"
            variant={tab === 'create' ? 'default' : 'ghost'}
            className="h-8 rounded-xl text-xs gap-1.5"
            onClick={() => setTab('create')}
          >
            <Video className="h-3.5 w-3.5" /> Nueva Reunión / Unirse
          </Button>
          <Button
            size="sm"
            variant={tab === 'sessions' ? 'default' : 'ghost'}
            className="h-8 rounded-xl text-xs gap-1.5"
            onClick={() => setTab('sessions')}
          >
            <Calendar className="h-3.5 w-3.5" /> Sesiones ({sessions.length})
          </Button>
          <Button
            size="sm"
            variant={tab === 'setup' ? 'default' : 'ghost'}
            className="h-8 rounded-xl text-xs gap-1.5"
            onClick={() => setTab('setup')}
          >
            <Settings2 className="h-3.5 w-3.5" /> Google OAuth (Gratis)
          </Button>
        </div>

        {/* TAB 1: CREAR O UNIRSE */}
        {tab === 'create' && (
          <div className="space-y-4 pt-1">
            <div className="grid grid-cols-2 gap-2">
              <Button
                type="button"
                variant={!createViaCalendar ? 'default' : 'outline'}
                className="h-10 rounded-xl text-xs gap-1.5"
                onClick={() => setCreateViaCalendar(false)}
              >
                <Link2 className="h-3.5 w-3.5" /> Pegar enlace de Meet
              </Button>
              <Button
                type="button"
                variant={createViaCalendar ? 'default' : 'outline'}
                className="h-10 rounded-xl text-xs gap-1.5"
                onClick={() => {
                  if (!status?.connected) {
                    toast.info('Conecta primero Google Calendar API en la pestaña "Google OAuth (Gratis)"');
                    setTab('setup');
                    return;
                  }
                  setCreateViaCalendar(true);
                }}
              >
                <Calendar className="h-3.5 w-3.5" /> Crear sala con Calendar API
              </Button>
            </div>

            <div className="space-y-3">
              <div>
                <label className="text-xs font-medium text-muted-foreground">Título de la reunión</label>
                <Input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="Ej: Reunión Semanal de Estrategia"
                  className="mt-1"
                />
              </div>

              {!createViaCalendar ? (
                <div>
                  <label className="text-xs font-medium text-muted-foreground">Enlace de Google Meet</label>
                  <Input
                    value={meetUrl}
                    onChange={(e) => setMeetUrl(e.target.value)}
                    placeholder="https://meet.google.com/abc-defg-hij"
                    className="mt-1"
                  />
                  <p className="text-[11px] text-muted-foreground mt-1">
                    No requiere configurar OAuth: el bot entra como invitado y solo debes admitirlo en Meet.
                  </p>
                </div>
              ) : (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="text-xs font-medium text-muted-foreground">Fecha y hora (vacío = ahora)</label>
                    <Input
                      type="datetime-local"
                      value={scheduledStart}
                      onChange={(e) => setScheduledStart(e.target.value)}
                      className="mt-1"
                    />
                  </div>
                  <div>
                    <label className="text-xs font-medium text-muted-foreground">Duración (minutos)</label>
                    <Input
                      type="number"
                      min={5}
                      max={240}
                      value={durationMinutes}
                      onChange={(e) => setDurationMinutes(Number(e.target.value) || 30)}
                      className="mt-1"
                    />
                  </div>
                  <div className="sm:col-span-2">
                    <label className="text-xs font-medium text-muted-foreground">Invitados (correos separados por coma)</label>
                    <Input
                      value={attendeesText}
                      onChange={(e) => setAttendeesText(e.target.value)}
                      placeholder="socio@empresa.com, equipo@empresa.com"
                      className="mt-1"
                    />
                  </div>
                </div>
              )}

              <div>
                <label className="text-xs font-medium text-muted-foreground">Agenda / Contexto para los agentes</label>
                <Textarea
                  value={agenda}
                  onChange={(e) => setAgenda(e.target.value)}
                  placeholder="Temas a tratar, decisiones esperadas..."
                  rows={2}
                  className="mt-1"
                />
              </div>

              <div>
                <label className="text-xs font-medium text-muted-foreground">Nombre visible del bot en Meet</label>
                <Input
                  value={botDisplayName}
                  onChange={(e) => setBotDisplayName(e.target.value)}
                  className="mt-1"
                />
              </div>

              <div className="flex flex-wrap items-center gap-4 pt-1 text-xs">
                <label className="flex items-center gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={joinNow}
                    onChange={(e) => setJoinNow(e.target.checked)}
                    className="rounded"
                  />
                  Unir a los agentes inmediatamente
                </label>
                {createViaCalendar && (
                  <label className="flex items-center gap-2 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={autoJoin}
                      onChange={(e) => setAutoJoin(e.target.checked)}
                      className="rounded"
                    />
                    Auto-unirse al llegar la hora programada
                  </label>
                )}
              </div>
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <Button variant="ghost" onClick={() => onOpenChange(false)}>Cancelar</Button>
              <Button
                onClick={handleCreateSession}
                disabled={submitting}
                className="kb-cta-primary gap-1.5"
              >
                {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Video className="h-4 w-4" />}
                {createViaCalendar
                  ? joinNow
                    ? 'Crear Meet y Unir Agentes'
                    : 'Agendar Meet en Calendar'
                  : 'Enviar Agentes a Google Meet'}
              </Button>
            </div>
          </div>
        )}

        {/* TAB 2: SESIONES Y PRÓXIMOS EVENTOS */}
        {tab === 'sessions' && (
          <div className="space-y-4 pt-1">
            {sessions.length === 0 ? (
              <p className="text-xs text-muted-foreground text-center py-6">
                Aún no hay sesiones de Google Meet para {company.name}.
              </p>
            ) : (
              <div className="space-y-2.5">
                {sessions.map((s) => (
                  <div
                    key={s.id}
                    className="rounded-xl border border-border/60 bg-background/50 p-3 space-y-2"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-sm truncate">{s.title}</span>
                          {statusBadge(s.status)}
                        </div>
                        <a
                          href={s.meet_url}
                          target="_blank"
                          rel="noreferrer"
                          className="text-xs text-primary hover:underline inline-flex items-center gap-1 mt-0.5"
                        >
                          {s.meet_url} <ExternalLink className="h-3 w-3" />
                        </a>
                        {s.status === 'waiting_admission' && (
                          <p className="text-[11px] text-sky-400 mt-1">
                            El bot ya tocó la puerta en Google Meet. Haz clic en «Admitir» dentro de la sala.
                          </p>
                        )}
                        {s.last_error && (
                          <p className="text-[11px] text-destructive mt-1">{s.last_error}</p>
                        )}
                      </div>
                      <Button
                        size="icon"
                        variant="ghost"
                        className="h-7 w-7 text-muted-foreground hover:text-destructive shrink-0"
                        onClick={() => handleDeleteSession(s.id)}
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </Button>
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5">
                      {(s.status === 'scheduled' || s.status === 'failed') && (
                        <Button size="sm" className="h-7 text-xs gap-1" onClick={() => handleJoinNow(s.id)}>
                          <Play className="h-3 w-3" /> Unir agentes ahora
                        </Button>
                      )}
                      {(s.status === 'joining' || s.status === 'waiting_admission' || s.status === 'in_call') && (
                        <Button
                          size="sm"
                          variant="destructive"
                          className="h-7 text-xs gap-1"
                          onClick={() => handleLeave(s.id)}
                        >
                          <PhoneOff className="h-3 w-3" /> Salir y generar Acta
                        </Button>
                      )}
                      {s.meeting_id && onOpenMeetingRoom && (
                        <Button
                          size="sm"
                          variant="secondary"
                          className="h-7 text-xs gap-1"
                          onClick={() => handleOpenRoom(s.meeting_id!)}
                        >
                          Ver transcripción / sala
                        </Button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}

            {status?.connected && calendarEvents.length > 0 && (
              <div className="space-y-2 pt-2 border-t border-border/50">
                <h4 className="text-xs font-semibold text-muted-foreground uppercase tracking-wide">
                  Próximas reuniones en tu Google Calendar
                </h4>
                <div className="space-y-2">
                  {calendarEvents.map((ev) => (
                    <div
                      key={ev.event_id}
                      className="flex items-center justify-between gap-2 rounded-xl border border-border/50 p-2.5 text-xs"
                    >
                      <div className="min-w-0">
                        <div className="font-medium truncate">{ev.title}</div>
                        <div className="text-[11px] text-muted-foreground truncate">
                          {ev.start ? new Date(ev.start).toLocaleString() : ''} · {ev.meet_url}
                        </div>
                      </div>
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7 text-xs shrink-0 gap-1"
                        disabled={submitting}
                        onClick={() => handleQuickSendFromCalendar(ev)}
                      >
                        <Video className="h-3 w-3" /> Enviar agentes
                      </Button>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {/* TAB 3: CONFIGURACIÓN OAUTH GRATUITA */}
        {tab === 'setup' && (
          <div className="space-y-4 pt-1 text-xs">
            <div className="rounded-xl border border-border/60 bg-muted/30 p-3 space-y-1.5">
              <p className="font-medium text-foreground">Configuración 100% gratuita en Google Cloud Console:</p>
              <ol className="list-decimal pl-4 space-y-1 text-muted-foreground">
                <li>Crea un proyecto gratis en <b>console.cloud.google.com</b> y habilita <b>Google Calendar API</b>.</li>
                <li>En <b>Credenciales → ID de cliente OAuth (Aplicación web)</b>, agrega este Redirect URI autorizado:</li>
              </ol>
              <div className="flex items-center justify-between gap-2 rounded-lg bg-background px-2.5 py-1.5 font-mono text-[11px]">
                <span className="truncate">{defaultCallbackUri}</span>
                <Button
                  size="icon"
                  variant="ghost"
                  className="h-6 w-6 shrink-0"
                  onClick={() => {
                    navigator.clipboard.writeText(defaultCallbackUri);
                    toast.success('Redirect URI copiado');
                  }}
                >
                  <Copy className="h-3 w-3" />
                </Button>
              </div>
            </div>

            {status?.connected && (
              <div className="flex items-center justify-between rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3">
                <div className="flex items-center gap-2 text-emerald-400 font-medium">
                  <CheckCircle2 className="h-4 w-4" />
                  Conectado como {status.google_email || 'Cuenta Google'}
                </div>
                <Button size="sm" variant="outline" className="h-7 text-xs gap-1" onClick={handleDisconnectGoogle}>
                  <Unlink className="h-3 w-3" /> Desconectar
                </Button>
              </div>
            )}

            <div className="space-y-2.5">
              <div>
                <label className="text-xs font-medium text-muted-foreground">Google Client ID</label>
                <Input
                  value={clientId}
                  onChange={(e) => setClientId(e.target.value)}
                  placeholder="1234567890-xxxx.apps.googleusercontent.com"
                  className="mt-1"
                />
              </div>
              <div>
                <label className="text-xs font-medium text-muted-foreground">Google Client Secret</label>
                <Input
                  type="password"
                  value={clientSecret}
                  onChange={(e) => setClientSecret(e.target.value)}
                  placeholder={status?.has_credentials ? '•••••••• (guardado; ingresa para reemplazar)' : 'GOCSPX-...'}
                  className="mt-1"
                />
              </div>
            </div>

            <div className="flex flex-wrap justify-end gap-2">
              <Button variant="outline" onClick={handleSaveOAuth} disabled={savingOAuth} className="gap-1.5">
                {savingOAuth && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                Guardar Credenciales
              </Button>
              <Button
                onClick={handleConnectGoogle}
                disabled={!status?.has_credentials}
                className="gap-1.5 bg-primary text-primary-foreground"
              >
                <Calendar className="h-3.5 w-3.5" /> Conectar con Google (Gratis)
              </Button>
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
};
