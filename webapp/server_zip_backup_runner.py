#!/usr/bin/env python3
import argparse
import datetime
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import uuid

import database

try:
    import paramiko
except ImportError:
    paramiko = None


BACKUP_TYPES = ("full_backup", "codeonly", "recreate_server")
DEFAULT_DRIVE_FOLDER = "Zpl App Backs All"
REMOTE_ENV_FILES = [
    "/etc/zplapp/app.env",
    "/etc/zplapp/worker.env",
]
REMOTE_NGINX_CONF = "/etc/nginx/sites-available/zplapp"
HEAVY_TABLES = [
    "zerodha_instruments",
    "zerodha_ohlc",
    "zerodha_combo_1m",
    "zerodha_live_ohlc_1m",
    "zerodha_live_ticks_current",
    "zerodha_scan_rows",
    "zerodha_scan_runs",
    "user_scan_watchlists",
    "user_scan_watchlist_items",
]

STATUS_FILE_DEFAULT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backups", "server_zip_backup_status.json")


def resolve_rclone_config_path():
    return os.environ.get("RCLONE_CONFIG") or "/root/.config/rclone/rclone.conf"


def ensure_rclone_config_permissions(config_path):
    if os.name != "posix":
        return
    cfg_dir = os.path.dirname(config_path)
    if os.path.isdir(cfg_dir):
        dir_mode = os.stat(cfg_dir).st_mode & 0o777
        if dir_mode & 0o077:
            raise RuntimeError(f"Weak rclone config directory permissions ({dir_mode:03o}); expected 700 on {cfg_dir}")
    if os.path.isfile(config_path):
        cfg_mode = os.stat(config_path).st_mode & 0o777
        if cfg_mode & 0o077:
            raise RuntimeError(f"Weak rclone config file permissions ({cfg_mode:03o}); expected 600 on {config_path}")


def get_rclone_base_cmd():
    rclone_bin = shutil.which("rclone") or "/usr/bin/rclone"
    if not os.path.exists(rclone_bin):
        raise RuntimeError("rclone binary not found. Install rclone or set RCLONE_BIN.")
    cfg_path = resolve_rclone_config_path()
    ensure_rclone_config_permissions(cfg_path)
    cmd = [rclone_bin]
    if os.path.exists(cfg_path):
        cmd.extend(["--config", cfg_path])
    return cmd


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def get_setting(conn, key, default=""):
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row and row[0] is not None else default


def start_run(conn, backup_type, triggered_by=None):
    started = now_utc()
    cur = conn.execute(
        "INSERT INTO backup_runs (backup_type, status, started_at, triggered_by) VALUES (?, 'running', ?, ?)",
        (backup_type, started, triggered_by),
    )
    conn.commit()
    return cur.lastrowid, started


def finish_run(conn, run_id, status, message="", archive_path=None, archive_size=None, checksum=None, gdrive_path=None, run_log=None):
    ended = now_utc()
    conn.execute(
        """
        UPDATE backup_runs
        SET status = ?, ended_at = ?, message = ?, archive_path = ?, archive_size = ?, checksum = ?, gdrive_path = ?, run_log = ?
        WHERE id = ?
        """,
        (status, ended, message[:2000], archive_path, archive_size, checksum, gdrive_path, (run_log or "")[:8000], run_id),
    )
    conn.commit()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def app_dir():
    return os.path.dirname(os.path.abspath(__file__))


def local_backup_root():
    root = os.path.join(app_dir(), "backups", "zpl_app_backs_all")
    os.makedirs(root, exist_ok=True)
    return root


def local_backup_file(backup_type, stamp):
    out_dir = os.path.join(local_backup_root(), backup_type)
    os.makedirs(out_dir, exist_ok=True)
    return os.path.join(out_dir, f"{stamp}.zip")


def ssh_config():
    return {
        "host": (os.environ.get("ZPL_SERVER_SSH_HOST") or "").strip(),
        "port": int((os.environ.get("ZPL_SERVER_SSH_PORT") or "22").strip() or "22"),
        "user": (os.environ.get("ZPL_SERVER_SSH_USER") or "root").strip(),
        "password": os.environ.get("ZPL_SERVER_SSH_PASSWORD") or "",
        "app_root": (os.environ.get("ZPL_SERVER_APP_ROOT") or "/var/www/zplapp").strip() or "/var/www/zplapp",
        "db_name": (os.environ.get("ZPL_SERVER_DB_NAME") or "zpl_app").strip() or "zpl_app",
        "db_user": (os.environ.get("ZPL_SERVER_DB_USER") or "zpl_app_user").strip() or "zpl_app_user",
    }


def ssh_connect(cfg):
    if paramiko is None:
        raise RuntimeError("Paramiko is not installed on this app server.")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        hostname=cfg["host"],
        port=cfg["port"],
        username=cfg["user"],
        password=cfg["password"],
        timeout=20,
        banner_timeout=20,
        auth_timeout=20,
        look_for_keys=False,
        allow_agent=False,
    )
    return client


def ssh_run(client, command, check=True):
    stdin, stdout, stderr = client.exec_command(command, timeout=1800)
    try:
        stdin.close()
    except Exception:
        pass
    out = stdout.read().decode("utf-8", errors="replace")
    err = stderr.read().decode("utf-8", errors="replace")
    rc = stdout.channel.recv_exit_status()
    if check and rc != 0:
        raise RuntimeError(
            f"Remote command failed (rc={rc}).\nSTDERR:\n{err.strip()}\nSTDOUT:\n{out.strip()}".strip()
        )
    return out, err, rc


def build_codeonly_remote_script(cfg, stamp, remote_zip):
    app_name = os.path.basename(cfg["app_root"].rstrip("/"))
    return f"""#!/usr/bin/env bash
set -euo pipefail
cd /var/www
zip -r -q "{remote_zip}" "{app_name}" \\
  -x "{app_name}/.git/*" \\
     "{app_name}/.venv/*" \\
     "{app_name}/venv/*" \\
     "{app_name}/env/*" \\
     "{app_name}/__pycache__/*" \\
     "{app_name}/.pytest_cache/*" \\
     "{app_name}/.mypy_cache/*" \\
     "{app_name}/*.pyc" \\
     "{app_name}/*.pyo" \\
     "{app_name}/*.db" \\
     "{app_name}/*.sqlite*" \\
     "{app_name}/*.tar.gz" \\
     "{app_name}/*.zip" \\
     "{app_name}/backups/*" \\
     "{app_name}/dist/*" \\
     "{app_name}/abcfkypcodex/*" \\
     "{app_name}/bakcupscodex/*" \\
     "{app_name}/gunicorn.ctl" \\
     "{app_name}/housekeeping.lock"
echo "Created code-only backup for {stamp}"
"""


def build_recreate_remote_script(cfg, stamp, remote_zip, work_dir):
    app_name = os.path.basename(cfg["app_root"].rstrip("/"))
    return f"""#!/usr/bin/env bash
set -euo pipefail
WORK="{work_dir}"
ZIP="{remote_zip}"
APP_ROOT="{cfg['app_root']}"
APP_NAME="{app_name}"

rm -rf "$WORK"
mkdir -p "$WORK/payload"

rsync -a "$APP_ROOT/" "$WORK/payload/$APP_NAME/" \\
  --exclude '.git' \\
  --exclude '.venv' \\
  --exclude 'venv' \\
  --exclude 'env' \\
  --exclude '__pycache__' \\
  --exclude '.pytest_cache' \\
  --exclude '.mypy_cache' \\
  --exclude 'backups' \\
  --exclude 'dist' \\
  --exclude 'bakcupscodex' \\
  --exclude 'abcfkypcodex' \\
  --exclude '*.db' \\
  --exclude '*.sqlite*' \\
  --exclude '*.pyc' \\
  --exclude '*.pyo' \\
  --exclude '*.zip' \\
  --exclude '*.tar.gz' \\
  --exclude 'gunicorn.ctl' \\
  --exclude 'housekeeping.lock'

mkdir -p "$WORK/payload/$APP_NAME"
: > "$WORK/payload/$APP_NAME/zpl_app.db.placeholder"
: > "$WORK/payload/$APP_NAME/housekeeping.lock"

mkdir -p "$WORK/payload/server_config/systemd"
mkdir -p "$WORK/payload/server_config/env"

if [ -f /etc/systemd/system/zplapp.service ]; then
  cp /etc/systemd/system/zplapp.service "$WORK/payload/server_config/systemd/"
fi
if [ -f /etc/systemd/system/zerodha_pg_worker.service ]; then
  cp /etc/systemd/system/zerodha_pg_worker.service "$WORK/payload/server_config/systemd/"
fi

if [ -f /etc/zplapp/app.env ]; then
  awk -F= '{{print $1 "="}}' /etc/zplapp/app.env > "$WORK/payload/server_config/env/app.env.placeholder"
fi
if [ -f /etc/zplapp/worker.env ]; then
  awk -F= '{{print $1 "="}}' /etc/zplapp/worker.env > "$WORK/payload/server_config/env/worker.env.placeholder"
fi

sanitize_env_file() {{
  src="$1"
  dst="$2"
  [ -f "$src" ] || return 0
  awk -F= '
    BEGIN {{ OFS="=" }}
    /^[[:space:]]*#/ || /^[[:space:]]*$/ {{ print; next }}
    {{
      k=$1
      gsub(/^[[:space:]]+|[[:space:]]+$/, "", k)
      ku=toupper(k)
      redact=0
      if (ku ~ /SSH_.*(USER|USERNAME|PASS|PASSWORD)/) redact=1
      if (ku ~ /^ZERODHA_(API_KEY|API_SECRET|ACCESS_TOKEN|PASS|PASSWORD|SECRET)$/) redact=1
      if (ku ~ /^KITE_(API_KEY|API_SECRET|ACCESS_TOKEN|PASS|PASSWORD|SECRET)$/) redact=1
      if (redact) {{
        print k, "__REDACTED__"
      }} else {{
        val=$0
        sub(/^[^=]*=/, "", val)
        print k, val
      }}
    }}
  ' "$src" > "$dst"
}}

sanitize_env_file /etc/zplapp/app.env "$WORK/payload/server_config/env/app.env"
sanitize_env_file /etc/zplapp/worker.env "$WORK/payload/server_config/env/worker.env"

cat > "$WORK/payload/DEPLOY_RECREATE_README.txt" <<'EOF'
This ZIP is for server recreation (code + service skeleton), with database data excluded.
Included:
- zplapp app code
- systemd service files (if present)
- env files with values, except selected redactions (SSH creds + Zerodha creds)

Excluded:
- DB data files (*.db, *.sqlite*)
- venv/.venv
- caches, backups, archives

Rebuild steps:
1. Copy zplapp folder to /var/www/zplapp
2. Create Python venv and install requirements
3. Review env files and fill any redacted values as needed
4. Enable/restart services
5. Data can be fetched/synced again by app flows
EOF

cd "$WORK/payload"
zip -r -q "$ZIP" .
echo "Created recreate-server backup for {stamp}"
"""


def build_full_remote_script(cfg, stamp, remote_zip, work_dir):
    app_name = os.path.basename(cfg["app_root"].rstrip("/"))
    exclude_data_flags = " ".join(f"--exclude-table-data={t}" for t in HEAVY_TABLES)
    heavy_table_flags = " ".join(f"--table={t}" for t in HEAVY_TABLES)
    env_copy_block = "\n".join(
        f"if [ -f '{env_file}' ]; then awk -F= '{{print $1\"=\"}}' '{env_file}' > \"$WORK/server_config/env/{os.path.basename(env_file)}.placeholder\"; fi"
        for env_file in REMOTE_ENV_FILES
    )
    readme = f"""# ZPL App Full Backup

Generated: {stamp}
Source server: {cfg['host']}

Archive layout:
- app_code/{app_name}/
- database/app_data.sql
- database/heavy_schema_only.sql
- server_config/systemd/
- server_config/nginx/
- server_config/env/
- uploads/

Heavy tables (schema only):
{os.linesep.join(f'- {name}' for name in HEAVY_TABLES)}
"""
    return f"""#!/usr/bin/env bash
set -euo pipefail

WORK="{work_dir}"
OUT_ZIP="{remote_zip}"
APP_ROOT="{cfg['app_root']}"
APP_NAME="{app_name}"
DB_NAME="{cfg['db_name']}"

rm -rf "$WORK"
mkdir -p "$WORK/app_code" "$WORK/database" "$WORK/server_config/systemd" "$WORK/server_config/nginx" "$WORK/server_config/env" "$WORK/uploads"

rsync -a "$APP_ROOT/" "$WORK/app_code/$APP_NAME/" \\
  --exclude '.git' \\
  --exclude '.venv' \\
  --exclude 'venv' \\
  --exclude 'env' \\
  --exclude '__pycache__' \\
  --exclude '.pytest_cache' \\
  --exclude '.mypy_cache' \\
  --exclude 'backups' \\
  --exclude 'bakcupscodex' \\
  --exclude 'abcfkypcodex' \\
  --exclude 'dist' \\
  --exclude 'uploads' \\
  --exclude '*.db' \\
  --exclude '*.sqlite*' \\
  --exclude '*.pyc' \\
  --exclude '*.pyo' \\
  --exclude '*.zip' \\
  --exclude '*.tar.gz' \\
  --exclude 'gunicorn.ctl' \\
  --exclude 'housekeeping.lock'

sudo -u postgres pg_dump \\
  --no-password \\
  --format=plain \\
  --no-owner \\
  --no-privileges \\
  {exclude_data_flags} \\
  "$DB_NAME" > "$WORK/database/app_data.sql"

sudo -u postgres pg_dump \\
  --no-password \\
  --format=plain \\
  --schema-only \\
  --no-owner \\
  --no-privileges \\
  {heavy_table_flags} \\
  "$DB_NAME" > "$WORK/database/heavy_schema_only.sql" 2>/dev/null || \\
  echo "-- Some heavy tables may not exist yet on this server" > "$WORK/database/heavy_schema_only.sql"

for svc in zplapp.service zerodha_pg_worker.service; do
  [ -f "/etc/systemd/system/$svc" ] && cp -f "/etc/systemd/system/$svc" "$WORK/server_config/systemd/"
done
[ -f "{REMOTE_NGINX_CONF}" ] && cp -f "{REMOTE_NGINX_CONF}" "$WORK/server_config/nginx/zplapp.conf"
{env_copy_block}

if [ -d "$APP_ROOT/uploads" ] && [ "$(ls -A "$APP_ROOT/uploads" 2>/dev/null)" ]; then
  rsync -a "$APP_ROOT/uploads/" "$WORK/uploads/"
else
  touch "$WORK/uploads/.empty"
fi

{{
  echo "=== Server Info ==="
  echo "Date: $(date -u)"
  echo "Hostname: $(hostname)"
  echo "OS: $(lsb_release -ds 2>/dev/null || grep PRETTY_NAME /etc/os-release | cut -d= -f2)"
  echo "Kernel: $(uname -r)"
  echo "Python: $(python3 --version 2>&1)"
  echo "PostgreSQL: $(sudo -u postgres psql --version 2>&1)"
  echo "TimescaleDB: $(sudo -u postgres psql -d "$DB_NAME" -tAc "SELECT extversion FROM pg_extension WHERE extname='timescaledb';" 2>/dev/null || echo unknown)"
}} > "$WORK/server_info.txt"

cat > "$WORK/DEPLOY_README.md" <<'EOF'
{readme}
EOF

cd "$WORK"
zip -r -q "$OUT_ZIP" .
echo "Created full backup for {stamp}"
"""


def build_remote_script(backup_type, cfg, stamp, remote_zip, work_dir):
    if backup_type == "codeonly":
        return build_codeonly_remote_script(cfg, stamp, remote_zip)
    if backup_type == "recreate_server":
        return build_recreate_remote_script(cfg, stamp, remote_zip, work_dir)
    if backup_type == "full_backup":
        return build_full_remote_script(cfg, stamp, remote_zip, work_dir)
    raise RuntimeError(f"Unsupported backup type: {backup_type}")


def run_backup_type(client, cfg, rclone_base_cmd, drive_remote, drive_folder, backup_type, log_line):
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    run_id = uuid.uuid4().hex[:8]
    remote_zip = f"/tmp/zplapp_{backup_type}_{stamp}_{run_id}.zip"
    work_dir = f"/tmp/zplapp_{backup_type}_{stamp}_{run_id}_work"
    local_path = local_backup_file(backup_type, stamp)
    remote_script = build_remote_script(backup_type, cfg, stamp, remote_zip, work_dir)

    try:
        log_line(f"[{backup_type}] Preparing archive on remote server...")
        out, err, _ = ssh_run(client, remote_script, check=True)
        if out.strip():
            for line in out.strip().splitlines():
                log_line(f"[{backup_type}] {line}")
        if err.strip():
            for line in err.strip().splitlines():
                log_line(f"[{backup_type}] STDERR: {line}")

        log_line(f"[{backup_type}] Downloading archive to {local_path}")
        sftp = client.open_sftp()
        try:
            sftp.get(remote_zip, local_path)
        finally:
            sftp.close()

        remote_root = f"{drive_remote}:{drive_folder.rstrip('/')}"
        remote_subdir = f"{remote_root}/{backup_type}"
        remote_file = f"{remote_subdir}/{stamp}.zip"
        subprocess.run(rclone_base_cmd + ["mkdir", remote_root], capture_output=True, text=True, timeout=120, check=False)
        subprocess.run(rclone_base_cmd + ["mkdir", remote_subdir], capture_output=True, text=True, timeout=120, check=False)
        proc = subprocess.run(
            rclone_base_cmd + ["copyto", local_path, remote_file],
            capture_output=True,
            text=True,
            timeout=1800,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"rclone upload failed: {(proc.stderr or proc.stdout).strip()}")

        checksum = sha256_file(local_path)
        size = os.path.getsize(local_path)
        log_line(f"[{backup_type}] Uploaded to {remote_file}")
        return {
            "type": backup_type,
            "local_path": local_path,
            "gdrive_path": remote_file,
            "size": size,
            "checksum": checksum,
        }
    finally:
        ssh_run(client, f"rm -rf {work_dir} {remote_zip}", check=False)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--type", default="all", choices=("all",) + BACKUP_TYPES)
    parser.add_argument("--triggered-by", type=int, default=None)
    parser.add_argument("--status-file", default=STATUS_FILE_DEFAULT)
    args = parser.parse_args()

    conn = database.get_db()
    backup_label = f"server_zip_{args.type}"
    run_id, _started = start_run(conn, backup_label, args.triggered_by)
    run_lines = []
    total_steps = len(BACKUP_TYPES if args.type == "all" else (args.type,))
    status_file = args.status_file or STATUS_FILE_DEFAULT

    def write_status(**updates):
        payload = {
            "active": True,
            "backup_type": args.type,
            "run_id": run_id,
            "updated_at": now_utc(),
            "total_steps": total_steps,
            "completed_steps": 0,
            "current_step": "",
            "message": "",
            "progress_percent": 0,
            "log_lines": run_lines[-80:],
            "results": [],
            "status": "running",
        }
        if os.path.exists(status_file):
            try:
                with open(status_file, "r", encoding="utf-8") as fh:
                    old = json.load(fh)
                if isinstance(old, dict):
                    payload.update(old)
            except Exception:
                pass
        payload.update(updates)
        payload["log_lines"] = run_lines[-80:]
        os.makedirs(os.path.dirname(status_file), exist_ok=True)
        with open(status_file, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)

    def log_line(text):
        line = f"[{now_utc()}] {text}"
        run_lines.append(line)
        print(line)
        write_status(message=text)

    cfg = ssh_config()
    drive_remote = get_setting(conn, "backup_remote", "gdrive")
    drive_folder = get_setting(conn, "server_zip_backup_folder", DEFAULT_DRIVE_FOLDER) or DEFAULT_DRIVE_FOLDER
    backup_types = BACKUP_TYPES if args.type == "all" else (args.type,)
    client = None
    try:
        write_status(
            active=True,
            status="running",
            backup_type=args.type,
            current_step="Preparing",
            message="Preparing server ZIP backup run...",
            progress_percent=2,
            completed_steps=0,
            results=[],
        )
        rclone_base_cmd = get_rclone_base_cmd()
        client = ssh_connect(cfg)
        log_line(f"Connected to {cfg['user']}@{cfg['host']}:{cfg['port']}")
        results = []
        for idx, backup_type in enumerate(backup_types, 1):
            write_status(
                current_step=backup_type,
                completed_steps=idx - 1,
                progress_percent=min(95, int(((idx - 1) / max(1, total_steps)) * 100)),
                message=f"Running {backup_type} ({idx}/{total_steps})...",
                results=results,
            )
            result = run_backup_type(client, cfg, rclone_base_cmd, drive_remote, drive_folder, backup_type, log_line)
            results.append(result)
            write_status(
                current_step=backup_type,
                completed_steps=idx,
                progress_percent=min(98, int((idx / max(1, total_steps)) * 100)),
                message=f"Finished {backup_type} ({idx}/{total_steps})",
                results=results,
            )
        total_size = sum(int(row["size"] or 0) for row in results)
        message = f"Created {len(results)} backup ZIP(s) and uploaded them to Google Drive."
        archive_path = results[-1]["local_path"] if len(results) == 1 else local_backup_root()
        gdrive_path = results[-1]["gdrive_path"] if len(results) == 1 else f"{drive_remote}:{drive_folder.rstrip('/')}"
        checksum = results[-1]["checksum"] if len(results) == 1 else ""
        finish_run(
            conn,
            run_id,
            "success",
            message,
            archive_path=archive_path,
            archive_size=total_size,
            checksum=checksum,
            gdrive_path=gdrive_path,
            run_log="\n".join(run_lines[-40:]),
        )
        write_status(
            active=False,
            status="success",
            current_step="Completed",
            completed_steps=total_steps,
            progress_percent=100,
            message=message,
            results=results,
            gdrive_path=gdrive_path,
        )
        print(json.dumps({"status": "success", "results": results}))
        return 0
    except Exception as exc:
        log_line(f"Failed: {exc}")
        finish_run(conn, run_id, "failed", str(exc), run_log="\n".join(run_lines[-40:]))
        write_status(
            active=False,
            status="failed",
            current_step="Failed",
            progress_percent=100,
            message=str(exc),
        )
        print(json.dumps({"status": "failed", "error": str(exc)}))
        return 1
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
