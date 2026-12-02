"""
Transcription core: audio in, text out.

Same design discipline as the issue processor:
 - A narrow Protocol (TranscriptionClient) so the core is testable with a stub and
   swappable later. Today it's Whisper; moving to AssemblyAI for noisy job-site audio
   would be a new adapter satisfying this same Protocol, nothing else changes.
 - Validation and clear errors, so a bad upload never reaches the paid API.

The returned text is exactly what the /issues/process step expects as raw_text, so
the two slices chain cleanly: speak -> text -> cleaned report entry.
"""

from __future__ import annotations

from typing import Protocol

# Formats the Whisper API accepts. We check the upload against this before spending a call.
ALLOWED_AUDIO = {
    "audio/webm", "audio/mpeg", "audio/mp4", "audio/m4a", "audio/x-m4a",
    "audio/wav", "audio/x-wav", "audio/ogg", "audio/flac", "video/mp4",
}
MAX_AUDIO_BYTES = 25 * 1024 * 1024  # Whisper's 25 MB limit; a long site note is far under this


class TranscriptionError(Exception):
    """Raised when transcription fails or the audio is unusable."""


class TranscriptionClient(Protocol):
    """Minimal surface the core needs. The Whisper adapter and the test stub both satisfy it."""

    def transcribe(self, *, audio_bytes: bytes, filename: str, content_type: str) -> str:
        ...


def transcribe_audio(
    audio_bytes: bytes, filename: str, content_type: str, client: TranscriptionClient
) -> str:
    """Validate an audio upload and return its transcript. Raises TranscriptionError on any problem."""
    if not audio_bytes:
        raise TranscriptionError("No audio data was received.")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise TranscriptionError(
            f"Audio is too large ({len(audio_bytes)//1024//1024} MB). Limit is 25 MB."
        )
    # content_type from the browser can carry a codec suffix, e.g. "audio/webm;codecs=opus"
    base_type = (content_type or "").split(";")[0].strip().lower()
    if base_type and base_type not in ALLOWED_AUDIO:
        raise TranscriptionError(f"Unsupported audio type: {base_type}")

    try:
        text = client.transcribe(audio_bytes=audio_bytes, filename=filename, content_type=content_type)
    except Exception as e:
        raise TranscriptionError(f"Transcription failed: {e}") from e

    text = (text or "").strip()
    if not text:
        raise TranscriptionError("Transcription returned no text. The recording may be silent.")
    return text
