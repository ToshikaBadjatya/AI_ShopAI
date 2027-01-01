"""PersistentUserInfo: saving and reading the profile by category.

A fake Supabase client keeps rows per user and applies a partial upsert the way
Postgres does, so the tests can check that a save touches only what it sent and
that two users never see each other's row. Values in these tests are invented.
"""

import base64
import json

import pytest

from shopai.memory import memory
from shopai.memory import persistent_memory as pm
from shopai.memory.persistent_memory import PersistentUserInfo


def token_for(user_id: str) -> str:
    def part(data: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    return f"{part({'alg': 'none'})}.{part({'sub': user_id})}.sig"


class Result:
    def __init__(self, data):
        self.data = data


class FakeTable:
    def __init__(self, db):
        self.db = db
        self._filter = None
        self._pending = None

    def select(self, *_):
        return self

    def eq(self, column, value):
        self._filter = value
        return self

    def limit(self, _):
        return self

    def upsert(self, row, on_conflict=None):
        self._pending = row
        return self

    def execute(self):
        self.db.calls.append("write" if self._pending else "read")
        if self._pending:
            row = self._pending
            stored = self.db.rows.setdefault(row["user_id"], {"user_id": row["user_id"]})
            stored.update(row)
            return Result([dict(stored)])
        row = self.db.rows.get(self._filter)
        return Result([dict(row)] if row else [])


class FakeClient:
    def __init__(self, db):
        self.db = db
        self.postgrest = self

    def auth(self, token):
        self.db.tokens.append(token)

    def table(self, _):
        return FakeTable(self.db)


class FakeDb:
    def __init__(self):
        self.rows = {}
        self.tokens = []
        self.calls = []


@pytest.fixture
def db(monkeypatch):
    db = FakeDb()
    monkeypatch.setenv("SUPABASE_URL", "http://supabase.test")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon")
    monkeypatch.setattr("shopai.memory.user_memory.create_client",
                        lambda url, key: FakeClient(db))
    return db


@pytest.fixture
def info():
    return PersistentUserInfo()


ALICE, BOB = "user-alice", "user-bob"


def save(info, user, fields):
    return info.save_user_info(user, fields, access_token=token_for(user))


def fetch(info, user):
    return info.fetch_user_context(user, access_token=token_for(user))


# ------------------------------------------------------------- categorize

def test_every_field_belongs_to_exactly_one_category():
    seen = [f for fields in pm.FIELDS_BY_CATEGORY.values() for f in fields]
    assert len(seen) == len(set(seen))


def test_the_new_fields_are_known_to_the_profile():
    for field in ("gender", "city", "country", "size_top", "size_bottom",
                  "size_shoe"):
        assert field in seen_fields()


def test_budget_is_not_a_profile_field():
    assert not {f for f in seen_fields() if "budget" in f}


def seen_fields():
    return {f for fields in pm.FIELDS_BY_CATEGORY.values() for f in fields}


def test_categorize_groups_fields_and_leaves_empty_values_out():
    row = {"user_id": "x", "body_type": "curvy", "height": "", "colors_to_avoid": [],
           "colors_that_work": ["teal"], "size_top": "M", "details": {}}
    grouped = pm.categorize(row)
    assert grouped["body"] == {"body_type": "curvy"}
    assert grouped["colors"] == {"colors_that_work": ["teal"]}
    assert grouped["clothing"] == {"size_top": "M"}
    assert grouped["other"] == {}


def test_categorize_ignores_housekeeping_columns():
    grouped = pm.categorize({"user_id": "x", "created_at": "t", "updated_at": "t"})
    assert all(group == {} for group in grouped.values())


# -------------------------------------------------------------------- save

def test_save_sends_only_the_keys_given(info, db):
    save(info, ALICE, {"body_type": "curvy"})
    save(info, ALICE, {"skin_tone": "olive"})
    assert db.rows[ALICE]["body_type"] == "curvy"
    assert db.rows[ALICE]["skin_tone"] == "olive"


def test_save_uses_the_callers_token(info, db):
    save(info, ALICE, {"body_type": "curvy"})
    assert db.tokens == [token_for(ALICE)]


def test_save_returns_the_stored_row(info, db):
    row = save(info, ALICE, {"gender": "female"})
    assert row["gender"] == "female" and row["user_id"] == ALICE


def test_a_list_is_replaced_not_merged(info, db):
    save(info, ALICE, {"colors_to_avoid": ["red", "yellow"]})
    save(info, ALICE, {"colors_to_avoid": ["orange"]})
    assert db.rows[ALICE]["colors_to_avoid"] == ["orange"]


def test_none_is_skipped_and_empty_values_clear(info, db):
    save(info, ALICE, {"height": "5'6", "colors_to_avoid": ["red"]})
    save(info, ALICE, {"height": None, "colors_to_avoid": []})
    assert db.rows[ALICE]["height"] == "5'6"
    assert db.rows[ALICE]["colors_to_avoid"] == []


def test_clearing_text_sends_an_empty_string(info, db):
    save(info, ALICE, {"city": "Pune"})
    save(info, ALICE, {"city": ""})
    assert db.rows[ALICE]["city"] == ""


@pytest.mark.parametrize("fields", [
    {"body_type": 5},
    {"colors_to_avoid": "red"},
    {"colors_to_avoid": ["red", 3]},
    {"size_top": 42},
    {"gender": True},
    {"details": "text"},
])
def test_a_value_of_the_wrong_type_raises_before_any_request(info, db, fields):
    with pytest.raises(ValueError):
        save(info, ALICE, fields)
    assert db.calls == []


def test_unknown_keys_go_to_details_and_keep_what_was_there(info, db):
    save(info, ALICE, {"favourite_shop": "local market"})
    save(info, ALICE, {"dislikes_tight_collars": "yes"})
    assert db.rows[ALICE]["details"] == {
        "favourite_shop": "local market", "dislikes_tight_collars": "yes"}


def test_a_user_id_that_is_not_the_tokens_subject_raises(info, db):
    with pytest.raises(PermissionError):
        info.save_user_info(BOB, {"body_type": "curvy"}, access_token=token_for(ALICE))
    assert db.rows == {}


def test_a_missing_token_raises(info, db):
    with pytest.raises(RuntimeError):
        info.save_user_info(ALICE, {"body_type": "curvy"}, access_token="")


def test_an_empty_user_id_raises(info, db):
    with pytest.raises(ValueError):
        info.save_user_info("", {"body_type": "curvy"}, access_token=token_for(ALICE))


# ------------------------------------------------------------------- fetch

def test_fetch_on_an_empty_profile_returns_empties_not_an_error(info, db):
    ctx = fetch(info, ALICE)
    assert ctx["facts"] == []
    assert all(group == {} for group in ctx["known"].values())
    assert "body_type" in ctx["missing"]
    assert ctx["updated_at"] == ""


def test_fetch_returns_known_facts_and_what_is_missing(info, db):
    save(info, ALICE, {"body_type": "curvy", "colors_to_avoid": ["red", "yellow"]})
    ctx = fetch(info, ALICE)
    assert ctx["known"]["body"] == {"body_type": "curvy"}
    assert "Body type: curvy" in ctx["facts"]
    assert "Colors to avoid: red, yellow" in ctx["facts"]
    assert "body_type" not in ctx["missing"]
    assert "skin_tone" in ctx["missing"]


def test_a_location_reads_as_one_line(info, db):
    save(info, ALICE, {"city": "Pune", "country": "India"})
    assert "Location: Pune, India" in fetch(info, ALICE)["facts"]


def test_facts_include_other_details(info, db):
    save(info, ALICE, {"favourite_shop": "local market"})
    assert "favourite_shop: local market" in fetch(info, ALICE)["facts"]


def test_fetch_for_another_users_id_raises(info, db):
    with pytest.raises(PermissionError):
        info.fetch_user_context(BOB, access_token=token_for(ALICE))


# ----------------------------------------------------------------- getters

GETTERS = {
    "get_body": ("body_type", "curvy"),
    "get_clothing": ("size_top", "M"),
    "get_colors": ("colors_that_work", ["teal"]),
    "get_preferences": ("preferred_styles", ["minimal"]),
    "get_identity": ("gender", "female"),
    "get_other": ("favourite_shop", "local market"),
}


def all_saved(info):
    fields = {field: value for field, value in GETTERS.values()}
    save(info, ALICE, fields)


@pytest.mark.parametrize("getter", list(GETTERS))
def test_each_getter_returns_only_its_own_category(info, db, getter):
    all_saved(info)
    field, value = GETTERS[getter]
    got = getattr(info, getter)(ALICE, access_token=token_for(ALICE))
    assert got == {field: value}


@pytest.mark.parametrize("getter", list(GETTERS))
def test_a_getter_with_a_row_makes_no_request(info, db, getter):
    all_saved(info)
    row = dict(db.rows[ALICE])
    db.calls.clear()
    getattr(info, getter)(ALICE, access_token=token_for(ALICE), row=row)
    assert db.calls == []


def test_a_getter_on_an_empty_profile_returns_an_empty_dict(info, db):
    assert info.get_body(ALICE, access_token=token_for(ALICE)) == {}


# ---------------------------------------------------------------- per user

def test_two_users_rows_never_mix(info, db):
    save(info, ALICE, {"gender": "female", "colors_to_avoid": ["red"]})
    save(info, BOB, {"gender": "male", "colors_to_avoid": ["pink"]})
    assert fetch(info, ALICE)["known"]["identity"] == {"gender": "female"}
    assert fetch(info, BOB)["known"]["colors"] == {"colors_to_avoid": ["pink"]}
    assert "Gender: male" not in fetch(info, ALICE)["facts"]


# ------------------------------------------------------------- integration

def test_it_is_registered_on_the_memory_manager():
    assert isinstance(memory.persistent_user_info, PersistentUserInfo)


def test_the_profile_writer_accepts_the_new_columns():
    from shopai.memory import user_memory as um

    for field in ("gender", "city", "country", "size_top", "size_bottom",
                  "size_shoe"):
        assert field in um.WRITABLE_FIELDS
