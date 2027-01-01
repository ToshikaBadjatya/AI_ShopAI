"""Read-only context tools for the Styling Clarifier agent.

The clarifier judges which of five categories a shopper stated; these tools
give it the context to do that - a word-list lookup, saved preferences and
memories, and the components of its how-to-clarify skill. They only read.
Whether a category counts is decided afterwards, in Python, by
`shopai.clarification.verify_assessment`.

Tools that touch a shopper's data are bound to a run and a token when they
are built, never asked for at call time: a model that has to invent an
identifier eventually invents the wrong one.
"""

import difflib
import json
import re
from pathlib import Path
from typing import Optional, Type

from crewai.tools import BaseTool
from pydantic import BaseModel, Field

from shopai.clarity import DIMENSION_TERMS
from shopai.memory import memory
from shopai.memory.manage_memories import MemoryType
from shopai.memory.user_memory import user_id_from_token, verified_user_id

# ---------------------------------------------------------------------------
# Context tools for the Styling Clarifier agent
# ---------------------------------------------------------------------------

REFERENCES_DIR = Path(__file__).resolve().parent.parent / "skills" / "how-to-clarify" / "references"
RECALL_LIMIT = 5

_ALL_TERMS = sorted({t for terms in DIMENSION_TERMS.values() for t in terms})


def _categories_of(term: str) -> list[str]:
    return [dim for dim, terms in DIMENSION_TERMS.items() if term in terms]


class LookupInput(BaseModel):
    phrase: str = Field(..., description="Words from the shopper's message to look up.")


class LookupCategoryTermsTool(BaseTool):
    name: str = "lookup_category_terms"
    description: str = (
        "For each word in a phrase, says which of the five categories (event, "
        "outfit_type, colors, silhouette, accessories) it belongs to in ShopAI's "
        "word lists. 'close' lists near-spellings as hints only - a word absent "
        "from the lists can still name a category, so judge from the sentence."
    )
    args_schema: Type[BaseModel] = LookupInput

    def _run(self, phrase: str) -> str:
        words = []
        for word in dict.fromkeys(re.findall(r"[a-z][a-z'-]*", phrase.lower())):
            exact = _categories_of(word) or _categories_of(word.rstrip("s"))
            close = []
            if not exact and len(word) >= 4:
                for term in difflib.get_close_matches(word, _ALL_TERMS, n=3, cutoff=0.8):
                    close.extend({"term": term, "category": c} for c in _categories_of(term))
            words.append({"word": word, "exact": exact, "close": close})
        return json.dumps({"words": words})


class NoInput(BaseModel):
    """This tool takes no arguments."""


class GetUserProfileTool(BaseTool):
    name: str = "get_user_profile"
    description: str = (
        "What the shopper has saved: known facts by category, the fields still "
        "empty, and ready-made sentences. Use it only to make your question "
        "smarter ('you usually like X - still?'). Never treat a saved value as "
        "something they said today."
    )
    args_schema: Type[BaseModel] = NoInput
    access_token: str = ""

    def _run(self) -> str:
        user_id = user_id_from_token(self.access_token) if self.access_token else ""
        if not user_id:
            return json.dumps({})
        try:
            context = memory.persistent_user_info.fetch_user_context(user_id, self.access_token)
        except Exception:
            return json.dumps({})
        return json.dumps({k: context[k] for k in ("facts", "known", "missing") if k in context})


class RecallInput(BaseModel):
    query: str = Field(..., description="What to look for, in a few words, e.g. 'yellow' or 'kurta'.")
    type: Optional[str] = Field(
        None, description="Limit to one memory type, e.g. 'suggestions_rejected'. Leave out to search all."
    )


class RecallMemoriesTool(BaseTool):
    name: str = "recall_memories"
    description: str = (
        "Things remembered about this shopper from earlier (looks they rejected, "
        "colours they avoid, cultural context), newest first. Use it only when "
        "their message mentions the past, a like or a dislike. Background only - "
        "never something they said today."
    )
    args_schema: Type[BaseModel] = RecallInput
    access_token: str = ""

    def _run(self, query: str, type: Optional[str] = None) -> str:
        # Mem0 has no row level security, so the id must be one Supabase vouches for.
        user_id = verified_user_id(self.access_token)
        if not user_id:
            return json.dumps({"memories": []})
        if type is not None and type not in {t.value for t in MemoryType}:
            return json.dumps({"memories": []})
        try:
            found = memory.memories.recall(user_id, type=type, query=query, limit=RECALL_LIMIT)
        except Exception:
            found = []
        return json.dumps({"memories": found})


def reference_names() -> list[str]:
    """The skill's components, as listed on disk - the only names the loader accepts."""
    return sorted(p.stem for p in REFERENCES_DIR.glob("*.md"))


class ReferenceInput(BaseModel):
    name: str = Field(..., description="One of: when-to-fetch, what-to-fetch, how-to-ask, good-enough.")


class LoadClarificationReferenceTool(BaseTool):
    name: str = "load_clarification_reference"
    description: str = (
        "Opens one component of the how-to-clarify skill: when-to-fetch (when to "
        "read saved preferences), what-to-fetch (which things to read), how-to-ask "
        "(how to word the question) or good-enough (when to stop asking). Load one "
        "only when you need it."
    )
    args_schema: Type[BaseModel] = ReferenceInput

    def _run(self, name: str) -> str:
        available = reference_names()
        if name not in available:
            return json.dumps({"available": available})
        return json.dumps({"name": name, "reference": (REFERENCES_DIR / f"{name}.md").read_text()})


def clarification_context_tools(run_id: str, access_token: str) -> list[BaseTool]:
    """The read-only tools, bound to one shopper."""
    return [
        LookupCategoryTermsTool(),
        GetUserProfileTool(access_token=access_token),
        RecallMemoriesTool(access_token=access_token),
        LoadClarificationReferenceTool(),
    ]
