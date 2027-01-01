import json
import logging
import re
import threading
import time
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

from crewai import Agent, Crew, Process, Task
from crewai.project import CrewBase, agent, crew, task
from crewai.agents.agent_builder.base_agent import BaseAgent

from shopai.clarity import score_request
from shopai.llm import default_llm, llm_for, quick_llm
from shopai.memory import memory
from shopai.memory.user_memory import verified_user_id
from shopai.prompts import (
    MODE_JUDGE,
    PLANNING_PROMPT_TEMPLATE,
    PLANNING_SYSTEM_TEMPLATE,
    RECOMMENDATION_SYSTEM_TEMPLATE,
    RECOMMENDATION_PROMPT_TEMPLATE,
    VISUALIZE_SYSTEM_TEMPLATE,
    VISUALIZE_PROMPT_TEMPLATE,
)
from shopai import progress
from shopai.clarification import (
    ClarificationAssessment,
    before_agent_hook,
    fallback_result,
    verify_assessment,
)
from shopai.controller import run_scenario
from shopai.flow import RecommendationFlow
from shopai.runs import RunCancelled
from shopai.write_memory import WriteJudgement, apply_judgement
from shopai.scenario import DEFAULT_FINAL_OUTPUT_SHAPE as DEFAULT_SHAPE, StepVerdict, ensure_scenario
from shopai.tools.clarification_tools import clarification_context_tools
from shopai.tools.registry import select_tools
from shopai.tools.outfit_scraper_tool import OutfitScraperTool
from shopai.tools.task_ledger_tools import task_ledger_tools
from shopai.tools.task_register_tool import task_register_tools
from shopai.tools.validation_tools import validate_request
from shopai.tools.outfit_visualization_tool import OutfitVisualizationTool


# The clarifier turns one named gap into one question - small, bounded work
# that would suit a smaller model than the rest of the crew needs.
#
# Empty for now, meaning it shares the crew's default. The gateway this
# project points at only has usable provider keys behind its own "auto"
# routing: naming a model directly - gemma-4-31b-it, qwen3-8b, gpt-5-mini,
# any of them - returns "no candidate model has a configured, usable provider
# key" or an exhausted quota. Set this to a model id once the gateway can
# serve one, and llm_for() will pin it.



# Two steps can name the same specialist and run in parallel. One Agent object
# is not safe to drive from two threads, so steps sharing an agent take turns.
_AGENT_LOCKS: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)

# What each specialist needs said to it beyond the step's own tasks.
_STEP_NOTES = {
    "recommendation_agent": (
        "Use the outfit_product_scraper tool for each outfit piece to fetch bestseller "
        "product links from Amazon, Flipkart, Myntra and Meesho. Compare by price, quality "
        "and fit, and stay within the budget."
    ),
    "marketplace_agent": (
        "The shopper wants to buy. For each product in the earlier output, use the "
        "outfit_product_scraper tool to find the same kind of piece on Amazon, Flipkart, "
        "Myntra and Meesho. Compare price, rating and stock, stay within the budget, and "
        "put forward the best in-stock listing for each piece. Report only what the search "
        "returned, and say so when a price or link could not be confirmed."
    ),
    "visualize_agent": (
        "Call the outfit_visualizer tool once with product_url (the first product URL in "
        "the earlier output), outfit_description (a short plain-text summary of the outfit), "
        "gender, height and body_type. Embed the returned image in the markdown with "
        "standard image syntax."
    ),
}


def _no_progress(_: str) -> None:
    pass


def _never_stop() -> bool:
    return False


def step_hook(
    on_progress: Callable[[str], None], should_stop: Callable[[], bool]
) -> Callable[[Any], None]:
    """A CrewAI step callback that reports each step and honours a stop.

    CrewAI calls it after every agent step without catching what it raises,
    so raising RunCancelled here ends kickoff at the next step. A model call
    already in flight still finishes first - a thread cannot be interrupted
    mid-request.
    """
    def hook(step: Any) -> None:
        if should_stop():
            raise RunCancelled()
        line = progress.progress_text(step)
        if line:
            on_progress(line)

    return hook


logger = logging.getLogger(__name__)

# The clarifier's how-to-clarify skill lives here. Its components are opened
# through the load_clarification_reference tool, not read from the prompt.
SKILLS_DIR = Path(__file__).resolve().parent / "skills"


@CrewBase
class Shopai():
    """Shopai crew"""

    agents: list[BaseAgent]
    tasks: list[Task]

    # ------------------------------------------------------------------
    # Agent definitions (used by both the full crew and step methods)
    # ------------------------------------------------------------------

    @agent
    def planning_agent(self) -> Agent:
        return Agent(
            llm=default_llm(),
            config=self.agents_config['planning_agent'],  # type: ignore[index]
            tools=[],
            system_template=PLANNING_SYSTEM_TEMPLATE,
            prompt_template=PLANNING_PROMPT_TEMPLATE,
            use_system_prompt=True,
            verbose=True
        )

    @agent
    def recommendation_agent(self) -> Agent:
        return Agent(
            llm=default_llm(),
            config=self.agents_config['recommendation_agent'],  # type: ignore[index]
            tools=[OutfitScraperTool()],
            system_template=RECOMMENDATION_SYSTEM_TEMPLATE,
            prompt_template=RECOMMENDATION_PROMPT_TEMPLATE,
            use_system_prompt=True,
            verbose=True
        )

    @agent
    def marketplace_agent(self) -> Agent:
        """Researches live listings for the products the shopper wants to buy."""
        return Agent(
            llm=default_llm(),
            config=self.agents_config['marketplace_agent'],  # type: ignore[index]
            tools=[OutfitScraperTool()],
            verbose=True
        )

    @agent
    def visualize_agent(self) -> Agent:
        return Agent(
            llm=default_llm(),
            config=self.agents_config['visualize_agent'],  # type: ignore[index]
            tools=[OutfitVisualizationTool()],
            system_template=VISUALIZE_SYSTEM_TEMPLATE,
            prompt_template=VISUALIZE_PROMPT_TEMPLATE,
            use_system_prompt=True,
            verbose=True
        )

    # ------------------------------------------------------------------
    # Task definitions (used by the full sequential crew)
    # ------------------------------------------------------------------

    @task
    def planning_task(self) -> Task:
        return Task(
            config=self.tasks_config['planning_task'],  # type: ignore[index]
        )

    @task
    def recommendation_task(self) -> Task:
        return Task(
            config=self.tasks_config['recommendation_task'],  # type: ignore[index]
            context=[self.planning_task()],
        )

    @task
    def visualize_task(self) -> Task:
        return Task(
            config=self.tasks_config['visualize_task'],  # type: ignore[index]
            context=[self.planning_task(), self.recommendation_task()],
            output_file='src/shopai/output/shopping_guide.md'
        )

    # ------------------------------------------------------------------
    # Full sequential crew (original behaviour preserved)
    # ------------------------------------------------------------------

    @crew
    def crew(self) -> Crew:
        """Creates the Shopai crew"""
        return Crew(
            agents=self.agents,
            tasks=self.tasks,
            process=Process.sequential,
            verbose=True,
        )

    # ==================================================================
    # HITL step methods
    # ==================================================================

    # ==================================================================
    # Architecture agents (validator / master / reviewer)
    #
    # Deliberately NOT decorated with @agent or @task: CrewBase collects
    # decorated members into self.agents and self.tasks, which is what crew()
    # above is built from. Leaving these plain keeps that crew as it was.
    # Note also that a task config naming an undecorated agent raises a
    # KeyError at class construction - so their task configs carry no `agent:`.
    # ==================================================================

    def recommendation_master_agent(self) -> Agent:
        """Manager of the recommendation crew - delegates, never executes.

        Carries no tools of its own. CrewAI refuses a `manager_agent` that has
        any, because it reserves the manager's toolset for the delegation tools
        it injects. The ledger reaches it on the task instead - see
        `recommendation_crew`.
        """
        return Agent(
            llm=default_llm(),
            config=self.agents_config['recommendation_master_agent'],  # type: ignore[index]
            tools=[],
            allow_delegation=True,
            verbose=True,
        )

    def review_recommendation_agent(self) -> Agent:
        """Second pass over the curated recommendations."""
        return Agent(
            llm=default_llm(),
            config=self.agents_config['review_recommendation_agent'],  # type: ignore[index]
            tools=[],
            verbose=True,
        )

    def clarification_agent(
        self, run_id: str = "", access_token: str = "", tool_names: list[str] | None = None
    ) -> Agent:
        """Judges which categories the shopper stated, using read-only context tools.

        Not a manager, so CrewAI lets it hold tools. No delegation: it has no
        one to hand work to. `tool_names` limits it to those tools, so the
        prompt carries only their descriptions; None keeps all of them.
        """
        tools = clarification_context_tools(run_id, access_token)
        if tool_names is not None:
            tools = [tool for tool in tools if tool.name in tool_names]

        return Agent(
            # Short judgement work: answer without the thinking pass.
            llm=quick_llm(),
            config=self.agents_config['clarification_agent'],  # type: ignore[index]
            tools=tools,
            allow_delegation=False,
            skills=[SKILLS_DIR],
            # Bounded so the fallback fires well inside the app's 120 s read
            # timeout; an unbounded clarifier would outlive the request.
            max_iter=4,
            max_execution_time=60,
            verbose=True,
        )

    def recommendation_crew(
        self,
        run_id: str = "",
        step_callback: Callable[[Any], None] | None = None,
        task_callback: Callable[[Any], None] | None = None,
    ) -> Crew:
        """Hierarchical crew: the master routes work to the specialists.

        CrewAI requires the manager to sit outside the agents list, and refuses
        a manager carrying tools. The ledger therefore rides on the master's
        task rather than on the master: at execution time CrewAI resolves
        `task.tools or agent.tools` and then merges the delegation tools into
        whatever that produced, so the master ends up holding both.

        The callbacks are how a background run reports progress and notices a
        stop - see step_hook.
        """
        return Crew(
            agents=[
                self.recommendation_agent(),
                self.review_recommendation_agent(),
                self.visualize_agent(),
            ],
            tasks=[
                Task(
                    config=self.tasks_config['master_recommendation_task'],  # type: ignore[index]
                    tools=task_ledger_tools(run_id) if run_id else [],
                ),
                Task(config=self.tasks_config['review_recommendation_task']),  # type: ignore[index]
            ],
            process=Process.hierarchical,
            manager_agent=self.recommendation_master_agent(),
            step_callback=step_callback,
            task_callback=task_callback,
            verbose=True,
        )

    # ==================================================================
    # Guardrail
    # ==================================================================

    def run_validation(self, prompt: str) -> dict:
        """Guardrail. Runs the validation tools directly - no agent, no LLM.

        Kept as a method so callers do not have to care that the check stopped
        being agentic.

        Returns:
            {"intent": ..., "reason": ..., "clarification": ..., "findings": {...}}
        """
        return validate_request(prompt)

    def _clarifier_tool_names(self, prompt: str) -> list[str] | None:
        """The clarifier's tools for this message: the skill's loader, plus the best match.

        None means "all of them" - a selection that fails must not cost the
        shopper their question, so it never turns into the keyword fallback.
        """
        try:
            chosen = select_tools(
                "clarification_agent", prompt, k=2, pin=("load_clarification_reference",)
            )
        except Exception:
            return None
        return [tool.name for tool in chosen]

    def judge_writes(self, user_text: str) -> WriteJudgement:
        """Judge mode: which statements in the message are worth remembering.

        The agent only judges; shopai.write_memory checks and stores. Any
        failure is an empty judgement, so nothing is saved.
        """
        try:
            rules = (SKILLS_DIR / "how-to-clarify" / "Judge.md").read_text()
            agent = self.clarification_agent(tool_names=[])
            task = Task(
                config=self.tasks_config['write_judge_task'],  # type: ignore[index]
                agent=agent,
                output_pydantic=WriteJudgement,
            )
            result = Crew(
                agents=[agent], tasks=[task], process=Process.sequential, verbose=False,
            ).kickoff(inputs={
                "shopping_request": user_text,
                "judge_rules": f"{MODE_JUDGE}\n\n{rules}",
            }).pydantic
            return result if result is not None else WriteJudgement()
        except Exception:
            logger.warning("write judge failed", exc_info=False)
            return WriteJudgement()

    def schedule_write(self, user_text: str, access_token: str) -> threading.Thread | None:
        """Judge, then save, in the background: the shopper's answer never waits.

        Only a verified user gets a judge call. Returns the thread, or None when nothing was scheduled.
        """
        if not access_token or not user_text.strip():
            return None
        user_id = verified_user_id(access_token)
        if not user_id:
            return None

        def job() -> None:
            try:
                judgement = self.judge_writes(user_text)
                apply_judgement(judgement, user_text, user_id, access_token)
            except Exception:
                logger.warning("write job failed", exc_info=False)

        thread = threading.Thread(target=job, name="write-memory", daemon=True)
        thread.start()
        return thread

    def run_clarification(
        self, prompt: str, user_text: str, run_id: str = "", access_token: str = "",
        step_callback: Callable[[Any], None] | None = None,
    ) -> dict:
        """Is this request plannable, and if not, what is the one question?

        A request the keyword scorer already rates high skips the agent -
        there is nothing to ask. Otherwise the agent judges, and Python
        verifies: see shopai.clarification. Any agent failure falls back to
        the keyword scorer with a templated question. A stop is not a failure:
        RunCancelled is a BaseException, so the fallback never catches it.
        """
        keyword = score_request(user_text)
        if keyword["tier"] == "high":
            return {**keyword, "question": "", "source": "keyword"}

        # The hook before the agent: what code can settle costs no model call.
        decided = before_agent_hook(user_text, keyword)
        if decided is not None:
            return decided

        started = time.monotonic()
        result = self._clarify_with_agent(
            prompt, user_text, run_id, access_token, step_callback, keyword
        )
        # Timing only: no message text, so nothing personal reaches the log.
        logger.info(
            "clarification source=%s tier=%s seconds=%.1f",
            result["source"], result["tier"], time.monotonic() - started,
        )
        return result

    def _clarify_with_agent(
        self, prompt: str, user_text: str, run_id: str, access_token: str,
        step_callback: Callable[[Any], None] | None, keyword: dict,
    ) -> dict:
        try:
            agent = self.clarification_agent(
                run_id, access_token, tool_names=self._clarifier_tool_names(prompt)
            )
            task = Task(
                config=self.tasks_config['clarification_task'],  # type: ignore[index]
                agent=agent,
                output_pydantic=ClarificationAssessment,
            )
            crew = Crew(
                agents=[agent], tasks=[task], process=Process.sequential,
                step_callback=step_callback, verbose=False,
            )
            assessment = crew.kickoff(inputs={"shopping_request": prompt}).pydantic
            if assessment is None:
                raise ValueError("the clarifier returned no structured output")
            return verify_assessment(assessment, user_text, keyword=keyword)
        except Exception:
            return fallback_result(keyword, user_text)

    # ==================================================================
    # Controller
    # ==================================================================

    def recommendation_controller_agent(self, tools: list | None = None) -> Agent:
        """The controller: designs the run and judges each step.

        Not a manager - CrewAI refuses a manager that holds tools, and the
        controller needs the task register. It delegates by designing, not
        through CrewAI delegation, so it never delegates mid-task.
        """
        return Agent(
            llm=default_llm(),
            config=self.agents_config['recommendation_controller_agent'],  # type: ignore[index]
            tools=tools or [],
            allow_delegation=False,
            max_iter=12,
            verbose=True,
        )

    def run_controller(
        self,
        inputs: dict,
        run_id: str,
        hook: Callable[[Any], None] | None = None,
        on_progress: Callable[[str], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
        on_step: Callable[[], None] | None = None,
    ) -> str:
        """Design the run, then run it. Returns the final output text.

        The controller registers its design in the run's scenario ledger. A
        design that is missing or unusable is replaced by the default sequence,
        so a model that fumbles the design still produces a plan. A stop is not
        a fumble: RunCancelled is a BaseException and passes straight through.
        """
        ledger = memory.scenario
        ledger.delete(run_id)

        try:
            self._design_scenario(inputs, run_id, hook)
        except Exception:
            pass
        ensure_scenario(ledger, run_id)
        if on_step is not None:
            on_step()

        return run_scenario(
            run_id,
            ledger,
            run_step=lambda step, prior, feedback: self._run_scenario_step(
                step, prior, feedback, inputs, hook
            ),
            judge=lambda step, output: self._judge_step(step, output, inputs, hook),
            on_progress=on_progress or _no_progress,
            should_stop=should_stop or _never_stop,
            on_step=on_step,
        )

    def _design_scenario(
        self, inputs: dict, run_id: str, hook: Callable[[Any], None] | None
    ) -> None:
        """Let the controller write its design into the ledger."""
        agent = self.recommendation_controller_agent(task_register_tools(run_id))
        task = Task(
            config=self.tasks_config['controller_design_task'],  # type: ignore[index]
            agent=agent,
        )
        Crew(
            agents=[agent], tasks=[task], process=Process.sequential,
            step_callback=hook, verbose=False,
        ).kickoff(inputs=inputs)

    def _step_prompt(
        self, step: dict, prior: dict, feedback: str, inputs: dict
    ) -> tuple[str, str]:
        """The description and expected output a specialist is given for a step."""
        lines = [
            f"Shopper's request: {inputs['shopping_request']}",
            f"The shopper is {inputs['gender']}, height {inputs['height']}, body type "
            f"{inputs['body_type']}, style preference {inputs['style']}. Budget "
            f"{inputs['budget']}, shopping in {inputs['location']}.",
            "Your tasks:",
            *[f"- {t}" for t in step["tasks"]],
        ]
        if step["criteria"]:
            lines += ["Your answer must meet:", *[f"- {c}" for c in step["criteria"]]]
        if step["agent"] in _STEP_NOTES:
            lines.append(_STEP_NOTES[step["agent"]])
        for step_id, output in prior.items():
            lines += [f"Output of the earlier step '{step_id}':", output]
        if feedback:
            lines.append(f"Your last attempt was rejected: {feedback} Fix exactly that.")

        # Both product steps hand back the product JSON, so the later one - the
        # marketplace's checked listings - becomes the run's result.
        expected = (
            DEFAULT_SHAPE if step["agent"] in ("recommendation_agent", "marketplace_agent")
            else "Your finished work for these tasks, as plain text or markdown."
        )
        return "\n".join(lines), expected

    def _run_scenario_step(
        self, step: dict, prior: dict, feedback: str, inputs: dict,
        hook: Callable[[Any], None] | None,
    ) -> str:
        """Run one registered step on its specialist and return its output."""
        description, expected = self._step_prompt(step, prior, feedback, inputs)
        specialist = getattr(self, step["agent"])()
        task = Task(description=description, expected_output=expected, agent=specialist)
        crew = Crew(
            agents=[specialist], tasks=[task], process=Process.sequential,
            step_callback=hook, verbose=False,
        )
        with _AGENT_LOCKS[step["agent"]]:
            # The inputs fill the {placeholders} in the agent's own goal.
            result = crew.kickoff(inputs=inputs)
        return str(getattr(result, "raw", result))

    def _judge_step(
        self, step: dict, output: str, inputs: dict,
        hook: Callable[[Any], None] | None,
    ) -> tuple[bool, str]:
        """The controller's verdict on one step. A step with no criteria passes
        without a model call - there is nothing to judge it against."""
        if not step["criteria"]:
            return True, "no criteria set"

        agent = self.recommendation_controller_agent()
        task = Task(
            config=self.tasks_config['controller_judge_task'],  # type: ignore[index]
            agent=agent,
            output_pydantic=StepVerdict,
        )
        verdict = Crew(
            agents=[agent], tasks=[task], process=Process.sequential,
            step_callback=hook, verbose=False,
        ).kickoff(inputs={
            "step_id": step["id"],
            "step_agent": step["agent"],
            "step_tasks": "; ".join(step["tasks"]),
            "step_criteria": "; ".join(step["criteria"]),
            "step_output": output[:6000],
        }).pydantic
        if verdict is None:
            raise ValueError("the controller returned no verdict")
        return verdict.passed, verdict.reason

    def run_master_recommendation(
        self, prompt: str, profile: dict | None = None, run_id: str | None = None,
        access_token: str = "",
        on_progress: Callable[[str], None] | None = None,
        should_stop: Callable[[], bool] | None = None,
        on_step: Callable[[], None] | None = None,
    ) -> dict:
        """Run one turn of a request through the RecommendationFlow.

        See shopai.flow for the steps: a clear request goes to the
        Recommendation Master crew, anything else gets one question back.

        `on_progress` hears a line each time the run moves on, and
        `should_stop` is asked between phases and after every agent step - a
        True ends the run by raising RunCancelled. Both are optional.

        Returns:
            {"recommendations": [...], "summary": "...", "raw": "...",
             "run_id": "...", "clarity": {...}}
        """
        on_progress = on_progress or _no_progress
        should_stop = should_stop or _never_stop
        flow = RecommendationFlow(
            self,
            access_token=access_token,
            on_progress=on_progress,
            should_stop=should_stop,
            hook=step_hook(on_progress, should_stop),
            on_step=on_step,
        )
        return flow.kickoff(inputs={
            "run_id": run_id or str(uuid.uuid4()),
            "prompt": prompt,
            "profile": profile or {},
        })

    def _run_text(self, run_id: str, prompt: str, access_token: str) -> str:
        """Every user turn of the run, which is what clarity is scored on -
        how a vague request climbs low -> medium -> high as the user answers."""
        # Supabase transcript disabled until it is reimplemented: each message
        # is scored on its own.
        # if not access_token:
        #     return prompt
        # try:
        #     return memory.conversation.user_text(
        #         run_id, access_token=access_token
        #     ) or prompt
        # except Exception:
        #     # A Supabase token is short-lived and the app does not refresh it
        #     # yet, so an expired one here is routine. Scoring this message
        #     # alone beats failing the request over a transcript read.
        #     return prompt
        return prompt

    def _crew_inputs(
        self, prompt: str, profile: dict, run_id: str, user_text: str, clarity: dict
    ) -> dict:
        """What the master crew's task templates are filled in with."""
        styles = profile.get("styles") or []
        return {
            "shopping_request": prompt,
            "location": "India",
            "budget": "5000 INR",
            "gender": profile.get("gender") or "female",
            "height": profile.get("height") or "5'6\"",
            "body_type": profile.get("bodyType") or "average",
            "style": ", ".join(styles) or "casual",
            # The master sees which run it is on. Its ledger tools are already
            # bound to this id and take no run_id argument, so this is for the
            # agent's own reference - it cannot be used to write elsewhere.
            "run_id": run_id,
            # The run's accumulated turns, not just this message.
            "conversation_text": user_text,
            "clarity_tier": clarity["tier"],
            "clarity_present": ", ".join(clarity["present"]) or "none",
            "clarity_missing": ", ".join(clarity["missing"]) or "none",
            "explicit_request": (
                "yes - they asked to be shown recommendations" if clarity["explicit_request"] else "no"
            ),
            "wants_choice": (
                "yes - they asked you to help them choose" if clarity["wants_choice"] else "no"
            ),
        }

    def _append_turn(self, run_id: str, sender: str, message: str, access_token: str) -> None:
        """Record one turn in the run's transcript. Best-effort.

        A Supabase access token is short-lived (~1h) and not every caller
        refreshes it yet, so a write failure here is routine, not exceptional -
        it must never cost the caller their plan. Recording the transcript is
        infrastructure for scoring and history, not the thing that was asked for.
        """
        # Supabase transcript disabled until it is reimplemented: nothing is recorded.
        # if not access_token or not message:
        #     return
        #
        # try:
        #     memory.conversation.append(run_id, sender, message, access_token=access_token)
        # except Exception:
        #     pass
        return

    def _parse_recommendation_crew_output(self, raw: str) -> dict:
        """The manager writes prose as often as JSON - keep whichever we get."""
        parsed = self._extract_json_from_text(raw)

        if isinstance(parsed, dict) and isinstance(parsed.get("recommendations"), list):
            return {
                "recommendations": parsed["recommendations"],
                "summary": "",
                "raw": raw,
                "top_pick": str(parsed.get("top_pick") or ""),
            }

        if isinstance(parsed, list):
            return {"recommendations": parsed, "summary": "", "raw": raw}

        return {"recommendations": [], "summary": raw.strip(), "raw": raw}

    def run_planning(self, inputs: dict) -> dict:
        """Run only the planning agent/task.

        Args:
            inputs: dict with keys shopping_request, location, budget,
                    gender, height, body_type, style.

        Returns:
            {
                "outfits": [...],   # list parsed from the agent JSON output
                "raw": "..."        # full raw string returned by the agent
            }
        """
        description = (
            "Create a comprehensive shopping plan for: {shopping_request}\n"
            "Consider the user's gender ({gender}), body type ({body_type}), "
            "height ({height}), style ({style}), and any stated preferences.\n"
            "Stay within the budget of {budget}."
        ).format(**inputs)

        t = Task(
            description=description,
            expected_output=(
                "Return a JSON array of outfit suggestions based on the shopping request. "
                "Each item must include outfit_name, items, and rationale."
            ),
            agent=self.planning_agent(),
        )

        single_crew = Crew(
            agents=[self.planning_agent()],
            tasks=[t],
            process=Process.sequential,
            verbose=True,
        )

        result = single_crew.kickoff(inputs=inputs)
        raw = str(result)
        parsed = self._parse_planning_output(raw)
        return parsed

    def run_recommendation(
        self,
        inputs: dict,
        planning_output: dict,
        approved_outfit_indices: list = None,
    ) -> dict:
        """Run only the recommendation agent/task.

        Args:
            inputs: same input dict as run_planning.
            planning_output: dict returned by run_planning.
            approved_outfit_indices: optional list of int indices selecting
                which outfits from planning_output["outfits"] to pass on.
                If None, all outfits are used.

        Returns:
            {
                "recommendations": [{"outfit_name": ..., "products": [...]}, ...],
                "raw": "..."
            }
        """
        outfits = planning_output.get("outfits", [])
        if approved_outfit_indices is not None:
            outfits = [
                outfits[i] for i in approved_outfit_indices
                if 0 <= i < len(outfits)
            ]

        planning_json = json.dumps(outfits, indent=2)

        description = (
            "You have received the following outfit suggestions from the planning agent:\n\n"
            "{planning_json}\n\n"
            "For each outfit, use the outfit_product_scraper tool on every clothing piece "
            "to fetch up to 5 bestseller product links from Amazon, Flipkart, Myntra, "
            "and Meesho.\n"
            "Research and recommend specific products for {shopping_request}.\n"
            "Compare options by price, quality, and fit with user preferences.\n"
            "Stay within the budget of {budget}."
        ).format(planning_json=planning_json, **inputs)

        t = Task(
            description=description,
            expected_output=(
                "A JSON array of product recommendations. Each entry must have: "
                "outfit_name, and products (list of objects with product_name, "
                "product_url, product_price, product_rating, product_rank)."
            ),
            agent=self.recommendation_agent(),
        )

        single_crew = Crew(
            agents=[self.recommendation_agent()],
            tasks=[t],
            process=Process.sequential,
            verbose=True,
        )

        result = single_crew.kickoff(inputs=inputs)
        raw = str(result)
        parsed = self._parse_recommendation_output(raw)
        return parsed

    def run_visualization(self, outfit_description: str, body_type: str, height: str = "") -> dict:
        """Run only the visualization agent/task.

        Args:
            outfit_description: plain-text description of the outfit items.
            body_type: user's body type, e.g. 'slim', 'curvy', 'athletic'.
            height: user's height, e.g. '5\'6"'.

        Returns:
            {"image_path": "...", "markdown_report": "...", "raw": "..."}
        """
        height_line = f"  - height: \"{height}\"\n" if height else ""
        description = (
            f"Call the outfit_visualizer tool ONCE with:\n"
            f"  - outfit_description: \"{outfit_description}\"\n"
            f"  - body_type: \"{body_type}\"\n"
            f"{height_line}\n"
            "Return the file path or URL returned by the tool."
        )

        t = Task(
            description=description,
            expected_output="The saved image file path or URL returned by the outfit_visualizer tool.",
            agent=self.visualize_agent(),
        )

        single_crew = Crew(
            agents=[self.visualize_agent()],
            tasks=[t],
            process=Process.sequential,
            verbose=True,
        )

        result = single_crew.kickoff()
        raw = str(result)
        parsed = self._parse_visualization_output(raw)
        return parsed

    # ==================================================================
    # Private parsing helpers
    # ==================================================================

    def _extract_json_from_text(self, text: str):
        """Try several strategies to extract JSON from a raw agent response.

        Returns the parsed Python object (list or dict), or None on failure.
        """
        # 1. Strip markdown code fences: ```json ... ``` or ``` ... ```
        fenced = re.search(r'```(?:json)?\s*([\s\S]+?)\s*```', text)
        candidate = fenced.group(1) if fenced else text

        # 2. Try direct parse of the candidate
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            pass

        # 3. Try to find the outermost JSON array
        array_match = re.search(r'(\[[\s\S]*\])', candidate)
        if array_match:
            try:
                return json.loads(array_match.group(1))
            except json.JSONDecodeError:
                pass

        # 4. Try to find the outermost JSON object
        obj_match = re.search(r'(\{[\s\S]*\})', candidate)
        if obj_match:
            try:
                return json.loads(obj_match.group(1))
            except json.JSONDecodeError:
                pass

        return None

    def _parse_planning_output(self, raw: str) -> dict:
        """Extract the outfit list from planning raw output.

        Returns:
            {"outfits": [...], "raw": raw}
        """
        parsed = self._extract_json_from_text(raw)

        outfits = []

        if isinstance(parsed, list):
            outfits = parsed
        elif isinstance(parsed, dict):
            # Some models wrap outfits inside {"outfits": [...] }
            outfits = parsed.get("outfits", parsed.get("outfit_suggestions", []))
            if not outfits and isinstance(parsed, dict):
                # Treat the whole dict as a single outfit entry
                outfits = [parsed]

        return {"outfits": outfits, "raw": raw}

    def _parse_recommendation_output(self, raw: str) -> dict:
        """Extract product recommendations from recommendation raw output.

        Returns:
            {"recommendations": [...], "raw": raw}
        """
        parsed = self._extract_json_from_text(raw)

        recommendations = []

        if isinstance(parsed, list):
            recommendations = parsed
        elif isinstance(parsed, dict):
            recommendations = parsed.get(
                "recommendations",
                parsed.get("products", parsed.get("items", [])),
            )
            if not recommendations:
                recommendations = [parsed]

        return {"recommendations": recommendations, "raw": raw}

    def _parse_visualization_output(self, raw: str) -> dict:
        """Extract image path or error from visualization raw output.

        Returns:
            {"image_path": "...", "markdown_report": "...", "raw": raw}
            or {"error": "...", "raw": raw} if the agent reported a failure.
        """
        # Check if agent returned a JSON error object
        try:
            import json as _json
            json_match = re.search(r'\{[^{}]+\}', raw, re.DOTALL)
            if json_match:
                parsed_json = _json.loads(json_match.group())
                if "error" in parsed_json:
                    return {"error": parsed_json["error"], "raw": raw}
                if "image_path" in parsed_json:
                    return {
                        "image_path": parsed_json["image_path"],
                        "markdown_report": raw.strip(),
                        "raw": raw,
                    }
        except Exception:
            pass

        # Fall back to regex extraction
        image_path = ""
        path_patterns = [
            r'!\[.*?\]\(([^)]+\.png)\)',
            r'saved to:\s*([^\n]+\.png)',
            r'(src/shopai/output/[^\s\n]+\.png)',
            r'(/[^\s\n]+\.png)',
        ]
        for pattern in path_patterns:
            match = re.search(pattern, raw)
            if match:
                image_path = match.group(1).strip()
                break

        return {
            "image_path": image_path,
            "markdown_report": raw.strip(),
            "raw": raw,
        }
