# ShopAI: System Architecture

This is the high-level target design. See [PRODUCT.md](PRODUCT.md) for what it serves. The original diagram is [docs/images/system-architecture.webp](docs/images/system-architecture.webp).

## Overview

```mermaid
flowchart LR
    App[Android app] <--> API[FastAPI server]
    API --> Val[Validator]
    Val -->|unclear| Clar[Clarification Agent]
    Val -->|clear| Master[Recommendation Master]
    Clar --> Master

    Master --> Ward[Wardrobe Manager]
    Master --> Rec[Recommendation Agent]
    Master --> Vis[Visualization Agent]
    Master --> Market[Marketplace Agent]
    Rec --> Review[Review Agent]

    Ward --> WardTools[Wardrobe tools] --> WardMem[(Wardrobe memory)]
    Rec --> Social[Social media tool]
    Rec --> Fashion[Fashion tool]
    Review --> Fashion
    Fashion --> Rules[(Fashion rules RAG)]

    Master --> Context[Context builder]
    Master --> Register[Task register]
    Context --> ConvMem[(Conversation memory)]
    Context --> UserMem[(User memory)]
    Register --> TaskMem[(Task memory)]
```

## Components

| Component | Job | Model |
|---|---|---|
| Android app | Chat, profile and mood screens; sign-in | n/a |
| FastAPI server | Validates requests, starts runs, reports progress | n/a |
| Validator | Rejects out-of-scope requests and scores the rest High, Medium or Low. Runs before any agent | Keyword and semantic search; Gemma 4 31B for intent |
| Clarification Agent | Asks the single most useful next question for unclear requests | Gemini 2.5 Flash |
| Recommendation Master | Plans, delegates, keeps the task ledger, decides when to ask a question or request permission | Gemini 2.5 Flash |
| Wardrobe Manager | Maintains the wardrobe and finds gaps | Gemini 2.5 Flash |
| Recommendation Agent | Builds outfit recommendations from context and trends | Gemini 2.5 Flash |
| Review Agent | Checks fit, occasion and budget | GPT-OSS 120B (Groq) |
| Visualization Agent | Generates an image of the outfit | Nano Banana |
| Marketplace Agent | Researches price and stock, compares products (V2) | To be decided |

A User Shopping Agent is also planned; its role is not yet defined.

### Master agent decisions

1. Is there enough context? If not, ask.
2. Does the user know their own style? If not, run the style-building workflow.
3. For daily outfits, is the wardrobe filled? If so, style from it. If not, build it first.

## Request flow

A plan can take minutes, so it runs in the background and the app polls for it.

```mermaid
sequenceDiagram
    participant App
    participant API
    participant Crew as Agent crew
    App->>API: POST /outfit/plan/regular or /occasional
    API->>API: Validate
    alt rejected
        API-->>App: error message
    else accepted
        API->>Crew: start background run
        API-->>App: status and runId
        loop until finished
            App->>API: GET /outfit/plan/{runId}/status
            API-->>App: progress or result
        end
    end
```

Inside the background run, [`RecommendationFlow`](src/shopai/flow.py) routes the request:

```mermaid
flowchart LR
    API[FastAPI: validate] --> Intake[intake]
    Intake --> Assess[assess_clarity]
    Assess --> Route{route}
    Route -->|unclear| Ask[ask_question]
    Route -->|clear| Master[run_master: master crew]
```

- The result is an outfit plan, a plain message (including a clarifying question) or an error.
- Sending the same `runId` continues a conversation, so a vague request gets clearer over several turns.
- `POST /outfit/plan/{runId}/stop` cancels a run.
- `DELETE /task/{runId}` discards its task ledger when the user leaves the chat.

## Memory and data

| Memory | Holds | Lifetime | Store |
|---|---|---|---|
| User | Profile, sizing, preferences, cultural context | Across sessions | Supabase (Postgres with row level security) |
| Conversation | Transcript and summary of each run | Per run | Supabase and Mem0 |
| Task | The master's ledger of steps and statuses | Per run | In process |
| Wardrobe | Items the user owns | Across sessions | To be decided |
| Tool catalog | Searchable tool descriptions | Shared | Mem0 |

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
