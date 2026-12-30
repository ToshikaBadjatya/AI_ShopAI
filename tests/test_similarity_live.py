"""How Mem0 scores similar and different sentences, against the real service.

Opt-in: it writes to your Mem0 project (under a throwaway user id it deletes
afterwards) and takes a few seconds. Run it with

    SHOPAI_LIVE_MEM0=1 uv run pytest tests/test_similarity_live.py -s

-s prints the score table. The thresholds in shopai.memory.manage_memories come
from these numbers, so a change in Mem0's embedding model shows up here.
"""

import os
import time
import uuid

import pytest

from shopai.memory import manage_memories as mm
from shopai.memory.tool_memory import _client, _entries

pytestmark = pytest.mark.skipif(
    not os.environ.get("SHOPAI_LIVE_MEM0"),
    reason="live Mem0 check: set SHOPAI_LIVE_MEM0=1 to run it",
)

BLUE, MAKEUP = "I like blue.", "I like party makeup."
SAME, OPPOSITE, DIFFERENT, UNRELATED, IDENTICAL = (
    "same meaning", "opposite meaning", "different item", "unrelated", "identical",
)

# (anchor, relation, sentence compared with it)
PAIRS = [
    (BLUE, IDENTICAL, "I like blue."),
    (BLUE, SAME, "I love blue."),
    (BLUE, SAME, "Blue is my favourite colour."),
    (BLUE, OPPOSITE, "I hate blue."),
    (BLUE, OPPOSITE, "I don't like blue."),
    (BLUE, DIFFERENT, "I like red."),
    (BLUE, UNRELATED, "What is the weather in Delhi?"),
    (MAKEUP, IDENTICAL, "I like party makeup."),
    (MAKEUP, SAME, "I like event makeup."),
    (MAKEUP, SAME, "I enjoy makeup for parties."),
    (MAKEUP, OPPOSITE, "I hate party makeup."),
    (MAKEUP, DIFFERENT, "I like office makeup."),
    (MAKEUP, DIFFERENT, "I like party shoes."),
    (MAKEUP, UNRELATED, "What is the weather in Delhi?"),
]


@pytest.fixture(scope="module")
def scores():
    """{(anchor, sentence): score of that sentence against that anchor}, from one throwaway user."""
    if not os.environ.get("MEM0_API_KEY"):
        pytest.skip("MEM0_API_KEY is not set")

    uid = "_similarity_" + uuid.uuid4().hex[:10]
    client = _client()
    anchors = sorted({anchor for anchor, _, _ in PAIRS})
    try:
        for anchor in anchors:
            client.add(anchor, user_id=uid, metadata={"type": "color_preference", "key": anchor}, infer=False)
        deadline = time.time() + 90
        while len(_entries(client.get_all(filters={"user_id": uid}))) < len(anchors) and time.time() < deadline:
            time.sleep(3)

        found = {}
        for anchor, _, sentence in PAIRS:
            for entry in _entries(client.search(sentence, filters={"user_id": uid}, top_k=10)):
                if entry.get("memory") == anchor:
                    found[(anchor, sentence)] = entry.get("score") or 0.0
        yield found
    finally:
        client.delete_all(user_id=uid)


def _by(scores, relation):
    return [(a, s, scores.get((a, s), 0.0)) for a, r, s in PAIRS if r == relation]


def test_print_the_score_table(scores):
    print("\n")
    for anchor in (BLUE, MAKEUP):
        print(f"anchor: {anchor}")
        for a, relation, sentence in PAIRS:
            if a == anchor:
                print(f"  {relation:17} {scores.get((a, sentence), 0.0):5.3f}  {sentence}")


def test_every_sentence_was_scored(scores):
    assert all((a, s) in scores for a, _, s in PAIRS)


def test_the_identical_sentence_outscores_every_other_one(scores):
    for anchor in (BLUE, MAKEUP):
        others = [scores[(a, s)] for a, r, s in PAIRS if a == anchor and r != IDENTICAL]
        assert scores[(anchor, anchor)] > max(others)


def test_sentences_of_the_same_meaning_are_found_by_a_read(scores):
    for a, sentence, score in _by(scores, SAME):
        assert score >= mm.RECALL_THRESHOLD, (sentence, score)


def test_unrelated_sentences_are_not_found_by_a_read(scores):
    for a, sentence, score in _by(scores, UNRELATED):
        assert score < mm.RECALL_THRESHOLD, (sentence, score)


def test_a_score_alone_never_reaches_the_merge_threshold(scores):
    """Only the identical sentence may come near UPDATE_THRESHOLD; if anything else
    does, the embedding changed and the merge rule should be looked at again."""
    for a, relation, sentence in PAIRS:
        if relation != IDENTICAL:
            assert scores[(a, sentence)] < mm.UPDATE_THRESHOLD, (sentence, scores[(a, sentence)])


@pytest.mark.xfail(strict=False, reason="known limit: opposite meanings score like paraphrases, so a score cannot tell 'I like blue' from 'I hate blue'")
def test_same_meaning_outscores_the_opposite_meaning_by_a_clear_margin(scores):
    same = min(v for _, _, v in _by(scores, SAME))
    opposite = max(v for _, _, v in _by(scores, OPPOSITE))
    assert same - opposite >= 0.10


@pytest.mark.xfail(strict=False, reason="known limit: a different item of the same kind scores like a paraphrase ('I like red' vs 'I like blue')")
def test_same_meaning_outscores_a_different_item_by_a_clear_margin(scores):
    same = min(v for _, _, v in _by(scores, SAME))
    different = max(v for _, _, v in _by(scores, DIFFERENT))
    assert same - different >= 0.10
