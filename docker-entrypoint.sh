#!/bin/sh
# يهيّئ صلاحيات القرص الدائم (يُركَّب عادة بملكية root) ثم يشغّل التطبيق بمستخدم غير مميّز.
set -e
mkdir -p "${DEIR_DATA_DIR:-/data}"
chown -R deir:deir "${DEIR_DATA_DIR:-/data}" 2>/dev/null || true
exec setpriv --reuid=deir --regid=deir --init-groups "$@"
