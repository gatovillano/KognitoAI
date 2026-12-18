# skills/analysis_and_insights_skill/scripts/get_analysis_detail_tool.py

"""
Herramienta para leer el contenido completo de un análisis guardado (AnalysisTask)
y devolverlo como `ToolOutputWithSources` citable (`analysis://<id>`).
"""

import json
import logging
import uuid
from typing import Any, List, Optional, Type

from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field
from sqlalchemy import desc, select

from core.citation_models import (
    ToolOutputWithSources,
    create_analysis_source,
    format_context_with_sources,
)
from core.database import AnalysisTask, SessionLocal

logger = logging.getLogger(__name__)


class GetAnalysisDetailInput(BaseModel):
    analysis_id: Optional[str] = Field(
        default=None,
        description="ID UUID exacto del análisis (obtenido con `list_analyses`).",
    )
    title: Optional[str] = Field(
        default=None,
        description="Título o nombre parcial del análisis si no se dispone del UUID exacto.",
    )


def _format_list_section(heading: str, items: Any) -> Optional[str]:
    if not items or not isinstance(items, list):
        return None
    lines = [f"### {heading}"]
    for item in items[:30]:
        if isinstance(item, dict):
            name = (
                item.get("theme")
                or item.get("tema")
                or item.get("title")
                or item.get("concept")
                or item.get("question")
                or item.get("gap")
                or item.get("name")
                or ""
            )
            desc_val = (
                item.get("description")
                or item.get("descripcion")
                or item.get("summary")
                or item.get("explanation")
                or item.get("detail")
                or item.get("rationale")
                or ""
            )
            if name and desc_val:
                lines.append(f"- **{name}**: {desc_val}")
            elif name:
                lines.append(f"- **{name}**")
            else:
                lines.append(f"- {json.dumps(item, ensure_ascii=False)[:400]}")
        else:
            text = str(item).strip()
            if text:
                lines.append(f"- {text}")
    return "\n".join(lines) if len(lines) > 1 else None


def _render_analysis_payload(analysis: AnalysisTask) -> str:
    payload = analysis.result_payload
    ts = analysis.updated_at or analysis.created_at
    date_str = ts.strftime("%Y-%m-%d %H:%M") if ts else "sin fecha"
    sections: List[str] = [
        f"# {analysis.file_name}",
        f"**ID:** `{analysis.id}` | **Tipo:** `{analysis.analysis_type}` | **Actualizado:** {date_str}",
    ]

    if not payload:
        sections.append("Este análisis no contiene `result_payload` almacenado.")
        return "\n\n".join(sections)

    if isinstance(payload, str):
        sections.append(payload)
        return "\n\n".join(sections)

    if not isinstance(payload, dict):
        sections.append(json.dumps(payload, ensure_ascii=False, indent=2)[:12000])
        return "\n\n".join(sections)

    # Informe largo (Deep Research / informes Markdown)
    for report_key in ("final_report", "report", "markdown_report", "full_report", "analysis_markdown", "content"):
        val = payload.get(report_key)
        if isinstance(val, str) and len(val.strip()) > 100:
            sections.append(f"## Informe Principal\n{val.strip()}")
            break

    # Resumen ejecutivo
    for sum_key in ("executive_summary", "resumen_ejecutivo", "summary", "resumen", "overview"):
        val = payload.get(sum_key)
        if isinstance(val, str) and val.strip():
            sections.append(f"## Resumen Ejecutivo\n{val.strip()}")
            break

    # Secciones estructuradas habituales
    structured_fields = [
        ("Temas Clave", ("key_themes", "temas_clave", "themes", "key_topics")),
        ("Conceptos Centrales", ("key_concepts", "central_concepts", "conceptos_clave")),
        ("Insights y Hallazgos", ("insights", "key_insights", "findings", "hallazgos")),
        ("Brechas Detectadas", ("knowledge_gaps", "gaps", "brechas")),
        ("Preguntas de Investigación", ("research_questions", "key_questions", "preguntas")),
        ("Recomendaciones", ("recommendations", "recomendaciones", "action_items")),
    ]
    for heading, keys in structured_fields:
        for k in keys:
            if k in payload and payload[k]:
                block = _format_list_section(heading, payload[k])
                if block:
                    sections.append(block)
                break

    # Fallback si el payload tenía estructura personalizada no cubierta arriba
    if len(sections) <= 2:
        sections.append(
            "## Contenido del Análisis\n"
            + json.dumps(payload, ensure_ascii=False, indent=2)[:12000]
        )

    return "\n\n".join(sections)


class GetAnalysisDetailTool(BaseTool):
    name: str = "get_analysis_detail"
    description: str = (
        "Obtiene el contenido completo de un análisis guardado (`AnalysisTask`) por su `analysis_id` "
        "(o título parcial) y lo devuelve como fuente citable (`analysis://<id>`). "
        "Úsala después de `list_analyses` para leer resúmenes ejecutivos, hallazgos, brechas, "
        "informes de Deep Research o insights y citarlos con `[1]`, `[2]`, etc."
    )
    args_schema: Type[BaseModel] = GetAnalysisDetailInput
    account_id: str = Field(..., description="ID de cuenta del usuario, inyectado automáticamente.")

    async def _arun(
        self,
        analysis_id: Optional[str] = None,
        title: Optional[str] = None,
        **kwargs: Any,
    ) -> ToolOutputWithSources:
        if not analysis_id and not title:
            return ToolOutputWithSources(
                context_for_llm="Error: Debes indicar `analysis_id` o `title` para consultar un análisis.",
                sources=[],
            )
        try:
            acc_uuid = uuid.UUID(str(self.account_id))
            analysis: Optional[AnalysisTask] = None

            async with SessionLocal() as db:
                if analysis_id and str(analysis_id).strip():
                    try:
                        target_uuid = uuid.UUID(str(analysis_id).strip())
                        stmt = select(AnalysisTask).where(
                            AnalysisTask.id == target_uuid,
                            AnalysisTask.account_id == acc_uuid,
                        )
                        res = await db.execute(stmt)
                        analysis = res.scalar_one_or_none()
                    except ValueError:
                        # Si pasaron un texto en analysis_id, intentar buscar por título
                        title = title or str(analysis_id).strip()

                if analysis is None and title and title.strip():
                    stmt = (
                        select(AnalysisTask)
                        .where(
                            AnalysisTask.account_id == acc_uuid,
                            AnalysisTask.status == "completed",
                            AnalysisTask.file_name.ilike(f"%{title.strip()}%"),
                        )
                        .order_by(desc(AnalysisTask.updated_at), desc(AnalysisTask.created_at))
                        .limit(1)
                    )
                    res = await db.execute(stmt)
                    analysis = res.scalar_one_or_none()

            if analysis is None:
                ref = analysis_id or title
                return ToolOutputWithSources(
                    context_for_llm=(
                        f"No se encontró ningún análisis para '{ref}'. "
                        "Usa `list_analyses` para ver los análisis disponibles y sus IDs exactos."
                    ),
                    sources=[],
                )

            rendered = _render_analysis_payload(analysis)
            src = create_analysis_source(
                source_id=1,
                title=analysis.file_name,
                analysis_id=str(analysis.id),
                snippet=rendered[:2000],
                metadata={
                    "analysis_id": str(analysis.id),
                    "analysis_type": analysis.analysis_type,
                    "file_name": analysis.file_name,
                },
            )
            header_ctx = format_context_with_sources([src])
            full_context = (
                f"{header_ctx}\n"
                f"--- CONTENIDO COMPLETO DEL ANÁLISIS [1] ({analysis.file_name}) ---\n\n"
                f"{rendered}"
            )
            return ToolOutputWithSources(
                context_for_llm=full_context,
                sources=[src],
            )
        except Exception as exc:
            logger.error(f"Error en GetAnalysisDetailTool: {exc}", exc_info=True)
            return ToolOutputWithSources(
                context_for_llm=f"Error al consultar el análisis: {exc}",
                sources=[],
            )

    def _run(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("Esta herramienta solo soporta ejecución asíncrona.")
