# Telegram Telethon Suite (Webapp + TUI)

This repository contains two versions:

- `webapp/`: Full Flask web application including Telegram Personal (Telethon) tab and APIs.
- `tui/`: Terminal UI client for Telegram via Telethon.

## Security first

This repo is prepared to avoid committing secrets:

- Sensitive files are ignored via `.gitignore`.
- Runtime secrets must come from environment variables.
- Do not commit live API IDs, API hashes, OTP/session values, DB DSNs, SMTP credentials.

## 1) Webapp version

```bash
cd webapp
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
# set required env vars first (especially ZPL_PG_DSN)
python app.py
```

Then open the app and use the Telegram tab.

## 2) TUI version

```bash
cd tui
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python telegram_tui.py
```

The TUI now includes:

- OpenClaw-style terminal workspace with split dashboard panels
- login mode selector:
  - full phone OTP mode
  - API/hash + saved session mode
  - API/hash + pasted StringSession mode
  - local session reset mode
- command palette (`:help`, `:chats`, `:open`, `:preview`, `:export`, `:search`, `:action`, `:jobs`, `:wait`)
- background job queue support via `--bg` + job monitor
- persistent workspace state (theme/chat/offset/limits)
- cached chat viewer + search over fetched messages
- plugin-style actions (`summarize`, `links`, `export_range`, `pipeline`)
- telemetry/health counters + private logs panel
- navigation shortcuts (`j`, `k`, `gg`, `g`)
- robust error handling: command errors do not exit the app; options remain available

Exports are written to `tui/exports`.

## Environment template

Use `.env.example` at repo root as starting point.
