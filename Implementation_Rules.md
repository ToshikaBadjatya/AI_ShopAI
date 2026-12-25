# Implementation rules

How every working session on ShopAI starts, what it may change, how it runs services and how it hands off. CLAUDE.md loads this file, so it applies to every session.

| File | Holds |
|---|---|
| [SESSION_HANDOFF.md](SESSION_HANDOFF.md) | Where the last session left off |
| [Implementation.md](Implementation.md) | The one piece of work in progress |
| [Feature_List.json](Feature_List.json) | Every feature with its description, evidence, status and timestamp |
| [init.sh](init.sh) | Checking prerequisites and starting or stopping services |

## 1. First steps in every session

Before writing any code, in this order:

1. Read [SESSION_HANDOFF.md](SESSION_HANDOFF.md), then [Implementation.md](Implementation.md), then [Feature_List.json](Feature_List.json).
2. Run `git status` and `git branch --show-current`. Compare them with the handoff.
3. Run `./init.sh check`.
4. Run the tests: `SUPABASE_URL=x SUPABASE_ANON_KEY=x uv run pytest`.
5. If anything differs from the handoff (branch, uncommitted files, failing tests, a server already running), tell the user before starting new work.

If the user asks for something different from Implementation.md, confirm whether it replaces the current work or waits behind it.

## 2. Brainstorm and ask questions

- A new feature, or a request that leaves something important open, goes through the brainstorming skill (`superpowers:brainstorming`) before any code: understand what the user wants and why, lay out the approaches, and get a design approved.
- Ask a question only when the answer changes what gets built and neither the request nor the code answers it. Ask one at a time, in plain words.
- Otherwise make the call, say it in one line, and let the user correct it.
- Record every decision the user makes in Implementation.md under **Decisions**.
- Design specs go in `docs/superpowers/specs/`, implementation plans in `docs/superpowers/plans/`.

## 3. Boundaries for code generation

**Scope**
- Work on one feature at a time: the one in Implementation.md.
- Change only what that feature needs. If you notice an unrelated problem, add it to [Feature_List.json](Feature_List.json) as a new `G` entry and don't fix it now.
- PRODUCT.md and ARCHITECTURE.md describe the target design. Check the code before assuming a component exists.

**How code is written**
- Tests first: write the failing test, watch it fail, then write the code (`superpowers:test-driven-development`).
- Follow the CrewAI conventions in [AGENTS.md](AGENTS.md): YAML for agents and tasks, `crewai.LLM`, `# type: ignore[index]` on config access.
- Add dependencies with `uv add <package>`. Never invent a version pin.
- Follow the style of the surrounding code. No commented-out code.

**Git**
- Never commit to `main`. Work on a branch named `feat/...`, `fix/...` or `chore/...`.
- Commit only when the user asks.

**Secrets**
- Never read out, print, paste, log or commit values from `.env` or `src/shopai/mobile/local.properties`. Report a key only as *set* or *empty*.
- The user enters keys into `.env` themselves. Never ask them to paste a key into the chat.
- The server holds no Supabase secret key. Never add one to the app or the server.

**Ask first**
- Ask before anything that can't be undone or that affects something you didn't create: deleting files or data, `git push --force`, rewriting history, dropping database tables, or stopping a process you didn't start.

## 4. Starting services

- Start, stop and check the API only through [init.sh](init.sh):

  | Command | Does |
  |---|---|
  | `./init.sh check` | Checks uv, Ollama and the model, which `.env` keys are set, and whether the port is free |
  | `./init.sh start` | Runs the checks and `uv sync`, starts the API in the background, then runs a smoke test |
  | `./init.sh status` | Says whether the API it started is running and answering |
  | `./init.sh stop` | Stops the API it started, and nothing else |

- If the port is taken, init.sh names the process and refuses to start. Never kill that process; tell the user what holds the port.
- Stop only processes you or init.sh started.
- After `.env` changes, run `./init.sh stop` and then `./init.sh start`; the server reads `.env` only at start-up.
- The log is `.run/api.log`. Read it for errors, but never paste lines that contain keys or tokens.
- Before ending a session, stop what you started unless the user wants it left running, and record it in the handoff.
- A full plan on the local model takes minutes. Give it time before calling it stuck.

## 5. Implementation.md

It holds **only the work in progress**, with these sections:

- **Goal**: what this delivers and why, in two or three lines.
- **Branch**: the branch name.
- **Decisions**: the user's choices, each with the date.
- **Steps**: a checklist, ticked as each step is finished and verified.
- **Verification**: how to prove it works.
- **Links**: the spec and plan in `docs/superpowers/`, if any.

Update it when work starts, after each finished step, and at the end of the session. When the work is merged, make sure Feature_List.json is current, then replace this file's content with the next piece of work, or with "Nothing in progress".

## 6. Feature_List.json

A JSON array. Every entry has exactly these fields:

| Field | Holds |
|---|---|
| `id` | Never changes. `F` use case, `P` component, `G` known gap |
| `feature` | A short name |
| `description` | What it is, and what is missing |
| `evidence` | The proof of completion: the test file and name, or a dated manual check. `""` when there is none |
| `status` | `not built`, `stub`, `partial`, `built` or `verified` |
| `updated_at` | UTC time of the last change, from `date -u +%Y-%m-%dT%H:%M:%SZ` |

**When to change it**
1. **When a feature is planned** (its design is approved, or it is named in Implementation.md): add an entry with status `not built`, or `partial` when extending something that exists, and the current time.
2. **When its relevant test passes**, or you check it in the running app: update that entry's `status`, `evidence` and `updated_at`. Change only that entry.

**Rules**
- `verified` needs non-empty evidence that names the test (file, and the test name where useful) and the date it passed.
- Never set a status from memory. Run the test or check the running app first.
- Never delete an entry. If a feature is dropped, say so in its `description`.
- A new problem you notice becomes a new `G` entry, with status `not built` while it is open.
- Keep the file valid JSON, indented by 2 spaces, ending with a newline.

## 7. SESSION_HANDOFF.md

Rewrite it, don't append, at the end of every session and whenever the context is close to full. Git history keeps the old versions. Use this template:

```markdown
# Session handoff
Updated: YYYY-MM-DD

## State now
Branch, uncommitted files, whether the tests pass.

## Tasks completed
What was finished this session.

## Verification steps
Each check as the command or action and its result. Say what was not checked.

## Files changed
Each file with a link, and what changed in it.

## Decisions made
The user's choices, and any call you made yourself, with the reason.

## Open questions
Questions for the user, most important first.

## Next step
The single next thing to do.

## Running processes
What is still running, who started it and how to stop it.
```

Never put keys, tokens or personal data in it.

## 8. Definition of done

A piece of work is done when:

- [ ] The tests for the new behavior were written first and pass.
- [ ] The full test suite passes.
- [ ] The behavior has been checked in the running app through `./init.sh start` where it can be, or the handoff says why not.
- [ ] Feature_List.json (status, evidence and timestamp) and Implementation.md are updated.
- [ ] SESSION_HANDOFF.md is rewritten.
- [ ] Nothing secret is in the diff.
