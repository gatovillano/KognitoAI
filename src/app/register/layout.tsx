import type { Metadata } from "next";
import { spaceGrotesk, inter, jetbrainsMono } from "@/app/fonts";




export const metadata: Metadata = {
  metadataBase: new URL("https://kognitoai.cloud"),
  title: "Crear cuenta — Kognito A.I. (Kognito Cloud)",
  description:
    "Crea tu cuenta en Kognito A.I. (Kognito Cloud) para acceder a tu Exocerebro Digital en navegador.",
};

export default function RegisterLayout({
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
