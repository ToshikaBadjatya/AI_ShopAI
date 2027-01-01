from unittest.mock import patch

from shopai.crew import Shopai


def test_clarification_agent_is_configured():
    agent = Shopai().clarification_agent()
    assert agent.role
    assert agent.goal


def test_clarification_agent_is_not_part_of_the_recommendation_crew():
    """It runs before the crew; only requests ready to plan ever reach it."""
    crew = Shopai().recommendation_crew("run-1")
    roles = [a.role for a in crew.agents]
    assert not any("clarif" in role.lower() for role in roles)


def test_clarification_agent_does_not_delegate():
    """It asks the user; it has no one to hand work to."""
    agent = Shopai().clarification_agent()
    assert agent.allow_delegation is False


def test_clarification_agent_uses_the_default_model_with_thinking_off():
    shopai = Shopai()
    clarifier = shopai.clarification_agent().llm
    default = shopai.recommendation_agent().llm
    assert clarifier.model == default.model
    assert clarifier.reasoning_effort == "none"
    assert default.reasoning_effort is None


from unittest.mock import MagicMock, patch

from shopai.clarification import CategoryFinding, ClarificationAssessment


def _crew_returning(pydantic):
    crew = MagicMock()
    crew.kickoff.return_value = MagicMock(pydantic=pydantic)
    return crew


def test_agent_carries_the_four_read_tools():
    agent = Shopai().clarification_agent("run-1", "tok")
    assert {t.name for t in agent.tools} == {
        "lookup_category_terms", "get_user_profile", "recall_memories",
        "load_clarification_reference",
    }


def test_agent_carries_only_the_tools_it_is_given_by_name():
    agent = Shopai().clarification_agent("run-1", "tok", tool_names=["get_user_profile"])
    assert {t.name for t in agent.tools} == {"get_user_profile"}


def test_the_backstory_does_not_name_tools_that_may_not_be_attached():
    agent = Shopai().clarification_agent("run-1", "tok")
    for name in ("lookup_category_terms", "get_user_profile"):
        assert name not in agent.backstory


def test_run_clarification_selects_tools_for_the_shoppers_message():
    from shopai.tools.registry import tools_for

    shopai = Shopai()
    chosen = [t for t in tools_for("clarification_agent")
              if t.name in ("lookup_category_terms", "load_clarification_reference")]
    with patch("shopai.crew.select_tools", return_value=chosen) as select, \
         patch.object(shopai, "clarification_agent", wraps=shopai.clarification_agent) as build, \
         patch("shopai.crew.Crew", return_value=_crew_returning(
             ClarificationAssessment(findings=[], question="What's the occasion?", question_category="event"))):
        shopai.run_clarification("Want a cool outfit", "Want a cool outfit", "run-1", "tok")

    select.assert_called_once_with(
        "clarification_agent", "Want a cool outfit", k=2, pin=("load_clarification_reference",)
    )
    assert set(build.call_args.kwargs["tool_names"]) == {
        "lookup_category_terms", "load_clarification_reference"}


def test_a_selection_failure_gives_the_clarifier_all_its_tools_not_the_fallback():
    shopai = Shopai()
    with patch("shopai.crew.select_tools", side_effect=RuntimeError("boom")), \
         patch.object(shopai, "clarification_agent", wraps=shopai.clarification_agent) as build, \
         patch("shopai.crew.Crew", return_value=_crew_returning(
             ClarificationAssessment(findings=[], question="What's the occasion?", question_category="event"))):
        result = shopai.run_clarification("Want a cool outfit", "Want a cool outfit", "run-1", "tok")

    assert build.call_args.kwargs.get("tool_names") is None
    assert result["source"] == "agent"


def test_a_high_keyword_result_skips_the_agent_entirely():
    shopai = Shopai()
    with patch("shopai.crew.Crew") as crew_cls:
        result = shopai.run_clarification(
            "black fitted midi dress for a cocktail party with gold jewellery",
            "black fitted midi dress for a cocktail party with gold jewellery",
        )
    crew_cls.assert_not_called()
    assert result["tier"] == "high" and result["source"] == "keyword"


def test_the_agent_can_rescue_a_request_the_word_list_misses():
    text = "something for my cousin's mehndi in a kurta set, mint tones"
    assessment = ClarificationAssessment(findings=[
        CategoryFinding(category="event", status="stated", evidence="cousin's mehndi"),
        CategoryFinding(category="outfit_type", status="stated", evidence="kurta set"),
        CategoryFinding(category="colors", status="stated", evidence="mint tones"),
    ])
    shopai = Shopai()
    with patch("shopai.crew.Crew", return_value=_crew_returning(assessment)):
        result = shopai.run_clarification(text, text)
    assert result["source"] == "agent" and result["tier"] == "high"


def test_agent_failure_falls_back_to_the_keyword_scorer():
    """Review Focus 3."""
    shopai = Shopai()
    crew = MagicMock()
    crew.kickoff.side_effect = RuntimeError("model unreachable")
    with patch("shopai.crew.Crew", return_value=crew):
        result = shopai.run_clarification("Want a cool outfit", "Want a cool outfit")
    assert result["source"] == "fallback" and result["question"]


def test_missing_structured_output_falls_back():
    shopai = Shopai()
    with patch("shopai.crew.Crew", return_value=_crew_returning(None)):
        result = shopai.run_clarification("Want a cool outfit", "Want a cool outfit")
    assert result["source"] == "fallback"


def test_the_clarifier_is_bounded_so_the_fallback_fires_before_the_app_gives_up():
    """Important 4: the Android read timeout is 120 s."""
    agent = Shopai().clarification_agent()
    assert agent.max_execution_time is not None and agent.max_execution_time <= 60
    assert agent.max_iter <= 5


def test_run_clarification_gives_the_keyword_result_to_the_verifier():
    """Important 3, end to end: an agent returning nothing must not erase 'wedding guest dress'."""
    empty = ClarificationAssessment(findings=[])
    with patch("shopai.crew.Crew", return_value=_crew_returning(empty)):
        result = Shopai().run_clarification("wedding guest dress", "wedding guest dress")
    assert set(result["present"]) == {"event", "outfit_type"}
