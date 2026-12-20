// src/components/chat/MixedContentRenderer.tsx
import React, { useMemo, useRef, useState } from 'react';
import { View, StyleSheet, Linking, Text } from 'react-native';
import Markdown from 'react-native-markdown-display';
import { WebView } from 'react-native-webview';
import { MessageContentPart } from '../../api/chatService';
import { ReasoningBlock } from './ReasoningBlock';
import { ToolCallBlock } from './ToolCallBlock';

interface Props {
  content?: string;
  contentParts?: MessageContentPart[];
  isDarkMode: boolean;
  theme: any;
  markdownStyles: any;
}

type Segment = { type: 'html' | 'markdown'; content: string };

const BLOCK_HTML_START = /^\s*<(?:!doctype|html|head|body|div|section|article|main|header|footer|nav|aside|table|thead|tbody|tfoot|tr|td|th|ul|ol|li|pre|figure|figcaption|blockquote|hr|h[1-6]|p|form|fieldset|details|summary|style|script|svg|canvas|iframe|img|video|audio|source|picture|center)\b/i;

const looksLikeHtmlDocument = (text: string) => {
  const t = text.trim().toLowerCase();
  if (!t.startsWith('<')) return false;
  return (
    t.startsWith('<!doctype') ||
    t.startsWith('<html') ||
    (t.includes('<body') && t.includes('</')) ||
    (t.includes('<head') && t.includes('</')) ||
    (t.startsWith('<style') && t.includes('</style>'))
  );
};

const hasMeaningfulHtml = (text: string) => {
  const t = text.trim();
  if (!t.startsWith('<')) return false;
  const tagCount = (t.match(/<\/?[a-zA-Z][^>]*>/g) || []).length;
  if (tagCount >= 2) return true;
  return /<(?:hr|br|img)\b/i.test(t);
};

const splitMarkdownAndHtml = (text: string): Segment[] => {
  const lines = text.split('\n');
  const segments: Segment[] = [];
  let mdBuffer: string[] = [];
  let htmlBuffer: string[] = [];
  let htmlDepth = 0;

  const flushMd = () => {
    const content = mdBuffer.join('\n');
    if (content.trim()) segments.push({ type: 'markdown', content });
    mdBuffer = [];
  };
  const flushHtml = () => {
    const content = htmlBuffer.join('\n');
    if (content.trim()) segments.push({ type: 'html', content });
    htmlBuffer = [];
    htmlDepth = 0;
  };

  const countDelta = (line: string) => {
    const opens = (line.match(/<(?:div|section|article|main|header|footer|nav|aside|table|thead|tbody|tfoot|tr|td|th|ul|ol|li|pre|figure|figcaption|blockquote|details|summary|form|fieldset|style|script|svg|canvas|iframe|center|p|h[1-6])\b/gi) || []).length;
    const closes = (line.match(/<\/(?:div|section|article|main|header|footer|nav|aside|table|thead|tbody|tfoot|tr|td|th|ul|ol|li|pre|figure|figcaption|blockquote|details|summary|form|fieldset|style|script|svg|canvas|iframe|center|p|h[1-6])\s*>/gi) || []).length;
    const selfClosing = (line.match(/<(?:hr|br|img|input|meta|link|source)\b[^>]*\/?>/gi) || []).length;
    return opens - closes - Math.min(selfClosing, opens);
  };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (htmlDepth > 0) {
      htmlBuffer.push(line);
      htmlDepth += countDelta(line);
      if (htmlDepth <= 0) flushHtml();
      continue;
    }

    if (BLOCK_HTML_START.test(line) && hasMeaningfulHtml(line + '\n' + lines.slice(i, i + 3).join('\n'))) {
      flushMd();
      htmlBuffer.push(line);
      htmlDepth = countDelta(line);
      const trimmed = line.trim();
      const selfContained =
        /\/>\s*$/.test(trimmed) ||
        /^<(?:hr|br|img|input|meta|link)\b/i.test(trimmed) ||
        (/<([a-zA-Z][\w:-]*)\b[^>]*>/.test(trimmed) && new RegExp(`</${(trimmed.match(/<([a-zA-Z][\w:-]*)\b/) || [,''])[1]}\\s*>`, 'i').test(trimmed));
      if (htmlDepth <= 0 || selfContained) {
        if (htmlDepth <= 0) {
          let j = i + 1;
          while (j < lines.length) {
            const next = lines[j];
            if (next.trim() === '') break;
            if (/<\/?[a-zA-Z][^>]*>/.test(next) || /^\s+<\//.test(next) || /^\s*<!--/.test(next)) {
              htmlBuffer.push(next);
              i = j;
              j++;
              continue;
            }
            break;
          }
          flushHtml();
        }
      }
      continue;
    }
    mdBuffer.push(line);
  }

  if (htmlDepth > 0) flushHtml();
  flushMd();
  return segments;
};

const extractSegments = (text: string): Segment[] => {
  if (!text || !text.trim()) return [];
  const fenceRe = /```(?:html|HTML)\s*\n?([\s\S]*?)```/g;
  const segments: Segment[] = [];
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = fenceRe.exec(text)) !== null) {
    const before = text.slice(lastIndex, match.index);
    if (before.trim()) segments.push(...extractNonFencedSegments(before));
    const html = (match[1] || '').trim();
    if (html) segments.push({ type: 'html', content: html });
    lastIndex = match.index + match[0].length;
  }
  const rest = text.slice(lastIndex);
  if (rest.trim()) segments.push(...extractNonFencedSegments(rest));
  return segments.length > 0 ? segments : [{ type: 'markdown', content: text }];
};

const extractNonFencedSegments = (text: string): Segment[] => {
  const trimmed = text.trim();
  if (!trimmed) return [];
  if (looksLikeHtmlDocument(trimmed)) return [{ type: 'html', content: trimmed }];
  const tagCount = (trimmed.match(/<\/?[a-zA-Z][^>]*>/g) || []).length;
  const textWithoutTags = trimmed.replace(/<[^>]+>/g, '').trim();
  if (trimmed.startsWith('<') && tagCount >= 4 && textWithoutTags.length < trimmed.length * 0.9) {
    return [{ type: 'html', content: trimmed }];
  }
  if (/<[a-zA-Z][^>]*>/.test(trimmed)) {
    const mixed = splitMarkdownAndHtml(text);
    if (mixed.some((s) => s.type === 'html')) return mixed;
  }
  return [{ type: 'markdown', content: text }];
};

const openLink = (url: string) => {
  if (!url) return false;
  const safe = url.trim();
  if (/^(https?:|mailto:|tel:)/i.test(safe)) {
    Linking.openURL(safe).catch(() => {});
    return true;
  }
  return false;
};

const InlineHtmlMessage = ({ html, isDark, theme }: { html: string; isDark: boolean; theme: any }) => {
  const [height, setHeight] = useState(120);
  const webViewRef = useRef<WebView>(null);
  const lastHeightRef = useRef(120);

  const fg = isDark ? '#ececec' : '#111827';
  const bg = isDark ? '#1f2937' : '#f9fafb';
  const accent = theme.primary || '#3b82f6';
  const border = isDark ? '#374151' : '#e5e7eb';
  const mutedBg = isDark ? '#111827' : '#f1f5f9';
  const quoteFg = isDark ? '#9ca3af' : '#4b5563';

  const injectedJs = `
    (function() {
      function postHeight() {
        try {
          var body = document.body;
          var html = document.documentElement;
          var h = Math.max(
            body ? body.scrollHeight : 0,
            body ? body.offsetHeight : 0,
            html ? html.scrollHeight : 0,
            html ? html.offsetHeight : 0
          );
          if (h && h > 0) {
            window.ReactNativeWebView.postMessage(JSON.stringify({ type: 'height', value: h }));
          }
        } catch (e) {}
      }
      function wrapTables() {
        try {
          document.querySelectorAll('table').forEach(function(t){
            if (t.parentElement && !t.parentElement.classList.contains('table-wrap')) {
              var w = document.createElement('div');
              w.className = 'table-wrap';
              t.parentNode.insertBefore(w, t);
              w.appendChild(t);
            }
          });
        } catch (e) {}
      }
      function schedule() {
        wrapTables();
        postHeight();
        setTimeout(function(){ wrapTables(); postHeight(); }, 50);
        setTimeout(function(){ wrapTables(); postHeight(); }, 150);
        setTimeout(function(){ wrapTables(); postHeight(); }, 400);
        setTimeout(postHeight, 1000);
      }
      window.addEventListener('load', schedule);
      window.addEventListener('resize', postHeight);
      document.addEventListener('DOMContentLoaded', schedule);
      if (typeof ResizeObserver !== 'undefined') {
        try { var ro = new ResizeObserver(function(){ postHeight(); }); ro.observe(document.body); } catch(e) {}
      }
      if (typeof MutationObserver !== 'undefined') {
        try { var mo = new MutationObserver(function(){ postHeight(); }); mo.observe(document.body, { attributes: true, childList: true, characterData: true, subtree: true }); } catch(e) {}
      }
      document.addEventListener('click', function(e) {
        var target = e.target;
        while (target && target.tagName !== 'A') target = target.parentElement;
        if (target && target.href) {
          e.preventDefault();
          window.ReactNativeWebView.postMessage(JSON.stringify({ type: 'link', url: target.href }));
        }
      }, true);
      schedule();
    })();
    true;
  `;

  const webViewHtml = `<!DOCTYPE html>
<html>
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no" />
    <style>
      * { box-sizing: border-box; }
      html, body {
        margin: 0; padding: 0;
        background: transparent;
        color: ${fg};
        font-family: -apple-system, system-ui, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
        font-size: 15px;
        line-height: 1.65;
        overflow-x: hidden;
        word-wrap: break-word;
        overflow-wrap: break-word;
        -webkit-text-size-adjust: 100%;
      }
      body { padding: 4px 2px 8px; }
      img, video, canvas, svg { max-width: 100% !important; height: auto !important; }
      img { display: block; margin: 10px 0; border-radius: 8px; }
      h1, h2, h3, h4, h5, h6 { margin: 16px 0 8px; color: ${accent}; font-weight: 800; line-height: 1.25; letter-spacing: -0.02em; }
      h1 { font-size: 1.5rem; }
      h2 { font-size: 1.25rem; }
      h3 { font-size: 1.1rem; }
      p { margin: 10px 0; }
      ul, ol { padding-left: 22px; margin: 10px 0; }
      li { margin-bottom: 6px; }
      a { color: ${accent}; text-decoration: underline; font-weight: 600; }
      strong, b { font-weight: 800; }
      blockquote { border-left: 4px solid ${accent}; padding: 8px 14px; margin: 14px 0; background: ${isDark ? 'rgba(255,255,255,0.04)' : 'rgba(0,0,0,0.03)'}; color: ${quoteFg}; font-style: italic; border-radius: 0 8px 8px 0; }
      hr { border: 0; border-top: 1px solid ${border}; margin: 18px 0; }
      code { font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; background: ${mutedBg}; border-radius: 6px; padding: 2px 5px; font-size: 0.9em; color: ${accent}; }
      pre { font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; background: ${mutedBg}; border: 1px solid ${border}; border-radius: 10px; padding: 12px; margin: 12px 0; overflow-x: auto; white-space: pre-wrap; word-break: break-word; font-size: 0.86em; line-height: 1.55; }
      pre code { padding: 0; background: transparent; color: inherit; white-space: inherit; }
      table { width: 100%; border-collapse: separate; border-spacing: 0; margin: 16px 0; font-size: 13px; border-radius: 10px; overflow: hidden; border: 1px solid ${border}; }
      th { background: ${isDark ? '#374151' : '#f3f4f6'}; font-weight: 700; padding: 12px 10px; text-align: left; }
      td { padding: 10px; border-top: 1px solid ${border}; vertical-align: top; }
      .table-wrap { overflow-x: auto; -webkit-overflow-scrolling: touch; }
      .card { background: ${bg}; border-radius: 12px; padding: 16px; margin: 12px 0; border: 1px solid ${border}; box-shadow: 0 1px 3px rgba(0,0,0,0.1); }
      mark { background: ${isDark ? '#4b5563' : '#fde68a'}; color: inherit; padding: 0 2px; border-radius: 2px; }
      details { border: 1px solid ${border}; border-radius: 8px; padding: 8px 10px; margin: 10px 0; }
      summary { font-weight: 700; cursor: pointer; }
      figure { margin: 12px 0; }
      figcaption { font-size: 0.9em; color: ${quoteFg}; margin-top: 4px; }
    </style>
  </head>
  <body><div id="__content">${html}</div></body>
</html>`;

  return (
    <View style={{ height, width: '100%', marginVertical: 6, overflow: 'hidden' }}>
      <WebView
        ref={webViewRef}
        originWhitelist={['*']}
        source={{ html: webViewHtml, baseUrl: 'about:blank' }}
        scrollEnabled={false}
        nestedScrollEnabled={false}
        onMessage={(e) => {
          try {
            const data = JSON.parse(e.nativeEvent.data);
            if (data?.type === 'height') {
              const h = Number(data.value);
              if (!Number.isNaN(h) && h > 0) {
                const next = Math.max(40, Math.min(h + 16, 8000));
                if (Math.abs(next - lastHeightRef.current) > 2) {
                  lastHeightRef.current = next;
                  setHeight(next);
                }
              }
            } else if (data?.type === 'link' && data.url) {
              openLink(String(data.url));
            }
          } catch {
            const h = parseInt(e.nativeEvent.data, 10);
            if (!isNaN(h) && h > 0) {
              const next = Math.max(40, Math.min(h + 16, 8000));
              if (Math.abs(next - lastHeightRef.current) > 2) {
                lastHeightRef.current = next;
                setHeight(next);
              }
            }
          }
        }}
        onShouldStartLoadWithRequest={(req) => {
          if (!req.url || req.url === 'about:blank') return true;
          if (/^(https?:|mailto:|tel:)/i.test(req.url)) {
            Linking.openURL(req.url).catch(() => {});
            return false;
          }
          return true;
        }}
        injectedJavaScript={injectedJs}
        style={{ backgroundColor: 'transparent' }}
        javaScriptEnabled={true}
        domStorageEnabled={true}
        scalesPageToFit={false}
        showsVerticalScrollIndicator={false}
        showsHorizontalScrollIndicator={false}
        setSupportMultipleWindows={false}
      />
    </View>
  );
};

export const MixedContentRenderer: React.FC<Props> = ({ content, contentParts, isDarkMode, theme, markdownStyles }) => {
  const markdownRules = useMemo(() => ({
    link: (node: any, children: any, _parent: any, styles: any) => {
      const url = node?.attributes?.href || '';
      return (
        <Text key={node.key} style={styles.link} onPress={() => openLink(url)}>
          {children}
        </Text>
      );
    },
  }), []);

  const renderTextWithHtml = (text: string, baseKey: number | string) => {
    if (!text) return null;
    const segments = extractSegments(text);
    return segments.map((seg, idx) => {
      const key = `${baseKey}-${idx}`;
      if (seg.type === 'html') {
        return <InlineHtmlMessage key={key} html={seg.content} isDark={isDarkMode} theme={theme} />;
      }
      if (!seg.content.trim()) return null;
      return (
        <View key={key} style={styles.markdownPart}>
          {/* @ts-ignore */}
          <Markdown style={markdownStyles} rules={markdownRules}>
            {seg.content}
          </Markdown>
        </View>
      );
    });
  };

  const renderPart = (part: MessageContentPart, index: number) => {
    switch (part.type) {
      case 'reasoning':
        return <ReasoningBlock key={index} content={part.content} isDarkMode={isDarkMode} theme={theme} markdownStyles={markdownStyles} />;
      case 'tool_call':
        return <ToolCallBlock key={index} part={part} isDarkMode={isDarkMode} theme={theme} />;
      case 'text':
        return renderTextWithHtml(part.content, index);
      default:
        return null;
    }
  };

  if (contentParts && contentParts.length > 0) {
    return <View style={styles.container}>{contentParts.map((part, index) => renderPart(part, index))}</View>;
  }

  return <View style={styles.container}>{renderTextWithHtml(content || '', 'fallback')}</View>;
};

const styles = StyleSheet.create({
  container: { width: '100%' },
  markdownPart: { width: '100%' },
});
