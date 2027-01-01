import pytest
import json
from unittest.mock import patch

from shopai.tools.clarification_tools import (
    GetUserProfileTool, LookupCategoryTermsTool,
    clarification_context_tools,
)


def test_lookup_reports_the_category_of_an_exact_word():
    out = json.loads(LookupCategoryTermsTool()._run("breezy sundress"))
    by_word = {w["word"]: w for w in out["words"]}
    assert "silhouette" in by_word["breezy"]["exact"]
    assert "outfit_type" in by_word["sundress"]["exact"]


def test_lookup_offers_close_matches_as_hints_only():
    out = json.loads(LookupCategoryTermsTool()._run("pastle"))
    word = out["words"][0]
    assert word["exact"] == []
    assert any(c["term"] == "pastel" for c in word["close"])


def test_cool_is_not_reported_as_a_colour():
    out = json.loads(LookupCategoryTermsTool()._run("cool"))
    assert out["words"][0]["exact"] == []


def test_profile_returns_only_styling_preferences():
    row = {"user_id": "u1", "preferred_pieces": ["kurta"], "colors_that_work": ["sage"],
           "preferred_styles": ["minimal"], "details": {"phone": "123"}}
    with patch("shopai.tools.clarification_tools.memory") as mem:
        mem.user_info.read.return_value = row
        out = json.loads(GetUserProfileTool(access_token="tok")._run())
    assert out["preferred_pieces"] == ["kurta"]
    assert "user_id" not in out and "details" not in out


def test_profile_without_a_token_is_empty():
    assert json.loads(GetUserProfileTool(access_token="")._run()) == {}


def test_factory_returns_the_two_context_tools():
    names = {t.name for t in clarification_context_tools("r1", "tok")}
    assert names == {"lookup_category_terms", "get_user_profile"}
