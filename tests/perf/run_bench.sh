#!/bin/sh
# usage: run_bench.sh <rtt_ms> <out.json>   — قاعدة PostgreSQL جديدة لكل قياس
/var/tmp/pgtest/ensure.sh
B=/usr/lib/postgresql/16/bin
runuser -u postgres -- $B/dropdb -h 127.0.0.1 -p 54329 --force --if-exists deir_perf 2>/dev/null; runuser -u postgres -- $B/createdb -h 127.0.0.1 -p 54329 deir_perf
cd /home/claude/deir
DEIR_PG_SHIM=1 DATABASE_URL="postgresql://postgres@127.0.0.1:54329/deir_perf" python3 tests/perf/bench_api.py --rtt-ms "$1" --json "$2" 2>&1 | grep -v NOTICE
