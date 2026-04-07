#!/usr/bin/env python3
import argparse
import datetime
import gzip
import glob
import hashlib
import json
import os
import re
import shutil
import smtplib
import subprocess
import tarfile
import tempfile
import time
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import database


def resolve_rclone_config_path():
    return os.environ.get("RCLONE_CONFIG") or "/root/.config/rclone/rclone.conf"


def resolve_app_dsn():
    dsn = os.environ.get("ZPL_PG_DSN") or os.environ.get("ZERODHA_APP_PG_DSN")
    if not dsn:
        raise RuntimeError("ZPL_PG_DSN or ZERODHA_APP_PG_DSN must be set.")
    return dsn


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


def backup_root_dir(app_dir):
    root = os.path.join(app_dir, "backups")
    os.makedirs(root, exist_ok=True)
    return root


def dated_backup_dir(root_dir, backup_type, stamp_dt):
    run_dir = os.path.join(
        root_dir,
        stamp_dt.strftime("%Y"),
        stamp_dt.strftime("%m"),
        stamp_dt.strftime("%d"),
        f"{backup_type}_{stamp_dt.strftime('%Y%m%d_%H%M%S')}",
    )
    os.makedirs(run_dir, exist_ok=True)
    return run_dir


def remote_backup_path(folder, backup_type, stamp_dt, archive_name):
    dated_parts = [
        stamp_dt.strftime("%Y"),
        stamp_dt.strftime("%m"),
        stamp_dt.strftime("%d"),
        f"{backup_type}_{stamp_dt.strftime('%Y%m%d_%H%M%S')}",
        archive_name,
    ]
    return "/".join([folder.rstrip("/")] + dated_parts)


def prune_empty_dirs(start_dir, stop_dir):
    cur = os.path.abspath(start_dir)
    stop = os.path.abspath(stop_dir)
    while cur.startswith(stop) and cur != stop:
        try:
            os.rmdir(cur)
        except OSError:
            break
        cur = os.path.dirname(cur)


def prune_local(root_dir, backup_type, keep):
    files = sorted(
        glob.glob(os.path.join(root_dir, "**", f"zpl_backup_{backup_type}_*.tar.gz"), recursive=True),
        key=lambda p: os.path.getmtime(p),
    )
    for old in files[:-keep]:
        try:
            os.remove(old)
            prune_empty_dirs(os.path.dirname(old), root_dir)
        except OSError:
            pass


def prune_local_by_age(root_dir, backup_type, keep_days):
    cutoff = time.time() - (keep_days * 86400)
    deleted_count = 0
    deleted_bytes = 0
    files = sorted(
        glob.glob(os.path.join(root_dir, "**", f"zpl_backup_{backup_type}_*.tar.gz"), recursive=True),
        key=lambda p: os.path.getmtime(p),
    )
    for old in files:
        try:
            if os.path.getmtime(old) >= cutoff:
                continue
            deleted_bytes += os.path.getsize(old)
            os.remove(old)
            deleted_count += 1
            prune_empty_dirs(os.path.dirname(old), root_dir)
        except OSError:
            pass
    return deleted_count, deleted_bytes


def run_pg_dump(dsn, dump_path):
    env = dict(os.environ)
    proc = subprocess.run(
        ["pg_dump", "--dbname", dsn, "--file", dump_path, "--no-owner", "--no-privileges"],
        capture_output=True,
        text=True,
        timeout=1800,
        env=env,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"pg_dump failed: {(proc.stderr or proc.stdout).strip()}")


def sanitize_name(value):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("._") or "log"


def smtp_settings():
    return {
        "host": os.environ.get("SMTP_HOST", "").strip(),
        "port": int((os.environ.get("SMTP_PORT", "0") or "0").strip() or "0"),
        "user": os.environ.get("SMTP_USER", "").strip(),
        "password": os.environ.get("SMTP_PASS", "").strip(),
        "from_addr": os.environ.get("SMTP_FROM", "").strip(),
    }


def smtp_ready():
    cfg = smtp_settings()
    return bool(cfg["host"] and cfg["port"] and cfg["user"] and cfg["password"] and cfg["from_addr"])


def send_email_message(to_addr, subject, body_text, body_html=None, cc_addrs=None):
    if not smtp_ready():
        return False, "SMTP is not configured."
    cfg = smtp_settings()
    try:
        to_list = [to_addr] if isinstance(to_addr, str) else [x for x in (to_addr or []) if x]
        cc_list = [x for x in (cc_addrs or []) if x]
        recipients = to_list + cc_list
        if not recipients:
            return False, "No recipient email provided."
        if body_html:
            msg = MIMEMultipart("alternative")
            msg.attach(MIMEText(body_text, "plain", "utf-8"))
            msg.attach(MIMEText(body_html, "html", "utf-8"))
        else:
            msg = MIMEText(body_text, "plain", "utf-8")
        msg["Subject"] = subject
        msg["From"] = cfg["from_addr"]
        msg["To"] = ", ".join(to_list)
        if cc_list:
            msg["Cc"] = ", ".join(cc_list)
        with smtplib.SMTP(cfg["host"], cfg["port"], timeout=20) as server:
            server.starttls()
            server.login(cfg["user"], cfg["password"])
            server.sendmail(cfg["from_addr"], recipients, msg.as_string())
        return True, "Email sent."
    except Exception as exc:
        return False, f"Failed to send email: {exc}"


def get_admin_emails(conn):
    rows = conn.execute(
        """
        SELECT email
        FROM users
        WHERE role IN ('master','editor')
          AND email IS NOT NULL
          AND email LIKE '%@%'
        ORDER BY role, username
        """
    ).fetchall()
    out = []
    seen = set()
    for r in rows:
        email = (r[0] or r["email"] or "").strip()
        if not email:
            continue
        low = email.lower()
        if low in seen:
            continue
        seen.add(low)
        out.append(email)
    return out


def send_backup_confirmation_email(conn, backup_type, archive_path, gdrive_path, deleted_count, deleted_bytes, log_sync_note=""):
    recipients = get_admin_emails(conn)
    if not recipients:
        return False, "No master/editor email recipients configured."
    size_mb = os.path.getsize(archive_path) / 1024 / 1024 if archive_path and os.path.exists(archive_path) else 0.0
    deleted_gb = deleted_bytes / 1024 / 1024 / 1024
    subject = f"ZPL Backup Confirmation | {backup_type} | {datetime.datetime.utcnow().strftime('%Y-%m-%d')}"
    body = [
        f"Backup type: {backup_type}",
        f"Archive: {archive_path}",
        f"Archive size: {size_mb:.2f} MB",
        f"Google Drive path: {gdrive_path}",
        "Local server retention: delete local backups older than 7 days after upload to Google Drive.",
        f"Local backups deleted this run: {deleted_count}",
        f"Space freed this run: {deleted_gb:.2f} GB",
    ]
    if log_sync_note:
        body.append(log_sync_note)
    ok, msg = send_email_message(recipients[:1], subject, "\n".join(body), cc_addrs=recipients[1:])
    return ok, msg


def export_journal_unit_day(unit_name, day, out_path):
    next_day = day + datetime.timedelta(days=1)
    cmd = [
        "journalctl",
        "-u",
        unit_name,
        "--since",
        f"{day.isoformat()} 00:00:00 UTC",
        "--until",
        f"{next_day.isoformat()} 00:00:00 UTC",
        "--utc",
        "--no-pager",
        "-o",
        "short-iso",
    ]
    with tempfile.NamedTemporaryFile(prefix="zpl_log_export_", suffix=".log", delete=False) as tmp:
        temp_log_path = tmp.name
    try:
        with open(temp_log_path, "wb") as handle:
            proc = subprocess.run(cmd, stdout=handle, stderr=subprocess.PIPE, timeout=1800)
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"journalctl export failed for {unit_name}: {err}")
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(temp_log_path, "rb") as src, gzip.open(out_path, "wb", compresslevel=6) as dst:
            shutil.copyfileobj(src, dst)
    finally:
        if os.path.exists(temp_log_path):
            os.remove(temp_log_path)


def prune_local_log_exports(log_root, keep_days):
    cutoff = time.time() - (keep_days * 86400)
    if not os.path.isdir(log_root):
        return
    for root, _, files in os.walk(log_root):
        for name in files:
            path = os.path.join(root, name)
            try:
                if os.path.getmtime(path) < cutoff:
                    os.remove(path)
                    prune_empty_dirs(os.path.dirname(path), log_root)
            except OSError:
                pass


def sync_rotated_log_files(remote, folder, rclone_base_cmd, keep_days, log_line):
    cutoff = time.time() - (keep_days * 86400)
    patterns = [
        "/var/log/nginx/*.log*",
        "/var/log/postgresql/*.log*",
    ]
    uploaded = 0
    for pattern in patterns:
        for path in sorted(glob.glob(pattern)):
            if not os.path.isfile(path):
                continue
            try:
                if os.path.getmtime(path) >= cutoff:
                    continue
            except OSError:
                continue
            remote_rel = f"{folder.rstrip('/')}/logs/files/{path.lstrip('/').replace(os.sep, '/')}"
            proc = subprocess.run(
                list(rclone_base_cmd) + ["copyto", path, f"{remote}:{remote_rel}"],
                capture_output=True,
                text=True,
                timeout=600,
            )
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout).strip()
                raise RuntimeError(f"Failed to upload log file {path}: {err}")
            os.remove(path)
            uploaded += 1
            log_line(f"Uploaded and removed old log file: {path}")
    return uploaded


def sync_service_logs(remote, folder, rclone_base_cmd, app_dir, keep_days, log_line):
    units = [
        "zplapp.service",
        "zpl-backup-daily.service",
        "zpl-backup-interval.service",
        "zpl-incremental-sync.service",
        "nginx.service",
        "postgresql.service",
    ]
    today = datetime.datetime.now(datetime.timezone.utc).date()
    log_root = os.path.join(app_dir, "log_exports", "journal")
    uploaded = 0
    for day_offset in range(1, keep_days + 1):
        day = today - datetime.timedelta(days=day_offset)
        yyyy = day.strftime("%Y")
        mm = day.strftime("%m")
        dd = day.strftime("%d")
        for unit_name in units:
            unit_slug = sanitize_name(unit_name.replace(".service", ""))
            file_name = f"{unit_slug}_{day.strftime('%Y%m%d')}.log.gz"
            local_path = os.path.join(log_root, unit_slug, yyyy, mm, dd, file_name)
            export_journal_unit_day(unit_name, day, local_path)
            remote_rel = f"{folder.rstrip('/')}/logs/journal/{unit_slug}/{yyyy}/{mm}/{dd}/{file_name}"
            proc = subprocess.run(
                list(rclone_base_cmd) + ["copyto", local_path, f"{remote}:{remote_rel}"],
                capture_output=True,
                text=True,
                timeout=600,
            )
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout).strip()
                raise RuntimeError(f"Failed to upload journal archive {file_name}: {err}")
            uploaded += 1
    prune_local_log_exports(os.path.join(app_dir, "log_exports"), keep_days)
    rotated_count = sync_rotated_log_files(remote, folder, rclone_base_cmd, keep_days, log_line)
    return uploaded, rotated_count


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--type", default="manual", choices=["manual", "daily", "interval"])
    parser.add_argument("--triggered-by", type=int, default=None)
    args = parser.parse_args()

    app_dir = os.path.dirname(os.path.abspath(__file__))
    uploads_dir = os.path.join(app_dir, "uploads")
    backup_dir = backup_root_dir(app_dir)

    conn = database.get_db()
    enabled = get_setting(conn, "backup_enabled", "1") == "1"
    remote = get_setting(conn, "backup_remote", "gdrive")
    folder = get_setting(conn, "backup_folder", "ZPL_Backups")
    keep_daily = int(get_setting(conn, "backup_retention_daily", "30") or 30)
    keep_interval = int(get_setting(conn, "backup_retention_interval", "120") or 120)
    keep_manual = int(get_setting(conn, "backup_retention_manual", "30") or 30)
    keep_map = {"daily": max(1, keep_daily), "interval": max(1, keep_interval), "manual": max(1, keep_manual)}
    app_dsn = resolve_app_dsn()

    run_id, started = start_run(conn, args.type, args.triggered_by)
    run_lines = []

    def log_line(text):
        line = f"[{now_utc()}] {text}"
        run_lines.append(line)
        print(line)

    dump_path = meta_path = None
    try:
        log_line(f"Backup run started. type={args.type}")
        rclone_bin = shutil.which("rclone") or "/usr/bin/rclone"
        if not os.path.exists(rclone_bin):
            raise RuntimeError("rclone binary not found. Install rclone or set absolute path.")
        log_line(f"Using rclone binary: {rclone_bin}")
        rclone_cfg = resolve_rclone_config_path()
        ensure_rclone_config_permissions(rclone_cfg)
        rclone_base_cmd = [rclone_bin]
        if os.path.exists(rclone_cfg):
            rclone_base_cmd.extend(["--config", rclone_cfg])
            log_line(f"Using rclone config: {rclone_cfg}")
        if args.type in ("daily", "interval") and not enabled:
            finish_run(conn, run_id, "skipped", "Backup disabled in settings.", run_log="\n".join(run_lines[-10:]))
            print(json.dumps({"status": "skipped", "message": "disabled"}))
            return 0

        stamp_dt = datetime.datetime.now(datetime.timezone.utc)
        ts = stamp_dt.strftime("%Y%m%d_%H%M%S")
        dump_path = os.path.join(tempfile.gettempdir(), f"zpl_app_{ts}.sql")
        archive_name = f"zpl_backup_{args.type}_{ts}.tar.gz"
        archive_dir = dated_backup_dir(backup_dir, args.type, stamp_dt)
        archive_path = os.path.join(archive_dir, archive_name)

        run_pg_dump(app_dsn, dump_path)
        log_line("PostgreSQL export created.")

        meta = {
            "type": args.type,
            "started_at": started,
            "created_at": now_utc(),
            "host": os.uname().nodename if hasattr(os, "uname") else "unknown",
            "database_engine": "PostgreSQL/TimescaleDB",
            "database_export": os.path.basename(dump_path),
            "uploads_included": os.path.isdir(uploads_dir),
        }
        meta_path = os.path.join(tempfile.gettempdir(), f"zpl_meta_{ts}.json")
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2)

        with tarfile.open(archive_path, "w:gz") as tar:
            tar.add(dump_path, arcname=f"db/{os.path.basename(dump_path)}")
            tar.add(meta_path, arcname="metadata.json")
            if os.path.isdir(uploads_dir):
                tar.add(uploads_dir, arcname="uploads")
        log_line(f"Archive created: {archive_path}")

        checksum = sha256_file(archive_path)
        size = os.path.getsize(archive_path)
        gdrive_rel = remote_backup_path(folder, args.type, stamp_dt, archive_name)
        gdrive_path = f"{remote}:{gdrive_rel}"
        proc = subprocess.run(
            rclone_base_cmd + ["copyto", archive_path, gdrive_path],
            capture_output=True,
            text=True,
            timeout=600,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"rclone upload failed: {(proc.stderr or proc.stdout).strip()}")

        log_sync_note = ""
        if args.type == "daily":
            try:
                journal_count, rotated_count = sync_service_logs(
                    remote,
                    folder,
                    rclone_base_cmd,
                    app_dir,
                    keep_days=7,
                    log_line=log_line,
                )
                log_sync_note = (
                    f"Log sync complete: {journal_count} journal archives uploaded; "
                    f"{rotated_count} old file logs moved to Google Drive."
                )
                log_line(log_sync_note)
            except Exception as exc:
                log_sync_note = f"Log sync warning: {exc}"
                log_line(log_sync_note)

        deleted_count, deleted_bytes = prune_local_by_age(backup_dir, args.type, keep_map[args.type])
        prune_msg = (
            f"Local prune complete: deleted {deleted_count} {args.type} backup(s), "
            f"freed {deleted_bytes / 1024 / 1024 / 1024:.2f} GB."
        )
        log_line(prune_msg)
        msg = "Backup uploaded to Google Drive."
        if log_sync_note:
            msg += f" {log_sync_note}"
        msg += f" {prune_msg}"
        if args.type == "daily":
            email_ok, email_msg = send_backup_confirmation_email(
                conn,
                args.type,
                archive_path,
                gdrive_path,
                deleted_count,
                deleted_bytes,
                log_sync_note=log_sync_note,
            )
            msg += f" Email status: {email_msg}"
            log_line(f"Backup email status: {email_msg}")
        finish_run(conn, run_id, "success", msg, archive_path, size, checksum, gdrive_path, run_log="\n".join(run_lines[-10:]))
        print(json.dumps({"status": "success", "archive": archive_path, "gdrive_path": gdrive_path}))
        return 0
    except Exception as exc:
        log_line(f"Failed: {exc}")
        finish_run(conn, run_id, "failed", str(exc), run_log="\n".join(run_lines[-10:]))
        print(json.dumps({"status": "failed", "error": str(exc)}))
        return 1
    finally:
        conn.close()
        for path in (dump_path, meta_path):
            if path and os.path.exists(path):
                os.remove(path)


if __name__ == "__main__":
    raise SystemExit(main())
