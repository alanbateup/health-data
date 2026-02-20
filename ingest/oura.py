"""Oura Ring REST API v2 → Supabase ingest.

Usage:
    python -m ingest.oura                         # last 7 days
    python -m ingest.oura --backfill 2024-01-01   # full history from date
    python -m ingest.oura --days 30               # last N days
"""

from __future__ import annotations

import argparse
from datetime import date
from typing import Any

import httpx

from ingest.common import (
    default_start,
    get_db,
    get_oura_access_token,
    upsert,
    upsert_heart_rate,
    to_utc_iso,
)

OURA_BASE = "https://api.ouraring.com/v2/usercollection"


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {get_oura_access_token()}"}


def _fetch(client: httpx.Client, endpoint: str, params: dict) -> list[dict]:
    """Fetch all pages from an Oura v2 collection endpoint."""
    url = f"{OURA_BASE}/{endpoint}"
    results: list[dict] = []
    while url:
        resp = client.get(url, params=params, headers=_headers(), timeout=30)
        resp.raise_for_status()
        data = resp.json()
        results.extend(data.get("data", []))
        url = data.get("next_token")  # pagination token
        params = {}  # next_token carries all params
    return results


# ── Readiness ────────────────────────────────────────────────────────────────

def _parse_readiness(record: dict) -> dict[str, Any]:
    c = record.get("contributors", {}) or {}
    return {
        "date": record["day"],
        "score": record.get("score"),
        "temperature_deviation": record.get("temperature_deviation"),
        "temperature_trend_deviation": record.get("temperature_trend_deviation"),
        "hrv_balance": c.get("hrv_balance"),
        "recovery_index": c.get("recovery_index"),
        "resting_heart_rate": c.get("resting_heart_rate"),
        "activity_balance": c.get("activity_balance"),
        "body_temperature": c.get("body_temperature"),
        "previous_day_activity": c.get("previous_day_activity"),
        "previous_night": c.get("previous_night"),
        "sleep_balance": c.get("sleep_balance"),
        "contributors": record.get("contributors"),
    }


def sync_readiness(client: httpx.Client, conn, start: date, end: date) -> None:
    records = _fetch(client, "daily_readiness", {
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
    })
    rows = [_parse_readiness(r) for r in records]
    n = upsert(conn, "oura_daily_readiness", rows)
    print(f"  readiness: {n} rows")


# ── Sleep ─────────────────────────────────────────────────────────────────────

def _parse_sleep(record: dict) -> dict[str, Any]:
    c = record.get("contributors", {}) or {}
    return {
        "date": record["day"],
        "score": record.get("score"),
        "total_sleep_duration": record.get("total_sleep_duration"),
        "rem_sleep_duration": record.get("rem_sleep_duration"),
        "deep_sleep_duration": record.get("deep_sleep_duration"),
        "light_sleep_duration": record.get("light_sleep_duration"),
        "awake_time": record.get("awake_time"),
        "efficiency": c.get("efficiency"),
        "latency": c.get("latency"),
        "restfulness": c.get("restfulness"),
        "timing": c.get("timing"),
        "contributors": record.get("contributors"),
    }


def sync_sleep(client: httpx.Client, conn, start: date, end: date) -> None:
    records = _fetch(client, "daily_sleep", {
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
    })
    rows = [_parse_sleep(r) for r in records]
    n = upsert(conn, "oura_daily_sleep", rows)
    print(f"  sleep:     {n} rows")


# ── Activity ──────────────────────────────────────────────────────────────────

def _parse_activity(record: dict) -> dict[str, Any]:
    c = record.get("contributors", {}) or {}
    return {
        "date": record["day"],
        "score": record.get("score"),
        "steps": record.get("steps"),
        "active_calories": record.get("active_calories"),
        "total_calories": record.get("total_calories"),
        "met_minutes": record.get("met_minutes"),
        "equivalent_walking_distance": record.get("equivalent_walking_distance"),
        "high_activity_time": record.get("high_activity_time"),
        "medium_activity_time": record.get("medium_activity_time"),
        "low_activity_time": record.get("low_activity_time"),
        "sedentary_time": record.get("sedentary_time"),
        "resting_time": record.get("resting_time"),
        "meet_daily_targets": c.get("meet_daily_targets"),
        "move_every_hour": c.get("move_every_hour"),
        "recovery_time": c.get("recovery_time"),
        "stay_active": c.get("stay_active"),
        "training_frequency": c.get("training_frequency"),
        "training_volume": c.get("training_volume"),
        "contributors": record.get("contributors"),
    }


def sync_activity(client: httpx.Client, conn, start: date, end: date) -> None:
    records = _fetch(client, "daily_activity", {
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
    })
    rows = [_parse_activity(r) for r in records]
    n = upsert(conn, "oura_daily_activity", rows)
    print(f"  activity:  {n} rows")


# ── Heart Rate ────────────────────────────────────────────────────────────────

def _parse_hr(record: dict) -> dict[str, Any]:
    return {
        "timestamp": to_utc_iso(record["timestamp"]),
        "bpm": record["bpm"],
        "source": record.get("source"),
    }


def sync_heart_rate(client: httpx.Client, conn, start: date, end: date) -> None:
    # HR endpoint rejects large date ranges — chunk into 30-day windows
    from datetime import timedelta
    total = 0
    chunk_start = start
    while chunk_start <= end:
        chunk_end = min(chunk_start + timedelta(days=29), end)
        records = _fetch(client, "heartrate", {
            "start_datetime": f"{chunk_start.isoformat()}T00:00:00Z",
            "end_datetime": f"{chunk_end.isoformat()}T23:59:59Z",
        })
        rows = [_parse_hr(r) for r in records]
        total += upsert_heart_rate(conn, rows)
        chunk_start = chunk_end + timedelta(days=1)
    print(f"  heart_rate: {total} rows")


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Sync Oura data to Supabase")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--backfill", metavar="YYYY-MM-DD", help="Fetch from this date to today")
    group.add_argument("--days", type=int, default=7, help="Fetch last N days (default: 7)")
    args = parser.parse_args()

    if args.backfill:
        start = date.fromisoformat(args.backfill)
    else:
        start = default_start(args.days)
    end = date.today()

    print(f"Syncing Oura data: {start} → {end}")

    with httpx.Client() as client, get_db() as conn:
        sync_readiness(client, conn, start, end)
        sync_sleep(client, conn, start, end)
        sync_activity(client, conn, start, end)
        sync_heart_rate(client, conn, start, end)

    print("Done.")


if __name__ == "__main__":
    main()
