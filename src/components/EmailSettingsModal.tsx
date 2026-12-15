'use client';
import React, { useState, useEffect } from 'react';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Switch } from '@/components/ui/switch';
import { Badge } from '@/components/ui/badge';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Plus, Trash2, Check, Sparkles, Mail, ShieldCheck, Server, KeyRound, ExternalLink, ChevronDown, ChevronUp } from 'lucide-react';
import apiClient from '@/lib/api';
import { toast } from 'sonner';

export interface EmailAccountConfig {
  id: string;
  label: string;
  color: string;
  is_default: boolean;
  provider: string;
  imap_server?: string | null;
  imap_port?: number | null;
  imap_ssl: boolean;
  imap_user?: string | null;
  smtp_server?: string | null;
  smtp_port?: number | null;
  smtp_ssl: boolean;
  smtp_user?: string | null;
  has_imap_password: boolean;
  has_smtp_password: boolean;
  has_google_oauth: boolean;
  google_client_id?: string | null;
  allow_agent_autonomous_send: boolean;
  autonomous_send_authorized_at?: string | null;
}

const COLOR_PRESETS = [
  { hex: '#00aaff', name: 'Cyan Kognito' },
  { hex: '#6366f1', name: 'Índigo' },
  { hex: '#ea4335', name: 'Rojo Gmail' },
  { hex: '#10b981', name: 'Esmeralda' },
  { hex: '#f59e0b', name: 'Ámbar' },
  { hex: '#8b5cf6', name: 'Violeta' },
  { hex: '#ec4899', name: 'Rosa' },
];

interface SettingsProps {
  isOpen: boolean;
  onClose: () => void;
  onSaved?: () => void;
}

export function EmailSettingsModal({ isOpen, onClose, onSaved }: SettingsProps) {
  const [configs, setConfigs] = useState<EmailAccountConfig[]>([]);
  const [editingId, setEditingId] = useState<string | 'new'>('new');
  const [isLoading, setIsLoading] = useState(false);

  const [label, setLabel] = useState('Principal');
  const [color, setColor] = useState('#00aaff');
  const [isDefault, setIsDefault] = useState(true);
  const [provider, setProvider] = useState('custom');
  const [imapServer, setImapServer] = useState('');
  const [imapPort, setImapPort] = useState(993);
  const [imapSsl, setImapSsl] = useState(true);
  const [imapUser, setImapUser] = useState('');
  const [imapPass, setImapPass] = useState('');
  const [smtpServer, setSmtpServer] = useState('');
  const [smtpPort, setSmtpPort] = useState(465);
  const [smtpSsl, setSmtpSsl] = useState(true);
  const [smtpUser, setSmtpUser] = useState('');
  const [smtpPass, setSmtpPass] = useState('');
  const [clientId, setClientId] = useState('');
  const [clientSecret, setClientSecret] = useState('');
  const [allowAutonomousSend, setAllowAutonomousSend] = useState(false);
  const [autonomousAuthorizedAt, setAutonomousAuthorizedAt] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);
  const [showAppPassGuide, setShowAppPassGuide] = useState(false);

  const applyGmailImapPreset = () => {
    setImapServer('imap.gmail.com');
    setImapPort(993);
    setImapSsl(true);
    setSmtpServer('smtp.gmail.com');
    setSmtpPort(465);
    setSmtpSsl(true);
    toast.success('Servidores IMAP/SMTP de Gmail completados. Ingresa tu correo y tu Contraseña de aplicación.');
  };

  const populateForm = (cfg: EmailAccountConfig) => {
    setEditingId(cfg.id);
    setLabel(cfg.label || 'Principal');
    setColor(cfg.color || '#00aaff');
    setIsDefault(Boolean(cfg.is_default));
    setProvider(cfg.provider || 'custom');
    setImapServer(cfg.imap_server || '');
    setImapPort(cfg.imap_port || 993);
    setImapSsl(cfg.imap_ssl !== false);
    setImapUser(cfg.imap_user || '');
    setImapPass('');
    setSmtpServer(cfg.smtp_server || '');
    setSmtpPort(cfg.smtp_port || 465);
    setSmtpSsl(cfg.smtp_ssl !== false);
    setSmtpUser(cfg.smtp_user || '');
    setSmtpPass('');
    setClientId(cfg.google_client_id || '');
    setClientSecret('');
    setAllowAutonomousSend(Boolean(cfg.allow_agent_autonomous_send));
    setAutonomousAuthorizedAt(cfg.autonomous_send_authorized_at || null);
  };

  const resetFormForNew = (existingCount: number) => {
    setEditingId('new');
    setLabel(existingCount === 0 ? 'Principal' : `Cuenta ${existingCount + 1}`);
    setColor(COLOR_PRESETS[existingCount % COLOR_PRESETS.length].hex);
    setIsDefault(existingCount === 0);
    setProvider('custom');
    setImapServer('');
    setImapPort(993);
    setImapSsl(true);
    setImapUser('');
    setImapPass('');
    setSmtpServer('');
    setSmtpPort(465);
    setSmtpSsl(true);
    setSmtpUser('');
    setSmtpPass('');
    setClientId('');
    setClientSecret('');
    setAllowAutonomousSend(false);
    setAutonomousAuthorizedAt(null);
  };

  const loadConfigs = async (preferredId?: string) => {
    setIsLoading(true);
    try {
      const res = await apiClient.get('/api/email/configs');
      const list: EmailAccountConfig[] = res.data?.configs || [];
      setConfigs(list);
      if (list.length > 0) {
        const target = preferredId ? list.find(c => c.id === preferredId) || list[0] : list[0];
        populateForm(target);
      } else {
        resetFormForNew(0);
      }
    } catch (err) {
      console.error(err);
      toast.error('Error al cargar las cuentas de correo');
    } finally {
      setIsLoading(false);
    }
  };

  useEffect(() => {
    if (isOpen) {
      loadConfigs();
    }
  }, [isOpen]);

  const buildPayload = () => {
    const payload: Record<string, any> = {
      label: label.trim() || 'Principal',
      color,
      is_default: isDefault,
      provider,
      imap_server: imapServer,
      imap_port: Number.isNaN(imapPort) ? 993 : imapPort,
      imap_ssl: imapSsl,
      imap_user: imapUser,
      smtp_server: smtpServer,
      smtp_port: Number.isNaN(smtpPort) ? 465 : smtpPort,
      smtp_ssl: smtpSsl,
      smtp_user: smtpUser,
      allow_agent_autonomous_send: allowAutonomousSend,
    };
    if (imapPass) payload.imap_password = imapPass;
    if (smtpPass) payload.smtp_password = smtpPass;
    if (clientId) payload.google_client_id = clientId;
    if (clientSecret) payload.google_client_secret = clientSecret;
    return payload;
  };

  const handleSave = async () => {
    setIsSaving(true);
    try {
      const payload = buildPayload();
      let saved: EmailAccountConfig;
      if (editingId === 'new') {
        const res = await apiClient.post('/api/email/configs', payload);
        saved = res.data;
        toast.success('Cuenta de correo creada con éxito.');
      } else {
        const res = await apiClient.put(`/api/email/configs/${editingId}`, payload);
        saved = res.data;
        toast.success('Cuenta de correo actualizada con éxito.');
      }
      await loadConfigs(saved.id);
      onSaved?.();
    } catch (err) {
      console.error(err);
      toast.error('Error al guardar la configuración de correo.');
    } finally {
      setIsSaving(false);
    }
  };

  const handleDelete = async () => {
    if (editingId === 'new') return;
    if (!window.confirm(`¿Eliminar la cuenta "${label}" y sus credenciales guardadas?`)) {
      return;
    }
    setIsDeleting(true);
    try {
      await apiClient.delete(`/api/email/configs/${editingId}`);
      toast.success('Cuenta de correo eliminada.');
      await loadConfigs();
      onSaved?.();
    } catch (err) {
      console.error(err);
      toast.error('Error al eliminar la cuenta de correo.');
    } finally {
      setIsDeleting(false);
    }
  };

  const handleGoogleAuth = async () => {
    try {
      let targetConfigId: string | null = editingId !== 'new' ? editingId : null;
      const payload = buildPayload();
      payload.provider = 'google';

      if (targetConfigId) {
        await apiClient.put(`/api/email/configs/${targetConfigId}`, payload);
      } else {
        const created = await apiClient.post('/api/email/configs', payload);
        targetConfigId = created.data?.id || null;
      }

      if (targetConfigId) {
        try {
          sessionStorage.setItem('kognimail_oauth_config_id', targetConfigId);
        } catch {
          // ignore
        }
      }

      const query = targetConfigId ? `?config_id=${encodeURIComponent(targetConfigId)}` : '';
      const res = await apiClient.get(`/api/email/oauth/url${query}`);
      window.location.href = res.data.url;
    } catch (err) {
      console.error(err);
      toast.error('Error al generar URL de conexión de Google OAuth. Configura Client ID.');
    }
  };

  return (
    <Dialog open={isOpen} onOpenChange={onClose}>
      <DialogContent className="max-w-4xl max-h-[90vh] overflow-y-auto p-0 gap-0 rounded-2xl border-border/60 bg-card">
        <DialogHeader className="px-6 pt-6 pb-4 border-b border-border/50">
          <DialogTitle className="text-lg font-bold tracking-tight flex items-center gap-2">
            <Mail className="h-5 w-5 text-primary" />
            Configuración de Cuentas de Correo
          </DialogTitle>
          <DialogDescription className="text-xs text-muted-foreground">
            Conecta múltiples cuentas Gmail (OAuth2) o IMAP/SMTP y define permisos de envío autónomo para KAI por cada cuenta.
          </DialogDescription>
        </DialogHeader>

        <div className="grid grid-cols-1 md:grid-cols-[248px_1fr] min-h-[420px]">
          {/* Columna Izquierda: Lista de cuentas */}
          <div className="border-b md:border-b-0 md:border-r border-border/50 bg-muted/20 p-4 flex flex-col gap-2">
            <div className="flex items-center justify-between px-1 mb-1">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                Tus cuentas ({configs.length})
              </span>
            </div>

            <div className="space-y-1.5 flex-1">
              {configs.map(cfg => {
                const isSelected = editingId === cfg.id;
                return (
                  <button
                    key={cfg.id}
                    type="button"
                    onClick={() => populateForm(cfg)}
                    className={`w-full text-left p-2.5 rounded-xl border transition-all flex flex-col gap-1 ${
                      isSelected
                        ? 'bg-card border-primary/40 shadow-sm'
                        : 'bg-transparent border-transparent hover:bg-accent/50'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        <span
                          className="h-2.5 w-2.5 rounded-full shrink-0"
                          style={{ backgroundColor: cfg.color || '#00aaff' }}
                        />
                        <span className="text-xs font-semibold text-foreground truncate">
                          {cfg.label}
                        </span>
                      </div>
                      {cfg.allow_agent_autonomous_send && (
                        <span
                          className="text-primary shrink-0"
                          title="Envío autónomo de KAI activo"
                        >
                          <Sparkles className="h-3 w-3" />
                        </span>
                      )}
                    </div>
                    <div className="flex items-center justify-between gap-1.5 pl-4">
                      <span className="text-[10px] text-muted-foreground truncate">
                        {cfg.imap_user || cfg.smtp_user || 'Sin usuario'}
                      </span>
                      <div className="flex items-center gap-1 shrink-0">
                        {cfg.is_default && (
                          <Badge variant="secondary" className="text-[9px] px-1.5 py-0 h-4">
                            Principal
                          </Badge>
                        )}
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>

            <Button
              type="button"
              variant={editingId === 'new' ? 'secondary' : 'outline'}
              size="sm"
              onClick={() => resetFormForNew(configs.length)}
              className="w-full rounded-xl gap-1.5 text-xs mt-2 border-dashed"
            >
              <Plus className="h-3.5 w-3.5" />
              Agregar cuenta
            </Button>
          </div>

          {/* Columna Derecha: Formulario en bloques */}
          <div className="p-6 space-y-5 overflow-y-auto">
            {isLoading ? (
              <div className="space-y-4 animate-pulse">
                <div className="h-24 rounded-2xl bg-muted/50" />
                <div className="h-40 rounded-2xl bg-muted/50" />
                <div className="h-24 rounded-2xl bg-muted/50" />
              </div>
            ) : (
              <>
                {/* Bloque 1: Identidad de la cuenta */}
                <div className="space-y-4 p-4 rounded-2xl border border-border/50 bg-muted/15">
                  <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
                    1. Identidad de la cuenta
                  </h3>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                    <div className="space-y-1.5">
                      <Label htmlFor="account_label" className="text-xs">Etiqueta visible</Label>
                      <Input
                        id="account_label"
                        value={label}
                        onChange={e => setLabel(e.target.value)}
                        placeholder="Ej. Gmail Personal, Trabajo..."
                        className="h-9 rounded-xl bg-background"
                      />
                    </div>
                    <div className="space-y-1.5">
                      <Label className="text-xs">Color identificador</Label>
                      <div className="flex items-center gap-2 pt-1.5">
                        {COLOR_PRESETS.map(preset => (
                          <button
                            key={preset.hex}
                            type="button"
                            onClick={() => setColor(preset.hex)}
                            className="h-6 w-6 rounded-full flex items-center justify-center transition-transform hover:scale-110 focus:outline-none"
                            style={{
                              backgroundColor: preset.hex,
                              boxShadow:
                                color === preset.hex
                                  ? `0 0 0 2px hsl(var(--card)), 0 0 0 4px ${preset.hex}`
                                  : undefined,
                            }}
                            title={preset.name}
                          >
                            {color === preset.hex && <Check className="h-3.5 w-3.5 text-white" />}
                          </button>
                        ))}
                      </div>
                    </div>
                  </div>
                  <div className="flex items-center justify-between pt-2 border-t border-border/40">
                    <div>
                      <Label htmlFor="is_default_account" className="text-xs font-medium cursor-pointer">
                        Cuenta predeterminada
                      </Label>
                      <p className="text-[11px] text-muted-foreground">
                        Se seleccionará automáticamente al redactar nuevos correos.
                      </p>
                    </div>
                    <Switch
                      id="is_default_account"
                      checked={isDefault}
                      onCheckedChange={setIsDefault}
                    />
                  </div>
                </div>

                {/* Bloque 2: Conexión */}
                <div className="space-y-4 p-4 rounded-2xl border border-border/50 bg-muted/15">
                  <div className="flex items-center justify-between gap-2">
                    <h3 className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground flex items-center gap-1.5">
                      <Server className="h-3.5 w-3.5" />
                      2. Conexión del proveedor
                    </h3>
                    <div className="w-56">
                      <Select value={provider} onValueChange={setProvider}>
                        <SelectTrigger className="h-8 text-xs rounded-xl bg-background">
                          <SelectValue placeholder="Selecciona proveedor" />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="google">Gmail (Google OAuth2)</SelectItem>
                          <SelectItem value="custom">Servidor IMAP / SMTP</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>
                  </div>

                  {provider === 'custom' ? (
                    <div className="space-y-4">
                      {/* Guía rápida para Gmail con Contraseña de aplicación */}
                      <div className="rounded-xl border border-amber-500/25 bg-amber-500/5 p-3 space-y-2.5">
                        <div className="flex items-center justify-between gap-2 flex-wrap">
                          <button
                            type="button"
                            onClick={() => setShowAppPassGuide(prev => !prev)}
                            className="flex items-center gap-2 text-xs font-semibold text-foreground hover:text-primary transition-colors text-left"
                          >
                            <KeyRound className="h-3.5 w-3.5 text-amber-500 shrink-0" />
                            <span>¿Usas Gmail? Cómo sacar tu Contraseña de aplicación</span>
                            {showAppPassGuide ? (
                              <ChevronUp className="h-3.5 w-3.5 text-muted-foreground" />
                            ) : (
                              <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
                            )}
                          </button>
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            onClick={applyGmailImapPreset}
                            className="h-7 px-2.5 text-[11px] rounded-lg"
                          >
                            Autocompletar servidores Gmail
                          </Button>
                        </div>

                        {showAppPassGuide && (
                          <div className="space-y-2 pt-2 border-t border-amber-500/15 text-[11px] text-muted-foreground leading-relaxed">
                            <p>
                              Google no permite usar tu contraseña normal en clientes IMAP/SMTP. Debes generar una <strong>Contraseña de aplicación</strong> de 16 caracteres:
                            </p>
                            <ol className="list-decimal pl-4 space-y-1">
                              <li>
                                Asegúrate de tener activada la <strong>Verificación en 2 pasos</strong> en{' '}
                                <a
                                  href="https://myaccount.google.com/security"
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="text-primary underline underline-offset-2 inline-flex items-center gap-0.5"
                                >
                                  Seguridad de Google
                                  <ExternalLink className="h-2.5 w-2.5" />
                                </a>
                                .
                              </li>
                              <li>
                                Ingresa directamente a{' '}
                                <a
                                  href="https://myaccount.google.com/apppasswords"
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="text-primary underline underline-offset-2 inline-flex items-center gap-0.5 font-medium"
                                >
                                  Contraseñas de aplicaciones
                                  <ExternalLink className="h-2.5 w-2.5" />
                                </a>
                                .
                              </li>
                              <li>
                                Escribe un nombre (por ejemplo, <code className="px-1 py-0.5 rounded bg-muted text-foreground">KognitoAI</code>) y haz clic en <strong>Crear</strong>.
                              </li>
                              <li>
                                Copia la clave de 16 letras que aparece y pégala en <strong>Contraseña / App Password</strong> tanto en <strong>IMAP</strong> como en <strong>SMTP</strong> (usa tu correo <code className="px-1 py-0.5 rounded bg-muted text-foreground">@gmail.com</code> en Usuario).
                              </li>
                            </ol>
                            <p className="text-[10px] text-muted-foreground/80">
                              Servidores Gmail: IMAP <code className="px-1 rounded bg-muted text-foreground">imap.gmail.com:993</code> (SSL) · SMTP <code className="px-1 rounded bg-muted text-foreground">smtp.gmail.com:465</code> (SSL).
                            </p>
                          </div>
                        )}
                      </div>

                      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                      {/* IMAP */}
                      <div className="space-y-2.5 p-3.5 rounded-xl border border-border/40 bg-background/60">
                        <p className="text-xs font-semibold text-foreground">Entrada (IMAP)</p>
                        <div className="space-y-1">
                          <Label htmlFor="imap_server" className="text-[11px]">Servidor</Label>
                          <Input id="imap_server" value={imapServer} onChange={e => setImapServer(e.target.value)} placeholder="imap.ejemplo.com" className="h-8 text-xs rounded-lg" />
                        </div>
                        <div className="grid grid-cols-2 gap-2">
                          <div className="space-y-1">
                            <Label htmlFor="imap_port" className="text-[11px]">Puerto</Label>
                            <Input id="imap_port" type="number" value={imapPort} onChange={e => setImapPort(parseInt(e.target.value))} className="h-8 text-xs rounded-lg" />
                          </div>
                          <div className="flex items-center justify-end gap-2 pt-5">
                            <Label className="text-[11px]">SSL/TLS</Label>
                            <Switch checked={imapSsl} onCheckedChange={setImapSsl} />
                          </div>
                        </div>
                        <div className="space-y-1">
                          <Label htmlFor="imap_user" className="text-[11px]">Usuario / Email</Label>
                          <Input id="imap_user" value={imapUser} onChange={e => setImapUser(e.target.value)} className="h-8 text-xs rounded-lg" />
                        </div>
                        <div className="space-y-1">
                          <Label htmlFor="imap_pass" className="text-[11px]">Contraseña / App Password</Label>
                          <Input id="imap_pass" type="password" value={imapPass} onChange={e => setImapPass(e.target.value)} placeholder="••••••••••••" className="h-8 text-xs rounded-lg" />
                        </div>
                      </div>

                      {/* SMTP */}
                      <div className="space-y-2.5 p-3.5 rounded-xl border border-border/40 bg-background/60">
                        <p className="text-xs font-semibold text-foreground">Salida (SMTP)</p>
                        <div className="space-y-1">
                          <Label htmlFor="smtp_server" className="text-[11px]">Servidor</Label>
                          <Input id="smtp_server" value={smtpServer} onChange={e => setSmtpServer(e.target.value)} placeholder="smtp.ejemplo.com" className="h-8 text-xs rounded-lg" />
                        </div>
                        <div className="grid grid-cols-2 gap-2">
                          <div className="space-y-1">
                            <Label htmlFor="smtp_port" className="text-[11px]">Puerto</Label>
                            <Input id="smtp_port" type="number" value={smtpPort} onChange={e => setSmtpPort(parseInt(e.target.value))} className="h-8 text-xs rounded-lg" />
                          </div>
                          <div className="flex items-center justify-end gap-2 pt-5">
                            <Label className="text-[11px]">SSL/TLS</Label>
                            <Switch checked={smtpSsl} onCheckedChange={val => setSmtpSsl(val)} />
                          </div>
                        </div>
                        <div className="space-y-1">
                          <Label htmlFor="smtp_user" className="text-[11px]">Usuario / Email</Label>
                          <Input id="smtp_user" value={smtpUser} onChange={e => setSmtpUser(e.target.value)} className="h-8 text-xs rounded-lg" />
                        </div>
                        <div className="space-y-1">
                          <Label htmlFor="smtp_pass" className="text-[11px]">Contraseña / App Password</Label>
                          <Input id="smtp_pass" type="password" value={smtpPass} onChange={e => setSmtpPass(e.target.value)} placeholder="••••••••••••" className="h-8 text-xs rounded-lg" />
                        </div>
                      </div>
                      </div>
                    </div>
                  ) : (
                    <div className="space-y-3 p-4 rounded-xl border border-border/40 bg-background/60">
                      {imapUser && (
                        <div className="flex items-center justify-between text-xs px-3 py-2 rounded-lg bg-emerald-500/10 border border-emerald-500/20 text-emerald-700 dark:text-emerald-300">
                          <span>Cuenta Gmail vinculada: <strong>{imapUser}</strong></span>
                          <Badge variant="outline" className="text-[10px] border-emerald-500/30 text-emerald-700 dark:text-emerald-300">
                            Conectada
                          </Badge>
                        </div>
                      )}
                      <p className="text-xs text-muted-foreground">
                        Si tu instancia no tiene credenciales globales de Google OAuth, puedes ingresar las tuyas opcionalmente:
                      </p>
                      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                        <div className="space-y-1">
                          <Label htmlFor="client_id" className="text-[11px]">Google Client ID</Label>
                          <Input id="client_id" value={clientId} onChange={e => setClientId(e.target.value)} className="h-8 text-xs rounded-lg" />
                        </div>
                        <div className="space-y-1">
                          <Label htmlFor="client_secret" className="text-[11px]">Google Client Secret</Label>
                          <Input id="client_secret" type="password" value={clientSecret} onChange={e => setClientSecret(e.target.value)} placeholder="••••••••••••" className="h-8 text-xs rounded-lg" />
                        </div>
                      </div>
                      <Button
                        type="button"
                        onClick={handleGoogleAuth}
                        variant="outline"
                        className="w-full h-9 rounded-xl font-medium text-xs gap-2 border-border hover:bg-accent"
                      >
                        <Mail className="h-4 w-4 text-red-500" />
                        {imapUser ? 'Reconectar cuenta con Google' : 'Conectarse con Google'}
                      </Button>
                    </div>
                  )}
                </div>

                {/* Bloque 3: Autonomía del Agente KAI */}
                <div className="space-y-3 p-4 rounded-2xl border border-primary/25 bg-primary/5">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <h3 className="text-xs font-bold text-foreground flex items-center gap-1.5">
                      <ShieldCheck className="h-4 w-4 text-primary" />
                      Autonomía del Agente KAI
                    </h3>
                    <Badge
                      variant={allowAutonomousSend ? 'default' : 'secondary'}
                      className="text-[10px] font-semibold"
                    >
                      {allowAutonomousSend ? 'Envío autónomo activo' : 'Solo lectura y borradores'}
                    </Badge>
                  </div>
                  <div className="flex items-start justify-between gap-4">
                    <div className="space-y-1">
                      <Label htmlFor="allow_autonomous_send" className="text-xs font-medium leading-snug cursor-pointer">
                        Autorizar a KAI a enviar correos sin confirmación en cada envío
                      </Label>
                      <p className="text-[11px] text-muted-foreground leading-relaxed">
                        Aplica únicamente a esta cuenta. Se otorga una sola vez y puedes revocarla en cualquier momento.
                      </p>
                      {allowAutonomousSend && autonomousAuthorizedAt && (
                        <p className="text-[10px] text-muted-foreground">
                          Autorizado el: {new Date(autonomousAuthorizedAt).toLocaleString()}
                        </p>
                      )}
                    </div>
                    <Switch
                      id="allow_autonomous_send"
                      checked={allowAutonomousSend}
                      onCheckedChange={setAllowAutonomousSend}
                    />
                  </div>
                </div>
              </>
            )}
          </div>
        </div>

        <DialogFooter className="px-6 py-4 border-t border-border/50 bg-muted/10 flex items-center justify-between sm:justify-between gap-2">
          <div>
            {editingId !== 'new' && (
              <Button
                type="button"
                variant="ghost"
                size="sm"
                onClick={handleDelete}
                disabled={isDeleting || isSaving}
                className="rounded-xl gap-1.5 text-destructive hover:text-destructive hover:bg-destructive/10 text-xs"
              >
                <Trash2 className="h-3.5 w-3.5" />
                {isDeleting ? 'Eliminando...' : 'Eliminar cuenta'}
              </Button>
            )}
          </div>
          <div className="flex items-center gap-2">
            <Button variant="ghost" onClick={onClose} className="rounded-xl text-xs">
              Cancelar
            </Button>
            <Button
              onClick={handleSave}
              disabled={isSaving || isLoading}
              className="rounded-xl text-xs text-white bg-[linear-gradient(135deg,hsl(220_100%_60%)_0%,hsl(200_100%_50%)_100%)] hover:opacity-95 shadow-sm"
            >
              {isSaving ? 'Guardando...' : editingId === 'new' ? 'Crear cuenta' : 'Guardar cambios'}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
