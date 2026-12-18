'use client';

import React, { useEffect, useState } from 'react';
import {
  File as FileIcon,
  FileCode,
  FileSpreadsheet,
  FileText,
  Image as ImageIcon,
  Presentation,
  X,
  ZoomIn,
} from 'lucide-react';
import { ChatAttachmentItem } from './types';

/**
 * Construye un data URL seguro a partir de image_base64 + mime_type.
 */
export function buildImageDataUrl(att: ChatAttachmentItem): string | null {
  const raw = att.image_base64?.trim();
  if (!raw) return null;
  if (raw.startsWith('data:')) return raw;
  const mime = att.mime_type || 'image/jpeg';
  return `data:${mime};base64,${raw}`;
}

/**
 * Formatea tamaño en bytes o cantidad de caracteres para subtítulos de documentos.
 */
function formatAttachmentSublabel(att: ChatAttachmentItem, badge: string): string {
  if (typeof att.size_bytes === 'number' && att.size_bytes > 0) {
    if (att.size_bytes < 1024) return `${badge} · ${att.size_bytes} B`;
    if (att.size_bytes < 1024 * 1024) return `${badge} · ${(att.size_bytes / 1024).toFixed(1)} KB`;
    return `${badge} · ${(att.size_bytes / (1024 * 1024)).toFixed(1)} MB`;
  }
  if (typeof att.chars === 'number' && att.chars > 0) {
    const k = att.chars >= 1000 ? `${(att.chars / 1000).toFixed(1)}k car.` : `${att.chars} car.`;
    return `${badge} · ${k}`;
  }
  return badge;
}

export interface DocumentIconMeta {
  Icon: React.ComponentType<{ className?: string }>;
  badge: string;
  iconBgClass: string;
  iconTextClass: string;
}

/**
 * Devuelve ícono y paleta de color según la extensión del documento.
 */
export function getDocumentIconMeta(filename: string, mimeType?: string): DocumentIconMeta {
  const lower = (filename || '').toLowerCase();
  const ext = lower.includes('.') ? lower.slice(lower.lastIndexOf('.') + 1) : '';
  const mime = (mimeType || '').toLowerCase();

  if (ext === 'pdf' || mime.includes('pdf')) {
    return {
      Icon: FileText,
      badge: 'PDF',
      iconBgClass: 'bg-red-500/15 border-red-500/25',
      iconTextClass: 'text-red-500',
    };
  }
  if (ext === 'doc' || ext === 'docx' || mime.includes('wordprocessingml') || mime.includes('msword')) {
    return {
      Icon: FileText,
      badge: ext ? ext.toUpperCase() : 'WORD',
      iconBgClass: 'bg-blue-500/15 border-blue-500/25',
      iconTextClass: 'text-blue-500',
    };
  }
  if (
    ext === 'xls' ||
    ext === 'xlsx' ||
    ext === 'csv' ||
    mime.includes('spreadsheet') ||
    mime.includes('excel') ||
    mime.includes('csv')
  ) {
    return {
      Icon: FileSpreadsheet,
      badge: ext ? ext.toUpperCase() : 'HOJA',
      iconBgClass: 'bg-emerald-500/15 border-emerald-500/25',
      iconTextClass: 'text-emerald-500',
    };
  }
  if (ext === 'ppt' || ext === 'pptx' || mime.includes('presentation') || mime.includes('powerpoint')) {
    return {
      Icon: Presentation,
      badge: ext ? ext.toUpperCase() : 'PPT',
      iconBgClass: 'bg-orange-500/15 border-orange-500/25',
      iconTextClass: 'text-orange-500',
    };
  }
  if (
    ['json', 'xml', 'yaml', 'yml', 'js', 'jsx', 'ts', 'tsx', 'py', 'html', 'css', 'sql'].includes(ext)
  ) {
    return {
      Icon: FileCode,
      badge: ext.toUpperCase(),
      iconBgClass: 'bg-violet-500/15 border-violet-500/25',
      iconTextClass: 'text-violet-500',
    };
  }
  if (ext === 'md' || ext === 'txt' || mime.startsWith('text/')) {
    return {
      Icon: FileText,
      badge: ext ? ext.toUpperCase() : 'TXT',
      iconBgClass: 'bg-sky-500/15 border-sky-500/25',
      iconTextClass: 'text-sky-500',
    };
  }
  return {
    Icon: FileIcon,
    badge: ext ? ext.toUpperCase().slice(0, 6) : 'DOC',
    iconBgClass: 'bg-primary/15 border-primary/25',
    iconTextClass: 'text-primary',
  };
}

const LEGACY_TAG_LINE_RE = /^\[((?:(?:🖼️|📎)\s+[^,\]]+)(?:,\s*(?:🖼️|📎)\s+[^,\]]+)*)\]$/;

/**
 * Extrae o limpia la línea legacy `[🖼️ foto.png, 📎 informe.pdf]` del contenido textual.
 * - Si el mensaje ya trae `attachments` estructurados, elimina la línea redundante.
 * - Si es un mensaje antiguo sin `attachments`, reconstruye ítems para mostrar sus íconos.
 */
export function parseMessageAttachments(
  content: string,
  attachments?: ChatAttachmentItem[] | null
): { cleanContent: string; attachments: ChatAttachmentItem[] } {
  const structured = Array.isArray(attachments) ? attachments.filter(Boolean) : [];
  const raw = content || '';
  const lines = raw.split('\n');
  const legacyParsed: ChatAttachmentItem[] = [];
  const keptLines: string[] = [];

  for (let i = 0; i < lines.length; i++) {
    const trimmed = lines[i].trim();
    const match = trimmed.match(LEGACY_TAG_LINE_RE);
    if (match) {
      const parts = match[1].split(/,\s*(?=🖼️|📎)/);
      parts.forEach((part, idx) => {
        const cleanPart = part.trim();
        if (cleanPart.startsWith('🖼️')) {
          legacyParsed.push({
            id: `legacy-img-${i}-${idx}`,
            kind: 'image',
            filename: cleanPart.replace(/^🖼️\s*/, '').trim() || 'imagen',
          });
        } else if (cleanPart.startsWith('📎')) {
          legacyParsed.push({
            id: `legacy-doc-${i}-${idx}`,
            kind: 'document',
            filename: cleanPart.replace(/^📎\s*/, '').trim() || 'documento',
          });
        }
      });
    } else {
      keptLines.push(lines[i]);
    }
  }

  const resolvedAttachments = structured.length > 0 ? structured : legacyParsed;
  const cleanContent = keptLines.join('\n').trim();
  return { cleanContent, attachments: resolvedAttachments };
}

interface ImageLightboxProps {
  src: string;
  filename: string;
  onClose: () => void;
}

function ImageLightbox({ src, filename, onClose }: ImageLightboxProps) {
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 backdrop-blur-xs p-4"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label={filename}
    >
      <div
        className="relative max-w-[90vw] max-h-[90vh] flex flex-col items-center gap-2"
        onClick={(e) => e.stopPropagation()}
      >
        <button
          type="button"
          onClick={onClose}
          title="Cerrar vista previa"
          className="absolute -top-3 -right-3 z-10 h-8 w-8 rounded-full bg-background/95 text-foreground border border-border shadow-md flex items-center justify-center hover:bg-background transition"
        >
          <X className="h-4 w-4" />
        </button>
        <img
          src={src}
          alt={filename}
          className="max-w-[88vw] max-h-[82vh] rounded-xl object-contain shadow-2xl border border-white/15 bg-black/40"
        />
        <span className="text-xs text-white/85 bg-black/50 px-3 py-1 rounded-full max-w-[80vw] truncate">
          {filename}
        </span>
      </div>
    </div>
  );
}

interface ComposerAttachmentsBarProps {
  attachments: ChatAttachmentItem[];
  onRemove: (id: string) => void;
  compact?: boolean;
}

/**
 * Barra de previsualización de adjuntos pendientes antes de enviar (estilo chat IA).
 */
export function ComposerAttachmentsBar({
  attachments,
  onRemove,
  compact = false,
}: ComposerAttachmentsBarProps) {
  const [lightbox, setLightbox] = useState<{ src: string; filename: string } | null>(null);

  if (attachments.length === 0) return null;

  return (
    <>
      <div className={`flex flex-wrap items-center ${compact ? 'gap-1.5' : 'gap-2'}`}>
        {attachments.map((att) => {
          const imgSrc = att.kind === 'image' ? buildImageDataUrl(att) : null;
          if (att.kind === 'image' && imgSrc) {
            return (
              <div
                key={att.id}
                className={`group relative shrink-0 rounded-xl border border-border/70 bg-muted/40 overflow-hidden shadow-xs ${
                  compact ? 'h-14 w-14' : 'h-16 w-16'
                }`}
                title={att.filename}
              >
                <button
                  type="button"
                  onClick={() => setLightbox({ src: imgSrc, filename: att.filename })}
                  className="block h-full w-full cursor-zoom-in"
                >
                  <img
                    src={imgSrc}
                    alt={att.filename}
                    className="h-full w-full object-cover transition-transform duration-150 group-hover:scale-105"
                  />
                </button>
                <button
                  type="button"
                  onClick={() => onRemove(att.id)}
                  title="Quitar imagen"
                  className="absolute top-1 right-1 h-4 w-4 rounded-full bg-black/75 text-white flex items-center justify-center hover:bg-black transition shadow"
                >
                  <X className="h-2.5 w-2.5" />
                </button>
              </div>
            );
          }

          const meta = getDocumentIconMeta(att.filename, att.mime_type);
          const DocIcon = meta.Icon;
          return (
            <div
              key={att.id}
              className={`group relative inline-flex items-center gap-2 rounded-xl border border-border/70 bg-muted/50 shadow-xs ${
                compact ? 'px-2 py-1.5 max-w-[190px]' : 'px-2.5 py-1.5 max-w-[230px]'
              }`}
              title={att.filename}
            >
              <div
                className={`shrink-0 rounded-lg border flex items-center justify-center ${meta.iconBgClass} ${
                  compact ? 'h-7 w-7' : 'h-8 w-8'
                }`}
              >
                <DocIcon className={`${compact ? 'h-3.5 w-3.5' : 'h-4 w-4'} ${meta.iconTextClass}`} />
              </div>
              <div className="min-w-0 flex-1 pr-1">
                <p className={`font-medium truncate leading-tight ${compact ? 'text-[10px]' : 'text-[11px]'}`}>
                  {att.filename}
                </p>
                <p className="text-[9px] text-muted-foreground truncate leading-tight mt-0.5">
                  {formatAttachmentSublabel(att, meta.badge)}
                </p>
              </div>
              <button
                type="button"
                onClick={() => onRemove(att.id)}
                title="Quitar documento"
                className="shrink-0 h-4 w-4 rounded-full bg-background/80 text-muted-foreground hover:text-foreground hover:bg-background flex items-center justify-center transition"
              >
                <X className="h-2.5 w-2.5" />
              </button>
            </div>
          );
        })}
      </div>
      {lightbox && (
        <ImageLightbox
          src={lightbox.src}
          filename={lightbox.filename}
          onClose={() => setLightbox(null)}
        />
      )}
    </>
  );
}

interface MessageAttachmentsProps {
  attachments: ChatAttachmentItem[];
  compact?: boolean;
}

/**
 * Renderiza imágenes previsualizadas y tarjetas de documentos con ícono dentro de una burbuja de chat.
 */
export function MessageAttachments({ attachments, compact = false }: MessageAttachmentsProps) {
  const [lightbox, setLightbox] = useState<{ src: string; filename: string } | null>(null);

  if (!attachments || attachments.length === 0) return null;

  const images = attachments.filter((a) => a.kind === 'image');
  const docs = attachments.filter((a) => a.kind !== 'image');

  return (
    <>
      <div className="space-y-1.5">
        {images.length > 0 && (
          <div className={`flex flex-wrap ${compact ? 'gap-1.5' : 'gap-2'}`}>
            {images.map((att, idx) => {
              const imgSrc = buildImageDataUrl(att);
              if (imgSrc) {
                return (
                  <button
                    key={att.id || `img-${idx}`}
                    type="button"
                    onClick={() => setLightbox({ src: imgSrc, filename: att.filename })}
                    title={`Ver ${att.filename}`}
                    className="group relative block rounded-xl overflow-hidden border border-border/50 bg-black/10 shadow-xs cursor-zoom-in focus:outline-none focus:ring-2 focus:ring-primary/50"
                  >
                    <img
                      src={imgSrc}
                      alt={att.filename}
                      loading="lazy"
                      className={`block object-cover transition-transform duration-200 group-hover:scale-[1.02] ${
                        compact
                          ? images.length > 1
                            ? 'h-24 w-24'
                            : 'max-w-[210px] max-h-[170px]'
                          : images.length > 1
                          ? 'h-32 w-32 sm:h-36 sm:w-36'
                          : 'max-w-[280px] max-h-[240px]'
                      }`}
                    />
                    <span className="pointer-events-none absolute inset-0 bg-black/0 group-hover:bg-black/20 transition flex items-center justify-center">
                      <ZoomIn className="h-5 w-5 text-white opacity-0 group-hover:opacity-100 transition drop-shadow" />
                    </span>
                  </button>
                );
              }
              return (
                <div
                  key={att.id || `img-fallback-${idx}`}
                  className="inline-flex items-center gap-2 rounded-xl border border-border/60 bg-background/70 dark:bg-background/30 px-2.5 py-1.5 max-w-[240px]"
                  title={att.filename}
                >
                  <div className="h-7 w-7 rounded-lg border border-sky-500/25 bg-sky-500/15 flex items-center justify-center shrink-0">
                    <ImageIcon className="h-3.5 w-3.5 text-sky-500" />
                  </div>
                  <div className="min-w-0">
                    <p className="text-[11px] font-medium truncate leading-tight">{att.filename}</p>
                    <p className="text-[9px] text-muted-foreground leading-tight mt-0.5">Imagen adjunta</p>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {docs.length > 0 && (
          <div className={`flex flex-wrap ${compact ? 'gap-1.5' : 'gap-2'}`}>
            {docs.map((att, idx) => {
              const meta = getDocumentIconMeta(att.filename, att.mime_type);
              const DocIcon = meta.Icon;
              return (
                <div
                  key={att.id || `doc-${idx}`}
                  className={`inline-flex items-center gap-2.5 rounded-xl border border-border/60 bg-background/80 dark:bg-background/35 shadow-xs ${
                    compact ? 'px-2 py-1.5 max-w-[220px]' : 'px-2.5 py-2 max-w-[260px]'
                  }`}
                  title={att.filename}
                >
                  <div
                    className={`shrink-0 rounded-lg border flex items-center justify-center ${meta.iconBgClass} ${
                      compact ? 'h-7 w-7' : 'h-8 w-8'
                    }`}
                  >
                    <DocIcon className={`${compact ? 'h-3.5 w-3.5' : 'h-4 w-4'} ${meta.iconTextClass}`} />
                  </div>
                  <div className="min-w-0">
                    <p
                      className={`font-medium truncate leading-tight text-foreground ${
                        compact ? 'text-[11px]' : 'text-xs'
                      }`}
                    >
                      {att.filename}
                    </p>
                    <p className="text-[10px] text-muted-foreground truncate leading-tight mt-0.5">
                      {formatAttachmentSublabel(att, meta.badge)}
                    </p>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {lightbox && (
        <ImageLightbox
          src={lightbox.src}
          filename={lightbox.filename}
          onClose={() => setLightbox(null)}
        />
      )}
    </>
  );
}
