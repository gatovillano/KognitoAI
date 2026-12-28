"""
Sistema de revisión y corrección de calidad de entidades en el grafo de conocimiento.
Identifica y corrige entidades mal clasificadas usando múltiples estrategias.
"""

import logging
from typing import List, Dict, Any, Optional, Tuple
import re
from datetime import datetime

logger = logging.getLogger(__name__)

class EntityQualityReviewer:
    """
    Revisor de calidad que identifica y corrige entidades mal clasificadas.
    
    Estrategias:
    1. Validación por patrones (regex)
    2. Validación contextual (LLM)
    3. Validación por listas conocidas
    4. Validación por frecuencia y co-ocurrencia
    """
    
    def __init__(self, graph_db=None, llm=None):
        """
        Inicializa el revisor de calidad.
        
        Args:
            graph_db: Instancia de GraphDB
            llm: Instancia del LLM para validación contextual
        """
        self.graph_db = graph_db
        self.llm = llm
        self.correction_stats = {
            "reviewed": 0,
            "corrected": 0,
            "deleted": 0,
            "merged": 0
        }
        
        # Patrones para validación
        self._init_validation_patterns()
        
        logger.info("✅ EntityQualityReviewer inicializado")
    
    def _init_validation_patterns(self):
        """Inicializa patrones de validación para diferentes tipos de entidades."""
        
        # Patrones que NO son organizaciones
        self.non_org_patterns = [
            r'^(el|la|los|las|un|una|unos|unas)\s+',  # Artículos
            r'^(de|del|en|con|por|para|desde|hasta)\s+',  # Preposiciones
            r'^\d+$',  # Solo números
            r'^[a-z]+$',  # Solo minúsculas (probablemente conceptos)
            r'^(año|años|día|días|mes|meses|hora|horas|minuto|minutos)$',  # Tiempo
            r'^(grande|pequeño|nuevo|viejo|bueno|malo|alto|bajo)$',  # Adjetivos
        ]
        
        # Patrones que NO son personas
        self.non_person_patterns = [
            r'^\d+$',  # Solo números
            r'^[A-Z]+$',  # Solo mayúsculas (probablemente siglas)
            r'^(sistema|proceso|método|técnica|tecnología|algoritmo)$',  # Conceptos técnicos
            r'^(año|años|día|días|mes|meses)$',  # Tiempo
            r'(\.com|\.org|\.net|\.edu|www\.)' # URLs/dominios
        ]
        
        # Patrones que NO son ubicaciones
        self.non_location_patterns = [
            r'^\d+$',  # Solo números
            r'^[a-z]+$',  # Solo minúsculas
            r'^(sistema|proceso|método|técnica|tecnología)$',  # Conceptos técnicos
            r'^(Dr\.|Prof\.|Sr\.|Sra\.).*',  # Títulos de personas
        ]
        
        # Palabras comunes que no son entidades
        self.common_non_entities = {
            'sistema', 'proceso', 'método', 'técnica', 'tecnología', 'algoritmo',
            'datos', 'información', 'análisis', 'estudio', 'investigación',
            'resultado', 'conclusión', 'objetivo', 'meta', 'propósito',
            'ejemplo', 'caso', 'situación', 'problema', 'solución',
            'año', 'años', 'día', 'días', 'mes', 'meses', 'hora', 'horas'
        }
    
    async def review_all_entities(self, workspace_id: Optional[str] = None, account_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Revisa todas las entidades en el grafo y sugiere correcciones.
        
        Args:
            workspace_id: ID del workspace (opcional)
            account_id: ID de la cuenta (obligatorio para aislamiento)
            
        Returns:
            Dict con estadísticas y sugerencias de corrección
        """
        try:
            logger.info(f"🔍 Iniciando revisión completa de entidades para cuenta: {account_id}...")
            
            # 1. Obtener todas las entidades
            entities = await self._get_all_entities(workspace_id, account_id)
            logger.info(f"📊 Revisando {len(entities)} entidades")
            
            # 2. Revisar cada tipo de entidad
            review_results = {
                "total_entities": len(entities),
                "corrections": [],
                "deletions": [],
                "merges": [],
                "statistics": {}
            }
            
            # Agrupar por tipo
            entities_by_type = {}
            for entity in entities:
                entity_type = entity.get("type", "UNKNOWN")
                if entity_type not in entities_by_type:
                    entities_by_type[entity_type] = []
                entities_by_type[entity_type].append(entity)
            
            # 3. Revisar cada tipo
            for entity_type, type_entities in entities_by_type.items():
                logger.info(f"🔍 Revisando {len(type_entities)} entidades de tipo {entity_type}")
                
                type_results = await self._review_entities_by_type(entity_type, type_entities)
                
                review_results["corrections"].extend(type_results["corrections"])
                review_results["deletions"].extend(type_results["deletions"])
                review_results["merges"].extend(type_results["merges"])
                review_results["statistics"][entity_type] = type_results["stats"]
            
            # 4. Generar resumen
            review_results["summary"] = self._generate_review_summary(review_results)
            
            logger.info(f"✅ Revisión completada: {len(review_results['corrections'])} correcciones sugeridas")
            
            return review_results
            
        except Exception as e:
            logger.error(f"❌ Error en revisión de entidades: {e}")
            raise
    
    async def _get_all_entities(self, workspace_id: Optional[str] = None, account_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Obtiene todas las entidades del grafo filtradas por usuario y workspace."""
        
        # Construir filtros de aislamiento
        where_clauses = []
        params = {}
        
        if account_id:
            where_clauses.append("n.account_id = $account_id")
            params["account_id"] = account_id
            
        if workspace_id:
            if workspace_id == "global_context" or not workspace_id:
                where_clauses.append("(n.workspace_id IS NULL OR n.workspace_id = '')")
            else:
                where_clauses.append("n.workspace_id = $workspace_id")
                params["workspace_id"] = workspace_id
        
        where_str = " WHERE " + " AND ".join(where_clauses) if where_clauses else ""
        
        query = f"""
        MATCH (n:Entity)
        {where_str}
        RETURN n.id as id, n.name as name, n.type as type, 
               n.description as description, n.confidence as confidence,
               n.source as source, n.extraction_method as extraction_method,
               labels(n) as labels
        ORDER BY n.type, n.name
        """
        
        result = await self.graph_db.execute_query(query, params)
        return result
    
    async def _review_entities_by_type(self, entity_type: str, entities: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Revisa entidades de un tipo específico."""
        
        results = {
            "corrections": [],
            "deletions": [],
            "merges": [],
            "stats": {
                "total": len(entities),
                "valid": 0,
                "invalid": 0,
                "duplicates": 0
            }
        }
        
        # 1. Validación por patrones
        for entity in entities:
            pattern_result = self._validate_entity_by_patterns(entity_type, entity)
            
            if pattern_result["action"] == "correct":
                results["corrections"].append(pattern_result)
                results["stats"]["invalid"] += 1
            elif pattern_result["action"] == "delete":
                results["deletions"].append(pattern_result)
                results["stats"]["invalid"] += 1
            else:
                results["stats"]["valid"] += 1
        
        # 2. Detectar duplicados
        duplicates = self._find_duplicate_entities(entities)
        for duplicate_group in duplicates:
            merge_suggestion = {
                "action": "merge",
                "entities": duplicate_group,
                "reason": "Entidades duplicadas o muy similares",
                "suggested_name": duplicate_group[0]["name"],  # Usar el primero como base
                "confidence": "high"
            }
            results["merges"].append(merge_suggestion)
            results["stats"]["duplicates"] += len(duplicate_group) - 1
        
        return results
    
    def _validate_entity_by_patterns(self, entity_type: str, entity: Dict[str, Any]) -> Dict[str, Any]:
        """Valida una entidad usando patrones regex."""
        
        # Asegurar que name sea un string, incluso si es None en Neo4j
        raw_name = entity.get("name")
        if raw_name is None:
            # Si no hay name, buscar en title o description como fallback para evitar descartar falsos negativos
            raw_name = entity.get("title") or entity.get("description") or ""
            
        name = str(raw_name).strip()
        
        # Validación básica
        if not name or len(name) < 2:
            return {
                "action": "delete",
                "entity": entity,
                "reason": "Nombre muy corto o vacío",
                "confidence": "high"
            }
        
        # Validar según el tipo
        if entity_type == "ORG":
            return self._validate_organization(entity)
        elif entity_type == "PER":
            return self._validate_person(entity)
        elif entity_type == "LOC":
            return self._validate_location(entity)
        else:
            return self._validate_generic_entity(entity)
    
    def _validate_organization(self, entity: Dict[str, Any]) -> Dict[str, Any]:
        """Valida si una entidad es realmente una organización."""
        
        name = str(entity.get("name") or "").strip().lower()
        
        # Verificar patrones que NO son organizaciones
        for pattern in self.non_org_patterns:
            if re.match(pattern, name, re.IGNORECASE):
                return {
                    "action": "correct",
                    "entity": entity,
                    "suggested_type": "CONCEPT",
                    "reason": f"No parece ser una organización: '{name}'",
                    "confidence": "high"
                }
        
        # Verificar palabras comunes
        if name in self.common_non_entities:
            return {
                "action": "correct",
                "entity": entity,
                "suggested_type": "CONCEPT",
                "reason": f"Palabra común, no organización: '{name}'",
                "confidence": "high"
            }
        
        return {"action": "keep", "entity": entity}
    
    def _validate_person(self, entity: Dict[str, Any]) -> Dict[str, Any]:
        """Valida si una entidad es realmente una persona."""
        
        name = str(entity.get("name") or "").strip().lower()
        
        # Verificar patrones que NO son personas
        for pattern in self.non_person_patterns:
            if re.match(pattern, name, re.IGNORECASE):
                return {
                    "action": "correct",
                    "entity": entity,
                    "suggested_type": "CONCEPT",
                    "reason": f"No parece ser una persona: '{name}'",
                    "confidence": "high"
                }
        
        # Verificar palabras comunes
        if name in self.common_non_entities:
            return {
                "action": "correct",
                "entity": entity,
                "suggested_type": "CONCEPT",
                "reason": f"Palabra común, no persona: '{name}'",
                "confidence": "high"
            }
        
        return {"action": "keep", "entity": entity}
    
    def _validate_location(self, entity: Dict[str, Any]) -> Dict[str, Any]:
        """Valida si una entidad es realmente una ubicación."""
        
        name = str(entity.get("name") or "").strip().lower()
        
        # Verificar patrones que NO son ubicaciones
        for pattern in self.non_location_patterns:
            if re.match(pattern, name, re.IGNORECASE):
                return {
                    "action": "correct",
                    "entity": entity,
                    "suggested_type": "CONCEPT",
                    "reason": f"No parece ser una ubicación: '{name}'",
                    "confidence": "high"
                }
        
        # Verificar palabras comunes
        if name in self.common_non_entities:
            return {
                "action": "correct",
                "entity": entity,
                "suggested_type": "CONCEPT",
                "reason": f"Palabra común, no ubicación: '{name}'",
                "confidence": "high"
            }
        
        return {"action": "keep", "entity": entity}
    
    def _validate_generic_entity(self, entity: Dict[str, Any]) -> Dict[str, Any]:
        """Validación genérica para otros tipos de entidades."""
        
        name = str(entity.get("name") or "").strip().lower()
        
        # Verificar si es muy corto
        if len(name) < 3:
            return {
                "action": "delete",
                "entity": entity,
                "reason": f"Nombre muy corto: '{name}'",
                "confidence": "medium"
            }
        
        return {"action": "keep", "entity": entity}
    
    _NAME_STOPWORDS = {"ai", "de", "del", "la", "el", "los", "las", "the", "of", "inc", "sa", "llc"}
    _MAX_MERGE_GROUP = 8

    @classmethod
    def _canonical_tokens(cls, name: str) -> List[str]:
        """Normaliza un nombre: sin acentos, minúsculas, sin puntuación ni stopwords."""
        import unicodedata
        folded = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode()
        tokens = re.sub(r"[^a-z0-9]+", " ", folded.lower()).split()
        kept = [t for t in tokens if t not in cls._NAME_STOPWORDS]
        return kept or tokens

    @staticmethod
    def _make_key(tokens: List[str]) -> str:
        """Clave insensible al orden de palabras y al sufijo 'ai' pegado (KognitoAI == Kognito)."""
        key = "".join(sorted(tokens))
        return key[:-2] if len(key) > 5 and key.endswith("ai") else key

    def _find_duplicate_entities(self, entities: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
        """Agrupa entidades duplicadas del mismo tipo (union-find sobre pares similares)."""
        n = len(entities)
        tokens = [self._canonical_tokens(e.get("name")) for e in entities]
        keys = [self._make_key(t) for t in tokens]
        parent = list(range(n))

        def find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        # Bloqueo por prefijo para evitar O(n²) completo
        blocks: Dict[str, List[int]] = {}
        for i, k in enumerate(keys):
            if k:
                blocks.setdefault(k[:3], []).append(i)

        for idxs in blocks.values():
            for x in range(len(idxs)):
                i = idxs[x]
                for y in range(x + 1, len(idxs)):
                    j = idxs[y]
                    if find(i) != find(j) and self._are_duplicates_keys(keys[i], keys[j], tokens[i], tokens[j]):
                        parent[find(j)] = find(i)

        groups: Dict[int, List[Dict[str, Any]]] = {}
        for i in range(n):
            groups.setdefault(find(i), []).append(entities[i])
        return [g for g in groups.values() if 1 < len(g) <= self._MAX_MERGE_GROUP]

    @staticmethod
    def _are_duplicates_keys(k1: str, k2: str, t1: List[str], t2: List[str]) -> bool:
        if k1 == k2:
            return True
        if len(k1) >= 5 and len(k2) >= 5:
            import difflib
            if difflib.SequenceMatcher(None, k1, k2).ratio() >= 0.92:
                return True
        if len(t1) >= 2 and len(t2) >= 2:
            s1, s2 = set(t1), set(t2)
            return len(s1 & s2) / len(s1 | s2) >= 0.8
        return False

    def _are_duplicates(self, name1: str, name2: str) -> bool:
        """Compatibilidad: determina si dos nombres representan la misma entidad."""
        t1, t2 = self._canonical_tokens(name1), self._canonical_tokens(name2)
        return self._are_duplicates_keys(self._make_key(t1), self._make_key(t2), t1, t2)

    def _generate_review_summary(self, results: Dict[str, Any]) -> Dict[str, Any]:
        """Genera un resumen de la revisión."""
        
        total_corrections = len(results["corrections"])
        total_deletions = len(results["deletions"])
        total_merges = len(results["merges"])
        total_entities = results["total_entities"]
        
        return {
            "total_entities": total_entities,
            "issues_found": total_corrections + total_deletions + total_merges,
            "corrections_needed": total_corrections,
            "deletions_needed": total_deletions,
            "merges_needed": total_merges,
            "quality_score": max(0, 100 - ((total_corrections + total_deletions) / total_entities * 100)) if total_entities > 0 else 0,
            "recommendations": self._generate_recommendations(results)
        }
    
    def _generate_recommendations(self, results: Dict[str, Any]) -> List[str]:
        """Genera recomendaciones basadas en los resultados."""
        
        recommendations = []
        
        if len(results["corrections"]) > 0:
            recommendations.append(f"Corregir {len(results['corrections'])} entidades mal clasificadas")
        
        if len(results["deletions"]) > 0:
            recommendations.append(f"Eliminar {len(results['deletions'])} entidades inválidas")
        
        if len(results["merges"]) > 0:
            recommendations.append(f"Fusionar {len(results['merges'])} grupos de entidades duplicadas")
        
        # Análisis por tipo
        for entity_type, stats in results["statistics"].items():
            if stats["invalid"] > stats["valid"] * 0.3:  # Más del 30% inválidas
                recommendations.append(f"Revisar extracción de entidades tipo {entity_type} (alta tasa de error)")
        
        return recommendations

    async def apply_corrections(self, corrections: List[Dict[str, Any]], auto_apply: bool = False, account_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Aplica las correcciones sugeridas al grafo.

        Args:
            corrections: Lista de correcciones a aplicar
            auto_apply: Si aplicar automáticamente sin confirmación
            account_id: ID de la cuenta para validación de propiedad

        Returns:
            Dict con resultados de la aplicación
        """
        try:
            logger.info(f"🔧 Aplicando {len(corrections)} correcciones para cuenta: {account_id}...")

            results = {
                "applied": 0,
                "failed": 0,
                "skipped": 0,
                "details": []
            }

            for correction in corrections:
                try:
                    action = correction.get("action")

                    if action == "correct":
                        success = await self._apply_type_correction(correction, account_id)
                    elif action == "delete":
                        success = await self._apply_deletion(correction, account_id)
                    elif action == "merge":
                        success = await self._apply_merge(correction, account_id)
                    else:
                        success = False
                        logger.warning(f"⚠️ Acción desconocida: {action}")

                    if success:
                        results["applied"] += 1
                        results["details"].append({
                            "action": action,
                            "status": "success",
                            "entity": correction.get("entity", {}).get("name", "unknown")
                        })
                    else:
                        results["failed"] += 1
                        results["details"].append({
                            "action": action,
                            "status": "failed",
                            "entity": correction.get("entity", {}).get("name", "unknown")
                        })

                except Exception as e:
                    logger.error(f"❌ Error aplicando corrección: {e}")
                    results["failed"] += 1

            logger.info(f"✅ Correcciones aplicadas: {results['applied']} exitosas, {results['failed']} fallidas")

            return results

        except Exception as e:
            logger.error(f"❌ Error aplicando correcciones: {e}")
            raise

    async def _apply_type_correction(self, correction: Dict[str, Any], account_id: Optional[str] = None) -> bool:
        """Aplica una corrección de tipo de entidad."""

        try:
            entity = correction["entity"]
            new_type = correction["suggested_type"]
            entity_id = entity.get("id")

            if not entity_id:
                return False

            # Query para cambiar el tipo y label, filtrando por account_id
            query = f"""
            MATCH (n {{id: $entity_id}})
            WHERE n.account_id = $account_id
            REMOVE n:`{entity.get("type", "Entity")}`
            SET n:`{new_type}`
            SET n.type = $new_type
            SET n.corrected_at = $timestamp
            SET n.correction_reason = $reason
            RETURN n.name as name
            """

            result = await self.graph_db.execute_query(query, {
                "entity_id": entity_id,
                "account_id": account_id,
                "new_type": new_type,
                "timestamp": datetime.now().isoformat(),
                "reason": correction.get("reason", "")
            })

            return len(result) > 0

        except Exception as e:
            logger.error(f"❌ Error corrigiendo tipo de entidad: {e}")
            return False

    async def _apply_deletion(self, correction: Dict[str, Any], account_id: Optional[str] = None) -> bool:
        """Aplica una eliminación de entidad."""

        try:
            entity = correction["entity"]
            entity_id = entity.get("id")

            if not entity_id:
                return False

            # Query para eliminar la entidad y sus relaciones, filtrando por account_id
            query = """
            MATCH (n {id: $entity_id})
            WHERE n.account_id = $account_id
            DETACH DELETE n
            """

            await self.graph_db.execute_query(query, {"entity_id": entity_id, "account_id": account_id})

            return True

        except Exception as e:
            logger.error(f"❌ Error eliminando entidad: {e}")
            return False

    async def _apply_merge(self, correction: Dict[str, Any], account_id: Optional[str] = None) -> bool:
        """Fusiona entidades duplicadas preservando tipos de relación y registrando aliases."""
        try:
            entities = correction.get("entities") or []
            ids = [e.get("id") for e in entities if e.get("id")]
            if len(ids) < 2 or not account_id:
                return False

            # Canónico = el nodo con más relaciones
            rows = await self.graph_db.execute_query(
                """
                MATCH (n:Entity) WHERE n.id IN $ids AND n.account_id = $account_id
                RETURN n.id AS id, n.name AS name, size((n)--()) AS degree
                """,
                {"ids": ids, "account_id": account_id},
            )
            if len(rows) < 2:
                return False
            rows.sort(key=lambda r: r["degree"], reverse=True)
            main_id = rows[0]["id"]
            aliases = []

            for dup in rows[1:]:
                dup_id = dup["id"]
                for direction in ("out", "in"):
                    pattern = (
                        "(d:Entity {id: $dup_id, account_id: $account_id})-[r]->(o)"
                        if direction == "out"
                        else "(d:Entity {id: $dup_id, account_id: $account_id})<-[r]-(o)"
                    )
                    rels = await self.graph_db.execute_query(
                        f"MATCH {pattern} WHERE o.id <> $main_id AND o.id <> $dup_id "
                        "RETURN type(r) AS t, o.id AS oid, o.account_id AS oacc, properties(r) AS props",
                        {"dup_id": dup_id, "main_id": main_id, "account_id": account_id},
                    )
                    for rel in rels:
                        rel_type = rel["t"]
                        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", rel_type or ""):
                            continue
                        link = (
                            f"(m)-[nr:`{rel_type}`]->(o)" if direction == "out" else f"(o)-[nr:`{rel_type}`]->(m)"
                        )
                        await self.graph_db.execute_query(
                            f"""
                            MATCH (m:Entity {{id: $main_id, account_id: $account_id}})
                            MATCH (o {{id: $oid, account_id: $oacc}})
                            MERGE {link}
                            SET nr += $props
                            """,
                            {"main_id": main_id, "account_id": account_id,
                             "oid": rel["oid"], "oacc": rel["oacc"], "props": rel["props"] or {}},
                        )
                if dup.get("name"):
                    aliases.append(dup["name"])
                await self.graph_db.execute_query(
                    "MATCH (d:Entity {id: $dup_id, account_id: $account_id}) DETACH DELETE d",
                    {"dup_id": dup_id, "account_id": account_id},
                )

            await self.graph_db.execute_query(
                """
                MATCH (n:Entity {id: $main_id, account_id: $account_id})
                SET n.aliases = [a IN (coalesce(n.aliases, []) + $aliases) WHERE a <> n.name | a],
                    n.merged_at = $ts,
                    n.merged_count = coalesce(n.merged_count, 0) + $count
                """,
                {"main_id": main_id, "account_id": account_id, "aliases": aliases,
                 "ts": datetime.now().isoformat(), "count": len(rows) - 1},
            )
            return True
        except Exception as e:
            logger.error(f"❌ Error fusionando entidades: {e}")
            return False
