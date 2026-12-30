"""manageMemories: per-user typed memories on Mem0, with hybrid matching."""

import itertools
from unittest.mock import patch

import pytest

from shopai.memory import manage_memories as mm
from shopai.memory.manage_memories import ManageMemories, MemoryType, Source


class FakeMem0:
    """Just enough of the Mem0 client: per-user store, scripted similarity.

    `lag=True` hides new memories from get_all and search until `flush()`,
    the way Mem0 does for a couple of minutes after an add.
    """

    def __init__(self, lag=False, with_ids=True):
        self.store: dict[str, dict] = {}
        self.hidden: list[str] = []
        self.lag, self.with_ids = lag, with_ids
        self.similarity: dict[tuple[str, str], float] = {}
        self.calls: list[tuple] = []
        self.filters_seen: list[dict] = []
        self._ids = itertools.count(1)

    def _visible(self, user_id):
        return [dict(e) for i, e in self.store.items() if e["user_id"] == user_id and i not in self.hidden]

    def flush(self):
        self.hidden.clear()

    def add(self, text, user_id, metadata=None, infer=None, **_):
        self.calls.append(("add", text, user_id, metadata, infer))
        memory_id = f"m{next(self._ids)}"
        self.store[memory_id] = {"id": memory_id, "memory": text, "user_id": user_id, "metadata": dict(metadata or {})}
        if self.lag:
            self.hidden.append(memory_id)
        return {"results": [{"id": memory_id}]} if self.with_ids else {"results": [{"status": "PENDING"}]}

    def update(self, memory_id, text=None, metadata=None):
        self.calls.append(("update", memory_id, text, metadata))
        if text is not None:
            self.store[memory_id]["memory"] = text
        if metadata is not None:
            self.store[memory_id]["metadata"] = dict(metadata)
        return {}

    def get_all(self, filters):
        self.filters_seen.append(dict(filters))
        return {"results": self._visible(filters["user_id"])}

    def search(self, query, filters, top_k=10, **_):
        self.filters_seen.append(dict(filters))
        found = []
        for entry in self._visible(filters["user_id"]):
            score = self.similarity.get((query, entry["memory"]), 0.0)
            found.append({**entry, "score": score})
        return {"results": sorted(found, key=lambda e: -e["score"])[:top_k]}

    def delete(self, memory_id, **_):
        self.calls.append(("delete", memory_id))
        self.store.pop(memory_id, None)
        return {}

    def delete_all(self, user_id):
        self.calls.append(("delete_all", user_id))
        for i in [i for i, e in self.store.items() if e["user_id"] == user_id]:
            del self.store[i]
        return {}


@pytest.fixture
def fake():
    return FakeMem0()


@pytest.fixture(autouse=True)
def _clock():
    """Each write gets a later last_updated, so ordering is deterministic."""
    ticks = itertools.count(1)
    with patch.object(mm, "_now", side_effect=lambda: f"2026-12-30T00:00:{next(ticks):02d}+00:00"):
        yield


def _store(fake):
    with patch.object(mm, "_client", return_value=fake):
        yield ManageMemories()


@pytest.fixture
def mem(fake):
    yield from _store(fake)


def _put(mem, user="u1", type="color_preference", key="k", text="Avoids yellow.", source="user", **kw):
    return mem.remember(user, type, key, text, source, **kw)


# --------------------------------------------------------------------- writing

def test_remember_stores_the_sentence_verbatim_with_its_metadata(mem, fake):
    result = _put(mem, conversation_id="c1")

    assert result["action"] == "created"
    kind, text, user, meta, infer = fake.calls[0]
    assert (kind, text, user, infer) == ("add", "Avoids yellow.", "u1", False)
    assert meta["type"] == "color_preference" and meta["key"] == "k" and meta["source"] == "user"
    assert meta["conversation_id"] == "c1" and meta["last_updated"]


def test_the_same_type_and_key_updates_instead_of_adding(mem, fake):
    _put(mem, text="Avoids yellow.")
    fake.flush()
    result = _put(mem, text="Avoids yellow and orange.")

    assert result["action"] == "updated_exact"
    assert len(fake.store) == 1
    entry = next(iter(fake.store.values()))
    assert entry["memory"] == "Avoids yellow and orange."
    assert entry["metadata"]["previous"] == "Avoids yellow."


def test_a_different_key_adds_a_new_memory(mem, fake):
    _put(mem, key="a", text="Avoids yellow.")
    fake.flush()
    _put(mem, key="b", text="Likes navy.")

    assert len(fake.store) == 2


def test_a_close_memory_of_the_same_type_is_updated_in_place(mem, fake):
    _put(mem, key="avoid", text="Avoids yellow.")
    fake.flush()
    fake.similarity[("Yellow washes me out.", "Avoids yellow.")] = 0.9

    result = _put(mem, key="other", text="Yellow washes me out.")

    assert result["action"] == "updated_semantic"
    assert result["matched_id"] == "m1" and result["score"] == 0.9
    assert len(fake.store) == 1
    entry = fake.store["m1"]
    assert entry["memory"] == "Yellow washes me out."
    assert entry["metadata"]["previous"] == "Avoids yellow."
    assert entry["metadata"]["key"] == "avoid"


def test_a_related_score_adds_a_new_memory_linked_to_its_neighbour(mem, fake):
    _put(mem, key="a", text="Avoids yellow.")
    fake.flush()
    fake.similarity[("Avoids orange.", "Avoids yellow.")] = 0.75

    result = _put(mem, key="b", text="Avoids orange.")

    assert result["action"] == "created"
    assert len(fake.store) == 2
    assert fake.store[result["id"]]["metadata"]["related_to"] == "m1"


def test_a_low_score_adds_a_plain_new_memory(mem, fake):
    _put(mem, key="a", text="Avoids yellow.")
    fake.flush()
    fake.similarity[("Likes silk.", "Avoids yellow.")] = 0.2

    result = _put(mem, key="b", text="Likes silk.")

    assert "related_to" not in fake.store[result["id"]]["metadata"]


def test_a_close_memory_of_another_type_is_never_merged(mem, fake):
    _put(mem, type="color_preference", key="a", text="Avoids yellow.")
    fake.flush()
    fake.similarity[("Avoids yellow.", "Avoids yellow.")] = 0.99

    result = _put(mem, type="suggestions_rejected", key="a2", text="Avoids yellow.")

    assert result["action"] == "created"
    assert len(fake.store) == 2


def test_another_users_memories_are_never_matched_or_merged(mem, fake):
    _put(mem, user="u1", key="a", text="Avoids yellow.")
    fake.flush()
    fake.similarity[("Avoids yellow.", "Avoids yellow.")] = 0.99

    result = _put(mem, user="u2", key="a", text="Avoids yellow.")

    assert result["action"] == "created"
    assert {e["user_id"] for e in fake.store.values()} == {"u1", "u2"}


# ---------------------------------------------------- Mem0's delay, hybrid write

def test_a_rewrite_inside_mem0s_delay_updates_the_pending_memory_not_a_duplicate():
    fake = FakeMem0(lag=True)
    with patch.object(mm, "_client", return_value=fake):
        mem = ManageMemories()
        _put(mem, key="a", text="Avoids yellow.")
        result = _put(mem, key="a", text="Avoids yellow tones.")

    assert result["action"] == "updated_exact"
    assert len(fake.store) == 1
    assert fake.store["m1"]["memory"] == "Avoids yellow tones."


def test_a_near_identical_sentence_inside_the_delay_is_matched_lexically():
    fake = FakeMem0(lag=True)
    with patch.object(mm, "_client", return_value=fake):
        mem = ManageMemories()
        _put(mem, key="a", text="Avoids yellow.")
        result = _put(mem, key="b", text="Avoids the yellow.")

    assert result["action"] == "updated_semantic"
    assert len(fake.store) == 1


def test_a_pending_write_with_no_known_id_is_not_duplicated():
    fake = FakeMem0(lag=True, with_ids=False)
    with patch.object(mm, "_client", return_value=fake):
        mem = ManageMemories()
        _put(mem, key="a", text="Avoids yellow.")
        result = _put(mem, key="a", text="Avoids yellow tones.")

    assert result["action"] == "pending"
    assert len(fake.store) == 1


# ------------------------------------------- identical and opposite statements

def _writes(fake):
    return [c[0] for c in fake.calls if c[0] in ("add", "update", "delete")]


def test_an_identical_sentence_under_the_same_key_changes_nothing(mem, fake):
    _put(mem, key="k1", text="I like blue.")
    fake.flush()
    stored = {k: dict(v) for k, v in fake.store.items()}
    before = len(_writes(fake))

    result = _put(mem, key="k1", text="I like blue.")

    assert result["action"] == "unchanged"
    assert len(_writes(fake)) == before
    assert fake.store == stored


def test_an_identical_sentence_under_another_key_adds_no_duplicate(mem, fake):
    _put(mem, key="k1", text="I like blue.")
    fake.flush()
    before = len(_writes(fake))

    result = _put(mem, key="k2", text="I like blue.")

    assert result["action"] == "unchanged" and result["id"] == "m1"
    assert len(fake.store) == 1 and len(_writes(fake)) == before


def test_case_and_punctuation_do_not_make_a_sentence_new(mem, fake):
    _put(mem, key="k1", text="I like blue.")
    fake.flush()

    assert _put(mem, key="k2", text="i LIKE  blue")["action"] == "unchanged"
    assert len(fake.store) == 1


def test_an_identical_sentence_inside_mem0s_delay_adds_no_duplicate():
    fake = FakeMem0(lag=True)
    with patch.object(mm, "_client", return_value=fake):
        mem = ManageMemories()
        _put(mem, key="k1", text="I like blue.")
        result = _put(mem, key="k2", text="I like blue.")

    assert result["action"] == "unchanged"
    assert len(fake.store) == 1


@pytest.mark.parametrize("first, second", [
    ("I like blue.", "I hate blue."),
    ("I like blue.", "I don't like blue."),
    ("I like blue.", "I do not like blue"),
    ("I hate blue.", "I love blue."),
    ("I love blue.", "I really dislike blue."),
    ("I like party makeup.", "I hate party makeup."),
    ("I avoid yellow.", "I enjoy yellow."),
])
def test_an_opposite_statement_updates_the_old_one_even_under_a_new_key(mem, fake, first, second):
    _put(mem, key="k1", text=first)
    fake.flush()

    result = _put(mem, key="k2", text=second)

    assert result["action"] == "updated_opposite"
    assert result["matched_id"] == "m1"
    assert len(fake.store) == 1
    entry = fake.store["m1"]
    assert entry["memory"] == second
    assert entry["metadata"]["previous"] == first
    assert entry["metadata"]["key"] == "k1"


def test_an_opposite_statement_under_the_same_key_still_updates(mem, fake):
    _put(mem, key="k1", text="I like blue.")
    fake.flush()

    result = _put(mem, key="k1", text="I hate blue.")

    assert result["action"] == "updated_exact"
    assert fake.store["m1"]["memory"] == "I hate blue."


def test_an_opposite_statement_inside_mem0s_delay_updates_the_pending_memory():
    fake = FakeMem0(lag=True)
    with patch.object(mm, "_client", return_value=fake):
        mem = ManageMemories()
        _put(mem, key="k1", text="I like blue.")
        result = _put(mem, key="k2", text="I hate blue.")

    assert result["action"] == "updated_opposite"
    assert len(fake.store) == 1 and fake.store["m1"]["memory"] == "I hate blue."


@pytest.mark.parametrize("first, second", [
    ("I like blue.", "I like red."),
    ("I like party makeup.", "I like event makeup."),
    ("I like party makeup.", "I hate office makeup."),
    ("I like party makeup.", "I like party shoes."),
    ("I like blue.", "I really love blue."),
    ("I hate blue.", "I can't stand blue."),
])
def test_a_different_subject_or_the_same_leaning_is_not_treated_as_opposite(mem, fake, first, second):
    _put(mem, key="k1", text=first)
    fake.flush()

    result = _put(mem, key="k2", text=second)

    assert result["action"] == "created"
    assert len(fake.store) == 2


def test_an_opposite_statement_of_another_type_or_user_is_not_merged(mem, fake):
    _put(mem, user="u1", type="color_preference", key="k1", text="I like blue.")
    fake.flush()

    other_type = _put(mem, user="u1", type="suggestions_rejected", key="k2", text="I hate blue.")
    other_user = _put(mem, user="u2", type="color_preference", key="k1", text="I hate blue.")

    assert other_type["action"] == "created" and other_user["action"] == "created"
    assert fake.store["m1"]["memory"] == "I like blue."


# ------------------------------------------------------------ one user at a time

def test_the_same_sentence_from_another_user_is_their_own_memory(mem, fake):
    _put(mem, user="u1", key="k1", text="I like blue.")
    fake.flush()

    result = _put(mem, user="u2", key="k2", text="I like blue.")

    assert result["action"] == "created"
    assert sorted((e["user_id"], e["memory"]) for e in fake.store.values()) == [("u1", "I like blue."), ("u2", "I like blue.")]


def test_the_same_key_and_sentence_for_two_users_are_two_memories(mem, fake):
    _put(mem, user="u1", key="k1", text="I like blue.")
    fake.flush()

    result = _put(mem, user="u2", key="k1", text="I like blue.")

    assert result["action"] == "created" and len(fake.store) == 2


def test_an_opposite_statement_from_another_user_never_touches_this_users_memory(mem, fake):
    _put(mem, user="u1", key="k1", text="I like blue.")
    fake.flush()
    stored = dict(fake.store["m1"])

    result = _put(mem, user="u2", key="k2", text="I hate blue.")

    assert result["action"] == "created"
    assert fake.store["m1"] == stored


def test_mem0s_delay_window_is_kept_per_user():
    fake = FakeMem0(lag=True)
    with patch.object(mm, "_client", return_value=fake):
        mem = ManageMemories()
        _put(mem, user="u1", key="k1", text="I like blue.")
        same_sentence = _put(mem, user="u2", key="k2", text="I like blue.")
        opposite = _put(mem, user="u2", key="k3", text="I hate blue.")

    assert same_sentence["action"] == "created"
    assert opposite["action"] == "updated_opposite" and opposite["matched_id"] == same_sentence["id"]
    assert fake.store["m1"]["memory"] == "I like blue." and fake.store["m1"]["user_id"] == "u1"


def test_forgetting_one_user_leaves_another_users_pending_write_alone():
    fake = FakeMem0(lag=True)
    with patch.object(mm, "_client", return_value=fake):
        mem = ManageMemories()
        _put(mem, user="u1", key="k1", text="I like blue.")
        mem.forget("u2")
        again = _put(mem, user="u1", key="k2", text="I like blue.")

    assert again["action"] == "unchanged"
    assert fake.store["m1"]["memory"] == "I like blue."


def test_every_read_and_write_names_only_the_user_it_is_for(mem, fake):
    _put(mem, user="u1", key="a", text="I like blue.")
    _put(mem, user="u2", key="a", text="I like red.")
    fake.flush()
    fake.filters_seen.clear()
    fake.calls.clear()

    _put(mem, user="u1", key="b", text="I hate blue.")
    _put(mem, user="u1", key="b", text="I hate blue.")
    mem.recall("u1", query="blue")
    mem.forget("u1", type="color_preference")

    assert fake.filters_seen and all(f == {"user_id": "u1"} for f in fake.filters_seen)
    touched = [c[1] for c in fake.calls if c[0] in ("update", "delete")]
    assert touched and all(fake.store.get(i, {"user_id": "u1"})["user_id"] == "u1" for i in touched)
    assert [e["memory"] for e in fake.store.values() if e["user_id"] == "u2"] == ["I like red."]


# --------------------------------------------------------------------- reading

def test_recall_without_a_query_lists_the_types_memories_for_that_user_only(mem, fake):
    _put(mem, user="u1", type="color_preference", key="a", text="Avoids yellow.")
    _put(mem, user="u1", type="sizing_fit", key="b", text="Wears M.")
    _put(mem, user="u2", type="color_preference", key="a", text="Loves red.")
    fake.flush()

    found = mem.recall("u1", type="color_preference")

    assert [m["description"] for m in found] == ["Avoids yellow."]
    assert found[0]["match"] == "exact"


def test_recall_with_a_query_returns_semantic_matches_above_the_threshold(mem, fake):
    _put(mem, key="a", text="Avoids yellow.")
    _put(mem, key="b", text="Likes silk.")
    fake.flush()
    fake.similarity[("yellow", "Avoids yellow.")] = 0.8
    fake.similarity[("yellow", "Likes silk.")] = 0.1

    found = mem.recall("u1", query="yellow")

    assert [m["description"] for m in found] == ["Avoids yellow."]
    assert found[0]["match"] == "semantic" and found[0]["score"] == 0.8


def test_the_newer_statement_ranks_first_when_two_memories_conflict(mem, fake):
    _put(mem, key="washes", text="Yellow washes me out.")
    _put(mem, key="great", text="Yellow looks great on me.")
    fake.flush()
    fake.similarity[("yellow", "Yellow washes me out.")] = 0.95
    fake.similarity[("yellow", "Yellow looks great on me.")] = 0.85

    found = mem.recall("u1", query="yellow")

    assert [m["description"] for m in found] == ["Yellow looks great on me.", "Yellow washes me out."]


def test_a_limit_keeps_the_newest_not_the_most_similar(mem, fake):
    _put(mem, key="washes", text="Yellow washes me out.")
    _put(mem, key="great", text="Yellow looks great on me.")
    fake.flush()
    fake.similarity[("yellow", "Yellow washes me out.")] = 0.99
    fake.similarity[("yellow", "Yellow looks great on me.")] = 0.60

    found = mem.recall("u1", query="yellow", limit=1)

    assert [m["description"] for m in found] == ["Yellow looks great on me."]


def test_re_ranking_uses_the_time_a_memory_was_last_updated(mem, fake):
    _put(mem, key="washes", text="Yellow washes me out.")
    _put(mem, key="great", text="Yellow looks great on me.")
    fake.flush()
    _put(mem, key="washes", text="Yellow washes me out, truly.")   # updated last, so now the newest
    fake.similarity[("yellow", "Yellow washes me out, truly.")] = 0.9
    fake.similarity[("yellow", "Yellow looks great on me.")] = 0.9

    found = mem.recall("u1", query="yellow")

    assert found[0]["description"] == "Yellow washes me out, truly."


def test_a_key_hit_and_a_semantic_hit_of_the_same_memory_appear_once(mem, fake):
    _put(mem, key="a", text="Avoids yellow.")
    fake.flush()
    fake.similarity[("yellow", "Avoids yellow.")] = 0.9

    found = mem.recall("u1", key="a", query="yellow")

    assert len(found) == 1 and found[0]["match"] == "exact"


# ------------------------------------------------------------------- forgetting

def test_forget_by_key_removes_only_that_memory(mem, fake):
    _put(mem, key="a", text="One.")
    _put(mem, key="b", text="Two.")
    fake.flush()

    assert mem.forget("u1", key="a", type="color_preference") == {"deleted": 1}
    assert [e["memory"] for e in fake.store.values()] == ["Two."]


def test_forget_by_type_leaves_other_types_and_other_users(mem, fake):
    _put(mem, user="u1", type="color_preference", key="a", text="One.")
    _put(mem, user="u1", type="sizing_fit", key="b", text="Two.")
    _put(mem, user="u2", type="color_preference", key="a", text="Three.")
    fake.flush()

    assert mem.forget("u1", type="color_preference") == {"deleted": 1}
    assert sorted(e["memory"] for e in fake.store.values()) == ["Three.", "Two."]


def test_forget_with_nothing_else_removes_everything_for_that_user_only(mem, fake):
    _put(mem, user="u1", key="a", text="One.")
    _put(mem, user="u2", key="a", text="Two.")
    fake.flush()

    assert mem.forget("u1") == {"deleted": 1}
    assert ("delete_all", "u1") in fake.calls
    assert [e["user_id"] for e in fake.store.values()] == ["u2"]


# ------------------------------------------------------------------ validation

@pytest.mark.parametrize("user", ["", None])
def test_a_missing_user_id_raises_on_every_call(mem, user):
    with pytest.raises(ValueError):
        mem.remember(user, "color_preference", "k", "x", "user")
    with pytest.raises(ValueError):
        mem.recall(user)
    with pytest.raises(ValueError):
        mem.forget(user)


def test_an_unknown_type_or_source_raises_before_anything_is_written(mem, fake):
    with pytest.raises(ValueError):
        mem.remember("u1", "favourite_snack", "k", "x", "user")
    with pytest.raises(ValueError):
        mem.remember("u1", "color_preference", "k", "x", "a_stranger")
    assert fake.calls == []


def test_the_four_requested_types_exist():
    names = {t.value for t in MemoryType}
    assert {"clarification_mem", "suggestions_rejected", "cultural_context_memory", "body_persona_memory"} <= names
    assert {s.value for s in Source} == {"user", "agent", "history"}


def test_it_is_registered_on_the_memory_manager():
    from shopai.memory import memory

    assert isinstance(memory.memories, ManageMemories)


def test_the_abc_aliases_use_the_user_id_as_the_key(mem, fake):
    mem.write("u1", {"type": "sizing_fit", "key": "m", "description": "Wears M.", "source": "user"})
    fake.flush()

    assert mem.read("u1", type="sizing_fit")[0]["description"] == "Wears M."
    assert mem.delete("u1") is True
