'use client';

import React, { useCallback, useEffect, useState } from 'react';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Badge } from '@/components/ui/badge';
import { ExternalLink, Eye, EyeOff, KeyRound, Loader2, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import apiClient from '@/lib/api';
import { ElevenLabsConfig } from './types';

interface ElevenLabsSettingsModalProps {
  open: boolean;
  onClose: () => void;
  onSaved?: () => void;
}

export const ElevenLabsSettingsModal: React.FC<ElevenLabsSettingsModalProps> = ({
  open,
  onClose,
  onSaved,
}) => {
  const [config, setConfig] = useState<ElevenLabsConfig | null>(null);
  const [apiKey, setApiKey] = useState('');
  const [showKey, setShowKey] = useState(false);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const loadConfig = useCallback(async () => {
    setLoading(true);
    try {
      const resp = await apiClient.get('/api/kogniboard/tts/elevenlabs-config');
      setConfig(resp.data);
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'No se pudo cargar la configuración de ElevenLabs');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open) {
      setApiKey('');
      setShowKey(false);
      loadConfig();
    }
  }, [open, loadConfig]);

  const handleSave = async () => {
    const key = apiKey.trim();
    if (key.length < 10) {
      toast.error('Pega una API key válida de ElevenLabs (mínimo 10 caracteres).');
      return;
    }
    setSaving(true);
    try {
      const resp = await apiClient.put('/api/kogniboard/tts/elevenlabs-config', { api_key: key });
      setConfig(resp.data);
      setApiKey('');
      toast.success(resp.data?.message || 'API key de ElevenLabs guardada y validada.');
      onSaved?.();
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'No se pudo validar/guardar la API key.');
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async () => {
    setDeleting(true);
    try {
      const resp = await apiClient.delete('/api/kogniboard/tts/elevenlabs-config');
      setConfig(resp.data);
      toast.success(resp.data?.message || 'API key eliminada.');
      onSaved?.();
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || 'No se pudo eliminar la API key.');
    } finally {
      setDeleting(false);
    }
  };

  const budget = config?.monthly_char_budget;
  const used = config?.chars_used_month ?? 0;
  const remaining = config?.chars_remaining_month;

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <KeyRound className="h-5 w-5" />
            Voz ElevenLabs · API key
          </DialogTitle>
        </DialogHeader>

        <div className="space-y-4 py-2">
          <p className="text-sm text-muted-foreground">
            ElevenLabs se usa como motor de voz principal de los agentes y{' '}
            <strong>Kokoro/Edge-TTS</strong> responde automáticamente si la cuota gratuita se
            agota o la API falla. La key se guarda <strong>cifrada en tu cuenta</strong> y nunca
            se devuelve completa.
          </p>

          {loading ? (
            <div className="flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" /> Cargando configuración…
            </div>
          ) : config ? (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={config.configured ? 'default' : 'secondary'}>
                  {config.configured ? 'Configurada' : 'Sin configurar (se usará Kokoro)'}
                </Badge>
                {config.source === 'account' && <Badge variant="outline">Guardada en tu cuenta</Badge>}
                {config.source === 'env' && (
                  <Badge variant="outline">Desde ELEVENLABS_API_KEY del servidor</Badge>
                )}
                {config.api_key_hint && (
                  <span className="text-xs font-mono text-muted-foreground">{config.api_key_hint}</span>
                )}
              </div>

              <div className="text-sm space-y-1">
                <div>
                  <span className="text-muted-foreground">Modelo:</span> {config.model_id || 'eleven_multilingual_v2'}
                </div>
                <div>
                  <span className="text-muted-foreground">Cuota gratuita este mes:</span>{' '}
                  {used}/{budget ?? '∞'} caracteres
                  {remaining !== null && remaining !== undefined && (
                    <span className="text-muted-foreground"> ({remaining} restantes)</span>
                  )}
                </div>
                {typeof config.voices_count === 'number' && (
                  <div>
                    <span className="text-muted-foreground">Voces en tu cuenta:</span>{' '}
                    {config.voices_count}
                  </div>
                )}
                {(config.cooldown_remaining_seconds ?? 0) > 0 && (
                  <div className="text-amber-600 dark:text-amber-400">
                    ElevenLabs en enfriamiento (
                    {Math.ceil((config.cooldown_remaining_seconds ?? 0) / 60)} min): se está usando
                    Kokoro.
                  </div>
                )}
              </div>
            </div>
          ) : null}

          <div>
            <Label htmlFor="elevenlabs-api-key">API key de ElevenLabs</Label>
            <div className="flex gap-2 mt-1.5">
              <Input
                id="elevenlabs-api-key"
                type={showKey ? 'text' : 'password'}
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder="sk_…"
                autoComplete="off"
                className="font-mono"
              />
              <Button
                type="button"
                variant="outline"
                size="icon"
                onClick={() => setShowKey((v) => !v)}
                title={showKey ? 'Ocultar' : 'Mostrar'}
              >
                {showKey ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
              </Button>
            </div>
            <p className="text-xs text-muted-foreground mt-1.5">
              Consíguela en{' '}
              <a
                href="https://elevenlabs.io/app/settings/api-keys"
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 underline"
              >
                ElevenLabs → API Keys <ExternalLink className="h-3 w-3" />
              </a>
              . Al guardar se valida contra ElevenLabs antes de almacenarla.
              {config?.source === 'account' && ' Guardar una nueva reemplaza la actual.'}
            </p>
          </div>
        </div>

        <DialogFooter className="flex-wrap gap-2">
          {config?.source === 'account' && (
            <Button
              variant="destructive"
              onClick={handleDelete}
              disabled={deleting || saving}
              className="mr-auto gap-1.5"
            >
              {deleting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Trash2 className="h-4 w-4" />}
              Eliminar mi key
            </Button>
          )}
          <Button variant="ghost" onClick={onClose}>
            Cerrar
          </Button>
          <Button onClick={handleSave} disabled={saving || apiKey.trim().length < 10} className="gap-1.5">
            {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <KeyRound className="h-4 w-4" />}
            Guardar y validar
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};
