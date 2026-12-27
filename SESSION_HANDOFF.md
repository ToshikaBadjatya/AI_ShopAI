# Session handoff
Updated: 2026-12-28

## State now
- Branch `main`, uncommitted. Nothing from the controller or streaming work has been committed.
- Uncommitted: the controller work, the SSE streaming work (server and Android) and this session's one-file Android edit (full list under *Files changed*).
- Tests: `SUPABASE_URL=x SUPABASE_ANON_KEY=x uv run pytest` gives 307 passed, 1 skipped (the Context Builder tests, which wait for that tool).
- The Android Kotlin compiles after a clean build (`./gradlew clean`, then `compileDebugKotlin`, both offline). A stray `x` at the end of [PlanStreamClient.kt](src/shopai/mobile/app/src/main/java/com/shopai/android/data/api/PlanStreamClient.kt) had broken it; it was already removed when I looked.

## Tasks completed
**Earlier (controller)**
- The Recommendation Controller: the Flow's clear path calls `Shopai.run_controller`; the controller designs the run with `task_register`, Python validates each step, `run_scenario` runs, judges and retries steps, with a default sequence as fallback.
- Scenario ledger (`memory.scenario`), ARCHITECTURE.md updates, Feature_List.json P05, P06, P12, G09, G10.

**Streaming (found uncommitted at the start of this session)**
- Server: a run keeps an event log (`runs.py`, 500 events). A POST with `Accept: text/event-stream` answers as Server-Sent Events; `GET /outfit/plan/{run_id}/events` resumes from `Last-Event-ID`. A heartbeat goes out every 15 seconds.
- Events: `status`, `step`, `question`, `plan`, `error`, `done`, plus `: keep-alive` comments. `done` carries `succeeded`, `failed` or `cancelled`.
- Android: `PlanStreamClient`, `ChatViewModel.streamPlan` with resume, a plan checklist in the chat.

**This session**
- Reviewed what happens when the chat is closed:
  - App hidden: `closeStream()` drops the connection, the run continues, `resumeStream()` replays from the last event id.
  - Network drop: the server ends only the generator; the app resumes from the last event id, and fails the plan after 3 drops in a row.
  - Stop button: `POST /stop`, the run ends at its next step, `done` is `cancelled`.
  - Leaving the chat screen: `clearCurrentTask()` calls `DELETE /task/{id}`, which stops the run and clears its ledger.
- Removed the app's repeated GET polling of `/status`: `planByPolling`, `pollUntilDone`, their constants and the unused Retrofit `planRegularOutfit`, `planOccasionalOutfit` and `planStatus`. The run stays on the server; the 15 second heartbeat is the liveness signal, and `PlanStreamClient` now has a 45 second read timeout, so a connection silent for three heartbeats counts as dropped and is resumed. The server's `/status` endpoint is untouched.
- Clarification agent: thinking switched off. [llm.py](src/shopai/llm.py) `llm_for` takes `thinking` (False sends `reasoning_effort="none"`) and `quick_llm()` returns the default model that way; [crew.py](src/shopai/crew.py) `clarification_agent` uses it. Other agents are unchanged. Tests: [tests/test_llm_thinking.py](tests/test_llm_thinking.py), and `test_clarification_agent_shares_the_default_model` became `..._uses_the_default_model_with_thinking_off`.
- Fixed in [ChatScreen.kt](src/shopai/mobile/app/src/main/java/com/shopai/android/screens/ChatScreen.kt): `onDispose` called `onLeave()` (so `clearCurrentTask`) on every disposal, including a rotation or other configuration change. That killed a run the user had not left. It now skips `onLeave()` when `activity.isChangingConfigurations` is true, using a small `findActivity()` helper.

## Verification steps
| Check | Result |
|---|---|
| Full suite | 304 passed, 1 skipped |
| `uv run pytest tests/test_api_stream.py tests/test_run_events.py` | 30 passed |
| Feature_List.json | P19 (server stream, `verified`) and P20 (Android stream, `built`) added; valid JSON, 44 entries |
| `./gradlew compileDebugKotlin --offline` after removing the polling | BUILD SUCCESSFUL |
| `./init.sh stop` then `start` | Restarted so the server runs the streaming code; smoke test passed |
| Live stream, `Accept: text/event-stream` with an out-of-scope prompt | `error` (id 1) then `done` failed (id 2); `/events` for an unknown run gives 404 |
| `./gradlew clean` then `compileDebugKotlin --offline` | BUILD SUCCESSFUL, so the ChatScreen change compiles |

**Not checked:**
- That the gateway or Ollama Qwen3 honours `reasoning_effort="none"`: time one clarification call on the live server. If it still thinks, send the provider's own switch (Ollama `think: false`).
- The ChatScreen change on a device or emulator (rotate during a plan, then leave with back). It compiles only; `assembleDebug` was not run.
- A full streamed plan on the live server (only the guardrail rejection path was run), and the controller on a real model (design and judge tasks).
- A stop during a controller run on the server.
- The 45 second read timeout against a real dead connection (airplane mode mid-plan) on a device.
- Arize traces, Supabase with a signed-in user.

## Files changed
**New (uncommitted)**
- [src/shopai/mobile/app/src/main/java/com/shopai/android/data/api/PlanStreamClient.kt](src/shopai/mobile/app/src/main/java/com/shopai/android/data/api/PlanStreamClient.kt): the SSE client
- [tests/test_api_stream.py](tests/test_api_stream.py), [tests/test_run_events.py](tests/test_run_events.py): the stream and event-log tests
- Controller files from the earlier session: scenario.py, memory/scenario_memory.py, tools/task_register_tool.py, controller.py and their tests

**Modified**
- [src/shopai/api/app.py](src/shopai/api/app.py), [src/shopai/runs.py](src/shopai/runs.py): the event log and SSE endpoints
- [src/shopai/mobile/app/src/main/java/com/shopai/android/viewmodel/ChatViewModel.kt](src/shopai/mobile/app/src/main/java/com/shopai/android/viewmodel/ChatViewModel.kt) (polling removed), [ShopAIApiService.kt](src/shopai/mobile/app/src/main/java/com/shopai/android/data/api/ShopAIApiService.kt) (plan POST and status methods removed), [PlanStreamClient.kt](src/shopai/mobile/app/src/main/java/com/shopai/android/data/api/PlanStreamClient.kt) (45 second read timeout), [NavGraph.kt](src/shopai/mobile/app/src/main/java/com/shopai/android/navigation/NavGraph.kt), [ChatItem.kt](src/shopai/mobile/app/src/main/java/com/shopai/android/data/model/ChatItem.kt), [Models.kt](src/shopai/mobile/app/src/main/java/com/shopai/android/data/model/Models.kt), [PlanningItem.kt](src/shopai/mobile/app/src/main/java/com/shopai/android/reusables/chat/PlanningItem.kt): streaming, plan checklist, close and resume
- [src/shopai/mobile/app/src/main/java/com/shopai/android/screens/ChatScreen.kt](src/shopai/mobile/app/src/main/java/com/shopai/android/screens/ChatScreen.kt): `onDispose` no longer calls `onLeave()` on a configuration change (this session)
- [src/shopai/llm.py](src/shopai/llm.py), [src/shopai/crew.py](src/shopai/crew.py), [tests/test_clarification_agent.py](tests/test_clarification_agent.py), new [tests/test_llm_thinking.py](tests/test_llm_thinking.py): clarifier thinking off
- Also modified, from the controller work: crew.py, flow.py, controller.py, memory/scenario_memory.py, ARCHITECTURE.md, Implementation.md, build.gradle.kts, test_controller.py, test_task_register.py

## Decisions made
**By you**
- The controller design decisions from the last handoff stand (Recommendation agent as controller, fixed agents in free order, Context Builder left for later).
- Fix the `onDispose` to `clearCurrentTask` path (this session).
- Switch off thinking for the clarification agent (read "classifier agent" as that one).

**My calls**
- I read "scenario 1" as a rotation or configuration change being treated as leaving the chat, and guarded only that case. Leaving by back still stops the run and clears the ledger, as designed.
- The stray `x` in PlanStreamClient.kt was gone by the time you asked me to remove it, so I changed nothing there.
- No Android test was added: the app has no test directory. The check is manual (see Next step).

## Open questions
1. Should leaving the chat really stop the run? It saves tokens but loses a plan the user might return to. The stream design allows letting it finish and resuming later.
2. The `error` event for a rejected request carries `state: "succeeded"` in its payload while `done` says `failed`. Should the payload say `failed`?
3. Should G09 (status endpoint shows no controller ledger) be fixed before the Android app reads it? (From the last handoff.)

## Next step
Check on an emulator: start a plan, rotate the device (the run must continue), then press back (the run must stop).

## Running processes
The API on port 8000 (pid 14745), started this session with `./init.sh start`. Stop it with `./init.sh stop`. Port 8001 may still be held by an older ShopAI copy.
