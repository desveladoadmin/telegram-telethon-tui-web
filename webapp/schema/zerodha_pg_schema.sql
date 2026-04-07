CREATE TABLE IF NOT EXISTS zerodha_stream_workers (
    worker_name TEXT PRIMARY KEY,
    host_name TEXT NOT NULL,
    pid INTEGER NOT NULL,
    status TEXT NOT NULL,
    subscribed_count INTEGER NOT NULL DEFAULT 0,
    queue_depth INTEGER NOT NULL DEFAULT 0,
    last_tick_at_ist TIMESTAMP,
    last_flush_at_ist TIMESTAMP,
    last_error TEXT,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS zerodha_live_ticks_current (
    id BIGSERIAL PRIMARY KEY,
    instrument_token BIGINT NOT NULL,
    exchange TEXT,
    exchange_token TEXT,
    tradingsymbol TEXT,
    name TEXT,
    segment TEXT,
    expiry DATE,
    strike DOUBLE PRECISION,
    option_type TEXT,
    instrument_kind TEXT,
    tick_ts_ist TIMESTAMP NOT NULL,
    received_at_ist TIMESTAMP NOT NULL,
    last_price DOUBLE PRECISION NOT NULL,
    last_traded_quantity DOUBLE PRECISION,
    average_traded_price DOUBLE PRECISION,
    volume_traded DOUBLE PRECISION,
    total_buy_quantity DOUBLE PRECISION,
    total_sell_quantity DOUBLE PRECISION,
    ohlc_open DOUBLE PRECISION,
    ohlc_high DOUBLE PRECISION,
    ohlc_low DOUBLE PRECISION,
    ohlc_close DOUBLE PRECISION,
    change_percent DOUBLE PRECISION,
    raw_json JSONB NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_zerodha_live_ticks_current_token_ts
    ON zerodha_live_ticks_current(instrument_token, tick_ts_ist);

CREATE INDEX IF NOT EXISTS idx_zerodha_live_ticks_current_ts
    ON zerodha_live_ticks_current(tick_ts_ist);

CREATE TABLE IF NOT EXISTS zerodha_live_ohlc_1m (
    instrument_token BIGINT NOT NULL,
    candle_ts_ist TIMESTAMP NOT NULL,
    exchange TEXT,
    exchange_token TEXT,
    tradingsymbol TEXT,
    name TEXT,
    segment TEXT,
    expiry DATE,
    strike DOUBLE PRECISION,
    option_type TEXT,
    instrument_kind TEXT,
    open DOUBLE PRECISION NOT NULL,
    high DOUBLE PRECISION NOT NULL,
    low DOUBLE PRECISION NOT NULL,
    close DOUBLE PRECISION NOT NULL,
    volume DOUBLE PRECISION NOT NULL DEFAULT 0,
    tick_count INTEGER NOT NULL DEFAULT 0,
    first_tick_ts_ist TIMESTAMP,
    last_tick_ts_ist TIMESTAMP,
    source TEXT NOT NULL DEFAULT 'websocket',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (instrument_token, candle_ts_ist)
);

CREATE INDEX IF NOT EXISTS idx_zerodha_live_ohlc_1m_ts
    ON zerodha_live_ohlc_1m(candle_ts_ist);
