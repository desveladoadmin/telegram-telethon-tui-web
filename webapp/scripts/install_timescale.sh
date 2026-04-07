#!/bin/bash
set -e
echo "=== Step 1: Add TimescaleDB repo ==="
apt-get install -y gnupg postgresql-common apt-transport-https lsb-release wget 2>&1 | tail -3
echo "deb https://packagecloud.io/timescale/timescaledb/ubuntu/ $(lsb_release -cs) main" > /etc/apt/sources.list.d/timescaledb.list
wget --quiet -O - https://packagecloud.io/timescale/timescaledb/gpgkey | apt-key add - 2>&1

echo "=== Step 2: Install TimescaleDB ==="
apt-get update -qq 2>&1 | tail -2
apt-get install -y timescaledb-2-postgresql-16 2>&1 | tail -5

echo "=== Step 3: Enable timescaledb in postgresql.conf ==="
PGCONF=$(sudo -u postgres psql -t -c "SHOW config_file" 2>/dev/null | tr -d ' ')
echo "PG config: $PGCONF"
# Add timescaledb preload
if ! grep -q "timescaledb" "$PGCONF"; then
    echo "shared_preload_libraries = 'timescaledb'" >> "$PGCONF"
fi

echo "=== Step 4: Tune PostgreSQL for 15GB RAM ==="
cat >> "$PGCONF" << 'PGEOF'
# ZPL TimescaleDB tuning
shared_buffers = 4GB
effective_cache_size = 10GB
work_mem = 64MB
maintenance_work_mem = 1GB
checkpoint_completion_target = 0.9
wal_buffers = 64MB
random_page_cost = 1.1
effective_io_concurrency = 200
max_worker_processes = 8
max_parallel_workers_per_gather = 4
max_parallel_workers = 4
timescaledb.max_background_workers = 8
PGEOF

echo "=== Step 5: Restart PostgreSQL ==="
systemctl restart postgresql
sleep 3
sudo -u postgres psql -c "SELECT version();" 2>&1

echo "=== Step 6: Create zpl_app database ==="
sudo -u postgres psql -c "DROP DATABASE IF EXISTS zpl_app;" 2>&1 || true
sudo -u postgres psql -c "CREATE DATABASE zpl_app ENCODING='UTF8';" 2>&1
sudo -u postgres psql -d zpl_app -c "CREATE EXTENSION IF NOT EXISTS timescaledb;" 2>&1

echo "=== TimescaleDB installed and zpl_app database created ==="
sudo -u postgres psql -d zpl_app -c "SELECT extname, extversion FROM pg_extension WHERE extname='timescaledb';"
