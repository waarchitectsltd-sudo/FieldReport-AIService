"""
Batch core: process a whole walk's issues, concurrently, with per-issue isolation.

Reuses the single-issue processor unchanged — the piece already proven and tested. This
layer only adds fan-out and failure isolation. Each issue runs in its own thread (the
Anthropic SDK call is blocking, so threads give real concurrency); a failure in one is
captured as that issue's error and never touches the others.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from .batch_schemas import (
    BatchProcessRequest,
    BatchProcessResponse,
    IssueResult,
)
from .processor import LLMClient, ProcessingError, process_issue
from .schemas import ProcessIssueRequest

# Cap concurrency so a big walk doesn't fire 100 simultaneous API calls and hit rate limits.
MAX_CONCURRENCY = 8


def _process_one(raw, project_context, client) -> IssueResult:
    try:
        req = ProcessIssueRequest(
            raw_text=raw.raw_text,
            location_hint=raw.location_hint,
            project_context=project_context,
        )
        result = process_issue(req, client)
        return IssueResult(client_id=raw.client_id, status="ok", result=result)
    except (ProcessingError, ValueError) as e:
        # ValueError covers schema validation on the raw text; ProcessingError covers the model.
        return IssueResult(client_id=raw.client_id, status="failed", error=str(e))
    except Exception as e:  # never let one issue's unexpected error sink the batch
        return IssueResult(client_id=raw.client_id, status="failed", error=f"Unexpected error: {e}")


def process_batch(req: BatchProcessRequest, client: LLMClient) -> BatchProcessResponse:
    """Process every issue in the request, concurrently, preserving input order in the output."""
    workers = min(MAX_CONCURRENCY, len(req.issues))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(
            pool.map(lambda raw: _process_one(raw, req.project_context, client), req.issues)
        )

    processed = sum(1 for r in results if r.status == "ok")
    failed = len(results) - processed
    return BatchProcessResponse(results=results, processed=processed, failed=failed)
