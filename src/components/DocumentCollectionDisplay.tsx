'use client';

import { useEffect, useState, useMemo, useCallback, useRef } from 'react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Upload, History, Loader2, ScanSearch, FileText, FolderKanban, Text, Sparkles, ChevronDown, MoreHorizontal, Network, Brain, ArrowLeft, Info, FolderPlus, Zap, BookMarked } from 'lucide-react';
import { useRouter } from 'next/navigation';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger, DropdownMenuSeparator } from '@/components/ui/dropdown-menu';
import { useWebSocketContext } from '@/contexts/WebSocketContext';
import { WebSocketMessage } from '@/hooks/useWebSocket';
import { toast } from 'sonner';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip';
import { useMediaQuery } from '@/hooks/useMediaQuery';
import { DocumentCard } from '@/app/(dashboard)/rag/document-card';
import { useAuth } from '@/contexts/AuthContext'; // Importar useAuth
import { useTaskContext } from '@/contexts/TaskContext';

import { DataTable } from '@/app/(dashboard)/rag/data-table';
import CollectionCreateDialog from './CollectionCreateDialog';
import { getColumns, type Document } from '@/app/(dashboard)/rag/columns';
import apiClient from '@/lib/api';
import { UploadDocumentDialog } from '@/app/(dashboard)/rag/upload-document-dialog';
import { PreviewDocumentDialog } from '@/app/(dashboard)/rag/preview-document-dialog';
import { EditDocumentDialog } from '@/app/(dashboard)/rag/edit-document-dialog';
import { DeleteConfirmationDialog } from '@/app/(dashboard)/rag/delete-confirmation-dialog';
import { AnalysisDetailDialog } from '@/app/(dashboard)/analysis/analysis-detail-dialog';
import { DeepResearchDetailDialog } from '@/app/(dashboard)/analysis/deep-research-detail-dialog';
import { DraftDetailDialog } from '@/app/(dashboard)/analysis/draft-detail-dialog';
import UploadProgressIndicator, { UploadTask } from '@/components/UploadProgressIndicator';
import { ShareDocumentDialog } from '@/app/(dashboard)/rag/share-document-dialog';
import { CustomAnalysisDialog } from '@/app/(dashboard)/rag/custom-analysis-dialog';
import { DatasetNameDialog, type GraphProcessingMode, type AnthropologicalModeOptions } from '@/app/(dashboard)/rag/dataset-name-dialog';
import { AnthropologicalProcessDialog } from '@/app/(dashboard)/rag/anthropological-process-dialog';
import { MoveToCollectionDialog } from '@/app/(dashboard)/rag/move-to-collection-dialog';
import { CollectionSearch } from '@/components/CollectionSearch';
import { CollectionDisplay, Collection } from '@/components/CollectionDisplay';
import { ContextualChat } from '@/components/ContextualChat';

import { Analysis, AnalysisType } from '@/lib/models';

interface DocumentCollectionDisplayProps {
  topic: string;
  workspaceId?: string;
  collectionName?: string; // Optional, for display purposes in workspace context
  backButtonText?: string; // Nuevo: Texto para el botón de volver
  backButtonHref?: string; // Nuevo: Ruta para el botón de volver
}

export function DocumentCollectionDisplay({ topic, workspaceId, collectionName, backButtonText = "Volver a Colecciones", backButtonHref = "/rag/all" }: DocumentCollectionDisplayProps) {

  const { user } = useAuth(); // Obtener el usuario del contexto de autenticación
  const { uploadTasks, addUploadTask, removeUploadTask, addAnalysisTask, updateAnalysisTask } = useTaskContext();
  const [documents, setDocuments] = useState<Document[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [collectionDescription, setCollectionDescription] = useState<string | null>(null);
  const [collectionDataState, setCollectionDataState] = useState<any | null>(null);
  const [subcollections, setSubcollections] = useState<Collection[]>([]);
  const [createDialogOpen, setCreateDialogOpen] = useState(false);
  const isMobile = useMediaQuery('(max-width: 768px)'); // md breakpoint
  const { registerMessageHandler } = useWebSocketContext();

  useEffect(() => {
    if (user?.id) {

    }
  }, [user?.id]);

  const handleUploadStart = (fileNames: string[], topic: string) => {
    const newPlaceholders = fileNames.map(fileName => ({
      id: `placeholder-${fileName}-${Date.now()}`,
      file_name: fileName,
      topic: topic,
      status: 'pending' as const,
      title: 'Pendiente de procesamiento...',
      author: '-',
      created_at: new Date().toISOString(),
      document_type: 'placeholder' as const,
    }));
    setDocuments(prevDocs => [...newPlaceholders, ...prevDocs]);

    // Agregar al TaskContext global para que se muestre en el indicador persistente
    fileNames.forEach(fileName => {
      addUploadTask({
        id: fileName,
        file_names: [fileName],
        topic: topic,
        status: 'pending' as const,
        progress: 0,
        created_at: new Date().toISOString(),
      });
    });
  };

  // Estados para diálogos
  const [isUploadOpen, setIsUploadOpen] = useState(false);
  const [documentToPreview, setDocumentToPreview] = useState<Document | null>(null);
  const [documentToEdit, setDocumentToEdit] = useState<Document | null>(null);
  const [documentToDelete, setDocumentToDelete] = useState<Document | null>(null);
  const [documentToShare, setDocumentToShare] = useState<Document | null>(null);
  const [documentToMove, setDocumentToMove] = useState<Document | null>(null);
  const [isShareOpen, setIsShareOpen] = useState(false);
  const [isMoveOpen, setIsMoveOpen] = useState(false);
  const [highlightText, setHighlightText] = useState<string | undefined>(undefined);

  // Estados para análisis
  const [documentToAnalyze, setDocumentToAnalyze] = useState<Document | null>(null);
  const [selectedAnalysis, setSelectedAnalysis] = useState<Analysis | null>(null);
  const [docPollingId, setDocPollingId] = useState<string | null>(null);
  const [collectionPollingId, setCollectionPollingId] = useState<string | null>(null);
  const [currentAnalysisType, setCurrentAnalysisType] = useState<AnalysisType | null>(null);

  // Estado para análisis personalizado
  const [isCustomAnalysisOpen, setIsCustomAnalysisOpen] = useState(false);

  // Estado para el historial de análisis
  const [savedAnalyses, setSavedAnalyses] = useState([]);

  // Estados para el progreso del análisis
  const [analysisProgress, setAnalysisProgress] = useState<number | null>(null);
  const [analysisText, setAnalysisText] = useState<string>("");

  // Estados para procesamiento de grafos de conocimiento
  const [isProcessingKnowledgeGraph, setIsProcessingKnowledgeGraph] = useState(false);

  // Estado para el diálogo de configuración de grafo
  const [isAnthroDialogOpen, setIsAnthroDialogOpen] = useState(false);
  const [isDatasetDialogOpen, setIsDatasetDialogOpen] = useState(false);
  const [processingDocumentName, setProcessingDocumentName] = useState<string | null>(null);
  const [processingTopic, setProcessingTopic] = useState<string | null>(null);
  const [processingWorkspaceId, setProcessingWorkspaceId] = useState<string | null>(null);
  const [isChatOpen, setIsChatOpen] = useState(false);

  const resolvedCollectionName = collectionDataState?.display_name || collectionName || topic;

  const fetchPageData = useCallback(async () => {
    setIsLoading(true);
    try {
      const commonParams = { topic: topic, ...(workspaceId && { workspace_id: workspaceId }) };
      const [docsRes, analysesRes, collectionRes] = await Promise.all([
        apiClient.get('/api/documents/list-documents', { params: commonParams }),
        apiClient.post('/api/get-saved-analyses', commonParams),
        apiClient.get(`/api/collections/${topic}/details`, { params: workspaceId ? { workspace_id: workspaceId } : {} })
      ]);

      const serverDocuments = docsRes.data.map((doc: Document) => ({
    ...doc,
    id: doc.id || `${doc.file_name}-${doc.topic}` // Ensure unique ID
  }));

      const savedAnalysesData = analysesRes.data;
      const collectionData = collectionRes.data;
      setCollectionDataState(collectionData);

      setDocuments(prevDocs => {
        // Filtramos los placeholders que aún están pendientes o procesando
        const pendingPlaceholders = prevDocs.filter(
          p => p.document_type === 'placeholder' && !serverDocuments.some((d: Document) => d.file_name === p.file_name)
        );
        // Combinamos los documentos del servidor con los placeholders que aún no han terminado
        return [...pendingPlaceholders, ...serverDocuments];
      });

      setSavedAnalyses(savedAnalysesData);
      let desc = collectionData.description;
      console.log('🔍 DEBUG collectionData.description:', desc, 'typeof:', typeof desc);
      if (typeof desc !== 'string') {
        // Si es un objeto, intentar obtener la propiedad description como string
        if (desc && typeof desc === 'object' && 'description' in desc) {
          desc = String(desc.description);
        } else {
          desc = JSON.stringify(desc);
        }
      }
      console.log('🔍 DEBUG desc final:', desc, 'typeof:', typeof desc);
      setCollectionDescription(desc || null);
      // Cargar subcolecciones directas (hijos) para mostrar como "carpetas"
      try {
        const parentId = collectionData.id;
        const params: any = { parent_id: parentId };
        if (workspaceId) params.workspace_id = workspaceId;
        const childrenRes = await apiClient.get('/api/collections/children', { params });
        const topChildren = childrenRes.data || [];
        setSubcollections(topChildren);
      } catch (e) {
        console.error('No se pudieron cargar subcolecciones', e);
      }

    } catch (error) {
      toast.error('Error al cargar los datos de la colección.');
      console.error(error);
    } finally {
      setIsLoading(false);
    }
  }, [topic, workspaceId]);

  // WebSocket para actualizaciones en tiempo real
  const onTitleUpdated = (message: WebSocketMessage) => {
    if (!message || !message.file_name) {
      console.error("Received undefined message or file_name in onTitleUpdated", message);
      return;
    }
    setDocuments(prevDocs =>
      prevDocs.map(doc =>
        doc.file_name === message.file_name ? { ...doc, title: message.new_title } : doc
      )
    );
  };

  const onTitleUpdatedRef = useRef(onTitleUpdated);
  useEffect(() => {
    onTitleUpdatedRef.current = onTitleUpdated;
  });

  const onTitleExtractionCompleted = useCallback((data: { updated_count: number; total_processed: number; message: string }) => {
    if (!data) {
      console.error("Received undefined data in onTitleExtractionCompleted", data);
      return;
    }
    toast.success(data.message || `Extracción de títulos completada.`);
  }, []);

  const onUploadStarted = useCallback((message: WebSocketMessage) => {
    // Manejado de forma global por TaskContext
  }, []);

  const onUploadProgress = useCallback((data: any) => {
    // Manejado de forma global por TaskContext
  }, []);

  const onUploadCompleted = useCallback((data: { task_id: string; message: string; }) => {
    if (!data || !data.task_id) {
      console.error("Received undefined data or task_id in onUploadCompleted", data);
      return;
    }
    toast.success(data.message || 'Subida completada.');
    fetchPageData();
  }, [fetchPageData]);

  const onUploadFailed = useCallback((data: { task_id: string; error_message: string; }) => {
    if (!data || !data.task_id) {
      console.error("Received undefined data or task_id in onUploadFailed", data);
      return;
    }
    toast.error(data.error_message || 'Falló la subida de archivos.');
    fetchPageData(); // Recargar para limpiar
  }, [fetchPageData]);

  const onDocumentProcessingStarted = useCallback((message: WebSocketMessage) => {
    if (!message || !message.file_name) {
      console.error("Received undefined message or file_name in onDocumentProcessingStarted", message);
      return;
    }
    setDocuments(prevDocs => {
      const docIndex = prevDocs.findIndex(d => d.file_name === message.file_name && d.document_type === 'placeholder');

      if (docIndex !== -1) {
        // Si ya existe un placeholder, actualízalo a "Procesando"
        const newDocs = [...prevDocs];
        newDocs[docIndex] = { ...prevDocs[docIndex], status: 'processing' as const, title: 'Procesando...' };
        return newDocs;
      } else {
        // Si no existe (por una condición de carrera), créalo ahora
        const newPlaceholder: Document = {
          id: `placeholder-${message.file_name}-${Date.now()}`,
          file_name: message.file_name,
          topic: topic,
          status: 'processing' as const,
          title: 'Procesando...',
          author: '-',
          created_at: new Date().toISOString(),
          document_type: 'placeholder' as const,
        };
        return [newPlaceholder, ...prevDocs];
      }
    });
  }, [topic]);

  const onDocumentProcessingCompleted = useCallback((message: WebSocketMessage) => {
    if (!message || !message.file_name) {
      console.error("Received undefined message or file_name in onDocumentProcessingCompleted", message);
      return;
    }
    toast.success(`"${message.file_name}" procesado con éxito.`);
    // Simplemente recargamos los datos. La nueva lógica en fetchPageData se encargará
    // de reemplazar el placeholder con el documento real sin afectar a los demás.
    fetchPageData();
  }, [fetchPageData]);

  const onDocumentProcessingFailed = useCallback((message: WebSocketMessage) => {
    if (!message || !message.file_name) {
      console.error("Received undefined message or file_name in onDocumentProcessingFailed", message);
      return;
    }
    toast.error(`Error procesando "${message.file_name}"`, { description: message.error });
    // Actualizamos el placeholder a un estado de error
    setDocuments(prevDocs => prevDocs.map(doc =>
      doc.file_name === message.file_name ? { ...doc, status: 'failed', title: 'Error de procesamiento' } : doc
    ));
  }, []);

  const onKnowledgeGraphProgress = useCallback((data: any) => {
    if (!data) return;

    setAnalysisProgress(data.progress_percent);
    setAnalysisText(data.message);

    if (data.is_complete || data.has_error) {
      setIsProcessingKnowledgeGraph(false);
      // Limpiar el progreso después de un momento
      setTimeout(() => {
        setAnalysisProgress(null);
        setAnalysisText("");
      }, 3000);

      if (data.is_complete) {
        toast.success("Procesamiento de grafo completado");
        fetchPageData();
      } else {
        toast.error(`Error en procesamiento de grafo: ${data.error}`);
      }
    } else {
      setIsProcessingKnowledgeGraph(true);
    }
  }, [fetchPageData]);





  useEffect(() => {
    const handleWebSocketMessage = (message: WebSocketMessage) => {
      console.log("WebSocket message received:", message); // Log para depuración
      if (!message) return;

      switch (message.type) {
        case 'title_updated':
          onTitleUpdatedRef.current(message);
          break;
        case 'title_extraction_completed':
          onTitleExtractionCompleted(message.data || message);
          break;
        case 'upload_started':
          onUploadStarted(message);
          break;
        case 'upload_progress':
          onUploadProgress(message.data || message);
          break;
        case 'upload_completed':
          onUploadCompleted(message.data || message);
          break;
        case 'upload_failed':
          onUploadFailed(message.data || message);
          break;
        case 'document_processing_started':
          onDocumentProcessingStarted(message.data || message);
          break;
        case 'document_processing_completed':
          onDocumentProcessingCompleted(message.data || message);
          break;
        case 'document_processing_failed':
          onDocumentProcessingFailed(message.data || message);
          break;
        case 'knowledge_graph_progress':
          onKnowledgeGraphProgress(message.data || message);
          break;
      }
    };

    const unregister = registerMessageHandler(handleWebSocketMessage);
    return unregister;
  }, [
    registerMessageHandler,
    onDocumentProcessingCompleted,
    onDocumentProcessingFailed,
    onDocumentProcessingStarted,
    onTitleExtractionCompleted,
    onUploadCompleted,
    onUploadFailed,
    onUploadProgress,
    onUploadStarted,
    onKnowledgeGraphProgress,
  ]);

  useEffect(() => {
    fetchPageData();
  }, [fetchPageData]);

  // --- Handlers de Análisis ---

  const handleAnalyzeDocument = useCallback(async (doc: Document) => {
    if (docPollingId || collectionPollingId) { toast.info("Ya hay un análisis en progreso."); return; }
    setDocumentToAnalyze(doc);
    setCurrentAnalysisType('document');
    try {
      const response = await apiClient.post('/api/start-document-analysis', { file_name: doc.file_name, ...(workspaceId && { workspace_id: workspaceId }) });
      const taskId = response.data.task_id;
      setDocPollingId(taskId);
      addAnalysisTask({
        task_id: taskId,
        phase: 'initializing',
        message: `Iniciando análisis de "${doc.file_name}"...`,
        progress_percent: 0,
        is_complete: false,
        has_error: false,
        file_name: doc.file_name,
        topic: topic,
        type: 'document'
      });
      toast.info(`Análisis para "${doc.file_name}" iniciado.`);
    } catch (error) { toast.error("No se pudo iniciar el análisis del documento."); }
  }, [docPollingId, collectionPollingId, workspaceId, topic, addAnalysisTask]);

  const handleSummarizeDocument = useCallback(async (doc: Document) => {
    if (docPollingId || collectionPollingId) { toast.info("Ya hay un análisis o resumen en progreso."); return; }
    setDocumentToAnalyze(doc);
    setCurrentAnalysisType('document_summary' as any);
    try {
      const response = await apiClient.post('/api/start-document-summary', { file_name: doc.file_name, ...(workspaceId && { workspace_id: workspaceId }) });
      const taskId = response.data.task_id;
      setDocPollingId(taskId);
      addAnalysisTask({
        task_id: taskId,
        phase: 'initializing',
        message: `Iniciando resumen de "${doc.file_name}"...`,
        progress_percent: 0,
        is_complete: false,
        has_error: false,
        file_name: doc.file_name,
        topic: topic,
        type: 'document'
      });
      toast.info(`Generación de resumen para "${doc.file_name}" iniciada.`);
    } catch (error) { toast.error("No se pudo iniciar el resumen del documento."); }
  }, [docPollingId, collectionPollingId, workspaceId, topic, addAnalysisTask]);

  const handleAnalyzeCollection = async () => {
    if (docPollingId || collectionPollingId) { toast.info("Ya hay un análisis en progreso."); return; }
    setCurrentAnalysisType('collection');
    try {
      const response = await apiClient.post('/api/start-collection-analysis', { topic, ...(workspaceId && { workspace_id: workspaceId }) });
      const taskId = response.data.task_id;
      setCollectionPollingId(taskId);
      addAnalysisTask({
        task_id: taskId,
        phase: 'initializing',
        message: `Iniciando análisis de la colección "${resolvedCollectionName}"...`,
        progress_percent: 0,
        is_complete: false,
        has_error: false,
        topic: topic,
        type: 'collection'
      });
      toast.info(`Análisis de la colección "${resolvedCollectionName}" iniciado.`);
    } catch (error) { toast.error("No se pudo iniciar el análisis de la colección."); }
  };

  // --- Polling para Análisis de Documento ---
  useEffect(() => {
    if (!docPollingId) return;

    const docName = documentToAnalyze?.file_name || 'el documento';
    setAnalysisText(currentAnalysisType === 'document_summary' ? `Generando resumen de ${docName}...` : `Analizando ${docName}...`);
    setAnalysisProgress(null);

    const poller = setInterval(async () => {
      try {
        const response = await apiClient.get(`/api/get-analysis-result/${docPollingId}`);
        const { status, result, error, progress } = response.data;

        if (progress !== undefined) {
          setAnalysisProgress(progress);
        }

        if (status === 'completed') {
          clearInterval(poller);
          setDocPollingId(null);

          const newAnalysis: Analysis = {
            id: docPollingId,
            type: currentAnalysisType === 'document_summary' ? ('document_summary' as any) : 'document',
            title: currentAnalysisType === 'document_summary'
              ? `Resumen de: ${documentToAnalyze?.file_name || "Documento"}`
              : `Análisis: ${documentToAnalyze?.file_name || "Documento"}`,
            created_at: new Date().toISOString(),
            result: result,
            full_data: result,
            file_name: documentToAnalyze?.file_name,
          };

          setSelectedAnalysis(newAnalysis);
          toast.success(currentAnalysisType === 'document_summary' ? "¡Resumen de documento completado!" : "¡Análisis de documento completado!");
          fetchPageData();
          setAnalysisProgress(null);
        } else if (status === 'failed') {
          clearInterval(poller); setDocPollingId(null); toast.error((currentAnalysisType === 'document_summary' ? "El resumen" : "El análisis") + " del documento falló: " + error);
          setAnalysisProgress(null);
        }
      } catch (err) { clearInterval(poller); setDocPollingId(null); toast.error("Error al consultar el resultado."); setAnalysisProgress(null); }
    }, 5000);
    return () => clearInterval(poller);
  }, [docPollingId, fetchPageData, documentToAnalyze, currentAnalysisType]);

  // --- Polling para Análisis de Colección ---
  useEffect(() => {
    if (!collectionPollingId) return;

    let currentAnalysisText = `Analizando la colección "${resolvedCollectionName}"...`;
    setAnalysisText(currentAnalysisText);
    setAnalysisProgress(null);

    const poller = setInterval(async () => {
      try {
        const response = await apiClient.get(`/api/get-analysis-result/${collectionPollingId}`);
        const { status, result, error, progress } = response.data;

        if (progress !== undefined) {
          setAnalysisProgress(progress);
        }

        if (status === 'completed') {
          clearInterval(poller);
          setCollectionPollingId(null);

          const analysisType = result?.analysis_metadata?.analysis_type || currentAnalysisType || 'collection';
          let title = `Análisis de Colección: ${resolvedCollectionName}`;
          if (analysisType === 'semantic_summary') {
            title = `Resumen Semántico: ${resolvedCollectionName}`;
            toast.success("¡Resumen semántico completado!");
          } else if (analysisType === 'knowledge_graph_analysis') {
            title = `Análisis de Grafo: ${resolvedCollectionName}`;
            toast.success("¡Análisis de grafo de conocimiento completado!");
          } else {
            toast.success("¡Análisis de colección completado!");
          }

          const newAnalysis: Analysis = {
            id: collectionPollingId,
            type: analysisType,
            title: title,
            created_at: new Date().toISOString(),
            result: result,
            full_data: result,
          };

          setSelectedAnalysis(newAnalysis);

          fetchPageData();
          setAnalysisProgress(null);
        } else if (status === 'failed') {
          clearInterval(poller); setCollectionPollingId(null); toast.error("El análisis de la colección falló: " + error);
          setAnalysisProgress(null);
        }
      } catch (err) { clearInterval(poller); setCollectionPollingId(null); toast.error("Error al consultar el análisis."); setAnalysisProgress(null); }
    }, 5000);
    return () => clearInterval(poller);
  }, [collectionPollingId, fetchPageData, resolvedCollectionName, currentAnalysisType]);

  // --- Handler para Extraer Títulos de la Colección ---
  const handleExtractTitles = async () => {
    if (docPollingId || collectionPollingId) { toast.info("Ya hay un análisis en progreso."); return; }
    try {
      const response = await apiClient.post('/api/documents/extract-title', { topic, ...(workspaceId && { workspace_id: workspaceId }) });
      toast.info(`Extracción de títulos para la colección "${resolvedCollectionName}" iniciada.`);
    } catch (error) { toast.error("No se pudo iniciar la extracción de títulos."); }
  };

  // --- Handler para Extraer Título de un Documento Individual ---
  const handleExtractTitleForDocument = useCallback(async (doc: Document) => {
    if (docPollingId || collectionPollingId) { toast.info("Ya hay un análisis en progreso."); return; }
    try {
      const response = await apiClient.post('/api/documents/extract-title', { file_name: doc.file_name, ...(workspaceId && { workspace_id: workspaceId }) });
      toast.info(`Extracción de título para "${doc.file_name}" iniciada.`);
    } catch (error) { toast.error(`No se pudo iniciar la extracción de título para "${doc.file_name}".`); }
  }, [docPollingId, collectionPollingId, workspaceId]);

  // --- Handler para Resumen Semántico de la Colección ---
  const handleSemanticSummary = async () => {
    if (docPollingId || collectionPollingId) { toast.info("Ya hay un análisis en progreso."); return; }
    setCurrentAnalysisType('semantic_summary');
    try {
      const response = await apiClient.post('/api/start-semantic-summary', { topic, ...(workspaceId && { workspace_id: workspaceId }) });
      const taskId = response.data.task_id;
      setCollectionPollingId(taskId);
      addAnalysisTask({
        task_id: taskId,
        phase: 'initializing',
        message: `Generando resumen semántico de "${resolvedCollectionName}"...`,
        progress_percent: 0,
        is_complete: false,
        has_error: false,
        topic: topic,
        type: 'analysis'
      });
      toast.info(`Resumen semántico de la colección "${resolvedCollectionName}" iniciado.`);
    } catch (error) { toast.error("No se pudo iniciar el resumen semántico de la colección."); }
  };

  // --- Handler para Procesar Grafos de Conocimiento ---
  const handleProcessKnowledgeGraph = () => {
    console.log('🔍 handleProcessKnowledgeGraph called with:', { topic, workspaceId });
    if (isProcessingKnowledgeGraph) {
      toast.info("Ya hay un procesamiento de grafo en progreso.");
      return;
    }
    setProcessingTopic(topic);
    setProcessingWorkspaceId(workspaceId || null);
    setProcessingDocumentName(null);
    setIsDatasetDialogOpen(true);
  };

  // --- Handler para Procesar un Documento Individual a Grafo ---
  const handleProcessDocumentToGraph = useCallback((doc: Document) => {
    if (isProcessingKnowledgeGraph) {
      toast.info("Ya hay un procesamiento de grafo en progreso.");
      return;
    }
    setProcessingTopic(topic);
    setProcessingWorkspaceId(workspaceId || null);
    setProcessingDocumentName(doc.file_name);
    setIsDatasetDialogOpen(true);
  }, [isProcessingKnowledgeGraph, topic, workspaceId]);

  // --- Handler para Procesar Grafo Antropológico (1:N) ---
  const handleProcessAnthropologicalGraph = () => {
    if (isProcessingKnowledgeGraph) {
      toast.info("Ya hay un procesamiento de grafo en progreso.");
      return;
    }
    setProcessingTopic(topic);
    setProcessingWorkspaceId(workspaceId || null);
    setIsAnthroDialogOpen(true);
  };
  const handleConfirmAnthropologicalProcess = async (data: {
    theoreticalFramework: string;
    researchQuestion: string;
    hypothesis: string;
    datasetName: string;
    topic?: string;
    workspaceId?: string;
  }) => {
    setIsProcessingKnowledgeGraph(true);
    const toastId = toast.loading(`Iniciando procesamiento antropológico para "${data.datasetName}"...`);

    const tempTaskId = `temp-${Date.now()}`;
    try {
      addAnalysisTask({
        task_id: tempTaskId,
        phase: 'initializing',
        message: 'Iniciando codificación etnográfica...',
        progress_percent: 0,
        is_complete: false,
        has_error: false,
        processing_mode: 'anthropological',
        topic: data.topic || undefined
      });

      const payload = {
        dataset_name: data.datasetName,
        theoretical_framework: data.theoreticalFramework,
        research_question: data.researchQuestion,
        hypothesis: data.hypothesis,
        topic: data.topic || undefined,
        workspace_id: data.workspaceId || undefined,
      };

      const response = await apiClient.post('/api/knowledge-graph/process-anthropologically', payload);
      if (response.data?.success) {
        const taskId = response.data?.data?.task_id;
        toast.success(
          "⚡ Análisis antropológico iniciado en segundo plano. Puedes continuar usando la plataforma normalmente.",
          { id: toastId, duration: 5000 }
        );
        updateAnalysisTask(tempTaskId, {
          phase: 'processing',
          is_complete: false,
          progress_percent: 15,
          message: 'Análisis antropológico en ejecución en segundo plano'
        });

        if (taskId) {
          const pollInterval = setInterval(async () => {
            try {
              const statusRes = await apiClient.get(`/api/knowledge-graph/progress/${taskId}`);
              if (statusRes.data?.success && statusRes.data?.data) {
                const prog = statusRes.data.data;
                updateAnalysisTask(tempTaskId, {
                  phase: prog.phase,
                  is_complete: prog.is_complete,
                  progress_percent: prog.progress_percent,
                  message: prog.message
                });

                if (prog.is_complete) {
                  clearInterval(pollInterval);
                  toast.success("🎉 Grafo antropológico completado y persistido en Neo4j con éxito.");
                } else if (prog.has_error) {
                  clearInterval(pollInterval);
                  toast.error(`❌ Error en procesamiento antropológico: ${prog.error}`);
                }
              }
            } catch (err) {
              console.error("Error al verificar progreso antropológico:", err);
            }
          }, 3000);
        }
      } else {
        throw new Error(response.data?.error || 'Respuesta sin éxito del servidor');
      }
    } catch (error) {
      console.error(error);
      toast.error("Error al iniciar el procesamiento antropológico.", { id: toastId });
      removeUploadTask(tempTaskId);
    } finally {
      setIsProcessingKnowledgeGraph(false);
    }
  };

  const handleConfirmProcessGraph = async (
    datasetName: string,
    mode: GraphProcessingMode,
    anthroOptions?: AnthropologicalModeOptions
  ) => {
    setIsProcessingKnowledgeGraph(true);
    const modeLabel =
      mode === 'hybrid'
        ? 'Estándar'
        : mode === 'conceptual'
          ? 'Conceptual'
          : 'Codificación y categorización';
    const targetLabel = processingDocumentName
      ? `el documento "${processingDocumentName}"`
      : processingTopic
        ? `"${processingTopic}"`
        : 'la colección';

    const toastId = toast.loading(
      `Procesando grafo de conocimiento para ${targetLabel} (Modo: ${modeLabel})...`
    );

    try {
      // Inicializar tarea localmente para feedback inmediato
      const tempTaskId = `temp-${Date.now()}`;
      addAnalysisTask({
        task_id: tempTaskId,
        phase: 'initializing',
        message: 'Iniciando procesamiento...',
        progress_percent: 0,
        is_complete: false,
        has_error: false,
        processing_mode: mode,
        topic: processingTopic || undefined,
        type: 'graph'
      });

      // Determinar qué endpoint usar basado en el modo
      if (mode === 'anthropological') {
        const response = await apiClient.post('/api/knowledge-graph/process-anthropological', {
          workspace_id: processingWorkspaceId || undefined,
          topic: processingTopic || undefined,
          document_name: processingDocumentName || undefined,
          dataset_name: datasetName,
          theoretical_framework: anthroOptions?.theoreticalFramework || 'Análisis cualitativo general',
          research_question: anthroOptions?.researchQuestion || undefined,
          hypothesis: anthroOptions?.hypothesis || undefined,
        });
        const realTaskId = response.data?.data?.task_id || response.data?.task_id;
        if (realTaskId) {
          updateAnalysisTask(tempTaskId, { task_id: realTaskId });
        }
      } else if (mode === 'conceptual') {
        // Modo Conceptual: Usar la herramienta de Procesamiento Conceptual
        const payload = {
          tool_name: "conceptual_processing",
          action: "process_documents",
          dataset_name: datasetName,  // Nombre para organizar el grafo
          topic: processingTopic || undefined,  // Nombre de la colección para filtrar documentos
          document_titles: processingDocumentName
            ? [processingDocumentName]
            : documents.map(doc => doc.file_name), // Pasa el documento individual o los títulos de la colección
          workspace_id: processingWorkspaceId || undefined,  // Workspace de la colección específica
          task_id: tempTaskId, // Pasar el ID temporal para seguimiento
          background: true     // Forzar ejecución en background
        };
        const response = await apiClient.post('/api/skills/run', payload);
        
        // Actualizar el ID de la tarea temporal con el real si viene en la respuesta
        if (response.data?.task_id) {
          updateAnalysisTask(tempTaskId, { task_id: response.data.task_id });
        }
      } else {
        // Modo Híbrido (Estándar): Llamar al endpoint optimizado
        const response = await apiClient.post('/api/knowledge-graph/process-knowledge-graph-optimized', {
          workspace_id: processingWorkspaceId || undefined,
          dataset_name: datasetName,
          topic: processingTopic || undefined,  // Filtrar por colección específica
          document_name: processingDocumentName || undefined, // Filtrar por documento individual si aplica
          force_reprocess: true
        });
        
        if (response.data?.task_id) {
          updateAnalysisTask(tempTaskId, { task_id: response.data.task_id });
        }
      }

      toast.success(
        `¡Creación de grafo iniciada!`,
        { id: toastId }
      );
    } catch (error) {
      console.error(error);
      toast.error("Error al iniciar el procesamiento del grafo.", { id: toastId });
    } finally {
      setProcessingDocumentName(null);
      setProcessingTopic(null);
      setProcessingWorkspaceId(null);
    }
  };

  // --- Handler para Análisis de Grafo de Conocimiento ---
  const handleKnowledgeGraphAnalysis = async () => {
    if (docPollingId || collectionPollingId) { toast.info("Ya hay un análisis en progreso."); return; }
    setCurrentAnalysisType('knowledge_graph_analysis');
    try {
      const response = await apiClient.post('/api/documents/start-knowledge-graph-analysis', { topic, ...(workspaceId && { workspace_id: workspaceId }) });
      const taskId = response.data.task_id;
      setCollectionPollingId(taskId);
      addAnalysisTask({
        task_id: taskId,
        phase: 'initializing',
        message: `Iniciando análisis de grafo para "${resolvedCollectionName}"...`,
        progress_percent: 0,
        is_complete: false,
        has_error: false,
        topic: topic,
        type: 'graph'
      });
      toast.info(`Análisis de Grafo de Conocimiento para la colección "${resolvedCollectionName}" iniciado.`);
    } catch (error) { toast.error("No se pudo iniciar el análisis de grafo de conocimiento."); }
  };

  const columns = useMemo(() => getColumns(
    (doc) => setDocumentToPreview(doc),
    (doc) => setDocumentToEdit(doc),
    (doc) => setDocumentToDelete(doc),
    handleAnalyzeDocument,
    (doc) => {
      setDocumentToShare(doc);
      setIsShareOpen(true);
    },
    handleExtractTitleForDocument,
    (doc) => {
      setDocumentToMove(doc);
      setIsMoveOpen(true);
    },
    handleSummarizeDocument,
    handleProcessDocumentToGraph
  ), [handleAnalyzeDocument, handleExtractTitleForDocument, handleSummarizeDocument, handleProcessDocumentToGraph]);

  const router = useRouter();

  if (isLoading) {
    return (
      <div className="flex h-[calc(100vh-200px)] w-full items-center justify-center">
        <div className="flex flex-col items-center gap-2">
          <Loader2 className="h-8 w-8 animate-spin text-primary" />
          <p className="text-muted-foreground">Cargando datos de la colección...</p>
        </div>
      </div>
    );
  }

  return (
    <>
      <div className="mb-4">
        <Button
          variant="ghost"
          onClick={() => router.push(backButtonHref)}
          className="px-2 py-1 text-sm text-muted-foreground hover:text-foreground"
        >
          <ArrowLeft className="mr-1 h-4 w-4" />
          {backButtonText}
        </Button>
      </div>
      <div className="flex flex-col sm:flex-row sm:justify-between sm:items-center mb-6 gap-4">
        <div className="flex items-center gap-2"> {/* New div for title and tooltip */}
          {resolvedCollectionName && <h1 className="text-2xl font-bold">{resolvedCollectionName}</h1>}
          {collectionDescription && (
            <TooltipProvider>
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button variant="ghost" size="icon" className="ml-1 h-6 w-6 text-muted-foreground">
                    <Info className="h-4 w-4" />
                  </Button>
                </TooltipTrigger>
                <TooltipContent className="max-w-xs">
                  <p>{collectionDescription}</p>
                </TooltipContent>
              </Tooltip>
            </TooltipProvider>
          )}
        </div>
        <div className="flex items-center gap-3 flex-wrap">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="outline" className="gap-2" disabled={!!docPollingId || !!collectionPollingId || isProcessingKnowledgeGraph}>
                <MoreHorizontal className="h-4 w-4" />
                <span className="hidden sm:inline">Acciones</span>
                <ChevronDown className="h-4 w-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-56">              
              <DropdownMenuItem onClick={() => setCreateDialogOpen(true)}>
                Crear subcolección
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => setIsChatOpen(true)}>

                <Brain className="mr-2 h-4 w-4 text-primary" />
                <span className="font-medium text-primary">Chatear con Colección</span>
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem onClick={() => setIsUploadOpen(true)}>
                <Upload className="mr-2 h-4 w-4" />
                <span>Subir Documentos</span>
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem onClick={handleAnalyzeCollection} disabled={!!docPollingId || !!collectionPollingId}>
                <ScanSearch className="mr-2 h-4 w-4" />
                <span>Analizar Colección</span>
              </DropdownMenuItem>
              <DropdownMenuItem onClick={handleSemanticSummary} disabled={!!docPollingId || !!collectionPollingId}>
                <ScanSearch className="mr-2 h-4 w-4" />
                <span>Resumen Semántico</span>
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => setIsCustomAnalysisOpen(true)} disabled={!!docPollingId || !!collectionPollingId}>
                <Sparkles className="mr-2 h-4 w-4" />
                <span>Análisis Personalizado</span>
              </DropdownMenuItem>

              <DropdownMenuItem onClick={handleExtractTitles} disabled={!!docPollingId || !!collectionPollingId}>
                <Text className="mr-2 h-4 w-4" />
                <span>Extraer Títulos</span>
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem onClick={handleProcessKnowledgeGraph} disabled={isProcessingKnowledgeGraph}>
                <Network className="mr-2 h-4 w-4" />
                <span>Crear Grafo</span>
              </DropdownMenuItem>
              <DropdownMenuItem onClick={handleProcessAnthropologicalGraph} disabled={isProcessingKnowledgeGraph}>
                <BookMarked className="mr-2 h-4 w-4 text-indigo-500" />
                <span className="font-medium text-indigo-600 dark:text-indigo-400">Codificación y categorización</span>
              </DropdownMenuItem>
              <DropdownMenuItem onClick={handleKnowledgeGraphAnalysis} disabled={!!docPollingId || !!collectionPollingId}>
                <Brain className="mr-2 h-4 w-4" />
                <span>Análisis de Grafo de Conocimiento</span>
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>





      <div className="space-y-6">
        {/* Componente de búsqueda */}
        <CollectionSearch
          topic={topic}
          accountId={user?.id || ''}
          workspaceId={workspaceId}
          onResultClick={(result) => {
            // Buscar el documento completo en la lista de documentos
            const doc = documents.find(d => d.file_name === result.file_name);
            if (doc) {
              setDocumentToPreview(doc);
              setHighlightText(result.content); // Establecer el texto a resaltar
            } else {
              toast.info(`Documento: ${result.file_name}`, {
                description: result.content.substring(0, 200) + '...'
              });
            }
          }}
        />

        <Card>
          <CardHeader>
            <CardTitle>Documentos en la Colección</CardTitle>
          </CardHeader>
          <CardContent>
            {isMobile ? (
              <div className="grid grid-cols-1 gap-4">
                {documents.map((document) => (
                  <DocumentCard
                    key={document.id}
                    document={document}
                    onPreview={(doc) => setDocumentToPreview(doc)}
                    onEdit={(doc) => setDocumentToEdit(doc)}
                    onDelete={(doc) => setDocumentToDelete(doc)}
                    onAnalyze={handleAnalyzeDocument}
                    onSummarize={handleSummarizeDocument}
                    onShare={(doc) => {
                      setDocumentToShare(doc);
                      setIsShareOpen(true);
                    }}
                    onExtractTitle={handleExtractTitleForDocument}
                    onMoveToCollection={(doc) => {
                      setDocumentToMove(doc);
                      setIsMoveOpen(true);
                    }}
                    onProcessGraph={handleProcessDocumentToGraph}
                  />
                ))}
              </div>
            ) : (
              <div className="overflow-x-auto w-full">
                <DataTable columns={columns} data={documents} />
              </div>
            )}
          </CardContent>
        </Card>

        {/* ── Subcolecciones ── */}
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <FolderKanban className="h-6 w-6 text-primary" />
              <h2 className="text-2xl font-bold tracking-tight">Subcolecciones</h2>
              {subcollections.length > 0 && (
                <span className="text-sm font-medium text-muted-foreground bg-muted px-2 py-0.5 rounded-full">
                  {subcollections.length}
                </span>
              )}
            </div>
            <Button
              variant="outline"
              size="sm"
              className="gap-2"
              onClick={() => setCreateDialogOpen(true)}
            >
              <FolderPlus className="h-4 w-4" />
              Nueva Subcolección
            </Button>
          </div>

          {subcollections.length > 0 ? (
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-3">
              {subcollections.map((sc) => (
                <CollectionDisplay
                  key={sc.id}
                  type="list"
                  workspaceId={workspaceId}
                  collection={{
                    topic: sc.topic || '',
                    name: sc.name || sc.topic || 'Sin nombre',
                    display_name: sc.display_name ?? null,
                    document_count: sc.document_count ?? 0,
                    subcollection_count: sc.subcollection_count ?? 0,
                    description: typeof sc.description === 'string' ? sc.description : (typeof (sc.description as any) === 'object' && sc.description !== null && 'description' in (sc.description as any) ? String((sc.description as any).description) : (sc.description ? JSON.stringify(sc.description) : 'Sin descripción')),
                    workspace_id: sc.workspace_id,
                    workspace_name: sc.workspace_name,
                    workspace_color: sc.workspace_color,
                    has_knowledge_graph: sc.has_knowledge_graph,
                  }}
                />
              ))}
            </div>
          ) : (
            <div className="text-center py-16 border-2 border-dashed border-border/40 rounded-[2rem] bg-card/20 backdrop-blur-sm">
              <div className="bg-primary/10 w-16 h-16 rounded-full flex items-center justify-center mx-auto mb-4">
                <FolderKanban className="h-8 w-8 text-primary/40" />
              </div>
              <h3 className="text-lg font-bold tracking-tight">Sin subcolecciones</h3>
              <p className="text-muted-foreground max-w-xs mx-auto mt-2 text-sm">
                Organiza los documentos creando subcolecciones dentro de esta colección.
              </p>
              <Button
                variant="outline"
                className="mt-4 gap-2"
                onClick={() => setCreateDialogOpen(true)}
              >
                <FolderPlus className="h-4 w-4" />
                Crear primera subcolección
              </Button>
            </div>
          )}
        </div>

        {/* ── Historial de Análisis ── */}
        <div className="space-y-4">
          <div className="flex items-center gap-3">
            <History className="h-6 w-6 text-primary" />
            <h2 className="text-2xl font-bold tracking-tight">Historial de Análisis</h2>
          </div>

          {savedAnalyses.length > 0 ? (
            <div className="grid gap-6 md:grid-cols-2 lg:grid-cols-3">
              {savedAnalyses.map((analysis: any) => {
                // Determinar el tipo de análisis
                let analysisType: AnalysisType = 'document';
                const fileName = analysis.file_name || '';
                const rawType = analysis.analysis_type || '';
                const displayName = analysis.result_payload?.analysis_metadata?.title || analysis.result_payload?.title || analysis.title || fileName;
                let icon = <FileText className="h-5 w-5 text-blue-500" />;
                let badgeColor = 'bg-blue-100 text-blue-800 border-blue-200';
                let typeLabel = 'Documento';

                if (fileName.startsWith('Resumen Semántico:') || rawType === 'semantic_summary' || rawType === 'semantic') {
                  analysisType = 'semantic_summary';
                  icon = <Brain className="h-5 w-5 text-indigo-500" />;
                  badgeColor = 'bg-indigo-100 text-indigo-800 border-indigo-200';
                  typeLabel = 'Resumen Semántico';
                } else if (rawType === 'document_summary') {
                  analysisType = 'document_summary' as any;
                  icon = <Sparkles className="h-5 w-5 text-teal-500" />;
                  badgeColor = 'bg-teal-100 text-teal-800 border-teal-200';
                  typeLabel = 'Resumen de Documento';
                } else if (fileName.startsWith('Colección:') || rawType === 'collection') {
                  analysisType = 'collection';
                  icon = <FolderKanban className="h-5 w-5 text-green-500" />;
                  badgeColor = 'bg-green-100 text-green-800 border-green-200';
                  typeLabel = 'Colección';
                } else if (fileName.startsWith('Análisis Personalizado:') || rawType === 'custom' || rawType === 'custom_analysis') {
                  analysisType = 'custom_analysis';
                  icon = <Sparkles className="h-5 w-5 text-purple-500" />;
                  badgeColor = 'bg-purple-100 text-purple-800 border-purple-200';
                  typeLabel = 'Personalizado';
                } else if (fileName.startsWith('Análisis de Grafo de Conocimiento:') || fileName.startsWith('Grafo de Conocimiento:') || rawType === 'knowledge_graph_analysis') {
                  analysisType = 'knowledge_graph_analysis';
                  icon = <Network className="h-5 w-5 text-cyan-500" />;
                  badgeColor = 'bg-cyan-100 text-cyan-800 border-cyan-200';
                  typeLabel = 'Grafo de Conocimiento';
                } else if (fileName.includes('Investigación') || fileName.includes('Desarrollo de Brecha') || rawType === 'gap_development' || rawType === 'deep_research') {
                  analysisType = 'gap_development';
                  icon = <Zap className="h-5 w-5 text-fuchsia-500" />;
                  badgeColor = 'bg-fuchsia-100 text-fuchsia-800 border-fuchsia-200';
                  typeLabel = 'Investigación Profunda';
                } else if (rawType === 'document') {
                  analysisType = 'document';
                  icon = <FileText className="h-5 w-5 text-blue-500" />;
                  badgeColor = 'bg-blue-100 text-blue-800 border-blue-200';
                  typeLabel = 'Documento';
                }

                // Obtener el resumen según el tipo
                let summary: any = '';
                if (analysis.result_payload?.collection_summary) {
                  summary = analysis.result_payload.collection_summary;
                } else if (analysis.result_payload?.resumen_semantico) {
                  summary = analysis.result_payload.resumen_semantico;
                } else if (analysis.result_payload?.executive_summary) {
                  summary = analysis.result_payload.executive_summary;
                } else if (analysis.result_payload?.resumen_ejecutivo) {
                  summary = analysis.result_payload.resumen_ejecutivo;
                } else if (analysis.result_payload?.general_analysis) {
                  summary = analysis.result_payload.general_analysis;
                } else if (analysis.result_payload?.kai_synthesis) {
                  summary = analysis.result_payload.kai_synthesis;
                } else if (analysis.result_payload?.graph_summary) {
                  summary = analysis.result_payload.graph_summary;
                } else if (analysis.result_payload?.analysis_result) {
                  summary = analysis.result_payload.analysis_result;
                } else if (analysis.result_payload?.report?.summary || analysis.result_payload?.summary) {
                  summary = analysis.result_payload?.report?.summary || analysis.result_payload?.summary;
                } else if (analysis.result_payload?.final_report) {
                  summary = typeof analysis.result_payload.final_report === 'string' ? analysis.result_payload.final_report.substring(0, 200) + '...' : analysis.result_payload.final_report;
                }
                
                if (typeof summary === 'object' && summary !== null) {
                  summary = summary.description || summary.resumen || JSON.stringify(summary).substring(0, 200) + '...';
                } else if (typeof summary !== 'string') {
                  summary = String(summary || '');
                }

                return (
                  <Card
                    key={analysis.id}
                    className="group relative cursor-pointer overflow-hidden border-border/40 bg-card/40 backdrop-blur-xl hover:bg-card/60 transition-all duration-500 rounded-[2rem] flex flex-col h-full shadow-sm hover:shadow-2xl hover:shadow-primary/5 hover:-translate-y-1"
                    onClick={() => {
                      let payload = analysis.result_payload || analysis.result || {};
                      if (typeof payload === 'string') {
                        try { payload = JSON.parse(payload); } catch (e) {}
                      }

                      const resolvedType = (rawType === 'custom' ? 'custom_analysis' : (rawType || analysisType));
                      const isDocSummary = (resolvedType === 'document_summary');
                      const newAnalysis: Analysis = {
                        id: analysis.id,
                        type: resolvedType,
                        title: isDocSummary ? `Resumen de: ${displayName}` : displayName,
                        created_at: analysis.created_at,
                        result: payload,
                        result_payload: payload,
                        full_data: payload,
                        file_name: fileName,
                      };
                      setSelectedAnalysis(newAnalysis);
                    }}
                  >
                    {/* Efecto de resplandor en el hover */}
                    <div className="absolute inset-0 bg-gradient-to-br from-primary/5 via-transparent to-transparent opacity-0 group-hover:opacity-100 transition-opacity duration-500" />

                    <CardHeader className="pb-3 relative z-10">
                      <div className="flex items-center justify-between mb-3">
                        <div className="p-3 rounded-2xl bg-background/50 border border-border/40 shadow-inner group-hover:scale-110 transition-transform duration-500">
                          {icon}
                        </div>
                        <div className={`text-[10px] font-bold uppercase tracking-wider px-3 py-1 rounded-full border-none ${badgeColor}`}>
                          {typeLabel}
                        </div>
                      </div>
                      <CardTitle className="text-lg font-bold line-clamp-2 group-hover:text-primary transition-colors leading-tight tracking-tight">
                        {displayName}
                      </CardTitle>
                    </CardHeader>
                    <CardContent className="flex-grow relative z-10">
                      <div className="text-xs text-muted-foreground/80 line-clamp-3 leading-relaxed font-medium">
                        {summary || 'Sin resumen disponible'}
                      </div>
                      <div className="mt-6 pt-4 border-t border-border/20 flex items-center justify-between text-[10px] font-bold text-muted-foreground/60 uppercase tracking-widest">
                        <div className="flex items-center gap-2">
                          <div className="w-1.5 h-1.5 rounded-full bg-primary/40" />
                          {new Date(analysis.created_at).toLocaleDateString('es-ES', {
                            year: 'numeric', month: 'short', day: 'numeric'
                          })}
                        </div>
                        <div className="flex items-center gap-1 group-hover:text-primary transition-colors">
                          <span>Detalles</span>
                          <ScanSearch className="h-3.5 w-3.5" />
                        </div>
                      </div>
                    </CardContent>
                  </Card>
                );
              })}
            </div>
          ) : (
            <div className="text-center py-24 border-2 border-dashed border-border/40 rounded-[2rem] bg-card/20 backdrop-blur-sm">
              <div className="bg-primary/10 w-20 h-20 rounded-full flex items-center justify-center mx-auto mb-6">
                <History className="h-10 w-10 text-primary/40" />
              </div>
              <h3 className="text-xl font-bold tracking-tight">No hay análisis guardados</h3>
              <p className="text-muted-foreground max-w-xs mx-auto mt-2">
                Los análisis que realices en esta colección aparecerán aquí.
              </p>
            </div>
          )}
        </div>
      </div>

      {/* Diálogos */}
      <UploadDocumentDialog
        isOpen={isUploadOpen}
        onOpenChange={setIsUploadOpen}
        onUploadSuccess={() => { /* WebSocket handles updates */ }}
        onUploadStart={handleUploadStart} // Conectamos la función para crear placeholders
        defaultTopic={topic}
        workspaceId={workspaceId}
      />
      <PreviewDocumentDialog
        isOpen={!!documentToPreview}
        onOpenChange={(open) => {
          if (!open) {
            setDocumentToPreview(null);
            setHighlightText(undefined);
          }
        }}
        document={documentToPreview}
        highlightText={highlightText}
      />
      <EditDocumentDialog isOpen={!!documentToEdit} onOpenChange={(open) => !open && setDocumentToEdit(null)} onUpdateSuccess={fetchPageData} document={documentToEdit} />
      <DeleteConfirmationDialog isOpen={!!documentToDelete} onOpenChange={(open) => !open && setDocumentToDelete(null)} onDeleteSuccess={fetchPageData} document={documentToDelete} />
      {selectedAnalysis && (() => {
        let payload = (selectedAnalysis as any).result_payload || (selectedAnalysis as any).result || {};
        if (typeof payload === 'string') {
          try { payload = JSON.parse(payload); } catch (e) {}
        }

        const metadata = (selectedAnalysis as any).metadata || payload.analysis_metadata || {};
        const report = payload.report || (selectedAnalysis as any).report || payload || {};

        const isDraft = selectedAnalysis.type === 'gap_development' && (
          payload.mode === 'draft' ||
          metadata.mode === 'draft' ||
          report.mode === 'draft' ||
          (selectedAnalysis as any).mode === 'draft'
        );

        if (isDraft) {
          return (
            <DraftDetailDialog
              analysis={selectedAnalysis}
              isOpen={!!selectedAnalysis}
              onOpenChange={(open) => !open && setSelectedAnalysis(null)}
            />
          );
        } else if (selectedAnalysis.type === 'gap_development' || selectedAnalysis.type === 'deep_research') {
          return (
            <DeepResearchDetailDialog
              analysis={selectedAnalysis}
              isOpen={!!selectedAnalysis}
              onOpenChange={(open) => !open && setSelectedAnalysis(null)}
            />
          );
        } else {
          return (
            <AnalysisDetailDialog
              analysis={selectedAnalysis}
              isOpen={!!selectedAnalysis}
              onOpenChange={(open) => !open && setSelectedAnalysis(null)}
            />
          );
        }
      })()}
      <ShareDocumentDialog isOpen={isShareOpen} onOpenChange={setIsShareOpen} onShareSuccess={fetchPageData} document={documentToShare} />
      <CustomAnalysisDialog
        isOpen={isCustomAnalysisOpen}
        onOpenChange={setIsCustomAnalysisOpen}
        topic={topic}
        workspaceId={workspaceId}
        onAnalysisStart={(taskId) => {
          setCollectionPollingId(taskId); // Usar el mismo polling para análisis de colección
          toast.info("Análisis personalizado iniciado. Esperando resultados...");
        }}
      />

      <DatasetNameDialog
        isOpen={isDatasetDialogOpen}
        onOpenChange={(open) => {
          setIsDatasetDialogOpen(open);
          if (!open) setProcessingDocumentName(null);
        }}
        onConfirm={handleConfirmProcessGraph}
        defaultTopic={processingTopic}
        documentName={processingDocumentName}
        workspaceId={processingWorkspaceId || undefined}
      />

      <AnthropologicalProcessDialog
        isOpen={isAnthroDialogOpen}
        onOpenChange={setIsAnthroDialogOpen}
        onConfirm={handleConfirmAnthropologicalProcess}
        defaultTopic={processingTopic}
        workspaceId={processingWorkspaceId || undefined}
      />

      <MoveToCollectionDialog
        isOpen={isMoveOpen}
        onOpenChange={setIsMoveOpen}
        document={documentToMove}
        onSuccess={fetchPageData}
        workspaceId={workspaceId}
      />

      <CollectionCreateDialog
        open={createDialogOpen}
        onOpenChange={setCreateDialogOpen}
        parentId={collectionDataState?.id}
        workspaceId={workspaceId}
        onCreated={fetchPageData}
      />

      <ContextualChat
        isOpen={isChatOpen}
        onClose={() => setIsChatOpen(false)}
        title={resolvedCollectionName}
        context={{
          type: 'collection',
          id: topic,
          snapshot: {
            name: resolvedCollectionName,
            document_count: documents.length,
            workspace_id: workspaceId
          }
        }}
      />
    </>
  );
}
