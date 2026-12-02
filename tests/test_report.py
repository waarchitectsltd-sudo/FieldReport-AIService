"""
Tests for PDF report generation. No AI, no network — WeasyPrint runs locally.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient

from app.main import app, get_client
from app.report_builder import build_pdf
from app.report_schemas import ReportRequest, ReportHeader, ReportIssue


class _NoopClient:
    """Stub LLM client for report tests. Polish returns originals if ever called;
    with empty prose fields it isn't called at all."""
    def create_message(self, **kwargs):
        class B:
            type = "tool_use"
            input = {"weather": "", "site_conditions": "", "narrative": "", "recommendations": ""}
        class R:
            content = [B()]
        return R()


def _sample():
    return ReportRequest(
        header=ReportHeader(
            project_name="Test Project", project_number="2024-001",
            report_author="A. Architect", visit_type="Site Review No. 3",
            visit_date="2026-10-27", weather="Clear", personnel=["Jo — Super"],
        ),
        narrative="General notes.",
        issues=[
            ReportIssue(description="Loose guardrail.", severity="Urgent", category="Deficiency",
                        location="Stair", action="Fix it", compliant=False),
            ReportIssue(description="Paint uneven.", severity="Informational", category="Conforming Work"),
        ],
        recommendations="Follow up next week.",
    )


def test_build_pdf_is_valid():
    pdf = build_pdf(_sample())
    assert pdf[:5] == b"%PDF-"
    assert len(pdf) > 1000


def test_build_pdf_handles_special_chars():
    # ReportLab's mini-markup would choke on raw <, >, & — the builder must escape them.
    req = _sample()
    req.issues[0].description = "Bad <script> & odd chars é ½ \" '"
    pdf = build_pdf(req)  # must not raise
    assert pdf[:5] == b"%PDF-"


def test_empty_issues_still_builds():
    req = _sample()
    req.issues = []
    pdf = build_pdf(req)
    assert pdf[:5] == b"%PDF-"


def test_all_severities_build():
    req = _sample()
    req.issues = [
        ReportIssue(description="a", severity=s, category="Deficiency")
        for s in ["Urgent", "High", "Normal", "Informational"]
    ]
    pdf = build_pdf(req)
    assert pdf[:5] == b"%PDF-"


# --- endpoint ---
def test_report_endpoint_returns_pdf():
    app.dependency_overrides[get_client] = lambda: _NoopClient()
    try:
        c = TestClient(app)
        r = c.post("/report", json={
            "header": {"project_name": "Demo", "visit_type": "Review 1"},
            "issues": [{"description": "x", "severity": "Normal", "category": "Deficiency"}],
        })
        assert r.status_code == 200
        assert r.headers["content-type"] == "application/pdf"
        assert "attachment" in r.headers.get("content-disposition", "")
        assert r.content[:5] == b"%PDF-"
    finally:
        app.dependency_overrides.clear()


def test_report_endpoint_validation():
    app.dependency_overrides[get_client] = lambda: _NoopClient()
    try:
        c = TestClient(app)
        r = c.post("/report", json={"issues": []})  # missing required header
        assert r.status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_report_endpoint_polishes_prose():
    # with prose present, the (stubbed) polish runs and the report still generates
    app.dependency_overrides[get_client] = lambda: _NoopClient()
    try:
        c = TestClient(app)
        r = c.post("/report", json={
            "header": {"project_name": "Demo", "visit_type": "Review 1", "weather": "rainy n cold"},
            "narrative": "walked lvl 3",
            "issues": [{"description": "x", "severity": "Normal", "category": "Deficiency"}],
        })
        assert r.status_code == 200
        assert r.content[:5] == b"%PDF-"
    finally:
        app.dependency_overrides.clear()


def test_pdf_with_photos():
    # a tiny valid 1x1 JPEG as a data URL
    import base64, io
    from reportlab.lib.utils import ImageReader
    try:
        from PIL import Image as PILImage
        b = io.BytesIO(); PILImage.new("RGB", (120, 90), (100, 110, 120)).save(b, "JPEG")
        data_url = "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()
    except ImportError:
        return  # PIL not present; skip quietly
    req = _sample()
    req.issues[0].photos = [data_url, data_url]
    pdf = build_pdf(req)
    assert pdf[:5] == b"%PDF-"
    assert len(pdf) > 2000  # photos add bytes


def test_bad_photo_is_skipped_not_fatal():
    req = _sample()
    req.issues[0].photos = ["data:image/jpeg;base64,not-valid-base64!!!", "garbage"]
    pdf = build_pdf(req)  # must not raise; bad photos are simply skipped
    assert pdf[:5] == b"%PDF-"
