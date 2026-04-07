#!/usr/bin/env python3
import argparse
import os
import shutil
import subprocess
import tarfile
import tempfile


def resolve_app_dsn():
    dsn = os.environ.get("ZPL_PG_DSN") or os.environ.get("ZERODHA_APP_PG_DSN")
    if not dsn:
        raise RuntimeError("ZPL_PG_DSN or ZERODHA_APP_PG_DSN must be set.")
    return dsn


def main():
    p = argparse.ArgumentParser(description="Restore ZPL PostgreSQL backup archive")
    p.add_argument("--archive", help="Local .tar.gz backup archive")
    p.add_argument("--from-drive", help="Drive object path like gdrive:ZPL_Backups/manual/file.tar.gz")
    p.add_argument("--service", default="zplapp", help="systemd service name")
    args = p.parse_args()

    app_dir = os.path.dirname(os.path.abspath(__file__))
    uploads_dir = os.path.join(app_dir, "uploads")

    if not args.archive and not args.from_drive:
        raise SystemExit("Provide --archive or --from-drive")

    work = tempfile.mkdtemp(prefix="zpl_restore_")
    archive = args.archive
    if args.from_drive:
        archive = os.path.join(work, "download.tar.gz")
        proc = subprocess.run(["rclone", "copyto", args.from_drive, archive], capture_output=True, text=True)
        if proc.returncode != 0:
            raise SystemExit(f"Drive download failed: {(proc.stderr or proc.stdout).strip()}")

    subprocess.run(["systemctl", "stop", args.service], check=False)
    try:
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(work)

        extracted_dump = None
        for root, _, files in os.walk(os.path.join(work, "db")):
            for name in files:
                if name.endswith(".sql"):
                    extracted_dump = os.path.join(root, name)
                    break
            if extracted_dump:
                break
        if not extracted_dump:
            raise SystemExit("No PostgreSQL export found in archive.")

        restore_cmd = ["psql", resolve_app_dsn(), "-f", extracted_dump]
        proc = subprocess.run(restore_cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise SystemExit(f"Database restore failed: {(proc.stderr or proc.stdout).strip()}")

        extracted_uploads = os.path.join(work, "uploads")
        if os.path.isdir(extracted_uploads):
            if os.path.isdir(uploads_dir):
                shutil.rmtree(uploads_dir)
            shutil.copytree(extracted_uploads, uploads_dir)
    finally:
        subprocess.run(["systemctl", "start", args.service], check=False)
        shutil.rmtree(work, ignore_errors=True)

    print("Restore completed.")


if __name__ == "__main__":
    main()
