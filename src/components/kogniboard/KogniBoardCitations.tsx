'use client';

import React, { useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, FileText, Globe, GraduationCap } from 'lucide-react';
import { Source, SourceButton, isAcademicSource } from '@/components/SourceButton';
import {
  collectSourcesFromMessage,
  getSourceIdentityKey,
  processMessageWithCitations,
} from '@/lib/chatUtils';
import { MarkdownRenderer } from '@/components/MarkdownRenderer';

interface KogniBoardCitedContentProps {
  content: string;
  sources?: any[];
  className?: string;
}

/**
 * Renderiza contenido Markdown con citas interactivas [1], [2] usando el sistema
 * canónico de citación de KognitoAI (`MarkdownRenderer` + `SourceButton`) y muestra
 * una lista colapsable de fuentes debajo cuando el agente tiene fuentes citables.
 */
export const KogniBoardCitedContent: React.FC<KogniBoardCitedContentProps> = ({
  content,
  sources,
  className = '',
}) => {
  const [expanded, setExpanded] = useState(false);

  const { citationSources, additionalSources } = useMemo(
    () => collectSourcesFromMessage(sources, undefined, content || ''),
    [sources, content]
  );

  const { contentParts, citedSources, resolvedSources } = useMemo(
    () => processMessageWithCitations(content || '', citationSources),
    [content, citationSources]
  );

  const citationNumberBySource = useMemo(
    () =>
      new Map<string, number>(
        resolvedSources.map((src, idx) => [getSourceIdentityKey(src), idx + 1])
      ),
    [resolvedSources]
  );

  const displaySources: Source[] =
    citedSources.length > 0
      ? citedSources
      : citationSources.length > 0
      ? citationSources
      : additionalSources;

  const academicSources = displaySources.filter((s) => isAcademicSource(s));
  const remainingSources = displaySources.filter((s) => !isAcademicSource(s));
  const searchSources = remainingSources.filter(
    (s) => (s.type === 'web' || s.type === 'github') && s.url?.startsWith('http')
  );
  const localSources = remainingSources.filter(
    (s) => !((s.type === 'web' || s.type === 'github') && s.url?.startsWith('http'))
  );

  return (
    <div className={className}>
      <MarkdownRenderer
        content={content || ''}
        contentParts={contentParts}
      />

      {displaySources.length > 0 && (
        <div className="mt-2 pt-2 border-t border-border/30">
          <button
            type="button"
            onClick={() => setExpanded((prev) => !prev)}
            className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-medium border border-border/50 bg-muted/30 hover:bg-muted/60 text-muted-foreground hover:text-foreground transition-colors"
          >
            {academicSources.length > 0 && (
              <GraduationCap className="h-3 w-3 text-rose-500" />
            )}
            {localSources.length > 0 && (
              <FileText className="h-3 w-3 text-sky-500" />
            )}
            {searchSources.length > 0 && (
              <Globe className="h-3 w-3 text-blue-500" />
            )}
            <span>
              {displaySources.length === 1
                ? '1 fuente'
                : `${displaySources.length} fuentes`}
            </span>
            {expanded ? (
              <ChevronDown className="h-3 w-3" />
            ) : (
              <ChevronRight className="h-3 w-3" />
            )}
          </button>

          {expanded && (
            <div className="mt-2 space-y-1.5">
              {displaySources.map((src, idx) => (
                <SourceButton
                  key={`${getSourceIdentityKey(src)}-${idx}`}
                  source={src}
                  citationNumber={
                    citationNumberBySource.get(getSourceIdentityKey(src)) ??
                    idx + 1
                  }
                  showTitle
                />
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
