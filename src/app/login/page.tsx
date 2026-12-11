'use client';

import { useState, useEffect } from 'react';
import Link from 'next/link';
import Image from 'next/image';
import { useRouter } from 'next/navigation';
import apiClient from '@/lib/api';
import { useAuth } from '@/contexts/AuthContext';

const TelegramLoginWidget = ({
  onLogin,
}: {
  onLogin: (token: string) => Promise<void>;
  isProcessing: boolean;
}) => {
  const [isLoaded, setIsLoaded] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    (window as any).onTelegramAuth = async (user: any) => {
      try {
        setError('');
        const response = await apiClient.post('/api/auth/telegram/callback', user);
        await onLogin(response.data.access_token);
      } catch (err: any) {
        console.error('Error en autenticación de Telegram:', err);
        setError(
          err.response?.data?.detail ||
            err.message ||
            'Error en la autenticación de Telegram'
        );
      }
    };

    return () => {
      delete (window as any).onTelegramAuth;
    };
  }, [onLogin]);

  useEffect(() => {
    if (typeof window !== 'undefined') {
      const script = document.createElement('script');
      script.src = 'https://telegram.org/js/telegram-widget.js?22';
      script.async = true;
      script.onload = () => {
        setIsLoaded(true);
        setTimeout(() => {
          const widgetContainer = document.getElementById(
            'telegram-widget-container'
          );
          if (widgetContainer) {
            widgetContainer.innerHTML = '';
            const widget = document.createElement('script');
            widget.async = true;
            widget.src = 'https://telegram.org/js/telegram-widget.js?22';
            widget.setAttribute('data-telegram-login', 'KognitoAIBot');
            widget.setAttribute('data-size', 'large');
            widget.setAttribute('data-onauth', 'onTelegramAuth(user)');
            widget.setAttribute('data-request-access', 'write');
            widgetContainer.appendChild(widget);
          }
        }, 100);
      };
      document.head.appendChild(script);

      return () => {
        if (document.head.contains(script)) {
          document.head.removeChild(script);
        }
      };
    }
  }, []);

  return (
    <div className="space-y-2">
      <div id="telegram-widget-container" className="flex justify-center">
        {!isLoaded && (
          <button
            type="button"
            disabled
            className="w-full min-h-[48px] rounded-[10px] bg-[#F6F4EF] border border-[#CFC8B8] text-[#5C677A] text-sm font-medium cursor-not-allowed"
          >
            Cargando acceso con Telegram...
          </button>
        )}
      </div>
      {error && (
        <p className="text-sm text-[#9A5B06] bg-[#FEF6E7] border border-[#F5D69E] rounded-lg px-3 py-2 text-center">
          {error}
        </p>
      )}
    </div>
  );
};

const EmailLoginForm = ({
  onLogin,
  setParentError,
  isProcessing,
}: {
  onLogin: (token: string) => Promise<void>;
  setParentError: (error: string) => void;
  isProcessing: boolean;
}) => {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsSubmitting(true);
    setParentError('');
    try {
      const response = await apiClient.post('/api/auth/login', {
        email,
        password,
      });
      await onLogin(response.data.access_token);
    } catch (err: any) {
      setParentError(
        err.response?.data?.detail || 'Correo o contraseña incorrectos.'
      );
      console.error(err);
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <form onSubmit={handleSubmit} className="space-y-4">
      <div className="space-y-1.5">
        <label
          htmlFor="email"
          className="block text-[13.5px] font-semibold text-[#0A0F1A]"
        >
          Correo electrónico
        </label>
        <input
          id="email"
          type="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          className="w-full h-12 px-3.5 rounded-[10px] bg-[#F6F4EF] border border-[#8C8577] text-[#0A0F1A] placeholder:text-[#5C677A] text-[15px] focus:outline-none focus:bg-white focus:border-[#2D5BFF] focus:ring-2 focus:ring-[#2D5BFF]/20 transition-colors"
          placeholder="tu@organizacion.cl"
          autoComplete="email"
          required
        />
      </div>
      <div className="space-y-1.5">
        <label
          htmlFor="password"
          className="block text-[13.5px] font-semibold text-[#0A0F1A]"
        >
          Contraseña
        </label>
        <input
          id="password"
          type="password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          className="w-full h-12 px-3.5 rounded-[10px] bg-[#F6F4EF] border border-[#8C8577] text-[#0A0F1A] placeholder:text-[#5C677A] text-[15px] focus:outline-none focus:bg-white focus:border-[#2D5BFF] focus:ring-2 focus:ring-[#2D5BFF]/20 transition-colors"
          placeholder="••••••••"
          autoComplete="current-password"
          required
        />
      </div>
      <button
        type="submit"
        disabled={isSubmitting || isProcessing}
        className="w-full min-h-[48px] h-12 rounded-[10px] bg-[#2D5BFF] hover:bg-[#1E46E0] disabled:opacity-70 text-white text-[15px] font-semibold transition-colors cursor-pointer"
      >
        {isSubmitting || isProcessing
          ? 'Ingresando...'
          : 'Iniciar sesión con correo'}
      </button>
    </form>
  );
};

export default function LoginPage() {
  const [isProcessing, setIsProcessing] = useState(false);
  const [globalError, setGlobalError] = useState('');
  const router = useRouter();
  const { login, isAuthenticated, isLoading } = useAuth();

  useEffect(() => {
    const checkSetup = async () => {
      try {
        const res = await apiClient.get('/api/auth/setup-status');
        if (res.data && res.data.is_initialized === false) {
          router.replace('/setup');
        }
      } catch (e) {
        console.error('Error checking setup status', e);
      }
    };
    checkSetup();
  }, [router]);

  useEffect(() => {
    if (!isLoading && isAuthenticated) {
      router.replace('/chat');
    }
  }, [isAuthenticated, isLoading, router]);

  const handleSuccessfulLogin = async (token: string) => {
    setIsProcessing(true);
    setGlobalError('');
    try {
      await login(token);
      router.replace('/chat');
    } catch (err: any) {
      setGlobalError(err.message || 'Error al iniciar sesión.');
      console.error('Error en handleSuccessfulLogin:', err);
      setIsProcessing(false);
    }
  };

  return (
    <main
      style={{ colorScheme: 'light' }}
      className="min-h-screen bg-[#F6F4EF] text-[#0A0F1A] flex flex-col items-center justify-center p-4 sm:p-6 font-sans"
    >
      <div className="w-full max-w-[440px]">
        <div className="bg-white border-[1.5px] border-[#CFC8B8] rounded-[16px] p-7 sm:p-8">
          {/* Lockup con logo del cerebro + Kognito A.I. */}
          <div className="flex flex-col items-center text-center gap-3 pb-6 mb-6 border-b border-[#E7E2D6]">
            <Link
              href="/presentacion"
              className="flex flex-col items-center gap-2.5"
              aria-label="Kognito A.I. — Kognito Cloud"
            >
              <Image
                src="/logo-simple.png"
                alt="Kognito A.I."
                width={64}
                height={64}
                className="object-contain"
                priority
              />
              <span className="inline-flex items-center gap-2">
                <span
                  className="text-[20px] font-bold tracking-[-0.025em] text-[#0A0F1A]"
                  style={{ fontFamily: 'var(--font-display), sans-serif' }}
                >
                  Kognito A.I.
                </span>
                <span
                  className="px-2 py-0.5 rounded-full bg-[#F6F4EF] border border-[#E7E2D6] text-[11px] font-medium text-[#5C677A]"
                  style={{ fontFamily: 'var(--font-mono), monospace' }}
                >
                  Kognito Cloud
                </span>
              </span>
            </Link>

            <div>
              <h1
                className="text-[24px] font-bold tracking-[-0.025em] text-[#0A0F1A]"
                style={{ fontFamily: 'var(--font-display), sans-serif' }}
              >
                Iniciar sesión
              </h1>
              <p className="text-[14px] text-[#4B5563] mt-1">
                Accede a tu Exocerebro Digital en navegador.
              </p>
            </div>
          </div>

          {isProcessing ? (
            <div className="flex flex-col items-center justify-center space-y-2 py-10">
              <p className="text-base font-semibold text-[#0E7C70]">
                Ingresando...
              </p>
              <p className="text-sm text-[#4B5563]">
                Por favor, espera un momento.
              </p>
            </div>
          ) : (
            <div className="space-y-5">
              {globalError && (
                <p
                  role="alert"
                  className="text-sm text-[#9A5B06] bg-[#FEF6E7] border border-[#F5D69E] rounded-lg px-3.5 py-2.5 text-center"
                >
                  {globalError}
                </p>
              )}

              <TelegramLoginWidget
                onLogin={handleSuccessfulLogin}
                isProcessing={isProcessing}
              />

              <div className="relative">
                <div className="absolute inset-0 flex items-center">
                  <span className="w-full border-t border-[#E7E2D6]" />
                </div>
                <div className="relative flex justify-center text-xs uppercase">
                  <span className="bg-white px-3 text-[#5C677A] font-medium">
                    O con correo
                  </span>
                </div>
              </div>

              <EmailLoginForm
                onLogin={handleSuccessfulLogin}
                setParentError={setGlobalError}
                isProcessing={isProcessing}
              />

              <p className="text-center text-sm text-[#4B5563] pt-1">
                ¿No tienes una cuenta?{' '}
                <Link
                  href="/register"
                  className="text-[#2D5BFF] hover:text-[#1E46E0] font-semibold underline underline-offset-2"
                >
                  Crear cuenta
                </Link>
              </p>
            </div>
          )}
        </div>

        <p className="text-center text-[12.5px] text-[#5C677A] mt-5 leading-relaxed">
          En Beta utiliza únicamente archivos de prueba sin datos personales ni
          confidenciales.{' '}
          <Link href="/terminos" className="underline text-[#0A0F1A]">
            Términos
          </Link>{' '}
          &middot;{' '}
          <Link href="/privacidad" className="underline text-[#0A0F1A]">
            Privacidad
          </Link>
        </p>
      </div>
    </main>
  );
}
