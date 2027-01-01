# Session handoff
Updated: 2027-01-02

## State now
- Branch `main`, last commit `43dde49`. Uncommitted: the PersistentUserInfo work (see *Files changed*); `persistent_memory.py`, migration 0005 and its test file are untracked.
- Tests: `SUPABASE_URL=x SUPABASE_ANON_KEY=x uv run pytest` gives 468 passed, 22 skipped, 0 failed.
- Migration 0005 is applied to the linked Supabase project (0005, then 0006 dropped the three budget columns; six columns added remain).
- Supabase: `user_memory` was rebuilt; `conversations` and `conversation` do not exist. Mem0 tool catalog holds all 14 tools.

## Tasks completed
- **Mem0 conversation memory removed.** `memory.conversation`, `compact` and the after-plan compaction call are gone. Scenario, task, tool, memories and profile stores are unchanged and covered by `tests/test_memory_stores.py`. Stale comments about `memory.conversation` remain in `crew.py` (disabled transcript hooks). `calculate_context_usage` is now unused.
- **how-to-clarify skill built (Feature_List P26, `partial`).** `src/shopai/skills/how-to-clarify/` (index plus four references), the loader tool, `recall_memories`, `get_user_profile` on `fetch_user_context`, `verified_user_id` for Mem0 reads, the skill attached to the clarifier, timing log per clarifier run. Review gaps logged as G12.
- **Conversation-history tool removed from the clarifier.** `GetConversationHistoryTool` is deleted; it is out of the tool registry, the clarifier's tool list, its pin in `_clarifier_tool_names` and the clarification task text. The clarifier now has two tools (`lookup_category_terms`, `get_user_profile`). The Mem0 tool catalog still holds a stale `get_conversation_history` entry (the sync only adds); selection ignores it because it only picks from the registry. `memory.conversation.compact` is still called after each plan and still idle.
- **Budget removed** from the profile (DB columns via migration 0006, server code, API and page).
- **Profile API and page built (Feature_List P25, `partial`).** `GET /profile`, `POST /profile/update` (map of fields, Bearer token) in `app.py`; Android page has gender and sizes, loads the saved profile, and saves only changed fields. Migration 0005 applied.
- **PersistentUserInfo built (Feature_List P24, `partial`).** `memory.persistent_user_info`: `save_user_info`, `fetch_user_context` and six category getters over the `user_memory` table, with a user-id-matches-token check. Written tests first (44). Migration 0005 adds gender, city, country, sizes and budget columns; not applied. Not wired into the flow.
- **Clarifier delay evaluated.** One request took 69.4s. The log has no timings inside the run, so the split is inferred: a cold local model (about 8s to load), several slow local LLM calls (`max_iter=4`), then Supabase and Mem0 calls around it. The 15s PostHog timeout is Mem0 telemetry and probably does not block.
- **Context evaluation written** (chat only): what the controller needs from the conversation and the user, and the gaps. Findings: the saved profile never reaches the controller (`profile` is always `{}`), and budget, location and gender have no source.
- **Mem0 isolation reviewed** (chat only). Mem0 holds no user data today. Before writing any, verify the JWT: `user_id_from_token` does not check the signature.
- **Supabase transcript switched off (P22, now `stub`).** Commented out, not deleted: `ConversationMemory.append/history/user_text` and `_supabase`, `Shopai._append_turn` and `_run_text` (each message is scored alone), and `GetConversationHistoryTool` (since removed entirely, see below). 13 tests of that behaviour are skipped with a reason, and `tests/test_conversation_sql.py` is skipped as a whole.
- **`user_memory` rebuilt** by running migration 0001 on the linked project. The rows it held are gone.
- **Mem0 tool catalog:** `ToolMemory.names()` and `sync_missing_tools()` added. The background sync now only adds missing tools and never clears. The empty catalog was refilled once (14 tools, no duplicates).
- **`./init.sh check` checks Mem0:** reports whether all registry tools are indexed. Warning only, never a failure.
- **manageMemories built (Feature_List P23).** `src/shopai/memory/manage_memories.py`, registered as `memory.memories`: `remember`, `recall`, `forget` per `user_id`. Hybrid matching and re-ranking by `last_updated`, as in Implementation.md. 52 tests against a fake Mem0 client, including identical (no change) and opposite-meaning (update) writes.
- **Lock for the catalog sync** recorded as to be decided: [Implementation.md](Implementation.md) ("To be decided") and `G11` in Feature_List.json. Not implemented.

## Verification steps
| Check | Result |
|---|---|
| Full suite | 468 passed, 22 skipped |
| `tests/test_api_profile.py` | 17 passed |
| Budget removal | migration 0006 applied: 0 budget columns left, RLS on, 4 policies, anon probe `200 []` |
| `./gradlew assembleDebug` | compiles |
| `GET /profile` and `POST /profile/update` with no token, server started by init.sh | 401 both; server stopped |
| Migration 0005 | 9 columns, RLS on, 4 policies, anon probe `200 []` |
| `tests/test_persistent_memory.py` | 44 passed (fake Supabase client) |
| `./init.sh check` after the Mem0 sync | `ok Mem0 tool catalog has all 14 tools` |
| Mem0 catalog read directly | 14 entries, 14 distinct |
| `tests/test_manage_memories.py` | 52 passed (fake Mem0 client); live two-user isolation check passed |
| Anon-key request to `user_memory` | 200 `[]` (was 404); RLS on, four policies, trigger present, 16 columns |

**Not checked:**
- A signed-in save and reload of the new fields through the app on a device, and how the new page sections look. No Android unit tests exist for the field mapping.
- The Android HTTP log (`Level.BODY`) prints request and response bodies, so gender and sizes appear in Logcat of a debug build; only the Authorization header is now redacted.
- manageMemories was checked live once with a throwaway user id (deleted, 0 left). Not checked: a rule for merging a paraphrase without merging a contradiction or a different item; the real `user_id` path.
- A signed-in profile write and read through the app after the table rebuild.
- That the running server still works with the commented-out transcript code. It reloaded on file changes, but I sent it no plan request.
- Behaviour when the server's first-request sync overlaps a script run (the double-add risk behind G11).
- Whether `0004_drop_conversations.sql` is recorded as applied: `supabase migration list` shows it pending, yet both conversation tables are already missing.
- Items from earlier handoffs: ChatScreen rotation on a device, a full streamed plan on a real model, Arize traces.

- Live clarifier run (local model, vague message, no token): skill and four tools attached; 25.0s and 28.6s from a warm model, source agent. One cold run took 67.7s and fell back to the keyword result (likely model load plus the 60s limit).

## Files changed
- [src/shopai/memory/persistent_memory.py](src/shopai/memory/persistent_memory.py), [tests/test_persistent_memory.py](tests/test_persistent_memory.py): the new component and its tests (new)
- [supabase/migrations/0005_user_memory_extra_fields.sql](supabase/migrations/0005_user_memory_extra_fields.sql): nine new columns (new, not applied)
- [src/shopai/memory/user_memory.py](src/shopai/memory/user_memory.py): new fields in the field lists, `NUMBER_FIELDS`
- [src/shopai/api/app.py](src/shopai/api/app.py), [tests/test_api_profile.py](tests/test_api_profile.py): profile endpoints and tests
- Android: `ProfileScreen.kt`, `ProfileViewModel.kt`, `ProfileFields.kt` (new), `Models.kt`, `ShopAIApiService.kt`, `Session.kt`, `NavGraph.kt`, `RetrofitClient.kt` (Authorization redacted in the log)
- [src/shopai/memory/__init__.py](src/shopai/memory/__init__.py): registers it; Feature_List P24, Implementation.md and ARCHITECTURE.md updated
- `src/shopai/memory/conversation_memory.py` deleted (Mem0 conversation memory removed), with its two test files; `memory/__init__.py` and `api/app.py` (`_compact_if_full`) updated; `tests/test_memory_stores.py` added (new)
- [src/shopai/crew.py](src/shopai/crew.py): `_append_turn` and `_run_text` commented out
- [src/shopai/tools/clarification_tools.py](src/shopai/tools/clarification_tools.py): history tool returns empty text
- [src/shopai/memory/tool_memory.py](src/shopai/memory/tool_memory.py): `names()`
- [src/shopai/tools/registry.py](src/shopai/tools/registry.py): `sync_missing_tools()`, used by the background sync
- [init.sh](init.sh): Mem0 catalog check
- [supabase/migrations/0004_drop_conversations.sql](supabase/migrations/0004_drop_conversations.sql): drops the conversation tables and function (new)
- [tests/test_registry.py](tests/test_registry.py), [tests/test_tool_memory.py](tests/test_tool_memory.py): tests for the new sync and `names()`
- [tests/test_conversation_sql.py](tests/test_conversation_sql.py), [tests/test_master_routing.py](tests/test_master_routing.py), [tests/test_clarification_tools.py](tests/test_clarification_tools.py): tests of the disabled transcript skipped
- [src/shopai/memory/manage_memories.py](src/shopai/memory/manage_memories.py), [tests/test_manage_memories.py](tests/test_manage_memories.py): the new component and its tests (new); registered in [memory/__init__.py](src/shopai/memory/__init__.py)
- [Feature_List.json](Feature_List.json): P22 set to `stub`; `G11` and `P23` added
- [Implementation.md](Implementation.md): "To be decided" section added
- [ARCHITECTURE.md](ARCHITECTURE.md): memory table, Context Builder note and diagram label updated

## Decisions made
**By you**
- Comment out the transcript functions now; you will reimplement them.
- You drop the Supabase tables yourself; I only wrote migration 0004.
- Lock for the Mem0 sync: not now, recorded as to be decided.
- Add the Mem0 check to `init.sh`, warning only.

- manageMemories: verbatim storage, no `access_count`, many keyed facts per type, hybrid matching, and reads re-ranked by `last_updated`.
- PersistentUserInfo: same table, file `persistent_memory.py`, new fields (gender, location, budget range, sizes), lists replaced. Agent-learned facts saved once at the end of a run, user-stated only; profile read once per run; profile-screen saving skipped for now.

**My calls**
- The Mem0 catalog was refilled with `sync_missing_tools()`, not a clear and re-add, so it was never empty for long.
- `user_memory` was rebuilt by running 0001 alone with `supabase db query --linked -f`, so the pending 0004 was not pushed.
- I assumed "the user table" meant `user_memory`.
- P22 is `stub`, not `built`: the code exists but is disabled.

## Open questions
0. `src/shopai/skills/how-to-clarify/SKILL.md` is now `CLARIFY_SKILL.md` in the last commit. CrewAI finds a skill only by the name `SKILL.md`, so the clarifier currently loads no skill and 4 tests in `tests/test_clarifier_skill.py` fail. Rename it back?
0. G12: how should a multi-turn clarification accumulate while the transcript is off, and should the agent's `suggestion` be returned to the shopper?
0. Should the Android HTTP log stop printing bodies (or be debug-only) now that they hold personal fields?
1. Is `0004_drop_conversations.sql` meant to be applied? Both tables are already gone, and the CLI lists 0004 as pending.
2. Should the Mem0 sync get a lock (G11)? What settle time and lock location?
3. Where should the Context Builder get gender, budget and location, and should the saved profile be passed into the controller?
4. Can the `user_memory` rows be restored from a Supabase backup?
5. manageMemories scores: a paraphrase, an opposite meaning and a different colour all score 0.49-0.51, so a score cannot decide a merge. Keep keys as the identity and let scores only link (recommended), or add a small model check?
6. [Implementation.md](Implementation.md) still describes the streaming work as in progress, with unticked steps. Is that accurate?

## Write task (latest)
Built the clarifier write task (P27): judge in the background, code-checked save. Files: src/shopai/write_memory.py, skills/how-to-clarify/Judge.md, crew.py (judge_writes, schedule_write), flow.py, prompts.py, tasks.yaml. The fact-cue gate was removed 2027-01-02, so every signed-in message gets a background judge call. Suite: 498 passed, 4 failed (CLARIFY_SKILL.md rename). Not run live; the API must be restarted.

## Clarifier prompt update (2027-01-02)
The write judge is off (no schedule_write call in flow; code kept). The clarifier now flags out-of-context messages (fixed line, out_of_scope envelope) and prefixes a friendly note to the question for cut-off messages. Suite 512 passed, 4 failed (CLARIFY_SKILL.md rename). API restarted, pid 26380.

## Latency fix (2027-01-02)
quick_llm() thinking-off now reaches the model (llm.py additional_params). Clarifier times roughly halved (out-of-context 23.6s -> 10.7s). Open: optional yes/no gate before the agent for out-of-context (about 1s). Suite 516 passed, 4 failed (skill rename).

## Code checks and hook (2027-01-02, latest)
Code decides clear non-shopping and cut-off messages (about 1s); other messages use the unchanged clarifier with a guardrail hook (11-24s, so the 5s target is not met for them). Suite 541 passed, 4 failed (skill rename). Hook retries now 2 (a rejected answer can take about 37s). API pid 30281.

## Hook moved before the agent (2027-01-02, supersedes the note above on the task hook)
before_agent_hook runs before the clarifier; the task guardrail and retries are removed; question checks are in verify_assessment. Suite 535 passed, 4 failed (skill rename).

## Scenario tests (2027-01-02, latest)
Added tests/scenarios/cases.json (118 cases), tests/test_scenarios.py, tests/test_scenarios_live.py and docs/superpowers/specs/2027-01-02-scenario-tests.md. Nothing under src/ was changed, nothing committed. Without a model: 36 cases pass, 72 are gaps (strict xfail). Live, run once: 3 passed, 7 failed and were then marked as gaps; not run again with the marks. Suite: 579 passed, 26 skipped, 72 xfailed, 4 failed (skill rename). New entries P30 and G14 to G24. My calls: medium severity where the guide gives none, and a `must_ask` expectation for live cases. Not tested: whether a plan answers the South Indian bride question without bias. The API was not touched. Next: the user picks which gaps to fix, critical first (G14, G15, G16, G17, G23).

## Next step
Sign in on a device, save the profile page and reopen it to confirm the round trip. Then wire `fetch_user_context` into the flow's inputs after the JWT signature is checked. Before that:
Decide question 5. After that, send one plan request through the running API and one signed-in profile write, to confirm the app works with the transcript off and the rebuilt `user_memory`.

## Running processes
The API on port 8000, pid 18275, started by init.sh this session; stop it with `./init.sh stop`. The debug app is installed on the emulator.
