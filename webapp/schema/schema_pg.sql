
-- ZPL App PostgreSQL Schema (TimescaleDB)
-- Created for migration from SQLite zpl_app.db

-- ─── APP TABLES (regular relational) ──────────────────────────────────────────

CREATE TABLE IF NOT EXISTS users (
    id          BIGSERIAL PRIMARY KEY,
    username    TEXT UNIQUE NOT NULL,
    password    TEXT NOT NULL,
    role        TEXT NOT NULL,
    can_auto_approve         INTEGER DEFAULT 0,
    secret_login_code        TEXT,
    auth_version             INTEGER DEFAULT 1,
    secret_login_code_hash   TEXT,
    must_change_password     INTEGER DEFAULT 0,
    email                    TEXT,
    login_nonce              TEXT,
    login_session_started_at TEXT,
    login_session_device     TEXT,
    login_session_location   TEXT,
    login_session_network    TEXT,
    login_session_ip         TEXT,
    login_session_user_agent TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS employees (
    id            BIGSERIAL PRIMARY KEY,
    name          TEXT UNIQUE NOT NULL,
    target_amount REAL DEFAULT 0.0,
    user_id       INTEGER,
    email         TEXT
);

CREATE TABLE IF NOT EXISTS pl_data (
    id          BIGSERIAL PRIMARY KEY,
    employee_id INTEGER NOT NULL,
    date        TEXT NOT NULL,
    amount      REAL NOT NULL,
    notes       TEXT,
    editor_id   INTEGER,
    status      TEXT DEFAULT 'approved',
    created_at  TIMESTAMPTZ DEFAULT NOW(),
    attachments TEXT,
    updated_at  TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(employee_id, date)
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id        BIGSERIAL PRIMARY KEY,
    record_id INTEGER,
    user_id   INTEGER,
    action    TEXT,
    old_value TEXT,
    new_value TEXT,
    timestamp TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS app_error_logs (
    id         BIGSERIAL PRIMARY KEY,
    level      TEXT NOT NULL DEFAULT 'ERROR',
    source     TEXT,
    message    TEXT NOT NULL,
    traceback  TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS backup_runs (
    id           BIGSERIAL PRIMARY KEY,
    backup_type  TEXT NOT NULL,
    status       TEXT NOT NULL,
    started_at   TEXT NOT NULL,
    ended_at     TEXT,
    message      TEXT,
    archive_path TEXT,
    archive_size BIGINT,
    checksum     TEXT,
    gdrive_path  TEXT,
    triggered_by INTEGER,
    created_at   TIMESTAMPTZ DEFAULT NOW(),
    run_log      TEXT
);

CREATE TABLE IF NOT EXISTS chat_schedule_rules (
    id              BIGSERIAL PRIMARY KEY,
    kind            TEXT NOT NULL,
    period          TEXT NOT NULL,
    send_time       TEXT NOT NULL DEFAULT '09:30',
    is_enabled      INTEGER NOT NULL DEFAULT 1,
    target_scope    TEXT NOT NULL DEFAULT 'company',
    target_group_id INTEGER,
    last_sent_on    TEXT,
    last_sent_at    TEXT,
    last_status     TEXT,
    last_error      TEXT,
    created_by      INTEGER,
    updated_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS ai_chat_messages (
    id         BIGSERIAL PRIMARY KEY,
    user_id    BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role       TEXT NOT NULL,
    model_name TEXT,
    content    TEXT NOT NULL,
    context_on INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_ai_chat_messages_user_id_id ON ai_chat_messages(user_id, id DESC);

CREATE TABLE IF NOT EXISTS cost_heads (
    id        BIGSERIAL PRIMARY KEY,
    name      TEXT UNIQUE NOT NULL,
    calc_mode TEXT NOT NULL DEFAULT 'flat_mul',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS cost_daily_allocations (
    id            BIGSERIAL PRIMARY KEY,
    employee_id   INTEGER NOT NULL,
    cost_head_id  INTEGER NOT NULL,
    date          TEXT NOT NULL,
    amount        REAL NOT NULL,
    notes         TEXT,
    updated_by    INTEGER,
    updated_at    TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(employee_id, cost_head_id, date)
);

CREATE TABLE IF NOT EXISTS employee_cost_head_settings (
    id           BIGSERIAL PRIMARY KEY,
    employee_id  INTEGER NOT NULL,
    cost_head_id INTEGER NOT NULL,
    month        TEXT NOT NULL,
    is_enabled   INTEGER NOT NULL DEFAULT 1,
    updated_by   INTEGER,
    updated_at   TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(employee_id, cost_head_id, month)
);

CREATE TABLE IF NOT EXISTS employee_monthly_costs (
    id              BIGSERIAL PRIMARY KEY,
    employee_id     INTEGER NOT NULL,
    cost_head_id    INTEGER NOT NULL,
    month           TEXT NOT NULL,
    base_amount     REAL DEFAULT 0,
    multiplier      REAL DEFAULT 1,
    capital_amount  REAL DEFAULT 0,
    capital_mode    TEXT DEFAULT 'monthly',
    interest_rate   REAL DEFAULT 0,
    total_cost      REAL,
    notes           TEXT,
    created_by      INTEGER,
    updated_at      TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(employee_id, cost_head_id, month)
);

CREATE TABLE IF NOT EXISTS google_sheet_sync_state (
    sync_key     TEXT PRIMARY KEY,
    sync_type    TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    last_sent_at TEXT,
    last_status  TEXT,
    last_message TEXT
);

CREATE TABLE IF NOT EXISTS leave_requests (
    id            BIGSERIAL PRIMARY KEY,
    user_id       INTEGER NOT NULL,
    employee_id   INTEGER,
    from_date     TEXT NOT NULL,
    to_date       TEXT NOT NULL,
    reason        TEXT,
    status        TEXT NOT NULL DEFAULT 'pending',
    decided_by    INTEGER,
    decision_note TEXT,
    decided_at    TIMESTAMPTZ,
    created_at    TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS margin_daily_values (
    id            BIGSERIAL PRIMARY KEY,
    employee_id   INTEGER NOT NULL,
    cost_head_id  INTEGER NOT NULL,
    date          TEXT NOT NULL,
    margin_amount REAL NOT NULL DEFAULT 0,
    notes         TEXT,
    updated_by    INTEGER,
    updated_at    TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(employee_id, cost_head_id, date)
);

CREATE TABLE IF NOT EXISTS margin_email_runs (
    id               BIGSERIAL PRIMARY KEY,
    email_date       TEXT NOT NULL,
    month            TEXT,
    range_start      TEXT,
    range_end        TEXT,
    view_scope       TEXT NOT NULL DEFAULT 'company',
    group_id         INTEGER,
    mode             TEXT NOT NULL DEFAULT 'manual',
    status           TEXT NOT NULL DEFAULT 'pending',
    recipient_emails TEXT,
    employee_count   INTEGER NOT NULL DEFAULT 0,
    sent_count       INTEGER NOT NULL DEFAULT 0,
    issue_count      INTEGER NOT NULL DEFAULT 0,
    message          TEXT,
    created_by       INTEGER,
    created_at       TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS margin_email_run_items (
    id              BIGSERIAL PRIMARY KEY,
    run_id          INTEGER NOT NULL,
    employee_id     INTEGER,
    employee_name   TEXT,
    employee_email  TEXT,
    margin_amount   REAL NOT NULL DEFAULT 0,
    interest_cost   REAL NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'pending',
    message         TEXT,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS master_recovery_codes (
    id         BIGSERIAL PRIMARY KEY,
    code_hash  TEXT NOT NULL,
    created_by INTEGER,
    used_by    INTEGER,
    used_at    TEXT,
    is_active  INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS password_reset_otps (
    id         BIGSERIAL PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    otp_hash   TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at    TEXT,
    attempts   INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS performance_groups (
    id         BIGSERIAL PRIMARY KEY,
    name       TEXT UNIQUE NOT NULL,
    created_by INTEGER,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS performance_group_members (
    id          BIGSERIAL PRIMARY KEY,
    group_id    INTEGER NOT NULL,
    employee_id INTEGER NOT NULL,
    UNIQUE(group_id, employee_id)
);

CREATE TABLE IF NOT EXISTS personal_notes (
    id         BIGSERIAL PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    title      TEXT,
    body       TEXT NOT NULL,
    pinned     INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tasks (
    id BIGSERIAL PRIMARY KEY,
    name TEXT
);

CREATE TABLE IF NOT EXISTS todo_items (
    id         BIGSERIAL PRIMARY KEY,
    user_id    INTEGER,
    content    TEXT,
    done       INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_notification_state (
    user_id    INTEGER NOT NULL,
    notif_key  TEXT NOT NULL,
    seen_count INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (user_id, notif_key),
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS user_scan_watchlists (
    id         BIGSERIAL PRIMARY KEY,
    user_id    INTEGER,
    name       TEXT,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_scan_watchlist_items (
    id           BIGSERIAL PRIMARY KEY,
    watchlist_id INTEGER,
    security_id  TEXT,
    created_at   TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS working_days_calendar (
    id   BIGSERIAL PRIMARY KEY,
    date TEXT UNIQUE
);

-- ─── ZERODHA / MARKET DATA TABLES ──────────────────────────────────────────────

CREATE TABLE IF NOT EXISTS zerodha_instruments (
    instrument_token BIGINT PRIMARY KEY,
    exchange_token   TEXT,
    tradingsymbol    TEXT,
    name             TEXT,
    last_price       DOUBLE PRECISION,
    expiry           TEXT,
    strike           DOUBLE PRECISION,
    tick_size        DOUBLE PRECISION,
    lot_size         INTEGER,
    instrument_type  TEXT,
    segment          TEXT,
    exchange         TEXT,
    updated_at       TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_zi_name_expiry ON zerodha_instruments(name, expiry);
CREATE INDEX IF NOT EXISTS idx_zi_segment_type ON zerodha_instruments(segment, instrument_type);
CREATE INDEX IF NOT EXISTS idx_zi_exchange_token ON zerodha_instruments(exchange_token);

-- HYPERTABLE: zerodha_ohlc partitioned by ts (7-day chunks)
CREATE TABLE IF NOT EXISTS zerodha_ohlc (
    instrument_token BIGINT NOT NULL,
    exchange_token   TEXT,
    tradingsymbol    TEXT,
    ts               TIMESTAMPTZ NOT NULL,
    open             DOUBLE PRECISION,
    high             DOUBLE PRECISION,
    low              DOUBLE PRECISION,
    close            DOUBLE PRECISION,
    volume           DOUBLE PRECISION,
    interval         TEXT NOT NULL DEFAULT 'minute',
    source           TEXT NOT NULL DEFAULT 'historical',
    updated_at       TIMESTAMPTZ DEFAULT NOW(),
    PRIMARY KEY (instrument_token, ts, interval)
);
SELECT create_hypertable('zerodha_ohlc', 'ts', chunk_time_interval => INTERVAL '7 days', if_not_exists => TRUE);
CREATE INDEX IF NOT EXISTS idx_zo_token_ts ON zerodha_ohlc(instrument_token, ts DESC);

-- HYPERTABLE: zerodha_combo_1m partitioned by ts
CREATE TABLE IF NOT EXISTS zerodha_combo_1m (
    combo_id TEXT NOT NULL,
    ts       TIMESTAMPTZ NOT NULL,
    open     DOUBLE PRECISION,
    high     DOUBLE PRECISION,
    low      DOUBLE PRECISION,
    close    DOUBLE PRECISION,
    volume   DOUBLE PRECISION,
    interval TEXT NOT NULL DEFAULT 'minute',
    PRIMARY KEY (combo_id, ts, interval)
);
SELECT create_hypertable('zerodha_combo_1m', 'ts', chunk_time_interval => INTERVAL '7 days', if_not_exists => TRUE);
CREATE INDEX IF NOT EXISTS idx_zc1m_id_ts ON zerodha_combo_1m(combo_id, ts DESC);

-- Combo groups (regular table, not time-series)
CREATE TABLE IF NOT EXISTS zerodha_combo_groups (
    combo_id          TEXT PRIMARY KEY,
    combo_type        TEXT NOT NULL,
    name              TEXT,
    strike            TEXT,
    expiry            TEXT,
    segment           TEXT,
    ce_exchange_token TEXT,
    pe_exchange_token TEXT,
    updated_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_zcg_type ON zerodha_combo_groups(combo_type);
CREATE INDEX IF NOT EXISTS idx_zcg_name_expiry ON zerodha_combo_groups(name, expiry);

-- Spread sets and legs
CREATE TABLE IF NOT EXISTS zerodha_spread_sets (
    set_id     TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    updated_by INTEGER,
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS zerodha_spread_legs (
    id              BIGSERIAL PRIMARY KEY,
    set_id          TEXT NOT NULL,
    leg_no          INTEGER NOT NULL,
    exchange_token  TEXT NOT NULL,
    instrument_type TEXT,
    strike          DOUBLE PRECISION,
    direction       TEXT NOT NULL DEFAULT 'BUY',
    qty_lots        INTEGER NOT NULL DEFAULT 1,
    UNIQUE(set_id, leg_no),
    FOREIGN KEY(set_id) REFERENCES zerodha_spread_sets(set_id) ON DELETE CASCADE
);

-- Requirements
CREATE TABLE IF NOT EXISTS zerodha_requirements_options (
    id                  BIGSERIAL PRIMARY KEY,
    exchange            TEXT NOT NULL,
    segment             TEXT NOT NULL,
    name                TEXT NOT NULL,
    expiry              TEXT NOT NULL,
    base_value          DOUBLE PRECISION NOT NULL DEFAULT 0,
    each_side           INTEGER NOT NULL DEFAULT 1,
    from_ts             TEXT NOT NULL,
    to_ts               TEXT NOT NULL,
    interval            TEXT NOT NULL DEFAULT 'minute',
    updated_at          TIMESTAMPTZ DEFAULT NOW(),
    stream_enabled      INTEGER NOT NULL DEFAULT 0,
    ws_schedule_enabled INTEGER NOT NULL DEFAULT 0,
    ws_start_time       TEXT NOT NULL DEFAULT '',
    ws_stop_time        TEXT NOT NULL DEFAULT '',
    UNIQUE(exchange, segment, name, expiry)
);

CREATE TABLE IF NOT EXISTS zerodha_requirements_individual (
    id               BIGSERIAL PRIMARY KEY,
    instrument_token BIGINT NOT NULL,
    exchange         TEXT,
    segment          TEXT,
    tradingsymbol    TEXT,
    from_ts          TEXT NOT NULL,
    to_ts            TEXT NOT NULL,
    interval         TEXT NOT NULL DEFAULT 'minute',
    fetch_status     TEXT NOT NULL DEFAULT '',
    fetch_message    TEXT NOT NULL DEFAULT '',
    fetch_requested_at TEXT NOT NULL DEFAULT '',
    fetch_completed_at TEXT NOT NULL DEFAULT '',
    request_source   TEXT NOT NULL DEFAULT 'manual',
    updated_at       TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(instrument_token, from_ts, to_ts, interval)
);

-- HYPERTABLE: zerodha_scan_runs
CREATE TABLE IF NOT EXISTS zerodha_scan_runs (
    id           BIGSERIAL NOT NULL,
    run_id       TEXT UNIQUE NOT NULL,
    requested_by INTEGER NOT NULL,
    source       TEXT NOT NULL,
    entity_mode  TEXT NOT NULL,
    combo_type   TEXT,
    security_id  TEXT,
    timeframe    TEXT NOT NULL,
    scan_type    TEXT NOT NULL,
    view_mode    TEXT NOT NULL,
    row_limit    INTEGER NOT NULL,
    page_no      INTEGER NOT NULL,
    status       TEXT NOT NULL DEFAULT 'running',
    message      TEXT,
    rows_count   INTEGER NOT NULL DEFAULT 0,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at  TEXT,
    job_id       TEXT,
    PRIMARY KEY (id, created_at)
);
SELECT create_hypertable('zerodha_scan_runs', 'created_at', chunk_time_interval => INTERVAL '30 days', if_not_exists => TRUE);

-- HYPERTABLE: zerodha_scan_rows (largest table - 1.14M rows, grows fast)
CREATE TABLE IF NOT EXISTS zerodha_scan_rows (
    id          BIGSERIAL NOT NULL,
    run_id      TEXT NOT NULL,
    security_id TEXT NOT NULL,
    timeframe   TEXT NOT NULL,
    ts          TIMESTAMPTZ NOT NULL,
    open        DOUBLE PRECISION,
    high        DOUBLE PRECISION,
    low         DOUBLE PRECISION,
    close       DOUBLE PRECISION,
    volume      DOUBLE PRECISION,
    signal      TEXT,
    PRIMARY KEY (id, ts)
);
SELECT create_hypertable('zerodha_scan_rows', 'ts', chunk_time_interval => INTERVAL '7 days', if_not_exists => TRUE);
CREATE INDEX IF NOT EXISTS idx_zsr_run_id ON zerodha_scan_rows(run_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_zsr_security ON zerodha_scan_rows(security_id, ts DESC);

-- Scan config tables
CREATE TABLE IF NOT EXISTS zerodha_scan_presets (
    id              BIGSERIAL PRIMARY KEY,
    name            TEXT UNIQUE NOT NULL,
    rule_expression TEXT NOT NULL,
    is_enabled      INTEGER NOT NULL DEFAULT 1,
    created_by      INTEGER,
    created_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS zerodha_scan_autoscan (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    enabled       INTEGER NOT NULL DEFAULT 0,
    source        TEXT NOT NULL DEFAULT 'ohlc',
    entity_mode   TEXT NOT NULL DEFAULT 'individual',
    combo_type    TEXT NOT NULL DEFAULT 'straddle',
    security_id   TEXT NOT NULL DEFAULT 'All',
    timeframe     TEXT NOT NULL DEFAULT '1m',
    preset_id     INTEGER NOT NULL DEFAULT 0,
    view_mode     TEXT NOT NULL DEFAULT 'show_scan_only',
    row_limit     INTEGER NOT NULL DEFAULT 5000,
    page_no       INTEGER NOT NULL DEFAULT 1,
    start_ts      TEXT,
    poll_seconds  INTEGER NOT NULL DEFAULT 30,
    last_seen_ts  TEXT,
    last_run_id   TEXT,
    last_job_id   TEXT,
    requested_by  INTEGER,
    updated_at    TIMESTAMPTZ DEFAULT NOW(),
    last_cycle_at TEXT,
    last_message  TEXT,
    start_time    TEXT DEFAULT '09:15',
    stop_time     TEXT DEFAULT '15:30'
);

CREATE TABLE IF NOT EXISTS zerodha_scan_autoscan_jobs (
    id            BIGSERIAL PRIMARY KEY,
    job_name      TEXT NOT NULL,
    enabled       INTEGER NOT NULL DEFAULT 0,
    source        TEXT NOT NULL DEFAULT 'ohlc',
    entity_mode   TEXT NOT NULL DEFAULT 'individual',
    combo_type    TEXT NOT NULL DEFAULT 'straddle',
    security_id   TEXT NOT NULL DEFAULT 'All',
    timeframe     TEXT NOT NULL DEFAULT '1m',
    preset_id     INTEGER NOT NULL DEFAULT 0,
    view_mode     TEXT NOT NULL DEFAULT 'show_scan_only',
    row_limit     INTEGER NOT NULL DEFAULT 5000,
    page_no       INTEGER NOT NULL DEFAULT 1,
    start_ts      TEXT,
    poll_seconds  INTEGER NOT NULL DEFAULT 30,
    last_seen_ts  TEXT,
    last_run_id   TEXT,
    last_job_id   TEXT,
    requested_by  INTEGER,
    created_at    TIMESTAMPTZ DEFAULT NOW(),
    updated_at    TIMESTAMPTZ DEFAULT NOW(),
    last_cycle_at TEXT,
    last_message  TEXT,
    start_time    TEXT DEFAULT '09:15',
    stop_time     TEXT DEFAULT '15:30'
);

-- Custom combos (multi-leg user-defined)
CREATE TABLE IF NOT EXISTS zerodha_custom_combo_defs (
    combo_id   TEXT PRIMARY KEY,
    combo_name TEXT NOT NULL,
    source     TEXT NOT NULL DEFAULT 'ohlc',
    notes      TEXT NOT NULL DEFAULT '',
    created_by INTEGER,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS zerodha_custom_combo_legs (
    id               BIGSERIAL PRIMARY KEY,
    combo_id         TEXT NOT NULL,
    leg_no           INTEGER NOT NULL,
    instrument_token BIGINT,
    exchange_token   TEXT,
    tradingsymbol    TEXT NOT NULL,
    name             TEXT,
    expiry           TEXT,
    strike           DOUBLE PRECISION,
    option_type      TEXT,
    exchange         TEXT,
    segment          TEXT,
    operator         TEXT NOT NULL DEFAULT '+',
    multiplier       DOUBLE PRECISION NOT NULL DEFAULT 1,
    UNIQUE(combo_id, leg_no),
    FOREIGN KEY(combo_id) REFERENCES zerodha_custom_combo_defs(combo_id) ON DELETE CASCADE
);

-- Strategy builder
CREATE TABLE IF NOT EXISTS strategy_saved (
    id          BIGSERIAL PRIMARY KEY,
    name        TEXT NOT NULL,
    underlying  TEXT NOT NULL,
    expiry      TEXT NOT NULL,
    lot_size    INTEGER NOT NULL DEFAULT 1,
    spot_price  DOUBLE PRECISION NOT NULL DEFAULT 0,
    notes       TEXT,
    created_by  INTEGER,
    created_at  TIMESTAMPTZ DEFAULT NOW(),
    updated_at  TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS strategy_saved_legs (
    id          BIGSERIAL PRIMARY KEY,
    strategy_id INTEGER NOT NULL,
    leg_no      INTEGER NOT NULL,
    side        TEXT NOT NULL,
    opt_type    TEXT NOT NULL,
    strike      DOUBLE PRECISION NOT NULL,
    entry_premium DOUBLE PRECISION NOT NULL DEFAULT 0,
    lots        INTEGER NOT NULL DEFAULT 1,
    iv          DOUBLE PRECISION NOT NULL DEFAULT 0,
    delta       DOUBLE PRECISION NOT NULL DEFAULT 0,
    gamma       DOUBLE PRECISION NOT NULL DEFAULT 0,
    theta       DOUBLE PRECISION NOT NULL DEFAULT 0,
    vega        DOUBLE PRECISION NOT NULL DEFAULT 0,
    FOREIGN KEY(strategy_id) REFERENCES strategy_saved(id) ON DELETE CASCADE
);

-- ─── CONTINUOUS AGGREGATES (auto-maintained from 1m data) ─────────────────────

-- 5-minute OHLC from zerodha_ohlc
CREATE MATERIALIZED VIEW IF NOT EXISTS ohlc_5m
WITH (timescaledb.continuous) AS
SELECT
    instrument_token,
    time_bucket('5 minutes', ts) AS ts,
    FIRST(open,  ts) AS open,
    MAX(high)        AS high,
    MIN(low)         AS low,
    LAST(close, ts)  AS close,
    SUM(volume)      AS volume,
    '5minute'        AS interval
FROM zerodha_ohlc
WHERE interval = 'minute'
GROUP BY instrument_token, time_bucket('5 minutes', ts);

-- 15-minute OHLC
CREATE MATERIALIZED VIEW IF NOT EXISTS ohlc_15m
WITH (timescaledb.continuous) AS
SELECT
    instrument_token,
    time_bucket('15 minutes', ts) AS ts,
    FIRST(open,  ts) AS open,
    MAX(high)        AS high,
    MIN(low)         AS low,
    LAST(close, ts)  AS close,
    SUM(volume)      AS volume,
    '15minute'       AS interval
FROM zerodha_ohlc
WHERE interval = 'minute'
GROUP BY instrument_token, time_bucket('15 minutes', ts);

-- 30-minute OHLC
CREATE MATERIALIZED VIEW IF NOT EXISTS ohlc_30m
WITH (timescaledb.continuous) AS
SELECT
    instrument_token,
    time_bucket('30 minutes', ts) AS ts,
    FIRST(open,  ts) AS open,
    MAX(high)        AS high,
    MIN(low)         AS low,
    LAST(close, ts)  AS close,
    SUM(volume)      AS volume,
    '30minute'       AS interval
FROM zerodha_ohlc
WHERE interval = 'minute'
GROUP BY instrument_token, time_bucket('30 minutes', ts);

-- 1-hour OHLC
CREATE MATERIALIZED VIEW IF NOT EXISTS ohlc_1h
WITH (timescaledb.continuous) AS
SELECT
    instrument_token,
    time_bucket('1 hour', ts) AS ts,
    FIRST(open,  ts) AS open,
    MAX(high)        AS high,
    MIN(low)         AS low,
    LAST(close, ts)  AS close,
    SUM(volume)      AS volume,
    '60minute'       AS interval
FROM zerodha_ohlc
WHERE interval = 'minute'
GROUP BY instrument_token, time_bucket('1 hour', ts);

-- Daily OHLC
CREATE MATERIALIZED VIEW IF NOT EXISTS ohlc_1d
WITH (timescaledb.continuous) AS
SELECT
    instrument_token,
    time_bucket('1 day', ts) AS ts,
    FIRST(open,  ts) AS open,
    MAX(high)        AS high,
    MIN(low)         AS low,
    LAST(close, ts)  AS close,
    SUM(volume)      AS volume,
    'day'            AS interval
FROM zerodha_ohlc
WHERE interval = 'minute'
GROUP BY instrument_token, time_bucket('1 day', ts);

-- Combo 5m
CREATE MATERIALIZED VIEW IF NOT EXISTS combo_5m
WITH (timescaledb.continuous) AS
SELECT
    combo_id,
    time_bucket('5 minutes', ts) AS ts,
    FIRST(open,  ts) AS open,
    MAX(high)        AS high,
    MIN(low)         AS low,
    LAST(close, ts)  AS close,
    SUM(volume)      AS volume
FROM zerodha_combo_1m
WHERE interval = 'minute'
GROUP BY combo_id, time_bucket('5 minutes', ts);

-- Combo 15m
CREATE MATERIALIZED VIEW IF NOT EXISTS combo_15m
WITH (timescaledb.continuous) AS
SELECT
    combo_id,
    time_bucket('15 minutes', ts) AS ts,
    FIRST(open,  ts) AS open,
    MAX(high)        AS high,
    MIN(low)         AS low,
    LAST(close, ts)  AS close,
    SUM(volume)      AS volume
FROM zerodha_combo_1m
WHERE interval = 'minute'
GROUP BY combo_id, time_bucket('15 minutes', ts);

-- Enable refresh policies for continuous aggregates
SELECT add_continuous_aggregate_policy('ohlc_5m',  start_offset => INTERVAL '3 days', end_offset => INTERVAL '1 minute', schedule_interval => INTERVAL '5 minutes', if_not_exists => TRUE);
SELECT add_continuous_aggregate_policy('ohlc_15m', start_offset => INTERVAL '3 days', end_offset => INTERVAL '1 minute', schedule_interval => INTERVAL '15 minutes', if_not_exists => TRUE);
SELECT add_continuous_aggregate_policy('ohlc_30m', start_offset => INTERVAL '3 days', end_offset => INTERVAL '1 minute', schedule_interval => INTERVAL '30 minutes', if_not_exists => TRUE);
SELECT add_continuous_aggregate_policy('ohlc_1h',  start_offset => INTERVAL '7 days', end_offset => INTERVAL '1 minute', schedule_interval => INTERVAL '1 hour',    if_not_exists => TRUE);
SELECT add_continuous_aggregate_policy('ohlc_1d',  start_offset => INTERVAL '30 days', end_offset => INTERVAL '1 day',    schedule_interval => INTERVAL '1 day',     if_not_exists => TRUE);
SELECT add_continuous_aggregate_policy('combo_5m', start_offset => INTERVAL '3 days', end_offset => INTERVAL '1 minute', schedule_interval => INTERVAL '5 minutes', if_not_exists => TRUE);
SELECT add_continuous_aggregate_policy('combo_15m',start_offset => INTERVAL '3 days', end_offset => INTERVAL '1 minute', schedule_interval => INTERVAL '15 minutes',if_not_exists => TRUE);

-- ─── COMPRESSION (for old data) ───────────────────────────────────────────────
ALTER TABLE zerodha_ohlc     SET (timescaledb.compress, timescaledb.compress_orderby = 'ts DESC', timescaledb.compress_segmentby = 'instrument_token');
ALTER TABLE zerodha_combo_1m SET (timescaledb.compress, timescaledb.compress_orderby = 'ts DESC', timescaledb.compress_segmentby = 'combo_id');
ALTER TABLE zerodha_scan_rows SET (timescaledb.compress, timescaledb.compress_orderby = 'ts DESC', timescaledb.compress_segmentby = 'run_id');

SELECT add_compression_policy('zerodha_ohlc',      INTERVAL '30 days', if_not_exists => TRUE);
SELECT add_compression_policy('zerodha_combo_1m',  INTERVAL '30 days', if_not_exists => TRUE);
SELECT add_compression_policy('zerodha_scan_rows', INTERVAL '30 days', if_not_exists => TRUE);
