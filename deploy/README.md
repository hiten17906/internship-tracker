# Deployment: GitHub Actions (private repo)

> This describes deploying the scheduler in a **separate, private** repository
> -- not this one. This repo (public) is source code only; the automation
> below needs to persist a live Telegram session between runs, which must
> never sit in a public repo. Push a copy of this code to a private repo and
> follow the steps below there.

Runs `main.py --run-once` on a schedule using GitHub's own servers -- no VM,
no SSH, nothing to keep powered on.

The workflow is `deploy/run.yml` in this repo. It sits there rather than in
`.github/workflows/` on purpose: GitHub schedules any workflow it finds in
`.github/workflows/`, and this public repo has no secrets, so every run would
fail. **Copy it to `.github/workflows/run.yml` in your private repo** -- that
is where it is meant to execute.

## How state persists between runs

Each run checks out the repo (which includes the last committed
`data/tracker.db` and `telegram_tracker.session`), runs the pipeline, then
commits and pushes whatever changed. This is why it's a private repo: the
Telegram session file is a **live login credential**, and once committed,
anyone with read access to the repo can reuse it without your code or 2FA.

**Rules, not suggestions:**
- Never make this repo public.
- Never add a collaborator you wouldn't also hand your Telegram session to.
- If you ever suspect the repo was exposed, revoke the Telegram session from
  Settings -> Devices in the Telegram app immediately, and rotate your
  Gemini/Calendar credentials.

`.env` and `google_credentials.json` are never committed -- the workflow
writes them from GitHub Secrets at the start of each run and deletes them
before committing anything back.

## One-time setup

### Secrets (Settings -> Secrets and variables -> Actions, in the repo)

| Secret | Value |
|---|---|
| `TELEGRAM_API_ID` | from your `.env` |
| `TELEGRAM_API_HASH` | from your `.env` |
| `TELEGRAM_PHONE` | from your `.env` |
| `GEMINI_API_KEY` | from your `.env` |
| `GOOGLE_CREDENTIALS_JSON` | the full contents of `google_credentials.json` |

### First push

The private repo needs to start with a working `telegram_tracker.session` and
`data/google_token.json` already committed -- both are created locally by
running `--sync` and `--calendar-auth` at least once. Otherwise the first run
has nothing to authenticate with, and the Calendar step can't run headlessly.

## Cost -- read this before changing the schedule

Private repos get **2000 free Actions minutes/month**. Every 30 minutes with
pip caching is sized to land comfortably inside that (roughly 1400-1600
min/month depending on run time). Going tighter than every ~20 minutes risks
crossing into paid usage. Check actual usage anytime at
https://github.com/settings/billing -- if it's creeping up, loosen the cron
expression (`*/30 * * * *`) in your private repo's `.github/workflows/run.yml`.

Also note: GitHub deprioritizes scheduled workflows on quiet repos, so a run
can occasionally fire late (sometimes by 10-20+ minutes) -- fine for
tracking deadlines, not something to rely on for split-second timing.

## Manual run / debugging

```
gh workflow run run.yml       # trigger a run right now
gh run list --limit 5         # see recent runs
gh run watch                  # follow the latest run live
```
