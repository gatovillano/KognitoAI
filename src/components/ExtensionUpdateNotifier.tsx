'use client';

import React, { useEffect, useState, useCallback } from 'react';
import { RefreshCw, X, Sparkles } from 'lucide-react';
import apiClient from '@/lib/api';

interface ExtensionUpdateEvent {
  id: string;
  extension_id: string;
  extension_name: string;
  updated_at: string;
  changed_files: string[];
  changed_count: number;
  installer_updated: boolean;
  backend_updated: boolean;
  frontend_updated: boolean;
  requires_restart: boolean;
  summary: string;
}

interface ExtensionUpdatesResponse {
  last_check_at: string | null;
  updates: ExtensionUpdateEvent[];
}

const DISMISSED_KEY = 'kognito_dismissed_ext_updates_v1';
const POLL_INTERVAL_MS = 60_000;

function readDismissed(): Set<string> {
  if (typeof window === 'undefined') return new Set();
  try {
    const raw = window.localStorage.getItem(DISMISSED_KEY);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? new Set(parsed.map(String)) : new Set();
  } catch {
    return new Set();
  }
}

function saveDismissed(ids: Set<string>) {
  if (typeof window === 'undefined') return;
  try {
    const arr = Array.from(ids).slice(-50);
    window.localStorage.setItem(DISMISSED_KEY, JSON.stringify(arr));
  } catch {
    // ignore storage errors
  }
}

export function ExtensionUpdateNotifier() {
  const [pending, setPending] = useState<ExtensionUpdateEvent[]>([]);

  const checkUpdates = useCallback(async () => {
    try {
      const resp = await apiClient.get<ExtensionUpdatesResponse>('/api/extensions/updates/status');
      const updates = resp.data?.updates || [];
      if (!updates.length) {
        setPending([]);
        return;
      }
      const dismissed = readDismissed();
      const unseen = updates.filter((u) => u.id && !dismissed.has(u.id));
      setPending(unseen.slice(0, 3));
    } catch {
      // Silencioso si el usuario aún no está autenticado o el servidor reinicia
    }
  }, []);

  useEffect(() => {
    checkUpdates();
    const timer = window.setInterval(checkUpdates, POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [checkUpdates]);

  const dismissOne = (id: string) => {
    const dismissed = readDismissed();
    dismissed.add(id);
    saveDismissed(dismissed);
    setPending((prev) => prev.filter((item) => item.id !== id));
  };

  const dismissAllAndReload = () => {
    const dismissed = readDismissed();
    pending.forEach((item) => dismissed.add(item.id));
    saveDismissed(dismissed);
    window.location.reload();
  };

  if (pending.length === 0) return null;

  return (
    <div className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 max-w-sm w-full pointer-events-auto">
      {pending.map((ev) => (
        <div
          key={ev.id}
          className="rounded-xl border border-border bg-card/95 backdrop-blur-md shadow-lg p-3.5 text-card-foreground animate-in fade-in slide-in-from-bottom-2"
        >
          <div className="flex items-start gap-2.5">
            <div className="mt-0.5 rounded-lg bg-primary/10 p-1.5 text-primary shrink-0">
              <Sparkles className="h-4 w-4" />
            </div>
            <div className="flex-1 min-w-0">
              <div className="flex items-center justify-between gap-2">
                <p className="text-xs font-semibold truncate">
                  Complemento actualizado: {ev.extension_name}
                </p>
                <button
                  type="button"
                  onClick={() => dismissOne(ev.id)}
                  className="text-muted-foreground hover:text-foreground transition-colors"
                  aria-label="Cerrar notificación"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
              <p className="text-xs text-muted-foreground mt-1 leading-relaxed">
                {ev.summary}
                {ev.requires_restart
                  ? ' Los cambios de backend se aplicarán al recargar o reiniciar el servicio.'
                  : ' Recarga la página para ver la versión más reciente.'}
              </p>
              <div className="mt-2.5 flex items-center gap-2">
                <button
                  type="button"
                  onClick={dismissAllAndReload}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-2.5 py-1 text-[11px] font-medium text-primary-foreground hover:bg-primary/90 transition-colors"
                >
                  <RefreshCw className="h-3 w-3" />
                  Recargar ahora
                </button>
                <button
                  type="button"
                  onClick={() => dismissOne(ev.id)}
                  className="inline-flex items-center rounded-lg px-2 py-1 text-[11px] text-muted-foreground hover:text-foreground transition-colors"
                >
                  Entendido
                </button>
              </div>
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}
