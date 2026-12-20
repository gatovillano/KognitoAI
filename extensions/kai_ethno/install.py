#!/usr/bin/env python3
"""
Installer script for KognitoAI KAI-Ethno Extension.
"""

import os
import sys
import shutil
import subprocess

EXT_DIR = os.path.dirname(os.path.abspath(__file__))


def _find_kognito_base() -> str:
    """Detect KognitoAI installation directory."""
    candidates = [
        os.path.abspath(os.path.join(EXT_DIR, "../../kognito-ai")),  # Relative inside repo
        os.path.abspath(os.path.join(EXT_DIR, "../kognito-ai")),
        os.path.expanduser("~/KognitoAI"),                        # Standard install path
        os.path.abspath(os.path.join(EXT_DIR, "../..")),           # Parent fallback
    ]
    for path in candidates:
        if os.path.isfile(os.path.join(path, "run_api.py")) or os.path.isdir(os.path.join(path, "core")):
            return path
    raise RuntimeError(
        "No se encontró la instalación de KognitoAI. "
        "Asegúrate de que KognitoAI esté instalado en ~/KognitoAI o en la carpeta kognito-ai."
    )


BASE_DIR = _find_kognito_base()
TARGET_SKILL_DIR = os.path.join(BASE_DIR, "skills", "kai_ethno_skill")
SRC_SKILL_DIR = os.path.join(EXT_DIR, "skill")


def _get_python_executable():
    """Find the appropriate python executable (preferring project venv)."""
    venv_candidates = [
        os.path.join(BASE_DIR, ".venv", "bin", "python"),
        os.path.join(BASE_DIR, "..", ".venv", "bin", "python"),
        os.path.join(BASE_DIR, "venv", "bin", "python"),
        os.path.join(BASE_DIR, "venv_host", "bin", "python"),
    ]
    for candidate in venv_candidates:
        candidate_path = os.path.abspath(candidate)
        if os.path.isfile(candidate_path) and os.access(candidate_path, os.X_OK):
            return candidate_path
    return sys.executable


def _install_requirements():
    req_file = os.path.join(SRC_SKILL_DIR, "requirements.txt")
    if os.path.exists(req_file):
        python_bin = _get_python_executable()
        print(f"  → Instalando dependencias usando {python_bin}...")
        cmd = [python_bin, "-m", "pip", "install", "-r", req_file]
        # Si no estamos en un venv, añadir --break-system-packages para entornos Linux modernos
        if "venv" not in python_bin:
            cmd.append("--break-system-packages")
        try:
            subprocess.run(cmd, check=True)
            print("  ✓ Dependencias de Python instaladas con éxito.")
        except subprocess.CalledProcessError as e:
            print(f"  ⚠ Advertencia: Error al instalar dependencias con pip: {e}")


def _copy_skill_files():
    print(f"  → Instalando skill en: {TARGET_SKILL_DIR}")
    
    if os.path.abspath(SRC_SKILL_DIR) == os.path.abspath(TARGET_SKILL_DIR):
        print("  ✓ La skill ya se encuentra en la ubicación de destino.")
        return

    # Si ya existe el directorio de destino, lo actualizamos
    if os.path.exists(TARGET_SKILL_DIR):
        shutil.rmtree(TARGET_SKILL_DIR)
        
    shutil.copytree(SRC_SKILL_DIR, TARGET_SKILL_DIR)
    print("  ✓ Archivos de la skill copiados correctamente.")


def _link_agent_skill():
    gemini_skills = os.path.expanduser("~/.gemini/config/skills/kai-ethno")
    workspace_skills = os.path.join(EXT_DIR, "..", ".agents", "skills", "kai-ethno")
    
    os.makedirs(os.path.dirname(gemini_skills), exist_ok=True)
    if os.path.islink(gemini_skills) or os.path.exists(gemini_skills):
        os.remove(gemini_skills) if os.path.islink(gemini_skills) else shutil.rmtree(gemini_skills)
    os.symlink(SRC_SKILL_DIR, gemini_skills)
    print("  ✓ Skill vinculada en ~/.gemini/config/skills/kai-ethno")

    os.makedirs(os.path.dirname(workspace_skills), exist_ok=True)
    if os.path.islink(workspace_skills) or os.path.exists(workspace_skills):
        os.remove(workspace_skills) if os.path.islink(workspace_skills) else shutil.rmtree(workspace_skills)
    os.symlink(SRC_SKILL_DIR, workspace_skills)
    print("  ✓ Skill vinculada en .agents/skills/kai-ethno")


def install():
    print("🚀 Instalando extensión KAI-Ethno (Investigación Antropológica) para KognitoAI...")
    print(f"   Directorio base detectado: {BASE_DIR}")
    
    _install_requirements()
    _copy_skill_files()
    _link_agent_skill()
    
    print("\n✅ ¡Extensión KAI-Ethno instalada exitosamente en KognitoAI y Antigravity Agent!")
    print("   El agente ahora dispone de las herramientas de investigación etnográfica.")


if __name__ == "__main__":
    install()
