#!/usr/bin/env bash
# استعادة نسخة deir-pg-*.dump إلى قاعدة PostgreSQL.
# آمن افتراضياً: يرفض الكتابة على قاعدة غير فارغة. استعد دائماً إلى قاعدة/فرع Neon جديد ثم بدّل الرابط في Vercel.
# الاستخدام:  DATABASE_URL_DIRECT="postgresql://...الهدف..." scripts/restore_pg.sh ملف.dump --yes
set -euo pipefail
FILE="${1:-}"; FLAG="${2:-}"; URL="${DATABASE_URL_DIRECT:-}"
[ -f "$FILE" ] && [ -n "$URL" ] || { echo "الاستخدام: DATABASE_URL_DIRECT=... $0 ملف.dump --yes"; exit 1; }
[ "$FLAG" = "--yes" ] || { echo "أضف --yes للتأكيد (الهدف: قاعدة يجب أن تكون فارغة)"; exit 1; }
[ -f "$FILE.sha256" ] && ( cd "$(dirname "$FILE")" && sha256sum -c "$(basename "$FILE").sha256" )
pg_restore --list "$FILE" >/dev/null
N="$(psql "$URL" -Atc "select count(*) from information_schema.tables where table_schema='public'")"
[ "$N" = "0" ] || { echo "القاعدة الهدف ليست فارغة ($N جدول). أنشئ قاعدة/فرع Neon جديداً للاستعادة."; exit 2; }
pg_restore --no-owner --no-privileges --exit-on-error --dbname="$URL" "$FILE"
echo "تمت الاستعادة. تحقق: psql \"\$DATABASE_URL_DIRECT\" -c 'select count(*) from members'"
