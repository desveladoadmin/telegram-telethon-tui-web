# Backup and Restore

## Scope
Automated backup of:
1. PostgreSQL/TimescaleDB export of the app database
2. `uploads/`
3. `metadata.json`

Backups are uploaded to Google Drive folder `ZPL_Backups` via `rclone`.

## Scheduling
Two timers are used:
1. `zpl-backup-daily.timer`
2. `zpl-backup-interval.timer`

Settings are controlled from `System Admin -> Global Settings -> Google Drive Backup Settings`.
Timer installation is no longer done by web requests. Apply/refresh timers with privileged command:
```bash
sudo /var/www/zplapp/scripts/backup_privileged_setup.sh
```

## One-time Drive OAuth Setup
Run on server:
```bash
rclone config
```
Create remote name `gdrive` (or matching your setting), authorize Google account, then save.
After OAuth, lock permissions:
```bash
chmod 700 /root/.config/rclone
chmod 600 /root/.config/rclone/rclone.conf
```

## Manual Backup
From app:
`System Admin -> Run Backup Now`

From CLI:
```bash
cd /var/www/zplapp
./venv/bin/python backup_runner.py --type manual
```

## Restore
Local archive restore:
```bash
cd /var/www/zplapp
./venv/bin/python backup_restore.py --archive /path/to/zpl_backup_manual_YYYYMMDD_HHMMSS.tar.gz
```

Drive archive restore:
```bash
cd /var/www/zplapp
./venv/bin/python backup_restore.py --from-drive "gdrive:ZPL_Backups/manual/<file>.tar.gz"
```

## Retention
Configured in app settings:
1. Daily retention count
2. Interval retention count
3. Manual retention count

Older files are pruned locally and on Drive by count per backup type.

## Logs
Latest runs are stored in DB table `backup_runs` and shown in `System Admin`.
