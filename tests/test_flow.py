"""The request pipeline as a CrewAI Flow: clarification routing, then the master."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from shopai.controller import run_scenario
from shopai.crew import Shopai
from shopai.flow import RecommendationFlow
from shopai.memory.scenario_memory import ScenarioMemory
from shopai.runs import RunCancelled

PLAN = '{"recommendations": [{"outfit_name": "Look 1", "products": []}]}'
VERDICT = "approved - the looks fit the brief"


def _shopai(tier, kickoff="{}"):
    """A Shopai whose clarifier and master crew never call a model."""
    crew = MagicMock()
    crew.kickoff.return_value = kickoff
    shopai = Shopai()
    shopai.run_clarification = MagicMock(return_value={
        "tier": tier, "question": "What's the occasion?", "present": [], "missing": [],
        "explicit_request": False, "wants_choice": False,
    })
    shopai.run_controller = MagicMock(
        side_effect=lambda inputs, run_id, **kw: crew.kickoff(inputs=inputs)
    )
    return shopai, crew


def _flow(shopai, **kwargs):
    return RecommendationFlow(shopai, **kwargs)


@pytest.mark.parametrize("tier", ["low", "medium"])
def test_an_unclear_request_asks_and_never_reaches_the_master(tier):
    shopai, crew = _shopai(tier)
    result = _flow(shopai).kickoff(inputs={"run_id": "run-1", "prompt": "help"})
    crew.kickoff.assert_not_called()
    assert result["summary"] == "What's the occasion?"
    assert result["recommendations"] == []


def test_a_clear_request_reaches_the_master():
    shopai, crew = _shopai("high", kickoff=PLAN)
    result = _flow(shopai).kickoff(inputs={"run_id": "run-1", "prompt": "a dress"})
    crew.kickoff.assert_called_once()
    assert result["recommendations"][0]["outfit_name"] == "Look 1"
    assert result["run_id"] == "run-1"


def test_a_stop_inside_a_step_escapes_the_flow():
    """The Stop button depends on this."""
    shopai, _ = _shopai("high")
    shopai.run_clarification.side_effect = RunCancelled()
    with pytest.raises(RunCancelled):
        _flow(shopai).kickoff(inputs={"run_id": "run-1", "prompt": "a dress"})


def test_the_access_token_is_not_part_of_the_flow_state():
    """State is what reaches flow events and traces."""
    shopai, _ = _shopai("low")
    flow = _flow(shopai, access_token="secret-token")
    with patch("shopai.crew.memory") as mem:
        mem.conversation.user_text.return_value = "help"
        flow.kickoff(inputs={"run_id": "run-1", "prompt": "help"})
    assert "secret-token" not in flow.state.model_dump_json()


def test_the_plan_is_the_masters_output_not_the_reviewers_verdict():
    """The last step to finish is the reviewer's; the plan is the step before it."""
    ledger = ScenarioMemory()
    ledger.register("run-1", "recommend", "recommendation_agent", ["find products"])
    ledger.register("run-1", "review", "review_recommendation_agent", ["judge"],
                    depends_on=["recommend"])
    outputs = {"recommend": PLAN, "review": VERDICT}
    raw = run_scenario(
        "run-1", ledger, lambda step, prior, fb: outputs[step["id"]],
        lambda step, out: (True, "ok"), lambda _: None, lambda: False,
    )
    shopai, _ = _shopai("high", kickoff=raw)
    out = _flow(shopai).kickoff(inputs={"run_id": "run-1", "prompt": "a dress"})
    assert out["recommendations"][0]["outfit_name"] == "Look 1"


def test_an_out_of_context_request_ends_the_run_and_never_judges_or_plans():
    shopai, crew = _shopai("low")
    shopai.run_clarification.return_value = {
        "tier": "low", "question": "This is out of context.", "present": [],
        "missing": [], "out_of_context": True,
    }
    shopai.schedule_write = MagicMock()
    result = _flow(shopai).kickoff(inputs={"run_id": "run-1", "prompt": "weather"})
    crew.kickoff.assert_not_called()
    assert result["clarity"]["out_of_context"] is True
    assert result["summary"] == "This is out of context."


def test_the_write_judge_is_not_started_by_the_flow():
    shopai, _ = _shopai("high", kickoff=PLAN)
    shopai.schedule_write = MagicMock()
    _flow(shopai).kickoff(inputs={"run_id": "run-1", "prompt": "a dress"})
    shopai.schedule_write.assert_not_called()
