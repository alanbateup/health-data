"""MCP server exposing personal health data from Supabase to Claude.

Tools:
  query_health      — run arbitrary read-only SQL
  get_summary       — sleep + readiness + activity for a date range
  get_trends        — rolling average for a metric
  get_correlations  — surface metric relationships

Run:
    python -m mcp.server

Add to ~/.claude/mcp.json:
    {
      "mcpServers": {
        "health": {
          "command": "python",
          "args": ["-m", "mcp.server"],
          "cwd": "/Users/alanbateup/Projects/health-data"
        }
      }
    }
"""

from __future__ import annotations

import os
import sys
from typing import Any

import psycopg
from dotenv import load_dotenv
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

load_dotenv()

app = Server("health-data")

# ── DB helper ─────────────────────────────────────────────────────────────────

def _db() -> psycopg.Connection:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL not set in .env")
    return psycopg.connect(url)


def _run_sql(sql: str, params: tuple = ()) -> list[dict]:
    """Execute a SELECT and return list of dicts."""
    with _db() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            cols = [d[0] for d in cur.description]
            return [dict(zip(cols, row)) for row in cur.fetchall()]


def _json_safe(rows: list[dict]) -> list[dict]:
    """Convert non-JSON-serialisable types (date, Decimal) to strings."""
    import datetime, decimal
    result = []
    for row in rows:
        clean = {}
        for k, v in row.items():
            if isinstance(v, (datetime.date, datetime.datetime)):
                clean[k] = v.isoformat()
            elif isinstance(v, decimal.Decimal):
                clean[k] = float(v)
            else:
                clean[k] = v
        result.append(clean)
    return result


# ── Tool definitions ──────────────────────────────────────────────────────────

TOOLS = [
    Tool(
        name="query_health",
        description=(
            "Run a read-only SQL SELECT query against the health database. "
            "Tables: oura_daily_readiness, oura_daily_sleep, oura_daily_activity, "
            "oura_heart_rate, apple_health_daily, apple_health_heart, "
            "apple_health_sleep, apple_health_body, apple_health_workouts."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "sql": {
                    "type": "string",
                    "description": "A read-only SQL SELECT statement.",
                }
            },
            "required": ["sql"],
        },
    ),
    Tool(
        name="get_summary",
        description=(
            "Return a combined daily summary: Oura sleep + readiness + activity, "
            "and Apple Health daily metrics for a date range."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "start_date": {
                    "type": "string",
                    "description": "Start date YYYY-MM-DD (inclusive)",
                },
                "end_date": {
                    "type": "string",
                    "description": "End date YYYY-MM-DD (inclusive). Defaults to today.",
                },
            },
            "required": ["start_date"],
        },
    ),
    Tool(
        name="get_trends",
        description=(
            "Return a rolling N-day average for a specific metric. "
            "Useful for spotting trends in HRV, sleep score, steps, etc."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "metric": {
                    "type": "string",
                    "description": (
                        "Metric name, e.g. 'hrv_balance', 'sleep_score', 'steps', "
                        "'resting_heart_rate', 'readiness_score', 'active_calories'."
                    ),
                },
                "days": {
                    "type": "integer",
                    "description": "Number of past days to include (default: 30)",
                },
                "window": {
                    "type": "integer",
                    "description": "Rolling average window in days (default: 7)",
                },
            },
            "required": ["metric"],
        },
    ),
    Tool(
        name="get_correlations",
        description=(
            "Surface Pearson correlations between key health metrics "
            "over the last N days (default 90). Returns a ranked list "
            "of metric pairs and their correlation coefficients."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "days": {
                    "type": "integer",
                    "description": "Number of past days to analyse (default: 90)",
                }
            },
        },
    ),
]


# ── Tool handlers ─────────────────────────────────────────────────────────────

@app.list_tools()
async def list_tools() -> list[Tool]:
    return TOOLS


@app.call_tool()
async def call_tool(name: str, arguments: dict[str, Any]) -> list[TextContent]:
    import json

    try:
        if name == "query_health":
            result = _handle_query(arguments)
        elif name == "get_summary":
            result = _handle_summary(arguments)
        elif name == "get_trends":
            result = _handle_trends(arguments)
        elif name == "get_correlations":
            result = _handle_correlations(arguments)
        else:
            result = {"error": f"Unknown tool: {name}"}

        return [TextContent(type="text", text=json.dumps(result, indent=2))]

    except Exception as exc:
        return [TextContent(type="text", text=json.dumps({"error": str(exc)}))]


def _handle_query(args: dict) -> Any:
    sql = args["sql"].strip()
    # Safety: only allow SELECT statements
    if not sql.upper().lstrip().startswith("SELECT"):
        return {"error": "Only SELECT statements are allowed."}
    rows = _run_sql(sql)
    return _json_safe(rows)


def _handle_summary(args: dict) -> Any:
    start = args["start_date"]
    end = args.get("end_date") or "CURRENT_DATE"
    if end != "CURRENT_DATE":
        end_param: tuple = (start, end, start, end, start, end)
    else:
        end_param = (start,) * 3 + ("CURRENT_DATE",) * 3  # type: ignore[assignment]

    sql = """
        SELECT
            COALESCE(r.date, s.date, a.date) AS date,
            r.score                      AS readiness_score,
            r.hrv_balance,
            r.resting_heart_rate,
            s.score                      AS sleep_score,
            ROUND(s.total_sleep_duration / 3600.0, 1) AS sleep_hours,
            ROUND(s.deep_sleep_duration  / 3600.0, 1) AS deep_hours,
            ROUND(s.rem_sleep_duration   / 3600.0, 1) AS rem_hours,
            s.efficiency                 AS sleep_efficiency,
            a.score                      AS activity_score,
            a.steps,
            a.active_calories,
            a.met_minutes
        FROM oura_daily_readiness r
        FULL OUTER JOIN oura_daily_sleep    s ON s.date = r.date
        FULL OUTER JOIN oura_daily_activity a ON a.date = COALESCE(r.date, s.date)
        WHERE COALESCE(r.date, s.date, a.date) BETWEEN %s AND %s
        ORDER BY 1 DESC
    """
    end_val = args.get("end_date") or "9999-12-31"
    rows = _run_sql(sql, (start, end_val))
    return _json_safe(rows)


# Metric → (table, column) lookup
METRIC_MAP = {
    "hrv_balance":        ("oura_daily_readiness", "hrv_balance"),
    "readiness_score":    ("oura_daily_readiness", "score"),
    "resting_heart_rate": ("oura_daily_readiness", "resting_heart_rate"),
    "sleep_score":        ("oura_daily_sleep",     "score"),
    "sleep_hours":        ("oura_daily_sleep",     "ROUND(total_sleep_duration/3600.0,1)"),
    "deep_hours":         ("oura_daily_sleep",     "ROUND(deep_sleep_duration/3600.0,1)"),
    "rem_hours":          ("oura_daily_sleep",     "ROUND(rem_sleep_duration/3600.0,1)"),
    "sleep_efficiency":   ("oura_daily_sleep",     "efficiency"),
    "steps":              ("oura_daily_activity",  "steps"),
    "activity_score":     ("oura_daily_activity",  "score"),
    "active_calories":    ("oura_daily_activity",  "active_calories"),
    "met_minutes":        ("oura_daily_activity",  "met_minutes"),
    "hrv_sdnn":           ("apple_health_heart",   "hrv_sdnn"),
    "apple_resting_hr":   ("apple_health_heart",   "resting_hr"),
    "apple_steps":        ("apple_health_daily",   "steps"),
    "exercise_minutes":   ("apple_health_daily",   "exercise_minutes"),
}


def _handle_trends(args: dict) -> Any:
    metric = args["metric"]
    days = int(args.get("days") or 30)
    window = int(args.get("window") or 7)

    if metric not in METRIC_MAP:
        return {
            "error": f"Unknown metric '{metric}'. Available: {sorted(METRIC_MAP)}",
        }

    table, col = METRIC_MAP[metric]
    sql = f"""
        WITH base AS (
            SELECT date, {col} AS value
            FROM {table}
            WHERE date >= CURRENT_DATE - INTERVAL '{days} days'
              AND {col} IS NOT NULL
            ORDER BY date
        )
        SELECT
            date,
            value,
            ROUND(
                AVG(value) OVER (
                    ORDER BY date
                    ROWS BETWEEN {window - 1} PRECEDING AND CURRENT ROW
                )::numeric, 2
            ) AS rolling_avg_{window}d
        FROM base
        ORDER BY date DESC
    """
    rows = _run_sql(sql)
    return {"metric": metric, "days": days, "window": window, "data": _json_safe(rows)}


def _handle_correlations(args: dict) -> Any:
    days = int(args.get("days") or 90)
    sql = f"""
        WITH combined AS (
            SELECT
                r.date,
                r.score                          AS readiness,
                r.hrv_balance,
                s.score                          AS sleep_score,
                s.total_sleep_duration / 3600.0  AS sleep_hours,
                s.efficiency                     AS sleep_eff,
                a.steps,
                a.active_calories,
                a.score                          AS activity_score
            FROM oura_daily_readiness r
            JOIN oura_daily_sleep     s ON s.date = r.date
            JOIN oura_daily_activity  a ON a.date = r.date
            WHERE r.date >= CURRENT_DATE - INTERVAL '{days} days'
        )
        SELECT
            'hrv_balance vs sleep_score'       AS pair,
            ROUND(corr(hrv_balance, sleep_score)::numeric, 3)    AS correlation
        FROM combined
        UNION ALL SELECT 'hrv_balance vs readiness',
            ROUND(corr(hrv_balance, readiness)::numeric, 3) FROM combined
        UNION ALL SELECT 'sleep_hours vs readiness',
            ROUND(corr(sleep_hours, readiness)::numeric, 3) FROM combined
        UNION ALL SELECT 'sleep_eff vs readiness',
            ROUND(corr(sleep_eff, readiness)::numeric, 3) FROM combined
        UNION ALL SELECT 'steps vs activity_score',
            ROUND(corr(steps, activity_score)::numeric, 3) FROM combined
        UNION ALL SELECT 'active_calories vs readiness',
            ROUND(corr(active_calories, readiness)::numeric, 3) FROM combined
        UNION ALL SELECT 'sleep_score vs activity_score',
            ROUND(corr(sleep_score, activity_score)::numeric, 3) FROM combined
        ORDER BY abs(correlation) DESC NULLS LAST
    """
    rows = _run_sql(sql)
    return {"days": days, "correlations": _json_safe(rows)}


# ── Entry point ───────────────────────────────────────────────────────────────

async def main() -> None:
    async with stdio_server() as (read_stream, write_stream):
        await app.run(read_stream, write_stream, app.create_initialization_options())


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
