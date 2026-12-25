# Session handoff
Updated: 2026-12-26

## State now
- Branch `main`, uncommitted. The branch rule was removed from Implementation_Rules.md this session, and the Flow work from the last session is already on `main`.
- Uncommitted: the controller work, the session files and edits to existing files (full list under *Files changed*).
- Tests: `SUPABASE_URL=x SUPABASE_ANON_KEY=x uv run pytest` gives 268 passed, 1 skipped (the Context Builder tests, which wait for that tool).

## Tasks completed
- The Recommendation Controller: the Flow's clear path now calls `Shopai.run_controller`. The controller agent designs the run with the `task_register` tool, Python validates each step, and `run_scenario` runs the steps (series or parallel), judges each against its criteria, retries up to 2 times, skips dependents of a failed step and falls back to plan, recommend, review, visualize when no usable design exists.
- A scenario ledger (`memory.scenario`) holding each step's agent, tasks, dependencies, mode, criteria, status, attempts and evidence.
- ARCHITECTURE.md: flow diagram, a controller section and the scenario memory row.
- Feature_List.json: P05, P06 and P12 rewritten in place; G09 and G10 added.
- The Marketplace agent is now a specialist the controller can use (scraper tool, `ALLOWED_AGENTS`, design guidance for buy requests). The Wardrobe manager is renamed the Wardrobe Agent in the docs and not built.
- Fixed: specialist steps now run with the run's inputs, so `{shopping_request}` in an agent's goal is filled in.
- Removed the "never commit to `main`" rule from Implementation_Rules.md, at the user's request.

## Verification steps
| Check | Result |
|---|---|
| Full suite | 268 passed, 1 skipped |
| `tests/test_task_register.py`, `tests/test_controller.py` | New, all pass |
| `./init.sh check` at the start | All checks passed, port 8000 free |
| Feature_List.json | Valid JSON, 42 entries |

**Not checked:**
- The controller on the live server: the design task and the judge task have never run against a real model. The local model may fumble the `task_register` calls; the default sequence is the fallback.
- A detailed request against a narrow one giving different ledgers.
- A stop during a controller run on the server.
- Arize traces, Supabase with a signed-in user, the Android app.

## Files changed
**New**
- [src/shopai/scenario.py](src/shopai/scenario.py): allowed agents, retry cap, default sequence, `ensure_scenario`, `execution_layers`, `StepVerdict`
- [src/shopai/memory/scenario_memory.py](src/shopai/memory/scenario_memory.py): the scenario ledger and its validation
- [src/shopai/tools/task_register_tool.py](src/shopai/tools/task_register_tool.py): the Task Register tool
- [src/shopai/controller.py](src/shopai/controller.py): `run_scenario`
- [tests/test_task_register.py](tests/test_task_register.py), [tests/test_controller.py](tests/test_controller.py), [tests/test_context_builder.py](tests/test_context_builder.py)

**Modified**
- [src/shopai/crew.py](src/shopai/crew.py): `run_controller`, `_design_scenario`, `_run_scenario_step`, `_judge_step`, `recommendation_controller_agent`
- [src/shopai/flow.py](src/shopai/flow.py): `run_master` became `run_controller`
- [src/shopai/config/agents.yaml](src/shopai/config/agents.yaml), [src/shopai/config/tasks.yaml](src/shopai/config/tasks.yaml): the controller agent and its design and judge tasks
- [src/shopai/memory/__init__.py](src/shopai/memory/__init__.py): registers `memory.scenario`
- [tests/test_flow.py](tests/test_flow.py), [tests/test_master_routing.py](tests/test_master_routing.py), [tests/test_master_run_id.py](tests/test_master_run_id.py), [tests/test_master_progress.py](tests/test_master_progress.py): patch `run_controller` instead of `recommendation_crew`
- [ARCHITECTURE.md](ARCHITECTURE.md), [Feature_List.json](Feature_List.json), [Implementation.md](Implementation.md), [Implementation_Rules.md](Implementation_Rules.md)

## Decisions made
**By you**
- The controller is the Recommendation agent, with two tools, Context Builder and Task Register; it delegates every step to the existing specialists.
- Fixed agents, free order; approach A (validated and run for real).
- Leave the Context Builder for now.
- Rewrite Feature_List.json entries rather than append; preview the tests before implementing; update ARCHITECTURE.md with any architecture change.

**My calls**
- The controller is a new agent, `recommendation_controller_agent`. `recommendation_agent` stays the product-finding specialist with the scraper, so the specialists are unchanged.
- The verdict on a step is a structured answer (`StepVerdict`) that Python records in the ledger; the controller is not asked to call a tool after every step.
- A step with no criteria passes without a model call.
- A failed step skips its dependents; re-planning is not built.
- Steps that name the same specialist take turns (a lock), so parallel steps never drive one agent from two threads.
- Without Context Builder, the design task receives its context as task inputs.
- The default sequence's visualize step depends on both recommend and review, so it runs last.

## Open questions
1. Should the live check run next? It takes several minutes on the local model.
2. Should G09 (status endpoint shows no controller ledger) be fixed before the Android app reads it?
3. Should the old `recommendation_crew` and its five ledger tools be removed once the live check passes?

## Next step
Run the live checks in [Implementation.md](Implementation.md) with `./init.sh start`: a detailed request and "just show me a casual shirt". Update P05 and P06 in Feature_List.json after each passes.

## Running processes
Nothing started this session is running. A pytest run I started was stopped. Port 8001 may still be held by an older ShopAI copy that this session did not start.
