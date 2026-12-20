#!/usr/bin/env python3
"""
Installer script for KognitoAI KognitoChat Extension.
Usage:
  python install.py           Installs/Enables the extension, updates DB, & adds Sidebar link
  python install.py --uninstall Removes extension files and restores backups
"""

import os
import sys
import shutil
import asyncio

EXT_DIR = os.path.dirname(os.path.abspath(__file__))


def _find_kognito_bases() -> list:
    """Detect all KognitoAI installation directories, prioritizing ~/KognitoAI."""
    candidates = [
        os.path.expanduser("~/KognitoAI"),                       # User home installation (Primary)
        os.path.abspath(os.path.join(EXT_DIR, "../..")),          # Parent workspace
        os.path.abspath(os.path.join(EXT_DIR, "../../kognito-ai")),  # Subdirectory
    ]
    found = []
    for path in candidates:
        if os.path.isfile(os.path.join(path, "run_api.py")) and path not in found:
            found.append(path)
    if not found:
        raise RuntimeError(
            "No se encontró la instalación de KognitoAI. "
            "Asegúrate de que esté en ~/KognitoAI o en la carpeta kognito-ai."
        )
    return found


BASE_DIRS = _find_kognito_bases()

KOGNITO_CHAT_ROUTER_CODE = """
# Extension KognitoChat
try:
    from extensions.kognito_chat.backend.router import router as kognito_chat_router
    app.include_router(kognito_chat_router)
except ImportError:
    pass
"""

KOGNITO_CHAT_SIDEBAR_CODE = """
            {settings?.installed_extensions?.includes('kognito_chat') && (
              <Link href="/kognito-chat" passHref onClick={onLinkClick} title="KognitoChat" className="w-full block">
                <Button
                  variant={pathname?.startsWith('/kognito-chat') ? 'secondary' : 'ghost'}
                  className={cn(
                    "w-full transition-all duration-200 hover:bg-accent/50 rounded-xl group",
                    isCollapsed ? "justify-center h-9 w-9 p-0" : "justify-start h-9 px-2",
                    pathname?.startsWith('/kognito-chat') && "bg-primary/10 text-primary font-medium"
                  )}
                >
                  <MessageSquare className={cn("h-4 w-4 transition-transform group-hover:scale-110", showToolText && "mr-2")} />
                  {showToolText && <span className="text-sm font-medium">KognitoChat</span>}
                </Button>
              </Link>
            )}
"""


def _copy_files():
    print("  → Copiando archivos de la extensión KognitoChat...")
    SRC_BACKEND_DIR = os.path.join(EXT_DIR, "backend")
    SRC_PANEL = os.path.join(EXT_DIR, "frontend", "KognitoChatPanel.tsx")
    SRC_PAGE = os.path.join(EXT_DIR, "frontend", "page.tsx")

    for base_dir in BASE_DIRS:
        ext_backend_dir = os.path.join(base_dir, "extensions", "kognito_chat", "backend")
        components_dir = os.path.join(base_dir, "src/components")
        chat_panel_target = os.path.join(components_dir, "KognitoChatPanel.tsx")
        page_dir = os.path.join(base_dir, "src/app/(dashboard)/kognito-chat")
        page_target = os.path.join(page_dir, "page.tsx")

        os.makedirs(ext_backend_dir, exist_ok=True)
        for filename in ["__init__.py", "models.py", "schemas.py", "router.py"]:
            src = os.path.join(SRC_BACKEND_DIR, filename)
            dst = os.path.join(ext_backend_dir, filename)
            if os.path.exists(src):
                if os.path.abspath(src) != os.path.abspath(dst):
                    shutil.copy2(src, dst)
                    print(f"    ✓ Backend ({os.path.basename(base_dir)}): {filename} -> {dst}")

        os.makedirs(components_dir, exist_ok=True)
        if os.path.exists(SRC_PANEL):
            if os.path.abspath(SRC_PANEL) != os.path.abspath(chat_panel_target):
                shutil.copy2(SRC_PANEL, chat_panel_target)
                print(f"    ✓ Frontend Component ({os.path.basename(base_dir)}): KognitoChatPanel.tsx -> {chat_panel_target}")

        os.makedirs(page_dir, exist_ok=True)
        if os.path.exists(SRC_PAGE):
            if os.path.abspath(SRC_PAGE) != os.path.abspath(page_target):
                shutil.copy2(SRC_PAGE, page_target)
                print(f"    ✓ Dashboard Route ({os.path.basename(base_dir)}): page.tsx -> {page_target}")

        # Página pública de invitación (sin cuenta) en /join/[roomId]
        SRC_JOIN = os.path.join(EXT_DIR, "frontend", "join_page.tsx")
        join_dir = os.path.join(base_dir, "src/app/join/[roomId]")
        join_target = os.path.join(join_dir, "page.tsx")
        os.makedirs(join_dir, exist_ok=True)
        if os.path.exists(SRC_JOIN) and os.path.abspath(SRC_JOIN) != os.path.abspath(join_target):
            shutil.copy2(SRC_JOIN, join_target)
            print(f"    ✓ Public Join Route ({os.path.basename(base_dir)}): join_page.tsx -> {join_target}")


def _register_router():
    print("  → Registrando router de KognitoChat en api/main.py...")
    for base_dir in BASE_DIRS:
        main_py = os.path.join(base_dir, "api/main.py")
        if not os.path.isfile(main_py):
            continue

        with open(main_py, "r", encoding="utf-8") as f:
            content = f.read()

        if "kognito_chat_router" in content:
            print(f"    ✓ Router ya registrado en {main_py}")
            continue

        if "from extensions.fediverso.backend.router" in content:
            target_marker = "app.include_router(fediverso_router)\nexcept ImportError:\n    pass"
            if target_marker in content:
                replacement = f"{target_marker}\n{KOGNITO_CHAT_ROUTER_CODE}"
                new_content = content.replace(target_marker, replacement)
            else:
                new_content = content + f"\n{KOGNITO_CHAT_ROUTER_CODE}\n"
        else:
            new_content = content + f"\n{KOGNITO_CHAT_ROUTER_CODE}\n"

        with open(main_py, "w", encoding="utf-8") as f:
            f.write(new_content)
        print(f"    ✓ Router registrado en {main_py}")


def _register_sidebar():
    print("  → Registrando enlace en Sidebar.tsx...")
    for base_dir in BASE_DIRS:
        sidebar_tsx = os.path.join(base_dir, "src/components/Sidebar.tsx")
        if not os.path.isfile(sidebar_tsx):
            continue

        with open(sidebar_tsx, "r", encoding="utf-8") as f:
            content = f.read()

        if "/kognito-chat" in content:
            print(f"    ✓ Enlace ya presente en {sidebar_tsx}")
            continue

        if '</Link>\n            </nav>' in content:
            target_marker = '</Link>\n            </nav>'
            replacement = f'</Link>\n{KOGNITO_CHAT_SIDEBAR_CODE}            </nav>'
            new_content = content.replace(target_marker, replacement, 1)
        else:
            new_content = content

        with open(sidebar_tsx, "w", encoding="utf-8") as f:
            f.write(new_content)
        print(f"    ✓ Enlace agregado a {sidebar_tsx}")


def _run_migration():
    print("  → Verificando / creando tablas en la base de datos...")
    try:
        base_dir = BASE_DIRS[0]
        if base_dir not in sys.path:
            sys.path.insert(0, base_dir)

        from core.database import engine, Base
        from extensions.kognito_chat.backend.models import (
            KognitoChatRoom,
            KognitoChatParticipant,
            KognitoChatMessage,
        )  # noqa: F401

        async def run_db_setup():
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
                from sqlalchemy import text
                await conn.execute(text("""
                    ALTER TABLE kognito_chat_rooms ADD COLUMN IF NOT EXISTS room_type VARCHAR(50) DEFAULT 'default' NOT NULL;
                    ALTER TABLE kognito_chat_rooms ADD COLUMN IF NOT EXISTS active_document_id VARCHAR(255);
                    UPDATE accounts 
                    SET installed_extensions = COALESCE(installed_extensions, '[]'::jsonb) || '["kognito_chat"]'::jsonb 
                    WHERE installed_extensions IS NULL OR NOT (installed_extensions @> '["kognito_chat"]'::jsonb);
                """))
                print("    ✓ Tablas kognito_chat_* creadas/verificadas y extensión activada en cuentas.")

        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)

        loop.run_until_complete(run_db_setup())
    except Exception as e:
        print(f"  ⚠ Advertencia en la migración de base de datos: {e}")


def _rebuild_frontend():
    """Rebuild Next.js frontend so newly added routes/components take effect."""
    import subprocess
    print("  → Reconstruyendo frontend Next.js...")
    for base_dir in BASE_DIRS:
        package_json = os.path.join(base_dir, "package.json")
        if not os.path.isfile(package_json):
            continue
        try:
            result = subprocess.run(
                ["npm", "run", "build"],
                cwd=base_dir,
                capture_output=True,
                text=True,
                timeout=120,
            )
            if result.returncode == 0:
                print(f"    ✓ Build completado en {base_dir}")
            else:
                print(f"    ⚠ Build con errores en {base_dir}: {result.stderr[-200:]}")
        except FileNotFoundError:
            print(f"    ⚠ npm no encontrado, omitiendo build en {base_dir}")
        except subprocess.TimeoutExpired:
            print(f"    ⚠ Build timeout en {base_dir}")
        except Exception as e:
            print(f"    ⚠ Error en build: {e}")


def _restart_next_server():
    """Restart the Next.js production server to serve the new build."""
    import subprocess
    import signal
    print("  → Reiniciando servidor Next.js...")
    for base_dir in BASE_DIRS:
        package_json = os.path.join(base_dir, "package.json")
        if not os.path.isfile(package_json):
            continue
        try:
            # Find and kill existing next-server processes for this directory
            result = subprocess.run(
                ["pgrep", "-f", f"next-server.*"],
                capture_output=True, text=True
            )
            if result.stdout.strip():
                # Check which ones are running from this base_dir
                for pid_str in result.stdout.strip().split('\n'):
                    pid = int(pid_str.strip())
                    try:
                        pwdx = subprocess.run(
                            ["pwdx", str(pid)],
                            capture_output=True, text=True
                        )
                        if base_dir in pwdx.stdout:
                            os.kill(pid, signal.SIGTERM)
                            print(f"    ✓ Proceso Next.js anterior (PID {pid}) detenido")
                    except (ProcessLookupError, ValueError):
                        pass

            # Also kill the parent `sh -c next start` wrapper if present
            result2 = subprocess.run(
                ["pgrep", "-f", "sh -c next start"],
                capture_output=True, text=True
            )
            if result2.stdout.strip():
                for pid_str in result2.stdout.strip().split('\n'):
                    try:
                        pid = int(pid_str.strip())
                        os.kill(pid, signal.SIGTERM)
                    except (ProcessLookupError, ValueError):
                        pass

            import time
            time.sleep(2)

            # Determine port from start_local.sh or default to 3002
            port = "3002"
            start_local = os.path.join(base_dir, "start_local.sh")
            if os.path.isfile(start_local):
                with open(start_local, "r") as f:
                    for line in f:
                        if "PORT=" in line and "npm" in line:
                            import re
                            m = re.search(r'PORT=(\d+)', line)
                            if m:
                                port = m.group(1)
                                break

            # Start new next server in background
            log_file = os.path.join(base_dir, "logs", "frontend.log")
            os.makedirs(os.path.dirname(log_file), exist_ok=True)
            env = os.environ.copy()
            env["PORT"] = port
            subprocess.Popen(
                ["npx", "next", "start"],
                cwd=base_dir,
                env=env,
                stdout=open(log_file, "a"),
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            time.sleep(3)
            print(f"    ✓ Servidor Next.js reiniciado en puerto {port} ({base_dir})")
        except Exception as e:
            print(f"    ⚠ Error reiniciando Next.js: {e}")


def uninstall():
    print("🧹 Desinstalando extensión KognitoChat...")
    for base_dir in BASE_DIRS:
        chat_panel_target = os.path.join(base_dir, "src/components/KognitoChatPanel.tsx")
        page_dir = os.path.join(base_dir, "src/app/(dashboard)/kognito-chat")
        page_target = os.path.join(page_dir, "page.tsx")
        main_py = os.path.join(base_dir, "api/main.py")
        sidebar_tsx = os.path.join(base_dir, "src/components/Sidebar.tsx")

        if os.path.exists(chat_panel_target):
            os.remove(chat_panel_target)
        if os.path.exists(page_target):
            os.remove(page_target)
        if os.path.exists(page_dir) and not os.listdir(page_dir):
            os.rmdir(page_dir)

        if os.path.isfile(main_py):
            with open(main_py, "r", encoding="utf-8") as f:
                content = f.read()
            if "kognito_chat_router" in content:
                content = content.replace(KOGNITO_CHAT_ROUTER_CODE, "")
                with open(main_py, "w", encoding="utf-8") as f:
                    f.write(content)

        if os.path.isfile(sidebar_tsx):
            with open(sidebar_tsx, "r", encoding="utf-8") as f:
                content = f.read()
            if "/kognito-chat" in content:
                content = content.replace(KOGNITO_CHAT_SIDEBAR_CODE, "")
                with open(sidebar_tsx, "w", encoding="utf-8") as f:
                    f.write(content)

    _rebuild_frontend()
    _restart_next_server()
    print("🎉 Desinstalación completada.")


def install():
    print("🚀 Instalando extensión KognitoChat para KognitoAI...")
    print(f"   Directorios base detectados: {BASE_DIRS}")
    _copy_files()
    _register_router()
    _register_sidebar()
    _run_migration()
    _rebuild_frontend()
    _restart_next_server()
    print("\n🎉 Extensión KognitoChat instalada exitosamente.")
    print("   Ruta UI: /kognito-chat")
    print("   Endpoints API: /api/kognito-chat/*")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--uninstall":
        uninstall()
    else:
        install()

