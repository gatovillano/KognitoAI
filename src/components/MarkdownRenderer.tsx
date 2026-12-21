'use client';

import React, { useState, useEffect, useRef, useCallback, useMemo, memo } from 'react';
import { marked } from 'marked';
import { motion } from 'framer-motion';
import { sentImage } from '@/lib/imageUtils';
import { toast } from 'sonner';
import Prism from 'prismjs';

// Importar gramáticas base primero (requeridas por lenguajes derivados en bundles ESM/Next.js)
import 'prismjs/components/prism-markup';
import 'prismjs/components/prism-clike';
import 'prismjs/components/prism-markup-templating';

// Importar lenguajes de programación comunes
import 'prismjs/components/prism-docker';
import 'prismjs/components/prism-javascript';
import 'prismjs/components/prism-typescript';
import 'prismjs/components/prism-python';
import 'prismjs/components/prism-java';
import 'prismjs/components/prism-csharp';
import 'prismjs/components/prism-c';
import 'prismjs/components/prism-cpp';
import 'prismjs/components/prism-php';
import 'prismjs/components/prism-ruby';
import 'prismjs/components/prism-go';
import 'prismjs/components/prism-rust';
import 'prismjs/components/prism-swift';
import 'prismjs/components/prism-kotlin';
import 'prismjs/components/prism-scala';
import 'prismjs/components/prism-sql';
import 'prismjs/components/prism-bash';
import 'prismjs/components/prism-powershell';
import 'prismjs/components/prism-json';
import 'prismjs/components/prism-yaml';
import 'prismjs/components/prism-toml';
import 'prismjs/components/prism-ini';
import 'prismjs/components/prism-diff';
import 'prismjs/components/prism-xml-doc';
import 'prismjs/components/prism-markdown';
import 'prismjs/components/prism-css';
import 'prismjs/components/prism-scss';
import 'prismjs/components/prism-less';
import 'prismjs/components/prism-jsx';
import 'prismjs/components/prism-tsx';
import 'prismjs/components/prism-lua';
import 'prismjs/components/prism-r';
import 'prismjs/components/prism-matlab';
import 'prismjs/components/prism-dart';
import 'prismjs/components/prism-elixir';
import 'prismjs/components/prism-haskell';
import { createRoot, type Root } from 'react-dom/client';
import { useAuth } from '@/contexts/AuthContext';
import { Popover, PopoverAnchor } from '@/components/ui/popover';
import dynamic from 'next/dynamic';
const MermaidViewer = dynamic(() => import('@/components/MermaidViewer'), {
  ssr: false,
}); // Importar el nuevo componente dinámicamente
const PtyTerminalDynamic = dynamic(() => import('@/components/terminal/PtyTerminalEmbedded'), {
  ssr: false,
});
import { Source, ContentPart, getSourceBadgeHtml, SourcePopoverContent } from './SourceButton'; // Importar helpers y tipos de SourceButton
import { sanitizeMarkdownHtml } from '@/lib/sanitizeHtml';
import { extractAndRenderMath } from '@/lib/latexUtils';
import 'katex/dist/katex.min.css';



interface MarkdownRendererProps {
  content?: string; // Hacer opcional, ya que usaremos contentParts
  contentParts?: ContentPart[]; // Nueva prop para las partes del contenido
  fontSize?: string;
  isStreaming?: boolean;
  inline?: boolean;
  style?: React.CSSProperties;
  onSourceClick?: (source: Source) => void;
}

interface ActiveCitationState {
  citationNumber: number;
  source: Source;
  rect: { top: number; left: number; width: number; height: number };
}

const MarkdownRendererComponent = ({ content, contentParts, fontSize, isStreaming = false, inline = false, style, onSourceClick }: MarkdownRendererProps) => {
  const [copiedStates, setCopiedStates] = useState<Record<string, boolean>>({});
  const [activeCitation, setActiveCitation] = useState<ActiveCitationState | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);
  const hydratedRootsRef = useRef<Root[]>([]);
  const { user, token } = useAuth();

  const citationByNumberMap = useMemo(() => {
    const map = new Map<number, Source>();
    if (!contentParts) return map;
    for (const part of contentParts) {
      if (part.type === 'citation' && part.source && part.citationNumber !== undefined) {
        map.set(part.citationNumber, part.source);
      }
    }
    return map;
  }, [contentParts]);

  const handleCopy = useCallback((text: string, index: string) => {
    navigator.clipboard.writeText(text)
      .then(() => {
        setCopiedStates(prev => ({ ...prev, [index]: true }));
        toast.success('¡Copiado al portapapeles!');
        setTimeout(() => {
          setCopiedStates(prev => ({ ...prev, [index]: false }));
        }, 2000);
      })
      .catch(err => {
        console.error('Error al copiar texto: ', err);
        toast.error('No se pudo copiar el texto.');
      });
  }, []);

  const handlePreview = useCallback((htmlContent: string) => {
    if (!htmlContent.trim()) {
      toast.error('El contenido HTML está vacío. No hay nada que previsualizar.');
      return;
    }
    const previewWindow = window.open('', '_blank');
    if (previewWindow) {
      previewWindow.document.open();
      previewWindow.document.write('<!DOCTYPE html><html><head><title>Previsualización HTML</title></head><body>');
      previewWindow.document.write(htmlContent);
      previewWindow.document.write('</body></html>');
      previewWindow.document.close();
    } else {
      toast.error('No se pudo abrir la ventana de previsualización. Por favor, habilite las ventanas emergentes en su navegador.');
    }
  }, []);

  const renderedContent = useMemo(() => {
    const textToProcess = contentParts
      ? contentParts.map(part => part.type === 'text' ? part.content : `[${part.citationNumber}]`).join('')
      : content || '';

    if (!textToProcess) return '';

                try {
                const renderer = new marked.Renderer();
                // Enable raw HTML rendering
                renderer.html = function ({ text }) {
                  return text;
                };
                renderer.link = function ({ href, title, text }) {            const isPdf = href.toLowerCase().endsWith('.pdf');
            if (isPdf) {
              return `<a href="${href}" target="_blank" rel="noopener noreferrer" class="inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-full text-sm font-medium transition-all bg-gradient-to-r from-cyan-500 to-blue-600 hover:from-cyan-600 hover:to-blue-700 text-white shadow-md hover:shadow-lg h-9 px-4 py-2 my-2 no-underline">
                <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="lucide lucide-download"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" x2="12" y1="15" y2="3"/></svg>
                <span>${text || 'Descargar PDF'}</span>
              </a>`;
            }
            return `<a href="${href}" title="${title || ''}" target="_blank" rel="noopener noreferrer">${text}</a>`;
          };
    
          renderer.image = function ({ href, title, text }) {
            let src = href;
            if (href.startsWith('/tmp/') || href.startsWith('/media/')) {
              const apiUrl = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000';
              src = `${apiUrl}${href}`;
            }
            return `<img src="${src}" alt="${text || ''}" title="${title || ''}" class="rounded-xl max-w-full my-2 border border-border/20 shadow-sm inline-block" />`;
          };
    
          renderer.code = function ({ text, lang }) {
            if (lang === 'mermaid') {
              return `<div class="mermaid-code-block" data-mermaid-code="${encodeURIComponent(text)}"></div>`;
            }
    
            // --- Mejoras de Resiliencia para HTML Premium (V3) ---
            // Si el agente envía HTML envuelto en un bloque de código (error común), 
            // lo renderizamos directamente si parece contenido visual estructural.
            // Interceptamos aún sin la etiqueta de lenguaje 'html' si es muy evidente.
            const htmlTagsRegex = /<(table|div|p|span|section|h[1-6]|ul|ol|li|img|br|hr|blockquote|a|svg|button)\b/i;
            const tailwindClassesRegex = /(class|className)=["'][^"']*(bg-|text-|border-|flex|grid|p-|m-|rounded|shadow|w-full)[^"']*["']/i;
    
            const isHtmlLang = lang === 'html' || lang === 'xml' || !lang || lang === '';
            const isLikelyPremiumHtml = isHtmlLang &&
              htmlTagsRegex.test(text) &&
              (tailwindClassesRegex.test(text) || text.includes('style="') || text.includes('class="grid') || text.includes('class="flex'));
    
                    if (isLikelyPremiumHtml) {
                      // Devolver el HTML directamente. El contenedor de marked ya maneja el layout.
                      return text;
                    }            // ------------------------------------------------
        // Normalizar etiqueta de lenguaje (ej: "python title=app.py" -> "python")
        const rawLang = (lang || '').trim().split(/[\s:{]/)[0].toLowerCase();
        let language = rawLang || '';
        const languageMap: Record<string, string> = {
          'dockerfile': 'docker', 'js': 'javascript', 'mjs': 'javascript', 'cjs': 'javascript',
          'ts': 'typescript', 'mts': 'typescript', 'py': 'python', 'py3': 'python', 'python3': 'python',
          'cs': 'csharp', 'c#': 'csharp', 'c++': 'cpp', 'cc': 'cpp', 'cxx': 'cpp', 'h': 'c', 'hpp': 'cpp',
          'sh': 'bash', 'shell': 'bash', 'zsh': 'bash', 'console': 'bash', 'terminal': 'bash',
          'ps1': 'powershell', 'pwsh': 'powershell',
          'yml': 'yaml', 'xml': 'markup', 'html': 'markup', 'svg': 'markup',
          'md': 'markdown', 'rs': 'rust', 'rb': 'ruby', 'kt': 'kotlin', 'kts': 'kotlin',
          'jl': 'julia', 'vim': 'vim', 'tex': 'latex', 'r': 'r', 'm': 'matlab',
          'jsonc': 'json', 'json5': 'json', 'env': 'ini', 'cfg': 'ini', 'conf': 'ini',
          'markup-templating': 'markup'
        };
        if (languageMap[language]) {
          language = languageMap[language];
        }

        // Si no se especificó lenguaje, inferir uno razonable para no dejar código sin color
        if (!language) {
          const trimmed = text.trim();
          if (/^[\[{][\s\S]*[\]}]$/.test(trimmed) && /"[^"]+"\s*:/.test(trimmed)) {
            language = 'json';
          } else if (/\b(def |import |from .+ import |elif |async def )\b/.test(text)) {
            language = 'python';
          } else if (/\b(const |let |var |function |interface |type |export |import .+ from )\b/.test(text)) {
            language = 'typescript';
          } else if (/^\s*(SELECT|INSERT|UPDATE|DELETE|CREATE|ALTER|WITH)\b/im.test(text)) {
            language = 'sql';
          } else if (/^\s*<[a-zA-Z][^>]*>/.test(trimmed)) {
            language = 'markup';
          } else {
            language = 'clike';
          }
        }

        let prismLanguage = Prism.languages[language];
        if (!prismLanguage) {
          prismLanguage = Prism.languages.clike || Prism.languages.markup;
        }

        let highlightedCode = text;
        try {
          if (prismLanguage) {
            highlightedCode = Prism.highlight(text, prismLanguage, language);
          }
        } catch (e) { /* Suppress errors */ }
        const displayLang = rawLang || (language === 'clike' ? 'code' : language);
        const copyButtonHtml = `<button type="button" class="code-copy-button" aria-label="Copiar código" title="Copiar código"><svg xmlns="http://www.w3.org/2000/svg" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect width="14" height="14" x="8" y="8" rx="2" ry="2"/><path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2"/></svg><span>Copiar</span></button>`;
        return `<pre class="language-${language}" data-language="${displayLang}" style="white-space: pre-wrap; word-break: break-word;">${copyButtonHtml}<code class="language-${language}">${highlightedCode}</code></pre>`;
      };

      // Preprocesar símbolos y expresiones LaTeX ($...$, $$...$$) antes de marked.parse
      const { processedText, restoreMathHtml } = extractAndRenderMath(textToProcess);

      let html = restoreMathHtml(
        marked.parse(processedText, {
          async: false,
          gfm: true,
          breaks: true,
          renderer,
        }) as string
      );

      if (inline) {
        const match = html.match(/^<p>(.*)<\/p>$/s);
        if (match) html = match[1];
      }

      if (!contentParts || citationByNumberMap.size === 0) {
        return sanitizeMarkdownHtml(html);
      }

      // Incrustar el badge de cita directamente en el HTML para evitar
      // parpadeo y saltos de layout por hidratación diferida durante el streaming.
      // Se omiten bloques de código (<pre>, <code>) y etiquetas HTML para no
      // renderizar fuentes dentro de código (ej. índices de arrays como arr[1]).
      const tokenRegex = /(<pre\b[^>]*>[\s\S]*?<\/pre>|<code\b[^>]*>[\s\S]*?<\/code>|<[^>]+>)|\[(\d+)\]/gi;

      const finalHtml = html.replace(tokenRegex, (match, ignoredHtml, numStr) => {
        if (ignoredHtml) {
          return ignoredHtml;
        }
        const citationNumber = parseInt(numStr, 10);
        const source = citationByNumberMap.get(citationNumber);
        if (source) {
          return getSourceBadgeHtml(source, citationNumber, { isStreaming });
        }
        return match;
      });

      return sanitizeMarkdownHtml(finalHtml);

    } catch (error: any) {
      console.error("Error parsing markdown:", error);
      return sanitizeMarkdownHtml(`<p>Error rendering content: ${error.message || error}</p>`);
    }

  }, [content, contentParts, citationByNumberMap, inline, isStreaming]);

  // ... (useEffect hooks remain the same) ...

  const proseSizeClass = useMemo(() => {
    switch (fontSize) {
      case 'text-sm': return 'prose-sm';
      case 'text-base': return 'prose';
      case 'text-lg': return 'prose-lg';
      case 'text-xl': return 'prose-xl';
      case 'text-2xl': return 'prose-2xl';
      default: return 'prose';
    }
  }, [fontSize]);

  const containerClass = inline
    ? `${fontSize} text-foreground premium-html-content`
    : `${proseSizeClass} max-w-none text-foreground dark:prose-invert premium-html-content`; // Added dark:prose-invert

  const handleContainerClick = useCallback((event: React.MouseEvent<HTMLElement>) => {
    const target = event.target as HTMLElement | null;

    // Botón Copiar en bloques de código
    const copyButton = target?.closest('.code-copy-button') as HTMLButtonElement | null;
    if (copyButton) {
      event.preventDefault();
      event.stopPropagation();
      const pre = copyButton.closest('pre');
      const codeEl = pre?.querySelector('code');
      const codeText = codeEl?.textContent ?? '';
      if (codeText && navigator.clipboard) {
        navigator.clipboard.writeText(codeText).then(() => {
          const labelSpan = copyButton.querySelector('span');
          const prevText = labelSpan?.textContent || 'Copiar';
          copyButton.classList.add('copied');
          if (labelSpan) labelSpan.textContent = 'Copiado';
          setTimeout(() => {
            copyButton.classList.remove('copied');
            if (labelSpan) labelSpan.textContent = prevText;
          }, 2000);
        }).catch(() => {
          toast.error('No se pudo copiar el código');
        });
      }
      return;
    }

    const button = target?.closest('.source-citation-trigger') as HTMLElement | null;
    if (!button) return;

    const citationNumberAttr = button.getAttribute('data-citation-number');
    if (!citationNumberAttr) return;

    const citationNumber = parseInt(citationNumberAttr, 10);
    const source = citationByNumberMap.get(citationNumber);
    if (!source) return;

    event.preventDefault();
    event.stopPropagation();

    const rect = button.getBoundingClientRect();
    setActiveCitation((prev) =>
      prev &&
      prev.citationNumber === citationNumber &&
      Math.abs(prev.rect.top - rect.top) < 2 &&
      Math.abs(prev.rect.left - rect.left) < 2
        ? null
        : {
            citationNumber,
            source,
            rect: {
              top: rect.top,
              left: rect.left,
              width: rect.width,
              height: rect.height,
            },
          }
    );
  }, [citationByNumberMap]);

  // Ocultar favicons rotos dentro de badges de citas (DOMPurify elimina handlers inline onerror)
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const handleImageError = (event: Event) => {
      const target = event.target as HTMLElement | null;
      if (target && target.tagName === 'IMG' && target.hasAttribute('data-citation-favicon')) {
        (target as HTMLImageElement).style.display = 'none';
      }
    };

    container.addEventListener('error', handleImageError, true);
    return () => {
      container.removeEventListener('error', handleImageError, true);
    };
  }, []);

  // Hidratación de placeholders (Mermaid y PTY) con componentes React
  useEffect(() => {
    if (!containerRef.current) return;

    const container = containerRef.current;
    const createdRoots: Root[] = [];

    // 1. Mermaid
    const mermaidBlocks = container.querySelectorAll('.mermaid-code-block');
    mermaidBlocks.forEach((block) => {
      if (block.getAttribute('data-hydrated') === 'true') return;

      const encodedCode = block.getAttribute('data-mermaid-code');
      if (!encodedCode) return;

      try {
        const mermaidCode = decodeURIComponent(encodedCode);
        block.setAttribute('data-hydrated', 'true');

        const mermaidViewer = React.createElement(MermaidViewer, {
          mermaidCode: mermaidCode
        });

        const reactRoot = createRoot(block);
        createdRoots.push(reactRoot);
        reactRoot.render(mermaidViewer);
      } catch (e) {
        console.error("Error hydrating mermaid block:", e);
      }
    });

    // 2. PTY placeholders
    const ptyPlaceholders = container.querySelectorAll('.pty-session-placeholder');
    ptyPlaceholders.forEach((placeholder) => {
      if (placeholder.getAttribute('data-hydrated') === 'true') return;
      const cmd = placeholder.getAttribute('data-cmd') || '';
      const sessionId = placeholder.getAttribute('data-session-id') || '';
      placeholder.setAttribute('data-hydrated', 'true');

      try {
        const ptyElement = React.createElement(PtyTerminalDynamic, {
          accountId: (user?.account_id || user?.id) as string || '',
          token: token || '',
          apiBaseUrl: process.env.NEXT_PUBLIC_API_URL || (typeof window !== 'undefined' ? window.location.origin : ''),
          sessionId: sessionId,
          initialCommand: cmd,
          className: 'h-[260px]'
        });
        const reactRoot = createRoot(placeholder);
        createdRoots.push(reactRoot);
        reactRoot.render(ptyElement);
      } catch (e) {
        console.error('Error hydrating PTY placeholder:', e);
      }
    });

    hydratedRootsRef.current = createdRoots;

    return () => {
      const rootsToUnmount = createdRoots;
      if (rootsToUnmount.length > 0) {
        queueMicrotask(() => {
          rootsToUnmount.forEach((root) => {
            try {
              root.unmount();
            } catch {
              // Ignorar si ya fue desmontado
            }
          });
        });
      }
    };
  }, [renderedContent, user?.id, user?.account_id, token]);


  const MotionContainer = inline ? (motion.span as any) : (motion.div as any);

  return (
    <>
      <MotionContainer
        className={containerClass}
        style={{ overflowWrap: 'break-word', margin: 0, padding: 0, ...style }}
        ref={containerRef}
        onClick={handleContainerClick}
        dangerouslySetInnerHTML={{ __html: renderedContent }}
      />
      {activeCitation && (
        <Popover
          open={true}
          onOpenChange={(open) => {
            if (!open) setActiveCitation(null);
          }}
        >
          <PopoverAnchor asChild>
            <span
              aria-hidden="true"
              style={{
                position: 'fixed',
                top: activeCitation.rect.top,
                left: activeCitation.rect.left,
                width: activeCitation.rect.width,
                height: activeCitation.rect.height,
                pointerEvents: 'none',
              }}
            />
          </PopoverAnchor>
          <SourcePopoverContent
            source={activeCitation.source}
            onSourceClick={onSourceClick}
          />
        </Popover>
      )}
    </>
  );
};

export const MarkdownRenderer = memo(MarkdownRendererComponent);
