"""Loads and validates environment configuration for the tracker."""

import os

from dotenv import load_dotenv

load_dotenv()


class ConfigError(Exception):
    pass


def _require(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise ConfigError(f"Missing required environment variable: {name}")
    return value


API_ID_RAW = _require("TELEGRAM_API_ID")
try:
    API_ID = int(API_ID_RAW)
except ValueError:
    raise ConfigError("TELEGRAM_API_ID must be an integer")

API_HASH = _require("TELEGRAM_API_HASH")
PHONE = _require("TELEGRAM_PHONE")

SESSION_NAME = os.getenv("TELEGRAM_SESSION_NAME", "telegram_tracker")
DB_PATH = os.getenv("DB_PATH", "data/tracker.db")

# Optional: only needed for --extract / --calendar-* commands. Left unset until
# the user provisions them, so core Phase 1 commands keep working without them.
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-latest")

GOOGLE_CALENDAR_CREDENTIALS_PATH = os.getenv("GOOGLE_CALENDAR_CREDENTIALS_PATH", "google_credentials.json")
GOOGLE_CALENDAR_TOKEN_PATH = os.getenv("GOOGLE_CALENDAR_TOKEN_PATH", "data/google_token.json")
CALENDAR_TIMEZONE = os.getenv("CALENDAR_TIMEZONE", "Asia/Kolkata")
