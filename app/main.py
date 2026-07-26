"""FastAPI application entry point.

Run with:  ``uvicorn app.main:app --reload``
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router
from app.config import get_settings
from app.dependencies import get_storage_service, warm_up
from app.exceptions import TicketAnalyzerError
from app.logging_config import configure_logging, get_logger

settings = get_settings()
configure_logging(settings.log_level)
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Warm up heavy singletons (Presidio) before serving traffic."""
    logger.info("Starting %s ...", settings.app_name)
    logger.info("Configured Ollama model: %s", settings.ollama_model)
    warm_up()
    logger.info("Startup complete; ready to serve requests.")
    yield
    logger.info("Shutting down %s.", settings.app_name)


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description=(
        "Classifies enterprise support tickets while guaranteeing that no PII "
        "is ever sent to the LLM. Text is validated, PDF attachments are "
        "extracted, images are rejected, and all content is masked with "
        "Microsoft Presidio before classification by Ollama."
    ),
    lifespan=lifespan,
)


@app.exception_handler(TicketAnalyzerError)
async def handle_domain_error(
    request: Request, exc: TicketAnalyzerError
) -> JSONResponse:
    """Translate domain exceptions into consistent JSON error responses."""
    logger.warning(
        "%s -> %d: %s", type(exc).__name__, exc.status_code, exc.message
    )
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.message, "error": type(exc).__name__},
    )


app.include_router(router)

# --- Frontend -----------------------------------------------------------------
_STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@app.get("/", tags=["ui"], include_in_schema=False)
def index() -> FileResponse:
    """Serve the ticket-analyzer web UI."""
    return FileResponse(_STATIC_DIR / "index.html")


@app.get("/email", tags=["ui"], include_in_schema=False)
def email_ui() -> FileResponse:
    """Serve the email-analyzer web UI."""
    return FileResponse(_STATIC_DIR / "email.html")


@app.get("/info", tags=["system"], summary="Service metadata")
def info() -> dict[str, str]:
    """Return service metadata and a pointer to the docs."""
    return {
        "service": settings.app_name,
        "docs": "/docs",
        "analyze_endpoint": "POST /analyze",
    }


# Expose static assets (kept last so they never shadow the API routes above).
if _STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")

# Serve saved uploads so the UI can display raw images / PDFs.
_UPLOADS_DIR = get_storage_service().directory
app.mount("/uploads", StaticFiles(directory=_UPLOADS_DIR), name="uploads")
