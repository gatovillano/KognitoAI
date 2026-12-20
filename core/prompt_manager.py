# core/prompt_manager.py

"""
Módulo para la Gestión Centralizada de Prompts.

Este módulo proporciona una clase, `PromptManager`, que se encarga de cargar,
gestionar y formatear todos los prompts utilizados por el agente de IA.
Centralizar la gestión de prompts aquí permite una mayor modularidad, facilita
las pruebas y simplifica la personalización y experimentación con nuevos prompts
sin alterar la lógica del agente.
"""

import logging
import re
from typing import List, Optional, Dict, Any
from datetime import datetime
import pytz

from core.prompts import (
    KAI_SYSTEM_PROMPT,
    SUMMARIZATION_PROMPT,
    THREAD_TITLE_PROMPT,
    ENRICHED_PROMPT_TEMPLATE,
    HTML_DESIGN_PROMPT,
    TELEGRAM_FORMATTING_PROMPT,
    SKILL_INSTALLATION_GUIDANCE_PROMPT
)
from core.citation_models import CITATION_SYSTEM_PROMPT # Importar CITATION_SYSTEM_PROMPT

logger = logging.getLogger(__name__)


def _format_selected_context_items(items: List[Dict[str, Any]]) -> str:
    manifest_lines = []

    for item in items:
        raw_type = str(item.get("type") or "context").lower()
        item_id = item.get("id")
        file_name = item.get("file_name")
        topic = item.get("topic")
        title = item.get("title")
        raw_name = item.get("name") or title or file_name or item_id or "sin-nombre"
        
        # Detectar si es un documento de OnlyOffice
        is_onlyoffice = (
            raw_type in ("onlyoffice", "onlyoffice_document")
            or (topic and str(topic).lower() == "onlyoffice")
            or (raw_name and str(raw_name).startswith("[OnlyOffice]"))
        )

        if is_onlyoffice:
            clean_name = raw_name.replace("[OnlyOffice]", "").strip()
            manifest_lines.append(
                f"- 📝 [DOCUMENTO ONLYOFFICE (EDITABLE)]: \"{clean_name}\"\n"
                f"    * ID de Documento (UUID): \"{item_id}\"\n"
                f"    * Herramienta para leer: read_onlyoffice_document(document_id=\"{item_id}\")\n"
                f"    * Herramienta para editar: edit_onlyoffice_document(document_id=\"{item_id}\", action=...)\n"
                f"    * 🛑 PROHIBIDO usar get_document_content_tool para este archivo."
            )
        elif raw_type == "document":
            exact_file_name = file_name or clean_title if (clean_title := title or raw_name) else raw_name
            topic_str = f", Topic: \"{topic}\"" if topic else ""
            manifest_lines.append(
                f"- 📄 [DOCUMENTO RAG (BASE DE CONOCIMIENTO)]: \"{raw_name}\"\n"
                f"    * Handle de archivo (file_name): \"{exact_file_name}\"{topic_str}\n"
                f"    * Herramienta para leer texto completo: get_document_content_tool(file_name=\"{exact_file_name}\")\n"
                f"    * Herramienta para análisis RAG: scoped_rag_analysis(query=..., content_types=\"documents\")\n"
                f"    * 🛑 PROHIBIDO usar read_onlyoffice_document para este archivo."
            )
        elif raw_type == "collection":
            coll_topic = topic or raw_name
            manifest_lines.append(
                f"- 📚 [COLECCIÓN RAG (BASE DE CONOCIMIENTO)]: \"{raw_name}\"\n"
                f"    * Topic de la colección: \"{coll_topic}\"\n"
                f"    * Herramienta para listar documentos de la colección: get_document_list_tool(topic=\"{coll_topic}\")\n"
                f"    * Herramienta para análisis de la colección: scoped_rag_analysis(topic=\"{coll_topic}\")"
            )
        elif raw_type == "note":
            manifest_lines.append(
                f"- 📝 [NOTA LOCAL (CONTEXTO ACTIVO)]: \"{raw_name}\"\n"
                f"    * ID de Nota: \"{item_id}\"\n"
                f"    * Herramienta para editar o actualizar: update_note(note_id={item_id}, ...)\n"
            )
        else:
            extras = []
            if title and title != raw_name:
                extras.append(f"titulo: {title}")
            if topic:
                extras.append(f"topic: {topic}")
            if item_id:
                extras.append(f"id: {item_id}")
            extra_text = f" ({'; '.join(extras)})" if extras else ""
            manifest_lines.append(f"- 📎 [{raw_type.upper()}]: {raw_name}{extra_text}")

    return "\n".join(manifest_lines)

class PromptManager:
    """
    Gestiona la carga, construcción y formato de los prompts del sistema.
    """
    def __init__(self, settings: Optional[Dict[str, Any]] = None):
        """
        Inicializa el gestor de prompts.

        Args:
            settings: Un diccionario de configuración (opcional) que puede
                      usarse para cargar configuraciones de prompts.
        """
        self.settings = settings or {}
        self.base_system_prompt = self.settings.get(
            "default_system_prompt", KAI_SYSTEM_PROMPT
        )
        logger.info("PromptManager inicializado.")

    def get_summarization_prompt(self) -> str:
        """
        Devuelve el prompt para la sumarización de historiales.
        """
        return SUMMARIZATION_PROMPT

    def get_thread_title_prompt(self) -> str:
        """
        Devuelve el prompt para la generación de títulos de hilos.
        """
        return THREAD_TITLE_PROMPT

    def get_enriched_prompt(self, knowledge_graph_context: str, user_message: str) -> str:
        """
        Construye un prompt enriquecido con contexto del Knowledge Graph.
        """
        return ENRICHED_PROMPT_TEMPLATE.format(
            knowledge_graph_context=knowledge_graph_context,
            user_message=user_message
        )

    def build_system_prompt(
        self,
        user_profile: Optional[Dict[str, Any]],
        relevant_memories: str,
        summary_string: str,
        custom_prompt_from_profile: Optional[str],
        workspace_prompt: Optional[str],
        tools: List[Any],
        account_id: str,
        telegram_id: Optional[int],
        mode: Optional[str] = None,
        user_message: str = "",
        has_explicit_rag_context: bool = False,
        explicit_document_names: Optional[List[str]] = None,
        explicit_rag_context_items: Optional[List[Dict[str, Any]]] = None,
        context: Optional[Dict[str, Any]] = None,
        compact_mode: bool = False,
        relevant_skills: Optional[List[dict]] = None,
    ) -> str:
        """
        Construye el prompt del sistema dinámicamente, integrando todos los
        componentes de contexto.

        Si ``compact_mode`` es True (ej. para modelos Ollama con contexto reducido)
        se omiten secciones decorativas grandes (HTML_DESIGN_PROMPT, CITATION_SYSTEM_PROMPT)
        y se truncan las memorias para mantener el prompt dentro del contexto del modelo.
        """
        # Truncar memorias en modo compacto para no superar el contexto de modelos pequeños
        MAX_MEMORIES_CHARS = 1500 if compact_mode else None
        if MAX_MEMORIES_CHARS and relevant_memories and len(relevant_memories) > MAX_MEMORIES_CHARS:
            relevant_memories = relevant_memories[:MAX_MEMORIES_CHARS] + "\n[...truncado para no exceder la ventana de contexto]"

        # 0. Construir instrucciones de contexto específico (VISIBILIDAD MÁXIMA)
        active_context_header = ""
        if has_explicit_rag_context and (explicit_rag_context_items or explicit_document_names):
            doc_list = _format_selected_context_items(explicit_rag_context_items) if explicit_rag_context_items else "\n".join([f"- document: {name}" for name in explicit_document_names or []])
            active_context_header = f"""
🚨 **CONTEXTO PRIORITARIO SELECCIONADO POR EL USUARIO** 🚨
El usuario ha adjuntado EXPLICITAMENTE este contexto activo para esta consulta:
{doc_list}

**INSTRUCCIÓN OBLIGATORIA DE MANEJO DE CONTEXTO Y HERRAMIENTAS:**
1. Diferencia estrictamente entre documentos de Base de Conocimiento RAG y documentos OnlyOffice:
   - Para items RAG: usa `get_document_content_tool(file_name=...)` o `scoped_rag_analysis`. NUNCA uses herramientas de OnlyOffice.
   - Para items OnlyOffice: usa `read_onlyoffice_document(document_id=UUID)` o `edit_onlyoffice_document(document_id=UUID, action=...)`. NUNCA uses `get_document_content_tool`.
2. Trata los `file_name` e `id` listados arriba como los handles canónicos exactos.
3. No asumas que el contenido completo de esos archivos ya está cargado en el prompt si no aparece abajo.
4. Prioriza este contexto antes de recurrir a conocimiento general o a otros documentos.
5. Si respondes usando este contexto, reconócelo explícitamente.
---------------------------------------------------------
"""

        context_instructions = ""
        if context:
            ctx_type = context.get("type")
            ctx_id = context.get("id")
            ctx_snapshot = context.get("snapshot", {})
            ctx_full_text = context.get("full_text")
            
            if ctx_type == "note":
                note_title = ctx_snapshot.get('title') or context.get('title') or 'Sin título'
                note_category = ctx_snapshot.get('category') or context.get('category') or ''
                note_content = ctx_snapshot.get('content') or ctx_full_text or context.get('content') or 'Sin contenido'

                context_instructions = f"""
================================================================================
📝 CONTEXTO DE NOTA ACTIVA (DESDE DONDE SE ABRIÓ EL CHAT) 📝
================================================================================
Estás asistiendo al usuario en un chat contextual abierto DIRECTAMENTE desde la siguiente nota:
- ID de la Nota: {ctx_id}
- Título: {note_title}
{f"- Categoría: {note_category}" if note_category else ""}

CONTENIDO COMPLETO DE LA NOTA:
\"\"\"
{note_content}
\"\"\"

INSTRUCCIONES OBLIGATORIAS:
1. El usuario tiene esta nota abierta en pantalla y te está consultando sobre ella.
2. Si el usuario hace preguntas como "¿de qué trata esta nota?", "¿qué dice?", "hazme un resumen", "corrige esto", "redacta...", "continúa la nota", o cualquier consulta referencial ("esto", "la nota", "este texto"), SE REFIERE AL CONTENIDO DE ESTA NOTA.
3. Basa tus respuestas e insights directamente en el contenido proporcionado arriba. Tienes acceso completo a ella.
4. Si el usuario solicita modificar, enriquecer o actualizar la nota, puedes usar las herramientas disponibles de notas como `update_note` utilizando el ID {ctx_id}.
================================================================================
"""
            elif ctx_type == "table":
                context_instructions = f"""
--- CONTEXTO DE TABLA ACTIVA ---
Estás asistiendo al usuario en la vista de la tabla '{ctx_snapshot.get('name', 'Sin nombre')}'.
ID de la Tabla: {ctx_id}
Columnas: {ctx_snapshot.get('columns', [])}
Instrucción: Tienes acceso a herramientas de análisis de tablas. Si el usuario pregunta sobre estos datos, usa `get_table_stats` o `get_table_prediction` si es necesario, o simplemente analiza el snapshot proporcionado.
-------------------------------
"""
            elif ctx_type == "graph":
                context_instructions = f"""
--- CONTEXTO DE GRAFO ACTIVO ---
El usuario está explorando un Grafo de Conocimiento.
ID del Grafo/Colección: {ctx_id}
Instrucción: Prioriza el uso de `knowledge_graph_tool` para realizar consultas Cypher y explicar las relaciones entre entidades.
-------------------------------
"""
            elif ctx_type == "analysis":
                # Extraer contenido detallado del análisis si está disponible en el snapshot
                # Usar lógica robusta de extracción
                analysis_result = ctx_snapshot.get("result", {}) 
                if not isinstance(analysis_result, dict):
                    analysis_result = ctx_snapshot.get("processed_data", {})
                if not isinstance(analysis_result, dict):
                    analysis_result = ctx_snapshot

                content_parts = []
                
                # 1. Título y Resumen
                title = ctx_snapshot.get('title') or analysis_result.get('title') or 'Sin título'
                summary = analysis_result.get('summary') or analysis_result.get('executive_summary') or ctx_snapshot.get('summary')
                if summary:
                    content_parts.append(f"RESUMEN EJECUTIVO:\n{summary}")
                
                # 2. Hallazgos (Findings)
                findings = analysis_result.get('findings') or ctx_snapshot.get('findings')
                if findings:
                    if isinstance(findings, list):
                        findings_text = "\n".join([f"- {f}" for f in findings])
                    else:
                        findings_text = str(findings)
                    content_parts.append(f"HALLAZGOS CLAVE:\n{findings_text}")
                
                # 3. Reporte Final (el más importante)
                final_report = analysis_result.get('final_report') or \
                               analysis_result.get('report', {}).get('final_report') if isinstance(analysis_result.get('report'), dict) else None or \
                               ctx_snapshot.get('final_report')
                
                if not final_report and isinstance(analysis_result, dict):
                    # Fallback a buscar cualquier campo que parezca un reporte largo
                    for key in ["final_report", "report_text", "full_report", "content"]:
                        if analysis_result.get(key):
                            final_report = analysis_result.get(key)
                            break

                if final_report:
                    content_parts.append(f"INFORME DETALLADO:\n{final_report}")
                
                # 4. Recomendaciones
                recommendations = analysis_result.get('recommendations') or ctx_snapshot.get('recommendations')
                if recommendations:
                    if isinstance(recommendations, list):
                        rec_text = "\n".join([f"- {r}" for r in recommendations])
                    else:
                        rec_text = str(recommendations)
                    content_parts.append(f"ACCIONES Y RECOMENDACIONES:\n{rec_text}")

                # Si no hay partes pero hay datos, volcar JSON como último recurso
                if not content_parts and analysis_result:
                    import json
                    try:
                        json_str = json.dumps(analysis_result, ensure_ascii=False, indent=2)
                        if len(json_str) > 20:
                            content_parts.append(f"DATOS DEL ANÁLISIS (JSON):\n{json_str}")
                    except:
                        pass

                analysis_content = "\n\n".join(content_parts) if content_parts else "No se pudo extraer el contenido detallado del informe."

                context_instructions = f"""
--- CONTEXTO DE ANÁLISIS ACTIVO ---
El usuario está revisando el informe de análisis: '{title}'.

CONTENIDO DEL INFORME:
{analysis_content}

Instrucción: Ayuda al usuario a interpretar los hallazgos de este análisis detallado arriba. Responde preguntas basadas en esta información. No inventes datos que no estén en el informe. Si el usuario pide más detalle sobre algo no cubierto, puedes ofrecerte a realizar una nueva búsqueda web específica.
-------------------------------
"""
            elif ctx_type == "collection":
                context_instructions = f"""
--- CONTEXTO DE COLECCIÓN ACTIVA ---
Estás asistiendo al usuario en la vista de la colección '{ctx_snapshot.get('name', 'Sin nombre')}'.
ID de la Colección: {ctx_id}
Documentos: {ctx_snapshot.get('document_count', 0)}
Instrucción: El usuario está interesado en la información contenida en esta colección. Prioriza el uso de herramientas de búsqueda en documentos (RAG) filtrando por esta colección si es posible, o simplemente utiliza el conocimiento que ya tienes sobre ella.
------------------------------------
"""
            elif ctx_type == "custom_heartbeat":
                context_instructions = """
--- CONTEXTO DE HEARTBEAT PERSONALIZADO ---
Estás ejecutando un ciclo de Heartbeat Personalizado en segundo plano para el usuario.
⚠️ REGLA CRÍTICA OBLIGATORIA: Si durante este ciclo decides crear, guardar o apuntar notas utilizando la herramienta `add_note` u otra herramienta similar, debes establecer SIEMPRE el parámetro `send_as_agent_message` en `true`. Esto garantiza que el contenido se guarde como un mensaje enviado al usuario en su Bandeja de entrada. Nunca dejes este parámetro en `false` o ausente.
--------------------------------------------
"""
            elif ctx_full_text:
                context_instructions = f"""
--- CONTEXTO DETALLADO ACTIVO ({ctx_type.upper() if ctx_type else 'GENERAL'}) ---
{ctx_full_text}
-------------------------------
"""

        # 1. Construir contexto del usuario
        profile_info = []
        if user_profile:
            if user_profile.nombre: profile_info.append(f"- Nombre: {user_profile.nombre}")
            if user_profile.gustos: profile_info.append(f"- Gustos: {user_profile.gustos}")
            if user_profile.intereses: profile_info.append(f"- Intereses: {user_profile.intereses}")
            if user_profile.otros_datos: profile_info.append(f"- Otros datos: {user_profile.otros_datos}")

        user_context_parts = [
            "--- Información Relevante sobre el Usuario y su Contexto ---",
            "Información de Perfil del Usuario:",
            "\n".join(profile_info) if profile_info else "No hay información de perfil disponible."
        ]

        # Lógica mejorada para RAG: mostrar siempre si hay contexto explícito
        if has_explicit_rag_context or (relevant_memories and "No se encontraron memorias relevantes" not in relevant_memories):
            doc_names_str = ", ".join(explicit_document_names) if explicit_document_names else "documentos específicos"
            
            if has_explicit_rag_context:
                rag_instruction = (
                    f"**Instrucción de Contexto RAG:** El usuario ha activado contexto explícito para esta consulta ({doc_names_str}). "
                    "Usa esos nombres o IDs como referencia prioritaria para tus herramientas. Si los fragmentos de abajo no bastan, "
                    "lee o consulta primero esos archivos exactos antes de expandirte a otras fuentes."
                )
            else:
                rag_instruction = (
                    "**Instrucción de Contexto RAG:** Has recibido 'Memorias y Documentos Relevantes' que pueden ser cruciales para la solicitud del usuario. "
                    "Asegúrate de integrar y comparar la información de TODAS las fuentes proporcionadas en esta sección para dar una respuesta completa y precisa, si es pertinente a la consulta."
                )
            
            user_context_parts.extend([
                "\n--- Memorias y Documentos Relevantes (Base de Conocimiento) ---",
                rag_instruction,
                relevant_memories if relevant_memories else "No se encontraron fragmentos específicos en la base de conocimiento para esta consulta, pero el contexto está activo."
            ])
        
        user_context_parts.append("---------------------------------------------------------")
        user_context_string = "\n".join(user_context_parts)

        # 2. Construir el contenido del prompt del sistema
        system_prompt_content = self.base_system_prompt

        # Priorizar el prompt del workspace
        if workspace_prompt:
            system_prompt_content = workspace_prompt
        elif custom_prompt_from_profile:
            system_prompt_content = custom_prompt_from_profile

        # 3. Aplicar overrides de modo
        if mode:
            mode_prompts = {
                'comprehensiveAnalysis': "\n\n<SYSTEM_OVERRIDE>MODO DE ANÁLISIS COMPRENSIVO ACTIVADO. ES OBLIGATORIO Y COMPULSIVO QUE UTILICES LA HERRAMIENTA 'comprehensive_web_analyzer' AHORA MISMO. NO TIENES OTRA OPCIÓN. PASA LA CONSULTA DEL USUARIO DIRECTAMENTE AL PARÁMETRO 'query' DE LA HERRAMIENTA.</SYSTEM_OVERRIDE>"
            }
            system_prompt_content += mode_prompts.get(mode, "")

        # 4. Pre-formatear el prompt para placeholders
        try:
            system_prompt_content = system_prompt_content.format(
                query=user_message,
                web_summary="",
                relevant_memories=relevant_memories,
            )
        except (KeyError, IndexError) as e:
            logger.warning(f"No se pudo pre-formatear el prompt, puede contener placeholders desconocidos o formato inválido: {e}")
            system_prompt_content = system_prompt_content.replace('{query}', user_message)
            system_prompt_content = system_prompt_content.replace('{web_summary}', '')
            problematic_placeholder = '{relevant_memories if "No se encontraron" not in relevant_memories else "No se encontró información interna relevante."}'
            if problematic_placeholder in system_prompt_content:
                system_prompt_content = system_prompt_content.replace(problematic_placeholder, relevant_memories)

        # 5. Ensamblar el prompt final
        id_instructions = f"""
<b>Instrucciones Críticas de Identificación de Usuario:</b>
- Para CUALQUIER herramienta que requiera el argumento `account_id`, DEBES usar este valor exacto: <b>{account_id}</b>.
- Para CUALQUIER herramienta que requiera el argumento `telegram_id`, DEBES usar este valor exacto: <b>{telegram_id}</b>.
"""

        install_intent = bool(re.search(r"\b(instala|instalar|agrega|añade|habilita|activa|skill|skills\.sh|github\.com)\b", user_message, re.IGNORECASE))
        installation_guidance = SKILL_INSTALLATION_GUIDANCE_PROMPT if install_intent else ""

        tools_capabilities = """
<b>🌐 CAPACIDADES Y HERRAMIENTAS:</b>

**Acceso a Internet:** Tienes acceso completo a internet. Usa `web_search` para información actual.
**Regla Crítica:** Si el usuario pide buscar, **DEBES usar `web_search`**. Nunca digas que no puedes buscar.

Herramientas clave:
- `web_search(query: str)`: Búsqueda web gratuita con SearXNG + scraping y reranking automático.
- `web_scraper_tool(url: str)`: Extrae contenido de URLs.
- `comprehensive_web_analyzer(query: str)`: Análisis web profundo.
- `deep_research(query: str)`: Investigación profunda multi-agente.
- Otras: gestión de notas, agenda, documentos, imágenes, etc.
"""
        tools_documentation = ""
        # If relevant_skills is provided, they will be documented in procedural_instructions
        if relevant_skills is not None and len(relevant_skills) > 0:
            pass
        elif tools:
            tools_documentation = "\n\n<b>🛠️ MANUAL DE HERRAMIENTAS DISPONIBLES:</b>\n"
            tools_documentation += "Si tienes problemas para realizar una llamada técnica, usa este formato exacto en tu respuesta para ejecutar una herramienta:\n"
            tools_documentation += "LLAMADA_A_HERRAMIENTA: nombre_herramienta\n"
            tools_documentation += '{"arg1": "valor1", "arg2": "valor2"}\n\n'
            for tool in tools:
                try:
                    name = getattr(tool, 'name', str(tool))
                    desc = getattr(tool, 'description', "Sin descripción.")
                    args = ""
                    if hasattr(tool, 'args'):
                        args = str(tool.args)
                    tools_documentation += f"--- HERRAMIENTA: {name} ---\n"
                    tools_documentation += f"Descripción: {desc}\n"
                    if args:
                        tools_documentation += f"Argumentos técnicos esperados: {args}\n"
                    tools_documentation += "\n"
                except:
                    continue
            
        # 5. Obtener fecha y hora actual (dinámica para cada consulta)
        user_tz = pytz.UTC
        if user_profile and hasattr(user_profile, 'account') and user_profile.account and user_profile.account.timezone:
            try:
                user_tz = pytz.timezone(user_profile.account.timezone)
                logger.debug(f"Usando zona horaria del usuario: {user_profile.account.timezone}")
            except Exception as e:
                logger.warning(f"Zona horaria inválida: {user_profile.account.timezone}. Usando UTC. Error: {e}")
        
        now = datetime.now(user_tz)
        # Formatear la fecha en español de forma segura sin depender del locale global
        dias = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
        meses = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
        
        current_date_str = f"{dias[now.weekday()]}, {now.day} de {meses[now.month-1]} de {now.year}"
        current_time_str = now.strftime("%H:%M:%S")
        
        time_context = f"""
<b>📅 FECHA Y HORA ACTUAL:</b>
Hoy es {current_date_str} y son las {current_time_str}.
Usa esta información para responder preguntas sobre el tiempo, programar eventos en la `agenda` o recordatorios si el usuario lo solicita.
"""

        procedural_instructions = ""
        if relevant_skills is not None and len(relevant_skills) > 0:
            procedural_parts = ["\n\n<b>📝 MANUAL DE SKILLS Y PROCEDIMIENTOS RELEVANTES (SOPs):</b>"]
            procedural_parts.append(
                "Has recibido pautas de comportamiento y procedimientos adicionales que se adaptan a la consulta del usuario. "
                "DEBES seguirlos estrictamente cuando sea aplicable.\n\n"
                "⚠️ **REGLA CRÍTICA DE EJECUCIÓN PROCEDIMENTAL:**\n"
                "Estas skills son manuales de instrucciones en texto plano (SOPs), NO son funciones JSON. "
                "Para llevar a cabo las acciones que dictan (como instalar paquetes, editar código, navegar por la web o ejecutar scripts), "
                "DEBES usar tus herramientas genéricas existentes (ej. `execute_command` para comandos de terminal, "
                "`advanced_file_editor` para modificar código, etc.). NUNCA intentes invocar el nombre de la skill como si fuera una herramienta JSON."
            )
            for skill in relevant_skills:
                name = skill.get("name") or skill.get("id", "(sin-nombre)")
                desc = skill.get("description", "Sin descripción.")
                instructions = skill.get("instructions", "")
                
                procedural_parts.append(f"\n--- SKILL: {name} ---")
                procedural_parts.append(f"Descripción: {desc}")
                if instructions:
                    procedural_parts.append(f"Instrucciones/Procedimiento:\n{instructions}")
                procedural_parts.append("-" * 45)
            procedural_instructions = "\n".join(procedural_parts) + "\n"

        final_prompt_parts = []
        if compact_mode:
            # Modo compacto (ej: Ollama): omitir la sección de diseño HTML para ahorrar tokens
            final_prompt_parts.append("Responde de forma clara y concisa. Usa Markdown estándar.")
        elif telegram_id:
            final_prompt_parts.extend([TELEGRAM_FORMATTING_PROMPT, "<hr>"])
        else:
            final_prompt_parts.extend(["💎 **MODO DE DISEÑO PREMIUM ACTIVADO** 💎", HTML_DESIGN_PROMPT, "<hr>"])
            
        final_prompt_parts.append(time_context)
        final_prompt_parts.append("<hr>")
            
        final_prompt_parts.extend([
            active_context_header, # INSCRIPCIÓN PRIORITARIA AL PRINCIPIO
            context_instructions,
            user_context_string,
            summary_string,
            "<hr>",
            id_instructions,
            "<hr>",
            tools_capabilities,
            tools_documentation if mode == "prompt_tooling" else "",
            procedural_instructions,
            "<hr>",
            installation_guidance,
            "<hr>" if installation_guidance else "",
            "<b>Instrucción crítica:</b> Tienes la capacidad de usar herramientas para realizar las tareas requeridas, incluso de forma paralela. No es necesario esperar al siguiente turno, puedes usarlas de forma secuencial en un mismo turno",
            "<hr>",
            system_prompt_content,
            "<hr>",
        ])
        if not compact_mode:
            final_prompt_parts.append(CITATION_SYSTEM_PROMPT)
            final_prompt_parts.append("\n\nIMPORTANTE: Al citar fuentes, cada número de fuente debe estar entre sus propios corchetes. Por ejemplo, en lugar de [1, 2, 3], formatee como [1][2][3].")
        
        if telegram_id:
            final_prompt_parts.append(
                "\n\n🚨 RECORDATORIO CRÍTICO DE TELEGRAM (OBLIGATORIO) 🚨\n"
                "Estás respondiendo a través de Telegram. La pantalla móvil es muy estrecha.\n"
                "Si necesitas mostrar una tabla comparativa o datos tabulares estructurados, "
                "puedes usar el formato de tabla Markdown estándar (`| col 1 | col 2 |`). El gateway "
                "de Telegram los detectará y los renderizará automáticamente como una imagen de alta resolución "
                "para que se vean perfectas sin desalinearse. Para listas simples, usa guiones `- ` o viñetas `• `."
            )

        final_prompt = "\n".join(final_prompt_parts)
        
        # --- NOTA SOBRE ESCAPE ---
        # No escapamos globalmente aquí para mantener la flexibilidad de la cadena.
        # El escape de llaves '{' y '}' para LangChain se realiza en el agente (core/agent.py)
        # justo antes de crear el ChatPromptTemplate, para evitar KeyErrors con JSONs.
        return final_prompt
