"""Which memory stores exist, and that removing one did not disturb the others."""

import pytest

from shopai.memory import memory


def test_the_conversation_store_is_gone():
    assert "conversation" not in memory.names
    with pytest.raises(AttributeError):
        memory.conversation


@pytest.mark.parametrize("name", [
    "user_info", "persistent_user_info", "memories", "task", "scenario", "tool",
])
def test_every_other_store_is_still_registered(name):
    assert name in memory


def test_the_scenario_store_still_registers_and_reads_a_step():
    run = "stores-test-scenario"
    try:
        memory.scenario.register(run, "s1", "planning_agent", ["draft looks"])
        steps = memory.scenario.read(run)["steps"]
        assert len(steps) == 1 and steps[0]["agent"] == "planning_agent"
    finally:
        memory.scenario.delete(run)


def test_the_task_store_still_plans_and_reads_a_task():
    run = "stores-test-task"
    try:
        memory.task.plan_task(run, agent="recommendation_agent", task="curate looks")
        assert memory.task.read(run)
    finally:
        memory.task.delete(run)
