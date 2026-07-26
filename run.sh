#!/usr/bin/env bash
#
# run.sh — start the AI Ticket & Email Analyzer server.
#
#     ./run.sh              # start on http://localhost:8000
#     PORT=9000 ./run.sh    # start on a different port
#     ./run.sh --no-reload  # disable auto-reload (production-ish)
#
# Requires ./setup.sh to have been run first.

set -euo pipefail

BOLD="$(printf '\033[1m')"; RESET="$(printf '\033[0m')"
GREEN="$(printf '\033[32m')"; YELLOW="$(printf '\033[33m')"; RED="$(printf '\033[31m')"

ok()   { echo "${GREEN}✓${RESET} $*"; }
warn() { echo "${YELLOW}!${RESET} $*"; }
err()  { echo "${RED}✗${RESET} $*"; }

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

VENV_PY="$PROJECT_DIR/venv/bin/python"
HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-8000}"

# Pass --no-reload to disable hot reload.
RELOAD="--reload"
for arg in "$@"; do
  [ "$arg" = "--no-reload" ] && RELOAD=""
done

# --- Preconditions ---------------------------------------------------------
if [ ! -x "$VENV_PY" ]; then
  err "Virtual environment not found. Run ${BOLD}./setup.sh${RESET} first."
  exit 1
fi
if [ ! -f .env ]; then
  warn ".env not found — run ./setup.sh (continuing with defaults)."
fi

# --- Ollama reachability check (non-fatal) ---------------------------------
OLLAMA_URL="$(grep -E '^TICKET_OLLAMA_BASE_URL=' .env 2>/dev/null | head -1 | cut -d= -f2- || true)"
OLLAMA_URL="${OLLAMA_URL:-http://localhost:11434}"
if command -v curl >/dev/null 2>&1; then
  if curl -sf "${OLLAMA_URL}/api/tags" >/dev/null 2>&1; then
    ok "Ollama is reachable at ${OLLAMA_URL}."
  else
    warn "Ollama not reachable at ${OLLAMA_URL}."
    warn "Start it with 'ollama serve' (or the desktop app). The UI loads, but"
    warn "analysis calls will fail until Ollama is running."
  fi
fi

# --- Active LLM provider (informational) -----------------------------------
PROVIDER="$(grep -E '^TICKET_LLM_PROVIDER=' .env 2>/dev/null | head -1 | cut -d= -f2- || true)"
PROVIDER="${PROVIDER:-ollama}"
OPENAI_KEY="$(grep -E '^TICKET_OPENAI_API_KEY=' .env 2>/dev/null | head -1 | cut -d= -f2- || true)"
if [ "$PROVIDER" = "openai" ] && [ -n "$OPENAI_KEY" ]; then
  ok "LLM provider: OpenAI (TICKET_LLM_PROVIDER=openai)."
elif [ "$PROVIDER" = "openai" ]; then
  warn "TICKET_LLM_PROVIDER=openai but no API key set — falling back to Ollama."
else
  ok "LLM provider: Ollama (set TICKET_LLM_PROVIDER=openai to switch)."
fi

# --- Launch ----------------------------------------------------------------
echo
ok "Starting server on http://localhost:${PORT}"
echo "   Tickets: ${BOLD}http://localhost:${PORT}/${RESET}"
echo "   Email:   ${BOLD}http://localhost:${PORT}/email${RESET}"
echo "   Docs:    ${BOLD}http://localhost:${PORT}/docs${RESET}"
echo

exec "$VENV_PY" -m uvicorn app.main:app --host "$HOST" --port "$PORT" $RELOAD
