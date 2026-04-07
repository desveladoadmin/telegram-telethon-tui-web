import asyncio
import datetime as dt
import os
import re
from pathlib import Path

from dotenv import load_dotenv
from rich.console import Console
from rich.prompt import Prompt, IntPrompt
from rich.table import Table

try:
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    from telethon.errors import SessionPasswordNeededError
except Exception as exc:
    raise SystemExit(f"telethon import failed: {exc}")

console = Console()
BASE_DIR = Path(__file__).resolve().parent
EXPORT_DIR = BASE_DIR / "exports"
SESSION_FILE = BASE_DIR / ".telegram_session.txt"


def _safe_name(value: str) -> str:
    x = re.sub(r"[^A-Za-z0-9._-]+", "_", (value or "chat").strip())
    return x[:80] or "chat"


def _read_session() -> str:
    if SESSION_FILE.exists():
        return SESSION_FILE.read_text(encoding="utf-8").strip()
    return ""


def _write_session(session: str) -> None:
    SESSION_FILE.write_text((session or "").strip(), encoding="utf-8")


async def _authorize(client: TelegramClient, phone_default: str) -> None:
    await client.connect()
    if await client.is_user_authorized():
        me = await client.get_me()
        console.print(f"[green]Connected as {getattr(me, 'username', '') or getattr(me, 'first_name', '')}[/green]")
        return

    phone = Prompt.ask("Phone number (+countrycode...)", default=phone_default or "").strip()
    if not phone:
        raise RuntimeError("Phone number is required for OTP login.")

    sent = await client.send_code_request(phone)
    code = Prompt.ask("Enter OTP code")
    try:
        await client.sign_in(phone=phone, code=code, phone_code_hash=sent.phone_code_hash)
    except SessionPasswordNeededError:
        pw = Prompt.ask("2FA password", password=True)
        await client.sign_in(password=pw)

    me = await client.get_me()
    console.print(f"[green]Login successful: {getattr(me, 'username', '') or getattr(me, 'first_name', '')}[/green]")


async def cmd_list_dialogs(client: TelegramClient) -> None:
    limit = IntPrompt.ask("How many chats", default=50)
    table = Table(title="Telegram Dialogs")
    table.add_column("#", style="cyan", justify="right")
    table.add_column("Chat ID", style="magenta")
    table.add_column("Title")
    table.add_column("Type")

    idx = 0
    async for d in client.iter_dialogs(limit=limit):
        idx += 1
        entity = d.entity
        chat_type = "channel" if getattr(entity, "broadcast", False) else ("group" if getattr(entity, "megagroup", False) else entity.__class__.__name__.replace("Peer", "").lower())
        table.add_row(str(idx), str(getattr(entity, "id", "")), d.name or "", chat_type)

    console.print(table)


async def _resolve_entity(client: TelegramClient, key: str):
    key = key.strip()
    if not key:
        raise RuntimeError("Chat id/username is required")
    if key.lstrip("-").isdigit():
        return await client.get_entity(int(key))
    return await client.get_entity(key)


async def cmd_fetch_export(client: TelegramClient) -> None:
    chat_key = Prompt.ask("Chat id / @username")
    limit = IntPrompt.ask("Message limit", default=500)
    include_media_note = Prompt.ask("Include media marker in text? (y/n)", default="y").lower().startswith("y")

    entity = await _resolve_entity(client, chat_key)
    title = getattr(entity, "title", None) or getattr(entity, "username", None) or str(getattr(entity, "id", chat_key))

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    fname = f"{_safe_name(title)}_{stamp}.txt"
    out_path = EXPORT_DIR / fname

    written = 0
    with out_path.open("w", encoding="utf-8") as f:
        async for m in client.iter_messages(entity, limit=limit):
            ts = m.date.astimezone().strftime("%Y-%m-%d %H:%M:%S") if m.date else ""
            sender = str(m.sender_id or "")
            text = (m.message or "").replace("\r", "")
            f.write(f"[{ts}] sender={sender} msg_id={m.id}\n")
            if text:
                f.write(text + "\n")
            if include_media_note and m.media is not None:
                f.write("[media]\n")
            f.write("\n")
            written += 1

    console.print(f"[green]Exported {written} messages -> {out_path}[/green]")


async def main() -> None:
    load_dotenv(BASE_DIR.parent / ".env", override=False)
    load_dotenv(BASE_DIR.parent / ".env.example", override=False)

    api_id_raw = os.getenv("TG_API_ID", "").strip()
    api_hash = os.getenv("TG_API_HASH", "").strip()
    phone = os.getenv("TG_PHONE", "").strip()

    if not api_id_raw:
        api_id_raw = Prompt.ask("Telegram API ID")
    if not api_hash:
        api_hash = Prompt.ask("Telegram API Hash")
    if not phone:
        phone = Prompt.ask("Phone (optional, needed for OTP login)", default="")

    try:
        api_id = int(api_id_raw)
    except Exception:
        raise RuntimeError("API ID must be numeric")

    session_str = os.getenv("TG_SESSION", "").strip() or _read_session()
    client = TelegramClient(StringSession(session_str), api_id, api_hash)

    try:
        await _authorize(client, phone)
        _write_session(client.session.save())

        while True:
            console.print("\n[bold]Telegram TUI[/bold]")
            console.print("1) List chats")
            console.print("2) Fetch + export messages")
            console.print("3) Show current user")
            console.print("4) Exit")
            choice = Prompt.ask("Select", default="1").strip()

            if choice == "1":
                await cmd_list_dialogs(client)
            elif choice == "2":
                await cmd_fetch_export(client)
            elif choice == "3":
                me = await client.get_me()
                console.print(f"[cyan]user_id={getattr(me, 'id', '')} username={getattr(me, 'username', '')} name={getattr(me, 'first_name', '')}[/cyan]")
            elif choice == "4":
                break
            else:
                console.print("[yellow]Invalid option[/yellow]")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
