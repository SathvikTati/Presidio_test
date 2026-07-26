# AI Ticket & Email Analyzer

A production-quality FastAPI service that analyzes text with a **local LLM
(Ollama)** while guaranteeing that **no personally identifiable information
(PII) reaches the model** (except where you explicitly opt in — see the email
comparison below). All text is masked with **Microsoft Presidio** first.

Two flows share one pipeline (validate → extract attachments → mask):

- **Ticket Analyzer** (`/`, red UI) — classifies support tickets into category,
  priority, sentiment and assigned team. Only masked text reaches the LLM.
- **Email Analyzer** (`/email`, green UI) — summarises an email and detects
  sentiment, running the analysis on masked **and** raw text, across **Ollama
  and (optionally) OpenAI**, then a **judge LLM** picks which analysis is best.

See also: **[PROJECT_REPORT.md](PROJECT_REPORT.md)** (architecture, pipeline,
results) and **[RESEARCH.md](RESEARCH.md)** (problem, cloud-service comparison,
prompt engineering, limitations).

---

## Table of contents

- [Quick start](#quick-start)
- [Features](#features)
- [How it works](#how-it-works)
- [Project structure](#project-structure)
- [Installation](#installation)
  - [1. Clone and create a virtual environment](#1-clone-and-create-a-virtual-environment)
  - [2. Install Python dependencies](#2-install-python-dependencies)
  - [3. Install the spaCy language model](#3-install-the-spacy-language-model)
  - [4. Install Ollama and pull the model](#4-install-ollama-and-pull-the-model)
- [Configuration](#configuration)
- [Running the server](#running-the-server)
- [API reference](#api-reference)
  - [`POST /analyze`](#post-analyze)
  - [Example requests](#example-requests)
  - [Example responses](#example-responses)
- [Classification vocabulary](#classification-vocabulary)
- [Troubleshooting](#troubleshooting)

---

## Quick start

Two scripts handle everything (macOS/Linux; use WSL on Windows):

```bash
./setup.sh    # one-time: creates .env, venv, installs deps + spaCy model,
              #           checks/installs Tesseract, checks Ollama & model
./run.sh      # start the server on http://localhost:8000
```

Then open **<http://localhost:8000/>** (tickets) or
**<http://localhost:8000/email>** (email). `setup.sh` is idempotent — safe to
re-run. `run.sh` accepts `PORT=9000 ./run.sh` and `./run.sh --no-reload`.

The manual, step-by-step equivalent is in [Installation](#installation) below.

> 📖 New to Presidio? See **[PRESIDIO.md](PRESIDIO.md)** for a deep dive into how
> PII detection/masking works internally and exactly how this project uses it.

## Features

- **Two analyzers, one pipeline** — `POST /analyze` (tickets) and
  `POST /analyze-email` (email summary + sentiment) share the same
  validate → extract → mask pipeline. The email flow additionally runs the LLM
  twice (masked vs unmasked) for side-by-side comparison.
- **Input validation** — rejects empty tickets, greeting-only messages
  (`hi`, `hello`, `thanks`, `bye`), single-word phrases (`payment`, `help`),
  and any ticket with fewer than five meaningful words.
- **Image OCR + visual redaction** — PNG/JPG/JPEG uploads are read locally with
  **Tesseract**; the recognised text is appended to the ticket. The raw image
  itself is never sent to the LLM — only the masked OCR text is. In addition,
  `presidio-image-redactor` produces a **redacted copy of the image** with PII
  regions boxed out (using the same `pii_patterns.json` config), shown next to
  the original in the UI.
- **PDF extraction (+ OCR fallback)** — text is pulled from PDF attachments
  with `pdfplumber`; pages that are actually scans / image-only (no text layer)
  are rasterised with PyMuPDF and OCR'd, so text inside images-in-PDFs is
  captured too.
- **Attachment storage** — every upload is saved to the `uploads/` folder and
  exposed at `/uploads/...`, so the UI can show the raw file alongside its
  extracted text (raw **and** masked).
- **PII masking (config-driven)** — Microsoft Presidio detects persons, emails,
  phone numbers, IP addresses, locations, credit-card numbers and more,
  replacing them with placeholders (`<PERSON>`, `<EMAIL>`, `<PHONE>`, …).
  **Only masked text is sent to the LLM.** What gets masked is controlled by an
  editable [`pii_patterns.json`](pii_patterns.json) — add/remove entities or
  custom regex rules without changing code.
- **Deterministic classification** — Ollama (`llama3.1:8b`, `temperature=0`)
  returns strict JSON that is validated against a Pydantic schema, so the API
  can never emit an out-of-vocabulary value.
- **Clean architecture** — one service per responsibility, dependency
  injection, type hints, structured logging, and consistent error handling.

## How it works

The `POST /analyze` pipeline runs in a fixed order:

```
          ┌─────────────┐
request → │ 1. Save     │  every attachment → uploads/ (served at /uploads)
          │ attachments │
          └──────┬──────┘
                 ▼
          ┌─────────────┐
          │ 2. Extract  │  pdfplumber (PDF text) + Tesseract OCR
          │    text     │  (images AND scanned/image-only PDF pages)
          └──────┬──────┘
                 ▼
          ┌─────────────┐
          │ 3. Validate │  greetings / short / < N meaningful words → rejected
          └──────┬──────┘
                 ▼
          ┌─────────────┐
          │ 4. Mask PII │  Presidio → <PERSON>, <EMAIL>, <PHONE>, …
          └──────┬──────┘   (combined text + each attachment's text)
                 ▼
          ┌─────────────┐
          │ 5. Classify │  Ollama (masked text only) → validated JSON
          └──────┬──────┘
                 ▼
             AnalyzeResponse
```

> The ticket text (the "title") and any attachment can each carry the
> information needed for classification — all sources are merged before
> validation and masking. Raw files/images are **never** sent to the LLM.

## Project structure

```
smart ticket with mask/
├── app/
│   ├── main.py                 # FastAPI app, lifespan, exception handlers
│   ├── config.py               # Settings (env-driven, TICKET_ prefix)
│   ├── logging_config.py       # Structured logging setup
│   ├── dependencies.py         # DI providers (cached singletons)
│   ├── exceptions.py           # Domain exceptions with HTTP status codes
│   ├── models/
│   │   └── schemas.py          # Pydantic models + classification enums
│   ├── services/
│   │   ├── storage_service.py           # save uploads to uploads/
│   │   ├── pdf_extraction_service.py    # pdfplumber + PyMuPDF OCR fallback
│   │   ├── image_extraction_service.py  # Tesseract OCR for images
│   │   ├── attachment_service.py        # shared save/extract/redact/mask
│   │   ├── validation_service.py        # reject trivial input
│   │   ├── pii_masking_service.py       # Presidio masking + image redaction
│   │   ├── prompt_service.py            # ticket + email prompt construction
│   │   ├── ollama_service.py            # Ollama client + JSON validation
│   │   ├── ticket_service.py            # ticket orchestration (classify)
│   │   └── email_service.py             # email orchestration (2 LLM calls)
│   └── api/
│       └── routes.py           # /analyze, /analyze-email, /health
├── static/
│   ├── index.html             # ticket UI (red)
│   └── email.html             # email UI (green)
├── uploads/                   # saved attachments (gitignored)
├── main.py                     # `python main.py` launcher
├── requirements.txt
├── .env / .env.example         # configuration
└── README.md
```

## Installation

> Prerequisites: **Python 3.10+** and a machine that can run Ollama.

### 1. Clone and create a virtual environment

```bash
cd "smart ticket with mask"

python3 -m venv venv
source venv/bin/activate          # macOS / Linux
# .\venv\Scripts\activate         # Windows (PowerShell)
```

### 2. Install Python dependencies

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

### 3. Install the spaCy language model

Presidio uses a spaCy model for name/location detection. Install the large
English model (recommended for best accuracy):

```bash
python -m spacy download en_core_web_lg
```

> A smaller model (`en_core_web_sm`) also works if disk/RAM is constrained.

### 3b. Install the Tesseract OCR engine (for image support)

Image attachments are read with Tesseract. Install the system binary:

```bash
# macOS
brew install tesseract

# Ubuntu / Debian
sudo apt-get install tesseract-ocr

# Verify
tesseract --version
```

> The Python wrapper (`pytesseract`) is already in `requirements.txt`. If
> Tesseract is installed somewhere not on your `PATH`, set
> `TICKET_TESSERACT_CMD` in `.env`. To disable OCR entirely, set
> `TICKET_ENABLE_IMAGE_OCR=false`.

### 4. Install Ollama and pull the model

Install Ollama from <https://ollama.com/download> (or via Homebrew:
`brew install ollama`), start it, and pull the model:

```bash
# Start the Ollama server (runs on http://localhost:11434)
ollama serve            # not needed if the desktop app is already running

# Pull the classification model
ollama pull llama3.1:8b

# Verify it's available
ollama list
```

> **Using a different model?** Set `TICKET_OLLAMA_MODEL` in `.env` to any model
> you have pulled (e.g. `qwen2.5-coder:7b`). Whatever you choose must be present
> in `ollama list`.

## Configuration

All settings live in `.env` (copied from `.env.example`) and are read with the
`TICKET_` prefix. Environment variables override the file.

| Variable                        | Default                  | Description                                            |
| ------------------------------- | ------------------------ | ------------------------------------------------------ |
| `TICKET_APP_NAME`               | `AI Ticket Analyzer`     | Service name shown in docs/logs.                       |
| `TICKET_LOG_LEVEL`              | `INFO`                   | Logging level (`DEBUG`, `INFO`, `WARNING`, …).         |
| `TICKET_LLM_PROVIDER`           | `ollama`                 | Active LLM: `ollama` (local) or `openai` (hosted).     |
| `TICKET_OLLAMA_BASE_URL`        | `http://localhost:11434` | Ollama server URL.                                     |
| `TICKET_OLLAMA_MODEL`           | `llama3.1:8b`            | Model used for classification.                         |
| `TICKET_OLLAMA_TEMPERATURE`     | `0.0`                    | Sampling temperature (0 = deterministic).              |
| `TICKET_OLLAMA_TIMEOUT_SECONDS` | `120`                    | Request timeout for the LLM call.                      |
| `TICKET_OPENAI_API_KEY`         | *(empty)*                | OpenAI key; blank disables OpenAI (email → Ollama only). |
| `TICKET_OPENAI_MODEL`           | `gpt-4o-mini`            | OpenAI model for email analysis.                       |
| `TICKET_OPENAI_BASE_URL`        | *(empty)*                | Optional base URL (Azure/proxy); blank = OpenAI default. |
| `TICKET_OPENAI_ALLOW_UNMASKED`  | `false`                  | Allow sending **raw** PII to hosted OpenAI (opt-in).   |
| `TICKET_MIN_MEANINGFUL_WORDS`   | `5`                      | Minimum meaningful words for a ticket to be processed. |
| `TICKET_PRESIDIO_LANGUAGE`      | `en`                     | Language passed to Presidio.                           |
| `TICKET_PII_PATTERNS_FILE`      | `pii_patterns.json`      | Editable JSON defining what gets masked (see below).   |
| `TICKET_PROMPTS_FILE`           | `prompts.json`           | Editable JSON holding the LLM prompt templates.        |
| `TICKET_MAX_UPLOAD_BYTES`       | `10485760` (10 MB)       | Maximum size per attachment.                           |
| `TICKET_UPLOADS_DIR`            | `uploads`                | Folder where attachments are saved.                    |
| `TICKET_ENABLE_IMAGE_OCR`       | `true`                   | Whether to OCR image attachments.                      |
| `TICKET_TESSERACT_CMD`          | *(empty)*                | Explicit path to the tesseract binary (else uses PATH).|
| `TICKET_ENABLE_PDF_OCR`         | `true`                   | OCR scanned / image-only PDF pages.                    |
| `TICKET_PDF_OCR_MIN_CHARS`      | `15`                     | Pages with fewer text-layer chars are OCR'd.           |
| `TICKET_PDF_OCR_DPI`            | `200`                    | Render resolution for PDF-page OCR.                    |

### Switching between Ollama and OpenAI

Set `TICKET_LLM_PROVIDER` in [.env](.env) and restart (`./run.sh`):

```bash
# Local (default) — everything stays on your machine
TICKET_LLM_PROVIDER=ollama

# Hosted OpenAI — also set an API key (and model)
TICKET_LLM_PROVIDER=openai
TICKET_OPENAI_API_KEY=sk-...your-key...
TICKET_OPENAI_MODEL=gpt-4o-mini
```

The selected provider drives **both** flows: the ticket classifier and the
email analyzer (masked + unmasked passes and the judge). If `openai` is selected
but no key is set, the app logs a warning and falls back to Ollama. `run.sh`
prints the active provider on startup.

> With OpenAI (hosted), the email flow's **unmasked** pass runs only if
> `TICKET_OPENAI_ALLOW_UNMASKED=true`; otherwise only masked text is sent. The
> ticket flow always sends masked text, so it is private on either provider.

## Customising what gets masked (`pii_patterns.json`)

What Presidio detects and how it is replaced is **data, not code**. Edit
[`pii_patterns.json`](pii_patterns.json) and restart the server — no code
changes needed. The file has three parts:

```jsonc
{
  "score_threshold": 0.3,            // ignore detections below this confidence

  "entities": {                       // what to detect -> its placeholder
    "PERSON": "<PERSON>",
    "EMAIL_ADDRESS": "<EMAIL>",
    "US_SSN": "<SSN>"
    // remove a line to STOP masking that entity
  },

  "custom_recognizers": [             // your own regex rules
    {
      "entity": "US_SSN",             // must also appear in "entities" above
      "patterns": [
        { "name": "ssn-dashed", "regex": "\\b\\d{3}-\\d{2}-\\d{4}\\b", "score": 0.85 }
      ],
      "context": ["ssn", "social", "security"]   // nearby words boost the score
    }
  ]
}
```

Recipes:

- **Add a new mask** — add an `entities` line (e.g. `"IN_PAN": "<PAN>"`) and a
  matching `custom_recognizers` entry with your regex.
- **Stop masking something** — delete its line from `entities` (e.g. remove
  `DATE_TIME` if you find it too eager).
- **Mask more aggressively** — lower `score_threshold`; **less** — raise it.
- **Strengthen a weak built-in** (like SSN, which Presidio often misses) — add
  a `custom_recognizers` entry for that same entity with a higher `score`.

The shipped file already includes strong SSN detection plus example
recognizers for Indian PAN, Aadhaar, and API keys. If the file is missing or
invalid, the service falls back to a safe built-in default so it always starts.

## Customising the prompts (`prompts.json`)

The LLM prompt wording is also **data, not code** — edit
[`prompts.json`](prompts.json) and restart. It holds templates for the ticket
classifier, the email analyzer, and the judge. Each template uses `{tokens}`
that the app fills in:

```jsonc
{
  "placeholder_guidance": "IMPORTANT — reading masked text: ...",  // reused via {placeholder_guidance}
  "ticket": {
    "system": "You are a ... classification engine ... {categories} ... {placeholder_guidance}",
    "user":   "... classify ... {ticket} ..."
  },
  "email":       { "system": "... {sentiments} ... {placeholder_guidance}", "user": "... {email} ..." },
  "email_judge": { "system": "You are an impartial evaluator ...", "user": "... {valid_labels} ... {analyses}" }
}
```

Available tokens: `{placeholder_guidance}`, `{categories}`, `{sentiments}`,
`{priorities}`, `{teams}` (ticket), `{ticket}`, `{email}`, `{valid_labels}` and
`{analyses}` (judge). The enum-derived tokens (`{categories}`, etc.) always
reflect the allowed schema values, so wording can change but the vocabulary
can't drift. Missing keys or an invalid file fall back to built-in defaults.

> **Note on credit cards:** Presidio validates card numbers with a Luhn
> checksum, so invalid numbers (e.g. `4121 1111 1111 1111`) are intentionally
> *not* masked. Use a real test number like `4111 1111 1111 1111`.

## Running the server

```bash
# Option A — canonical
uvicorn app.main:app --reload

# Option B — launcher
python main.py
```

The service starts on <http://localhost:8000>:

- **Ticket UI** (red single-page frontend): <http://localhost:8000/>
- **Email UI** (green single-page frontend): <http://localhost:8000/email>
- Interactive docs (Swagger UI): <http://localhost:8000/docs>
- Health check: <http://localhost:8000/health>

## API reference

### `POST /analyze`

Analyze and classify a support ticket.

**Content type:** `multipart/form-data`

| Field         | Type              | Required | Description                                      |
| ------------- | ----------------- | -------- | ------------------------------------------------ |
| `ticket_text` | string            | ✅ yes    | The ticket text.                                 |
| `files`       | file(s)           | optional | Attachments. PDFs are parsed; images → `415`.    |

**Response body** (`AnalyzeResponse`):

| Field            | Type            | Description                                                          |
| ---------------- | --------------- | ------------------------------------------------------------------- |
| `processable`    | bool            | Whether the ticket passed validation and was analyzed.              |
| `message`        | string \| null  | Explanation (populated on rejection or success).                    |
| `original_text`  | string          | The raw ticket text as submitted.                                   |
| `extracted_text` | string \| null  | Combined raw text extracted from all attachments (PDF + image OCR). |
| `masked_text`    | string \| null  | PII-masked combined text sent to the LLM (`null` if rejected).      |
| `attachments`    | array           | Per-file: `filename`, `content_type`, `kind`, `url`, `extracted_text`, `masked_text`. |
| `classification` | object \| null  | `category`, `sentiment`, `priority`, `assigned_team`, `reason`.     |

Each entry in `attachments` describes one saved upload:

| Field            | Type           | Description                                          |
| ---------------- | -------------- | ---------------------------------------------------- |
| `filename`       | string         | Original client filename.                            |
| `content_type`   | string \| null | Declared MIME type.                                  |
| `kind`           | string         | `pdf`, `image`, or `other`.                          |
| `url`            | string         | `/uploads/...` URL to view the saved raw file.       |
| `redacted_url`   | string \| null | `/uploads/...` URL of the PII-redacted image (images only). |
| `extracted_text` | string \| null | Raw text from the file (OCR for images).             |
| `masked_text`    | string \| null | PII-masked version of that file's text.              |

### `POST /analyze-email`

Analyze an email: summary + sentiment, computed **twice** — once on the masked
text and once on the raw text.

**Content type:** `multipart/form-data`

| Field        | Type    | Required | Description                                   |
| ------------ | ------- | -------- | --------------------------------------------- |
| `email_body` | string  | ✅ yes    | The email body text.                          |
| `files`      | file(s) | optional | Attachments (same handling as `/analyze`).    |

**Response body** (`EmailAnalyzeResponse`) mirrors `/analyze` (`processable`,
`message`, `original_text`, `extracted_text`, `masked_text`, `attachments`) but
replaces `classification` with a list of analyses plus a judge verdict:

| Field        | Type   | Description                                                    |
| ------------ | ------ | ------------------------------------------------------------- |
| `analyses`   | array  | One entry per LLM call (masked/raw × Ollama/OpenAI).          |
| `comparison` | object \| null | Judge verdict: `context_preserved` + `best_label` + `verdict` (if ≥ 2 analyses). |

Each `analyses[]` entry has `label` (e.g. `"Ollama · masked"`), `provider`,
`model`, `masked` (bool), and `analysis` (`summary`, `sentiment`, `sentiment_reason`).

**Which analyses run:** `Ollama · masked` and `Ollama · unmasked` always;
`OpenAI · masked` if an OpenAI key is set; `OpenAI · unmasked` only if a key is
set **and** `TICKET_OPENAI_ALLOW_UNMASKED=true`. A **judge** (always the local
Ollama model, to avoid sending PII-bearing summaries to a hosted API) then asks
the key question of this project — *did masking preserve the context without
exposing PII?* — returning `context_preserved` and picking the analysis that
best delivers full context privately (real names count as a privacy cost, not a
quality bonus).

> ⚠️ **The unmasked calls send real PII to the model.** Ollama runs locally so
> that stays on your machine. OpenAI is hosted, so it only receives **masked**
> text unless you explicitly opt in with `TICKET_OPENAI_ALLOW_UNMASKED=true`.

```bash
curl -s -X POST http://localhost:8000/analyze-email \
  -F 'email_body=Hi team, I am John Smith (john.smith@acme.com). I am extremely frustrated that the invoice export has been broken for three days, blocking our month-end close. Please fix urgently.' \
  | python -m json.tool
```

Example (abridged) — note the masked analysis says `<PERSON>` while the unmasked
one says the real name, and the judge picks a winner:

```json
{
  "processable": true,
  "masked_text": "Hi team, I am <PERSON> (<EMAIL>). I am extremely frustrated ...",
  "analyses": [
    { "label": "Ollama · masked",   "provider": "ollama", "model": "llama3.1:8b", "masked": true,
      "analysis": { "summary": "<PERSON> is frustrated with a broken invoice export ...", "sentiment": "Negative", "sentiment_reason": "..." } },
    { "label": "Ollama · unmasked", "provider": "ollama", "model": "llama3.1:8b", "masked": false,
      "analysis": { "summary": "John Smith is frustrated with a broken invoice export ...", "sentiment": "Negative", "sentiment_reason": "..." } }
  ],
  "comparison": { "context_preserved": true, "best_label": "Ollama · masked", "verdict": "Masking preserved the essential context (intent, issue, urgency); the masked analysis achieves full context without exposing PII." }
}
```

### Example requests

**Valid ticket (text only):**

```bash
curl -s -X POST http://localhost:8000/analyze \
  -F 'ticket_text=Customer John Smith (john@acme.com, +1 415-555-1234) cannot log in to the billing dashboard since this morning. Production login is completely down.' \
  | python -m json.tool
```

**Ticket with a PDF attachment:**

```bash
curl -s -X POST http://localhost:8000/analyze \
  -F 'ticket_text=Please investigate the attached incident report.' \
  -F 'files=@incident.pdf;type=application/pdf' \
  | python -m json.tool
```

**Image upload (OCR'd):**

```bash
curl -s -X POST http://localhost:8000/analyze \
  -F 'ticket_text=Please check the details in the attached screenshot.' \
  -F 'files=@screenshot.png;type=image/png' \
  | python -m json.tool
```

**Greeting only (rejected):**

```bash
curl -s -X POST http://localhost:8000/analyze -F 'ticket_text=hi hello thanks'
```

### Example responses

**Valid ticket → `200 OK`:**

```json
{
  "processable": true,
  "message": "Ticket analyzed successfully.",
  "original_text": "Customer John Smith (john@acme.com, +1 415-555-1234) cannot log in to the billing dashboard since this morning. Production login is completely down.",
  "extracted_text": null,
  "masked_text": "Customer <PERSON> (<EMAIL>, <PHONE>) cannot log in to the billing dashboard since <DATE_TIME>. Production login is completely down.",
  "attachments": [],
  "classification": {
    "category": "Login",
    "sentiment": "Negative",
    "priority": "Critical",
    "assigned_team": "Support Team",
    "reason": "Production login is completely down."
  }
}
```

**Image upload (OCR'd) → `200 OK`:**

```json
{
  "processable": true,
  "message": "Ticket analyzed successfully.",
  "original_text": "Please check the details in the attached screenshot.",
  "extracted_text": "[Attachment: screenshot.png]\nFrom Sarah Connor sarah.connor@acme.com ...",
  "masked_text": "Please check the details in the attached screenshot.\n\n[Attachment: ...]\nFrom <PERSON> <EMAIL> Phone: <PHONE> The payment gateway returns error 500 ...",
  "attachments": [
    {
      "filename": "screenshot.png",
      "content_type": "image/png",
      "kind": "image",
      "url": "/uploads/b89d15f7_screenshot.png",
      "extracted_text": "From Sarah Connor sarah.connor@acme.com\nPhone: +1 415-555-9876\nThe payment gateway returns error 500 on checkout.",
      "masked_text": "From <PERSON> <EMAIL>\nPhone: <PHONE>\nThe payment gateway returns error 500 on checkout."
    }
  ],
  "classification": {
    "category": "Payment",
    "sentiment": "Negative",
    "priority": "High",
    "assigned_team": "Backend Team",
    "reason": "Error 500 on checkout blocks customer payments."
  }
}
```

**Greeting only → `200 OK` (not processable):**

```json
{
  "processable": false,
  "message": "The ticket appears to contain only a greeting. Please describe your issue in detail.",
  "original_text": "hi hello thanks",
  "extracted_text": null,
  "masked_text": null,
  "attachments": [],
  "classification": null
}
```

## Classification vocabulary

The LLM is constrained to these values (enforced by Pydantic):

- **Category:** Payment, Login, Access, Bug, Feature Request, Performance,
  Database, Infrastructure, Security, UI, API, Network, Other
- **Sentiment:** Positive, Neutral, Negative
- **Priority:** Low, Medium, High, Critical
  - **Critical** — production outages or security breaches
  - **High** — login or payment failures
  - **Medium** — bugs and performance issues
  - **Low** — general requests or feature requests
- **Assigned team:** Support Team, Backend Team, Frontend Team, DevOps Team,
  Database Team, Security Team, Network Team

## Troubleshooting

| Symptom                                              | Fix                                                                                             |
| ---------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| `Could not connect to Ollama` (`502`)               | Start Ollama (`ollama serve` or the desktop app) and confirm `TICKET_OLLAMA_BASE_URL`.          |
| `model ... not found` in the error detail           | `ollama pull <model>`; ensure `TICKET_OLLAMA_MODEL` matches a name from `ollama list`.          |
| `OSError: [E050] Can't find model 'en_core_web_lg'` | `python -m spacy download en_core_web_lg` (or set a smaller model).                             |
| Image text not extracted / "Tesseract not installed" | Install Tesseract (`brew install tesseract`) or set `TICKET_TESSERACT_CMD`; OCR quality depends on image clarity. |
| Names not being masked                              | Ensure the spaCy model is installed; `en_core_web_lg` gives the best name/location recognition. |
| Ollama call times out                               | Increase `TICKET_OLLAMA_TIMEOUT_SECONDS`, or use a smaller/faster model.                         |
```
# Presidio_test
