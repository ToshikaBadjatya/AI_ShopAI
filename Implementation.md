# Implementation in progress

The rules for this file are in [Implementation_Rules.md](Implementation_Rules.md#5-implementationmd).

## Goal
Make the Recommendation agent the controller of a run. It builds the context, designs the sequence of steps for the specialists, and judges each step's result against its criteria, recording everything in a ledger. This replaces the single Recommendation Master crew run inside `RecommendationFlow`. Feature_List.json entries: P05, P06, P12.

## Branch
`main`. The branch rule was removed from Implementation_Rules.md on 2026-12-26. Nothing is committed.

## Decisions
- 2026-12-26: The controller is the Recommendation agent only, with two tools: Context Builder and Task Register.
- 2026-12-26: The controller delegates every step to the existing specialists (planner, recommendation scraper, reviewer, visualizer). They stay as they are.
- 2026-12-26: The controller designs the sequence per request: agents, each agent's tasks, response criteria, series or parallel, final output. It picks only from known agents.
- 2026-12-26: Approach A. The sequence is validated in Python and run for real, not added to a prompt as advice.
- 2026-12-26: The "never commit to main" rule is removed. Commits still happen only when the user asks.
- 2026-12-26: Feature_List.json entries are rewritten in place (P05, P06, P12), not appended.
- 2026-12-26: The Context Builder tool is left for later. The design task gets its context as task inputs.
- 2026-12-26: The Wardrobe manager is renamed the Wardrobe Agent and is not implemented. The Marketplace agent is added to the controller: it researches live listings when the shopper wants to buy.
- 2026-12-26: Any architecture change updates ARCHITECTURE.md in the same step. The test cases are previewed before implementation starts.

My calls, open to correction:
- The verdict on each step is a structured answer from the controller (`passed`, `reason`), and Python records it in the ledger with the same methods the Task Register tool exposes. A local model that must call a tool correctly after every step is too fragile.
- A failed step skips the steps that depend on it. Re-planning the remainder is not built in this piece.
- The five existing ledger tools and the old master crew stay in place until the new path is checked live.

## Steps
- [x] Rewrite Feature_List.json entries P05, P06, P12
- [x] Preview the test cases and get the user's go-ahead
- [x] Write the failing tests: `tests/test_task_register.py`, `tests/test_context_builder.py`, `tests/test_controller.py`
- [x] Scenario ledger: `src/shopai/memory/scenario_memory.py`, `src/shopai/scenario.py`
- [x] Task Register tool: `src/shopai/tools/task_register_tool.py`
- [ ] Context Builder tool: deferred by the user on 2026-12-26; its tests skip until `src/shopai/tools/context_builder_tool.py` exists
- [x] Runner: `src/shopai/controller.py`
- [x] Controller agent and tasks in `agents.yaml` and `tasks.yaml`; `Shopai.run_controller` in `crew.py`
- [x] Flow step `run_controller` replaces `run_master` in `flow.py`; the tests that patched `recommendation_crew` now patch `run_controller`
- [x] Update ARCHITECTURE.md (flow diagram, controller section, scenario memory)
- [x] Full test suite passes: 263 passed, 1 skipped (Context Builder)
- [ ] Live check with `./init.sh start`: a detailed request and a narrow request give different ledgers
- [ ] Update Feature_List.json status and evidence after the live checks
- [x] Rewrite SESSION_HANDOFF.md

## Verification
1. `SUPABASE_URL=x SUPABASE_ANON_KEY=x uv run pytest`
2. `./init.sh start`, then post to `/outfit/plan/regular`:
   - A detailed request: expect a ledger with plan, recommend, review and visualize steps, each passed.
   - "Just show me a casual shirt": expect fewer steps.
3. Stop a running plan and check that its status becomes `cancelled`.
4. `./init.sh stop`

## Links
- Approved plan: `/Users/toshikabadjatya/.claude/plans/we-ll-be-building-the-gleaming-fountain-of-99bde07a-ceea-4e81-9d22-2035424050b5.md`
