"""The clarifier answers with thinking switched off; other agents keep the default."""
from shopai.llm import default_llm, llm_for


def test_llm_for_can_switch_thinking_off():
    assert llm_for("m", thinking=False).reasoning_effort == "none"


def test_thinking_is_left_alone_by_default():
    assert llm_for("m").reasoning_effort is None
    assert default_llm().reasoning_effort is None


def test_clarifier_agent_has_thinking_off():
    from shopai.crew import Shopai

    agent = Shopai().clarification_agent()
    assert agent.llm.reasoning_effort == "none"
