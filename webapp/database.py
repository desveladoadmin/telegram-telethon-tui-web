"""
database.py — PostgreSQL/TimescaleDB connection with SQLite-compatible API

Drop-in replacement for sqlite3-based database.py.
Converts: ? placeholders, INSERT OR REPLACE/IGNORE, PRAGMA, AUTOINCREMENT → PG equivalents.
Silently skips DDL errors (schema managed by schema_pg.sql).
"""
import os
import re
import psycopg
from psycopg.rows import dict_row

_PG_DSN = os.environ.get('ZPL_PG_DSN') or os.environ.get('ZERODHA_APP_PG_DSN') or ''
if not _PG_DSN:
    raise RuntimeError("ZPL_PG_DSN is not configured.")

# ─── Conflict clauses for INSERT OR REPLACE ───────────────────────────────────
_CONFLICT_MAP = {
    'settings':                        'ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value',
    'zerodha_instruments':             'ON CONFLICT (instrument_token) DO UPDATE SET exchange_token=EXCLUDED.exchange_token, tradingsymbol=EXCLUDED.tradingsymbol, name=EXCLUDED.name, last_price=EXCLUDED.last_price, expiry=EXCLUDED.expiry, strike=EXCLUDED.strike, tick_size=EXCLUDED.tick_size, lot_size=EXCLUDED.lot_size, instrument_type=EXCLUDED.instrument_type, segment=EXCLUDED.segment, exchange=EXCLUDED.exchange, updated_at=EXCLUDED.updated_at',
    'zerodha_ohlc':                    'ON CONFLICT (instrument_token, ts, interval) DO UPDATE SET open=EXCLUDED.open, high=EXCLUDED.high, low=EXCLUDED.low, close=EXCLUDED.close, volume=EXCLUDED.volume, updated_at=EXCLUDED.updated_at',
    'zerodha_combo_groups':            'ON CONFLICT (combo_id) DO UPDATE SET combo_type=EXCLUDED.combo_type, name=EXCLUDED.name, strike=EXCLUDED.strike, expiry=EXCLUDED.expiry, segment=EXCLUDED.segment, ce_exchange_token=EXCLUDED.ce_exchange_token, pe_exchange_token=EXCLUDED.pe_exchange_token, updated_at=EXCLUDED.updated_at',
    'zerodha_combo_1m':                'ON CONFLICT (combo_id, ts, interval) DO UPDATE SET open=EXCLUDED.open, high=EXCLUDED.high, low=EXCLUDED.low, close=EXCLUDED.close, volume=EXCLUDED.volume',
    'zerodha_requirements_individual': 'ON CONFLICT (instrument_token, from_ts, to_ts, "interval") DO UPDATE SET exchange=EXCLUDED.exchange, segment=EXCLUDED.segment, tradingsymbol=EXCLUDED.tradingsymbol, updated_at=EXCLUDED.updated_at',
    'zerodha_requirements_options':    'ON CONFLICT (exchange, segment, name, expiry) DO UPDATE SET base_value=EXCLUDED.base_value, each_side=EXCLUDED.each_side, from_ts=EXCLUDED.from_ts, to_ts=EXCLUDED.to_ts, interval=EXCLUDED.interval, updated_at=EXCLUDED.updated_at, stream_enabled=EXCLUDED.stream_enabled, ws_schedule_enabled=EXCLUDED.ws_schedule_enabled, ws_start_time=EXCLUDED.ws_start_time, ws_stop_time=EXCLUDED.ws_stop_time',
    'data_master_ohlc':                'ON CONFLICT (instrument_token, ts, interval) DO UPDATE SET exchange_token=EXCLUDED.exchange_token, tradingsymbol=EXCLUDED.tradingsymbol, open=EXCLUDED.open, high=EXCLUDED.high, low=EXCLUDED.low, close=EXCLUDED.close, volume=EXCLUDED.volume, source=EXCLUDED.source, source_priority=EXCLUDED.source_priority, updated_at=EXCLUDED.updated_at',
    'combo_definitions':               'ON CONFLICT (combo_uid) DO UPDATE SET combo_name=EXCLUDED.combo_name, combo_kind=EXCLUDED.combo_kind, combo_type=EXCLUDED.combo_type, visibility=EXCLUDED.visibility, owner_user_id=EXCLUDED.owner_user_id, source_table=EXCLUDED.source_table, legacy_combo_id=EXCLUDED.legacy_combo_id, root_name=EXCLUDED.root_name, expiry=EXCLUDED.expiry, strike=EXCLUDED.strike, segment=EXCLUDED.segment, notes=EXCLUDED.notes, updated_at=EXCLUDED.updated_at',
    'combo_ohlc_1m':                   'ON CONFLICT (combo_uid, ts, interval) DO UPDATE SET open=EXCLUDED.open, high=EXCLUDED.high, low=EXCLUDED.low, close=EXCLUDED.close, volume=EXCLUDED.volume, updated_at=EXCLUDED.updated_at',
    'user_watchlists':                 'ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name, watchlist_type=EXCLUDED.watchlist_type, updated_at=EXCLUDED.updated_at',
    'zerodha_scan_presets':            'ON CONFLICT (name) DO UPDATE SET rule_expression=EXCLUDED.rule_expression, is_enabled=EXCLUDED.is_enabled',
    'zerodha_scan_autoscan':           'ON CONFLICT (id) DO UPDATE SET enabled=EXCLUDED.enabled, source=EXCLUDED.source, entity_mode=EXCLUDED.entity_mode, combo_type=EXCLUDED.combo_type, security_id=EXCLUDED.security_id, timeframe=EXCLUDED.timeframe, preset_id=EXCLUDED.preset_id, view_mode=EXCLUDED.view_mode, row_limit=EXCLUDED.row_limit, page_no=EXCLUDED.page_no, start_ts=EXCLUDED.start_ts, poll_seconds=EXCLUDED.poll_seconds, last_seen_ts=EXCLUDED.last_seen_ts, last_run_id=EXCLUDED.last_run_id, last_job_id=EXCLUDED.last_job_id, requested_by=EXCLUDED.requested_by, updated_at=EXCLUDED.updated_at, last_cycle_at=EXCLUDED.last_cycle_at, last_message=EXCLUDED.last_message, start_time=EXCLUDED.start_time, stop_time=EXCLUDED.stop_time',
    'cost_heads':                      'ON CONFLICT (name) DO UPDATE SET calc_mode=EXCLUDED.calc_mode, is_active=EXCLUDED.is_active',
    'google_sheet_sync_state':         'ON CONFLICT (sync_key) DO UPDATE SET sync_type=EXCLUDED.sync_type, payload_hash=EXCLUDED.payload_hash, last_sent_at=EXCLUDED.last_sent_at, last_status=EXCLUDED.last_status, last_message=EXCLUDED.last_message',
    'pl_data':                         'ON CONFLICT (id) DO UPDATE SET amount=EXCLUDED.amount, notes=EXCLUDED.notes, status=EXCLUDED.status, updated_at=EXCLUDED.updated_at',
    'zerodha_spread_sets':             'ON CONFLICT (set_id) DO UPDATE SET name=EXCLUDED.name, updated_at=EXCLUDED.updated_at',
    'zerodha_custom_combo_defs':       'ON CONFLICT (combo_id) DO UPDATE SET combo_name=EXCLUDED.combo_name, source=EXCLUDED.source, notes=EXCLUDED.notes, updated_at=EXCLUDED.updated_at',
}

_IOR_RE = re.compile(r'\bINSERT\s+OR\s+REPLACE\s+INTO\s+(\w+)', re.IGNORECASE)
_IOI_RE = re.compile(r'\bINSERT\s+OR\s+IGNORE\s+INTO\s+(\w+)', re.IGNORECASE)
_PRAGMA_RE = re.compile(r'^\s*PRAGMA\s+table_info\((\w+)\)\s*$', re.IGNORECASE)
_DDL_RE = re.compile(r'^\s*(CREATE|DROP|ALTER|COMMENT)\b', re.IGNORECASE)

def _pg_sql(sql: str) -> str:
    # PRAGMA table_info → information_schema
    m = _PRAGMA_RE.match(sql)
    if m:
        tbl = m.group(1)
        return (
            f"SELECT column_name AS name, data_type AS type, is_nullable, column_default "
            f"FROM information_schema.columns WHERE table_schema='public' AND table_name='{tbl}' "
            f"ORDER BY ordinal_position"
        )
    # Any other PRAGMA → no-op
    if re.match(r'^\s*PRAGMA\b', sql, re.IGNORECASE):
        return 'SELECT 1 AS pragma_ignored WHERE FALSE'

    # ? → %s
    sql = sql.replace('?', '%s')

    # AUTOINCREMENT → removed (handled by BIGSERIAL in schema)
    sql = re.sub(r'(?i)\s+AUTOINCREMENT\b', '', sql)

    # INSERT OR REPLACE
    m2 = _IOR_RE.search(sql)
    if m2:
        tbl = m2.group(1)
        sql = _IOR_RE.sub(f'INSERT INTO {tbl}', sql, count=1)
        if 'ON CONFLICT' not in sql.upper():
            conflict = _CONFLICT_MAP.get(tbl, f'ON CONFLICT DO NOTHING')
            sql = sql.rstrip().rstrip(';') + ' ' + conflict

    # INSERT OR IGNORE
    m3 = _IOI_RE.search(sql)
    if m3:
        tbl = m3.group(1)
        sql = _IOI_RE.sub(f'INSERT INTO {tbl}', sql, count=1)
        if 'ON CONFLICT' not in sql.upper():
            sql = sql.rstrip().rstrip(';') + ' ON CONFLICT DO NOTHING'

    return sql


class _Row(dict):
    """Dict that also supports integer positional indexing, like sqlite3.Row."""
    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


class _Cursor:
    def __init__(self, pg_cur):
        self._c = pg_cur
        self.lastrowid = None

    def __iter__(self):
        for row in self._c:
            yield _Row(row) if isinstance(row, dict) else row

    def fetchone(self):
        row = self._c.fetchone()
        if isinstance(row, dict):
            return _Row(row)
        return row

    def fetchall(self):
        rows = self._c.fetchall()
        return [_Row(r) if isinstance(r, dict) else r for r in rows]

    @property
    def rowcount(self):
        return self._c.rowcount

    @property
    def description(self):
        return self._c.description


class _Conn:
    def __init__(self, pg_conn):
        self._conn = pg_conn
        self._conn.autocommit = True  # Each statement auto-commits; explicit txn via begin/commit
        self._in_txn = False

    def _begin_if_needed(self):
        if not self._in_txn and not self._conn.autocommit:
            return
        # In autocommit mode, start explicit transaction when needed
        pass

    def execute(self, sql: str, params=None):
        sql = _pg_sql(sql)
        is_ddl = bool(_DDL_RE.match(sql))
        cur = self._conn.cursor()
        try:
            cur.execute(sql, params)
        except Exception:
            if is_ddl:
                # DDL errors ignored — schema managed externally
                return _Cursor(self._conn.cursor())
            raise
        wrapper = _Cursor(cur)
        if sql.strip().upper().startswith('INSERT'):
            try:
                with self._conn.cursor() as lc:
                    lc.execute('SELECT lastval()')
                    row = lc.fetchone()
                    if row:
                        wrapper.lastrowid = row[0] if not isinstance(row, dict) else list(row.values())[0]
            except Exception:
                pass
        return wrapper

    def executemany(self, sql: str, params_seq):
        sql = _pg_sql(sql)
        cur = self._conn.cursor()
        cur.executemany(sql, list(params_seq))
        return _Cursor(cur)

    def commit(self):
        # In autocommit mode, nothing to commit explicitly
        # But if we're in an explicit transaction, commit it
        try:
            if not self._conn.autocommit:
                self._conn.commit()
        except Exception:
            pass

    def rollback(self):
        try:
            if not self._conn.autocommit:
                self._conn.rollback()
        except Exception:
            pass

    def close(self):
        self._conn.close()

    def cursor(self):
        return _Cursor(self._conn.cursor())

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type:
            self.rollback()
        self.close()


# ── Simple Connection Pool (thread-safe, gevent-compatible) ──
import threading as _threading

class _SimplePool:
    def __init__(self, dsn, max_size=6):
        self._dsn = dsn
        self._max = max_size
        self._pool = []
        self._lock = _threading.Lock()

    def getconn(self):
        with self._lock:
            if self._pool:
                conn = self._pool.pop()
                try:
                    conn.execute("SELECT 1")
                    return conn
                except Exception:
                    try: conn.close()
                    except: pass
        conn = psycopg.connect(self._dsn, row_factory=dict_row, connect_timeout=5)
        conn.autocommit = True
        return conn

    def putconn(self, conn):
        with self._lock:
            if len(self._pool) < self._max:
                try:
                    conn.autocommit = True
                    self._pool.append(conn)
                    return
                except Exception:
                    pass
        try: conn.close()
        except: pass

_pool = _SimplePool(_PG_DSN, max_size=6)


class _PooledConn(_Conn):
    """Connection wrapper that returns to pool on close."""
    def close(self):
        _pool.putconn(self._conn)


def get_db() -> _Conn:
    """Return a pooled PostgreSQL connection with SQLite-compatible API."""
    conn = _pool.getconn()
    return _PooledConn(conn)

def init_db():
    """No-op: schema managed via schema_pg.sql + TimescaleDB."""
    pass

# Backward compatibility
DB_NAME = "zpl_app (PostgreSQL/TimescaleDB)"
