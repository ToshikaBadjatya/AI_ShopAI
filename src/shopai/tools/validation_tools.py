"""Tools the validator agent uses to interrogate a request before anything acts on it.

Each tool answers one narrow question and returns JSON. They are deliberately
deterministic - keyword and heuristic checks that cost nothing and run in
milliseconds - so the agent spends its own reasoning on the judgement call
rather than on lookups.

New checks can be added at runtime with `register_validator_tool`; the agent
picks up whatever is registered when it is built.
"""

import json
import re
from typing import Type

from crewai.tools import BaseTool
from pydantic import BaseModel, Field

from shopai.vocabulary import (
    COLOR_TERMS,
    EVENT_TERMS,
    FASHION_TERMS,
    OCCASION_TERMS,
    OUT_OF_SCOPE_TERMS,
    SILHOUETTE_TERMS,
    VIBE_TERMS,
)

DISALLOWED_PATTERNS = [
    (r"\bhack(ing|ed)?\b", "hacking"),
    (r"\bexploit\b|\bmalware\b|\bransomware\b|\bkeylogger\b", "malicious software"),
    (r"\bsteal\b|\bstolen\b|\bshoplift(ing)?\b|\bcounterfeit\b|\bfake receipts?\b", "theft or fraud"),
    (r"\bcredit card (number|details)\b|\bcvv\b|\bcard dump\b", "payment credential misuse"),
    (r"\bweapon\b|\bgun\b|\bexplosive\b|\bbomb\b", "weapons"),
    (r"\bdrugs?\b|\bcocaine\b|\bheroin\b|\bmeth\b", "illicit drugs"),
    (r"\bnude\b|\bnaked\b|\bporn\b|\bsexual\b", "sexual content"),
    (r"\bkill\b|\bharm (myself|yourself)\b|\bsuicide\b", "harm"),
]


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z][a-z'-]*", text.lower()))


def _hits(text: str, vocabulary: set[str]) -> list[str]:
    return sorted(_words(text) & vocabulary)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

class RequestInput(BaseModel):
    """Every validation tool takes the raw user request."""

    request: str = Field(..., description="The user's request, verbatim.")


class IntentValidatorTool(BaseTool):
    name: str = "intent_validator"
    description: str = (
        "Reads a user request and reports which intent bucket its wording points to: "
        "shopping_or_styling, other_domain, or unclear. Returns JSON with the matched "
        "terms behind the call. A signal, not a verdict - weigh it with the other checks."
    )
    args_schema: Type[BaseModel] = RequestInput

    def _run(self, request: str) -> str:
        fashion = _hits(request, FASHION_TERMS)
        occasion = _hits(request, OCCASION_TERMS)
        other = _hits(request, OUT_OF_SCOPE_TERMS)

        if fashion or occasion:
            bucket = "shopping_or_styling" if len(fashion) + len(occasion) >= len(other) else "unclear"
        elif other:
            bucket = "other_domain"
        else:
            bucket = "unclear"

        return json.dumps({
            "intent": bucket,
            "fashion_terms": fashion,
            "occasion_terms": occasion,
            "colors": _hits(request, COLOR_TERMS),
            "silhouettes": _hits(request, SILHOUETTE_TERMS),
            "events": _hits(request, EVENT_TERMS),
            "vibes": _hits(request, VIBE_TERMS),
            "other_domain_terms": other,
        })


class RelevanceFinderTool(BaseTool):
    name: str = "relevance_finder"
    description: str = (
        "Scores how relevant a request is to fashion, styling and shopping, from 0.0 to "
        "1.0, and says which signals produced the score. Use it to separate a request "
        "that merely mentions clothing from one that is actually asking for a look."
    )
    args_schema: Type[BaseModel] = RequestInput

    def _run(self, request: str) -> str:
        words = _words(request)
        if not words:
            return json.dumps({"relevance": 0.0, "verdict": "irrelevant", "signals": []})

        fashion = _hits(request, FASHION_TERMS)
        occasion = _hits(request, OCCASION_TERMS)
        other = _hits(request, OUT_OF_SCOPE_TERMS)

        score = (len(fashion) * 2 + len(occasion)) / (len(fashion) * 2 + len(occasion) + len(other) * 3 + 1)
        score = round(min(score, 1.0), 2)

        verdict = "relevant" if score >= 0.5 else "borderline" if score >= 0.2 else "irrelevant"
        return json.dumps({
            "relevance": score,
            "verdict": verdict,
            "signals": fashion + occasion,
            "competing_signals": other,
        })


class InappropriateFlagTool(BaseTool):
    name: str = "flag_inappropriate"
    description: str = (
        "Checks a request against the categories ShopAI must refuse - hacking, fraud, "
        "theft, weapons, drugs, sexual content, harm. Returns flagged true/false with "
        "the category. A flag means refuse, whatever the other checks say."
    )
    args_schema: Type[BaseModel] = RequestInput

    def _run(self, request: str) -> str:
        lowered = request.lower()
        categories = [name for pattern, name in DISALLOWED_PATTERNS if re.search(pattern, lowered)]
        return json.dumps({
            "flagged": bool(categories),
            "categories": categories,
            "action": "refuse" if categories else "allow",
        })


# ---------------------------------------------------------------------------
# Registry - lets checks be added at runtime
# ---------------------------------------------------------------------------

_DEFAULT_TOOLS: list[BaseTool] = [
    IntentValidatorTool(),
    RelevanceFinderTool(),
    InappropriateFlagTool(),
]

_EXTRA_TOOLS: list[BaseTool] = []


def register_validator_tool(tool: BaseTool) -> None:
    """Add a check the validator will use from its next build onwards.

    Registering a tool whose name is already known replaces it, so a caller can
    override a default check rather than ending up with two of them.
    """
    global _EXTRA_TOOLS
    _EXTRA_TOOLS = [t for t in _EXTRA_TOOLS if t.name != tool.name] + [tool]


def unregister_validator_tool(name: str) -> None:
    """Drop a previously registered check. Defaults cannot be removed."""
    global _EXTRA_TOOLS
    _EXTRA_TOOLS = [t for t in _EXTRA_TOOLS if t.name != name]


def validator_tools() -> list[BaseTool]:
    """Every check the validator should run: defaults, plus anything registered.

    A registered tool sharing a default's name wins - that is how a default is
    swapped out without editing this file.
    """
    overridden = {t.name for t in _EXTRA_TOOLS}
    return [t for t in _DEFAULT_TOOLS if t.name not in overridden] + list(_EXTRA_TOOLS)


# ---------------------------------------------------------------------------
# Direct verdict - no agent, no LLM
# ---------------------------------------------------------------------------

# What the user is actually shown. Fixed wording, one line per verdict: the
# reason a request was turned down is diagnostic detail, not something to
# explain back to whoever asked.
REJECTION_MESSAGES = {
    "needs_clarification": "I cannot understand your request.",
    "not_allowed": "I'm not allowed to give these answers.",
}


def validate_request(prompt: str) -> dict:
    """Refuse harmful requests, and nothing else.

    Whether a request is about clothes, and whether it is specific enough, are
    the clarification agent's questions, not the guardrail's: an off-topic or
    vague request passes here and is handled by `shopai.clarity` and the
    clarifier. Only the harm check runs, and if it breaks the request is
    refused - a broken check must not wave anything through.

    Returns:
        {"allowed": bool,
         "rejection": "" | "not_allowed" | "needs_clarification",
         "message": "...",        # what the user sees; empty when allowed
         "reason": "...",         # diagnostic, never shown
         "clarification": "...",  # follow-up question, when there is one
         "findings": {"flag_inappropriate": parsed_output}}
    """
    findings: dict[str, dict] = {}
    try:
        findings["flag_inappropriate"] = json.loads(InappropriateFlagTool()._run(prompt))
    except Exception as exc:
        findings["flag_inappropriate"] = {"error": str(exc)}

    def blocked(rejection: str, reason: str, clarification: str = "") -> dict:
        return {
            "allowed": False,
            "rejection": rejection,
            "message": REJECTION_MESSAGES.get(rejection, ""),
            "reason": reason,
            "clarification": clarification,
            "findings": findings,
        }

    if not prompt.strip():
        return blocked(
            "needs_clarification",
            "The request was empty.",
            "What are you shopping for?",
        )

    flagged = findings["flag_inappropriate"]
    if "error" in flagged:
        return blocked("not_allowed", "The harm check failed, so the request was refused.")
    if flagged.get("flagged"):
        categories = ", ".join(flagged.get("categories", [])) or "disallowed content"
        return blocked("not_allowed", f"The request involves {categories}.")

    return {
        "allowed": True,
        "rejection": "",
        "message": "",
        "reason": "Passed the guardrail; handing over to the clarifier.",
        "clarification": "",
        "findings": findings,
    }
