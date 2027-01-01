import time
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from shopai.tools import registry
from shopai.tools.registry import (
    TOOL_REGISTRY, Tool, ensure_tool_catalog, select_tools, sync_missing_tools, sync_tool_registry, tool_search, tools_for,
)
from shopai.tools.weather_tool import WeatherByLocationInput, WeatherByLocationTool


def test_registry_has_one_entry_per_tool():
    names = [tool.name for tool in TOOL_REGISTRY]
    assert len(names) == len(set(names)), "duplicate tool names in the registry"
    assert "weather_by_location" in names
    assert "outfit_product_scraper" in names
    assert "plan_task" in names


def test_entry_reads_schema_and_description_from_the_tool_itself():
    weather = next(t for t in TOOL_REGISTRY if t.name == "weather_by_location")

    assert weather.input_schema is WeatherByLocationInput
    assert weather.description == WeatherByLocationTool().description
    assert weather.handler is WeatherByLocationTool
    assert "weather" in weather.when_to_use.lower()


def test_every_entry_declares_when_to_use():
    assert all(tool.when_to_use for tool in TOOL_REGISTRY)


def test_agent_query_for_current_weather_resolves_to_the_weather_tool():
    """The scenario the toolbox exists for: a plain-language query about the
    weather should come back with the weather tool, ready to call - not just
    its name."""
    with patch("shopai.tools.registry.memory") as mock_memory:
        mock_memory.tool.search.return_value = ["weather_by_location"]
        results = tool_search("get the current weather")

    assert len(results) == 1
    weather = results[0]
    assert weather.name == "weather_by_location"
    assert weather.handler is WeatherByLocationTool
    assert weather.input_schema is WeatherByLocationInput

    # It's a live, callable tool - not a description of one.
    tool_instance = weather.handler()
    assert callable(tool_instance.run)


def test_tool_search_resolves_names_to_live_registry_entries():
    with patch("shopai.tools.registry.memory") as mock_memory:
        mock_memory.tool.search.return_value = ["weather_by_location", "outfit_product_scraper"]
        results = tool_search("what should I wear in the rain", k=2)

    mock_memory.tool.search.assert_called_once_with("what should I wear in the rain", k=2)
    assert [tool.name for tool in results] == ["weather_by_location", "outfit_product_scraper"]
    assert all(isinstance(tool, Tool) for tool in results)
    # Live objects, not just names or descriptions.
    assert results[0].handler is WeatherByLocationTool


def test_tool_search_ignores_names_no_longer_in_the_registry():
    with patch("shopai.tools.registry.memory") as mock_memory:
        mock_memory.tool.search.return_value = ["weather_by_location", "a_removed_tool"]
        results = tool_search("weather")

    assert [tool.name for tool in results] == ["weather_by_location"]


def test_sync_clears_then_registers_every_tool():
    with patch("shopai.tools.registry.memory") as mock_memory:
        sync_tool_registry()

    mock_memory.tool.clear.assert_called_once()
    assert mock_memory.tool.register.call_count == len(TOOL_REGISTRY)
    weather = next(t for t in TOOL_REGISTRY if t.name == "weather_by_location")
    mock_memory.tool.register.assert_any_call(
        weather.name, weather.description, weather.when_to_use, agents=weather.agents
    )


def test_sync_missing_adds_only_the_tools_mem0_does_not_have():
    have = [t.name for t in TOOL_REGISTRY if t.name != "weather_by_location"]
    with patch("shopai.tools.registry.memory") as mock_memory:
        mock_memory.tool.names.return_value = have
        added = sync_missing_tools()

    assert added == ["weather_by_location"]
    mock_memory.tool.clear.assert_not_called()
    mock_memory.tool.register.assert_called_once()
    assert mock_memory.tool.register.call_args.args[0] == "weather_by_location"


def test_sync_missing_does_nothing_when_the_catalog_is_complete():
    with patch("shopai.tools.registry.memory") as mock_memory:
        mock_memory.tool.names.return_value = [t.name for t in TOOL_REGISTRY]
        added = sync_missing_tools()

    assert added == []
    mock_memory.tool.clear.assert_not_called()
    mock_memory.tool.register.assert_not_called()


def test_sync_missing_registers_every_tool_when_the_catalog_is_empty():
    with patch("shopai.tools.registry.memory") as mock_memory:
        mock_memory.tool.names.return_value = []
        added = sync_missing_tools()

    assert added == [t.name for t in TOOL_REGISTRY]
    assert mock_memory.tool.register.call_count == len(TOOL_REGISTRY)


# ---------------------------------------------------------------------------
# Agent-scoped selection
# ---------------------------------------------------------------------------

AGENTS_YAML = Path(__file__).parent.parent / "src" / "shopai" / "config" / "agents.yaml"
CLARIFIER = "clarification_agent"
PINNED = "lookup_category_terms"


@pytest.fixture(autouse=True)
def _fresh_catalog_state():
    registry._reset_catalog_state()
    yield
    registry._reset_catalog_state()


def _names(tools):
    return [t.name for t in tools]


def test_every_entry_names_real_agents():
    real = set(yaml.safe_load(AGENTS_YAML.read_text()))
    assert all(isinstance(t.agents, list) for t in TOOL_REGISTRY)
    assert {a for t in TOOL_REGISTRY for a in t.agents} <= real


def test_tools_for_returns_only_that_agents_tools():
    assert _names(tools_for("visualize_agent")) == ["outfit_visualizer"]
    assert {"outfit_product_scraper", "weather_by_location"} <= set(_names(tools_for("recommendation_agent")))
    assert set(_names(tools_for(CLARIFIER))) == {
        "lookup_category_terms", "get_user_profile", "recall_memories",
        "load_clarification_reference",
    }


def test_no_tool_reads_the_conversation():
    assert not [t.name for t in TOOL_REGISTRY if "conversation" in t.name]


def test_the_validation_tools_belong_to_no_agent():
    for name in ("intent_validator", "relevance_finder", "flag_inappropriate"):
        assert next(t for t in TOOL_REGISTRY if t.name == name).agents == []


def test_tools_for_an_unknown_agent_raises_and_lists_the_valid_ones():
    with pytest.raises(ValueError, match="clarification_agent"):
        tools_for("clarifcation_agent")


def _ready_with(ranking):
    registry._state["ready"] = True
    return patch("shopai.tools.registry.memory", **{"tool.search.return_value": ranking})


def test_select_tools_never_returns_a_tool_outside_the_agents_pool():
    with _ready_with(["outfit_visualizer", "lookup_category_terms"]):
        chosen = select_tools(CLARIFIER, "wedding dress", k=3)

    assert "outfit_visualizer" not in _names(chosen)
    assert set(_names(chosen)) <= {t.name for t in tools_for(CLARIFIER)}


def test_the_pinned_tool_comes_first_then_the_best_remaining_match():
    with _ready_with(["get_user_profile", "lookup_category_terms"]):
        chosen = select_tools(CLARIFIER, "wedding dress", k=2, pin=(PINNED,))

    assert _names(chosen) == [PINNED, "get_user_profile"]


def test_selection_still_fills_k_when_the_global_top_results_are_other_agents():
    ranking = ["outfit_visualizer", "weather_by_location", "plan_task", "lookup_category_terms"]
    with _ready_with(ranking) as mock_memory:
        chosen = select_tools(CLARIFIER, "dress", k=2, pin=(PINNED,))

    assert _names(chosen) == [PINNED, "get_user_profile"]
    # Asked for the whole catalog, so filtering afterwards cannot leave it short.
    assert mock_memory.tool.search.call_args.kwargs["k"] == len(TOOL_REGISTRY)


def test_a_pin_the_agent_does_not_have_is_a_mistake_not_a_silent_skip():
    with pytest.raises(ValueError, match="outfit_visualizer"):
        select_tools(CLARIFIER, "dress", pin=("outfit_visualizer",))


def test_before_the_sync_is_ready_the_keyword_match_picks_within_the_agents_pool():
    with patch("shopai.tools.registry.memory") as mock_memory:
        chosen = select_tools(CLARIFIER, "which category is this word in the word lists", k=1)

    mock_memory.tool.search.assert_not_called()
    assert _names(chosen) == ["lookup_category_terms"]


def test_a_mem0_error_falls_back_to_the_keyword_match_without_raising():
    registry._state["ready"] = True
    with patch("shopai.tools.registry.memory") as mock_memory:
        mock_memory.tool.search.side_effect = RuntimeError("Mem0 is not configured.")
        chosen = select_tools(CLARIFIER, "saved styling preferences", k=1)

    assert _names(chosen) == ["get_user_profile"]


def test_a_slow_mem0_is_abandoned_after_the_deadline(monkeypatch):
    monkeypatch.setattr(registry, "SEARCH_TIMEOUT_SECONDS", 0.05)
    registry._state["ready"] = True
    with patch("shopai.tools.registry.memory") as mock_memory:
        mock_memory.tool.search.side_effect = lambda *a, **kw: time.sleep(1) or ["get_user_profile"]
        started = time.monotonic()
        chosen = select_tools(CLARIFIER, "which category is this word in", k=1)

    assert time.monotonic() - started < 0.5
    assert _names(chosen) == ["lookup_category_terms"]


def test_ensure_tool_catalog_syncs_once_in_the_background_and_marks_ready():
    with patch("shopai.tools.registry.sync_missing_tools") as sync:
        threads = [ensure_tool_catalog() for _ in range(5)]
        for thread in threads:
            if thread is not None:
                thread.join(timeout=2)

    sync.assert_called_once()
    assert registry._state["ready"] is True


def test_ensure_tool_catalog_returns_without_waiting_for_the_sync():
    with patch("shopai.tools.registry.sync_missing_tools", side_effect=lambda: time.sleep(0.5)):
        started = time.monotonic()
        thread = ensure_tool_catalog()
        elapsed = time.monotonic() - started
        thread.join(timeout=2)

    assert elapsed < 0.3


def test_a_failed_sync_is_not_ready_and_is_not_retried():
    with patch("shopai.tools.registry.sync_missing_tools", side_effect=RuntimeError("no key")) as sync:
        first = ensure_tool_catalog()
        first.join(timeout=2)
        assert ensure_tool_catalog() is None

    sync.assert_called_once()
    assert registry._state["ready"] is False
