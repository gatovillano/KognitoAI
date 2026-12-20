'use client';

import React, { useState } from "react";
import Link from "next/link";
import Image from "next/image";
import { toast } from "sonner";
import { UtmCapture } from "@/components/UtmCapture";
import { getStoredUtmAttribution } from "@/lib/utm";
import { LEGAL_POLICY_VERSION } from "@/lib/legal";
import "./beta.css";

const USE_CASE_CHIPS = [
  "Buscar en contratos/PDFs",
  "Ordenar notas y acuerdos",
  "Probar con mi equipo",
] as const;

const DARK_SOCIAL_OPTIONS = [
  "LinkedIn",
  "WhatsApp",
  "Correo",
  "Recomendación",
  "Otro",
] as const;

export default function BetaTesterPage() {
  const [formData, setFormData] = useState({
    nombre: "",
    organizacion: "",
    email: "",
    mensaje: "",
    categoria: "beta_tester",
    website: "",
  });

  const [darkSocialSource, setDarkSocialSource] = useState("");
  const [consentAccepted, setConsentAccepted] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [copied, setCopied] = useState(false);

  const handleInputChange = (
    e: React.ChangeEvent<
      HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement
    >
  ) => {
    const { name, value } = e.target;
    setFormData((prev) => ({ ...prev, [name]: value }));
  };

  const handleChipSelect = (chip: string) => {
    setFormData((prev) => {
      const current = prev.mensaje.trim();
      if (!current) {
        return { ...prev, mensaje: chip };
      }
      if (current.includes(chip)) {
        return prev;
      }
      return { ...prev, mensaje: `${current} · ${chip}` };
    });
  };

  const handleFormSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!formData.nombre.trim() || !formData.email.trim()) {
      toast.error("Por favor completa tu nombre y correo electrónico.");
      return;
    }

    if (!consentAccepted) {
      toast.error(
        "Debes aceptar los Términos de la Beta y la Política de Privacidad para continuar."
      );
      return;
    }

    const utm = getStoredUtmAttribution();

    setIsSubmitting(true);
    try {
      const res = await fetch("/api/contacto", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          ...formData,
          dark_social_source: darkSocialSource,
          ...utm,
          consent_accepted: true,
          policy_version: LEGAL_POLICY_VERSION,
        }),
      });
      if (res.ok) {
        setSubmitted(true);
        toast.success("Solicitud enviada con éxito.");
      } else {
        const errData = await res.json().catch(() => null);
        toast.error(
          errData?.error || "Hubo un problema procesando tu solicitud."
        );
      }
    } catch {
      toast.error("Error de conexión al enviar el formulario.");
    } finally {
      setIsSubmitting(false);
    }
  };

  const copyEmail = () => {
    navigator.clipboard.writeText("contacto@kognitoai.cloud");
    setCopied(true);
    toast.success("Correo copiado al portapapeles.");
    setTimeout(() => setCopied(false), 3000);
  };

  return (
    <div className="k-beta-root">
      <UtmCapture />

      {/* Header sticky oficial v3 */}
      <header className="k-header">
        <div className="k-container k-header-inner">
          <Link
            className="k-brand"
            href="/presentacion"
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
          </Link>

          <div style={{ display: "flex", alignItems: "center", gap: "16px", flexWrap: "wrap" }}>
            <Link className="k-back-link" href="/login">
              Iniciar sesión
            </Link>
            <Link className="k-back-link" href="/presentacion">
              <svg
                width="16"
                height="16"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <line x1="19" y1="12" x2="5" y2="12" />
                <polyline points="12 19 5 12 12 5" />
              </svg>
              Volver al inicio
            </Link>
          </div>
        </div>
      </header>

      <main className="k-beta-main">
        <div className="k-container">
          {/* Intro */}
          <header className="k-beta-intro">
            <span className="k-eyebrow-pill">
              TU EXOCEREBRO DIGITAL &middot; BETA GRATUITA &middot; SIN TARJETA
            </span>
            <h1 className="k-beta-title">
              Solicita acceso a la Beta gratuita.
            </h1>
            <p className="k-beta-subtitle">
              Activa tu Exocerebro Digital en navegador con memoria en 3 capas,
              cuota diaria renovable y respuestas con cita verificable al
              archivo fuente.
            </p>
          </header>

          {/* Grilla 12 columnas */}
          <div className="k-beta-grid">
            {/* Columna izquierda (5 cols) */}
            <aside className="k-beta-info-col" aria-label="Detalles de la Beta">
              <section className="k-info-card">
                <h2 className="k-info-title">Qué incluye tu acceso Beta</h2>
                <ul className="k-check-list">
                  <li className="k-check-item">
                    <svg
                      className="k-check-icon"
                      width="17"
                      height="17"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2.2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      aria-hidden="true"
                    >
                      <polyline points="20 6 9 17 4 12" />
                    </svg>
                    <span>
                      Acceso gratuito en navegador, sin instalar nada y sin
                      tarjeta.
                    </span>
                  </li>
                  <li className="k-check-item">
                    <svg
                      className="k-check-icon"
                      width="17"
                      height="17"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2.2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      aria-hidden="true"
                    >
                      <polyline points="20 6 9 17 4 12" />
                    </svg>
                    <span>
                      Cuota diaria renovable para probar Biblioteca, Chat con
                      KAI, Workspaces, Notas, Agenda y Documentos OnlyOffice.
                    </span>
                  </li>
                  <li className="k-check-item">
                    <svg
                      className="k-check-icon"
                      width="17"
                      height="17"
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth="2.2"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                      aria-hidden="true"
                    >
                      <polyline points="20 6 9 17 4 12" />
                    </svg>
                    <span>
                      Canal directo con el equipo para resolver dudas y recoger
                      tus comentarios durante la Beta.
                    </span>
                  </li>
                </ul>
              </section>

              {/* Aviso Beta estilo "La Prueba del No" */}
              <div className="k-beta-warn-box" role="note">
                <span className="k-beta-warn-label">
                  &#9675; RECOMENDACIÓN EN BETA
                </span>
                <p className="k-beta-warn-text">
                  En Beta utiliza únicamente archivos de prueba sin datos
                  personales ni confidenciales.
                </p>
              </div>

              {/* Canal de correo directo */}
              <button
                type="button"
                onClick={copyEmail}
                className="k-email-card"
                aria-label="Copiar correo contacto@kognitoai.cloud"
              >
                <span className="k-email-left">
                  <span className="k-email-icon" aria-hidden="true">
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
                      <rect x="2" y="4" width="20" height="16" rx="2" />
                      <path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7" />
                    </svg>
                  </span>
                  <span className="k-email-meta">
                    <span className="k-email-eyebrow">Correo directo</span>
                    <span className="k-email-address">
                      contacto@kognitoai.cloud
                    </span>
                  </span>
                </span>

                <span
                  className={
                    copied
                      ? "k-copy-badge k-copy-badge--copied"
                      : "k-copy-badge"
                  }
                >
                  {copied ? "Copiado" : "Copiar"}
                </span>
              </button>
            </aside>

            {/* Columna derecha (7 cols) — Formulario */}
            <section
              className="k-beta-form-col"
              aria-labelledby="beta-form-heading"
            >
              <div className="k-form-card">
                {!submitted ? (
                  <>
                    <div className="k-form-header">
                      <h2 id="beta-form-heading" className="k-form-title">
                        Registro a la Beta gratuita
                      </h2>
                      <p className="k-form-desc">
                        Déjanos tus datos y te enviaremos los pasos de ingreso a
                        tu correo.
                      </p>
                    </div>

                    <form onSubmit={handleFormSubmit} className="k-form">
                      {/* Campo honeypot invisible anti-spam (humanos nunca lo ven ni completan) */}
                      <div
                        aria-hidden="true"
                        style={{
                          position: "absolute",
                          left: "-9999px",
                          width: "1px",
                          height: "1px",
                          overflow: "hidden",
                          opacity: 0,
                          pointerEvents: "none",
                        }}
                      >
                        <label htmlFor="beta-website">Sitio web</label>
                        <input
                          id="beta-website"
                          type="text"
                          name="website"
                          value={formData.website}
                          onChange={handleInputChange}
                          tabIndex={-1}
                          autoComplete="off"
                        />
                      </div>
                      <div className="k-form-row">
                        <div className="k-field">
                          <label htmlFor="beta-nombre" className="k-label">
                            Nombre completo{" "}
                            <span className="k-required">*</span>
                          </label>
                          <input
                            id="beta-nombre"
                            type="text"
                            name="nombre"
                            value={formData.nombre}
                            onChange={handleInputChange}
                            placeholder="Ej. María González"
                            required
                            className="k-input"
                          />
                        </div>

                        <div className="k-field">
                          <label
                            htmlFor="beta-organizacion"
                            className="k-label"
                          >
                            Empresa o proyecto{" "}
                            <span className="k-label-opt">(opcional)</span>
                          </label>
                          <input
                            id="beta-organizacion"
                            type="text"
                            name="organizacion"
                            value={formData.organizacion}
                            onChange={handleInputChange}
                            placeholder="Ej. Operaciones Norte"
                            className="k-input"
                          />
                        </div>
                      </div>

                      <div className="k-field">
                        <label htmlFor="beta-email" className="k-label">
                          Correo electrónico{" "}
                          <span className="k-required">*</span>
                        </label>
                        <input
                          id="beta-email"
                          type="email"
                          name="email"
                          value={formData.email}
                          onChange={handleInputChange}
                          placeholder="nombre@organizacion.cl"
                          required
                          className="k-input"
                        />
                      </div>

                      <div className="k-field">
                        <label htmlFor="beta-categoria" className="k-label">
                          Perfil de uso
                        </label>
                        <select
                          id="beta-categoria"
                          name="categoria"
                          value={formData.categoria}
                          onChange={handleInputChange}
                          className="k-select"
                        >
                          <option value="beta_tester">
                            Beta gratuita en navegador
                          </option>
                          <option value="equipos">
                            Empresas y Equipos Operativos
                          </option>
                          <option value="educacion">
                            Educación / Docencia
                          </option>
                          <option value="investigadores">
                            Investigación y documentación
                          </option>
                          <option value="instituciones">Sector Público</option>
                          <option value="personas">
                            Uso personal o profesional
                          </option>
                        </select>
                      </div>

                      {/* Campo opcional + 3 chips clicables de 1 clic */}
                      <div className="k-field">
                        <label htmlFor="beta-mensaje" className="k-label">
                          Cuéntanos qué quieres probar{" "}
                          <span className="k-label-opt">(opcional)</span>
                        </label>
                        <div
                          className="k-chip-row"
                          role="group"
                          aria-label="Sugerencias rápidas de uso"
                        >
                          {USE_CASE_CHIPS.map((chip) => {
                            const active = formData.mensaje.includes(chip);
                            return (
                              <button
                                key={chip}
                                type="button"
                                onClick={() => handleChipSelect(chip)}
                                className={
                                  active
                                    ? "k-choice-chip k-choice-chip--active"
                                    : "k-choice-chip"
                                }
                              >
                                {chip}
                              </button>
                            );
                          })}
                        </div>
                        <textarea
                          id="beta-mensaje"
                          name="mensaje"
                          value={formData.mensaje}
                          onChange={handleInputChange}
                          rows={3}
                          placeholder="Opcional: cuéntanos brevemente qué documentos de prueba te gustaría consultar..."
                          className="k-textarea"
                        />
                      </div>

                      {/* Fila opcional de chips Dark Social */}
                      <div className="k-field">
                        <span className="k-label">
                          ¿Cómo nos conociste?{" "}
                          <span className="k-label-opt">(opcional)</span>
                        </span>
                        <div
                          className="k-chip-row"
                          role="group"
                          aria-label="¿Cómo nos conociste?"
                        >
                          {DARK_SOCIAL_OPTIONS.map((option) => {
                            const active = darkSocialSource === option;
                            return (
                              <button
                                key={option}
                                type="button"
                                onClick={() =>
                                  setDarkSocialSource(active ? "" : option)
                                }
                                aria-pressed={active}
                                className={
                                  active
                                    ? "k-choice-chip k-choice-chip--active"
                                    : "k-choice-chip"
                                }
                              >
                                {option}
                              </button>
                            );
                          })}
                        </div>
                      </div>

                      {/* Checkbox obligatorio de consentimiento (no pre-marcado) */}
                      <label className="k-consent-label" htmlFor="beta-consent">
                        <input
                          id="beta-consent"
                          type="checkbox"
                          checked={consentAccepted}
                          onChange={(e) => setConsentAccepted(e.target.checked)}
                          required
                          className="k-consent-checkbox"
                        />
                        <span className="k-consent-text">
                          Acepto los{" "}
                          <Link
                            href="/terminos"
                            className="k-consent-link"
                            target="_blank"
                            rel="noopener noreferrer"
                          >
                            Términos de la Beta
                          </Link>{" "}
                          y la{" "}
                          <Link
                            href="/privacidad"
                            className="k-consent-link"
                            target="_blank"
                            rel="noopener noreferrer"
                          >
                            Política de Privacidad
                          </Link>
                          , y declaro que durante la Beta utilizaré únicamente
                          archivos de prueba sin datos personales ni
                          confidenciales.
                        </span>
                      </label>

                      <button
                        type="submit"
                        disabled={isSubmitting}
                        className="k-cta-submit"
                      >
                        {isSubmitting ? (
                          <>
                            <span
                              className="k-spinner"
                              aria-hidden="true"
                            />
                            Enviando solicitud...
                          </>
                        ) : (
                          <>Solicitar acceso a la Beta gratuita &rarr;</>
                        )}
                      </button>

                      <p className="k-form-footnote">
                        Te enviamos tu acceso por correo; una vez dentro, creas
                        tu espacio en 5 minutos sin instalar nada.
                      </p>
                    </form>
                  </>
                ) : (
                  <div className="k-success-box" role="status">
                    <span className="k-success-icon" aria-hidden="true">
                      <svg
                        width="24"
                        height="24"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2.2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      >
                        <polyline points="20 6 9 17 4 12" />
                      </svg>
                    </span>
                    <h2 className="k-success-title">Solicitud recibida</h2>
                    <p className="k-success-text">
                      Registramos tu solicitud de acceso a la Beta gratuita de
                      Kognito A.I. Te escribiremos a{" "}
                      <strong>{formData.email}</strong> con los pasos para
                      ingresar.
                    </p>
                    <div className="k-success-actions">
                      <button
                        type="button"
                        onClick={() => {
                          setSubmitted(false);
                          setConsentAccepted(false);
                        }}
                        className="k-btn-secondary"
                      >
                        Enviar otra solicitud
                      </button>
                      <Link href="/presentacion" className="k-btn-secondary">
                        Volver al inicio
                      </Link>
                    </div>
                  </div>
                )}
              </div>
            </section>
          </div>
        </div>
      </main>

      {/* Footer sobrio oficial v3 */}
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
              __html:
                "<!-- legal_entity_footer: vacío hasta cierre de GATE C1 -->",
            }}
          />
        </div>
      </footer>
    </div>
  );
}
