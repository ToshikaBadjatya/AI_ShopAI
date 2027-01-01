"""The save step: the model judges, code checks every item before storing."""

from unittest.mock import MagicMock

from shopai.write_memory import (
    WriteItem,
    WriteJudgement,
    apply_judgement,
)

TEXT = "I'm a size M and I hate orange, also my sister wears size L"


def _item(**kw):
    base = dict(
        store="profile", key="size_top", value="M", evidence="size M",
        verdict="keep", reason="stated",
    )
    base.update(kw)
    return WriteItem(**base)


def _stores():
    return MagicMock(), MagicMock()


def _apply(items, text=TEXT, user="u1", token="t"):
    profile, memories = _stores()
    result = apply_judgement(
        WriteJudgement(items=items), text, user, token,
        profile=profile, memories=memories,
    )
    return result, profile, memories


def test_a_kept_profile_fact_is_saved_as_a_field():
    result, profile, _ = _apply([_item()])
    profile.save_user_info.assert_called_once_with("u1", {"size_top": "M"}, "t")
    assert result == {"saved": 1, "dropped": 0}


def test_a_kept_memory_fact_is_remembered_from_the_shopper():
    item = _item(
        store="memory", key="dislikes-orange", value="Dislikes orange",
        evidence="hate orange", memory_type="color_preference",
    )
    result, _, memories = _apply([item])
    memories.remember.assert_called_once_with(
        "u1", "color_preference", "dislikes-orange", "Dislikes orange", "user"
    )
    assert result["saved"] == 1


def test_skipped_items_are_not_stored():
    result, profile, memories = _apply([_item(verdict="skip")])
    profile.save_user_info.assert_not_called()
    memories.remember.assert_not_called()
    assert result == {"saved": 0, "dropped": 0}


def test_evidence_not_in_the_shoppers_words_is_dropped():
    result, profile, _ = _apply([_item(evidence="size XL")])
    profile.save_user_info.assert_not_called()
    assert result == {"saved": 0, "dropped": 1}


def test_evidence_must_match_whole_words():
    result, profile, _ = _apply([_item(evidence="ize M")])
    profile.save_user_info.assert_not_called()
    assert result["dropped"] == 1


def test_unknown_profile_field_is_dropped():
    result, profile, _ = _apply([_item(key="credit_card")])
    profile.save_user_info.assert_not_called()
    assert result["dropped"] == 1


def test_details_is_not_a_writable_key_for_the_model():
    result, profile, _ = _apply([_item(key="details")])
    profile.save_user_info.assert_not_called()
    assert result["dropped"] == 1


def test_unknown_memory_type_is_dropped():
    item = _item(store="memory", key="k", value="v", evidence="hate orange", memory_type="secrets")
    result, _, memories = _apply([item])
    memories.remember.assert_not_called()
    assert result["dropped"] == 1


def test_a_list_field_accepts_a_list_and_a_text_field_accepts_text():
    item = _item(key="colors_to_avoid", value=["orange"], evidence="hate orange")
    _, profile, _ = _apply([item])
    profile.save_user_info.assert_called_once_with("u1", {"colors_to_avoid": ["orange"]}, "t")


def test_a_wrong_value_type_is_dropped():
    result, profile, _ = _apply([_item(value=["M"])])
    profile.save_user_info.assert_not_called()
    assert result["dropped"] == 1


def test_no_user_writes_nothing():
    result, profile, memories = _apply([_item()], user="")
    profile.save_user_info.assert_not_called()
    memories.remember.assert_not_called()
    assert result == {"saved": 0, "dropped": 1}


def test_a_failing_store_never_raises_and_counts_as_dropped():
    profile, memories = _stores()
    profile.save_user_info.side_effect = RuntimeError("boom")
    result = apply_judgement(
        WriteJudgement(items=[_item()]), TEXT, "u1", "t",
        profile=profile, memories=memories,
    )
    assert result == {"saved": 0, "dropped": 1}


def test_dropped_items_log_no_message_text(caplog):
    caplog.set_level("DEBUG")
    _apply([_item(evidence="size XL", value="SECRETVALUE")])
    assert "SECRETVALUE" not in caplog.text
    assert "size XL" not in caplog.text
