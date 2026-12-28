import React from 'react';
import { ExternalLink, File as FileIcon, Share2, NotebookText, Github, BookOpen, GraduationCap } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { InlineMarkdownRenderer } from './InlineMarkdownRenderer';

/** Genera una URL con Text Fragment (#:~:text=) para anclar al snippet exacto */
function getTextFragmentUrl(url: string, snippet: string): string {
  if (!url || !snippet) return url;
  const words = snippet.trim().replace(/\s+/g, ' ').split(' ').filter(w => w.length > 1);
  if (words.length === 0) return url;
  const clean = (w: string) => encodeURIComponent(w.replace(/[^\w]/g, ''));
  const first = clean(words[0]);
  const last = words.length > 1 ? clean(words[words.length - 1]) : '';
  const fragment = last ? `${first},${last}` : first;
  return fragment ? `${url}#:~:text=${fragment}` : url;
}

function getRelevanceStyle(score: number): { badge: string; label: string } {
  if (score >= 0.8) return { badge: 'bg-green-100 text-green-700 dark:bg-green-900/40 dark:text-green-300', label: `${Math.round(score * 100)}%` };
  if (score >= 0.6) return { badge: 'bg-yellow-100 text-yellow-700 dark:bg-yellow-900/40 dark:text-yellow-300', label: `${Math.round(score * 100)}%` };
  if (score >= 0.4) return { badge: 'bg-orange-100 text-orange-700 dark:bg-orange-900/40 dark:text-orange-300', label: `${Math.round(score * 100)}%` };
  return { badge: 'bg-red-100 text-red-700 dark:bg-red-900/40 dark:text-red-300', label: `${Math.round(score * 100)}%` };
}

export interface Source {
  id: number | string;
  title: string;
  url: string;
  snippet: string;
  type: 'web' | 'document' | 'memory' | 'code' | 'database' | 'graph' | 'note' | 'github' | 'academic';
  metadata?: Record<string, any>;
  name?: string;
  is_cited?: boolean;
}

export interface ContentPart {
  type: 'text' | 'citation';
  content?: string;
  source?: Source;
  citationNumber?: number;
}

function escapeHtmlAttr(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

export function getOnlyOfficeDocumentId(source?: Source | null): string {
  if (!source) return '';
  if (source.url?.startsWith('onlyoffice://')) {
    return source.url.replace('onlyoffice://', '').trim();
  }
  if (source.metadata?.onlyoffice_document_id) {
    return String(source.metadata.onlyoffice_document_id).trim();
  }
  return '';
}

export function isAcademicSource(source?: {
  type?: Source['type'];
  url?: string;
  metadata?: Record<string, any>;
} | null): boolean {
  if (!source) return false;
  return (
    source.type === 'academic' ||
    Boolean(source.metadata?.academic_verified) ||
    source.metadata?.source_origin === 'academic' ||
    Boolean(source.url?.startsWith('academic://'))
  );
}

export function getSourceTypeKey(
  type: Source['type'],
  source?: Source | null
): 'academic' | 'onlyoffice' | 'web' | 'document' | 'memory' | 'code' | 'database' | 'graph' | 'note' | 'github' | 'default' {
  if (isAcademicSource({ type, url: source?.url, metadata: source?.metadata })) {
    return 'academic';
  }
  if (source && (getOnlyOfficeDocumentId(source) || source.metadata?.source_origin === 'onlyoffice')) {
    return 'onlyoffice';
  }
  switch (type) {
    case 'web':
    case 'document':
    case 'memory':
    case 'code':
    case 'database':
    case 'graph':
    case 'note':
    case 'github':
      return type;
    default:
      return 'default';
  }
}

function getSourceTypeVisual(type: Source['type'], source?: Source): {
  color: string;
  label: string;
  svgHtml: string;
  icon: React.ReactElement;
} {
  if (isAcademicSource({ type, url: source?.url, metadata: source?.metadata })) {
    return {
      icon: <GraduationCap className="h-3 w-3 mr-1" />,
      svgHtml: '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-3 w-3 mr-1 shrink-0" aria-hidden="true"><path d="M21.42 10.922a1 1 0 0 0-.019-1.838L12.83 5.18a2 2 0 0 0-1.66 0L2.6 9.08a1 1 0 0 0 0 1.832l8.57 3.908a2 2 0 0 0 1.66 0z"/><path d="M22 10v6"/><path d="M6 12.5V16a6 3 0 0 0 12 0v-3.5"/></svg>',
      color: 'bg-rose-500/15 dark:bg-rose-500/25 text-rose-600 dark:text-rose-300 border-rose-300/50 dark:border-rose-400/60 shadow-[0_0_10px_-3px_rgba(244,63,94,0.3)] dark:shadow-[0_0_12px_-2px_rgba(244,63,94,0.55)]',
      label: 'Académica',
    };
  }
  if (source && (getOnlyOfficeDocumentId(source) || source.metadata?.source_origin === 'onlyoffice')) {
    return {
      icon: <FileIcon className="h-3 w-3 mr-1" />,
      svgHtml: '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-3 w-3 mr-0.5 shrink-0" aria-hidden="true"><path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/></svg>',
      color: 'bg-sky-500/15 dark:bg-sky-500/25 text-sky-600 dark:text-sky-300 border-sky-300/50 dark:border-sky-400/60 shadow-[0_0_10px_-3px_rgba(14,165,233,0.3)] dark:shadow-[0_0_12px_-2px_rgba(14,165,233,0.55)]',
      label: 'OnlyOffice · Nube',
    };
  }
  switch (type) {
    case 'web':
      return {
        icon: <ExternalLink className="h-3 w-3 mr-1" />,
        svgHtml: '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-3 w-3 mr-0.5 shrink-0" aria-hidden="true"><path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/></svg>',
        color: 'bg-blue-500/15 dark:bg-blue-500/25 text-blue-600 dark:text-blue-300 border-blue-300/50 dark:border-blue-400/60 shadow-[0_0_10px_-3px_rgba(59,130,246,0.3)] dark:shadow-[0_0_12px_-2px_rgba(59,130,246,0.55)]',
        label: 'Web'
      };
    case 'document':
      return {
        icon: <FileIcon className="h-3 w-3 mr-1" />,
        svgHtml: '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-3 w-3 mr-1 shrink-0" aria-hidden="true"><path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/></svg>',
        color: 'bg-orange-500/15 dark:bg-orange-500/25 text-orange-600 dark:text-orange-300 border-orange-300/50 dark:border-orange-400/60 shadow-[0_0_10px_-3px_rgba(249,115,22,0.3)] dark:shadow-[0_0_12px_-2px_rgba(249,115,22,0.55)]',
        label: 'Documento'
      };
    case 'memory':
      return {
        icon: <svg className="h-3 w-3 mr-1" fill="currentColor" viewBox="0 0 20 20"><path d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" /></svg>,
        svgHtml: '<svg class="h-3 w-3 mr-1 shrink-0" width="12" height="12" fill="currentColor" viewBox="0 0 20 20" aria-hidden="true"><path d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" /></svg>',
        color: 'bg-purple-500/15 dark:bg-purple-500/25 text-purple-600 dark:text-purple-300 border-purple-300/50 dark:border-purple-400/60 shadow-[0_0_10px_-3px_rgba(168,85,247,0.3)] dark:shadow-[0_0_12px_-2px_rgba(168,85,247,0.55)]',
        label: 'Memoria'
      };
    case 'code':
      return {
        icon: <svg className="h-3 w-3 mr-1" fill="currentColor" viewBox="0 0 20 20"><path fillRule="evenodd" d="M12.316 3.051a1 1 0 01.633 1.265l-4 12a1 1 0 11-1.898-.632l4-12a1 1 0 011.265-.633zM5.707 6.293a1 1 0 010 1.414L3.414 10l2.293 2.293a1 1 0 11-1.414 1.414l-3-3a1 1 0 010-1.414l3-3a1 1 0 011.414 0zm8.586 0a1 1 0 011.414 0l3 3a1 1 0 010 1.414l-3 3a1 1 0 11-1.414-1.414L16.586 10l-2.293-2.293a1 1 0 010-1.414z" clipRule="evenodd" /></svg>,
        svgHtml: '<svg class="h-3 w-3 mr-1 shrink-0" width="12" height="12" fill="currentColor" viewBox="0 0 20 20" aria-hidden="true"><path fill-rule="evenodd" d="M12.316 3.051a1 1 0 01.633 1.265l-4 12a1 1 0 11-1.898-.632l4-12a1 1 0 011.265-.633zM5.707 6.293a1 1 0 010 1.414L3.414 10l2.293 2.293a1 1 0 11-1.414 1.414l-3-3a1 1 0 010-1.414l3-3a1 1 0 011.414 0zm8.586 0a1 1 0 011.414 0l3 3a1 1 0 010 1.414l-3 3a1 1 0 11-1.414-1.414L16.586 10l-2.293-2.293a1 1 0 010-1.414z" clip-rule="evenodd" /></svg>',
        color: 'bg-slate-500/15 dark:bg-slate-400/25 text-slate-600 dark:text-slate-200 border-slate-300/50 dark:border-slate-400/60 shadow-[0_0_10px_-3px_rgba(100,116,139,0.3)] dark:shadow-[0_0_12px_-2px_rgba(148,163,184,0.5)]',
        label: 'Código'
      };
    case 'database':
      return {
        icon: <svg className="h-3 w-3 mr-1" fill="currentColor" viewBox="0 0 20 20"><path d="M3 4a1 1 0 011-1h12a1 1 0 011 1v2a1 1 0 01-1 1H4a1 1 0 01-1-1V4zM3 10a1 1 0 011-1h6a1 1 0 011 1v6a1 1 0 01-1 1H4a1 1 0 01-1-1v-6zM14 9a1 1 0 00-1 1v6a1 1 0 001 1h2a1 1 0 001-1v-6a1 1 0 00-1-1h-2z" /></svg>,
        svgHtml: '<svg class="h-3 w-3 mr-1 shrink-0" width="12" height="12" fill="currentColor" viewBox="0 0 20 20" aria-hidden="true"><path d="M3 4a1 1 0 011-1h12a1 1 0 011 1v2a1 1 0 01-1 1H4a1 1 0 01-1-1V4zM3 10a1 1 0 011-1h6a1 1 0 011 1v6a1 1 0 01-1 1H4a1 1 0 01-1-1v-6zM14 9a1 1 0 00-1 1v6a1 1 0 001 1h2a1 1 0 001-1v-6a1 1 0 00-1-1h-2z" /></svg>',
        color: 'bg-emerald-500/15 dark:bg-emerald-500/25 text-emerald-600 dark:text-emerald-300 border-emerald-300/50 dark:border-emerald-400/60 shadow-[0_0_10px_-3px_rgba(16,185,129,0.3)] dark:shadow-[0_0_12px_-2px_rgba(16,185,129,0.55)]',
        label: 'Base de Datos'
      };
    case 'graph':
      return {
        icon: <Share2 className="h-3 w-3 mr-1" />,
        svgHtml: '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-3 w-3 mr-1 shrink-0" aria-hidden="true"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><line x1="8.59" x2="15.42" y1="13.51" y2="17.49"/><line x1="15.41" x2="8.59" y1="6.51" y2="10.49"/></svg>',
        color: 'bg-cyan-500/15 dark:bg-cyan-500/25 text-cyan-600 dark:text-cyan-300 border-cyan-300/50 dark:border-cyan-400/60 shadow-[0_0_10px_-3px_rgba(6,182,212,0.3)] dark:shadow-[0_0_12px_-2px_rgba(6,182,212,0.55)]',
        label: 'Grafo'
      };
    case 'note':
      return {
        icon: <NotebookText className="h-3 w-3 mr-1" />,
        svgHtml: '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-3 w-3 mr-1 shrink-0" aria-hidden="true"><path d="M2 6h4"/><path d="M2 10h4"/><path d="M2 14h4"/><path d="M2 18h4"/><rect width="16" height="20" x="4" y="2" rx="2"/><path d="M9.5 8h5"/><path d="M9.5 12H16"/><path d="M9.5 16H14"/></svg>',
        color: 'bg-yellow-500/15 dark:bg-yellow-500/25 text-yellow-600 dark:text-yellow-300 border-yellow-300/50 dark:border-yellow-400/60 shadow-[0_0_10px_-3px_rgba(234,179,8,0.3)] dark:shadow-[0_0_12px_-2px_rgba(234,179,8,0.55)]',
        label: 'Nota'
      };
    case 'github':
      return {
        icon: <Github className="h-3 w-3 mr-1" />,
        svgHtml: '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-3 w-3 mr-1 shrink-0" aria-hidden="true"><path d="M15 22v-4a4.8 4.8 0 0 0-1-3.5c3 0 6-2 6-5.5.08-1.25-.27-2.48-1-3.5.28-1.15.28-2.35 0-3.5 0 0-1 0-3 1.5-2.64-.5-5.36-.5-8 0C6 2 5 2 5 2c-.3 1.15-.3 2.35 0 3.5A5.403 5.403 0 0 0 4 9c0 3.5 3 5.5 6 5.5-.39.49-.68 1.05-.85 1.65-.17.6-.22 1.23-.15 1.85v4"/><path d="M9 18c-4.51 2-5-2-7-2"/></svg>',
        color: 'bg-indigo-500/15 dark:bg-indigo-500/25 text-indigo-600 dark:text-indigo-300 border-indigo-300/50 dark:border-indigo-400/60 shadow-[0_0_10px_-3px_rgba(99,102,241,0.3)] dark:shadow-[0_0_12px_-2px_rgba(99,102,241,0.55)]',
        label: 'GitHub'
      };
    case 'academic':
      return {
        icon: <GraduationCap className="h-3 w-3 mr-1" />,
        svgHtml: '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-3 w-3 mr-1 shrink-0" aria-hidden="true"><path d="M21.42 10.922a1 1 0 0 0-.019-1.838L12.83 5.18a2 2 0 0 0-1.66 0L2.6 9.08a1 1 0 0 0 0 1.832l8.57 3.908a2 2 0 0 0 1.66 0z"/><path d="M22 10v6"/><path d="M6 12.5V16a6 3 0 0 0 12 0v-3.5"/></svg>',
        color: 'bg-rose-500/15 dark:bg-rose-500/25 text-rose-600 dark:text-rose-300 border-rose-300/50 dark:border-rose-400/60 shadow-[0_0_10px_-3px_rgba(244,63,94,0.3)] dark:shadow-[0_0_12px_-2px_rgba(244,63,94,0.55)]',
        label: 'Académica'
      };
    default:
      return {
        icon: <FileIcon className="h-3 w-3 mr-1" />,
        svgHtml: '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="h-3 w-3 mr-1 shrink-0" aria-hidden="true"><path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/></svg>',
        color: 'bg-primary/10 text-primary border-primary/20',
        label: 'Fuente'
      };
  }
}

/**
 * Genera el HTML estático del badge de cita para incrustarlo directamente en el
 * Markdown renderizado sin esperar hidratación asíncrona (evita parpadeo/saltos
 * de layout durante el streaming).
 */
export function getSourceBadgeHtml(
  source: Source,
  citationNumber: number,
  options?: { isStreaming?: boolean }
): string {
  const { color, label, svgHtml } = getSourceTypeVisual(source.type, source);
  const sourceTypeKey = getSourceTypeKey(source.type, source);
  const isWebHttp =
    source.type === 'web' &&
    Boolean(source.url?.startsWith('http://') || source.url?.startsWith('https://'));

  const titleAttr = escapeHtmlAttr(
    isWebHttp ? `Fuente Web: ${source.title}` : `${label}: ${source.title}`
  );
  const commonClasses = `source-citation-trigger inline-flex items-center text-[10px] sm:text-[11px] font-bold rounded-full px-2 py-0.5 mx-0.5 border transition-transform hover:scale-105 active:scale-95 focus:outline-none focus:ring-2 focus:ring-primary/50 leading-none flex-shrink-0 relative top-[-0.1em] shadow-sm h-5 cursor-pointer align-middle ${color}`;

  // Para fuentes web mostramos favicon de la página (cacheado por el navegador).
  // Si no es una URL web válida, usamos el SVG del tipo de fuente.
  const iconHtml =
    isWebHttp
      ? `<img src="${escapeHtmlAttr(`https://www.google.com/s2/favicons?sz=16&domain=${source.url}`)}" alt="" width="12" height="12" loading="lazy" decoding="async" data-citation-favicon="true" class="w-3 h-3 rounded-sm mr-0.5 shrink-0 my-0" />`
      : svgHtml;

  return `<button type="button" class="${commonClasses}" data-citation-number="${citationNumber}" data-source-type="${sourceTypeKey}" title="${titleAttr}">${iconHtml}${citationNumber}</button>`;
}

export const SourcePopoverContent: React.FC<{
  source: Source;
  onSourceClick?: (source: Source) => void;
}> = ({ source, onSourceClick }) => {
  const { icon, color, label } = getSourceTypeVisual(source.type, source);
  const onlyOfficeDocId = getOnlyOfficeDocumentId(source);
  const score = source.metadata?.similarity_score as number | undefined;
  const relevance = score != null ? getRelevanceStyle(score) : null;

  return (
    <PopoverContent className="max-w-lg p-0 overflow-hidden shadow-2xl border-border/40 backdrop-blur-xl bg-background/95 rounded-xl max-h-[400px] overflow-y-auto">
      <div className={`p-4 border-b border-border/10 ${color.split(' ')[0]}`}>
        <div className="flex items-center gap-3">
          {source.type === 'web' && (source.url?.startsWith('http://') || source.url?.startsWith('https://')) ? (
            /* eslint-disable-next-line @next/next/no-img-element */
            <img
              src={`https://www.google.com/s2/favicons?sz=32&domain=${source.url}`}
              alt=""
              className="w-8 h-8 rounded-lg border border-border/20"
              onError={e => { (e.target as HTMLImageElement).style.setProperty('display', 'none', 'important'); }}
            />
          ) : (
            <div className="p-2 rounded-xl bg-background/50 shadow-sm border border-white/10">
              {React.isValidElement(icon) ? React.cloneElement(icon as React.ReactElement<any>, { className: 'h-5 w-5' }) : icon}
            </div>
          )}
          <div className="flex flex-col flex-1 min-w-0">
            <div className="font-black text-base leading-tight break-words tracking-tight">{source.title}</div>
            <div className="flex items-center gap-2 mt-0.5 flex-wrap">
              <span className="text-[10px] uppercase tracking-widest font-black opacity-70">{label}</span>
              {source.metadata?.page != null && (
                <span className="inline-flex items-center gap-0.5 text-[10px] text-muted-foreground">
                  <BookOpen className="h-2.5 w-2.5" /> p.{Number(source.metadata.page) + 1}
                </span>
              )}
              {relevance && (
                <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded ${relevance.badge}`}>
                  {relevance.label}
                </span>
              )}
            </div>
          </div>
        </div>
      </div>

      <div className="p-4 space-y-4">
        {source.metadata?.topic && (
          <div className="text-[10px] font-bold bg-muted px-2 py-0.5 rounded-md w-fit text-muted-foreground">
            COLECCIÓN: {source.metadata.topic}
          </div>
        )}

        {source.snippet && (
          <div className="relative group">
            <div className="absolute -left-4 top-0 bottom-0 w-1 bg-primary/30 rounded-full transition-all group-hover:bg-primary/60" />
            <div className="text-sm text-muted-foreground leading-relaxed font-medium">
              <InlineMarkdownRenderer content={source.snippet} />
            </div>
          </div>
        )}

        {relevance && (
          <div className="flex items-center gap-2 pt-3 border-t border-border/10">
            <div className="h-1.5 flex-1 bg-muted rounded-full overflow-hidden">
              <div
                className="h-full bg-primary transition-all duration-700"
                style={{ width: `${Math.round(score! * 100)}%` }}
              />
            </div>
            <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded ${relevance.badge}`}>
              {relevance.label} relevancia
            </span>
          </div>
        )}

        {source.url && (
          <div className="pt-3 border-t border-border/10">
            <div className="text-[9px] font-black text-muted-foreground uppercase tracking-widest mb-1">Origen</div>
            <div className="text-[10px] break-all opacity-80">
              {source.type === 'web' && (source.url.startsWith('http://') || source.url.startsWith('https://')) ? (
                <a
                  href={getTextFragmentUrl(source.url, source.snippet)}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-primary hover:underline font-bold break-all"
                >
                  {source.url}
                </a>
              ) : onlyOfficeDocId ? (
                <a
                  href={`/documents?open=${encodeURIComponent(onlyOfficeDocId)}`}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-primary hover:underline font-bold"
                >
                  Abrir en OnlyOffice: {source.title}
                </a>
              ) : source.type === 'note' && source.url.startsWith('note://') ? (
                <a href={`/notes/${source.url.replace('note://', '')}`} target="_blank" rel="noopener noreferrer" className="text-primary hover:underline font-bold">
                  Abrir Nota: {source.title}
                </a>
              ) : source.type === 'graph' && source.url.startsWith('graph://') ? (
                <a href={`/graphs/${source.url.replace('graph://', '')}`} target="_blank" rel="noopener noreferrer" className="text-primary hover:underline font-bold">
                  Ver en Grafo: {source.title}
                </a>
              ) : source.type === 'graph' && source.url.startsWith('analysis://') ? (
                onSourceClick ? (
                  <button
                    onClick={() => onSourceClick(source)}
                    className="text-primary hover:underline font-bold text-left"
                  >
                    Ver Análisis / Insight: {source.title}
                  </button>
                ) : (
                  <a
                    href={`/analysis?open=${encodeURIComponent(source.url.replace('analysis://', ''))}`}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-primary hover:underline font-bold"
                  >
                    Abrir Análisis: {source.title}
                  </a>
                )
              ) : source.type === 'github' || isAcademicSource(source) ? (
                <a href={source.url} target="_blank" rel="noopener noreferrer" className="text-primary hover:underline font-bold break-all">
                  {source.url}
                </a>
              ) : source.url.startsWith('local://') || source.metadata?.source_origin === 'local_file' ? (
                <span className="font-mono text-muted-foreground break-all">
                  {source.metadata?.ssh_host ? `${source.metadata.ssh_host}:` : ''}
                  {source.metadata?.file_path || source.url.replace(/^local:\/\//, '')}
                </span>
              ) : (
                <span className="font-mono text-muted-foreground">{source.metadata?.file_name || source.title || source.url}</span>
              )}
            </div>
          </div>
        )}
      </div>
    </PopoverContent>
  );
};

export const SourceButton: React.FC<{
  source: Source;
  citationNumber: number;
  onSourceClick?: (source: Source) => void;
  showTitle?: boolean;
}> = ({ source, citationNumber, onSourceClick, showTitle = false }) => {
  const { icon, color, label } = getSourceTypeVisual(source.type, source);
  const sourceTypeKey = getSourceTypeKey(source.type, source);

  const commonClasses = `inline-flex items-center text-[10px] sm:text-[11px] font-bold rounded-full px-2 py-0.5 mx-0.5 border transition-all hover:scale-105 active:scale-95 focus:outline-none focus:ring-2 focus:ring-primary/50 leading-none flex-shrink-0 relative top-[-0.1em] shadow-sm h-5 ${color}`;

  const popoverContent = <SourcePopoverContent source={source} onSourceClick={onSourceClick} />;

  if (showTitle) {
    const badgeClasses = `inline-flex items-center text-[10px] sm:text-[11px] font-bold rounded-full px-2 py-0.5 border leading-none flex-shrink-0 shadow-sm h-5 ${color}`;
    return (
      <Popover>
        <PopoverTrigger asChild>
          <div
            role="button"
            tabIndex={0}
            className="flex items-center gap-2 text-left text-xs font-medium p-1.5 rounded-lg border border-border/40 hover:border-border/80 bg-muted/20 hover:bg-muted/50 cursor-pointer w-full max-w-full transition-all duration-200 focus:outline-none focus:ring-2 focus:ring-primary/20 group/source-item animate-in fade-in-50 duration-200"
          >
            <span className={badgeClasses} data-source-type={sourceTypeKey}>
              {source.type === 'web' && (source.url?.startsWith('http://') || source.url?.startsWith('https://')) ? (
                /* eslint-disable-next-line @next/next/no-img-element */
                <img
                  src={`https://www.google.com/s2/favicons?sz=16&domain=${source.url}`}
                  alt=""
                  className="w-3 h-3 rounded-sm mr-1"
                  onError={e => { (e.target as HTMLImageElement).style.setProperty('display', 'none', 'important'); }}
                />
              ) : (
                icon
              )}
              {citationNumber}
            </span>
            <span className="truncate text-[11px] text-muted-foreground group-hover/source-item:text-foreground transition-colors flex-1 pr-1 font-medium">
              {source.title || source.name || 'Sin título'}
            </span>
          </div>
        </PopoverTrigger>
        {popoverContent}
      </Popover>
    );
  }

  // Web sources: botón con favicon + popover (no navegar directo, mostrar snippet primero)
  if (source.type === 'web' && (source.url?.startsWith('http://') || source.url?.startsWith('https://'))) {
    return (
      <Popover>
        <PopoverTrigger asChild>
          <span
            role="button"
            className={commonClasses}
            data-source-type={sourceTypeKey}
            title={`Fuente Web: ${source.title}`}
          >
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={`https://www.google.com/s2/favicons?sz=16&domain=${source.url}`}
              alt=""
              className="w-3 h-3 rounded-sm mr-0.5"
              onError={e => { (e.target as HTMLImageElement).style.setProperty('display', 'none', 'important'); }}
            />
            {citationNumber}
          </span>
        </PopoverTrigger>
        {popoverContent}
      </Popover>
    );
  }

  return (
    <Popover>
      <PopoverTrigger asChild>
        <button className={commonClasses} data-source-type={sourceTypeKey} title={`${label}: ${source.title}`}>
          {icon}
          {citationNumber}
        </button>
      </PopoverTrigger>
      {popoverContent}
    </Popover>
  );
};
