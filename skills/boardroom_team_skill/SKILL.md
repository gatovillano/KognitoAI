---
name: boardroom-team
description: Crea empresas/equipos y agentes/roles en KogniBoard. Soporta crear una empresa (con plantilla opcional) y crear roles con los mismos parámetros del formulario web (nombre, cargo, departamento, system prompt, voz, avatar, herramientas, moderador). También lista empresas, roles y plantillas.
---

Usa esta habilidad cuando el usuario pida crear una empresa/equipo en KogniBoard,
o crear/agregar/contratar un nuevo agente, rol, asistente o miembro del equipo
dentro de una empresa.

Acciones disponibles en `manage_boardroom_agents`:
- `create_company` (alias: `create_team`): crea una empresa/equipo. Campos: `company_name` (o `name`), `mission`, `context_summary`, `workspace_id`, `preset_id`.
- `create_agent`: crea un rol en una empresa. Campos: `name`, `role_title`, `department`, `system_prompt`, `voice_id`, `voice_speed`, `avatar_color`, `avatar_emoji`, `allowed_tools`, `is_moderator`, `is_active`, `sort_order`, `company_id`.
- `list_companies`: lista empresas disponibles.
- `list_agents`: lista roles de una empresa.
- `list_presets`: lista plantillas de equipo (`startup_tech`, `creative_studio`, `research_lab`).

Reglas:
- Para `create_company`, `company_name` (o `name`) es obligatorio. `preset_id` es opcional y crea el equipo con agentes iniciales.
- Para `create_agent`, `name`, `role_title` y `system_prompt` son obligatorios.
- Si el agente se ejecuta dentro de KogniBoard, `company_id` y `workspace_id` pueden inyectarse automáticamente; no es necesario pedirlos.
- Si hay varias empresas y no se conoce el `company_id`, primero usa `list_companies` y luego indica al usuario cuál elegir.
- El equipo/rol queda disponible de inmediato en la interfaz.

Script ejecutable (CLI):
- `python skills/boardroom_team_skill/scripts/create_company.py --account-id <UUID> --name "Mi Empresa" [--preset-id startup_tech] [--mission "..."] [--workspace-id <UUID>]`
