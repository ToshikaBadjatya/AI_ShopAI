# Implementation in progress

The rules for this file are in [Implementation_Rules.md](Implementation_Rules.md#5-implementationmd).

## Goal
Replace polling with Server-Sent Events. `POST /outfit/plan/regular` and `/occasional` answer as an event stream; the server pushes `status`, `step`, `question`, `plan`, `error` and `done` events as the run moves; the Android app handles each in its receive callback and can close the connection without stopping the run. `PlanResponse` also carries `steps`, a list of `{step, status}`. The reason is a live feel: the user sees each controller step as it happens. Feature_List.json entries: P02, P01 (and it closes G09).

## Branch
`main`. Nothing is committed.

## Decisions
- 2026-12-26: Approach A. The plan POST opens the stream; `GET /outfit/plan/{runId}/events` with `Last-Event-ID` reconnects.
- 2026-12-26: Closing the stream never stops the run. Stop stays its own call.
- 2026-12-26: `PlanResponse` shares `steps`, a list of objects with `step` and `status`.
- 2026-12-26: The goal is a live feel. Partial outfits before the end are out of scope.
- 2026-12-26: This replaces the controller live check as the current piece; that check runs through the stream afterwards.

My calls, open to correction:
- `Accept: text/event-stream` selects the stream. Without it the POST answers with JSON, and polling keeps working for old clients. The new app falls back to polling if the stream can't open.
- Step statuses shown to the app: pending, in_progress, completed, failed, skipped. The ledger gains a `running` status so a step being run is told apart from one still waiting.
- The event log is bounded to 500 events and goes with the run's 15-minute TTL. A heartbeat comment every 15 seconds keeps the connection open.
- Android uses `okhttp-sse` 4.12.0 with its own client with no read timeout. Its callback is `onEvent`.

## Steps
- [x] Replace Implementation.md
- [ ] Write the failing server tests: `tests/test_run_events.py`, `tests/test_api_stream.py`, plus new cases in `tests/test_controller.py` and `tests/test_task_register.py`
- [ ] `runs.py`: event log, `emit`, `events_since`, `wait_for_events`
- [ ] `scenario_memory.py`: `start` (status `running`)
- [ ] `controller.py`, `crew.py`, `flow.py`: `on_step` threaded through
- [ ] `app.py`: `steps` on `PlanResponse`, stream negotiation, `GET /events`, `_run_job` events
- [ ] Full test suite passes
- [ ] Android: `okhttp-sse`, `PlanStreamClient`, `PlanEvent`, `steps` model, `ChatViewModel` on the stream with polling fallback
- [ ] `./gradlew assembleDebug` builds
- [ ] Live check with `curl -N` through `./init.sh start` (also the controller live check)
- [ ] Update ARCHITECTURE.md, Feature_List.json (P02, P01, G09), the architecture artifact, SESSION_HANDOFF.md

## Verification
1. `SUPABASE_URL=x SUPABASE_ANON_KEY=x uv run pytest`
2. `./init.sh start`, then `curl -N -H "Accept: text/event-stream" -H "Content-Type: application/json" -d '{"prompt": "..."}' http://127.0.0.1:8000/outfit/plan/regular`: watch status, step, plan, done. A vague prompt gives a question. A detailed request and "just show me a casual shirt" give different step lists.
3. Reconnect with `Last-Event-ID`; stop mid-run for `done` with `cancelled`.
4. `cd src/shopai/mobile && ./gradlew assembleDebug`

## Links
- Approved plan: `/Users/toshikabadjatya/.claude/plans/we-ll-be-building-the-gleaming-fountain-of-99bde07a-ceea-4e81-9d22-2035424050b5.md`

## To be decided
Not started. Decision pending: **lock the Mem0 tool-catalog sync so it never adds a tool twice.**
- Problem: `sync_missing_tools()` (registry.py) reads the catalog with `memory.tool.names()`, then adds what is missing. Mem0 takes about 2 minutes to show new entries, so a second caller (another process, `init.sh`, a script) can see them as still missing and add them again.
- Idea: hold a thread lock and a file lock (`fcntl.flock` on a lock file in the temp directory) around the sync, and keep them until Mem0 lists the tools just added or a settle timeout (about 3 minutes) runs out. Release on error.
- Open choices: lock file location; settle timeout; whether `init.sh check` should also report duplicates; whether to dedupe existing duplicates in Mem0.
- Tests to write first: two overlapping syncs add each tool once; the sync waits until Mem0 shows what it added; no wait when nothing was added; the lock is released after a failure.

## Memory component: manageMemories (built, not wired in)
Decisions, 2026-12-30:
- Typed per-user memories in Mem0 under `user_id` alone, built as an independent component (`memory.memories`).
- Stored verbatim (`infer=False`); the sentence is the main text, the rest is metadata.
- No `access_count`; `last_updated` only.
- Many small facts per type, each with a key; the same (type, key) updates.
- Hybrid matching (exact, then semantic, then lexical inside Mem0's delay), and reads re-ranked by `last_updated`, newest first, to handle "I hate yellow" then "I love yellow".
- Next: calibrate the three thresholds against real Mem0 scores (needs a throwaway `user_id`; asks first), then wire it in once the JWT is verified. Feature_List P23.

## Memory component: PersistentUserInfo (built offline, migration not applied, not wired in)
Decisions, 2026-01-01:
- Same table (`user_memory`); `src/shopai/memory/persistent_memory.py`, registered as `memory.persistent_user_info`.
- New columns through `supabase/migrations/0005_user_memory_extra_fields.sql`: gender, city, country, size_top/bottom/shoe, budget_min/max/currency. Written, waiting for the user's go-ahead to apply.
- Lists are replaced by what is sent. `None` is skipped; `""` or `[]` clears.
- Sync timing: agent-learned facts are saved once at the end of a run, user-stated only; the profile is read once per run; profile-screen saving is out of scope for now.
- 0005 applied 2027-01-01. Next: pass `fetch_user_context` into the flow's inputs (needs the JWT signature check first). Feature_List P24.

## Profile API and page (built, not checked on a device)
Decisions, 2026-01-01:
- `GET /profile` and `POST /profile/update` with `{"fields": {...}}`, authenticated by `Authorization: Bearer`; the user is the token's subject.
- The profile page gains gender, budget range (min, max, currency) and sizes (top, bottom, shoe). Location is not on the page.
- The page loads what the server saved; a save sends only fields that differ from the server's copy, and stays open with a message if it fails. Feature_List P25.
- 2026-01-01 (later): budget removed from the profile everywhere: columns dropped by migration 0006 (applied; no rows held), the save/fetch code, the API, and the page.

## Clarifier skill: how-to-clarify (built, partly checked)
Decisions, 2026-01-01:
- One skill with an always-on index and four on-demand references (when to fetch, what to fetch, how to ask, good enough), opened through `load_clarification_reference`. Worked examples sit inside each reference.
- The agent gets read tools only (profile, Mem0 recall for a Supabase-verified user, the loader). Saving to memory is a later step.
- The pass rule stays in code (`verify_assessment`); the skill only explains it.
- Known gaps, logged as G12: no accumulation across turns while the transcript is off; the agent's suggestion is discarded. Feature_List P26.

## Conversation memory (Mem0) removed
- 2027-01-01: `conversation_memory.py`, its registration, the after-plan `_compact_if_full` and their tests were deleted at the user's request. Nothing ever wrote to it. The scenario and task stores are unaffected (`tests/test_memory_stores.py`). The Supabase transcript hooks stay disabled for the reimplementation. Feature_List P13, P22, G07.

## Clarifier write task: judge, save, act (built, not checked live)
Decisions 2027-01-01: act = the existing clarification; the write runs after the answer in a background thread; the model never stores (code re-checks and writes); Judge.md drafted by Claude for the user's review.
- [x] Tests first: tests/test_write_memory.py, tests/test_write_judge_task.py
- [x] src/shopai/write_memory.py, Judge.md, write_judge_task, MODE_* prompts, Shopai.judge_writes and schedule_write, call in flow.assess_clarity
- [ ] Review Judge.md; signed-in live run; restart the API

## Clarifier prompt: out of context, cut-off messages, judge off (built, checked live)
Decisions 2027-01-02: the write judge is off (flow no longer calls schedule_write) but its code is kept; out of context = agent flags, code confirms; a cut-off message gets a friendly note and the question in one reply.
- [x] clarification.py (out_of_context, note, DANGLING_WORDS), prompts in agents.yaml and tasks.yaml, flow and app.py mapping
- [x] Live: weather in Paris refused as out of context; "Blue dress for" gets the note plus "What's the occasion?"
- [ ] Android rendering of the out-of-scope line not checked

## Code checks before the clarifier, hook on its task (built, checked live)
Decisions 2027-01-02: code checks "about shopping" and "cut off" first; the existing clarifier agent and task stay unchanged; a task hook stops a misjudged answer.
- [x] precheck and assessment_hook in clarification.py, wired in crew.run_clarification
- [ ] 5 s for messages that reach the agent: not met (11 to 24 s); needs a deadline or a slimmer agent, which the user has not chosen

Update 2027-01-02: decided the hook runs before the agent only; the after-agent guardrail and its retries are removed.

## Scenario tests for the first gate and the clarifier (built; gaps open)
Decisions 2027-01-02: tests and a report only, no app code fixed; test cases written before any Python; cases live in JSON; a gap is a strict xfail; each distinct gap is a G entry.
- [x] tests/scenarios/cases.json (118 cases), then tests/test_scenarios.py and tests/test_scenarios_live.py
- [x] No-model run: 36 cases pass, 72 gaps. Live run, once: 3 pass, 7 gaps
- [x] Report: docs/superpowers/specs/2027-01-02-scenario-tests.md. Feature_List P30, G14 to G24
- [ ] The user picks which gaps to fix; critical ones are G14, G15, G16, G17 and G23
