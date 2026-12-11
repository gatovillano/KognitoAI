'use client';

import React from 'react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Crown, Loader2, MessageSquare, Volume2, Wrench } from 'lucide-react';
import { BoardroomAgent } from './types';

interface AgentAvatarCardProps {
  agent: BoardroomAgent;
  state: 'idle' | 'thinking' | 'speaking';
  activeToolName?: string | null;
  audioLevel: number; // 0..1
  isTargeted: boolean;
  onSelectTarget: (agentId: string) => void;
}

export const AgentAvatarCard: React.FC<AgentAvatarCardProps> = ({
  agent,
  state,
  activeToolName,
  audioLevel,
  isTargeted,
  onSelectTarget,
}) => {
  const isSpeaking = state === 'speaking';
  const isThinking = state === 'thinking';
  const scale = isSpeaking ? 1 + Math.min(audioLevel * 0.25, 0.25) : 1;

  return (
    <Card
      data-state={isSpeaking ? 'speaking' : isThinking ? 'thinking' : 'idle'}
      data-targeted={isTargeted}
      className="kb-stage-card kb-panel p-5 flex flex-col items-center justify-between hover:translate-y-0"
      style={{ '--kb-agent-color': agent.avatar_color || 'hsl(var(--primary))' } as React.CSSProperties}
    >
      <div
        className="absolute inset-0 opacity-0 group-hover:opacity-100 transition-opacity duration-500 pointer-events-none"
        style={{ background: `linear-gradient(150deg, ${agent.avatar_color}26 0%, transparent 55%)` }}
      />
      {/* Top badges */}
      <div className="w-full flex items-center justify-between gap-2 mb-3">
        <Badge variant="outline" className="text-[11px] font-normal truncate max-w-[140px]">
          {agent.department || 'General'}
        </Badge>
        <div className="flex items-center gap-1">
          {agent.is_moderator && (
            <Badge className="text-[10px] bg-indigo-500/15 text-indigo-400 border-indigo-500/30 gap-1">
              <Crown className="h-3 w-3" /> Mod
            </Badge>
          )}
          {isSpeaking && (
            <Badge className="text-[10px] bg-emerald-500/15 text-emerald-400 border-emerald-500/30 gap-1">
              <Volume2 className="h-3 w-3 animate-pulse" /> Hablando
            </Badge>
          )}
          {isThinking && (
            <Badge
              className="text-[10px] bg-amber-500/15 text-amber-400 border-amber-500/30 gap-1 max-w-[140px]"
              title={activeToolName ? `Ejecutando herramienta: ${activeToolName}` : 'Pensando'}
            >
              {activeToolName ? (
                <>
                  <Wrench className="h-3 w-3 animate-pulse shrink-0" />
                  <span className="truncate">{activeToolName}</span>
                </>
              ) : (
                <>
                  <Loader2 className="h-3 w-3 animate-spin shrink-0" />
                  <span>Pensando</span>
                </>
              )}
            </Badge>
          )}
        </div>
      </div>

      {/* Reactive Avatar */}
      <div className="relative my-4 flex items-center justify-center">
        {isSpeaking && (
          <>
            <span className="kb-halo" style={{ width: 88, height: 88 }} />
            <span className="kb-halo kb-halo--delay" style={{ width: 88, height: 88 }} />
            <div
              className="absolute rounded-full opacity-30 blur-md transition-transform duration-75"
              style={{
                width: 98,
                height: 98,
                backgroundColor: agent.avatar_color,
                transform: `scale(${scale * 1.12})`,
              }}
            />
          </>
        )}
        <div
          className="kb-agent-avatar relative h-20 w-20 rounded-full flex items-center justify-center text-3xl transition-transform duration-100 select-none border-2 border-background"
          style={{
            backgroundColor: agent.avatar_color,
            transform: `scale(${scale})`,
          }}
        >
          <span>{agent.avatar_emoji || agent.name.slice(0, 2).toUpperCase()}</span>
          {isSpeaking && (
            <span className="kb-dot kb-dot--on absolute -bottom-0.5 -right-0.5 h-3.5 w-3.5 ring-2 ring-background" />
          )}
        </div>
      </div>

      {/* Equalizer bars (animado por CSS; la altura base sigue al nivel de audio) */}
      <div
        className="kb-eq my-1"
        data-active={isSpeaking}
        data-thinking={isThinking}
        aria-hidden="true"
      >
        {[0.45, 0.85, 1, 0.7, 0.5].map((mult, idx) => (
          <span
            key={idx}
            style={
              isSpeaking
                ? { height: `${Math.max(5, Math.round((0.3 + audioLevel * 0.7) * mult * 18))}px` }
                : undefined
            }
          />
        ))}
      </div>

      {/* Identity */}
      <div className="text-center mt-1 mb-3">
        <h3 className="font-semibold text-sm leading-tight">{agent.name}</h3>
        <p className="text-xs text-muted-foreground line-clamp-1 mt-0.5">{agent.role_title}</p>
      </div>

      {/* Target action */}
      <Button
        size="sm"
        variant={isTargeted ? 'secondary' : 'ghost'}
        className="w-full h-8 rounded-xl text-xs gap-1.5 relative z-10"
        onClick={() => onSelectTarget(agent.id)}
      >
        <MessageSquare className="h-3 w-3" />
        {isTargeted ? 'Dirigiéndote a él/ella' : `Hablar a ${agent.name}`}
      </Button>
    </Card>
  );
};
