"""Detects candidate company-specific channel links inside discovery-feed
messages. This module only *finds* candidates -- it never joins or fetches
from a channel. Resolution/registration happens in main.py, and a channel
only starts being tracked once a human runs --approve.
"""

import re

_INVITE_LINK = re.compile(r"(?:https?://)?t\.me/(?:\+|joinchat/)([a-zA-Z0-9_-]+)")
_USERNAME_LINK = re.compile(r"(?:https?://)?t\.me/([a-zA-Z0-9_]{5,32})(?:/\d+)?")
_MENTION = re.compile(r"(?<![\w@])@([a-zA-Z0-9_]{5,32})")

# Path segments t.me/<x> that aren't channel usernames.
_RESERVED_PATH_SEGMENTS = {"c", "s", "iv", "share", "addstickers", "joinchat"}


def find_channel_candidates(text: str | None) -> list[dict]:
    """Returns candidates as {"kind": "username" | "invite", "value": str},
    deduplicated, in the order first seen."""
    if not text:
        return []

    candidates = []
    seen = set()

    for match in _INVITE_LINK.finditer(text):
        key = ("invite", match.group(1))
        if key not in seen:
            seen.add(key)
            candidates.append({"kind": "invite", "value": match.group(1)})

    # Drop invite links first so their hash isn't also picked up as a "username".
    remaining_text = _INVITE_LINK.sub("", text)

    for match in _USERNAME_LINK.finditer(remaining_text):
        value = match.group(1)
        if value.lower() in _RESERVED_PATH_SEGMENTS:
            continue
        key = ("username", value)
        if key not in seen:
            seen.add(key)
            candidates.append({"kind": "username", "value": value})

    for match in _MENTION.finditer(remaining_text):
        key = ("username", match.group(1))
        if key not in seen:
            seen.add(key)
            candidates.append({"kind": "username", "value": match.group(1)})

    return candidates
