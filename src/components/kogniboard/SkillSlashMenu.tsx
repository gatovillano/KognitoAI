'use client';

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Sparkles, RefreshCw, Loader2 } from 'lucide-react';
import apiClient from '@/lib/api';

export interface SkillMetadata {
  id: string;
  name?: string;
  description?: string;
  type?: string;
}

interface UseSkillSlashMenuOptions {
  value: string;
  onChange: (nextValue: string) => void;
  workspaceName?: string | null;
  textareaRef: React.RefObject<HTMLTextAreaElement | null>;
}

export function useSkillSlashMenu({
  value,
  onChange,
  workspaceName,
  textareaRef,
}: UseSkillSlashMenuOptions) {
  const [isOpen, setIsOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [wordStartIndex, setWordStartIndex] = useState(0);
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [skills, setSkills] = useState<SkillMetadata[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const cacheRef = useRef<SkillMetadata[] | null>(null);
  const lastWorkspaceRef = useRef<string | null | undefined>(workspaceName);

  useEffect(() => {
    if (lastWorkspaceRef.current !== workspaceName) {
      lastWorkspaceRef.current = workspaceName;
      cacheRef.current = null;
    }
  }, [workspaceName]);

  const fetchSkills = useCallback(
    async (forceRefresh = false) => {
      if (!forceRefresh && cacheRef.current) {
        setSkills(cacheRef.current);
        return cacheRef.current;
      }
      setIsLoading(true);
      try {
        const params: Record<string, string> = {};
        if (workspaceName) params.workspace_name = workspaceName;
        if (forceRefresh) params.force_refresh = 'true';
        const res = await apiClient.get('/api/skills/available', { params });
        const list: SkillMetadata[] = Array.isArray(res.data?.skills) ? res.data.skills : [];
        cacheRef.current = list;
        setSkills(list);
        return list;
      } catch (err) {
        console.warn('[KogniBoard] Error cargando /api/skills/available:', err);
        return [];
      } finally {
        setIsLoading(false);
      }
    },
    [workspaceName]
  );

  const filteredSkills = React.useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return skills.slice(0, 20);
    return skills
      .filter((s) => {
        const id = (s.id || '').toLowerCase();
        const name = (s.name || '').toLowerCase();
        const desc = (s.description || '').toLowerCase();
        return id.includes(q) || name.includes(q) || desc.includes(q);
      })
      .slice(0, 20);
  }, [skills, query]);

  const closeMenu = useCallback(() => {
    setIsOpen(false);
    setQuery('');
    setSelectedIndex(0);
  }, []);

  const handleInputChange = useCallback(
    (e: React.ChangeEvent<HTMLTextAreaElement>) => {
      const nextVal = e.target.value;
      onChange(nextVal);

      const cursorPos = e.target.selectionStart ?? nextVal.length;
      const textBeforeCursor = nextVal.slice(0, cursorPos);
      const match = /(?:^|\s)(\/)([^\s]*)$/.exec(textBeforeCursor);

      if (match) {
        const q = match[2] || '';
        const startIdx = match.index + (/^\s/.test(match[0]) ? 1 : 0);
        setWordStartIndex(startIdx);
        setQuery(q);
        setSelectedIndex(0);
        setIsOpen(true);
        void fetchSkills(false);
      } else if (isOpen) {
        closeMenu();
      }
    },
    [onChange, fetchSkills, isOpen, closeMenu]
  );

  const selectSkill = useCallback(
    (skill: SkillMetadata) => {
      const el = textareaRef.current;
      const cursorPos = el?.selectionStart ?? value.length;
      const before = value.slice(0, wordStartIndex);
      const after = value.slice(cursorPos);
      const insertion = `/${skill.id} `;
      const nextVal = `${before}${insertion}${after}`;
      onChange(nextVal);
      closeMenu();

      requestAnimationFrame(() => {
        if (el) {
          const nextCursor = before.length + insertion.length;
          el.focus();
          el.setSelectionRange(nextCursor, nextCursor);
        }
      });
    },
    [textareaRef, value, wordStartIndex, onChange, closeMenu]
  );

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLTextAreaElement>): boolean => {
      if (!isOpen) return false;

      if (e.key === 'Escape') {
        e.preventDefault();
        closeMenu();
        return true;
      }

      if (filteredSkills.length === 0) return false;

      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setSelectedIndex((prev) => (prev + 1) % filteredSkills.length);
        return true;
      }
      if (e.key === 'ArrowUp') {
        e.preventDefault();
        setSelectedIndex((prev) => (prev - 1 + filteredSkills.length) % filteredSkills.length);
        return true;
      }
      if (e.key === 'Enter' || e.key === 'Tab') {
        e.preventDefault();
        const chosen = filteredSkills[selectedIndex] || filteredSkills[0];
        if (chosen) selectSkill(chosen);
        return true;
      }
      return false;
    },
    [isOpen, filteredSkills, selectedIndex, selectSkill, closeMenu]
  );

  const refreshSkills = useCallback(() => {
    void fetchSkills(true);
  }, [fetchSkills]);

  return {
    isOpen,
    query,
    filteredSkills,
    selectedIndex,
    setSelectedIndex,
    isLoading,
    handleInputChange,
    handleKeyDown,
    selectSkill,
    closeMenu,
    refreshSkills,
  };
}

interface SkillSlashMenuProps {
  isOpen: boolean;
  skills: SkillMetadata[];
  selectedIndex: number;
  isLoading: boolean;
  onSelect: (skill: SkillMetadata) => void;
  onHover: (index: number) => void;
  onRefresh: () => void;
}

export const SkillSlashMenu: React.FC<SkillSlashMenuProps> = ({
  isOpen,
  skills,
  selectedIndex,
  isLoading,
  onSelect,
  onHover,
  onRefresh,
}) => {
  if (!isOpen) return null;

  return (
    <div className="absolute bottom-full left-0 right-0 mb-2 z-50 rounded-lg border border-border bg-popover text-popover-foreground shadow-lg overflow-hidden">
      <div className="flex items-center justify-between px-3 py-1.5 border-b border-border/60 bg-muted/40 text-xs text-muted-foreground">
        <span className="flex items-center gap-1.5 font-medium">
          <Sparkles className="h-3.5 w-3.5 text-primary" />
          Skills disponibles ({skills.length})
        </span>
        <button
          type="button"
          onMouseDown={(e) => {
            e.preventDefault();
            onRefresh();
          }}
          className="inline-flex items-center gap-1 text-[11px] hover:text-foreground transition-colors"
          title="Recargar listado de skills"
        >
          <RefreshCw className={`h-3 w-3 ${isLoading ? 'animate-spin' : ''}`} />
          Actualizar
        </button>
      </div>

      <div className="max-h-60 overflow-y-auto py-1">
        {isLoading && skills.length === 0 ? (
          <div className="flex items-center justify-center gap-2 py-4 text-xs text-muted-foreground">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            Cargando skills...
          </div>
        ) : skills.length === 0 ? (
          <div className="px-3 py-3 text-xs text-muted-foreground text-center">
            No se encontraron skills que coincidan.
          </div>
        ) : (
          skills.map((skill, idx) => {
            const active = idx === selectedIndex;
            return (
              <button
                key={skill.id}
                type="button"
                onMouseDown={(e) => {
                  e.preventDefault();
                  onSelect(skill);
                }}
                onMouseEnter={() => onHover(idx)}
                className={`w-full text-left px-3 py-2 flex flex-col gap-0.5 transition-colors ${
                  active ? 'bg-accent text-accent-foreground' : 'hover:bg-accent/50'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-xs font-semibold text-primary">
                    /{skill.id}
                  </span>
                  {skill.name && skill.name !== skill.id && (
                    <span className="text-[11px] text-muted-foreground truncate">
                      {skill.name}
                    </span>
                  )}
                </div>
                {skill.description && (
                  <p className="text-[11px] text-muted-foreground line-clamp-1">
                    {skill.description}
                  </p>
                )}
              </button>
            );
          })
        )}
      </div>
    </div>
  );
};
