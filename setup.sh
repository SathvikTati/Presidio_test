#!/usr/bin/env bash
#
# setup.sh — one-time local setup for the AI Ticket & Email Analyzer.
#
# Run this once after cloning the repo:
#
#     ./setup.sh
#
# It is idempotent — safe to run again. It will:
#   1. create a local .env (from .env.example) if one doesn't exist
#   2. create a Python virtual environment (venv/)
#   3. install Python dependencies (FastAPI, Presidio, OCR, Ollama/OpenAI, …)
#   4. download the spaCy English model used by Presidio
#   5. check/install the Tesseract OCR engine
#   6. check Ollama and the configured model
#   7. verify the editable config files and report OpenAI status
#
# Targets macOS and Linux (bash). On Windows use WSL.

set -euo pipefail

# ----------------------------------------------------------------- helpers
BOLD="$(printf '\033[1m')"; DIM="$(printf '\033[2m')"; RESET="$(printf '\033[0m')"
GREEN="$(printf '\033[32m')"; YELLOW="$(printf '\033[33m')"; RED="$(printf '\033[31m')"
BLUE="$(printf '\033[34m')"

step() { echo; echo "${BOLD}${BLUE}==> $*${RESET}"; }
ok()   { echo "${GREEN}✓${RESET} $*"; }
warn() { echo "${YELLOW}!${RESET} $*"; }
err()  { echo "${RED}✗${RESET} $*"; }

# Always run from the repo root (directory of this script).
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"

echo "${BOLD}AI Ticket & Email Analyzer — local setup${RESET}"
echo "${DIM}Project: $PROJECT_DIR${RESET}"

# ----------------------------------------------------------------- 1. .env
step "1/7  Environment file (.env)"
if [ -f .env ]; then
  ok ".env already exists — leaving it untouched."
elif [ -f .env.example ]; then
  cp .env.example .env
  ok "Created .env from .env.example."
else
  cat > .env <<'ENV'
# --- Application ---
TICKET_APP_NAME=AI Ticket Analyzer
TICKET_LOG_LEVEL=INFO
# --- LLM provider: "ollama" (local) or "openai" (hosted) ---
TICKET_LLM_PROVIDER=ollama
# --- Ollama ---
TICKET_OLLAMA_BASE_URL=http://localhost:11434
TICKET_OLLAMA_MODEL=llama3.1:8b
TICKET_OLLAMA_TEMPERATURE=0.0
TICKET_OLLAMA_TIMEOUT_SECONDS=120
# --- OpenAI (optional; email flow comparison). Blank key = disabled. ---
TICKET_OPENAI_API_KEY=
TICKET_OPENAI_MODEL=gpt-4o-mini
TICKET_OPENAI_BASE_URL=
TICKET_OPENAI_TEMPERATURE=0.0
TICKET_OPENAI_TIMEOUT_SECONDS=60
TICKET_OPENAI_ALLOW_UNMASKED=true
# --- Validation ---
TICKET_MIN_MEANINGFUL_WORDS=5
# --- PII masking ---
TICKET_PRESIDIO_LANGUAGE=en
TICKET_PII_PATTERNS_FILE=pii_patterns.json
# --- Prompts ---
TICKET_PROMPTS_FILE=prompts.json
# --- Uploads ---
TICKET_MAX_UPLOAD_BYTES=10485760
TICKET_UPLOADS_DIR=uploads
# --- Image OCR ---
TICKET_ENABLE_IMAGE_OCR=true
TICKET_TESSERACT_CMD=
# --- PDF OCR fallback ---
TICKET_ENABLE_PDF_OCR=true
TICKET_PDF_OCR_MIN_CHARS=15
TICKET_PDF_OCR_DPI=200
ENV
  ok "Created a default .env (no .env.example found)."
fi

# Read the configured model for the Ollama check later.
OLLAMA_MODEL="$(grep -E '^TICKET_OLLAMA_MODEL=' .env | head -1 | cut -d= -f2- || true)"
OLLAMA_MODEL="${OLLAMA_MODEL:-llama3.1:8b}"

# ----------------------------------------------------------------- 2. venv
step "2/7  Python virtual environment"
if ! command -v python3 >/dev/null 2>&1; then
  err "python3 not found. Install Python 3.10+ and re-run."
  exit 1
fi
PYVER="$(python3 -c 'import sys; print("%d.%d"%sys.version_info[:2])')"
ok "Found Python ${PYVER}."

if [ -d venv ]; then
  ok "venv/ already exists."
else
  python3 -m venv venv
  ok "Created venv/."
fi
VENV_PY="$PROJECT_DIR/venv/bin/python"

# ----------------------------------------------------------------- 3. deps
step "3/7  Python dependencies"
"$VENV_PY" -m pip install --quiet --upgrade pip
if [ -f requirements.txt ]; then
  "$VENV_PY" -m pip install --quiet -r requirements.txt
  ok "Installed packages from requirements.txt."
else
  err "requirements.txt not found."
  exit 1
fi

# ----------------------------------------------------------------- 4. spaCy model
step "4/7  spaCy English model (for Presidio)"
if "$VENV_PY" -c "import spacy.util as u,sys; sys.exit(0 if any(u.is_package(m) for m in ['en_core_web_lg','en_core_web_md','en_core_web_sm']) else 1)"; then
  ok "A spaCy English model is already installed."
else
  echo "Downloading en_core_web_lg (~560 MB, best accuracy)..."
  "$VENV_PY" -m spacy download en_core_web_lg
  ok "Installed en_core_web_lg."
fi

# ----------------------------------------------------------------- 5. Tesseract
step "5/7  Tesseract OCR engine (for images / scanned PDFs)"
if command -v tesseract >/dev/null 2>&1; then
  ok "Tesseract found: $(tesseract --version 2>&1 | head -1)"
else
  warn "Tesseract not found."
  if [[ "$OSTYPE" == "darwin"* ]] && command -v brew >/dev/null 2>&1; then
    echo "Installing via Homebrew..."
    brew install tesseract && ok "Installed Tesseract." || warn "brew install failed — install it manually."
  elif command -v apt-get >/dev/null 2>&1; then
    warn "Install it with:  sudo apt-get install -y tesseract-ocr"
  else
    warn "Install Tesseract manually (see README)."
  fi
fi

# ----------------------------------------------------------------- 6. Ollama
step "6/7  Ollama & model"
if command -v ollama >/dev/null 2>&1; then
  ok "Ollama found: $(ollama --version 2>&1 | head -1)"
  if ollama list 2>/dev/null | awk '{print $1}' | grep -qx "$OLLAMA_MODEL"; then
    ok "Model '$OLLAMA_MODEL' is available."
  else
    warn "Model '$OLLAMA_MODEL' is not pulled yet."
    echo "   Pull it with:  ${BOLD}ollama pull $OLLAMA_MODEL${RESET}"
    echo "   (or set TICKET_OLLAMA_MODEL in .env to a model you already have:"
    echo "    $(ollama list 2>/dev/null | awk 'NR>1{print $1}' | paste -sd ', ' - || true))"
  fi
else
  warn "Ollama not found. Install it from https://ollama.com/download,"
  warn "then run:  ollama pull $OLLAMA_MODEL"
fi

# ----------------------------------------------------------------- 7. config
step "7/7  Config files & OpenAI"
for f in pii_patterns.json prompts.json; do
  if [ -f "$f" ]; then
    ok "Found editable config: $f"
  else
    warn "$f not found — the app will fall back to built-in defaults."
  fi
done

PROVIDER="$(grep -E '^TICKET_LLM_PROVIDER=' .env 2>/dev/null | head -1 | cut -d= -f2- || true)"
PROVIDER="${PROVIDER:-ollama}"
OPENAI_KEY="$(grep -E '^TICKET_OPENAI_API_KEY=' .env 2>/dev/null | head -1 | cut -d= -f2- || true)"
if [ "$PROVIDER" = "openai" ] && [ -n "$OPENAI_KEY" ]; then
  ok "LLM provider: OpenAI."
elif [ "$PROVIDER" = "openai" ]; then
  warn "TICKET_LLM_PROVIDER=openai but no API key set — will fall back to Ollama."
  echo "   Set TICKET_OPENAI_API_KEY in .env to use OpenAI."
else
  ok "LLM provider: Ollama. Set TICKET_LLM_PROVIDER=openai (+ API key) to switch."
fi

# ----------------------------------------------------------------- done
echo
echo "${BOLD}${GREEN}Setup complete.${RESET}"
echo "Start the app with:  ${BOLD}./run.sh${RESET}"
echo "Then open:           ${BOLD}http://localhost:8000/${RESET}  (tickets)"
echo "                     ${BOLD}http://localhost:8000/email${RESET}  (email)"
