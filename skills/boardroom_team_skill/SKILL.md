---
name: boardroom-team
description: Crea nuevos agentes/roles dentro de una empresa de KogniBoard usando exactamente los mismos parámetros del formulario de roles (nombre, cargo, departamento, system prompt, voz, avatar, herramientas, moderador). También lista empresas y roles existentes.
---

Usa esta habilidad cuando el usuario pida crear, agregar o contratar un nuevo
agente, rol, asistente o miembro del equipo dentro de una empresa de KogniBoard.
Los parámetros son los mismos que el usuario envía al crear un rol desde la
interfaz: `name`, `role_title`, `department`, `system_prompt`, `voice_id`,
`voice_speed`, `avatar_color`, `avatar_emoji`, `allowed_tools`, `is_moderator`,
`is_active` y `sort_order`.

Reglas:
- Para `create_agent`, `name`, `role_title` y `system_prompt` son obligatorios.
- Si el agente se ejecuta dentro de KogniBoard, `company_id` se inyecta
  automáticamente; no es necesario pedirlo.
- Si hay varias empresas y no se conoce el `company_id`, primero usa
  `list_companies` y luego indica al usuario cuál elegir.
- El nuevo rol queda disponible de inmediato en la empresa y en la interfaz.
