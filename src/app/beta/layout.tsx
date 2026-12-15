import type { Metadata } from "next";
import { spaceGrotesk, inter, jetbrainsMono } from "@/app/fonts";




export const metadata: Metadata = {
  metadataBase: new URL("https://kognitoai.cloud"),
  title: "Kognito A.I. — Beta gratuita en navegador",
  description:
    "Solicita acceso a la Beta gratuita de Kognito A.I. (Kognito Cloud) en navegador. Sin instalar nada y sin tarjeta.",
  alternates: {
    canonical: "https://kognitoai.cloud/beta",
  },
  openGraph: {
    type: "website",
    locale: "es_CL",
    url: "https://kognitoai.cloud/beta",
    siteName: "Kognito A.I.",
    title: "Kognito A.I. — Beta gratuita en navegador",
    description:
      "Solicita acceso a la Beta gratuita de Kognito A.I. (Kognito Cloud) en navegador. Sin instalar nada y sin tarjeta.",
    images: [
      {
        url: "/og/kognito-og-1200x630.png",
        width: 1200,
        height: 630,
        alt: "Kognito A.I. — Tu Exocerebro Digital, con cita verificable",
      },
    ],
  },
  twitter: {
    card: "summary_large_image",
    title: "Kognito A.I. — Beta gratuita en navegador",
    description:
      "Solicita acceso a la Beta gratuita de Kognito A.I. (Kognito Cloud) en navegador. Sin instalar nada y sin tarjeta.",
    images: ["/og/kognito-og-1200x630.png"],
  },
};

export default function BetaLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <div
      className={`${spaceGrotesk.variable} ${inter.variable} ${jetbrainsMono.variable}`}
    >
      {children}
    </div>
  );
}
