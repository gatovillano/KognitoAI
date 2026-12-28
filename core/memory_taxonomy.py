# knowledge_graph/memory_taxonomy.py

"""
Taxonomía controlada para la construcción del Grafo de Conocimiento a partir de
memorias del agente.

Centraliza:
  - Tipos de entidad con semántica clara (PERSON, PROJECT, TECHNOLOGY, etc.)
  - Tipos de relación específicos (USES, DEPENDS_ON, DECIDED, PREFERS, etc.)
  - Categorías de unidades de conocimiento (decisión, preferencia, evento, insight...)
  - Normalización de alias en español/inglés y fallbacks seguros.

Los prompts de extracción y el procesador de memoria deben usar estas funciones
para evitar que todo termine clasificado como CONCEPT/RELATED_TO.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Dict, Optional, Set

# ─────────────────────────────────────────────────────────────────────────────
# Entidades
# ─────────────────────────────────────────────────────────────────────────────

ENTITY_TYPE_DEFINITIONS: Dict[str, str] = {
    "PERSON": "Personas individuales, autores, contactos o miembros del equipo.",
    "ORGANIZATION": "Empresas, equipos, instituciones, comunidades o grupos.",
    "PROJECT": "Proyectos, iniciativas, programas o productos en desarrollo.",
    "PRODUCT": "Productos, aplicaciones, servicios o plataformas concretas.",
    "TECHNOLOGY": "Lenguajes, frameworks, bases de datos, protocolos o infraestructura.",
    "TOOL": "Herramientas, librerías, servicios o utilidades específicas.",
    "CONCEPT": "Ideas, dominios, teorías, temas o conceptos no clasificables en otro tipo.",
    "METHODOLOGY": "Metodologías, procesos, prácticas, estándares o marcos de trabajo.",
    "LOCATION": "Lugares físicos, ciudades, países o ubicaciones lógicas.",
    "EVENT": "Reuniones, hitos, incidentes, lanzamientos o sucesos con fecha/contexto.",
    "GOAL": "Objetivos, metas, intenciones o resultados esperados.",
    "TASK": "Tareas, pendientes, acciones concretas o entregables.",
    "DECISION": "Decisiones, acuerdos o resoluciones tomadas.",
    "PREFERENCE": "Preferencias, estilos, gustos o restricciones personales.",
    "SKILL": "Habilidades, competencias o conocimientos especializados.",
    "DOCUMENT": "Documentos, informes, fuentes, especificaciones o artefactos.",
    "METRIC": "Métricas, indicadores, KPIs o valores medibles.",
}

ENTITY_TYPE_ALIASES: Dict[str, str] = {
    "PERSONA": "PERSON",
    "PERSONAS": "PERSON",
    "CONTACT": "PERSON",
    "CONTACTO": "PERSON",
    "AUTHOR": "PERSON",
    "AUTOR": "PERSON",
    "USER": "PERSON",
    "USUARIO": "PERSON",
    "ORG": "ORGANIZATION",
    "ORGANIZACION": "ORGANIZATION",
    "ORGANIZACIÓN": "ORGANIZATION",
    "COMPANY": "ORGANIZATION",
    "EMPRESA": "ORGANIZATION",
    "TEAM": "ORGANIZATION",
    "EQUIPO": "ORGANIZATION",
    "INSTITUTION": "ORGANIZATION",
    "INSTITUCION": "ORGANIZATION",
    "INSTITUCIÓN": "ORGANIZATION",
    "PROYECTO": "PROJECT",
    "INITIATIVE": "PROJECT",
    "INICIATIVA": "PROJECT",
    "PROGRAMA": "PROJECT",
    "PRODUCTO": "PRODUCT",
    "APP": "PRODUCT",
    "APPLICATION": "PRODUCT",
    "APLICACION": "PRODUCT",
    "APLICACIÓN": "PRODUCT",
    "PLATFORM": "PRODUCT",
    "PLATAFORMA": "PRODUCT",
    "SERVICE": "PRODUCT",
    "SERVICIO": "PRODUCT",
    "TECH": "TECHNOLOGY",
    "TECNOLOGIA": "TECHNOLOGY",
    "TECNOLOGÍA": "TECHNOLOGY",
    "FRAMEWORK": "TECHNOLOGY",
    "DATABASE": "TECHNOLOGY",
    "DB": "TECHNOLOGY",
    "BASE_DE_DATOS": "TECHNOLOGY",
    "INFRASTRUCTURE": "TECHNOLOGY",
    "INFRAESTRUCTURA": "TECHNOLOGY",
    "LANGUAGE": "TECHNOLOGY",
    "LENGUAJE": "TECHNOLOGY",
    "HERRAMIENTA": "TOOL",
    "LIBRARY": "TOOL",
    "LIBRERIA": "TOOL",
    "LIBRERÍA": "TOOL",
    "UTILITY": "TOOL",
    "UTILIDAD": "TOOL",
    "CONCEPTO": "CONCEPT",
    "IDEA": "CONCEPT",
    "THEME": "CONCEPT",
    "TEMA": "CONCEPT",
    "TOPIC": "CONCEPT",
    "DOMAIN": "CONCEPT",
    "DOMINIO": "CONCEPT",
    "METODOLOGIA": "METHODOLOGY",
    "METODOLOGÍA": "METHODOLOGY",
    "PROCESS": "METHODOLOGY",
    "PROCESO": "METHODOLOGY",
    "PRACTICE": "METHODOLOGY",
    "PRACTICA": "METHODOLOGY",
    "PRÁCTICA": "METHODOLOGY",
    "STANDARD": "METHODOLOGY",
    "ESTANDAR": "METHODOLOGY",
    "ESTÁNDAR": "METHODOLOGY",
    "UBICACION": "LOCATION",
    "UBICACIÓN": "LOCATION",
    "LUGAR": "LOCATION",
    "PLACE": "LOCATION",
    "CITY": "LOCATION",
    "CIUDAD": "LOCATION",
    "COUNTRY": "LOCATION",
    "PAIS": "LOCATION",
    "PAÍS": "LOCATION",
    "EVENTO": "EVENT",
    "MEETING": "EVENT",
    "REUNION": "EVENT",
    "REUNIÓN": "EVENT",
    "MILESTONE": "EVENT",
    "HITO": "EVENT",
    "INCIDENT": "EVENT",
    "INCIDENTE": "EVENT",
    "OBJETIVO": "GOAL",
    "META": "GOAL",
    "OBJECTIVE": "GOAL",
    "TAREA": "TASK",
    "TODO": "TASK",
    "ACTION": "TASK",
    "ACCION": "TASK",
    "ACCIÓN": "TASK",
    "DECISION": "DECISION",
    "DECISIÓN": "DECISION",
    "AGREEMENT": "DECISION",
    "ACUERDO": "DECISION",
    "PREFERENCIA": "PREFERENCE",
    "GUSTO": "PREFERENCE",
    "STYLE": "PREFERENCE",
    "ESTILO": "PREFERENCE",
    "HABILIDAD": "SKILL",
    "COMPETENCIA": "SKILL",
    "COMPETENCE": "SKILL",
    "DOCUMENTO": "DOCUMENT",
    "DOC": "DOCUMENT",
    "REPORT": "DOCUMENT",
    "INFORME": "DOCUMENT",
    "SPEC": "DOCUMENT",
    "ESPECIFICACION": "DOCUMENT",
    "ESPECIFICACIÓN": "DOCUMENT",
    "KPI": "METRIC",
    "METRICA": "METRIC",
    "MÉTRICA": "METRIC",
    "INDICATOR": "METRIC",
    "INDICADOR": "METRIC",
}

VALID_ENTITY_TYPES: Set[str] = set(ENTITY_TYPE_DEFINITIONS.keys())

# ─────────────────────────────────────────────────────────────────────────────
# Relaciones
# ─────────────────────────────────────────────────────────────────────────────

RELATION_TYPE_DEFINITIONS: Dict[str, str] = {
    "USES": "Una entidad usa, utiliza o se apoya en otra (tecnología, herramienta, producto).",
    "DEPENDS_ON": "Una entidad depende de otra para funcionar o existir.",
    "IMPLEMENTS": "Una entidad implementa, desarrolla o materializa otra (ej. un proyecto implementa una metodología).",
    "BUILDS": "Una entidad construye, desarrolla o crea otra.",
    "PART_OF": "Una entidad es parte componente de otra.",
    "BELONGS_TO": "Una entidad pertenece a otra (organización, proyecto, categoría).",
    "LEADS": "Una persona o entidad lidera, dirige o coordina otra.",
    "WORKS_ON": "Una persona o entidad trabaja en un proyecto, tarea o tema.",
    "WORKS_AT": "Una persona trabaja en una organización o empresa.",
    "MEMBER_OF": "Una persona o entidad es miembro de un equipo, organización o comunidad.",
    "OWNS": "Una entidad posee, es dueña o responsable de otra.",
    "LOCATED_IN": "Una entidad está ubicada en un lugar o entorno.",
    "PREFERS": "Una persona o entidad prefiere, elige o valora otra cosa.",
    "DECIDED": "Una persona o entidad decidió, acordó o resolvió algo.",
    "TARGETS": "Una entidad tiene como objetivo, público o foco a otra.",
    "HAS_GOAL": "Una entidad tiene un objetivo o meta asociada.",
    "SOLVES": "Una entidad resuelve un problema, necesidad o incidencia.",
    "CAUSES": "Una entidad causa o provoca otra cosa.",
    "BLOCKS": "Una entidad bloquea, impide o limita otra cosa.",
    "SUPPORTS": "Una entidad apoya, respalda o confirma otra.",
    "CONTRADICTS": "Una entidad contradice o entra en tensión con otra.",
    "REFINES": "Una entidad refina, precisa o mejora otra.",
    "PROPOSES": "Una entidad propone o sugiere otra.",
    "UPDATES": "Una entidad actualiza, modifica o reemplaza parcialmente otra.",
    "REPLACES": "Una entidad reemplaza o sustituye a otra.",
    "PRECEDES": "Una entidad precede temporalmente a otra.",
    "FOLLOWS": "Una entidad sigue temporalmente a otra.",
    "INTEGRATES": "Una entidad integra o conecta otra.",
    "PROVIDES": "Una entidad provee o suministra otra.",
    "CONFIGURES": "Una entidad configura, ajusta o parametriza otra.",
    "MIGRATES_TO": "Una entidad migra o se traslada hacia otra.",
    "MEASURES": "Una entidad mide, evalúa o monitorea otra.",
    "HAS_CONSTRAINT": "Una entidad tiene una restricción, límite o condición asociada.",
    "MENTIONS": "Una entidad menciona o referencia a otra.",
    "RELATED_TO": "Relación semántica general cuando no aplica una más específica.",
}

RELATION_TYPE_ALIASES: Dict[str, str] = {
    "USE": "USES",
    "USES": "USES",
    "UTILIZA": "USES",
    "USA": "USES",
    "USAR": "USES",
    "USANDO": "USES",
    "EMPLEA": "USES",
    "DEPENDE_DE": "DEPENDS_ON",
    "DEPEND_ON": "DEPENDS_ON",
    "REQUIRES": "DEPENDS_ON",
    "REQUIERE": "DEPENDS_ON",
    "IMPLEMENTA": "IMPLEMENTS",
    "IMPLEMENT": "IMPLEMENTS",
    "DESARROLLA": "BUILDS",
    "CONSTRUYE": "BUILDS",
    "CREA": "BUILDS",
    "CREATED": "BUILDS",
    "BUILD": "BUILDS",
    "PARTE_DE": "PART_OF",
    "PART_OF": "PART_OF",
    "COMPONENT_OF": "PART_OF",
    "PERTENECE_A": "BELONGS_TO",
    "BELONGS": "BELONGS_TO",
    "LIDERA": "LEADS",
    "LEAD": "LEADS",
    "DIRIGE": "LEADS",
    "COORDINA": "LEADS",
    "TRABAJA_EN": "WORKS_ON",
    "WORK_ON": "WORKS_ON",
    "COLABORA_EN": "WORKS_ON",
    "TRABAJA_PARA": "WORKS_AT",
    "WORKS_FOR": "WORKS_AT",
    "EMPLEADO_EN": "WORKS_AT",
    "MIEMBRO_DE": "MEMBER_OF",
    "PARTICIPA_EN": "MEMBER_OF",
    "PERTENECE_AL_EQUIPO": "MEMBER_OF",
    "POSE_E": "OWNS",
    "DUENO_DE": "OWNS",
    "DUEÑO_DE": "OWNS",
    "RESPONSABLE_DE": "OWNS",
    "OWNER_OF": "OWNS",
    "UBICADO_EN": "LOCATED_IN",
    "UBICADA_EN": "LOCATED_IN",
    "LOCATED_AT": "LOCATED_IN",
    "EN": "LOCATED_IN",
    "PREFIERE": "PREFERS",
    "PREFER": "PREFERS",
    "PREFERENCE": "PREFERS",
    "DECIDIO": "DECIDED",
    "DECIDIÓ": "DECIDED",
    "DECIDE": "DECIDED",
    "ACORDO": "DECIDED",
    "ACORDÓ": "DECIDED",
    "RESOLVIO": "DECIDED",
    "RESOLVIÓ": "DECIDED",
    "OBJETIVO": "TARGETS",
    "APUNTA_A": "TARGETS",
    "TARGET": "TARGETS",
    "TIENE_OBJETIVO": "HAS_GOAL",
    "GOAL_OF": "HAS_GOAL",
    "RESUELVE": "SOLVES",
    "SOLUCIONA": "SOLVES",
    "CAUSA": "CAUSES",
    "PROVOCA": "CAUSES",
    "GENERA": "CAUSES",
    "BLOQUEA": "BLOCKS",
    "IMPIDE": "BLOCKS",
    "APOYA": "SUPPORTS",
    "RESPALDA": "SUPPORTS",
    "CONFIRMA": "SUPPORTS",
    "CONTRADICE": "CONTRADICTS",
    "REFINA": "REFINES",
    "MEJORA": "REFINES",
    "PRECISA": "REFINES",
    "PROPONE": "PROPOSES",
    "SUGIERE": "PROPOSES",
    "ACTUALIZA": "UPDATES",
    "MODIFICA": "UPDATES",
    "REEMPLAZA": "REPLACES",
    "SUSTITUYE": "REPLACES",
    "PRECEDE": "PRECEDES",
    "ANTES_DE": "PRECEDES",
    "SIGUE": "FOLLOWS",
    "DESPUES_DE": "FOLLOWS",
    "DESPUÉS_DE": "FOLLOWS",
    "INTEGRA": "INTEGRATES",
    "CONECTA": "INTEGRATES",
    "PROVEE": "PROVIDES",
    "SUMINISTRA": "PROVIDES",
    "CONFIGURA": "CONFIGURES",
    "AJUSTA": "CONFIGURES",
    "MIGRA_A": "MIGRATES_TO",
    "MIGRATES": "MIGRATES_TO",
    "MIDE": "MEASURES",
    "EVALUA": "MEASURES",
    "EVALÚA": "MEASURES",
    "MONITOREA": "MEASURES",
    "TIENE_RESTRICCION": "HAS_CONSTRAINT",
    "RESTRINGE": "HAS_CONSTRAINT",
    "CONSTRAINS": "HAS_CONSTRAINT",
    "MENCIONA": "MENTIONS",
    "REFERENCIA": "MENTIONS",
    "RELACIONADO_CON": "RELATED_TO",
    "RELACIONADA_CON": "RELATED_TO",
    "RELATED": "RELATED_TO",
    "RELATES_TO": "RELATED_TO",
    "CONNECTED_TO": "RELATED_TO",
    "ASOCIADO_CON": "RELATED_TO",
}

VALID_RELATION_TYPES: Set[str] = set(RELATION_TYPE_DEFINITIONS.keys())

# ─────────────────────────────────────────────────────────────────────────────
# Categorías de unidades de conocimiento
# ─────────────────────────────────────────────────────────────────────────────

MEMORY_CATEGORY_DEFINITIONS: Dict[str, str] = {
    "fact": "Hechos estables sobre el usuario, su entorno o su dominio.",
    "preference": "Preferencias, estilos de trabajo, gustos o restricciones.",
    "goal": "Objetivos, metas o resultados deseados.",
    "decision": "Decisiones, acuerdos o resoluciones tomadas.",
    "person": "Información sobre personas y sus roles/relaciones.",
    "project": "Información sobre proyectos, productos o iniciativas.",
    "technical": "Conocimiento técnico, arquitectura, stack o convenciones.",
    "context": "Contexto general, antecedentes o situación.",
    "event": "Eventos, reuniones, hitos o incidentes.",
    "relationship": "Relaciones entre personas, equipos u organizaciones.",
    "insight": "Aprendizajes, conclusiones o ideas de alto nivel.",
    "task": "Tareas, pendientes o acciones concretas.",
    "skill": "Habilidades o competencias.",
    "organization": "Información sobre organizaciones, equipos o comunidades.",
    "location": "Información geográfica o de ubicación.",
    "metric": "Métricas, indicadores o valores medibles.",
    "general": "Categoría general cuando no aplica una más específica.",
}

MEMORY_CATEGORY_ALIASES: Dict[str, str] = {
    "HECHO": "fact",
    "PREFERENCIA": "preference",
    "OBJETIVO": "goal",
    "META": "goal",
    "DECISION": "decision",
    "DECISIÓN": "decision",
    "ACUERDO": "decision",
    "PERSONA": "person",
    "PROYECTO": "project",
    "TECNICO": "technical",
    "TÉCNICO": "technical",
    "TECNICA": "technical",
    "TÉCNICA": "technical",
    "CONTEXTO": "context",
    "EVENTO": "event",
    "RELACION": "relationship",
    "RELACIÓN": "relationship",
    "INSIGHT": "insight",
    "APRENDIZAJE": "insight",
    "CONCLUSION": "insight",
    "CONCLUSIÓN": "insight",
    "TAREA": "task",
    "HABILIDAD": "skill",
    "ORGANIZACION": "organization",
    "ORGANIZACIÓN": "organization",
    "UBICACION": "location",
    "UBICACIÓN": "location",
    "METRICA": "metric",
    "MÉTRICA": "metric",
    "GENERAL": "general",
}

VALID_MEMORY_CATEGORIES: Set[str] = set(MEMORY_CATEGORY_DEFINITIONS.keys())


def _strip_accents(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value or "")
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def _normalize_token(value: Optional[str]) -> str:
    if not value:
        return ""
    folded = _strip_accents(str(value).strip().upper())
    folded = re.sub(r"[^A-Z0-9]+", "_", folded)
    return folded.strip("_")


def normalize_entity_type(raw_type: Optional[str], name: str = "", context: str = "") -> str:
    """
    Normaliza un tipo de entidad a la taxonomía controlada.

    Si el tipo es desconocido o viene vacío, aplica una inferencia ligera por
    nombre/contexto y, como último recurso, devuelve CONCEPT.
    """
    token = _normalize_token(raw_type)
    if token in VALID_ENTITY_TYPES:
        return token
    if token in ENTITY_TYPE_ALIASES:
        return ENTITY_TYPE_ALIASES[token]

    # Alias que pueden venir con sufijos (ej. "PERSONA_INDIVIDUAL")
    for alias, target in ENTITY_TYPE_ALIASES.items():
        if token.startswith(alias + "_") or token.endswith("_" + alias):
            return target

    inferred = _infer_entity_type_from_name(name, context)
    return inferred or "CONCEPT"


def _infer_entity_type_from_name(name: str, context: str = "") -> Optional[str]:
    """Heurística conservadora para endpoints sin tipo explícito."""
    probe = _strip_accents(f"{name} {context}".lower())
    if not probe.strip():
        return None

    tech_markers = (
        "fastapi", "neo4j", "postgres", "pgvector", "python", "javascript",
        "typescript", "react", "next.js", "docker", "kubernetes", "redis",
        "langchain", "langgraph", "litellm", "ollama", "openai", "anthropic",
        "telegram", "whatsapp", "sql", "api rest", "graphql", "nginx", "linux",
    )
    if any(marker in probe for marker in tech_markers):
        return "TECHNOLOGY"

    if any(
        marker in probe
        for marker in ("empresa", "organizacion", "organización", "equipo", "startup", "fundacion", "fundación", "universidad")
    ):
        return "ORGANIZATION"
    if any(marker in probe for marker in ("proyecto", "iniciativa", "plataforma", "producto", "aplicacion", "aplicación")):
        return "PROJECT"
    if any(marker in probe for marker in ("ciudad", "pais", "país", "region", "región", "santiago", "madrid", "bogota", "bogotá")):
        return "LOCATION"
    return None


def normalize_relation_type(raw_type: Optional[str]) -> str:
    """Normaliza un tipo de relación a la taxonomía controlada."""
    token = _normalize_token(raw_type)
    if not token:
        return "RELATED_TO"
    if token in VALID_RELATION_TYPES:
        return token
    if token in RELATION_TYPE_ALIASES:
        return RELATION_TYPE_ALIASES[token]
    for alias, target in RELATION_TYPE_ALIASES.items():
        if token.startswith(alias + "_") or token.endswith("_" + alias):
            return target
    return "RELATED_TO"


def normalize_memory_category(raw_category: Optional[str]) -> str:
    """Normaliza una categoría de unidad de conocimiento."""
    if not raw_category:
        return "general"
    token = _strip_accents(str(raw_category).strip().lower())
    token = re.sub(r"[^a-z0-9]+", "_", token).strip("_")
    if token in VALID_MEMORY_CATEGORIES:
        return token
    upper = _normalize_token(raw_category)
    if upper in MEMORY_CATEGORY_ALIASES:
        return MEMORY_CATEGORY_ALIASES[upper]
    return "general"


def format_entity_types_prompt() -> str:
    """Lista compacta de tipos de entidad válidos para incluir en prompts."""
    return "\n".join(
        f"- {name}: {description}"
        for name, description in ENTITY_TYPE_DEFINITIONS.items()
    )


def format_relation_types_prompt() -> str:
    """Lista compacta de tipos de relación válidos para incluir en prompts."""
    return "\n".join(
        f"- {name}: {description}"
        for name, description in RELATION_TYPE_DEFINITIONS.items()
    )


def format_memory_categories_prompt() -> str:
    """Lista compacta de categorías de memoria para incluir en prompts."""
    return "\n".join(
        f"- {name}: {description}"
        for name, description in MEMORY_CATEGORY_DEFINITIONS.items()
    )
