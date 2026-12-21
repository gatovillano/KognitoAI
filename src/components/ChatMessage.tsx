// ChatMessage.tsx
import React, { useState, useEffect, useMemo } from 'react';
import ReactDOMServer from 'react-dom/server';
import Image from 'next/image';
import { motion, AnimatePresence } from 'framer-motion'; // Importar motion


import { ChatAvatar } from './ChatAvatar';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogTrigger } from '@/components/ui/dialog';
import { BrainCircuit, ChevronDown, ChevronUp, Check, X, Edit3, ChevronLeft, ChevronRight, Trash2, ExternalLink, Globe, GraduationCap } from 'lucide-react';
import { Copy, Play, Loader2, Pause, RefreshCw, Folder, File as FileIcon, FileText, Network, Download, Wrench, Cog } from 'lucide-react';
import { MarkdownRenderer } from '@/components/MarkdownRenderer';
import DeepResearchVisualizer from '@/components/DeepResearchVisualizer';
import { Source, SourceButton, ContentPart, isAcademicSource } from '@/components/SourceButton';
import { processMessageWithCitations, collectSourcesFromMessage, getSourceIdentityKey } from '@/lib/chatUtils';
import { useUserSettings } from '@/contexts/UserSettingsContext';
import PtyTerminalEmbedded from '@/components/terminal/PtyTerminalEmbedded';
import { useAuth } from '@/contexts/AuthContext';

export interface Artifact {
  id: number;
  content: string;
  type: 'html' | 'css' | 'js' | 'svg' | 'webpage';
  version: number;
}

export interface MessageContentPart {
  type: 'text' | 'reasoning' | 'tool_call' | 'tool_result';
  content: string;
  id?: string;
  status?: 'start' | 'end' | 'error';
  tool_name?: string;
  progress?: number;
  status_message?: string;
  current_node?: string;
  pty_session?: { session_id: string; command?: string };
}

interface ChatMessageProps {
  msg: {
    text: string;
    sender: 'user' | 'ai';
    created_at: string;
    model_name?: string;
    image_base64?: string;
    images_base64?: string[];
    document_url?: string;
    artifact?: Artifact;
    ragContext?: any[];
    sources?: any[];
    chunks?: string[];
    reasoning?: string;
    reasoning_chunks?: string[];
    content_parts?: MessageContentPart[];
    pty_session?: any;
    tool_code?: string;
  };
  index: number;
  handleCopyMessage: (text: string) => void;
  handleRetry: (text: string) => void;
  handleDeleteMessage?: (msg: { text: string; sender: 'user' | 'ai'; created_at: string }) => void;
  handlePlayAudio: (text: string, index: number) => void;
  isAudioLoading: boolean;
  playingMessageIndex: number | null;
  isAudioPaused: boolean;
  children?: React.ReactNode; // Añadir la propiedad children
  onSourceClick?: (source: any) => void;
  scrollToBottom?: (behavior?: 'smooth' | 'auto', force?: boolean) => void;
  responsePosition?: {
    current: number;
    total: number;
  };
  onPrevResponse?: () => void;
  onNextResponse?: () => void;
}





const ReasoningBlock = ({ content, isThinkingOnly }: { content: string, isThinkingOnly: boolean }) => {
  const [isExpanded, setIsExpanded] = useState(false);

  return (    <div className="mb-4">
      <button
        onClick={() => setIsExpanded(!isExpanded)}
        className="flex items-center gap-2 mb-2 hover:bg-primary/10 p-1 px-2 rounded-lg transition-all duration-300 group/thinking"
      >
        <motion.div
          className="relative p-1 rounded-md transition-colors"
          animate={isThinkingOnly ? {
            scale: [1, 1.05, 1],
          } : {}}
          transition={isThinkingOnly ? {
            duration: 2,
            repeat: Infinity,
            ease: "easeInOut"
          } : {}}
        >
          {isThinkingOnly && (
            <motion.div
              className="absolute inset-0 bg-primary/20 blur-md rounded-full"
              animate={{
                opacity: [0.2, 0.5, 0.2],
                scale: [0.8, 1.2, 0.8],
              }}
              transition={{
                duration: 3,
                repeat: Infinity,
                ease: "easeInOut"
              }}
            />
          )}
          <BrainCircuit className="h-3.5 w-3.5 text-primary relative z-10" />
        </motion.div>
        <p className="font-bold uppercase tracking-[0.2em] text-[9px] text-primary/70 flex items-center gap-1 min-w-[80px] ml-1">
          {isThinkingOnly ? (
            <span className="flex items-center">
              Pensando
              <span className="flex ml-0.5">
                {[0, 1, 2].map((i) => (
                  <motion.span
                    key={i}
                    initial={{ opacity: 0 }}
                    animate={{ opacity: [0, 1, 0] }}
                    transition={{
                      duration: 1.5,
                      repeat: Infinity,
                      delay: i * 0.2,
                      ease: "easeInOut"
                    }}
                  >
                    .
                  </motion.span>
                ))}
              </span>
            </span>
          ) : (
            "Pensamiento"
          )}
        </p>
        <motion.div
          animate={{ rotate: isExpanded ? 180 : 0 }}
          transition={{ duration: 0.3 }}
        >
          <ChevronDown className="h-3 w-3 text-primary/60" />
        </motion.div>
      </button>

      <AnimatePresence>
        {isExpanded && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.3 }}
            className="overflow-hidden"
          >
            <div className="pl-4 border-l-2 border-primary/20 py-1 mb-2">
              <MarkdownRenderer
                content={content}
                fontSize="text-[13px]"
                style={{ color: 'var(--primary)', opacity: 0.8 }}
              />
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
};

const stripHtml = (text: string) => {
  return text.replace(/<[^>]*>/g, '');
};

const ToolCallBlock = ({ part }: { part: MessageContentPart }) => {
  const { user, token } = useAuth();
  const isTerminal = part.tool_name === 'terminal_executor' && !!part.pty_session;
  const isResearch =
    part.tool_name === 'anthropological_deep_research' ||
    part.tool_name === 'deep_research' ||
    part.tool_name === 'deep_research_tool';
  const isAnthro = part.tool_name === 'anthropological_deep_research';

  // La terminal es persistente y desplegada (estilo kogniterm-desktop):
  // siempre visible, nunca colapsada, con input interactivo en vivo.
  const [isExpanded, setIsExpanded] = useState(isTerminal || part.status === 'error');
  const [isManuallyCollapsed, setIsManuallyCollapsed] = useState(false);
  const hasContent = (!!part.content && part.status !== 'start') || isTerminal;
  const terminalActive = isTerminal && part.status === 'start';

  useEffect(() => {
    if (isTerminal || part.status === 'error') {
      setIsExpanded(true);
    }
  }, [isTerminal, part.status]);

  const isError = part.status === 'error';

  // ── Indicador de progreso de Investigación Profunda / Antropológica ──
  if (isResearch) {
    const isRunning = part.status === 'start';
    const progress = typeof part.progress === 'number' ? part.progress : (isRunning ? 5 : 100);
    const defaultStatus = isRunning
      ? (isAnthro ? 'Iniciando investigación antropológica profunda...' : 'Iniciando investigación profunda...')
      : (isAnthro ? 'Investigación antropológica completada' : 'Investigación profunda completada');
    const statusText = part.status_message || defaultStatus;
    const title = isAnthro ? 'Investigación Antropológica Profunda' : 'Deep Research';
    const subtitle = isAnthro ? 'ANÁLISIS CUALITATIVO Y MARCO TEÓRICO' : 'PROCESANDO CONOCIMIENTO GLOBAL';

    return (
      <div className="mb-4">
        <div className="flex flex-col overflow-hidden transition-all duration-300">
          {isRunning ? (
            <div className="my-2">
              <DeepResearchVisualizer
                progress={progress}
                statusText={statusText}
                currentStep={part.current_node}
                title={title}
                subtitle={subtitle}
                isAnthropological={isAnthro}
              />
            </div>
          ) : (
            <>
              <button
                onClick={() => hasContent && setIsExpanded(!isExpanded)}
                disabled={!hasContent}
                className="flex items-center gap-3 w-full text-left p-3 rounded-2xl border border-primary/20 bg-primary/5 hover:bg-primary/10 transition-all shadow-sm"
              >
                {isError ? (
                  <div className="p-2 rounded-xl bg-destructive/10 text-destructive">
                    <X className="h-4 w-4" />
                  </div>
                ) : (
                  <div className="p-2 rounded-xl bg-emerald-500/10 border border-emerald-500/20 text-emerald-500">
                    <BrainCircuit className="h-4 w-4" />
                  </div>
                )}
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2">
                    <p className={`text-xs font-semibold ${isError ? 'text-destructive' : 'text-primary'}`}>
                      {title}
                    </p>
                    <span className={`text-[10px] px-1.5 py-0.5 rounded-full font-medium ${
                      isError ? 'bg-destructive/10 text-destructive' : 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400'
                    }`}>
                      {isError ? 'Falló' : 'Completado • 100%'}
                    </span>
                  </div>
                  <p className="text-[11px] text-muted-foreground truncate mt-0.5">
                    {isError ? (part.content || 'Error durante la investigación') : statusText}
                  </p>
                </div>
                {hasContent && (
                  <motion.div
                    animate={{ rotate: isExpanded ? 180 : 0 }}
                    transition={{ duration: 0.3 }}
                  >
                    <ChevronDown className={`h-3.5 w-3.5 ${isError ? 'text-destructive/80' : 'text-primary/60'}`} />
                  </motion.div>
                )}
              </button>

              <AnimatePresence>
                {isExpanded && (
                  <motion.div
                    initial={{ height: 0, opacity: 0 }}
                    animate={{ height: "auto", opacity: 1 }}
                    exit={{ height: 0, opacity: 0 }}
                    transition={{ duration: 0.3 }}
                  >
                    <div className="py-3 px-4 mt-2 rounded-2xl border border-primary/10 bg-muted/20">
                      <div className="flex items-center gap-2 mb-2 text-[10px] font-bold uppercase tracking-widest text-primary/70">
                        <ExternalLink className="h-3 w-3" />
                        Resultados de la investigación
                      </div>
                      <div className="max-h-[350px] overflow-y-auto pr-2 custom-scrollbar">
                        <MarkdownRenderer
                          content={part.content}
                          fontSize="text-[12px]"
                          style={{ color: 'var(--foreground)', opacity: 0.9 }}
                        />
                      </div>
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>
            </>
          )}
        </div>
      </div>
    );
  }

  // ── Terminal interactiva en tiempo real: render directo, sin colapso ──
  if (isTerminal) {
    const sessionId = part.pty_session!.session_id;
    const command = part.pty_session!.command;
    const collapsed = isManuallyCollapsed;
    return (
      <div className="mb-4">
        <div className="flex flex-col overflow-hidden transition-all duration-300">
          <button
            onClick={() => setIsManuallyCollapsed((v) => !v)}
            className="flex items-center gap-2 w-full text-left cursor-pointer"
          >
            {terminalActive ? (
              <Loader2 className="h-3.5 w-3.5 text-primary animate-spin" />
            ) : (
              <Folder className="h-3.5 w-3.5 text-primary" />
            )}
            <p className="text-[11px] font-medium flex-1 text-primary/80">
              {`Terminal: ${command || part.tool_name || 'bash'}`}
              {terminalActive ? ' - Ejecutando' : ' - Finalizada'}
            </p>
            <motion.div
              animate={{ rotate: collapsed ? 0 : 180 }}
              transition={{ duration: 0.3 }}
            >
              <ChevronDown className="h-3 w-3 text-primary/60" />
            </motion.div>
          </button>

          <AnimatePresence initial={false}>
            {!collapsed && (
              <motion.div
                key={`pty-${sessionId}-${terminalActive ? 'live' : 'done'}`}
                initial={{ height: 0, opacity: 0 }}
                animate={{ height: "auto", opacity: 1 }}
                exit={{ height: 0, opacity: 0 }}
                transition={{ duration: 0.3 }}
                className="overflow-hidden"
              >
                <div className="py-3">
                  <div className="overflow-hidden rounded-xl border border-white/10 bg-[#05070d] shadow-[0_0_0_1px_rgba(0,0,0,0.4),0_8px_24px_-12px_rgba(0,0,0,0.8)]">
                    <PtyTerminalEmbedded
                      key={sessionId}
                      accountId={(user?.account_id || user?.id) as string || ''}
                      token={token || ''}
                      sessionId={sessionId}
                      apiBaseUrl={process.env.NEXT_PUBLIC_API_URL || ''}
                      initialCommand={command}
                      active={terminalActive}
                    />
                  </div>
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      </div>
    );
  }

  return (
    <div className="mb-4">
      <div className="flex flex-col overflow-hidden transition-all duration-300">
        <button
          onClick={() => hasContent && setIsExpanded(!isExpanded)}
          disabled={!hasContent}
          className="flex items-center gap-2 w-full text-left"
        >
          {part.status === 'start' ? (
            <Cog className="h-3.5 w-3.5 text-primary animate-spin" />
          ) : isError ? (
            <X className="h-3.5 w-3.5 text-destructive" />
          ) : (
            <Wrench className="h-3.5 w-3.5 text-primary" />
          )}
          <p className={`text-[11px] font-medium flex-1 ${isError ? 'text-destructive font-semibold' : 'text-primary/80'}`}>
            {part.tool_name ? `Herramienta: ${part.tool_name}` : 'Ejecutando herramienta...'}
            {part.status === 'end' && ' - Completado'}
            {part.status === 'error' && ' - Falló'}
          </p>
          {hasContent && (
             <motion.div
               animate={{ rotate: isExpanded ? 180 : 0 }}
               transition={{ duration: 0.3 }}
             >
               <ChevronDown className={`h-3 w-3 ${isError ? 'text-destructive/80' : 'text-primary/60'}`} />
             </motion.div>
          )}
        </button>

        <AnimatePresence>
          {isExpanded && (
            <motion.div
              initial={{ height: 0, opacity: 0 }}
              animate={{ height: "auto", opacity: 1 }}
              exit={{ height: 0, opacity: 0 }}
              transition={{ duration: 0.3 }}
            >
              <div className="py-2">
                <div className="flex items-center gap-2 mb-2 text-[10px] font-bold uppercase tracking-widest text-primary/60">
                   <ExternalLink className="h-3 w-3" />
                   Salida de la herramienta
                </div>
                <div className="max-h-[300px] overflow-y-auto pr-2 custom-scrollbar">
                  <MarkdownRenderer
                    content={part.content}
                    fontSize="text-[12px]"
                    style={{ color: 'var(--foreground)', opacity: 0.9 }}
                  />
                </div>
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    </div>
  );
};

const ChatMessageComponent: React.FC<ChatMessageProps> = ({
  msg,
  index,
  handleCopyMessage,
  handleRetry,
  handleDeleteMessage,
  handlePlayAudio,
  isAudioLoading,
  playingMessageIndex,
  isAudioPaused,
  children,
  onSourceClick,
  scrollToBottom,
  responsePosition,
  onPrevResponse,
  onNextResponse,
}) => {
  const { settings } = useUserSettings();
  const { user, token } = useAuth();
  const [isEditing, setIsEditing] = useState(false);
  const [editedText, setEditedText] = useState(msg.text);

  // Determinar si está pensando solamente (para el fallback)
  const hasReasoning = !!(msg.reasoning || (msg.reasoning_chunks && msg.reasoning_chunks.length > 0));
  const isThinkingOnly = !!(hasReasoning && !msg.text && msg.chunks !== undefined);

  const displayModelName = useMemo(() => {
    const rawModelName =
      msg.model_name || settings?.llm_model || settings?.effective_llm_model;
    return rawModelName
      ? rawModelName.split('/').pop()?.split(':')[0]
      : 'Assistant';
  }, [msg.model_name, settings?.llm_model, settings?.effective_llm_model]);

  const citationText = useMemo(() => {
    if (msg.content_parts && msg.content_parts.length > 0) {
      return msg.content_parts
        .filter((part) => part.type === 'text')
        .map((part) => part.content)
        .join('\n\n');
    }

    return msg.text;
  }, [msg.content_parts, msg.text]);

  const { citationSources, additionalSources } = useMemo(() => {
    return collectSourcesFromMessage(msg.sources, msg.ragContext, citationText);
  }, [msg.sources, msg.ragContext, citationText]);

  const { contentParts: parsedContentParts, citedSources: parsedCitedSources, resolvedSources } = useMemo(() => {
    return processMessageWithCitations(citationText, citationSources);
  }, [citationText, citationSources]);

  const citationNumberBySource = useMemo(() => {
    return new Map(resolvedSources.map((source, index) => {
      const numericId = Number(source.id);
      const citationNumber =
        source.id !== undefined && source.id !== null && source.id !== '' && !Number.isNaN(numericId)
          ? numericId
          : index + 1;
      return [getSourceIdentityKey(source), citationNumber];
    }));
  }, [resolvedSources]);

  const displaySources = parsedCitedSources.length > 0
    ? parsedCitedSources
    : (citationSources.length > 0 ? citationSources : additionalSources);

  const imagesToShow = useMemo(() => {
    const urls: string[] = [];
    
    // Extract images from markdown text
    if (msg.text) {
      const matches = msg.text.matchAll(/!\[.*?\]\((.*?)\)/g);
      for (const match of matches) {
        if (match[1]) {
          urls.push(match[1]);
        }
      }
    }
    
    // Extract images from content parts if any
    if (msg.content_parts) {
      msg.content_parts.forEach(part => {
        if (part.type === 'text' && part.content) {
          const matches = part.content.matchAll(/!\[.*?\]\((.*?)\)/g);
          for (const match of matches) {
            if (match[1]) {
              urls.push(match[1]);
            }
          }
        }
      });
    }

    const rawImages = Array.from(new Set([
      ...(msg.image_base64 ? [msg.image_base64] : []),
      ...(msg.images_base64 || []),
      ...urls,
    ]));

    // Prepend API URL to relative paths if necessary
    return rawImages.map(img => {
      if (img.startsWith('/tmp/') || img.startsWith('/media/')) {
        const apiUrl = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000';
        return `${apiUrl}${img}`;
      }
      return img;
    });
  }, [msg.image_base64, msg.images_base64, msg.text, msg.content_parts]);

  const handleEdit = () => setIsEditing(true);
  const handleSave = () => {
    msg.text = editedText;
    setIsEditing(false);
  };
  const handleCancel = () => {
    setEditedText(msg.text);
    setIsEditing(false);
  };

  return (
    <motion.div
      key={index}
      className="text-base sm:text-lg break-words font-sans p-1 sm:p-4 font-normal transition-all duration-500 group"
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.6, ease: "easeOut" }}
    >
      {msg.sender === 'user' ? (
        <div className="flex flex-col items-end mb-2">
          <div className="flex items-start gap-3 max-w-[100%] mr-4" style={{ marginRight: '20px' }}>
            <div className="rounded-2xl bg-user-bubble/80 border border-border/20 px-4 py-3 text-foreground relative min-w-[100px] shadow-sm">
              {isEditing ? (
                <textarea
                  value={editedText}
                  onChange={(e) => setEditedText(e.target.value)}
                  className="w-full min-h-[80px] p-3 border border-border/30 rounded-2xl resize-y focus:outline-none focus:ring-2 focus:ring-primary bg-background text-foreground"
                />
              ) : (
                <div className="text-sm sm:text-base break-words font-sans [&_p]:my-0 leading-relaxed text-foreground">
                  <MarkdownRenderer content={msg.text} />
                </div>
              )}

              {/* Imágenes del usuario */}
              {imagesToShow.length > 0 && (
                <div className="mt-3 flex flex-wrap gap-2 justify-end">
                  {imagesToShow.map((img, imgIdx) => (
                    <Dialog key={imgIdx}>
                      <DialogTrigger asChild>
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img
                          src={img}
                          alt={`Imagen ${imgIdx + 1}`}
                          className="max-w-[200px] max-h-[200px] rounded-xl cursor-pointer hover:opacity-90 transition-all border border-border/20 shadow-sm object-cover"
                        />
                      </DialogTrigger>
                      <DialogContent className="max-w-[95vw] max-h-[95vh] p-0 overflow-hidden bg-black/80 backdrop-blur-sm border-none flex items-center justify-center">
                        {/* eslint-disable-next-line @next/next/no-img-element */}
                        <img src={img} alt={`Imagen ${imgIdx + 1}`} className="max-w-full max-h-full object-contain" />
                      </DialogContent>
                    </Dialog>
                  ))}
                </div>
              )}

              {msg.ragContext && msg.ragContext.length > 0 && (
                <div className="mt-3 border-t border-border/20 pt-3">
                  <div className="space-y-2">
                    {msg.ragContext.map((item, idx) => {
                      const isOnlyOffice = item.type === 'onlyoffice' || item.doc_source === 'onlyoffice' || item.name?.startsWith('[OnlyOffice]');
                      return (
                        <div key={idx} className="flex items-center gap-2 text-sm p-2 bg-background/50 rounded-lg">
                          {isOnlyOffice ? (
                            <FileText className="h-4 w-4 text-blue-500 flex-shrink-0" />
                          ) : item.type === 'document' ? (
                            <FileIcon className="h-4 w-4 text-emerald-500 flex-shrink-0" />
                          ) : (
                            <Folder className="h-4 w-4 text-amber-500 flex-shrink-0" />
                          )}
                          <span className="truncate flex-1">{item.name}</span>
                          {isOnlyOffice ? (
                            <span className="text-[10px] font-semibold text-blue-600 bg-blue-50 dark:bg-blue-950/40 px-1.5 py-0.5 rounded flex-shrink-0">
                              OnlyOffice
                            </span>
                          ) : (
                            <span className="text-[10px] font-semibold text-emerald-600 bg-emerald-50 dark:bg-emerald-950/40 px-1.5 py-0.5 rounded flex-shrink-0">
                              RAG
                            </span>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
            </div>
          </div>
          <div className="flex items-center gap-1 mt-1 mr-4 opacity-100 sm:opacity-0 sm:group-hover:opacity-100 transition-all">
            <Button
              variant="ghost"
              size="sm"
              className="h-7 w-7 p-1.5 opacity-70 hover:opacity-100 hover:bg-accent/40 rounded-lg transition-all"
              onClick={() => handleCopyMessage(msg.text)}
              title="Copiar"
            >
              <Copy className="h-3.5 w-3.5" />
            </Button>
            {isEditing ? (
              <>
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-7 w-7 p-1.5 opacity-70 hover:opacity-100 hover:bg-accent/40 text-green-600 rounded-lg transition-all"
                  onClick={handleSave}
                  title="Guardar"
                >
                  <Check className="h-3.5 w-3.5" />
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-7 w-7 p-1.5 opacity-70 hover:opacity-100 hover:bg-accent/40 text-red-600 rounded-lg transition-all"
                  onClick={handleCancel}
                  title="Cancelar"
                >
                  <X className="h-3.5 w-3.5" />
                </Button>
              </>
            ) : (
              <>
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-7 w-7 p-1.5 opacity-70 hover:opacity-100 hover:bg-accent/40 rounded-lg transition-all"
                  onClick={() => handleRetry(msg.text)}
                  title="Reintentar"
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-7 w-7 p-1.5 opacity-70 hover:opacity-100 hover:bg-accent/40 rounded-lg transition-all"
                  onClick={handleEdit}
                  title="Editar"
                >
                  <Edit3 className="h-3.5 w-3.5" />
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-7 w-7 p-1.5 opacity-70 hover:opacity-100 hover:bg-accent/40 text-red-500 rounded-lg transition-all"
                  onClick={() => handleDeleteMessage?.({ text: msg.text, sender: msg.sender, created_at: msg.created_at })}
                  title="Eliminar mensaje"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </Button>
              </>
            )}
          </div>
        </div>
      ) : (
        <div className="flex flex-col mb-8">
          <div className="flex items-start gap-4">
            <div className="flex-shrink-0 mt-1">
              <ChatAvatar sender="ai" />
            </div>
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-2 mb-2">
                <div className="flex items-center gap-1.5 bg-primary/10 px-2.5 py-0.5 rounded-full">
                  <span className="font-bold text-[10px] uppercase tracking-wider text-primary">KAI Intelligence</span>
                </div>
                <span className="text-[10px] font-medium text-muted-foreground/60 tracking-wider">{displayModelName}</span>
              </div>

              <div className="w-full">
                {msg.content_parts && msg.content_parts.length > 0 ? (
                  msg.content_parts.map((part, idx) => {
                    if (part.type === 'reasoning') {
                      const isLastReasoning = idx === msg.content_parts!.length - 1 && !msg.text && msg.chunks !== undefined;
                      return <ReasoningBlock key={idx} content={part.content} isThinkingOnly={isLastReasoning} />;
                    }
                    if (part.type === 'tool_call') {
                      return <ToolCallBlock key={idx} part={part} />;
                    }
                    if (part.type === 'text') {
                      return (
                        <div key={idx} className="mb-4">
                          <CitedMarkdownPart
                            content={part.content}
                            citationSources={citationSources}
                            fontSize="text-sm sm:text-base"
                            isStreaming={idx === msg.content_parts!.length - 1 && msg.chunks !== undefined}
                            onSourceClick={onSourceClick}
                          />
                        </div>
                      );
                    }
                    return null;
                  })
                ) : (
                  <>
                    {(msg.reasoning || (msg.reasoning_chunks && msg.reasoning_chunks.length > 0)) && (
                      <ReasoningBlock 
                        content={msg.reasoning || msg.reasoning_chunks?.join('') || ""} 
                        isThinkingOnly={isThinkingOnly} 
                      />
                    )}
                    <div className="mb-4">
                      <MarkdownRenderer
                        contentParts={parsedContentParts}
                        content={msg.text}
                        fontSize="text-sm sm:text-base"
                        isStreaming={msg.chunks !== undefined}
                        onSourceClick={onSourceClick}
                      />
                    </div>
                  </>
                )}


                    {/* Embedded PTY terminal if the tool provided a session and wasn't already rendered inside ToolCallBlock */}
                    {msg.pty_session && (!msg.content_parts || !msg.content_parts.some((p: any) => p.type === 'tool_call' && (p as any).pty_session)) && (
                      <div className="mb-4">
                        <div className="overflow-hidden rounded-xl border border-white/10 bg-[#05070d] shadow-[0_0_0_1px_rgba(0,0,0,0.4),0_8px_24px_-12px_rgba(0,0,0,0.8)]">
                          <PtyTerminalEmbedded
                            accountId={(user?.account_id || user?.id) as string}
                            token={token || ''}
                            sessionId={msg.pty_session.session_id}
                            apiBaseUrl={process.env.NEXT_PUBLIC_API_URL || ''}
                            initialCommand={msg.pty_session.command}
                            active={false}
                          />
                        </div>
                      </div>
                    )}

                {/* Imágenes de la IA */}
                {imagesToShow.length > 0 && msg.sender === 'ai' && (
                  <div className="mt-3 flex flex-wrap gap-2">
                    {imagesToShow.map((img, imgIdx) => (
                      <Dialog key={imgIdx}>
                        <DialogTrigger asChild>
                          {/* eslint-disable-next-line @next/next/no-img-element */}
                          <img
                            src={img}
                            alt={`Imagen ${imgIdx + 1}`}
                            className="max-w-[200px] max-h-[200px] rounded-xl cursor-pointer hover:opacity-90 transition-all border border-border/20 shadow-sm object-cover"
                          />
                        </DialogTrigger>
                        <DialogContent className="max-w-[95vw] max-h-[95vh] p-0 overflow-hidden bg-black/80 backdrop-blur-sm border-none flex items-center justify-center">
                          {/* eslint-disable-next-line @next/next/no-img-element */}
                          <img src={img} alt={`Imagen ${imgIdx + 1}`} className="max-w-full max-h-full object-contain" />
                        </DialogContent>
                      </Dialog>
                    ))}
                  </div>
                )}

                {displaySources.length > 0 && (
                  <SourcesList
                    sources={displaySources}
                    citationNumberBySource={citationNumberBySource}
                    onSourceClick={onSourceClick}
                  />
                )}
              </div>
              
              <div className="flex items-center gap-1 mt-3 ml-2 opacity-100 sm:opacity-0 sm:group-hover:opacity-100 transition-all">
                {msg.sender === 'ai' && responsePosition && responsePosition.total > 1 && (
                  <div className="flex items-center gap-1 mr-2 px-2 py-0.5 rounded-lg border border-border/20 bg-muted/20">
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-7 w-7 p-1.5 opacity-70 hover:opacity-100 hover:bg-accent/40 rounded-lg transition-all"
                      onClick={onPrevResponse}
                      disabled={!onPrevResponse || responsePosition.current <= 1}
                    >
                      <ChevronLeft className="h-3.5 w-3.5" />
                    </Button>
                    <span className="text-[11px] font-medium text-muted-foreground min-w-[44px] text-center">
                      {responsePosition.current}/{responsePosition.total}
                    </span>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-7 w-7 p-1.5 opacity-70 hover:opacity-100 hover:bg-accent/40 rounded-lg transition-all"
                      onClick={onNextResponse}
                      disabled={!onNextResponse || responsePosition.current >= responsePosition.total}
                    >
                      <ChevronRight className="h-3.5 w-3.5" />
                    </Button>
                  </div>
                )}
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-8 w-8 p-1.5 opacity-70 hover:opacity-100 hover:bg-accent/40 rounded-lg transition-all"
                  onClick={() => handleCopyMessage(msg.text)}
                  title="Copiar"
                >
                  <Copy className="h-3.5 w-3.5" />
                </Button>
                <Button 
                  variant="ghost" 
                  size="sm" 
                  className="h-8 w-8 p-1.5 opacity-70 hover:opacity-100 hover:bg-accent/40 rounded-lg transition-all" 
                  onClick={() => {
                    const cleanText = stripHtml(msg.text);
                    if (playingMessageIndex === index && !isAudioLoading) {
                      handlePlayAudio(cleanText, index);
                    } else {
                      handlePlayAudio(cleanText, index);
                    }
                  }}
                  title="Audio"
                >
                  {playingMessageIndex === index ? (
                    isAudioLoading ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : isAudioPaused ? (
                      <Play className="h-3.5 w-3.5" />
                    ) : (
                      <Pause className="h-3.5 w-3.5" />
                    )
                  ) : (
                    <Play className="h-3.5 w-3.5" />
                  )}
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-8 w-8 p-1.5 opacity-70 hover:opacity-100 hover:bg-accent/40 text-red-500 rounded-lg transition-all"
                  onClick={() => handleDeleteMessage?.({ text: msg.text, sender: msg.sender, created_at: msg.created_at })}
                  title="Eliminar mensaje"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </Button>
              </div>
            </div>
          </div>
        </div>
      )}
    </motion.div>
  );
};

// ─── Memoized text part with citations (avoids re-rendering completed parts during streaming) ─
const CitedMarkdownPart = React.memo<{
  content: string;
  citationSources: Source[];
  fontSize?: string;
  isStreaming?: boolean;
  onSourceClick?: (source: Source) => void;
}>(({ content, citationSources, fontSize, isStreaming, onSourceClick }) => {
  const { contentParts } = useMemo(
    () => processMessageWithCitations(content, citationSources),
    [content, citationSources]
  );

  return (
    <MarkdownRenderer
      contentParts={contentParts}
      content={content}
      fontSize={fontSize}
      isStreaming={isStreaming}
      onSourceClick={onSourceClick}
    />
  );
});
CitedMarkdownPart.displayName = 'CitedMarkdownPart';

// ─── Sources toggle (OpenWebUI-inspired grouping, separated Local vs Web) ─
const SourcesList: React.FC<{
  sources: Source[];
  citationNumberBySource: Map<string, number>;
  onSourceClick?: (source: any) => void;
}> = ({ sources, citationNumberBySource, onSourceClick }) => {
  const [open, setOpen] = useState(false);

  // Separar fuentes académicas verificadas, fuentes locales (documentos, notas, memorias) y búsqueda web
  const academicSources = sources.filter(s => isAcademicSource(s));
  const remainingSources = sources.filter(s => !isAcademicSource(s));
  const searchSources = remainingSources.filter(s => (s.type === 'web' || s.type === 'github') && s.url?.startsWith('http'));
  const localSources = remainingSources.filter(s => !((s.type === 'web' || s.type === 'github') && s.url?.startsWith('http')));

  const localOffset = academicSources.length;
  const webOffset = academicSources.length + localSources.length;
  const summaryParts = [
    academicSources.length > 0 ? `${academicSources.length} académicas` : null,
    localSources.length > 0 ? `${localSources.length} locales` : null,
    searchSources.length > 0 ? `${searchSources.length} web` : null,
  ].filter(Boolean);
  const summaryLabel = summaryParts.length > 0 ? summaryParts.join(' · ') : '0 fuentes';

  return (
    <div className="mt-3 -mx-0.5 w-full">
      <button
        onClick={() => setOpen(v => !v)}
        className="flex items-center gap-2 text-xs font-medium text-muted-foreground px-3 h-8 rounded-full hover:bg-muted/60 transition-colors border border-border/30"
      >
        <div className="flex items-center gap-1">
          {academicSources.length > 0 && (
            <span className="flex items-center justify-center w-4 h-4 rounded-full bg-rose-500/15 text-rose-600 dark:text-rose-400" title="Fuentes académicas verificadas">
              <GraduationCap className="w-2.5 h-2.5" />
            </span>
          )}
          {localSources.length > 0 && (
            <span className="flex items-center justify-center w-4 h-4 rounded-full bg-orange-500/15 text-orange-600 dark:text-orange-400" title="Fuentes locales">
              <FileText className="w-2.5 h-2.5" />
            </span>
          )}
          {searchSources.length > 0 && (
            <span className="flex -space-x-1 items-center" title="Fuentes de búsqueda web">
              {searchSources.slice(0, 3).map((s, i) => (
                /* eslint-disable-next-line @next/next/no-img-element */
                <img
                  key={i}
                  src={`https://www.google.com/s2/favicons?sz=16&domain=${s.url}`}
                  alt=""
                  className="w-4 h-4 rounded-full border border-background bg-muted"
                  onError={e => { (e.target as HTMLImageElement).style.display = 'none'; }}
                />
              ))}
            </span>
          )}
        </div>

        <span>{summaryLabel}</span>

        {open ? <ChevronUp className="h-3 w-3 ml-0.5" /> : <ChevronDown className="h-3 w-3 ml-0.5" />}
      </button>

      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            key="sources-list"
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: 'auto' }}
            exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.28, ease: 'easeInOut' }}
            className="overflow-hidden mt-3 pt-2"
          >
            <div className="flex flex-col gap-4 pl-1 max-w-xl w-full">
              {/* Sección de Fuentes Académicas Verificadas */}
              {academicSources.length > 0 && (
                <div className="space-y-1.5">
                  <div className="flex items-center gap-1.5 text-[11px] font-semibold text-rose-600 dark:text-rose-400 uppercase tracking-wider pl-0.5">
                    <GraduationCap className="w-3.5 h-3.5" />
                    <span>Fuentes Académicas Verificadas ({academicSources.length})</span>
                  </div>
                  <div className="flex flex-col gap-2">
                    {academicSources.map((source, idx) => (
                      <motion.div
                        key={`academic-${source.id}-${idx}`}
                        initial={{ opacity: 0, y: -6 }}
                        animate={{ opacity: 1, y: 0 }}
                        exit={{ opacity: 0, y: -6 }}
                        transition={{ duration: 0.2, delay: idx * 0.02, ease: 'easeOut' }}
                      >
                        <SourceButton
                          source={source}
                          citationNumber={citationNumberBySource.get(getSourceIdentityKey(source)) ?? idx + 1}
                          onSourceClick={onSourceClick}
                          showTitle={true}
                        />
                      </motion.div>
                    ))}
                  </div>
                </div>
              )}

              {/* Sección de Fuentes Locales */}
              {localSources.length > 0 && (
                <div className="space-y-1.5">
                  <div className="flex items-center gap-1.5 text-[11px] font-semibold text-orange-600 dark:text-orange-400 uppercase tracking-wider pl-0.5">
                    <FileText className="w-3.5 h-3.5" />
                    <span>Fuentes Locales / Base de Conocimiento ({localSources.length})</span>
                  </div>
                  <div className="flex flex-col gap-2">
                    {localSources.map((source, idx) => (
                      <motion.div
                        key={`local-${source.id}-${idx}`}
                        initial={{ opacity: 0, y: -6 }}
                        animate={{ opacity: 1, y: 0 }}
                        exit={{ opacity: 0, y: -6 }}
                        transition={{ duration: 0.2, delay: (localOffset + idx) * 0.02, ease: 'easeOut' }}
                      >
                        <SourceButton
                          source={source}
                          citationNumber={citationNumberBySource.get(getSourceIdentityKey(source)) ?? localOffset + idx + 1}
                          onSourceClick={onSourceClick}
                          showTitle={true}
                        />
                      </motion.div>
                    ))}
                  </div>
                </div>
              )}

              {/* Sección de Fuentes de Búsqueda Web */}
              {searchSources.length > 0 && (
                <div className="space-y-1.5">
                  <div className="flex items-center gap-1.5 text-[11px] font-semibold text-blue-600 dark:text-blue-400 uppercase tracking-wider pl-0.5">
                    <Globe className="w-3.5 h-3.5" />
                    <span>Búsqueda Web y Fuentes Externas ({searchSources.length})</span>
                  </div>
                  <div className="flex flex-col gap-2">
                    {searchSources.map((source, idx) => (
                      <motion.div
                        key={`search-${source.id}-${idx}`}
                        initial={{ opacity: 0, y: -6 }}
                        animate={{ opacity: 1, y: 0 }}
                        exit={{ opacity: 0, y: -6 }}
                        transition={{ duration: 0.2, delay: (webOffset + idx) * 0.02, ease: 'easeOut' }}
                      >
                        <SourceButton
                          source={source}
                          citationNumber={citationNumberBySource.get(getSourceIdentityKey(source)) ?? (webOffset + idx + 1)}
                          onSourceClick={onSourceClick}
                          showTitle={true}
                        />
                      </motion.div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
};

export const ChatMessage = React.memo(ChatMessageComponent, (prevProps, nextProps) => {
  return (
    prevProps.msg === nextProps.msg &&
    prevProps.index === nextProps.index &&
    prevProps.isAudioLoading === nextProps.isAudioLoading &&
    prevProps.playingMessageIndex === nextProps.playingMessageIndex &&
    prevProps.isAudioPaused === nextProps.isAudioPaused &&
    prevProps.handleCopyMessage === nextProps.handleCopyMessage &&
    prevProps.handleRetry === nextProps.handleRetry &&
    prevProps.handleDeleteMessage === nextProps.handleDeleteMessage &&
    prevProps.handlePlayAudio === nextProps.handlePlayAudio &&
    prevProps.onSourceClick === nextProps.onSourceClick &&
    prevProps.scrollToBottom === nextProps.scrollToBottom &&
    prevProps.responsePosition?.current === nextProps.responsePosition?.current &&
    prevProps.responsePosition?.total === nextProps.responsePosition?.total &&
    prevProps.onPrevResponse === nextProps.onPrevResponse &&
    prevProps.onNextResponse === nextProps.onNextResponse
  );
});
