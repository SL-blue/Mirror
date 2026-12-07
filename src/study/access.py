"""Per-participant access tokens (decision 0024). Person B.

Each participant's personal link carries a long random token:  <MIRROR_PUBLIC_URL>/?p=<id>#t=<token>
The fragment (#t=…) never reaches the server or its logs; the page sends the token as `Authorization: Bearer …`.
Only the token's SHA-256 is stored, in the interaction table `access_token` in the participant's own file, so
deleting the file (withdrawal) also deletes the token. A missing or wrong token, an unknown participant and a
deleted one are indistinguishable to the caller (`check` returns False for all of them).

A plain SHA-256 is enough: the token has 256 bits of randomness, so there is nothing to brute-force.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from pathlib import Path
from urllib.parse import quote, urlsplit

from src import clock, db, settings
from src.interaction import store

TOKEN_BYTES = 32
DEFAULT_PUBLIC_URL = "http://127.0.0.1:8000"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_DUMMY_HASH = hashlib.sha256(b"no participant").hexdigest()


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue(conn: sqlite3.Connection, participant_id: str) -> str:
    """Make a new token for this participant and store its hash, replacing any earlier one (the old link stops
    working). Returns the token: the only time it exists in readable form."""
    token = secrets.token_urlsafe(TOKEN_BYTES)
    with db.write_transaction(conn):
        conn.execute("INSERT INTO access_token (participant_id, token_sha256, created_at) VALUES (?, ?, ?) "
                     "ON CONFLICT (participant_id) DO UPDATE SET token_sha256 = excluded.token_sha256, "
                     "created_at = excluded.created_at",
                     (participant_id, _hash(token), db.to_db_time(clock.now())))
    return token


def check(participant_id: str, token: str | None, data_dir: str | Path | None = None) -> bool:
    """True only if the participant's file exists and the token matches the stored hash. Compares in constant
    time, and still compares against a dummy hash when there is no file or no token, so timing doesn't tell
    an unknown participant from a wrong token."""
    stored = None
    try:
        conn = store.open_participant(participant_id, data_dir)
    except (LookupError, ValueError):
        conn = None
    if conn is not None:
        try:
            row = conn.execute("SELECT token_sha256 FROM access_token WHERE participant_id = ?",
                               (participant_id,)).fetchone()
            stored = row[0] if row else None
        finally:
            conn.close()
    given = _hash(token) if token else _DUMMY_HASH
    match = hmac.compare_digest(given, stored or _DUMMY_HASH)
    return bool(token) and stored is not None and match


def bearer(authorization: str | None) -> str | None:
    """The token from an `Authorization: Bearer <token>` header, or None."""
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer":
        return None
    return value.strip() or None


def personal_link(participant_id: str, token: str, base_url: str | None = None) -> str:
    base = (base_url or settings.get("MIRROR_PUBLIC_URL") or DEFAULT_PUBLIC_URL).rstrip("/")
    return f"{base}/?p={quote(participant_id)}#t={quote(token)}"


def insecure_link_warning(link: str) -> str | None:
    """A warning when a personal link would carry the token over plain http to another machine, else None.
    For the trial the participant reaches the app only over HTTPS (a tunnel service that provides it, or a reverse
    proxy with a certificate) and MIRROR_PUBLIC_URL is that https address (README, "Running it for the trial")."""
    parts = urlsplit(link)
    if parts.scheme == "https" or (parts.hostname or "").lower() in LOCAL_HOSTS:
        return None
    return (f"WARNING: this link is not https ({parts.scheme}://{parts.hostname}). The token would cross the network "
            "unencrypted. Set MIRROR_PUBLIC_URL to the trial's https address, then run "
            "`dev token <id> --rotate` for a new link.")
