"""Telegram authentication and message fetching."""

import sqlite3

from telethon import TelegramClient, utils as telethon_utils
from telethon.errors import RPCError
from telethon.tl.types import Channel, Chat

from src import config, database


def get_client() -> TelegramClient:
    return TelegramClient(config.SESSION_NAME, config.API_ID, config.API_HASH)


async def authenticate(client: TelegramClient) -> None:
    """Connects and logs in. First run prompts for the Telegram login code
    (and 2FA password, if set) on the console; later runs reuse the saved
    session file silently.
    """
    await client.start(phone=config.PHONE)


async def list_accessible_channels(client: TelegramClient) -> list[dict]:
    """Returns name + id for every channel/group the account can currently see."""
    results = []
    async for dialog in client.iter_dialogs():
        entity = dialog.entity
        if isinstance(entity, (Channel, Chat)):
            results.append({"id": dialog.id, "name": dialog.name})
    return results


def _message_link_base(telegram_id: int, username: str | None) -> str:
    if username:
        return f"https://t.me/{username}"
    marked = str(telegram_id)
    internal_id = marked[4:] if marked.startswith("-100") else marked.lstrip("-")
    return f"https://t.me/c/{internal_id}"


async def fetch_new_messages(client: TelegramClient, conn: sqlite3.Connection, channel_row: sqlite3.Row) -> int:
    """Fetches messages newer than the channel's sync bookmark, stores them,
    and advances the bookmark. Returns the number of messages fetched."""
    telegram_id = channel_row["telegram_id"]
    entity = await client.get_entity(telegram_id)
    min_id = channel_row["last_synced_message_id"] or 0
    link_base = _message_link_base(telegram_id, getattr(entity, "username", None))

    count = 0
    max_id = min_id
    async for message in client.iter_messages(entity, min_id=min_id, reverse=True):
        database.insert_message(
            conn,
            channel_id=channel_row["id"],
            channel_telegram_id=telegram_id,
            channel_name=channel_row["name"],
            telegram_message_id=message.id,
            message_text=message.text,
            sent_at=message.date.isoformat() if message.date else None,
            edited_at=message.edit_date.isoformat() if message.edit_date else None,
            message_link=f"{link_base}/{message.id}",
        )
        max_id = max(max_id, message.id)
        count += 1

    if max_id != min_id:
        database.update_last_synced_message_id(conn, telegram_id, max_id)

    return count


async def resolve_public_channel(client: TelegramClient, username: str) -> dict | None:
    """Resolves a public @username to channel info, without joining it.
    Returns None if it doesn't exist or isn't a channel (e.g. it's a person)."""
    try:
        entity = await client.get_entity(username)
    except (ValueError, RPCError):
        return None
    if not isinstance(entity, Channel):
        return None
    return {
        "telegram_id": telethon_utils.get_peer_id(entity),
        "name": getattr(entity, "title", username),
        "username": getattr(entity, "username", None),
    }
