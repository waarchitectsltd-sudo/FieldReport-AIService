"""
Tests for batch processing, with a stubbed LLM client. The critical property to prove is
per-issue isolation: one failing issue must not sink the others.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from fastapi.testclient import TestClient

from app.main import app, get_client
from app.batch_processor import process_batch
from app.batch_schemas import BatchProcessRequest, RawIssue


GOOD = {
    "description": "Guardrail at the north stair second landing remains loose.",
    "suggested_severity": "Urgent",
    "severity_rationale": "Fall hazard; life-safety item.",
    "suggested_category": "Deficiency",
    "suggested_action": "Secure before next visit.",
    "needs_review": False,
}


class _Block:
    type = "tool_use"
    name = "report_issue"
    def __init__(self, data): self.input = data

class _Resp:
    def __init__(self, data): self.content = [_Block(data)]


class SelectiveStub:
    """Returns good output, but raises for any note containing the word 'boom',
    so we can test partial failure deterministically."""
    def create_message(self, **kwargs):
        text = kwargs["messages"][0]["content"]
        if "boom" in text:
            raise RuntimeError("simulated model failure")
        return _Resp(GOOD)


def _req(*texts):
    return BatchProcessRequest(
        issues=[RawIssue(client_id=f"c{i}", raw_text=t) for i, t in enumerate(texts)]
    )


def test_all_succeed():
    out = process_batch(_req("note one", "note two", "note three"), SelectiveStub())
    assert out.processed == 3 and out.failed == 0
    assert all(r.status == "ok" for r in out.results)


def test_partial_failure_isolated():
    # middle issue fails; the other two must still come back ok
    out = process_batch(_req("fine one", "this will boom", "fine three"), SelectiveStub())
    assert out.processed == 2 and out.failed == 1
    statuses = {r.client_id: r.status for r in out.results}
    assert statuses == {"c0": "ok", "c1": "failed", "c2": "ok"}
    failed = next(r for r in out.results if r.status == "failed")
    assert failed.error and failed.result is None


def test_order_preserved():
    out = process_batch(_req("a", "b", "c", "d"), SelectiveStub())
    assert [r.client_id for r in out.results] == ["c0", "c1", "c2", "c3"]


def test_client_ids_echoed():
    out = process_batch(_req("x"), SelectiveStub())
    assert out.results[0].client_id == "c0"


# --- endpoint ---
@pytest.fixture
def client_with_stub():
    app.dependency_overrides[get_client] = lambda: SelectiveStub()
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_endpoint_batch_mixed(client_with_stub):
    r = client_with_stub.post("/issues/process-batch", json={
        "issues": [
            {"client_id": "a", "raw_text": "good note"},
            {"client_id": "b", "raw_text": "a boom note"},
        ]
    })
    assert r.status_code == 200
    body = r.json()
    assert body["processed"] == 1 and body["failed"] == 1


def test_endpoint_empty_batch_rejected(client_with_stub):
    r = client_with_stub.post("/issues/process-batch", json={"issues": []})
    assert r.status_code == 422  # min_length=1
