---
name: email-skill
description: >
  Usa esta skill para gestionar múltiples cuentas de correo electrónico nativas del usuario
  (Gmail OAuth2 e IMAP/SMTP): listar carpetas, consultar o buscar correos en una cuenta
  o en la bandeja unificada, leer el contenido completo de un correo específico y enviar
  o responder correos desde la cuenta indicada.
---

# Skill Nativa de Correo Electrónico Multi-Cuenta (KogniMail)

Esta skill conecta a KAI directamente con todas las cuentas de correo configuradas por el usuario en **Correo → Configuración** (aisladas por usuario mediante `account_id`).

## Herramientas disponibles

1. **`list_email_folders`**: Lista las carpetas disponibles en una cuenta (puedes indicar `account_filter` por etiqueta o `config_id`).
2. **`list_emails`**: Lista los correos más recientes en `account_filter="all"` (bandeja unificada) o en una cuenta específica (por `config_id` o etiqueta parcial como `"gmail"` o `"trabajo"`). Soporta `unread_only=True` y `search_query`. Devuelve `uid`, `config_id`, cuenta, remitente, destinatario, asunto y fecha.
3. **`read_email`**: Obtiene el contenido completo y la lista de adjuntos de un correo específico a partir de su `message_uid`, `config_id` (obtenidos con `list_emails`) y `folder`.
4. **`send_email`**: Envía un correo electrónico o una respuesta indicando opcionalmente `from_account` (etiqueta o `config_id`; por defecto la cuenta principal).

## Reglas obligatorias para KAI

- **Multi-cuenta**: al leer o responder un correo obtenido con `list_emails`, pasa siempre su `config_id` a `read_email` o `from_account` a `send_email` para operar sobre la cuenta correcta.
- **Antes de enviar un correo**: redacta el mensaje con claridad y verifica cuenta origen, destinatario (`to_email`) y asunto (`subject`).
- **Autorización de envío autónomo por cuenta**: `send_email` verifica automáticamente si el usuario activó `allow_agent_autonomous_send` en esa cuenta específica. Si el envío es bloqueado, explica claramente que puede activarlo una sola vez en **Correo → Configuración → Autonomía del Agente KAI** para esa cuenta y entrégale el borrador listo (**Cuenta origen**, **Para**, **Asunto** y **Cuerpo**).
- **Privacidad**: nunca solicites ni muestres contraseñas o tokens OAuth en la conversación.
