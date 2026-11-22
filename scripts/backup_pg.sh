#!/usr/bin/env bash
# نسخة احتياطية كاملة لقاعدة نظام الدير على Neon (تشمل الصور لأنها داخل القاعدة).
# المتطلبات: pg_dump / pg_restore (حزمة postgresql-client بإصدار >= إصدار Neon).
# الاستخدام:  DATABASE_URL_DIRECT="postgresql://...(بدون -pooler)...?sslmode=require" scripts/backup_pg.sh [مجلد_الحفظ]
# متغيرات اختيارية: DEIR_BACKUP_KEEP (افتراضي 14 نسخة)
set -euo pipefail
URL="${DATABASE_URL_DIRECT:-}"
[ -n "$URL" ] || { echo "اضبط DATABASE_URL_DIRECT (الرابط المباشر وليس -pooler)"; exit 1; }
case "$URL" in *-pooler*) echo "استخدم الرابط المباشر لـ pg_dump (بدون -pooler)"; exit 1;; esac
OUT="${1:-./backups}"; KEEP="${DEIR_BACKUP_KEEP:-14}"
mkdir -p "$OUT"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
FILE="$OUT/deir-pg-$STAMP.dump"
pg_dump --format=custom --no-owner --no-privileges --file="$FILE.part" "$URL"
pg_restore --list "$FILE.part" >/dev/null   # تحقق أن الأرشيف قابل للقراءة
mv "$FILE.part" "$FILE"
( cd "$OUT" && sha256sum "$(basename "$FILE")" > "$(basename "$FILE").sha256" )
echo "تمت النسخة: $FILE ($(du -h "$FILE" | cut -f1))"
# الاحتفاظ بآخر N نسخة فقط من النسخ التي أنشأها هذا السكربت (لا يلمس أي ملف آخر)
ls -1 "$OUT"/deir-pg-*.dump 2>/dev/null | sort | head -n -"$KEEP" | while read -r old; do
  echo "تدوير نسخة قديمة: $old"; rm -f -- "$old" "$old.sha256"
done
