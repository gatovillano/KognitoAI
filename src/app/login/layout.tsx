import type { Metadata } from "next";
import { spaceGrotesk, inter, jetbrainsMono } from "@/app/fonts";




export const metadata: Metadata = {
  metadataBase: new URL("https://kognitoai.cloud"),
  title: "Iniciar sesión — Kognito A.I. (Kognito Cloud)",
  description:
    "Accede a tu espacio de trabajo en navegador de Kognito A.I. (Kognito Cloud).",
};

export default function LoginLayout({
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
