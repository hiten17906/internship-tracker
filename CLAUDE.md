# Internship Feed Tracker

## Goal

A personal system that monitors internship-related Telegram channels, stores
all messages, identifies actionable internship events, and adds confirmed
events to Google Calendar.

## Architecture

There are two channel types:

1. **Discovery feeds** (`channel_type='discovery'`): broad channels that
   announce companies/internships and often link to a separate,
   company-specific Telegram channel where the actual actionable updates get
   posted. The system scans discovery-feed messages for links to company
   channels and registers candidates as `pending_approval`.

2. **Company channels** (`channel_type='company'`): monitored for actionable
   obligations -- forms to fill, application/registration deadlines, PPTs and
   presentations, OAs/coding tests, interviews, mandatory sessions, document
   or resume submission deadlines, and reschedules/postponements/extensions
   of any of the above.

A discovered channel is **never auto-joined**. It's registered as
`pending_approval` and only starts being tracked once manually approved
(`main.py --approve`) -- for private invite-only channels, the user must join
manually in Telegram first, then register it.

Company-channel messages are extracted into structured events by an LLM
(Gemini free tier), using recent-message context since information about one
event (date, time, instructions) can be split across several consecutive
messages. Extraction also matches a new message against currently open
events for that channel, so a reschedule/reminder updates the existing event
instead of creating a duplicate.

Extracted events land as `pending_review` and require explicit human
confirmation (`main.py --confirm-event`) before they are ever synced to
Google Calendar (`main.py --calendar-sync`, primary calendar). A confirmed
event that later gets updated (date change, reschedule) is patched in place
on Calendar, and its local status resets to `pending_review` so the change
itself needs a fresh confirmation before being pushed.

## Current Phase

**Phase 1 (collection & storage): done.** Phases 2-4 (discovery, AI
extraction, Calendar sync) are now in scope, per explicit user direction to
build the full described system rather than stopping at Phase 1. Dashboard
and mobile/notification features are still out of scope unless requested.

The system also runs unattended on a schedule (Oracle Cloud Always Free VM,
systemd timer running `main.py --run-once` periodically) rather than only
on-demand from a laptop -- see `deploy/`.

## Tech Stack

- Python 3
- Telethon for Telegram access
- SQLite for local storage
- python-dotenv for secrets
- Google Gemini API (free tier) for event extraction
- Google Calendar API (OAuth, primary calendar) for confirmed events
- systemd (user timer) for unattended scheduling on the deploy VM

## Project Structure

src/
- telegram_client.py: Telegram auth, dialog listing, message fetch/sync, public-channel resolution
- database.py: SQLite schema and all queries (channels, messages, events)
- config.py: environment configuration (required: Telegram; optional: Gemini, Calendar)
- discovery.py: regex-based detection of company-channel links/mentions in discovery messages
- extraction.py: Gemini-based event extraction from company-channel messages
- calendar_sync.py: Google Calendar OAuth + event create/update (primary calendar)

main.py:
- Application entry point and CLI (see `python main.py --help` for the full command list)

deploy/:
- setup.sh, systemd unit files, and a runbook for the always-on VM

data/:
- Local database file and the Google Calendar token (both gitignored)

## Development Rules

- Keep the code simple and modular.
- Do not overengineer; don't add features beyond what's been discussed.
- Never hardcode credentials.
- Never commit `.env`, Telegram session files, `data/*.db`, `google_credentials.json`,
  or the Google Calendar token file -- all gitignored already.
- Use clear human-readable code.
- Add comments only where the logic is not obvious.
- Before changing multiple files, explain the intended changes briefly.
- Test each stage/command against real data before moving to the next.
- New DB columns/tables must be added additively (`ALTER TABLE ... ADD COLUMN`
  guarded by `PRAGMA table_info`, or `CREATE TABLE IF NOT EXISTS`) so the live
  database never needs to be dropped and recreated.
