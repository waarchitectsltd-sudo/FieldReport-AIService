# Field Report AI — Issue Processor Service

The first real slice of the product. A small, production-shaped HTTP service that does
the one AI job the whole app leans on: take a rough field note (voice transcript or typed
text) for a single issue, and return it as clean report language with a suggested severity,
category, and action.

This is deliberately the first thing built, because it's the newest, highest-risk piece.
Everything else (the app, the backend, the PDF) depends on this working well.

## What it is, and is not

- **Is:** a typed, tested HTTP endpoint with a strict request/response contract, forced-JSON
  output from the model, input validation, and graceful failure handling.
- **Is not:** the whole backend. No auth, no database, no file storage yet. Those are later
  slices. This service processes one issue and returns one result; it holds no state.

## Run it

```bash
cd ai-service
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...      # required: cleans up and classifies issues
export OPENAI_API_KEY=sk-...             # optional: enables voice transcription (Whisper)
uvicorn app.main:app --reload --port 8000
```

On Windows PowerShell, set keys with `$env:ANTHROPIC_API_KEY = "sk-ant-..."` and
`$env:OPENAI_API_KEY = "sk-..."` (each set for that window only).

**Two keys, two providers, billed separately:**
- `ANTHROPIC_API_KEY` from console.anthropic.com — for the issue cleanup/classification.
- `OPENAI_API_KEY` from platform.openai.com — for Whisper transcription (~1 cent/minute of audio).
  Optional: without it, typing still works; only voice recording is disabled.

**PDF generation** uses ReportLab (pure Python) — no system libraries, works on Windows, Mac,
Linux, and any host with just `pip install reportlab`. Nothing extra to set up.

Then:

```bash
curl -X POST http://127.0.0.1:8000/issues/process \
  -H "Content-Type: application/json" \
  -d '{"raw_text":"the drain for the lav is like 4 inches off, gonna be a problem for the vanity","location_hint":"Unit 304 - Bathroom"}'
```

Interactive docs (auto-generated): http://127.0.0.1:8000/docs

### Try it in a browser (no command line needed)

With the service running, open **http://127.0.0.1:8000/** in your browser. The page follows the
real two-phase flow:

1. **Setup.** Project, visit, weather, attendance — the report header. Fill once, begin the walk.
2. **Capture.** Add issues fast and raw — speak (Record) or type, optionally add a location, hit
   "Add issue to walk." Each drops into a list instantly, no AI, no waiting. Voice notes attach per
   issue and transcribe later.
3. **Process & review.** Hit "Finish & process walk." The whole list is transcribed (if there's
   audio) and sent in ONE request to `/issues/process-batch`, cleaned and classified together, then
   shown as an editable review set. Fix wording, change severities, add the narrative and
   recommendations.
4. **Generate report.** Hit "Generate report (PDF)." The reviewed walk is sent to `/report`, which
   returns the branded PDF — it downloads automatically. The full loop, closed.

This matches the real product: the architect doesn't wait for AI on every issue during the walk;
the single AI pass and the single human review both happen at the end.

A connection dot at the top shows service and key status. Sample notes are provided, including
mild and vague ones, so you can watch how the batch handles easy versus borderline cases.

**Voice:** with `OPENAI_API_KEY` set, each issue can hold one or more voice notes. Tap Record,
speak, tap Stop, and the recording attaches to the issue you're composing — you can play it back,
delete it, or add more, all before adding the issue to the walk (and later via Edit). Audio is held
in the browser for the duration of the walk only; nothing is transcribed until you hit "Finish &
process walk," at which point every issue's clips are transcribed, combined with any typed text,
and sent for classification in one pass. The recordings are not stored after the walk (persistent
audio is a later, backend feature). The browser asks for microphone permission the first time.

## The contract

**POST `/issues/process`**

Request:
```json
{
  "raw_text": "string, required — the voice transcript or typed note for ONE issue",
  "location_hint": "string, optional — e.g. 'Unit 304 - West wall'",
  "project_context": "string, optional — e.g. '6-storey residential, framing phase'"
}
```

Response (200):
```json
{
  "description": "cleaned, professional report wording",
  "suggested_severity": "Urgent | High | Normal | Informational",
  "severity_rationale": "one sentence explaining the severity call",
  "suggested_category": "Deficiency | Work in Progress | Conforming Work | Coordination Issue",
  "suggested_action": "recommended fix, or null",
  "needs_review": false
}
```

Every field is a **suggestion the architect can override**. `needs_review` is true when the
note was too vague to classify confidently, so the app can flag it rather than present a
confident-looking guess.

Errors:
- `422` — bad request (empty text, too long). Rejected before any model call.
- `502` — the model call failed or returned something unusable. The app should keep the
  architect's raw text and let them retry; a capture is never lost to a model error.

**POST `/issues/process-batch`** — the real flow. Takes a list of raw issues captured over a
walk and processes them all in one request, concurrently, with per-issue isolation:

```json
{ "issues": [ {"client_id": "c1", "raw_text": "...", "location_hint": "..."}, ... ] }
```

Returns each issue's result marked `ok` or `failed`, plus `processed` and `failed` counts. One
bad note never sinks the batch — failed issues come back with an error and their raw text is
kept so the app can retry just those. `client_id` is echoed so results match the app's list.

**POST `/transcribe`** — audio file in, transcript text out (Whisper). Feeds `raw_text`.

**POST `/report`** — the reviewed walk in (header, narrative, issues, recommendations), the branded
PDF out as a download. No AI here; the issues are already reviewed. Built with WeasyPrint.

**GET `/health`** — liveness check; reports whether each API key is configured.

## How it's built (and why)

| File | Role |
|---|---|
| `app/schemas.py` | The request/response contract as Pydantic models. One source of truth for the shape. |
| `app/processor.py` | The core. Forces the model to return structured output via tool use, then validates it against the schema before trusting it. Talks to an injected client, not the SDK directly. |
| `app/anthropic_client.py` | Thin adapter wrapping the real Anthropic SDK. The only file that imports `anthropic`. |
| `app/main.py` | The FastAPI app and routes. Injects the client so tests can swap it. |
| `tests/test_processor.py` | 9 tests, no network, covering happy path, vague input, malformed model output, upstream failure, validation, and the endpoint end to end. |

Three reliability choices worth knowing:

1. **Tool use, not "return JSON please."** The model is forced to call a tool whose schema is
   the response shape, so output is structured every time. Severity and category are enums in
   that schema, so the model can't return an off-list value.
2. **Validate before trusting.** Even with tool use, the response is validated against the
   Pydantic schema. A bad shape becomes a clean `502`, never a corrupt report entry.
3. **Injectable client.** The core talks to a small `LLMClient` protocol. Tests run against a
   stub; production passes the real adapter. Same code path, no network needed to test.

## Test

```bash
cd ai-service
python3 -m pytest tests/ -v
```

All tests run without a key or network — they stub the model. They prove the *logic and the
contract*, not the quality of the model's writing. Writing quality is what the gold-report
eval harness (built earlier, in `field_report_poc/`) is for; point it at real recordings once
you have architect-written references.

## Deploy later

It's a standard ASGI app, so it runs anywhere: a container (`uvicorn app.main:app`), a
serverless function, or a small VM. Set `ANTHROPIC_API_KEY` and, in production, lock
`ALLOWED_ORIGINS` to your app's domain instead of the `*` default.

## Next slices (not built yet)

- Transcription: the app sends audio; a transcription step (Whisper/AssemblyAI) produces the
  `raw_text` this service expects. Could be a sibling endpoint or done on-device.
- Persistence: projects, walks, and issues in a database (Supabase per the plan).
- The real app: wire the prototype's issue editor to call this endpoint.
