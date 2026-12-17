#!/data/data/com.termux/files/usr/bin/bash
# تثبيت عامل SMS لنظام الدير على Termux. الأسرار تُكتب هنا على الهاتف فقط (لا تُرسل في أي محادثة).
set -e
DIR="${DEIR_SMS_HOME:-$HOME/.config/deir-sms}"
SRC="$(cd "$(dirname "$0")" && pwd)"
pkg install -y python termux-services termux-api >/dev/null 2>&1 || pkg install -y python
mkdir -p "$DIR"; chmod 700 "$DIR"
install -m 700 "$SRC/deir_sms_worker.py" "$DIR/deir_sms_worker.py"
if [ ! -f "$DIR/config.env" ]; then
  read -r -p "عنوان الدير [https://deir.vercel.app]: " U; U="${U:-https://deir.vercel.app}"
  read -r -s -p "رمز الجهاز (dsms_...): " T; echo
  read -r -p "مستخدم SMS Gateway [sms]: " GU; GU="${GU:-sms}"
  read -r -s -p "كلمة مرور SMS Gateway: " GP; echo
  umask 077
  cat > "$DIR/config.env" <<CFG
DEIR_URL=$U
DEVICE_TOKEN=$T
GATEWAY_URL=http://127.0.0.1:8080
GATEWAY_USER=$GU
GATEWAY_PASS=$GP
GATEWAY_PATH=/message
SEND_GAP_SECONDS=8
BATCH=5
CFG
  chmod 600 "$DIR/config.env"
fi
# تشغيل دائم كخدمة (يعيد التشغيل تلقائياً عند التعطل)
SV="$PREFIX/var/service/deir-sms"
mkdir -p "$SV/log"
cat > "$SV/run" <<RUN
#!/data/data/com.termux/files/usr/bin/sh
exec 2>&1
termux-wake-lock 2>/dev/null
exec python $DIR/deir_sms_worker.py run
RUN
printf '#!/data/data/com.termux/files/usr/bin/sh\nexec svlogd -tt %s/var/log/sv/deir-sms\n' "$PREFIX" > "$SV/log/run"
mkdir -p "$PREFIX/var/log/sv/deir-sms"; chmod +x "$SV/run" "$SV/log/run"
echo "تم. افحص الإعدادات دون إرسال أي رسالة:   python $DIR/deir_sms_worker.py selftest"
echo "ثم شغّل الخدمة:   sv-enable deir-sms     (السجل: $PREFIX/var/log/sv/deir-sms/current)"
echo "للإيقاف الفوري:   sv down deir-sms        (أو ألغِ رمز الجهاز من لوحة الدير)"
echo "للتشغيل بعد إعادة تشغيل الهاتف ثبّت Termux:Boot وضع فيه سكربتاً: termux-wake-lock; sv-enable deir-sms"
