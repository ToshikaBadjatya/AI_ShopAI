"""The hook that runs before the clarifier, and the checks on its question."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from shopai import crew as crew_module
from shopai.clarification import (
    CUT_OFF_NOTE, OUT_OF_CONTEXT_MESSAGE, QUESTION_FOR_GAP,
    ClarificationAssessment, before_agent_hook, verify_assessment,
)
from shopai.clarity import score_request
from shopai.crew import Shopai


def _pre(text):
    return before_agent_hook(text, score_request(text))


@pytest.mark.parametrize("text", [
    "what is the weather in Paris", "write me a python script", "the latest stock news",
])
def test_clear_non_shopping_is_decided_by_code(text):
    result = _pre(text)
    assert result["out_of_context"] is True
    assert result["question"] == OUT_OF_CONTEXT_MESSAGE
    assert result["tier"] == "low"
    assert result["source"] == "code"


@pytest.mark.parametrize("text", [
    "something for friday", "hello", "help me with my style",
    "I need something nice for a party", "shoes to match my python print dress",
])
def test_anything_less_certain_goes_to_the_agent(text):
    assert _pre(text) is None


def test_a_cut_off_message_is_answered_by_code():
    result = _pre("Blue dress for")
    assert result["question"] == f"{CUT_OFF_NOTE} {QUESTION_FOR_GAP['event']}"
    assert result["source"] == "code"
    assert result["out_of_context"] is False


def test_non_shopping_wins_over_cut_off():
    assert _pre("what is the weather in")["question"] == OUT_OF_CONTEXT_MESSAGE


# --- the agent's question ---------------------------------------------------

@pytest.mark.parametrize("question", [
    "x" * 121, "Which colour? And which fit?",
    "What is your body type?",
])
def test_a_bad_question_is_replaced_by_the_templated_one(question):
    assessment = ClarificationAssessment(
        findings=[], question=question, question_category="colors")
    result = verify_assessment(assessment, "a party", score_request("a party"))
    assert result["question"] == QUESTION_FOR_GAP["outfit_type"]


@pytest.mark.parametrize("question", [
    "Which culture or tradition is the wedding?",
    "Is there a religious ceremony to dress for?",
])
def test_a_culture_question_is_allowed(question):
    assessment = ClarificationAssessment(
        findings=[], question=question, question_category="colors")
    result = verify_assessment(assessment, "a party", score_request("a party"))
    assert result["question"] == question


def test_the_prompt_and_skill_forbid_mocking_not_asking():
    root = Path(crew_module.__file__).resolve().parent
    for path in ("config/agents.yaml", "skills/how-to-clarify/references/how-to-ask.md"):
        text = " ".join((root / path).read_text().split()).lower()
        assert "never mock" in text and "cultural remarks" in text
        assert "never ask about culture" not in text
        assert "never ask about a person's culture" not in text


def test_a_good_question_is_kept():
    assessment = ClarificationAssessment(
        findings=[], question="What kind of outfit?", question_category="outfit_type")
    result = verify_assessment(assessment, "a party", score_request("a party"))
    assert result["question"] == "What kind of outfit?"


# --- wiring -----------------------------------------------------------------

@pytest.mark.parametrize("text", ["what is the weather in Paris", "Blue dress for"])
def test_code_decided_messages_never_build_a_crew(text):
    with patch.object(crew_module, "Crew") as crew:
        result = Shopai().run_clarification(text, text)
    crew.assert_not_called()
    assert result["source"] == "code"


def test_the_hook_runs_before_the_agent_is_built():
    order = []
    shopai = Shopai()
    shopai._clarify_with_agent = MagicMock(
        side_effect=lambda *a: order.append("agent") or {"source": "agent", "tier": "low"})
    with patch.object(crew_module, "before_agent_hook",
                      side_effect=lambda *a: order.append("hook")):
        shopai.run_clarification("a party", "a party")
    assert order == ["hook", "agent"]


def test_nothing_checks_or_retries_the_agent_after_it_runs():
    shopai = Shopai()
    shopai._clarifier_tool_names = MagicMock(return_value=[])
    with patch.object(crew_module, "Crew", side_effect=RuntimeError("down")), \
         patch.object(crew_module, "Task") as task:
        shopai.run_clarification("a party", "a party")
    assert "guardrail" not in task.call_args.kwargs
