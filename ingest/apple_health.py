"""Apple Health (via Health Export CSV) → Supabase ingest.

Health Export CSV saves a single wide CSV to iCloud Drive with one row per day
and all metrics as columns named like "Step count(count)".

Usage:
    python -m ingest.apple_health                       # scan iCloud folder
    python -m ingest.apple_health --path /path/to.csv   # specific file
    python -m ingest.apple_health --force               # reprocess all files
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from pathlib import Path
from typing import Any

from ingest.common import get_db, upsert

# Default iCloud Drive export folder
ICLOUD_EXPORT_DIR = Path(
    os.path.expanduser(
        "~/Library/Mobile Documents/com~apple~CloudDocs/Apple health"
    )
)

PROCESSED_MARKER = Path("~/.health_data_apple_processed").expanduser()


# ── Processed-file tracking ───────────────────────────────────────────────────

def _file_key(path: Path) -> str:
    st = path.stat()
    return f"{path.name}:{st.st_size}"


def _load_processed() -> set[str]:
    if PROCESSED_MARKER.exists():
        return set(PROCESSED_MARKER.read_text().splitlines())
    return set()


def _mark_processed(path: Path) -> None:
    existing = _load_processed()
    existing.add(_file_key(path))
    PROCESSED_MARKER.write_text("\n".join(sorted(existing)))


def _is_processed(path: Path) -> bool:
    return _file_key(path) in _load_processed()


# ── Column → field mappings ───────────────────────────────────────────────────

def _f(v: str) -> float | None:
    """Parse a CSV value to float, returning None if blank."""
    v = v.strip()
    return float(v) if v else None


def _i(v: str) -> int | None:
    f = _f(v)
    return int(f) if f is not None else None


def _parse_row(date: str, row: dict[str, str]) -> dict[str, dict]:
    """Map a CSV row into per-table dicts. Returns only tables with data."""
    results: dict[str, dict] = {}

    # ── apple_health_daily ────────────────────────────────────────────────────
    daily: dict[str, Any] = {"date": date}
    daily["steps"]               = _i(row.get("Step count(count)", ""))
    daily["active_energy_kcal"]  = _f(row.get("Active energy burned(kcal)", ""))
    daily["basal_energy_kcal"]   = _f(row.get("Basal energy burned(kcal)", ""))
    daily["exercise_minutes"]    = _i(row.get("Exercise time(min)", ""))
    daily["stand_hours"]         = _i(row.get("Apple Watch stand hours(hr)", ""))
    daily["flights_climbed"]     = _i(row.get("Flights climbed(count)", ""))
    # km → m
    dist_km = _f(row.get("Distance walking / running(km)", ""))
    daily["distance_walking_running_m"] = dist_km * 1000 if dist_km is not None else None

    if any(v is not None for k, v in daily.items() if k != "date"):
        results["apple_health_daily"] = daily

    # ── apple_health_heart ────────────────────────────────────────────────────
    heart: dict[str, Any] = {"date": date}
    heart["resting_hr"] = _i(row.get("Resting heart rate(count/min)", ""))
    heart["avg_hr"]     = _i(row.get("Heart rate(count/min)", ""))
    heart["hrv_sdnn"]   = _f(row.get("Heart rate variability(ms)", ""))
    heart["min_hr"]     = None
    heart["max_hr"]     = None

    if any(v is not None for k, v in heart.items() if k != "date"):
        results["apple_health_heart"] = heart

    # ── apple_health_sleep ────────────────────────────────────────────────────
    sleep: dict[str, Any] = {"date": date}
    sleep["in_bed_minutes"]  = _i(row.get("Sleep analysis - in bed(hr)", ""))
    sleep["asleep_minutes"]  = _i(row.get("Sleep analysis - asleep(hr)", ""))
    sleep["deep_minutes"]    = _i(row.get("Sleep analysis - deep(hr)", ""))
    sleep["rem_minutes"]     = _i(row.get("Sleep analysis - REM(hr)", ""))
    sleep["core_minutes"]    = _i(row.get("Sleep analysis - core(hr)", ""))
    sleep["awake_minutes"]   = _i(row.get("Sleep analysis - awake(hr)", ""))

    # Convert hours → minutes if values look like hours
    for k in ["in_bed_minutes", "asleep_minutes", "deep_minutes",
              "rem_minutes", "core_minutes", "awake_minutes"]:
        if sleep[k] is not None:
            sleep[k] = sleep[k] * 60

    if any(v is not None for k, v in sleep.items() if k != "date"):
        results["apple_health_sleep"] = sleep

    # ── apple_health_body ─────────────────────────────────────────────────────
    body: dict[str, Any] = {"date": date}
    body["weight_kg"]       = _f(row.get("Body weight(kg)", "") or
                                  row.get("Body mass(kg)", ""))
    body["body_fat_pct"]    = _f(row.get("Body fat percentage(%)", ""))
    body["bmi"]             = _f(row.get("Body mass index(count)", ""))
    body["lean_body_mass_kg"] = _f(row.get("Lean body mass(kg)", ""))

    if any(v is not None for k, v in body.items() if k != "date"):
        results["apple_health_body"] = body

    return results


# ── Ingest a single file ──────────────────────────────────────────────────────

def ingest_file(path: Path, conn) -> None:
    print(f"Processing: {path.name}")

    table_rows: dict[str, list[dict]] = {
        "apple_health_daily": [],
        "apple_health_heart": [],
        "apple_health_sleep": [],
        "apple_health_body":  [],
    }

    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            date = row.get("Date", "").strip()
            if not date:
                continue
            parsed = _parse_row(date, row)
            for table, data in parsed.items():
                table_rows[table].append(data)

    for table, rows in table_rows.items():
        n = upsert(conn, table, rows) if rows else 0
        if n:
            print(f"  {table}: {n} rows")

    _mark_processed(path)


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Sync Apple Health CSV data to Supabase")
    parser.add_argument("--path", metavar="FILE", help="Process a specific CSV file")
    parser.add_argument(
        "--dir",
        metavar="DIR",
        default=str(ICLOUD_EXPORT_DIR),
        help=f"iCloud export directory (default: {ICLOUD_EXPORT_DIR})",
    )
    parser.add_argument("--force", action="store_true", help="Reprocess already-processed files")
    args = parser.parse_args()

    if args.path:
        files = [Path(args.path)]
    else:
        export_dir = Path(args.dir)
        if not export_dir.exists():
            sys.exit(
                f"Export directory not found: {export_dir}\n"
                "Use --path to specify a file, or --dir to set a custom directory."
            )
        files = sorted(export_dir.glob("*.csv"))
        if not files:
            print(f"No CSV files found in {export_dir}")
            return

    with get_db() as conn:
        processed = 0
        for f in files:
            if not args.force and _is_processed(f):
                print(f"Skipping (already processed): {f.name}")
                continue
            ingest_file(f, conn)
            processed += 1

    print(f"\nDone. {processed} file(s) processed.")


if __name__ == "__main__":
    main()
