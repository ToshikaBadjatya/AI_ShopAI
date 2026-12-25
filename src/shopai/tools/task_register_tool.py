"""The Task Register: how the controller writes down the run's design.

One tool over one run's scenario ledger. The controller registers each step it
wants, with its criteria and whether it runs in series or in parallel, and
names the final output. Python refuses a design that breaks the rules, with a
reason the agent can act on.

Bound to a run_id when built, not asked for at call time - a model that has to
invent an identifier eventually invents the wrong one.
"""

import json
from typing import Optional, Type

from crewai.tools import BaseTool
from pydantic import BaseModel, Field

from shopai.memory import memory
from shopai.scenario import ALLOWED_AGENTS, MAX_RETRIES, MODES

ACTIONS = ("register", "complete", "reject", "final_output", "status")


class TaskRegisterInput(BaseModel):
    action: str = Field(..., description=f"What to do. One of: {', '.join(ACTIONS)}.")
    step_id: str = Field("", description="A short name for the step, e.g. 'plan' or 'find_shoes'. Needed by register, complete and reject.")
    agent: str = Field("", description=f"register: who carries the step out. One of: {', '.join(ALLOWED_AGENTS)}.")
    tasks: Optional[list[str]] = Field(None, description="register: what that agent must do, one sentence each.")
    depends_on: Optional[list[str]] = Field(None, description="register: ids of earlier steps whose output this step needs.")
    mode: str = Field("series", description=f"register: {' or '.join(MODES)}. Steps that share a dependency and are marked parallel run together.")
    criteria: Optional[list[str]] = Field(None, description="register: what a good answer from this step must satisfy.")
    evidence: str = Field("", description="complete: why the output meets the criteria.")
    reason: str = Field("", description=f"reject: what is wrong. The step is retried up to {MAX_RETRIES} times.")
    name: str = Field("", description="final_output: what the run hands back, e.g. 'recommendations'.")
    shape: str = Field("", description="final_output: the shape of that result, in words.")


class TaskRegisterTool(BaseTool):
    name: str = "task_register"
    description: str = (
        "Design and track the run. 'register' adds a step for a specialist, with its "
        "criteria and whether it runs in series or parallel. 'final_output' names what "
        "the run returns. 'complete' and 'reject' record whether a step's output met "
        "its criteria. 'status' shows the whole ledger. A refused call returns the "
        "reason - read it and fix the step."
    )
    args_schema: Type[BaseModel] = TaskRegisterInput
    run_id: str = ""

    def _run(
        self,
        action: str,
        step_id: str = "",
        agent: str = "",
        tasks: Optional[list[str]] = None,
        depends_on: Optional[list[str]] = None,
        mode: str = "series",
        criteria: Optional[list[str]] = None,
        evidence: str = "",
        reason: str = "",
        name: str = "",
        shape: str = "",
    ) -> str:
        ledger = memory.scenario
        try:
            if action == "register":
                step = ledger.register(
                    self.run_id, step_id, agent, tasks or [], depends_on, mode, criteria
                )
                return json.dumps({"ok": True, "step": step})
            if action == "complete":
                return json.dumps({"ok": True, "step": ledger.complete(self.run_id, step_id, evidence)})
            if action == "reject":
                return json.dumps({"ok": True, "step": ledger.reject(self.run_id, step_id, reason)})
            if action == "final_output":
                return json.dumps({"ok": True, "final_output": ledger.set_final_output(self.run_id, name, shape)})
            if action == "status":
                return json.dumps({"ok": True, "ledger": ledger.get(self.run_id)})
            return json.dumps({
                "ok": False,
                "error": f"Unknown action '{action}'. Use one of: {', '.join(ACTIONS)}.",
            })
        except Exception as exc:
            # A refused call is information for the agent, not a crash.
            return json.dumps({"ok": False, "error": str(exc.args[0]) if exc.args else str(exc)})


def task_register_tools(run_id: str) -> list[BaseTool]:
    """The Task Register, bound to one run."""
    if not run_id:
        raise ValueError("The Task Register must be bound to a run_id.")
    return [TaskRegisterTool(run_id=run_id)]
