"""The scenario ledger and the Task Register tool the controller designs with.

Python is the gatekeeper: whatever the controller registers is checked here, so
a model's bad design is refused with a reason it can act on rather than run.
"""

import json

import pytest

from shopai.memory.scenario_memory import ScenarioMemory
from shopai.scenario import MAX_RETRIES
from shopai.tools.task_register_tool import TaskRegisterTool


@pytest.fixture
def ledger():
    return ScenarioMemory()


def _plan(ledger, run="run-1"):
    ledger.register(run, "plan", "planning_agent", ["suggest outfits"])
    ledger.register(run, "recommend", "recommendation_agent", ["find products"],
                    depends_on=["plan"], criteria=["stays within budget"])


# ---------------------------------------------------------------- register

def test_a_registered_step_starts_pending_and_in_series(ledger):
    step = ledger.register("run-1", "plan", "planning_agent", ["suggest outfits"])
    assert step["status"] == "pending"
    assert step["mode"] == "series"
    assert step["attempts"] == 0
    assert step["depends_on"] == [] and step["criteria"] == []


def test_a_step_keeps_its_tasks_criteria_and_dependencies(ledger):
    _plan(ledger)
    step = ledger.get("run-1")["steps"][1]
    assert step["depends_on"] == ["plan"]
    assert step["criteria"] == ["stays within budget"]


@pytest.mark.parametrize("agent", ["made_up_agent", "wardrobe_agent", ""])
def test_only_known_agents_can_be_registered(ledger, agent):
    with pytest.raises(ValueError, match="agent"):
        ledger.register("run-1", "s1", agent, ["do a thing"])


def test_the_marketplace_agent_can_follow_the_recommendation_step(ledger):
    _plan(ledger)
    step = ledger.register("run-1", "compare", "marketplace_agent",
                           ["compare prices and stock"], depends_on=["recommend"])
    assert step["agent"] == "marketplace_agent"


def test_a_step_needs_at_least_one_task(ledger):
    with pytest.raises(ValueError, match="task"):
        ledger.register("run-1", "s1", "planning_agent", [])


def test_step_ids_are_unique(ledger):
    ledger.register("run-1", "s1", "planning_agent", ["a"])
    with pytest.raises(ValueError, match="already"):
        ledger.register("run-1", "s1", "planning_agent", ["b"])


def test_a_step_can_only_depend_on_an_earlier_step(ledger):
    with pytest.raises(ValueError, match="depends_on"):
        ledger.register("run-1", "s1", "planning_agent", ["a"], depends_on=["later"])


def test_a_step_cannot_depend_on_itself(ledger):
    with pytest.raises(ValueError, match="depends_on"):
        ledger.register("run-1", "s1", "planning_agent", ["a"], depends_on=["s1"])


def test_mode_is_series_or_parallel(ledger):
    with pytest.raises(ValueError, match="mode"):
        ledger.register("run-1", "s1", "planning_agent", ["a"], mode="sideways")


def test_nothing_is_registered_after_the_visualizer(ledger):
    _plan(ledger)
    ledger.register("run-1", "show", "visualize_agent", ["draw it"], depends_on=["recommend"])
    with pytest.raises(ValueError, match="visualiz"):
        ledger.register("run-1", "extra", "review_recommendation_agent", ["check"])


def test_runs_do_not_share_a_ledger(ledger):
    ledger.register("run-1", "plan", "planning_agent", ["a"])
    assert ledger.get("run-2")["steps"] == []


# ------------------------------------------------- complete, reject, final

def test_complete_marks_a_step_passed_and_keeps_the_evidence(ledger):
    _plan(ledger)
    step = ledger.complete("run-1", "plan", "three looks, all under budget")
    assert step["status"] == "passed"
    assert step["evidence"] == "three looks, all under budget"


def test_starting_a_step_marks_it_running(ledger):
    _plan(ledger)
    assert ledger.start("run-1", "plan")["status"] == "running"


def test_a_rejected_step_is_retried_until_the_cap_then_fails(ledger):
    _plan(ledger)
    for attempt in range(1, MAX_RETRIES + 1):
        step = ledger.reject("run-1", "plan", "no budget shown")
        assert step["status"] == "retry"
        assert step["attempts"] == attempt
    step = ledger.reject("run-1", "plan", "still no budget")
    assert step["status"] == "failed"
    assert step["reason"] == "still no budget"


def test_an_unknown_step_is_refused(ledger):
    with pytest.raises(KeyError):
        ledger.complete("run-1", "ghost", "")


def test_the_final_output_is_recorded(ledger):
    ledger.set_final_output("run-1", "recommendations", {"recommendations": "list of outfits"})
    assert ledger.get("run-1")["final_output"]["name"] == "recommendations"


def test_delete_forgets_the_run(ledger):
    _plan(ledger)
    assert ledger.delete("run-1") is True
    assert ledger.get("run-1")["steps"] == []


# ------------------------------------------------------------------- tool

def _call(tool, **kwargs):
    return json.loads(tool._run(**kwargs))


def test_the_tool_registers_a_step_for_its_own_run():
    tool = TaskRegisterTool(run_id="run-tool-1")
    out = _call(tool, action="register", step_id="plan", agent="planning_agent",
                tasks=["suggest outfits"])
    assert out["ok"] is True and out["step"]["id"] == "plan"


def test_the_tool_takes_no_run_id_argument():
    """Bound at build time: a model that must invent an id eventually invents
    the wrong one."""
    assert "run_id" not in TaskRegisterTool.model_fields["args_schema"].default.model_fields


def test_a_refused_registration_comes_back_as_an_error_not_a_crash():
    tool = TaskRegisterTool(run_id="run-tool-2")
    out = _call(tool, action="register", step_id="x", agent="made_up_agent", tasks=["a"])
    assert out["ok"] is False
    assert "agent" in out["error"]


def test_the_tool_status_action_shows_the_whole_ledger():
    tool = TaskRegisterTool(run_id="run-tool-3")
    _call(tool, action="register", step_id="plan", agent="planning_agent", tasks=["a"])
    out = _call(tool, action="status")
    assert [s["id"] for s in out["ledger"]["steps"]] == ["plan"]


def test_the_tool_records_a_verdict_and_the_final_output():
    tool = TaskRegisterTool(run_id="run-tool-4")
    _call(tool, action="register", step_id="plan", agent="planning_agent", tasks=["a"])
    assert _call(tool, action="complete", step_id="plan", evidence="ok")["step"]["status"] == "passed"
    assert _call(tool, action="final_output", name="recommendations", shape="JSON")["ok"] is True


def test_an_unknown_action_is_refused():
    out = _call(TaskRegisterTool(run_id="run-tool-5"), action="explode")
    assert out["ok"] is False
