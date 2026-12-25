# ShopAI

ShopAI is an AI outfit planning and shopping assistant. It helps a user decide what to wear, find matching products in online marketplaces, and visualize the outfit before buying. It is an Android app backed by a FastAPI server that runs a CrewAI multi-agent crew.

## Docs

- [PRODUCT.md](PRODUCT.md): problem, personas, use cases and workflows
- [ARCHITECTURE.md](ARCHITECTURE.md): system design
- [README.md](README.md): full product write-up
- [Feature_List.json](Feature_List.json): every feature with its status, evidence and timestamp
- [Implementation.md](Implementation.md): the work in progress
- [SESSION_HANDOFF.md](SESSION_HANDOFF.md): where the last session left off
- CrewAI conventions for this repo:

@AGENTS.md

## Working rules

Follow these in every session. Start with section 1, "First steps in every session".

@Implementation_Rules.md

PRODUCT.md and ARCHITECTURE.md describe the **target design**. Check the code before assuming a component exists.

## Repository layout

```
.
├── src/shopai/
│   ├── api/
│   │   ├── app.py              # FastAPI server
│   │   └── request_logging.py  # Request logging middleware
│   ├── config/                 # agents.yaml, tasks.yaml
│   ├── memory/                 # User, conversation, task and tool memory
│   ├── tools/                  # Agent tools and the tool registry
│   ├── mobile/                 # Android app (Kotlin, Jetpack Compose)
│   ├── crew.py                 # Agents and crews
│   ├── flow.py                 # The request pipeline: clarity routing, then the master
│   ├── clarity.py              # Keyword scoring of how clear a request is
│   ├── clarification.py        # Verifies the clarification agent's answer
│   ├── vocabulary.py           # Word lists for validation and scoring
│   ├── prompts.py              # System and prompt templates
│   ├── llm.py                  # Shared LLM configuration
│   ├── runs.py                 # Background run state
│   ├── progress.py             # Progress messages shown to the user
│   ├── telemetry.py            # Arize tracing
│   └── main.py                 # Command line entry points
├── tests/                      # pytest suite
├── init.sh                     # Checks prerequisites, starts and stops the API
├── supabase/migrations/        # Database schema and row level security
├── docs/
│   ├── images/                 # Architecture diagram
│   └── superpowers/            # Design specs and implementation plans
├── knowledge/                  # CrewAI knowledge files
└── pyproject.toml
```

## Commands

Run from the repository root.

```bash
uv sync                # Install dependencies
./init.sh start        # Check prerequisites and start the API on port 8000 (also: check, status, stop)
uv run pytest          # Run tests
```

`tests/test_conversation_sql.py` needs `SUPABASE_URL` and `SUPABASE_ANON_KEY` to be set. Dummy values are enough.

Android app:

```bash
cd src/shopai/mobile
./gradlew assembleDebug
```

## Configuration

Keep secrets out of git. The server reads these environment variables:

| Variable | Purpose |
|---|---|
| `LLM_BASE_URL`, `LLM_API_KEY`, `MODEL` | OpenAI-compatible LLM gateway. Defaults to a local Ollama |
| `SUPABASE_URL`, `SUPABASE_ANON_KEY` | User and conversation storage |
| `MEM0_API_KEY` | Conversation and tool memory |
| `HF_TOKEN` (or `HUGGINGFACE_API_KEY`), `IMAGE_MODEL` | Outfit image generation |
| `ARIZE_API_KEY`, `ARIZE_SPACE_ID` | Tracing (optional) |

The Android app reads `SUPABASE_URL`, `SUPABASE_ANON_KEY` and `API_BASE_URL` from `src/shopai/mobile/local.properties`. `API_BASE_URL` defaults to `http://10.0.2.2:8000/`, the emulator's route to your machine.

## Database

Apply the files in `supabase/migrations/` in order through the Supabase SQL editor. The server holds no privileged key: each call carries the user's access token, and row level security limits it to that user's rows.
