# Project Report — PII Masking & Ticket/Email Analysis

**Project:** AI Ticket & Email Analyzer with PII protection
**Stack:** FastAPI · Python 3.11 · Microsoft Presidio · Tesseract OCR ·
PyMuPDF · pdfplumber · Ollama (local LLM) · OpenAI (optional) · Pydantic
**Date:** 2026-07

---

## 1. Executive summary

This project is a locally-hosted service that analyzes enterprise **support
tickets** and **emails** with a Large Language Model (LLM) while ensuring that
**Personally Identifiable Information (PII) is removed before any text reaches
the model**. All input — free text plus PDF and image attachments — is
validated, has its text extracted, and is passed through a
**Microsoft Presidio** masking stage before the LLM sees it.

Two user-facing flows share one pipeline:

- **Ticket Analyzer** — classifies a ticket into *category, priority, sentiment,
  assigned team* with a short reason.
- **Email Analyzer** — produces a *summary + sentiment*, and runs the analysis
  multiple times (masked vs unmasked, local Ollama vs hosted OpenAI) so the
  effect of masking and the difference between models can be compared directly.

The result is a system that demonstrates a practical pattern for using LLMs on
sensitive business text **without leaking PII to the model**.

---

## 2. Goals

1. Never send raw PII to an LLM in the primary (ticket) flow.
2. Accept mixed input: text, PDFs (including scanned), and images.
3. Make masking **configurable without code changes**.
4. Demonstrate the impact of masking by comparing masked vs unmasked output.
5. Support more than one LLM provider for comparison.
6. Keep everything local-first and reproducible (`setup.sh` / `run.sh`).

---

## 3. Architecture

### 3.1 Component overview

```
                         ┌───────────────────────────────────────────┐
   Browser (UI)          │                FastAPI app                 │
  ┌───────────────┐      │  ┌──────────────┐   ┌────────────────────┐ │
  │ /  (red)      │─────►│  │  API routes  │──►│  Orchestrators     │ │
  │ tickets       │      │  │ /analyze     │   │  TicketService     │ │
  │ /email (green)│      │  │ /analyze-... │   │  EmailService      │ │
  └───────────────┘      │  └──────────────┘   └─────────┬──────────┘ │
                         │                                │            │
                         │        ┌───────────────────────┼─────────┐  │
                         │        ▼            ▼           ▼         ▼  │
                         │  Validation   Attachment    PII Masking  Prompt
                         │  Service      Processor     Service      Service
                         │                  │             │           │
                         │        ┌─────────┴────────┐    │      ┌────┴─────┐
                         │        ▼        ▼         ▼    │      ▼          ▼
                         │     Storage  PDF extr.  Image  │   Ollama     OpenAI
                         │     Service  (pdfplumber OCR   │   Service    Service
                         │              +PyMuPDF)  (Tess.)│   (local)    (hosted)
                         └────────────────────────────────┼──────────────────────┘
                                                          │
                                              Presidio (analyzer + anonymizer
                                              + image redactor), driven by
                                              pii_patterns.json
```

### 3.2 Module responsibilities

| Layer | Module | Responsibility |
| --- | --- | --- |
| API | `app/api/routes.py` | `/analyze`, `/analyze-email`, `/health`; reads uploads. |
| Orchestration | `services/ticket_service.py` | Ticket pipeline → classification. |
| Orchestration | `services/email_service.py` | Email pipeline → multi-provider analyses. |
| Shared | `services/attachment_service.py` | Save + extract + redact + mask attachments. |
| Extraction | `services/pdf_extraction_service.py` | pdfplumber text + PyMuPDF/Tesseract OCR fallback. |
| Extraction | `services/image_extraction_service.py` | Tesseract OCR for images. |
| Storage | `services/storage_service.py` | Persist uploads to `uploads/`, hashed names. |
| Validation | `services/validation_service.py` | Reject greetings / too-short input. |
| **PII** | `services/pii_masking_service.py` | Presidio text masking + image redaction. |
| Prompt | `services/prompt_service.py` | Context-focused prompts for both flows. |
| LLM | `services/ollama_service.py` | Local LLM (JSON, schema-validated). |
| LLM | `services/openai_service.py` | Optional hosted LLM (JSON, schema-validated). |
| Config | `config.py`, `pii_patterns.json` | Env-driven settings + editable masking rules. |

### 3.3 Design principles

- **Single responsibility per service**, wired by dependency injection
  (`app/dependencies.py`), each built once and cached.
- **Config as data:** masking behaviour lives in `pii_patterns.json`, LLM prompt
  wording in `prompts.json`, and runtime settings in `.env`. No behaviour change
  requires editing Python.
- **Schema-validated LLM output:** every model response is parsed and validated
  against a Pydantic model, so malformed or out-of-vocabulary output is rejected
  before it can reach the API response.
- **Fail-soft where safe:** OCR failures, image-redaction failures, and a single
  LLM-provider failure degrade gracefully instead of failing the whole request.

---

## 4. PII masking pipeline

Masking is powered by Microsoft Presidio (see **[PRESIDIO.md](PRESIDIO.md)** for
internals). Within this project:

1. **Configuration is loaded** from `pii_patterns.json` at startup: the entity
   list, placeholder tokens, custom regex recognizers, and a score threshold.
2. **Detection:** the Presidio `AnalyzerEngine` (spaCy NLP + pattern recognizers
   + our custom recognizers) locates PII spans and scores them.
3. **Anonymization:** the `AnonymizerEngine` replaces each detected span with a
   friendly placeholder (`<PERSON>`, `<EMAIL>`, `<PHONE>`, …).
4. **Image redaction:** `presidio-image-redactor`, wrapping the *same* analyzer,
   produces a redacted copy of every uploaded image (PII boxed out).

Entities masked out of the box include: `PERSON`, `EMAIL_ADDRESS`,
`PHONE_NUMBER`, `IP_ADDRESS`, `LOCATION`, `CREDIT_CARD`, `US_SSN` (strengthened
by a custom recognizer), `IBAN_CODE`, `US_BANK_NUMBER`, `URL`, `DATE_TIME`, plus
example custom recognizers for Indian `PAN`, `AADHAAR`, and `API_KEY`.

**Guarantee:** In the ticket flow and for the masked email analyses, only masked
text is sent to the LLM. Raw files/images are stored locally and never
transmitted to any model.

---

## 5. Email analysis flow & masked/unmasked comparison

The email flow deliberately runs the analysis several times to make the value of
masking (and the difference between models) visible:

| Analysis | Provider | Input | Runs when |
| --- | --- | --- | --- |
| `Ollama · masked`   | Ollama (local)  | masked text | always |
| `Ollama · unmasked` | Ollama (local)  | raw text    | always (local, so raw PII stays on-box) |
| `OpenAI · masked`   | OpenAI (hosted) | masked text | only if an API key is configured |
| `OpenAI · unmasked` | OpenAI (hosted) | raw text    | only if configured **and** `openai_allow_unmasked=true` |

**Safety stance:** OpenAI is a hosted API, so by default it receives **masked
text only**. Sending raw PII to a hosted model is possible but gated behind an
explicit opt-in flag, off by default.

The API returns a list of labelled `AnalysisResult` objects; the green Email UI
renders one card per analysis, tagged MASKED/RAW and by provider/model.

### 5.1 Judge step (did masking preserve the context?)

After the individual analyses are produced, a **judge** LLM call evaluates the
central question of the project: *did the analysis of the MASKED text capture
the same essential context (intent, key issue, urgency) as the unmasked text —
i.e. can we get the context without exposing personal information?* It returns a
`comparison` object with:

- `context_preserved` (bool) — did masking retain the essential context?
- `best_label` — the analysis that best delivers full context **without exposing
  PII** (a masked analysis is preferred when it preserves context; showing real
  names is treated as a *privacy cost, not a quality gain*).
- `verdict` — a short explanation.

The UI shows this as a banner with a "✓ Context preserved without PII" (or "✗
Masking lost some context") badge and highlights the winning card.

**The judge is always the LOCAL model (Ollama)** — some analyses (the unmasked
ones) contain real PII in their summaries, so routing them to a hosted judge
would leak PII. Using the local model keeps the comparison private. The step is
fail-soft: if judging fails, the analyses are still returned without a verdict.

---

## 6. LLM processing

- **Local (Ollama):** default `llama3.1:8b` (any pulled model works, e.g.
  `qwen2.5-coder:7b`), `temperature=0`, `format=json`.
- **Hosted (OpenAI):** default `gpt-4o-mini`, `temperature=0`,
  `response_format=json_object`.
- **Prompting:** prompts are written for masked text. They instruct the model to
  treat placeholders as real anonymous entities and to **prioritise the
  surrounding context and intent** (what is being asked, what failed, who is
  affected, how urgent) rather than the hidden values — minimising context loss
  from masking.
- **Validation:** responses are validated against Pydantic schemas
  (`Classification`, `EmailAnalysis`); enums guarantee the ticket flow can never
  emit an out-of-vocabulary category/priority/team.

---

## 7. Results & observations

The following were observed during development testing on this machine (local
Ollama `qwen2.5-coder:7b`; OpenAI not run without a key).

### 7.1 PII masking

Representative maskings (`mask()` output):

| Input (excerpt) | Output |
| --- | --- |
| `John Smith, john.smith@acme.com, +1 415-555-1234` | `<PERSON>, <EMAIL>, <PHONE>` |
| `card 4111 1111 1111 1111` | `card <CREDIT_CARD>` |
| `server at 203.0.113.42` | `server at <IP_ADDRESS>` |
| `SSN 987-65-4320` (custom recognizer) | `SSN <SSN>` |
| `PAN ABCDE1234F`, `Aadhaar 1234 5678 9012` | `PAN <PAN>`, `Aadhaar <AADHAAR>` |

### 7.2 Ticket classification

| Ticket (excerpt) | Category | Priority | Team |
| --- | --- | --- | --- |
| "payment gateway down in production, no checkout since 9am" | Payment | Critical | — |
| "users cannot log in since the deploy, 401 for valid creds" | Login | High/Critical | Support |
| "database replica lagging, API calls time out" | Database | High | Database |
| "billing API returns HTTP 502 on invoice export" | API | High | Backend |

### 7.3 Masked vs unmasked email (the key observation)

For the email *"…I am John Smith (john.smith@acme.com). I am very frustrated
that invoice export has been broken for three days, blocking our month-end
close…"*:

- **Masked summary:** *"`<PERSON>` is frustrated with a broken invoice export
  feature that is blocking their team's ability to close month-end…"*
- **Unmasked summary:** *"John Smith is frustrated with a broken invoice export
  issue blocking month-end close…"*
- **Sentiment (both):** **Negative**, with equivalent reasoning.

**Observation:** The analytical result — summary substance and sentiment — is
**preserved after masking**. The only difference is the identity token
(`<PERSON>` vs "John Smith"). This is the central finding: with context-focused
prompting, masking removes PII **without degrading the usefulness** of the
analysis.

### 7.4 OCR & attachments

- Digital PDFs extract cleanly via pdfplumber (no OCR needed).
- Scanned / image-only PDF pages (0 text-layer characters) are recovered by the
  PyMuPDF→Tesseract fallback.
- Screenshots are OCR'd; a redacted copy (PII boxed out) is produced and shown
  beside the raw image. OCR accuracy tracks image clarity.

---

## 8. Limitations

See **[RESEARCH.md](RESEARCH.md#8-limitations)** for the detailed discussion.
In brief:

- **Context loss after masking** — over-masking (e.g. eager `DATE_TIME`) or
  masking a name that carries meaning can remove useful signal. Mitigated by
  context-focused prompting and the tunable entity list.
- **False positives / negatives** — detection is probabilistic. SSNs were
  initially missed (fixed with a custom recognizer); invalid card numbers are
  intentionally skipped (Luhn); ordinary numbers can be over-masked.
- **OCR limitations** — low-resolution/noisy images and complex layouts reduce
  extraction and redaction quality; no face/logo redaction.
- **Attachment handling** — in-memory only, per-file size limit, non-PDF/image
  files are stored but not parsed, no virus scanning, redaction is text-based.
- **Model dependency** — output quality/latency depend on the chosen LLM; JSON
  adherence varies by model (mitigated by JSON mode + schema validation).
- **Performance** — Presidio + spaCy load at startup; the email flow makes 2–4
  sequential LLM calls; OCR and image redaction add latency.

---

## 9. Conclusion

The project shows that enterprise text can be analyzed by an LLM **without
exposing PII**, using Presidio for masking and image redaction, an
OCR-augmented extraction pipeline for attachments, and context-aware prompting
to preserve analytical quality. The masked-vs-unmasked email comparison provides
direct evidence that masking preserves the useful signal while removing identity,
and the optional OpenAI integration allows local-vs-hosted model comparison.

**Future work:** reversible pseudonymisation (map `<PERSON_1>` back after
analysis), confidence-based human review, face/logo redaction, batched/async LLM
calls, and evaluation against cloud PII services (see RESEARCH.md).
