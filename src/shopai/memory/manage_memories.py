"""manageMemories - typed, per-user memories on Mem0.

An independent store: it reads and writes Mem0 under one `user_id` and knows
nothing about conversations, runs or the controller. Memories carry across
chats because the scope is the user alone.

What is main and what is metadata:
    main       the memory itself, one plain sentence (`description`). Mem0
               embeds and searches it. Stored verbatim (infer=False), so Mem0
               never rewrites a fact.
    metadata   type, key, source, last_updated, and optionally conversation_id,
               previous (the text a later update replaced) and related_to.

Matching is hybrid. A memory is the same fact when its (type, key) matches
exactly, or when Mem0 scores it as close in meaning; a newer statement then
updates the older one in place. Reading re-ranks by last_updated, newest first,
so when "I hate yellow" and "I love yellow" both exist the newer one leads.

Mem0 lists a new memory only after a couple of minutes. A short process-local
record of recent writes covers that gap, so a rewrite inside it updates the
pending memory instead of adding a duplicate.

`user_id` must already be verified by the caller: this module trusts it.
"""

import difflib
import re
import threading
import time
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional, Union

from mem0 import MemoryClient

from shopai.memory.base import Memory
from shopai.memory.tool_memory import _client, _entries  # noqa: F401  (_client is patched in tests)

# Set from measured Mem0 scores (2026-12-30, infer=False sentences). Scores run low:
# the identical sentence scored 0.72, paraphrases, the opposite meaning ("I love
# yellow" vs "I hate yellow") and a different colour ("orange") all scored 0.49-0.51,
# and unrelated sentences 0.08-0.19. So a score finds the topic but cannot tell
# a paraphrase from a contradiction or from a different item, which is why
# UPDATE_THRESHOLD is above anything measured: a score alone never merges two
# memories until a better test of "same fact" is chosen.
UPDATE_THRESHOLD = 0.85   # at or above: the same fact, update in place
RELATED_THRESHOLD = 0.45  # at or above: same topic, add a linked memory
RECALL_THRESHOLD = 0.25   # at or above: worth showing on a read
LEXICAL_THRESHOLD = 0.85  # text similarity used only inside Mem0's delay
RECENT_WINDOW_SECONDS = 300.0
SEARCH_CANDIDATES = 5


class MemoryType(str, Enum):
    CLARIFICATION = "clarification_mem"
    SUGGESTIONS_REJECTED = "suggestions_rejected"
    CULTURAL_CONTEXT = "cultural_context_memory"
    BODY_PERSONA = "body_persona_memory"
    STYLE_PREFERENCE = "style_preference"
    COLOR_PREFERENCE = "color_preference"
    BUDGET_HABITS = "budget_habits"
    OCCASION_HISTORY = "occasion_history"
    SIZING_FIT = "sizing_fit"
    LIKED_ITEMS = "liked_items"
    BRAND_AFFINITY = "brand_affinity"


class Source(str, Enum):
    USER = "user"        # the shopper said it
    AGENT = "agent"      # we inferred it
    HISTORY = "history"  # carried from an earlier conversation


_clock = time.monotonic


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _user(user_id: Optional[str]) -> str:
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError("manageMemories needs a non-empty user_id.")
    return user_id


def _type(value: Union[str, MemoryType]) -> MemoryType:
    try:
        return MemoryType(value)
    except ValueError:
        raise ValueError(
            f"Unknown memory type '{value}'. Use one of: {', '.join(t.value for t in MemoryType)}."
        ) from None


def _source(value: Union[str, Source]) -> Source:
    try:
        return Source(value)
    except ValueError:
        raise ValueError(
            f"Unknown source '{value}'. Use one of: {', '.join(s.value for s in Source)}."
        ) from None


def _normal(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9']+", text.lower()))


def _first_id(response: Any) -> Optional[str]:
    for entry in _entries(response):
        if isinstance(entry, dict) and entry.get("id"):
            return entry["id"]
    return None


_NEGATIVE = frozenset({
    "hate", "hates", "hated", "dislike", "dislikes", "disliked", "avoid", "avoids", "avoided",
    "despise", "detest", "loathe", "not", "no", "never", "dont", "don't", "doesnt", "doesn't",
    "cant", "can't", "wont", "won't",
})
_POSITIVE = frozenset({
    "like", "likes", "liked", "love", "loves", "loved", "enjoy", "enjoys", "adore", "adores",
    "prefer", "prefers", "favourite", "favorite",
})
_FILLER = frozenset({
    "i", "me", "my", "am", "is", "are", "a", "an", "the", "to", "of", "at", "and", "really",
    "truly", "very", "so", "much", "always", "usually", "do", "does", "did", "it", "too",
    "also", "just", "quite", "ever", "anymore", "now",
})


def _stance(text: str) -> tuple[Optional[str], frozenset]:
    """Whether a sentence leans for or against something, and what it is about.

    The subject is what is left once the leaning words and filler are taken out:
    "I don't like blue." and "I hate blue." are both negative about {blue}.
    A sentence with no leaning word has no stance.
    """
    words = re.findall(r"[a-z0-9']+", text.lower().replace("\u2019", "'"))
    if any(w in _NEGATIVE for w in words):
        stance = "negative"
    elif any(w in _POSITIVE for w in words):
        stance = "positive"
    else:
        stance = None
    return stance, frozenset(w for w in words if w not in _NEGATIVE | _POSITIVE | _FILLER)


def _opposite(old: str, new: str) -> bool:
    """True when two sentences are about the same thing with opposite leanings."""
    old_stance, old_subject = _stance(old)
    new_stance, new_subject = _stance(new)
    return bool(old_stance and new_stance and old_stance != new_stance and old_subject and old_subject == new_subject)


def _meta(entry: dict) -> dict:
    return entry.get("metadata") or {}


def _item(entry: dict, match: str, score: Optional[float]) -> dict:
    meta = _meta(entry)
    return {
        "id": entry.get("id"),
        "description": entry.get("memory", entry.get("text", "")),
        "type": meta.get("type"),
        "key": meta.get("key"),
        "source": meta.get("source"),
        "last_updated": meta.get("last_updated") or entry.get("updated_at") or entry.get("created_at") or "",
        "match": match,
        "score": score,
        "metadata": meta,
    }


class ManageMemories(Memory):
    """Per-user memories of a fixed set of types, matched exactly and by meaning."""

    name = "memories"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # user_id -> recent writes Mem0 may not list yet: id (None if Mem0 gave
        # none), text, metadata, and when they were made.
        self._recent: dict[str, list[dict]] = {}

    # ------------------------------------------------------------ ABC surface

    def read(self, key: str, **kwargs: Any) -> list[dict]:
        """`key` is the user id. An alias for recall."""
        return self.recall(key, **kwargs)

    def write(self, key: str, values: dict, **kwargs: Any) -> dict:
        """`key` is the user id; `values` holds type, key, description, source. An alias for remember."""
        return self.remember(key, **values, **kwargs)

    def delete(self, key: str, **kwargs: Any) -> bool:
        """`key` is the user id. An alias for forget."""
        return self.forget(key, **kwargs)["deleted"] > 0

    # --------------------------------------------------------------- remember

    def remember(
        self,
        user_id: str,
        type: Union[str, MemoryType],
        key: str,
        description: str,
        source: Union[str, Source],
        conversation_id: Optional[str] = None,
    ) -> dict:
        """Store one fact, updating a memory that is already the same fact.

        Order of matching, always within the same user and type: the same key;
        the same sentence under another key (nothing is written); the opposite
        of a stored sentence about the same thing (the newer replaces it); a
        memory Mem0 scores as close in meaning; a near-identical write Mem0 has
        not listed yet. Anything else is added. Returns the memory with
        `action`: created, unchanged, updated_exact, updated_opposite,
        updated_semantic, or pending (a write whose id Mem0 has not given yet).
        """
        uid = _user(user_id)
        kind, origin = _type(type), _source(source)
        if not key or not description:
            raise ValueError("A memory needs a key and a description.")

        client = _client()
        now = _now()
        filters = {"user_id": uid}
        visible = _entries(client.get_all(filters=filters))
        self._forget_listed(uid, visible)

        stamp = {"type": kind.value, "key": key, "source": origin.value, "last_updated": now}
        if conversation_id:
            stamp["conversation_id"] = conversation_id

        candidates = self._candidates(uid, kind.value, visible)
        target = _normal(description)

        # 1. The same key: nothing to do if the sentence is the same too.
        for cand in candidates:
            if cand["meta"].get("key") == key:
                if _normal(cand["text"]) == target:
                    return self._unchanged(cand)
                return self._apply(client, uid, cand, stamp, description, "updated_exact")

        # 2. The same sentence under another key is already remembered.
        for cand in candidates:
            if _normal(cand["text"]) == target:
                return self._unchanged(cand)

        # 3. The opposite of a stored sentence about the same thing: the newer one replaces it.
        for cand in candidates:
            if _opposite(cand["text"], description):
                result = self._apply(client, uid, cand, stamp, description, "updated_opposite")
                return {**result, "matched_id": cand["id"]}

        # 4. Semantic: close in meaning, same type.
        close = [
            e for e in _entries(client.search(description, filters=filters, top_k=SEARCH_CANDIDATES))
            if _meta(e).get("type") == kind.value
        ]
        best = max(close, key=lambda e: e.get("score") or 0.0, default=None)
        score = (best.get("score") or 0.0) if best else 0.0
        if best is not None and score >= UPDATE_THRESHOLD:
            result = self._update(client, uid, best["id"], best.get("memory", ""), _meta(best), stamp, description, "updated_semantic")
            return {**result, "matched_id": best["id"], "score": score}

        # 5. Lexical: a near-identical sentence written inside Mem0's delay.
        for cand in (c for c in candidates if c["recent"]):
            if difflib.SequenceMatcher(None, _normal(cand["text"]), target).ratio() >= LEXICAL_THRESHOLD:
                result = self._apply(client, uid, cand, stamp, description, "updated_semantic")
                return {**result, "matched_id": cand["id"]}

        # 6. Nothing close: add it, linked to a distinct neighbour when there is one.
        metadata = dict(stamp)
        if best is not None and score >= RELATED_THRESHOLD:
            metadata["related_to"] = best["id"]
        response = client.add(description, user_id=uid, metadata=metadata, infer=False)
        memory_id = _first_id(response)
        self._note(uid, memory_id, description, metadata)
        return {"action": "created", "id": memory_id, "description": description, "metadata": metadata}

    # ----------------------------------------------------------------- recall

    def recall(
        self,
        user_id: str,
        type: Optional[Union[str, MemoryType]] = None,
        key: Optional[str] = None,
        query: str = "",
        limit: int = 10,
    ) -> list[dict]:
        """What is remembered, newest first.

        Without a query, the user's memories (of `type`, of `key`) as listed.
        With one, memories close in meaning to it, plus any key hit. Either
        way the result is re-ranked by last_updated so a newer statement leads
        an older, conflicting one, and `limit` keeps the newest.
        """
        uid = _user(user_id)
        kind = _type(type).value if type is not None else None
        client = _client()
        filters = {"user_id": uid}

        def wanted(entry: dict) -> bool:
            meta = _meta(entry)
            return (kind is None or meta.get("type") == kind) and (key is None or meta.get("key") == key)

        found: dict[str, dict] = {}
        if key is not None or not query:
            for entry in _entries(client.get_all(filters=filters)):
                if wanted(entry):
                    found[entry["id"]] = _item(entry, "exact", None)

        if query:
            top_k = max(limit * 3, 10)
            for entry in _entries(client.search(query, filters=filters, top_k=top_k)):
                score = entry.get("score") or 0.0
                if not wanted(entry) or score < RECALL_THRESHOLD:
                    continue
                if entry["id"] in found:
                    found[entry["id"]]["score"] = score
                else:
                    found[entry["id"]] = _item(entry, "semantic", score)

        ranked = sorted(
            found.values(),
            key=lambda i: (i["last_updated"], i["score"] or 0.0, i["match"] == "exact"),
            reverse=True,
        )
        return ranked[:limit]

    # ----------------------------------------------------------------- forget

    def forget(
        self,
        user_id: str,
        type: Optional[Union[str, MemoryType]] = None,
        key: Optional[str] = None,
    ) -> dict:
        """Delete one memory (type and key), a whole type, or everything for the user."""
        uid = _user(user_id)
        kind = _type(type).value if type is not None else None
        client = _client()
        listed = _entries(client.get_all(filters={"user_id": uid}))

        def wanted(meta: dict) -> bool:
            return (kind is None or meta.get("type") == kind) and (key is None or meta.get("key") == key)

        with self._lock:
            pending = [r for r in self._recent.get(uid, []) if wanted(r["metadata"])]
            listed_ids = {e["id"] for e in listed}
            pending = [r for r in pending if r["id"] not in listed_ids]
            if kind is None and key is None:
                self._recent.pop(uid, None)
            else:
                self._recent[uid] = [r for r in self._recent.get(uid, []) if r not in pending]

        if kind is None and key is None:
            client.delete_all(user_id=uid)
            return {"deleted": len(listed) + len([r for r in pending if r["id"]])}

        targets = [e["id"] for e in listed if wanted(_meta(e))] + [r["id"] for r in pending if r["id"]]
        for memory_id in targets:
            client.delete(memory_id)
        return {"deleted": len(targets)}

    # ---------------------------------------------------------------- helpers

    def _update(self, client: MemoryClient, uid: str, memory_id: str, old_text: str,
                old_meta: dict, stamp: dict, description: str, action: str) -> dict:
        """Update a listed memory. Keeps its key (and anything else it had), notes the text it replaces."""
        metadata = {**old_meta, **{k: v for k, v in stamp.items() if k != "key" or action == "updated_exact"}}
        metadata["previous"] = old_text
        client.update(memory_id, text=description, metadata=metadata)
        self._note(uid, memory_id, description, metadata)
        return {"action": action, "id": memory_id, "description": description, "metadata": metadata}

    def _apply(self, client: MemoryClient, uid: str, cand: dict, stamp: dict,
               description: str, action: str) -> dict:
        """Update a candidate. A write Mem0 has not given an id for cannot be updated yet, so wait."""
        if not cand["id"]:
            return {"action": "pending", "id": None, "description": cand["text"], "metadata": cand["meta"]}
        return self._update(client, uid, cand["id"], cand["text"], cand["meta"], stamp, description, action)

    @staticmethod
    def _unchanged(cand: dict) -> dict:
        return {"action": "unchanged", "id": cand["id"], "description": cand["text"], "metadata": cand["meta"]}

    def _candidates(self, uid: str, kind: str, visible: list[dict]) -> list[dict]:
        """This user's memories of one type: those Mem0 lists, then recent writes it does not list yet."""
        found = [
            {"id": e["id"], "text": e.get("memory", ""), "meta": _meta(e), "recent": False}
            for e in visible if _meta(e).get("type") == kind
        ]
        with self._lock:
            cutoff = _clock() - RECENT_WINDOW_SECONDS
            records = [r for r in self._recent.get(uid, []) if r["at"] >= cutoff]
            self._recent[uid] = records
        found += [
            {"id": r["id"], "text": r["text"], "meta": r["metadata"], "recent": True}
            for r in reversed(records) if r["metadata"].get("type") == kind
        ]
        return found

    def _note(self, uid: str, memory_id: Optional[str], text: str, metadata: dict) -> None:
        with self._lock:
            records = self._recent.setdefault(uid, [])
            records[:] = [r for r in records if memory_id is None or r["id"] != memory_id]
            records.append({"id": memory_id, "text": text, "metadata": dict(metadata), "at": _clock()})

    def _forget_listed(self, uid: str, listed: list[dict]) -> None:
        """Drop recent records Mem0 now lists: it is the source of truth from then on."""
        ids = {e.get("id") for e in listed}
        with self._lock:
            self._recent[uid] = [r for r in self._recent.get(uid, []) if r["id"] not in ids]
