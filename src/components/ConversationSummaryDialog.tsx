'use client';

import React, { useState } from 'react';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { FileText, StickyNote, Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import apiClient from '@/lib/api';

interface ConversationSummaryDialogProps {
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  summary: string;
  workspaceId?: string | null;
}

export function ConversationSummaryDialog({
  isOpen,
  onOpenChange,
  title,
  summary,
  workspaceId,
}: ConversationSummaryDialogProps) {
  const [isSavingNote, setIsSavingNote] = useState(false);
  const [isSavingOnlyOffice, setIsSavingOnlyOffice] = useState(false);

  const handleSaveAsNote = async () => {
    if (!summary.trim() || isSavingNote) return;
    setIsSavingNote(true);
    const toastId = toast.loading('Guardando como nota...');
    try {
      await apiClient.post('/api/add-note', {
        title: `Resumen: ${title || 'Conversación'}`,
        content: summary,
        category: 'Resumen',
        workspace_id: workspaceId || undefined,
      });
      toast.success('Resumen guardado como nota.', { id: toastId });
    } catch (error: any) {
      console.error('Error guardando resumen como nota:', error);
      toast.error(error?.response?.data?.detail || 'No se pudo guardar la nota.', { id: toastId });
    } finally {
      setIsSavingNote(false);
    }
  };

  const handleSaveToOnlyOffice = async () => {
    if (!summary.trim() || isSavingOnlyOffice) return;
    setIsSavingOnlyOffice(true);
    const toastId = toast.loading('Guardando en la nube de OnlyOffice...');
    try {
      const formData = new FormData();
      formData.append('type', 'word');
      formData.append('name', `Resumen - ${title || 'Conversación'}`);
      formData.append('content', summary);
      if (workspaceId) {
        formData.append('workspace_id', workspaceId);
      }
      await apiClient.post('/api/onlyoffice/create', formData, {
        headers: { 'Content-Type': 'multipart/form-data' },
      });
      toast.success('Resumen guardado en OnlyOffice.', { id: toastId });
    } catch (error: any) {
      console.error('Error guardando resumen en OnlyOffice:', error);
      toast.error(error?.response?.data?.detail || 'No se pudo guardar en OnlyOffice.', { id: toastId });
    } finally {
      setIsSavingOnlyOffice(false);
    }
  };

  return (
    <Dialog open={isOpen} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[600px] max-h-[85vh] flex flex-col">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <FileText className="h-5 w-5 text-blue-500" />
            <span>Resumen de conversación</span>
          </DialogTitle>
          <DialogDescription className="truncate">
            {title || 'Conversación'} · Ya guardado para el grafo de conocimiento.
          </DialogDescription>
        </DialogHeader>

        <div className="flex-1 overflow-y-auto rounded-md border bg-muted/30 p-4 text-sm whitespace-pre-wrap leading-relaxed">
          {summary}
        </div>

        <DialogFooter className="flex flex-wrap items-center justify-between gap-2 sm:justify-between pt-2">
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleSaveAsNote}
              disabled={isSavingNote || isSavingOnlyOffice}
            >
              {isSavingNote ? (
                <Loader2 className="h-4 w-4 mr-1.5 animate-spin" />
              ) : (
                <StickyNote className="h-4 w-4 mr-1.5 text-amber-500" />
              )}
              Nota
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleSaveToOnlyOffice}
              disabled={isSavingOnlyOffice || isSavingNote}
            >
              {isSavingOnlyOffice ? (
                <Loader2 className="h-4 w-4 mr-1.5 animate-spin" />
              ) : (
                <FileText className="h-4 w-4 mr-1.5 text-blue-500" />
              )}
              OnlyOffice
            </Button>
          </div>
          <Button type="button" variant="secondary" size="sm" onClick={() => onOpenChange(false)}>
            Cerrar
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
