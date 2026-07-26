# Microsoft Presidio — How it Works & How We Use It

This document explains **Microsoft Presidio** — what it is, how it works
internally, how to use it — and then shows exactly **how this project uses it**
to keep PII away from the LLM.

- [1. What is Presidio?](#1-what-is-presidio)
- [2. The three engines](#2-the-three-engines)
- [3. How detection works internally](#3-how-detection-works-internally)
- [4. How anonymization works internally](#4-how-anonymization-works-internally)
- [5. How image redaction works](#5-how-image-redaction-works)
- [6. Using Presidio (standalone examples)](#6-using-presidio-standalone-examples)
- [7. How THIS project uses Presidio](#7-how-this-project-uses-presidio)
- [8. The PII workflow in this project](#8-the-pii-workflow-in-this-project)
- [9. Limitations & gotchas](#9-limitations--gotchas)
- [10. References](#10-references)

---

## 1. What is Presidio?

**Presidio** (Latin for "protection") is an open-source framework from Microsoft
for **detecting and de-identifying PII** (Personally Identifiable Information) in
text and images. It answers two questions:

1. **Where is the PII?** — "there is a person name at characters 8–18, an email
   at 25–42, …"
2. **What do we do with it?** — replace it, redact it, hash it, encrypt it, etc.

It is **not** a single machine-learning model. It is an orchestration layer that
combines:

- an **NLP model** (spaCy by default) for entities like names and locations,
- **regex/pattern recognizers** for structured data (emails, cards, IBANs, …),
- **checksum/validation logic** (e.g. Luhn for credit cards),
- **context words** that boost confidence,

…and then de-identifies what it found using configurable **operators**.

Because it's a framework, everything is pluggable: you can add your own
recognizers, swap the NLP engine, change thresholds, and define custom
replacement logic. This project leans heavily on that extensibility.

---

## 2. The three engines

Presidio ships as separate packages, each a Python "engine":

| Package | Engine | Responsibility |
| --- | --- | --- |
| `presidio-analyzer` | `AnalyzerEngine` | **Find** PII → returns a list of `RecognizerResult` (entity type, start, end, score). |
| `presidio-anonymizer` | `AnonymizerEngine` | **De-identify** found PII → applies operators (replace/redact/hash/…). |
| `presidio-image-redactor` | `ImageRedactorEngine` | **Redact PII on images** → OCR + analyze + draw boxes over PII. |

The analyzer only *locates* PII; it never changes the text. The anonymizer takes
the analyzer's results and produces the sanitized output. They are deliberately
decoupled so you can inspect, filter, or adjust detections before anonymizing.

---

## 3. How detection works internally

When you call `analyzer.analyze(text=..., language="en")`, this happens:

```
                 ┌──────────────────────────────────────────────┐
   raw text ───► │ 1. NLP engine (spaCy)                         │
                 │    tokenize, lemmatize, run NER               │
                 │    → PERSON, LOCATION, DATE_TIME, NRP, …      │
                 └───────────────┬──────────────────────────────┘
                                 ▼
                 ┌──────────────────────────────────────────────┐
   NlpArtifacts► │ 2. RecognizerRegistry                         │
   (tokens,      │    run every recognizer that supports the     │
    lemmas,      │    language & requested entities:             │
    NER results) │    • PatternRecognizer (regex + validation)   │
                 │    • the spaCy NER results (SpacyRecognizer)   │
                 │    • custom recognizers you registered        │
                 └───────────────┬──────────────────────────────┘
                                 ▼
                 ┌──────────────────────────────────────────────┐
                 │ 3. Context enhancement                        │
                 │    if context words (e.g. "ssn", "card") are  │
                 │    near a match, raise its score              │
                 └───────────────┬──────────────────────────────┘
                                 ▼
                 ┌──────────────────────────────────────────────┐
                 │ 4. Score filtering + overlap resolution       │
                 │    drop results below score_threshold;        │
                 │    when spans overlap, keep the best          │
                 └───────────────┬──────────────────────────────┘
                                 ▼
             list[RecognizerResult]  e.g.
             [ {entity: EMAIL_ADDRESS, start: 25, end: 42, score: 1.0}, … ]
```

### The building blocks

- **NLP engine (spaCy):** provides tokenization and Named Entity Recognition.
  Model quality matters a lot for names/locations — `en_core_web_lg` is far
  better than `en_core_web_sm`. This is why this project installs the large
  model.
- **Recognizers:** each is a class that knows how to find one or more entity
  types. Two important kinds:
  - `PatternRecognizer` — one or more regex **patterns**, each with a name and a
    **score** (0–1). Optionally has a **validation** method (e.g. `CreditCard`
    runs the Luhn algorithm) and **context** words.
  - `SpacyRecognizer` — turns the spaCy NER labels into Presidio results.
- **`RecognizerResult`:** the unit of a detection — `entity_type`, `start`,
  `end`, and `score`.
- **Score & threshold:** every detection has a confidence score. Regex matches
  have fixed scores; context words add a bonus. `score_threshold` filters out
  anything too weak. Lower threshold = catch more but risk false positives.
- **Context enhancement:** the `LemmaContextAwareEnhancer` looks for configured
  context words near a low-confidence match and bumps its score. This is why a
  bare number scores higher when the word "SSN" sits next to it.
- **Overlap resolution:** if two recognizers flag overlapping spans, Presidio
  keeps the highest-scoring, non-overlapping set.

The output is purely *positional metadata* — a list of "there is a `<type>` from
char X to char Y with confidence Z." The text is untouched at this stage.

---

## 4. How anonymization works internally

You pass the original text **and** the analyzer results to the anonymizer,
together with a set of **operators**:

```python
anonymizer.anonymize(
    text=text,
    analyzer_results=results,
    operators={
        "EMAIL_ADDRESS": OperatorConfig("replace", {"new_value": "<EMAIL>"}),
        "DEFAULT":       OperatorConfig("replace", {"new_value": "<REDACTED>"}),
    },
)
```

An **operator** decides *how* each detected span is transformed. Built-in
operators include:

| Operator | Effect | Example |
| --- | --- | --- |
| `replace` | swap for a fixed string | `John` → `<PERSON>` |
| `redact` | delete the span entirely | `John` → `` |
| `mask` | replace N chars with a symbol | `4111...` → `****...1111` |
| `hash` | replace with a hash | `John` → `a1b2c3…` |
| `encrypt` | reversible AES encryption | `John` → `ZW5j…` |

The anonymizer walks the spans **from the end of the string backwards** (so
replacing one span doesn't shift the indexes of the others), applies the chosen
operator to each, and returns the new string. A `DEFAULT` operator handles any
entity type you didn't map explicitly.

This project uses only the `replace` operator, mapping each entity type to a
friendly placeholder token (`<PERSON>`, `<EMAIL>`, …) so the LLM still sees the
*shape* of the message without the sensitive values.

---

## 5. How image redaction works

`presidio-image-redactor` extends the same idea to images (screenshots, scans):

```
   image ─► OCR (Tesseract) ─► text + bounding boxes per word
                                     │
                                     ▼
                   AnalyzerEngine.analyze(text)  ← the SAME analyzer
                                     │
                                     ▼
                 map PII spans back to pixel boxes
                                     │
                                     ▼
             draw filled rectangles over PII → redacted image
```

The key is that its `ImageAnalyzerEngine` can wrap an existing `AnalyzerEngine`,
so **image redaction obeys the exact same detection config as text masking** —
same recognizers, same custom rules, same threshold. It boxes out *text* PII; it
does not blur faces or logos (that needs a separate vision model).

---

## 6. Using Presidio (standalone examples)

Minimal text masking:

```python
from presidio_analyzer import AnalyzerEngine
from presidio_anonymizer import AnonymizerEngine

analyzer = AnalyzerEngine()          # builds spaCy NLP + default recognizers
anonymizer = AnonymizerEngine()

text = "Call John at john@acme.com or +1 415-555-1234."
results = analyzer.analyze(text=text, language="en")
print(anonymizer.anonymize(text=text, analyzer_results=results).text)
# Call <PERSON> at <EMAIL_ADDRESS> or <PHONE_NUMBER>.
```

Adding a custom recognizer (regex + context):

```python
from presidio_analyzer import Pattern, PatternRecognizer

ssn = PatternRecognizer(
    supported_entity="US_SSN",
    patterns=[Pattern(name="ssn", regex=r"\b\d{3}-\d{2}-\d{4}\b", score=0.85)],
    context=["ssn", "social", "security"],
)
analyzer.registry.add_recognizer(ssn)
```

Custom placeholder via an operator:

```python
from presidio_anonymizer.entities import OperatorConfig

anonymizer.anonymize(
    text=text,
    analyzer_results=results,
    operators={"US_SSN": OperatorConfig("replace", {"new_value": "<SSN>"})},
)
```

---

## 7. How THIS project uses Presidio

All Presidio usage is encapsulated in one service:
[`app/services/pii_masking_service.py`](app/services/pii_masking_service.py).
It is built once at startup (the engines are heavy) and reused for every
request.

### Config is data, not code — [`pii_patterns.json`](pii_patterns.json)

What gets masked is driven entirely by an editable JSON file, so you can change
behaviour without touching Python. It has three parts:

```jsonc
{
  "score_threshold": 0.3,          // global confidence filter

  "entities": {                    // entity type -> placeholder token
    "PERSON": "<PERSON>",
    "EMAIL_ADDRESS": "<EMAIL>",
    "US_SSN": "<SSN>"
  },

  "custom_recognizers": [          // your regex rules, added to the registry
    {
      "entity": "US_SSN",
      "patterns": [{ "name": "ssn-dashed", "regex": "\\b\\d{3}-\\d{2}-\\d{4}\\b", "score": 0.85 }],
      "context": ["ssn", "social", "security"]
    }
  ]
}
```

At startup the service:

1. **Loads the JSON** (falls back to safe built-in defaults if it's missing or
   invalid, so the app always starts).
2. Builds the **`entities` list** (what to detect) and the **placeholder map**
   (what to replace each with).
3. Registers each **custom recognizer** as a `PatternRecognizer` on the
   analyzer's registry — including a strong SSN rule and examples for Indian PAN,
   Aadhaar, and API keys.
4. Pre-builds one `replace` **operator** per entity, plus a `DEFAULT`.
5. Lazily builds the **image redactor** (wrapping the same analyzer) on first
   image use.

Two public methods:

- `mask(text) -> str` — analyzer (with our entities + threshold) → anonymizer
  (with our placeholder operators) → masked string.
- `redact_image(bytes) -> bytes | None` — OCR + redact an image using the same
  configured analyzer; best-effort (returns `None` on failure).

### Why the JSON approach

- **Add a mask:** add an `entities` line + a `custom_recognizers` rule.
- **Stop masking something:** delete its `entities` line (e.g. drop `DATE_TIME`
  if it's too eager).
- **Tune aggressiveness:** raise/lower `score_threshold`.
- **Strengthen a weak built-in** (like SSN): add a higher-score custom rule for
  the same entity.

No redeploy of code — just edit the file and restart.

---

## 8. The PII workflow in this project

Masking is one stage in a larger pipeline. Both the **ticket** (`/analyze`) and
**email** (`/analyze-email`) flows share it via
[`AttachmentProcessor`](app/services/attachment_service.py):

```
  user input (text + optional PDF/image files)
        │
        ▼
  1. Save attachments to uploads/
        │
        ▼
  2. Extract text        ── PDF: pdfplumber (+ OCR fallback for scanned pages)
        │                  └ image: Tesseract OCR   (+ produce a redacted image)
        ▼
  3. Combine ticket/email text + all extracted text
        │
        ▼
  4. Validate (reject greetings / too-short input)
        │
        ▼
  5. ► PRESIDIO MASKING ◄  mask(combined_text) → masked_text
        │                   (each attachment's text is also masked for display)
        ▼
  6. Send ONLY masked_text to the LLM (Ollama)
```

Where Presidio appears:

- **Text masking (step 5):** the combined text is masked before it is ever sent
  to the model. For tickets, **only** the masked text reaches the LLM.
- **Per-attachment masking:** each file's extracted text is masked separately so
  the UI can show *raw vs masked* side by side.
- **Image redaction (step 2):** every uploaded image also gets a redacted copy
  (PII boxed out) so the stored/displayed image doesn't leak PII visually.

### The email flow's masked-vs-unmasked comparison

The email analyzer makes **two** LLM calls — one on the masked text and one on
the raw text — to *demonstrate* what masking does:

```
  masked_text  ─► LLM ─► summary: "<PERSON> is frustrated with a broken export…"
  raw_text     ─► LLM ─► summary: "John Smith is frustrated with a broken export…"
```

> ⚠️ The unmasked call deliberately sends real PII to the model. It's safe here
> only because Ollama runs **locally** — nothing leaves the machine. Never do
> this against a hosted/remote model.

This side-by-side is the clearest illustration of Presidio's value: identical
analysis quality, with the identity removed.

---

## 9. Limitations & gotchas

Things we hit while building this (worth knowing):

- **Credit cards are Luhn-validated.** Presidio's `CreditCardRecognizer` runs a
  checksum, so an *invalid* number like `4121 1111 1111 1111` is intentionally
  **not** masked. Use a valid test number such as `4111 1111 1111 1111`.
- **SSN detection is weak out of the box.** Bare `123-45-6789` often scores below
  threshold. We fixed this with a custom recognizer in `pii_patterns.json`.
- **`DATE_TIME` is eager.** It can mask phrases like "peak hours." Over-masking
  is safe for the LLM, but you can remove `DATE_TIME` from `entities` if you
  want dates preserved.
- **Names/locations depend on the spaCy model.** Install `en_core_web_lg` for
  good recall; `en_core_web_sm` misses more.
- **OCR quality drives image results.** Low-resolution or noisy images produce
  garbled text, which weakens both extraction and redaction. Crisp screenshots
  and scans work best.
- **The engines are heavy to build.** spaCy + recognizers take a moment to load,
  so we construct the service **once** at startup and reuse it.
- **Detection is probabilistic, not a guarantee.** Presidio dramatically reduces
  PII exposure but cannot promise 100% recall. Treat it as a strong safety net,
  not an absolute one.

---

## 10. References

- Presidio docs: <https://microsoft.github.io/presidio/>
- Analyzer: <https://microsoft.github.io/presidio/analyzer/>
- Anonymizer: <https://microsoft.github.io/presidio/anonymizer/>
- Image redactor: <https://microsoft.github.io/presidio/image-redactor/>
- Supported entities: <https://microsoft.github.io/presidio/supported_entities/>
- Custom recognizers: <https://microsoft.github.io/presidio/analyzer/adding_recognizers/>
- GitHub: <https://github.com/microsoft/presidio>
