#!/usr/bin/env python3
"""
Instalador oficial de la extensión KogniBoard para KognitoAI.

Uso:
  python install.py [--kognito-dir /ruta/a/KognitoAI]
  python install.py --uninstall [--kognito-dir /ruta/a/KognitoAI]
"""

import argparse
import asyncio
import os
import shutil
import sys

EXT_DIR = os.path.dirname(os.path.abspath(__file__))

ROUTER_SNIPPET = """
# Extension KogniBoard
try:
    from extensions.kogniboard.backend.router import router as kogniboard_router
    app.include_router(kogniboard_router)
except Exception as e:
    logger.warning(f"No se pudo cargar el router de kogniboard: {e}")
"""

EXTENSION_META_SNIPPET = """    {
        "id": "kogniboard",
        "name": "KogniBoard",
        "category": "AI / Communication",
        "description": "Equipos de asistentes IA con roles especializados, videollamada WebRTC full-duplex y actas/tareas automáticas.",
        "icon": "Building2",
        "requires_db": True
    },"""

EXTENSION_INSTALL_BRANCH = """        elif ext_id == "kogniboard":
            try:
                import extensions.kogniboard.backend.models  # noqa: F401
            except ImportError:
                logger.warning("No se pudo importar el modelo de kogniboard")
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
"""

SIDEBAR_SNIPPET = """              {settings?.installed_extensions?.includes('kogniboard') && (
                <Link href="/boardroom" passHref onClick={onLinkClick} title="KogniBoard" className="w-full block">
                  <Button variant={pathname?.startsWith('/boardroom') ? 'secondary' : 'ghost'} className="w-full justify-start h-8 px-2 rounded-xl text-xs">
                    <Building2 className="h-3.5 w-3.5 mr-2 text-muted-foreground" />
                    <span>KogniBoard</span>
                  </Button>
                </Link>
              )}"""


def find_kognito_dir(explicit: str | None) -> str:
    candidates = []
    if explicit:
        candidates.append(os.path.abspath(os.path.expanduser(explicit)))
    candidates.extend([
        os.path.expanduser("~/Proyectos/KognitoAI"),
        os.path.expanduser("~/KognitoAI"),
        os.path.abspath(os.path.join(EXT_DIR, "../KognitoAI")),
    ])
    for path in candidates:
        if os.path.isfile(os.path.join(path, "run_api.py")):
            return path
    raise RuntimeError(
        "No se encontró la instalación de KognitoAI. "
        "Pasa la ruta explícita con --kognito-dir /ruta/a/KognitoAI"
    )


def copy_extension_files(kognito_dir: str):
    print("→ Copiando archivos de KogniBoard en KognitoAI...")
    dst_backend = os.path.join(kognito_dir, "extensions", "kogniboard", "backend")
    dst_components = os.path.join(kognito_dir, "src", "components", "kogniboard")
    dst_page_dir = os.path.join(kognito_dir, "src", "app", "(dashboard)", "boardroom")

    os.makedirs(dst_backend, exist_ok=True)
    os.makedirs(dst_components, exist_ok=True)
    os.makedirs(dst_page_dir, exist_ok=True)

    # Asegurar __init__.py en extensions/kogniboard
    ext_init = os.path.join(kognito_dir, "extensions", "kogniboard", "__init__.py")
    if not os.path.exists(ext_init):
        open(ext_init, "w", encoding="utf-8").close()

    # Copia por directorio (no lista fija) para que archivos nuevos
    # (p. ej. backend/tts.py, ElevenLabsSettingsModal.tsx) no queden fuera.
    src_backend = os.path.join(EXT_DIR, "backend")
    for fname in sorted(os.listdir(src_backend)):
        if fname.endswith(".py") and ".bak" not in fname:
            shutil.copy2(os.path.join(src_backend, fname), os.path.join(dst_backend, fname))
            print(f"  ✓ backend/{fname}")

    src_frontend = os.path.join(EXT_DIR, "frontend")
    for fname in sorted(os.listdir(src_frontend)):
        if fname.endswith((".ts", ".tsx", ".css")) and ".bak" not in fname and fname != "page.tsx":
            shutil.copy2(os.path.join(src_frontend, fname), os.path.join(dst_components, fname))
            print(f"  ✓ components/kogniboard/{fname}")

    shutil.copy2(os.path.join(EXT_DIR, "frontend", "page.tsx"), os.path.join(dst_page_dir, "page.tsx"))
    print("  ✓ app/(dashboard)/boardroom/page.tsx")


def patch_main_py(kognito_dir: str):
    path = os.path.join(kognito_dir, "api", "main.py")
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()
    if "kogniboard_router" in content:
        print("  ✓ Router ya registrado en api/main.py")
        return
    marker = "app.include_router(growth_router)"
    if marker in content:
        idx = content.find("except Exception", content.find(marker))
        end_line = content.find("\n", content.find("\n", idx) + 1)
        new_content = content[: end_line + 1] + ROUTER_SNIPPET + content[end_line + 1 :]
    else:
        new_content = content + "\n" + ROUTER_SNIPPET
    with open(path, "w", encoding="utf-8") as f:
        f.write(new_content)
    print("  ✓ Router registrado en api/main.py")


def patch_extensions_py(kognito_dir: str):
    path = os.path.join(kognito_dir, "api", "extensions.py")
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()
    changed = False
    if '"id": "kogniboard"' not in content:
        anchor = '        "id": "growth",'
        if anchor in content:
            block_end = content.find("}", content.find(anchor))
            content = content[: block_end + 1] + ",\n" + EXTENSION_META_SNIPPET.rstrip(",") + content[block_end + 1 :]
            changed = True
    if 'elif ext_id == "kogniboard":' not in content:
        anchor = "        # 2. Registrar como instalada en la cuenta"
        if anchor in content:
            content = content.replace(anchor, EXTENSION_INSTALL_BRANCH + "\n" + anchor, 1)
            changed = True
    if changed:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        print("  ✓ Extensión registrada en api/extensions.py")
    else:
        print("  ✓ Extensión ya registrada en api/extensions.py")


def patch_sidebar(kognito_dir: str):
    path = os.path.join(kognito_dir, "src", "components", "Sidebar.tsx")
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()
    changed = False
    if "Building2" not in content:
        content = content.replace("TrendingUp,", "TrendingUp, Building2,", 1)
        changed = True
    if "/boardroom" not in content:
        anchor = "<span>KogniGrowth</span>"
        if anchor in content:
            close_idx = content.find(")}", content.find(anchor))
            if close_idx != -1:
                content = content[: close_idx + 2] + "\n" + SIDEBAR_SNIPPET + content[close_idx + 2 :]
                changed = True
    if changed:
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        print("  ✓ Enlace KogniBoard agregado en Sidebar.tsx")
    else:
        print("  ✓ Enlace KogniBoard ya presente en Sidebar.tsx")


async def run_db_migrations_and_activate(kognito_dir: str):
    if kognito_dir not in sys.path:
        sys.path.insert(0, kognito_dir)
    from sqlalchemy import select, text
    from core.database import Base, engine, SessionLocal, Account
    import extensions.kogniboard.backend.models  # noqa: F401

    print("→ Creando tablas de KogniBoard en PostgreSQL...")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(
            text(
                "ALTER TABLE boardroom_meetings "
                "ADD COLUMN IF NOT EXISTS participant_agent_ids JSON NOT NULL DEFAULT '[]'::json"
            )
        )
        await conn.execute(
            text(
                "ALTER TABLE boardroom_meetings "
                "ADD COLUMN IF NOT EXISTS thread_id UUID NULL "
                "REFERENCES boardroom_chat_threads(id) ON DELETE SET NULL"
            )
        )
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_boardroom_meetings_thread_id "
                "ON boardroom_meetings (thread_id)"
            )
        )
        await conn.execute(
            text(
                "ALTER TABLE boardroom_agents "
                "ADD COLUMN IF NOT EXISTS tts_engine VARCHAR(16) NOT NULL DEFAULT 'auto'"
            )
        )
        await conn.execute(
            text(
                "ALTER TABLE boardroom_agents "
                "ADD COLUMN IF NOT EXISTS elevenlabs_voice_id VARCHAR(120)"
            )
        )
        await conn.execute(
            text(
                "ALTER TABLE boardroom_direct_messages "
                "ADD COLUMN IF NOT EXISTS artifact_markdown TEXT"
            )
        )
        await conn.execute(
            text(
                "ALTER TABLE boardroom_direct_messages "
                "ADD COLUMN IF NOT EXISTS attachments JSON DEFAULT '[]'::json"
            )
        )
        await conn.execute(
            text(
                "ALTER TABLE boardroom_direct_messages "
                "ADD COLUMN IF NOT EXISTS tool_calls JSON DEFAULT '[]'::json"
            )
        )
        await conn.execute(
            text(
                "ALTER TABLE boardroom_turns "
                "ADD COLUMN IF NOT EXISTS attachments JSON DEFAULT '[]'::json"
            )
        )
    print("  ✓ Tablas boardroom_* creadas/verificadas.")

    # Activar extensión en todas las cuentas existentes para disponibilidad inmediata
    async with SessionLocal() as db:
        res = await db.execute(select(Account))
        accounts = res.scalars().all()
        for acc in accounts:
            exts = list(acc.installed_extensions or [])
            if "kogniboard" not in exts:
                exts.append("kogniboard")
                acc.installed_extensions = exts
                db.add(acc)
        await db.commit()
    print("  ✓ Extensión 'kogniboard' activada en cuentas de KognitoAI.")


def uninstall_extension(kognito_dir: str):
    print(f"→ Desinstalando KogniBoard de {kognito_dir}...")
    for rel in [
        os.path.join("extensions", "kogniboard"),
        os.path.join("src", "components", "kogniboard"),
        os.path.join("src", "app", "(dashboard)", "boardroom"),
    ]:
        full = os.path.join(kognito_dir, rel)
        if os.path.exists(full):
            shutil.rmtree(full)
            print(f"  ✓ Eliminado {rel}")
    print("✓ Archivos de KogniBoard eliminados (las tablas de datos en PostgreSQL se conservan por seguridad).")


def main():
    parser = argparse.ArgumentParser(description="Instalador de KogniBoard para KognitoAI")
    parser.add_argument("--kognito-dir", type=str, default=None, help="Ruta a KognitoAI")
    parser.add_argument("--uninstall", action="store_true", help="Desinstala la extensión")
    parser.add_argument("--skip-db", action="store_true", help="Omitir migración DB")
    args = parser.parse_args()

    kognito_dir = find_kognito_dir(args.kognito_dir)
    print(f"📦 KognitoAI detectado en: {kognito_dir}")

    if args.uninstall:
        uninstall_extension(kognito_dir)
        return

    copy_extension_files(kognito_dir)
    patch_main_py(kognito_dir)
    patch_extensions_py(kognito_dir)
    patch_sidebar(kognito_dir)

    if not args.skip_db:
        try:
            asyncio.run(run_db_migrations_and_activate(kognito_dir))
        except Exception as exc:
            print(f"⚠️ No se pudo ejecutar migración DB automáticamente ({exc}).")
            print("   Asegúrate de correr este script con el venv_host de KognitoAI y PostgreSQL activo.")

    print("\n✅ KogniBoard instalado correctamente en KognitoAI.")
    print("   1) Reinicia el backend y frontend de KognitoAI (o recarga Next.js).")
    print("   2) Para activar videollamada WebRTC full-duplex (gratis/local):")
    print(f"      cd {EXT_DIR} && docker compose -f docker-compose.media.yml up -d --build")


if __name__ == "__main__":
    main()
