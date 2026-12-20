'use client';

import React, { useState, useEffect } from 'react';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Label } from '@/components/ui/label';
import { Volume2, Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import apiClient from '@/lib/api';
import { BoardroomAgent, VoiceOption, ElevenLabsStatus } from './types';

interface AgentEditorModalProps {
  open: boolean;
  onClose: () => void;
  companyId: string;
  voices: VoiceOption[];
  elevenlabsVoices?: VoiceOption[];
  elevenlabsStatus?: ElevenLabsStatus | null;
  initialAgent?: BoardroomAgent | null;
  onSaved: () => void;
}

const COLORS = ['#6366f1', '#0ea5e9', '#ec4899', '#10b981', '#f59e0b', '#8b5cf6', '#ef4444', '#14b8a6'];
const EMOJIS = ['🧭', '⚙️', '🚀', '📊', '🎨', '🔬', '📣', '✍️', '⚖️', '🤖'];

export const AgentEditorModal: React.FC<AgentEditorModalProps> = ({
  open,
  onClose,
  companyId,
  voices,
  elevenlabsVoices = [],
  elevenlabsStatus,
  initialAgent,
  onSaved,
}) => {
  const [name, setName] = useState('');
  const [roleTitle, setRoleTitle] = useState('');
  const [department, setDepartment] = useState('General');
  const [systemPrompt, setSystemPrompt] = useState('');
  const [voiceId, setVoiceId] = useState('es-MX-DaliaNeural');
  const [voiceSpeed, setVoiceSpeed] = useState('1.0');
  const [ttsEngine, setTtsEngine] = useState('auto');
  const [elevenlabsVoiceId, setElevenlabsVoiceId] = useState('');
  const [avatarColor, setAvatarColor] = useState(COLORS[0]);
  const [avatarEmoji, setAvatarEmoji] = useState('🤖');
  const [isModerator, setIsModerator] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testingVoice, setTestingVoice] = useState(false);

  useEffect(() => {
    if (initialAgent) {
      setName(initialAgent.name);
      setRoleTitle(initialAgent.role_title);
      setDepartment(initialAgent.department || 'General');
      setSystemPrompt(initialAgent.system_prompt);
      setVoiceId(initialAgent.voice_id || 'ef_dora');
      setVoiceSpeed(initialAgent.voice_speed || '1.0');
      setTtsEngine(initialAgent.tts_engine || 'auto');
      setElevenlabsVoiceId(initialAgent.elevenlabs_voice_id || '');
      setAvatarColor(initialAgent.avatar_color || COLORS[0]);
      setAvatarEmoji(initialAgent.avatar_emoji || '🤖');
      setIsModerator(initialAgent.is_moderator);
    } else {
      setName('');
      setRoleTitle('');
      setDepartment('General');
      setSystemPrompt('');
      setVoiceId(voices[0]?.id || 'es-MX-DaliaNeural');
      setVoiceSpeed('1.0');
      setTtsEngine('auto');
      setElevenlabsVoiceId(elevenlabsVoices[0]?.id || '');
      setAvatarColor(COLORS[Math.floor(Math.random() * COLORS.length)]);
      setAvatarEmoji('🤖');
      setIsModerator(false);
    }
  }, [initialAgent, open, voices]);

  const handleTestVoice = async () => {
    setTestingVoice(true);
    try {
      const resp = await apiClient.post(
        '/api/kogniboard/tts/preview',
        {
          text: `Hola, soy ${name || 'tu asistente'}, ${roleTitle || 'parte del equipo'}. Listo para la reunión.`,
          voice: voiceId,
          speed: parseFloat(voiceSpeed) || 1.0,
          tts_engine: ttsEngine,
          elevenlabs_voice_id: elevenlabsVoiceId || null,
        },
        { responseType: 'blob' }
      );
      // El backend informa el motor real en X-TTS-Engine: si se pidió
      // ElevenLabs y respondió Kokoro, avisar en vez de dejar la duda.
      const engineUsed = resp.headers?.['x-tts-engine'];
      if (engineUsed === 'kokoro' && ttsEngine !== 'kokoro') {
        toast.warning(
          'Se reprodujo con Kokoro, no ElevenLabs (sin API key, sin voz ElevenLabs o cuota agotada). Revisa «API ElevenLabs» en el panel principal.'
        );
      }
      const url = URL.createObjectURL(resp.data);
      const audio = new Audio(url);
      audio.onended = () => URL.revokeObjectURL(url);
      await audio.play();
    } catch (err) {
      console.error('Error probando voz:', err);
    } finally {
      setTestingVoice(false);
    }
  };

  const handleSave = async () => {
    if (!name.trim() || !roleTitle.trim() || !systemPrompt.trim()) return;
    setSaving(true);
    try {
      const payload = {
        name: name.trim(),
        role_title: roleTitle.trim(),
        department: department.trim() || 'General',
        system_prompt: systemPrompt.trim(),
        voice_id: voiceId,
        voice_speed: voiceSpeed,
        tts_engine: ttsEngine,
        elevenlabs_voice_id: elevenlabsVoiceId || null,
        avatar_color: avatarColor,
        avatar_emoji: avatarEmoji,
        is_moderator: isModerator,
      };
      if (initialAgent) {
        await apiClient.patch(`/api/kogniboard/agents/${initialAgent.id}`, payload);
      } else {
        await apiClient.post(`/api/kogniboard/companies/${companyId}/agents`, payload);
      }
      onSaved();
      onClose();
    } catch (err) {
      console.error('Error guardando agente:', err);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="max-w-lg max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>
            {initialAgent ? `Editar a ${initialAgent.name}` : 'Nuevo Asistente del Equipo'}
          </DialogTitle>
        </DialogHeader>

        <div className="space-y-4 py-2">
          <div className="grid grid-cols-2 gap-3">
            <div>
              <Label>Nombre</Label>
              <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Ej. Elena" />
            </div>
            <div>
              <Label>Departamento</Label>
              <Input value={department} onChange={(e) => setDepartment(e.target.value)} placeholder="Ej. Ingeniería" />
            </div>
          </div>

          <div>
            <Label>Cargo / Rol</Label>
            <Input
              value={roleTitle}
              onChange={(e) => setRoleTitle(e.target.value)}
              placeholder="Ej. CTO / Arquitecto de Software"
            />
          </div>

          <div>
            <Label>Personalidad e Instrucciones (System Prompt)</Label>
            <Textarea
              rows={4}
              value={systemPrompt}
              onChange={(e) => setSystemPrompt(e.target.value)}
              placeholder="Describe su especialidad, criterio de decisión y estilo de comunicación..."
            />
          </div>

          <div className="space-y-2">
            <div className="grid grid-cols-3 gap-2 items-end">
              <div className="col-span-2">
                <Label>Motor de voz</Label>
                <select
                  className="w-full h-9 rounded-md border border-input bg-background px-3 text-sm"
                  value={ttsEngine}
                  onChange={(e) => setTtsEngine(e.target.value)}
                >
                  <option value="auto">Automático (ElevenLabs → Kokoro)</option>
                  <option value="elevenlabs">ElevenLabs (fallback Kokoro)</option>
                  <option value="kokoro">Kokoro / Edge-TTS (local)</option>
                </select>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-9 gap-1.5"
                disabled={testingVoice}
                onClick={handleTestVoice}
              >
                {testingVoice ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Volume2 className="h-3.5 w-3.5" />}
                Probar
              </Button>
            </div>

            {ttsEngine !== 'kokoro' && (
              <div>
                <Label>Voz ElevenLabs</Label>
                {elevenlabsVoices.length > 0 ? (
                  <select
                    className="w-full h-9 rounded-md border border-input bg-background px-3 text-sm"
                    value={elevenlabsVoiceId}
                    onChange={(e) => setElevenlabsVoiceId(e.target.value)}
                  >
                    <option value="">— Sin voz ElevenLabs (usará Kokoro) —</option>
                    {elevenlabsVoiceId && !elevenlabsVoices.some((v) => v.id === elevenlabsVoiceId) && (
                      <option value={elevenlabsVoiceId}>{elevenlabsVoiceId}</option>
                    )}
                    {elevenlabsVoices.map((v) => (
                      <option key={v.id} value={v.id}>
                        {v.label}
                      </option>
                    ))}
                  </select>
                ) : (
                  <Input
                    value={elevenlabsVoiceId}
                    onChange={(e) => setElevenlabsVoiceId(e.target.value)}
                    placeholder="ID de voz de ElevenLabs"
                  />
                )}
                <p className="text-xs text-muted-foreground mt-1">
                  {elevenlabsStatus?.configured
                    ? `Cuota gratuita: ${elevenlabsStatus.chars_used_month ?? 0}/${elevenlabsStatus.monthly_char_budget ?? '∞'} caracteres este mes. Al agotarla se usa Kokoro automáticamente.`
                    : 'ElevenLabs no configurado: añade tu API key con el botón «API ElevenLabs» del panel principal. Hasta entonces se usará Kokoro.'}
                </p>
              </div>
            )}

            <div>
              <Label>Voz Kokoro / Edge-TTS {ttsEngine !== 'kokoro' ? '(fallback)' : ''}</Label>
              <select
                className="w-full h-9 rounded-md border border-input bg-background px-3 text-sm"
                value={voiceId}
                onChange={(e) => setVoiceId(e.target.value)}
              >
                {voices.map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="flex items-center justify-between gap-4">
            <div>
              <Label className="block mb-1.5">Color</Label>
              <div className="flex gap-1.5 flex-wrap">
                {COLORS.map((c) => (
                  <button
                    key={c}
                    type="button"
                    onClick={() => setAvatarColor(c)}
                    className={`h-6 w-6 rounded-full border-2 ${avatarColor === c ? 'border-foreground scale-110' : 'border-transparent'}`}
                    style={{ backgroundColor: c }}
                  />
                ))}
              </div>
            </div>
            <div>
              <Label className="block mb-1.5">Emoji</Label>
              <div className="flex gap-1 flex-wrap">
                {EMOJIS.map((em) => (
                  <button
                    key={em}
                    type="button"
                    onClick={() => setAvatarEmoji(em)}
                    className={`h-7 w-7 rounded-md text-base flex items-center justify-center border ${
                      avatarEmoji === em ? 'border-primary bg-primary/10' : 'border-transparent hover:bg-muted'
                    }`}
                  >
                    {em}
                  </button>
                ))}
              </div>
            </div>
          </div>

          <label className="flex items-center gap-2 text-sm cursor-pointer pt-1">
            <input
              type="checkbox"
              checked={isModerator}
              onChange={(e) => setIsModerator(e.target.checked)}
              className="rounded"
            />
            <span>Designar como Moderador del Directorio (coordina turnos por defecto)</span>
          </label>
        </div>

        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            Cancelar
          </Button>
          <Button onClick={handleSave} disabled={saving || !name.trim() || !roleTitle.trim() || !systemPrompt.trim()}>
            {saving ? 'Guardando...' : 'Guardar Asistente'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};
