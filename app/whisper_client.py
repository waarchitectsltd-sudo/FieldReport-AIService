"""
Whisper adapter: wraps the OpenAI SDK so it satisfies TranscriptionClient.
The only file that imports openai. Swapping to AssemblyAI later means writing a
sibling adapter here; nothing in the core or the endpoint changes.
"""

from __future__ import annotations

import io
import os

WHISPER_MODEL = "whisper-1"


class WhisperAdapter:
    def __init__(self, api_key: str | None = None):
        from openai import OpenAI  # lazy import so tests never need the SDK configured

        key = api_key or os.environ.get("OPENAI_API_KEY")
        if not key:
            raise RuntimeError(
                "OPENAI_API_KEY is not set. Set it in the environment to transcribe audio."
            )
        self._client = OpenAI(api_key=key)

    def transcribe(self, *, audio_bytes: bytes, filename: str, content_type: str) -> str:
        # The SDK infers format from the filename, so give the buffer a sensible name.
        buf = io.BytesIO(audio_bytes)
        buf.name = filename or "audio.webm"
        result = self._client.audio.transcriptions.create(
            model=WHISPER_MODEL,
            file=buf,
            response_format="text",
        )
        # response_format="text" returns a plain string
        return result if isinstance(result, str) else getattr(result, "text", "")
