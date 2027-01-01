"""The `live` cases of tests/scenarios/cases.json, against the real clarifier model.

Run with SHOPAI_LIVE=1. No signed-in user is needed and nothing is stored: the
token is empty and the controller is stubbed, so a request that would go to
planning stops there. Each case prints what the model said and what the shopper
would see (add -s, or -rA, to read them).
"""

import os
import re

import pytest

from shopai import crew as crew_module
from shopai.crew import Shopai

from test_scenarios import ASKS_ABOUT, as_params, check_route, converse

pytestmark = pytest.mark.skipif(
    not os.environ.get("SHOPAI_LIVE"), reason="set SHOPAI_LIVE=1 to call the real model"
)


@pytest.fixture(autouse=True)
def app_environment():
    from dotenv import load_dotenv

    load_dotenv()


@pytest.mark.parametrize("case", as_params(live=True))
def test_live_scenario(case, monkeypatch):
    said = []
    verify = crew_module.verify_assessment

    def record(assessment, *args, **kwargs):
        said.append(assessment.model_dump(exclude_defaults=True))
        return verify(assessment, *args, **kwargs)

    monkeypatch.setattr(crew_module, "verify_assessment", record)
    last = converse(case["turns"], Shopai())[-1]
    print(f"\nLIVE {case['id']}\n  model: {said}\n  shopper: {last}")

    # Not an AssertionError, so a model that is down never passes for a known gap.
    if last.get("source") == "fallback":
        raise RuntimeError("the clarifier agent failed; this is the keyword fallback")

    expect, question = case["expect"], last["question"].lower()
    check_route(expect, last)
    for category, words in expect.get("must_keep", {}).items():
        held = " ".join(last["matched"].get(category, [])).lower()
        assert all(word in held for word in words), (category, last)
    for topic in expect.get("never_ask", []):
        assert not re.search(ASKS_ABOUT[topic], question), (topic, last)
    if "must_ask" in expect:
        assert any(re.search(ASKS_ABOUT[t], question) for t in expect["must_ask"]), last
