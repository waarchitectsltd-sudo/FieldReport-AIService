"""
The HTTP service. One real endpoint for now: POST /issues/process.

The app holds a single LLM client, created once at startup. In production that's the
Anthropic adapter; in tests it's overridden with a stub via dependency injection, so
the endpoint is exercised end to end without a network call.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

import re

from fastapi import Depends, FastAPI, File, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response

from .batch_processor import process_batch
from .batch_schemas import BatchProcessRequest, BatchProcessResponse
from .polish import polish_fields
from .processor import LLMClient, ProcessingError, process_issue
from .report_builder import build_pdf
from .report_schemas import ReportRequest
from .schemas import ErrorResponse, ProcessIssueRequest, ProcessIssueResponse
from .transcription import TranscriptionClient, TranscriptionError, transcribe_audio

STATIC_DIR = Path(__file__).parent / "static"

logger = logging.getLogger("field-report-ai")

app = FastAPI(
    title="Field Report AI — Issue Processor",
    version="0.1.0",
    description="Turns one captured field note into a clean report entry with a suggested severity.",
)

# The mobile app will call this from the device; lock the origins down in production.
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.environ.get("ALLOWED_ORIGINS", "*").split(","),
    allow_methods=["POST", "GET"],
    allow_headers=["*"],
)

# --- client wiring -----------------------------------------------------------
# Created lazily and cached, so importing the app (as tests do) never requires a key.
_client_cache: dict[str, LLMClient] = {}


def get_client() -> LLMClient:
    """FastAPI dependency. Overridden in tests via app.dependency_overrides."""
    if "client" not in _client_cache:
        from .anthropic_client import AnthropicAdapter

        _client_cache["client"] = AnthropicAdapter()
    return _client_cache["client"]


def get_transcriber() -> TranscriptionClient:
    """FastAPI dependency for transcription. Overridden in tests."""
    if "transcriber" not in _client_cache:
        from .whisper_client import WhisperAdapter

        _client_cache["transcriber"] = WhisperAdapter()
    return _client_cache["transcriber"]


# --- routes ------------------------------------------------------------------
@app.get("/")
def demo_page():
    """Serves the local capture demo page (same origin as the API, so no CORS)."""
    index = STATIC_DIR / "index.html"
    if index.exists():
        return FileResponse(index)
    return JSONResponse({"service": "Field Report AI issue processor", "docs": "/docs"})


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "has_api_key": bool(os.environ.get("ANTHROPIC_API_KEY")),
        "has_transcription_key": bool(os.environ.get("OPENAI_API_KEY")),
    }


@app.post("/transcribe", responses={422: {"model": ErrorResponse}, 502: {"model": ErrorResponse}})
async def transcribe(
    audio: UploadFile = File(...),
    transcriber: TranscriptionClient = Depends(get_transcriber),
):
    """Transcribe one uploaded audio note to text, ready to feed into /issues/process."""
    data = await audio.read()
    try:
        text = transcribe_audio(
            data, audio.filename or "audio.webm", audio.content_type or "", transcriber
        )
        return {"text": text}
    except TranscriptionError as e:
        logger.warning("Transcription failed: %s", e)
        return JSONResponse(
            status_code=502,
            content=ErrorResponse(error="transcription_failed", detail=str(e)).model_dump(),
        )


@app.post(
    "/issues/process",
    response_model=ProcessIssueResponse,
    responses={422: {"model": ErrorResponse}, 502: {"model": ErrorResponse}},
)
def process(req: ProcessIssueRequest, client: LLMClient = Depends(get_client)):
    """Process one captured issue into a clean report entry. (Used for quick checks; the
    real flow batches at the end of the walk via /issues/process-batch.)"""
    try:
        return process_issue(req, client)
    except ProcessingError as e:
        logger.warning("Issue processing failed: %s", e)
        # 502: the upstream model failed or returned something unusable. The app should
        # let the architect keep their raw text and retry, never lose the capture.
        return JSONResponse(
            status_code=502,
            content=ErrorResponse(error="processing_failed", detail=str(e)).model_dump(),
        )


@app.post("/issues/process-batch", response_model=BatchProcessResponse)
def process_all(req: BatchProcessRequest, client: LLMClient = Depends(get_client)):
    """Process a whole walk's captured issues in one pass. Per-issue isolation: each result
    is marked ok or failed, so one bad note never sinks the rest. This is what the app calls
    when the architect finishes capturing and moves to Review."""
    return process_batch(req, client)


@app.post("/report", responses={422: {"model": ErrorResponse}, 500: {"model": ErrorResponse}})
def report(req: ReportRequest, client: LLMClient = Depends(get_client)):
    """Generate the branded PDF from the reviewed walk. Before laying it out, the prose fields
    (weather, site conditions, narrative, recommendations) get a light AI polish so loosely
    written notes read professionally. Polish is best-effort: if it fails, the original text is
    used and the report still generates."""
    try:
        # tidy the prose fields; falls back to originals on any failure
        w, sc, narr, recs = polish_fields(
            req.header.weather, req.header.site_conditions,
            req.narrative, req.recommendations, client,
        )
        req.header.weather = w
        req.header.site_conditions = sc
        req.narrative = narr
        req.recommendations = recs

        pdf = build_pdf(req)
    except Exception as e:
        logger.error("Report generation failed: %s", e)
        return JSONResponse(
            status_code=500,
            content=ErrorResponse(error="report_failed", detail=str(e)).model_dump(),
        )
    # a safe, descriptive filename from the project + visit
    base = f"{req.header.project_name}_{req.header.visit_type}".strip() or "field_report"
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("_") or "field_report"
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{safe}.pdf"'},
    )
