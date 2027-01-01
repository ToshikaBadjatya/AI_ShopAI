"""The how-to-clarify skill: valid, short, and consistent with the code it describes."""

import re
from pathlib import Path

from crewai.skills.loader import discover_skills

from shopai import clarity
from shopai.clarification import QUESTION_FOR_GAP
from shopai.crew import SKILLS_DIR, Shopai
from shopai.tools import clarification_tools as ct
from shopai.tools.registry import TOOL_REGISTRY

SKILL_DIR = Path(SKILLS_DIR) / "how-to-clarify"
REFERENCES = SKILL_DIR / "references"
MAX_INDEX_WORDS = 200
MAX_REFERENCE_WORDS = 220
TOOL_NAMES = {t.name for t in TOOL_REGISTRY}


def test_the_skills_directory_holds_exactly_the_clarify_skill():
    skills = discover_skills(Path(SKILLS_DIR))
    assert [s.name for s in skills] == ["how-to-clarify"]
    assert 0 < len(skills[0].description) <= 1024


def test_the_index_is_short_because_it_is_always_in_the_prompt():
    body = (SKILL_DIR / "SKILL.md").read_text().split("---", 2)[2]
    assert len(body.split()) <= MAX_INDEX_WORDS


def test_the_index_lists_exactly_the_four_references_and_each_has_a_file():
    body = (SKILL_DIR / "SKILL.md").read_text()
    files = {p.stem for p in REFERENCES.glob("*.md")}
    assert files == set(ct.reference_names()) and len(files) == 4
    for name in files:
        assert f"`{name}`" in body


def test_each_reference_is_short():
    for path in REFERENCES.glob("*.md"):
        assert 0 < len(path.read_text().split()) <= MAX_REFERENCE_WORDS


def test_every_tool_the_skill_names_exists_and_belongs_to_the_clarifier():
    text = "\n".join(p.read_text() for p in SKILL_DIR.rglob("*.md"))
    named = {n for n in re.findall(r"`([a-z_]+)`", text)
             if n.startswith(("get_", "recall_", "load_", "lookup_"))}
    assert {"load_clarification_reference", "get_user_profile"} <= named
    assert named <= TOOL_NAMES
    for entry in TOOL_REGISTRY:
        if entry.name in named:
            assert entry.agents == ["clarification_agent"]


def test_good_enough_states_the_bar_the_code_applies():
    text = (REFERENCES / "good-enough.md").read_text()
    assert f"{clarity.HIGH_THRESHOLD} of {clarity.MAX_SCORE}" in text
    for dimension, weight in clarity.DIMENSION_WEIGHTS.items():
        assert dimension in text or dimension.replace("_", " ") in text
    assert f"{clarity.MEDIUM_THRESHOLD}" in text


def test_how_to_ask_names_every_category_the_code_can_ask_about():
    text = (REFERENCES / "how-to-ask.md").read_text()
    for category in QUESTION_FOR_GAP:
        assert category in text or category.replace("_", " ") in text


def test_what_to_fetch_only_names_profile_fields_that_exist():
    from shopai.memory.persistent_memory import FIELDS_BY_CATEGORY

    known = {f for fields in FIELDS_BY_CATEGORY.values() for f in fields}
    text = (REFERENCES / "what-to-fetch.md").read_text()
    fields = set(re.findall(r"`([a-z_]+)`", text)) - TOOL_NAMES - {"suggestion", "question_category"}
    fields -= {"suggestions_rejected"}
    assert fields and fields <= known


def test_the_clarification_agent_carries_the_skill():
    agent = Shopai().clarification_agent("run-1", "tok")
    assert agent.skills and [s.name for s in agent.skills] == ["how-to-clarify"]


def test_the_loader_is_always_offered_to_the_clarifier():
    from unittest.mock import patch

    from shopai.tools.registry import tools_for

    with patch("shopai.crew.select_tools") as select:
        select.return_value = [t for t in tools_for("clarification_agent")][:1]
        Shopai()._clarifier_tool_names("Want a cool outfit")
    assert select.call_args.kwargs["pin"] == ("load_clarification_reference",)
