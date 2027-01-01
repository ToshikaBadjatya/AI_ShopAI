"""thinking=False has to reach the gateway, not just sit on the LLM object.

CrewAI forwards `reasoning_effort` only for OpenAI o1 models, so for any other
model id it was silently dropped and the model kept thinking.
"""

from shopai.llm import llm_for

MESSAGES = [{"role": "user", "content": "x"}]


def test_thinking_off_is_sent_in_the_request():
    params = llm_for("qwen3:latest", thinking=False)._prepare_completion_params(MESSAGES)
    assert params["reasoning_effort"] == "none"


def test_thinking_on_leaves_the_request_alone():
    params = llm_for("qwen3:latest", thinking=True)._prepare_completion_params(MESSAGES)
    assert "reasoning_effort" not in params
