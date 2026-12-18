# skills/analysis_and_insights_skill/scripts/list_analyses_tool.py

"""
Herramienta para listar los análisis e insights guardados por el usuario (AnalysisTask).
Permite descubrir títulos, tipos, fechas e IDs UUID para luego inspeccionar un análisis
en particular con `get_analysis_detail`.
"""

import logging
import uuid
from typing import Any, Optional, Type

from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field
from sqlalchemy import desc, select

from core.database import AnalysisTask, SessionLocal

logger = logging.getLogger(__name__)


class ListAnalysesInput(BaseModel):
    query: Optional[str] = Field(
        default=None,
        description="Texto opcional para filtrar análisis por título o nombre de archivo (búsqueda parcial).",
    )
    analysis_type: Optional[str] = Field(
        default=None,
        description=(
            "Tipo opcional de análisis para filtrar (ej: 'document', 'collection', "
            "'semantic', 'deep_research', 'code', 'single_note', 'web_analysis')."
        ),
    )
    limit: int = Field(
        default=25,
        ge=1,
        le=100,
        description="Cantidad máxima de análisis a listar (por defecto 25, máximo 100).",
    )


def _extract_short_summary(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    for key in ("executive_summary", "resumen_ejecutivo", "summary", "resumen", "overview"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            clean = " ".join(val.strip().split())
            return clean[:180] + ("..." if len(clean) > 180 else "")
    return ""


class ListAnalysesTool(BaseTool):
    name: str = "list_analyses"
    description: str = (
        "Lista los títulos, IDs (UUID), tipos y fechas de los análisis e insights guardados "
        "en la cuenta del usuario (análisis de documentos, colecciones, semánticos, Deep Research, "
        "código y notas). Úsala primero para encontrar el `analysis_id` exacto antes de llamar "
        "a `get_analysis_detail` para leer y citar un análisis específico."
    )
    args_schema: Type[BaseModel] = ListAnalysesInput
    account_id: str = Field(..., description="ID de cuenta del usuario, inyectado automáticamente.")

    async def _arun(
        self,
        query: Optional[str] = None,
        analysis_type: Optional[str] = None,
        limit: int = 25,
        **kwargs: Any,
    ) -> str:
        try:
            acc_uuid = uuid.UUID(str(self.account_id))
            safe_limit = max(1, min(int(limit or 25), 100))

            async with SessionLocal() as db:
                stmt = select(AnalysisTask).where(
                    AnalysisTask.account_id == acc_uuid,
                    AnalysisTask.status == "completed",
                )
                if query and query.strip():
                    stmt = stmt.where(AnalysisTask.file_name.ilike(f"%{query.strip()}%"))
                if analysis_type and analysis_type.strip():
                    stmt = stmt.where(AnalysisTask.analysis_type.ilike(f"%{analysis_type.strip()}%"))

                stmt = stmt.order_by(desc(AnalysisTask.updated_at), desc(AnalysisTask.created_at)).limit(safe_limit)
                result = await db.execute(stmt)
                rows = result.scalars().all()

            if not rows:
                filters = []
                if query:
                    filters.append(f"título='{query}'")
                if analysis_type:
                    filters.append(f"tipo='{analysis_type}'")
                suffix = f" con filtros ({', '.join(filters)})" if filters else ""
                return f"No se encontraron análisis completados{suffix}."

            lines = [f"📊 Análisis guardados encontrados ({len(rows)}):"]
            for idx, item in enumerate(rows, start=1):
                ts = item.updated_at or item.created_at
                date_str = ts.strftime("%Y-%m-%d %H:%M") if ts else "sin fecha"
                summary = _extract_short_summary(item.result_payload)
                summary_part = f"\n   Resumen: {summary}" if summary else ""
                lines.append(
                    f"{idx}. **{item.file_name}**\n"
                    f"   - ID: `{item.id}` | Tipo: `{item.analysis_type}` | Fecha: {date_str}{summary_part}"
                )

            lines.append(
                "\nUsa `get_analysis_detail(analysis_id=\"<ID>\")` para leer el contenido completo "
                "y citar un análisis específico."
            )
            return "\n".join(lines)
        except Exception as exc:
            logger.error(f"Error en ListAnalysesTool: {exc}", exc_info=True)
            return f"Error al listar los análisis: {exc}"

    def _run(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("Esta herramienta solo soporta ejecución asíncrona.")
