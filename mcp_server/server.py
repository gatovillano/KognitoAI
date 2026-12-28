"""
KognitoAI Model Context Protocol (MCP) Server.
Expone el ecosistema de herramientas, memorias, grafos de conocimiento
y habilidades de KognitoAI para que cualquier agente externo (Claude Desktop, Cursor,
Windsurf, Antigravity, Fito, etc.) pueda interactuar fluidamente con la plataforma.
"""

import sys
import os
import io
import json
import logging
import asyncio
import threading
from typing import Dict, Any, List, Optional

# Proteger fd 1 (stdout) exclusivamente para el transporte JSON-RPC de MCP.
# Redirigir fd 1 y sys.stdout hacia stderr antes de cualquier import de KognitoAI
# para que ningún print() ni librería C (PyMuPDF/fitz, GraphDB, etc.) corrompa
# el stream JSON-RPC ni cierre la conexión del cliente MCP.
_MCP_STDOUT_FD = os.dup(1)
os.dup2(2, 1)
sys.stdout = sys.stderr
_MCP_STDOUT_STREAM = io.TextIOWrapper(
    os.fdopen(_MCP_STDOUT_FD, "wb", buffering=0),
    encoding="utf-8",
    write_through=True,
)

# Asegurar path raíz del proyecto KognitoAI
ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from mcp.server.lowlevel import Server
from mcp.types import (
    Tool as MCPTool,
    TextContent,
    Resource,
    Prompt,
    PromptMessage,
    PromptArgument,
    GetPromptResult,
)
import mcp.server.stdio

from core.database import SessionLocal, Account

# Configurar logger exclusivamente hacia sys.stderr (stdio está reservado para JSON-RPC)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - [%(levelname)s] - %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("kognito_mcp_server")

# Default account_id de KognitoAI si no se especifica en env
DEFAULT_ACCOUNT_ID = os.environ.get("KOGNITO_ACCOUNT_ID", "5b8d59b0-69b7-4aa8-9bb0-bf07511222a6")
DEFAULT_WORKSPACE_ID = os.environ.get("KOGNITO_WORKSPACE_ID", None)

server = Server("kognito-ai")

# Cache global de herramientas cargadas
_cached_tools: Dict[str, Any] = {}
_tools_loaded = False
_loading_in_progress = False

# Alias duplicados o herramientas redundantes excluidas para mantener el catálogo
# compacto para clientes MCP con límite de herramientas eager (ej. Antigravity ~80)
# y garantizar que herramientas núcleo como contact_profile_manager queden expuestas.
EXCLUDED_TOOLS = {
    # Duplicados de What-If Oracle (se mantiene kai_what_if_oracle)
    "what-if-oracle",
    "what-if-statement",
    # Duplicados de DHDNA Profiler (se mantiene kai_dhdna_profiler)
    "cognitive-profiler",
    "dhdna-profiler",
    # Duplicados de Consciousness Council (se mantiene consciousness-council)
    "mind_council_skill",
    "kai_consciousness_council",
    "kai_consciousness_orchestrator",
    "claude_consciousness_orchestrator",
    # Red social Moltbook (6 herramientas)
    "moltbook_full_skill",
    "moltbook_feed",
    "moltbook_interact",
    "moltbook_publish",
    "moltbook_account",
    "moltbook_dashboard",
    # Generadores Pollinations duplicados (se mantiene generate_image_tool)
    "pollinations_batch_generate",
    "pollinations_generate_image",
    "pollinations_get_image_url",
    # Buscadores redundantes (se mantienen web_search y deep_research)
    "ddg_search_tool",
    "tavily_search_tool",
    "multi_query_search",
}

# Herramientas que deben viajar primero en tools/list. Algunos clientes MCP
# (p. ej. Antigravity) solo consumen las primeras ~80 herramientas eager y
# descartan el resto, por lo que las críticas deben quedar al inicio.
PRIORITY_TOOLS = [
    "terminal_executor",
    "kai_chat",
    "knowledge_search",
    "deep_research",
    "web_search",
]

TERMINAL_TOOL_NAME = "terminal_executor"

_TERMINAL_TOOL_DESCRIPTION = (
    "Ejecuta comandos de terminal (bash) en el servidor KognitoAI. "
    "Cada ejecución abre una terminal PTY interactiva en tiempo real y devuelve "
    "stdout, stderr y el código de retorno. Permite indicar 'cwd' para cambiar "
    "el directorio de trabajo. IMPORTANTE: ejecuta comandos en el SERVIDOR, no "
    "en la máquina local del usuario."
)


def _terminal_tool_definition() -> MCPTool:
    """Definición estática de terminal_executor para garantizar que siempre se exponga."""
    return MCPTool(
        name=TERMINAL_TOOL_NAME,
        description=_TERMINAL_TOOL_DESCRIPTION,
        inputSchema={
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": "El comando de terminal a ejecutar (bash).",
                },
                "timeout": {
                    "type": "integer",
                    "description": "Timeout en segundos (por defecto 60).",
                    "default": 60,
                },
                "cwd": {
                    "type": "string",
                    "description": "Directorio de trabajo desde donde ejecutar el comando.",
                },
            },
            "required": ["command"],
        },
    )


def _load_terminal_tool_fallback() -> Optional[Any]:
    """Instancia terminal_executor directamente si el cargador de skills aún no lo hizo."""
    try:
        from skills.user_global.terminal_executor_skill.scripts.terminal_executor_skill import (
            TerminalExecutor,
        )

        tool = TerminalExecutor(account_id=DEFAULT_ACCOUNT_ID)
        _cached_tools[TERMINAL_TOOL_NAME] = tool
        logger.info("terminal_executor instanciado por fallback (no estaba en caché).")
        return tool
    except Exception as e:
        logger.error(f"No se pudo instanciar terminal_executor por fallback: {e}", exc_info=True)
        return None


def _background_loader_worker(account_id: str, workspace_id: Optional[str]):
    """Carga las herramientas en un hilo independiente para NO bloquear el event loop de asyncio ni el handshake."""
    global _cached_tools, _tools_loaded, _loading_in_progress
    logger.info(f"Iniciando carga de herramientas KognitoAI en segundo plano para account_id: {account_id}...")
    try:
        # Importaciones diferidas dentro del hilo
        import asyncio
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        
        from core.skill_manager import get_skill_manager
        skill_manager = get_skill_manager()
        
        tools = loop.run_until_complete(skill_manager.load_skills(
            account_id=account_id,
            workspace_id=workspace_id,
        ))
        loop.close()

        seen = {}
        for t in tools:
            if t.name in EXCLUDED_TOOLS:
                continue
            if t.name not in seen:
                seen[t.name] = t

        _cached_tools.update(seen)
        _tools_loaded = True
        logger.info(f"✅ Carga en background completa: {len(_cached_tools)} herramientas KognitoAI disponibles.")
    except Exception as e:
        logger.error(f"❌ Error al cargar herramientas en segundo plano: {e}", exc_info=True)
    finally:
        _loading_in_progress = False


def trigger_background_loader():
    global _loading_in_progress
    if _tools_loaded or _loading_in_progress:
        return
    _loading_in_progress = True
    t = threading.Thread(
        target=_background_loader_worker,
        args=(DEFAULT_ACCOUNT_ID, DEFAULT_WORKSPACE_ID),
        daemon=True,
        name="KognitoToolLoader"
    )
    t.start()


def _sanitize_json_schema(schema: Dict[str, Any]) -> Dict[str, Any]:
    """Resuelve referencias $ref/$defs, simplifica anyOf nullable y elimina metadatos ruidosos."""
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}

    defs = schema.get("$defs") or schema.get("definitions") or {}

    def _resolve(node: Any, seen: set) -> Any:
        if isinstance(node, list):
            return [_resolve(item, seen) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node and isinstance(node["$ref"], str):
            ref = node["$ref"]
            ref_name = ref.rsplit("/", 1)[-1]
            if ref_name in defs and ref_name not in seen:
                return _resolve(defs[ref_name], seen | {ref_name})
            fallback = {k: _resolve(v, seen) for k, v in node.items() if k != "$ref"}
            fallback.setdefault("type", "object")
            return fallback

        # Simplificar anyOf nullable de Pydantic v2: [{"type": T, ...}, {"type": "null"}] -> {"type": T, ...}
        if "anyOf" in node and isinstance(node["anyOf"], list):
            non_null = [
                opt for opt in node["anyOf"]
                if not (isinstance(opt, dict) and opt.get("type") == "null")
            ]
            if len(non_null) == 1 and isinstance(non_null[0], dict):
                merged = dict(non_null[0])
                for k, v in node.items():
                    if k not in ("anyOf", "title") and not (k == "default" and v is None):
                        merged.setdefault(k, v)
                return _resolve(merged, seen)

        result = {}
        for k, v in node.items():
            if k in ("$defs", "definitions", "title"):
                continue
            if k == "default" and v is None:
                continue
            result[k] = _resolve(v, seen)
        return result

    resolved = _resolve(schema, set())
    if not isinstance(resolved, dict):
        return {"type": "object", "properties": {}}
    clean: Dict[str, Any] = {
        "type": "object",
        "properties": resolved.get("properties", {}) if isinstance(resolved.get("properties"), dict) else {},
    }
    if resolved.get("required"):
        clean["required"] = resolved["required"]
    return clean


def _normalize_tool_result_for_mcp(result: Any) -> str:
    """Convierte resultados de herramientas al texto más útil para agentes MCP externos.

    Prioriza `context_for_llm` cuando existe (ToolOutputWithSources / dicts
    equivalentes) para que el agente reciba contexto ya etiquetado con [n] y
    pueda citar fuentes correctamente. Además registra fuentes en el store ACP
    del hilo (si existe KOGNITO_THREAD_ID) para que la UI pueda mostrarlas.
    """
    try:
        from core.citation_models import ToolOutputWithSources, format_context_with_sources, Source
    except Exception:
        ToolOutputWithSources = None  # type: ignore
        format_context_with_sources = None  # type: ignore
        Source = None  # type: ignore

    try:
        from core.acp_source_store import register_sources as _register_sources
    except Exception:
        _register_sources = None  # type: ignore

    thread_id = os.environ.get("KOGNITO_THREAD_ID", "")

    def _pack_context(context: str, sources_payload: List[Any]) -> str:
        context = (context or "").strip()
        if sources_payload and _register_sources and thread_id:
            try:
                registered, remapped = _register_sources(thread_id, sources_payload, context)
                context = remapped or context
                sources_payload = registered
            except Exception:
                pass
        if sources_payload:
            return (
                context
                + "\n\n<!-- KOGNITO_SOURCES_JSON "
                + json.dumps(sources_payload, ensure_ascii=False)
                + " -->"
            )
        return context

    # Pydantic ToolOutputWithSources
    if ToolOutputWithSources is not None and isinstance(result, ToolOutputWithSources):
        context = (result.context_for_llm or "").strip()
        if not context and result.sources and format_context_with_sources:
            context = format_context_with_sources(result.sources)
        if context:
            sources_payload: List[Any] = []
            for s in (result.sources or []):
                try:
                    sources_payload.append(s.model_dump(mode="json") if hasattr(s, "model_dump") else s)
                except Exception:
                    pass
            packed = _pack_context(context, sources_payload)
            return packed or context
        try:
            return json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2)
        except Exception:
            return str(result)

    # Generic Pydantic model
    if hasattr(result, "model_dump") and not isinstance(result, (dict, list, str, bytes)):
        try:
            dumped = result.model_dump(mode="json")
            return _normalize_tool_result_for_mcp(dumped)
        except Exception:
            pass

    if isinstance(result, dict):
        ctx = result.get("context_for_llm")
        sources = result.get("sources")
        if isinstance(ctx, str) and ctx.strip():
            if isinstance(sources, list) and sources and "Contexto [" not in ctx and format_context_with_sources and Source:
                try:
                    src_objs = [s if isinstance(s, Source) else Source(**s) for s in sources]
                    ctx = format_context_with_sources(src_objs)
                    result = {**result, "context_for_llm": ctx}
                except Exception:
                    pass
            sources_payload = result.get("sources") if isinstance(result.get("sources"), list) else []
            return _pack_context(str(result.get("context_for_llm") or ctx), list(sources_payload))
        return json.dumps(result, ensure_ascii=False, indent=2)

    if isinstance(result, list):
        # Puede ser lista de content blocks multimodales o datos planos.
        has_image = any(isinstance(item, dict) and item.get("type") in ("image", "image_url") for item in result)
        if has_image:
            # No serializar base64 gigante como JSON bonito si no es necesario; JSON compacto.
            return json.dumps(result, ensure_ascii=False)
        return json.dumps(result, ensure_ascii=False, indent=2)

    return str(result)


def langchain_tool_to_mcp(tool: Any) -> MCPTool:
    """Convierte un objeto Tool de LangChain a la especificación de MCPTool."""
    schema = {}
    if hasattr(tool, "args_schema") and tool.args_schema:
        try:
            if hasattr(tool.args_schema, "model_json_schema"):
                schema = tool.args_schema.model_json_schema()
            elif hasattr(tool.args_schema, "schema"):
                schema = tool.args_schema.schema()
        except Exception as err:
            logger.warning(f"No se pudo extraer schema formal para {tool.name}: {err}")

    clean_schema = _sanitize_json_schema(schema)

    description = tool.description or f"Herramienta KognitoAI: {tool.name}"

    return MCPTool(
        name=tool.name,
        description=description,
        inputSchema=clean_schema,
    )


# ==============================================================================
# MANEJADORES DE HERRAMIENTAS (TOOLS)
# ==============================================================================

@server.list_tools()
async def handle_list_tools() -> List[MCPTool]:
    """Retorna la lista de herramientas disponibles inmediatamente en <10ms."""
    trigger_background_loader()

    mcp_tool_list = []
    seen = set()

    # 1. Si tenemos herramientas en caché cargadas dinámicamente, usarlas
    if _cached_tools:
        for tool in list(_cached_tools.values()):
            name = getattr(tool, "name", "")
            if name in EXCLUDED_TOOLS or name in seen:
                continue
            seen.add(name)
            try:
                mcp_tool_list.append(langchain_tool_to_mcp(tool))
            except Exception as e:
                logger.error(f"Error convirtiendo herramienta {name}: {e}")

    # 2. Si aún están cargándose en background, servir inmediatamente el snapshot persistido
    if not mcp_tool_list:
        cache_path = os.path.join(os.path.dirname(__file__), "tools_cache.json")
        if os.path.exists(cache_path):
            try:
                with open(cache_path, "r", encoding="utf-8") as f:
                    cached_definitions = json.load(f)
                    for item in cached_definitions:
                        if item["name"] not in EXCLUDED_TOOLS and item["name"] not in seen:
                            seen.add(item["name"])
                            mcp_tool_list.append(
                                MCPTool(
                                    name=item["name"],
                                    description=item.get("description", ""),
                                    inputSchema=_sanitize_json_schema(
                                        item.get("inputSchema", {"type": "object"})
                                    ),
                                )
                            )
            except Exception as e:
                logger.warning(f"No se pudo leer tools_cache.json: {e}")

    # Garantizar que terminal_executor se exponga siempre, incluso si el
    # cargador de skills todavía no terminó o falló (primer tools/list).
    if TERMINAL_TOOL_NAME not in seen:
        seen.add(TERMINAL_TOOL_NAME)
        mcp_tool_list.append(_terminal_tool_definition())

    # Añadir herramienta especial para consulta directa a KAI (Agente Completo)
    mcp_tool_list.append(
        MCPTool(
            name="kai_chat",
            description=(
                "Interactúa directamente con KAI, el asistente principal de inteligencia aumentada "
                "de KognitoAI. Ejecuta razonamiento, orquestación, memoria y herramientas en contexto."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "message": {
                        "type": "string",
                        "description": "El mensaje o consulta que deseas enviar a KAI."
                    },
                    "thread_id": {
                        "type": "string",
                        "description": "ID opcional del hilo de conversación para continuar contexto."
                    }
                },
                "required": ["message"]
            }
        )
    )

    # Priorizar herramientas críticas al inicio del catálogo. El resto mantiene
    # su orden de carga (sort estable).
    rank = {tool_name: index for index, tool_name in enumerate(PRIORITY_TOOLS)}
    mcp_tool_list.sort(key=lambda tool: rank.get(tool.name, len(PRIORITY_TOOLS)))

    return mcp_tool_list


@server.call_tool()
async def handle_call_tool(name: str, arguments: Dict[str, Any]) -> List[TextContent]:
    """Ejecuta una herramienta de KognitoAI solicitada por un agente externo."""
    trigger_background_loader()
    
    # Esperar si el loader aún está terminando de procesar la herramienta solicitada (hasta 30s)
    if name != "kai_chat" and name not in _cached_tools and not _tools_loaded:
        for _ in range(300):
            if name in _cached_tools or _tools_loaded:
                break
            await asyncio.sleep(0.1)

    if name in EXCLUDED_TOOLS:
        return [
            TextContent(
                type="text",
                text=f"Error: La herramienta '{name}' está deshabilitada en el servidor MCP por motivos de seguridad."
            )
        ]

    # Invocación directa al Agente KAI
    if name == "kai_chat":
        message = arguments.get("message", "")
        thread_id = arguments.get("thread_id", None)
        try:
            from core.agent import get_agent_response
            response = await get_agent_response(
                message=message,
                account_id=DEFAULT_ACCOUNT_ID,
                thread_id=thread_id,
                workspace_id=DEFAULT_WORKSPACE_ID,
            )
            return [TextContent(type="text", text=str(response))]
        except Exception as e:
            logger.error(f"Error al invocar kai_chat: {e}", exc_info=True)
            return [TextContent(type="text", text=f"Error al procesar solicitud con KAI: {str(e)}")]

    # Invocación a herramienta de LangChain en caché
    tool = _cached_tools.get(name)
    if not tool and name == TERMINAL_TOOL_NAME:
        tool = _load_terminal_tool_fallback()
    if not tool:
        return [
            TextContent(
                type="text",
                text=f"Error: La herramienta '{name}' no fue encontrada en KognitoAI."
            )
        ]

    try:
        # Inyectar account_id si la herramienta lo admite y no vino en los argumentos
        clean_args = dict(arguments or {})
        if hasattr(tool, "args_schema") and tool.args_schema:
            schema_fields = getattr(tool.args_schema, "__fields__", {}) or getattr(tool.args_schema, "model_fields", {})
            if "account_id" in schema_fields and "account_id" not in clean_args:
                clean_args["account_id"] = DEFAULT_ACCOUNT_ID
            if "workspace_id" in schema_fields and "workspace_id" not in clean_args and DEFAULT_WORKSPACE_ID:
                clean_args["workspace_id"] = DEFAULT_WORKSPACE_ID

        # Ejecución síncrona o asíncrona según soporte de la herramienta
        if hasattr(tool, "ainvoke"):
            result = await tool.ainvoke(clean_args)
        elif hasattr(tool, "_arun"):
            result = await tool._arun(**clean_args)
        elif hasattr(tool, "invoke"):
            result = tool.invoke(clean_args)
        elif hasattr(tool, "_run"):
            result = tool._run(**clean_args)
        elif callable(tool):
            result = tool(**clean_args)
        else:
            raise RuntimeError(f"La herramienta {name} no tiene un método de ejecución reconocido.")

        # Normalizar respuesta a texto
        text_result = _normalize_tool_result_for_mcp(result)

        return [TextContent(type="text", text=text_result)]
    except Exception as e:
        logger.error(f"Error ejecutando herramienta {name}: {e}", exc_info=True)
        return [
            TextContent(
                type="text",
                text=f"Error ejecutando {name}: {str(e)}"
            )
        ]


# ==============================================================================
# MANEJADORES DE RECURSOS (RESOURCES)
# ==============================================================================

@server.list_resources()
async def handle_list_resources() -> List[Resource]:
    """Lista recursos de datos consultables de KognitoAI."""
    return [
        Resource(
            uri="kognito://system/status",
            name="Estado del Sistema KognitoAI",
            description="Información de salud, base de datos y estado general de KognitoAI.",
            mimeType="application/json",
        ),
        Resource(
            uri="kognito://account/info",
            name="Información de la Cuenta Activa",
            description="Detalles de la cuenta de usuario configurada para esta sesión MCP.",
            mimeType="application/json",
        ),
    ]


@server.read_resource()
async def handle_read_resource(uri: str) -> str:
    """Lee el contenido de un recurso solicitado."""
    if uri == "kognito://system/status":
        status_data = {
            "status": "online",
            "platform": "KognitoAI",
            "active_account_id": DEFAULT_ACCOUNT_ID,
            "tools_loaded_count": len(_cached_tools),
            "tools_ready": _tools_loaded,
        }
        return json.dumps(status_data, indent=2)

    elif uri == "kognito://account/info":
        info = {
            "account_id": DEFAULT_ACCOUNT_ID,
            "workspace_id": DEFAULT_WORKSPACE_ID,
        }
        try:
            with SessionLocal() as db:
                acc = db.query(Account).filter(Account.id == DEFAULT_ACCOUNT_ID).first()
                if acc:
                    info["name"] = getattr(acc, "name", "Desconocido")
                    info["email"] = getattr(acc, "email", "Desconocido")
        except Exception as e:
            info["db_error"] = str(e)
        return json.dumps(info, indent=2)

    raise ValueError(f"Recurso no encontrado: {uri}")


# ==============================================================================
# MANEJADORES DE PROMPTS
# ==============================================================================

@server.list_prompts()
async def handle_list_prompts() -> List[Prompt]:
    """Lista las plantillas de prompts guiadas de KognitoAI."""
    return [
        Prompt(
            name="kognito-research-assistant",
            description="Prompt guiado para activar a KAI como investigador cognitivo en un tema específico.",
            arguments=[
                PromptArgument(
                    name="topic",
                    description="Tema a investigar con KognitoAI",
                    required=True,
                )
            ],
        )
    ]


@server.get_prompt()
async def handle_get_prompt(name: str, arguments: Dict[str, str]) -> GetPromptResult:
    """Devuelve la estructura del prompt solicitado."""
    if name == "kognito-research-assistant":
        topic = arguments.get("topic", "conocimiento general")
        text = (
            f"Eres un co-investigador conectado a KognitoAI para investigar: '{topic}'.\n"
            "Tienes acceso completo a la base de conocimiento, documentos, grafos de memoria "
            "y herramientas de KognitoAI mediante las funciones provistas en este servidor MCP.\n"
            "Utiliza las herramientas 'knowledge_search', 'query_memory_graph' o 'deep_research' según corresponda."
        )
        return GetPromptResult(
            description=f"Asistente KognitoAI para {topic}",
            messages=[
                PromptMessage(
                    role="user",
                    content=TextContent(type="text", text=text)
                )
            ]
        )
    raise ValueError(f"Prompt '{name}' no existe.")


# ==============================================================================
# PUNTO DE ENTRADA STDIO
# ==============================================================================

async def main():
    import anyio

    logger.info("Iniciando servidor MCP KognitoAI en modo STDIO...")
    # Disparar cargador en background en thread independiente para no bloquear el loop
    trigger_background_loader()

    mcp_stdout = anyio.wrap_file(_MCP_STDOUT_STREAM)
    async with mcp.server.stdio.stdio_server(stdout=mcp_stdout) as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )

if __name__ == "__main__":
    asyncio.run(main())
