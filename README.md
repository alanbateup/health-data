# health-data

Personal health data pipeline: Oura Ring + Apple Health → Supabase → Grafana Cloud → Claude MCP.

## Current status

| Component | Status |
|---|---|
| Oura Ring sync | Working — 17 days daily data + 24,898 HR readings |
| Apple Health sync | Working — 366 days activity + 334 days heart rate |
| Supabase schema | Applied — 9 tables |
| Grafana dashboards | Live — readiness, sleep, HRV, steps, resting HR |
| Cron jobs | Installed — Oura 06:05, Apple Health 06:15 daily |
| MCP server | Built + wired into Claude Code |

## Setup (fresh machine)

### 1. Prerequisites

- Python 3.12 (via Homebrew: `brew install python@3.12`)
- Supabase project credentials
- Oura OAuth2 app credentials
- Health Export CSV app (iPhone, App Store, $2.99)

### 2. Install dependencies

```bash
/opt/homebrew/bin/python3.12 -m pip install httpx "psycopg[binary]" python-dotenv mcp
```

### 3. Configure credentials

```bash
cp .env.example .env
# Fill in: OURA_CLIENT_ID, OURA_CLIENT_SECRET, DATABASE_URL, SUPABASE_URL, SUPABASE_SERVICE_KEY
```

### 4. Oura OAuth2 auth (one-time)

```bash
python3.12 scripts/auth.py
```

Opens browser → approve → tokens saved to `.env` automatically.

### 5. Apply database schema

Copy `schema/schema.sql` into Supabase SQL Editor and run.

### 6. Run ingests

```bash
# Oura — full backfill
/opt/homebrew/bin/python3.12 -m ingest.oura --backfill 2025-01-01

# Oura — last 7 days
/opt/homebrew/bin/python3.12 -m ingest.oura

# Apple Health — process new CSV exports from iCloud
/opt/homebrew/bin/python3.12 -m ingest.apple_health
```

### 7. Install cron jobs

```bash
bash scripts/setup_cron.sh
```

Runs daily at 06:05 (Oura) and 06:15 (Apple Health). Logs go to `logs/`.

### 8. MCP server

Already configured in `~/.claude/mcp.json`. Restart Claude Code to activate.

## Credentials

All in `.env` (gitignored). See `.env.example` for keys needed.

| Key | Where to get it |
|---|---|
| `OURA_CLIENT_ID` / `OURA_CLIENT_SECRET` | cloud.ouraring.com → OAuth Applications |
| `OURA_ACCESS_TOKEN` / `OURA_REFRESH_TOKEN` | Auto-populated by `scripts/auth.py` |
| `DATABASE_URL` | Supabase → Connect → Transaction pooler URI |
| `SUPABASE_URL` | Supabase → Settings → API → Project URL |
| `SUPABASE_SERVICE_KEY` | Supabase → Settings → API → service_role key |

## Infrastructure

| Service | What |
|---|---|
| Supabase | PostgreSQL database (free tier) — `skauvdoedryfgcezccby` |
| Grafana Cloud | Dashboards (free tier) |
| Mac cron | Daily sync automation |

## Known issues / notes

- Oura OAuth2 tokens auto-refresh daily via the ingest script (no manual re-auth needed)
- `DATABASE_URL` must use the **transaction pooler** (port 6543), not direct connection (port 5432)
- Special characters in DB password must be URL-encoded (`!` → `%21`)
- Python 3.9 (system) doesn't support MCP — use Python 3.12 (Homebrew) for all scripts
- Apple Health export is currently manual — open Health Export CSV app → Export → Save to iCloud Drive → `~/Library/Mobile Documents/com~apple~CloudDocs/Apple health/`
- Heart rate API has a 30-day limit per request — ingest chunks automatically

## Structure

```
health-data/
├── .env.example          # Credential template
├── schema/
│   └── schema.sql        # All 9 table definitions + triggers
├── ingest/
│   ├── common.py         # DB connection, upsert, Oura token refresh
│   ├── oura.py           # Oura v2 API → 4 tables (readiness/sleep/activity/HR)
│   └── apple_health.py   # Health Export CSV → 4 tables (daily/heart/sleep/body)
├── mcp/
│   └── server.py         # MCP tools: query_health, get_summary, get_trends, get_correlations
├── scripts/
│   ├── auth.py           # One-shot Oura OAuth2 flow
│   └── setup_cron.sh     # Install daily cron jobs
└── logs/                 # Cron output (gitignored)
```

## MCP tools (available in Claude Code)

- `query_health` — run any read-only SQL against the database
- `get_summary(start_date, end_date)` — combined sleep + readiness + activity
- `get_trends(metric, days, window)` — rolling average for any metric
- `get_correlations(days)` — Pearson correlations between key metrics
