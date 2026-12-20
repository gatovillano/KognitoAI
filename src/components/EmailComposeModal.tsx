'use client';
import React, { useState, useEffect, useRef } from 'react';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Textarea } from '@/components/ui/textarea';
import { Label } from '@/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { Sparkles, Mic, MicOff, Loader2, Send, ChevronDown, ChevronUp } from 'lucide-react';
import apiClient from '@/lib/api';
import { toast } from 'sonner';
import { useAudioRecorder } from '@/hooks/useAudioRecorder';
import type { EmailAccountConfig } from './EmailSettingsModal';

interface ComposeProps {
  isOpen: boolean;
  onClose: () => void;
  accounts?: EmailAccountConfig[];
  defaultConfigId?: string;
  replyToUid?: string;
  originalSubject?: string;
  originalBody?: string;
  originalFrom?: string;
}

export function EmailComposeModal({
  isOpen,
  onClose,
  accounts = [],
  defaultConfigId,
  replyToUid,
  originalSubject,
  originalBody,
  originalFrom,
}: ComposeProps) {
  const [selectedConfigId, setSelectedConfigId] = useState<string>('');
  const [to, setTo] = useState('');
  const [cc, setCc] = useState('');
  const [showCc, setShowCc] = useState(false);
  const [subject, setSubject] = useState('');
  const [body, setBody] = useState('');
  const [aiInstructions, setAiInstructions] = useState('');
  const [showAiPanel, setShowAiPanel] = useState(true);
  const [isSending, setIsSending] = useState(false);
  const [isDrafting, setIsDrafting] = useState(false);
  const [dictationTarget, setDictationTarget] = useState<'body' | 'aiInstructions'>('body');

  const dictationTargetRef = useRef<'body' | 'aiInstructions'>('body');
  useEffect(() => {
    dictationTargetRef.current = dictationTarget;
  }, [dictationTarget]);

  const {
    isRecording,
    isProcessingAudio,
    startRecording,
    stopRecording,
    clearTranscript,
  } = useAudioRecorder({
    language: 'es',
    onTranscriptChunk: (chunk: string) => {
      const cleanChunk = chunk.trim();
      if (!cleanChunk) return;

      if (dictationTargetRef.current === 'body') {
        setBody(prev => {
          if (!prev) return cleanChunk + ' ';
          const separator = prev.endsWith(' ') || prev.endsWith('\n') ? '' : ' ';
          return `${prev}${separator}${cleanChunk} `;
        });
      } else {
        setAiInstructions(prev => {
          if (!prev) return cleanChunk + ' ';
          const separator = prev.endsWith(' ') ? '' : ' ';
          return `${prev}${separator}${cleanChunk} `;
        });
      }
    },
    onFinalTranscript: () => {
      toast.success('Dictado finalizado y procesado.');
    },
  });

  // Detener grabación si se cierra el modal
  useEffect(() => {
    if (!isOpen && isRecording) {
      stopRecording();
    }
  }, [isOpen, isRecording, stopRecording]);

  useEffect(() => {
    if (isOpen) {
      if (defaultConfigId && accounts.some(a => a.id === defaultConfigId)) {
        setSelectedConfigId(defaultConfigId);
      } else {
        const def = accounts.find(a => a.is_default) || accounts[0];
        setSelectedConfigId(def?.id || '');
      }

      if (replyToUid) {
        setTo(originalFrom || '');
        setSubject(originalSubject?.startsWith('Re:') ? originalSubject : `Re: ${originalSubject}`);
        setBody(`\n\n--- El ${originalFrom} escribió:\n> ${originalBody?.split('\n').join('\n> ')}`);
      } else {
        setTo('');
        setSubject('');
        setBody('');
      }
      setCc('');
      setShowCc(false);
      setAiInstructions('');
    }
  }, [isOpen, defaultConfigId, accounts, replyToUid, originalSubject, originalBody, originalFrom]);

  const handleToggleDictation = (target: 'body' | 'aiInstructions') => {
    if (isRecording) {
      if (dictationTarget === target) {
        stopRecording();
      } else {
        setDictationTarget(target);
      }
    } else {
      setDictationTarget(target);
      clearTranscript();
      startRecording();
    }
  };

  const handleSend = async () => {
    if (!to || !subject || !body) {
      toast.error('Completa los campos obligatorios.');
      return;
    }
    if (isRecording) {
      stopRecording();
    }
    setIsSending(true);
    try {
      const ccList = cc
        .split(',')
        .map(s => s.trim())
        .filter(Boolean);

      await apiClient.post('/api/email/send', {
        to_email: to.trim(),
        ...(ccList.length > 0 ? { cc_emails: ccList } : {}),
        subject,
        body,
        ...(selectedConfigId ? { config_id: selectedConfigId } : {}),
      });
      toast.success('Correo enviado con éxito.');
      onClose();
    } catch (err) {
      console.error(err);
      toast.error('Error al enviar el correo.');
    } finally {
      setIsSending(false);
    }
  };

  const handleAIDraft = async () => {
    if (!aiInstructions) {
      toast.error('Especifica instrucciones para KAI.');
      return;
    }
    setIsDrafting(true);
    try {
      const res = await apiClient.post('/api/email/ai-draft', {
        original_email_uid: replyToUid || null,
        instructions: aiInstructions,
        original_subject: originalSubject || null,
        original_body: originalBody || null,
      });
      setBody(prev => (prev ? `${res.data.draft}\n\n${prev}` : res.data.draft));
      toast.success('Borrador inteligente insertado.');
    } catch (err) {
      console.error(err);
      toast.error('Error al generar el borrador.');
    } finally {
      setIsDrafting(false);
    }
  };

  return (
    <Dialog
      open={isOpen}
      onOpenChange={(open) => {
        if (!open && isRecording) {
          stopRecording();
        }
        onClose();
      }}
    >
      <DialogContent className="max-w-3xl max-h-[90vh] overflow-y-auto p-0 gap-0 rounded-2xl border-border/60 bg-card">
        <DialogHeader className="px-6 pt-5 pb-3.5 border-b border-border/50">
          <DialogTitle className="text-base font-bold tracking-tight">
            {replyToUid ? 'Responder correo' : 'Redactar nuevo correo'}
          </DialogTitle>
        </DialogHeader>

        <div className="px-6 py-4 space-y-4">
          {/* Campos de cabecera estilo compositor moderno */}
          <div className="rounded-2xl border border-border/50 bg-muted/15 divide-y divide-border/40 overflow-hidden">
            {accounts.length > 0 && (
              <div className="flex items-center gap-3 px-3.5 py-2">
                <Label htmlFor="from_account" className="text-xs font-medium text-muted-foreground w-20 shrink-0">
                  Enviar desde
                </Label>
                <div className="flex-1">
                  <Select value={selectedConfigId} onValueChange={setSelectedConfigId}>
                    <SelectTrigger id="from_account" className="h-8 border-none bg-transparent shadow-none px-1 text-xs focus:ring-0">
                      <SelectValue placeholder="Selecciona cuenta de envío" />
                    </SelectTrigger>
                    <SelectContent>
                      {accounts.map(acc => (
                        <SelectItem key={acc.id} value={acc.id}>
                          <div className="flex items-center gap-2">
                            <span
                              className="h-2.5 w-2.5 rounded-full shrink-0"
                              style={{ backgroundColor: acc.color || '#00aaff' }}
                            />
                            <span className="font-medium text-xs">{acc.label}</span>
                            {(acc.smtp_user || acc.imap_user) && (
                              <span className="text-[11px] text-muted-foreground">
                                ({acc.smtp_user || acc.imap_user})
                              </span>
                            )}
                          </div>
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              </div>
            )}

            <div className="flex items-center gap-3 px-3.5 py-1.5">
              <Label htmlFor="to_email" className="text-xs font-medium text-muted-foreground w-20 shrink-0">
                Para
              </Label>
              <Input
                id="to_email"
                value={to}
                onChange={e => setTo(e.target.value)}
                placeholder="destinatario@dominio.com"
                className="h-8 border-none bg-transparent shadow-none px-1 text-xs focus-visible:ring-0"
              />
              {!showCc && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => setShowCc(true)}
                  className="h-6 px-2 text-[11px] text-muted-foreground hover:text-foreground rounded-lg shrink-0"
                >
                  + CC
                </Button>
              )}
            </div>

            {showCc && (
              <div className="flex items-center gap-3 px-3.5 py-1.5">
                <Label htmlFor="cc_emails" className="text-xs font-medium text-muted-foreground w-20 shrink-0">
                  CC
                </Label>
                <Input
                  id="cc_emails"
                  value={cc}
                  onChange={e => setCc(e.target.value)}
                  placeholder="copia1@dominio.com, copia2@dominio.com"
                  className="h-8 border-none bg-transparent shadow-none px-1 text-xs focus-visible:ring-0"
                />
              </div>
            )}

            <div className="flex items-center gap-3 px-3.5 py-1.5">
              <Label htmlFor="subject" className="text-xs font-medium text-muted-foreground w-20 shrink-0">
                Asunto
              </Label>
              <Input
                id="subject"
                value={subject}
                onChange={e => setSubject(e.target.value)}
                placeholder="Escribe el asunto del correo..."
                className="h-8 border-none bg-transparent shadow-none px-1 text-xs font-medium focus-visible:ring-0"
              />
            </div>
          </div>

          {/* Panel colapsable de Asistente KAI */}
          <div className="border border-primary/20 bg-primary/5 rounded-2xl p-3 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <button
                type="button"
                onClick={() => setShowAiPanel(prev => !prev)}
                className="flex items-center gap-1.5 text-primary text-xs font-semibold tracking-wide"
              >
                <Sparkles className="h-3.5 w-3.5" />
                <span>Asistente KAI para redactar</span>
                {showAiPanel ? <ChevronUp className="h-3.5 w-3.5 opacity-70" /> : <ChevronDown className="h-3.5 w-3.5 opacity-70" />}
              </button>
              {showAiPanel && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => handleToggleDictation('aiInstructions')}
                  disabled={isProcessingAudio}
                  className={`h-7 px-2.5 text-xs rounded-xl gap-1.5 transition-all ${
                    isRecording && dictationTarget === 'aiInstructions'
                      ? 'bg-destructive text-destructive-foreground hover:bg-destructive/90 animate-pulse'
                      : 'text-primary hover:text-primary hover:bg-primary/10'
                  }`}
                  title="Dictar instrucciones para KAI"
                >
                  {isRecording && dictationTarget === 'aiInstructions' ? (
                    <>
                      <MicOff className="h-3.5 w-3.5" />
                      <span>Detener</span>
                    </>
                  ) : isProcessingAudio && dictationTarget === 'aiInstructions' ? (
                    <>
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      <span>Procesando</span>
                    </>
                  ) : (
                    <>
                      <Mic className="h-3.5 w-3.5" />
                      <span>Dictar</span>
                    </>
                  )}
                </Button>
              )}
            </div>

            {showAiPanel && (
              <div className="flex gap-2">
                <Input
                  value={aiInstructions}
                  onChange={e => setAiInstructions(e.target.value)}
                  placeholder="Ej. 'Responde amablemente que estaré disponible el miércoles por la tarde'"
                  className="flex-1 h-9 text-xs bg-background rounded-xl border-border/60"
                />
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={handleAIDraft}
                  disabled={isDrafting}
                  className="h-9 rounded-xl px-3.5 text-xs font-medium shrink-0"
                >
                  {isDrafting ? (
                    <>
                      <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" />
                      Pensando...
                    </>
                  ) : (
                    'Generar borrador'
                  )}
                </Button>
              </div>
            )}
          </div>

          {/* Cuerpo del mensaje + Dictado con Whisper */}
          <div className="space-y-1.5">
            <div className="flex justify-between items-center">
              <Label htmlFor="body" className="text-xs font-semibold text-muted-foreground uppercase tracking-wider">
                Mensaje
              </Label>
              <div className="flex items-center gap-2">
                {isRecording && dictationTarget === 'body' && (
                  <span className="flex items-center gap-1.5 text-xs text-destructive font-medium animate-pulse">
                    <span className="h-2 w-2 rounded-full bg-destructive inline-block animate-ping" />
                    Dictando en vivo...
                  </span>
                )}
                {isProcessingAudio && dictationTarget === 'body' && (
                  <span className="flex items-center gap-1.5 text-xs text-muted-foreground font-medium">
                    <Loader2 className="h-3 w-3 animate-spin text-primary" />
                    Procesando audio...
                  </span>
                )}
                <Button
                  type="button"
                  size="sm"
                  variant={isRecording && dictationTarget === 'body' ? 'destructive' : 'outline'}
                  onClick={() => handleToggleDictation('body')}
                  disabled={isProcessingAudio}
                  className="h-7 rounded-xl gap-1.5 px-2.5 text-xs"
                >
                  {isRecording && dictationTarget === 'body' ? (
                    <>
                      <MicOff className="h-3.5 w-3.5" />
                      <span>Detener dictado</span>
                    </>
                  ) : isProcessingAudio && dictationTarget === 'body' ? (
                    <>
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      <span>Finalizando...</span>
                    </>
                  ) : (
                    <>
                      <Mic className="h-3.5 w-3.5 text-primary" />
                      <span>Dictar con micrófono</span>
                    </>
                  )}
                </Button>
              </div>
            </div>
            <Textarea
              id="body"
              value={body}
              onChange={e => setBody(e.target.value)}
              className="min-h-[220px] rounded-2xl border-border/60 bg-background font-sans text-sm leading-relaxed resize-y"
              placeholder="Escribe o dicta tu mensaje aquí..."
            />
          </div>
        </div>

        <div className="px-6 py-4 border-t border-border/50 bg-muted/10 flex justify-end items-center gap-2">
          <Button variant="ghost" onClick={onClose} className="rounded-xl text-xs">
            Descartar
          </Button>
          <Button
            onClick={handleSend}
            disabled={isSending}
            className="rounded-xl text-xs gap-1.5 px-5 text-white bg-[linear-gradient(135deg,hsl(220_100%_60%)_0%,hsl(200_100%_50%)_100%)] hover:opacity-95 shadow-sm"
          >
            {isSending ? (
              <>
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                Enviando...
              </>
            ) : (
              <>
                <Send className="h-3.5 w-3.5" />
                Enviar correo
              </>
            )}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
