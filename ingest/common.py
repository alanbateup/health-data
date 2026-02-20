"""Shared utilities: Supabase/Postgres client, date helpers, upsert, Oura tokens."""

from __future__ import annotations

import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import psycopg
from dotenv import load_dotenv, set_key
from psycopg.types.json import Jsonb

load_dotenv()

# ── Oura token management ─────────────────────────────────────────────────────

_OURA_TOKEN_URL = "https://api.ouraring.com/oauth/token"
_ENV_PATH = Path(__file__).parent.parent / ".env"


def get_oura_access_token() -> str:
    """Return a valid Oura access token, refreshing if a refresh token is present.

    Token precedence:
      1. If OURA_REFRESH_TOKEN is set → refresh to get a fresh access token
         (saves new OURA_ACCESS_TOKEN + OURA_REFRESH_TOKEN back to .env)
      2. Else fall back to OURA_ACCESS_TOKEN (manually issued, expires in 30 days)
      3. Fail with a clear error if neither is present
    """
    refresh_token = os.environ.get("OURA_REFRESH_TOKEN", "").strip()
    if refresh_token:
        return _refresh_token(refresh_token)

    access_token = os.environ.get("OURA_ACCESS_TOKEN", "").strip()
    if access_token:
        return access_token

    sys.exit(
        "No Oura credentials found in .env.\n"
        "Run: python scripts/auth.py  to complete the OAuth2 setup."
    )


def _refresh_token(refresh_token: str) -> str:
    """Exchange a refresh token for a new access token. Saves both to .env."""
    client_id = os.environ.get("OURA_CLIENT_ID", "").strip()
    client_secret = os.environ.get("OURA_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        sys.exit(
            "OURA_CLIENT_ID and OURA_CLIENT_SECRET must be set in .env to refresh tokens.\n"
            "Run: python scripts/auth.py"
        )

    try:
        resp = httpx.post(
            _OURA_TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": client_id,
                "client_secret": client_secret,
            },
            timeout=15,
        )
        resp.raise_for_status()
    except httpx.HTTPStatusError as exc:
        sys.exit(
            f"Token refresh failed ({exc.response.status_code}): {exc.response.text}\n"
            "Your refresh token may have expired. Run: python scripts/auth.py"
        )

    tokens = resp.json()
    new_access = tokens.get("access_token", "")
    new_refresh = tokens.get("refresh_token", "")

    if not new_access:
        sys.exit(f"Unexpected token refresh response: {tokens}")

    if not _ENV_PATH.exists():
        _ENV_PATH.touch()
    set_key(str(_ENV_PATH), "OURA_ACCESS_TOKEN", new_access)
    if new_refresh:
        set_key(str(_ENV_PATH), "OURA_REFRESH_TOKEN", new_refresh)

    # Update in-process env so subsequent calls within the same run use the new token
    os.environ["OURA_ACCESS_TOKEN"] = new_access
    if new_refresh:
        os.environ["OURA_REFRESH_TOKEN"] = new_refresh

    return new_access


def get_db() -> psycopg.Connection:
    """Return a psycopg3 connection using DATABASE_URL from .env."""
    url = os.environ["DATABASE_URL"]
    return psycopg.connect(url, prepare_threshold=None)


def date_range(start: date, end: date | None = None) -> tuple[str, str]:
    """Return (start_str, end_str) in YYYY-MM-DD format.

    If end is None, defaults to today.
    """
    if end is None:
        end = date.today()
    return start.isoformat(), end.isoformat()


def default_start(days_back: int = 7) -> date:
    """Return a date N days before today (default 7)."""
    return date.today() - timedelta(days=days_back)


def upsert(
    conn: psycopg.Connection,
    table: str,
    rows: list[dict[str, Any]],
    conflict_column: str = "date",
) -> int:
    """Upsert a list of row dicts into *table*.

    Uses ON CONFLICT (conflict_column) DO UPDATE SET for all non-PK columns.
    Returns the number of rows upserted.
    """
    if not rows:
        return 0

    columns = list(rows[0].keys())
    if conflict_column not in columns:
        raise ValueError(f"conflict_column '{conflict_column}' not in row keys: {columns}")

    col_list = ", ".join(columns)
    placeholders = ", ".join(f"%({c})s" for c in columns)
    update_set = ", ".join(
        f"{c} = EXCLUDED.{c}" for c in columns if c != conflict_column
    )

    sql = (
        f"INSERT INTO {table} ({col_list}) VALUES ({placeholders}) "
        f"ON CONFLICT ({conflict_column}) DO UPDATE SET {update_set}"
    )

    # Wrap any dict/list values as Jsonb so psycopg3 can adapt them
    prepared = [
        {k: Jsonb(v) if isinstance(v, (dict, list)) else v for k, v in row.items()}
        for row in rows
    ]

    with conn.cursor() as cur:
        cur.executemany(sql, prepared)
    conn.commit()
    return len(rows)


def upsert_heart_rate(
    conn: psycopg.Connection,
    rows: list[dict[str, Any]],
) -> int:
    """Upsert oura_heart_rate rows (PK is timestamp, not date)."""
    return upsert(conn, "oura_heart_rate", rows, conflict_column="timestamp")


def to_utc_iso(ts: str) -> str:
    """Normalise an ISO-8601 timestamp to UTC with timezone info."""
    # Python 3.9 fromisoformat doesn't handle 'Z' suffix — replace with +00:00
    ts = ts.replace("Z", "+00:00")
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()
