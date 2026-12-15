#!/usr/bin/env bash
set -euo pipefail

APP_ROOT="/home/ubuntu/trading-bot"
PYTHON_BIN="${APP_ROOT}/venv/bin/python3"
SCHEDULER="${APP_ROOT}/research_scheduler.py"
TMP_CRON="$(mktemp)"
trap 'rm -f "${TMP_CRON}"' EXIT

if [ "$(date +%z)" != "+0000" ]; then
  echo "This installer uses the deployed UTC schedule; server timezone must be UTC." >&2
  exit 1
fi

if [ ! -f "${SCHEDULER}" ]; then
  echo "Missing scheduler: ${SCHEDULER}" >&2
  exit 1
fi

if [ ! -f "${PYTHON_BIN}" ]; then
  echo "Missing python binary: ${PYTHON_BIN}" >&2
  exit 1
fi

crontab -l 2>/dev/null | sed -e '/PONDER_RESEARCH_SCHEDULER_START/,/PONDER_RESEARCH_SCHEDULER_END/d' -e '/PONDER_MANAGED_RESEARCH_SCHEDULE_START/,/PONDER_MANAGED_RESEARCH_SCHEDULE_END/d' > "${TMP_CRON}" || true

cat >> "${TMP_CRON}" <<'EOF'
# PONDER_MANAGED_RESEARCH_SCHEDULE_START
# Research-only schedule in UTC, matching the deployed server schedule.
# Phoenix is UTC-7. US equity sessions shift with New York daylight saving time.

# Existing nightly backfill: 09:00 UTC (02:00 Phoenix).
0 9 * * * cd /home/ubuntu/trading-bot && /home/ubuntu/trading-bot/venv/bin/python3 research_setup_backfill.py >> logs/research_backfill.log 2>&1

# Broad intraday window: 13:00-21:50 UTC (06:00-14:50 Phoenix), weekdays.
# A lock skips overlapping intraday runs; timeout bounds each run at eight minutes.
*/10 13-21 * * 1-5 cd /home/ubuntu/trading-bot && /usr/bin/flock -n logs/research_scheduler/intraday.lock /usr/bin/timeout 480 /home/ubuntu/trading-bot/venv/bin/python3 research_scheduler.py --mode intraday >> logs/research_scheduler_intraday.log 2>&1

# After-close evaluation: 21:35 UTC (14:35 Phoenix), after either regular close.
35 21 * * 1-5 cd /home/ubuntu/trading-bot && /home/ubuntu/trading-bot/venv/bin/python3 research_scheduler.py --mode after-close >> logs/research_scheduler_after_close.log 2>&1

# Overnight refresh: 10:00 UTC (03:00 Phoenix).
0 10 * * * cd /home/ubuntu/trading-bot && /home/ubuntu/trading-bot/venv/bin/python3 research_scheduler.py --mode overnight >> logs/research_scheduler_overnight.log 2>&1

# Weekly inspection: stdout goes to its log; the last actual run status is preserved.
0 12 * * 0 cd /home/ubuntu/trading-bot && /home/ubuntu/trading-bot/venv/bin/python3 research_scheduler.py --mode inspect >> logs/research_scheduler_inspect.log 2>&1
# PONDER_MANAGED_RESEARCH_SCHEDULE_END
EOF

crontab "${TMP_CRON}"

mkdir -p "${APP_ROOT}/logs/research_scheduler"

printf '\nInstalled research scheduler cron entries.\n\n'
crontab -l | sed -n '/PONDER_MANAGED_RESEARCH_SCHEDULE_START/,/PONDER_MANAGED_RESEARCH_SCHEDULE_END/p'

printf '\nSafety:\n'
printf '%s\n' ' - research-only'
printf '%s\n' ' - does not import bot.py'
printf '%s\n' ' - does not place orders'
printf '%s\n' ' - only refreshes research/dashboard intelligence feeds'
