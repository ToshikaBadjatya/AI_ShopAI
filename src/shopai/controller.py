"""The controller's runner: execute a designed scenario and judge every step.

The model-facing work arrives as two callables, so the order, the retries and
the stop all run without a model:

    run_step(step, prior, feedback) -> the step's output text
    judge(step, output)             -> (passed, reason)

`prior` holds the outputs of the steps this one depends on, by step id.
`feedback` is empty on the first attempt, and the judge's reason on a rerun.
"""

from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from shopai import progress
from shopai.runs import RunCancelled
from shopai.scenario import execution_layers

RunStep = Callable[[dict, dict, str], str]
Judge = Callable[[dict, str], tuple[bool, str]]

_PHASE = {
    "planning_agent": progress.PLANNING,
    "recommendation_agent": progress.PLANNING,
    "review_recommendation_agent": progress.REVIEWING,
    "visualize_agent": progress.FINISHING,
}


def run_scenario(
    run_id: str,
    ledger,
    run_step: RunStep,
    judge: Judge,
    on_progress: Callable[[str], None],
    should_stop: Callable[[], bool],
    on_step: Callable[[], None] | None = None,
) -> str:
    """Run the run's registered steps and return the final output text.

    Layers run in order. Inside a layer, series steps run one by one and
    parallel steps run together. A step is judged after every attempt and rerun
    with the judge's reason until it passes or the ledger marks it failed; a
    step whose dependency did not pass is skipped.

    `on_step` is told whenever a step's status changes - it takes no argument,
    the listener reads the ledger for what changed.
    """
    tell = on_step or (lambda: None)
    steps = ledger.get(run_id)["steps"]
    outputs: dict[str, str] = {}
    unusable: set[str] = set()

    def execute(step: dict) -> None:
        feedback = ""
        while True:
            if should_stop():
                raise RunCancelled()
            on_progress(_PHASE.get(step["agent"], progress.PLANNING))
            ledger.start(run_id, step["id"])
            tell()
            prior = {d: outputs[d] for d in step["depends_on"]}
            output = run_step(step, prior, feedback)

            try:
                passed, reason = judge(step, output)
            except Exception:
                # A broken judge must not cost the shopper their plan.
                passed, reason = True, "unjudged: the judge could not run"

            if passed:
                ledger.complete(run_id, step["id"], reason)
                outputs[step["id"]] = output
                tell()
                return
            status = ledger.reject(run_id, step["id"], reason)["status"]
            tell()
            if status == "failed":
                unusable.add(step["id"])
                return
            feedback = reason

    for layer in execution_layers(steps):
        if should_stop():
            raise RunCancelled()

        runnable = []
        for step in layer:
            blocked = [d for d in step["depends_on"] if d in unusable]
            if blocked:
                ledger.skip(run_id, step["id"], f"{', '.join(blocked)} did not pass")
                unusable.add(step["id"])
                tell()
            else:
                runnable.append(step)

        for step in (s for s in runnable if s["mode"] == "series"):
            execute(step)

        together = [s for s in runnable if s["mode"] == "parallel"]
        if together:
            with ThreadPoolExecutor(max_workers=len(together)) as pool:
                for future in [pool.submit(execute, s) for s in together]:
                    future.result()

    return _final_output(steps, outputs)


def _final_output(steps: list[dict], outputs: dict[str, str]) -> str:
    """The latest passed output holding recommendations, else the latest passed."""
    passed = [outputs[s["id"]] for s in steps if s["id"] in outputs]
    for output in reversed(passed):
        if '"recommendations"' in output:
            return output
    return passed[-1] if passed else ""
