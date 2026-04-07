#!/usr/bin/env python3
"""
ZPL Backup Utilities:
1. Incremental sync to Google Drive (only changed files)
2. Code-only deploy-ready backup (no DB, blank placeholders)
"""
import os
import subprocess
import datetime
import tarfile
import tempfile
import shutil

APP_DIR = "/var/www/zplapp"
BACKUP_DIR = "/var/www/zplapp/backups"
GDRIVE_REMOTE = "gdrive:ZPL_Backups"
RCLONE_BIN = "/usr/bin/rclone"
RCLONE_CFG = "/root/.config/rclone/rclone.conf"

SKIP_DIRS = {'venv', '__pycache__', 'backups', 'node_modules', '.git'}
SKIP_EXT = {'.pyc', '.pyo', '.log', '.tar.gz'}
SKIP_PATTERNS = ['.bak_', '.bak-', '.deploybak', '.codexbak']

def should_skip(path):
    parts = path.split('/')
    for p in parts:
        if p in SKIP_DIRS:
            return True
    fname = parts[-1]
    _, ext = os.path.splitext(fname)
    if ext in SKIP_EXT:
        return True
    for pat in SKIP_PATTERNS:
        if pat in fname:
            return True
    return False

def ts():
    return datetime.datetime.now().strftime('%Y%m%d_%H%M%S')

def backup_root_dir():
    os.makedirs(BACKUP_DIR, exist_ok=True)
    return BACKUP_DIR

def dated_backup_dir(kind, timestamp):
    stamp_dt = datetime.datetime.strptime(timestamp, '%Y%m%d_%H%M%S')
    out_dir = os.path.join(
        backup_root_dir(),
        stamp_dt.strftime('%Y'),
        stamp_dt.strftime('%m'),
        stamp_dt.strftime('%d'),
        f'{kind}_{timestamp}'
    )
    os.makedirs(out_dir, exist_ok=True)
    return out_dir

def incremental_sync():
    """Sync /var/www/zplapp to Google Drive incrementally (only changed files).
    Uses rclone sync with --update flag."""
    print(f"[{ts()}] Starting incremental sync to Google Drive...")

    # Sync the full app directory (excluding venv, backups, __pycache__)
    exclude_args = []
    for d in SKIP_DIRS:
        exclude_args.extend(['--exclude', f'{d}/**'])
    for ext in SKIP_EXT:
        exclude_args.extend(['--exclude', f'*{ext}'])
    for pat in SKIP_PATTERNS:
        exclude_args.extend(['--exclude', f'*{pat}*'])

    cmd = [
        RCLONE_BIN, 'sync',
        '--config', RCLONE_CFG,
        '--update',           # skip files newer on dest
        '--checksum',         # compare by checksum not just time
        '--transfers', '4',
        '--checkers', '8',
        APP_DIR,
        f'{GDRIVE_REMOTE}/incremental/zplapp/',
    ] + exclude_args

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if result.returncode == 0:
        print(f"[{ts()}] Incremental sync completed successfully.")
    else:
        print(f"[{ts()}] Sync error: {result.stderr[:200]}")
    return result.returncode == 0

def pg_dump_schema():
    """Dump PostgreSQL schema only (no data) for deploy-ready backup."""
    dsn = os.environ.get("ZPL_PG_DSN") or os.environ.get(
        "ZERODHA_APP_PG_DSN",
        "postgresql://zpl_app_user:zplapp2026@127.0.0.1:5432/zpl_app"
    )
    schema_file = os.path.join(tempfile.gettempdir(), 'zpl_schema.sql')
    try:
        # Parse DSN for pg_dump
        import re
        m = re.match(r'postgresql://([^:]+):([^@]+)@([^:]+):(\d+)/(.+)', dsn)
        if m:
            env = os.environ.copy()
            env['PGPASSWORD'] = m.group(2)
            cmd = [
                'pg_dump', '--schema-only', '--no-owner', '--no-privileges',
                '-h', m.group(3), '-p', m.group(4), '-U', m.group(1), m.group(5)
            ]
            with open(schema_file, 'w') as f:
                subprocess.run(cmd, stdout=f, env=env, timeout=30)
            return schema_file
    except Exception as e:
        print(f"Schema dump failed: {e}")
    return None

def code_only_backup():
    """Create a deploy-ready code-only backup with blank DB schema."""
    print(f"[{ts()}] Creating code-only deploy backup...")

    timestamp = ts()
    archive_name = f'zpl_deploy_ready_{timestamp}.tar.gz'
    archive_path = os.path.join(dated_backup_dir('deploy_ready', timestamp), archive_name)

    # Dump schema
    schema_file = pg_dump_schema()

    with tarfile.open(archive_path, 'w:gz', compresslevel=6) as tar:
        for dirpath, dirnames, filenames in os.walk(APP_DIR):
            # Prune excluded dirs
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fname in filenames:
                full = os.path.join(dirpath, fname)
                rel = os.path.relpath(full, APP_DIR)
                if should_skip(rel):
                    continue
                # Skip .db files
                if fname.endswith('.db') or fname.endswith('.db-shm') or fname.endswith('.db-wal'):
                    continue
                tar.add(full, arcname=os.path.join('zplapp', rel))

        # Add schema dump
        if schema_file and os.path.exists(schema_file):
            tar.add(schema_file, arcname='zplapp/schema_deploy.sql')
            os.unlink(schema_file)

        # Add deploy readme
        readme = os.path.join(tempfile.gettempdir(), 'DEPLOY_README.txt')
        with open(readme, 'w') as f:
            f.write(f"""Desvelado ZPL App - Deploy Ready Backup
========================================
Created: {timestamp}

DEPLOY STEPS:
1. Extract: tar xzf {archive_name}
2. cd zplapp
3. Create venv: python3 -m venv venv
4. Install: venv/bin/pip install -r requirements.txt
5. Setup PostgreSQL and import schema: psql < schema_deploy.sql
6. Configure database.py DSN
7. Run: gunicorn app:app --bind 0.0.0.0:5000
8. Tables auto-create, fetch instruments from Zerodha Connect

No database data included. Schema-only for fresh deployment.
""")
        tar.add(readme, arcname='zplapp/DEPLOY_README.txt')
        os.unlink(readme)

    size_mb = os.path.getsize(archive_path) / 1024 / 1024
    print(f"[{ts()}] Code-only backup created: {archive_path} ({size_mb:.1f} MB)")

    # Upload to Google Drive
    gdrive_path = f'{GDRIVE_REMOTE}/{datetime.datetime.strptime(timestamp, "%Y%m%d_%H%M%S").strftime("%Y/%m/%d")}/deploy_ready_{timestamp}/{archive_name}'
    cmd = [RCLONE_BIN, 'copyto', '--config', RCLONE_CFG, archive_path, gdrive_path]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if result.returncode == 0:
        print(f"[{ts()}] Uploaded to {gdrive_path}")
    else:
        print(f"[{ts()}] Upload failed: {result.stderr[:200]}")

    return archive_path

if __name__ == '__main__':
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == 'incremental':
        incremental_sync()
    elif len(sys.argv) > 1 and sys.argv[1] == 'deploy':
        code_only_backup()
    else:
        print("Usage:")
        print("  python3 zpl_backup_utils.py incremental  — sync changed files to Google Drive")
        print("  python3 zpl_backup_utils.py deploy       — create code-only deploy-ready backup")
