# Implementation in progress

The rules for this file are in [Implementation_Rules.md](Implementation_Rules.md#5-implementationmd).

## Goal
Turn the request pipeline into a CrewAI Flow that routes each request (FastAPI → clarification routing → Recommendation Master), as ARCHITECTURE.md describes. It also fixes plans being read from the reviewer's verdict instead of the master's output (Feature_List.json G08, P04).

## Branch
`feat/recommendation-flow`. Nothing on it is committed yet.

## Decisions
- 2026-12-25: The validator stays in the API, so rejections stay instant and the Android app doesn't change.
- 2026-12-25: The hierarchical master crew stays as it is, run as one Flow step.
- 2026-12-25: Session files (rules, `init.sh`, feature list, implementation file, handoff) live in the repo root, and the handoff is one file rewritten each session.
- 2026-12-25: [Feature_List.json](Feature_List.json) replaces Feature_List.md. It has no enforcing test; the rules keep it honest.

## Steps
- [x] Write `tests/test_flow.py` and watch it fail
- [x] Add `RecommendationFlow` in [src/shopai/flow.py](src/shopai/flow.py): intake → assess_clarity → route → ask_question or run_master
- [x] Make `run_master_recommendation` in [src/shopai/crew.py](src/shopai/crew.py) run the flow, keeping its signature and return shape
- [x] Read the plan from the master task's output, not the crew's last output
- [x] Add the flow diagram to [ARCHITECTURE.md](ARCHITECTURE.md) and `flow.py` to the [CLAUDE.md](CLAUDE.md) layout
- [x] Full test suite passes
- [x] Add [Implementation_Rules.md](Implementation_Rules.md), [init.sh](init.sh), [Feature_List.json](Feature_List.json) and [SESSION_HANDOFF.md](SESSION_HANDOFF.md), and link the rules from CLAUDE.md
- [ ] Live check with `./init.sh start`: a vague request returns a question
- [ ] Live check: a detailed request with the same `runId` reaches the master step
- [ ] Live check: `POST /outfit/plan/{runId}/stop` ends a running plan
- [ ] Confirm the flow's trace appears in the `shopai` project in Arize
- [ ] After each live check passes, update P04 in Feature_List.json (status, evidence, `updated_at`)
- [ ] Commit on the branch, when the user asks

## Verification
1. `SUPABASE_URL=x SUPABASE_ANON_KEY=x uv run pytest`
2. `./init.sh start`, then post to `/outfit/plan/regular`:
   - `"Plan an outfit for today's office."` should return a question.
   - A detailed request with the same `runId` should reach "Planning your looks...". Allow several minutes on the local model.
3. Stop that run and check that its status becomes `cancelled`.
4. `./init.sh stop`

## Links
- Earlier routing design: [docs/superpowers/specs/2026-09-06-master-agent-clarity-routing-design.md](docs/superpowers/specs/2026-09-06-master-agent-clarity-routing-design.md)
