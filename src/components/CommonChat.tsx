'use client';
import { useState, useEffect, useRef, useCallback, useMemo } from 'react';
import { useRouter } from 'next/navigation';
import Image from 'next/image';
import { motion, AnimatePresence } from 'framer-motion';
import apiClient from '@/lib/api';
import { useAuth } from '@/contexts/AuthContext';
import { useSearch } from '@/contexts/SearchContext';
import { useUserSettings } from '@/contexts/UserSettingsContext';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { ScrollArea } from '@/components/ui/scroll-area';
import { ArrowLeft, ArrowDown, FolderKanban, Bot, BrainCircuit, Search, X, Folder, File as FileIcon, Share2, Zap, ArrowUpRight } from 'lucide-react';
import { ChatMessage } from '@/components/ChatMessage';
import ChatInputBar from '@/components/ChatInputBar';
import { getSelectedAgentEngine } from '@/components/AgentEngineSelector';
import { stripMarkdown } from '@/lib/chatUtils';
import { BackgroundTaskIndicator } from '@/components/BackgroundTaskIndicator';
import {
  useChatThreads,
  createDefaultThreadSession,
  Source,
  ChatMessageType,
} from '@/contexts/ChatThreadsContext';
import DeepResearchVisualizer from '@/components/DeepResearchVisualizer';
import { AnalysisDetailDialog } from '@/app/(dashboard)/analysis/analysis-detail-dialog';
import { Analysis } from '@/lib/models';
import { ShareChatDialog } from '@/components/ShareChatDialog';
import { SelectedContextItem } from '@/types/context';

const INITIAL_RENDERED_MESSAGES = 40;
const RENDER_BATCH_SIZE = 30;

interface IndexedResponse {
  message: ChatMessageType;
  index: number;
}

interface SingleRenderItem {
  type: 'single';
  key: string;
  message: ChatMessageType;
  index: number;
}

interface RetryGroupRenderItem {
  type: 'retry_group';
  key: string;
  userMessage: ChatMessageType;
  userIndex: number;
  responses: IndexedResponse[];
}

type ChatRenderItem = SingleRenderItem | RetryGroupRenderItem;

const normalizeRetryText = (text: string): string =>
  text.trim().replace(/\s+/g, ' ').toLowerCase();

const areImagesEqual = (first: string[] = [], second: string[] = []): boolean => {
  if (first.length !== second.length) return false;
  return first.every((img, idx) => img === second[idx]);
};

const areSameRetryPrompt = (first: ChatMessageType, second: ChatMessageType): boolean => {
  if (first.sender !== 'user' || second.sender !== 'user') return false;

  const sameText = normalizeRetryText(first.text) === normalizeRetryText(second.text);
  const sameContext = JSON.stringify(first.ragContext || []) === JSON.stringify(second.ragContext || []);
  const sameImages = areImagesEqual(first.images_base64 || [], second.images_base64 || []);

  return sameText && sameContext && sameImages;
};

interface Artifact {
  id: number;
  content: string;
  type: 'html' | 'css' | 'js' | 'svg' | 'webpage';
  version: number;
}

interface ThreadDetails {
  id: string;
  title: string;
  workspace_id?: string;
}

interface CommonChatProps {
  threadId?: string;
  workspaceId?: string;
  initialMessage?: string;
  initialRagContext?: string;
}

function LoadingIndicator({
  isComprehensiveAnalysisActive = false,
  isKnowledgeAnalysisActive = false,
  isDeepResearchActive = false,
  toolName,
  reactState,
}: {
  isComprehensiveAnalysisActive?: boolean;
  isKnowledgeAnalysisActive?: boolean;
  isDeepResearchActive?: boolean;
  toolName?: string;
  reactState?: string;
}) {
  const [thoughtIndex, setThoughtIndex] = useState(0);

  const thoughts = useMemo(() => [
    "Descifrando intencionalidad",
    "Explorando red semántica",
    "Sintetizando vectores de conocimiento",
    "Formulando respuesta lógica",
    "Verificando consistencia cognitiva",
    "Mapeando conexiones neuronales",
    "Procesando patrones contextuales",
    "Optimizando árbol de inferencia",
    "Analizando grafo de conocimiento",
    "Recuperando memorias asociativas",
  ], []);

  useEffect(() => {
    const thoughtTimer = setInterval(() => {
      setThoughtIndex((prev) => (prev + 1) % thoughts.length);
    }, 3000);
    return () => {
      clearInterval(thoughtTimer);
    };
  }, [thoughts.length]);

  const palette = useMemo(() => {
    // Usando el color primario real de la app: hsl(200, 100%, 50%) ≈ #00aaff
    if (isDeepResearchActive)          return { c1: '#00aaff', c2: '#0077cc', label: 'Investigación Profunda' };
    if (isComprehensiveAnalysisActive) return { c1: '#00ccff', c2: '#00aaff', label: 'Análisis Comprensivo' };
    if (isKnowledgeAnalysisActive)     return { c1: '#0088dd', c2: '#005faa', label: 'Consultando Conocimiento' };
    if (toolName)                      return { c1: '#33bbff', c2: '#0099ee', label: `Ejecutando: ${toolName}` };
    return                                    { c1: '#00aaff', c2: '#0088cc', label: 'Kognito está pensando' };
  }, [isDeepResearchActive, isComprehensiveAnalysisActive, isKnowledgeAnalysisActive, toolName]);

  return (
    <div className="flex flex-col items-center py-5 w-full select-none">

      {/* --- Diffuse Plasma Orb --- */}
      <motion.div
        className="relative flex-shrink-0"
        style={{ width: 44, height: 44 }}
        animate={{ y: [0, -2.5, 0] }}
        transition={{ duration: 4, repeat: Infinity, ease: "easeInOut" }}
      >
        {/* Far outer atmospheric bleed */}
        <motion.div
          className="absolute rounded-full"
          style={{
            inset: '-60%',
            background: `radial-gradient(circle, ${palette.c1}18 0%, transparent 70%)`,
            filter: 'blur(12px)',
          }}
          animate={{ scale: [1, 1.15, 1], opacity: [0.6, 1, 0.6] }}
          transition={{ duration: 3, repeat: Infinity, ease: "easeInOut" }}
        />

        {/* Secondary color cloud — offset, slower */}
        <motion.div
          className="absolute rounded-full"
          style={{
            inset: '-40%',
            background: `radial-gradient(circle at 60% 40%, ${palette.c2}22 0%, transparent 65%)`,
            filter: 'blur(10px)',
          }}
          animate={{ scale: [1.1, 0.9, 1.1], opacity: [0.5, 0.9, 0.5] }}
          transition={{ duration: 3.8, repeat: Infinity, ease: "easeInOut", delay: 0.5 }}
        />

        {/* Core plasma body — rotating energy blob */}
        <motion.div
          className="absolute inset-0 rounded-full"
          style={{
            background: `conic-gradient(from 0deg, ${palette.c1}cc, ${palette.c2}99, ${palette.c1}55, ${palette.c2}bb, ${palette.c1}cc)`,
            filter: 'blur(8px)',
          }}
          animate={{ rotate: 360 }}
          transition={{ duration: 8, repeat: Infinity, ease: "linear" }}
        />

        {/* Inner hot core — brightest point */}
        <motion.div
          className="absolute rounded-full"
          style={{
            inset: '20%',
            background: `radial-gradient(circle, ${palette.c2}ff 0%, ${palette.c1}88 50%, transparent 100%)`,
            filter: 'blur(5px)',
          }}
          animate={{ scale: [0.85, 1.2, 0.85], opacity: [0.7, 1, 0.7] }}
          transition={{ duration: 2.2, repeat: Infinity, ease: "easeInOut" }}
        />

        {/* Chromatic fringe */}
        <motion.div
          className="absolute rounded-full"
          style={{
            inset: '-8%',
            background: `radial-gradient(circle at 42% 42%, ${palette.c1}33 0%, transparent 60%)`,
            filter: 'blur(6px)',
          }}
          animate={{ rotate: [-15, 15, -15], scale: [1, 1.08, 1] }}
          transition={{ duration: 5, repeat: Infinity, ease: "easeInOut" }}
        />
      </motion.div>

      {/* --- Text below orb, centered --- */}
      <div className="flex flex-col items-center mt-3 gap-1">

        {/* Primary label */}
        <div className="flex items-center gap-1.5">
          <AnimatePresence mode="wait">
            <motion.span
              key={palette.label}
              initial={{ opacity: 0, y: -4 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: 4 }}
              transition={{ duration: 0.25 }}
              className="text-[13px] font-medium tracking-tight"
              style={{ color: palette.c1 }}
            >
              {palette.label}
            </motion.span>
          </AnimatePresence>

          {reactState && (
            <span className="text-[8px] font-mono tracking-widest text-neutral-400 dark:text-neutral-500 uppercase px-1.5 py-0.5 rounded bg-neutral-100 dark:bg-neutral-800 border border-neutral-200/30 dark:border-neutral-700/30">
              {reactState}
            </span>
          )}
        </div>

        {/* Rotating thought subtitle */}
        <div className="h-[14px] relative overflow-hidden flex items-center">
          <AnimatePresence mode="wait">
            <motion.p
              key={thoughtIndex}
              initial={{ opacity: 0, y: 4 }}
              animate={{ opacity: 0.45, y: 0 }}
              exit={{ opacity: 0, y: -4 }}
              transition={{ duration: 0.35, ease: "easeOut" }}
              className="text-[10px] font-mono tracking-wider uppercase text-neutral-600 dark:text-neutral-400"
            >
              {thoughts[thoughtIndex]}
            </motion.p>
          </AnimatePresence>
        </div>
      </div>
    </div>
  );
}

// Divide texto en fragmentos por oraciones para TTS en streaming.
// El primer fragmento es corto (arranque rápido); el resto hasta `maxLen`.
function splitTextForTts(text: string, firstLen = 180, maxLen = 450): string[] {
  const sentences = (text.replace(/\s+/g, ' ').trim().match(/[^.!?…\n]+[.!?…]*\s*/g) || [text]).map((s) => s.trim()).filter(Boolean);
  const out: string[] = [];
  let cur = '';
  const limit = () => (out.length === 0 ? firstLen : maxLen);
  const push = () => { if (cur.trim()) out.push(cur.trim()); cur = ''; };
  for (let sent of sentences) {
    // Oraciones gigantes: cortar por comas / espacios
    while (sent.length > maxLen) {
      let cut = sent.lastIndexOf(', ', maxLen);
      if (cut < maxLen / 2) cut = sent.lastIndexOf(' ', maxLen);
      if (cut <= 0) cut = maxLen;
      push();
      out.push(sent.slice(0, cut + 1).trim());
      sent = sent.slice(cut + 1).trim();
    }
    if (cur && (cur + ' ' + sent).length > limit()) push();
    cur = cur ? cur + ' ' + sent : sent;
    if (cur.length >= limit()) push();
  }
  push();
  return out;
}


export function CommonChat({ threadId, workspaceId, initialMessage, initialRagContext }: CommonChatProps) {
  const { user } = useAuth();
  const { settings } = useUserSettings();
  const router = useRouter();
  const {
    sessions,
    setActiveThreadId,
    clearActiveThreadId,
    getThreadSession,
    updateThreadSession,
    setThreadMessages,
    hydrateThreadFromDb,
  } = useChatThreads();

  // Estado local solo para la vista de "nuevo chat" (sin threadId aún)
  const [localNewMessage, setLocalNewMessage] = useState('');
  const [localSelectedContext, setLocalSelectedContext] = useState<SelectedContextItem[]>([]);
  const [localIsResponding, setLocalIsResponding] = useState(false);

  // Estado persistente del hilo desde ChatThreadsContext (se mantiene vivo en segundo plano)
  const session = useMemo(
    () => (threadId ? sessions[threadId] || createDefaultThreadSession(threadId) : null),
    [threadId, sessions]
  );

  const messages = session ? session.messages : [];
  const newMessage = session ? session.draftMessage : localNewMessage;
  const isResponding = session ? session.isResponding : localIsResponding;
  const isThinking = session ? session.isThinking : false;
  const isKnowledgeAnalysisActive = session ? session.isKnowledgeAnalysisActive : false;
  const isWebSearchActive = session ? session.isWebSearchActive : false;
  const isComprehensiveAnalysisActive = session ? session.isComprehensiveAnalysisActive : false;
  const isDeepResearchActive = session ? session.isDeepResearchActive : false;
  const backgroundTasks = session ? session.backgroundTasks : [];
  const hasMoreMessages = session ? session.hasMoreMessages : false;
  const selectedContext = session ? session.selectedContext : localSelectedContext;
  const toolName = session ? session.toolName : undefined;
  const reactState = session ? session.reactState : undefined;
  const currentTaskId = session ? session.currentTaskId : null;
  const researchProgress = session ? session.researchProgress : 0;
  const researchStatus = session ? session.researchStatus : 'Iniciando investigación...';
  const threadTitle = session ? session.threadTitle : '';
  const researchCompletedEvent = session ? session.researchCompletedEvent : false;
  const ptyScrollNonce = session ? session.ptyScrollNonce : 0;

  // Setters compatibles con el store global por hilo
  const setMessages = useCallback(
    (updater: ChatMessageType[] | ((prev: ChatMessageType[]) => ChatMessageType[])) => {
      if (!threadId) return;
      setThreadMessages(threadId, updater);
    },
    [threadId, setThreadMessages]
  );

  const setNewMessage = useCallback(
    (updater: string | ((prev: string) => string)) => {
      if (!threadId) {
        setLocalNewMessage(updater);
        return;
      }
      updateThreadSession(threadId, (prev) => ({
        ...prev,
        draftMessage: typeof updater === 'function' ? updater(prev.draftMessage) : updater,
      }));
    },
    [threadId, updateThreadSession]
  );

  const setSelectedContext = useCallback(
    (updater: SelectedContextItem[] | ((prev: SelectedContextItem[]) => SelectedContextItem[])) => {
      if (!threadId) {
        setLocalSelectedContext(updater);
        return;
      }
      updateThreadSession(threadId, (prev) => ({
        ...prev,
        selectedContext: typeof updater === 'function' ? updater(prev.selectedContext) : updater,
      }));
    },
    [threadId, updateThreadSession]
  );

  const setResearchCompletedEvent = useCallback(
    (val: boolean) => {
      if (!threadId) return;
      updateThreadSession(threadId, (prev) => ({ ...prev, researchCompletedEvent: val }));
    },
    [threadId, updateThreadSession]
  );

  const setIsDeepResearchActive = useCallback(
    (val: boolean) => {
      if (!threadId) return;
      updateThreadSession(threadId, (prev) => ({ ...prev, isDeepResearchActive: val }));
    },
    [threadId, updateThreadSession]
  );

  // Estado puramente de UI local de la instancia montada
  const [isRecording, setIsRecording] = useState(false);
  const [isUploadingFile, setIsUploadingFile] = useState(false);
  const [isUploadingImages, setIsUploadingImages] = useState(false);
  const [uploadedImages, setUploadedImages] = useState<{ preview: string; base64: string }[]>([]);
  const [isProcessingAudio, setIsProcessingAudio] = useState(false);
  const [isVectorizingFile, setIsVectorizingFile] = useState(false);
  const [isLoading, setIsLoading] = useState<boolean>(() => {
    if (!threadId) return false;
    const existing = getThreadSession(threadId);
    return !existing?.hasLoadedFromDb && (existing?.messages.length ?? 0) === 0;
  });
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [mediaRecorder, setMediaRecorder] = useState<MediaRecorder | null>(null);
  const audioStreamRef = useRef<MediaStream | null>(null); // Para almacenar el stream del micrófono
  const currentAudioRef = useRef<HTMLAudioElement | null>(null); // Para almacenar la instancia del objeto Audio
  const ttsSessionRef = useRef(0); // Id de sesión TTS (cancela el streaming por fragmentos)
  const ttsCancelRef = useRef<(() => void) | null>(null);
  const [playingMessageIndex, setPlayingMessageIndex] = useState<number | null>(null);
  const [isAudioLoading, setIsAudioLoading] = useState(false);
  const [isAudioPaused, setIsAudioPaused] = useState(false);
  const [selectedAnalysis, setSelectedAnalysis] = useState<Analysis | null>(null);
  const [showScrollBottomButton, setShowScrollBottomButton] = useState(false);
  const [isShareDialogOpen, setIsShareDialogOpen] = useState(false);
  const [renderedMessageCount, setRenderedMessageCount] = useState(INITIAL_RENDERED_MESSAGES);
  const [activeRetryResponseMap, setActiveRetryResponseMap] = useState<Record<string, number>>({});

  // Registrar el hilo activo para controlar notificaciones de fondo y limpiar indicador de no leído
  useEffect(() => {
    if (!threadId) return;
    setActiveThreadId(threadId);
    return () => {
      clearActiveThreadId(threadId);
    };
  }, [threadId, setActiveThreadId, clearActiveThreadId]);

  const serializeSelectedContext = useCallback(
    (items: SelectedContextItem[]) => items.map((item) => ({
      type: item.type,
      id: item.id,
      name: item.name || item.title || item.file_name,
      title: item.title,
      topic: item.topic,
      file_name: item.file_name,
    })),
    []
  );

  const threadIdRef = useRef(threadId);
  useEffect(() => { threadIdRef.current = threadId; }, [threadId]);

  const newMessageRef = useRef(newMessage);
  useEffect(() => { newMessageRef.current = newMessage; }, [newMessage]);

  const isRespondingRef = useRef(isResponding);
  useEffect(() => { isRespondingRef.current = isResponding; }, [isResponding]);

  // Other refs
  const scrollAreaRef = useRef<HTMLDivElement>(null);
  const topSentinelRef = useRef<HTMLDivElement | null>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  const handleScroll = useCallback(() => {
    const container = scrollAreaRef.current;
    if (!container) return;

    const { scrollTop, scrollHeight, clientHeight } = container;
    // Un umbral de 100px para determinar si estamos en el fondo
    const isAtBottom = scrollHeight - scrollTop - clientHeight < 100;

    setShowScrollBottomButton(!isAtBottom);
  }, []);

  const scrollToBottom = useCallback((behavior: 'smooth' | 'auto' = 'auto') => {
    const container = scrollAreaRef.current;
    if (!container) return;

    if (messagesEndRef.current) {
      messagesEndRef.current.scrollIntoView({
        behavior: behavior,
        block: 'end',
      });
    } else {
      container.scrollTo({
        top: container.scrollHeight,
        behavior: behavior,
      });
    }
  }, []);

  const handleScrollToBottom = useCallback(() => {
    scrollToBottom('smooth');
    setShowScrollBottomButton(false);
  }, [scrollToBottom]);

  useEffect(() => {
    const container = scrollAreaRef.current;
    if (!container) return;

    handleScroll();
    container.addEventListener('scroll', handleScroll, { passive: true });
    window.addEventListener('resize', handleScroll);

    return () => {
      container.removeEventListener('scroll', handleScroll);
      window.removeEventListener('resize', handleScroll);
    };
  }, [handleScroll]);

  useEffect(() => {
    handleScroll();
  }, [messages.length, renderedMessageCount, handleScroll]);

  // Terminal en tiempo real: anclar la vista al fondo cuando se despliega una sesión PTY
  useEffect(() => {
    if (ptyScrollNonce > 0) {
      const timer = setTimeout(() => scrollToBottom('auto'), 50);
      return () => clearTimeout(timer);
    }
  }, [ptyScrollNonce, scrollToBottom]);

  const handleSendMessage = useCallback(
    async (e?: React.FormEvent, messageTextFromInput?: string) => {
      if (e) e.preventDefault();
      const messageToProcess = messageTextFromInput || newMessageRef.current;
      if (!messageToProcess.trim() && selectedContext.length === 0 && uploadedImages.length === 0) return;

      if (!user?.id) {
        toast.error('Error: Usuario no autenticado.');
        return;
      }

      if (isRespondingRef.current) {
        return;
      }

      const imagesToSend = uploadedImages;

      if (!threadId) {
        isRespondingRef.current = true;
        setLocalIsResponding(true);
        let newThreadId = '';
        try {
          const threadResponse = await apiClient.post('/api/threads', { workspace_id: workspaceId });
          newThreadId = threadResponse.data.id;

          const isDeepResearchCmd =
            messageToProcess.startsWith('/research ') || messageToProcess.startsWith('/investigar ');
          const isComprehensiveCmd =
            messageToProcess.startsWith('/analyze ') || messageToProcess.startsWith('/analizar ');
          const isWebSearchCmd =
            messageToProcess.startsWith('/web ') || messageToProcess.startsWith('/buscar ');

          const userMessage: ChatMessageType = {
            text: messageToProcess,
            sender: 'user',
            created_at: new Date().toISOString(),
            ragContext: selectedContext.length > 0 ? selectedContext : undefined,
            images_base64: imagesToSend.map(img => img.base64),
          };

          // Pre-sembrar la sesión en el contexto global antes de navegar para no perder
          // ningún evento de streaming mientras Next.js cambia de ruta.
          updateThreadSession(newThreadId, (prev) => ({
            ...prev,
            messages: [userMessage],
            hasLoadedFromDb: true,
            hasMoreMessages: false,
            workspaceId: workspaceId || null,
            isResponding: true,
            isThinking: imagesToSend.length === 0,
            isKnowledgeAnalysisActive: selectedContext.length > 0,
            isDeepResearchActive: isDeepResearchCmd,
            researchProgress: isDeepResearchCmd ? 5 : prev.researchProgress,
            researchStatus: isDeepResearchCmd ? 'Iniciando investigación profunda...' : prev.researchStatus,
            isComprehensiveAnalysisActive: isComprehensiveCmd,
            isWebSearchActive: isWebSearchCmd,
            selectedContext: selectedContext,
            draftMessage: '',
          }));

          if (isDeepResearchCmd) {
            try {
              localStorage.setItem('deep_research_active_' + newThreadId, 'true');
            } catch {
              // ignore
            }
          }

          const { engine: activeEngine, model: activeEngineModel } = getSelectedAgentEngine();
          const formData = new FormData();
          formData.append('thread_id', newThreadId);
          formData.append('account_id', user.id);
          formData.append('user_message', messageToProcess || '');
          if (activeEngine && activeEngine !== 'native') {
            formData.append('engine', activeEngine);
            if (activeEngineModel) {
              formData.append('engine_model', activeEngineModel);
            }
          }
          if (selectedContext.length > 0) {
            formData.append('rag_context', JSON.stringify(serializeSelectedContext(selectedContext)));
          }
          if (imagesToSend.length > 0) {
            imagesToSend.forEach(image => {
              formData.append('images_base64', image.base64);
            });
          }
          const response = await apiClient.post('/api/chat-form', formData); // CORRECTED ENDPOINT
          const responseTaskId = response.data?.taskId;
          if (responseTaskId) {
            updateThreadSession(newThreadId, (prev) => ({
              ...prev,
              currentTaskId: responseTaskId,
            }));
          }

          setLocalNewMessage('');
          setLocalSelectedContext([]);
          if (imagesToSend.length > 0) {
            imagesToSend.forEach(img => URL.revokeObjectURL(img.preview));
            setUploadedImages([]);
          }

          const newSearchParams = new URLSearchParams();
          if (selectedContext.length > 0) {
            newSearchParams.set('rag_context', JSON.stringify(serializeSelectedContext(selectedContext)));
          }

          const queryString = newSearchParams.toString();
          const suffix = queryString ? `?${queryString}` : '';
          if (workspaceId) {
            router.replace(`/workspaces/${workspaceId}/chat/${newThreadId}${suffix}`);
          } else {
            router.replace(`/chat/${newThreadId}${suffix}`);
          }
          isRespondingRef.current = false;
          setLocalIsResponding(false);
          return;
        } catch (error) {
          console.error('Error creando nuevo hilo de chat o enviando mensaje inicial:', error);
          if (newThreadId) {
            updateThreadSession(newThreadId, (prev) => ({
              ...prev,
              isResponding: false,
              isThinking: false,
            }));
          }
          isRespondingRef.current = false;
          setLocalIsResponding(false);
          toast.error('Error al crear la conversación');
          return;
        }
      }

      const targetThreadId = threadId;
      const isDeepResearchCmd =
        messageToProcess.startsWith('/research ') || messageToProcess.startsWith('/investigar ');
      const isComprehensiveCmd =
        messageToProcess.startsWith('/analyze ') || messageToProcess.startsWith('/analizar ');
      const isWebSearchCmd =
        messageToProcess.startsWith('/web ') || messageToProcess.startsWith('/buscar ');

      // Reiniciar estado de investigación cuando el usuario envía un nuevo mensaje explícito
      try {
        if (isDeepResearchCmd) {
          localStorage.setItem('deep_research_active_' + targetThreadId, 'true');
        } else {
          localStorage.removeItem('deep_research_active_' + targetThreadId);
        }
      } catch {
        // ignore
      }

      const userMessage: ChatMessageType = {
        text: messageToProcess,
        sender: 'user',
        created_at: new Date().toISOString(),
        ragContext: selectedContext.length > 0 ? selectedContext : undefined,
        images_base64: imagesToSend.map(img => img.base64),
      };

      isRespondingRef.current = true;
      updateThreadSession(targetThreadId, (prev) => ({
        ...prev,
        messages: [...prev.messages, userMessage],
        draftMessage: '',
        isResponding: true,
        isThinking: imagesToSend.length === 0,
        isKnowledgeAnalysisActive: selectedContext.length > 0,
        isDeepResearchActive: isDeepResearchCmd,
        researchProgress: isDeepResearchCmd ? 5 : 0,
        researchStatus: isDeepResearchCmd ? 'Iniciando investigación profunda...' : prev.researchStatus,
        isComprehensiveAnalysisActive: isComprehensiveCmd,
        isWebSearchActive: isWebSearchCmd,
        hasUnreadCompletion: false,
      }));

      if (imagesToSend.length > 0) {
        imagesToSend.forEach(img => URL.revokeObjectURL(img.preview));
        setUploadedImages([]);
      }
      setTimeout(() => scrollToBottom('smooth'), 50);

      try {
        const { engine: activeEngine, model: activeEngineModel } = getSelectedAgentEngine();
        const formData = new FormData();
        formData.append('thread_id', targetThreadId);
        formData.append('account_id', user.id);
        formData.append('user_message', messageToProcess || '');
        if (activeEngine && activeEngine !== 'native') {
          formData.append('engine', activeEngine);
          if (activeEngineModel) {
            formData.append('engine_model', activeEngineModel);
          }
        }
        if (selectedContext.length > 0) {
          formData.append('rag_context', JSON.stringify(serializeSelectedContext(selectedContext)));
        }
        if (imagesToSend.length > 0) {
          imagesToSend.forEach(image => {
            formData.append('images_base64', image.base64);
          });
        }
        const response = await apiClient.post('/api/chat-form', formData); // CORRECTED ENDPOINT
        const responseTaskId = response.data?.taskId; // Captura el taskId de la respuesta

        if (responseTaskId) {
          updateThreadSession(targetThreadId, (prev) => ({
            ...prev,
            currentTaskId: responseTaskId,
          }));
        }

      } catch (error: any) {
        console.error('Error sending message:', error);
        if (threadIdRef.current === targetThreadId) {
          isRespondingRef.current = false;
        }
        updateThreadSession(targetThreadId, (prev) => ({
          ...prev,
          isResponding: false,
          isThinking: false,
          messages: [
            ...prev.messages,
            { text: 'Lo siento, ocurrió un error.', sender: 'ai', created_at: new Date().toISOString() },
          ],
        }));
      }
    },
    [user, threadId, selectedContext, router, uploadedImages, serializeSelectedContext, workspaceId, scrollToBottom, updateThreadSession]
  );

  const handleImageUpload = useCallback(async (e: React.ChangeEvent<HTMLInputElement> | { target: { files: FileList | File[] | null } }) => {
    const files = e.target.files;
    if (!files || files.length === 0) return;

    // Note: No size limits for image uploads - unlimited file sizes supported
    setIsUploadingImages(true);
    toast.info(`Cargando ${files.length} imagen(es)...`);

    const imagePromises = Array.from(files).map(file => {
      return new Promise<{ preview: string; base64: string }>((resolve, reject) => {
        const reader = new FileReader();
        reader.onloadend = () => {
          const base64String = reader.result as string;
          resolve({
            preview: URL.createObjectURL(file),
            base64: base64String,
          });
        };
        reader.onerror = () => {
          reject(new Error(`Error al leer el archivo de imagen: ${file.name}`));
        };
        reader.readAsDataURL(file);
      });
    });

    try {
      const newImages = await Promise.all(imagePromises);
      setUploadedImages(prevImages => [...prevImages, ...newImages]);
      setIsUploadingImages(false);
      toast.success(`${files.length} imagen(es) lista(s) para enviar.`);
    } catch (error: any) {
      toast.error(error.message);
      setIsUploadingImages(false);
    }
  }, []);

  const handleRemoveImage = useCallback((index: number) => {
    setUploadedImages(prevImages => {
      const imageToRemove = prevImages[index];
      if (imageToRemove) {
        URL.revokeObjectURL(imageToRemove.preview);
      }
      return prevImages.filter((_, i) => i !== index);
    });
  }, []);

  const handleStartRecording = useCallback(async () => {
    try {
      console.log('DEBUG: Intentando acceder al micrófono...');
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      console.log('DEBUG: Acceso al micrófono concedido.');
      audioStreamRef.current = stream;

      const mimeTypes = [
        'audio/webm;codecs=opus',
        'audio/webm',
        'audio/ogg;codecs=opus',
        'audio/ogg',
      ];
      const supportedMimeType = mimeTypes.find(type => MediaRecorder.isTypeSupported(type));

      if (!supportedMimeType) {
        toast.error('Tu navegador no soporta los formatos de audio necesarios para la grabación.');
        stream.getTracks().forEach(track => track.stop());
        audioStreamRef.current = null;
        return;
      }

      console.log(`DEBUG: Usando el tipo de MIME soportado: ${supportedMimeType}`);
      const recorder = new MediaRecorder(stream, { mimeType: supportedMimeType });
      let localAudioChunks: Blob[] = [];
      const finalizeRecording = async () => {
        const mimeType = recorder.mimeType || supportedMimeType;
        const totalBytes = localAudioChunks.reduce((sum, chunk) => sum + chunk.size, 0);
        console.log(`DEBUG: Finalizando grabación. Chunks: ${localAudioChunks.length}, tamaño total: ${totalBytes} bytes, mime: ${mimeType}`);

        setIsRecording(false);
        setIsProcessingAudio(true);
        toast.info('Deteniendo grabación de audio y procesando...');

        if (totalBytes <= 110) {
          toast.error('La grabación quedó incompleta. Mantén presionado un poco más e intenta de nuevo.');
          setIsProcessingAudio(false);
          audioStreamRef.current?.getTracks().forEach(track => track.stop());
          audioStreamRef.current = null;
          return;
        }

        const audioBlob = new Blob(localAudioChunks, { type: mimeType });
        if (audioBlob.size === 0) {
          toast.error('El audio grabado está vacío. Intenta de nuevo.');
          setIsProcessingAudio(false);
          audioStreamRef.current?.getTracks().forEach(track => track.stop());
          audioStreamRef.current = null;
          return;
        }

        const fileExtension = mimeType.split('/')[1]?.split(';')[0] || 'webm';
        const formData = new FormData();
        formData.append('file', audioBlob, `audio.${fileExtension}`);

        try {
          const response = await apiClient.post('/api/transcribe-audio', formData, {
            headers: { 'Content-Type': 'multipart/form-data' },
          });
          const { transcription } = response.data;
          setNewMessage(prev => prev + transcription); // Usar función de actualización para evitar problemas de closure
          toast.success('Audio transcrito y listo para enviar.');
        } catch (error: any) {
          console.error('DEBUG: Error en la llamada a /transcribe-audio:', error);
          toast.error('Error al transcribir el audio.');
        } finally {
          setIsProcessingAudio(false);
          audioStreamRef.current?.getTracks().forEach(track => track.stop());
          audioStreamRef.current = null;
        }
      };

      recorder.ondataavailable = (event) => {
        if (event.data.size > 0) {
          console.log('DEBUG: ondataavailable event fired. Data size:', event.data.size, 'bytes');
          localAudioChunks.push(event.data);
        }
      };

      recorder.onstop = async () => {
        console.log('DEBUG: MediaRecorder onstop event fired.');
        await new Promise(resolve => window.setTimeout(resolve, 0));
        if (localAudioChunks.length > 0) {
          await finalizeRecording();
        } else {
          toast.error('No se grabó audio.');
          setIsProcessingAudio(false);
          audioStreamRef.current?.getTracks().forEach(track => track.stop());
          audioStreamRef.current = null;
        }
      };

      recorder.start(500);
      setMediaRecorder(recorder);
      setIsRecording(true);
      toast.info('Iniciando grabación de audio...');
    } catch (error) {
      console.error('DEBUG: Error al acceder al micrófono:', error);
      toast.error('No se pudo acceder al micrófono. Asegúrate de dar permisos.');
      setIsRecording(false);
    }
  }, [setMediaRecorder, setIsRecording, setIsProcessingAudio]); // setNewMessage removido - es estable

  const handleStopRecording = useCallback(async () => {
    if (mediaRecorder && mediaRecorder.state === 'recording') {
      console.log('DEBUG: Deteniendo MediaRecorder. Estado actual:', mediaRecorder.state);
      mediaRecorder.requestData();
      mediaRecorder.stop();
      // La lógica de procesamiento se ha movido a recorder.onstop
    }
  }, [mediaRecorder]); // Dependencias actualizadas

  const handleCopyMessage = useCallback((text: string) => {
    navigator.clipboard.writeText(text).then(() => {
      toast.success('Mensaje copiado al portapapeles');
    }).catch(() => {
      toast.error('Error al copiar el mensaje');
    });
  }, []);

  const handleRetry = useCallback(async (text: string) => {
    const targetThreadId = threadId;
    if (!targetThreadId) return;

    try {
      updateThreadSession(targetThreadId, (prev) => ({
        ...prev,
        isResponding: true,
        isThinking: true,
        hasUnreadCompletion: false,
      }));

      const { engine: activeEngine, model: activeEngineModel } = getSelectedAgentEngine();
      const formData = new FormData();
      formData.append('thread_id', targetThreadId);
      formData.append('account_id', user?.id || '');
      formData.append('user_message', text || '');
      if (activeEngine && activeEngine !== 'native') {
        formData.append('engine', activeEngine);
        if (activeEngineModel) {
          formData.append('engine_model', activeEngineModel);
        }
      }
      if (selectedContext.length > 0) {
        formData.append('rag_context', JSON.stringify(serializeSelectedContext(selectedContext)));
      }

      const response = await apiClient.post('/api/chat-form', formData);
      const responseTaskId = response.data?.taskId;
      if (responseTaskId) {
        updateThreadSession(targetThreadId, (prev) => ({
          ...prev,
          currentTaskId: responseTaskId,
        }));
      }
    } catch (error: any) {
      console.error('Error retrying message:', error);
      toast.error('Error al reenviar el mensaje');
      updateThreadSession(targetThreadId, (prev) => ({
        ...prev,
        isResponding: false,
        isThinking: false,
      }));
    }
  }, [threadId, user?.id, selectedContext, serializeSelectedContext, updateThreadSession]);

  const handleDeleteMessage = useCallback(async (message: ChatMessageType) => {
    try {
      await apiClient.delete(`/api/threads/${threadId}/messages`, {
        data: {
          sender: message.sender,
          created_at: message.created_at,
          text: message.text,
        },
      });

      setMessages((prevMessages) => {
        const targetIndex = prevMessages.findIndex(
          (m) =>
            m.sender === message.sender &&
            m.created_at === message.created_at &&
            m.text === message.text
        );

        if (targetIndex === -1) {
          return prevMessages;
        }

        const nextMessages = [...prevMessages];
        nextMessages.splice(targetIndex, 1);
        return nextMessages;
      });

      toast.success('Mensaje eliminado');
    } catch (error: any) {
      console.error('Error deleting message:', error);
      toast.error(error?.response?.data?.detail || 'No se pudo eliminar el mensaje');
    }
  }, [threadId]);

  const handlePlayAudio = useCallback(async (text: string, index: number) => {
    // Permitir cancelar/pausar incluso mientras se generan fragmentos siguientes:
    // solo se bloquea mientras se genera el PRIMER fragmento.
    if (isAudioLoading) return;

    // Mismo mensaje: pausar / reanudar
    if (playingMessageIndex === index) {
      if (currentAudioRef.current) {
        if (isAudioPaused) {
          currentAudioRef.current.play();
          setIsAudioPaused(false);
        } else {
          currentAudioRef.current.pause();
          setIsAudioPaused(true);
        }
      }
      return;
    }

    // Otro mensaje: cancelar la sesión anterior (streaming por fragmentos)
    const session = ++ttsSessionRef.current;
    if (currentAudioRef.current) {
      currentAudioRef.current.pause();
      currentAudioRef.current.currentTime = 0;
      currentAudioRef.current = null;
    }
    ttsCancelRef.current?.();
    ttsCancelRef.current = null;

    setPlayingMessageIndex(index);
    setIsAudioLoading(true);
    setIsAudioPaused(false);

    const resetState = () => {
      if (ttsSessionRef.current !== session) return;
      setPlayingMessageIndex(null);
      setIsAudioLoading(false);
      setIsAudioPaused(false);
      currentAudioRef.current = null;
    };

    try {
      const cleanText = stripMarkdown(text);

      // Payload TTS con configuración del usuario
      const basePayload: any = {};
      if (settings) {
        if (settings.tts_provider) basePayload.provider = settings.tts_provider;
        if (settings.tts_voice) basePayload.voice = settings.tts_voice;
        if (settings.tts_speed) basePayload.speed = settings.tts_speed;
        if (settings.tts_region) basePayload.region = settings.tts_region;
        if (settings.tts_api_base) basePayload.api_base = settings.tts_api_base;
        if (settings.tts_model) basePayload.model = settings.tts_model;
      }
      const provider = String(basePayload.provider || '').toLowerCase();
      const isWavProvider = provider === 'coquitts' || provider === 'coqui' || provider === 'kokoro';

      // Dividir en fragmentos por oraciones: el primero es corto para empezar rápido.
      const chunks = splitTextForTts(cleanText, 180, 450);
      if (chunks.length === 0) {
        resetState();
        return;
      }

      // Pide el audio de un fragmento y devuelve un object URL
      const fetchChunk = async (chunk: string): Promise<string> => {
        const response = await apiClient.post(
          '/api/text-to-speech',
          { ...basePayload, text: chunk },
          { responseType: 'blob' }
        );
        const blob = response.data as Blob;
        if (!blob || !blob.size) throw new Error('El servicio TTS devolvió audio vacío');
        const head = new Uint8Array(await blob.slice(0, 4).arrayBuffer());
        const headStr = String.fromCharCode(...head);
        const headerType = (response.headers?.['content-type'] as string | undefined)?.split(';')[0]?.trim();
        const sniffed = headStr === 'RIFF' ? 'audio/wav'
          : (headStr.startsWith('ID3') || (head[0] === 0xff && (head[1] & 0xe0) === 0xe0)) ? 'audio/mpeg'
          : headStr === 'OggS' ? 'audio/ogg'
          : null;
        const mime = sniffed || headerType || (isWavProvider ? 'audio/wav' : 'audio/mpeg');
        return URL.createObjectURL(new Blob([blob], { type: mime }));
      };

      // Pipeline: mientras suena el fragmento i, se genera el i+1 (prefetch)
      let nextUrl: Promise<string> | null = fetchChunk(chunks[0]);
      for (let i = 0; i < chunks.length; i++) {
        const urlPromise = nextUrl as Promise<string>;
        nextUrl = null;
        let url: string;
        try {
          url = await urlPromise;
        } catch (e) {
          if (ttsSessionRef.current !== session) return;
          throw e;
        }
        if (ttsSessionRef.current !== session) {
          URL.revokeObjectURL(url);
          return;
        }
        if (i + 1 < chunks.length) {
          nextUrl = fetchChunk(chunks[i + 1]);
          nextUrl.catch(() => {}); // evitar unhandled rejection; se maneja al esperarlo
        }

        const audio = new Audio(url);
        currentAudioRef.current = audio;
        audio.onpause = () => {
          if (!audio.ended && ttsSessionRef.current === session) setIsAudioPaused(true);
        };
        audio.onplay = () => {
          if (ttsSessionRef.current === session) setIsAudioPaused(false);
        };

        await new Promise<void>((resolve, reject) => {
          ttsCancelRef.current = resolve;
          audio.onended = () => resolve();
          audio.onerror = () => reject(new Error('Error al reproducir el audio'));
          audio.play().then(() => {
            if (i === 0 && ttsSessionRef.current === session) setIsAudioLoading(false);
          }).catch(reject);
        }).finally(() => {
          URL.revokeObjectURL(url);
        });

        if (ttsSessionRef.current !== session) return;
      }
      ttsCancelRef.current = null;
      resetState();
    } catch (error) {
      console.error('Error al obtener el audio TTS:', error);
      if (ttsSessionRef.current === session) {
        toast.error('Error al generar el audio. Verifica la configuración del servicio TTS y su disponibilidad.');
        if (currentAudioRef.current) {
          currentAudioRef.current.pause();
        }
        resetState();
      }
    }
  }, [isAudioLoading, playingMessageIndex, isAudioPaused, settings]);

  const handleRemoveContextItem = useCallback((itemToRemove: SelectedContextItem) => {
    setSelectedContext(prev => prev.filter(item => item.id !== itemToRemove.id));
    toast.info(`"${itemToRemove.name}" eliminado del contexto.`);
  }, []);

  const handleSourceClick = useCallback(async (source: Source) => {
    if (source.type === 'graph' && source.url.startsWith('analysis://')) {
      const analysisId = source.url.replace('analysis://', '');
      try {
        toast.info('Cargando detalles del insight...');
        const response = await apiClient.get(`/api/get-analysis-result/${analysisId}`);
        const analysisData = response.data;

        // Construct Analysis object from response
        const analysis: Analysis = {
          id: analysisData.id,
          file_name: analysisData.file_name,
          type: analysisData.analysis_type, // Map analysis_type to type
          title: analysisData.file_name, // Use file_name as title
          created_at: analysisData.created_at,
          status: analysisData.status,
          result_payload: analysisData.result_payload
        };

        setSelectedAnalysis(analysis);
      } catch (error) {
        console.error('Error fetching analysis details:', error);
        toast.error('No se pudieron cargar los detalles del insight.');
      }
    }
  }, []);

  const handleFileUpload = useCallback(async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files;
    if (!files || files.length === 0) return;

    setIsUploadingFile(true);
    toast.info(`Subiendo ${files.length} archivo(s)...`);

    const uploadPromises = Array.from(files).map(async (file) => {
      try {
        const formData = new FormData();
        formData.append('file', file);
        if (workspaceId) {
          formData.append('workspace_id', workspaceId);
          formData.append('topic', 'General'); // Usar un topic genérico para documentos de chat
        }
        if (threadId) {
          formData.append('thread_id', threadId);
        }

        const response = await apiClient.post('/api/documents/upload-chat-document', formData, {
          headers: {
            'Content-Type': 'multipart/form-data',
          },
        });

        const newContextItem = response.data;
        return newContextItem;
      } catch (error) {
        console.error(`Error al subir el archivo ${file.name}:`, error);
        toast.error(`Error al subir el archivo ${file.name}.`);
        return null;
      }
    });

    const results = await Promise.all(uploadPromises);
    const newContextItems = results.filter(item => item !== null) as SelectedContextItem[];

    if (newContextItems.length > 0) {
      setSelectedContext(prev => [...prev, ...newContextItems]);
      toast.success(`${newContextItems.length} archivo(s) subido(s) y añadido(s) al contexto.`);
    }

    setIsUploadingFile(false);
  }, [workspaceId, threadId]);

  // Memoizar las previsualizaciones de imágenes para evitar recrear el array en cada render
  const uploadedImagePreviews = useMemo(() => {
    return uploadedImages.map(img => img.preview);
  }, [uploadedImages]);

  // Callbacks estables para funciones inline
  const handleKeyDown = useCallback(() => { }, []);
  const handleToggleKnowledgeAnalysis = useCallback(() => { }, []);
  const handleToggleWebSearch = useCallback(() => { }, []);
  const handleToggleComprehensiveAnalysis = useCallback(() => { }, []);
  const handleToggleDeepResearch = useCallback(() => { }, []);
  const handlePaste = useCallback(() => { }, []);

  const handleStopResponding = useCallback(async () => {
    const targetThreadId = threadId;
    const taskIdToCancel = currentTaskId;
    try {
      if (taskIdToCancel) {
        await apiClient.post(`/api/tasks/${taskIdToCancel}/cancel`);
      }
    } catch (error) {
      console.error('Error cancelling task:', error);
    } finally {
      isRespondingRef.current = false;
      if (targetThreadId) {
        updateThreadSession(targetThreadId, (prev) => ({
          ...prev,
          isResponding: false,
          isThinking: false,
          toolName: undefined,
          reactState: undefined,
          currentTaskId: null,
        }));
      } else {
        setLocalIsResponding(false);
      }
    }
  }, [currentTaskId, threadId, updateThreadSession]);

  // Callback para remover imagen por índice
  const handleRemoveImageByIndex = useCallback((index: number) => {
    handleRemoveImage(index);
  }, [handleRemoveImage]);

  // Main effect for loading a thread's data (con preservación de hilos activos en segundo plano)
  useEffect(() => {
    let isCancelled = false;

    const fetchChatData = async () => {
      if (threadId && user) {
        const existing = getThreadSession(threadId);
        const alreadyHasMessages = (existing?.messages.length ?? 0) > 0;

        // Si el hilo ya está cargado en memoria y respondiendo en vivo, mostrarlo al instante
        // sin limpiar ni sobreescribir el stream en curso.
        if (existing?.hasLoadedFromDb && existing.isResponding) {
          setIsLoading(false);
          setRenderedMessageCount(
            Math.min(INITIAL_RENDERED_MESSAGES, existing.messages.length || INITIAL_RENDERED_MESSAGES)
          );
          return;
        }

        // Si ya tenemos el historial cacheado, mostrarlo al instante y sincronizar silenciosamente.
        if (existing?.hasLoadedFromDb || alreadyHasMessages) {
          setIsLoading(false);
          setRenderedMessageCount(
            Math.min(INITIAL_RENDERED_MESSAGES, (existing?.messages.length ?? 0) || INITIAL_RENDERED_MESSAGES)
          );
        } else {
          setIsLoading(true);
        }

        try {
          // Obtenemos todos los mensajes del hilo. El renderizado progresivo del cliente se encarga de la visualización fluida.
          const [messagesRes, threadRes] = await Promise.all([
            apiClient.get(`/api/threads/${threadId}/messages`),
            apiClient.get(`/api/threads/${threadId}`).catch(() => null),
          ]);

          if (isCancelled) return;

          const { messages: newMessages, total } = messagesRes.data;

          hydrateThreadFromDb(threadId, {
            messages: newMessages,
            total,
            title: threadRes?.data?.title,
            workspaceId: threadRes?.data?.workspace_id ?? workspaceId ?? null,
          });
          setRenderedMessageCount(Math.min(INITIAL_RENDERED_MESSAGES, newMessages.length || INITIAL_RENDERED_MESSAGES));
        } catch (error) {
          if (isCancelled) return;
          console.error('Error fetching chat data:', error);
          if (!alreadyHasMessages) {
            setThreadMessages(threadId, [
              { text: 'No se pudo cargar esta conversación.', sender: 'ai', created_at: new Date().toISOString() },
            ]);
          }
        } finally {
          if (!isCancelled) {
            setIsLoading(false);
          }
        }
      } else {
        setIsLoading(false);
      }
    };
    fetchChatData();

    return () => {
      isCancelled = true;
    };
  }, [threadId, user, workspaceId, getThreadSession, hydrateThreadFromDb, setThreadMessages]);

  // Effect for handling the initial message on a new thread
  useEffect(() => {
    const sendInitialMessage = async () => {
      if (initialMessage && !isLoading && messages.length === 0) {
        let parsedRagContext = [];
        if (initialRagContext) {
          try {
            parsedRagContext = JSON.parse(initialRagContext);
          } catch (e) {
            console.error("Error parsing RAG context from URL", e);
          }
        }
        setSelectedContext(parsedRagContext);
        await handleSendMessage(undefined, initialMessage);
      }
    };
    sendInitialMessage();
  }, [initialMessage, initialRagContext, isLoading, messages.length, handleSendMessage]);


  // Effect to automatically send a message when deep research completes
  useEffect(() => {
    if (researchCompletedEvent) {
      setResearchCompletedEvent(false);
      handleSendMessage(undefined, "*(Sistema)*: La investigación profunda ha concluido en segundo plano. Por favor, notifícame un breve resumen de los hallazgos principales.");
    }
  }, [researchCompletedEvent, handleSendMessage]);

  // Effect to load persistent deep research state across reloads
  useEffect(() => {
    if (threadId) {
      const isPersistent = localStorage.getItem('deep_research_active_' + threadId) === 'true';
      if (isPersistent) {
        setIsDeepResearchActive(true);
      } else {
        setIsDeepResearchActive(false);
      }
    }
  }, [threadId]);

  // ... (other effects and handlers remain the same) ...

  const { searchTerm } = useSearch();
  const filteredMessages = useMemo(() => {
    if (!searchTerm) return messages;
    const normalizedTerm = searchTerm.toLowerCase();
    return messages.filter(msg => msg.text.toLowerCase().includes(normalizedTerm));
  }, [messages, searchTerm]);

  useEffect(() => {
    if (searchTerm) return;
    setRenderedMessageCount(prev => Math.min(Math.max(prev, INITIAL_RENDERED_MESSAGES), messages.length));
  }, [messages.length, searchTerm]);

  const renderedStartIndex = useMemo(() => {
    if (searchTerm) return 0;
    return Math.max(0, filteredMessages.length - renderedMessageCount);
  }, [filteredMessages.length, renderedMessageCount, searchTerm]);

  const renderedMessages = useMemo(() => {
    if (searchTerm) return filteredMessages;
    return filteredMessages.slice(renderedStartIndex);
  }, [filteredMessages, renderedStartIndex, searchTerm]);

  const chatRenderItems = useMemo<ChatRenderItem[]>(() => {
    const items: ChatRenderItem[] = [];

    let i = 0;
    while (i < renderedMessages.length) {
      const currentMessage = renderedMessages[i];
      const absoluteIndex = renderedStartIndex + i;

      if (currentMessage.sender !== 'user') {
        items.push({
          type: 'single',
          key: `single-${absoluteIndex}-${currentMessage.created_at || 'temp'}`,
          message: currentMessage,
          index: absoluteIndex,
        });
        i += 1;
        continue;
      }

      const baseUserMessage = currentMessage;
      let cursor = i + 1;
      const firstResponseBlock: IndexedResponse[] = [];

      while (cursor < renderedMessages.length && renderedMessages[cursor].sender === 'ai') {
        firstResponseBlock.push({
          message: renderedMessages[cursor],
          index: renderedStartIndex + cursor,
        });
        cursor += 1;
      }

      const mergedResponses: IndexedResponse[] = [...firstResponseBlock];
      let hasMergedRetry = false;

      while (cursor < renderedMessages.length) {
        const candidate = renderedMessages[cursor];
        if (candidate.sender !== 'user' || !areSameRetryPrompt(baseUserMessage, candidate)) {
          break;
        }

        hasMergedRetry = true;
        cursor += 1;

        while (cursor < renderedMessages.length && renderedMessages[cursor].sender === 'ai') {
          mergedResponses.push({
            message: renderedMessages[cursor],
            index: renderedStartIndex + cursor,
          });
          cursor += 1;
        }
      }

      if (hasMergedRetry) {
        const retryKeyBase = normalizeRetryText(baseUserMessage.text).slice(0, 80) || 'retry';
        items.push({
          type: 'retry_group',
          key: `retry-${absoluteIndex}-${retryKeyBase}`,
          userMessage: baseUserMessage,
          userIndex: absoluteIndex,
          responses: mergedResponses,
        });
      } else {
        items.push({
          type: 'single',
          key: `single-${absoluteIndex}-${baseUserMessage.created_at || 'temp'}`,
          message: baseUserMessage,
          index: absoluteIndex,
        });

        mergedResponses.forEach((response) => {
          items.push({
            type: 'single',
            key: `single-${response.index}-${response.message.created_at || 'temp'}`,
            message: response.message,
            index: response.index,
          });
        });
      }

      i = cursor;
    }

    return items;
  }, [renderedMessages, renderedStartIndex]);

  useEffect(() => {
    setActiveRetryResponseMap((prev) => {
      const retryItems = chatRenderItems.filter((item): item is RetryGroupRenderItem => item.type === 'retry_group');
      const validKeys = new Set(retryItems.map((item) => item.key));
      const next: Record<string, number> = {};
      let changed = false;

      retryItems.forEach((item) => {
        const previousIndex = prev[item.key];
        const maxIndex = Math.max(0, item.responses.length - 1);
        const nextIndex = previousIndex === undefined ? maxIndex : Math.min(previousIndex, maxIndex);
        next[item.key] = nextIndex;
        if (previousIndex !== nextIndex) {
          changed = true;
        }
      });

      Object.keys(prev).forEach((key) => {
        if (!validKeys.has(key)) {
          changed = true;
        }
      });

      if (!changed && Object.keys(prev).length === Object.keys(next).length) {
        return prev;
      }

      return next;
    });
  }, [chatRenderItems]);

  const hasMoreRenderedMessages = !searchTerm && renderedStartIndex > 0;

  useEffect(() => {
    const sentinel = topSentinelRef.current;
    const container = scrollAreaRef.current;
    if (!sentinel || !container || searchTerm) return;

    const observer = new IntersectionObserver(
      (entries) => {
        const entry = entries[0];
        if (!entry?.isIntersecting) return;
        if (!hasMoreRenderedMessages) return;

        setRenderedMessageCount(prev => Math.min(prev + RENDER_BATCH_SIZE, filteredMessages.length));
      },
      { root: container, threshold: 0.1 }
    );

    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [searchTerm, hasMoreRenderedMessages, filteredMessages.length]);

  if (isLoading) {
    return (
      <div className="flex h-full items-center justify-center">
        <p>Cargando conversación...</p>
      </div>
    );
  }

  if (messages.length === 0 && !isResponding) {
    const examplePrompts = [
      {
        title: "Analizar documentos",
        subtitle: "Genera un resumen ejecutivo de tus archivos y proyectos recientes",
        prompt: "Analiza los documentos recientes y genera un resumen ejecutivo."
      },
      {
        title: "Tendencias en IA",
        subtitle: "Explora las últimas novedades en inteligencia artificial generativa",
        prompt: "¿Cuáles son las últimas tendencias en inteligencia artificial generativa?"
      },
      {
        title: "Plan de proyecto",
        subtitle: "Crea una hoja de ruta para una nueva aplicación de gestión",
        prompt: "Crea un plan de proyecto para una nueva aplicación de gestión de tareas."
      },
      {
        title: "Comparativa técnica",
        subtitle: "Evalúa ventajas y contras entre React y Vue a gran escala",
        prompt: "Compara las ventajas y desventajas de React vs. Vue para un proyecto a gran escala."
      }
    ];

    const containerVariants = {
      hidden: { opacity: 0 },
      visible: {
        opacity: 1,
        transition: {
          staggerChildren: 0.08,
          delayChildren: 0.2,
        },
      },
    };

    const itemVariants = {
      hidden: { y: 12, opacity: 0 },
      visible: {
        y: 0,
        opacity: 1,
        transition: {
          type: 'spring' as const,
          stiffness: 120,
          damping: 15,
        },
      },
    };

    return (
      <div className="relative flex flex-col h-full items-center justify-center text-center px-4 py-8 md:py-16 overflow-y-auto custom-scrollbar">
        {/* Glow radial sutil de fondo */}
        <div className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 w-[34rem] h-[34rem] bg-primary/5 blur-3xl rounded-full pointer-events-none -z-10" />

        {/* Header minimalista con logo e indicador de modelo estilo Qwen */}
        <motion.div
          initial={{ opacity: 0, y: -10 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.5, ease: [0.22, 1, 0.36, 1] }}
          className="flex items-center justify-center gap-3 mb-8"
        >
          <div className="flex items-center justify-center w-10 h-10 rounded-full border border-border/50 bg-card/80 backdrop-blur-md shadow-sm">
            <Image
              src="/logo-simple.png"
              alt="Kognito AI"
              width={24}
              height={24}
              className="object-contain"
            />
          </div>
          <span className="text-2xl md:text-3xl font-semibold tracking-tight text-foreground/90">
            kognito.ai
          </span>
        </motion.div>

        <div className="w-full max-w-2xl mx-auto space-y-6">
          {/* Input Bar Flotante Minimalista */}
          <div className="bg-card/70 backdrop-blur-2xl p-1 rounded-[2.25rem] border border-border/40 shadow-xl shadow-foreground/[0.02] dark:shadow-black/20">
            <ChatInputBar
              newMessage={newMessage}
              setNewMessage={setNewMessage}
              onSendMessage={handleSendMessage}
              onStopResponding={handleStopResponding}
              isResponding={isResponding}
              inputPlaceholder="¿Cómo puedo ayudarte hoy?"
              isKnowledgeAnalysisActive={selectedContext.length > 0}
              isWebSearchActive={isWebSearchActive}
              isComprehensiveAnalysisActive={isComprehensiveAnalysisActive}
              isDeepResearchActive={isDeepResearchActive}
              isRecording={isRecording}
              isProcessingAudio={isProcessingAudio}
              isUploadingFile={isUploadingFile}
              isVectorizingFile={isVectorizingFile}
              isUploadingImages={isUploadingImages}
              uploadedImagePreviews={uploadedImagePreviews}
              onRemoveImage={handleRemoveImageByIndex}
              onImageUpload={handleImageUpload}
              onKeyDown={handleKeyDown}
              onToggleKnowledgeAnalysis={handleToggleKnowledgeAnalysis}
              onToggleWebSearch={handleToggleWebSearch}
              onToggleComprehensiveAnalysis={handleToggleComprehensiveAnalysis}
              onToggleDeepResearch={handleToggleDeepResearch}
              onStartRecording={handleStartRecording}
              onStopRecording={handleStopRecording}
              onFileUpload={handleFileUpload}
              onRemoveContextItem={handleRemoveContextItem}
              onPaste={handlePaste}
              currentContext={selectedContext}
              isFixedPosition={false}
              workspaceId={workspaceId}
              onContextSelected={setSelectedContext}
            />
          </div>

          {/* Sección de Sugerencias minimalistas */}
          <div className="text-left px-1">
            <div className="flex items-center gap-1.5 text-[11px] font-medium tracking-wider text-muted-foreground/60 uppercase mb-3 px-1">
              <Zap className="h-3.5 w-3.5 text-primary/70" />
              <span>Sugerido</span>
            </div>

            <motion.div
              className="flex flex-col gap-2.5"
              variants={containerVariants}
              initial="hidden"
              animate="visible"
            >
              {examplePrompts.map((item, index) => (
                <motion.button
                  key={index}
                  onClick={() => setNewMessage(item.prompt)}
                  className="group relative w-full text-left p-3.5 px-4 rounded-2xl border border-border/30 bg-card/30 hover:bg-card/80 hover:border-border/60 transition-all duration-200 shadow-none hover:shadow-sm cursor-pointer flex items-center justify-between"
                  variants={itemVariants}
                  whileHover={{ x: 3 }}
                  whileTap={{ scale: 0.995 }}
                >
                  <div className="flex flex-col gap-0.5 pr-4">
                    <span className="text-sm font-semibold text-foreground/90 group-hover:text-primary transition-colors">
                      {item.title}
                    </span>
                    <span className="text-xs text-muted-foreground/75 font-normal line-clamp-1">
                      {item.subtitle}
                    </span>
                  </div>
                  <ArrowUpRight className="h-4 w-4 text-muted-foreground/40 group-hover:text-primary transition-colors flex-shrink-0 opacity-0 group-hover:opacity-100" />
                </motion.button>
              ))}
            </motion.div>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-full bg-transparent overflow-hidden">
      <div className="flex flex-col h-full w-full overflow-hidden">
        <div className="flex-1 min-h-0 relative flex flex-col">
          {/* Share Button */}
          {threadId && (
            <motion.button
              initial={{ opacity: 0, scale: 0.8 }}
              animate={{ opacity: 1, scale: 1 }}
              onClick={() => setIsShareDialogOpen(true)}
              className="absolute top-3 right-3 z-50 p-2 rounded-full bg-background/80 backdrop-blur-sm border border-border/20 text-muted-foreground/70 shadow-sm hover:text-primary hover:bg-primary/10 hover:shadow transition-all hover:scale-105 flex items-center justify-center"
              aria-label="Compartir conversación"
              title="Compartir conversación"
            >
              <Share2 className="w-4 h-4" />
            </motion.button>
          )}

          <div ref={scrollAreaRef} className="flex-1 overflow-y-auto min-h-0 custom-scrollbar pr-1">
            <div className="px-2 py-4 sm:px-6 sm:py-6 space-y-4 sm:space-y-6 w-full md:max-w-4xl lg:max-w-5xl mx-auto">
              <div>
                {(hasMoreMessages || hasMoreRenderedMessages) && (
                  <div ref={topSentinelRef} className="flex justify-center p-4">
                    {hasMoreRenderedMessages && !isLoadingMore && <p className="text-xs text-muted-foreground/60 font-medium">Mostrando mensajes recientes. Desplaza arriba para cargar más.</p>}
                    {isLoadingMore && <p className="text-xs text-muted-foreground/60 font-medium">Cargando más mensajes...</p>}
                  </div>
                )}
                {chatRenderItems.map((item) => {
                  if (item.type === 'single') {
                    return (
                      <div key={item.key} className="py-1">
                        <ChatMessage
                          index={item.index}
                          msg={item.message}
                          handleCopyMessage={handleCopyMessage}
                          handleRetry={handleRetry}
                          handleDeleteMessage={handleDeleteMessage}
                          handlePlayAudio={handlePlayAudio}
                          isAudioLoading={isAudioLoading}
                          playingMessageIndex={playingMessageIndex}
                          isAudioPaused={isAudioPaused}
                          onSourceClick={handleSourceClick as (source: Source) => void}
                        />
                      </div>
                    );
                  }

                  const totalResponses = item.responses.length;
                  const activeResponseIndex = Math.min(
                    activeRetryResponseMap[item.key] ?? Math.max(0, totalResponses - 1),
                    Math.max(0, totalResponses - 1)
                  );
                  const activeResponse = totalResponses > 0 ? item.responses[activeResponseIndex] : null;

                  return (
                    <div key={item.key} className="py-1 space-y-1">
                      <ChatMessage
                        index={item.userIndex}
                        msg={item.userMessage}
                        handleCopyMessage={handleCopyMessage}
                        handleRetry={handleRetry}
                        handleDeleteMessage={handleDeleteMessage}
                        handlePlayAudio={handlePlayAudio}
                        isAudioLoading={isAudioLoading}
                        playingMessageIndex={playingMessageIndex}
                        isAudioPaused={isAudioPaused}
                        onSourceClick={handleSourceClick as (source: Source) => void}
                      />

                      {activeResponse && (
                        <ChatMessage
                          index={activeResponse.index}
                          msg={activeResponse.message}
                          handleCopyMessage={handleCopyMessage}
                          handleRetry={handleRetry}
                          handleDeleteMessage={handleDeleteMessage}
                          handlePlayAudio={handlePlayAudio}
                          isAudioLoading={isAudioLoading}
                          playingMessageIndex={playingMessageIndex}
                          isAudioPaused={isAudioPaused}
                          onSourceClick={handleSourceClick as (source: Source) => void}
                          responsePosition={{
                            current: activeResponseIndex + 1,
                            total: totalResponses,
                          }}
                          onPrevResponse={() => {
                            setActiveRetryResponseMap((prev) => ({
                              ...prev,
                              [item.key]: Math.max(0, activeResponseIndex - 1),
                            }));
                          }}
                          onNextResponse={() => {
                            setActiveRetryResponseMap((prev) => ({
                              ...prev,
                              [item.key]: Math.min(totalResponses - 1, activeResponseIndex + 1),
                            }));
                          }}
                        />
                      )}
                    </div>
                  );
                })}
                {(isResponding || toolName || isDeepResearchActive) && (
                  <div className="-mt-4">
                    {isDeepResearchActive && !messages[messages.length - 1]?.content_parts?.some(p => (p.tool_name === 'anthropological_deep_research' || p.tool_name === 'deep_research') && p.status === 'start') ? (
                      <DeepResearchVisualizer
                        progress={researchProgress}
                        statusText={researchStatus}
                        title={toolName === 'anthropological_deep_research' ? 'Investigación Antropológica' : 'Deep Research'}
                        subtitle={toolName === 'anthropological_deep_research' ? 'ANÁLISIS CUALITATIVO Y MARCO TEÓRICO' : 'PROCESANDO CONOCIMIENTO GLOBAL'}
                        isAnthropological={toolName === 'anthropological_deep_research'}
                      />
                    ) : (
                      <LoadingIndicator
                        isComprehensiveAnalysisActive={isComprehensiveAnalysisActive}
                        isKnowledgeAnalysisActive={isKnowledgeAnalysisActive}
                        isDeepResearchActive={isDeepResearchActive}
                        toolName={toolName}
                        reactState={reactState}
                      />
                    )}
                  </div>
                )}
                {backgroundTasks.map((task) => (
                  <div key={task.taskId}>
                    <BackgroundTaskIndicator task={task} />
                  </div>
                ))}
                <div ref={messagesEndRef} className="h-4 w-full" />
              </div>
            </div>
          </div>
          
          {/* Floating Scroll to Bottom Button */}
          <div className="pointer-events-none absolute inset-x-0 bottom-4 z-40 flex justify-end px-4 sm:px-6 md:px-8 max-w-4xl lg:max-w-5xl mx-auto w-full">
            <AnimatePresence>
              {showScrollBottomButton && (
                <motion.button
                  key="scroll-bottom-floating-btn"
                  initial={{ opacity: 0, y: 20, scale: 0.8 }}
                  animate={{
                    opacity: 1,
                    scale: 1,
                    y: [0, -6, 0],
                  }}
                  exit={{
                    opacity: 0,
                    y: 16,
                    scale: 0.75,
                    transition: { duration: 0.2, ease: 'easeOut' },
                  }}
                  transition={{
                    opacity: { duration: 0.25 },
                    scale: { duration: 0.25 },
                    y: {
                      repeat: Infinity,
                      repeatType: 'reverse',
                      duration: 1.8,
                      ease: 'easeInOut',
                    },
                  }}
                  whileHover={{ scale: 1.12, transition: { duration: 0.15 } }}
                  whileTap={{ scale: 0.92 }}
                  onClick={handleScrollToBottom}
                  className="pointer-events-auto relative p-3 rounded-full bg-primary text-primary-foreground shadow-xl border border-primary/20 hover:bg-primary/90 hover:shadow-2xl hover:shadow-primary/30 transition-all flex items-center justify-center group focus:outline-none focus:ring-2 focus:ring-primary focus:ring-offset-2 dark:focus:ring-offset-background"
                  aria-label="Ir al final del chat"
                  title="Ir al final del chat"
                >
                  <div className="relative flex items-center justify-center">
                    <ArrowDown className="w-5 h-5 stroke-[2.5px] transition-transform duration-200 group-hover:translate-y-0.5" />
                    {isResponding && (
                      <span className="absolute -top-1 -right-1 flex h-3 w-3">
                        <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-primary/40 opacity-75"></span>
                        <span className="relative inline-flex rounded-full h-3 w-3 bg-primary"></span>
                      </span>
                    )}
                  </div>
                </motion.button>
              )}
            </AnimatePresence>
          </div>
        </div>
        <div className="w-full md:max-w-6xl mx-auto px-1 pb-2 sm:px-4 sm:pb-6">
          <div className="relative">
            <ChatInputBar
              newMessage={newMessage}
              isResponding={isResponding}
              isRecording={isRecording}
              isProcessingAudio={isProcessingAudio}
              currentContext={selectedContext}
              isUploadingFile={isUploadingFile}
              isUploadingImages={isUploadingImages}
              uploadedImagePreviews={uploadedImagePreviews}
              isKnowledgeAnalysisActive={selectedContext.length > 0}
              isWebSearchActive={isWebSearchActive}
              isComprehensiveAnalysisActive={isComprehensiveAnalysisActive}
              isDeepResearchActive={isDeepResearchActive}
              setNewMessage={setNewMessage}
              onSendMessage={handleSendMessage}
              onStopResponding={handleStopResponding}
              onKeyDown={handleKeyDown}
              onToggleKnowledgeAnalysis={handleToggleKnowledgeAnalysis}
              onToggleWebSearch={handleToggleWebSearch}
              onToggleComprehensiveAnalysis={handleToggleComprehensiveAnalysis}
              onToggleDeepResearch={handleToggleDeepResearch}
              onStartRecording={handleStartRecording}
              onStopRecording={handleStopRecording}
              onFileUpload={handleFileUpload}
              onImageUpload={handleImageUpload}
              onRemoveImage={handleRemoveImageByIndex}
              onRemoveContextItem={handleRemoveContextItem}
              onPaste={handlePaste}
              isFixedPosition={false}
              workspaceId={workspaceId}
              onContextSelected={setSelectedContext}
            />
          </div>
        </div>
      </div>
      {/* Share Dialog */}
      {threadId && (
        <ShareChatDialog
          isOpen={isShareDialogOpen}
          onOpenChange={setIsShareDialogOpen}
          threadId={threadId}
          threadTitle={threadTitle || 'Conversación'}
        />
      )}
      {/* Analysis Detail Dialog */}
      {selectedAnalysis && (
        <AnalysisDetailDialog
          analysis={selectedAnalysis}
          isOpen={!!selectedAnalysis}
          onOpenChange={(open) => !open && setSelectedAnalysis(null)}
        />
      )}
    </div>
  );
}
