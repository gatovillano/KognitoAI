import localFont from "next/font/local";

/**
 * Fuentes locales (woff2 latin) — reemplaza next/font/google.
 *
 * Causa raíz del fallo de build beta (2026-12-15):
 * Con el User-Agent viejo que usa el loader de Next (Chrome/104),
 * Google Fonts devuelve para Space Grotesk URLs sin extensión
 * (https://fonts.gstatic.com/l/font?kit=...), y el loader revienta
 * en loader.js:122 al hacer /\.(woff|woff2|...)$/.exec(url)[1] sobre null.
 * Con next/font/local el build ya no depende de la red ni de Google.
 * Archivos en src/app/fonts/ (latin, woff2, OFL).
 */
export const spaceGrotesk = localFont({
  src: [
    { path: "./fonts/space-grotesk-600.woff2", weight: "600", style: "normal" },
    { path: "./fonts/space-grotesk-700.woff2", weight: "700", style: "normal" },
  ],
  variable: "--font-display",
  display: "swap",
  preload: true,
});

export const inter = localFont({
  src: [{ path: "./fonts/inter-var.woff2", weight: "100 900", style: "normal" }],
  variable: "--font-sans",
  display: "swap",
  preload: true,
});

export const jetbrainsMono = localFont({
  src: [{ path: "./fonts/jetbrains-mono-500.woff2", weight: "500", style: "normal" }],
  variable: "--font-mono",
  display: "swap",
  preload: false,
});
