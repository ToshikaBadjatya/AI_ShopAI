"""The write task: judge mode on the clarification agent, run after the answer."""

import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import yaml

from shopai import crew as crew_module
from shopai.crew import Shopai
from shopai.write_memory import WriteItem, WriteJudgement

ROOT = Path(crew_module.__file__).resolve().parent


def test_the_task_is_configured_for_the_clarification_agent():
    tasks = yaml.safe_load((ROOT / "config" / "tasks.yaml").read_text())
    task = tasks["write_judge_task"]
    assert "{shopping_request}" in task["description"]
    assert "{judge_rules}" in task["description"]
    assert "WriteJudgement" in task["expected_output"]


def test_judge_md_exists_and_names_every_rule_section():
    text = (ROOT / "skills" / "how-to-clarify" / "Judge.md").read_text()
    for heading in ("Durable", "Ignore", "Routing", "Conflicts", "Evidence", "Output"):
        assert heading in text


def test_the_three_modes_are_in_the_prompts():
    from shopai.prompts import MODE_ACT, MODE_JUDGE, MODE_SAVE
    assert "judge" in MODE_JUDGE.lower()
    assert "save" in MODE_SAVE.lower()
    assert "act" in MODE_ACT.lower()


def test_judge_writes_returns_the_agents_structured_answer():
    judgement = WriteJudgement(items=[WriteItem(
        store="profile", key="size_top", value="M", evidence="size M",
        verdict="keep", reason="stated")])
    fake = MagicMock()
    fake.kickoff.return_value.pydantic = judgement
    with patch.object(crew_module, "Crew", return_value=fake):
        out = Shopai().judge_writes("I'm a size M")
    assert out == judgement


def test_judge_writes_failure_returns_an_empty_judgement():
    with patch.object(crew_module, "Crew", side_effect=RuntimeError("down")):
        out = Shopai().judge_writes("I'm a size M")
    assert out.items == []


def test_schedule_write_skips_without_a_verified_user():
    shopai = Shopai()
    with patch("shopai.crew.verified_user_id", return_value=""), \
         patch.object(Shopai, "judge_writes") as judge:
        thread = shopai.schedule_write("I'm a size M", "tok")
    assert thread is None
    judge.assert_not_called()


def test_schedule_write_judges_any_message_from_a_verified_user():
    shopai = Shopai()
    with patch("shopai.crew.verified_user_id", return_value="u1"), \
         patch.object(Shopai, "judge_writes", return_value=WriteJudgement()) as judge, \
         patch("shopai.crew.apply_judgement"):
        thread = shopai.schedule_write("a blue dress for a wedding", "tok")
        thread.join(2)
    judge.assert_called_once()


def test_schedule_write_runs_judge_then_save_in_the_background():
    shopai = Shopai()
    gate = []
    def slow(_text):
        time.sleep(0.2)
        gate.append("judged")
        return WriteJudgement(items=[])
    with patch("shopai.crew.verified_user_id", return_value="u1"), \
         patch.object(Shopai, "judge_writes", side_effect=slow), \
         patch("shopai.crew.apply_judgement") as apply:
        thread = shopai.schedule_write("I'm a size M", "tok")
        assert gate == []  # returned before the judge finished
        thread.join(2)
    assert gate == ["judged"]
    apply.assert_called_once()


def test_a_crash_in_the_background_job_is_swallowed():
    shopai = Shopai()
    with patch("shopai.crew.verified_user_id", return_value="u1"), \
         patch.object(Shopai, "judge_writes", side_effect=RuntimeError("x")):
        thread = shopai.schedule_write("I'm a size M", "tok")
        thread.join(2)
    assert not thread.is_alive()


def test_the_clarification_task_no_longer_carries_a_mode_line():
    tasks = yaml.safe_load((ROOT / "config" / "tasks.yaml").read_text())
    assert "MODE:" not in tasks["clarification_task"]["description"]


def test_the_clarifier_is_told_about_out_of_context_and_cut_off_messages():
    tasks = yaml.safe_load((ROOT / "config" / "tasks.yaml").read_text())
    agents = yaml.safe_load((ROOT / "config" / "agents.yaml").read_text())
    text = tasks["clarification_task"]["description"] + agents["clarification_agent"]["backstory"]
    assert "out_of_context" in text and "note" in text


def test_out_of_context_is_the_first_thing_the_clarifier_is_told_to_decide():
    tasks = yaml.safe_load((ROOT / "config" / "tasks.yaml").read_text())
    agents = yaml.safe_load((ROOT / "config" / "agents.yaml").read_text())
    task = tasks["clarification_task"]["description"]
    assert task.index("out_of_context") < task.index("how-to-clarify")
    assert task.index("out_of_context") < task.index("For each of event")
    assert "before" in task[: task.index("For each of event")].lower()
    backstory = agents["clarification_agent"]["backstory"]
    assert backstory.index("out_of_context") < backstory.index("You read what the shopper wrote")


def test_the_cut_off_check_is_part_of_step_one():
    tasks = yaml.safe_load((ROOT / "config" / "tasks.yaml").read_text())
    task = tasks["clarification_task"]["description"]
    step_one = task[: task.index("Step 2")]
    assert "out_of_context" in step_one
    assert "note" in step_one and "mid-sentence" in step_one
    assert "mid-sentence" not in task[task.index("Step 2"):]
