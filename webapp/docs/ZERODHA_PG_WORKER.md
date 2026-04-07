PostgreSQL stream worker files:

- `zerodha_pg_stream_worker.py`: background websocket worker
- `zerodha_pg_schema.sql`: PostgreSQL tables
- `zerodha_pg_worker.env.example`: env template
- `zerodha_pg_worker.service`: systemd unit

Design:

- separate worker process from Flask
- non-blocking websocket callback
- queue between websocket intake and PostgreSQL writer
- batch writes to PostgreSQL
- raw ticks kept only for the current minute in `zerodha_live_ticks_current`
- 1-minute candles stored permanently in `zerodha_live_ohlc_1m`
- metadata copied from the app PostgreSQL tables into both ticks and candles
- worker heartbeat/state in `zerodha_stream_workers`

Token management:

- set `ZERODHA_TOKENS_FILE` to a newline or comma separated token list
- for 500 instruments, prefer the token file over a long env var

Server paths used:

- worker env: `/var/www/zplapp/zerodha_pg_worker.env`
- token file: `/var/www/zplapp/zerodha_tokens.txt`
- service: `/etc/systemd/system/zerodha_pg_worker.service`

Useful commands:

```bash
systemctl status zerodha_pg_worker.service
systemctl restart zerodha_pg_worker.service
tail -f /var/log/zerodha_pg_worker.log
```

Quick PostgreSQL checks:

```bash
su - postgres -c "psql -d zpl_stream -c 'SELECT COUNT(*) FROM zerodha_live_ticks_current;'"
su - postgres -c "psql -d zpl_stream -c 'SELECT COUNT(*) FROM zerodha_live_ohlc_1m;'"
```
