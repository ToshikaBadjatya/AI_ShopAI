"""Verify the Styling Clarifier's findings before anything routes on them.

The agent reads the shopper's words and says which of five categories they
stated. It is trusted for judgement (is "breezy" a silhouette?) but not for
facts: a category counts only when the agent's quoted evidence appears in the
shopper's own words, and the tier is computed here from the verified findings.
No CrewAI import, so this tests without a model.
"""

import re
from typing import Literal, Optional

from pydantic import BaseModel, Field

from shopai.clarity import (
    DIMENSION_WEIGHTS,
    MAX_SCORE,
    asks_explicitly,
    asks_for_choice,
    tier_for_score,
)
from shopai.vocabulary import (
    DANGLING_WORDS,
    FASHION_TERMS,
    OCCASION_TERMS,
    OUT_OF_SCOPE_TERMS,
)

Category = Literal["event", "outfit_type", "colors", "silhouette", "accessories"]

# Heaviest first, so the fallback question closes the biggest gap.
GAP_ORDER = sorted(DIMENSION_WEIGHTS, key=lambda d: -DIMENSION_WEIGHTS[d])

QUESTION_FOR_GAP = {
    "event": "What's the occasion?",
    "outfit_type": "What kind of pieces are you after?",
    "colors": "Any colours you love, or want to avoid?",
    "silhouette": "How do you like it to fit - relaxed, fitted, flowy?",
    "accessories": "Want accessories to go with it?",
}


class CategoryFinding(BaseModel):
    category: Category
    status: Literal["stated", "missing"]
    value: str = Field("", description="What the shopper chose, in a word or two.")
    evidence: str = Field("", description="The shopper's own words, copied exactly, that show it.")


class ClarificationAssessment(BaseModel):
    findings: list[CategoryFinding]
    question: str = Field("", description="One plain-language question about the heaviest missing category.")
    question_category: Optional[Category] = Field(
        None, description="The category the question asks about; it must be one still missing."
    )
    suggestion: str = Field("", description="Optional hint from the profile, e.g. 'you usually like linen'.")
    out_of_context: bool = Field(
        False, description="True only when the message has nothing to do with clothes, styling or shopping."
    )
    note: str = Field(
        "", description="One short, friendly sentence when the message looks cut off, e.g. 'Looks like your message got cut off.'"
    )


# Words that name nothing. "I need an outfit" specifies no outfit type - the
# keyword scorer excludes them for the same reason - so evidence made only of
# these cannot show a category.
GENERIC_WORDS = {
    "outfit", "outfits", "look", "looks", "clothes", "clothing", "something",
    "anything", "wear", "style", "stuff", "thing", "things",
    "a", "an", "the", "to", "for", "some", "new", "nice", "good", "cool", "want", "need",
    "i", "me", "my", "mine", "we", "us", "you", "it", "is", "am", "are", "be", "do", "have",
    "can", "would", "like", "please", "and", "or", "of", "in", "on", "with", "show", "give", "find",
}


OUT_OF_CONTEXT_MESSAGE = "This is out of context. I can help with outfits and shopping."
CUT_OFF_NOTE = "It looks like your message got cut off."
MAX_NOTE_LENGTH = 120
MAX_QUESTION_LENGTH = 120

# Things the clarifier must never ask a shopper about.
BARRED_TOPICS = {"body"}


def _normal(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9'-]+", text.lower()))


def _askable(question: str) -> bool:
    """One short question that stays off barred topics."""
    return (
        len(question) <= MAX_QUESTION_LENGTH
        and question.count("?") <= 1
        and not set(_normal(question).split()) & BARRED_TOPICS
    )


def _cut_off(text: str) -> bool:
    words = _normal(text).split()
    return bool(words) and words[-1] in DANGLING_WORDS


def _with_cut_off_note(text: str, note: str, question: str) -> str:
    """A message that stops mid-sentence gets a friendly note before the question.

    The agent's note is used only when it is one short statement; anything
    else, or none, is the fixed note. A complete message never gets one.
    """
    if not _cut_off(text):
        return question
    note = note.strip()
    if not note or len(note) > MAX_NOTE_LENGTH or "?" in note:
        note = CUT_OFF_NOTE
    return f"{note} {question}"


def verify_assessment(
    assessment: ClarificationAssessment, user_text: str, keyword: Optional[dict] = None
) -> dict:
    """Count only what the shopper's own words support.

    `keyword` is the keyword scorer's result for the same text. Its hits are in
    the shopper's words by construction, so they are kept even when the agent
    misses them - an agent that forgets "wedding guest dress" must not make the
    shopper say it again.
    """
    haystack = f" {_normal(user_text)} "
    matched: dict[str, list[str]] = {}
    spans_used: set[str] = set()
    dropped = False
    for finding in assessment.findings:
        if finding.category in matched or finding.status != "stated":
            continue
        needle = _normal(finding.evidence)
        if (
            not set(needle.split()) - GENERIC_WORDS      # names nothing
            or needle in spans_used                      # one span, one category
            or f" {needle} " not in haystack             # not the shopper's words
        ):
            dropped = True
            continue
        spans_used.add(needle)
        matched[finding.category] = [finding.value or finding.evidence]

    if keyword:
        for category in keyword["present"]:
            matched.setdefault(category, keyword["matched"].get(category, [category]))

    present = [d for d in DIMENSION_WEIGHTS if d in matched]
    missing = [d for d in DIMENSION_WEIGHTS if d not in matched]
    score = sum(DIMENSION_WEIGHTS[d] for d in present)
    tier = tier_for_score(score)

    explicit = asks_explicitly(user_text)
    promoted = explicit and tier == "medium"
    if promoted:
        tier = "high"

    # The agent can say "not about shopping"; code agrees only when nothing in
    # the text is about clothes, so a real request can never be refused.
    out_of_context = (
        assessment.out_of_context
        and not present
        and not set(_normal(user_text).split()) & (FASHION_TERMS | OCCASION_TERMS)
    )

    question = ""
    if out_of_context:
        tier = "low"
        question = OUT_OF_CONTEXT_MESSAGE
    elif tier != "high":
        gap = next(d for d in GAP_ORDER if d in missing)
        asked = assessment.question.strip()
        # The agent's wording is used only when its question targets something
        # still missing and none of its findings were rejected; a question built
        # on a rejected finding, or one that re-asks a known category, is not.
        trusted = (
            asked and not dropped and assessment.question_category in missing
            and _askable(asked)
        )
        question = asked if trusted else QUESTION_FOR_GAP[gap]
        question = _with_cut_off_note(user_text, assessment.note, question)

    return {
        "tier": tier,
        "score": score,
        "max_score": MAX_SCORE,
        "present": present,
        "missing": missing,
        "matched": matched,
        "explicit_request": explicit,
        "promoted": promoted,
        "wants_choice": asks_for_choice(user_text),
        "question": question,
        "out_of_context": out_of_context,
        "source": "agent",
    }


def fallback_result(keyword: dict, user_text: str = "") -> dict:
    """The keyword scorer's verdict plus a templated question, for when the agent fails."""
    question = ""
    if keyword["tier"] != "high":
        gap = next(d for d in GAP_ORDER if d in keyword["missing"])
        question = _with_cut_off_note(user_text, "", QUESTION_FOR_GAP[gap])
    return {**keyword, "question": question, "out_of_context": False, "source": "fallback"}


def _mentions_clothes(text: str) -> bool:
    return bool(set(_normal(text).split()) & (FASHION_TERMS | OCCASION_TERMS))


def before_agent_hook(text: str, keyword: dict) -> Optional[dict]:
    """Runs before the clarifier: what code can decide without a model.

    A result ends the turn and the agent never runs. None lets the agent run.

    Not shopping is only certain when nothing in the text is about clothes and
    something in it is clearly about something else. A message that stops
    mid-sentence gets a note and the templated question.
    """
    words = set(_normal(text).split())
    if not keyword["present"] and not _mentions_clothes(text) and words & OUT_OF_SCOPE_TERMS:
        return {
            **keyword, "tier": "low", "question": OUT_OF_CONTEXT_MESSAGE,
            "out_of_context": True, "source": "code",
        }
    if keyword["tier"] != "high" and _cut_off(text):
        return {**fallback_result(keyword, text), "source": "code"}
    return None
