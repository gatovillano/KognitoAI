'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import Image from 'next/image';
import { useRouter } from 'next/navigation';
import apiClient from '@/lib/api';
import { toast } from 'sonner';
import { LEGAL_POLICY_VERSION } from '@/lib/legal';

export default function RegisterPage() {
  const router = useRouter();
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [consentAccepted, setConsentAccepted] = useState(false);
  const [inviteToken, setInviteToken] = useState('');
  const [isLoading, setIsLoading] = useState(false);

  // Enlace de aprobación beta: /register?invite=<token>. Prellena el código
  // para que la persona solo tenga que crear su contraseña.
  useEffect(() => {
    if (typeof window === 'undefined') return;
    const params = new URLSearchParams(window.location.search);
    const invite = params.get('invite');
    if (invite && invite.trim()) {
      setInviteToken(invite.trim());
    }
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!consentAccepted) {
      toast.error(
        'Debes aceptar los Términos de la Beta y la Política de Privacidad para continuar.'
      );
      return;
    }

    setIsLoading(true);
    try {
      const response = await apiClient.post('/api/auth/register', {
        name,
        email,
        password,
        invite_token: inviteToken.trim() || undefined,
        consent_accepted: true,
        policy_version: LEGAL_POLICY_VERSION,
      });

      if (response.data.access_token) {
        toast.success(response.data.message || 'Cuenta creada con éxito', {
          description: 'Ahora puedes iniciar sesión.',
          action: {
            label: 'Iniciar sesión',
            onClick: () => router.push('/login'),
          },
          duration: 5000,
        });
      } else {
        toast.error('Error en el registro', {
          description:
            response.data.message ||
            'No se recibió un token de autenticación.',
        });
      }
    } catch (error: any) {
      if (error.response?.status === 409) {
        toast.error('Correo ya registrado', {
          description:
            'Ya existe una cuenta con este correo. ¿Quieres iniciar sesión?',
          action: {
            label: 'Iniciar sesión',
            onClick: () => router.push('/login'),
          },
        });
      } else {
        toast.error('Error en el registro', {
          description:
            error.response?.data?.detail ||
            'Hubo un problema al crear tu cuenta.',
        });
      }
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <main
      style={{ colorScheme: 'light' }}
      className="min-h-screen bg-[#F6F4EF] text-[#0A0F1A] flex flex-col items-center justify-center p-4 sm:p-6 font-sans"
    >
      <div className="w-full max-w-[460px]">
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
                Crear una cuenta
              </h1>
              <p className="text-[14px] text-[#4B5563] mt-1">
                Regístrate para acceder a la Beta gratuita en navegador.
              </p>
            </div>
          </div>

          <form onSubmit={handleSubmit} className="space-y-4">
            <div className="space-y-1.5">
              <label
                htmlFor="name"
                className="block text-[13.5px] font-semibold text-[#0A0F1A]"
              >
                Nombre
              </label>
              <input
                id="name"
                type="text"
                placeholder="Tu nombre"
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="w-full h-12 px-3.5 rounded-[10px] bg-[#F6F4EF] border border-[#8C8577] text-[#0A0F1A] placeholder:text-[#5C677A] text-[15px] focus:outline-none focus:bg-white focus:border-[#2D5BFF] focus:ring-2 focus:ring-[#2D5BFF]/20 transition-colors"
                required
              />
            </div>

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
                placeholder="tu@organizacion.cl"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="w-full h-12 px-3.5 rounded-[10px] bg-[#F6F4EF] border border-[#8C8577] text-[#0A0F1A] placeholder:text-[#5C677A] text-[15px] focus:outline-none focus:bg-white focus:border-[#2D5BFF] focus:ring-2 focus:ring-[#2D5BFF]/20 transition-colors"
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
                placeholder="Mínimo 8 caracteres"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full h-12 px-3.5 rounded-[10px] bg-[#F6F4EF] border border-[#8C8577] text-[#0A0F1A] placeholder:text-[#5C677A] text-[15px] focus:outline-none focus:bg-white focus:border-[#2D5BFF] focus:ring-2 focus:ring-[#2D5BFF]/20 transition-colors"
                required
                minLength={8}
              />
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="invite-token"
                className="block text-[13.5px] font-semibold text-[#0A0F1A]"
              >
                Código de invitación (opcional)
              </label>
              <input
                id="invite-token"
                type="text"
                placeholder="Si te invitaron a la beta, pega tu código aquí"
                value={inviteToken}
                onChange={(e) => setInviteToken(e.target.value)}
                className="w-full h-12 px-3.5 rounded-[10px] bg-[#F6F4EF] border border-[#8C8577] text-[#0A0F1A] placeholder:text-[#5C677A] text-[15px] focus:outline-none focus:bg-white focus:border-[#2D5BFF] focus:ring-2 focus:ring-[#2D5BFF]/20 transition-colors"
                autoComplete="off"
              />
              <p className="text-[12px] text-[#5C677A]">
                Solo lo necesitas desde la segunda cuenta en adelante. La
                primera cuenta de una instalación nueva no requiere código.
              </p>
            </div>

            <label
              htmlFor="register-consent"
              className="flex items-start gap-3 min-h-[48px] p-3 rounded-[10px] bg-[#F6F4EF] border border-[#CFC8B8] cursor-pointer"
            >
              <input
                id="register-consent"
                type="checkbox"
                checked={consentAccepted}
                onChange={(e) => setConsentAccepted(e.target.checked)}
                required
                className="w-5 h-5 min-w-[20px] mt-0.5 accent-[#2D5BFF] cursor-pointer"
              />
              <span className="text-[13px] leading-relaxed text-[#4B5563]">
                Acepto los{' '}
                <Link
                  href="/terminos"
                  className="text-[#2D5BFF] font-medium underline underline-offset-2"
                >
                  Términos de la Beta
                </Link>{' '}
                y la{' '}
                <Link
                  href="/privacidad"
                  className="text-[#2D5BFF] font-medium underline underline-offset-2"
                >
                  Política de Privacidad
                </Link>
                , y declaro que durante la Beta utilizaré únicamente archivos de
                prueba sin datos personales ni confidenciales.
              </span>
            </label>

            <button
              type="submit"
              disabled={isLoading}
              className="w-full min-h-[48px] h-12 rounded-[10px] bg-[#2D5BFF] hover:bg-[#1E46E0] disabled:opacity-70 text-white text-[15px] font-semibold transition-colors cursor-pointer"
            >
              {isLoading ? 'Registrando...' : 'Crear cuenta gratuita'}
            </button>
          </form>

          <p className="text-center text-sm text-[#4B5563] mt-5">
            ¿Ya tienes una cuenta?{' '}
            <Link
              href="/login"
              className="text-[#2D5BFF] hover:text-[#1E46E0] font-semibold underline underline-offset-2"
            >
              Inicia sesión
            </Link>
          </p>
        </div>
      </div>
    </main>
  );
}
