"""
Light AI polish for the report's prose fields, run at PDF time.

Weather and site conditions get written loosely on site ("rainy n cold", "wet floors
everywhere"). This tidies them into clean report phrasing just before the PDF is built.
Narrative and recommendations are tidied too, but with a lighter touch — those are the
architect's considered words, so we fix grammar and phrasing without changing meaning or
adding anything.

Design:
 - One tool-use call cleans all four fields together (cheaper and more consistent than four
   calls), forced through a schema so output is structured.
 - It is best-effort: if there's no API key, the call fails, or the model returns something
   off, we fall back to the ORIGINAL text. A report must always generate; polish never blocks it.
 - Empty fields stay empty (we don't invent content).
"""

from __future__ import annotations

from .processor import LLMClient, MODEL

POLISH_TOOL = {
    "name": "polished_fields",
    "description": "Return the tidied versions of the report's prose fields. Call exactly once.",
    "input_schema": {
        "type": "object",
        "properties": {
            "weather": {"type": "string", "description": "Weather, in clean report phrasing. Empty string if input was empty."},
            "site_conditions": {"type": "string", "description": "Site conditions, in clean report phrasing. Empty string if input was empty."},
            "narrative": {"type": "string", "description": "The observations/notes intro, grammar and phrasing tidied only. Empty string if input was empty."},
            "recommendations": {"type": "string", "description": "Recommendations, grammar and phrasing tidied only. Empty string if input was empty."},
        },
        "required": ["weather", "site_conditions", "narrative", "recommendations"],
    },
}

SYSTEM = """You tidy short prose fields for an architectural field report so they read \
professionally. Two levels of edit:

- weather and site_conditions: rewrite loose on-site shorthand into clean report phrasing. \
"rainy n cold" -> "Rain, cool temperatures." Keep it concise and factual.
- narrative and recommendations: these are the architect's own considered words. Fix only \
grammar, spelling, and awkward phrasing. Do NOT change the meaning, add observations, remove \
substance, or inflate the content. A light copy-edit, not a rewrite.

For every field: preserve all specific facts, numbers, names, and measurements exactly. Never \
invent detail. If a field is empty or just whitespace, return an empty string for it. Return \
all four via polished_fields."""


def polish_fields(weather, site_conditions, narrative, recommendations, client: LLMClient):
    """Return (weather, site_conditions, narrative, recommendations) tidied, or the originals
    on any failure. Always returns four strings; never raises."""
    orig = (weather or "", site_conditions or "", narrative or "", recommendations or "")
    # nothing to do if everything is blank
    if not any(s.strip() for s in orig):
        return orig

    user = (
        "Tidy these fields. Return each cleaned, or an empty string if the input is empty.\n\n"
        f"weather: {orig[0]!r}\n"
        f"site_conditions: {orig[1]!r}\n"
        f"narrative: {orig[2]!r}\n"
        f"recommendations: {orig[3]!r}"
    )

    try:
        resp = client.create_message(
            model=MODEL,
            max_tokens=1500,
            system=SYSTEM,
            tools=[POLISH_TOOL],
            tool_choice={"type": "tool", "name": POLISH_TOOL["name"]},
            messages=[{"role": "user", "content": user}],
        )
        data = _extract(resp)
        if not isinstance(data, dict):
            return orig
        # use a cleaned value only when it's a non-empty string; otherwise keep the original
        return (
            _pick(data.get("weather"), orig[0]),
            _pick(data.get("site_conditions"), orig[1]),
            _pick(data.get("narrative"), orig[2]),
            _pick(data.get("recommendations"), orig[3]),
        )
    except Exception:
        return orig  # polish is best-effort; the report must still generate


def _pick(cleaned, original):
    if isinstance(cleaned, str):
        c = cleaned.strip()
        # if the original had content, prefer the cleaned version (even if the model
        # legitimately shortened it); if original was empty, keep empty
        if not original.strip():
            return ""
        return c if c else original
    return original


def _extract(resp):
    content = getattr(resp, "content", None) or (resp.get("content") if isinstance(resp, dict) else None)
    if not content:
        return None
    for block in content:
        btype = getattr(block, "type", None) or (block.get("type") if isinstance(block, dict) else None)
        if btype == "tool_use":
            data = getattr(block, "input", None)
            if data is None and isinstance(block, dict):
                data = block.get("input")
            return data
    return None
