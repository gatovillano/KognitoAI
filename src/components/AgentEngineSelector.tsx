'use client';

import React, { useState, useEffect, useCallback } from 'react';
import { Button } from '@/components/ui/button';
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from '@/components/ui/popover';
import { Badge } from '@/components/ui/badge';
import {
  Sparkles,
  Orbit,
  Terminal,
  ChevronDown,
  Check,
  Cpu,
} from 'lucide-react';
import { toast } from 'sonner';
import apiClient from '@/lib/api';

export interface AgentEngineInfo {
  id: string;
  name: string;
  short_name: string;
  description: string;
  protocol: 'native' | 'acp';
  available: boolean;
  icon?: string;
  binary?: string | null;
}

export interface AgentEngineModel {
  id: string;
  name: string;
  is_current?: boolean;
}

const ENGINE_STORAGE_KEY = 'kognito_agent_engine';
const ENGINE_MODEL_STORAGE_PREFIX = 'kognito_agent_engine_model_';
export const AGENT_ENGINE_CHANGE_EVENT = 'kognito:agent-engine-changed';

export const DEFAULT_ENGINES: AgentEngineInfo[] = [
  {
    id: 'native',
    name: 'KognitoAI Nativo',
    short_name: 'Kognito',
    description: 'Motor nativo con herramientas locales, RAG y proveedores LLM.',
    protocol: 'native',
    available: true,
    icon: 'sparkles',
  },
  {
    id: 'antigravity',
    name: 'Antigravity (ACP)',
    short_name: 'Antigravity',
    description: 'Agente completo Antigravity vía JSON-RPC ACP + MCP de KognitoAI.',
    protocol: 'acp',
    available: false,
    icon: 'orbit',
    binary: 'agy',
  },
  {
    id: 'opencode',
    name: 'OpenCode (ACP)',
    short_name: 'OpenCode',
    description: 'Agente completo OpenCode vía JSON-RPC ACP + MCP de KognitoAI.',
    protocol: 'acp',
    available: false,
    icon: 'terminal',
    binary: 'opencode',
  },
];

export function getSelectedAgentEngine(): { engine: string; model: string } {
  if (typeof window === 'undefined') {
    return { engine: 'native', model: '' };
  }
  const engine = localStorage.getItem(ENGINE_STORAGE_KEY) || 'native';
  const model =
    engine === 'native'
      ? ''
      : localStorage.getItem(`${ENGINE_MODEL_STORAGE_PREFIX}${engine}`) || '';
  return { engine, model };
}

export function setStoredAgentEngine(
  engine: string,
  model?: string,
  options?: { syncRemote?: boolean }
) {
  if (typeof window === 'undefined') return;
  localStorage.setItem(ENGINE_STORAGE_KEY, engine);
  if (model !== undefined && engine !== 'native') {
    if (model) {
      localStorage.setItem(`${ENGINE_MODEL_STORAGE_PREFIX}${engine}`, model);
    } else {
      localStorage.removeItem(`${ENGINE_MODEL_STORAGE_PREFIX}${engine}`);
    }
  }
  const current = getSelectedAgentEngine();
  window.dispatchEvent(
    new CustomEvent(AGENT_ENGINE_CHANGE_EVENT, {
      detail: current,
    })
  );
  if (options?.syncRemote !== false) {
    void apiClient
      .put('/api/agent-engines/preference', {
        engine: current.engine,
        model: current.model || null,
      })
      .catch((err) => {
        console.warn('No se pudo sincronizar el motor de agente en el servidor:', err);
      });
  }
}

const EngineIcon: React.FC<{ engineId: string; className?: string }> = ({
  engineId,
  className = 'h-3.5 w-3.5',
}) => {
  if (engineId === 'antigravity') return <Orbit className={className} />;
  if (engineId === 'opencode') return <Terminal className={className} />;
  if (engineId === 'native') return <Sparkles className={className} />;
  return <Cpu className={className} />;
};

export const AgentEngineSelector: React.FC = () => {
  const [isOpen, setIsOpen] = useState(false);
  const [engines, setEngines] = useState<AgentEngineInfo[]>(DEFAULT_ENGINES);
  const [selectedEngine, setSelectedEngine] = useState<string>('native');

  useEffect(() => {
    const sync = () => {
      const current = getSelectedAgentEngine();
      setSelectedEngine(current.engine);
    };
    sync();
    window.addEventListener(AGENT_ENGINE_CHANGE_EVENT, sync);
    return () => window.removeEventListener(AGENT_ENGINE_CHANGE_EVENT, sync);
  }, []);

  const fetchEngines = useCallback(async () => {
    try {
      const res = await apiClient.get('/api/agent-engines');
      if (Array.isArray(res?.data?.engines) && res.data.engines.length > 0) {
        const fetched: AgentEngineInfo[] = res.data.engines;
        setEngines(fetched);
        const storedRaw =
          typeof window !== 'undefined'
            ? localStorage.getItem(ENGINE_STORAGE_KEY)
            : null;
        if (!storedRaw && res?.data?.selected_engine) {
          const remoteMatch = fetched.find(
            (e) => e.id === res.data.selected_engine && e.available
          );
          if (remoteMatch) {
            setSelectedEngine(remoteMatch.id);
            setStoredAgentEngine(
              remoteMatch.id,
              res.data.selected_model || undefined,
              { syncRemote: false }
            );
            return;
          }
        }
        const current = getSelectedAgentEngine();
        if (current.engine && current.engine !== 'native') {
          const match = fetched.find((e) => e.id === current.engine);
          if (!match || !match.available) {
            setSelectedEngine('native');
            setStoredAgentEngine('native');
          }
        }
      }
    } catch (err) {
      console.error('Error cargando motores de agente:', err);
    }
  }, []);

  useEffect(() => {
    void fetchEngines();
  }, [fetchEngines]);

  useEffect(() => {
    if (isOpen) {
      void fetchEngines();
    }
  }, [isOpen, fetchEngines]);

  const handleSelectEngine = (engine: AgentEngineInfo) => {
    if (!engine.available) {
      toast.error(
        `El motor ${engine.name} no está disponible (falta el binario '${engine.binary}').`
      );
      return;
    }
    setSelectedEngine(engine.id);
    setStoredAgentEngine(engine.id);
    setIsOpen(false);
    toast.success(`Motor de agente: ${engine.name}`);
  };

  const activeSpec =
    engines.find((e) => e.id === selectedEngine) || DEFAULT_ENGINES[0];
  const isAcpActive = activeSpec.protocol === 'acp';

  return (
    <Popover open={isOpen} onOpenChange={setIsOpen}>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className={`h-8 px-2.5 rounded-xl text-xs font-medium flex items-center gap-1.5 transition-all shrink-0 ${
            isAcpActive
              ? 'bg-emerald-500/15 text-emerald-400 hover:bg-emerald-500/25 border border-emerald-500/30'
              : 'bg-muted/40 text-muted-foreground hover:bg-accent/50 hover:text-foreground border border-border/50'
          }`}
          title={`Motor de agente activo: ${activeSpec.name}`}
        >
          <EngineIcon engineId={activeSpec.id} className="h-3.5 w-3.5 shrink-0" />
          <span className="max-w-[90px] truncate hidden sm:inline">
            {activeSpec.short_name}
          </span>
          <ChevronDown className="h-3 w-3 opacity-60 shrink-0" />
        </Button>
      </PopoverTrigger>

      <PopoverContent
        align="start"
        side="top"
        className="w-80 p-3 rounded-2xl border border-border/60 bg-popover/95 backdrop-blur-xl shadow-xl space-y-2.5"
      >
        <div className="flex items-center justify-between pb-1.5 border-b border-border/40">
          <div className="flex items-center gap-2">
            <Cpu className="h-4 w-4 text-primary" />
            <span className="text-xs font-semibold uppercase tracking-wider text-foreground/90">
              Motor de Agente
            </span>
          </div>
          <Badge variant="outline" className="text-[10px] px-1.5 py-0">
            {isAcpActive ? 'ACP JSON-RPC' : 'Nativo'}
          </Badge>
        </div>

        <div className="space-y-1.5">
          {engines.map((engine) => {
            const isSelected = engine.id === selectedEngine;
            return (
              <button
                key={engine.id}
                type="button"
                disabled={!engine.available}
                onClick={() => handleSelectEngine(engine)}
                className={`w-full text-left p-2.5 rounded-xl border transition-all flex items-start justify-between gap-2 ${
                  isSelected
                    ? 'border-primary/50 bg-primary/10'
                    : engine.available
                    ? 'border-border/40 hover:bg-accent/50'
                    : 'border-border/20 opacity-50 cursor-not-allowed'
                }`}
              >
                <div className="flex items-start gap-2.5 min-w-0">
                  <div
                    className={`mt-0.5 p-1.5 rounded-lg ${
                      isSelected
                        ? 'bg-primary/20 text-primary'
                        : 'bg-muted text-muted-foreground'
                    }`}
                  >
                    <EngineIcon engineId={engine.id} className="h-3.5 w-3.5" />
                  </div>
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <span className="text-xs font-semibold text-foreground truncate">
                        {engine.name}
                      </span>
                      {!engine.available && (
                        <Badge
                          variant="destructive"
                          className="text-[9px] px-1 py-0"
                        >
                          No instalado
                        </Badge>
                      )}
                    </div>
                    <p className="text-[11px] text-muted-foreground leading-snug mt-0.5">
                      {engine.description}
                    </p>
                  </div>
                </div>
                {isSelected && (
                  <Check className="h-4 w-4 text-primary shrink-0 mt-1" />
                )}
              </button>
            );
          })}
        </div>

        {isAcpActive && (
          <p className="text-[10px] text-muted-foreground/75 leading-tight pt-1 border-t border-border/30">
            El selector de modelos de la barra ahora muestra los modelos de{' '}
            <span className="font-medium text-foreground/80">
              {activeSpec.short_name}
            </span>
            .
          </p>
        )}
      </PopoverContent>
    </Popover>
  );
};
