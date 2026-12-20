---
name: analysis-and-insights
description: Use when listing saved analyses/insights, inspecting a specific analysis in detail (with citations `analysis://<id>`), analyzing code repositories, performing code reviews, or running table/document/conversation insight analysis.
---

# Analysis & Insights Skill

Herramientas disponibles para consultar, inspeccionar y citar análisis guardados (`AnalysisTask`) así como ejecutar análisis profundos:

1. **`list_analyses`**: Lista los títulos, IDs (UUID), tipos (`document`, `collection`, `semantic`, `deep_research`, `code`, `single_note`) y fechas de los análisis guardados por el usuario. Úsala primero para localizar el `analysis_id` exacto.
2. **`get_analysis_detail`**: Recupera el contenido completo de un análisis específico por `analysis_id` (o título parcial) y devuelve una fuente estructurada citable (`analysis://<id>`) para usar referencias `[1]`, `[2]`, etc.
3. Herramientas complementarias de análisis de documentos, código, conversaciones e insights.
