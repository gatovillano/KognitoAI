'use client';
import React, { useState } from 'react';
import { Moon, Sun } from 'lucide-react';
import { Button } from '@/components/ui/button';

interface SafeHtmlViewerProps {
  htmlContent: string;
}

export function SafeHtmlViewer({ htmlContent }: SafeHtmlViewerProps) {
  const [darkReadingMode, setDarkReadingMode] = useState(false);

  return (
    <div className="flex flex-col h-full w-full rounded-xl border border-border/40 overflow-hidden bg-card/50">
      <div className="flex items-center justify-between px-3 py-1.5 bg-muted/40 border-b border-border/40 shrink-0">
        <span className="text-[11px] font-medium text-muted-foreground">
          Vista del mensaje
        </span>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => setDarkReadingMode(prev => !prev)}
          className="h-6 px-2 text-[11px] rounded-lg gap-1.5 text-muted-foreground hover:text-foreground"
          title={darkReadingMode ? 'Cambiar a fondo claro original' : 'Activar modo lectura oscuro'}
        >
          {darkReadingMode ? (
            <>
              <Sun className="h-3 w-3" />
              <span>Fondo claro</span>
            </>
          ) : (
            <>
              <Moon className="h-3 w-3" />
              <span>Modo lectura oscuro</span>
            </>
          )}
        </Button>
      </div>
      <div className="flex-1 w-full bg-white overflow-hidden">
        <iframe
          srcDoc={htmlContent}
          sandbox="allow-popups allow-popups-to-escape-sandbox"
          className={`w-full h-full border-none bg-white min-h-[360px] transition-[filter] duration-200 ${
            darkReadingMode ? 'invert hue-rotate-180' : ''
          }`}
          title="Contenido del Email"
        />
      </div>
    </div>
  );
}
