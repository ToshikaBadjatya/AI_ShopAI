"""Scenario memory - the ledger the controller designs and judges against.

One ledger per run: the steps the controller registered for its specialists,
each with its criteria, the status it has reached and the evidence for that
status. Python validates every registration, so a model's bad design is
refused with a reason it can act on.

Held in process, keyed by run_id, like task memory: it is scaffolding for one
run, written and re-read many times inside it.
"""

import threading
from typing import Any, Optional

from shopai.memory.base import Memory
from shopai.scenario import ALLOWED_AGENTS, LAST_AGENT, MAX_RETRIES, MODES


class ScenarioMemory(Memory):
    """The controller's ledger. Every step has the shape:

        {"id": "recommend",
         "agent": "recommendation_agent",
         "tasks": ["find a casual shirt"],
         "depends_on": ["plan"],
         "mode": "series",
         "criteria": ["stays within budget"],
         "status": "pending",
         "attempts": 0,
         "evidence": "",
         "reason": ""}

    Statuses: pending, running, retry, passed, failed, skipped.
    """

    name = "scenario"

    def __init__(self) -> None:
        self._runs: dict[str, dict] = {}
        self._lock = threading.Lock()

    # ---------------------------------------------------------- ABC surface

    def read(self, key: str, **_: Any) -> dict:
        return self.get(key)

    def write(self, key: str, values: dict, **_: Any) -> dict:
        """Register one step. `values` carries the fields register() takes."""
        return self.register(key, **values)

    def delete(self, key: str, **_: Any) -> bool:
        with self._lock:
            return self._runs.pop(key, None) is not None

    # --------------------------------------------------------------- design

    def register(
        self,
        run_id: str,
        step_id: str,
        agent: str,
        tasks: list[str],
        depends_on: Optional[list[str]] = None,
        mode: str = "series",
        criteria: Optional[list[str]] = None,
    ) -> dict:
        """Add a step to the run's design, or refuse it with the reason."""
        if not run_id:
            raise ValueError("A step needs a run_id to belong to.")
        if not step_id:
            raise ValueError("A step needs an id.")
        if agent not in ALLOWED_AGENTS:
            raise ValueError(
                f"Unknown agent '{agent}'. Use one of: {', '.join(ALLOWED_AGENTS)}."
            )
        if not tasks or not all(str(t).strip() for t in tasks):
            raise ValueError("A step needs at least one task.")
        if mode not in MODES:
            raise ValueError(f"Unknown mode '{mode}'. Use one of: {', '.join(MODES)}.")

        depends_on = list(depends_on or [])

        with self._lock:
            run = self._runs.setdefault(run_id, {"steps": [], "final_output": {}})
            steps = run["steps"]
            ids = {s["id"] for s in steps}

            if step_id in ids:
                raise ValueError(f"Step '{step_id}' is already registered.")
            unknown = [d for d in depends_on if d not in ids]
            if unknown:
                raise ValueError(
                    f"depends_on {unknown} must name steps registered earlier. "
                    f"Registered so far: {sorted(ids) or 'none'}."
                )
            if any(s["agent"] == LAST_AGENT for s in steps):
                raise ValueError(
                    "Nothing can be registered after the visualizer - it runs last."
                )

            step = {
                "id": step_id,
                "agent": agent,
                "tasks": [str(t) for t in tasks],
                "depends_on": depends_on,
                "mode": mode,
                "criteria": [str(c) for c in (criteria or [])],
                "status": "pending",
                "attempts": 0,
                "evidence": "",
                "reason": "",
            }
            steps.append(step)
            return dict(step)

    def set_final_output(self, run_id: str, name: str, shape: Any) -> dict:
        """Record what the run hands back."""
        if not name:
            raise ValueError("The final output needs a name.")
        with self._lock:
            run = self._runs.setdefault(run_id, {"steps": [], "final_output": {}})
            run["final_output"] = {"name": name, "shape": shape}
            return dict(run["final_output"])

    # -------------------------------------------------------------- verdicts

    def start(self, run_id: str, step_id: str) -> dict:
        """The step is being run."""
        with self._lock:
            step = self._find(run_id, step_id)
            step["status"] = "running"
            return dict(step)

    def complete(self, run_id: str, step_id: str, evidence: str = "") -> dict:
        """The step's output met its criteria."""
        with self._lock:
            step = self._find(run_id, step_id)
            step["status"] = "passed"
            step["evidence"] = evidence
            return dict(step)

    def reject(self, run_id: str, step_id: str, reason: str) -> dict:
        """The step's output missed a criterion. It is retried until the cap,
        then marked failed."""
        with self._lock:
            step = self._find(run_id, step_id)
            step["attempts"] += 1
            step["reason"] = reason
            step["status"] = "retry" if step["attempts"] <= MAX_RETRIES else "failed"
            return dict(step)

    def skip(self, run_id: str, step_id: str, reason: str) -> dict:
        """The step never ran because something it depends on did not pass."""
        with self._lock:
            step = self._find(run_id, step_id)
            step["status"] = "skipped"
            step["reason"] = reason
            return dict(step)

    # ----------------------------------------------------------------- read

    def get(self, run_id: str) -> dict:
        """The whole ledger for a run, as copies."""
        with self._lock:
            run = self._runs.get(run_id, {"steps": [], "final_output": {}})
            return {
                "run_id": run_id,
                "steps": [dict(s) for s in run["steps"]],
                "final_output": dict(run["final_output"]),
            }

    def _find(self, run_id: str, step_id: str) -> dict:
        """The live step. Caller must already hold the lock."""
        for step in self._runs.get(run_id, {}).get("steps", []):
            if step["id"] == step_id:
                return step
        raise KeyError(f"No step '{step_id}' in run '{run_id}'.")
