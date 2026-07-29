# Internship Feed Tracker

A personal automation that watches internship-related Telegram channels, extracts actionable events with an LLM, and puts confirmed ones on Google Calendar — hands-off, running on a schedule.

## How it works

```
Discovery channel(s)
      │  scan messages for links to company-specific channels
      ▼
Candidate company channels  ──►  pending_approval (never auto-joined)
      │  manual approval
      ▼
Tracked company channels
      │  sync messages, then extract with an LLM
      ▼
Events (deadlines, forms, OAs, interviews, PPTs, reschedules...)
      │  pending_review — human confirms or cancels each one
      ▼
Confirmed events  ──►  Google Calendar (created, or patched in place if details change)
```

- **Discovery vs. company channels**: a broad feed channel usually just announces a company and links to that company's own channel, where the real deadlines/forms/OAs get posted. The tracker treats these as two channel types and only starts pulling messages from a company channel once it's approved — links are detected, never followed automatically.
- **Extraction with context**: since one event's details are often split across several consecutive messages, extraction is given a window of recent messages (not just the newest one) plus the channel's currently open events, so it can tell a genuinely new event apart from an update/reschedule/reminder for one already tracked.
- **Human-in-the-loop before Calendar**: extraction never writes to Calendar directly. Every extracted event lands as `pending_review` and needs an explicit confirm before it's ever synced — LLM output can misread a date, and this runs against a real primary calendar.

## Tech stack

Python 3 · [Telethon](https://docs.telethon.dev/) (Telegram) · SQLite · [Gemini API](https://ai.google.dev/) (free tier, event extraction) · Google Calendar API (OAuth) · GitHub Actions (scheduling)

## Commands

| Command | What it does |
|---|---|
| `--sync` | Fetch new messages for active channels |
| `--scan-discovery` | Find company-channel links in discovery feeds, register as pending |
| `--list-pending` / `--approve <id>` / `--reject <id>` | Review and approve/reject discovered channels |
| `--extract` | Run AI extraction on new messages, produce `pending_review` events |
| `--list-events` / `--confirm-event <id>` / `--cancel-event <id>` | Review and confirm/cancel extracted events |
| `--calendar-auth` | One-time OAuth flow (run locally, needs a browser) |
| `--calendar-sync` | Push confirmed events to your primary Google Calendar |
| `--run-once` | Full pipeline in sequence — what the scheduler runs |

Run `python main.py --help` for the complete list.

## Running it

```
pip install -r requirements.txt
cp .env.example .env   # fill in Telegram/Gemini/Calendar credentials
python main.py --sync
```

## Deployment

Runs on a GitHub Actions schedule rather than a server you have to keep on. Because the workflow needs to persist a live Telegram session between scheduled runs, that part has to live in a **separate private repository** — never in a public one.

The workflow is included here as [deploy/run.yml](deploy/run.yml) — a reference copy, kept out of `.github/workflows/` on purpose so this public repo never tries to run it. See [deploy/README.md](deploy/README.md) for the full setup and the reasoning behind that split.

## Status

Phase 1 (collection) through Phase 4 (Calendar sync) are built and running. See [CLAUDE.md](CLAUDE.md) for the detailed architecture notes this project was built against.
