#!/usr/bin/env python3
"""Script ejecutable para crear una empresa/equipo en KogniBoard.

Uso:
  python skills/boardroom_team_skill/scripts/create_company.py \
    --account-id <UUID> --name "Mi Empresa" --mission "..." --preset-id startup_tech

También puede usarse como acción del tool MCP `manage_boardroom_agents`
con action="create_company".
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys


def _bootstrap_path() -> None:
    # Permite ejecutar el script directamente desde el repo.
    here = os.path.abspath(os.path.dirname(__file__))
    repo_root = os.path.abspath(os.path.join(here, "..", "..", ".."))
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)


def main() -> int:
    _bootstrap_path()

    from skills.boardroom_team_skill.scripts.boardroom_team_tool import BoardroomTeamTool

    parser = argparse.ArgumentParser(description="Crear una empresa/equipo en KogniBoard.")
    parser.add_argument("--account-id", required=True, help="UUID de la cuenta propietaria.")
    parser.add_argument("--name", default=None, help="Nombre de la empresa/equipo.")
    parser.add_argument("--mission", default="", help="Misión u objetivo del equipo.")
    parser.add_argument("--context-summary", default="", help="Contexto operativo compartido.")
    parser.add_argument("--workspace-id", default=None, help="Workspace de KognitoAI a vincular (opcional).")
    parser.add_argument("--preset-id", default=None, help="Plantilla (startup_tech, creative_studio, research_lab).")
    parser.add_argument("--list-presets", action="store_true", help="Listar plantillas disponibles y salir.")
    args = parser.parse_args()

    tool = BoardroomTeamTool(account_id=args.account_id, workspace_id=args.workspace_id)

    if args.list_presets:
        result = asyncio.run(tool._arun(action="list_presets"))
    else:
        if not args.name:
            parser.error("--name es obligatorio para crear una empresa/equipo.")
        result = asyncio.run(
            tool._arun(
                action="create_company",
                company_name=args.name,
                mission=args.mission,
                context_summary=args.context_summary,
                workspace_id=args.workspace_id,
                preset_id=args.preset_id,
            )
        )

    print(result)
    return 0 if str(result).startswith("✅") or str(result).startswith("📦") else 1


if __name__ == "__main__":
    raise SystemExit(main())
