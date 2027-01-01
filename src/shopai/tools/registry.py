"""The tool catalog - what an agent can discover.

`TOOL_REGISTRY` is the one list of every tool ShopAI's agents can use, each
entry holding the class that runs it. It is the source of truth for live
objects: Mem0 (via `shopai.memory.tool`) only ever sees a name, description,
and when to use it, since a fact store has no sensible way to hold a Python
class.

    from shopai.tools.registry import tool_search, sync_tool_registry

    sync_tool_registry()  # once, so the catalog index matches the registry
    tool_search("what will the weather be like")  # -> [Tool(name="weather_by_location", ...)]
"""

import re
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError as SearchTimeout
from pathlib import Path
from typing import Optional, Type

import yaml
from crewai.tools import BaseTool
from pydantic import BaseModel

from shopai.memory import memory
from shopai.tools.clarification_tools import (
    GetUserProfileTool,
    LoadClarificationReferenceTool,
    LookupCategoryTermsTool,
    RecallMemoriesTool,
)
from shopai.tools.outfit_scraper_tool import OutfitScraperTool
from shopai.tools.outfit_visualization_tool import OutfitVisualizationTool
from shopai.tools.task_ledger_tools import (
    GetStatusTool,
    PlanTaskTool,
    StopTaskTool,
    UpdateTaskContextTool,
    UpdateTaskStatusTool,
)
from shopai.tools.validation_tools import (
    InappropriateFlagTool,
    IntentValidatorTool,
    RelevanceFinderTool,
)
from shopai.tools.weather_tool import WeatherByLocationTool


class Tool(BaseModel):
    """One entry in the catalog: what it's for and how to run it."""

    model_config = {"arbitrary_types_allowed": True}

    name: str
    description: str
    when_to_use: str
    input_schema: Type[BaseModel]
    output_schema: Optional[Type[BaseModel]] = None
    handler: Type[BaseTool]
    # Which agents (keys of config/agents.yaml) may use it. Empty means no agent:
    # the system calls it, as with the validation tools.
    agents: list[str]


def _entry(
    handler: Type[BaseTool],
    when_to_use: str,
    agents: list[str],
    output_schema: Optional[Type[BaseModel]] = None,
) -> Tool:
    """Read a tool's own name/description/args_schema rather than restating them.

    `when_to_use` has no equivalent on a crewai tool, so it is supplied here -
    it is what makes a query like "get the current weather" match a tool
    named `weather_by_location`.
    """
    instance = handler()
    return Tool(
        name=instance.name,
        description=instance.description,
        when_to_use=when_to_use,
        input_schema=instance.args_schema,
        output_schema=output_schema,
        handler=handler,
        agents=agents,
    )


TOOL_REGISTRY: list[Tool] = [
    _entry(
        WeatherByLocationTool,
        "The agent needs current weather conditions for a location, e.g. "
        "\"get the current weather\" or \"what's it like in Mumbai today\".",
        ["planning_agent", "recommendation_agent"],
    ),
    _entry(
        OutfitScraperTool,
        "The agent needs to find or scrape real products matching an outfit description.",
        ["recommendation_agent", "marketplace_agent"],
    ),
    _entry(
        OutfitVisualizationTool,
        "The agent needs to generate a visual image of a described outfit.",
        ["visualize_agent"],
    ),
    _entry(
        PlanTaskTool,
        "The master agent needs to create and assign a new step to a subagent.",
        ["recommendation_master_agent"],
    ),
    _entry(
        UpdateTaskStatusTool,
        "A step's execution status needs to move to a new state.",
        ["recommendation_master_agent"],
    ),
    _entry(
        UpdateTaskContextTool,
        "A step's stored context or guardrails need to be revised.",
        ["recommendation_master_agent"],
    ),
    _entry(
        StopTaskTool,
        "An active step is no longer needed and should be cancelled.",
        ["recommendation_master_agent"],
    ),
    _entry(
        GetStatusTool,
        "Checking where a run or a specific step currently stands.",
        ["recommendation_master_agent"],
    ),
    _entry(
        IntentValidatorTool,
        "Validating whether a request's intent is in scope for ShopAI.",
        [],
    ),
    _entry(
        RelevanceFinderTool,
        "Checking whether a request is relevant to fashion or shopping.",
        [],
    ),
    _entry(
        InappropriateFlagTool,
        "Checking a request for inappropriate content that should be rejected.",
        [],
    ),
    _entry(
        LookupCategoryTermsTool,
        "Deciding which of event, outfit_type, colors, silhouette or accessories a word "
        "in the shopper's message names.",
        ["clarification_agent"],
    ),
    _entry(
        GetUserProfileTool,
        "Making a clarifying question smarter with the shopper's saved styling "
        "preferences, such as favourite colours and fabrics.",
        ["clarification_agent"],
    ),
    _entry(
        RecallMemoriesTool,
        "Checking what was remembered about the shopper from earlier, such as looks "
        "they rejected or colours they avoid, when their message mentions the past, "
        "a like or a dislike.",
        ["clarification_agent"],
    ),
    _entry(
        LoadClarificationReferenceTool,
        "Opening one component of the how-to-clarify skill: when to read saved "
        "preferences, which things to read, how to word a question, or when a "
        "request is clear enough to pass on.",
        ["clarification_agent"],
    ),
]


AGENTS_YAML = Path(__file__).parent.parent / "config" / "agents.yaml"

# How long a selection waits for Mem0 before the keyword match answers instead.
SEARCH_TIMEOUT_SECONDS = 3.0


def _agent_names() -> list[str]:
    return list(yaml.safe_load(AGENTS_YAML.read_text()))


def tools_for(agent: str) -> list[Tool]:
    """The registry entries this agent may use."""
    valid = _agent_names()
    if agent not in valid:
        raise ValueError(f"Unknown agent '{agent}'. Use one of: {', '.join(valid)}.")
    return [tool for tool in TOOL_REGISTRY if agent in tool.agents]


def tool_search(query: str, k: int = 5) -> list[Tool]:
    """The `k` tools whose descriptions best match `query`, as live objects.

    Args:
        query: A natural language description of what you're trying to
               accomplish or the problem you're trying to solve. Be specific
               about the task or error you're encountering for better results.
        k: Number of relevant tools to return (default: 5).

    Returns:
        The matching `Tool` entries, each carrying its handler and schemas
        ready to use - not just names or descriptions.
    """
    by_name = {tool.name: tool for tool in TOOL_REGISTRY}
    names = memory.tool.search(query, k=k)
    return [by_name[name] for name in names if name in by_name]


def sync_tool_registry() -> None:
    """Push the registry's names and descriptions into the catalog index.

    Clears the catalog first so this is safe to re-run whenever the registry
    changes rather than accumulating stale duplicates.
    """
    memory.tool.clear()
    for tool in TOOL_REGISTRY:
        memory.tool.register(tool.name, tool.description, tool.when_to_use, agents=tool.agents)


def sync_missing_tools() -> list[str]:
    """Add the registry's tools that the catalog index does not have yet.

    Unlike sync_tool_registry this never clears, so a catalog that is already
    complete is left alone and one that fails partway is never emptied. Returns
    the names it added. Changed descriptions are not refreshed: run
    sync_tool_registry for that.
    """
    have = set(memory.tool.names())
    added = []
    for tool in TOOL_REGISTRY:
        if tool.name not in have:
            memory.tool.register(tool.name, tool.description, tool.when_to_use, agents=tool.agents)
            added.append(tool.name)
    return added


# ---------------------------------------------------------------------------
# Choosing an agent's tools for one request
# ---------------------------------------------------------------------------
#
# Tools missing from the Mem0 catalog are added once per process, off the first
# request, in the background; a complete catalog is left untouched. Mem0 runs a
# model on every add, so a blocking sync would make the first shopper wait.
# Until it is ready - or if it fails - selection ranks the same pool with a
# keyword match, so it works the same way without Mem0.

_state_lock = threading.Lock()
_state = {"started": False, "ready": False}


def _reset_catalog_state() -> None:
    with _state_lock:
        _state["started"] = False
        _state["ready"] = False


def _sync_in_background() -> None:
    try:
        sync_missing_tools()
    except Exception:
        # Stay on the keyword match. Tried once per process.
        return
    _state["ready"] = True


def ensure_tool_catalog() -> Optional[threading.Thread]:
    """Start the one-time catalog sync if it has not started. Never waits.

    Returns the thread that was started, or None when one already had been.
    """
    with _state_lock:
        if _state["started"]:
            return None
        _state["started"] = True

    thread = threading.Thread(target=_sync_in_background, daemon=True)
    thread.start()
    return thread


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", text.lower()) if len(w) > 2}


def _keyword_rank(query: str, candidates: list[Tool]) -> list[Tool]:
    """Candidates ordered by how many query words their text shares; ties keep registry order."""
    wanted = _words(query)

    def overlap(tool: Tool) -> int:
        return len(wanted & _words(f"{tool.name.replace('_', ' ')} {tool.description} {tool.when_to_use}"))

    return sorted(candidates, key=lambda tool: -overlap(tool))


def _mem0_names(query: str) -> list[str]:
    """Mem0's ranking of the whole catalog, abandoned after the deadline."""
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(memory.tool.search, query, k=len(TOOL_REGISTRY)).result(
            timeout=SEARCH_TIMEOUT_SECONDS
        )
    finally:
        pool.shutdown(wait=False)


def _rank(query: str, candidates: list[Tool]) -> list[Tool]:
    if _state["ready"]:
        try:
            names = _mem0_names(query)
        except (SearchTimeout, Exception):
            return _keyword_rank(query, candidates)

        position = {name: i for i, name in enumerate(names)}
        # Unranked candidates go last, in registry order, so k can still be met.
        return sorted(candidates, key=lambda tool: position.get(tool.name, len(position)))

    return _keyword_rank(query, candidates)


def select_tools(agent: str, query: str, k: int = 2, pin: tuple[str, ...] = ()) -> list[Tool]:
    """The tools an agent should carry for this request.

    Filters the registry to the agent's own tools first, then ranks them by how
    well their descriptions fit `query`. Tools named in `pin` always come first
    and count toward `k`. Never raises on Mem0 trouble; a typo in `agent` or
    `pin` raises, because that is a mistake in the code, not a failure at run time.
    """
    pool = tools_for(agent)
    by_name = {tool.name: tool for tool in pool}

    missing = [name for name in pin if name not in by_name]
    if missing:
        raise ValueError(f"'{agent}' has no tool named {', '.join(missing)}.")

    pinned = [by_name[name] for name in pin]
    rest = [tool for tool in pool if tool.name not in pin]
    return (pinned + _rank(query, rest))[:k]
