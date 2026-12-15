import type { Metadata } from "next";
import { spaceGrotesk, inter, jetbrainsMono } from "@/app/fonts";
import PresentacionClientLayout from "./PresentacionClientLayout";




export const metadata: Metadata = {
  metadataBase: new URL("https://kognitoai.cloud"),
  title: "Kognito A.I. — Tu Exocerebro Digital, con cita verificable",
  description:
    "Tu Exocerebro Digital en navegador con memoria en 3 capas. Reúne documentos, notas y agenda con cita verificable al archivo. Prueba la Beta gratuita en kognitoai.cloud/beta.",
  alternates: {
    canonical: "https://kognitoai.cloud/presentacion",
  },
  openGraph: {
    type: "website",
    locale: "es_CL",
    url: "https://kognitoai.cloud/presentacion",
    siteName: "Kognito A.I.",
    title: "Kognito A.I. — Tu Exocerebro Digital, con cita verificable",
    description:
      "Tu Exocerebro Digital en navegador con memoria en 3 capas. Reúne documentos, notas y agenda con cita verificable al archivo. Prueba la Beta gratuita en kognitoai.cloud/beta.",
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
    title: "Kognito A.I. — Tu Exocerebro Digital, con cita verificable",
    description:
      "Tu Exocerebro Digital en navegador con memoria en 3 capas. Reúne documentos, notas y agenda con cita verificable al archivo. Prueba la Beta gratuita en kognitoai.cloud/beta.",
    images: ["/og/kognito-og-1200x630.png"],
  },
};

export default function PresentacionLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <div
      className={`${spaceGrotesk.variable} ${inter.variable} ${jetbrainsMono.variable}`}
    >
      <PresentacionClientLayout>{children}</PresentacionClientLayout>
    </div>
  );
}
