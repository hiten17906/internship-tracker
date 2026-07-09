"""AI-based event extraction from company-channel messages, using the free
tier of the Gemini API. Extraction never touches Google Calendar directly --
results land as 'pending_review' in the events table and require explicit
confirmation (main.py --confirm-event) before main.py --calendar-sync will
ever push them.
"""

import json

from google import genai
from google.genai import types

from src import config

EVENT_TYPES = [
    "form", "deadline", "ppt", "oa", "interview", "meeting",
    "document_submission", "reschedule", "other",
]

_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "events": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "event_type": {"type": "string", "enum": EVENT_TYPES},
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "event_datetime": {"type": "string", "nullable": True},
                    "matched_event_id": {"type": "integer", "nullable": True},
                },
                "required": ["event_type", "title", "description", "event_datetime", "matched_event_id"],
            },
        },
    },
    "required": ["events"],
}

_PROMPT_TEMPLATE = """You are extracting actionable internship-related events from Telegram messages \
posted in the "{channel_name}" company channel.

Actionable events are things like: a form/registration link to fill, an application deadline, \
a PPT/pre-placement talk, an OA/coding test/assessment, an interview, a mandatory meeting, a \
document/resume submission deadline, or a reschedule/postponement/extension of any of the above.

Ignore purely informational chatter that has no date, deadline, or required action.

CONTEXT (already-seen messages, background only -- do not re-report events from here unless a \
NEW message below updates them):
{context}

NEW MESSAGES (extract/update events from these; information about one event may be split across \
several consecutive messages, so read them together):
{new}

CURRENTLY TRACKED OPEN EVENTS for this channel (if a new message updates one of these -- a \
reschedule, reminder, or extension -- return its id as matched_event_id instead of creating a \
duplicate):
{open_events}

For each actionable event found in the NEW MESSAGES, return an object with:
- event_type: one of {event_types}
- title: short human-readable title
- description: 1-3 sentence summary including key details
- event_datetime: ISO 8601 datetime if a specific date/time is given, else null
- matched_event_id: id of an existing tracked event this updates, or null if this is new

If there are no actionable events, return an empty events array."""


class ExtractionError(Exception):
    pass


def _require_api_key() -> str:
    if not config.GEMINI_API_KEY:
        raise ExtractionError(
            "GEMINI_API_KEY is not set. Get a free key from https://aistudio.google.com and add it to .env"
        )
    return config.GEMINI_API_KEY


def _format_messages(messages) -> str:
    lines = []
    for m in messages:
        text = (m["message_text"] or "").strip()
        if not text:
            continue
        lines.append(f"[msg #{m['telegram_message_id']} @ {m['sent_at']}] {text}")
    return "\n\n".join(lines) if lines else "(none)"


def _format_open_events(events) -> str:
    if not events:
        return "(none)"
    return "\n".join(
        f"- id={e['id']} type={e['event_type']} title=\"{e['title']}\" when={e['event_datetime']}"
        for e in events
    )


def extract_events(channel_name: str, context_messages, new_messages, open_events) -> list[dict]:
    """Returns a list of dicts: event_type, title, description, event_datetime,
    matched_event_id (None for a new event, else an id from open_events)."""
    if not new_messages:
        return []

    api_key = _require_api_key()
    prompt = _PROMPT_TEMPLATE.format(
        channel_name=channel_name,
        context=_format_messages(context_messages),
        new=_format_messages(new_messages),
        open_events=_format_open_events(open_events),
        event_types=EVENT_TYPES,
    )

    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model=config.GEMINI_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=_RESPONSE_SCHEMA,
        ),
    )
    data = json.loads(response.text)
    return data.get("events", [])
