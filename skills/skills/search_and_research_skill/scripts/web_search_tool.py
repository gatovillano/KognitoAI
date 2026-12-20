# skills/search_and_research_skill/scripts/web_search_tool.py

"""
Herramienta unificada para realizar búsquedas web gratuitas utilizando SearXNG
autoalojado (JSON API) + WebScraperTool + chunking inteligente + reranking semántico.
"""

import asyncio
import logging
import os
from typing import Any, Dict, List, Optional, Type

import httpx
from langchain_core.callbacks import AsyncCallbackManagerForToolRun
from langchain_core.tools import BaseTool
from pydantic import BaseModel, Field

from core.citation_models import Source, ToolOutputWithSources
from skills.search_and_research_skill.scripts.web_scraper_tool import WebScraperTool

logger = logging.getLogger(__name__)


def _resolve_searxng_urls() -> List[str]:
    """Devuelve lista ordenada de URLs candidatas de SearXNG según entorno (Docker vs host)."""
    candidates: List[str] = []
    env_url = (os.environ.get("SEARXNG_URL") or "").strip().rstrip("/")
    if env_url:
        candidates.append(env_url)

    in_docker = os.path.exists("/.dockerenv") or os.environ.get("RUNNING_IN_DOCKER", "").lower() == "true"
    defaults = (
        ["http://kognito_searxng:8080", "http://searxng:8080", "http://host.docker.internal:8088"]
        if in_docker
        else ["http://127.0.0.1:8088", "http://localhost:8088"]
    )
    for url in defaults:
        if url not in candidates:
            candidates.append(url)
    return candidates


class WebSearchInput(BaseModel):
    """Input schema para la herramienta de búsqueda web."""

    query: str = Field(
        description=(
            "La consulta de búsqueda que se enviará al motor de búsqueda. "
            "Debe ser una cadena de texto clara y específica sobre lo que quieres buscar."
        )
    )


class WebSearchTool(BaseTool):
    """
    Herramienta para realizar búsquedas web gratuitas mediante SearXNG autoalojado,
    con extracción de contenido completo (WebScraperTool), fragmentación y reranking
    semántico automático para entregar solo los fragmentos más relevantes al LLM.
    """

    account_id: Optional[str] = None
    workspace_id: Optional[str] = None
    telegram_id: Optional[int] = None
    thread_id: Optional[str] = None

    name: str = "web_search"
    description: str = (
        "Busca información actualizada en la web usando el motor gratuito SearXNG. "
        "PARÁMETROS REQUERIDOS: 'query' (string) - La consulta de búsqueda. "
        'EJEMPLO DE USO: {"query": "últimas noticias sobre inteligencia artificial"} '
        "Esta herramienta busca en múltiples motores vía SearXNG, extrae el contenido limpio "
        "de los resultados más relevantes y aplica reranking semántico automáticamente. "
        "Úsala para responder preguntas que requieran conocimiento actualizado o información de internet."
    )
    args_schema: Type[BaseModel] = WebSearchInput
    return_direct: bool = False

    async def _query_searxng(self, query: str, max_results: int = 10) -> List[Dict[str, str]]:
        """Consulta el endpoint JSON de SearXNG probando las URLs candidatas."""
        last_error: Optional[Exception] = None
        urls = _resolve_searxng_urls()
        params = {
            "q": query,
            "format": "json",
            "categories": "general",
            "language": "auto",
            "safesearch": "0",
        }

        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            for base_url in urls:
                try:
                    resp = await client.get(
                        f"{base_url}/search",
                        params=params,
                        headers={"Accept": "application/json"},
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    raw_results = data.get("results") or []
                    deduped: List[Dict[str, str]] = []
                    seen_urls = set()
                    for item in raw_results:
                        link = (item.get("url") or "").strip()
                        if not link or link in seen_urls:
                            continue
                        seen_urls.add(link)
                        deduped.append(
                            {
                                "title": (item.get("title") or "Sin título").strip(),
                                "link": link,
                                "snippet": (item.get("content") or "").strip(),
                            }
                        )
                        if len(deduped) >= max_results:
                            break
                    logger.info(
                        f"🔎 SearXNG ({base_url}) devolvió {len(deduped)} resultados únicos para '{query}'"
                    )
                    return deduped
                except Exception as exc:
                    last_error = exc
                    logger.warning(f"SearXNG en {base_url} falló: {exc}")

        raise RuntimeError(
            f"No se pudo conectar con el servicio SearXNG ({', '.join(urls)}): {last_error}"
        )

    async def _arun(
        self,
        query: str,
        run_manager: Optional[AsyncCallbackManagerForToolRun] = None,
        **kwargs: Any,
    ) -> dict:
        if not self.account_id:
            output = ToolOutputWithSources(
                context_for_llm="Error: La herramienta de búsqueda web requiere un 'account_id' para funcionar.",
                sources=[],
            )
            return output.model_dump()

        requested_max = kwargs.get("max_results", 10)
        try:
            max_results = max(1, min(int(requested_max), 20))
        except (TypeError, ValueError):
            max_results = 10

        logger.info(f"🔎 Realizando búsqueda web en SearXNG: '{query}' (max_results={max_results})")

        try:
            valid_results = await self._query_searxng(query, max_results=max_results)
            if not valid_results:
                output = ToolOutputWithSources(
                    context_for_llm="No se encontraron resultados de búsqueda.",
                    sources=[],
                )
                return output.model_dump()

            # Scrapear contenido completo en paralelo (hasta 8 páginas para balancear velocidad y profundidad)
            scraper = WebScraperTool(account_id=self.account_id)
            scrape_limit = min(len(valid_results), 8)
            scraping_tasks = [
                scraper._arun(url=valid_results[i]["link"]) for i in range(scrape_limit)
            ]
            scraped_contents = await asyncio.gather(*scraping_tasks, return_exceptions=True)

            # --- SMART CHUNKING & RERANKING ---
            from core.reranker import reranker
            from langchain_core.documents import Document

            all_chunks_as_docs = []
            MAX_CHARS_PER_PAGE = 10000

            for i, result in enumerate(valid_results):
                content = scraped_contents[i] if i < len(scraped_contents) else None
                if (
                    content is None
                    or isinstance(content, Exception)
                    or not isinstance(content, str)
                    or not content.strip()
                    or content.startswith("Ocurrió un error")
                    or content.startswith("No se pudo")
                ):
                    snippet = result.get("snippet", "")
                    if snippet:
                        all_chunks_as_docs.append(
                            Document(
                                page_content=snippet,
                                metadata={
                                    "source_idx": i,
                                    "title": result.get("title", "Sin título"),
                                    "link": result.get("link", ""),
                                },
                            )
                        )
                    continue

                text = content[:MAX_CHARS_PER_PAGE]
                paragraphs = [p.strip() for p in text.split("\n\n") if len(p.strip()) > 100]
                if not paragraphs:
                    paragraphs = [text[j : j + 1000] for j in range(0, len(text), 1000)]

                for p in paragraphs:
                    all_chunks_as_docs.append(
                        Document(
                            page_content=p,
                            metadata={
                                "source_idx": i,
                                "title": result.get("title", "Sin título"),
                                "link": result.get("link", ""),
                            },
                        )
                    )

            if not all_chunks_as_docs:
                context_for_llm, sources = self._format_results(valid_results)
                return ToolOutputWithSources(
                    context_for_llm=context_for_llm, sources=sources
                ).model_dump()

            logger.info(
                f"🔍 Rerankeando {len(all_chunks_as_docs)} fragmentos de {len(valid_results)} sitios web..."
            )
            reranked_docs = await reranker.rerank(
                query, all_chunks_as_docs, account_id=self.account_id
            )

            TOTAL_BUDGET = 25000
            current_total = 0
            final_results_map: Dict[int, Dict[str, Any]] = {}

            for doc in reranked_docs:
                if current_total >= TOTAL_BUDGET:
                    break

                s_idx = doc.metadata["source_idx"]
                if s_idx not in final_results_map:
                    final_results_map[s_idx] = {
                        "title": doc.metadata["title"],
                        "link": doc.metadata["link"],
                        "chunks": [],
                    }

                chunk_text = doc.page_content
                if current_total + len(chunk_text) > TOTAL_BUDGET:
                    chunk_text = chunk_text[: TOTAL_BUDGET - current_total]

                final_results_map[s_idx]["chunks"].append(chunk_text)
                current_total += len(chunk_text)

            final_formatted_results = [
                {
                    "title": data["title"],
                    "link": data["link"],
                    "snippet": "\n---\n".join(data["chunks"]),
                }
                for data in final_results_map.values()
            ]

            context_for_llm, sources = self._format_results(final_formatted_results)
            output = ToolOutputWithSources(context_for_llm=context_for_llm, sources=sources)
            return output.model_dump()

        except Exception as e:
            logger.error(f"Error al realizar búsqueda con SearXNG: {str(e)}", exc_info=True)
            output = ToolOutputWithSources(
                context_for_llm=f"Error al realizar la búsqueda: {str(e)}",
                sources=[],
            )
            return output.model_dump()

    def _format_results(self, results: List[Dict[str, str]]) -> tuple[str, List[Source]]:
        from core.citation_models import create_web_source, format_context_with_sources

        if not results:
            return "No se encontraron resultados.", []

        sources: List[Source] = []
        for idx, r in enumerate(results, 1):
            if r.get("snippet"):
                source = create_web_source(
                    source_id=idx,
                    title=r.get("title", "Sin título"),
                    url=r.get("link", ""),
                    snippet=r.get("snippet", ""),
                )
                sources.append(source)

        if not sources:
            return "No se encontraron resultados con suficiente contenido.", []

        context_for_llm = format_context_with_sources(sources)
        return context_for_llm, sources

    def _run(self, query: str, **kwargs: Any) -> str:
        """La ejecución síncrona no está implementada para este wrapper."""
        raise NotImplementedError("Esta herramienta solo soporta ejecución asíncrona.")


def get_web_search_tool(account_id: str) -> WebSearchTool:
    """Función de fábrica para crear una instancia de WebSearchTool."""
    return WebSearchTool(account_id=account_id)
