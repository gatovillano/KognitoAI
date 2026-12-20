import Link from "next/link";

/**
 * Landing amable para módulos deshabilitados en MVP (beta cerrada).
 * Server-compatible (sin hooks): se usa desde los layout.tsx de
 * /forms y /galleries para interceptar URL directa y subrutas.
 */
export function MvpModuleLanding({ moduleLabel }: { moduleLabel: string }) {
  return (
    <div className="flex min-h-[60vh] items-center justify-center p-6">
      <div className="w-full max-w-md space-y-4 text-center">
        <h2 className="text-xl font-semibold">{moduleLabel} en preparación</h2>
        <p className="text-sm text-muted-foreground">
          Este módulo estará disponible después de la beta cerrada. Mientras
          tanto, puedes seguir trabajando con tus documentos y con KAI.
        </p>
        <div className="flex items-center justify-center gap-3 pt-2">
          <Link
            href="/documents"
            className="rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground hover:opacity-90"
          >
            Ir a Documentos
          </Link>
          <Link
            href="/chat"
            className="rounded-md border px-4 py-2 text-sm font-medium hover:bg-accent"
          >
            Abrir KAI
          </Link>
        </div>
      </div>
    </div>
  );
}
