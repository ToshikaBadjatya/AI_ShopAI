"""The Context Builder tool: the controller's default context in one call."""

import json

import pytest

from shopai.crew import Shopai

# The Context Builder is deferred (Implementation.md). These tests run once it exists.
ContextBuilderTool = pytest.importorskip("shopai.tools.context_builder_tool").ContextBuilderTool

CLARITY = {
    "tier": "high", "question": "", "present": ["event", "outfit_type"],
    "missing": ["colors"], "explicit_request": False, "wants_choice": True,
}
PROFILE = {"gender": "female", "bodyType": "curvy", "styles": ["boho"], "height": "5'4\""}


def _context():
    return Shopai()._crew_inputs(
        "a dress for a wedding", PROFILE, "run-1", "a dress for a wedding", CLARITY
    )


def _tool():
    return ContextBuilderTool(context=_context())


def test_the_context_carries_what_the_controller_needs_to_design_a_run():
    out = json.loads(_tool()._run())
    for key in ("shopping_request", "gender", "height", "body_type", "style",
                "budget", "location", "clarity_present", "clarity_missing",
                "explicit_request", "wants_choice"):
        assert key in out["context"], key


def test_the_profile_values_are_the_shoppers_not_the_defaults():
    ctx = json.loads(_tool()._run())["context"]
    assert ctx["body_type"] == "curvy" and ctx["style"] == "boho"


def test_a_section_filter_returns_only_those_keys():
    out = json.loads(_tool()._run(sections=["budget", "location"]))
    assert set(out["context"]) == {"budget", "location"}


def test_an_unknown_section_is_named_not_silently_dropped():
    out = json.loads(_tool()._run(sections=["budget", "shoe_size"]))
    assert out["unknown"] == ["shoe_size"]
    assert "budget" in out["context"]


def test_the_run_id_is_not_part_of_the_context_the_model_sees():
    """The ledger tools are bound to the run; the model has no use for the id."""
    assert "run_id" not in json.loads(_tool()._run())["context"]


def test_the_tool_takes_no_secrets_by_construction():
    assert "access_token" not in json.dumps(json.loads(_tool()._run()))
