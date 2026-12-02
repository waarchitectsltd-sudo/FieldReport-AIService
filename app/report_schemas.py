"""
Contract for report generation: the reviewed walk in, a PDF out.

By this point the issues have been through capture, batch cleanup, and human review, so the
fields here are the final, architect-approved versions — not raw notes. The report builder
just lays them out; it makes no further AI calls and no judgments.
"""

from typing import List, Optional
from pydantic import BaseModel, Field


class ReportHeader(BaseModel):
    project_name: str = Field(..., max_length=200)
    project_number: str = Field("", max_length=50)
    location: str = Field("", max_length=200)
    client: str = Field("", max_length=200)
    firm: str = Field("WA Architects Ltd.", max_length=200)
    report_author: str = Field("", max_length=120)
    visit_type: str = Field("Site Review", max_length=120)
    visit_date: str = Field("", max_length=40)
    weather: str = Field("", max_length=300)
    site_conditions: str = Field("", max_length=300)
    personnel: List[str] = Field(default_factory=list)


class ReportIssue(BaseModel):
    """One reviewed issue, as it will appear in the report."""

    description: str = Field(..., max_length=4000)
    severity: str = Field("Normal", max_length=40)
    category: str = Field("Deficiency", max_length=60)
    location: Optional[str] = Field(None, max_length=200)
    action: Optional[str] = Field(None, max_length=1000)
    compliant: Optional[bool] = Field(None)
    photos: List[str] = Field(
        default_factory=list,
        description="Up to a few photos as data URLs (data:image/jpeg;base64,...), already compressed by the client.",
        max_length=5,
    )


class ReportRequest(BaseModel):
    header: ReportHeader
    narrative: str = Field("", max_length=5000, description="Opening observations & notes section.")
    issues: List[ReportIssue] = Field(default_factory=list)
    recommendations: str = Field("", max_length=5000, description="Closing recommendations section.")
