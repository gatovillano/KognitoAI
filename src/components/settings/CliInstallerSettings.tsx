"use client";

import React, { useEffect, useState } from 'react';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Check, Copy, Terminal, Sparkles, ShieldCheck } from 'lucide-react';
import { toast } from 'sonner';

const DEFAULT_CLI_DOMAIN = 'https://kognitoai.cloud';

export const CliInstallerSettings: React.FC = () => {
  const [origin, setOrigin] = useState<string>(DEFAULT_CLI_DOMAIN);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  useEffect(() => {
    if (typeof window !== 'undefined' && window.location.origin) {
      const current = window.location.origin;
      if (!current.includes('localhost') && !current.includes('127.0.0.1')) {
        setOrigin(current);
      } else {
        setOrigin(current);
      }
    }
  }, []);

  const installCommand = `curl -fsSL ${origin}/api/cli/install.sh | bash`;

  const copyToClipboard = async (text: string, key: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      toast.success('Comando copiado al portapapeles.');
      setTimeout(() => setCopiedKey(null), 2000);
    } catch {
      toast.error('No se pudo copiar al portapapeles.');
    }
  };

  return (
    <div className="space-y-6">
      <Card>
        <CardHeader>
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Terminal className="h-5 w-5 text-primary" />
              <CardTitle>Kognito AI CLI (`kai`)</CardTitle>
            </div>
            <Badge variant="secondary">v2.0 • Streaming + PTY</Badge>
          </div>
          <CardDescription>
            Instala Kognito AI en tu terminal con un solo comando y úsalo desde cualquier carpeta ejecutando{' '}
            <code className="px-1.5 py-0.5 rounded bg-muted font-mono text-xs">kai</code>.
          </CardDescription>
        </CardHeader>

        <CardContent className="space-y-6">
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-sm font-medium">1. Instalación rápida (Linux / macOS)</span>
              <span className="text-xs text-muted-foreground">Requiere Python 3.10+ y curl</span>
            </div>
            <div className="flex items-center justify-between gap-3 rounded-lg border bg-zinc-950 text-zinc-100 px-4 py-3 font-mono text-sm">
              <code className="overflow-x-auto whitespace-nowrap">{installCommand}</code>
              <Button
                type="button"
                size="sm"
                variant="secondary"
                className="shrink-0"
                onClick={() => copyToClipboard(installCommand, 'install')}
              >
                {copiedKey === 'install' ? (
                  <>
                    <Check className="h-4 w-4 mr-1.5 text-green-500" />
                    Copiado
                  </>
                ) : (
                  <>
                    <Copy className="h-4 w-4 mr-1.5" />
                    Copiar
                  </>
                )}
              </Button>
            </div>
            <p className="text-xs text-muted-foreground">
              El instalador crea un entorno aislado en <code>~/.kognito/venv</code>, enlaza <code>~/.local/bin/kai</code> y
              preconfigura automáticamente la URL del servidor (<code>{origin}</code>).
            </p>
          </div>

          <div className="grid gap-4 md:grid-cols-2">
            <div className="rounded-lg border p-4 space-y-2">
              <div className="flex items-center gap-2 text-sm font-medium">
                <ShieldCheck className="h-4 w-4 text-primary" />
                2. Inicia sesión una sola vez
              </div>
              <div className="flex items-center justify-between rounded bg-muted px-3 py-2 font-mono text-xs">
                <code>kai login</code>
                <button
                  type="button"
                  onClick={() => copyToClipboard('kai login', 'login')}
                  className="text-muted-foreground hover:text-foreground"
                  title="Copiar"
                >
                  {copiedKey === 'login' ? <Check className="h-3.5 w-3.5 text-green-500" /> : <Copy className="h-3.5 w-3.5" />}
                </button>
              </div>
              <p className="text-xs text-muted-foreground">
                Autentícate con tu email o código de Telegram; no necesitas ingresar la URL manualmente.
              </p>
            </div>

            <div className="rounded-lg border p-4 space-y-2">
              <div className="flex items-center gap-2 text-sm font-medium">
                <Sparkles className="h-4 w-4 text-primary" />
                3. Comienza a usar KAI
              </div>
              <div className="flex items-center justify-between rounded bg-muted px-3 py-2 font-mono text-xs">
                <code>kai chat</code>
                <button
                  type="button"
                  onClick={() => copyToClipboard('kai chat', 'chat')}
                  className="text-muted-foreground hover:text-foreground"
                  title="Copiar"
                >
                  {copiedKey === 'chat' ? <Check className="h-3.5 w-3.5 text-green-500" /> : <Copy className="h-3.5 w-3.5" />}
                </button>
              </div>
              <p className="text-xs text-muted-foreground">
                Incluye terminal PTY embebida, razonamiento en vivo, autocompletado con <code>Tab</code> y adjuntos con{' '}
                <code>@archivo</code>.
              </p>
            </div>
          </div>

          <div className="rounded-lg border bg-muted/40 p-4 space-y-2">
            <p className="text-sm font-medium">Comandos útiles incluidos</p>
            <ul className="grid gap-1.5 text-xs text-muted-foreground sm:grid-cols-2 font-mono">
              <li><span className="text-foreground font-semibold">kai ask &quot;...&quot;</span> — Consulta rápida / pipes stdin</li>
              <li><span className="text-foreground font-semibold">kai terminal</span> — Shell PTY remota interactiva</li>
              <li><span className="text-foreground font-semibold">kai status</span> — Verifica conexión y sesión</li>
              <li><span className="text-foreground font-semibold">kai task / note / ws</span> — Gestión directa</li>
            </ul>
          </div>
        </CardContent>
      </Card>
    </div>
  );
};
