import type { Metadata } from "next";
import Link from "next/link";
import Image from "next/image";
import { Space_Grotesk, Inter, JetBrains_Mono } from "next/font/google";
import {
  LEGAL_POLICY_VERSION,
  LEGAL_LAST_UPDATED,
  LEGAL_OWNER,
  LEGAL_CONTACT_EMAIL,
} from "@/lib/legal";
import "../legal.css";

const spaceGrotesk = Space_Grotesk({
  subsets: ["latin"],
  weight: ["600", "700"],
  variable: "--font-display",
  display: "swap",
});

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-sans",
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  weight: ["500"],
  variable: "--font-mono",
  display: "swap",
});

export const metadata: Metadata = {
  metadataBase: new URL("https://kognitoai.cloud"),
  title: "Kognito A.I. — Política de Privacidad (Beta)",
  description:
    "Política de Privacidad vigente para la Beta gratuita en navegador de Kognito A.I. (Kognito Cloud).",
  alternates: {
    canonical: "https://kognitoai.cloud/privacidad",
  },
  openGraph: {
    type: "website",
    locale: "es_CL",
    url: "https://kognitoai.cloud/privacidad",
    siteName: "Kognito A.I.",
    title: "Kognito A.I. — Política de Privacidad (Beta)",
    description:
      "Política de Privacidad vigente para la Beta gratuita en navegador de Kognito A.I. (Kognito Cloud).",
    images: ["/og/kognito-og-1200x630.png"],
  },
};

export default function PrivacidadPage() {
  return (
    <div
      className={`k-legal-root ${spaceGrotesk.variable} ${inter.variable} ${jetbrainsMono.variable}`}
    >
      <header className="k-header">
        <div className="k-container k-header-inner">
          <Link className="k-brand" href="/presentacion">
            <Image
              src="/logo-simple.png"
              alt="Kognito A.I."
              width={28}
              height={28}
              className="object-contain"
              priority
            />
            <span className="k-brand-name">Kognito A.I.</span>
            <span className="k-brand-pill">Kognito Cloud</span>
          </Link>
          <Link className="k-back-link" href="/presentacion">
            &larr; Volver al inicio
          </Link>
        </div>
      </header>

      <main className="k-legal-main">
        <div className="k-container">
          <article className="k-legal-card">
            <span className="k-legal-eyebrow">
              VERSIÓN {LEGAL_POLICY_VERSION}
            </span>
            <h1 className="k-legal-title">
              Política de Privacidad (Fase Beta) — Kognito A.I. (Kognito Cloud)
            </h1>
            <p className="k-legal-meta">
              <strong>Versión:</strong> {LEGAL_POLICY_VERSION} &middot;{" "}
              <strong>Última actualización:</strong> {LEGAL_LAST_UPDATED}
              <br />
              <strong>Responsable del tratamiento:</strong> {LEGAL_OWNER}{" "}
              &middot; <strong>Contacto de privacidad:</strong>{" "}
              <a
                className="k-legal-link"
                href={`mailto:${LEGAL_CONTACT_EMAIL}`}
              >
                {LEGAL_CONTACT_EMAIL}
              </a>
            </p>

            <section className="k-legal-section">
              <p>
                Esta Política explica con transparencia qué datos tratamos en{" "}
                <code>kognitoai.cloud</code>, para qué los usamos y qué derechos
                tienes, en cumplimiento de la <strong>Ley N° 19.628</strong> de
                Chile sobre Protección de la Vida Privada y adoptando
                progresivamente principios de la <strong>Ley N° 21.719</strong>{" "}
                sobre protección de datos personales.
              </p>
            </section>

            <section className="k-legal-section">
              <h2>1. Qué datos personales recopilamos en la Beta</h2>
              <ul>
                <li>
                  <strong>Datos de solicitud y registro:</strong> nombre
                  completo, correo electrónico, empresa o proyecto (opcional),
                  perfil de uso y comentario opcional sobre qué deseas probar.
                </li>
                <li>
                  <strong>Datos técnicos y de atribución de campaña:</strong>{" "}
                  parámetros UTM de llegada (<code>utm_source</code>,{" "}
                  <code>utm_medium</code>, <code>utm_campaign</code>,{" "}
                  <code>utm_content</code>, <code>utm_term</code>), página de
                  referencia (<em>referrer</em>) y origen declarado de forma
                  opcional (<em>¿cómo nos conociste?</em>).
                </li>
                <li>
                  <strong>Evidencia de consentimiento:</strong> registro de tu
                  aceptación de estos documentos, la versión vigente (
                  <code>{LEGAL_POLICY_VERSION}</code>) y la fecha/hora de
                  aceptación.
                </li>
                <li>
                  <strong>Documentos dentro de la Beta:</strong> recuerda que{" "}
                  <strong>
                    solo debes subir archivos de prueba sin datos personales ni
                    confidenciales
                  </strong>
                  .
                </li>
              </ul>
            </section>

            <section className="k-legal-section">
              <h2>2. Para qué usamos tus datos (Finalidad)</h2>
              <p>Usamos tus datos exclusivamente para:</p>
              <ol style={{ paddingLeft: "20px", color: "var(--k-text-secondary)", marginBottom: "12px" }}>
                <li style={{ marginBottom: "6px" }}>
                  Gestionar tu solicitud, enviarte las instrucciones de acceso a
                  la Beta y darte soporte básico de uso.
                </li>
                <li style={{ marginBottom: "6px" }}>
                  Evaluar el funcionamiento, usabilidad y adopción orgánica de
                  la Beta (de forma agregada).
                </li>
                <li style={{ marginBottom: "6px" }}>
                  Responder consultas y ejercer tus derechos sobre datos
                  personales.
                </li>
              </ol>
              <ul>
                <li>
                  <strong>No vendemos tus datos personales</strong> ni los
                  cedemos a terceros con fines publicitarios.
                </li>
              </ul>
            </section>

            <section className="k-legal-section">
              <h2>3. Base de licitud</h2>
              <p>
                Tratamos tus datos de contacto y solicitud sobre la base de tu{" "}
                <strong>consentimiento expreso e informado</strong>, otorgado al
                marcar la casilla correspondiente antes de enviar el formulario,
                y para la ejecución de tu acceso solicitado a la Beta.
              </p>
            </section>

            <section className="k-legal-section">
              <h2>
                4. Infraestructura, proveedores de IA y transferencias
                internacionales
              </h2>
              <ul>
                <li>
                  Para operar la plataforma en navegador y procesar consultas de
                  la Beta, podemos utilizar proveedores tecnológicos de
                  alojamiento, correo y modelos de inteligencia artificial cuyos
                  servidores pueden ubicarse fuera de Chile.
                </li>
                <li>
                  <strong>Transparencia de Fase Beta:</strong> durante la Beta
                  gratuita no se ofrecen acuerdos personalizados de retención
                  cero (<em>Zero Data Retention</em>) ni contratos de encargado
                  de datos (DPA) a medida. Por esta razón,{" "}
                  <strong>
                    es obligatorio utilizar únicamente archivos de prueba sin
                    datos personales ni confidenciales
                  </strong>
                  . Para futuros pilotos pagados corporativos se dispondrá de
                  anexos contractuales específicos.
                </li>
              </ul>
            </section>

            <section className="k-legal-section">
              <h2>5. Seguridad y conservación</h2>
              <ul>
                <li>
                  Aplicamos medidas técnicas y organizativas razonables acordes
                  a una etapa Beta, incluyendo separación lógica de espacios de
                  trabajo por permisos y restricción de acceso administrativo.
                  Ningún sistema en internet es 100% invulnerable.
                </li>
                <li>
                  Conservaremos tus datos de solicitud durante la vigencia de la
                  Beta y mientras sean necesarios para gestionar tu acceso o
                  cumplir obligaciones legales, o hasta que solicites su
                  eliminación.
                </li>
              </ul>
            </section>

            <section className="k-legal-section">
              <h2>6. Tus derechos sobre tus datos</h2>
              <p>
                Puedes solicitar en cualquier momento el{" "}
                <strong>
                  acceso, rectificación, eliminación/cancelación, oposición
                </strong>{" "}
                o revocación de tu consentimiento escribiendo a{" "}
                <strong>
                  <a
                    className="k-legal-link"
                    href={`mailto:${LEGAL_CONTACT_EMAIL}`}
                  >
                    {LEGAL_CONTACT_EMAIL}
                  </a>
                </strong>{" "}
                con el asunto{" "}
                <code>&ldquo;Derechos de Datos — Kognito A.I.&rdquo;</code>.
                Atenderemos tu solicitud dentro de los plazos legales vigentes
                en Chile.
              </p>
            </section>

            <section className="k-legal-section">
              <h2>7. Cambios a esta Política</h2>
              <p>
                Publicaremos cualquier actualización en{" "}
                <code>kognitoai.cloud/privacidad</code> indicando su fecha y
                nueva versión.
              </p>
            </section>
          </article>
        </div>
      </main>

      <footer className="k-footer">
        <div className="k-container k-footer-inner">
          <div className="k-footer-links">
            <strong>Kognito A.I.</strong>
            <span>&middot;</span>
            <span>Kognito Cloud</span>
            <span>&middot;</span>
            <span>Santiago, Chile</span>
            <span>&middot;</span>
            <a className="k-legal-link" href={`mailto:${LEGAL_CONTACT_EMAIL}`}>
              {LEGAL_CONTACT_EMAIL}
            </a>
          </div>
          <p>
            Ejemplos ilustrativos. Kognito A.I. es una herramienta de apoyo
            documental con IA y no sustituye asesoría profesional. En Beta
            utiliza únicamente archivos de prueba sin datos personales ni
            confidenciales.{" "}
            <Link className="k-legal-link" href="/terminos">
              Términos de la Beta
            </Link>{" "}
            &middot;{" "}
            <Link className="k-legal-link" href="/privacidad">
              Política de Privacidad
            </Link>
            .
          </p>
          <div
            dangerouslySetInnerHTML={{
              __html:
                "<!-- legal_entity_footer: vacío hasta cierre de GATE C1 -->",
            }}
          />
        </div>
      </footer>
    </div>
  );
}
