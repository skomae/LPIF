"""Name a server failure, and shrink it to one line.

A local server under memory pressure answers a perfectly good prompt with a 400 and a paragraph
about its own RAM. That paragraph belongs in the transcript as evidence, but it is not a thing to
show a player as a finish reason and it is certainly not a thing to feed back to the model as a
game observation. So every failure is classified here (`classify_error`) and shrunk here
(`short_reason`), once, for every provider that talks to an HTTP server.
"""

from __future__ import annotations

import re

# The server is up but has no room for this request *right now*: worth waiting and asking again.
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})

# The server saying, in its own words, that the limit is its own resources.
RESOURCE_WORDS = (
    "memory guard", "out of memory", "rate limit", "too many requests",
    "context length", "context_length", "reduce context", "maximum context",
)

_OOM = re.compile(r"\boom\b")     # not "room", "zoom" or "boom"

_STATUS_TEXT = {
    400: "bad request", 429: "rate limited", 500: "internal error",
    502: "bad gateway", 503: "unavailable", 504: "gateway timeout",
}


def is_resource_error(status: int | None, message: str) -> bool:
    low = (message or "").lower()
    return status in RETRYABLE_STATUS or bool(_OOM.search(low)) or any(w in low for w in RESOURCE_WORDS)


def classify_error(status: int | None, message: str, *, no_tools: bool = False) -> str:
    """'server_resource', 'protocol', 'auth', or '' (anything else).

    `no_tools` short-circuits every other test: a server that says this model cannot call tools is
    describing the request, not its own memory, and the caller downgrades the protocol instead of
    waiting for it to have more room.
    """
    if no_tools:
        return "protocol"
    if status in (401, 403, 404):
        return "auth"
    if is_resource_error(status, message):
        return "server_resource"
    if status is not None and 400 <= status < 500:
        return "protocol"
    return ""


def short_reason(server: str, status: int | None, message: str) -> str:
    """One line a player can act on: 'omlx 400 memory guard (server RAM pressure)'."""
    low = (message or "").lower()
    if "memory guard" in low:
        what = "memory guard (server RAM pressure)"
    elif "out of memory" in low or _OOM.search(low):
        what = "out of memory (server RAM pressure)"
    elif any(w in low for w in ("context length", "context_length", "reduce context", "maximum context")):
        what = "context too long for the server"
    elif status == 429 or "rate limit" in low or "too many requests" in low:
        what = "rate limited"
    elif status in _STATUS_TEXT:
        what = _STATUS_TEXT[status]
    else:
        what = "server error"
    return f"{server}{f' {status}' if status else ''} {what}"
