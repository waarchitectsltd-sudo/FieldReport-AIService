"""
The request/response contract for the per-issue AI step.

This is the one AI interaction the whole product leans on: an architect speaks or
types a rough note about one problem on site, and the service returns it as clean
report language with a suggested severity. Keeping the contract strict and typed
here means the mobile app, the tests, and the model all agree on exactly one shape.
"""

from enum import Enum
from typing import Optional
from pydantic import BaseModel, Field, field_validator


class Severity(str, Enum):
    URGENT = "Urgent"            # life-safety, or must be fixed before the next visit
    HIGH = "High"               # significant; correct soon
    NORMAL = "Normal"           # standard item to track
    INFORMATIONAL = "Informational"  # noted, no action


class Category(str, Enum):
    DEFICIENCY = "Deficiency"            # defective / non-conforming work
    WORK_IN_PROGRESS = "Work in Progress"  # incomplete but proceeding acceptably
    CONFORMING = "Conforming Work"       # observed correct per documents
    COORDINATION = "Coordination Issue"  # needs an RFI or inter-trade resolution


class ProcessIssueRequest(BaseModel):
    """What the app sends for one captured issue."""

    raw_text: str = Field(
        ...,
        min_length=1,
        max_length=4000,
        description="The transcribed voice note or typed text for this one issue, as captured.",
    )
    location_hint: Optional[str] = Field(
        None,
        max_length=200,
        description="Where on site, if the app already knows it (e.g. 'Unit 304 - West wall'). Helps phrasing.",
    )
    project_context: Optional[str] = Field(
        None,
        max_length=500,
        description="Optional short project context (type of building, phase) to steer terminology.",
    )

    @field_validator("raw_text")
    @classmethod
    def not_just_whitespace(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("raw_text cannot be empty or whitespace only.")
        return v.strip()


class ProcessIssueResponse(BaseModel):
    """What the service returns. Every field is a suggestion the architect can override."""

    description: str = Field(
        ...,
        description="The issue rewritten in objective, professional report language.",
    )
    suggested_severity: Severity = Field(
        ...,
        description="Proposed severity. Editable by the person.",
    )
    severity_rationale: str = Field(
        ...,
        description="One short sentence explaining why that severity, so the person can judge the call.",
    )
    suggested_category: Category = Field(
        ...,
        description="Proposed category. Editable by the person.",
    )
    suggested_action: Optional[str] = Field(
        None,
        description="A recommended corrective action if one is clearly implied, else null.",
    )
    needs_review: bool = Field(
        False,
        description="True when the input was too vague to process confidently; the app should flag it.",
    )


class ErrorResponse(BaseModel):
    error: str
    detail: Optional[str] = None
