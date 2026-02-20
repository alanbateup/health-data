#!/usr/bin/env bash
# Install daily health data sync cron jobs.
# Run once: bash scripts/setup_cron.sh

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_DIR="$REPO_DIR/logs"
PYTHON="$(which python3)"

# Ensure logs directory exists
mkdir -p "$LOG_DIR"

# Detect Python venv if present
if [ -f "$REPO_DIR/.venv/bin/python" ]; then
    PYTHON="$REPO_DIR/.venv/bin/python"
fi

echo "Repo:   $REPO_DIR"
echo "Python: $PYTHON"
echo "Logs:   $LOG_DIR"
echo

# Build cron lines
OURA_CRON="5 6 * * * cd \"$REPO_DIR\" && \"$PYTHON\" -m ingest.oura >> \"$LOG_DIR/oura.log\" 2>&1"
APPLE_CRON="15 6 * * * cd \"$REPO_DIR\" && \"$PYTHON\" -m ingest.apple_health >> \"$LOG_DIR/apple_health.log\" 2>&1"

MARKER="# health-data-sync"

# Read current crontab, strip old health-data entries, add new ones
CURRENT_CRON=$(crontab -l 2>/dev/null || true)

# Remove any existing health-data-sync block
FILTERED=$(echo "$CURRENT_CRON" | grep -v "$MARKER" | grep -v "ingest.oura" | grep -v "ingest.apple_health" || true)

NEW_CRON="${FILTERED}
${MARKER}
${OURA_CRON}
${APPLE_CRON}
"

echo "$NEW_CRON" | crontab -

echo "Cron jobs installed:"
echo "  06:05 — Oura sync  → $LOG_DIR/oura.log"
echo "  06:15 — Apple Health sync → $LOG_DIR/apple_health.log"
echo
echo "Verify with: crontab -l"
