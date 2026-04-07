from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import queue
import requests
import signal
import socket
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from kiteconnect import KiteTicker


IST = ZoneInfo("Asia/Kolkata")
LOG = logging.getLogger("zerodha_pg_stream_worker")
SCHEMA_PATH = Path(__file__).parent / "schema" / "zerodha_pg_schema.sql"
MARKET_START_HHMM = "09:15"
MARKET_STOP_HHMM = "15:30"


def configure_logging() -> None:
    level = os.environ.get("ZERODHA_LOG_LEVEL", "INFO").upper()
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )



class _PGLogHandler(logging.Handler):
    def __init__(self, dsn):
        super().__init__(logging.WARNING)
        self._dsn  = dsn
        self._conn = None

    def _get_conn(self):
        import psycopg
        if self._conn is None or self._conn.closed:
            self._conn = psycopg.connect(self._dsn, autocommit=True)
        return self._conn

    def emit(self, record):
        try:
            tb = ""
            if record.exc_info:
                import traceback
                tb = "".join(traceback.format_exception(*record.exc_info))
            elif record.exc_text:
                tb = record.exc_text
            source = f"{record.pathname}:{record.lineno}" if record.pathname else record.name
            conn = self._get_conn()
            conn.execute(
                "INSERT INTO app_error_logs (level, source, message, traceback) VALUES (%s, %s, %s, %s)",
                (record.levelname[:20], source[:200], record.getMessage()[:2000], tb[:8000]),
            )
        except Exception:
            self._conn = None

    def close(self):
        try:
            if self._conn and not self._conn.closed:
                self._conn.close()
        except Exception:
            pass
        super().close()

def now_ist() -> dt.datetime:
    return dt.datetime.now(IST)


def minute_bucket(value: dt.datetime) -> dt.datetime:
    return value.astimezone(IST).replace(second=0, microsecond=0)


def classify_instrument(meta: dict[str, Any]) -> str:
    segment = (meta.get("segment") or "").upper()
    option_type = (meta.get("option_type") or "").upper()
    if "INDICES" in segment:
        return "INDEX"
    if option_type in {"CE", "PE"}:
        return "OPTION"
    if "FUT" in option_type or "FUT" in segment:
        return "FUTURE"
    return "CASH"


def clean_api_key(raw: str) -> str:
    api_key = (raw or "").strip()
    if "api_key=" in api_key:
        api_key = api_key.split("api_key=", 1)[1]
        for sep in ("&", " ", "\n", "\r", '"', "'"):
            if sep in api_key:
                api_key = api_key.split(sep, 1)[0]
    if ":" in api_key and api_key.count(":") == 1 and len(api_key) > 30:
        api_key = api_key.split(":", 1)[0]
    return api_key.strip()


def clean_access_token(raw: str, api_key: str = "") -> str:
    token = (raw or "").strip()
    if not token:
        return ""
    if token.lower().startswith("token "):
        token = token[6:].strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if "access_token=" in token:
        token = token.split("access_token=", 1)[1]
    if "&" in token:
        token = token.split("&", 1)[0]
    token = token.strip().strip('"').strip("'")
    if ":" in token and api_key:
        left, right = token.split(":", 1)
        if left.strip() == api_key.strip() and right.strip():
            token = right.strip()
    return token.strip()


def tick_timestamp(tick: dict[str, Any], received_at: dt.datetime) -> dt.datetime:
    for key in ("exchange_timestamp", "last_trade_time", "timestamp"):
        value = tick.get(key)
        if isinstance(value, dt.datetime):
            if value.tzinfo is None:
                return value.replace(tzinfo=IST)
            return value.astimezone(IST)
    return received_at


def as_float(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except Exception:
        return None


def normalize_date(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, dt.date):
        return value.isoformat()
    text = str(value).strip()
    return text or None


def parse_token_list(value: str) -> list[int]:
    out: list[int] = []
    for item in (value or "").replace("\n", ",").split(","):
        item = item.strip()
        if not item:
            continue
        out.append(int(float(item)))
    return sorted(set(tok for tok in out if tok > 0))


def normalize_hhmm(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    parts = text.split(":", 1)
    if len(parts) != 2:
        return ""
    try:
        hh = int(parts[0])
        mm = int(parts[1][:2])
    except Exception:
        return ""
    if hh < 0 or hh > 23 or mm < 0 or mm > 59:
        return ""
    return f"{hh:02d}:{mm:02d}"


def time_in_range_ist(start_hhmm: str, stop_hhmm: str, now_dt: dt.datetime | None = None) -> bool:
    start_hhmm = normalize_hhmm(start_hhmm)
    stop_hhmm = normalize_hhmm(stop_hhmm)
    if not start_hhmm or not stop_hhmm:
        return True
    now_dt = (now_dt or now_ist()).astimezone(IST)
    cur_mins = now_dt.hour * 60 + now_dt.minute
    sh, sm = [int(x) for x in start_hhmm.split(":", 1)]
    eh, em = [int(x) for x in stop_hhmm.split(":", 1)]
    start_mins = sh * 60 + sm
    stop_mins = eh * 60 + em
    if start_mins == stop_mins:
        return True
    if start_mins < stop_mins:
        return start_mins <= cur_mins <= stop_mins
    return cur_mins >= start_mins or cur_mins <= stop_mins


def requirement_window_ist(now_dt: dt.datetime, start_hhmm: str, stop_hhmm: str) -> tuple[dt.datetime, dt.datetime]:
    now_dt = now_dt.astimezone(IST).replace(second=0, microsecond=0)
    sh, sm = [int(x) for x in normalize_hhmm(start_hhmm).split(":", 1)]
    eh, em = [int(x) for x in normalize_hhmm(stop_hhmm).split(":", 1)]
    start_dt = now_dt.replace(hour=sh, minute=sm)
    stop_dt = now_dt.replace(hour=eh, minute=em)
    if stop_dt < start_dt:
        stop_dt += dt.timedelta(days=1)
    return start_dt, stop_dt


def last_completed_market_minute_ist(now_dt: dt.datetime | None = None) -> dt.datetime:
    current = (now_dt or now_ist()).astimezone(IST)
    minute_open = current.replace(second=0, microsecond=0)
    return minute_open - dt.timedelta(minutes=1)


def load_tokens(args: argparse.Namespace) -> list[int]:
    if args.tokens_file:
        text = Path(args.tokens_file).read_text(encoding="utf-8")
        return parse_token_list(text)
    if args.tokens:
        return parse_token_list(args.tokens)
    env_file = os.environ.get("ZERODHA_TOKENS_FILE", "")
    if env_file:
        text = Path(env_file).read_text(encoding="utf-8")
        return parse_token_list(text)
    env_tokens = os.environ.get("ZERODHA_TOKENS", "")
    if env_tokens:
        return parse_token_list(env_tokens)
    return []


class AppPgSource:
    """Reads Zerodha credentials and instrument metadata from the main app PostgreSQL DB."""

    def __init__(self, dsn: str) -> None:
        self.dsn = dsn

    def _connect(self):
        import psycopg as _psycopg
        from psycopg.rows import dict_row as _dict_row
        return _psycopg.connect(self.dsn, row_factory=_dict_row, connect_timeout=5)

    def _read_setting(self, conn, key: str, default: str = "") -> str:
        row = conn.execute("SELECT value FROM settings WHERE key = %s", (key,)).fetchone()
        if not row:
            return default
        return row["value"] if row["value"] is not None else default

    def _get_table_columns(self, conn, table_name: str) -> set:
        rows = conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=%s",
            (table_name,)
        ).fetchall()
        return {r["column_name"] for r in rows}

    def load_credentials(self) -> tuple:
        with self._connect() as conn:
            api_key = clean_api_key(self._read_setting(conn, "zerodha_api_key", ""))
            access_token = clean_access_token(self._read_setting(conn, "zerodha_access_token", ""), api_key=api_key)
        api_key = api_key or clean_api_key(os.environ.get("ZERODHA_API_KEY", ""))
        access_token = access_token or clean_access_token(os.environ.get("ZERODHA_ACCESS_TOKEN", ""), api_key=api_key)
        if not api_key or not access_token:
            raise RuntimeError("Missing Zerodha api_key/access_token in PostgreSQL settings or environment.")
        return api_key, access_token

    def load_instrument_metadata(self, tokens: list) -> dict:
        if not tokens:
            return {}
        placeholders = ",".join("%s" for _ in tokens)
        sql = f"""
            SELECT instrument_token, exchange, exchange_token, tradingsymbol, name, segment,
                   expiry, strike, UPPER(TRIM(instrument_type)) AS option_type
            FROM zerodha_instruments
            WHERE instrument_token IN ({placeholders})
        """
        out: dict = {}
        with self._connect() as conn:
            for row in conn.execute(sql, tokens).fetchall():
                meta = dict(row)
                meta["instrument_token"] = int(meta["instrument_token"])
                meta["strike"] = as_float(meta.get("strike"))
                meta["expiry"] = (meta.get("expiry") or "").strip() or None
                meta["exchange_token"] = (meta.get("exchange_token") or "").strip()
                meta["option_type"] = (meta.get("option_type") or "").strip()
                meta["instrument_kind"] = classify_instrument(meta)
                out[meta["instrument_token"]] = meta
        for token in tokens:
            out.setdefault(token, {
                "instrument_token": token,
                "exchange": "",
                "exchange_token": "",
                "tradingsymbol": str(token),
                "name": "",
                "segment": "",
                "expiry": None,
                "strike": None,
                "option_type": "",
                "instrument_kind": "UNKNOWN",
            })
        return out

    def load_blocked_tokens(self) -> set:
        """Return set of instrument tokens blocked by the user via UI."""
        try:
            with self._connect() as conn:
                raw = self._read_setting(conn, "_zltp_blocked_tokens_json", "[]")
                entries = json.loads(raw) if raw else []
                return set(int(e["token"]) for e in entries if e.get("token"))
        except Exception as exc:
            LOG.warning("load_blocked_tokens failed: %s", exc)
            return set()

    def load_desired_tokens(self) -> list:
        """Load all tokens from the app's _zltp_desired_json setting (sheet signals + algo hub)."""
        try:
            with self._connect() as conn:
                raw = self._read_setting(conn, "_zltp_desired_json", "[]")
                tokens = json.loads(raw) if raw else []
                return [int(t) for t in tokens if int(t) > 0]
        except Exception as exc:
            LOG.warning("load_desired_tokens failed: %s", exc)
            return []

    def load_enabled_option_requirement_tokens(self) -> list:
        with self._connect() as conn:
            cols = self._get_table_columns(conn, "zerodha_requirements_options")
            if "stream_enabled" not in cols:
                return []
            has_schedule = {"ws_schedule_enabled", "ws_start_time", "ws_stop_time"}.issubset(cols)
            reqs = conn.execute(
                """
                SELECT exchange, segment, name, expiry, base_value, each_side,
                       COALESCE((ws_schedule_enabled::text)::int, 0) AS ws_schedule_enabled,
                       COALESCE(ws_start_time, '') AS ws_start_time,
                       COALESCE(ws_stop_time, '') AS ws_stop_time
                FROM zerodha_requirements_options
                WHERE COALESCE((stream_enabled::text)::int, 0) = 1
                ORDER BY exchange, segment, name, expiry
                """
            ).fetchall()
            tokens: set = set()
            now_dt = now_ist()
            for req in reqs:
                if has_schedule and int(req["ws_schedule_enabled"] or 0) == 1:
                    if not time_in_range_ist(req["ws_start_time"], req["ws_stop_time"], now_dt=now_dt):
                        continue
                tokens.update(self._resolve_option_requirement_tokens(conn, req))
            return sorted(tokens)

    def load_active_option_requirement_jobs(self, now_dt=None) -> list:
        now_dt = (now_dt or now_ist()).astimezone(IST)
        if now_dt.weekday() >= 5:
            return []
        with self._connect() as conn:
            cols = self._get_table_columns(conn, "zerodha_requirements_options")
            if "stream_enabled" not in cols:
                return []
            has_schedule = {"ws_schedule_enabled", "ws_start_time", "ws_stop_time"}.issubset(cols)
            reqs = conn.execute(
                """
                SELECT id, exchange, segment, name, expiry, base_value, each_side,
                       COALESCE((stream_enabled::text)::int, 0) AS stream_enabled,
                       COALESCE((ws_schedule_enabled::text)::int, 0) AS ws_schedule_enabled,
                       COALESCE(ws_start_time, '') AS ws_start_time,
                       COALESCE(ws_stop_time, '') AS ws_stop_time
                FROM zerodha_requirements_options
                WHERE COALESCE((stream_enabled::text)::int, 0) = 1
                ORDER BY exchange, segment, name, expiry
                """
            ).fetchall()
            jobs: list = []
            for req in reqs:
                start_hhmm = MARKET_START_HHMM
                stop_hhmm = MARKET_STOP_HHMM
                if has_schedule and int(req["ws_schedule_enabled"] or 0) == 1:
                    start_hhmm = normalize_hhmm(req["ws_start_time"]) or MARKET_START_HHMM
                    stop_hhmm = normalize_hhmm(req["ws_stop_time"]) or MARKET_STOP_HHMM
                    if not time_in_range_ist(start_hhmm, stop_hhmm, now_dt=now_dt):
                        continue
                elif not time_in_range_ist(MARKET_START_HHMM, MARKET_STOP_HHMM, now_dt=now_dt):
                    continue
                start_dt_r, stop_dt_r = requirement_window_ist(now_dt, start_hhmm, stop_hhmm)
                for item in self._resolve_option_requirement_jobs(conn, req, start_dt_r, min(last_completed_market_minute_ist(now_dt), stop_dt_r)):
                    jobs.append(item)
            return jobs

    def load_existing_ohlc_timestamps(self, token: int, interval: str, start_dt, end_dt) -> set:
        if token <= 0:
            return set()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT ts FROM zerodha_ohlc
                WHERE instrument_token=%s AND interval=%s AND ts>=%s AND ts<=%s
                """,
                (int(token), (interval or "minute").strip(),
                 start_dt.strftime("%Y-%m-%d %H:%M:%S"),
                 end_dt.strftime("%Y-%m-%d %H:%M:%S")),
            ).fetchall()
            return {str(row["ts"] or "").replace("T", " ")[:19] for row in rows if row["ts"]}

    def persist_historical_candles(self, job: dict, candles: list) -> int:
        token = int(job.get("instrument_token") or 0)
        tradingsymbol = (job.get("tradingsymbol") or "").strip()
        interval = (job.get("interval") or "minute").strip() or "minute"
        if token <= 0 or not candles:
            return 0
        with self._connect() as conn:
            for row in candles:
                ts_raw = str(row[0]).replace("T", " ")
                # Zerodha returns IST timestamps; add +05:30 so PG stores correct UTC
                if not any(c in ts_raw for c in ("+", "Z", "z")):
                    ts_raw = ts_raw[:19] + "+05:30"
                conn.execute(
                    """
                    INSERT INTO zerodha_ohlc(
                        instrument_token, exchange_token, tradingsymbol, ts,
                        open, high, low, close, volume, interval, source, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'historical_gapfill', NOW())
                    ON CONFLICT (instrument_token, ts, interval) DO UPDATE SET
                        open=EXCLUDED.open, high=EXCLUDED.high, low=EXCLUDED.low,
                        close=EXCLUDED.close, volume=EXCLUDED.volume,
                        source=EXCLUDED.source, updated_at=EXCLUDED.updated_at
                    """,
                    (token, "", tradingsymbol, ts_raw,
                     float(row[1] or 0), float(row[2] or 0),
                     float(row[3] or 0), float(row[4] or 0),
                     float(row[5] or 0), interval),
                )
                conn.execute(
                    """
                    INSERT INTO data_master_ohlc(
                        instrument_token, exchange_token, tradingsymbol, ts,
                        open, high, low, close, volume, interval, source, source_priority, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'historical_gapfill', 20, NOW())
                    ON CONFLICT (instrument_token, ts, interval) DO UPDATE SET
                        exchange_token=EXCLUDED.exchange_token,
                        tradingsymbol=EXCLUDED.tradingsymbol,
                        open=CASE WHEN EXCLUDED.source_priority >= data_master_ohlc.source_priority THEN EXCLUDED.open ELSE data_master_ohlc.open END,
                        high=CASE WHEN EXCLUDED.source_priority >= data_master_ohlc.source_priority THEN EXCLUDED.high ELSE data_master_ohlc.high END,
                        low=CASE WHEN EXCLUDED.source_priority >= data_master_ohlc.source_priority THEN EXCLUDED.low ELSE data_master_ohlc.low END,
                        close=CASE WHEN EXCLUDED.source_priority >= data_master_ohlc.source_priority THEN EXCLUDED.close ELSE data_master_ohlc.close END,
                        volume=CASE WHEN EXCLUDED.source_priority >= data_master_ohlc.source_priority THEN EXCLUDED.volume ELSE data_master_ohlc.volume END,
                        source=CASE WHEN EXCLUDED.source_priority >= data_master_ohlc.source_priority THEN EXCLUDED.source ELSE data_master_ohlc.source END,
                        source_priority=GREATEST(data_master_ohlc.source_priority, EXCLUDED.source_priority),
                        updated_at=NOW()
                    """,
                    (token, "", tradingsymbol, ts_raw,
                     float(row[1] or 0), float(row[2] or 0),
                     float(row[3] or 0), float(row[4] or 0),
                     float(row[5] or 0), interval),
                )
            conn.commit()
        return len(candles)

    def upsert_data_master_websocket_rows(self, rows: list[tuple[Any, ...]]) -> None:
        if not rows:
            return
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO data_master_ohlc(
                        instrument_token, exchange_token, tradingsymbol, ts,
                        open, high, low, close, volume, interval, source, source_priority, updated_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, 'minute', 'websocket', 30, NOW()
                    )
                    ON CONFLICT (instrument_token, ts, interval) DO UPDATE SET
                        exchange_token=EXCLUDED.exchange_token,
                        tradingsymbol=EXCLUDED.tradingsymbol,
                        open=CASE WHEN EXCLUDED.source_priority >= data_master_ohlc.source_priority THEN EXCLUDED.open ELSE data_master_ohlc.open END,
                        high=CASE WHEN EXCLUDED.source_priority >= data_master_ohlc.source_priority THEN EXCLUDED.high ELSE data_master_ohlc.high END,
                        low=CASE WHEN EXCLUDED.source_priority >= data_master_ohlc.source_priority THEN EXCLUDED.low ELSE data_master_ohlc.low END,
                        close=CASE WHEN EXCLUDED.source_priority >= data_master_ohlc.source_priority THEN EXCLUDED.close ELSE data_master_ohlc.close END,
                        volume=CASE WHEN EXCLUDED.source_priority >= data_master_ohlc.source_priority THEN EXCLUDED.volume ELSE data_master_ohlc.volume END,
                        source='websocket',
                        source_priority=GREATEST(data_master_ohlc.source_priority, 30),
                        updated_at=NOW()
                    """,
                    [
                        (
                            row[0],  # instrument_token
                            row[3],  # exchange_token
                            row[4],  # tradingsymbol
                            str(row[1]).replace("T", " ")[:19] + "+05:30",  # candle_ts_ist (IST -> UTC for PG TIMESTAMPTZ)
                            row[11], row[12], row[13], row[14], row[15],
                        )
                        for row in rows
                    ],
                )
            conn.commit()

    def set_gapfill_alert(self, active: bool, message: str = "") -> None:
        with self._connect() as conn:
            for key, val in [
                ('zerodha_gapfill_alert_active', '1' if active else '0'),
                ('zerodha_gapfill_alert_message', (message or '').strip()),
                ('zerodha_gapfill_alert_day', now_ist().strftime('%Y-%m-%d')),
            ]:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (%s, %s) "
                    "ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value",
                    (key, val)
                )
            conn.commit()

    def _resolve_option_requirement_tokens(self, conn, req: dict) -> list:
        chain = conn.execute(
            """
            SELECT instrument_token, CAST(strike AS FLOAT) AS strike, UPPER(TRIM(instrument_type)) AS itype
            FROM zerodha_instruments
            WHERE exchange = %s AND segment = %s AND name = %s AND expiry = %s
              AND UPPER(TRIM(instrument_type)) IN ('CE', 'PE')
            ORDER BY CAST(strike AS FLOAT), UPPER(TRIM(instrument_type))
            """,
            (req["exchange"], req["segment"], req["name"], req["expiry"]),
        ).fetchall()
        strikes = sorted({int(round(float(x["strike"] or 0))) for x in chain if float(x["strike"] or 0) > 0})
        if not strikes:
            return []
        step = 50
        if len(strikes) > 1:
            diffs = [b - a for a, b in zip(strikes, strikes[1:]) if b - a > 0]
            if diffs:
                step = sorted(diffs)[0]
        base = float(req["base_value"] or 0)
        center = int(round(base / step) * step) if base > 0 else strikes[len(strikes) // 2]
        each_side = max(1, int(req["each_side"] or 1))
        by_key = {(int(round(float(x["strike"] or 0))), x["itype"]): int(x["instrument_token"]) for x in chain}
        out: list = []
        for idx in range(1, each_side + 1):
            ce_tok = by_key.get((center + (idx * step), "CE"))
            pe_tok = by_key.get((center - (idx * step), "PE"))
            if ce_tok:
                out.append(int(ce_tok))
            if pe_tok:
                out.append(int(pe_tok))
        return out

    def _resolve_option_requirement_jobs(self, conn, req: dict, start_dt, end_dt) -> list:
        if end_dt <= start_dt:
            return []
        chain = conn.execute(
            """
            SELECT instrument_token, exchange, tradingsymbol,
                   CAST(strike AS FLOAT) AS strike, UPPER(TRIM(instrument_type)) AS itype
            FROM zerodha_instruments
            WHERE exchange = %s AND segment = %s AND name = %s AND expiry = %s
              AND UPPER(TRIM(instrument_type)) IN ('CE', 'PE')
            ORDER BY CAST(strike AS FLOAT), UPPER(TRIM(instrument_type))
            """,
            (req["exchange"], req["segment"], req["name"], req["expiry"]),
        ).fetchall()
        strikes = sorted({int(round(float(x["strike"] or 0))) for x in chain if float(x["strike"] or 0) > 0})
        if not strikes:
            return []
        step = 50
        if len(strikes) > 1:
            diffs = [b - a for a, b in zip(strikes, strikes[1:]) if b - a > 0]
            if diffs:
                step = sorted(diffs)[0]
        base = float(req["base_value"] or 0)
        center = int(round(base / step) * step) if base > 0 else strikes[len(strikes) // 2]
        each_side = max(1, int(req["each_side"] or 1))
        by_key = {(int(round(float(x["strike"] or 0))), x["itype"]): x for x in chain}
        jobs: list = []
        for idx in range(1, each_side + 1):
            for item in (by_key.get((center + (idx * step), "CE")), by_key.get((center - (idx * step), "PE"))):
                if not item:
                    continue
                jobs.append({
                    "requirement_id": int(req["id"] or 0),
                    "instrument_token": int(item["instrument_token"] or 0),
                    "exchange": (item["exchange"] or "").strip(),
                    "tradingsymbol": (item["tradingsymbol"] or "").strip(),
                    "from_ts": start_dt.replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S"),
                    "to_ts": end_dt.replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S"),
                    "interval": "minute",
                })
        return jobs

class PgWriter:
    def __init__(self, dsn: str, worker_name: str) -> None:
        self.dsn = dsn
        self.worker_name = worker_name
        self.conn = None
        self._connect()

    def _connect(self) -> None:
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError("psycopg is not installed. Install `psycopg[binary]`.") from exc
        self.conn = psycopg.connect(self.dsn, autocommit=False)

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()

    def ensure_schema(self) -> None:
        sql = SCHEMA_PATH.read_text(encoding="utf-8")
        with self.conn.cursor() as cur:
            for statement in sql.split(";"):
                statement = statement.strip()
                if statement:
                    cur.execute(statement)
        self.conn.commit()

    def upsert_worker_state(
        self,
        status: str,
        subscribed_count: int,
        queue_depth: int,
        last_tick_at_ist: dt.datetime | None,
        last_flush_at_ist: dt.datetime | None,
        last_error: str,
    ) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO zerodha_stream_workers(
                    worker_name, host_name, pid, status, subscribed_count, queue_depth,
                    last_tick_at_ist, last_flush_at_ist, last_error, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
                ON CONFLICT(worker_name) DO UPDATE SET
                    host_name=EXCLUDED.host_name,
                    pid=EXCLUDED.pid,
                    status=EXCLUDED.status,
                    subscribed_count=EXCLUDED.subscribed_count,
                    queue_depth=EXCLUDED.queue_depth,
                    last_tick_at_ist=EXCLUDED.last_tick_at_ist,
                    last_flush_at_ist=EXCLUDED.last_flush_at_ist,
                    last_error=EXCLUDED.last_error,
                    updated_at=NOW()
                """,
                (
                    self.worker_name,
                    socket.gethostname(),
                    os.getpid(),
                    status,
                    subscribed_count,
                    queue_depth,
                    last_tick_at_ist.replace(tzinfo=None) if last_tick_at_ist else None,
                    last_flush_at_ist.replace(tzinfo=None) if last_flush_at_ist else None,
                    last_error[:2000] if last_error else "",
                ),
            )
        self.conn.commit()

    def persist_ticks(self, rows: list[tuple[Any, ...]]) -> None:
        if not rows:
            return
        with self.conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO zerodha_live_ticks_current(
                    instrument_token, exchange, exchange_token, tradingsymbol, name, segment,
                    expiry, strike, option_type, instrument_kind, tick_ts_ist, received_at_ist,
                    last_price, last_traded_quantity, average_traded_price, volume_traded,
                    total_buy_quantity, total_sell_quantity, ohlc_open, ohlc_high, ohlc_low,
                    ohlc_close, change_percent, raw_json
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s::jsonb
                )
                """,
                rows,
            )

    def upsert_ohlc_rows(self, rows: list[tuple[Any, ...]]) -> None:
        if not rows:
            return
        with self.conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO zerodha_live_ohlc_1m(
                    instrument_token, candle_ts_ist, exchange, exchange_token, tradingsymbol,
                    name, segment, expiry, strike, option_type, instrument_kind, open, high,
                    low, close, volume, tick_count, first_tick_ts_ist, last_tick_ts_ist,
                    source, updated_at
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, 'websocket', NOW()
                )
                ON CONFLICT(instrument_token, candle_ts_ist) DO UPDATE SET
                    exchange=EXCLUDED.exchange,
                    exchange_token=EXCLUDED.exchange_token,
                    tradingsymbol=EXCLUDED.tradingsymbol,
                    name=EXCLUDED.name,
                    segment=EXCLUDED.segment,
                    expiry=EXCLUDED.expiry,
                    strike=EXCLUDED.strike,
                    option_type=EXCLUDED.option_type,
                    instrument_kind=EXCLUDED.instrument_kind,
                    open=EXCLUDED.open,
                    high=EXCLUDED.high,
                    low=EXCLUDED.low,
                    close=EXCLUDED.close,
                    volume=EXCLUDED.volume,
                    tick_count=EXCLUDED.tick_count,
                    first_tick_ts_ist=EXCLUDED.first_tick_ts_ist,
                    last_tick_ts_ist=EXCLUDED.last_tick_ts_ist,
                    source=EXCLUDED.source,
                    updated_at=NOW()
                """,
                rows,
            )

    def delete_finalized_ticks(self, rows: list[tuple[int, dt.datetime, dt.datetime]]) -> None:
        if not rows:
            return
        with self.conn.cursor() as cur:
            cur.executemany(
                """
                DELETE FROM zerodha_live_ticks_current
                WHERE instrument_token = %s AND tick_ts_ist >= %s AND tick_ts_ist < %s
                """,
                rows,
            )

    def prune_old_ticks(self, cutoff_ist: dt.datetime) -> int:
        """Delete all raw ticks older than cutoff_ist (IST naive).

        Called periodically (every ~60 s) to bound table size for ticks that were
        not cleaned up by delete_finalized_ticks (e.g. after a crash, or tokens
        that are no longer being aggregated).
        """
        cutoff = cutoff_ist.replace(tzinfo=None)
        with self.conn.cursor() as cur:
            cur.execute(
                "DELETE FROM zerodha_live_ticks_current WHERE tick_ts_ist < %s",
                (cutoff,),
            )
            return cur.rowcount or 0

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()


@dataclass
class CandleState:
    instrument_token: int
    candle_ts_ist: dt.datetime
    meta: dict[str, Any]
    open: float
    high: float
    low: float
    close: float
    volume: float
    tick_count: int
    first_tick_ts_ist: dt.datetime
    last_tick_ts_ist: dt.datetime
    last_cumulative_volume: float | None

    def update(self, price: float, tick_ts_ist: dt.datetime, volume_traded: float | None) -> None:
        self.high = max(self.high, price)
        self.low = min(self.low, price)
        self.close = price
        self.tick_count += 1
        self.last_tick_ts_ist = tick_ts_ist
        if self.last_cumulative_volume is not None and volume_traded is not None:
            self.volume += max(volume_traded - self.last_cumulative_volume, 0.0)
        self.last_cumulative_volume = volume_traded

    def as_row(self) -> tuple[Any, ...]:
        return (
            self.instrument_token,
            self.candle_ts_ist.replace(tzinfo=None),
            self.meta.get("exchange", ""),
            self.meta.get("exchange_token", ""),
            self.meta.get("tradingsymbol", ""),
            self.meta.get("name", ""),
            self.meta.get("segment", ""),
            normalize_date(self.meta.get("expiry")),
            self.meta.get("strike"),
            self.meta.get("option_type", ""),
            self.meta.get("instrument_kind", ""),
            self.open,
            self.high,
            self.low,
            self.close,
            self.volume,
            self.tick_count,
            self.first_tick_ts_ist.replace(tzinfo=None),
            self.last_tick_ts_ist.replace(tzinfo=None),
        )


class TickAggregator:
    def __init__(self) -> None:
        self.candles: dict[tuple[int, dt.datetime], CandleState] = {}

    def apply_tick(
        self,
        token: int,
        meta: dict[str, Any],
        price: float,
        tick_ts_ist: dt.datetime,
        volume_traded: float | None,
    ) -> list[CandleState]:
        finalized: list[CandleState] = []
        bucket = minute_bucket(tick_ts_ist)
        key = (token, bucket)
        if key not in self.candles:
            finalized.extend(self.finalize_before(bucket, token))
            self.candles[key] = CandleState(
                instrument_token=token,
                candle_ts_ist=bucket,
                meta=meta,
                open=price,
                high=price,
                low=price,
                close=price,
                volume=0.0,
                tick_count=1,
                first_tick_ts_ist=tick_ts_ist,
                last_tick_ts_ist=tick_ts_ist,
                last_cumulative_volume=volume_traded,
            )
        else:
            self.candles[key].update(price, tick_ts_ist, volume_traded)
        return finalized

    def finalize_before(self, current_bucket: dt.datetime, token: int | None = None) -> list[CandleState]:
        finalized: list[CandleState] = []
        for key in sorted(list(self.candles.keys()), key=lambda item: (item[0], item[1])):
            state = self.candles[key]
            if token is not None and state.instrument_token != token:
                continue
            if state.candle_ts_ist < current_bucket:
                finalized.append(self.candles.pop(key))
        return finalized

    def finalize_ready(self, wall_clock: dt.datetime) -> list[CandleState]:
        return self.finalize_before(minute_bucket(wall_clock))


class StreamWorker:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.compat_live_ohlc_table = bool(int(args.compat_live_ohlc_table or 0))
        self.explicit_tokens = load_tokens(args)
        self.tokens = list(self.explicit_tokens)
        self.sqlite_source = AppPgSource(args.app_pg_dsn)
        self._refresh_target_tokens(initial=True)
        self.metadata = self.sqlite_source.load_instrument_metadata(self.tokens)
        self.last_error = ""
        self.api_key = ""
        self.access_token = ""
        self._load_credentials()
        self.pg = PgWriter(args.pg_dsn, args.worker_name)
        self.pg.ensure_schema()
        self.queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=args.queue_maxsize)
        self.aggregator = TickAggregator()
        self.stop_event = threading.Event()
        self.writer_thread = threading.Thread(target=self._writer_loop, daemon=True, name="pg-writer")
        self.monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True, name="ws-monitor")
        self.last_tick_at = 0.0
        self.last_flush_at_ist: dt.datetime | None = None
        self.ws: KiteTicker | None = None
        self.connected = threading.Event()
        self.metadata_lock = threading.Lock()
        self.subscription_lock = threading.Lock()
        self.connection_lock = threading.Lock()
        self.last_connect_attempt_at = 0.0
        self.last_credentials_refresh_at = 0.0
        self.last_runtime_refresh_at = 0.0
        self.last_idle_warning_at = 0.0
        self.last_gapfill_at = 0.0
        self.last_queue_full_log_at = 0.0
        if not self.compat_live_ohlc_table:
            LOG.info("Compatibility live OHLC table writes are disabled; canonical 1m OHLC persists to data_master_ohlc only.")

    def refresh_metadata(self) -> None:
        with self.metadata_lock:
            self.metadata = self.sqlite_source.load_instrument_metadata(self.tokens)

    def _load_credentials(self) -> bool:
        old_creds = (self.api_key, self.access_token)
        try:
            api_key, access_token = self.sqlite_source.load_credentials()
        except Exception as exc:
            self.api_key = ""
            self.access_token = ""
            self.last_error = str(exc)
            return old_creds != ("", "")
        self.api_key = api_key
        self.access_token = access_token
        if self.last_error.startswith("Missing Zerodha api_key/access_token"):
            self.last_error = ""
        return old_creds != (self.api_key, self.access_token)

    def _refresh_target_tokens(self, initial: bool = False) -> bool:
        dynamic_tokens = self.sqlite_source.load_enabled_option_requirement_tokens()
        desired_tokens = self.sqlite_source.load_desired_tokens()
        blocked_tokens = self.sqlite_source.load_blocked_tokens()
        all_tokens = set(self.explicit_tokens + dynamic_tokens + desired_tokens)
        if blocked_tokens:
            removed = all_tokens & blocked_tokens
            if removed:
                LOG.info("Blocked tokens excluded from subscription: %s", sorted(removed))
            all_tokens -= blocked_tokens
        merged = sorted(all_tokens)
        old_tokens = set(self.tokens)
        new_tokens = set(merged)
        self.tokens = merged
        if initial:
            return old_tokens != new_tokens
        if old_tokens == new_tokens:
            return False
        LOG.info("Refreshing subscriptions. Old=%s New=%s", len(old_tokens), len(new_tokens))
        self.refresh_metadata()
        if self.ws is None or not self.connected.is_set():
            return True
        mode = {"ltp": self.ws.MODE_LTP, "quote": self.ws.MODE_QUOTE, "full": self.ws.MODE_FULL}[self.args.ws_mode]
        remove_tokens = sorted(old_tokens - new_tokens)
        add_tokens = sorted(new_tokens - old_tokens)
        with self.subscription_lock:
            if remove_tokens:
                try:
                    self.ws.unsubscribe(remove_tokens)
                except Exception:
                    LOG.exception("Failed to unsubscribe tokens: %s", remove_tokens)
            if add_tokens:
                try:
                    self.ws.subscribe(add_tokens)
                    self.ws.set_mode(mode, add_tokens)
                except Exception:
                    LOG.exception("Failed to subscribe tokens: %s", add_tokens)
            if not new_tokens:
                LOG.warning("All websocket tokens removed; waiting for next refresh to add new targets.")
        return True

    def _close_websocket(self) -> None:
        with self.connection_lock:
            ws = self.ws
            self.ws = None
            self.connected.clear()
        if ws is not None:
            try:
                ws.close()
            except Exception:
                LOG.exception("Failed closing websocket")

    def _open_websocket_if_needed(self) -> None:
        now_ts = time.time()
        if self.stop_event.is_set():
            return
        if not self.tokens:
            self._close_websocket()
            self._worker_state("idle")
            return
        if not self.api_key or not self.access_token:
            self._close_websocket()
            self._worker_state("waiting_credentials")
            return
        if self.connected.is_set() and self.ws is not None:
            return
        if now_ts - self.last_connect_attempt_at < self.args.connect_retry_sec:
            return
        with self.connection_lock:
            if self.ws is not None or self.connected.is_set():
                return
            self.last_connect_attempt_at = now_ts
            self.last_error = ""
            ws = KiteTicker(
                self.api_key,
                self.access_token,
                reconnect=True,
                reconnect_max_tries=50,
                reconnect_max_delay=60,
            )
            ws.on_connect = self._on_connect
            ws.on_ticks = self._on_ticks
            ws.on_close = self._on_close
            ws.on_error = self._on_error
            if hasattr(ws, "on_reconnect"):
                ws.on_reconnect = self._on_reconnect
            if hasattr(ws, "on_noreconnect"):
                ws.on_noreconnect = self._on_noreconnect
            self.ws = ws
            self._worker_state("connecting")
            try:
                ws.connect(threaded=True)
            except Exception as exc:
                self.ws = None
                self.last_error = f"connect failed: {exc}"
                LOG.exception("Websocket connect failed")
                self._worker_state("error")

    def _refresh_runtime_state(self, force: bool = False) -> None:
        now_ts = time.time()
        if not force and now_ts - self.last_runtime_refresh_at < self.args.state_refresh_sec:
            return
        self.last_runtime_refresh_at = now_ts
        creds_changed = False
        if now_ts - self.last_credentials_refresh_at >= self.args.credentials_refresh_sec:
            creds_changed = self._load_credentials()
            self.last_credentials_refresh_at = now_ts
        tokens_changed = False
        try:
            tokens_changed = self._refresh_target_tokens(initial=False)
        except Exception as exc:
            self.last_error = f"metadata refresh failed: {exc}"
            LOG.exception(self.last_error)
            self._worker_state("error")
            return
        if creds_changed:
            LOG.info("Zerodha credentials changed; forcing websocket reconnect.")
            self._close_websocket()
        elif tokens_changed and not self.tokens:
            self._close_websocket()
        self._open_websocket_if_needed()

    def _build_missing_gap_ranges(self, job: dict[str, Any], end_dt: dt.datetime) -> list[dict[str, Any]]:
        token = int(job.get("instrument_token") or 0)
        interval = (job.get("interval") or "minute").strip().lower()
        step_min = {"minute": 1, "3minute": 3, "5minute": 5, "10minute": 10, "15minute": 15, "30minute": 30, "60minute": 60}.get(interval, 0)
        if token <= 0 or step_min <= 0:
            return []
        try:
            start_dt = dt.datetime.strptime(job["from_ts"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=IST)
        except Exception:
            return []
        if end_dt <= start_dt:
            return []
        existing = self.sqlite_source.load_existing_ohlc_timestamps(token, interval, start_dt.replace(tzinfo=None), end_dt.replace(tzinfo=None))
        step = dt.timedelta(minutes=step_min)
        cursor = start_dt
        missing_start = None
        prev_bucket = None
        gaps: list[dict[str, Any]] = []
        while cursor <= end_dt:
            bucket_txt = cursor.replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")
            if bucket_txt not in existing:
                if missing_start is None:
                    missing_start = cursor
                prev_bucket = cursor
            elif missing_start is not None:
                gaps.append(
                    {
                        **job,
                        "from_ts": missing_start.replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S"),
                        "to_ts": prev_bucket.replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S"),
                    }
                )
                missing_start = None
                prev_bucket = None
            cursor += step
        if missing_start is not None and prev_bucket is not None:
            gaps.append(
                {
                    **job,
                    "from_ts": missing_start.replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S"),
                    "to_ts": prev_bucket.replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S"),
                }
            )
        return gaps

    def _fetch_historical_gap(self, job: dict[str, Any]) -> tuple[bool, str]:
        token = int(job.get("instrument_token") or 0)
        interval = (job.get("interval") or "minute").strip()
        from_ts = (job.get("from_ts") or "").strip()
        to_ts = (job.get("to_ts") or "").strip()
        if token <= 0 or not from_ts or not to_ts or not self.api_key or not self.access_token:
            return False, "missing token/time range or credentials"
        try:
            resp = requests.get(
                f"https://api.kite.trade/instruments/historical/{token}/{interval}",
                headers={
                    "X-Kite-Version": "3",
                    "Authorization": f"token {self.api_key}:{self.access_token}",
                },
                params={"from": from_ts, "to": to_ts, "continuous": "0", "oi": "0"},
                timeout=40,
            )
            payload = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
            if resp.status_code != 200 or (payload and payload.get("status") == "error"):
                return False, (payload.get("message") if isinstance(payload, dict) else "") or f"HTTP {resp.status_code}"
            candles = ((payload or {}).get("data") or {}).get("candles") or []
            if not candles:
                return False, "no candles returned"
            written = self.sqlite_source.persist_historical_candles(job, candles)
            return True, f"candles={written}"
        except Exception as exc:
            return False, str(exc)

    def _maybe_gapfill_missing_data(self) -> None:
        now_ts = time.time()
        if now_ts - self.last_gapfill_at < self.args.gapfill_refresh_sec:
            return
        self.last_gapfill_at = now_ts
        now_dt = now_ist()
        if now_dt.weekday() >= 5:
            self.sqlite_source.set_gapfill_alert(False, "")
            return
        jobs = self.sqlite_source.load_active_option_requirement_jobs(now_dt=now_dt)
        if not jobs:
            self.sqlite_source.set_gapfill_alert(False, "")
            return
        failures: list[str] = []
        sent = 0
        processed = 0
        end_dt = last_completed_market_minute_ist(now_dt)
        for job in jobs:
            if processed >= self.args.gapfill_max_jobs:
                break
            for gap_job in self._build_missing_gap_ranges(job, end_dt=end_dt):
                if processed >= self.args.gapfill_max_jobs:
                    break
                ok, msg = self._fetch_historical_gap(gap_job)
                processed += 1
                if ok:
                    sent += 1
                elif len(failures) < 5:
                    failures.append(f"{gap_job.get('tradingsymbol')}: {msg}")
        if failures:
            self.sqlite_source.set_gapfill_alert(True, " | ".join(failures))
            self.last_error = failures[0]
            LOG.warning("Gapfill failures: %s", failures)
        else:
            self.sqlite_source.set_gapfill_alert(False, "")
            if sent:
                LOG.info("Auto gapfill fetched %s missing range(s).", sent)

    def _worker_state(self, status: str) -> None:
        self.pg.upsert_worker_state(
            status=status,
            subscribed_count=len(self.tokens),
            queue_depth=self.queue.qsize(),
            last_tick_at_ist=dt.datetime.fromtimestamp(self.last_tick_at, IST) if self.last_tick_at else None,
            last_flush_at_ist=self.last_flush_at_ist,
            last_error=self.last_error,
        )

    def _build_tick_row(self, tick: dict[str, Any], received_at: dt.datetime) -> tuple[Any, ...] | None:
        token = int(tick.get("instrument_token") or 0)
        last_price = as_float(tick.get("last_price"))
        if token <= 0 or last_price is None:
            return None
        with self.metadata_lock:
            meta = self.metadata.get(token, {})
        tick_ts = tick_timestamp(tick, received_at)
        ohlc = tick.get("ohlc") or {}
        return (
            token,
            meta.get("exchange", ""),
            meta.get("exchange_token", ""),
            meta.get("tradingsymbol", str(token)),
            meta.get("name", ""),
            meta.get("segment", ""),
            normalize_date(meta.get("expiry")),
            meta.get("strike"),
            meta.get("option_type", ""),
            meta.get("instrument_kind", "UNKNOWN"),
            tick_ts.replace(tzinfo=None),
            received_at.replace(tzinfo=None),
            last_price,
            as_float(tick.get("last_traded_quantity")),
            as_float(tick.get("average_traded_price")),
            as_float(tick.get("volume_traded")),
            as_float(tick.get("total_buy_quantity")),
            as_float(tick.get("total_sell_quantity")),
            as_float(ohlc.get("open")),
            as_float(ohlc.get("high")),
            as_float(ohlc.get("low")),
            as_float(ohlc.get("close")),
            as_float(tick.get("change")),
            json.dumps(tick, default=str, separators=(",", ":"), sort_keys=True),
        )

    def _writer_loop(self) -> None:
        batch: list[tuple[Any, ...]] = []
        next_metadata_refresh = time.time() + self.args.metadata_refresh_sec
        while not self.stop_event.is_set() or not self.queue.empty():
            try:
                item = self.queue.get(timeout=self.args.flush_interval_ms / 1000.0)
                batch.append(item["row"])
                finalized = self.aggregator.apply_tick(
                    token=item["token"],
                    meta=item["meta"],
                    price=item["price"],
                    tick_ts_ist=item["tick_ts_ist"],
                    volume_traded=item["volume_traded"],
                )
                if finalized:
                    self._flush_batch(batch, finalized)
                    batch = []
            except queue.Empty:
                pass

            now_ts = time.time()
            if now_ts >= next_metadata_refresh:
                self._refresh_runtime_state(force=True)
                next_metadata_refresh = now_ts + self.args.metadata_refresh_sec

            if batch and len(batch) >= self.args.batch_size:
                self._flush_batch(batch, [])
                batch = []

            ready = self.aggregator.finalize_ready(now_ist())
            if batch or ready:
                self._flush_batch(batch, ready)
                batch = []

        tail_ready = self.aggregator.finalize_ready(now_ist() + dt.timedelta(minutes=10))
        self._flush_batch(batch, tail_ready)

    def _flush_batch(self, tick_rows: list[tuple[Any, ...]], finalized: list[CandleState]) -> None:
        try:
            if tick_rows:
                self.pg.persist_ticks(tick_rows)
            if finalized:
                finalized_rows = [state.as_row() for state in finalized]
                if self.compat_live_ohlc_table:
                    self.pg.upsert_ohlc_rows(finalized_rows)
                self.sqlite_source.upsert_data_master_websocket_rows(finalized_rows)
                self.pg.delete_finalized_ticks(
                    [
                        (
                            state.instrument_token,
                            state.candle_ts_ist.replace(tzinfo=None),
                            (state.candle_ts_ist + dt.timedelta(minutes=1)).replace(tzinfo=None),
                        )
                        for state in finalized
                    ]
                )
            self.pg.commit()
            self.last_flush_at_ist = now_ist()
            self._worker_state("running")
        except Exception as exc:
            self.pg.rollback()
            self.last_error = str(exc)
            LOG.exception("PostgreSQL flush failed: %s", exc)

    def _monitor_loop(self) -> None:
        _next_prune_at = time.time() + 60.0
        while not self.stop_event.is_set():
            time.sleep(2)
            self._refresh_runtime_state()
            self._maybe_gapfill_missing_data()

            # Prune old raw ticks every ~60 s to prevent unbounded table growth.
            # Ticks for completed 1-min candles are already deleted by delete_finalized_ticks;
            # this sweep handles leftovers (crash recovery, unsubscribed tokens, etc.).
            now_mono = time.time()
            if now_mono >= _next_prune_at:
                _next_prune_at = now_mono + 60.0
                try:
                    cutoff = now_ist() - dt.timedelta(minutes=2)
                    deleted = self.pg.prune_old_ticks(cutoff)
                    self.pg.commit()
                    if deleted:
                        LOG.info("Pruned %d old raw ticks (older than 2 min)", deleted)
                except Exception as exc:
                    LOG.warning("prune_old_ticks failed: %s", exc)
                    try:
                        self.pg.rollback()
                    except Exception:
                        pass

            if not self.connected.is_set():
                continue
            if self.last_tick_at and time.time() - self.last_tick_at > self.args.idle_restart_sec:
                now_ts = time.time()
                if now_ts - self.last_idle_warning_at >= self.args.idle_restart_sec:
                    self.last_error = f"idle warning: no ticks for {self.args.idle_restart_sec}s"
                    LOG.warning(self.last_error)
                    self._worker_state("running")
                    self.last_idle_warning_at = now_ts

    def _on_connect(self, ws: KiteTicker, _resp: Any) -> None:
        self.connected.set()
        self.last_error = ""
        self.last_idle_warning_at = 0.0
        if not self.tokens:
            self._refresh_target_tokens(initial=False)
        if not self.tokens:
            self.last_error = "No tokens available to subscribe."
            LOG.warning(self.last_error)
            return
        ws.subscribe(self.tokens)
        mode = {"ltp": ws.MODE_LTP, "quote": ws.MODE_QUOTE, "full": ws.MODE_FULL}[self.args.ws_mode]
        ws.set_mode(mode, self.tokens)
        LOG.info("Subscribed %s tokens in %s mode", len(self.tokens), self.args.ws_mode)
        self._worker_state("running")

    def _on_ticks(self, _ws: KiteTicker, ticks: list[dict[str, Any]]) -> None:
        received_at = now_ist()
        self.last_tick_at = time.time()
        self.last_idle_warning_at = 0.0
        for tick in ticks or []:
            token = int(tick.get("instrument_token") or 0)
            if token <= 0:
                continue
            with self.metadata_lock:
                meta = self.metadata.get(token, {}).copy()
            price = as_float(tick.get("last_price"))
            if price is None:
                continue
            payload = {
                "row": self._build_tick_row(tick, received_at),
                "token": token,
                "meta": meta,
                "price": price,
                "tick_ts_ist": tick_timestamp(tick, received_at),
                "volume_traded": as_float(tick.get("volume_traded")),
            }
            if payload["row"] is None:
                continue
            try:
                self.queue.put_nowait(payload)
            except queue.Full:
                self.last_error = "writer queue full; dropping tick batch"
                now_ts = time.time()
                if now_ts - float(self.last_queue_full_log_at or 0.0) >= 30.0:
                    self.last_queue_full_log_at = now_ts
                    LOG.error("%s (throttled)", self.last_error)
                break

    def _on_close(self, _ws: KiteTicker, code: int, reason: str) -> None:
        self.connected.clear()
        with self.connection_lock:
            if self.ws is _ws:
                self.ws = None
        LOG.warning("Websocket closed code=%s reason=%s", code, reason)
        self._worker_state("disconnected")

    def _on_error(self, _ws: KiteTicker, code: int, reason: str) -> None:
        self.last_error = f"{code}: {reason}"
        LOG.error("Websocket error: %s", self.last_error)
        self._worker_state("error")

    def _on_reconnect(self, _ws: KiteTicker, attempts_count: int) -> None:
        LOG.warning("Websocket reconnect attempt %s", attempts_count)

    def _on_noreconnect(self, _ws: KiteTicker) -> None:
        self.last_error = "KiteTicker stopped reconnecting"
        LOG.error(self.last_error)
        self._close_websocket()
        self._worker_state("disconnected")

    def run(self) -> None:
        self.writer_thread.start()
        self.monitor_thread.start()
        self._worker_state("starting")
        self._refresh_runtime_state(force=True)

        def stop_handler(*_args: Any) -> None:
            LOG.info("Stop requested")
            self.stop_event.set()
            self._close_websocket()

        signal.signal(signal.SIGINT, stop_handler)
        if hasattr(signal, "SIGTERM"):
            signal.signal(signal.SIGTERM, stop_handler)

        deadline = time.time() + self.args.duration_sec if self.args.duration_sec else None
        while not self.stop_event.is_set():
            time.sleep(0.5)
            if deadline and time.time() >= deadline:
                stop_handler()
        self.writer_thread.join(timeout=15)
        self._worker_state("stopped")
        self.pg.close()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Background Zerodha websocket -> PostgreSQL worker")
    parser.add_argument("--app-pg-dsn", default=os.environ.get("ZERODHA_APP_PG_DSN") or os.environ.get("ZPL_PG_DSN", ""))
    parser.add_argument("--pg-dsn", default=os.environ.get("ZERODHA_PG_DSN", ""))
    parser.add_argument("--worker-name", default=os.environ.get("ZERODHA_WORKER_NAME", "zerodha-pg-stream"))
    parser.add_argument("--tokens", default="")
    parser.add_argument("--tokens-file", default="")
    parser.add_argument("--ws-mode", default=os.environ.get("ZERODHA_WS_MODE", "quote"), choices=("ltp", "quote", "full"))
    parser.add_argument("--batch-size", type=int, default=int(os.environ.get("ZERODHA_BATCH_SIZE", "500") or 500))
    parser.add_argument("--flush-interval-ms", type=int, default=int(os.environ.get("ZERODHA_FLUSH_INTERVAL_MS", "100") or 100))
    parser.add_argument("--queue-maxsize", type=int, default=int(os.environ.get("ZERODHA_QUEUE_MAXSIZE", "100000") or 100000))
    parser.add_argument("--idle-restart-sec", type=int, default=int(os.environ.get("ZERODHA_IDLE_RESTART_SEC", "20") or 20))
    parser.add_argument("--metadata-refresh-sec", type=int, default=int(os.environ.get("ZERODHA_METADATA_REFRESH_SEC", "300") or 300))
    parser.add_argument("--credentials-refresh-sec", type=int, default=int(os.environ.get("ZERODHA_CREDENTIALS_REFRESH_SEC", "30") or 30))
    parser.add_argument("--connect-retry-sec", type=int, default=int(os.environ.get("ZERODHA_CONNECT_RETRY_SEC", "15") or 15))
    parser.add_argument("--state-refresh-sec", type=int, default=int(os.environ.get("ZERODHA_STATE_REFRESH_SEC", "5") or 5))
    parser.add_argument("--gapfill-refresh-sec", type=int, default=int(os.environ.get("ZERODHA_GAPFILL_REFRESH_SEC", "180") or 180))
    parser.add_argument("--gapfill-max-jobs", type=int, default=int(os.environ.get("ZERODHA_GAPFILL_MAX_JOBS", "80") or 80))
    parser.add_argument("--compat-live-ohlc-table", type=int, default=int(os.environ.get("ZERODHA_ENABLE_COMPAT_LIVE_OHLC_TABLE", "0") or 0))
    parser.add_argument("--duration-sec", type=int, default=0)
    parser.add_argument("--init-db", action="store_true")
    parser.add_argument("--validate-source", action="store_true")
    return parser.parse_args()


def main() -> None:
    configure_logging()
    _app_dsn = os.environ.get('ZERODHA_APP_PG_DSN') or os.environ.get('ZPL_PG_DSN', '')
    if _app_dsn:
        _pg_log_handler = _PGLogHandler(_app_dsn)
        logging.getLogger().addHandler(_pg_log_handler)
    args = parse_args()
    if args.validate_source:
        if not args.app_pg_dsn:
            raise SystemExit("App PostgreSQL DSN missing. Use --app-pg-dsn, ZERODHA_APP_PG_DSN, or ZPL_PG_DSN.")
        source = AppPgSource(args.app_pg_dsn)
        api_key, access_token = source.load_credentials()
        tokens = load_tokens(args)
        metadata = source.load_instrument_metadata(tokens)
        print(json.dumps({"api_key_present": bool(api_key), "access_token_present": bool(access_token), "tokens": tokens, "metadata_count": len(metadata)}, default=str))
        return
    if not args.pg_dsn:
        raise SystemExit("PostgreSQL DSN missing. Use --pg-dsn or ZERODHA_PG_DSN.")
    if not args.app_pg_dsn:
        raise SystemExit("App PostgreSQL DSN missing. Use --app-pg-dsn, ZERODHA_APP_PG_DSN, or ZPL_PG_DSN.")
    pg = PgWriter(args.pg_dsn, args.worker_name)
    pg.ensure_schema()
    pg.close()
    if args.init_db:
        print("PostgreSQL schema initialized.")
        return
    worker = StreamWorker(args)
    worker.run()


if __name__ == "__main__":
    main()
