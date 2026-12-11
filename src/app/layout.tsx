import type { Metadata } from "next";
import { Inter } from "next/font/google";
import { Suspense } from "react";
import "./globals.css";
import { AuthProvider } from "@/contexts/AuthContext";
import { UserSettingsProvider } from "@/contexts/UserSettingsContext";
import { ThemeProvider } from "@/components/ThemeProvider";
import AnalyticsTracker from "@/components/AnalyticsTracker";
import ToasterWrapper from "@/components/ToasterWrapper";

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-sans",
});

export const metadata: Metadata = {
  metadataBase: new URL("https://kognitoai.cloud"),
  title: "Kognito A.I. — Tu Exocerebro Digital, con cita verificable",
  description:
    "Tu Exocerebro Digital en navegador con memoria en 3 capas. Reúne documentos, notas y agenda con cita verificable al archivo. Prueba la Beta gratuita en kognitoai.cloud/beta.",
  icons: {
    icon: [
      { url: "/favicon.svg", type: "image/svg+xml" },
      { url: "/favicon-32x32.png", sizes: "32x32", type: "image/png" },
    ],
    apple: [{ url: "/apple-touch-icon.png", sizes: "180x180", type: "image/png" }],
  },
  openGraph: {
    type: "website",
    locale: "es_CL",
    url: "https://kognitoai.cloud/",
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

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode; }>) {
  return (
    <html lang="es" suppressHydrationWarning>
      <head>
        <script
          dangerouslySetInnerHTML={{
            __html: `
              (function() {
                var reloadKey = 'next_chunk_reload_count';
                function checkError(msg) {
                  if (msg && (
                    msg.indexOf('ChunkLoadError') !== -1 ||
                    msg.indexOf('Loading chunk') !== -1 ||
                    msg.indexOf('Failed to fetch dynamically imported module') !== -1 ||
                    msg.indexOf('error loading dynamically imported module') !== -1
                  )) {
                    var reloadCount = parseInt(sessionStorage.getItem(reloadKey) || '0', 10);
                    if (reloadCount < 2) {
                      sessionStorage.setItem(reloadKey, (reloadCount + 1).toString());
                      console.warn('ChunkLoadError detectado. Recargando la página para obtener los assets más recientes...');
                      window.location.reload();
                    }
                  }
                }
                // Capturar errores de carga en fase de captura (importante para scripts)
                window.addEventListener('error', function(e) {
                  checkError(e.message || (e.target && e.target.src) || '');
                }, true);
                // Capturar promesas rechazadas (fallos de dynamic import)
                window.addEventListener('unhandledrejection', function(e) {
                  var reason = e.reason && (e.reason.message || e.reason.toString()) || '';
                  checkError(reason);
                });
                // Limpiar el contador tras 5 segundos de carga exitosa
                window.addEventListener('load', function() {
                  setTimeout(function() {
                    sessionStorage.removeItem(reloadKey);
                  }, 5000);
                });
              })();
            `
          }}
        />
      </head>
      <body className={inter.className}>
        <AuthProvider>
          <UserSettingsProvider>
            <ThemeProvider
              attribute="class"
              defaultTheme="system"
              enableSystem
              disableTransitionOnChange
            >
              <Suspense fallback={null}>
                <AnalyticsTracker />
              </Suspense>
              {children}
            </ThemeProvider>
          </UserSettingsProvider>
          <ToasterWrapper richColors position="top-right" /> {/* Configurar Toaster de sonner */}
        </AuthProvider>
      </body>
    </html>
  );
}