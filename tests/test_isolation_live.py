"""Two users, real Mem0: nothing one writes is seen, matched or changed by the other.

Opt-in like test_similarity_live.py: it writes under two throwaway user ids,
deletes them afterwards and takes about 30 seconds. Run it with

    SHOPAI_LIVE_MEM0=1 uv run pytest tests/test_isolation_live.py -s
"""

import os
import time
import uuid

import pytest

from shopai.memory.manage_memories import ManageMemories
from shopai.memory.tool_memory import _client, _entries

pytestmark = pytest.mark.skipif(
    not os.environ.get("SHOPAI_LIVE_MEM0"),
    reason="live Mem0 check: set SHOPAI_LIVE_MEM0=1 to run it",
)


def _listed(client, uid):
    return _entries(client.get_all(filters={"user_id": uid}))


def _wait_for(client, uid, count, seconds=90):
    deadline = time.time() + seconds
    while len(_listed(client, uid)) < count and time.time() < deadline:
        time.sleep(3)
    assert len(_listed(client, uid)) >= count, "Mem0 did not list the memory in time"


def test_two_users_stay_apart_in_real_mem0():
    if not os.environ.get("MEM0_API_KEY"):
        pytest.skip("MEM0_API_KEY is not set")

    first, second = ("_isolation_" + uuid.uuid4().hex[:8] for _ in range(2))
    client, memories = _client(), ManageMemories()
    try:
        a = memories.remember(first, "color_preference", "k1", "I like blue.", "user")
        _wait_for(client, first, 1)
        assert a["action"] == "created"

        # The same sentence and key from another user is their own memory, not 'unchanged'.
        b = memories.remember(second, "color_preference", "k1", "I like blue.", "user")
        _wait_for(client, second, 1)
        assert b["action"] == "created" and b["id"] != a["id"]

        # The second user reverses their own statement; the first user's is untouched.
        c = memories.remember(second, "color_preference", "k2", "I hate blue.", "user")
        _wait_for(client, second, 1)
        assert c["action"] == "updated_opposite" and c["matched_id"] == b["id"]
        assert [m["description"] for m in memories.recall(first)] == ["I like blue."]
        assert [m["description"] for m in memories.recall(second)] == ["I hate blue."]

        # A read by meaning never returns the other user's memory.
        assert {m["id"] for m in memories.recall(first, query="blue")} <= {a["id"]}
        assert {m["id"] for m in memories.recall(second, query="blue")} <= {b["id"]}

        # Forgetting everything for one user leaves the other's memory.
        assert memories.forget(second)["deleted"] == 1
        assert [m["description"] for m in memories.recall(first)] == ["I like blue."]
    finally:
        for uid in (first, second):
            client.delete_all(user_id=uid)
        deadline = time.time() + 60
        while (_listed(client, first) or _listed(client, second)) and time.time() < deadline:
            time.sleep(3)
        print("entries left:", len(_listed(client, first)) + len(_listed(client, second)))
