"""Application entry point."""

import argparse
import asyncio

from src import calendar_sync, config, database, discovery, extraction, telegram_client


def register_channels(conn, registrations: list[list[str]]) -> None:
    for telegram_id, channel_type, name in registrations:
        database.upsert_channel(conn, telegram_id=int(telegram_id), name=name, channel_type=channel_type)
        print(f"Registered [{channel_type}] {name} ({telegram_id})")


def print_tracked_channels(conn, statuses: set[str] | None = None) -> None:
    channels = database.list_channels(conn)
    if statuses:
        channels = [c for c in channels if c["status"] in statuses]
    print(f"\n{len(channels)} channel(s):\n")
    for ch in channels:
        print(f"  [{ch['channel_type']:>9}] [{ch['status']:>16}] {ch['telegram_id']:>15}  {ch['name']}")


def set_channel_statuses(conn, telegram_ids: list[str], status: str) -> None:
    for telegram_id in telegram_ids:
        database.set_channel_status(conn, telegram_id=int(telegram_id), status=status)
        print(f"Set {telegram_id} -> {status}")


def run_extraction(conn) -> None:
    """Runs AI event extraction for every active company channel's unprocessed
    messages. Extracted events land as 'pending_review' -- nothing here ever
    touches Google Calendar."""
    company_channels = [
        c for c in database.list_channels(conn) if c["channel_type"] == "company" and c["status"] == "active"
    ]
    total_new = 0
    total_updated = 0

    for ch in company_channels:
        cursor = ch["last_extracted_message_id"] or 0
        new_messages = database.get_messages_after(conn, ch["id"], cursor)
        if not new_messages:
            continue

        context_messages = database.get_recent_messages(conn, ch["id"], cursor, limit=5)
        open_events = database.list_open_events(conn, ch["id"])
        try:
            results = extraction.extract_events(ch["name"], context_messages, new_messages, open_events)
        except extraction.ExtractionError:
            raise  # missing API key -- not worth retrying other channels either
        except Exception as e:
            # Transient Gemini errors (quota, overload, network) shouldn't take down
            # the whole run -- leave this channel's cursor where it was and retry
            # next time, but let sync/discovery results for this run still commit.
            print(f"  [skip] {ch['name']}: extraction failed ({e})")
            continue
        latest_message_id = new_messages[-1]["id"]

        for ev in results:
            matched_id = ev.get("matched_event_id")
            if matched_id:
                database.update_event(
                    conn, matched_id, ev["event_type"], ev["title"],
                    ev.get("description"), ev.get("event_datetime"), latest_message_id,
                )
                total_updated += 1
                print(f"  [updated] #{matched_id} {ev['title']}  ({ch['name']})")
            else:
                event_id = database.insert_event(
                    conn, ch["id"], ev["event_type"], ev["title"],
                    ev.get("description"), ev.get("event_datetime"), latest_message_id,
                )
                total_new += 1
                print(f"  [new #{event_id}] {ev['title']}  ({ch['name']})")

        max_id = max(m["telegram_message_id"] for m in new_messages)
        database.update_last_extracted_message_id(conn, ch["telegram_id"], max_id)

    print(f"\nExtraction: {total_new} new event(s), {total_updated} updated. Review with --list-events, "
          "approve with --confirm-event before they can be synced to Calendar.")


def print_events(conn, statuses: set[str] | None = None) -> None:
    events = database.list_events(conn, statuses=statuses)
    print(f"\n{len(events)} event(s):\n")
    for e in events:
        when = e["event_datetime"] or "(no date)"
        print(f"  #{e['id']:<4} [{e['status']:>14}] [{e['event_type']:>18}] {when:<20} {e['title']}  ({e['channel_name']})")


def confirm_events(conn, event_ids: list[str]) -> None:
    for event_id in event_ids:
        database.set_event_status(conn, int(event_id), "confirmed")
        print(f"Confirmed event #{event_id}")


def cancel_events(conn, event_ids: list[str]) -> None:
    for event_id in event_ids:
        database.set_event_status(conn, int(event_id), "cancelled")
        print(f"Cancelled event #{event_id}")


def run_calendar_sync(conn) -> None:
    events = database.list_events_to_sync(conn)
    synced = 0
    skipped = 0
    for e in events:
        try:
            calendar_event_id = calendar_sync.sync_event_to_calendar(e)
        except calendar_sync.SkippedEvent as err:
            print(f"  [skip] {err}")
            skipped += 1
            continue
        except calendar_sync.CalendarAuthError:
            raise  # not authorized at all -- not worth retrying other events either
        except Exception as e_err:
            # Transient Calendar API errors (quota, network) shouldn't take down the run.
            print(f"  [skip] event #{e['id']}: calendar sync failed ({e_err})")
            skipped += 1
            continue
        database.mark_event_synced(conn, e["id"], calendar_event_id)
        print(f"  #{e['id']} {e['title']} -> calendar event {calendar_event_id}")
        synced += 1
    print(f"\nCalendar sync: {synced} synced, {skipped} skipped.")


async def scan_discovery(client, conn) -> None:
    """Scans unprocessed messages in active discovery channels for links to
    company-specific channels. Public channels get registered as
    pending_approval (never active, never auto-joined). Private invite-only
    links can't be resolved without joining, so they're just reported."""
    discovery_channels = [
        c for c in database.list_channels(conn) if c["channel_type"] == "discovery" and c["status"] == "active"
    ]
    unresolved_invites = []
    registered = 0
    already_known = 0

    for ch in discovery_channels:
        cursor = ch["last_extracted_message_id"] or 0
        messages = database.get_messages_after(conn, ch["id"], cursor)
        max_id = cursor
        for msg in messages:
            max_id = max(max_id, msg["telegram_message_id"])
            for candidate in discovery.find_channel_candidates(msg["message_text"]):
                if candidate["kind"] == "invite":
                    unresolved_invites.append((msg["message_link"], candidate["value"]))
                    continue

                resolved = await telegram_client.resolve_public_channel(client, candidate["value"])
                if not resolved:
                    continue
                existing = database.get_channel_by_telegram_id(conn, resolved["telegram_id"])
                if existing:
                    already_known += 1
                    continue
                database.upsert_channel(
                    conn,
                    telegram_id=resolved["telegram_id"],
                    name=resolved["name"],
                    username=resolved["username"],
                    channel_type="company",
                    status="pending_approval",
                    discovered_from_message_id=msg["id"],
                )
                registered += 1
                print(f"  [pending_approval] {resolved['name']} ({resolved['telegram_id']}) -- from {msg['message_link']}")
        if max_id != cursor:
            database.update_last_extracted_message_id(conn, ch["telegram_id"], max_id)

    print(f"\nDiscovery scan: {registered} new pending, {already_known} already known.")
    if unresolved_invites:
        print(f"\n{len(unresolved_invites)} private invite link(s) need manual review (can't resolve without joining):")
        for message_link, invite_hash in unresolved_invites:
            print(f"  +{invite_hash}  (seen in {message_link})")
        print("Join manually in Telegram, then find the channel with --list-channels and add it with --register.")


async def run(list_channels: bool, sync: bool, scan_discovery_flag: bool, run_once: bool) -> None:
    conn = database.connect(config.DB_PATH)
    database.init_db(conn)
    print(f"Database ready at {config.DB_PATH}")

    client = telegram_client.get_client()
    await telegram_client.authenticate(client)
    me = await client.get_me()
    username = f"@{me.username}" if me.username else "(no username)"
    print(f"Authenticated as {me.first_name} {username}")

    if list_channels:
        channels = await telegram_client.list_accessible_channels(client)
        print(f"\nFound {len(channels)} accessible channels/groups:\n")
        for ch in channels:
            print(f"  {ch['id']:>15}  {ch['name']}")

    if sync or run_once:
        tracked = [c for c in database.list_channels(conn) if c["status"] == "active"]
        print(f"\nSyncing {len(tracked)} active channel(s)...\n")
        for ch in tracked:
            count = await telegram_client.fetch_new_messages(client, conn, ch)
            print(f"  {ch['name']:<45} +{count} new message(s)")

    if scan_discovery_flag or run_once:
        print("\nScanning discovery channels for company channel links...\n")
        await scan_discovery(client, conn)

    await client.disconnect()

    if run_once:
        print("\nRunning event extraction...\n")
        try:
            run_extraction(conn)
        except extraction.ExtractionError as e:
            print(f"Extraction skipped: {e}")

        print("\nRunning calendar sync...\n")
        try:
            run_calendar_sync(conn)
        except calendar_sync.CalendarAuthError as e:
            print(f"Calendar sync skipped: {e}")

    conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Internship feed tracker")
    parser.add_argument(
        "--list-channels",
        action="store_true",
        help="List all channels/groups your account can access (name + ID) [requires Telegram login]",
    )
    parser.add_argument(
        "--register",
        nargs=3,
        metavar=("TELEGRAM_ID", "TYPE", "NAME"),
        action="append",
        default=[],
        help="Register a channel for tracking, e.g. --register -1004235605448 discovery 'Internship Feed 2027'. "
        "TYPE is 'discovery' or 'company'. Repeatable. DB-only, no Telegram login needed.",
    )
    parser.add_argument(
        "--list-tracked",
        action="store_true",
        help="List channels currently registered in the database. DB-only, no Telegram login needed.",
    )
    parser.add_argument(
        "--list-pending",
        action="store_true",
        help="List channels awaiting approval. DB-only, no Telegram login needed.",
    )
    parser.add_argument(
        "--approve",
        nargs="+",
        metavar="TELEGRAM_ID",
        default=[],
        help="Approve pending channel(s) for tracking (sets status=active). DB-only.",
    )
    parser.add_argument(
        "--reject",
        nargs="+",
        metavar="TELEGRAM_ID",
        default=[],
        help="Reject pending channel(s) (sets status=ignored). DB-only.",
    )
    parser.add_argument(
        "--sync",
        action="store_true",
        help="Fetch new messages for all active tracked channels [requires Telegram login]",
    )
    parser.add_argument(
        "--scan-discovery",
        action="store_true",
        help="Scan discovery channels for links to company channels and register candidates as "
        "pending_approval [requires Telegram login]",
    )
    parser.add_argument(
        "--extract",
        action="store_true",
        help="Run AI event extraction on new messages in active company channels. DB + Gemini API only, "
        "no Telegram login needed. Requires GEMINI_API_KEY in .env.",
    )
    parser.add_argument(
        "--list-events",
        action="store_true",
        help="List extracted events. DB-only, no Telegram login needed.",
    )
    parser.add_argument(
        "--confirm-event",
        nargs="+",
        metavar="EVENT_ID",
        default=[],
        help="Confirm event(s) for Calendar sync (sets status=confirmed). DB-only.",
    )
    parser.add_argument(
        "--cancel-event",
        nargs="+",
        metavar="EVENT_ID",
        default=[],
        help="Cancel event(s) (sets status=cancelled). DB-only.",
    )
    parser.add_argument(
        "--calendar-auth",
        action="store_true",
        help="One-time interactive Google Calendar OAuth flow. MUST be run on a machine with a "
        "browser (not a headless server). Requires google_credentials.json (see deploy/README.md).",
    )
    parser.add_argument(
        "--calendar-sync",
        action="store_true",
        help="Push confirmed events to your primary Google Calendar (create new / update changed). "
        "DB + Calendar API only, no Telegram login needed.",
    )
    parser.add_argument(
        "--run-once",
        action="store_true",
        help="Full pipeline pass: sync -> scan-discovery -> extract -> calendar-sync, then exit. "
        "This is what the deploy/ systemd timer invokes on a schedule.",
    )
    args = parser.parse_args()

    if args.calendar_auth:
        try:
            calendar_sync.run_local_oauth()
            print(f"Google Calendar authorized. Token saved to {config.GOOGLE_CALENDAR_TOKEN_PATH}")
        except calendar_sync.CalendarAuthError as e:
            print(f"Error: {e}")
        return

    # DB-only operations: no need to touch Telegram/auth for these.
    db_only = (
        args.register or args.list_tracked or args.list_pending or args.approve or args.reject
        or args.extract or args.list_events or args.confirm_event or args.cancel_event or args.calendar_sync
    )
    if db_only:
        conn = database.connect(config.DB_PATH)
        database.init_db(conn)
        if args.register:
            register_channels(conn, args.register)
        if args.approve:
            set_channel_statuses(conn, args.approve, "active")
        if args.reject:
            set_channel_statuses(conn, args.reject, "ignored")
        if args.list_tracked:
            print_tracked_channels(conn)
        if args.list_pending:
            print_tracked_channels(conn, statuses={"pending_approval"})
        if args.extract:
            try:
                run_extraction(conn)
            except extraction.ExtractionError as e:
                print(f"Error: {e}")
                conn.close()
                return
        if args.confirm_event:
            confirm_events(conn, args.confirm_event)
        if args.cancel_event:
            cancel_events(conn, args.cancel_event)
        if args.list_events:
            print_events(conn)
        if args.calendar_sync:
            try:
                run_calendar_sync(conn)
            except calendar_sync.CalendarAuthError as e:
                print(f"Error: {e}")
        conn.close()
        return

    asyncio.run(run(
        list_channels=args.list_channels,
        sync=args.sync,
        scan_discovery_flag=args.scan_discovery,
        run_once=args.run_once,
    ))


if __name__ == "__main__":
    main()
