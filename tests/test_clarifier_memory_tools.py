"""The clarifier's read tools and the reference loader.

The stores are fakes. What is under test is what the code guarantees whatever
the model does: Mem0 is read only for a user Supabase itself accepted, a read
that fails degrades to nothing, and the loader can open only the skill's own
reference files. Values are invented.
"""

import json
from unittest.mock import patch

import pytest

from shopai.tools import clarification_tools as ct

TOKEN = "a-token"


def out(tool, **kwargs):
    return json.loads(tool._run(**kwargs))


@pytest.fixture
def stores():
    with patch.object(ct, "memory") as mem:
        mem.persistent_user_info.fetch_user_context.return_value = {
            "known": {"body": {"body_type": "curvy"}}, "facts": ["Body type: curvy"],
            "missing": ["height"], "updated_at": "t"}
        mem.memories.recall.return_value = [{"key": "avoid_yellow", "description": "Avoids yellow."}]
        with patch.object(ct, "verified_user_id", side_effect=lambda t: "user-alice" if t else ""), \
                patch.object(ct, "user_id_from_token", return_value="user-alice"):
            yield mem


# ---------------------------------------------------------- profile read

def test_the_profile_tool_returns_facts_known_and_missing(stores):
    result = out(ct.GetUserProfileTool(access_token=TOKEN))
    assert result["facts"] == ["Body type: curvy"]
    assert result["known"] == {"body": {"body_type": "curvy"}}
    assert result["missing"] == ["height"]


def test_the_profile_tool_reads_for_the_tokens_user(stores):
    out(ct.GetUserProfileTool(access_token=TOKEN))
    stores.persistent_user_info.fetch_user_context.assert_called_once_with("user-alice", TOKEN)


def test_the_profile_tool_without_a_token_is_empty(stores):
    assert out(ct.GetUserProfileTool(access_token="")) == {}
    stores.persistent_user_info.fetch_user_context.assert_not_called()


def test_a_profile_read_failure_degrades_to_empty(stores):
    stores.persistent_user_info.fetch_user_context.side_effect = RuntimeError("expired")
    assert out(ct.GetUserProfileTool(access_token=TOKEN)) == {}


# --------------------------------------------------------------- recall

def test_recall_reads_the_verified_users_memories(stores):
    result = out(ct.RecallMemoriesTool(access_token=TOKEN), query="yellow")
    stores.memories.recall.assert_called_once_with("user-alice", type=None, query="yellow", limit=5)
    assert result["memories"][0]["key"] == "avoid_yellow"


def test_recall_can_be_limited_to_one_memory_type(stores):
    out(ct.RecallMemoriesTool(access_token=TOKEN), query="kurta", type="suggestions_rejected")
    assert stores.memories.recall.call_args.kwargs["type"] == "suggestions_rejected"


def test_an_unknown_memory_type_reads_nothing(stores):
    assert out(ct.RecallMemoriesTool(access_token=TOKEN), query="x", type="made_up")["memories"] == []
    stores.memories.recall.assert_not_called()


def test_recall_for_a_user_supabase_does_not_accept_reads_nothing(stores):
    with patch.object(ct, "verified_user_id", return_value=""):
        result = out(ct.RecallMemoriesTool(access_token=TOKEN), query="yellow")
    assert result["memories"] == []
    stores.memories.recall.assert_not_called()


def test_recall_without_a_token_reads_nothing(stores):
    assert out(ct.RecallMemoriesTool(access_token=""), query="yellow")["memories"] == []
    stores.memories.recall.assert_not_called()


def test_recall_failure_degrades_to_nothing(stores):
    stores.memories.recall.side_effect = RuntimeError("Mem0 down")
    assert out(ct.RecallMemoriesTool(access_token=TOKEN), query="x")["memories"] == []


# ------------------------------------------------------ reference loader

def test_the_four_components_are_the_references():
    assert ct.reference_names() == ["good-enough", "how-to-ask", "what-to-fetch", "when-to-fetch"]


@pytest.mark.parametrize("name", ct.reference_names())
def test_each_reference_loads(name):
    result = out(ct.LoadClarificationReferenceTool(), name=name)
    assert result["name"] == name and result["reference"].strip()


@pytest.mark.parametrize("name", ["../SKILL", "../../pyproject", "nope", "", "/etc/passwd", "how-to-ask.md"])
def test_an_unknown_or_escaping_name_lists_the_valid_names(name):
    result = out(ct.LoadClarificationReferenceTool(), name=name)
    assert "reference" not in result
    assert result["available"] == ct.reference_names()


# ------------------------------------------------------------- the set

def test_the_factory_returns_the_four_read_tools():
    names = {t.name for t in ct.clarification_context_tools("r1", TOKEN)}
    assert names == {"lookup_category_terms", "get_user_profile", "recall_memories",
                     "load_clarification_reference"}
