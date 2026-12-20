# tools/web_scraper_tool.py

"""
Herramienta de LangChain para extraer el contenido textual de una página web.

Esta herramienta permite al agente de IA "leer" una página web proporcionada por el
usuario. Utiliza la librería `WebBaseLoader` de LangChain, que a su vez usa
`BeautifulSoup` para obtener el contenido principal de una URL, eliminando
elementos de navegación, anuncios, etc.

A diferencia de otras herramientas, esta no depende de un `account_id` ya que
la acción de leer una página web pública es independiente del usuario que la solicita.

Una consideración clave en la implementación es ejecutar la operación de red
(que es síncrona en `WebBaseLoader`) en un executor de hilos para no bloquear
el bucle de eventos principal (event loop) de nuestra aplicación asíncrona.

Devuelve un `ToolOutputWithSources` con fuentes estructuradas compatibles con el
modelo de citación de KognitoAI.
"""

import logging
import asyncio
from typing import Any, Type, List, Optional, Dict

from pydantic import BaseModel, Field
from langchain_core.tools import BaseTool
from langchain_core.documents import Document

# WebBaseLoader es una forma conveniente y robusta de cargar contenido web.
from langchain_community.document_loaders import WebBaseLoader

from core.citation_models import (
    Source,
    ToolOutputWithSources,
    create_web_source,
    format_context_with_sources,
)
from core.agents.deep_researcher_utils import generate_stable_id


# Configuración del logger para este módulo.
logger = logging.getLogger(__name__)


class WebScraperInput(BaseModel):
    """
    Define el esquema de entrada para la herramienta de scraping web.
    Valida que el LLM proporcione una URL válida.
    """
    url: str = Field(
        ...,
        description="La URL completa de la página web que se va a leer. Debe comenzar con http:// o https://."
    )


class WebScraperTool(BaseTool):
    """
    Una herramienta de LangChain que utiliza WebBaseLoader para obtener el
    contenido textual de una URL y devolverlo como fuentes estructuradas.
    """
    name: str = "web_scraper_tool"
    description: str = (
        "Una herramienta para obtener y leer el contenido de una URL de una página web específica. "
        "Úsala cuando el usuario proporcione una URL y quiera que la analices, resumas o respondas "
        "preguntas sobre su contenido. La entrada DEBE ser una URL válida. "
        "Devuelve el contenido junto con fuentes estructuradas para citación."
    )
    # Atributos de contexto estandarizados
    account_id: Optional[str] = Field(None, description="ID de la cuenta del usuario.")
    workspace_id: Optional[str] = Field(None, description="ID del espacio de trabajo actual.")
    telegram_id: Optional[str] = Field(None, description="ID de Telegram del usuario, si aplica.")
    thread_id: Optional[str] = Field(None, description="ID del hilo de conversación, si aplica.")
    args_schema: Type[BaseModel] = WebScraperInput
    return_direct: bool = False  # El agente debe procesar la respuesta.

    async def _arun(self, url: str, **kwargs: Any) -> Dict[str, Any]:
        """
        Ejecuta la lógica de la herramienta de forma asíncrona.

        Args:
            url: La URL de la página web a leer.
            **kwargs: Argumentos adicionales (no utilizados).

        Returns:
            Un diccionario serializado de ToolOutputWithSources con el contenido
            extraído y la fuente web estructurada para citación.
        """
        logger.info(f"Ejecutando WebScraperTool para la URL: '{url}'")
        # Normalizar URLs de ArXiv: web3.arxiv.org suele dar problemas de DNS.
        if "web3.arxiv.org" in url:
            new_url = url.replace("web3.arxiv.org", "arxiv.org")
            logger.info(f"Redirigiendo URL de ArXiv de '{url}' a '{new_url}' para mayor estabilidad.")
            url = new_url

        try:
            # Detect if the URL is a PDF
            is_pdf = url.lower().endswith('.pdf') or '/pdf/' in url.lower()

            if is_pdf:
                logger.info(f"Detectado PDF (posible). Preparando PyPDFLoader para: {url}")
            else:
                logger.info(f"Detectando HTML. Preparando WebBaseLoader para: {url}")

            loop = asyncio.get_event_loop()

            # Ejecuta la función bloqueante (incluyendo la instanciación del loader que puede hacer red síncrona en init)
            # en el pool de hilos por defecto con un timeout.
            def _load_sync():
                if is_pdf:
                    from langchain_community.document_loaders import PyPDFLoader
                    loader = PyPDFLoader(url)
                else:
                    headers = {
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
                    }
                    loader = WebBaseLoader(url, header_template=headers)
                return loader.load()

            try:
                docs: List[Document] = await asyncio.wait_for(
                    loop.run_in_executor(
                        None,
                        _load_sync
                    ),
                    timeout=25.0
                )
            except Exception as e:
                logger.warning(f"Primer intento de carga fallido para {url}: {e}. Intentando carga simple sin headers...")
                # Intento de respaldo sin headers
                def _load_fallback_sync():
                    loader_fallback = WebBaseLoader(url)
                    return loader_fallback.load()

                docs = await asyncio.wait_for(
                    loop.run_in_executor(None, _load_fallback_sync),
                    timeout=25.0
                )

            if not docs:
                logger.warning(f"WebBaseLoader no devolvió documentos para la URL: {url}")
                return ToolOutputWithSources(
                    context_for_llm="No se pudo cargar ningún contenido desde esa URL. Podría estar vacía o protegida.",
                    sources=[],
                ).model_dump()

            # Concatenar el contenido de todos los documentos cargados (usualmente es solo uno).
            content = "\n\n".join([doc.page_content for doc in docs if doc.page_content]).strip()

            if not content:
                logger.warning(f"Contenido vacío extraído de la URL: {url}")
                return ToolOutputWithSources(
                    context_for_llm="No se pudo extraer texto legible desde esa URL. Podría estar vacía o protegida.",
                    sources=[],
                ).model_dump()

            # Truncar el contenido si es excesivamente largo para no sobrecargar el contexto del LLM.
            # 15,000 caracteres es un límite razonable.
            max_chars = 15000
            truncated = len(content) > max_chars
            if truncated:
                content = content[:max_chars] + "\n\n... (contenido truncado para preservar el contexto)"

            # Extraer título desde metadata del documento si está disponible.
            title = ""
            for doc in docs:
                meta = getattr(doc, "metadata", None) or {}
                title = str(meta.get("title") or meta.get("Title") or "").strip()
                if title:
                    break
            if not title:
                title = url

            source = create_web_source(
                source_id=generate_stable_id(url, prefix="web"),
                title=title,
                url=url,
                snippet=content,
                metadata={
                    "source_origin": "web_scraper_tool",
                    "content_length": len(content),
                    "truncated": truncated,
                    "is_pdf": is_pdf,
                },
            )

            context_for_llm = format_context_with_sources([source])
            logger.info(f"✅ Contenido extraído exitosamente de '{url}'. Longitud: {len(content)} caracteres.")

            output = ToolOutputWithSources(
                context_for_llm=context_for_llm,
                sources=[source],
                summary=f"Contenido extraído desde {url}",
            )
            return output.model_dump()

        except asyncio.TimeoutError:
            logger.error(f"Timeout en WebScraperTool para la URL '{url}'")
            return ToolOutputWithSources(
                context_for_llm=f"Ocurrió un error de timeout al intentar leer el contenido de la URL: {url}. El sitio podría estar lento o bloqueando la conexión.",
                sources=[],
            ).model_dump()
        except Exception as e:
            error_str = str(e)
            if "NameResolutionError" in error_str or "Failed to resolve" in error_str:
                logger.error(f"Error de resolución DNS para la URL '{url}': {e}")
                return ToolOutputWithSources(
                    context_for_llm=f"No se pudo encontrar el servidor para la dirección: {url}. Por favor, verifica que la URL sea correcta.",
                    sources=[],
                ).model_dump()

            logger.error(f"Error en WebScraperTool para la URL '{url}': {e}", exc_info=True)
            return ToolOutputWithSources(
                context_for_llm=f"Ocurrió un error al intentar leer el contenido de la URL: {e}",
                sources=[],
            ).model_dump()

    def _run(self, *args: Any, **kwargs: Any) -> Any:
        """La ejecución síncrona no está soportada en nuestra arquitectura asíncrona."""
        raise NotImplementedError("web_scraper_tool no soporta ejecución síncrona.")
