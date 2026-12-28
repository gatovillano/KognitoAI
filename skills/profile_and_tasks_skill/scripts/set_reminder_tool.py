# tools/set_reminder_tool.py

"""
Herramienta de LangChain para establecer recordatorios rápidos y simples para un usuario.

Esta herramienta programa recordatorios puntuales usando fecha y hora exactas
(no lenguaje natural). Se diferencia de `schedule_event_tool` en que es para
alertas simples y no para eventos de agenda complejos.

Utiliza el `account_id` universal del usuario para que la funcionalidad sea
consistente a través de cualquier interfaz.
"""

import logging
from typing import Type, Any, Optional

from pydantic import BaseModel, Field
from langchain_core.tools import BaseTool

# Importa la función de lógica de negocio desde el gestor de recordatorios.
from core.reminders_manager import set_simple_reminder

# Configuración del logger para este módulo.
logger = logging.getLogger(__name__)


class SetReminderInput(BaseModel):
    """
    Define el esquema de entrada para la herramienta de recordatorios simples.
    Valida que todos los argumentos necesarios sean proporcionados por el LLM.
    """
    text: str = Field(
        ...,
        description="El texto o la acción específica que se debe recordar."
    )
    reminder_date: str = Field(
        ...,
        description="Fecha exacta del recordatorio en formato YYYY-MM-DD. Ejemplo: '2026-12-21'."
    )
    reminder_time: str = Field(
        ...,
        description="Hora exacta del recordatorio en formato 24h HH:MM (o HH:MM:SS). Ejemplo: '14:30'."
    )


class SetReminderTool(BaseTool):
    """
    Una herramienta de LangChain que se conecta a la función `set_simple_reminder`
    para programar un recordatorio rápido para el usuario.
    """
    name: str = "set_reminder_tool"
    description: str = (
        "Programa un recordatorio simple para el usuario usando fecha y hora exactas. "
        "Usa esta herramienta cuando el usuario pida que se le recuerde algo en un momento puntual. "
        "Debes proporcionar reminder_date (YYYY-MM-DD) y reminder_time (HH:MM, 24h) en la zona horaria del usuario. "
        "No uses esta herramienta para eventos complejos o citas de agenda; para eso usa `schedule_event_tool`."
    )
    args_schema: Type[BaseModel] = SetReminderInput
    return_direct: bool = False
    account_id: Optional[str] = Field(None, description="El ID de la cuenta del usuario.")
    workspace_id: Optional[str] = Field(None, description="El ID del espacio de trabajo actual.")
    telegram_id: Optional[str] = Field(None, description="El ID de Telegram del usuario.")
    thread_id: Optional[str] = Field(None, description="El ID del hilo de conversación.")

    async def _arun(self, text: str, reminder_date: str, reminder_time: str) -> str:
        """
        Ejecuta la lógica de la herramienta de forma asíncrona.

        Args:
            text: El contenido del recordatorio.
            reminder_date: Fecha exacta (YYYY-MM-DD).
            reminder_time: Hora exacta (HH:MM, 24h).

        Returns:
            Un mensaje de texto indicando el resultado de la operación.
        """
        logger.info(
            f"Ejecutando SetReminderTool para la cuenta '{self.account_id}' "
            f"con texto: '{text}' en {reminder_date} {reminder_time}"
        )
        try:
            success, message = await set_simple_reminder(
                account_id=self.account_id,
                telegram_id=int(self.telegram_id) if self.telegram_id else None,
                text=text,
                reminder_date=reminder_date,
                reminder_time=reminder_time,
                workspace_id=self.workspace_id,
                thread_id=self.thread_id
            )
            logger.info(f"Herramienta de recordatorio simple completada para la cuenta '{self.account_id}'. Mensaje: {message}")
            return message
        except Exception as e:
            logger.error(f"Error en SetReminderTool para la cuenta '{self.account_id}': {e}", exc_info=True)
            return f"Ocurrió un error inesperado al intentar programar tu recordatorio: {e}"

    def _run(self, *args: Any, **kwargs: Any) -> Any:
        """La ejecución síncrona no está soportada en nuestra arquitectura asíncrona."""
        raise NotImplementedError("set_reminder_tool no soporta ejecución síncrona.")