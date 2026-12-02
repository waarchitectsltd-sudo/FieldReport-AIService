"""
Thin adapter: wraps the real Anthropic SDK so it satisfies the LLMClient protocol
the processor expects. All SDK-specific detail lives here and nowhere else, so the
core stays testable and the rest of the app never imports anthropic directly.
"""

from __future__ import annotations

import os
from typing import Any


class AnthropicAdapter:
    def __init__(self, api_key: str | None = None):
        from anthropic import Anthropic  # imported lazily so tests never need the SDK configured

        key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise RuntimeError(
                "ANTHROPIC_API_KEY is not set. Set it in the environment to run the service live."
            )
        self._client = Anthropic(api_key=key)

    def create_message(
        self, *, model: str, max_tokens: int, system: str, tools: list, tool_choice: dict, messages: list
    ) -> Any:
        return self._client.messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system,
            tools=tools,
            tool_choice=tool_choice,
            messages=messages,
        )
