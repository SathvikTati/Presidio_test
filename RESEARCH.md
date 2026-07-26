# Research Document — PII-Safe LLM Analysis of Enterprise Text

This document frames the problem this project addresses, surveys existing
solutions, explains the core technologies (Microsoft Presidio and OCR-based
image redaction), compares Presidio with the major cloud PII services, describes
the prompt-engineering approach, presents experimental results, and outlines
future improvements.

- [1. Problem statement](#1-problem-statement)
- [2. Existing solutions](#2-existing-solutions)
- [3. Microsoft Presidio](#3-microsoft-presidio)
- [4. OCR-based image redaction](#4-ocr-based-image-redaction)
- [5. Comparison with cloud PII services](#5-comparison-with-cloud-pii-services)
- [6. Prompt-engineering approach](#6-prompt-engineering-approach)
- [7. Experimental results](#7-experimental-results)
- [8. Limitations](#8-limitations)
- [9. Future improvements](#9-future-improvements)
- [10. References](#10-references)

---

## 1. Problem statement

Enterprises increasingly want to use LLMs to triage, classify, summarise, and
route unstructured text such as **support tickets** and **emails**. These
messages routinely contain **PII** — customer names, emails, phone numbers, IP
addresses, account/card numbers — and often carry **attachments** (PDFs,
screenshots) that contain still more.

Sending this text to an LLM — especially a **hosted** one — raises real risks:

- **Privacy & compliance:** GDPR, CCPA, HIPAA and similar regimes restrict where
  personal data may be processed and stored.
- **Data leakage:** prompts may be logged, cached, or (historically) used for
  training by third-party providers.
- **Loss of control:** once PII leaves the perimeter, it cannot be recalled.

**The problem:** *How can we apply LLM analysis to sensitive enterprise text —
including its attachments — while ensuring PII is not exposed to the model, and
without significantly degrading analytical quality?*

Sub-goals: handle scanned/image content; make the masking policy configurable;
and be able to *measure* whether masking hurts the analysis.

---

## 2. Existing solutions

| Approach | Idea | Limitation |
| --- | --- | --- |
| **Trust the provider** | Send raw text; rely on the vendor's data policy. | Doesn't remove the data-exposure risk; policy-dependent. |
| **Regex/heuristic scrubbing** | Hand-written patterns for emails, cards, etc. | Misses names/locations (need NLP); brittle; high maintenance. |
| **Cloud PII detection** | AWS Comprehend / Google DLP / Azure AI Language. | Detection itself is a cloud call — the PII leaves the perimeter to be found; per-call cost; vendor lock-in. |
| **On-prem NLP de-identification** | Presidio, spaCy, medical de-id tools. | Requires local setup and tuning; probabilistic recall. |
| **Local LLMs only** | Run everything on a local model (Ollama). | Avoids exposure but forgoes strong hosted models; still benefits from masking for defense-in-depth. |

This project combines **local, on-prem masking (Presidio)** with a **local-first
LLM (Ollama)** and an **optional hosted model (OpenAI) that only ever sees masked
text**, getting the privacy of on-prem de-identification while still allowing a
strong-model comparison.

---

## 3. Microsoft Presidio

**Presidio** is Microsoft's open-source PII detection and de-identification
framework. It is on-premises (no data leaves the machine), free, and extensible.
Full internals are in **[PRESIDIO.md](PRESIDIO.md)**; in summary:

- **Analyzer** — combines a spaCy NLP model (names, locations) with pattern
  recognizers (emails, cards, IBANs, …), checksum validation (e.g. Luhn),
  context-word score boosting, threshold filtering, and overlap resolution to
  return scored PII spans.
- **Anonymizer** — applies operators (`replace`, `redact`, `mask`, `hash`,
  `encrypt`) to those spans.
- **Image redactor** — OCR + analyzer + box-drawing to redact PII on images.

**Why Presidio here:** on-prem (privacy), free (no per-call cost), extensible
(custom recognizers via JSON in this project), and it shares one detection
config across text masking and image redaction.

---

## 4. OCR-based image redaction

Attachments frequently carry PII as **pixels**, not text: a screenshot of an
email, a scanned form. Text masking alone cannot help here because there is no
text layer to analyze.

**Pipeline used in this project:**

1. **OCR** (Tesseract) converts the image to text **with per-word bounding
   boxes**.
2. The **same Presidio analyzer** locates PII in that OCR text.
3. PII spans are mapped back to pixel boxes and **filled** to produce a redacted
   image (`presidio-image-redactor`).

Additionally, for **PDFs** that are scans (no text layer), pages are rasterised
with PyMuPDF and OCR'd, so text inside images-in-PDFs is still extracted.

**Strengths:** catches PII that lives only in images; reuses one detection
config. **Weaknesses:** OCR quality depends on resolution/clarity; it redacts
*text* PII only (not faces, signatures, or logos).

---

## 5. Comparison with cloud PII services

The three major managed PII-detection services are **AWS Comprehend (PII)**,
**Google Cloud DLP**, and **Azure AI Language (PII detection)**. All three are
strong, mature detectors. The key architectural difference from Presidio is that
they are **cloud APIs**: to *detect* the PII, you must first *send the text to
the cloud* — the very exposure this project aims to avoid.

| Dimension | Presidio (this project) | AWS Comprehend PII | Google Cloud DLP | Azure AI Language PII |
| --- | --- | --- | --- | --- |
| Deployment | **On-prem / local** | Cloud API | Cloud API | Cloud API |
| Data leaves perimeter to detect? | **No** | Yes | Yes | Yes |
| Cost model | Free (compute only) | Per-unit/char | Per-unit/char | Per-1k chars |
| Entity coverage | Good; extensible | Broad, managed | Very broad (100+ infoTypes) | Broad, managed |
| Image/OCR redaction | Yes (Tesseract) | No (text) | Yes (image redaction API) | No (text) |
| Custom recognizers | Yes (regex/deny-list/logic) | Limited | Yes (custom infoTypes) | Limited |
| Built-in de-identification | Yes (anonymizer ops) | Detection (redaction via extra work) | Yes (de-identify transforms) | Detection + redaction text |
| Best for | Privacy-first, on-prem, tunable | AWS-native pipelines | Large-scale, DLP governance | Azure-native pipelines |

**Trade-off summary:** the cloud services generally offer wider out-of-the-box
entity coverage and managed scaling, but require sending data off-box and incur
per-call cost. Presidio trades some managed convenience for **on-prem privacy,
zero marginal cost, and full control** — the right trade-off when the explicit
goal is *not exposing PII*. A hybrid is possible (Presidio locally, cloud for
harder cases), but that reintroduces exposure and is out of scope here.

> Note: cloud services evolve quickly; treat coverage/pricing specifics as
> directional and verify against current vendor documentation before adopting.

---

## 6. Prompt-engineering approach

Masking changes the input the LLM sees (`John Smith` → `<PERSON>`). Naively this
can cause **context loss** — the model may treat a placeholder as missing data
or an error. The prompts in this project are engineered to prevent that:

1. **Placeholder guidance:** every prompt explains that tokens like `<PERSON>`,
   `<EMAIL>`, `<PHONE>` are *real anonymous entities*, not errors or gaps, and
   must not be commented on.
2. **Context-first instruction:** the model is told to first understand the
   *intent, key issue, who is affected, and urgency*, and to base its output on
   that context rather than the hidden values.
3. **Structured, constrained output:** JSON-only responses with a fixed schema;
   for tickets, enum-constrained fields. Combined with JSON mode
   (`format=json` / `response_format=json_object`) and server-side Pydantic
   validation, this makes outputs reliable and machine-checkable.
4. **Determinism:** `temperature=0` for reproducible comparisons.
5. **Judge prompt (context-preservation framing):** a separate evaluator prompt
   is framed around this project's core question — *did masking preserve the
   context without exposing PII?* It returns `context_preserved` and is told to
   treat a masked analysis as a **success** when it conveys the same essential
   context, and to treat showing real names/identifiers as a *privacy cost, not
   a quality gain*. This avoids the naive bias of preferring the unmasked output
   simply because it contains more literal detail.

This turns masking from a comprehension liability into a non-issue: the model
reasons over context that survives masking.

---

## 7. Experimental results

Local testing (Ollama `qwen2.5-coder:7b`; OpenAI available via config but not
run without a key). These are qualitative development observations, not a formal
benchmark.

### 7.1 Masking accuracy (spot checks)

- **Reliable:** `PERSON`, `EMAIL_ADDRESS`, `PHONE_NUMBER`, `CREDIT_CARD` (valid,
  Luhn-passing), `IP_ADDRESS`, `LOCATION`, `IBAN_CODE`, `URL`.
- **Required a custom recognizer:** `US_SSN` — the built-in `UsSsnRecognizer`
  did **not** detect standard dashed SSNs like `123-45-6789` (verified: zero
  matches), so a custom regex recognizer was added.
- **Intentional non-matches:** invalid card numbers (fail Luhn) are not masked.
- **Over-masking:** `DATE_TIME` is eager (e.g. "peak hours" → `<DATE_TIME>`);
  harmless for the LLM but removable via config.
- **Case-sensitive name detection (observed):** spaCy's NER relies heavily on
  capitalization, so a lowercase name often escapes the `PERSON` recognizer.
  Verified: `"my name is vishal"` → **not masked**, while
  `"my name is Vishal"` → `"my name is <PERSON>"`. Multi-word lowercase names
  (`"john smith"`) are sometimes still caught via surrounding context, but
  single lowercase names commonly slip through. This is a property of the
  underlying NLP model, not of Presidio's configuration, and is a source of
  false negatives for informally-typed text (chat, quick emails).

### 7.2 Masked vs unmasked analysis (central experiment)

Email: *"…I am John Smith (john.smith@acme.com). I am very frustrated that
invoice export has been broken for three days, blocking our month-end close…"*

| Variant | Summary (excerpt) | Sentiment |
| --- | --- | --- |
| Masked   | "`<PERSON>` is frustrated with a broken invoice export blocking month-end close…" | Negative |
| Unmasked | "John Smith is frustrated with a broken invoice export blocking month-end close…" | Negative |

**Finding:** substance and sentiment are **equivalent**; only the identity token
differs. Masking preserved analytical quality. The context-preservation judge
returned `context_preserved: true` and selected the **masked** analysis as best,
concluding it "achieves the goal of full context without exposing PII" — direct
evidence that the context survives masking.

### 7.3 Attachment handling

- Digital PDF → clean pdfplumber extraction (no OCR).
- Scanned/image-only PDF (0 text-layer chars) → recovered by PyMuPDF→Tesseract
  OCR fallback.
- Screenshot → OCR'd, PII masked in text, and a boxed redacted image produced.

---

## 8. Limitations

- **Context loss after masking** — replacing an entity can remove signal (a name
  implying seniority, a location implying region). Mitigated by context-focused
  prompting and a tunable entity list, but not eliminated. Over-masking (eager
  `DATE_TIME`) can also strip useful detail.
- **False positives / negatives in PII detection** — detection is probabilistic.
  False negatives (missed PII) risk leakage; false positives (over-masking
  ordinary numbers/words) risk context loss. There is no guarantee of 100%
  recall. Notable observed false negatives:
  - **Built-in SSN** — the default `UsSsnRecognizer` missed standard dashed
    SSNs (fixed here with a custom recognizer).
  - **Lowercase names** — spaCy NER is capitalization-dependent, so a lowercase
    name such as `vishal` is frequently **not** detected as `PERSON` and
    therefore not masked. Informal, lowercase-typed text is especially at risk.
    Possible mitigations: a stronger/transformer NLP model
    (`en_core_web_trf`), case-normalisation heuristics, or name deny-lists.
- **OCR limitations** — accuracy degrades on low-resolution, noisy, rotated, or
  complex-layout images; handwriting and non-Latin scripts are weak; only *text*
  PII is redacted (no faces/logos/signatures).
- **Attachment handling limitations** — files are processed in memory with a
  per-file size cap; non-PDF/image files are stored but not parsed; no malware
  scanning; encrypted/password-protected PDFs fail; very large PDFs are slow.
- **Model dependency** — output quality, latency, and JSON adherence vary by
  model. Local models are weaker than frontier hosted models; the judge is only
  as good as the local model running it.
- **Performance considerations** — Presidio + spaCy add startup cost; the email
  flow issues 2–4 sequential LLM calls plus a judge call; OCR and image
  redaction add per-request latency. Calls are currently sequential, not
  batched/async.
- **Security scope** — masking reduces but does not guarantee zero PII exposure;
  it is a strong safety net, not a compliance certification.

---

## 9. Future improvements

1. **Reversible pseudonymisation** — map `<PERSON_1>`, `<PERSON_2>` consistently
   and restore real values in the final output after analysis (Presidio supports
   encrypt/decrypt operators).
2. **Confidence-based human-in-the-loop** — flag low-confidence detections for
   review instead of silently masking/among.
3. **Better recall** — add deny-lists, domain recognizers, and tuned thresholds;
   evaluate `en_core_web_trf` (transformer spaCy) for names.
4. **Face/logo/signature redaction** — add a vision model alongside OCR redaction.
5. **Async & batched LLM calls** — run the provider/input matrix concurrently to
   cut latency.
6. **Formal evaluation** — benchmark masking against a labelled PII dataset
   (precision/recall) and compare Presidio vs AWS/Google/Azure quantitatively.
7. **Streaming & larger attachments** — stream uploads to disk; page-limit and
   parallelise PDF OCR.
8. **Audit logging** — record what was masked (types/counts, not values) for
   compliance evidence.

---

## 10. References

- Microsoft Presidio — <https://microsoft.github.io/presidio/>
- Presidio GitHub — <https://github.com/microsoft/presidio>
- spaCy — <https://spacy.io/>
- Tesseract OCR — <https://github.com/tesseract-ocr/tesseract>
- PyMuPDF — <https://pymupdf.readthedocs.io/>
- pdfplumber — <https://github.com/jsvine/pdfplumber>
- Ollama — <https://ollama.com/>
- OpenAI API — <https://platform.openai.com/docs/>
- AWS Comprehend PII — <https://docs.aws.amazon.com/comprehend/latest/dg/how-pii.html>
- Google Cloud DLP — <https://cloud.google.com/dlp/docs>
- Azure AI Language PII detection — <https://learn.microsoft.com/azure/ai-services/language-service/personally-identifiable-information/overview>
- GDPR — <https://gdpr.eu/> · HIPAA — <https://www.hhs.gov/hipaa/>
