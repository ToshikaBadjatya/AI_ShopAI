"""The profile endpoints: a map of fields in, the saved profile out.

`memory` is replaced by a mock, so these check the HTTP layer only: the bearer
token, where the user id comes from, and how failures are reported. Values in
these tests are invented and nothing here touches Supabase.
"""

import base64
import json
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from shopai.api.app import app

client = TestClient(app)

CONTEXT = {"known": {"body": {"body_type": "curvy"}}, "facts": ["Body type: curvy"],
           "missing": ["skin_tone"], "updated_at": "2027-01-01T00:00:00Z"}


def token_for(user_id: str) -> str:
    def part(data: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    return f"{part({'alg': 'none'})}.{part({'sub': user_id})}.sig"


def bearer(user_id: str = "user-alice") -> dict:
    return {"Authorization": f"Bearer {token_for(user_id)}"}


@pytest.fixture
def store():
    with patch("shopai.api.app.memory") as memory:
        info = memory.persistent_user_info
        info.fetch_user_context.return_value = CONTEXT
        info.save_user_info.return_value = {}
        yield info


# ------------------------------------------------------------------ auth

@pytest.mark.parametrize("headers", [
    {},
    {"Authorization": "Basic abc"},
    {"Authorization": "Bearer"},
    {"Authorization": "Bearer "},
    {"Authorization": "Bearer not-a-jwt"},
])
def test_update_without_a_usable_bearer_token_is_401(store, headers):
    response = client.post("/profile/update", json={"fields": {"height": "5'6"}},
                           headers=headers)
    assert response.status_code == 401
    store.save_user_info.assert_not_called()


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer not-a-jwt"}])
def test_get_without_a_usable_bearer_token_is_401(store, headers):
    assert client.get("/profile", headers=headers).status_code == 401
    store.fetch_user_context.assert_not_called()


# ---------------------------------------------------------------- update

def test_update_saves_the_map_for_the_tokens_user_and_returns_the_profile(store):
    response = client.post("/profile/update", json={"fields": {"body_type": "curvy"}},
                           headers=bearer("user-alice"))
    assert response.status_code == 200
    store.save_user_info.assert_called_once_with(
        "user-alice", {"body_type": "curvy"}, token_for("user-alice"))
    assert response.json() == {"profile": CONTEXT}


def test_a_user_id_in_the_body_is_ignored(store):
    client.post("/profile/update",
                json={"user_id": "user-bob", "fields": {"body_type": "curvy"}},
                headers=bearer("user-alice"))
    assert store.save_user_info.call_args.args[0] == "user-alice"


def test_an_empty_map_saves_nothing_and_still_returns_the_profile(store):
    response = client.post("/profile/update", json={"fields": {}}, headers=bearer())
    assert response.status_code == 200
    store.save_user_info.assert_not_called()
    assert response.json() == {"profile": CONTEXT}


def test_a_body_without_fields_is_422(store):
    assert client.post("/profile/update", json={}, headers=bearer()).status_code == 422


def test_a_wrong_type_is_422_and_does_not_echo_the_value(store):
    store.save_user_info.side_effect = ValueError("size_top must be text")
    response = client.post("/profile/update",
                           json={"fields": {"size_top": "secret-value"}},
                           headers=bearer())
    assert response.status_code == 422
    assert "secret-value" not in response.text
    assert "size_top" in response.text


def test_a_user_id_that_does_not_match_the_token_is_403(store):
    store.save_user_info.side_effect = PermissionError("mismatch")
    response = client.post("/profile/update", json={"fields": {"height": "x"}},
                           headers=bearer())
    assert response.status_code == 403


def test_a_store_failure_is_502_with_a_generic_message(store):
    store.save_user_info.side_effect = RuntimeError("db exploded near secret-value")
    response = client.post("/profile/update", json={"fields": {"height": "secret-value"}},
                           headers=bearer())
    assert response.status_code == 502
    assert "secret-value" not in response.text


# ------------------------------------------------------------------- get

def test_get_returns_the_saved_profile_for_the_tokens_user(store):
    response = client.get("/profile", headers=bearer("user-alice"))
    assert response.status_code == 200
    assert response.json() == CONTEXT
    store.fetch_user_context.assert_called_once_with("user-alice", token_for("user-alice"))


def test_get_on_an_empty_profile_returns_empties(store):
    store.fetch_user_context.return_value = {
        "known": {}, "facts": [], "missing": ["height"], "updated_at": ""}
    body = client.get("/profile", headers=bearer()).json()
    assert body["facts"] == [] and body["updated_at"] == ""


def test_get_failure_is_502(store):
    store.fetch_user_context.side_effect = RuntimeError("down")
    assert client.get("/profile", headers=bearer()).status_code == 502
