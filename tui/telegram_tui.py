import asyncio
import datetime as dt
import os
import re
from pathlib import Path

from dotenv import load_dotenv
from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.prompt import IntPrompt, Prompt
from rich.table import Table
from rich.text import Text

try:
    from telethon import TelegramClient
    from telethon.errors import SessionPasswordNeededError
    from telethon.sessions import StringSession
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


def _clear_saved_session() -> None:
    if SESSION_FILE.exists():
        SESSION_FILE.unlink()


def _header() -> None:
    title = Text("Telegram Telethon TUI", style="bold white")
    subtitle = Text("Interactive terminal workflow", style="dim")
    body = Text.assemble(title, "\n", subtitle)
    console.print(Panel(body, border_style="cyan", box=box.ROUNDED, padding=(1, 2)))


def _show_help() -> None:
    help_text = (
        "[bold]Next actions[/bold]\n"
        "- [cyan]1[/cyan] List chats: inspect available chat IDs and names.\n"
        "- [cyan]2[/cyan] Preview messages: check before exporting.\n"
        "- [cyan]3[/cyan] Export chat: save to text file in `tui/exports`.\n"
        "- [cyan]4[/cyan] Show session info: confirm login user and session status.\n"
        "- [cyan]5[/cyan] Switch account/login mode without restarting TUI."
    )
    console.print(Panel(help_text, border_style="blue", box=box.ROUNDED))


def _show_result_status(ok: bool, message: str) -> None:
    title = "Completed" if ok else "Action Error"
    style = "green" if ok else "red"
    console.print(Panel(message, title=title, border_style=style, box=box.ROUNDED))
    _show_help()


def _render_login_modes() -> str:
    t = Table(box=box.SIMPLE_HEAVY, show_header=True, header_style="bold cyan")
    t.add_column("Mode")
    t.add_column("Use case")
    t.add_column("Requires")
    t.add_row("1", "Quick connect from saved session", "API ID + API Hash + saved session")
    t.add_row("2", "Phone OTP login (full login flow)", "API ID + API Hash + phone + OTP")
    t.add_row("3", "Paste StringSession login", "API ID + API Hash + StringSession")
    t.add_row("4", "Clear saved session and re-login", "No credentials erased except local session")
    console.print(t)
    return Prompt.ask("Select login mode", choices=["1", "2", "3", "4"], default="1")


def _collect_api_creds() -> tuple[int, str, str]:
    api_id_raw = os.getenv("TG_API_ID", "").strip() or Prompt.ask("Telegram API ID")
    api_hash = os.getenv("TG_API_HASH", "").strip() or Prompt.ask("Telegram API Hash")
    phone = os.getenv("TG_PHONE", "").strip()
    try:
        api_id = int(api_id_raw)
    except Exception as exc:
        raise RuntimeError("API ID must be numeric") from exc
    return api_id, api_hash, phone


async def _authorize(client: TelegramClient, phone_default: str) -> None:
    await client.connect()
    if await client.is_user_authorized():
        me = await client.get_me()
        name = getattr(me, "username", "") or getattr(me, "first_name", "") or "unknown"
        console.print(f"[green]Connected as {name}[/green]")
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
    name = getattr(me, "username", "") or getattr(me, "first_name", "") or "unknown"
    console.print(f"[green]Login successful: {name}[/green]")


async def login_flow() -> TelegramClient:
    api_id, api_hash, phone = _collect_api_creds()

    while True:
        mode = _render_login_modes()

        if mode == "4":
            _clear_saved_session()
            console.print("[yellow]Saved local session cleared.[/yellow]")
            continue

        if mode == "1":
            session_str = os.getenv("TG_SESSION", "").strip() or _read_session()
            if not session_str:
                console.print("[yellow]No saved session found. Use mode 2 or 3 first.[/yellow]")
                continue
            client = TelegramClient(StringSession(session_str), api_id, api_hash)
            await client.connect()
            if not await client.is_user_authorized():
                await client.disconnect()
                console.print("[yellow]Saved session is invalid/expired. Use mode 2 or 3.[/yellow]")
                continue
            me = await client.get_me()
            name = getattr(me, "username", "") or getattr(me, "first_name", "") or "unknown"
            console.print(f"[green]Session login successful: {name}[/green]")
            _write_session(client.session.save())
            return client

        if mode == "2":
            session_str = _read_session()
            client = TelegramClient(StringSession(session_str), api_id, api_hash)
            await _authorize(client, phone)
            _write_session(client.session.save())
            return client

        if mode == "3":
            pasted = Prompt.ask("Paste StringSession").strip()
            if not pasted:
                console.print("[yellow]StringSession cannot be empty.[/yellow]")
                continue
            client = TelegramClient(StringSession(pasted), api_id, api_hash)
            await client.connect()
            if not await client.is_user_authorized():
                await client.disconnect()
                console.print("[yellow]StringSession invalid. Try again.[/yellow]")
                continue
            me = await client.get_me()
            name = getattr(me, "username", "") or getattr(me, "first_name", "") or "unknown"
            console.print(f"[green]StringSession login successful: {name}[/green]")
            _write_session(client.session.save())
            return client


async def cmd_list_dialogs(client: TelegramClient) -> None:
    limit = IntPrompt.ask("How many chats", default=50)
    table = Table(title="Chats", box=box.MINIMAL_DOUBLE_HEAD, header_style="bold cyan")
    table.add_column("#", justify="right", style="cyan")
    table.add_column("Chat ID", style="magenta")
    table.add_column("Title", overflow="fold")
    table.add_column("Type")

    idx = 0
    async for d in client.iter_dialogs(limit=limit):
        idx += 1
        entity = d.entity
        if getattr(entity, "broadcast", False):
            chat_type = "channel"
        elif getattr(entity, "megagroup", False):
            chat_type = "group"
        else:
            chat_type = entity.__class__.__name__.replace("Peer", "").lower()
        table.add_row(str(idx), str(getattr(entity, "id", "")), d.name or "", chat_type)

    console.print(table)
    _show_help()


async def _resolve_entity(client: TelegramClient, key: str):
    key = key.strip()
    if not key:
        raise RuntimeError("Chat id/username is required")
    if key.lstrip("-").isdigit():
        return await client.get_entity(int(key))
    return await client.get_entity(key)


async def cmd_preview_messages(client: TelegramClient) -> None:
    chat_key = Prompt.ask("Chat id / @username")
    limit = IntPrompt.ask("Preview messages", default=20)
    entity = await _resolve_entity(client, chat_key)

    table = Table(title="Message Preview", box=box.SIMPLE_HEAVY, header_style="bold cyan")
    table.add_column("Msg ID", style="cyan")
    table.add_column("Time")
    table.add_column("Sender")
    table.add_column("Text", overflow="fold")

    async for m in client.iter_messages(entity, limit=limit):
        ts = m.date.astimezone().strftime("%Y-%m-%d %H:%M:%S") if m.date else ""
        txt = ((m.message or "").replace("\r", " ").replace("\n", " "))[:120]
        if m.media is not None:
            txt = (txt + " [media]").strip()
        table.add_row(str(m.id), ts, str(m.sender_id or ""), txt)

    console.print(table)
    _show_help()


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

    console.print(
        Panel(
            f"[green]Export completed[/green]\n"
            f"Messages: [bold]{written}[/bold]\n"
            f"File: [cyan]{out_path}[/cyan]",
            title="Export",
            border_style="green",
            box=box.ROUNDED,
        )
    )
    _show_help()


async def cmd_show_user(client: TelegramClient) -> None:
    me = await client.get_me()
    panel = Panel(
        f"user_id: [cyan]{getattr(me, 'id', '')}[/cyan]\n"
        f"username: [cyan]{getattr(me, 'username', '')}[/cyan]\n"
        f"name: [cyan]{getattr(me, 'first_name', '')}[/cyan]\n"
        f"session_file: [cyan]{SESSION_FILE}[/cyan]",
        title="Current Session",
        border_style="magenta",
        box=box.ROUNDED,
    )
    console.print(panel)
    _show_help()


def _menu() -> str:
    table = Table(box=box.SIMPLE, show_header=False)
    table.add_column("Key", style="bold cyan", no_wrap=True)
    table.add_column("Action")
    table.add_row("1", "List chats")
    table.add_row("2", "Preview messages")
    table.add_row("3", "Fetch and export chat to text")
    table.add_row("4", "Show current user/session")
    table.add_row("5", "Switch login/account mode")
    table.add_row("6", "Exit")
    console.print(table)
    return Prompt.ask("Select action", choices=["1", "2", "3", "4", "5", "6"], default="1").strip()


async def run() -> None:
    load_dotenv(BASE_DIR.parent / ".env", override=False)
    load_dotenv(BASE_DIR.parent / ".env.example", override=False)

    _header()
    client = await login_flow()

    try:
        _show_help()
        while True:
            choice = _menu()
            if choice == "6":
                break
            try:
                if choice == "1":
                    await cmd_list_dialogs(client)
                    _show_result_status(True, "Chat list loaded. Select next option.")
                elif choice == "2":
                    await cmd_preview_messages(client)
                    _show_result_status(True, "Message preview loaded. Select next option.")
                elif choice == "3":
                    await cmd_fetch_export(client)
                    _show_result_status(True, "Export command finished. Select next option.")
                elif choice == "4":
                    await cmd_show_user(client)
                    _show_result_status(True, "Session info shown. Select next option.")
                elif choice == "5":
                    await client.disconnect()
                    console.print("[yellow]Switching account/login mode...[/yellow]")
                    client = await login_flow()
                    _show_result_status(True, "Login mode switched. Select next option.")
            except Exception as exc:
                _show_result_status(False, f"{type(exc).__name__}: {exc}")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(run())
