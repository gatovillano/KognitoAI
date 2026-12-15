"use client";

import React, { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { toast } from 'sonner';
import apiClient from '@/lib/api';

const TELEGRAM_BOT_USERNAME =
  process.env.NEXT_PUBLIC_TELEGRAM_BOT_USERNAME || 'KognitoAIBot';

interface TelegramStatus {
  linked: boolean;
  telegram_id?: string | null;
}

/**
 * Enlace de Telegram a la cuenta creada con correo.
 *
 * Flujo beta cerrada: la cuenta nace solo con correo + invitación.
 * Telegram nunca crea cuentas (callback fail-closed); este widget
 * usa el Login Widget ya autenticado en la sesión actual y llama
 * POST /api/auth/telegram/link, que exige sesión iniciada.
 */
export const TelegramLinkSettings: React.FC = () => {
  const [status, setStatus] = useState<TelegramStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [linking, setLinking] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await apiClient.get<TelegramStatus>('/api/auth/telegram/status');
        if (!cancelled) setStatus(res.data);
      } catch (err: any) {
        if (!cancelled) {
          setStatus({ linked: false });
          setError(err?.response?.data?.detail || 'No se pudo consultar el estado de Telegram.');
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    if (loading || status?.linked) return;

    (window as any).onTelegramLink = async (user: any) => {
      setLinking(true);
      setError('');
      try {
        const res = await apiClient.post<TelegramStatus>('/api/auth/telegram/link', user);
        setStatus(res.data);
        toast.success('Telegram enlazado a tu cuenta. Ya puedes iniciar sesión con Telegram.');
      } catch (err: any) {
        const detail =
          err?.response?.data?.detail ||
          'No se pudo enlazar Telegram. Inténtalo de nuevo.';
        setError(detail);
        toast.error(detail);
      } finally {
        setLinking(false);
      }
    };

    const container = document.getElementById('telegram-link-widget-container');
    if (container) {
      container.innerHTML = '';
      const widget = document.createElement('script');
      widget.async = true;
      widget.src = 'https://telegram.org/js/telegram-widget.js?22';
      widget.setAttribute('data-telegram-login', TELEGRAM_BOT_USERNAME);
      widget.setAttribute('data-size', 'large');
      widget.setAttribute('data-onauth', 'onTelegramLink(user)');
      widget.setAttribute('data-request-access', 'write');
      container.appendChild(widget);
    }

    return () => {
      delete (window as any).onTelegramLink;
    };
  }, [loading, status?.linked]);

  return (
    <div className="border-t border-border pt-6 space-y-3 max-w-md">
      <div className="flex items-center gap-2">
        <h4 className="text-sm font-bold">Telegram vinculado</h4>
        {status?.linked ? (
          <Badge variant="secondary">Enlazado</Badge>
        ) : (
          <Badge variant="outline">Sin enlazar</Badge>
        )}
      </div>
      <p className="text-xs text-muted-foreground">
        Tu cuenta se crea con correo e invitación. Enlaza aquí tu Telegram
        para poder entrar con el botón «Iniciar sesión con Telegram» la
        próxima vez. Si tu Telegram ya pertenece a otra cuenta, el enlace
        será rechazado.
      </p>

      {loading ? (
        <p className="text-xs text-muted-foreground">Consultando estado…</p>
      ) : status?.linked ? (
        <p className="text-sm">
          Telegram enlazado{status.telegram_id ? ` (ID ${status.telegram_id})` : ''}.
          Ya puedes usar «Iniciar sesión con Telegram» en la pantalla de acceso.
        </p>
      ) : (
        <div className="space-y-2">
          <div id="telegram-link-widget-container" className="flex justify-start min-h-[48px]" />
          {linking && <p className="text-xs text-muted-foreground">Enlazando…</p>}
          <p className="text-[11px] text-muted-foreground">
            Si el botón no aparece, desactiva el bloqueador de anuncios para
            telegram.org y recarga esta página.
          </p>
        </div>
      )}

      {error && (
        <p className="text-sm text-[#9A5B06] bg-[#FEF6E7] border border-[#F5D69E] rounded-lg px-3 py-2">
          {error}
        </p>
      )}
    </div>
  );
};

export default TelegramLinkSettings;
