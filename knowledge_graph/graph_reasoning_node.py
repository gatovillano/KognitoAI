# knowledge_graph/graph_reasoning_node.py

import logging
import json
import re
from typing import Dict, Any, List, Optional, Tuple
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.language_models.chat_models import BaseChatModel

from core.llm_manager import get_fast_llm, get_main_llm
from knowledge_graph.graph_database import GraphDB
from knowledge_graph.prompts_graph import CYPHER_GENERATION_PROMPT
from knowledge_graph.output_parsers_graph import GraphOutputParser
from core.database import SessionLocal, AnalysisTask
from utils.db_session import DBSession
import uuid
from datetime import datetime

logger = logging.getLogger(__name__)

class GraphReasoningNode:
    """
    Nodo de LangGraph especializado en interactuar con el grafo de conocimiento.

    Funciones:
    1.  Genera consultas Cypher a partir de la pregunta del usuario.
    2.  Ejecuta las consultas en la base de datos Neo4j.
    3.  Interpreta los resultados y los formatea en un contexto legible para el LLM.
    4.  Genera una visualización Mermaid del subgrafo resultante.
    """

    def __init__(self, graph_db: GraphDB, min_trust: float = 0.5, llm: Optional[Any] = None):
        """
        Inicializa el nodo con una conexión a la base de datos del grafo.

        Args:
            graph_db: Instancia de GraphDB para la conexión con Neo4j.
            min_trust: Umbral mínimo de confianza para filtrar nodos y relaciones.
            llm: Instancia opcional de LLM a usar.
        """
        self.graph_db = graph_db
        self.min_trust = min_trust
        self.llm = llm or get_fast_llm() or get_main_llm()
        if self.llm:
            logger.info(f"✅ GraphReasoningNode inicializado con LLM y min_trust={self.min_trust}.")
        else:
            logger.info(f"ℹ️ GraphReasoningNode inicializado sin LLM estático (se resolverá dinámicamente por account_id).")

    async def ainvoke(self, state: Dict[str, Any], target_datasets: Optional[List[str]] = None) -> Dict[str, Any]:
        """
        Punto de entrada asíncrono para el nodo. Realiza 'Pensamiento Neuronal' (razonamiento latente)
        de forma obligatoria para encontrar conexiones profundas en el grafo.

        Args:
            state: El estado actual del grafo de LangGraph.
            target_datasets: Lista de datasets específicos a consultar.

        Returns:
            Un diccionario con el contexto enriquecido y las nuevas fuentes.
        """
        logger.info("--- (Grafo) Nodo: Pensamiento Neuronal sobre Grafo de Conocimiento ---")
        
        user_message = self._get_last_user_message(state.get("messages", []))
        if not user_message:
            logger.warning("No se encontró mensaje de usuario para el razonamiento del grafo. Saltando nodo.")
            return {}

        logger.info(f"🧠 Iniciando Pensamiento Neuronal para la pregunta: '{user_message}'")
        
        # Obtener LLM específico para el usuario si está disponible
        account_id = state.get("account_id")
        workspace_id = state.get("workspace_id")
        min_trust = state.get("min_trust", self.min_trust)
        
        llm_to_use = self.llm
        if account_id:
            from core.llm_manager import get_llm_for_user
            user_llm = await get_llm_for_user(account_id, purpose="fast")
            if user_llm:
                llm_to_use = user_llm
            elif not llm_to_use:
                llm_to_use = await get_llm_for_user(account_id, purpose="main")

        if not llm_to_use:
            from core.llm_manager import get_fast_llm, get_main_llm
            llm_to_use = get_fast_llm() or get_main_llm()

        if target_datasets:
            logger.info(f"🎯 Datasets objetivo: {target_datasets}")
        else:
            logger.info("🎯 Buscando en todos los datasets disponibles.")

        # 1. Ejecutar Pensamiento Neuronal (Exploración Latente)
        neural_insights, analysis_id, neural_data = await self._perform_neural_thinking(
            user_message, target_datasets, account_id, workspace_id, llm=llm_to_use, min_trust=min_trust
        )

        
        if not neural_data and not neural_insights:
            logger.info("❌ El pensamiento neuronal no encontró conexiones relevantes.")
            return {}

        # 2. Interpretar y formatear resultados
        # Usamos la data cruda encontrada por el pensamiento neuronal para generar fuentes y contexto base
        formatted_context, sources = self._format_results(neural_data)
        
        # 3. Integrar insights neuronales (la síntesis del LLM) en el contexto
        if neural_insights:
            if formatted_context and formatted_context != "No se encontraron resultados en el grafo de conocimiento.":
                formatted_context = f"### 🕸️ Relaciones Encontradas en el Grafo\n{formatted_context}\n\n### 🧠 Análisis Neuronal (Relaciones Latentes)\n{neural_insights}"
            else:
                formatted_context = f"### 🧠 Análisis Neuronal (Relaciones Latentes)\n{neural_insights}"
            
            # Añadir una fuente "virtual" para el insight neuronal
            from core.citation_models import Source, SourceType
            
            source_url = f"analysis://{analysis_id}" if analysis_id else "graph://neural_insight"
            
            sources.append(Source(
                id=len(sources) + 1,
                title="Análisis de Relaciones Latentes (Grafo)",
                url=source_url,
                snippet=neural_insights,
                type=SourceType.GRAPH,
                metadata={"type": "neural_insight"}
            ).dict())
        
        # 4. Generar diagrama Mermaid a partir de la data neuronal
        mermaid_diagram = self._generate_mermaid_diagram(neural_data)

        logger.info(f"✅ Contexto enriquecido generado vía Pensamiento Neuronal. Fuentes totales: {len(sources)}")

        return {
            "graph_context": formatted_context,
            "graph_sources": sources,
            "mermaid_diagram": mermaid_diagram,
        }

    async def _get_semantic_seed_entities(
        self,
        user_query: str,
        account_id: Optional[str],
        workspace_id: Optional[str] = None,
        limit: int = 6,
    ) -> Tuple[List[str], List[str]]:
        """
        Búsqueda semántica (por frase completa) para obtener semillas adicionales.
        Usa embeddings de la consulta + pgvector (memorias) y extrae entidades/temas.

        Returns:
            (seed_terms, seed_memory_ids)
        """
        if not account_id or not (user_query or "").strip():
            return [], []

        try:
            from utils.embeddings import get_embedding_model
            from core.database import SessionLocal
            from sqlalchemy import text
            from utils.db_session import DBSession
        except Exception as e:
            logger.debug(f"Semántica no disponible (imports): {e}")
            return [], []

        embeddings_model = get_embedding_model()
        if not embeddings_model:
            return [], []

        try:
            query_vec = await embeddings_model.aembed_query(user_query[:2000])
        except Exception as e:
            logger.warning(f"⚠️ No se pudo embeddear la consulta para búsqueda semántica: {e}")
            return [], []

        vec_str = "[" + ",".join(f"{float(x):.6f}" for x in query_vec) + "]"
        seed_terms: List[str] = []
        seed_memory_ids: List[str] = []
        seen_terms: set[str] = set()

        def _add_term(term: Any) -> None:
            if not isinstance(term, str):
                return
            cleaned = " ".join(term.split()).strip(" ,.;:")
            if len(cleaned) < 3 or len(cleaned) > 80:
                return
            key = cleaned.lower()
            if key in seen_terms:
                return
            seen_terms.add(key)
            seed_terms.append(cleaned)

        try:
            async with DBSession(SessionLocal) as db:
                ws_filter = ""
                params: Dict[str, Any] = {
                    "account_id": str(account_id),
                    "query_embedding": vec_str,
                    "lim": max(8, limit * 2),
                }
                if workspace_id:
                    ws_filter = "AND (workspace_id = CAST(:ws_id AS uuid) OR cmetadata->>'workspace_id' = :ws_id)"
                    params["ws_id"] = str(workspace_id)

                # Intento 1: tabla real usada por memorias/documentos (pgvector)
                rows = []
                try:
                    q = text(f"""
                        SELECT id, document, cmetadata, topic,
                               1 - (embedding <=> CAST(:query_embedding AS vector)) AS sim
                        FROM langchain_pg_embedding
                        WHERE (
                            account_id = CAST(:account_id AS uuid)
                            OR cmetadata->>'account_id' = CAST(:account_id AS text)
                        )
                          AND embedding IS NOT NULL
                          {ws_filter}
                        ORDER BY embedding <=> CAST(:query_embedding AS vector) ASC
                        LIMIT :lim
                    """)
                    res = await db.execute(q, params)
                    rows = [dict(r) for r in res.mappings().all()]
                except Exception as e:
                    logger.debug(f"Búsqueda semántica pgvector (langchain_pg_embedding) no disponible: {e}")

                # Fallback: nombres de entidades en Neo4j no disponible aquí; usamos sólo pgvector
                for row in rows:
                    sim = float(row.get("sim") or 0.0)
                    if sim < 0.30:
                        continue
                    meta = row.get("cmetadata") or {}
                    if isinstance(meta, str):
                        try:
                            meta = json.loads(meta)
                        except Exception:
                            meta = {}
                    if not isinstance(meta, dict):
                        meta = {}

                    row_id = row.get("id")
                    if row_id:
                        seed_memory_ids.append(f"memory_{row_id}")

                    # Tema y título
                    _add_term(row.get("topic"))
                    _add_term(meta.get("topic"))
                    _add_term(meta.get("title"))
                    _add_term(meta.get("memory_title"))

                    # Entidades guardadas en metadata (nuevo modelo)
                    entities = meta.get("entities") or []
                    if isinstance(entities, list):
                        for ent in entities:
                            if isinstance(ent, dict):
                                _add_term(ent.get("name"))
                            elif isinstance(ent, str):
                                _add_term(ent)

                    # Palabras clave ligeras del contenido (frase/nombres propios) como refuerzo
                    doc = str(row.get("document") or "")
                    if doc:
                        # Capturar nombres propios / términos con mayúsculas internas
                        for m in re.finditer(r"\b(?:[A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ-]{2,}(?:\s+[A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ-]{2,}){0,2}|[A-Za-z][A-Za-z0-9_-]*[A-Z][A-Za-z0-9_-]*)\b", doc[:500]):
                            _add_term(m.group(0))

                    if len(seed_terms) >= limit:
                        # seguir recolectando IDs pero no términos
                        pass

        except Exception as e:
            logger.warning(f"⚠️ Error en búsqueda semántica de semillas para pensamiento neuronal: {e}")
            return [], []

        # Dedup IDs manteniendo orden
        seen_ids: set[str] = set()
        dedup_ids: List[str] = []
        for mid in seed_memory_ids:
            if mid and mid not in seen_ids:
                seen_ids.add(mid)
                dedup_ids.append(mid)

        return seed_terms[:limit], dedup_ids[:limit]

    async def _perform_neural_thinking(self, user_query: str, target_datasets: Optional[List[str]] = None, account_id: Optional[str] = None, workspace_id: Optional[str] = None, llm: Optional[Any] = None, min_trust: Optional[float] = None) -> Tuple[str, Optional[str], List[Dict[str, Any]]]:
        """
        Realiza un 'Pensamiento Neuronal' explorando el grafo de forma agresiva 
        para encontrar relaciones que no son evidentes en una consulta simple.

        Búsqueda híbrida:
          - Léxica: conceptos/palabras clave + n-grams de la frase (CONTAINS sobre name/description)
          - Semántica: frase completa embebida -> semillas desde pgvector (memorias/entidades) -> expansión en grafo
        
        Retorna: (insight_text, analysis_id, raw_data)
        """
        llm_to_use = llm or self.llm
        if not llm_to_use:
            return "", None, []

        effective_min_trust = min_trust if min_trust is not None else self.min_trust

        # Identificar conceptos clave
        concepts = []
        heuristic_concepts = []
        phrase_candidates: List[str] = []
        custom_stopwords = {
            "quien", "quién", "como", "cómo", "donde", "dónde", "cuando", "cuándo", "porque", "por", "para", "sobre", "entre", "desde",
            "el", "la", "los", "las", "un", "una", "unos", "unas", "y", "o", "e", "u", "pero", "sino", "que", "qué", "de", "del", "en", "con",
            "si", "no", "es", "son", "fue", "ser", "estar", "tiene", "tienen", "hace", "hacen", "dime", "dame", "este", "esta",
            "mis", "tus", "sus", "mi", "tu", "su", "me", "te", "se", "lo", "la", "le", "les", "nos", "os", "relacion", "relación", "conexion",
            "conexión", "buscar", "busca", "encuentra", "analiza", "analisis", "análisis", "concepto", "conceptos", "grafo",
            "revisa", "revisar", "haremos", "hacer", "participante", "heartbeat", "hola", "gracias", "ejecuta", "ejecutar", "muestra",
            "mostrar", "sistema", "bot", "tarea", "favor", "porfa", "porfavor", "aqui", "aquí", "alla", "allá", "estos", "estas",
            "algo", "nada", "todo", "todos", "todas", "buenos", "dias", "días", "tardes", "noches",
            "puede", "pueden", "podria", "podría", "podrian", "podrían", "puedo", "podemos", "quiero", "quiere", "quieren",
            "debe", "deben", "deberia", "debería", "establecer", "establece", "establecen", "definir", "define",
            "permitir", "permite", "permiten", "usar", "usa", "usan", "crear", "crea", "crean", "generar", "genera",
            "decir", "dice", "dicen", "saber", "sabe", "explicar", "explica", "ayudar", "ayuda", "necesito", "necesita"
        }
        try:
            # Extraer palabras limpias
            words = re.findall(r'\b\w+\b', user_query.lower())
            for w in words:
                if len(w) > 3 and w not in custom_stopwords:
                    if w not in heuristic_concepts:
                        heuristic_concepts.append(w)
            heuristic_concepts = heuristic_concepts[:3]

            # Frase completa / n-grams significativos (para búsqueda por frase además de palabras)
            clean_words = [w for w in words if len(w) > 3 and w not in custom_stopwords]
            if 2 <= len(clean_words) <= 6:
                phrase_candidates.append(" ".join(clean_words))
            # bigramas y trigramas relevantes
            for n in (3, 2):
                for i in range(0, max(0, len(clean_words) - n + 1)):
                    chunk = " ".join(clean_words[i:i+n])
                    if chunk and chunk not in phrase_candidates:
                        phrase_candidates.append(chunk)
            phrase_candidates = phrase_candidates[:4]
        except Exception as e:
            logger.warning(f"Error en extracción heurística de conceptos: {e}")

        # Si la heurística encuentra suficientes conceptos válidos, los usamos
        if len(heuristic_concepts) >= 2:
            concepts = heuristic_concepts
            logger.info(f"🧠 Conceptos clave identificados heurísticamente (0ms): {concepts}")
        else:
            try:
                # Usar el LLM si la heurística no detectó suficientes conceptos sustantivos
                concepts_prompt = f"Extrae los 3 conceptos, sustantivos o entidades más importantes de esta consulta para buscar en un grafo de conocimiento: '{user_query}'. Responde solo con los nombres separados por comas, sin verbos ni explicaciones."
                concepts_resp = await llm_to_use.ainvoke(concepts_prompt)
                extracted_raw = [c.strip() for c in str(concepts_resp.content).split(",") if c.strip() and len(c) > 2]
                concepts = [c for c in extracted_raw if c.lower() not in custom_stopwords][:3]
                logger.info(f"🧠 Conceptos clave identificados vía LLM: {concepts}")
            except Exception as e:
                logger.error(f"Error extrayendo conceptos vía LLM: {e}")
                concepts = heuristic_concepts if heuristic_concepts else [w for w in user_query.split() if len(w) > 4 and w.lower() not in custom_stopwords][:3]

        # Semillas semánticas (frase completa -> embedding -> memorias/entidades similares)
        semantic_terms: List[str] = []
        semantic_memory_ids: List[str] = []
        try:
            semantic_terms, semantic_memory_ids = await self._get_semantic_seed_entities(
                user_query=user_query,
                account_id=account_id,
                workspace_id=workspace_id,
                limit=6,
            )
            if semantic_terms or semantic_memory_ids:
                logger.info(f"🧠 Semillas semánticas (frase): terms={semantic_terms[:5]} ids={len(semantic_memory_ids)}")
        except Exception as e:
            logger.warning(f"⚠️ Falló la búsqueda semántica de semillas (se continúa con léxica): {e}")

        # Combinar conceptos léxicos + frase/ngrams + semillas semánticas (dedup, acotado)
        merged_concepts: List[str] = []
        seen_c: set[str] = set()
        for src in (concepts, phrase_candidates, semantic_terms):
            for term in src:
                if not isinstance(term, str):
                    continue
                cleaned = " ".join(term.split()).strip()
                if len(cleaned) < 3:
                    continue
                key = cleaned.lower()
                if key in seen_c:
                    continue
                seen_c.add(key)
                merged_concepts.append(cleaned)
        # Priorizar conceptos originales, pero incluir semillas semánticas/frase
        concepts = merged_concepts[:8] or concepts

        all_neural_data = []
        
        dataset_filter_sp = ""
        if target_datasets:
            dataset_filter_sp = f"AND ALL(node IN nodes(p) WHERE node.dataset_name IN {target_datasets})"

        # Ejecutar todas las consultas a Neo4j en paralelo para reducir latencia
        tasks = []
        
        # Profundidad Dinámica: Si hay más de un concepto, intentar encontrar el camino más corto entre los dos primeros
        if len(concepts) >= 2:
            concept1 = concepts[0]
            concept2 = concepts[1]
            
            # Eliminado filtro de workspace_id para buscar en TODO el grafo (todos los workspaces de la cuenta)
            params_sp = {"concept1": concept1, "concept2": concept2, "account_id": account_id, "min_trust": effective_min_trust}

            shortest_path_query = f"""
            MATCH (n), (m)
            WHERE (n.name CONTAINS $concept1 OR n.description CONTAINS $concept1)
              AND (m.name CONTAINS $concept2 OR m.description CONTAINS $concept2)
              AND (n.account_id = $account_id OR n.account_id IS NULL)
              AND (m.account_id = $account_id OR m.account_id IS NULL)
              AND n <> m
            MATCH p = shortestPath((n)-[*1..4]-(m))
            WHERE ALL(node IN nodes(p) WHERE (node.account_id = $account_id OR node.account_id IS NULL) AND (node.trust_score IS NULL OR node.trust_score >= $min_trust))
              AND ALL(rel IN relationships(p) WHERE (rel.account_id = $account_id OR rel.account_id IS NULL) AND (rel.trust_score IS NULL OR rel.trust_score >= $min_trust) AND (rel.is_current IS NULL OR rel.is_current = true))
              {dataset_filter_sp}
            RETURN p as path
            LIMIT 5
            """
            tasks.append(self.graph_db.execute_query(shortest_path_query, params_sp))

        for concept in concepts:
            # Query de expansión: busca el concepto y sus vecinos hasta 2 saltos
            dataset_filter = ""
            if target_datasets:
                dataset_filter = f"AND ALL(node IN nodes(p) WHERE node.dataset_name IN {target_datasets})"
            
            # Eliminado filtro de workspace_id para buscar en TODO el grafo (todos los workspaces de la cuenta)
            params = {"concept": concept, "account_id": account_id, "min_trust": effective_min_trust}

            neural_query = f"""
            MATCH p = (n)-[r*1..2]-(m)
            WHERE (n.name CONTAINS $concept OR n.description CONTAINS $concept)
              AND ALL(node IN nodes(p) WHERE (node.account_id = $account_id OR node.account_id IS NULL) AND (node.trust_score IS NULL OR node.trust_score >= $min_trust))
              AND ALL(rel IN relationships(p) WHERE (rel.account_id = $account_id OR rel.account_id IS NULL) AND (rel.trust_score IS NULL OR rel.trust_score >= $min_trust) AND (rel.is_current IS NULL OR rel.is_current = true))
              {dataset_filter}
            RETURN p as path
            LIMIT 10
            """

            tasks.append(self.graph_db.execute_query(neural_query, params))

        # Semilla semántica directa: vecindad de memorias más similares a la frase completa
        if semantic_memory_ids:
            dataset_filter_mem = ""
            if target_datasets:
                dataset_filter_mem = f"AND ALL(node IN nodes(p) WHERE node.dataset_name IN {target_datasets})"
            mem_params = {"memory_ids": semantic_memory_ids, "account_id": account_id, "min_trust": effective_min_trust}
            mem_query = f"""
            MATCH (n)
            WHERE n.id IN $memory_ids
              AND (n.account_id = $account_id OR n.account_id IS NULL)
            MATCH p = (n)-[r*1..2]-(m)
            WHERE ALL(node IN nodes(p) WHERE (node.account_id = $account_id OR node.account_id IS NULL) AND (node.trust_score IS NULL OR node.trust_score >= $min_trust))
              AND ALL(rel IN relationships(p) WHERE (rel.account_id = $account_id OR rel.account_id IS NULL) AND (rel.trust_score IS NULL OR rel.trust_score >= $min_trust) AND (rel.is_current IS NULL OR rel.is_current = true))
              {dataset_filter_mem}
            RETURN p as path
            LIMIT 12
            """
            tasks.append(self.graph_db.execute_query(mem_query, mem_params))

            
        if tasks:
            import asyncio
            results_list = await asyncio.gather(*tasks, return_exceptions=True)
            for res in results_list:
                if isinstance(res, list) and res:
                    all_neural_data.extend(res)
            
        if not all_neural_data:
            logger.info("🧠 No se encontraron conexiones latentes relevantes.")
            return "", None, []
            
        # Ranking de relevancia por superposición de conceptos
        def score_path(record):
            path_str = str(record).lower()
            return sum(1 for c in concepts if c.lower() in path_str)
        
        all_neural_data.sort(key=score_path, reverse=True)
            
        # Pedir al LLM que "piense" sobre estos datos latentes
        simplified_data = []
        parser = GraphOutputParser()
        # Tomamos los top 15 después del ranking
        for record in all_neural_data[:15]:
            path_obj = record.get("path")
            path = parser._to_dict(path_obj) if path_obj else {}
            nodes = []
            rels = []
            
            if path and isinstance(path, dict):
                for n in path.get("nodes", []):
                    node_str = f"[{n.get('type', 'Entity')}] {n.get('name', 'Unknown')}"
                    desc = n.get('description', '')
                    if desc:
                        node_str += f" (Desc: {desc[:80]}...)"
                    nodes.append(node_str)
                rels = [r.get("type") for r in path.get("relationships", [])]
            else:
                logger.warning(f"El objeto path no se pudo convertir a diccionario.")
                nodes = []
                rels = []
            simplified_data.append({"camino": " -> ".join(filter(None, nodes)), "relaciones": rels})

        # Generar el diagrama Mermaid a partir de la data
        mermaid_diagram = self._generate_mermaid_diagram(all_neural_data)

        # --- Relevancia: solo generar/guardar cuando hay señal real ---
        noise_concepts = {
            "puede", "pueden", "podria", "podría", "establecer", "establece", "hacer", "hace", "hacen",
            "tener", "tiene", "tienen", "usar", "usa", "usan", "crear", "crea", "generar", "genera",
            "ver", "dar", "dice", "decir", "saber", "ser", "estar", "hay", "tipo", "tipos", "cosa", "cosas",
            "relacion", "relación", "relaciones", "conexión", "conexiones", "conexion", "dato", "datos",
            "info", "información", "informacion", "analisis", "análisis", "insight", "resultado", "resultados",
            "usuario", "consulta", "pregunta", "mensaje"
        }

        def _is_noise_concept(term: str) -> bool:
            t = (term or "").strip().lower()
            if not t or len(t) < 3:
                return True
            if t in noise_concepts:
                return True
            # descartar tokens puramente numéricos o muy genéricos
            if t.isdigit():
                return True
            return False

        meaningful_concepts = [c for c in concepts if not _is_noise_concept(c)]

        # Señales estructurales del subgrafo encontrado
        distinct_nodes: set[str] = set()
        distinct_rels: set[str] = set()
        for item in simplified_data:
            camino = str(item.get("camino") or "")
            for part in [p.strip() for p in camino.split("->")]:
                if part:
                    distinct_nodes.add(part.lower())
            for rel in (item.get("relaciones") or []):
                if rel:
                    distinct_rels.add(str(rel).lower())

        top_score = score_path(all_neural_data[0]) if all_neural_data else 0
        path_count = len(simplified_data)
        query_clean = (user_query or "").strip()
        generic_query = any(cmd in query_clean.lower() for cmd in ["heartbeat", "ping", "status", "hola", "buenos dias", "buenas tardes"])

        # Gate previo (barato, sin LLM): evita insights vacíos/genéricos
        has_structural_signal = path_count >= 2 or (path_count >= 1 and (len(distinct_nodes) >= 4 or len(distinct_rels) >= 2))
        has_semantic_signal = len(meaningful_concepts) >= 1 or top_score >= 2
        is_meaningful_query = len(query_clean) >= 15 and not generic_query

        should_persist_task = bool(
            account_id
            and is_meaningful_query
            and has_structural_signal
            and has_semantic_signal
            and all_neural_data
        )

        if not should_persist_task:
            logger.info(
                "🧠 Neural insight omitido por baja relevancia "
                f"(paths={path_count}, nodes={len(distinct_nodes)}, rels={len(distinct_rels)}, "
                f"concepts={meaningful_concepts[:3]}, top_score={top_score}, query_len={len(query_clean)})"
            )
            insight_msg = "Se encontraron conexiones en el grafo, pero no fueron lo bastante específicas como para generar un insight accionable."
            return insight_msg, None, all_neural_data

        # Título candidato basado en entidades reales del grafo (no en palabras sueltas)
        def _extract_node_names(path_str: str) -> list[str]:
            names = []
            for part in [p.strip() for p in path_str.split("->")]:
                # formato: "[Type] Name (Desc: ...)"
                m = re.match(r"^\[[^\]]+\]\s*([^(]+)", part)
                if m:
                    name = m.group(1).strip()
                    if name and not _is_noise_concept(name):
                        names.append(name)
            return names

        candidate_entities: list[str] = []
        seen_ent: set[str] = set()
        for item in simplified_data[:5]:
            for name in _extract_node_names(str(item.get("camino") or "")):
                k = name.lower()
                if k not in seen_ent:
                    seen_ent.add(k)
                    candidate_entities.append(name)
                if len(candidate_entities) >= 4:
                    break
            if len(candidate_entities) >= 4:
                break

        if len(candidate_entities) >= 2:
            fallback_title = f"{candidate_entities[0]} ↔ {candidate_entities[1]}"
        elif candidate_entities:
            fallback_title = f"Insight: {candidate_entities[0]}"
        elif meaningful_concepts:
            fallback_title = f"Insight: {meaningful_concepts[0].capitalize()}"
        else:
            fallback_title = "Insight del grafo"

        thinking_prompt = f"""
Eres un analista de conocimiento. Tu trabajo es detectar SOLO insights reales, específicos y no obvios.

Consulta del usuario: "{user_query}"
Conceptos detectados (pueden contener ruido): {json.dumps(concepts, ensure_ascii=False)}
Entidades destacadas en el grafo: {json.dumps(candidate_entities, ensure_ascii=False)}

Evidencia (caminos del grafo):
{json.dumps(simplified_data[:10], indent=2, ensure_ascii=False)}

Tarea:
1. Evalúa si la evidencia respalda un insight concreto y relevante para la consulta (no una obviedad ni una paráfrasis genérica).
2. Si NO hay insight real, responde con relevant=false.
3. Si SÍ hay insight real, explica la conexión específica (qué entidades se vinculan, a través de qué relación y por qué importa para la consulta).

Responde ÚNICAMENTE en JSON válido con esta forma:
{{
  "relevant": true|false,
  "title": "título corto y específico (máx 80 chars, sin palabras genéricas)",
  "insight": "2-4 frases concretas. Menciona entidades y relaciones reales vistas en la evidencia. Sin relleno."
}}

Reglas:
- No inventes entidades o relaciones que no aparezcan en la evidencia.
- No uses títulos genéricos como "Relaciones" o "Análisis relacional" ni palabras sueltas sin contexto.
- Si la evidencia es débil, ambigua o meramente tangencial, marca relevant=false.
"""
        # Ejecutar la síntesis en segundo plano para no bloquear el flujo del agente
        async def _synthesize_and_save():
            try:
                from core.database import SessionLocal, AnalysisTask
                from utils.db_session import DBSession

                logger.info("🧠 Sintetizando insight neuronal (en segundo plano)...")
                response = await llm_to_use.ainvoke(thinking_prompt)
                raw = str(response.content).strip()

                # Parseo tolerante de JSON
                parsed: Dict[str, Any] = {}
                try:
                    parsed = json.loads(raw)
                except Exception:
                    m = re.search(r"\{.*\}", raw, re.DOTALL)
                    if m:
                        try:
                            parsed = json.loads(m.group(0))
                        except Exception:
                            parsed = {}

                is_relevant = bool(parsed.get("relevant")) if isinstance(parsed, dict) else False
                insight = str(parsed.get("insight") or "").strip() if isinstance(parsed, dict) else ""
                title_name = str(parsed.get("title") or "").strip() if isinstance(parsed, dict) else ""

                # Guardarraíl de calidad: evitar guardar placeholders o texto vacío
                if not is_relevant or len(insight) < 40:
                    logger.info(
                        "🧠 Insight neuronal descartado tras evaluación "
                        f"(relevant={is_relevant}, insight_len={len(insight)})"
                    )
                    return

                # Sanitizar título
                title_name = re.sub(r"\s+", " ", title_name).strip().strip('"\'')
                if not title_name or len(title_name) < 6 or title_name.lower().startswith(("relaciones", "análisis relacional", "analisis relacional", "neural insight")):
                    title_name = fallback_title
                title_name = title_name[:90]

                if account_id and insight:
                    async with DBSession(SessionLocal) as db:
                        result_payload = {
                            "summary": insight,
                            "neural_data_sample": simplified_data[:10],
                            "user_query": user_query,
                            "concepts": meaningful_concepts or concepts,
                            "candidate_entities": candidate_entities,
                            "mermaid_diagram": mermaid_diagram,
                            "analysis_metadata": {
                                "analysis_type": "neural_insight",
                                "created_at": datetime.now().isoformat(),
                                "workspace_id": workspace_id,
                                "relevance_gate": {
                                    "path_count": path_count,
                                    "distinct_nodes": len(distinct_nodes),
                                    "distinct_rels": len(distinct_rels),
                                    "top_score": top_score,
                                },
                            }
                        }

                        new_task = AnalysisTask(
                            account_id=uuid.UUID(account_id),
                            file_name=title_name,
                            status="completed",
                            analysis_type="neural_insight",
                            result_payload=result_payload
                        )
                        db.add(new_task)
                        await db.commit()
                        logger.info(f"💾 Neural Insight guardado como AnalysisTask '{title_name}' (ID: {new_task.id})")
            except Exception as e:
                logger.error(f"❌ Error al guardar Neural Insight en BD (segundo plano): {e}", exc_info=True)

        import asyncio
        asyncio.create_task(_synthesize_and_save())

        # Devolvemos un mensaje temporal para que el agente sepa que se está procesando
        insight_msg = "Se detectaron conexiones relevantes en el grafo; se está sintetizando un insight en segundo plano."
        analysis_id = None

        return insight_msg, analysis_id, all_neural_data

    def _get_last_user_message(self, messages: List[BaseMessage]) -> Optional[str]:
        """Extrae el contenido del último HumanMessage."""
        for message in reversed(messages):
            if isinstance(message, HumanMessage):
                from core.agent import extract_text_content
                return extract_text_content(message.content)
        return None

    async def _generate_cypher_query(self, user_query: str, target_datasets: Optional[List[str]] = None, llm: Optional[Any] = None) -> Optional[str]:
        """Genera una consulta Cypher usando un LLM a partir de la pregunta del usuario."""
        llm_to_use = llm or self.llm
        if not llm_to_use:
            return None

        schema_to_use = self.graph_db.schema
        if not schema_to_use:
            logger.warning("⚠️ Schema del grafo no disponible. Intentando refrescar...")
            await self.graph_db.refresh_schema()
            schema_to_use = self.graph_db.schema
            
        if not schema_to_use:
            logger.warning("⚠️ Refresco de schema fallido. Usando SCHEMA DE FALLBACK genérico.")
            schema_to_use = """
            Nodes have properties: name, description, dataset_name, account_id, type.
            Relationships have properties: type, description, weight.
            Common labels: Entity, Concept, Document, Chunk.
            Common relationships: RELATED_TO, MENTIONS, HAS_PART.
            """
            
        prompt = ChatPromptTemplate.from_template(CYPHER_GENERATION_PROMPT)
        
        try:
            chain = prompt | llm_to_use
            
            # Preparar información de datasets para el prompt
            dataset_context = ""
            if target_datasets:
                dataset_context = f"\n**Datasets Objetivo**: {', '.join(target_datasets)}\nFiltra los nodos usando `WHERE n.dataset_name IN {target_datasets}`."
            else:
                dataset_context = "\nBusca en todos los datasets disponibles."

            response = await chain.ainvoke({
                "question": f"{user_query}{dataset_context}", 
                "schema": schema_to_use
            })
            cypher_query = str(response.content).strip().replace("```cypher", "").replace("```", "").strip()
            logger.info(f"Consulta Cypher generada: {cypher_query}")
            return cypher_query
        except Exception as e:
            logger.error(f"Error generando la consulta Cypher: {e}", exc_info=True)
            return None

    def _format_results(self, results: List[Dict[str, Any]]) -> Tuple[str, List[Dict[str, Any]]]:
        """Formatea los resultados de Cypher para el LLM y extrae las fuentes."""
        parser = GraphOutputParser()
        context, sources = parser.parse(results)
        # Convertir objetos Source a diccionarios para el estado
        return context, [s.dict() for s in sources]

    def _generate_mermaid_diagram(self, results: List[Dict[str, Any]]) -> str:
        """Genera un diagrama Mermaid a partir de los resultados de la consulta."""
        nodes = set()
        edges = []
        
        processed_node_ids = set()
        processed_edge_ids = set()

        parser = GraphOutputParser()
        for record in results:
            path_obj = record.get("path")
            path = parser._to_dict(path_obj) if path_obj else None
            
            if path and isinstance(path, dict):
                path_nodes = path.get('nodes', [])
                path_relationships = path.get('relationships', [])
                
                for node in path_nodes:
                    node_id = node.get('id')
                    if node_id and node_id not in processed_node_ids:
                        nodes.add((str(node_id), f"{node.get('type', '')}: {node.get('name', '')}"))
                        processed_node_ids.add(node_id)

                for rel in path_relationships:
                    rel_id = rel.get('id')
                    if rel_id and rel_id not in processed_edge_ids:
                        edges.append((str(rel.get('start_node')), str(rel.get('end_node')), rel.get('type', '')))
                        processed_edge_ids.add(rel_id)
            else:
                # Manejar formato n, r, m
                n = parser._to_dict(record.get('n'))
                r = parser._to_dict(record.get('r'))
                m = parser._to_dict(record.get('m'))
                
                if n and isinstance(n, dict):
                    n_id = n.get('id')
                    if n_id and n_id not in processed_node_ids:
                        nodes.add((str(n_id), f"{n.get('type', '')}: {n.get('name', '')}"))
                        processed_node_ids.add(n_id)
                if m and isinstance(m, dict):
                    m_id = m.get('id')
                    if m_id and m_id not in processed_node_ids:
                        nodes.add((str(m_id), f"{m.get('type', '')}: {m.get('name', '')}"))
                        processed_node_ids.add(m_id)
                if r and isinstance(r, dict) and n and m:
                    r_id = r.get('id')
                    if r_id and r_id not in processed_edge_ids:
                        edges.append((str(n.get('id')), str(m.get('id')), r.get('type', '')))
                        processed_edge_ids.add(r_id)

        if not nodes and not edges:
            return ""

        mermaid_str = "graph TD;\n"
        for node_id, node_label in nodes:
            # Escapar caracteres especiales para Mermaid
            safe_label = node_label.replace('"', '#quot;')
            mermaid_str += f'    {node_id}["{safe_label}"];\n'
        
        for start, end, label in edges:
            if start and end:
                mermaid_str += f"    {start} -- {label} --> {end};\n"

        return mermaid_str
