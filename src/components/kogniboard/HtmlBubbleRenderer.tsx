'use client';

import React, { useEffect, useMemo, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import DOMPurify from 'isomorphic-dompurify';
import { Code2, Eye, Copy, Check, Loader2 } from 'lucide-react';

interface MessageSegment {
  type: 'markdown' | 'html';
  content: string;
  isIncomplete?: boolean;
}

const RAW_HTML_START_RE =
  /^\s*(?:<!doctype\s+html|<html[\s>]|<style[\s>]|<div[\s>]|<section[\s>]|<article[\s>]|<main[\s>]|<header[\s>]|<table[\s>]|<figure[\s>]|<svg[\s>])/i;

const HTML_CLOSING_TAG_RE =
  /<\/(?:html|body|style|div|section|article|main|header|table|figure|svg|p|span|ul|ol|h[1-6])>/i;

const FENCED_HTML_RE = /```(?:html|htm)[ \t]*\r?\n([\s\S]*?)```/gi;
const OPEN_FENCED_HTML_RE = /```(?:html|htm)[ \t]*\r?\n([\s\S]*)$/i;

function parseMessageSegments(content: string, isStreaming = false): MessageSegment[] {
  const raw = content || '';
  if (!raw.trim()) return [];

  // 1. Check if content contains fenced ```html ... ``` blocks
  const segments: MessageSegment[] = [];
  let lastIndex = 0;
  FENCED_HTML_RE.lastIndex = 0;
  let match: RegExpExecArray | null;

  while ((match = FENCED_HTML_RE.exec(raw)) !== null) {
    if (match.index > lastIndex) {
      const mdChunk = raw.slice(lastIndex, match.index).trim();
      if (mdChunk) segments.push({ type: 'markdown', content: mdChunk });
    }
    const htmlChunk = (match[1] || '').trim();
    if (htmlChunk) {
      segments.push({ type: 'html', content: htmlChunk });
    }
    lastIndex = match.index + match[0].length;
  }

  const remaining = raw.slice(lastIndex);

  if (segments.length > 0) {
    // Check if there is an unclosed ```html block at the tail while streaming
    if (isStreaming) {
      const openMatch = OPEN_FENCED_HTML_RE.exec(remaining);
      if (openMatch) {
        const before = remaining.slice(0, openMatch.index).trim();
        if (before) segments.push({ type: 'markdown', content: before });
        segments.push({
          type: 'html',
          content: openMatch[1] || '',
          isIncomplete: true,
        });
        return segments;
      }
    }
    if (remaining.trim()) {
      segments.push({ type: 'markdown', content: remaining.trim() });
    }
    return segments;
  }

  // 2. Check for a single unclosed ```html block while streaming
  if (isStreaming) {
    const openMatch = OPEN_FENCED_HTML_RE.exec(raw);
    if (openMatch) {
      const before = raw.slice(0, openMatch.index).trim();
      if (before) segments.push({ type: 'markdown', content: before });
      segments.push({
        type: 'html',
        content: openMatch[1] || '',
        isIncomplete: true,
      });
      return segments;
    }
  }

  // 3. Detect pure raw HTML+CSS response (without markdown fences)
  if (RAW_HTML_START_RE.test(raw)) {
    const hasUnclosedStyle =
      /<style[\s>]/i.test(raw) && !/<\/style>/i.test(raw);
    if (isStreaming && (hasUnclosedStyle || !HTML_CLOSING_TAG_RE.test(raw))) {
      return [{ type: 'html', content: raw, isIncomplete: true }];
    }
    if (HTML_CLOSING_TAG_RE.test(raw)) {
      return [{ type: 'html', content: raw }];
    }
  }

  return [{ type: 'markdown', content: raw }];
}

function sanitizeCss(css: string): string {
  return (
    css
      // Strip external imports and legacy script-in-CSS vectors
      .replace(/@import\s+[^;]+;?/gi, '')
      .replace(/expression\s*\([^)]*\)/gi, '')
      .replace(/javascript\s*:/gi, '')
      .replace(/behavior\s*:[^;]+;?/gi, '')
      .replace(/-moz-binding\s*:[^;]+;?/gi, '')
      // Map :root to :host so CSS variables work inside Shadow DOM
      .replace(/:root\b/gi, ':host')
      // Map top-level html / body selectors to .kb-html-root
      .replace(/(^|[\s,{}+~>])(html|body)(?=[\s,{:.#\[>+~]|$)/gim, '$1.kb-html-root')
  );
}

function prepareHtmlForShadowDom(rawHtml: string): { css: string; bodyHtml: string } {
  const styles: string[] = [];

  // Extract all <style>...</style> blocks (including those inside <head>)
  const withoutStyles = rawHtml.replace(/<style[^>]*>([\s\S]*?)<\/style>/gi, (_, cssBlock: string) => {
    if (cssBlock && cssBlock.trim()) {
      styles.push(sanitizeCss(cssBlock));
    }
    return '';
  });

  // If it's a full HTML document, extract <body> content; otherwise strip outer doc wrappers
  let bodyContent = withoutStyles;
  const bodyMatch = /<body[^>]*>([\s\S]*?)<\/body>/i.exec(withoutStyles);
  if (bodyMatch) {
    bodyContent = bodyMatch[1];
  } else {
    bodyContent = withoutStyles
      .replace(/<!doctype[^>]*>/gi, '')
      .replace(/<head[^>]*>[\s\S]*?<\/head>/gi, '')
      .replace(/<\/?(?:html|head|body)[^>]*>/gi, '');
  }

  const sanitizedBody = DOMPurify.sanitize(bodyContent.trim(), {
    FORBID_TAGS: [
      'script',
      'iframe',
      'object',
      'embed',
      'form',
      'base',
      'meta',
      'link',
      'applet',
      'noscript',
    ],
    FORBID_ATTR: [
      'onerror',
      'onload',
      'onclick',
      'onmouseover',
      'onmouseenter',
      'onmouseleave',
      'onfocus',
      'onblur',
      'onsubmit',
      'formaction',
    ],
  }) as string;

  return {
    css: styles.join('\n'),
    bodyHtml: sanitizedBody,
  };
}

const SHADOW_BASE_CSS = `
:host {
  display: block;
  width: 100%;
  color: inherit;
  font-family: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  font-size: 13.5px;
  line-height: 1.5;
  overflow-wrap: break-word;
}
*, *::before, *::after {
  box-sizing: border-box;
}
.kb-html-root {
  width: 100%;
  max-width: 100%;
  overflow-x: auto;
}
img, svg, video, canvas {
  max-width: 100%;
  height: auto;
}
table {
  max-width: 100%;
}
`;

interface IsolatedHtmlBlockProps {
  html: string;
  isIncomplete?: boolean;
}

const IsolatedHtmlBlock: React.FC<IsolatedHtmlBlockProps> = ({ html, isIncomplete = false }) => {
  const [showCode, setShowCode] = useState(false);
  const [copied, setCopied] = useState(false);
  const hostRef = useRef<HTMLDivElement | null>(null);

  const prepared = useMemo(() => {
    if (isIncomplete) return null;
    return prepareHtmlForShadowDom(html);
  }, [html, isIncomplete]);

  useEffect(() => {
    if (isIncomplete || showCode || !hostRef.current || !prepared) return;

    const root =
      hostRef.current.shadowRoot || hostRef.current.attachShadow({ mode: 'open' });
    root.innerHTML = '';

    const baseStyle = document.createElement('style');
    baseStyle.textContent = SHADOW_BASE_CSS;
    root.appendChild(baseStyle);

    if (prepared.css) {
      const customStyle = document.createElement('style');
      customStyle.textContent = prepared.css;
      root.appendChild(customStyle);
    }

    const container = document.createElement('div');
    container.className = 'kb-html-root';
    container.innerHTML = prepared.bodyHtml;

    // Ensure external links open safely in a new tab
    container.querySelectorAll('a[href]').forEach((a) => {
      a.setAttribute('target', '_blank');
      a.setAttribute('rel', 'noopener noreferrer');
    });

    root.appendChild(container);
  }, [prepared, isIncomplete, showCode]);

  const handleCopyHtml = async () => {
    try {
      await navigator.clipboard.writeText(html);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // ignore clipboard errors
    }
  };

  if (isIncomplete) {
    return (
      <div className="my-2 rounded-xl border border-border/60 bg-background/60 overflow-hidden">
        <div className="flex items-center justify-between px-3 py-1.5 border-b border-border/50 bg-muted/40 text-[11px] text-muted-foreground">
          <span className="inline-flex items-center gap-1.5 font-medium text-primary">
            <Loader2 className="h-3 w-3 animate-spin" />
            Generando vista HTML / CSS...
          </span>
        </div>
        <pre className="p-2.5 text-[11px] font-mono text-muted-foreground overflow-x-auto max-h-40 whitespace-pre-wrap break-all">
          {html}
        </pre>
      </div>
    );
  }

  return (
    <div className="my-2 rounded-xl border border-border/60 bg-background/50 overflow-hidden">
      <div className="flex items-center justify-between gap-2 px-2.5 py-1 border-b border-border/50 bg-muted/40 text-[10px] text-muted-foreground">
        <span className="inline-flex items-center gap-1 font-medium uppercase tracking-wider">
          <Code2 className="h-3 w-3 text-primary" />
          HTML / CSS
        </span>
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={() => setShowCode((v) => !v)}
            className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 hover:bg-muted transition text-muted-foreground hover:text-foreground"
            title={showCode ? 'Ver renderizado' : 'Ver código fuente HTML/CSS'}
          >
            {showCode ? <Eye className="h-3 w-3" /> : <Code2 className="h-3 w-3" />}
            <span>{showCode ? 'Vista' : 'Código'}</span>
          </button>
          <button
            type="button"
            onClick={handleCopyHtml}
            className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 hover:bg-muted transition text-muted-foreground hover:text-foreground"
            title="Copiar HTML/CSS"
          >
            {copied ? (
              <Check className="h-3 w-3 text-emerald-500" />
            ) : (
              <Copy className="h-3 w-3" />
            )}
            <span>{copied ? 'Copiado' : 'Copiar'}</span>
          </button>
        </div>
      </div>

      {showCode ? (
        <pre className="p-3 text-[11px] font-mono bg-background/80 overflow-x-auto max-h-96 whitespace-pre-wrap break-words">
          {html}
        </pre>
      ) : (
        <div
          ref={hostRef}
          className="p-2.5 overflow-x-auto"
          style={{ contain: 'layout style', transform: 'translateZ(0)' }}
        />
      )}
    </div>
  );
};

/** Máximo de caracteres por petición TTS: textos largos en una sola petición
 * se cortan (el recorte anterior a 1200 caracteres) o agotan el timeout del
 * motor. Cada fragmento se sintetiza y reproduce en secuencia. */
export const TTS_CHUNK_MAX_CHARS = 900;

/** Parte `text` en fragmentos de ≤ `maxChars` cortando por frases (y, si una
 * frase sola supera el límite, por palabras) sin perder ningún carácter. */
export function splitTextForTTS(text: string, maxChars: number = TTS_CHUNK_MAX_CHARS): string[] {
  const clean = (text || '').replace(/\s+/g, ' ').trim();
  if (!clean) return [];
  const limit = Math.max(50, Math.floor(maxChars) || TTS_CHUNK_MAX_CHARS);
  if (clean.length <= limit) return [clean];

  const sentences = clean.match(/[^.!?…]+[.!?…]+["')\]]*\s*|[^.!?…]+$/g) || [clean];
  const chunks: string[] = [];
  let current = '';
  const push = () => {
    if (current.trim()) chunks.push(current.trim());
    current = '';
  };
  for (const rawSentence of sentences) {
    let sentence = rawSentence.trim();
    if (!sentence) continue;
    // Frase más larga que el límite: partirla por palabras antes de empaquetar.
    while (sentence.length > limit) {
      const room = current ? limit - current.length - 1 : limit;
      if (room > 0) {
        const cut = sentence.lastIndexOf(' ', room);
        const piece = (cut > 0 ? sentence.slice(0, cut) : sentence.slice(0, room)).trim();
        if (piece) {
          current = current ? `${current} ${piece}` : piece;
          push();
        }
        sentence = sentence.slice(piece.length).trim();
      } else {
        push();
      }
    }
    if (!sentence) continue;
    if (current && current.length + 1 + sentence.length > limit) push();
    current = current ? `${current} ${sentence}` : sentence;
  }
  push();
  return chunks;
}

const ARTIFACT_OPEN_RE = /\[\[\s*ARTEFACTO\s*\]\]/i;
const ARTIFACT_CLOSE_RE = /\[\[\s*\/\s*ARTEFACTO\s*\]\]/i;

/** Separa el bloque [[ARTEFACTO]]...[[/ARTEFACTO]] del contenido visible,
 * igual que hace el backend para la videollamada. Tolera artefactos sin
 * cerrar (durante el streaming o en mensajes antiguos guardados con la
 * etiqueta cruda): todo lo que sigue a la apertura es el artefacto. */
export function extractChatArtifact(content: string): { content: string; artifact: string | null } {
  const raw = content || '';
  if (!ARTIFACT_OPEN_RE.test(raw)) {
    // Sin apertura no hay artefacto, pero un cierre suelto tampoco se muestra.
    return { content: raw.replace(/\[\[\s*\/\s*ARTEFACTO\s*\]\]/gi, '').trim(), artifact: null };
  }
  const artifacts: string[] = [];
  let text = raw.replace(
    /\[\[\s*ARTEFACTO\s*\]\]([\s\S]*?)\[\[\s*\/\s*ARTEFACTO\s*\]\]/gi,
    (_, body: string) => {
      artifacts.push(body.trim());
      return '';
    }
  );
  if (!artifacts.length) {
    const open = ARTIFACT_OPEN_RE.exec(text);
    if (open) {
      let remainder = text.slice(open.index + open[0].length);
      let tail = '';
      const close = ARTIFACT_CLOSE_RE.exec(remainder);
      if (close) {
        tail = remainder.slice(close.index + close[0].length);
        remainder = remainder.slice(0, close.index);
      }
      artifacts.push(remainder.trim());
      text = `${text.slice(0, open.index)}\n${tail}`;
    }
  }
  text = text.replace(/\[\[\s*\/\s*ARTEFACTO\s*\]\]/gi, '').replace(/\[\[\s*ARTEFACTO\s*\]\]/gi, '').trim();
  const artifact = artifacts.filter(Boolean).join('\n\n') || null;
  if (artifact && !text) text = 'Te dejo el detalle completo en el artefacto adjunto.';
  return { content: text, artifact };
}

export function stripContentForTTS(content: string): string {
  return extractChatArtifact(content || '')
    .content.replace(/<style[^>]*>[\s\S]*?<\/style>/gi, ' ')
    .replace(/<script[^>]*>[\s\S]*?<\/script>/gi, ' ')
    .replace(/```(?:html|htm)[ \t]*\r?\n([\s\S]*?)```/gi, (_, htmlBlock: string) =>
      htmlBlock
        .replace(/<style[^>]*>[\s\S]*?<\/style>/gi, ' ')
        .replace(/<[^>]+>/g, ' ')
    )
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/!\[.*?\]\(.*?\)/g, '')
    .replace(/\[([^\]]+)\]\(.*?\)/g, '$1')
    .replace(/[#*_~>|]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

export function extractTitleFromContent(content: string): string | null {
  const raw = content || '';
  const mdHeading = raw
    .split('\n')
    .map((l) => l.trim())
    .find((l) => l.startsWith('#'))
    ?.replace(/^#+\s*/, '');
  if (mdHeading) return mdHeading;

  const htmlHeading = /<(?:h1|h2|title)[^>]*>([\s\S]*?)<\/(?:h1|h2|title)>/i.exec(raw);
  if (htmlHeading) {
    const clean = htmlHeading[1].replace(/<[^>]+>/g, '').trim();
    if (clean) return clean;
  }
  return null;
}

interface AgentMessageContentProps {
  content: string;
  isStreaming?: boolean;
}

export const AgentMessageContent: React.FC<AgentMessageContentProps> = ({
  content,
  isStreaming = false,
}) => {
  const segments = useMemo(
    () => parseMessageSegments(content, isStreaming),
    [content, isStreaming]
  );

  return (
    <div className="space-y-1.5">
      {segments.map((seg, idx) =>
        seg.type === 'html' ? (
          <IsolatedHtmlBlock
            key={`html-${idx}`}
            html={seg.content}
            isIncomplete={seg.isIncomplete}
          />
        ) : (
          <div
            key={`md-${idx}`}
            className="prose prose-sm dark:prose-invert max-w-none text-xs sm:text-sm leading-relaxed [&>p]:my-1.5 [&>ul]:my-1.5 [&>ol]:my-1.5 [&>pre]:my-2 [&>pre]:p-2.5 [&>pre]:rounded-lg [&>pre]:bg-background/80"
          >
            <ReactMarkdown remarkPlugins={[remarkGfm]}>{seg.content}</ReactMarkdown>
          </div>
        )
      )}
    </div>
  );
};
