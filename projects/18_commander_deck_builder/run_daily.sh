#!/usr/bin/env bash
# Daily data update for the Commander deck builder, started by the Windows
# scheduled task "MTG deck builder update" (6:00 AM, or as soon as the laptop is
# back if it was asleep). Runs every updater.py step that's due; the lock in
# updater.py keeps it from overlapping the hourly cron run or the app's button.
cd "$(dirname "$0")" || exit 1
mkdir -p data
{
  echo "=== scheduled update $(date '+%Y-%m-%d %H:%M') ==="
  /home/t9/venv/bin/python updater.py
  echo "=== exit $? at $(date '+%H:%M') ==="
} >> data/daily_update.log 2>&1
