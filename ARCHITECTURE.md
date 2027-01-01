# ShopAI: System Architecture

This is the high-level target design. See [PRODUCT.md](PRODUCT.md) for what it serves. The original diagram is [docs/images/system-architecture.webp](docs/images/system-architecture.webp).

## Overview

Solid boxes are built. Dashed boxes are in the target design and not built yet.

```mermaid
flowchart LR
    App[Android app] <--> API[FastAPI server]
    API --> Val[Validator]
    Val -->|unclear| Clar[Clarification Agent]
    Val -->|clear| Flow[RecommendationFlow]
    Clar --> Flow
    Flow --> Ctl[Recommendation Controller]

    Ctl -->|designs steps| Register[Task Register tool]
    Register --> ScenMem[(Scenario memory)]
    Ctl -.->|builds context| Context[Context Builder]
    Context -.-> ConvMem[(Conversation transcript - disabled)]
    Context -.-> UserMem[(User memory)]

    ScenMem -->|runs steps in series or parallel| Plan[Planning Agent]
    ScenMem --> Rec[Recommendation Agent]
    ScenMem --> Review[Review Agent]
    ScenMem --> Vis[Visualization Agent]
    Plan --> Judge{Controller judges each step against its criteria}
    Rec --> Judge
    Market --> Judge
    Review --> Judge
    Vis --> Judge
    Judge -->|rejected: retry up to 2 times| ScenMem
    Judge -->|passed| Result[Final output]

    Rec --> Scraper[Product scraper tool]
    Vis --> ImgTool[Outfit visualizer tool]
    ScenMem -.->|planned specialist| Ward[Wardrobe Agent]
    ScenMem -->|when the shopper wants to buy| Market[Marketplace Agent]
    Market --> Scraper
    Rec -.-> Social[Social media tool]
    Rec -.-> Fashion[Fashion tool]
    Review -.-> Fashion
    Ward -.-> WardMem[(Wardrobe memory)]
    Fashion -.-> Rules[(Fashion rules RAG)]

    classDef planned stroke-dasharray: 5 5,color:#666
    class Context,ConvMem,UserMem,Ward,Social,Fashion,WardMem,Rules planned
```

## Components

| Component | Job | Model |
|---|---|---|
| Android app | Chat, profile and mood screens; sign-in | n/a |
| FastAPI server | Validates requests, starts runs, reports progress | n/a |
| Validator | Rejects out-of-scope requests and scores the rest High, Medium or Low. Runs before any agent | Keyword and semantic search; Gemma 4 31B for intent |
| Clarification Agent | Asks the single most useful next question for unclear requests | Gemini 2.5 Flash |
| Recommendation Controller | Designs the run as steps in the scenario ledger (agent, tasks, dependencies, series or parallel, criteria, final output) and judges each step's result. Replaces the Recommendation Master | `MODEL` from `.env` |
| Planning Agent | Suggests outfit options for the shopper and occasion | `MODEL` from `.env` |
| Wardrobe Agent | Maintains the wardrobe and finds gaps. A specialist the controller can register steps for. Not built | Gemini 2.5 Flash |
| Recommendation Agent | Finds real products for each outfit piece with the scraper tool | `MODEL` from `.env` |
| Review Agent | Checks fit, occasion and budget | GPT-OSS 120B (Groq) |
| Visualization Agent | Generates an image of the outfit | Nano Banana |
| Marketplace Agent | Researches live listings for the shortlisted products when the shopper wants to buy: compares price, rating and stock across Amazon, Flipkart, Myntra and Meesho and puts forward the best in-stock listing. A specialist the controller registers a step for after the recommendation step | `MODEL` from `.env` |

The Model column for the agents the code runs shows what the code uses today: every agent uses the one `MODEL` from `.env`. A User Shopping Agent is also planned; its role is not yet defined.

The old Recommendation Master crew (`recommendation_crew` in [crew.py](src/shopai/crew.py)) and its five task-ledger tools still exist but the Flow no longer calls them.

### Controller decisions (target design)

1. Is there enough context? If not, ask.
2. Does the user know their own style? If not, run the style-building workflow.
3. For daily outfits, is the wardrobe filled? If so, style from it. If not, build it first.

## Request flow

A plan can take minutes, so it runs in the background and the server streams what happens to the app as Server-Sent Events. The app opens the stream with the plan request itself, and can close it without stopping the run.

```mermaid
sequenceDiagram
    participant App
    participant API
    participant Run as Background run
    App->>API: POST /outfit/plan/regular or /occasional (Accept: text/event-stream)
    API->>API: Validate
    alt rejected
        API-->>App: event error, then done
    else accepted
        API->>Run: start background run
        API-->>App: event status (carries the runId)
        loop until the run ends
            Run-->>API: progress, step changes, question or plan
            API-->>App: events status, step, question, plan, error
        end
        API-->>App: event done (succeeded, failed or cancelled)
    end
    Note over App,API: The app can close the stream at any time. The run keeps going.
    App->>API: GET /outfit/plan/{runId}/events with Last-Event-ID
    API-->>App: events after that id
    App->>API: POST /outfit/plan/{runId}/stop
    API->>Run: stop at the next step
```

Each event is `id`, `event` and a JSON `data`:

| Event | When | Data |
|---|---|---|
| `status` | The progress line changes. The first one carries the `runId` | `message`, `step`, `runId` |
| `step` | The controller's design is registered, or a step starts, passes, retries, fails or is skipped | `steps`: the whole list of `{step, status}` |
| `question` | The clarifier asks something | A `PlanResponse` with kind `message` |
| `plan` | The finished outfits, or a plain message in their place | A `PlanResponse` |
| `error` | The request was refused or the run failed | A `PlanResponse` with kind `error` |
| `done` | The run ended | `state` (`succeeded`, `failed` or `cancelled`), `runId` |

- A step's `status` is `pending`, `in_progress`, `completed`, `failed` or `skipped`. The same `steps` list is on the final `PlanResponse` and on the status poll.
- The server keeps the last 500 events of a run. A comment line (`: keep-alive`) goes out every 15 seconds so a mobile network doesn't drop an idle connection.
- A client that doesn't send `Accept: text/event-stream` gets the older behaviour: the POST returns a `status` envelope and the client polls `GET /outfit/plan/{runId}/status`. The Android app does not poll: it follows the stream, treats three missed keep-alives (a 45 second read timeout) as a drop, and resumes from the last event id, giving up after 3 drops in a row.
- Leaving the chat screen calls `DELETE /task/{runId}`, which stops the run. A screen rotation does not: the chat screen skips that call while the activity is changing configuration.

Inside the background run, [`RecommendationFlow`](src/shopai/flow.py) routes the request:

```mermaid
flowchart LR
    API[FastAPI: validate] --> Intake[intake]
    Intake --> Assess[assess_clarity]
    Assess --> Route{route}
    Route -->|unclear| Ask[ask_question]
    Route -->|clear| Ctl[run_controller]
    Ctl --> Design[design: controller registers steps]
    Design --> Run[run steps, judge each, retry or skip]
    Run --> Result[final output]
```

### The controller

On a clear request the Recommendation Controller (an agent with the `task_register` tool) designs the run, and Python then runs it:

1. **Design.** The controller registers steps in the run's scenario ledger. Each step names a specialist (`planning_agent`, `recommendation_agent`, `review_recommendation_agent` or `visualize_agent`), its tasks, the steps it depends on, `series` or `parallel`, and the criteria a good answer must meet. It then names the final output. The context it works from is the clarity result, the profile and the request, passed in as task inputs.
2. **Validate.** Every registration is checked in Python ([scenario_memory.py](src/shopai/memory/scenario_memory.py)): known agents only, dependencies on earlier steps, a task per step, nothing after the visualizer. A refused step comes back with the reason. If no usable design results (nothing registered, or no `recommendation_agent` step), the default sequence plan, recommend, review, visualize runs instead.
3. **Run.** [controller.py](src/shopai/controller.py) runs the steps layer by layer: series steps one by one, parallel steps together. Each specialist's output is judged by the controller against that step's criteria. A rejected step reruns with the reason, up to 2 times, then fails; steps that depend on a failed step are skipped. A step with no criteria passes without a model call.
4. **Result.** The latest passed output that holds recommendations is returned in the same shape as before.

The controller's specialists today are the Planning, Recommendation, Marketplace, Review and Visualization agents. The controller adds a Marketplace step after the recommendation step only when the request is to buy, compare prices or check availability; a request for ideas leaves it out. The marketplace step hands back the same product JSON with prices and links checked, so its output becomes the run's result. The Wardrobe Agent is part of the design but not built, so the validator does not accept it yet. Adding it means defining the agent, its tools and tasks, and adding its name to `ALLOWED_AGENTS` in [scenario.py](src/shopai/scenario.py).

The Context Builder tool from the target design is not built yet. Today the controller's inputs are filled in `_crew_inputs`: the profile is never passed in, so gender, height, body type and style take defaults, and budget (5000 INR) and location (India) are fixed.

- The result is an outfit plan, a plain message (including a clarifying question) or an error.
- Sending the same `runId` continues a conversation. The Supabase transcript is switched off for now, so each message is scored on its own and a vague request does not get clearer over several turns until it is reimplemented.
- `POST /outfit/plan/{runId}/stop` cancels a run. Closing the stream does not.
- `DELETE /task/{runId}` discards its task ledger when the user leaves the chat.

## Memory and data

| Memory | Holds | Lifetime | Store |
|---|---|---|---|
| User | Profile, sizing, preferences, cultural context (`user_memory`). The plan flow does not load it yet; only the clarifier's `get_user_profile` tool reads it | Across sessions | Supabase (Postgres with row level security) |
| Conversation | Disabled until it is reimplemented. The Supabase `conversations` transcript code is commented out (migration 0004 drops the table; written, not applied). The Mem0 conversation memory (summary and compaction) was removed on 2027-01-01 | Per conversation | None for now |
| Memories | Typed per-user facts the assistant learns (rejected suggestions, cultural context, body persona, clarification answers, style, colors, budget and others), one sentence each with type, key, source and `last_updated`. Matched exactly by type and key and by meaning; a newer statement updates an older one, and reads put the newest first. Built as `memory.memories`, not yet used by the flow | Across sessions | Mem0 |
| Persistent user info | The saved profile read and written by category (body, clothing, colors, preferences, identity, other): type-checked partial saves, `fetch_user_context` for known facts, missing fields and prompt sentences, and one getter per category. Facts the agent learns are saved once at the end of a run, user-stated only; the profile is read once per run. Built as `memory.persistent_user_info`; the app reaches it through `GET /profile` and `POST /profile/update` (Bearer token), not yet used by the flow | Across sessions | Supabase (`user_memory`) |
| Clarifier skill | `how-to-clarify` (src/shopai/skills): a short always-on index and four references the Styling Clarifier opens on demand (when to fetch preferences, what to fetch, how to ask, when it is good enough). Its read tools: word lookup, saved profile, Mem0 recall for a Supabase-verified user, and the reference loader. The pass decision stays in code | Per run | Files in the repo |
| Task | The master's ledger of steps and statuses | Per run | In process |
| Scenario | The controller's designed steps, criteria, verdicts and final output | Per run | In process |
| Wardrobe | Items the user owns | Across sessions | To be decided |
| Tool catalog | Searchable tool descriptions. The server adds only the tools Mem0 lacks, once per process in the background, and never clears the catalog. Until Mem0 lists them, tool selection uses a keyword match. Locking the sync against double adds is to be decided (G11). `./init.sh check` reports missing tools | Shared | Mem0 |

## Technology

| Layer | Technology |
|---|---|
| Mobile | Android (Kotlin, Jetpack Compose) |
| API | FastAPI |
| Agents | CrewAI, hierarchical process |
| Persistence | Supabase, Mem0 |
| Tracing | Arize |

## Design principles

- **Focused context per agent** reduces hallucination.
- **A model matched to each job** controls cost.
- **Deterministic workflows** for validation and scoring improve reliability.
- **Modular agents** can be added or scaled independently.
- **Human in the loop** before using personal photos, saving assumptions or sharing outside the app.

## Current implementation: clarification path (2027-01-02)

What the code does today, which differs from the target design above.

```
FastAPI (harm guardrail)
   |
Hook before the agent (code, no model)
   |- not shopping ------> fixed out-of-context line
   |- score >= 5 --------> controller
   |- cut off -----------> note + templated question
   `- otherwise
        |
   Clarifier agent and task
        |
   verify_assessment (code) -> refusal or question
```

The write judge is built but not called.

