"""
The per-issue AI core.

Takes one rough field note and returns clean report language plus a suggested
severity, category, and action. Reliability choices, in order of importance:

1. Tool use, not "please return JSON". The model is forced to call a tool whose
   schema IS the response shape, so we get structured output every time instead
   of parsing hopeful prose.
2. A dependency-injected client. The processor talks to a small Protocol, so tests
   run against a stub with no network and no key, and production passes the real
   Anthropic client. Same code path either way.
3. The output is validated against our Pydantic schema after it comes back. If the
   model returns something off, we don't trust it blind; we flag needs_review.
"""

from __future__ import annotations

import json
from typing import Any, Protocol

from pydantic import ValidationError

from .schemas import (
    Category,
    ProcessIssueRequest,
    ProcessIssueResponse,
    Severity,
)

MODEL = "claude-opus-4-8"
MAX_TOKENS = 1024


class LLMClient(Protocol):
    """Minimal surface the processor needs. The real Anthropic client satisfies this;
    so does the test stub. Keeping it this narrow is what makes the core testable."""

    def create_message(
        self, *, model: str, max_tokens: int, system: str, tools: list, tool_choice: dict, messages: list
    ) -> Any:
        ...


# The tool schema the model must fill. This mirrors ProcessIssueResponse exactly.
ISSUE_TOOL = {
    "name": "report_issue",
    "description": "Return the cleaned-up field issue. Call this exactly once.",
    "input_schema": {
        "type": "object",
        "properties": {
            "description": {
                "type": "string",
                "description": "The issue rewritten in objective, professional report language. Third person, present/past tense, no first-person rambling. Keep every measurement the architect stated; never invent precision they did not give.",
            },
            "suggested_severity": {
                "type": "string",
                "enum": [s.value for s in Severity],
                "description": "Urgent = life-safety or must fix before next visit. High = significant. Normal = standard. Informational = noted, no action.",
            },
            "severity_rationale": {
                "type": "string",
                "description": "One short sentence justifying the severity, so the architect can judge the call.",
            },
            "suggested_category": {
                "type": "string",
                "enum": [c.value for c in Category],
            },
            "suggested_action": {
                "type": ["string", "null"],
                "description": "A recommended corrective action if clearly implied by the note, else null. Do not invent one.",
            },
            "needs_review": {
                "type": "boolean",
                "description": "True only if the note was too vague to classify confidently.",
            },
        },
        "required": [
            "description",
            "suggested_severity",
            "severity_rationale",
            "suggested_category",
            "suggested_action",
            "needs_review",
        ],
    },
}

SYSTEM_PROMPT = """You assist a licensed architect on a construction site. The architect \
captures one issue at a time as a short voice note or typed text. Your job is to turn that \
one note into a single, clean field-report entry.

Rules:
- Rewrite into objective, professional report language. Strip first person and filler. \
"the drain's like 4 inches off, gonna mess up the vanity" becomes "Lavatory drain rough-in \
is approximately 4 inches off the intended location, which will conflict with the vanity."
- Keep every measurement or specific the architect gave. Never invent precision they did not state.
- Suggest a severity and category, and justify the severity in one sentence. Be honest: a loose \
guardrail called a safety issue is Urgent; conforming work is Informational.
- Only suggest a corrective action if the note clearly implies one. Otherwise return null.
- If the note is too vague to classify (e.g. "something's off in here"), still produce your best \
description, set needs_review true, and keep severity conservative.
- You are processing ONE issue. Do not split it into several or merge in anything not in the note."""


class ProcessingError(Exception):
    """Raised when the model call fails or returns nothing usable."""


def _extract_tool_input(response: Any) -> dict:
    """Pull the tool-call input out of an Anthropic-style response. Raises if absent."""
    content = getattr(response, "content", None)
    if content is None and isinstance(response, dict):
        content = response.get("content")
    if not content:
        raise ProcessingError("Model response had no content.")
    for block in content:
        btype = getattr(block, "type", None) or (block.get("type") if isinstance(block, dict) else None)
        if btype == "tool_use":
            name = getattr(block, "name", None) or (block.get("name") if isinstance(block, dict) else None)
            if name == ISSUE_TOOL["name"]:
                data = getattr(block, "input", None)
                if data is None and isinstance(block, dict):
                    data = block.get("input")
                if isinstance(data, dict):
                    return data
    raise ProcessingError("Model did not return the report_issue tool call.")


def process_issue(req: ProcessIssueRequest, client: LLMClient) -> ProcessIssueResponse:
    """Turn one raw field note into a structured, validated issue entry."""

    parts = [f'Field note for one issue:\n"""\n{req.raw_text}\n"""']
    if req.location_hint:
        parts.append(f"Location on site: {req.location_hint}")
    if req.project_context:
        parts.append(f"Project context: {req.project_context}")
    parts.append("Produce the report entry by calling report_issue.")
    user_content = "\n\n".join(parts)

    try:
        response = client.create_message(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            tools=[ISSUE_TOOL],
            tool_choice={"type": "tool", "name": ISSUE_TOOL["name"]},
            messages=[{"role": "user", "content": user_content}],
        )
    except Exception as e:  # network, auth, rate limit, etc.
        raise ProcessingError(f"Model call failed: {e}") from e

    raw = _extract_tool_input(response)

    # Validate against our own schema. The enum constraints in the tool make this
    # reliable, but we never trust model output blind: a bad shape becomes an error,
    # not a corrupt report entry.
    try:
        result = ProcessIssueResponse.model_validate(raw)
    except ValidationError as e:
        raise ProcessingError(f"Model output did not match the schema: {e}") from e

    return result
