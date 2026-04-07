#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DAILY_CALENDAR="${DAILY_CALENDAR:-*-*-* 01:30:00}"
INTERVAL_MINUTES="${INTERVAL_MINUTES:-60}"

cat >/etc/systemd/system/zpl-backup-daily.service <<EOF
[Unit]
Description=ZPL Daily Google Drive Backup
After=network-online.target

[Service]
Type=oneshot
WorkingDirectory=${APP_DIR}
ExecStart=${APP_DIR}/venv/bin/python ${APP_DIR}/backup_runner.py --type daily
EOF

cat >/etc/systemd/system/zpl-backup-interval.service <<EOF
[Unit]
Description=ZPL Interval Google Drive Backup
After=network-online.target

[Service]
Type=oneshot
WorkingDirectory=${APP_DIR}
ExecStart=${APP_DIR}/venv/bin/python ${APP_DIR}/backup_runner.py --type interval
EOF

cat >/etc/systemd/system/zpl-backup-daily.timer <<EOF
[Unit]
Description=Run ZPL daily backup timer

[Timer]
OnCalendar=${DAILY_CALENDAR}
Persistent=true
Unit=zpl-backup-daily.service

[Install]
WantedBy=timers.target
EOF

cat >/etc/systemd/system/zpl-backup-interval.timer <<EOF
[Unit]
Description=Run ZPL interval backup timer

[Timer]
OnBootSec=3min
OnUnitActiveSec=${INTERVAL_MINUTES}min
Persistent=true
Unit=zpl-backup-interval.service

[Install]
WantedBy=timers.target
EOF

systemctl daemon-reload
systemctl enable --now zpl-backup-daily.timer zpl-backup-interval.timer
systemctl restart zpl-backup-daily.timer zpl-backup-interval.timer
echo "Backup timers installed/updated."
