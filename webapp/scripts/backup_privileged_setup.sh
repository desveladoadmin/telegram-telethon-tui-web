#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INSTALL_SCRIPT="${APP_DIR}/scripts/install_backup_timers.sh"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "This command must run as root (use sudo)." >&2
  exit 1
fi

if [[ ! -f "${INSTALL_SCRIPT}" ]]; then
  echo "Timer install script missing at ${INSTALL_SCRIPT}" >&2
  exit 1
fi

PY_BIN="$(command -v python3 || true)"
if [[ -z "${PY_BIN}" ]]; then
  echo "python3 is required for setup." >&2
  exit 1
fi

readarray -t SCHEDULE < <("${PY_BIN}" - <<'PY' "${APP_DIR}"
import os
import sys

app_dir = sys.argv[1]
sys.path.insert(0, app_dir)

import database

conn = database.get_db()
try:
    def get_setting(key, default):
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row[0] if row and row[0] is not None else default

    daily_time = (get_setting("backup_daily_time", "01:30") or "01:30").strip()
    interval_raw = (get_setting("backup_interval_minutes", "60") or "60").strip()
finally:
    conn.close()

try:
    hh, mm = daily_time.split(":", 1)
    hh = int(hh)
    mm = int(mm)
    if hh < 0 or hh > 23 or mm < 0 or mm > 59:
        raise ValueError("invalid time")
    daily_calendar = f"*-*-* {hh:02d}:{mm:02d}:00"
except Exception:
    daily_calendar = "*-*-* 01:30:00"

try:
    interval_minutes = max(5, int(interval_raw))
except Exception:
    interval_minutes = 60

print(daily_calendar)
print(interval_minutes)
PY
)

DAILY_CALENDAR="${SCHEDULE[0]:-*-*-* 01:30:00}"
INTERVAL_MINUTES="${SCHEDULE[1]:-60}"

echo "Applying backup timers: OnCalendar=${DAILY_CALENDAR}, OnUnitActiveSec=${INTERVAL_MINUTES}min"
DAILY_CALENDAR="${DAILY_CALENDAR}" INTERVAL_MINUTES="${INTERVAL_MINUTES}" bash "${INSTALL_SCRIPT}"

RCLONE_CONFIG_PATH="${RCLONE_CONFIG:-/root/.config/rclone/rclone.conf}"
RCLONE_CONFIG_DIR="$(dirname "${RCLONE_CONFIG_PATH}")"

if [[ -d "${RCLONE_CONFIG_DIR}" ]]; then
  chmod 700 "${RCLONE_CONFIG_DIR}"
fi

if [[ -f "${RCLONE_CONFIG_PATH}" ]]; then
  chmod 600 "${RCLONE_CONFIG_PATH}"
  echo "Locked rclone credentials: ${RCLONE_CONFIG_PATH} (600), ${RCLONE_CONFIG_DIR} (700)."
else
  echo "Warning: rclone config file not found at ${RCLONE_CONFIG_PATH}."
fi

echo "Privileged backup setup completed."
