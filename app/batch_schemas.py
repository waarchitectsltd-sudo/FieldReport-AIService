"""
Batch contract: a whole walk's worth of raw issues in, cleaned+classified results out.

This is what the real flow uses. On site the architect captures raw issues fast; when they
finish, the app sends the whole list here in one request and gets back the processed set to
review.

The critical design choice is per-issue isolation. A walk might have twenty issues; if one
fails (a garbled note, a transient API blip), the other nineteen must still come back. So the
response is a list of per-issue results, each marked ok or failed, never an all-or-nothing.
Each result carries the client's own id so the app can match results to the list it sent.
"""

from typing import List, Optional
from pydantic import BaseModel, Field

from .schemas import ProcessIssueResponse


class RawIssue(BaseModel):
    """One captured issue, as the app holds it before any AI runs."""

    client_id: str = Field(
        ...,
        description="The app's own id for this issue, echoed back so results can be matched to the list.",
    )
    raw_text: str = Field(..., min_length=1, max_length=4000)
    location_hint: Optional[str] = Field(None, max_length=200)


class BatchProcessRequest(BaseModel):
    issues: List[RawIssue] = Field(..., min_length=1, max_length=100)
    project_context: Optional[str] = Field(None, max_length=500)


class IssueResult(BaseModel):
    """One issue's outcome. Exactly one of `result` or `error` is set."""

    client_id: str
    status: str = Field(..., description='"ok" or "failed".')
    result: Optional[ProcessIssueResponse] = Field(
        None, description="The cleaned/classified issue, when status is ok."
    )
    error: Optional[str] = Field(
        None, description="Why it failed, when status is failed. The app keeps the raw text and can retry."
    )


class BatchProcessResponse(BaseModel):
    results: List[IssueResult]
    processed: int = Field(..., description="How many succeeded.")
    failed: int = Field(..., description="How many failed; the app should surface these for retry.")
