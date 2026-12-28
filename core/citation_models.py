# core/citation_models.py

"""
Modelos de datos para el sistema de citas y fuentes de KognitoAI.

Este módulo define las estructuras de datos necesarias para implementar
un sistema de citas similar al de OpenWebUI, donde las herramientas
pueden devolver tanto contexto para el LLM como fuentes estructuradas
para mostrar al usuario.
"""

import re
from typing import List, Optional, Dict, Any, Union
from pydantic import BaseModel, Field, field_validator, model_validator
from enum import Enum


class SourceType(str, Enum):
    """Tipos de fuentes disponibles en el sistema."""
    WEB = "web"
    DOCUMENT = "document"
    MEMORY = "memory"
    CODE = "code"
    DATABASE = "database"
    GRAPH = "graph"
    NOTE = "note"
    GITHUB = "github"
    ACADEMIC = "academic"


class Source(BaseModel):
    """
    Representa una fuente individual que puede ser citada en una respuesta.
    Attributes:
        id: Identificador único de la fuente (usado para citas [1], [2], etc.)
        is_cited: Indica si la fuente fue citada en la respuesta
        title: Título descriptivo de la fuente
        url: URL o identificador de la fuente (puede ser URL web, path de archivo, etc.)
        snippet: Fragmento de texto relevante de la fuente
        type: Tipo de fuente (web, document, memory, etc.)
        metadata: Metadatos adicionales específicos del tipo de fuente
    """
    id: Union[int, str] = Field(..., description="Identificador único para la cita")
    title: str = Field(..., description="Título descriptivo de la fuente")
    url: str = Field(..., description="URL o identificador de la fuente")
    snippet: str = Field(..., description="Fragmento relevante de la fuente")
    type: SourceType = Field(default=SourceType.DOCUMENT, description="Tipo de fuente")
    is_cited: bool = Field(default=False, description="Indica si la fuente fue citada en la respuesta")
    metadata: Optional[Dict[str, Any]] = Field(default=None, description="Metadatos adicionales")

    @field_validator("url", "title", "snippet", mode="before")
    @classmethod
    def _coerce_str_fields(cls, v: Any) -> str:
        if v is None:
            return ""
        return str(v)

    @field_validator("type", mode="before")
    @classmethod
    def _validate_or_infer_type(cls, v: Any, info: Any) -> SourceType:
        values = info.data if hasattr(info, "data") else {}
        url = str(values.get("url", "") or "").strip()
        metadata = values.get("metadata") or {}

        if isinstance(v, SourceType):
            resolved = v
        elif isinstance(v, str) and v.lower() in [e.value for e in SourceType]:
            resolved = SourceType(v.lower())
        else:
            resolved = None

        # Las fuentes verificadas por academic_citation_verifier siempre son académicas,
        # nunca documentos locales RAG, incluso si el tipo venía como "document".
        if metadata.get("academic_verified") or metadata.get("source_origin") == "academic":
            return SourceType.ACADEMIC
        if url.startswith("academic://"):
            return SourceType.ACADEMIC

        # Si se indicó explícitamente "web", verificar que la URL sea realmente HTTP/HTTPS
        # para evitar que UUIDs o archivos locales se clasifiquen como web
        if resolved == SourceType.WEB:
            if url and not (url.startswith("http://") or url.startswith("https://")):
                if url.startswith("note://") or metadata.get("note_id"):
                    return SourceType.NOTE
                if url.startswith("memory://") or metadata.get("memory_id"):
                    return SourceType.MEMORY
                if url.startswith("graph://") or url.startswith("analysis://") or metadata.get("node_id"):
                    return SourceType.GRAPH
                return SourceType.DOCUMENT
            return SourceType.WEB

        if resolved:
            return resolved

        # Inferir si no fue provisto
        if url.startswith("http://") or url.startswith("https://"):
            if "github.com" in url:
                return SourceType.GITHUB
            return SourceType.WEB
        if url.startswith("onlyoffice://") or metadata.get("onlyoffice_document_id"):
            return SourceType.DOCUMENT
        if url.startswith("local://") or metadata.get("source_origin") == "local_file":
            return _infer_local_file_source_type(url.replace("local://", "", 1))
        if url.startswith("note://") or metadata.get("note_id"):
            return SourceType.NOTE
        if url.startswith("memory://") or metadata.get("memory_id"):
            return SourceType.MEMORY
        if url.startswith("graph://") or url.startswith("analysis://") or metadata.get("node_id") or metadata.get("graph_id"):
            return SourceType.GRAPH
        return SourceType.DOCUMENT

    @model_validator(mode="after")
    def _promote_academic_source(self) -> "Source":
        metadata = self.metadata or {}
        if metadata.get("academic_verified") or metadata.get("source_origin") == "academic":
            self.type = SourceType.ACADEMIC
        elif str(self.url or "").startswith("academic://"):
            self.type = SourceType.ACADEMIC
        return self


class ToolOutputWithSources(BaseModel):
    """
    Estructura de salida estándar para herramientas que pueden proporcionar fuentes.
    Esta clase define el formato que deben devolver las herramientas cuando
    quieren proporcionar tanto contexto para el LLM como fuentes para citar.
    Attributes:
        context_for_llm: Texto formateado para incluir en el prompt del LLM
        sources: Lista de fuentes que pueden ser citadas
        summary: Resumen opcional de la información encontrada
        visual_schema: Esquema visual opcional (HTML/CSS)
        recommendations: Lista de recomendaciones generadas
    """
    context_for_llm: str = Field(..., description="Contexto formateado para el LLM con referencias [1], [2], etc.")
    sources: List[Source] = Field(default_factory=list, description="Lista de fuentes citables")
    summary: Optional[str] = Field(default=None, description="Resumen opcional de la información")
    visual_schema: Optional[str] = Field(default=None, description="Esquema visual opcional (HTML/CSS)")
    recommendations: List[str] = Field(default_factory=list, description="Lista de recomendaciones opcionales")



class CitationResponse(BaseModel):
    """
    Respuesta completa del agente que incluye tanto el texto generado como las fuentes.
    Esta es la estructura final que se envía al frontend, combinando la respuesta
    del LLM con las fuentes estructuradas para mostrar al usuario.
    Attributes:
        response_text: Texto de respuesta generado por el LLM (puede incluir citas [1], [2])
        sources: Lista de fuentes citadas en la respuesta
        has_citations: Indica si la respuesta contiene citas
        visual_schema: Esquema visual para renderizado especial
        recommendations: Lista de recomendaciones estratégicas
    """
    response_text: str = Field(..., description="Respuesta del LLM")
    sources: List[Source] = Field(default_factory=list, description="Fuentes citadas")
    has_citations: bool = Field(default=False, description="Indica si hay citas en la respuesta")
    visual_schema: Optional[str] = Field(default=None, description="Esquema visual opcional")
    recommendations: List[str] = Field(default_factory=list, description="Lista de recomendaciones")

    @property
    def source_count(self) -> int:
        """Retorna el número de fuentes disponibles."""
        return len(self.sources)


def format_context_with_sources(sources: List[Source]) -> str:
    """
    Formatea una lista de fuentes en un contexto legible para el LLM.
    Distingue explícitamente entre fuentes locales (documentos/notas/memoria)
    y fuentes de búsqueda (web/github).
    Args:
        sources: Lista de fuentes a formatear
    Returns:
        Texto formateado con las fuentes numeradas para incluir en el prompt
    """
    if not sources:
        return ""
    context_parts = []
    for source in sources:
        source_type_val = source.type.value if hasattr(source.type, "value") else str(source.type)
        if source_type_val in ("web", "github"):
            type_label = "Fuente Web / Externa"
        elif source_type_val == "academic":
            source_db = (source.metadata or {}).get("source_db")
            type_label = (
                f"Fuente Académica Verificada ({source_db})"
                if source_db
                else "Fuente Académica Verificada"
            )
        elif source_type_val == "note":
            type_label = "Nota Local"
        elif source_type_val == "memory":
            type_label = "Memoria del Usuario"
        elif source_type_val == "graph":
            if str(source.url or "").startswith("analysis://") or (source.metadata or {}).get("analysis_id"):
                type_label = "Análisis / Insight"
            else:
                type_label = "Grafo de Conocimiento"
        elif (
            str(source.url or "").startswith("local://")
            or (source.metadata or {}).get("source_origin") == "local_file"
        ):
            if (source.metadata or {}).get("access_mode") == "ssh":
                type_label = "Archivo Remoto (SSH)"
            else:
                type_label = "Archivo Local"
        elif (
            str(source.url or "").startswith("onlyoffice://")
            or (source.metadata or {}).get("source_origin") == "onlyoffice"
            or (source.metadata or {}).get("onlyoffice_document_id")
        ):
            type_label = "Documento OnlyOffice (Nube)"
        else:
            type_label = "Documento Local"

        # No incluir la URL en el snippet que se pasa al LLM para evitar que la repita
        context_parts.append(
            f"Contexto [{source.id}] ({type_label}) - {source.title}:\n{source.snippet}\n"
        )
    return "\n".join(context_parts)


def create_web_source(source_id: int, title: str, url: str, snippet: str,
                       metadata: Optional[Dict[str, Any]] = None) -> Source:
    """
    Función helper para crear una fuente web.
    Args:
        source_id: ID único de la fuente
        title: Título de la página web
        url: URL de la página
        snippet: Fragmento relevante del contenido
        metadata: Metadatos adicionales (ej: fecha, autor, etc.)
    Returns:
        Objeto Source configurado para fuente web
    """
    return Source(
        id=source_id,
        title=title,
        url=url,
        snippet=snippet,
        type=SourceType.WEB,
        metadata=metadata or {}
    )


def create_document_source(source_id: int, title: str, file_path: str, snippet: str,
                            metadata: Optional[Dict[str, Any]] = None) -> Source:
    """
    Función helper para crear una fuente de documento.
    Args:
        source_id: ID único de la fuente
        title: Nombre del documento
        file_path: Ruta o identificador del archivo
        snippet: Fragmento relevante del documento
        metadata: Metadatos adicionales (ej: página, sección, etc.)
    Returns:
        Objeto Source configurado para documento
    """
    return Source(
        id=source_id,
        title=title,
        url=file_path,
        snippet=snippet,
        type=SourceType.DOCUMENT,
        metadata=metadata or {}
    )


_LOCAL_CODE_EXTENSIONS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".env",
    ".sh", ".bash", ".zsh", ".fish", ".ps1",
    ".sql", ".css", ".scss", ".sass", ".less", ".html", ".htm", ".xml", ".svg",
    ".go", ".rs", ".java", ".kt", ".kts", ".scala",
    ".c", ".h", ".cpp", ".hpp", ".cc", ".cs",
    ".rb", ".php", ".swift", ".lua", ".r", ".pl", ".dart", ".vue", ".svelte",
    ".dockerfile", ".makefile", ".gradle", ".tf", ".hcl",
}


def _infer_local_file_source_type(file_path: str) -> SourceType:
    """Infiere si un archivo local corresponde a código o documento según su extensión."""
    clean_path = str(file_path or "").strip().lower()
    base_name = clean_path.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    if base_name in ("dockerfile", "makefile", "jenkinsfile", "procfile"):
        return SourceType.CODE
    dot_idx = base_name.rfind(".")
    if dot_idx != -1 and base_name[dot_idx:] in _LOCAL_CODE_EXTENSIONS:
        return SourceType.CODE
    return SourceType.DOCUMENT


def create_local_file_source(
    source_id: int,
    title: str,
    file_path: str,
    snippet: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> Source:
    """
    Función helper para crear una fuente de archivo local (o remoto vía SSH)
    leído mediante `local_file_navigator`.
    """
    clean_path = str(file_path or "").strip()
    clean_title = str(title or clean_path.rsplit("/", 1)[-1] or "Archivo Local").strip()
    merged_metadata = dict(metadata or {})
    merged_metadata.setdefault("source_origin", "local_file")
    merged_metadata.setdefault("file_path", clean_path)
    merged_metadata.setdefault("file_name", clean_title)
    merged_metadata.setdefault("access_mode", "local")
    return Source(
        id=source_id,
        title=clean_title,
        url=f"local://{clean_path}",
        snippet=snippet,
        type=_infer_local_file_source_type(clean_path),
        metadata=merged_metadata,
    )


def create_onlyoffice_source(
    source_id: int,
    title: str,
    document_id: str,
    snippet: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> Source:
    """
    Función helper para crear una fuente de documento OnlyOffice en la nube de KognitoAI.
    """
    clean_title = str(title or "Documento OnlyOffice").strip()
    if clean_title.startswith("[OnlyOffice]"):
        clean_title = clean_title.replace("[OnlyOffice]", "", 1).strip() or "Documento OnlyOffice"
    doc_id = str(document_id).strip()
    merged_metadata = dict(metadata or {})
    merged_metadata.setdefault("onlyoffice_document_id", doc_id)
    merged_metadata.setdefault("source_origin", "onlyoffice")
    merged_metadata.setdefault("file_name", clean_title)
    return Source(
        id=source_id,
        title=clean_title,
        url=f"onlyoffice://{doc_id}",
        snippet=snippet,
        type=SourceType.DOCUMENT,
        metadata=merged_metadata,
    )


def create_memory_source(source_id: int, title: str, memory_id: str, snippet: str,
                          metadata: Optional[Dict[str, Any]] = None) -> Source:
    """
    Función helper para crear una fuente de memoria/conocimiento.
    Args:
        source_id: ID único de la fuente
        title: Título descriptivo de la memoria
        memory_id: Identificador de la memoria en la base de datos
        snippet: Fragmento relevante de la memoria
        metadata: Metadatos adicionales (ej: fecha, workspace, etc.)
    Returns:
        Objeto Source configurado para memoria
    """
    return Source(
        id=source_id,
        title=title,
        url=f"memory://{memory_id}",
        snippet=snippet,
        type=SourceType.MEMORY,
        metadata=metadata or {}
    )


def create_note_source(source_id: int, title: str, note_id: str, snippet: str,
                       metadata: Optional[Dict[str, Any]] = None) -> Source:
    """
    Función helper para crear una fuente de nota.
    Args:
        source_id: ID único de la fuente
        title: Título de la nota
        note_id: Identificador de la nota en la base de datos
        snippet: Fragmento relevante de la nota
        metadata: Metadatos adicionales (ej: categoría, etc.)
    Returns:
        Objeto Source configurado para nota
    """
    return Source(
        id=source_id,
        title=title,
        url=f"note://{note_id}",
        snippet=snippet,
        type=SourceType.NOTE,
        metadata=metadata or {}
    )


def create_analysis_source(
    source_id: int,
    title: str,
    analysis_id: str,
    snippet: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> Source:
    """
    Función helper para crear una fuente de análisis / insight guardado en AnalysisTask.
    """
    aid = str(analysis_id).strip()
    merged_metadata = dict(metadata or {})
    merged_metadata.setdefault("analysis_id", aid)
    merged_metadata.setdefault("source_origin", "analysis")
    return Source(
        id=source_id,
        title=str(title or f"Análisis {aid[:8]}").strip(),
        url=f"analysis://{aid}",
        snippet=snippet,
        type=SourceType.GRAPH,
        metadata=merged_metadata,
    )


def create_github_source(source_id: int, title: str, url: str, snippet: str,
                         metadata: Optional[Dict[str, Any]] = None) -> Source:
    """
    Función helper para crear una fuente de GitHub.
    Args:
        source_id: ID único de la fuente
        title: Nombre del archivo o repositorio
        url: URL directa al archivo o repositorio en GitHub
        snippet: Fragmento relevante del contenido del archivo
        metadata: Metadatos adicionales (ej: repo, rama, path, etc.)
    Returns:
        Objeto Source configurado para GitHub
    """
    return Source(
        id=source_id,
        title=title,
        url=url,
        snippet=snippet,
        type=SourceType.GITHUB,
        metadata=metadata or {}
    )


def create_academic_source(
    source_id: int,
    title: str,
    url: str,
    snippet: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> Source:
    """
    Función helper para crear una fuente académica verificada
    (Crossref, OpenAlex, PubMed).
    """
    merged_metadata = dict(metadata or {})
    merged_metadata.setdefault("academic_verified", True)
    merged_metadata.setdefault("source_origin", "academic")
    return Source(
        id=source_id,
        title=title,
        url=url,
        snippet=snippet,
        type=SourceType.ACADEMIC,
        metadata=merged_metadata,
    )


def remap_citation_labels_in_text(
    text: str,
    source_id_map: Dict[str, str],
    position_id_map: Optional[Dict[str, str]] = None,
) -> str:
    """
    Reescribe las etiquetas de cita [n] / [n, m] de un resultado de herramienta
    para que apunten a los IDs globales de la lista acumulada de fuentes.

    - source_id_map: mapea el ID local original de cada Source -> ID global.
    - position_id_map: mapea la posición 1-based de la fuente dentro del resultado
      -> ID global. Es necesario para herramientas cuyos Source.id son IDs estables
      de texto (p. ej. "academic_xxx") pero numeran su contexto como [1], [2]...
    """
    if not text:
        return text
    position_id_map = position_id_map or {}

    def _remap_match(match: "re.Match[str]") -> str:
        nums = [n.strip() for n in match.group(1).split(",")]
        mapped_nums = [
            source_id_map.get(n) or position_id_map.get(n) or n
            for n in nums
        ]
        return "[" + ", ".join(mapped_nums) + "]"

    return re.sub(r"\[(\d+(?:\s*,\s*\d+)*)\]", _remap_match, text)


# Constantes para el sistema de prompts
CITATION_SYSTEM_PROMPT = """
Cuando uses información de las fuentes proporcionadas, SIEMPRE cita la fuente usando el formato [número] al final de la oración o párrafo que use esa información.

Ejemplo:
- "La inteligencia artificial está transformando la industria [1]."
- "Según estudios recientes, el 85% de las empresas planean adoptar IA en los próximos dos años [2] [3]."

MUY IMPORTANTE: El formato de la cita debe ser EXCLUSIVAMENTE el número de la fuente entre corchetes. NUNCA incluyas palabras como "Fuente", "Ref", "Cita" o cualquier otro texto dentro de los corchetes.

INCORRECTO: [Fuente 1], [Ref. 2], [Cita 3]
CORRECTO: [1], [2], [3]

Reglas para las citas:
1. Usa SOLO los números de fuente proporcionados en el contexto, y sin ninguna palabra adicional dentro de los corchetes.
2. Coloca las citas al final de las oraciones que usen esa información
3. Si usas información de múltiples fuentes en una oración, incluye todas las citas por separado. Por ejemplo, en lugar de `[1, 2, 3]`, debes usar `[1] [2] [3]`.
4. NO inventes números de citas que no correspondan a las fuentes proporcionadas
5. Sé preciso: solo cita las fuentes que realmente usaste para esa información específica
6. INTEGRIDAD CIENTÍFICA Y BIBLIOGRÁFICA (TOLERANCIA CERO A ALUCINACIONES): Si redactas referencias bibliográficas o mencionas autores y estudios científicos:
   - Queda estrictamente PROHIBIDO inventar o suponer de memoria revistas científicas, títulos, números de volumen, páginas, iniciales o coautores.
   - Si necesitas verificar o citar fuentes académicas formales, invoca la herramienta `academic_citation_verifier` para obtener los metadatos oficiales y verificados de Crossref, OpenAlex o PubMed.
   - Si no dispones del registro oficial indexado o su DOI, declara explícitamente "[Referencia no verificada: Autor, Año, Tema]" o regístralo como cita secundaria. Jamás conjetures revistas ni iniciales.
"""

CONTEXT_TEMPLATE = """
Contexto de fuentes disponibles:
{context}

{citation_instructions}
"""