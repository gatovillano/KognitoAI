'use client';

import React, { createContext, useContext, useState, useRef, useEffect, useCallback, useMemo } from 'react';
import { useRouter } from 'next/navigation';
import { toast } from 'sonner';
import { useWebSocketContext } from '@/contexts/WebSocketContext';
import { useUserSettings } from '@/contexts/UserSettingsContext';
import { WebSocketMessage } from '@/hooks/useWebSocket';
import { SelectedContextItem } from '@/types/context';

export interface Source {
  id: number | string;
  title: string;
  url: string;
  snippet: string;
  type: 'web' | 'document' | 'memory' | 'code' | 'database' | 'graph' | 'note' | 'github' | 'academic';
  metadata?: Record<string, any>;
}

export interface ToolStatusMessage {
  thread_id: string;
  tool_name: string;
  status: 'start' | 'end' | 'error';
  timestamp: string;
  error?: string;
  task_id?: string;
  message?: string;
  result?: string;
  sources?: Source[];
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

export interface ChatMessageType {
  text: string;
  sender: 'user' | 'ai';
  created_at: string;
  model_name?: string;
  images_base64?: string[];
  document_url?: string;
  ragContext?: SelectedContextItem[];
  sources?: Source[];
  chunks?: string[];
  reasoning?: string;
  reasoning_chunks?: string[];
  content_parts?: MessageContentPart[];
  tool_code?: string;
  taskId?: string;
  pty_session?: { session_id: string; command?: string };
}

export interface ThreadSessionState {
  threadId: string;
  messages: ChatMessageType[];
  hasLoadedFromDb: boolean;
  hasMoreMessages: boolean;
  threadTitle: string;
  workspaceId?: string | null;
  isResponding: boolean;
  isThinking: boolean;
  currentTaskId: string | null;
  toolName?: string;
  reactState?: string;
  backgroundTasks: { taskId: string; type: string }[];
  isDeepResearchActive: boolean;
  researchProgress: number;
  researchStatus: string;
  isKnowledgeAnalysisActive: boolean;
  isComprehensiveAnalysisActive: boolean;
  isWebSearchActive: boolean;
  researchCompletedEvent: boolean;
  hasUnreadCompletion: boolean;
  draftMessage: string;
  selectedContext: SelectedContextItem[];
  lastUpdatedAt: number;
  ptyScrollNonce: number;
}

const MAX_CACHED_INACTIVE_SESSIONS = 25;

export const createDefaultThreadSession = (threadId: string): ThreadSessionState => ({
  threadId,
  messages: [],
  hasLoadedFromDb: false,
  hasMoreMessages: true,
  threadTitle: '',
  workspaceId: null,
  isResponding: false,
  isThinking: false,
  currentTaskId: null,
  toolName: undefined,
  reactState: undefined,
  backgroundTasks: [],
  isDeepResearchActive: false,
  researchProgress: 0,
  researchStatus: 'Iniciando investigación...',
  isKnowledgeAnalysisActive: false,
  isComprehensiveAnalysisActive: false,
  isWebSearchActive: false,
  researchCompletedEvent: false,
  hasUnreadCompletion: false,
  draftMessage: '',
  selectedContext: [],
  lastUpdatedAt: Date.now(),
  ptyScrollNonce: 0,
});

const hasPendingToolCall = (parts: MessageContentPart[], toolName?: string, content?: string): boolean => {
  if (!toolName) return false;
  return parts.some(
    (part) =>
      part.type === 'tool_call' &&
      part.status === 'start' &&
      part.tool_name === toolName &&
      (content === undefined || part.content === content)
  );
};

const findLatestToolCallIndex = (parts: MessageContentPart[], toolName?: string): number => {
  for (let index = parts.length - 1; index >= 0; index--) {
    const part = parts[index];
    if (
      part.type === 'tool_call' &&
      part.status === 'start' &&
      (!toolName || part.tool_name === toolName)
    ) {
      return index;
    }
  }
  return parts.map((part) => part.type).lastIndexOf('tool_call');
};

const pruneInactiveSessions = (
  sessions: Record<string, ThreadSessionState>,
  activeThreadId: string | null
): Record<string, ThreadSessionState> => {
  const keys = Object.keys(sessions);
  if (keys.length <= MAX_CACHED_INACTIVE_SESSIONS) return sessions;

  const evictable = keys
    .filter((id) => {
      if (id === activeThreadId) return false;
      const s = sessions[id];
      return (
        !s.isResponding &&
        !s.isDeepResearchActive &&
        s.backgroundTasks.length === 0 &&
        !s.hasUnreadCompletion &&
        !s.draftMessage.trim()
      );
    })
    .sort((a, b) => sessions[a].lastUpdatedAt - sessions[b].lastUpdatedAt);

  const excess = keys.length - MAX_CACHED_INACTIVE_SESSIONS;
  if (excess <= 0 || evictable.length === 0) return sessions;

  const next = { ...sessions };
  for (let i = 0; i < Math.min(excess, evictable.length); i++) {
    delete next[evictable[i]];
  }
  return next;
};

interface HydratePayload {
  messages: ChatMessageType[];
  total: number;
  title?: string;
  workspaceId?: string | null;
}

interface ChatThreadsContextType {
  sessions: Record<string, ThreadSessionState>;
  activeThreadId: string | null;
  setActiveThreadId: (threadId: string | null) => void;
  clearActiveThreadId: (expectedThreadId: string) => void;
  getThreadSession: (threadId: string) => ThreadSessionState | undefined;
  updateThreadSession: (
    threadId: string,
    updater: (prev: ThreadSessionState) => ThreadSessionState
  ) => void;
  setThreadMessages: (
    threadId: string,
    updater: ChatMessageType[] | ((prev: ChatMessageType[]) => ChatMessageType[])
  ) => void;
  hydrateThreadFromDb: (threadId: string, payload: HydratePayload) => void;
  clearThreadUnread: (threadId: string) => void;
  deleteThreadSession: (threadId: string) => void;
}

const ChatThreadsContext = createContext<ChatThreadsContextType | undefined>(undefined);

export function ChatThreadsProvider({ children }: { children: React.ReactNode }) {
  const [sessions, setSessions] = useState<Record<string, ThreadSessionState>>({});
  const [activeThreadId, setActiveThreadIdState] = useState<string | null>(null);

  const sessionsRef = useRef<Record<string, ThreadSessionState>>(sessions);
  sessionsRef.current = sessions;

  const activeThreadIdRef = useRef<string | null>(activeThreadId);
  activeThreadIdRef.current = activeThreadId;

  const { registerMessageHandler } = useWebSocketContext();
  const { settings } = useUserSettings();
  const settingsRef = useRef(settings);
  settingsRef.current = settings;

  const router = useRouter();
  const routerRef = useRef(router);
  routerRef.current = router;

  const setActiveThreadId = useCallback((threadId: string | null) => {
    activeThreadIdRef.current = threadId;
    setActiveThreadIdState(threadId);
    if (threadId) {
      setSessions((prev) => {
        const existing = prev[threadId];
        if (!existing || !existing.hasUnreadCompletion) return prev;
        return {
          ...prev,
          [threadId]: {
            ...existing,
            hasUnreadCompletion: false,
            lastUpdatedAt: Date.now(),
          },
        };
      });
    }
  }, []);

  const clearActiveThreadId = useCallback((expectedThreadId: string) => {
    if (activeThreadIdRef.current === expectedThreadId) {
      activeThreadIdRef.current = null;
      setActiveThreadIdState(null);
    }
  }, []);

  const getThreadSession = useCallback((threadId: string): ThreadSessionState | undefined => {
    return sessionsRef.current[threadId];
  }, []);

  const updateThreadSession = useCallback(
    (threadId: string, updater: (prev: ThreadSessionState) => ThreadSessionState) => {
      if (!threadId) return;
      setSessions((prev) => {
        const current = prev[threadId] || createDefaultThreadSession(threadId);
        const updated = updater(current);
        if (updated === current && prev[threadId]) return prev;
        const next = {
          ...prev,
          [threadId]: {
            ...updated,
            threadId,
            lastUpdatedAt: Date.now(),
          },
        };
        return pruneInactiveSessions(next, activeThreadIdRef.current);
      });
    },
    []
  );

  const setThreadMessages = useCallback(
    (
      threadId: string,
      updater: ChatMessageType[] | ((prev: ChatMessageType[]) => ChatMessageType[])
    ) => {
      if (!threadId) return;
      updateThreadSession(threadId, (prev) => {
        const nextMessages =
          typeof updater === 'function' ? updater(prev.messages) : updater;
        return {
          ...prev,
          messages: nextMessages,
        };
      });
    },
    [updateThreadSession]
  );

  const hydrateThreadFromDb = useCallback(
    (threadId: string, payload: HydratePayload) => {
      if (!threadId) return;
      updateThreadSession(threadId, (prev) => {
        const nextTitle = payload.title !== undefined ? payload.title : prev.threadTitle;
        const nextWorkspaceId =
          payload.workspaceId !== undefined ? payload.workspaceId : prev.workspaceId;

        // Si el hilo ya cargó y está respondiendo en vivo, NO sobreescribir
        // los mensajes en streaming con una instantánea vieja de la DB.
        if (prev.isResponding && prev.hasLoadedFromDb) {
          return {
            ...prev,
            threadTitle: nextTitle,
            workspaceId: nextWorkspaceId,
            hasMoreMessages: payload.total > Math.max(payload.messages.length, prev.messages.length),
          };
        }

        // Si llegaron chunks/eventos en streaming ANTES de que terminara la carga inicial desde DB,
        // preservar cualquier mensaje en curso (con taskId activo) al final del historial DB.
        if (prev.isResponding && !prev.hasLoadedFromDb) {
          const inFlightMessages = prev.messages.filter(
            (m) => m.taskId && (!prev.currentTaskId || m.taskId === prev.currentTaskId)
          );
          const merged = [...payload.messages, ...inFlightMessages];
          return {
            ...prev,
            messages: merged,
            hasLoadedFromDb: true,
            hasMoreMessages: payload.total > payload.messages.length,
            threadTitle: nextTitle,
            workspaceId: nextWorkspaceId,
          };
        }

        return {
          ...prev,
          messages: payload.messages,
          hasLoadedFromDb: true,
          hasMoreMessages: payload.total > payload.messages.length,
          threadTitle: nextTitle,
          workspaceId: nextWorkspaceId,
        };
      });
    },
    [updateThreadSession]
  );

  const clearThreadUnread = useCallback((threadId: string) => {
    if (!threadId) return;
    setSessions((prev) => {
      const existing = prev[threadId];
      if (!existing || !existing.hasUnreadCompletion) return prev;
      return {
        ...prev,
        [threadId]: {
          ...existing,
          hasUnreadCompletion: false,
        },
      };
    });
  }, []);

  const deleteThreadSession = useCallback((threadId: string) => {
    if (!threadId) return;
    setSessions((prev) => {
      if (!prev[threadId]) return prev;
      const next = { ...prev };
      delete next[threadId];
      return next;
    });
  }, []);

  // Listener global único de WebSocket: procesa TODOS los hilos incluso en segundo plano
  useEffect(() => {
    const handleMessage = (message: WebSocketMessage) => {
      if (!message) return;

      const { type, taskId, ...data } = message;

      if (type === 'thread_title_updated') {
        const updatedThreadId = data.thread_id as string | undefined;
        const newTitle = data.new_title as string | undefined;
        if (updatedThreadId && newTitle) {
          setSessions((prev) => {
            if (!prev[updatedThreadId]) return prev;
            return {
              ...prev,
              [updatedThreadId]: {
                ...prev[updatedThreadId],
                threadTitle: newTitle,
              },
            };
          });
        }
        return;
      }

      const chatEventTypes = new Set([
        'stream_start',
        'reasoning_chunk',
        'stream_chunk',
        'stream_end',
        'tool_start',
        'tool_end',
        'tool_error',
        'progress',
        'tool_code',
        'error',
      ]);

      if (!chatEventTypes.has(type)) return;

      // Resolver el thread_id destino (desde el payload o por correlación de taskId)
      let targetThreadId: string | undefined =
        (data.thread_id as string | undefined) || ((message as any).thread_id as string | undefined);

      if (!targetThreadId && taskId) {
        const matched = Object.values(sessionsRef.current).find(
          (s) => s.currentTaskId === taskId
        );
        if (matched) {
          targetThreadId = matched.threadId;
        }
      }

      if (!targetThreadId) return;

      const existingSession = sessionsRef.current[targetThreadId];
      const isActiveThread = activeThreadIdRef.current === targetThreadId;

      const isPtyToolEvent =
        (type === 'tool_start' || type === 'tool_end' || type === 'tool_error') &&
        ((data as any).tool_name === 'terminal_executor' ||
          !!(data as any).pty_session ||
          !!(data as any).session_task_id);

      // Filtrar por taskId para ignorar mensajes de tareas canceladas o anteriores
      if (
        taskId &&
        existingSession?.currentTaskId &&
        taskId !== existingSession.currentTaskId &&
        !isPtyToolEvent
      ) {
        return;
      }

      // Efectos secundarios (toasts y localStorage) fuera del updater de estado
      const threadLabel = existingSession?.threadTitle || 'otra conversación';
      const navigateToThread = () => {
        if (existingSession?.workspaceId) {
          routerRef.current.push(
            `/workspaces/${existingSession.workspaceId}/chat/${targetThreadId}`
          );
        } else {
          routerRef.current.push(`/chat/${targetThreadId}`);
        }
      };

      switch (type) {
        case 'stream_end': {
          if (!isActiveThread) {
            toast.success(`Respuesta lista en "${threadLabel}"`, {
              duration: 5000,
              action: {
                label: 'Abrir',
                onClick: navigateToThread,
              },
            });
          }
          break;
        }
        case 'tool_start': {
          const toolStartMessage = data as ToolStatusMessage;
          const isDeepResearch = toolStartMessage.tool_name === 'deep_research';
          const isAnthroResearch = toolStartMessage.tool_name === 'anthropological_deep_research';
          if (isDeepResearch || isAnthroResearch) {
            try {
              localStorage.setItem('deep_research_active_' + targetThreadId, 'true');
            } catch {
              // ignore storage quota errors
            }
          }
          if (toolStartMessage.task_id && isActiveThread) {
            toast.info(`Iniciando ${toolStartMessage.tool_name || 'una herramienta'}...`, {
              description: toolStartMessage.message || 'La tarea ha comenzado en segundo plano.',
              duration: 3000,
            });
          }
          break;
        }
        case 'tool_end':
        case 'tool_error': {
          const toolEndMessage = data as ToolStatusMessage;
          const isBackgroundCompletion = (data as any).background_completion === true;
          const isDeepResearch = toolEndMessage.tool_name === 'deep_research';
          const isAnthroResearch = toolEndMessage.tool_name === 'anthropological_deep_research';

          if (!(isDeepResearch && !isBackgroundCompletion)) {
            if (isDeepResearch || isAnthroResearch) {
              try {
                localStorage.removeItem('deep_research_active_' + targetThreadId);
              } catch {
                // ignore
              }
              const toolLabel = isAnthroResearch
                ? 'Investigación antropológica'
                : 'Investigación profunda';
              if (type === 'tool_end') {
                toast.success(`${toolLabel} completada de forma exitosa.`, {
                  duration: 5000,
                  ...(isActiveThread
                    ? {}
                    : { action: { label: 'Abrir', onClick: navigateToThread } }),
                });
              } else {
                toast.error(`${toolLabel} falló o fue cancelada.`);
              }
            } else if (isActiveThread) {
              toast[type === 'tool_end' ? 'success' : 'error'](
                `Herramienta ${toolEndMessage.tool_name || 'una herramienta'} ${
                  type === 'tool_end' ? 'completada' : 'falló'
                }.`
              );
            }
          }
          break;
        }
        case 'error': {
          const errMsg =
            (data as any).message ||
            (data as any).detail ||
            (data as any).error ||
            'Error al procesar la solicitud.';
          if (isActiveThread) {
            toast.error(`Error: ${errMsg}`, { duration: 6000 });
          } else {
            toast.error(`Error en "${threadLabel}": ${errMsg}`, {
              duration: 6000,
              action: {
                label: 'Abrir',
                onClick: navigateToThread,
              },
            });
          }
          break;
        }
      }

      const defaultModelName =
        (data as any).model_name ||
        settingsRef.current?.llm_model ||
        settingsRef.current?.effective_llm_model ||
        undefined;

      // Actualizar estado del hilo en el store
      setSessions((prevSessions) => {
        const current = prevSessions[targetThreadId!] || createDefaultThreadSession(targetThreadId!);

        // Re-chequear taskId con el estado más reciente dentro del updater
        if (
          taskId &&
          current.currentTaskId &&
          taskId !== current.currentTaskId &&
          !isPtyToolEvent
        ) {
          return prevSessions;
        }

        let nextSession: ThreadSessionState = { ...current, lastUpdatedAt: Date.now() };
        let updatedMessages = [...current.messages];

        let messageIndex = -1;
        if (taskId) {
          messageIndex = updatedMessages.findIndex((msg) => msg.taskId === taskId);
        }

        switch (type) {
          case 'stream_start': {
            nextSession.isResponding = true;
            nextSession.isThinking = true;
            if (taskId && !nextSession.currentTaskId) {
              nextSession.currentTaskId = taskId;
            }
            if (taskId && messageIndex === -1) {
              // Reusar un placeholder AI en streaming sin taskId (evita burbujas duplicadas)
              const lastIdx = updatedMessages.length - 1;
              const last = updatedMessages[lastIdx];
              if (last && last.sender === 'ai' && last.chunks !== undefined && !last.taskId) {
                updatedMessages[lastIdx] = { ...last, taskId };
              } else {
                updatedMessages.push({
                  text: '',
                  sender: 'ai',
                  created_at: new Date().toISOString(),
                  model_name: defaultModelName,
                  sources: [],
                  chunks: [],
                  reasoning_chunks: [],
                  content_parts: [],
                  taskId: taskId,
                });
              }
            }
            break;
          }

          case 'reasoning_chunk': {
            nextSession.isResponding = true;
            nextSession.isThinking = false;
            if (taskId && !nextSession.currentTaskId) {
              nextSession.currentTaskId = taskId;
            }

            let chunkMessageIndex = updatedMessages.findIndex((msg) => msg.taskId === taskId);
            if (chunkMessageIndex === -1 && taskId) {
              updatedMessages.push({
                text: '',
                sender: 'ai',
                created_at: new Date().toISOString(),
                model_name: defaultModelName,
                sources: [],
                chunks: [],
                reasoning_chunks: [],
                content_parts: [],
                taskId: taskId,
              });
              chunkMessageIndex = updatedMessages.length - 1;
            }

            if (
              taskId &&
              (data.chunk !== undefined || (data as any).full_reasoning !== undefined) &&
              chunkMessageIndex !== -1
            ) {
              const existingMessage = updatedMessages[chunkMessageIndex];
              let newReasoning = existingMessage.reasoning || '';
              const chunk = data.chunk !== undefined ? data.chunk : '';

              if ((data as any).full_reasoning !== undefined) {
                newReasoning = (data as any).full_reasoning;
              } else {
                newReasoning += chunk;
              }

              const newParts = [...(existingMessage.content_parts || [])];
              if (newParts.length > 0 && newParts[newParts.length - 1].type === 'reasoning') {
                newParts[newParts.length - 1] = {
                  ...newParts[newParts.length - 1],
                  content: newReasoning,
                };
              } else {
                newParts.push({ type: 'reasoning', content: newReasoning });
              }

              updatedMessages[chunkMessageIndex] = {
                ...existingMessage,
                model_name: (data as any).model_name || existingMessage.model_name,
                reasoning: newReasoning,
                content_parts: newParts,
              };
            }
            break;
          }

          case 'stream_chunk': {
            nextSession.isResponding = true;
            nextSession.isThinking = false;
            if (taskId && !nextSession.currentTaskId) {
              nextSession.currentTaskId = taskId;
            }

            let chunkMessageIndex = updatedMessages.findIndex((msg) => msg.taskId === taskId);
            if (chunkMessageIndex === -1 && taskId) {
              updatedMessages.push({
                text: '',
                sender: 'ai',
                created_at: new Date().toISOString(),
                model_name: defaultModelName,
                sources: [],
                chunks: [],
                content_parts: [],
                taskId: taskId,
              });
              chunkMessageIndex = updatedMessages.length - 1;
            }

            if (
              taskId &&
              (data.chunk !== undefined ||
                data.content !== undefined ||
                (data as any).full_text !== undefined) &&
              chunkMessageIndex !== -1
            ) {
              const existingMessage = updatedMessages[chunkMessageIndex];
              let newText = existingMessage.text;
              const textChunk =
                data.chunk !== undefined
                  ? data.chunk
                  : data.content !== undefined
                  ? data.content
                  : '';

              if ((data as any).full_text !== undefined) {
                newText = (data as any).full_text;
              } else {
                newText += textChunk;
              }

              const newParts = [...(existingMessage.content_parts || [])];
              if (newParts.length > 0 && newParts[newParts.length - 1].type === 'text') {
                newParts[newParts.length - 1] = {
                  ...newParts[newParts.length - 1],
                  content: newText,
                };
              } else {
                newParts.push({ type: 'text', content: newText });
              }

              updatedMessages[chunkMessageIndex] = {
                ...existingMessage,
                model_name: (data as any).model_name || existingMessage.model_name,
                text: newText,
                chunks: existingMessage.chunks || [],
                content_parts: newParts,
              };
            }
            break;
          }

          case 'stream_end': {
            nextSession.isResponding = false;
            nextSession.isThinking = false;
            nextSession.toolName = undefined;
            nextSession.reactState = undefined;
            nextSession.isKnowledgeAnalysisActive = false;
            nextSession.isComprehensiveAnalysisActive = false;
            nextSession.isWebSearchActive = false;
            if (taskId && taskId === nextSession.currentTaskId) {
              nextSession.currentTaskId = null;
            }
            if (activeThreadIdRef.current !== targetThreadId) {
              nextSession.hasUnreadCompletion = true;
            }

            if (taskId && messageIndex !== -1) {
              const finalMessage = updatedMessages[messageIndex];
              updatedMessages[messageIndex] = {
                ...finalMessage,
                text: (data as any).text || finalMessage.text,
                model_name: (data as any).model_name || finalMessage.model_name,
                chunks: undefined,
                taskId: undefined,
                sources: (data as any).sources || finalMessage.sources || [],
                reasoning: (data as any).reasoning || finalMessage.reasoning,
              };
            }
            break;
          }

          case 'tool_start': {
            const toolStartMessage = data as ToolStatusMessage;
            const isDeepResearch = toolStartMessage.tool_name === 'deep_research';
            const isAnthroResearch =
              toolStartMessage.tool_name === 'anthropological_deep_research';

            if (isDeepResearch || isAnthroResearch) {
              nextSession.isDeepResearchActive = true;
              nextSession.researchProgress =
                nextSession.researchProgress > 0 ? nextSession.researchProgress : 5;
              nextSession.researchStatus =
                toolStartMessage.message ||
                (isAnthroResearch
                  ? 'Iniciando investigación antropológica profunda...'
                  : 'Iniciando investigación profunda...');
            }
            nextSession.toolName = toolStartMessage.tool_name;
            nextSession.reactState = 'ejecutando';
            nextSession.isThinking = true;

            if (toolStartMessage.task_id) {
              const bgId = toolStartMessage.task_id;
              if (!nextSession.backgroundTasks.some((t) => t.taskId === bgId)) {
                nextSession.backgroundTasks = [
                  ...nextSession.backgroundTasks,
                  { taskId: bgId, type: toolStartMessage.tool_name },
                ];
              }
            }

            const incomingPty = (toolStartMessage as any).pty_session;
            if (incomingPty) {
              nextSession.ptyScrollNonce = (nextSession.ptyScrollNonce || 0) + 1;
            }

            if (!isDeepResearch) {
              const toolContent =
                toolStartMessage.message || `Usando ${toolStartMessage.tool_name}...`;

              let chunkMessageIndex = taskId
                ? updatedMessages.findIndex((msg) => msg.taskId === taskId)
                : -1;
              if (chunkMessageIndex === -1 && incomingPty) {
                if (nextSession.currentTaskId) {
                  chunkMessageIndex = updatedMessages.findIndex(
                    (msg) => msg.taskId === nextSession.currentTaskId
                  );
                }
                if (chunkMessageIndex === -1) {
                  for (let i = updatedMessages.length - 1; i >= 0; i--) {
                    if (updatedMessages[i].sender === 'ai') {
                      chunkMessageIndex = i;
                      break;
                    }
                  }
                }
                if (chunkMessageIndex === -1) {
                  updatedMessages.push({
                    text: '',
                    sender: 'ai',
                    created_at: new Date().toISOString(),
                    model_name: defaultModelName,
                    sources: [],
                    chunks: [],
                    reasoning_chunks: [],
                    content_parts: [],
                    taskId: (taskId as string) || nextSession.currentTaskId || undefined,
                  });
                  chunkMessageIndex = updatedMessages.length - 1;
                }
              }

              if (chunkMessageIndex !== -1) {
                const existingMessage = updatedMessages[chunkMessageIndex];
                const newParts = [...(existingMessage.content_parts || [])];
                const incomingSessionId = incomingPty?.session_id;
                const existingPartIndex = incomingSessionId
                  ? newParts.findIndex(
                      (p: any) =>
                        p?.type === 'tool_call' &&
                        p?.pty_session?.session_id === incomingSessionId
                    )
                  : -1;
                const isResearchTool = isDeepResearch || isAnthroResearch;
                const initialStatusMsg =
                  toolStartMessage.message ||
                  (isAnthroResearch
                    ? 'Iniciando investigación antropológica profunda...'
                    : 'Iniciando investigación profunda...');

                if (existingPartIndex === -1) {
                  newParts.push({
                    type: 'tool_call',
                    content: toolContent,
                    tool_name: toolStartMessage.tool_name,
                    status: 'start',
                    progress: isResearchTool ? 5 : undefined,
                    status_message: isResearchTool ? initialStatusMsg : undefined,
                    pty_session: incomingPty,
                  });
                  updatedMessages[chunkMessageIndex] = {
                    ...existingMessage,
                    content_parts: newParts,
                  };
                } else if (incomingPty) {
                  newParts[existingPartIndex] = {
                    ...newParts[existingPartIndex],
                    pty_session: incomingPty,
                  };
                  updatedMessages[chunkMessageIndex] = {
                    ...existingMessage,
                    content_parts: newParts,
                  };
                } else if (!hasPendingToolCall(newParts, toolStartMessage.tool_name, toolContent)) {
                  newParts.push({
                    type: 'tool_call',
                    content: toolContent,
                    tool_name: toolStartMessage.tool_name,
                    status: 'start',
                    progress: isResearchTool ? 5 : undefined,
                    status_message: isResearchTool ? initialStatusMsg : undefined,
                  });
                  updatedMessages[chunkMessageIndex] = {
                    ...existingMessage,
                    content_parts: newParts,
                  };
                }

                if (incomingPty) {
                  updatedMessages[chunkMessageIndex] = {
                    ...updatedMessages[chunkMessageIndex],
                    pty_session: incomingPty,
                  };
                }
              }
            }
            break;
          }

          case 'tool_end':
          case 'tool_error': {
            const toolEndMessage = data as ToolStatusMessage;
            const isBackgroundCompletion = (data as any).background_completion === true;
            const isDeepResearch = toolEndMessage.tool_name === 'deep_research';
            const isAnthroResearch =
              toolEndMessage.tool_name === 'anthropological_deep_research';

            if (isDeepResearch && !isBackgroundCompletion) {
              nextSession.toolName = undefined;
              nextSession.reactState = undefined;
              nextSession.isThinking = false;
            } else {
              if (isDeepResearch || isAnthroResearch) {
                nextSession.isDeepResearchActive = false;
                nextSession.researchProgress = 0;
                if (type === 'tool_end') {
                  nextSession.researchCompletedEvent = true;
                  if (activeThreadIdRef.current !== targetThreadId) {
                    nextSession.hasUnreadCompletion = true;
                  }
                }
              }
              nextSession.toolName = undefined;
              nextSession.reactState = undefined;
              nextSession.isThinking = false;

              if (toolEndMessage.task_id) {
                nextSession.backgroundTasks = nextSession.backgroundTasks.filter(
                  (t) => t.taskId !== toolEndMessage.task_id
                );
              }
            }

            const endSessionId =
              (toolEndMessage as any).pty_session?.session_id ||
              (toolEndMessage as any).session_task_id;

            let chunkMessageIndex = taskId
              ? updatedMessages.findIndex((msg) => msg.taskId === taskId)
              : -1;
            if (chunkMessageIndex === -1 && endSessionId) {
              for (let i = updatedMessages.length - 1; i >= 0; i--) {
                const parts = updatedMessages[i].content_parts || [];
                if (parts.some((p: any) => p?.pty_session?.session_id === endSessionId)) {
                  chunkMessageIndex = i;
                  break;
                }
              }
              if (chunkMessageIndex === -1 && nextSession.currentTaskId) {
                chunkMessageIndex = updatedMessages.findIndex(
                  (msg) => msg.taskId === nextSession.currentTaskId
                );
              }
            }

            if (chunkMessageIndex !== -1) {
              const existingMessage = updatedMessages[chunkMessageIndex];
              const newParts = [...(existingMessage.content_parts || [])];
              const lastPartIndex = findLatestToolCallIndex(newParts, toolEndMessage.tool_name);

              if (lastPartIndex !== -1) {
                const isResearchEnd = isAnthroResearch || isDeepResearch;
                const defaultEndMsg = isAnthroResearch
                  ? 'Investigación antropológica completada'
                  : toolEndMessage.message || 'Investigación completada';

                newParts[lastPartIndex] = {
                  ...newParts[lastPartIndex],
                  status: type === 'tool_error' ? 'error' : 'end',
                  progress:
                    type === 'tool_error'
                      ? newParts[lastPartIndex].progress
                      : isResearchEnd
                      ? 100
                      : newParts[lastPartIndex].progress,
                  status_message:
                    type === 'tool_error'
                      ? toolEndMessage.error || 'Falló la investigación'
                      : isResearchEnd
                      ? defaultEndMsg
                      : newParts[lastPartIndex].status_message,
                  content:
                    toolEndMessage.result ||
                    toolEndMessage.error ||
                    newParts[lastPartIndex].content,
                };
              }

              updatedMessages[chunkMessageIndex] = {
                ...existingMessage,
                content_parts: newParts,
                sources: [
                  ...(existingMessage.sources || []),
                  ...(toolEndMessage.sources || []),
                ],
              };
            }
            break;
          }

          case 'progress': {
            const progVal = Number(data.progress);
            const progMsg = (data.message as string) || '';
            const currNode = (data.current_node as string) || '';

            if (data.progress !== undefined) {
              nextSession.researchProgress = progVal;
            }
            if (data.message) {
              nextSession.researchStatus = progMsg;
            }

            const lastIdx = updatedMessages.length - 1;
            if (lastIdx >= 0) {
              const lastMsg = updatedMessages[lastIdx];
              if (lastMsg.content_parts && lastMsg.content_parts.length > 0) {
                const partIdx = lastMsg.content_parts.findIndex(
                  (p) =>
                    p.type === 'tool_call' &&
                    (p.tool_name === 'anthropological_deep_research' ||
                      p.tool_name === 'deep_research' ||
                      p.tool_name === data.tool_name) &&
                    p.status === 'start'
                );
                if (partIdx !== -1) {
                  const updatedParts = [...lastMsg.content_parts];
                  updatedParts[partIdx] = {
                    ...updatedParts[partIdx],
                    progress: progVal,
                    status_message: progMsg,
                    current_node: currNode,
                  };
                  updatedMessages[lastIdx] = {
                    ...lastMsg,
                    content_parts: updatedParts,
                  };
                }
              }
            }
            break;
          }

          case 'tool_code': {
            if (taskId && data.tool_code && messageIndex !== -1) {
              const existingMessage = updatedMessages[messageIndex];
              updatedMessages[messageIndex] = {
                ...existingMessage,
                tool_code: data.tool_code as string,
              };
            }
            break;
          }

          case 'error': {
            nextSession.isResponding = false;
            nextSession.isThinking = false;
            nextSession.toolName = undefined;
            nextSession.reactState = undefined;
            nextSession.isKnowledgeAnalysisActive = false;
            nextSession.isComprehensiveAnalysisActive = false;
            nextSession.isWebSearchActive = false;
            if (taskId && taskId === nextSession.currentTaskId) {
              nextSession.currentTaskId = null;
            }
            if (activeThreadIdRef.current !== targetThreadId) {
              nextSession.hasUnreadCompletion = true;
            }

            const errMsg =
              (data as any).message ||
              (data as any).detail ||
              (data as any).error ||
              'Error al procesar la solicitud.';
            let errorMsgIndex = updatedMessages.findIndex((msg) => msg.taskId === taskId);
            if (errorMsgIndex === -1 && taskId) {
              errorMsgIndex = updatedMessages.length - 1;
            }
            if (errorMsgIndex !== -1) {
              const existingMessage = updatedMessages[errorMsgIndex];
              const newParts = [...(existingMessage.content_parts || [])];
              newParts.push({
                type: 'text',
                content: `\n\n> ⚠️ **Error en el procesamiento:** ${errMsg}`,
              });
              updatedMessages[errorMsgIndex] = {
                ...existingMessage,
                text: existingMessage.text
                  ? `${existingMessage.text}\n\n⚠️ **Error:** ${errMsg}`
                  : `⚠️ **Error:** ${errMsg}`,
                chunks: undefined,
                taskId: undefined,
                content_parts: newParts,
              };
            } else {
              updatedMessages.push({
                text: `⚠️ **Error:** ${errMsg}`,
                sender: 'ai',
                created_at: new Date().toISOString(),
                model_name: defaultModelName,
                sources: [],
                chunks: undefined,
                content_parts: [{ type: 'text', content: `⚠️ **Error:** ${errMsg}` }],
              });
            }
            break;
          }
        }

        nextSession.messages = updatedMessages;
        const nextSessions = {
          ...prevSessions,
          [targetThreadId!]: nextSession,
        };
        return pruneInactiveSessions(nextSessions, activeThreadIdRef.current);
      });
    };

    const unregister = registerMessageHandler(handleMessage);
    return unregister;
  }, [registerMessageHandler]);

  const value = useMemo<ChatThreadsContextType>(
    () => ({
      sessions,
      activeThreadId,
      setActiveThreadId,
      clearActiveThreadId,
      getThreadSession,
      updateThreadSession,
      setThreadMessages,
      hydrateThreadFromDb,
      clearThreadUnread,
      deleteThreadSession,
    }),
    [
      sessions,
      activeThreadId,
      setActiveThreadId,
      clearActiveThreadId,
      getThreadSession,
      updateThreadSession,
      setThreadMessages,
      hydrateThreadFromDb,
      clearThreadUnread,
      deleteThreadSession,
    ]
  );

  return (
    <ChatThreadsContext.Provider value={value}>
      {children}
    </ChatThreadsContext.Provider>
  );
}

const noopChatThreadsContext: ChatThreadsContextType = {
  sessions: {},
  activeThreadId: null,
  setActiveThreadId: () => {},
  clearActiveThreadId: () => {},
  getThreadSession: () => undefined,
  updateThreadSession: () => {},
  setThreadMessages: () => {},
  hydrateThreadFromDb: () => {},
  clearThreadUnread: () => {},
  deleteThreadSession: () => {},
};

export function useChatThreads() {
  const ctx = useContext(ChatThreadsContext);
  if (!ctx) return noopChatThreadsContext;
  return ctx;
}
