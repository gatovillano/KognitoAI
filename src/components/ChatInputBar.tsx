'use client';

import { useState, useRef, useEffect, memo, useCallback, useMemo } from 'react';
import Image from 'next/image';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { toast } from 'sonner';
import { ArrowUp, X, Paperclip, Loader2, Mic, Square, BookMarked, FlaskConical, Plus, RotateCw } from 'lucide-react';
import { MoreActionsMenu } from './MoreActionsMenu';
import ContextSelectorDialog from './ContextSelectorDialog';
import { LLMSelectorMenu, CHAT_MODEL_SELECTOR_CHANGE_EVENT, getShowChatModelSelector } from './LLMSelectorMenu';
import { AgentEngineSelector } from './AgentEngineSelector';
import { useAuth } from '@/contexts/AuthContext';
import { SelectedContextItem } from '@/types/context';

interface AutocompleteState {
  isVisible: boolean;
  trigger: '#' | '@' | '/' | null;
  query: string;
  options: string[];
  activeIndex: number;
  wordStartIndex: number;
}

interface SkillMetadata {
  id: string;
  name?: string;
  description?: string;
  type?: string;
  has_scripts?: boolean;
  path?: string;
}

interface ChatMessage {
  text: string;
  sender: 'user' | 'ai';
  created_at: string;
  images_base64?: string[];
  document_url?: string;
}

interface ChatInputBarProps {
  newMessage: string;
  isResponding: boolean;
  isRecording?: boolean;
  isProcessingAudio?: boolean;
  isUploadingFile?: boolean;
  isVectorizingFile?: boolean; // Nueva prop para indicar la vectorización
  isUploadingImages?: boolean;
  uploadedImagePreviews?: string[] | null;
  isKnowledgeAnalysisActive: boolean;
  isWebSearchActive: boolean;
  isComprehensiveAnalysisActive: boolean;
  isDeepResearchActive: boolean;
  selectedToolName?: string;
  messages?: ChatMessage[];

  setNewMessage: (value: string) => void;
  onSendMessage: (e?: React.FormEvent, message?: string) => void;
  onStopResponding?: () => void;
  onKeyDown?: (e: React.KeyboardEvent<HTMLTextAreaElement>) => void;
  onToggleKnowledgeAnalysis?: () => void;
  onToggleWebSearch?: () => void;
  onToggleComprehensiveAnalysis?: () => void;
  onToggleDeepResearch?: () => void;
  onStartRecording?: () => void;
  onStopRecording?: () => void;
  onFileUpload?: (e: React.ChangeEvent<HTMLInputElement>) => void;
  onImageUpload?: (e: React.ChangeEvent<HTMLInputElement> | { target: { files: FileList | File[] | null } }) => void;
  onRemoveImage?: (index: number) => void;
  onPaste?: (e: ClipboardEvent) => void;
  currentContext: SelectedContextItem[];
  onRemoveContextItem?: (item: SelectedContextItem) => void;
  isFixedPosition?: boolean;
  onOpenSearch?: () => void;
  children?: React.ReactNode;
  workspaceId?: string;
  onContextSelected?: (items: SelectedContextItem[]) => void;
  inputPlaceholder?: string;
  activeRepositoryContext?: { type: 'github' | 'local', path: string, url?: string } | null;
  onClearRepositoryContext?: () => void;
  onSendAnthropologicalResearch?: (params: {
    theoreticalFrameworkItems: import('@/types/context').SelectedContextItem[];
    ethnographicMaterialItems: import('@/types/context').SelectedContextItem[];
    researchQuestion: string;
    hypothesis: string;
    request: string;
  }) => void;
}

const ChatInputBarComponent: React.FC<ChatInputBarProps> = ({
  newMessage,
  isResponding,
  isRecording = false,
  isProcessingAudio = false,
  isUploadingFile = false,
  isVectorizingFile = false, // Nueva prop
  isUploadingImages = false,
  uploadedImagePreviews = null,
  isKnowledgeAnalysisActive,
  isWebSearchActive,
  isComprehensiveAnalysisActive,
  isDeepResearchActive,
  selectedToolName,
  setNewMessage,
  onSendMessage,
  onStopResponding,
  onKeyDown = () => { },
  onToggleKnowledgeAnalysis = () => { },
  onToggleWebSearch = () => { },
  onToggleComprehensiveAnalysis = () => { },
  onToggleDeepResearch = () => { },
  onStartRecording = () => { },
  onStopRecording = () => { },
  onFileUpload = () => { },
  onImageUpload = () => { },
  onRemoveImage = () => { },
  onRemoveContextItem = () => { },
  onPaste = () => { },
  currentContext,
  isFixedPosition = true,
  onOpenSearch,
  children,
  workspaceId,
  inputPlaceholder,
  activeRepositoryContext,
  onClearRepositoryContext = () => {},
  onContextSelected = () => {},
  onSendAnthropologicalResearch,
}) => {
  const { token, user } = useAuth();
  const [showChatModelSelector, setShowChatModelSelectorState] = useState<boolean>(false);

  useEffect(() => {
    const syncPreference = () => {
      if (user?.is_admin) {
        setShowChatModelSelectorState(true);
      } else {
        setShowChatModelSelectorState(getShowChatModelSelector(user?.id));
      }
    };
    syncPreference();
    window.addEventListener(CHAT_MODEL_SELECTOR_CHANGE_EVENT, syncPreference);
    return () => window.removeEventListener(CHAT_MODEL_SELECTOR_CHANGE_EVENT, syncPreference);
  }, [user?.id, user?.is_admin]);
  const textAreaRef = useRef<HTMLTextAreaElement>(null);
  const autocompleteAbortRef = useRef<AbortController | null>(null);
  const autocompleteTimerRef = useRef<number | null>(null);
  const repoTreeCacheRef = useRef<Map<string, string[]>>(new Map());
  const skillsCacheRef = useRef<SkillMetadata[] | null>(null);
  const [isContextSelectorOpen, setIsContextSelectorOpen] = useState(false);
  // Estado del panel de Investigación Antropológica
  const [isAnthroResearchOpen, setIsAnthroResearchOpen] = useState(false);
  const [anthroFrameworkItems, setAnthroFrameworkItems] = useState<import('@/types/context').SelectedContextItem[]>([]);
  const [anthroFrameworkSelectorOpen, setAnthroFrameworkSelectorOpen] = useState(false);
  const [anthroEthnoItems, setAnthroEthnoItems] = useState<import('@/types/context').SelectedContextItem[]>([]);
  const [anthroEthnoSelectorOpen, setAnthroEthnoSelectorOpen] = useState(false);
  const [anthroResearchQuestion, setAnthroResearchQuestion] = useState('');
  const [anthroHypothesis, setAnthroHypothesis] = useState('');
  const [anthroRequest, setAnthroRequest] = useState('');
  const [isKnowledgeAnalysisForcedState, setIsKnowledgeAnalysisForcedState] = useState(false);
  const [isWebSearchForcedState, setIsWebSearchForcedState] = useState(false);
  const [isComprehensiveAnalysisForcedState, setIsComprehensiveAnalysisForcedState] = useState(false);
  const [isDeepResearchForcedState, setIsDeepResearchForcedState] = useState(false);

  const [autocomplete, setAutocomplete] = useState<AutocompleteState>({
    isVisible: false,
    trigger: null,
    query: '',
    options: [],
    activeIndex: 0,
    wordStartIndex: 0,
  });

  const [isRefreshingSkills, setIsRefreshingSkills] = useState(false);

  const onToggleKnowledgeAnalysisForced = useCallback(() => {
    setIsKnowledgeAnalysisForcedState(prev => !prev);
  }, []);

  const onToggleWebSearchForced = useCallback(() => {
    setIsWebSearchForcedState(prev => !prev);
  }, []);

  const onToggleComprehensiveAnalysisForced = useCallback(() => {
    setIsComprehensiveAnalysisForcedState(prev => !prev);
  }, []);

  const onToggleDeepResearchForced = useCallback(() => {
    setIsDeepResearchForcedState(prev => !prev);
  }, []);

  const updateAutocompleteOptions = useCallback(async (trigger: '#' | '@' | '/', query: string, forceRefresh: boolean = false) => {
    autocompleteAbortRef.current?.abort();
    const controller = new AbortController();
    autocompleteAbortRef.current = controller;

    try {
      if (!token) {
        console.warn('Autocomplete: No auth token available in context');
        return;
      }
      
      if (trigger === '/') {
        if (forceRefresh) {
          setIsRefreshingSkills(true);
        }
        let skillsList: SkillMetadata[] = (forceRefresh ? null : skillsCacheRef.current) || [];
        if (!skillsCacheRef.current || forceRefresh) {
          const queryParams = [
            workspaceId ? `workspace_name=${encodeURIComponent(workspaceId)}` : '',
            forceRefresh ? 'force_refresh=true' : ''
          ].filter(Boolean).join('&');
          const url = `/api/skills/available${queryParams ? `?${queryParams}` : ''}`;
          const res = await fetch(url, {
            headers: { 'Authorization': `Bearer ${token}` },
            signal: controller.signal,
          });
          const data = await res.json();
          skillsList = Array.isArray(data.skills) ? data.skills : [];
          skillsCacheRef.current = skillsList;
          if (forceRefresh) {
            toast.success(`${skillsList.length} skills actualizadas`);
          }
        }

        const q = query.toLowerCase();
        const filtered = (skillsList || [])
          .filter((s: SkillMetadata) => 
            s.id.toLowerCase().includes(q) || 
            (s.name && s.name.toLowerCase().includes(q)) || 
            (s.description && s.description.toLowerCase().includes(q))
          )
          .slice(0, 50)
          .map((s: SkillMetadata) => s.id);

        setAutocomplete(prev => ({
          ...prev,
          options: filtered,
          activeIndex: 0,
        }));
        return;
      }

      if (trigger === '#') {
        const repoUrl = activeRepositoryContext?.type === 'github' ? activeRepositoryContext.url || activeRepositoryContext.path : null;
        if (!repoUrl) {
          setAutocomplete(prev => ({ ...prev, options: [], activeIndex: 0 }));
          return;
        }

        const cachedOptions = repoTreeCacheRef.current.get(repoUrl);
        let fullOptions: string[] = cachedOptions ?? [];
        if (!cachedOptions) {
          const res = await fetch(`/api/github/tree_flat?repo_url=${encodeURIComponent(repoUrl)}`, {
            headers: { 'Authorization': `Bearer ${token}` },
            signal: controller.signal,
          });
          const data = await res.json();
          fullOptions = Array.isArray(data.options) ? data.options : [];
          repoTreeCacheRef.current.set(repoUrl, fullOptions);
        }

        const filtered = (fullOptions || [])
          .filter(o => o.toLowerCase().includes(query.toLowerCase()))
          .slice(0, 50);

        setAutocomplete(prev => ({
          ...prev,
          options: filtered,
          activeIndex: 0,
        }));
        return;
      }

      // Local SSH options from new API
      const res = await fetch(`/api/files/tree_flat?query=${encodeURIComponent(query)}`, {
        headers: { 'Authorization': `Bearer ${token}` },
        signal: controller.signal,
      });
      const data = await res.json();
      const options = Array.isArray(data.options) ? data.options : [];
      
      setAutocomplete(prev => ({ 
        ...prev, 
        options, 
        activeIndex: 0 
      }));
    } catch (err: any) {
      if (err?.name !== 'AbortError') {
        console.error('Autocomplete fetch error', err);
      }
    } finally {
      setIsRefreshingSkills(false);
    }
  }, [activeRepositoryContext, token, workspaceId]);

  const handleRefreshSkills = useCallback(() => {
    skillsCacheRef.current = null;
    void updateAutocompleteOptions('/', autocomplete.query, true);
  }, [autocomplete.query, updateAutocompleteOptions]);

  const scheduleAutocompleteUpdate = useCallback((trigger: '#' | '@' | '/', query: string) => {
    if (autocompleteTimerRef.current) {
      window.clearTimeout(autocompleteTimerRef.current);
    }

    autocompleteTimerRef.current = window.setTimeout(() => {
      void updateAutocompleteOptions(trigger, query);
    }, 150);
  }, [updateAutocompleteOptions]);

  const adjustTextareaHeight = useCallback(() => {
    const textArea = textAreaRef.current;
    if (!textArea) return;

    textArea.style.height = 'auto';
    const newHeight = textArea.scrollHeight;
    const maxHeight = 60;
    if (newHeight > maxHeight) {
      textArea.style.height = `${maxHeight}px`;
      textArea.style.overflowY = 'auto';
    } else {
      textArea.style.height = `${newHeight}px`;
      textArea.style.overflowY = 'hidden';
    }
  }, []);

  const handleMessageChange = useCallback((e: React.ChangeEvent<HTMLTextAreaElement>) => {
    const val = e.target.value;
    setNewMessage(val);
    
    // Autocomplete detection
    const cursorPosition = e.target.selectionStart;
    const textBeforeCursor = val.slice(0, cursorPosition);
    const match = /(?:^|\s)(#|@|\/)([^\s]*)$/.exec(textBeforeCursor);
    
    if (match) {
      const trigger = match[1] as '#' | '@' | '/';
      const query = match[2];
      const wordStartIndex = match.index + (match[0].match(/^\s/) ? 1 : 0);
      setAutocomplete(prev => ({
        ...prev,
        isVisible: true,
        trigger,
        query,
        wordStartIndex,
      }));
      scheduleAutocompleteUpdate(trigger, query);
    } else {
      autocompleteAbortRef.current?.abort();
      if (autocompleteTimerRef.current) {
        window.clearTimeout(autocompleteTimerRef.current);
      }
      setAutocomplete(prev => ({ ...prev, isVisible: false }));
    }
  }, [setNewMessage, scheduleAutocompleteUpdate]);

  const handleSubmit = useCallback((e: React.FormEvent) => {
    e.preventDefault();
    let messageText = newMessage;
    let forcedTool = '';

    if (isWebSearchForcedState) {
      forcedTool = 'web_search_tool';
    } else if (isComprehensiveAnalysisForcedState) {
      forcedTool = 'comprehensive_analysis_tool';
    } else if (isDeepResearchForcedState) {
      forcedTool = 'deep_research_tool';
    }

    if (forcedTool) {
      messageText = `[USE_TOOL:${forcedTool}] ${newMessage}`;
    } else if (selectedToolName) {
      messageText = `[USE_TOOL:${selectedToolName}] ${newMessage}`;
    }

    onSendMessage(e, messageText);
  }, [
    newMessage,
    selectedToolName,
    onSendMessage,
    isWebSearchForcedState,
    isComprehensiveAnalysisForcedState,
    isDeepResearchForcedState,
  ]);

  const handleAttachNote = useCallback((note: { title?: string; content: string }) => {
    const noteText = note.title ? `Nota: ${note.title}\n${note.content}` : `Nota: ${note.content}`;
    setNewMessage(newMessage + '\n' + noteText);
    setIsContextSelectorOpen(false);
  }, [setNewMessage, newMessage]);

  const openContextDialog = useCallback(() => {
    setIsContextSelectorOpen(true);
  }, []);

  const handleSendAnthropologicalResearch = useCallback(() => {
    if (anthroFrameworkItems.length === 0) {
      toast.error('Agrega al menos un archivo como Marco Teórico.');
      return;
    }
    if (!anthroRequest.trim()) {
      toast.error('Escribe una solicitud de investigación.');
      return;
    }
    if (onSendAnthropologicalResearch) {
      onSendAnthropologicalResearch({
        theoreticalFrameworkItems: anthroFrameworkItems,
        ethnographicMaterialItems: anthroEthnoItems,
        researchQuestion: anthroResearchQuestion,
        hypothesis: anthroHypothesis,
        request: anthroRequest,
      });
    } else {
      // Fallback: construir mensaje directo con el tool
      const frameworkText = anthroFrameworkItems.map(i => i.name).join(', ');
      const ethnoText = anthroEthnoItems.length > 0 ? anthroEthnoItems.map(i => i.name).join(', ') : null;
      const parts = [
        `Marco Teórico: ${frameworkText}`,
        ethnoText ? `Material Etnográfico: ${ethnoText}` : null,
        anthroResearchQuestion ? `Pregunta de Investigación: ${anthroResearchQuestion}` : null,
        anthroHypothesis ? `Hipótesis: ${anthroHypothesis}` : null,
        `Solicitud: ${anthroRequest}`,
      ].filter(Boolean).join('\n');
      const messageText = `[USE_TOOL:anthropological_deep_research] ${parts}`;
      onSendMessage(undefined, messageText);
    }
    // Limpiar el panel
    setAnthroResearchQuestion('');
    setAnthroHypothesis('');
    setAnthroRequest('');
    setAnthroFrameworkItems([]);
    setAnthroEthnoItems([]);
    setIsAnthroResearchOpen(false);
  }, [
    anthroFrameworkItems,
    anthroEthnoItems,
    anthroResearchQuestion,
    anthroHypothesis,
    anthroRequest,
    onSendAnthropologicalResearch,
    onSendMessage,
  ]);

  const handleKeyDown = useCallback((e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (autocomplete.isVisible && autocomplete.options.length > 0) {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setAutocomplete(prev => ({ ...prev, activeIndex: (prev.activeIndex + 1) % prev.options.length }));
        return;
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setAutocomplete(prev => ({ ...prev, activeIndex: (prev.activeIndex - 1 + prev.options.length) % prev.options.length }));
        return;
      } else if (e.key === 'Enter' || e.key === 'Tab') {
        e.preventDefault();
        const selectedOption = autocomplete.options[autocomplete.activeIndex];
        const before = newMessage.slice(0, autocomplete.wordStartIndex);
        const after = newMessage.slice(textAreaRef.current?.selectionStart || newMessage.length);
        
        // Insert the selected option
        const insertText = `${autocomplete.trigger}${selectedOption} `;
        setNewMessage(before + insertText + after);
        setAutocomplete(prev => ({ ...prev, isVisible: false }));
        
        // Move cursor asynchronously
        setTimeout(() => {
          if (textAreaRef.current) {
            const newPos = before.length + insertText.length;
            textAreaRef.current.selectionStart = newPos;
            textAreaRef.current.selectionEnd = newPos;
          }
        }, 0);
        return;
      } else if (e.key === 'Escape') {
        setAutocomplete(prev => ({ ...prev, isVisible: false }));
        return;
      }
    }

    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      if (newMessage.trim() || currentContext.length > 0 || (uploadedImagePreviews && uploadedImagePreviews.length > 0)) {
        const form = (e.target as HTMLTextAreaElement).form;
        if (form) {
          form.requestSubmit();
        }
      }
    }
    onKeyDown(e);
  }, [autocomplete, newMessage, currentContext.length, uploadedImagePreviews, onKeyDown, setNewMessage]);

  const handleRemoveContextItem = useCallback((item: SelectedContextItem) => {
    onRemoveContextItem(item);
  }, [onRemoveContextItem]);

  useEffect(() => {
    adjustTextareaHeight();
  }, [newMessage, adjustTextareaHeight]);

  useEffect(() => {
    return () => {
      autocompleteAbortRef.current?.abort();
      if (autocompleteTimerRef.current) {
        window.clearTimeout(autocompleteTimerRef.current);
      }
    };
  }, []);

  // Manejo de paste - soporta imágenes del portapapeles
  useEffect(() => {
    const textArea = textAreaRef.current;
    if (!textArea) return;

    const handlePasteInternal = (e: ClipboardEvent) => {
      const items = e.clipboardData?.items;
      const imageFiles: File[] = [];

      if (items && items.length > 0) {
        for (let i = 0; i < items.length; i++) {
          const item = items[i];
          if (item.type.startsWith('image/')) {
            const file = item.getAsFile();
            if (file) {
              imageFiles.push(file);
            }
          }
        }
      } else if (e.clipboardData?.files && e.clipboardData.files.length > 0) {
        for (let i = 0; i < e.clipboardData.files.length; i++) {
          const file = e.clipboardData.files[i];
          if (file.type.startsWith('image/')) {
            imageFiles.push(file);
          }
        }
      }

      if (imageFiles.length > 0) {
        e.preventDefault();
        if (onImageUpload) {
          onImageUpload({ target: { files: imageFiles } });
        }
      }

      if (onPaste) {
        onPaste(e);
      }
    };

    textArea.addEventListener('paste', handlePasteInternal);
    return () => {
      textArea.removeEventListener('paste', handlePasteInternal);
    };
  }, [onPaste, onImageUpload]);

  useEffect(() => {
    if (isProcessingAudio) {
      toast.info("Iniciando transcripción...");
    }
  }, [isProcessingAudio]);

  // Memoizar elementos del contexto para evitar re-renderizados
  const contextItems = useMemo(() => {
    return currentContext.map((item, index) => (
      <div key={`${item.id}-${index}`} className="flex-shrink-0 flex items-center gap-2 bg-muted rounded-full px-3 py-1 text-sm">
        <Paperclip className="h-4 w-4 text-muted-foreground" />
        <span className="text-foreground">{item.name}</span>
        <button
          type="button"
          onClick={() => handleRemoveContextItem(item)}
          className="text-muted-foreground hover:text-destructive transition-colors"
        >
          <X className="h-4 w-4" />
        </button>
      </div>
    ));
  }, [currentContext, handleRemoveContextItem]);

  // Memoizar previsualizaciones de imágenes
  const imagePreviews = useMemo(() => {
    if (!uploadedImagePreviews || uploadedImagePreviews.length === 0) return null;

    return uploadedImagePreviews.map((preview, index) => (
      <div key={`img-${index}`} className="relative w-24 h-24">
        <Image
          src={preview}
          alt={`Previsualización de imagen ${index + 1}`}
          fill
          style={{ objectFit: 'cover' }}
          className="rounded-md"
        />
        <button
          type="button"
          onClick={() => onRemoveImage(index)}
          className="absolute top-1 right-1 bg-gray-900/50 text-white rounded-full p-1 hover:bg-gray-900/75 transition-colors"
        >
          <X className="h-3 w-3" />
        </button>
      </div>
    ));
  }, [uploadedImagePreviews, onRemoveImage]);


  return (
    <div className={isFixedPosition ? "fixed bottom-0 w-full md:w-[calc(100%-320px)] right-0 p-2 sm:p-4 md:p-6 bg-transparent z-30" : "relative w-full"}>
      <div className="flex justify-center w-full">
        <form onSubmit={handleSubmit} className="relative w-full">

          {/* Panel de Investigación Antropológica */}
          {isAnthroResearchOpen && (
            <div className="mb-3 glass-input rounded-2xl py-3 px-4 shadow-xl border border-indigo-500/30 backdrop-blur-xl bg-indigo-950/20 dark:bg-indigo-950/30 animate-in fade-in slide-in-from-bottom-2 duration-200">
              <div className="flex items-center justify-between mb-3">
                <div className="flex items-center gap-2">
                  <FlaskConical className="h-4 w-4 text-indigo-400" />
                  <span className="text-sm font-semibold text-indigo-300">Investigación Antropológica</span>
                </div>
                <button
                  type="button"
                  onClick={() => setIsAnthroResearchOpen(false)}
                  className="text-muted-foreground hover:text-foreground transition-colors"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>

              {/* Marco Teórico */}
              <div className="mb-3">
                <div className="flex items-center gap-2 mb-1.5">
                  <span className="text-xs font-medium text-indigo-300/80 uppercase tracking-wide">Marco Teórico</span>
                  <button
                    type="button"
                    onClick={() => setAnthroFrameworkSelectorOpen(true)}
                    className="flex items-center gap-1 text-xs rounded-full px-2 py-0.5 bg-indigo-500/20 hover:bg-indigo-500/30 text-indigo-300 border border-indigo-500/30 transition-all"
                  >
                    <Plus className="h-3 w-3" />
                    Añadir
                  </button>
                </div>
                {anthroFrameworkItems.length > 0 ? (
                  <div className="flex flex-wrap gap-1.5">
                    {anthroFrameworkItems.map((item) => (
                      <span
                        key={item.id}
                        className="flex items-center gap-1.5 text-xs bg-indigo-500/20 border border-indigo-500/30 text-indigo-200 rounded-full px-2.5 py-1"
                      >
                        <Paperclip className="h-3 w-3 opacity-70" />
                        {item.name}
                        <button
                          type="button"
                          onClick={() => setAnthroFrameworkItems(prev => prev.filter(i => i.id !== item.id))}
                          className="opacity-60 hover:opacity-100 transition-opacity ml-0.5"
                        >
                          <X className="h-3 w-3" />
                        </button>
                      </span>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-muted-foreground/50 italic">Sin archivos de marco teórico adjuntos</p>
                )}
              </div>

              {/* Pregunta de Investigación */}
              <div className="mb-2">
                <label className="text-xs font-medium text-indigo-300/80 uppercase tracking-wide block mb-1">Pregunta de Investigación <span className="normal-case text-muted-foreground/50">(opcional)</span></label>
                <input
                  type="text"
                  value={anthroResearchQuestion}
                  onChange={e => setAnthroResearchQuestion(e.target.value)}
                  placeholder="¿Cuál es la pregunta que guía esta investigación?"
                  className="w-full text-sm bg-background/30 border border-border/30 rounded-lg px-3 py-1.5 placeholder:text-muted-foreground/40 focus:outline-none focus:border-indigo-500/50 transition-colors"
                />
              </div>

              {/* Hipótesis */}
              <div className="mb-3">
                <label className="text-xs font-medium text-indigo-300/80 uppercase tracking-wide block mb-1">Hipótesis <span className="normal-case text-muted-foreground/50">(opcional)</span></label>
                <input
                  type="text"
                  value={anthroHypothesis}
                  onChange={e => setAnthroHypothesis(e.target.value)}
                  placeholder="Hipótesis de trabajo..."
                  className="w-full text-sm bg-background/30 border border-border/30 rounded-lg px-3 py-1.5 placeholder:text-muted-foreground/40 focus:outline-none focus:border-indigo-500/50 transition-colors"
                />
              </div>

              {/* Solicitud */}
              <div className="mb-3">
                <label className="text-xs font-medium text-indigo-300/80 uppercase tracking-wide block mb-1">Solicitud</label>
                <textarea
                  value={anthroRequest}
                  onChange={e => setAnthroRequest(e.target.value)}
                  placeholder="Describe el tema, corpus o fenómeno a investigar..."
                  rows={2}
                  className="w-full text-sm bg-background/30 border border-border/30 rounded-lg px-3 py-1.5 placeholder:text-muted-foreground/40 focus:outline-none focus:border-indigo-500/50 transition-colors resize-none"
                />
              </div>

              {/* Botón de envío */}
              <div className="flex justify-end">
                <button
                  type="button"
                  onClick={handleSendAnthropologicalResearch}
                  disabled={isResponding}
                  className="flex items-center gap-2 text-sm font-medium rounded-xl px-4 py-1.5 bg-indigo-600 hover:bg-indigo-500 text-white disabled:opacity-40 transition-all"
                >
                  <FlaskConical className="h-3.5 w-3.5" />
                  Iniciar Investigación
                </button>
              </div>
            </div>
          )}

          <div className="glass-input rounded-[2rem] py-2.5 px-4 shadow-xl shadow-foreground/[0.02] dark:shadow-black/20 border border-border/40 backdrop-blur-xl transition-all duration-300 focus-within:border-primary/50 focus-within:ring-2 focus-within:ring-primary/10">
            {currentContext.length > 0 && (
              <div className="mb-2 flex gap-2 overflow-x-auto pb-2">
                {contextItems}
              </div>
            )}
            {uploadedImagePreviews && uploadedImagePreviews.length > 0 && (
              <div className="flex flex-wrap gap-2 mb-2">
                {imagePreviews}
              </div>
            )}
            {activeRepositoryContext && (
              <div className="mb-2 flex items-center justify-between bg-primary/10 border border-primary/20 rounded-md px-3 py-1 text-sm">
                <div className="flex items-center gap-2 overflow-hidden">
                  <span className="shrink-0 text-primary">
                    {activeRepositoryContext.type === 'github' ? '📍 Modo Repositorio:' : '🔑  SSH Local:'}
                  </span>
                  <span className="font-mono text-muted-foreground truncate" title={activeRepositoryContext.path}>
                    {activeRepositoryContext.path}
                  </span>
                </div>
                <button
                  type="button"
                  onClick={onClearRepositoryContext}
                  className="shrink-0 ml-2 text-muted-foreground hover:text-destructive transition-colors"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
            )}
            
            {autocomplete.isVisible && autocomplete.options.length > 0 && (
              <div className="absolute z-50 bottom-full left-0 right-0 mb-3 bg-popover/95 backdrop-blur-md text-popover-foreground border border-border shadow-xl rounded-2xl w-full max-h-72 overflow-y-auto transition-all duration-200">
                <div className="p-2">
                  <div className="text-[10px] font-bold text-muted-foreground/80 tracking-wider uppercase px-3 py-2 border-b border-border/40 mb-1.5 flex items-center justify-between">
                    <span>
                      {autocomplete.trigger === '#' ? 'Archivos del Repositorio' : 
                       autocomplete.trigger === '@' ? 'Archivos Locales' : 
                       'Skills Procedimentales & Herramientas (skills.sh)'}
                    </span>
                    <div className="flex items-center gap-2">
                      {autocomplete.trigger === '/' && (
                        <button
                          type="button"
                          onClick={(e) => {
                            e.preventDefault();
                            e.stopPropagation();
                            handleRefreshSkills();
                          }}
                          disabled={isRefreshingSkills}
                          className="flex items-center gap-1 text-[9px] font-medium text-indigo-400 hover:text-indigo-300 bg-indigo-500/10 hover:bg-indigo-500/20 px-2 py-0.5 rounded-full transition-all cursor-pointer"
                          title="Actualizar listado de skills instaladas"
                        >
                          <RotateCw className={`h-2.5 w-2.5 ${isRefreshingSkills ? 'animate-spin' : ''}`} />
                          <span>Refrescar</span>
                        </button>
                      )}
                      <span className="text-[9px] font-normal lowercase bg-muted px-1.5 py-0.5 rounded-full">{autocomplete.options.length} sugerencias</span>
                    </div>
                  </div>
                  <div className="grid grid-cols-1 gap-0.5">
                    {autocomplete.options.map((option, index) => {
                      const skillDetail: SkillMetadata | null = autocomplete.trigger === '/' 
                        ? (skillsCacheRef.current?.find((s: SkillMetadata) => s.id === option) || null)
                        : null;
                      return (
                        <div 
                          key={option}
                          className={`px-3 py-2 text-sm cursor-pointer rounded-xl flex items-center justify-between gap-3 transition-all duration-150 ${index === autocomplete.activeIndex ? 'bg-primary/15 text-primary font-medium' : 'hover:bg-muted/70 text-muted-foreground hover:text-foreground'}`}
                          title={skillDetail?.description || option}
                          onMouseDown={(evt) => {
                            evt.preventDefault(); // prevent input blur
                            const selectedOption = option;
                            const before = newMessage.slice(0, autocomplete.wordStartIndex);
                            const after = newMessage.slice(textAreaRef.current?.selectionStart || newMessage.length);
                            const insertText = `${autocomplete.trigger}${selectedOption} `;
                            setNewMessage(before + insertText + after);
                            setAutocomplete(prev => ({ ...prev, isVisible: false }));
                          }}
                        >
                          <div className="flex items-center gap-2.5 overflow-hidden">
                            {autocomplete.trigger === '/' ? (
                              <BookMarked className="h-4 w-4 shrink-0 text-indigo-400 opacity-90" />
                            ) : (
                              <Paperclip className="h-4 w-4 shrink-0 opacity-70" />
                            )}
                            <div className="flex flex-col overflow-hidden">
                              <div className="flex items-center gap-2">
                                <span className="font-mono text-xs sm:text-sm font-semibold truncate">{autocomplete.trigger === '/' ? `/${option}` : option}</span>
                                {skillDetail && (
                                  <span className={`text-[9px] px-1.5 py-0.2 rounded-full border uppercase tracking-wider ${
                                    skillDetail.type === 'procedural' 
                                      ? 'bg-purple-500/10 text-purple-400 border-purple-500/20' 
                                      : 'bg-emerald-500/10 text-emerald-400 border-emerald-500/20'
                                  }`}>
                                    {skillDetail.type || 'procedural'}
                                  </span>
                                )}
                              </div>
                              {skillDetail?.description && (
                                <span className="text-[11px] text-muted-foreground/70 truncate max-w-lg font-sans font-normal">
                                  {skillDetail.description}
                                </span>
                              )}
                            </div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              </div>
            )}
            
            <Textarea
              ref={textAreaRef}
              value={newMessage}
              onKeyDown={handleKeyDown}
              placeholder={inputPlaceholder || (currentContext.length > 0 ? "Escribe tu mensaje..." : "Escribe tu mensaje o selecciona contexto...")}
              autoComplete="on"
              className="w-full resize-none bg-transparent border-0 focus:outline-none focus:ring-0 focus-visible:ring-0 focus-visible:ring-offset-0 p-0 text-sm sm:text-base placeholder:text-muted-foreground/60 shadow-none px-1 py-0.5 min-h-[28px]"
              rows={1}
              onChange={handleMessageChange}
              onInput={adjustTextareaHeight}
            />
            <div className="flex items-center justify-between mt-1 pt-1.5 border-t border-border/20">
              <div className="flex items-center gap-1">
                <MoreActionsMenu
                  isWebSearchActive={isWebSearchActive}
                  isComprehensiveAnalysisActive={isComprehensiveAnalysisActive}
                  isDeepResearchActive={isDeepResearchActive}
                  isUploadingFile={isUploadingFile || isVectorizingFile}
                  isUploadingImage={isUploadingImages}
                  onToggleWebSearch={onToggleWebSearch}
                  onToggleComprehensiveAnalysis={onToggleComprehensiveAnalysis}
                  onToggleDeepResearch={onToggleDeepResearch}
                  isKnowledgeAnalysisForced={isKnowledgeAnalysisForcedState}
                  isWebSearchForced={isWebSearchForcedState}
                  isComprehensiveAnalysisForced={isComprehensiveAnalysisForcedState}
                  isDeepResearchForced={isDeepResearchForcedState}
                  onToggleKnowledgeAnalysisForced={onToggleKnowledgeAnalysisForced}
                  onToggleWebSearchForced={onToggleWebSearchForced}
                  onToggleComprehensiveAnalysisForced={onToggleComprehensiveAnalysisForced}
                  onToggleDeepResearchForced={onToggleDeepResearchForced}
                  onFileUpload={onFileUpload}
                  onImageUpload={onImageUpload}
                />
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className="rounded-full h-7.5 w-7.5 text-muted-foreground/70 hover:bg-accent/50 hover:text-foreground transition-all"
                  onClick={openContextDialog}
                  title="Añadir contexto"
                >
                  <BookMarked className="h-4 w-4" />
                </Button>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  className={`rounded-full h-7.5 w-7.5 transition-all ${
                    isAnthroResearchOpen
                      ? 'text-indigo-400 bg-indigo-500/15 hover:bg-indigo-500/25'
                      : 'text-muted-foreground/70 hover:bg-accent/50 hover:text-foreground'
                  }`}
                  onClick={() => setIsAnthroResearchOpen(prev => !prev)}
                  title="Investigación Antropológica (1:N)"
                >
                  <FlaskConical className="h-4 w-4" />
                </Button>
                {user?.is_admin && <AgentEngineSelector />}
                {showChatModelSelector && <LLMSelectorMenu />}
              </div>
              <div className="flex items-center gap-1">
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  onClick={() => {
                    const action = isRecording ? onStopRecording : onStartRecording;
                    action?.();
                  }}
                  disabled={isProcessingAudio}
                  className={`rounded-full h-7.5 w-7.5 transition-all ${isRecording ? 'text-red-500 bg-red-500/10 hover:bg-red-500/20' : 'text-muted-foreground/70 hover:bg-accent/50 hover:text-foreground'}`}
                >
                  {isProcessingAudio ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Mic className="h-4 w-4" />}
                </Button>
                {isResponding ? (
                  <Button
                    type="button"
                    size="icon"
                    onClick={onStopResponding}
                    title="Detener respuesta"
                    className="rounded-full h-8 w-8 bg-destructive hover:bg-destructive/90 text-destructive-foreground shadow-sm transition-all"
                  >
                    <Square className="h-3.5 w-3.5 fill-current" />
                  </Button>
                ) : (
                  <Button
                    type="submit"
                    size="icon"
                    disabled={isUploadingFile || isVectorizingFile || (!newMessage.trim() && currentContext.length === 0 && (!uploadedImagePreviews || uploadedImagePreviews.length === 0))}
                    className="rounded-full h-8 w-8 bg-foreground text-background hover:bg-foreground/90 shadow-md hover:scale-105 active:scale-95 transition-all disabled:opacity-30 disabled:hover:scale-100 disabled:cursor-not-allowed"
                  >
                    {(isUploadingFile || isVectorizingFile) ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ArrowUp className="h-3.5 w-3.5 stroke-[2.5]" />}
                  </Button>
                )}
              </div>
            </div>
          </div>

          <ContextSelectorDialog
            isOpen={isContextSelectorOpen}
            onClose={() => setIsContextSelectorOpen(false)}
            onSelectContext={onContextSelected}
            onSelectNote={handleAttachNote}
            currentContext={currentContext}
            workspaceId={workspaceId}
          />

          {/* Selector de contexto para Marco Teórico del panel antropológico */}
          <ContextSelectorDialog
            isOpen={anthroFrameworkSelectorOpen}
            onClose={() => setAnthroFrameworkSelectorOpen(false)}
            onSelectContext={(items) => {
              setAnthroFrameworkItems(prev => {
                const existingIds = new Set(prev.map(i => i.id));
                const newItems = items.filter(i => !existingIds.has(i.id));
                return [...prev, ...newItems];
              });
              setAnthroFrameworkSelectorOpen(false);
            }}
            onSelectNote={(note) => {
              const noteItem = {
                id: `note-${note.id}`,
                name: note.title || `Nota #${note.id}`,
                type: 'note' as const,
                content: note.content,
              };
              setAnthroFrameworkItems(prev =>
                prev.some(i => i.id === noteItem.id) ? prev : [...prev, noteItem]
              );
              setAnthroFrameworkSelectorOpen(false);
            }}
            currentContext={anthroFrameworkItems}
            workspaceId={workspaceId}
          />

        </form>
      </div>
    </div>
  );
};

export default memo(ChatInputBarComponent);


