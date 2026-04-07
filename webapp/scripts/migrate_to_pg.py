#!/usr/bin/env python3
"""
Smart SQLite -> PostgreSQL migration - reads actual SQLite schema dynamically
"""
import sqlite3, psycopg, sys, re
from psycopg.rows import dict_row
from datetime import datetime, timezone

SQLITE_PATH = '/var/www/zplapp/zpl_app.db'
PG_DSN = 'postgresql://postgres@/zpl_app'

TS_COLUMNS = {
    'created_at','updated_at','timestamp','decided_at','last_sent_at',
    'updated_at','finished_at'
}

def normalize_ts(v):
    if not v or str(v).strip() in ('', 'None', 'null'):
        return None
    s = str(v).strip()
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M:%S.%f', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d'):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc).isoformat()
        except ValueError:
            continue
    return None

def get_pg_cols(pg_conn, table):
    with pg_conn.cursor() as cur:
        cur.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_schema='public' AND table_name=%s
            ORDER BY ordinal_position
        """, (table,))
        return [r[0] for r in cur.fetchall()]

def migrate(src, dst, table, pk_cols=None, ts_cols=None, batch=8000, skip_pk_conflict=False):
    count = src.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
    if count == 0:
        print(f'  {table}: 0 rows')
        return

    # Get columns that exist in BOTH sqlite and postgres
    sqlite_cols = [r[1] for r in src.execute(f'PRAGMA table_info("{table}")').fetchall()]
    pg_cols = get_pg_cols(dst, table)
    common_cols = [c for c in sqlite_cols if c in pg_cols]

    col_list = ', '.join(f'"{c}"' for c in common_cols)
    placeholders = ', '.join(['%s'] * len(common_cols))

    if skip_pk_conflict or not pk_cols:
        conflict = ''
    elif pk_cols:
        pk_str = ', '.join(f'"{c}"' for c in pk_cols)
        non_pk = [c for c in common_cols if c not in pk_cols]
        if non_pk:
            upd = ', '.join(f'"{c}"=EXCLUDED."{c}"' for c in non_pk)
            conflict = f'ON CONFLICT ({pk_str}) DO UPDATE SET {upd}'
        else:
            conflict = f'ON CONFLICT ({pk_str}) DO NOTHING'

    sql = f'INSERT INTO "{table}" ({col_list}) VALUES ({placeholders}) {conflict}'

    ts_detect = ts_cols or {c for c in common_cols if c in TS_COLUMNS}

    migrated = 0
    offset = 0
    while True:
        rows = src.execute(f'SELECT {col_list} FROM "{table}" LIMIT {batch} OFFSET {offset}').fetchall()
        if not rows:
            break
        batch_data = []
        for row in rows:
            vals = list(row)
            for i, col in enumerate(common_cols):
                if col in ts_detect and vals[i]:
                    vals[i] = normalize_ts(vals[i])
            batch_data.append(tuple(vals))
        with dst.cursor() as cur:
            cur.executemany(sql, batch_data)
        dst.commit()
        migrated += len(rows)
        offset += batch
        if count > batch:
            pct = int(migrated*100/count)
            print(f'  {table}: {migrated:,}/{count:,} ({pct}%)  ', end='\r', flush=True)
    print(f'  {table}: {migrated:,} rows ✓     ')

def main():
    print(f'SQLite: {SQLITE_PATH}')
    src = sqlite3.connect(SQLITE_PATH)
    src.row_factory = None  # return tuples

    print(f'PostgreSQL: {PG_DSN}')
    dst = psycopg.connect(PG_DSN, autocommit=False)

    # Simple tables with upsert on PK
    simple = [
        ('settings',                    ['key'],                          None),
        ('users',                       ['id'],                           None),
        ('employees',                   ['id'],                           None),
        ('performance_groups',          ['id'],                           None),
        ('performance_group_members',   ['id'],                           None),
        ('pl_data',                     ['id'],                           {'created_at'}),
        ('cost_heads',                  ['id'],                           None),
        ('cost_daily_allocations',      ['id'],                           None),
        ('employee_cost_head_settings', ['id'],                           None),
        ('employee_monthly_costs',      ['id'],                           None),
        ('margin_daily_values',         ['id'],                           None),
        ('margin_email_runs',           ['id'],                           None),
        ('margin_email_run_items',      ['id'],                           None),
        ('audit_logs',                  ['id'],                           {'timestamp'}),
        ('app_error_logs',              ['id'],                           None),
        ('backup_runs',                 ['id'],                           None),
        ('google_sheet_sync_state',     ['sync_key'],                     None),
        ('leave_requests',              ['id'],                           None),
        ('chat_schedule_rules',         ['id'],                           None),
        ('master_recovery_codes',       ['id'],                           None),
        ('password_reset_otps',         ['id'],                           None),
        ('personal_notes',              ['id'],                           None),
        ('todo_items',                  ['id'],                           None),
        ('user_notification_state',     ['id'],                           None),
        # zerodha
        ('zerodha_instruments',                ['instrument_token'],           {'updated_at'}),
        ('zerodha_requirements_options',       ['id'],                          None),
        ('zerodha_requirements_individual',    ['id'],                          None),
        ('zerodha_combo_groups',               ['combo_id'],                    None),
        ('zerodha_spread_sets',                ['set_id'],                      None),
        ('zerodha_spread_legs',                ['id'],                          None),
        ('zerodha_custom_combo_defs',          ['combo_id'],                    None),
        ('zerodha_custom_combo_legs',          ['id'],                          None),
        ('strategy_saved',                     ['id'],                          None),
        ('strategy_saved_legs',                ['id'],                          None),
        ('zerodha_scan_presets',               ['id'],                          None),
        ('zerodha_scan_autoscan',              ['id'],                          None),
        ('zerodha_scan_autoscan_jobs',         ['id'],                          None),
        ('zerodha_scan_runs',                  ['run_id'],                      {'created_at'}),
    ]

    print('\n=== APP + ZERODHA CONFIG TABLES ===')
    for tbl, pk, ts_c in simple:
        migrate(src, dst, tbl, pk, ts_c)

    print('\n=== TIME-SERIES TABLES (hypertables) ===')
    migrate(src, dst, 'zerodha_ohlc', ['instrument_token','ts','interval'],
            {'ts','updated_at'}, batch=10000)
    migrate(src, dst, 'zerodha_combo_1m', ['combo_id','ts','interval'],
            {'ts'}, batch=10000)
    migrate(src, dst, 'zerodha_scan_rows', None, {'ts'}, batch=10000, skip_pk_conflict=True)

    # Fix sequences
    print('\n=== Fixing sequences ===')
    seq_tables = [t for t,_,_ in simple if t not in ('settings','google_sheet_sync_state',
                   'zerodha_instruments','zerodha_combo_groups','zerodha_spread_sets',
                   'zerodha_custom_combo_defs','strategy_saved','zerodha_scan_runs')]
    with dst.cursor() as cur:
        for t in seq_tables:
            try:
                cur.execute(f"SELECT setval(pg_get_serial_sequence('{t}', 'id'), COALESCE(MAX(id),1)) FROM \"{t}\"")
                dst.commit()
            except Exception as e:
                dst.rollback()
    
    print('\n=== VERIFICATION ===')
    with dst.cursor() as cur:
        for tbl in ['users','settings','employees','zerodha_instruments','zerodha_ohlc',
                    'zerodha_combo_groups','zerodha_combo_1m','zerodha_scan_runs',
                    'zerodha_scan_rows','strategy_saved','zerodha_requirements_options']:
            cur.execute(f'SELECT COUNT(*) FROM "{tbl}"')
            print(f'  {tbl}: {cur.fetchone()[0]:,}')

    src.close()
    dst.close()
    print('\nDone!')

if __name__ == '__main__':
    main()
