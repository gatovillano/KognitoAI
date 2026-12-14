/**
 * Módulos ocultos en MVP (beta cerrada) — sin fork.
 *
 * Espejo frontend de `MVP_DISABLED_MODULES` (backend, runtime).
 * `NEXT_PUBLIC_MVP_HIDDEN_MODULES` es BUILD-TIME: Next.js lo inlinea al
 * construir; cambiarlo en runtime (VPS) no tiene efecto sin rebuild de la
 * imagen frontend. Vacío = todos los módulos visibles (dev local).
 */
const raw = process.env.NEXT_PUBLIC_MVP_HIDDEN_MODULES ?? "";

export const MVP_HIDDEN_MODULES: ReadonlySet<string> = new Set(
  raw
    .split(",")
    .map((m) => m.trim().toLowerCase())
    .filter(Boolean),
);

export function isMvpModuleHidden(module: string): boolean {
  return MVP_HIDDEN_MODULES.has(module.trim().toLowerCase());
}
