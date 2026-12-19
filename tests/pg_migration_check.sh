#!/usr/bin/env bash
# يتحقق من ترحيل موافقات الموظفين على PostgreSQL من المخطط القديم، مرتين، دون المساس بصفوف الطابور القديمة.
# الاستعمال: PGHOST=127.0.0.1 PGPORT=54329 PGUSER=postgres bash tests/pg_migration_check.sh [dbname]
set -euo pipefail
DB="${1:-deir_mig_check}"; HERE="$(cd "$(dirname "$0")/.." && pwd)"; P="psql -q -v ON_ERROR_STOP=1 -At"
$P -d postgres -c "DROP DATABASE IF EXISTS $DB" -c "CREATE DATABASE $DB"
$P -d "$DB" -f "$HERE/tests/fixtures/schema_pg_before_staff_consent.sql" >/dev/null 2>&1
$P -d "$DB" -c "INSERT INTO sms_queue(dedupe_key,kind,phone,body,status,created_at,gateway_id) VALUES ('old:1','manual','967770000001','قديمة','pending','2026-01-01','g1')"
for i in 1 2; do $P -d "$DB" -f "$HERE/schema_pg.sql" >/dev/null 2>&1 && echo "run $i: OK"; done
[ "$($P -d "$DB" -c "SELECT dedupe_key||':'||body||':'||status||':'||COALESCE(recipient_type,'null') FROM sms_queue")" = "old:1:قديمة:pending:null" ] && echo "old queue row intact"
[ "$($P -d "$DB" -c "SELECT count(*) FROM staff_sms_consent")" = "0" ] && echo "staff consent rows: 0"
$P -d "$DB" -c "INSERT INTO staff_sms_consent_log(subject_type,subject_id,action,at) VALUES ('user',1,'grant','x')"
if $P -d "$DB" -c "DELETE FROM staff_sms_consent_log" >/dev/null 2>&1 || $P -d "$DB" -c "UPDATE staff_sms_consent_log SET note='x'" >/dev/null 2>&1; then echo "FAIL: log deletable"; exit 1; else echo "log is append-only"; fi
$P -d postgres -c "DROP DATABASE $DB"
