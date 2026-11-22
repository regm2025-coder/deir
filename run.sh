#!/usr/bin/env bash
# تشغيل نظام الدير. عدّل المتغيرات حسب بيئتك (لا تضع الأسرار داخل الكود).
cd "$(dirname "$0")"
export DEIR_HOST="${DEIR_HOST:-0.0.0.0}"
export DEIR_PORT="${DEIR_PORT:-8000}"
export DEIR_TZ="${DEIR_TZ:-Asia/Aden}"
# export DEIR_SECRET_KEY="..."        # اختياري: وإلا يُنشأ instance/secret.key تلقائياً
# export DEIR_SETUP_CODE="..."        # موصى به
# export DEIR_SECURE_COOKIES=1        # فعّله عند التشغيل خلف HTTPS
# export DEIR_BEHIND_PROXY=1          # فعّله خلف Nginx/Caddy
exec python3 app.py run
