"""The rules of a scenario: what the controller may design, and the fallback.

A scenario is the sequence of steps the controller registers for a run. The
controller chooses the order, the criteria and series or parallel; these rules
bound that choice, so a bad design is refused or replaced rather than run.
"""

from typing import Any

from pydantic import BaseModel, Field

# The specialists a step may name. Each is a method on Shopai, so the name is
# also how the runner finds the agent. The wardrobe agent is not built, so it
# is not here.
ALLOWED_AGENTS: tuple[str, ...] = (
    "planning_agent",
    "recommendation_agent",
    "marketplace_agent",
    "review_recommendation_agent",
    "visualize_agent",
)

# Agents that must come last: the visualizer needs the product links.
LAST_AGENT = "visualize_agent"

# The agent a scenario cannot do without - it is what finds products.
REQUIRED_AGENT = "recommendation_agent"

MODES: tuple[str, ...] = ("series", "parallel")

# How many times a rejected step is rerun before it is marked failed.
MAX_RETRIES = 2

DEFAULT_FINAL_OUTPUT_NAME = "recommendations"
DEFAULT_FINAL_OUTPUT_SHAPE = (
    'A JSON object with a "recommendations" array. Each entry has "outfit_name" '
    'and a "products" array of "product_name", "product_price" and "product_url". '
    'Add a "top_pick" string when the shopper asked for help choosing.'
)


class StepVerdict(BaseModel):
    """The controller's judgement of one step's output."""

    passed: bool = Field(..., description="True when the output meets every criterion.")
    reason: str = Field(..., description="One sentence: what was met, or what is wrong and how to fix it.")


def default_steps() -> list[dict[str, Any]]:
    """The sequence used when the controller registers nothing usable.

    Keys match ScenarioMemory.register, so each entry can be passed straight in.
    """
    return [
        {
            "step_id": "plan", "agent": "planning_agent",
            "tasks": ["Suggest outfit options that fit the shopper and the occasion."],
            "depends_on": [], "mode": "series", "criteria": [],
        },
        {
            "step_id": "recommend", "agent": "recommendation_agent",
            "tasks": ["Find real products for each outfit piece, with marketplace links and prices."],
            "depends_on": ["plan"], "mode": "series",
            "criteria": ["stays within the budget", "every product has a link and a price"],
        },
        {
            "step_id": "review", "agent": "review_recommendation_agent",
            "tasks": ["Judge the picks against body type, occasion and budget."],
            "depends_on": ["recommend"], "mode": "series", "criteria": [],
        },
        {
            "step_id": "visualize", "agent": "visualize_agent",
            "tasks": ["Present the picks as a markdown report and draw the outfit."],
            "depends_on": ["recommend", "review"], "mode": "series", "criteria": [],
        },
    ]


def ensure_scenario(ledger: Any, run_id: str) -> None:
    """Make sure the run has a usable design, replacing it if it has not.

    Usable means at least one step and a step that finds products. Anything
    else - nothing registered, a design with no recommendation step - is
    discarded for the default sequence, so a bad generation never fails the
    request.
    """
    steps = ledger.get(run_id)["steps"]
    if not any(step["agent"] == REQUIRED_AGENT for step in steps):
        ledger.delete(run_id)
        for step in default_steps():
            ledger.register(run_id, **step)

    if not ledger.get(run_id)["final_output"]:
        ledger.set_final_output(run_id, DEFAULT_FINAL_OUTPUT_NAME, DEFAULT_FINAL_OUTPUT_SHAPE)


def execution_layers(steps: list[dict]) -> list[list[dict]]:
    """Group steps into layers that can run together.

    A step sits one layer below its deepest dependency, so every layer's steps
    only wait on earlier layers. Order within a layer is registration order.
    """
    depth: dict[str, int] = {}
    layers: list[list[dict]] = []
    for step in steps:
        level = 1 + max((depth[d] for d in step["depends_on"]), default=-1)
        depth[step["id"]] = level
        while len(layers) <= level:
            layers.append([])
        layers[level].append(step)
    return layers
