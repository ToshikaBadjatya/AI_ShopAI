"""The request pipeline as a CrewAI Flow.

FastAPI validates a request, then this decides where it goes:

    intake -> assess_clarity -> route -> "unclear": ask one question
                                      -> "clear":   the master crew

An unclear request ends the run with a question. The next message with the
same run id runs the flow again, scored against everything said so far.
"""

from typing import Any, Callable, Literal

from crewai.flow.flow import Flow, FlowState, listen, router, start
from pydantic import Field, PrivateAttr

from shopai import progress
from shopai.runs import RunCancelled


class RecommendationState(FlowState):
    """What the steps share. Flow state reaches events and traces, so nothing
    secret belongs here."""

    run_id: str = ""
    prompt: str = ""
    profile: dict = Field(default_factory=dict)
    user_text: str = ""
    clarity: dict = Field(default_factory=dict)


class RecommendationFlow(Flow[RecommendationState]):
    """One turn of a run. Build a new one for every request."""

    _shopai: Any = PrivateAttr()
    _access_token: str = PrivateAttr(default="")
    _on_progress: Callable[[str], None] = PrivateAttr()
    _should_stop: Callable[[], bool] = PrivateAttr()
    _hook: Callable[[Any], None] = PrivateAttr()

    def __init__(
        self,
        shopai: Any,
        access_token: str = "",
        on_progress: Callable[[str], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
        hook: Callable[[Any], None] | None = None,
    ) -> None:
        super().__init__(suppress_flow_events=True)
        self._shopai = shopai
        self._access_token = access_token
        self._on_progress = on_progress or (lambda _: None)
        self._should_stop = should_stop or (lambda: False)
        self._hook = hook or (lambda _: None)

    def _check_stop(self) -> None:
        if self._should_stop():
            raise RunCancelled()

    @start()
    def intake(self) -> None:
        # Written before the read, so scoring sees this message too.
        self._shopai._append_turn(
            self.state.run_id, "user", self.state.prompt, self._access_token
        )
        self.state.user_text = self._shopai._run_text(
            self.state.run_id, self.state.prompt, self._access_token
        )

    @listen(intake)
    def assess_clarity(self) -> None:
        self._check_stop()
        self._on_progress(progress.CLARIFYING)
        self.state.clarity = self._shopai.run_clarification(
            self.state.prompt,
            self.state.user_text,
            self.state.run_id,
            self._access_token,
            step_callback=self._hook,
        )

    @router(assess_clarity)
    def route(self) -> Literal["clear", "unclear"]:
        return "clear" if self.state.clarity["tier"] == "high" else "unclear"

    @listen("unclear")
    def ask_question(self) -> dict:
        question = self.state.clarity["question"]
        self._shopai._append_turn(
            self.state.run_id, "agent", question, self._access_token
        )
        return {
            "recommendations": [],
            "summary": question,
            "raw": question,
            "run_id": self.state.run_id,
            "clarity": self.state.clarity,
        }

    @listen("clear")
    def run_master(self) -> dict:
        inputs = self._shopai._crew_inputs(
            self.state.prompt,
            self.state.profile,
            self.state.run_id,
            self.state.user_text,
            self.state.clarity,
        )

        self._check_stop()
        self._on_progress(progress.PLANNING)
        crew = self._shopai.recommendation_crew(
            self.state.run_id,
            step_callback=self._hook,
            # The master's task is the first to finish; the reviewer's is next.
            task_callback=lambda _: self._on_progress(progress.REVIEWING),
        )
        result = crew.kickoff(inputs=inputs)
        self._check_stop()
        self._on_progress(progress.FINISHING)

        # A crew returns its last task's output, which here is the reviewer's
        # verdict. The plan is what the master's task, the first one, produced.
        outputs = getattr(result, "tasks_output", None)
        raw = str(outputs[0].raw if outputs else result)
        parsed = self._shopai._parse_recommendation_crew_output(raw)

        # A real plan's summary is blank, so nothing is recorded for it.
        self._shopai._append_turn(
            self.state.run_id, "agent", parsed.get("summary", ""), self._access_token
        )
        return {**parsed, "run_id": self.state.run_id, "clarity": self.state.clarity}
