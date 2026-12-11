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
  title: "Kognito A.I. — Términos de Uso de la Beta",
  description:
    "Términos de Uso vigentes para la Beta gratuita en navegador de Kognito A.I. (Kognito Cloud).",
  alternates: {
    canonical: "https://kognitoai.cloud/terminos",
  },
  openGraph: {
    type: "website",
    locale: "es_CL",
    url: "https://kognitoai.cloud/terminos",
    siteName: "Kognito A.I.",
    title: "Kognito A.I. — Términos de Uso de la Beta",
    description:
      "Términos de Uso vigentes para la Beta gratuita en navegador de Kognito A.I. (Kognito Cloud).",
    images: ["/og/kognito-og-1200x630.png"],
  },
};

export default function TerminosPage() {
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
              Términos de Uso de la Beta Gratuita — Kognito A.I. (Kognito Cloud)
            </h1>
            <p className="k-legal-meta">
              <strong>Versión:</strong> {LEGAL_POLICY_VERSION} &middot;{" "}
              <strong>Última actualización:</strong> {LEGAL_LAST_UPDATED}
              <br />
              <strong>Titular responsable:</strong> {LEGAL_OWNER} &middot;{" "}
              <strong>Contacto:</strong>{" "}
              <a
                className="k-legal-link"
                href={`mailto:${LEGAL_CONTACT_EMAIL}`}
              >
                {LEGAL_CONTACT_EMAIL}
              </a>
            </p>

            <section className="k-legal-section">
              <p>
                Estos Términos regulan el acceso y uso de la versión{" "}
                <strong>Beta gratuita en navegador</strong> de{" "}
                <strong>Kognito A.I. (Kognito Cloud)</strong> disponible en{" "}
                <code>kognitoai.cloud</code>. Al solicitar acceso o utilizar la
                plataforma, aceptas estas condiciones.
              </p>
            </section>

            <section className="k-legal-section">
              <h2>1. Naturaleza del servicio (Fase Beta gratuita)</h2>
              <ul>
                <li>
                  Kognito A.I. (Kognito Cloud) es una plataforma tecnológica de{" "}
                  <strong>
                    apoyo documental y gestión del conocimiento asistida por
                    inteligencia artificial
                  </strong>
                  , accesible en navegador mediante espacios de trabajo (
                  <em>workspaces</em>) separados por permisos.
                </li>
                <li>
                  El acceso durante esta etapa es{" "}
                  <strong>
                    gratuito, sin tarjeta de crédito y sujeto a una cuota diaria
                    renovable
                  </strong>{" "}
                  de uso.
                </li>
                <li>
                  Al tratarse de una versión <strong>Beta</strong>, el servicio
                  se entrega{" "}
                  <strong>
                    &ldquo;tal cual&rdquo; (<em>as-is</em>) y según
                    disponibilidad
                  </strong>
                  , sin garantía de disponibilidad ininterrumpida ni acuerdos de
                  nivel de servicio (SLA 24/7). Podemos ajustar funcionalidades,
                  límites de cuota o pausar el acceso por mantenimiento o
                  mejoras técnicas.
                </li>
              </ul>
            </section>

            <section className="k-legal-section">
              <h2>2. Regla esencial de la Beta: solo archivos de prueba</h2>
              <div className="k-legal-callout" role="note">
                <strong>
                  Durante la fase Beta, te comprometes a subir únicamente
                  documentos de prueba, ficticios, públicos o debidamente
                  anonimizados.
                </strong>
              </div>
              <ul>
                <li>
                  <strong>No debes cargar</strong> datos personales de terceros
                  sin base legal, datos sensibles (salud, biométricos,
                  financieros privados, menores), secretos comerciales críticos
                  ni información sujeta a reserva legal o secreto profesional.
                </li>
                <li>
                  Si decides cargar información en contravención de esta regla,
                  lo haces bajo tu exclusiva responsabilidad.
                </li>
              </ul>
            </section>

            <section className="k-legal-section">
              <h2>3. Límites de la Inteligencia Artificial y criterio humano</h2>
              <ul>
                <li>
                  Kognito A.I. está diseñada para responder con{" "}
                  <strong>citas verificables</strong> al documento fuente
                  cargado en tu espacio de trabajo y para{" "}
                  <strong>
                    avisarte cuando el dato no figura en tus archivos
                  </strong>{" "}
                  en lugar de suponerlo.
                </li>
                <li>
                  No obstante, toda tecnología de inteligencia artificial es
                  probabilística y puede cometer errores u omisiones.{" "}
                  <strong>
                    Kognito A.I. es una herramienta de apoyo documental y NO
                    constituye ni sustituye asesoría legal, contable,
                    tributaria, financiera, médica ni profesional de ningún
                    tipo.
                  </strong>
                </li>
                <li>
                  Toda decisión basada en las respuestas del sistema debe ser
                  revisada y validada por un ser humano.
                </li>
              </ul>
            </section>

            <section className="k-legal-section">
              <h2>4. Uso aceptable y cuenta</h2>
              <ul>
                <li>
                  Eres responsable de la veracidad de los datos que entregues al
                  solicitar acceso y de la custodia de tus credenciales.
                </li>
                <li>
                  Queda prohibido usar la plataforma para actividades ilícitas,
                  infracción de derechos de propiedad intelectual, ingeniería
                  inversa abusiva, intentos de acceso no autorizado a espacios
                  de terceros o sobrecarga automatizada del servicio. Podemos
                  suspender o cancelar el acceso ante incumplimientos.
                </li>
              </ul>
            </section>

            <section className="k-legal-section">
              <h2>5. Propiedad Intelectual y soberanía de tus contenidos</h2>
              <ul>
                <li>
                  <strong>Tus archivos son tuyos:</strong> conservas todos los
                  derechos sobre los documentos de prueba, notas y contenidos
                  que subas. Solo nos otorgas una licencia técnica limitada y
                  temporal para procesarlos y entregarte las respuestas dentro
                  de la plataforma.
                </li>
                <li>
                  <strong>Propiedad de la plataforma:</strong> el software,
                  arquitectura, diseño visual, interfaz y los signos distintivos
                  en uso de <strong>Kognito A.I.</strong> pertenecen a su
                  titular y están protegidos por la normativa aplicable de
                  propiedad intelectual (Ley N° 17.336 de Chile y tratados
                  vigentes). Estos Términos no transfieren derechos sobre la
                  plataforma.
                </li>
              </ul>
            </section>

            <section className="k-legal-section">
              <h2>6. Limitación de responsabilidad</h2>
              <p>
                En la máxima medida permitida por la legislación chilena
                aplicable, el titular de Kognito A.I. no será responsable por
                daños indirectos, pérdida de datos cargados en contravención de
                la regla de archivos de prueba, interrupciones propias de una
                versión Beta ni decisiones tomadas sin verificación humana del
                documento fuente.
              </p>
            </section>

            <section className="k-legal-section">
              <h2>7. Cambios, legislación aplicable y contacto</h2>
              <ul>
                <li>
                  Podemos actualizar estos Términos durante la Beta publicando
                  la nueva versión con su fecha en{" "}
                  <code>kognitoai.cloud/terminos</code>.
                </li>
                <li>
                  Estos Términos se rigen por las leyes de la{" "}
                  <strong>República de Chile</strong> y cualquier controversia
                  se someterá a los tribunales ordinarios competentes de
                  Santiago de Chile.
                </li>
                <li>
                  Consultas sobre estos Términos:{" "}
                  <a
                    className="k-legal-link"
                    href={`mailto:${LEGAL_CONTACT_EMAIL}`}
                  >
                    {LEGAL_CONTACT_EMAIL}
                  </a>
                  .
                </li>
              </ul>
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
