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

The TUI can:

- login using API ID/API Hash (+ phone/OTP flow)
- list dialogs/chats
- fetch messages by chat id or username
- export messages to text files

## Environment template

Use `.env.example` at repo root as starting point.
