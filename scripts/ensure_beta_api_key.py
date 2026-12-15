#!/usr/bin/env python3
"""Herramienta operativa (solo beta-local) para asegurar una API Key beta por defecto.

Uso:
    python scripts/ensure_beta_api_key.py --account-id <UUID>

Idempotente: si la cuenta ya tiene una API Key activa y no revocada, no crea otra.
Si crea una nueva, la imprime UNA sola vez por stdout con advertencia de secreto.
Nunca escribe claves a archivos ni a logs.
"""
import argparse
import asyncio
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.api_key_service import ensure_default_beta_api_key  # noqa: E402
from core.config import settings  # noqa: E402
from core.database import Account, SessionLocal  # noqa: E402


async def _run(account_id_str: str) -> int:
    try:
        account_uuid = uuid.UUID(account_id_str)
    except ValueError:
        print("ERROR: --account-id debe ser un UUID válido.", file=sys.stderr)
        return 2

    if not settings.beta_auto_provision_api_key:
        print(
            "INFO: BETA_AUTO_PROVISION_API_KEY está desactivado (false). No se creó ninguna clave.",
            file=sys.stderr,
        )
        return 0

    async with SessionLocal() as db:
        account = await db.get(Account, account_uuid)
        if not account:
            print(f"ERROR: No existe la cuenta {account_uuid}.", file=sys.stderr)
            return 1

        plain_key = await ensure_default_beta_api_key(db, account.id)
        if plain_key is None:
            print("OK: La cuenta ya tiene una API Key activa y no revocada (sin cambios).")
            return 0

        await db.commit()
        print("ADVERTENCIA DE SECRETO: Guarda esta clave ahora; no volverá a mostrarse.")
        print(plain_key)
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Asegura una API Key beta por defecto para una cuenta (idempotente)."
    )
    parser.add_argument("--account-id", required=True, help="UUID de la cuenta destino")
    args = parser.parse_args()
    return asyncio.run(_run(args.account_id))


if __name__ == "__main__":
    raise SystemExit(main())
