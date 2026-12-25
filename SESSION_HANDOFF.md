# Session handoff
Updated: 2026-12-25

## State now
- Branch `feat/recommendation-flow`, created from `main` at `f1bff72` ("config changes"). Nothing on it is committed yet.
- Uncommitted: the Flow work, the session files and edits to three existing files (full list under *Files changed*).
- Tests: `SUPABASE_URL=x SUPABASE_ANON_KEY=x uv run pytest` gives 218 passed.

## Tasks completed
- The request pipeline is now a CrewAI Flow: intake → assess clarity → route → ask a question or run the master crew.
- Plans are read from the master task's output, not the reviewer's verdict (G08).
- Added `init.sh` to check prerequisites and start, stop and check the API.
- Added `Implementation_Rules.md` and linked it from CLAUDE.md so every session loads it.
- Replaced the feature table with `Feature_List.json`: 40 entries, each with a description, evidence, status and timestamp.
- Recreated `Implementation.md`, which had gone missing from disk.
- Rewrote this handoff with a fixed template.
- Settings: `.env` holds Supabase, Mem0, Hugging Face and Arize values, entered by the user and not recorded here. Arize now also traces model calls, through `openinference-instrumentation-openai`, committed in `f1bff72`.

## Verification steps
| Check | Result |
|---|---|
| `uv run pytest`, full suite | 218 passed |
| `uv run pytest tests/test_flow.py` | 6 passed |
| `./init.sh check`, `start`, `status`, `stop` | All worked; `start` passed its smoke test, and `stop` left port 8000 free |
| `./init.sh start` with another program on port 8000 | Refused, named the process and left it running |
| One-off check of `Feature_List.json` | Valid: 40 entries, all fields present, statuses valid, no `verified` entry without evidence |
| Mem0 and Hugging Face keys | Both accepted |
| Arize export with a test request | No errors logged |

**Not checked:**
- The Flow on the live server: a vague request returning a question, a detailed request reaching the master, and a stop. The earlier attempt was interrupted.
- Whether model-call spans appear in the `shopai` project in Arize.
- Supabase with a signed-in user, and image generation (uses credits).
- The Android app.

## Files changed
**New**
- [src/shopai/flow.py](src/shopai/flow.py): `RecommendationFlow`
- [tests/test_flow.py](tests/test_flow.py): 6 tests for routing, stop handling, the token staying out of state, and plan parsing
- [init.sh](init.sh): `check`, `start`, `stop` and `status` for the API
- [Implementation_Rules.md](Implementation_Rules.md): the rules for every session
- [Feature_List.json](Feature_List.json): the feature list
- [Implementation.md](Implementation.md): the work in progress
- [SESSION_HANDOFF.md](SESSION_HANDOFF.md): this file

**Modified**
- [src/shopai/crew.py](src/shopai/crew.py): `run_master_recommendation` now runs the flow; added `_run_text` and `_crew_inputs`
- [ARCHITECTURE.md](ARCHITECTURE.md): flow diagram under "Request flow"
- [CLAUDE.md](CLAUDE.md): imports the rules, links the new files, lists `flow.py` and `init.sh`, and uses `./init.sh start`
- [.gitignore](.gitignore): ignores `.run/`

## Decisions made
**By you**
- The validator stays in the API; the master crew stays as one Flow step.
- Session files go in the repo root, with one handoff file rewritten each session.
- `Feature_List.json` replaces `Feature_List.md`, with no enforcing test.

**My calls**
- Saved your Supabase publishable key as `SUPABASE_ANON_KEY`, since the new key replaces the anon key.
- Set `MODEL=qwen3-16k:latest` in `.env`: it has a 16,384-token context where the other local copies have 4,096.
- Left the older ShopAI server on port 8001 running, because I didn't start it.
- `init.sh` refuses a busy port and never kills the process holding it.

## Open questions
1. `Implementation.md` was missing from disk between two of my turns, although I had written it. Did you delete it on purpose?
2. Should the review task be removed from the master crew, since its output is unused? (G06)
3. Should the guardrail fix for the unsure-beginner request come next? (G04)
4. Should the saved profile be passed to planning? (G01)

## Next step
Run the live checks in [Implementation.md](Implementation.md) with `./init.sh start`. After each one passes, update P04 in `Feature_List.json`. Commit the branch when you ask.

## Running processes
- Nothing started this session is running; `./init.sh status` reports not running.
- Port 8001 is held by a Python process (pid 30932) from an older ShopAI copy. This session didn't start it.
