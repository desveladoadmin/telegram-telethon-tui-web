import time

import app
import database


SETTING_KEYS = (
    'sheet_sync_runtime_active',
    'sheet_sync_runtime_stage',
    'sheet_sync_runtime_total',
    'sheet_sync_runtime_processed',
    'sheet_sync_runtime_message',
    'sheet_sync_runtime_updated_at',
    'sheet_sync_last_run',
    'sheet_sync_last_records',
    'sheet_sync_last_message',
)


def load_settings_map():
    conn = database.get_db()
    try:
        placeholders = ",".join(["?"] * len(SETTING_KEYS))
        rows = conn.execute(
            f"SELECT key, value FROM settings WHERE key IN ({placeholders})",
            SETTING_KEYS,
        ).fetchall()
        return {r['key']: r['value'] for r in rows}
    finally:
        conn.close()


with app.app.app_context():
    ok, msg = app.launch_sheet_sync_job('manual-one-time-backfill')
    print('launch_ok=', ok)
    print('launch_msg=', msg)

start = time.time()
max_wait = 1800
last = None
while True:
    m = load_settings_map()
    active = (m.get('sheet_sync_runtime_active', '0') == '1')
    stage = m.get('sheet_sync_runtime_stage', 'idle')
    processed = int(m.get('sheet_sync_runtime_processed', '0') or 0)
    total = int(m.get('sheet_sync_runtime_total', '0') or 0)
    msg = m.get('sheet_sync_runtime_message', '')
    snap = (active, stage, processed, total, msg)
    if snap != last:
        print(f"active={active} stage={stage} processed={processed}/{total} msg={msg[:140]}")
        last = snap
    if (not active) and stage in ('done', 'failed', 'idle'):
        print('FINAL_STAGE=', stage)
        print('LAST_RUN=', m.get('sheet_sync_last_run', ''))
        print('LAST_RECORDS=', m.get('sheet_sync_last_records', ''))
        print('LAST_MESSAGE=', m.get('sheet_sync_last_message', ''))
        break
    if time.time() - start > max_wait:
        print('TIMEOUT_WAITING_FOR_SYNC')
        print('LAST_RUN=', m.get('sheet_sync_last_run', ''))
        print('LAST_MESSAGE=', m.get('sheet_sync_last_message', ''))
        break
    time.sleep(4)
