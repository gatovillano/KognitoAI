# core/beta_model_allowlist.py
"""Allowlist de modelos del gateway público beta (Candado 5, T3).

Fail-closed: si no hay allowlist efectiva o el modelo beta configurado
no está en la allowlist, el gateway no sirve ningún modelo (503).
El cliente nunca puede imponer un modelo fuera de la lista: el modelo
servido es siempre el configurado (BETA_LLM_MODEL) cuando está
explícitamente aprobado por BETA_ALLOWED_MODELS.

Este módulo es puro a nivel de import (no importa settings al cargar):
las funciones que leen configuración importan settings de forma perezosa
para evitar ciclos con core.config.
"""

import os
from typing import Optional, Tuple

BETA_MODEL_ALIAS = "kognito-agent"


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

    Devuelve el id normalizado del modelo configurado si está aprobado.
    Lanza BetaModelNotConfigured (503) si no hay allowlist efectiva o el
    configurado no está en la lista, y BetaModelNotAllowed (400) si el
    cliente pide cualquier otro modelo. El alias público kognito-agent
    y un modelo vacío se resuelven al configurado aprobado.
    """
    if allowed_models is not None:
        allowed = parse_beta_allowed_models(allowed_models)
    else:
        allowed = get_beta_allowed_models()
    if configured_model is not None:
        configured = normalize_beta_model_id(configured_model)
    else:
        configured = get_configured_beta_model()

    if not allowed or not configured or configured not in allowed:
        raise BetaModelNotConfigured("beta model allowlist not configured")

    requested = normalize_beta_model_id(requested_model)
    if requested in ("", BETA_MODEL_ALIAS) or requested == configured:
        return configured
    raise BetaModelNotAllowed(requested)
