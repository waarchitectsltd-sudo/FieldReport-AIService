"""
Tests for the per-issue core and the HTTP endpoint, using a stubbed LLM client.
No network, no API key. These prove the logic and the contract, not the model's taste
(that's what the gold-report eval harness is for).
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from fastapi.testclient import TestClient

from app.main import app, get_client
from app.processor import ProcessingError, process_issue
from app.schemas import ProcessIssueRequest, Severity, Category


# --- stub client -------------------------------------------------------------
class _Block:
    type = "tool_use"
    name = "report_issue"

    def __init__(self, data):
        self.input = data


class _Resp:
    def __init__(self, data):
        self.content = [_Block(data)]


class StubClient:
    """Returns whatever tool-input dict it was given, or raises to simulate failure."""

    def __init__(self, data=None, raise_exc=None):
        self._data = data
        self._raise = raise_exc

    def create_message(self, **kwargs):
        if self._raise:
            raise self._raise
        return _Resp(self._data)


GOOD_OUTPUT = {
    "description": "Guardrail at the north stair second landing remains loose. Outstanding safety item to be corrected prior to the next visit.",
    "suggested_severity": "Urgent",
    "severity_rationale": "A loose guardrail is a fall hazard, making it a life-safety item.",
    "suggested_category": "Deficiency",
    "suggested_action": "GC to secure the guardrail before the next site visit.",
    "needs_review": False,
}


# --- core tests --------------------------------------------------------------
def test_happy_path():
    req = ProcessIssueRequest(raw_text="the guardrail on the north stair is still loose, that's a safety thing")
    out = process_issue(req, StubClient(GOOD_OUTPUT))
    assert out.suggested_severity is Severity.URGENT
    assert out.suggested_category is Category.DEFICIENCY
    assert "guardrail" in out.description.lower()
    assert out.needs_review is False
    assert out.suggested_action is not None


def test_vague_note_flagged_for_review():
    vague = dict(GOOD_OUTPUT)
    vague.update({
        "description": "An unspecified concern was noted; details were not clear from the note.",
        "suggested_severity": "Normal",
        "severity_rationale": "Insufficient detail to assess; kept conservative pending review.",
        "suggested_action": None,
        "needs_review": True,
    })
    req = ProcessIssueRequest(raw_text="something's off in here")
    out = process_issue(req, StubClient(vague))
    assert out.needs_review is True
    assert out.suggested_action is None


def test_malformed_model_output_raises():
    bad = dict(GOOD_OUTPUT)
    bad["suggested_severity"] = "Catastrophic"  # not in the enum
    req = ProcessIssueRequest(raw_text="valid note")
    with pytest.raises(ProcessingError):
        process_issue(req, StubClient(bad))


def test_model_failure_raises_processing_error():
    req = ProcessIssueRequest(raw_text="valid note")
    with pytest.raises(ProcessingError):
        process_issue(req, StubClient(raise_exc=RuntimeError("rate limited")))


def test_empty_input_rejected_by_schema():
    with pytest.raises(Exception):
        ProcessIssueRequest(raw_text="   ")


# --- endpoint tests ----------------------------------------------------------
@pytest.fixture
def client_with_stub():
    def _stub():
        return StubClient(GOOD_OUTPUT)
    app.dependency_overrides[get_client] = _stub
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_endpoint_happy_path(client_with_stub):
    r = client_with_stub.post("/issues/process", json={"raw_text": "guardrail loose on north stair"})
    assert r.status_code == 200
    body = r.json()
    assert body["suggested_severity"] == "Urgent"
    assert body["needs_review"] is False


def test_endpoint_validation_error(client_with_stub):
    r = client_with_stub.post("/issues/process", json={"raw_text": ""})
    assert r.status_code == 422  # FastAPI/Pydantic rejects before the model is called


def test_endpoint_upstream_failure():
    def _failing():
        return StubClient(raise_exc=RuntimeError("boom"))
    app.dependency_overrides[get_client] = _failing
    try:
        c = TestClient(app)
        r = c.post("/issues/process", json={"raw_text": "valid note"})
        assert r.status_code == 502
        assert r.json()["error"] == "processing_failed"
    finally:
        app.dependency_overrides.clear()


def test_health():
    c = TestClient(app)
    r = c.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
