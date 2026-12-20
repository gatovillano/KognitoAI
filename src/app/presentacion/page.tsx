import Link from "next/link";
import Image from "next/image";
import { UtmCapture } from "@/components/UtmCapture";
import "./landing.css";

export default function PresentacionPage() {
  return (
    <div className="k-landing-root">
      <UtmCapture />
      <a className="skip-link" href="#contenido-principal">
        Saltar al contenido principal
      </a>

      {/* 1. HEADER STICKY */}
      <header className="k-header">
        <div className="k-container k-header-inner">
          <a
            className="k-brand"
            href="#top"
            aria-label="Kognito A.I. — Kognito Cloud"
          >
            <span className="k-brand-mark">
              <Image
                src="/logo-simple.png"
                alt="Kognito A.I."
                width={28}
                height={28}
                className="object-contain"
                priority
              />
            </span>
            <span className="k-brand-name">Kognito A.I.</span>
            <span className="k-brand-pill">Kognito Cloud</span>
          </a>

          <nav className="k-nav" aria-label="Navegación principal">
            <a className="k-nav-link" href="#memoria">
              Memoria
            </a>
            <a className="k-nav-link" href="#que-incluye">
              Qué incluye
            </a>
            <a className="k-nav-link" href="#sectores">
              Sectores
            </a>
            <a className="k-nav-link" href="#confianza">
              Confianza
            </a>
          </nav>

          <div style={{ display: "flex", alignItems: "center", gap: "14px" }}>
            <Link className="k-nav-link" href="/login">
              Iniciar sesión
            </Link>
            <Link
              className="k-cta k-cta--compact"
              href="/beta"
            >
              Probar Beta gratis &rarr;
            </Link>
          </div>
        </div>
      </header>

      <main id="contenido-principal">
        {/* 2. HERO LANDING + FRANJA DE CONFIANZA */}
        <section id="top" className="k-hero-section" aria-labelledby="hero-title">
          <div className="k-container">
            <div className="k-hero-grid">
              {/* Columna izquierda (7 cols) */}
              <div className="k-hero-copy">
                <span className="k-eyebrow-pill">
                  TU EXOCEREBRO DIGITAL &middot; 100% EN NAVEGADOR &middot; BETA
                  GRATUITA
                </span>
                <h1 id="hero-title" className="k-hero-title">
                  Deja de ser el buscador de tu equipo.
                </h1>
                <p className="k-hero-subtitle">
                  Kognito A.I. es tu Exocerebro Digital de trabajo: reúne
                  documentos, notas y agenda en un solo lugar, se adapta a tu
                  forma de pensar y responde con cita verificable al archivo — y
                  si el dato no aparece, te avisa.
                </p>

                <div className="k-hero-actions">
                  <a
                    className="k-cta k-cta--primary"
                    href="https://kognitoai.cloud/beta"
                  >
                    Probar Beta gratuita en navegador &rarr;
                  </a>
                  <span className="k-cta-note">
                    Sin instalar nada &middot; Sin tarjeta
                  </span>
                </div>

                <p className="k-beta-notice">
                  En Beta utiliza únicamente archivos de prueba sin datos
                  personales ni confidenciales.
                </p>
              </div>

              {/* Columna derecha (5 cols) — Tarjeta "La Traza Doble" */}
              <div className="k-hero-card-col">
                <article
                  className="k-trace-card"
                  aria-label="Ejemplo de respuesta con cita verificable y aviso cuando el dato no figura"
                >
                  <header className="k-trace-header">
                    <span className="k-status-pill">
                      <span className="k-status-dot" aria-hidden="true">
                        &#9679;
                      </span>
                      Con cita al documento
                    </span>
                    <span className="k-workspace-label">
                      Workspace: Operaciones
                    </span>
                  </header>

                  <div className="k-trace-body">
                    {/* Estado 1: Conector vertical sólido 2px #0F9D8E */}
                    <div className="k-trace-flow">
                      <div className="k-trace-step">
                        <span className="k-trace-step-label">01 PREGUNTAS</span>
                        <p className="k-trace-question">
                          &ldquo;¿Cuál es el plazo de aviso para renovar el
                          contrato con Los Aromos?&rdquo;
                        </p>
                      </div>

                      <div className="k-trace-step">
                        <span className="k-trace-step-label">
                          02 TE MUESTRA LA PÁGINA
                        </span>
                        <div className="k-trace-answer-row">
                          <p className="k-trace-answer">
                            60 días antes del vencimiento
                          </p>
                          <span className="k-cite-chip">
                            [contrato_LosAromos_2025.pdf &middot; p. 4]
                          </span>
                        </div>
                      </div>
                    </div>

                    {/* Estado 2: Sub-banda "La Prueba del No" */}
                    <div
                      className="k-no-proof"
                      role="note"
                      aria-label="Aviso cuando un dato no aparece en tus documentos"
                    >
                      <span className="k-no-proof-label">
                        &#9675; SI NO FIGURA EN TU ARCHIVO
                      </span>
                      <p className="k-no-proof-text">
                        &ldquo;No encontré este dato en tus documentos. Prefiero
                        detenerme aquí antes que suponerlo.&rdquo;
                      </p>
                    </div>
                  </div>

                  {/* Pie — Constancia de Fuente Fase 1 */}
                  <footer
                    className="k-trace-footer"
                    aria-label="Constancia de fuente"
                  >
                    <div className="k-trace-meta-item">
                      Estado: <strong>Con cita al documento</strong>
                    </div>
                    <div className="k-trace-meta-item">
                      Workspace: <strong>Operaciones (permisos)</strong>
                    </div>
                    <div className="k-trace-meta-item">
                      Modalidad: <strong>Beta gratuita</strong>
                    </div>
                    <div className="k-trace-meta-item">
                      Consultado: <strong>08 dic 2026</strong>
                    </div>
                  </footer>
                </article>
              </div>
            </div>

            {/* Franja de Confianza al pie del Hero */}
            <div
              id="confianza"
              className="k-trust-strip"
              role="region"
              aria-label="Principios de confianza"
            >
              <div className="k-trust-item">
                <div className="k-trust-head">
                  <span className="k-trust-icon" aria-hidden="true">
                    <svg
                      width="18"
                      height="18"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    >
                      <polygon points="12 2 2 7 12 12 22 7 12 2" />
                      <polyline points="2 17 12 22 22 17" />
                      <polyline points="2 12 12 17 22 12" />
                    </svg>
                  </span>
                  <h2 className="k-trust-title">Control</h2>
                </div>
                <p className="k-trust-desc">
                  Workspaces separados por permisos: tú decides quién accede a
                  cada espacio.
                </p>
              </div>

              <div className="k-trust-item">
                <div className="k-trust-head">
                  <span className="k-trust-icon" aria-hidden="true">
                    <svg
                      width="18"
                      height="18"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    >
                      <circle cx="12" cy="12" r="10" />
                      <line x1="2" y1="12" x2="22" y2="12" />
                      <path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z" />
                    </svg>
                  </span>
                  <h2 className="k-trust-title">Uso</h2>
                </div>
                <p className="k-trust-desc">
                  100% en navegador en 5 minutos: tú eliges qué archivos de
                  prueba subir en Beta.
                </p>
              </div>

              <div className="k-trust-item">
                <div className="k-trust-head">
                  <span className="k-trust-icon" aria-hidden="true">
                    <svg
                      width="18"
                      height="18"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    >
                      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                      <polyline points="14 2 14 8 20 8" />
                      <circle cx="11.5" cy="14.5" r="2.5" />
                      <line x1="13.3" y1="16.3" x2="15.5" y2="18.5" />
                    </svg>
                  </span>
                  <h2 className="k-trust-title">Trazabilidad</h2>
                </div>
                <p className="k-trust-desc">
                  Cita verificable al documento fuente; si el dato no figura en
                  tu archivo, está diseñado para avisarte.
                </p>
              </div>
            </div>
          </div>
        </section>

        {/* 3. SECCIÓN "LA PIEZA DEL ALIVIO" */}
        <section
          id="como-funciona"
          className="k-section"
          aria-labelledby="relief-eyebrow"
        >
          <div className="k-container">
            <div className="k-relief-box">
              <span id="relief-eyebrow" className="k-eyebrow">
                LO QUE NO TIENES QUE HACER
              </span>
              <ul className="k-relief-list" aria-label="Pasos eliminados">
                <li className="k-relief-item">Comprar un servidor</li>
                <li className="k-relief-sep" aria-hidden="true">
                  &middot;
                </li>
                <li className="k-relief-item">Contratar equipo de TI</li>
                <li className="k-relief-sep" aria-hidden="true">
                  &middot;
                </li>
                <li className="k-relief-item">Instalar software</li>
                <li className="k-relief-sep" aria-hidden="true">
                  &middot;
                </li>
                <li className="k-relief-item">Esperar tres meses</li>
              </ul>
              <p className="k-relief-close">Solo subir tus documentos.</p>
              <p className="k-relief-sub">Y preguntar como hablas.</p>
            </div>
          </div>
        </section>

        {/* 3B. SECCIÓN "MEMORIA EN 3 CAPAS" */}
        <section
          id="memoria"
          className="k-section"
          aria-labelledby="memory-title"
        >
          <div className="k-container">
            <header className="k-section-header">
              <span className="k-eyebrow">
                NO ES UN CHAT QUE EMPIEZA DE CERO
              </span>
              <h2 id="memory-title" className="k-section-title">
                Una memoria en 3 capas que se adapta a ti y a tu organización.
              </h2>
              <p className="k-section-subtitle">
                Un buscador común solo lee archivos sueltos. Tu Exocerebro
                Digital combina tres niveles de memoria para acompañarte según
                cómo trabajas tú y tu equipo.
              </p>
            </header>

            <div className="k-memory-grid">
              <article className="k-memory-card">
                <span className="k-memory-layer">
                  CAPA 01 &middot; MEMORIA DOCUMENTAL
                </span>
                <h3 className="k-memory-title">
                  Tus archivos, siempre con cita.
                </h3>
                <p className="k-memory-desc">
                  Lee tus PDFs, informes, contratos y documentos de trabajo y
                  responde apuntando al archivo y página fuente de respaldo.
                </p>
              </article>

              <article className="k-memory-card">
                <span className="k-memory-layer">
                  CAPA 02 &middot; MEMORIA RELACIONAL
                </span>
                <h3 className="k-memory-title">Conecta las piezas sueltas.</h3>
                <p className="k-memory-desc">
                  Relaciona personas, proyectos, fechas, acuerdos y documentos
                  entre sí para que no tengas que reconstruir el contexto de
                  memoria.
                </p>
              </article>

              <article className="k-memory-card">
                <span className="k-memory-layer">
                  CAPA 03 &middot; MEMORIA DE CONTEXTO
                </span>
                <h3 className="k-memory-title">Personalizada a tu criterio.</h3>
                <p className="k-memory-desc">
                  Se adapta a tu forma de trabajar, tus notas vivas y los
                  espacios de tu equipo u organización, para que no tengas que
                  explicar todo de nuevo cada día.
                </p>
              </article>
            </div>

            <p className="k-memory-closing">
              Diseñado para amplificar tu criterio humano — nunca reemplazarlo.
            </p>
          </div>
        </section>

        {/* 4. SECCIÓN "6 MÓDULOS ACTIVOS DEL MVP" */}
        <section
          id="que-incluye"
          className="k-section"
          aria-labelledby="modules-title"
        >
          <div className="k-container">
            <header className="k-section-header">
              <span className="k-eyebrow">QUÉ INCLUYE LA BETA</span>
              <h2 id="modules-title" className="k-section-title">
                Todo en un solo lugar, sin saltar entre seis pestañas.
              </h2>
            </header>

            <div className="k-modules-grid">
              <article className="k-module-card">
                <span className="k-module-icon" aria-hidden="true">
                  <svg
                    width="19"
                    height="19"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  >
                    <path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1 0-5H20" />
                    <path d="M8 7h6" />
                    <path d="M8 11h8" />
                  </svg>
                </span>
                <h3 className="k-module-title">
                  Biblioteca con Citas Verificables
                </h3>
                <p className="k-module-desc">
                  Sube tus archivos y encuentra respuestas apuntando al
                  documento y página fuente.
                </p>
              </article>

              <article className="k-module-card">
                <span className="k-module-icon" aria-hidden="true">
                  <svg
                    width="19"
                    height="19"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  >
                    <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
                  </svg>
                </span>
                <h3 className="k-module-title">Chat con KAI</h3>
                <p className="k-module-desc">
                  Pregunta en lenguaje natural sobre tu espacio de trabajo y
                  recibe aviso cuando un dato no figura.
                </p>
              </article>

              <article className="k-module-card">
                <span className="k-module-icon" aria-hidden="true">
                  <svg
                    width="19"
                    height="19"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  >
                    <rect x="3" y="11" width="18" height="11" rx="2" ry="2" />
                    <path d="M7 11V7a5 5 0 0 1 10 0v4" />
                  </svg>
                </span>
                <h3 className="k-module-title">Workspaces Aislados</h3>
                <p className="k-module-desc">
                  Separa proyectos, áreas o clientes con permisos granulares de
                  acceso.
                </p>
              </article>

              <article className="k-module-card">
                <span className="k-module-icon" aria-hidden="true">
                  <svg
                    width="19"
                    height="19"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  >
                    <path d="M12 20h9" />
                    <path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z" />
                  </svg>
                </span>
                <h3 className="k-module-title">Notas Vivas</h3>
                <p className="k-module-desc">
                  Captura acuerdos y minutas conectadas a tu conocimiento de
                  trabajo.
                </p>
              </article>

              <article className="k-module-card">
                <span className="k-module-icon" aria-hidden="true">
                  <svg
                    width="19"
                    height="19"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  >
                    <rect x="3" y="4" width="18" height="18" rx="2" ry="2" />
                    <line x1="16" y1="2" x2="16" y2="6" />
                    <line x1="8" y1="2" x2="8" y2="6" />
                    <line x1="3" y1="10" x2="21" y2="10" />
                  </svg>
                </span>
                <h3 className="k-module-title">Agenda con Contexto</h3>
                <p className="k-module-desc">
                  Organiza tus compromisos junto a los documentos que necesitas
                  antes de cada reunión.
                </p>
              </article>

              <article className="k-module-card">
                <span className="k-module-icon" aria-hidden="true">
                  <svg
                    width="19"
                    height="19"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  >
                    <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                    <polyline points="14 2 14 8 20 8" />
                    <line x1="16" y1="13" x2="8" y2="13" />
                    <line x1="16" y1="17" x2="8" y2="17" />
                  </svg>
                </span>
                <h3 className="k-module-title">Documentos OnlyOffice</h3>
                <p className="k-module-desc">
                  Revisa y edita documentos de oficina directamente en tu
                  navegador.
                </p>
              </article>
            </div>
          </div>
        </section>

        {/* 4B. SECCIÓN "¿PARA QUIÉN ESTÁ PENSADO?" */}
        <section
          id="sectores"
          className="k-section"
          aria-labelledby="sectors-title"
        >
          <div className="k-container">
            <header className="k-section-header">
              <span className="k-eyebrow">DONDE EL CONOCIMIENTO IMPORTA</span>
              <h2 id="sectors-title" className="k-section-title">
                Pensado para personas y equipos que trabajan con información
                real.
              </h2>
            </header>

            <div className="k-sectors-grid">
              <article className="k-sector-card">
                <div className="k-sector-head">
                  <span className="k-sector-icon" aria-hidden="true">
                    <svg
                      width="18"
                      height="18"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    >
                      <rect x="2" y="7" width="20" height="14" rx="2" ry="2" />
                      <path d="M16 21V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16" />
                    </svg>
                  </span>
                  <h3 className="k-sector-title">
                    Empresas y Equipos Operativos
                  </h3>
                </div>
                <p className="k-sector-desc">
                  Ordena contratos, propuestas, minutas y acuerdos internos sin
                  depender de que una sola persona se acuerde de todo.
                </p>
              </article>

              <article className="k-sector-card">
                <div className="k-sector-head">
                  <span className="k-sector-icon" aria-hidden="true">
                    <svg
                      width="18"
                      height="18"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    >
                      <path d="M22 10v6M2 10l10-5 10 5-10 5z" />
                      <path d="M6 12v5c3 3 9 3 12 0v-5" />
                    </svg>
                  </span>
                  <h3 className="k-sector-title">Educación</h3>
                </div>
                <p className="k-sector-desc">
                  Apoya a docentes, coordinadores y equipos académicos a
                  conectar programas, bibliografía, actas y material de clase en
                  espacios ordenados.
                </p>
              </article>

              <article className="k-sector-card">
                <div className="k-sector-head">
                  <span className="k-sector-icon" aria-hidden="true">
                    <svg
                      width="18"
                      height="18"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    >
                      <circle cx="11" cy="11" r="8" />
                      <line x1="21" y1="21" x2="16.65" y2="16.65" />
                      <line x1="11" y1="8" x2="11" y2="14" />
                      <line x1="8" y1="11" x2="14" y2="11" />
                    </svg>
                  </span>
                  <h3 className="k-sector-title">Investigación</h3>
                </div>
                <p className="k-sector-desc">
                  Conecta papers, entrevistas, notas de campo y fuentes
                  documentales para consultar y cruzar hallazgos con cita
                  verificable al origen.
                </p>
              </article>

              <article className="k-sector-card">
                <div className="k-sector-head">
                  <span className="k-sector-icon" aria-hidden="true">
                    <svg
                      width="18"
                      height="18"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    >
                      <line x1="3" y1="22" x2="21" y2="22" />
                      <line x1="6" y1="18" x2="6" y2="11" />
                      <line x1="10" y1="18" x2="10" y2="11" />
                      <line x1="14" y1="18" x2="14" y2="11" />
                      <line x1="18" y1="18" x2="18" y2="11" />
                      <polygon points="12 2 20 7 4 7" />
                    </svg>
                  </span>
                  <h3 className="k-sector-title">Sector Público</h3>
                </div>
                <p className="k-sector-desc">
                  Ayuda a equipos de gestión a consultar normativas internas,
                  oficios, convenios y memoria institucional con respaldo
                  documental claro.
                </p>
              </article>
            </div>

            <p className="k-sectors-note">
              En la fase Beta gratuita utiliza únicamente archivos de prueba sin
              datos personales ni confidenciales.
            </p>
          </div>
        </section>

        {/* 5. BLOQUE CIERRE — ACCESO A LA BETA GRATUITA */}
        <section className="k-section" aria-labelledby="closing-title">
          <div className="k-container">
            <div className="k-closing-card">
              <span className="k-eyebrow-pill">
                BETA GRATUITA EN NAVEGADOR &middot; SIN TARJETA
              </span>
              <h2 id="closing-title" className="k-closing-title">
                Activa tu Exocerebro Digital hoy, gratis en tu navegador.
              </h2>
              <p className="k-closing-text">
                Accede a la Beta gratuita con cuota diaria renovable, crea un
                espacio de trabajo y sube tus primeros archivos de prueba en 5
                minutos.
              </p>
              <div className="k-closing-actions">
                <a
                  className="k-cta k-cta--primary"
                  href="https://kognitoai.cloud/beta"
                >
                  Probar Beta gratuita en navegador &rarr;
                </a>
                <span className="k-cta-note">
                  Sin instalar nada &middot; Sin tarjeta
                </span>
              </div>
            </div>
          </div>
        </section>
      </main>

      {/* 6. FOOTER SOBRIO + DISCLAIMERS LEGALES */}
      <footer className="k-footer">
        <div className="k-container k-footer-inner">
          <div className="k-footer-top">
            <span className="k-footer-brand">Kognito A.I.</span>
            <span className="k-footer-sep" aria-hidden="true">
              &middot;
            </span>
            <span>Kognito Cloud</span>
            <span className="k-footer-sep" aria-hidden="true">
              &middot;
            </span>
            <span>Santiago, Chile</span>
            <span className="k-footer-sep" aria-hidden="true">
              &middot;
            </span>
            <a
              className="k-footer-link"
              href="mailto:contacto@kognitoai.cloud"
            >
              contacto@kognitoai.cloud
            </a>
          </div>

          <p className="k-footer-disclaimer">
            Ejemplos ilustrativos. Kognito A.I. es una herramienta de apoyo
            documental con IA y no sustituye asesoría profesional. En Beta
            utiliza únicamente archivos de prueba sin datos personales ni
            confidenciales.{" "}
            <Link className="k-footer-link" href="/terminos">
              Términos de la Beta
            </Link>{" "}
            &middot;{" "}
            <Link className="k-footer-link" href="/privacidad">
              Política de Privacidad
            </Link>
            .
          </p>

          <div
            dangerouslySetInnerHTML={{
              __html: "<!-- legal_entity_footer: vacío hasta cierre de GATE C1 -->",
            }}
          />
        </div>
      </footer>
    </div>
  );
}
