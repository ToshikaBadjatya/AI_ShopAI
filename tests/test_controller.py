"""The controller: design validation, the runner, and the flow step.

The runner takes its two model-facing pieces as callables - run_step and judge -
so none of this needs a model.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from shopai.controller import run_scenario
from shopai.crew import Shopai
from shopai.flow import RecommendationFlow
from shopai.memory.scenario_memory import ScenarioMemory
from shopai.runs import RunCancelled
from shopai.scenario import MAX_RETRIES, default_steps, ensure_scenario, execution_layers

PLAN = '{"recommendations": [{"outfit_name": "Look 1", "products": []}]}'


@pytest.fixture
def ledger():
    return ScenarioMemory()


def _register_default(ledger, run="run-1"):
    for s in default_steps():
        ledger.register(run, **s)


# ------------------------------------------------------- design checks

def test_the_default_sequence_is_plan_recommend_review_visualize(ledger):
    assert [s["agent"] for s in default_steps()] == [
        "planning_agent", "recommendation_agent",
        "review_recommendation_agent", "visualize_agent",
    ]


def test_the_default_sequence_passes_the_ledger_rules(ledger):
    _register_default(ledger)
    assert len(ledger.get("run-1")["steps"]) == 4


def test_a_valid_design_is_kept(ledger):
    ledger.register("run-1", "find", "recommendation_agent", ["find a casual shirt"])
    ensure_scenario(ledger, "run-1")
    assert [s["id"] for s in ledger.get("run-1")["steps"]] == ["find"]


def test_an_empty_design_falls_back_to_the_default(ledger):
    ensure_scenario(ledger, "run-1")
    assert len(ledger.get("run-1")["steps"]) == 4


def test_a_design_with_no_recommendation_step_falls_back(ledger):
    ledger.register("run-1", "only-plan", "planning_agent", ["suggest"])
    ensure_scenario(ledger, "run-1")
    assert "recommendation_agent" in [s["agent"] for s in ledger.get("run-1")["steps"]]


def test_series_steps_each_get_their_own_layer(ledger):
    _register_default(ledger)
    layers = execution_layers(ledger.get("run-1")["steps"])
    assert [[s["id"] for s in layer] for layer in layers] == [
        ["plan"], ["recommend"], ["review"], ["visualize"],
    ]


def test_steps_with_the_same_dependency_share_a_layer(ledger):
    ledger.register("run-1", "plan", "planning_agent", ["suggest"])
    ledger.register("run-1", "tops", "recommendation_agent", ["tops"], depends_on=["plan"], mode="parallel")
    ledger.register("run-1", "shoes", "recommendation_agent", ["shoes"], depends_on=["plan"], mode="parallel")
    layers = execution_layers(ledger.get("run-1")["steps"])
    assert [s["id"] for s in layers[1]] == ["tops", "shoes"]


# ------------------------------------------------------------- the runner

def _run(ledger, run_step=None, judge=None, should_stop=None, run="run-1", on_step=None):
    return run_scenario(
        run, ledger,
        run_step or (lambda step, prior, feedback: f"out:{step['id']}"),
        judge or (lambda step, output: (True, "fine")),
        on_progress=lambda _: None,
        should_stop=should_stop or (lambda: False),
        on_step=on_step,
    )


def test_steps_run_in_order_and_each_sees_what_it_depends_on(ledger):
    _register_default(ledger)
    seen = []

    def run_step(step, prior, feedback):
        seen.append((step["id"], sorted(prior)))
        return f"out:{step['id']}"

    _run(ledger, run_step=run_step)
    assert [s for s, _ in seen] == ["plan", "recommend", "review", "visualize"]
    assert dict(seen)["recommend"] == ["plan"]
    assert dict(seen)["plan"] == []


def test_every_step_that_passes_is_marked_passed_with_the_judges_reason(ledger):
    _register_default(ledger)
    _run(ledger, judge=lambda step, output: (True, "within budget"))
    steps = ledger.get("run-1")["steps"]
    assert {s["status"] for s in steps} == {"passed"}
    assert steps[0]["evidence"] == "within budget"


def test_parallel_steps_both_run(ledger):
    ledger.register("run-1", "plan", "planning_agent", ["suggest"])
    ledger.register("run-1", "tops", "recommendation_agent", ["tops"], depends_on=["plan"], mode="parallel")
    ledger.register("run-1", "shoes", "recommendation_agent", ["shoes"], depends_on=["plan"], mode="parallel")
    ran = []
    _run(ledger, run_step=lambda step, prior, fb: ran.append(step["id"]) or "ok")
    assert sorted(ran) == ["plan", "shoes", "tops"]


def test_a_rejected_step_is_rerun_with_the_judges_reason_as_feedback(ledger):
    ledger.register("run-1", "find", "recommendation_agent", ["find a shirt"])
    feedback = []
    verdicts = iter([(False, "over budget"), (True, "ok now")])
    _run(ledger,
         run_step=lambda step, prior, fb: feedback.append(fb) or "out",
         judge=lambda step, output: next(verdicts))
    assert feedback == ["", "over budget"]
    assert ledger.get("run-1")["steps"][0]["status"] == "passed"


def test_a_step_that_keeps_failing_stops_at_the_retry_cap(ledger):
    ledger.register("run-1", "find", "recommendation_agent", ["find a shirt"])
    calls = []
    _run(ledger,
         run_step=lambda step, prior, fb: calls.append(1) or "out",
         judge=lambda step, output: (False, "bad"))
    assert len(calls) == MAX_RETRIES + 1
    assert ledger.get("run-1")["steps"][0]["status"] == "failed"


def test_a_failed_step_skips_the_steps_that_depend_on_it(ledger):
    _register_default(ledger)
    ran = []

    def judge(step, output):
        return (step["id"] != "plan", "plan was empty")

    _run(ledger, run_step=lambda s, p, f: ran.append(s["id"]) or "out", judge=judge)
    steps = {s["id"]: s for s in ledger.get("run-1")["steps"]}
    assert steps["plan"]["status"] == "failed"
    assert {steps[i]["status"] for i in ("recommend", "review", "visualize")} == {"skipped"}
    assert set(ran) == {"plan"}


def test_a_judge_that_breaks_does_not_fail_the_step(ledger):
    ledger.register("run-1", "find", "recommendation_agent", ["find a shirt"])

    def judge(step, output):
        raise RuntimeError("gateway down")

    _run(ledger, judge=judge)
    step = ledger.get("run-1")["steps"][0]
    assert step["status"] == "passed" and "unjudged" in step["evidence"]


def test_the_result_is_the_latest_passed_output_that_holds_recommendations(ledger):
    _register_default(ledger)
    outputs = {"plan": "ideas", "recommend": PLAN, "review": "approved", "visualize": "# report"}
    raw = _run(ledger, run_step=lambda s, p, f: outputs[s["id"]])
    assert raw == PLAN


def test_with_no_recommendations_anywhere_the_last_passed_output_is_returned(ledger):
    ledger.register("run-1", "find", "recommendation_agent", ["find"])
    assert _run(ledger, run_step=lambda s, p, f: "no luck") == "no luck"


def test_a_stop_between_steps_escapes_the_runner(ledger):
    _register_default(ledger)
    with pytest.raises(RunCancelled):
        _run(ledger, should_stop=lambda: True)


# -------------------------------------------------------------- the flow

def _shopai(tier, raw=PLAN):
    shopai = Shopai()
    shopai.run_clarification = MagicMock(return_value={
        "tier": tier, "question": "What's the occasion?", "present": [], "missing": [],
        "explicit_request": False, "wants_choice": False,
    })
    shopai.run_controller = MagicMock(return_value=raw)
    shopai.recommendation_crew = MagicMock()
    return shopai


def test_a_clear_request_reaches_the_controller_not_the_old_master_crew():
    shopai = _shopai("high")
    out = RecommendationFlow(shopai).kickoff(inputs={"run_id": "run-1", "prompt": "a dress"})
    shopai.run_controller.assert_called_once()
    shopai.recommendation_crew.assert_not_called()
    assert out["recommendations"][0]["outfit_name"] == "Look 1"
    assert out["run_id"] == "run-1"


@pytest.mark.parametrize("tier", ["low", "medium"])
def test_an_unclear_request_never_reaches_the_controller(tier):
    shopai = _shopai(tier)
    out = RecommendationFlow(shopai).kickoff(inputs={"run_id": "run-1", "prompt": "help"})
    shopai.run_controller.assert_not_called()
    assert out["summary"] == "What's the occasion?"


def test_the_controller_is_given_the_crew_inputs_for_the_run():
    shopai = _shopai("high")
    RecommendationFlow(shopai).kickoff(inputs={"run_id": "run-1", "prompt": "a dress"})
    args = shopai.run_controller.call_args
    assert args.args[0]["shopping_request"] == "a dress"
    assert args.args[1] == "run-1"


# ---------------------------------------------------------- step events

def _statuses(ledger):
    """What on_step sees each time it is called: the first step's status."""
    seen = []
    return seen, lambda: seen.append(ledger.get("run-1")["steps"][0]["status"])


def test_on_step_hears_a_step_start_and_pass(ledger):
    ledger.register("run-1", "find", "recommendation_agent", ["find"])
    seen, on_step = _statuses(ledger)
    _run(ledger, on_step=on_step)
    assert seen == ["running", "passed"]


def test_on_step_hears_each_retry_and_the_failure(ledger):
    ledger.register("run-1", "find", "recommendation_agent", ["find"])
    seen, on_step = _statuses(ledger)
    _run(ledger, judge=lambda step, output: (False, "bad"), on_step=on_step)
    assert seen == ["running", "retry", "running", "retry", "running", "failed"]


def test_on_step_hears_a_skipped_dependent(ledger):
    ledger.register("run-1", "plan", "planning_agent", ["suggest"])
    ledger.register("run-1", "find", "recommendation_agent", ["find"], depends_on=["plan"])
    heard = []
    _run(ledger, judge=lambda step, output: (False, "bad"),
         on_step=lambda: heard.append([s["status"] for s in ledger.get("run-1")["steps"]]))
    assert heard[-1] == ["failed", "skipped"]


def test_a_missing_on_step_changes_nothing(ledger):
    ledger.register("run-1", "find", "recommendation_agent", ["find"])
    assert _run(ledger, on_step=None) == "out:find"


# ------------------------------------------------------- the marketplace agent

def test_the_marketplace_result_wins_when_it_holds_recommendations(ledger):
    """Its checked prices and links are what the shopper should see."""
    ledger.register("run-1", "recommend", "recommendation_agent", ["find"])
    ledger.register("run-1", "compare", "marketplace_agent", ["compare"], depends_on=["recommend"])
    checked = '{"recommendations": [{"outfit_name": "Look 1 checked", "products": []}]}'
    outputs = {"recommend": PLAN, "compare": checked}
    assert _run(ledger, run_step=lambda s, p, f: outputs[s["id"]]) == checked


def test_the_design_task_offers_the_marketplace_agent_for_buy_requests():
    description = Shopai().tasks_config["controller_design_task"]["description"]
    assert "marketplace_agent" in description
    assert "buy" in description


def test_the_marketplace_agent_has_a_real_role_and_can_search_the_marketplaces():
    agent = Shopai().marketplace_agent()
    assert "TODO" not in agent.role and "TODO" not in agent.goal
    assert "outfit_product_scraper" in [t.name for t in agent.tools]


def test_a_marketplace_step_is_asked_for_the_json_shape_and_told_to_compare_prices():
    step = {"id": "compare", "agent": "marketplace_agent", "tasks": ["compare prices"],
            "depends_on": ["recommend"], "criteria": ["cheapest in-stock listing"], "mode": "series"}
    description, expected = Shopai()._step_prompt(
        step, {"recommend": PLAN}, "",
        {"shopping_request": "buy a linen shirt", "gender": "female", "height": "5'6\"",
         "body_type": "average", "style": "casual", "budget": "5000 INR", "location": "India"},
    )
    assert "recommendations" in expected
    assert "price" in description and "stock" in description
    assert PLAN in description


# -------------------------------------------- Shopai.run_controller

def test_the_controller_reports_the_design_once_it_is_registered():
    shopai = Shopai()
    shopai._design_scenario = MagicMock()
    shopai._run_scenario_step = lambda *a, **k: PLAN
    shopai._judge_step = lambda *a, **k: (True, "ok")
    heard = []
    shopai.run_controller(
        {"shopping_request": "a dress"}, "run-ctl-2",
        hook=lambda _: None, on_progress=lambda _: None, should_stop=lambda: False,
        on_step=lambda: heard.append(1),
    )
    assert len(heard) >= 1


def test_a_design_that_blows_up_still_runs_the_default_sequence(monkeypatch):
    """A bad generation must never fail the request."""
    shopai = Shopai()
    shopai._design_scenario = MagicMock(side_effect=RuntimeError("model fell over"))
    ran = []
    shopai._run_scenario_step = lambda *a, **k: ran.append(1) or PLAN
    shopai._judge_step = lambda *a, **k: (True, "ok")
    raw = shopai.run_controller(
        {"shopping_request": "a dress"}, "run-ctl-1",
        hook=lambda _: None, on_progress=lambda _: None, should_stop=lambda: False,
    )
    assert len(ran) == 4
    assert "recommendations" in raw
