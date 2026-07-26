"""Service layer for the Ticket Analyzer.

Each service owns one responsibility and is independently testable:

* :mod:`validation_service`      - reject empty / trivial tickets early
* :mod:`image_validation_service`- reject image uploads before any AI processing
* :mod:`pdf_extraction_service`  - extract text from PDF attachments
* :mod:`pii_masking_service`     - mask PII with Microsoft Presidio
* :mod:`prompt_service`          - build the classification prompt
* :mod:`ollama_service`          - talk to the local Ollama LLM
* :mod:`ticket_service`          - orchestrate the full pipeline
"""
