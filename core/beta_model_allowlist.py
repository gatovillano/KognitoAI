# core/beta_model_allowlist.py
"""Resolución de modelo del gateway público beta.

Decisión CEO 2026-12-15: sin lista blanca en la beta. El modelo por
defecto es el global configurado por el administrador en el panel
(/admin/llm-settings); si el cliente pide otro modelo por API, se
honra tal cual (normalizado) a través del proveedor fijo Kilo, sujeto
a cuota diaria y clave beta. El riesgo de elegir un modelo que
entrene con datos es del usuario que lo pide.

Compatibilidad: `allowed_models` se acepta pero se ignora;
`get_beta_allowed_models()` devuelve solo el modelo configurado.
Fail-closed solo si no hay modelo pedido ni configurado.
"""

import os
from typing import Optional, Tuple

BETA_MODEL_ALIAS = "kognito-agent"
BETA_MODEL_ALIASES = frozenset({BETA_MODEL_ALIAS, "default", ""})


class BetaModelNotConfigured(Exception):
    """No hay allowlist efectiva o el modelo configurado no está aprobado."""


class BetaModelNotAllowed(Exception):
    """El modelo pedido por el cliente no es el modelo servido aprobado."""


def normalize_beta_model_id(value) -> str:
    """Normaliza un id de modelo: trim, minúsculas, sin prefijo de proveedor.

    Quita un único prefijo de proveedor conocido (gemini/, kilocode/,
    openai/) para que ``kilocode/meta/muse-ember-1.1:free``,
    ``meta/muse-ember-1.1:free`` y ``openai/meta/muse-ember-1.1:free``
    sean el mismo id canónico. Nunca quita más de un segmento: el resto
    del id (p. ej. ``meta/...``) se conserva intacto.
    """
    if value is None:
        return ""
    normalized = str(value).strip().strip('"').strip("'").lower()
    for _prefix in ("gemini/", "kilocode/", "openai/"):
        if normalized.startswith(_prefix):
            normalized = normalized[len(_prefix):]
            break
    return normalized.strip()


def parse_beta_allowed_models(raw) -> Tuple[str, ...]:
    """Parsea una allowlist desde string CSV o iterable. Deduplica y normaliza."""
    if raw is None:
        return ()
    if isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        items = str(raw).split(",")
    out = []
    seen = set()
    for item in items:
        normalized = normalize_beta_model_id(item)
        if normalized and normalized not in seen:
            seen.add(normalized)
            out.append(normalized)
    return tuple(out)


def get_configured_beta_model() -> str:
    """Modelo beta configurado (solo BETA_LLM_MODEL, nunca el global)."""
    try:
        from core.config import settings

        return normalize_beta_model_id(getattr(settings, "beta_llm_model", None))
    except Exception:
        return normalize_beta_model_id(os.getenv("BETA_LLM_MODEL"))


def get_beta_allowed_models() -> Tuple[str, ...]:
    """Allowlist efectiva del gateway beta.

    Orden: BETA_ALLOWED_MODELS explícita (settings.beta_allowed_models);
    si no hay lista explícita, solo el modelo beta configurado.
    Nunca deriva del modelo global del sistema.
    """
    configured = None
    try:
        from core.config import settings

        raw = getattr(settings, "beta_allowed_models", None)
        parsed = parse_beta_allowed_models(raw)
        if parsed:
            return parsed
        configured = getattr(settings, "beta_llm_model", None)
    except Exception:
        parsed = parse_beta_allowed_models(os.getenv("BETA_ALLOWED_MODELS"))
        if parsed:
            return parsed
        configured = os.getenv("BETA_LLM_MODEL")
    return parse_beta_allowed_models(configured)


def resolve_beta_model(
    requested_model,
    allowed_models=None,
    configured_model=None,
) -> str:
    """Resuelve el modelo servido para una petición del gateway beta.

    Sin lista blanca en beta (decisión CEO 2026-12-15): el parámetro
    `allowed_models` se ignora por compatibilidad. Si el cliente pide
    un modelo concreto (distinto del alias), se honra normalizado; el
    alias `kognito-agent` o un modelo vacío se resuelven al modelo
    global configurado por el administrador. Solo lanza
    BetaModelNotConfigured si no hay ni modelo pedido ni configurado.
    """
    if configured_model is not None:
        configured = normalize_beta_model_id(configured_model)
    else:
        configured = get_configured_beta_model()

    requested = normalize_beta_model_id(requested_model)
    if requested in BETA_MODEL_ALIASES:
        # Borde: configurado alias ("default"/"kognito-agent", ya
        # normalizado) no es un modelo real -> fail-closed, nunca
        # servir el alias literal upstream.
        if configured and configured not in BETA_MODEL_ALIASES:
            return configured
        raise BetaModelNotConfigured("beta model not configured")
    return requested
