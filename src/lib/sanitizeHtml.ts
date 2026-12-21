'use client';

import DOMPurify, { type Config } from 'isomorphic-dompurify';

const LINK_REL = 'noopener noreferrer nofollow';

const FEDIVERSE_SANITIZE_OPTIONS: Config = {
  USE_PROFILES: { html: true },
  ADD_ATTR: ['target', 'rel', 'class'],
};

const MARKDOWN_SANITIZE_OPTIONS: Config = {
  USE_PROFILES: { html: true, svg: true, svgFilters: true },
  ADD_ATTR: [
    'target',
    'rel',
    'class',
    'style',
    'title',
    'alt',
    'type',
    'role',
    'width',
    'height',
    'decoding',
    'loading',
    'data-language',
    'data-mermaid-code',
    'data-hydrated',
    'data-citation-number',
    'data-citation-favicon',
    'data-source-type',
    'data-cmd',
    'data-session-id',
    'aria-hidden',
    'viewBox',
    'fill',
    'stroke',
    'stroke-width',
    'stroke-linecap',
    'stroke-linejoin',
    'fill-rule',
    'clip-rule',
    'd',
    'points',
    'x1',
    'x2',
    'y1',
    'y2',
    'cx',
    'cy',
    'r',
  ],
  ADD_TAGS: ['svg', 'path', 'polyline', 'line', 'circle', 'rect'],
  ALLOWED_URI_REGEXP:
    /^(?:(?:https?|mailto|data|blob):|[^a-z]|[a-z+.-]+(?:[^a-z+.-:]|$))/i,
};

let linkHooksConfigured = false;

function configureLinkSafetyHooks(): void {
  if (linkHooksConfigured) {
    return;
  }

  // Los atributos de geometría SVG (`d`, `points`) pueden ser eliminados por
  // algunas combinaciones de perfil/config en DOMPurify aunque estén en ADD_ATTR.
  // Son seguros aquí (solo definen formas) y son necesarios para los iconos de cita.
  DOMPurify.addHook('uponSanitizeAttribute', (_node, data) => {
    if (data.attrName === 'd' || data.attrName === 'points') {
      data.forceKeepAttr = true;
    }
  });

  DOMPurify.addHook('afterSanitizeAttributes', (node) => {
    if (node.tagName === 'A') {
      node.setAttribute('target', '_blank');
      node.setAttribute('rel', LINK_REL);
    }
  });

  linkHooksConfigured = true;
}

function sanitizeWithOptions(
  html: string | null | undefined,
  options: Config
): string {
  if (!html) {
    return '';
  }

  configureLinkSafetyHooks();
  return DOMPurify.sanitize(html, options) as string;
}

/**
 * Sanitiza HTML procedente del Fediverso/Mastodon antes de dangerouslySetInnerHTML.
 */
export function sanitizeFediverseHtml(html: string | null | undefined): string {
  return sanitizeWithOptions(html, FEDIVERSE_SANITIZE_OPTIONS);
}

/**
 * Sanitiza HTML generado por marked/LLM antes de dangerouslySetInnerHTML.
 */
export function sanitizeMarkdownHtml(html: string | null | undefined): string {
  return sanitizeWithOptions(html, MARKDOWN_SANITIZE_OPTIONS);
}
