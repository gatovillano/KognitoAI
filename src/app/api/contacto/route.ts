import { NextRequest, NextResponse } from "next/server";
import { Pool } from "pg";
import crypto from "crypto";
import { LEGAL_POLICY_VERSION, LEGAL_CONTACT_EMAIL } from "@/lib/legal";

const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

// Rate limit en memoria por IP para tráfico externo (ej. campañas Meta)
const RATE_LIMIT_WINDOW_MS = 60_000;
const RATE_LIMIT_MAX_REQUESTS = 5;
const RATE_LIMIT_MAX_ENTRIES = 1000;
const rateLimitStore = new Map<string, number[]>();

function getClientIp(request: NextRequest): string {
  const cfIp = request.headers.get("cf-connecting-ip");
  if (cfIp && cfIp.trim()) return cfIp.trim();
  const xff = request.headers.get("x-forwarded-for");
  if (xff && xff.trim()) return xff.split(",")[0].trim();
  const realIp = request.headers.get("x-real-ip");
  if (realIp && realIp.trim()) return realIp.trim();
  return "unknown";
}

function checkRateLimit(ip: string): { allowed: boolean; retryAfterSec: number } {
  const now = Date.now();
  const cutoff = now - RATE_LIMIT_WINDOW_MS;

  if (rateLimitStore.size > RATE_LIMIT_MAX_ENTRIES) {
    for (const [key, timestamps] of rateLimitStore.entries()) {
      const recent = timestamps.filter((t) => t > cutoff);
      if (recent.length === 0) {
        rateLimitStore.delete(key);
      } else {
        rateLimitStore.set(key, recent);
      }
    }
  }

  const timestamps = (rateLimitStore.get(ip) || []).filter((t) => t > cutoff);
  if (timestamps.length >= RATE_LIMIT_MAX_REQUESTS) {
    const oldest = timestamps[0];
    const retryAfterSec = Math.max(1, Math.ceil((oldest + RATE_LIMIT_WINDOW_MS - now) / 1000));
    rateLimitStore.set(ip, timestamps);
    return { allowed: false, retryAfterSec };
  }

  timestamps.push(now);
  rateLimitStore.set(ip, timestamps);
  return { allowed: true, retryAfterSec: 0 };
}

let pool: Pool | null = null;

function getPgConnectionString(): string {
  const raw = process.env.DATABASE_URL || "";
  if (raw) {
    return raw.replace(/^postgresql\+[^:]+:\/\//, "postgresql://");
  }
  const user = process.env.POSTGRES_USER;
  const pass = process.env.POSTGRES_PASSWORD;
  const host = process.env.POSTGRES_HOST || "127.0.0.1";
  const port = process.env.POSTGRES_PORT || "5432";
  const db = process.env.POSTGRES_DB;
  if (!user || !pass || !db) {
    throw new Error(
      "Configuración de base de datos incompleta: define DATABASE_URL o POSTGRES_USER/POSTGRES_PASSWORD/POSTGRES_DB"
    );
  }
  return `postgresql://${encodeURIComponent(user)}:${encodeURIComponent(pass)}@${host}:${port}/${db}`;
}

function getPool(): Pool {
  if (!pool) {
    pool = new Pool({
      connectionString: getPgConnectionString(),
      max: 5,
      idleTimeoutMillis: 30000,
    });
  }
  return pool;
}


export async function POST(request: NextRequest) {
  try {
    const clientIp = getClientIp(request);
    const rate = checkRateLimit(clientIp);
    if (!rate.allowed) {
      console.warn("[BETA_LEAD] Rate limit excedido | status=429");
      return NextResponse.json(
        { error: "Demasiadas solicitudes. Por favor espera un minuto e intenta nuevamente." },
        {
          status: 429,
          headers: { "Retry-After": String(rate.retryAfterSec) },
        }
      );
    }

    const body = await request.json();
    const {
      nombre,
      organizacion,
      email,
      categoria,
      mensaje,
      website,
      dark_social_source,
      utm_source,
      utm_medium,
      utm_campaign,
      utm_content,
      utm_term,
      referrer,
      consent_accepted,
      policy_version,
    } = body;

    // Honeypot anti-bot: si viene relleno, aceptar silenciosamente sin insertar en DB
    if (typeof website === "string" && website.trim().length > 0) {
      console.info("[BETA_LEAD] Honeypot disparado | status=ignored");
      return NextResponse.json({
        success: true,
        message: "Solicitud recibida.",
      });
    }

    if (consent_accepted !== true) {
      return NextResponse.json(
        {
          error:
            "Debes aceptar los Términos de la Beta y la Política de Privacidad para continuar.",
        },
        { status: 400 }
      );
    }

    const cleanName = typeof nombre === "string" ? nombre.trim() : "";
    const cleanEmail = typeof email === "string" ? email.trim().toLowerCase() : "";
    const cleanOrg = typeof organizacion === "string" ? organizacion.trim() : "";
    const cleanMensaje = typeof mensaje === "string" ? mensaje.trim() : "";
    const cleanCategoria =
      typeof categoria === "string" && categoria.trim()
        ? categoria.trim()
        : "beta_tester";
    const cleanPolicyVersion =
      typeof policy_version === "string" && policy_version.trim()
        ? policy_version.trim()
        : LEGAL_POLICY_VERSION;
    const cleanDark = typeof dark_social_source === "string" ? dark_social_source.trim() : "";
    const cleanUtmSource = typeof utm_source === "string" ? utm_source.trim() : "";
    const cleanUtmMedium = typeof utm_medium === "string" ? utm_medium.trim() : "";
    const cleanUtmCampaign = typeof utm_campaign === "string" ? utm_campaign.trim() : "";
    const cleanUtmContent = typeof utm_content === "string" ? utm_content.trim() : "";
    const cleanUtmTerm = typeof utm_term === "string" ? utm_term.trim() : "";
    const cleanReferrer = typeof referrer === "string" ? referrer.trim() : "";

    if (!cleanName || !cleanEmail) {
      return NextResponse.json(
        { error: "Campos requeridos faltantes (nombre y correo electrónico)." },
        { status: 400 }
      );
    }

    if (cleanName.length > 120 || cleanEmail.length > 254 || cleanOrg.length > 160 || cleanMensaje.length > 2000 || cleanCategoria.length > 60 || cleanPolicyVersion.length > 60 || cleanDark.length > 120 || cleanUtmSource.length > 120 || cleanUtmMedium.length > 120 || cleanUtmCampaign.length > 120 || cleanUtmContent.length > 120 || cleanUtmTerm.length > 120 || cleanReferrer.length > 500) {
      return NextResponse.json(
        { error: "Uno o más campos exceden el largo permitido." },
        { status: 400 }
      );
    }

    if (!EMAIL_REGEX.test(cleanEmail)) {
      return NextResponse.json(
        { error: "Por favor ingresa un correo electrónico válido." },
        { status: 400 }
      );
    }

    const leadId = crypto.randomUUID();
    const acceptedAt = new Date().toISOString();

    const db = getPool();

    await db.query(
      `INSERT INTO beta_leads (
        id, nombre, organizacion, email, categoria, mensaje,
        dark_social_source, utm_source, utm_medium, utm_campaign,
        utm_content, utm_term, referrer, consent_accepted,
        policy_version, accepted_at, created_at
      ) VALUES (
        $1, $2, $3, $4, $5, $6,
        $7, $8, $9, $10,
        $11, $12, $13, $14,
        $15, $16, NOW()
      )`,
      [
        leadId,
        cleanName,
        cleanOrg,
        cleanEmail,
        cleanCategoria,
        cleanMensaje,
        cleanDark,
        cleanUtmSource,
        cleanUtmMedium,
        cleanUtmCampaign,
        cleanUtmContent,
        cleanUtmTerm,
        cleanReferrer,
        true,
        cleanPolicyVersion,
        acceptedAt,
      ]
    );

    // Log técnico sanitizado sin PII
    console.info(
      `[BETA_LEAD] Solicitud registrada | categoria=${cleanCategoria} | policy_version=${cleanPolicyVersion} | status=ok`
    );

    return NextResponse.json({
      success: true,
      id: leadId,
      message: `Solicitud recibida exitosamente para ${LEGAL_CONTACT_EMAIL}`,
      accepted_at: acceptedAt,
    });
  } catch (error) {
    console.error("[BETA_LEAD] Error al procesar solicitud | status=error", {
      name: error instanceof Error ? error.name : "UnknownError",
    });
    return NextResponse.json(
      { error: "Error al procesar la solicitud de contacto." },
      { status: 500 }
    );
  }
}
