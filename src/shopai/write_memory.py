"""The save step of the clarifier's write task.

The agent judges what the shopper said (see skills/how-to-clarify/Judge.md)
and returns a WriteJudgement. The model never touches storage: this module
re-checks every item it kept and only then writes. A failed check drops the
item and logs a count, never the shopper's words.
"""

import logging
import re
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, Field

from shopai.memory import memory as default_memory
from shopai.memory.manage_memories import MemoryType
from shopai.memory.user_memory import LIST_FIELDS, TEXT_FIELDS

logger = logging.getLogger(__name__)

PROFILE_FIELDS = set(TEXT_FIELDS) | set(LIST_FIELDS)
MEMORY_TYPES = {t.value for t in MemoryType}


class WriteItem(BaseModel):
    store: Literal["profile", "memory"] = Field(
        description="profile: a durable fact about the shopper. memory: a preference or history."
    )
    key: str = Field(description="profile: the field name. memory: a short slug for the fact.")
    value: Union[str, list[str]] = Field(description="The fact, in the form the store expects.")
    evidence: str = Field(description="The shopper's exact words that show it.")
    verdict: Literal["keep", "skip"]
    reason: str = ""
    memory_type: str = Field("", description="memory store only: one of the memory types.")


class WriteJudgement(BaseModel):
    items: list[WriteItem] = Field(default_factory=list)


def _words(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9'-]+", text.lower()))


def _in_words(evidence: str, text: str) -> bool:
    needle = _words(evidence)
    return bool(needle) and f" {needle} " in f" {_words(text)} "


def _valid(item: WriteItem, text: str) -> bool:
    if not _in_words(item.evidence, text):
        return False
    if item.store == "profile":
        if item.key not in PROFILE_FIELDS:
            return False
        want_list = item.key in LIST_FIELDS
        return isinstance(item.value, list) == want_list and bool(item.value)
    return (
        item.memory_type in MEMORY_TYPES
        and bool(item.key)
        and isinstance(item.value, str)
        and bool(item.value.strip())
    )


def apply_judgement(
    judgement: WriteJudgement,
    user_text: str,
    user_id: str,
    access_token: str,
    profile: Optional[Any] = None,
    memories: Optional[Any] = None,
) -> dict:
    """Store what passes the checks. Returns counts: {"saved", "dropped"}."""
    profile = profile or default_memory.persistent_user_info
    memories = memories or default_memory.memories
    saved = dropped = 0
    for item in judgement.items:
        if item.verdict != "keep":
            continue
        try:
            if not user_id or not _valid(item, user_text):
                dropped += 1
                continue
            if item.store == "profile":
                profile.save_user_info(user_id, {item.key: item.value}, access_token)
            else:
                memories.remember(user_id, item.memory_type, item.key, item.value, "user")
            saved += 1
        except Exception:
            dropped += 1
    logger.info("write saved=%d dropped=%d", saved, dropped)
    return {"saved": saved, "dropped": dropped}
