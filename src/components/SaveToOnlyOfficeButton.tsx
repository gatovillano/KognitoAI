'use client';

import React, { useState } from 'react';
import { Button } from '@/components/ui/button';
import { CloudUpload, Check, Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import apiClient from '@/lib/api';

/** Nombre de carpeta (en OnlyOffice) según el tipo de análisis. */
export function getAnalysisFolderName(type?: string | null, result?: any): string {
  switch (type) {
    case 'document': return 'Análisis de Documentos';
    case 'collection': return 'Análisis de Colecciones';
    case 'insight':
    case 'proactive_insight_manual':
    case 'neural_insight': return 'Insights';
    case 'code': return 'Análisis de Código';
    case 'semantic': return 'Análisis Semántico';
    case 'semantic_summary': return 'Resumen Semántico';
    case 'custom': return 'Análisis Personalizado';
    case 'knowledge_graph': return 'Grafo de Conocimiento';
    case 'note_analysis': return 'Análisis de Notas';
    case 'note_collection_analysis': return 'Análisis de Colecciones de Notas';
    case 'gap_development':
      return (result?.mode === 'draft') ? 'Documentos Borrador' : 'Investigación Profunda';
    case 'deep_research': return 'Investigación Profunda';
    case 'anthropological_deep_research': return 'Investigación Antropológica';
    case 'comprehensive_web_analysis': return 'Análisis Web Integral';
    default: return 'Análisis';
  }
}

/** Convierte cualquier valor (string/objeto/array) a markdown legible. */
export function valueToMarkdown(value: any, level = 2): string {
  if (value === null || value === undefined || value === '') return '';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  const humanize = (k: string) => k.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase());
  if (Array.isArray(value)) {
    return value
      .map((item) => {
        if (item === null || item === undefined) return '';
        if (typeof item === 'object') {
          const inline = Object.entries(item)
            .filter(([, v]) => v !== null && v !== undefined && v !== '' && typeof v !== 'object')
            .map(([k, v]) => `${humanize(k)}: ${v}`)
            .join(' — ');
          return `- ${inline || JSON.stringify(item)}`;
        }
        return `- ${item}`;
      })
      .filter(Boolean)
      .join('\n');
  }
  const hashes = '#'.repeat(Math.min(level, 4));
  return Object.entries(value)
    .map(([k, v]) => {
      const body = valueToMarkdown(v, level + 1);
      return body ? `${hashes} ${humanize(k)}\n${body}` : '';
    })
    .filter(Boolean)
    .join('\n\n');
}

interface SaveToOnlyOfficeButtonProps {
  title: string;
  /** Carpeta destino (nombre del tipo de análisis). */
  folderName: string;
  /** Contenido en markdown/texto, o un objeto que se convertirá a markdown. */
  content: any;
  workspaceId?: string | null;
  className?: string;
  size?: 'default' | 'sm' | 'lg' | 'icon';
  variant?: 'default' | 'outline' | 'ghost' | 'secondary';
}

export function SaveToOnlyOfficeButton({
  title,
  folderName,
  content,
  workspaceId,
  className,
  size = 'default',
  variant = 'outline',
}: SaveToOnlyOfficeButtonProps) {
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState<{ document_id: string; folder_path: string } | null>(null);

  const handleSave = async () => {
    if (saving) return;
    const markdown = valueToMarkdown(content).trim();
    if (!markdown) {
      toast.error('No hay contenido para guardar.');
      return;
    }
    setSaving(true);
    try {
      const resp = await apiClient.post('/api/onlyoffice/save-result', {
        title: title || folderName,
        content_markdown: markdown,
        folder_name: folderName,
        workspace_id: workspaceId || null,
      });
      setSaved({ document_id: resp.data.document_id, folder_path: resp.data.folder_path });
      toast.success(`Guardado en OnlyOffice › ${resp.data.folder_path}`);
    } catch (err: any) {
      console.error('Error guardando en OnlyOffice:', err);
      toast.error(err?.response?.data?.detail || 'No se pudo guardar en OnlyOffice.');
    } finally {
      setSaving(false);
    }
  };

  if (saved) {
    return (
      <Button
        type="button"
        size={size}
        variant="ghost"
        className={`gap-1.5 text-emerald-500 ${className || ''}`}
        onClick={() => window.open(`/documents?open=${encodeURIComponent(saved.document_id)}`, '_blank')}
        title={`Guardado en ${saved.folder_path}`}
      >
        <Check className="h-4 w-4" /> OnlyOffice
      </Button>
    );
  }

  return (
    <Button
      type="button"
      size={size}
      variant={variant}
      className={`gap-1.5 ${className || ''}`}
      disabled={saving}
      onClick={handleSave}
      title={`Guardar en OnlyOffice (carpeta "${folderName}")`}
    >
      {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <CloudUpload className="h-4 w-4" />}
      OnlyOffice
    </Button>
  );
}
