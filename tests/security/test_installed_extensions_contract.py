"""Contrato: installed_extensions sale solo de DB, nunca del filesystem.

Regresión beta: GET /api/users/me/settings agregaba kognito_chat/fediverso/
jitsi_meet/gallery_selection_panel si existía la carpeta extensions/<id>,
aunque accounts.installed_extensions estuviera vacío en betadb.
"""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
USERS = (ROOT / "api" / "users.py").read_text(encoding="utf-8")
MAIN = (ROOT / "api" / "main.py").read_text(encoding="utf-8")
EXT = (ROOT / "api" / "extensions.py").read_text(encoding="utf-8")
CHAT_PAGE = (ROOT / "src" / "app" / "(dashboard)" / "kognito-chat" / "page.tsx").read_text(encoding="utf-8")


def test_settings_no_infiere_instaladas_desde_filesystem():
    assert "os.path.exists(ext_path)" not in USERS
    assert 'for ext_name in ["kognito_chat"' not in USERS
    assert "installed_exts = list(account.installed_extensions or [])" in USERS


def test_settings_beta_sin_extensions_runtime_devuelve_vacio():
    assert 'is_mvp_module_disabled("extensions_runtime")' in USERS
    assert "installed_exts = []" in USERS


def test_available_beta_sin_extensions_runtime_devuelve_vacio():
    assert 'is_mvp_module_disabled("extensions_runtime")' in EXT
    assert 'return {"extensions": []}' in EXT


def test_main_no_monta_routers_extension_en_beta():
    # gallery + jitsi + registro declarativo (iter_extension_routers) deben estar protegidos
    assert MAIN.count('is_mvp_module_disabled("extensions_runtime")') >= 3
    assert "iter_extension_routers" in MAIN


def test_kognito_chat_page_tiene_guard():
    assert "installed_extensions" in CHAT_PAGE
    assert "KognitoChat no está activo" in CHAT_PAGE
