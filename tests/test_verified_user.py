"""verified_user_id: a user id Supabase itself accepted, not one read off a token.

`user_id_from_token` reads the JWT subject without checking the signature, which
is fine under row level security but not for Mem0, which has no such check.
"""

from types import SimpleNamespace

import pytest

from shopai.memory import user_memory as um


class FakeAuth:
    def __init__(self, user=None, error=None):
        self.user, self.error, self.seen = user, error, []

    def get_user(self, token):
        self.seen.append(token)
        if self.error:
            raise self.error
        return SimpleNamespace(user=self.user)


@pytest.fixture
def supabase(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "http://supabase.test")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon")

    def install(auth):
        monkeypatch.setattr(um, "create_client", lambda url, key: SimpleNamespace(auth=auth))
        return auth

    return install


def test_the_id_supabase_returns_is_the_verified_id(supabase):
    auth = supabase(FakeAuth(user=SimpleNamespace(id="user-alice")))
    assert um.verified_user_id("a-token") == "user-alice"
    assert auth.seen == ["a-token"]


def test_a_token_supabase_refuses_gives_an_empty_id(supabase):
    supabase(FakeAuth(error=RuntimeError("invalid JWT")))
    assert um.verified_user_id("forged") == ""


def test_no_user_in_the_answer_gives_an_empty_id(supabase):
    supabase(FakeAuth(user=None))
    assert um.verified_user_id("a-token") == ""


def test_an_empty_token_is_not_sent_to_supabase(supabase):
    auth = supabase(FakeAuth(user=SimpleNamespace(id="user-alice")))
    assert um.verified_user_id("") == ""
    assert auth.seen == []


def test_unconfigured_supabase_gives_an_empty_id(monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_ANON_KEY", raising=False)
    assert um.verified_user_id("a-token") == ""
