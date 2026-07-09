"""Google Calendar sync -- pushes confirmed events to the user's primary
calendar, and updates them in place (via patch) if details change later.

OAuth must be completed once on a machine with a browser (main.py
--calendar-auth); the resulting token is then reused/refreshed headlessly
afterwards, e.g. on an always-on server with no browser available.
"""

from datetime import datetime, timedelta
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from src import config

SCOPES = ["https://www.googleapis.com/auth/calendar.events"]
CALENDAR_ID = "primary"


class CalendarAuthError(Exception):
    pass


class SkippedEvent(Exception):
    """Raised when an event can't be synced (e.g. no usable date)."""


def run_local_oauth() -> None:
    """One-time interactive OAuth flow. Must be run on a machine with a
    browser. Saves credentials to GOOGLE_CALENDAR_TOKEN_PATH."""
    creds_path = Path(config.GOOGLE_CALENDAR_CREDENTIALS_PATH)
    if not creds_path.exists():
        raise CalendarAuthError(
            f"Missing {creds_path}. In Google Cloud Console, enable the Calendar API, create an "
            "OAuth client of type 'Desktop app', and download it to that path as JSON."
        )
    flow = InstalledAppFlow.from_client_secrets_file(str(creds_path), SCOPES)
    creds = flow.run_local_server(port=0)

    token_path = Path(config.GOOGLE_CALENDAR_TOKEN_PATH)
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(creds.to_json())


def _get_credentials() -> Credentials:
    token_path = Path(config.GOOGLE_CALENDAR_TOKEN_PATH)
    if not token_path.exists():
        raise CalendarAuthError(
            f"No Google Calendar token at {token_path}. Run --calendar-auth on a machine with a "
            "browser first, then copy the resulting token file here."
        )
    creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        token_path.write_text(creds.to_json())
    return creds


def _service():
    return build("calendar", "v3", credentials=_get_credentials())


def _to_calendar_body(event_row) -> dict:
    if not event_row["event_datetime"]:
        raise SkippedEvent(f"event #{event_row['id']} has no date/time")
    try:
        start_dt = datetime.fromisoformat(event_row["event_datetime"])
    except ValueError:
        raise SkippedEvent(f"event #{event_row['id']} has an unparseable date: {event_row['event_datetime']!r}")

    end_dt = start_dt + timedelta(hours=1)
    return {
        "summary": event_row["title"],
        "description": event_row["description"] or "",
        "start": {"dateTime": start_dt.isoformat(), "timeZone": config.CALENDAR_TIMEZONE},
        "end": {"dateTime": end_dt.isoformat(), "timeZone": config.CALENDAR_TIMEZONE},
    }


def sync_event_to_calendar(event_row) -> str:
    """Creates the event if it hasn't been synced before, else patches the
    existing one in place (handles reschedules/detail changes). Returns the
    Google Calendar event id. Raises SkippedEvent if there's no usable date."""
    body = _to_calendar_body(event_row)
    service = _service()
    if event_row["calendar_event_id"]:
        result = service.events().patch(
            calendarId=CALENDAR_ID, eventId=event_row["calendar_event_id"], body=body
        ).execute()
    else:
        result = service.events().insert(calendarId=CALENDAR_ID, body=body).execute()
    return result["id"]
