#!/usr/bin/env bash
# Check prerequisites and start, stop or check the ShopAI API.
#
#   ./init.sh check    prerequisites, .env keys (set or empty, never values), port
#   ./init.sh start    check, uv sync, start the API in the background, smoke test
#   ./init.sh stop     stop the API this script started, and nothing else
#   ./init.sh status   is the API this script started running and answering?
#
# Rules: see "Starting services" in Implementation_Rules.md.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

ENV_FILE="$ROOT/.env"
RUN_DIR="$ROOT/.run"
PID_FILE="$RUN_DIR/api.pid"
LOG_FILE="$RUN_DIR/api.log"

# Same default as run_api in src/shopai/main.py, which reads [tool.shopai].
PORT="$(sed -n '/^\[tool\.shopai\]/,/^\[/s/^port *= *\([0-9]*\).*/\1/p' pyproject.toml | head -1)"
PORT="${PORT:-8000}"
BASE_URL="http://127.0.0.1:$PORT"

REQUIRED_KEYS=(LLM_BASE_URL LLM_API_KEY MODEL SUPABASE_URL SUPABASE_ANON_KEY)
OPTIONAL_KEYS=(MEM0_API_KEY HF_TOKEN IMAGE_MODEL ARIZE_API_KEY ARIZE_SPACE_ID)

ok()   { printf '  ok    %s\n' "$*"; }
warn() { printf '  warn  %s\n' "$*"; }
fail() { printf '  FAIL  %s\n' "$*"; }

# A value from .env, read as text. The file is never sourced, so nothing in it runs.
env_value() {
  [[ -f "$ENV_FILE" ]] || return 0
  sed -n "s/^[[:space:]]*\(export[[:space:]]\{1,\}\)\{0,1\}$1=//p" "$ENV_FILE" | tail -1 \
    | sed -e 's/^["'\'']//' -e 's/["'\'']$//'
}

# The pid this script started, if that process is still alive.
our_pid() {
  [[ -f "$PID_FILE" ]] || return 1
  local pid
  pid="$(cat "$PID_FILE")"
  [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null && echo "$pid"
}

# Every process descended from a pid, deepest first.
descendants() {
  local child
  for child in $(pgrep -P "$1" 2>/dev/null || true); do
    descendants "$child"
    echo "$child"
  done
}

port_holder() {
  # lsof exits 1 when nothing is listening; that is an answer, not an error.
  { lsof -nP -iTCP:"$PORT" -sTCP:LISTEN 2>/dev/null || true; } | awk 'NR>1 {print $2" "$1}' | sort -u
}

# Mem0 holds the tool catalog the agents search. Only when the key is set, ask
# Mem0 which registry tools are indexed. Never a problem: all present is "ok",
# anything else is a warning, and an unreachable Mem0 is skipped quietly.
check_mem0_catalog() {
  local key result
  key="$(env_value MEM0_API_KEY)"
  [[ -n "$key" ]] || return 0
  result="$(MEM0_API_KEY="$key" uv run python -W ignore -c '
import signal, sys
signal.alarm(30)
from shopai.memory.tool_memory import CATALOG_SCOPE, _client, _entries
from shopai.tools.registry import TOOL_REGISTRY
have = {e.get("metadata", {}).get("name") for e in _entries(_client().get_all(filters=CATALOG_SCOPE))}
want = [t.name for t in TOOL_REGISTRY]
missing = [n for n in want if n not in have]
print("ok:%d" % len(want) if not missing else "missing:" + ", ".join(missing))
' 2>/dev/null | tail -1)" || result=""
  case "$result" in
    ok:*)      ok "Mem0 tool catalog has all ${result#ok:} tools" ;;
    missing:*) warn "Mem0 tool catalog is missing: ${result#missing:}" ;;
    *)         warn "Mem0 did not answer; tool catalog not checked" ;;
  esac
}

cmd_check() {
  local problems=0
  echo "Checking prerequisites"

  if command -v uv >/dev/null; then ok "uv $(uv --version | awk '{print $2}')"
  else fail "uv is not installed: https://docs.astral.sh/uv/"; problems=$((problems + 1)); fi

  if [[ -f "$ENV_FILE" ]]; then
    ok ".env found"
    local key
    for key in "${REQUIRED_KEYS[@]}"; do
      if [[ -n "$(env_value "$key")" ]]; then ok "$key set"
      else fail "$key empty"; problems=$((problems + 1)); fi
    done
    for key in "${OPTIONAL_KEYS[@]}"; do
      if [[ -n "$(env_value "$key")" ]]; then ok "$key set"
      else warn "$key empty (optional)"; fi
    done
    check_mem0_catalog
  else
    fail ".env missing: create it in the repo root (see CLAUDE.md, Configuration)"
    problems=$((problems + 1))
  fi

  local base model
  base="$(env_value LLM_BASE_URL)"
  model="$(env_value MODEL)"
  if [[ "$base" == *localhost:11434* || "$base" == *127.0.0.1:11434* ]]; then
    local tags
    if tags="$(curl -sf -m 5 http://localhost:11434/api/tags)"; then
      ok "Ollama is running"
      if [[ -n "$model" ]] && grep -qF "\"name\":\"${model}\"" <<<"$tags"; then ok "model $model is available"
      elif [[ -n "$model" ]]; then fail "model $model is not in Ollama: run 'ollama pull $model'"; problems=$((problems + 1)); fi
    else
      fail "Ollama is not answering on localhost:11434: start the Ollama app"
      problems=$((problems + 1))
    fi
  else
    ok "LLM gateway is remote; Ollama not needed"
  fi

  local holder pid
  holder="$(port_holder)"
  if [[ -z "$holder" ]]; then ok "port $PORT is free"
  elif pid="$(our_pid)" && grep -qwFf <(descendants "$pid"; echo "$pid") <<<"$(cut -d' ' -f1 <<<"$holder")"; then
    ok "port $PORT is held by the API this script started (pid $pid)"
  else
    fail "port $PORT is in use by: $(tr '\n' ' ' <<<"$holder")- not stopping it; stop it yourself or ask"
    problems=$((problems + 1))
  fi

  if (( problems )); then echo "$problems problem(s) found."; return 1; fi
  echo "All checks passed."
}

cmd_start() {
  if pid="$(our_pid)"; then
    echo "Already running (pid $pid) at $BASE_URL. Use './init.sh stop' first to restart."
    return 0
  fi
  cmd_check || { echo "Not starting."; return 1; }

  echo "Syncing dependencies"
  uv sync --quiet

  mkdir -p "$RUN_DIR"
  echo "Starting the API on port $PORT (log: .run/api.log)"
  PYTHONUNBUFFERED=1 nohup uv run --env-file "$ENV_FILE" run_api >"$LOG_FILE" 2>&1 &
  echo $! >"$PID_FILE"

  local i
  for i in $(seq 1 60); do
    if curl -sf -m 2 -o /dev/null "$BASE_URL/docs"; then break; fi
    if ! our_pid >/dev/null; then
      echo "The API exited during start-up. Last log lines:"; tail -20 "$LOG_FILE"; rm -f "$PID_FILE"; return 1
    fi
    sleep 1
  done
  if ! curl -sf -m 2 -o /dev/null "$BASE_URL/docs"; then
    echo "The API did not answer within 60 s. See .run/api.log."; return 1
  fi

  # Out of scope, so the guardrail answers without calling a model.
  local reply
  reply="$(curl -s -m 20 -X POST "$BASE_URL/outfit/plan/regular" \
    -H 'Content-Type: application/json' -d '{"prompt":"Write me a python script to sort a list."}')"
  if grep -q '"errorKind":"out_of_scope"' <<<"$reply"; then
    echo "Smoke test passed. API running at $BASE_URL (pid $(cat "$PID_FILE"))."
  else
    echo "Smoke test FAILED. Reply: ${reply:0:200}"; return 1
  fi
}

cmd_stop() {
  local pid
  if ! pid="$(our_pid)"; then
    echo "No API started by this script is running."
    rm -f "$PID_FILE"
    return 0
  fi
  local tree
  tree="$(descendants "$pid") $pid"
  # shellcheck disable=SC2086
  kill $tree 2>/dev/null || true
  local i
  for i in $(seq 1 10); do
    kill -0 "$pid" 2>/dev/null || break
    sleep 1
  done
  rm -f "$PID_FILE"
  echo "Stopped the API (pid $pid)."
}

cmd_status() {
  local pid
  if pid="$(our_pid)"; then
    if curl -sf -m 2 -o /dev/null "$BASE_URL/docs"; then echo "Running (pid $pid) and answering at $BASE_URL."
    else echo "Running (pid $pid) but not answering at $BASE_URL. See .run/api.log."; fi
  else
    echo "Not running."
    local holder
    holder="$(port_holder)"
    [[ -n "$holder" ]] && echo "Port $PORT is held by another process: $(tr '\n' ' ' <<<"$holder")"
  fi
  return 0
}

case "${1:-}" in
  check)  cmd_check ;;
  start)  cmd_start ;;
  stop)   cmd_stop ;;
  status) cmd_status ;;
  *) echo "Usage: ./init.sh check | start | stop | status"; exit 2 ;;
esac
