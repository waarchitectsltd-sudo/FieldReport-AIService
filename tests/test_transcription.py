"""
Tests for the transcription core and endpoint, with a stubbed Whisper client.
No network, no OpenAI key.
"""

import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from fastapi.testclient import TestClient

from app.main import app, get_transcriber
from app.transcription import TranscriptionError, transcribe_audio, MAX_AUDIO_BYTES


class StubTranscriber:
    def __init__(self, text="the guardrail on the north stair is loose", raise_exc=None):
        self._text = text
        self._raise = raise_exc

    def transcribe(self, *, audio_bytes, filename, content_type):
        if self._raise:
            raise self._raise
        return self._text


# --- core tests --------------------------------------------------------------
def test_happy_path():
    out = transcribe_audio(b"fake-audio-bytes", "note.webm", "audio/webm", StubTranscriber())
    assert "guardrail" in out


def test_empty_audio_rejected():
    with pytest.raises(TranscriptionError):
        transcribe_audio(b"", "note.webm", "audio/webm", StubTranscriber())


def test_oversized_audio_rejected():
    big = b"x" * (MAX_AUDIO_BYTES + 1)
    with pytest.raises(TranscriptionError):
        transcribe_audio(big, "note.webm", "audio/webm", StubTranscriber())


def test_bad_content_type_rejected():
    with pytest.raises(TranscriptionError):
        transcribe_audio(b"data", "note.txt", "text/plain", StubTranscriber())


def test_codec_suffix_accepted():
    # browsers send e.g. "audio/webm;codecs=opus" — the base type must still pass
    out = transcribe_audio(b"data", "note.webm", "audio/webm;codecs=opus", StubTranscriber())
    assert out


def test_empty_transcript_is_error():
    with pytest.raises(TranscriptionError):
        transcribe_audio(b"data", "note.webm", "audio/webm", StubTranscriber(text="   "))


def test_upstream_failure_wrapped():
    with pytest.raises(TranscriptionError):
        transcribe_audio(b"data", "note.webm", "audio/webm", StubTranscriber(raise_exc=RuntimeError("api down")))


# --- endpoint tests ----------------------------------------------------------
@pytest.fixture
def client_with_stub():
    app.dependency_overrides[get_transcriber] = lambda: StubTranscriber()
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_endpoint_happy_path(client_with_stub):
    r = client_with_stub.post(
        "/transcribe",
        files={"audio": ("note.webm", io.BytesIO(b"fake-audio"), "audio/webm")},
    )
    assert r.status_code == 200
    assert "guardrail" in r.json()["text"]


def test_endpoint_upstream_failure():
    app.dependency_overrides[get_transcriber] = lambda: StubTranscriber(raise_exc=RuntimeError("boom"))
    try:
        c = TestClient(app)
        r = c.post("/transcribe", files={"audio": ("note.webm", io.BytesIO(b"x"), "audio/webm")})
        assert r.status_code == 502
        assert r.json()["error"] == "transcription_failed"
    finally:
        app.dependency_overrides.clear()


def test_health_reports_transcription_key():
    c = TestClient(app)
    body = c.get("/health").json()
    assert "has_transcription_key" in body
