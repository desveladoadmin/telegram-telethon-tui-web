Desvelado ZPL App - Claude Backup 1
====================================
Date: 2026-03-16

DEPLOY STEPS:
1. Copy this folder to /var/www/zplapp on the server
2. Create venv: python3 -m venv venv
3. Install deps: venv/bin/pip install -r requirements.txt
4. Configure database.py for PostgreSQL connection
5. Run: gunicorn app:app --bind 0.0.0.0:5000
6. Tables auto-create on first request

NOTE: Database not included (PostgreSQL).
      Fetch fresh instrument data from Zerodha Connect tab.
      OHLC data will be fetched on demand via Live Fetch.
