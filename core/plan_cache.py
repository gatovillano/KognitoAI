"""
Agentic Plan Caching y Memoria Experiencial de Trayectorias (P4).

Módulo desacoplado para extraer, normalizar, almacenar y recuperar plantillas
estructuradas de planes (`PlanTemplate`) a partir de trayectorias multi-herramienta
exitosas en `NativeAgentRunner`:
- Aislamiento multi-tenant estricto por `(account_id, workspace_id or "personal")`.
- Cero fuga de secretos: solo conserva `tool_name` + `arg_keys` (nunca valores
  literales de argumentos) y sanitiza texto con `redact_secrets`.
- Store pluggable *fail-open* con Redis opcional (timeout estricto <=50ms) +
  caché en memoria LRU acotada por tenant.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import unicodedata
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

logger = logging.getLogger(__name__)

_REDIS_TIMEOUT_SECONDS = 0.05  # <= 50ms fail-open
_KEY_PREFIX = "kognito:plan_cache:v1"

_STOPWORDS = {
    # Español
    "que", "los", "las", "una", "uno", "unos", "unas", "para", "por", "con", "sin",
    "del", "como", "pero", "mas", "más", "sus", "este", "esta", "estos", "estas",
    "ese", "esa", "esos", "esas", "todo", "toda", "todos", "todas", "sobre", "entre",
    "desde", "hasta", "donde", "cuando", "quien", "cual", "porque", "tambien", "solo",
    "muy", "aqui", "alli", "ahora", "antes", "despues", "favor", "puedes", "quiero",
    "necesito", "ayuda", "hola", "gracias", "hacer", "dame", "dime", "busca",
    # Inglés
    "the", "and", "for", "with", "that", "this", "from", "have", "has", "had",
    "are", "was", "were", "will", "would", "could", "should", "can", "into",
    "about", "what", "when", "where", "which", "who", "how", "why", "please",
    "help", "want", "need", "make", "give", "find", "show", "get", "all", "any",
}

_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_FALLBACK_SECRET_RE = re.compile(
    r"(?i)(?:sk-[a-zA-Z0-9_\-]{8,}|(?:api[_-]?key|token|password|secret)\s*[:=]\s*\S+)"
)


def _safe_redact(text: str) -> str:
    if not text:
        return ""
    try:
        from core.skill_manager import redact_secrets

        redacted = redact_secrets(text)
    except Exception:
        redacted = text
    return _FALLBACK_SECRET_RE.sub("[REDACTED]", str(redacted))


def _normalize_workspace(workspace_id: Optional[str]) -> str:
    ws = str(workspace_id or "").strip()
    return ws if ws else "personal"


def extract_intent_keywords(text: str, max_keywords: int = 15) -> List[str]:
    """Normaliza acentos (NFKD), elimina stopwords ES/EN y extrae hasta 15 keywords."""
    if not text:
        return []
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_text = "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()
    tokens = _TOKEN_RE.findall(ascii_text)

    seen = set()
    keywords: List[str] = []
    for tok in tokens:
        if len(tok) < 3 or tok in _STOPWORDS or tok.isdigit():
            continue
        if tok not in seen:
            seen.add(tok)
            keywords.append(tok)
            if len(keywords) >= max_keywords:
                break
    return keywords


@dataclass
class PlanStep:
    step_index: int
    tool_name: str
    arg_keys: List[str] = field(default_factory=list)
    parallel_group: int = 0
    succeeded: bool = True


@dataclass
class PlanTemplate:
    plan_id: str
    account_id: str
    workspace_id: str
    intent_summary: str
    keywords: List[str]
    steps: List[PlanStep]
    pitfalls_avoided: List[str] = field(default_factory=list)
    success_count: int = 1
    avg_loops: float = 1.0
    created_at: str = ""
    last_used_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "PlanTemplate":
        steps = [
            PlanStep(**s) if isinstance(s, dict) else s
            for s in (data.get("steps") or [])
        ]
        return cls(
            plan_id=str(data["plan_id"]),
            account_id=str(data["account_id"]),
            workspace_id=str(data.get("workspace_id") or "personal"),
            intent_summary=str(data.get("intent_summary") or ""),
            keywords=list(data.get("keywords") or []),
            steps=steps,
            pitfalls_avoided=list(data.get("pitfalls_avoided") or []),
            success_count=int(data.get("success_count", 1)),
            avg_loops=float(data.get("avg_loops", 1.0)),
            created_at=str(data.get("created_at") or ""),
            last_used_at=str(data.get("last_used_at") or ""),
        )


@dataclass
class PlanMatch:
    template: PlanTemplate
    score: float
    matched_keywords: List[str]


def _is_tool_error(content: Any) -> bool:
    if content is None:
        return False
    txt = content if isinstance(content, str) else str(content)
    low = txt.strip().lower()
    return (
        low.startswith("error")
        or low.startswith("❌")
        or low.startswith("exception")
        or "traceback (most recent call last)" in low
    )


def extract_plan_template_from_messages(
    user_message: str,
    turn_messages: Sequence[BaseMessage],
    account_id: Optional[str],
    workspace_id: Optional[str],
    loops_used: int,
    min_tool_steps: int = 2,
) -> Optional[PlanTemplate]:
    """
    Extrae determinísticamente una `PlanTemplate` a partir de los mensajes de un turno
    exitoso. Conserva solo `tool_name` y `sorted(arg_keys)` (nunca valores literales).
    """
    if not account_id or not str(account_id).strip():
        return None

    ws_key = _normalize_workspace(workspace_id)
    tool_msg_by_id: Dict[str, ToolMessage] = {}
    for msg in turn_messages:
        if isinstance(msg, ToolMessage):
            tcid = str(getattr(msg, "tool_call_id", "") or "")
            if tcid:
                tool_msg_by_id[tcid] = msg

    steps: List[PlanStep] = []
    failed_notes: List[Tuple[int, str]] = []
    parallel_group = 0
    step_index = 0
    succeeded_count = 0

    for msg in turn_messages:
        if not (isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None)):
            continue
        parallel_group += 1
        for tc in msg.tool_calls:
            if not isinstance(tc, dict):
                continue
            tool_name = str(tc.get("name") or "").strip()
            if not tool_name:
                continue
            args = tc.get("args")
            arg_keys = sorted(str(k) for k in args.keys()) if isinstance(args, dict) else []
            tc_id = str(tc.get("id") or "")
            t_msg = tool_msg_by_id.get(tc_id)
            err = _is_tool_error(t_msg.content) if t_msg is not None else False
            succeeded = not err

            step_index += 1
            steps.append(
                PlanStep(
                    step_index=step_index,
                    tool_name=tool_name,
                    arg_keys=arg_keys,
                    parallel_group=parallel_group,
                    succeeded=succeeded,
                )
            )
            if succeeded:
                succeeded_count += 1
            else:
                raw_err = str(getattr(t_msg, "content", "") or "")[:140].replace("\n", " ").strip()
                failed_notes.append((step_index, f"Evitar error en `{tool_name}`: {_safe_redact(raw_err)}"))

    if succeeded_count < max(1, int(min_tool_steps)):
        return None

    # Solo registrar pitfalls que fueron superados por pasos exitosos posteriores
    last_success_idx = max((s.step_index for s in steps if s.succeeded), default=0)
    pitfalls_avoided = [note for idx, note in failed_notes if idx < last_success_idx][:3]

    keywords = extract_intent_keywords(user_message)
    if not keywords:
        return None

    tool_seq = "->".join(s.tool_name for s in steps if s.succeeded)
    plan_id = hashlib.sha256(
        f"{account_id}|{ws_key}|{tool_seq}".encode("utf-8")
    ).hexdigest()[:16]

    now_iso = datetime.now(timezone.utc).isoformat()
    intent_summary = _safe_redact(user_message.strip())[:180]

    return PlanTemplate(
        plan_id=plan_id,
        account_id=str(account_id),
        workspace_id=ws_key,
        intent_summary=intent_summary,
        keywords=keywords,
        steps=steps,
        pitfalls_avoided=pitfalls_avoided,
        success_count=1,
        avg_loops=float(max(1, loops_used)),
        created_at=now_iso,
        last_used_at=now_iso,
    )


def score_plan_match(
    query_keywords: Sequence[str],
    template: PlanTemplate,
) -> Tuple[float, List[str]]:
    """Calcula similitud compuesta `[0.0, 1.0]` entre keywords de consulta y plantilla."""
    q_set = set(query_keywords)
    t_set = set(template.keywords)
    if not q_set or not t_set:
        return 0.0, []

    inter = q_set & t_set
    if not inter:
        return 0.0, []

    union = q_set | t_set
    jaccard = len(inter) / len(union)
    query_coverage = len(inter) / len(q_set)
    repeat_bonus = min(0.05, 0.01 * max(0, template.success_count - 1))
    score = min(1.0, (0.5 * jaccard) + (0.5 * query_coverage) + repeat_bonus)
    matched = [k for k in query_keywords if k in inter]
    return round(score, 4), matched


class AgenticPlanCache:
    """
    Caché de plantillas de planes particionada por `(account_id, workspace_id)`
    con backend Redis opcional (*fail-open* <=50ms) + fallback LRU en memoria.
    """

    def __init__(
        self,
        *,
        redis_client: Optional[Any] = None,
        ttl_seconds: int = 604800,
        max_plans_per_tenant: int = 50,
        redis_timeout_seconds: float = _REDIS_TIMEOUT_SECONDS,
    ) -> None:
        self._redis_client = redis_client
        self._redis_init_attempted = redis_client is not None
        self.ttl_seconds = max(60, int(ttl_seconds))
        self.max_plans_per_tenant = max(1, int(max_plans_per_tenant))
        self.redis_timeout_seconds = float(redis_timeout_seconds)
        self._local_store: Dict[Tuple[str, str], "OrderedDict[str, PlanTemplate]"] = {}

    def _tenant_key(self, account_id: str, workspace_id: Optional[str]) -> Tuple[str, str]:
        return (str(account_id), _normalize_workspace(workspace_id))

    def _redis_key(self, account_id: str, workspace_id: Optional[str]) -> str:
        acc, ws = self._tenant_key(account_id, workspace_id)
        return f"{_KEY_PREFIX}:{acc}:{ws}"

    def _get_redis_client(self) -> Optional[Any]:
        if self._redis_init_attempted:
            return self._redis_client
        self._redis_init_attempted = True
        redis_url = os.getenv("REDIS_URL")
        if not redis_url:
            return None
        try:
            import redis.asyncio as aioredis  # type: ignore[import-not-found]

            self._redis_client = aioredis.from_url(
                redis_url,
                encoding="utf-8",
                decode_responses=True,
                socket_connect_timeout=self.redis_timeout_seconds,
                socket_timeout=self.redis_timeout_seconds,
                retry_on_timeout=False,
            )
        except Exception as exc:
            logger.debug(f"PlanCache: Redis no disponible, usando solo memoria local ({exc})")
            self._redis_client = None
        return self._redis_client

    async def _load_tenant_plans(
        self,
        account_id: str,
        workspace_id: Optional[str],
    ) -> "OrderedDict[str, PlanTemplate]":
        t_key = self._tenant_key(account_id, workspace_id)
        local = self._local_store.get(t_key)
        if local is not None:
            return local

        # Intentar hidratar desde Redis (fail-open <= 50ms)
        client = self._get_redis_client()
        loaded: "OrderedDict[str, PlanTemplate]" = OrderedDict()
        if client is not None:
            try:
                raw = await asyncio.wait_for(
                    client.get(self._redis_key(account_id, workspace_id)),
                    timeout=self.redis_timeout_seconds,
                )
                if raw:
                    if isinstance(raw, bytes):
                        raw = raw.decode("utf-8", errors="ignore")
                    items = json.loads(raw)
                    if isinstance(items, list):
                        for item in items[-self.max_plans_per_tenant :]:
                            tpl = PlanTemplate.from_dict(item)
                            loaded[tpl.plan_id] = tpl
            except Exception as exc:
                logger.debug(f"PlanCache Redis GET fail-open: {exc}")

        self._local_store[t_key] = loaded
        return loaded

    async def _save_tenant_plans(
        self,
        account_id: str,
        workspace_id: Optional[str],
        plans: "OrderedDict[str, PlanTemplate]",
    ) -> None:
        t_key = self._tenant_key(account_id, workspace_id)
        while len(plans) > self.max_plans_per_tenant:
            plans.popitem(last=False)
        self._local_store[t_key] = plans

        client = self._get_redis_client()
        if client is not None:
            try:
                payload = json.dumps([p.to_dict() for p in plans.values()], ensure_ascii=False)
                await asyncio.wait_for(
                    client.set(self._redis_key(account_id, workspace_id), payload, ex=self.ttl_seconds),
                    timeout=self.redis_timeout_seconds,
                )
            except Exception as exc:
                logger.debug(f"PlanCache Redis SET fail-open: {exc}")

    async def record_trajectory(
        self,
        *,
        user_message: str,
        turn_messages: Sequence[BaseMessage],
        account_id: Optional[str],
        workspace_id: Optional[str] = None,
        loops_used: int = 1,
        min_tool_steps: int = 2,
    ) -> Optional[PlanTemplate]:
        """Extrae y almacena/fusiona una plantilla de plan desde la trayectoria del turno."""
        if not account_id:
            return None

        template = extract_plan_template_from_messages(
            user_message=user_message,
            turn_messages=turn_messages,
            account_id=account_id,
            workspace_id=workspace_id,
            loops_used=loops_used,
            min_tool_steps=min_tool_steps,
        )
        if template is None:
            return None

        plans = await self._load_tenant_plans(account_id, workspace_id)
        existing = plans.get(template.plan_id)
        if existing is not None:
            total_uses = existing.success_count + 1
            merged_avg = ((existing.avg_loops * existing.success_count) + template.avg_loops) / total_uses
            merged_keywords = list(dict.fromkeys([*existing.keywords, *template.keywords]))[:15]
            merged_pitfalls = list(dict.fromkeys([*existing.pitfalls_avoided, *template.pitfalls_avoided]))[:3]
            existing.success_count = total_uses
            existing.avg_loops = round(merged_avg, 2)
            existing.keywords = merged_keywords
            existing.pitfalls_avoided = merged_pitfalls
            existing.last_used_at = template.last_used_at
            plans.move_to_end(existing.plan_id)
            result = existing
        else:
            plans[template.plan_id] = template
            plans.move_to_end(template.plan_id)
            result = template

        await self._save_tenant_plans(account_id, workspace_id, plans)
        return result

    async def find_best_plan(
        self,
        query: str,
        account_id: Optional[str],
        workspace_id: Optional[str] = None,
        *,
        min_score: float = 0.45,
    ) -> Optional[PlanMatch]:
        """Busca la mejor plantilla coincidente dentro del mismo `(account_id, workspace_id)`."""
        if not account_id or not query or not query.strip():
            return None

        query_keywords = extract_intent_keywords(query)
        if not query_keywords:
            return None

        plans = await self._load_tenant_plans(account_id, workspace_id)
        if not plans:
            return None

        best_match: Optional[PlanMatch] = None
        for tpl in plans.values():
            score, matched = score_plan_match(query_keywords, tpl)
            if score >= min_score and (best_match is None or score > best_match.score):
                best_match = PlanMatch(template=tpl, score=score, matched_keywords=matched)

        if best_match is not None:
            plans.move_to_end(best_match.template.plan_id)
        return best_match

    def format_plan_hint(self, match: PlanMatch, max_chars: int = 900) -> str:
        """Formatea una guía compacta orientativa lista para inyectar en el contexto del turno."""
        tpl = match.template
        lines = [
            "[PLAN DE REFERENCIA CACHEADO]",
            (
                f"En un turno previo similar (éxitos={tpl.success_count}, score={match.score:.2f}), "
                "esta secuencia de herramientas resolvió la tarea. Úsala solo como guía orientativa: "
                "verifica y adapta los pasos al contexto actual del usuario."
            ),
            "Secuencia sugerida:",
        ]
        for st in tpl.steps:
            if not st.succeeded:
                continue
            args_str = f"({', '.join(st.arg_keys)})" if st.arg_keys else "()"
            lines.append(f"  {st.step_index}. {st.tool_name}{args_str}")

        if tpl.pitfalls_avoided:
            lines.append("Errores previos a evitar:")
            for pitfall in tpl.pitfalls_avoided:
                lines.append(f"  - {pitfall}")

        text = "\n".join(lines)
        if len(text) > max_chars:
            text = text[: max_chars - 3].rstrip() + "..."
        return text


_PLAN_CACHE_SINGLETON: Optional[AgenticPlanCache] = None


def get_plan_cache() -> AgenticPlanCache:
    """Retorna el singleton global de `AgenticPlanCache` configurado desde `settings`."""
    global _PLAN_CACHE_SINGLETON
    if _PLAN_CACHE_SINGLETON is None:
        from core.config import settings

        _PLAN_CACHE_SINGLETON = AgenticPlanCache(
            ttl_seconds=getattr(settings, "plan_cache_ttl_seconds", 604800),
            max_plans_per_tenant=getattr(settings, "plan_cache_max_plans_per_tenant", 50),
        )
    return _PLAN_CACHE_SINGLETON
