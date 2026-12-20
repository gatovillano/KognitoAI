'use client';

import React, { Suspense, useEffect, useRef } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import apiClient from '@/lib/api';

function EmailOAuthCallbackContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const hasProcessedRef = useRef(false);

  useEffect(() => {
    if (hasProcessedRef.current) return;
    hasProcessedRef.current = true;

    const error = searchParams.get('error');
    const code = searchParams.get('code');
    const state = searchParams.get('state');

    let storedConfigId: string | null = null;
    try {
      storedConfigId = sessionStorage.getItem('kognimail_oauth_config_id');
      sessionStorage.removeItem('kognimail_oauth_config_id');
    } catch {
      // ignore storage errors
    }

    if (error) {
      toast.error(`Autorización de Google cancelada o fallida: ${error}`);
      router.replace('/email');
      return;
    }

    if (!code) {
      toast.error('No se recibió el código de autorización de Google.');
      router.replace('/email');
      return;
    }

    const params = new URLSearchParams({ code });
    if (storedConfigId) params.set('config_id', storedConfigId);
    if (state) params.set('state', state);

    apiClient
      .post(`/api/email/oauth/callback?${params.toString()}`)
      .then((res) => {
        const email = res.data?.email;
        toast.success(
          email
            ? `Cuenta de Google (${email}) vinculada con éxito.`
            : 'Cuenta de Google vinculada con éxito.'
        );
      })
      .catch((err) => {
        console.error(err);
        const detail = err?.response?.data?.detail;
        toast.error(
          detail
            ? `Error al vincular Google: ${detail}`
            : 'Error al vincular la cuenta de Google.'
        );
      })
      .finally(() => {
        router.replace('/email');
      });
  }, [router, searchParams]);

  return (
    <div className="flex h-[calc(100vh-6rem)] w-full flex-col items-center justify-center gap-3 text-muted-foreground">
      <Loader2 className="h-8 w-8 animate-spin text-primary" />
      <p className="text-sm font-medium">Conectando tu cuenta de Google...</p>
    </div>
  );
}

export default function EmailOAuthCallbackPage() {
  return (
    <Suspense
      fallback={
        <div className="flex h-[calc(100vh-6rem)] w-full flex-col items-center justify-center gap-3 text-muted-foreground">
          <Loader2 className="h-8 w-8 animate-spin text-primary" />
          <p className="text-sm font-medium">Procesando autenticación...</p>
        </div>
      }
    >
      <EmailOAuthCallbackContent />
    </Suspense>
  );
}
