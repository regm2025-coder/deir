"""طابور رسائل SMS لنظام الدير — المسار: Vercel ← الطابور ← الهاتف (Termux) ← SMS Gateway المحلي ← الشريحة.

المبادئ:
- الهاتف هو من يتصل بالخادم (اتصال صادر فقط)؛ لا منفذ مفتوح على الهاتف ولا نفق.
- بيانات دخول SMS Gateway لا تصل إلى الخادم أبداً (تبقى على الهاتف).
- رمز الجهاز مستقل عن جلسات المستخدمين، يُخزَّن مُجزَّأً فقط، ويُلغى بزر.
- «مرة واحدة على الأكثر»: لا تُعاد رسالة قد تكون خرجت فعلاً دون تأكيد بشري. الإعادة التلقائية فقط حين يُثبَت أن شيئاً لم يُرسَل.
- الحالات: pending → processing → sent | failed.
"""
import hashlib
import re
import secrets
import time
import uuid
from functools import wraps

from flask import g, jsonify, request

PREFIX = "/api/sms/device/"

# القيم الافتراضية للإعدادات (تُحفظ في جدول settings بمفتاح sms_*) مع الحدود المسموحة (أدنى، أعلى)
CFG = {
    "enabled": (0, 0, 1),            # الإرسال متوقف افتراضياً
    "bulk_enabled": (0, 0, 1),       # الإرسال الجماعي متوقف افتراضياً ولا يُفعَّل قبل نجاح رسالة اختبار
    "hourly_limit": (30, 1, 500),
    "daily_limit": (200, 1, 2000),
    "per_phone_daily": (3, 1, 20),
    "batch_max": (5, 1, 10),
    "idle_poll_seconds": (600, 30, 3600),   # كل استعلام يوقظ Neon؛ الفاصل الطويل يحمي ساعات الحوسبة المجانية
    "active_poll_seconds": (15, 5, 120),
    "lease_seconds": (600, 120, 3600),
    "max_len": (450, 70, 900),
}
BACKOFF = (60, 300, 900)             # ثوانٍ قبل المحاولة الآمنة التالية
MAX_DEVICES = 5
MAX_BULK = 500
MAX_TESTS_PER_DAY = 5


def register(A):
    """يسجّل نقاط SMS على تطبيق Flask. A = وحدة app (للمساعدات: db, tx, audit, ApiError ...)."""
    app, db, tx, ApiError, DB = A.app, A.db, A.tx, A.ApiError, A.DB

    # ------------------------------------------------------------ مساعدات
    def now():
        return int(time.time())

    def mask(p):
        p = str(p or "")
        return (p[:3] + "••••" + p[-3:]) if len(p) > 8 else "••••"

    def cfg(d):
        out = {k: v[0] for k, v in CFG.items()}
        for r in d.execute("SELECT key, value FROM settings WHERE key LIKE 'sms\\_%' ESCAPE '\\'").fetchall():
            k = r["key"][4:]
            if k in CFG:
                try:
                    n = int(r["value"])
                except (TypeError, ValueError):
                    continue
                if CFG[k][1] <= n <= CFG[k][2]:
                    out[k] = n
        return out

    def log(d, level, event, queue_id=None, device_id=None, detail=""):
        d.execute("INSERT INTO sms_log(ts, level, event, queue_id, device_id, detail) VALUES (?,?,?,?,?,?)",
                  (A.now_iso(), level, event, queue_id, device_id, str(detail)[:300]))

    def guard(f):
        """جداول SMS غير مهيأة بعد (لم يُشغَّل Neon init): رسالة واضحة بدل خطأ 500. لا يتأثر باقي النظام."""
        @wraps(f)
        def w(*a, **k):
            try:
                return f(*a, **k)
            except DB.Error as e:
                m = str(e).lower()
                if "sms_" in m and ("no such table" in m or "does not exist" in m or "no such column" in m):
                    raise ApiError("جداول SMS غير مهيأة بعد. شغّل «Neon init» (أو python app.py init-db) مرة واحدة — إضافة آمنة لا تمسّ البيانات.", 503, code="sms_not_migrated")
                raise
        return w

    def test_ok(d):
        return bool(d.execute("SELECT 1 FROM sms_queue WHERE kind = 'test' AND status = 'sent' LIMIT 1").fetchone())

    def sms_text(v, maxlen):
        v = "".join(ch for ch in str(v or "").replace("\r\n", "\n") if ch == "\n" or ch >= " ").strip()
        if not v:
            raise ApiError("نص الرسالة مطلوب")
        if len(v) > maxlen:
            raise ApiError(f"نص الرسالة طويل ({len(v)} حرفاً). الحد المسموح {maxlen}. الرسائل العربية الطويلة تتجزأ وتُحتسب كعدة رسائل.")
        return v

    # ------------------------------------------------------------ مصادقة الجهاز (رمز مستقل، لا جلسة ولا CSRF)
    def device_required(f):
        @wraps(f)
        @guard
        def w(*a, **k):
            h = request.headers.get("Authorization", "")
            tok = h[7:].strip() if h[:7].lower() == "bearer " else ""
            row = None
            if 20 <= len(tok) <= 200:
                row = db().execute("SELECT * FROM sms_devices WHERE token_hash = ? AND active = 1",
                                   (hashlib.sha256(tok.encode()).hexdigest(),)).fetchone()
            if not row:
                ip = request.remote_addr or ""
                d = db()
                last = d.execute("SELECT ts FROM sms_log WHERE event = 'auth_failed' AND detail = ? ORDER BY id DESC LIMIT 1", (ip,)).fetchone()
                if not last or last["ts"][:16] != A.now_iso()[:16]:   # سطر واحد في الدقيقة لكل عنوان: لا نُغرق السجل
                    with tx() as t:
                        log(t, "warn", "auth_failed", detail=ip)
                raise ApiError("رمز الجهاز غير صالح", 401)
            g.sms_device = row
            return f(*a, **k)
        return w

    def touch(d, dev, info=None):
        d.execute("UPDATE sms_devices SET last_seen_at = ?, last_seen_ts = ?, info = ? WHERE id = ?",
                  (A.now_iso(), now(), (str(info)[:200] if info else dev["info"]), dev["id"]))

    def device_info():
        j = A.body().get("info")
        return j if isinstance(j, str) else ""

    # ------------------------------------------------------------ نقاط الجهاز
    @app.get(PREFIX + "ping")
    @device_required
    def api_sms_ping():
        d = db()
        c = cfg(d)
        with tx() as t:
            touch(t, g.sms_device)
        return jsonify({"ok": True, "device": g.sms_device["name"], "enabled": bool(c["enabled"]),
                        "server_time": now(), "poll_after": c["idle_poll_seconds"]})

    def msg_out(r, resume, claim=None, attempt=None):
        return {"id": r["id"], "to": "+" + r["phone"], "text": r["body"], "ref": r["gateway_id"], "claim_id": claim or r["claim_id"],
                "attempt": attempt or r["attempts"], "max_attempts": r["max_attempts"], "resume": resume}

    @app.post(PREFIX + "claim")
    @device_required
    def api_sms_claim():
        """يسحب رسائل معلّقة ويحجزها لهذا الجهاز (pending→processing). يعيد أيضاً ما حُجز له ولم يُؤكَّد (يضيع ردّ الشبكة أحياناً)."""
        dev, d0 = g.sms_device, db()
        c = cfg(d0)
        data = A.body()
        t0 = now()
        with tx() as t:
            t.lock("sms_claim")
            touch(t, dev, device_info())
            if not c["enabled"]:
                return jsonify({"ok": True, "messages": [], "paused": True, "poll_after": c["idle_poll_seconds"], "server_time": t0})
            # (1) عقود انتهت دون نتيجة: لا نعيد الإرسال (قد تكون خرجت)؛ تُحال للمراجعة البشرية
            for r in t.execute("SELECT id FROM sms_queue WHERE status = 'processing' AND lease_until < ?", (t0,)).fetchall():
                cur = t.execute("UPDATE sms_queue SET status = 'failed', needs_review = 1, error_code = 'lease_expired', "
                                "error_msg = ?, finished_at = ? WHERE id = ? AND status = 'processing' AND lease_until < ?",
                                ("انتهت مهلة المعالجة دون نتيجة؛ قد تكون الرسالة أُرسلت. راجعها قبل إعادتها.", A.now_iso(), r["id"], t0))
                if cur.rowcount == 1:
                    log(t, "error", "lease_expired", r["id"], dev["id"])
            # (2) إنشاء تذكيرات المناسبات المستحقة (مرة واحدة قبل الموعد بـ24 ساعة، بتوقيت عدن).
            # لا يُنشأ الطابور إلا بعد نجاح اختبار SMS وتفعيل الإرسال الجماعي صراحةً.
            if c["bulk_enabled"] and test_ok(t):
                import datetime as _dt
                from zoneinfo import ZoneInfo as _ZoneInfo
                tz = getattr(A, "LOCAL_TZ", _ZoneInfo("Asia/Aden"))
                for ev in t.execute("SELECT * FROM events WHERE is_open = 1 AND event_date IS NOT NULL AND event_date <> '' AND event_time IS NOT NULL AND event_time <> ''").fetchall():
                    try:
                        starts = _dt.datetime.combine(_dt.date.fromisoformat(ev["event_date"]), _dt.time.fromisoformat(ev["event_time"])).replace(tzinfo=tz)
                    except (TypeError, ValueError):
                        log(t, "warn", "event_reminder_invalid_time", detail=str(ev["id"]))
                        continue
                    due = int((starts - _dt.timedelta(hours=24)).timestamp())
                    if not (due <= t0 < int(starts.timestamp())):
                        continue
                    people = t.execute("SELECT id, full_name, phone FROM members WHERE active = 1 AND sms_consent = 1 AND phone IS NOT NULL AND phone <> '' ORDER BY id LIMIT ?", (MAX_BULK + 1,)).fetchall()
                    if len(people) > MAX_BULK:
                        log(t, "warn", "event_reminder_over_limit", detail=str(ev["id"]))
                        continue
                    day = ev["event_date"]
                    clock = ev["event_time"]
                    template = ev["reminder_message"] or "تذكير من لجنة الدير: نذكّركم بموعد [اسم المناسبة] يوم [التاريخ] الساعة [الوقت]. نرجو الالتزام بالحضور في الموعد. نسعد بمشاركتكم."
                    for person in people:
                        body_text = template.replace("[اسم المناسبة]", ev["name"]).replace("[التاريخ]", day).replace("[الوقت]", clock)
                        body_text = body_text.replace("{name}", person["full_name"])
                        try:
                            body_text = sms_text(body_text, c["max_len"])
                        except ApiError:
                            log(t, "warn", "event_reminder_invalid_message", detail=str(ev["id"]))
                            break
                        t.execute("INSERT INTO sms_queue(dedupe_key, kind, phone, body, member_id, status, created_at, created_by, gateway_id) "
                                  "VALUES (?, 'announcement', ?, ?, ?, 'pending', ?, NULL, ?) ON CONFLICT(dedupe_key) DO NOTHING",
                                  (f"event:{ev['id']}:m:{person['id']}:reminder24h", person["phone"], body_text,
                                   person["id"], A.now_iso(), "event-" + str(ev["id"]) + "-" + str(person["id"])))
            # (3) ما هو محجوز لهذا الجهاز أصلاً (استئناف)
            mine = t.execute("SELECT * FROM sms_queue WHERE status = 'processing' AND device_id = ? AND lease_until >= ? ORDER BY id", (dev["id"], t0)).fetchall()
            out = [msg_out(r, True) for r in mine]
            # (3) الحصة المتبقية
            busy = t.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE status = 'processing'").fetchone()["n"]
            sent_h = t.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE sent_ts >= ?", (t0 - 3600,)).fetchone()["n"]
            sent_d = t.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE sent_ts >= ?", (t0 - 86400,)).fetchone()["n"]
            try:
                ask = max(1, min(int(data.get("max") or c["batch_max"]), c["batch_max"]))
            except (TypeError, ValueError):
                ask = c["batch_max"]
            room = max(0, min(ask - len(out), c["hourly_limit"] - sent_h - busy, c["daily_limit"] - sent_d - busy))
            limited = room == 0 and not out
            lease = t0 + c["lease_seconds"]
            if room > 0:
                cands = t.execute("SELECT * FROM sms_queue WHERE status = 'pending' AND next_attempt_at <= ? ORDER BY id LIMIT ?", (t0, room * 4)).fetchall()
                for r in cands:
                    if len(out) >= len(mine) + room:
                        break
                    if r["member_id"]:   # الموافقة تُفحص لحظة السحب أيضاً: من سحبها بعد الجدولة لا تصله رسالة، أيّاً كان مصدر الرسالة
                        mem = t.execute("SELECT active, sms_consent, phone FROM members WHERE id = ?", (r["member_id"],)).fetchone()
                        if not mem or not mem["active"] or not mem["sms_consent"] or mem["phone"] != r["phone"]:
                            if t.execute("UPDATE sms_queue SET status = 'failed', error_code = 'consent_withdrawn', error_msg = ?, finished_at = ? WHERE id = ? AND status = 'pending'",
                                         ("لا توجد موافقة SMS سارية لهذا العضو", A.now_iso(), r["id"])).rowcount == 1:
                                log(t, "warn", "consent_withdrawn", r["id"], dev["id"])
                            continue
                    per = t.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE phone = ? AND (sent_ts >= ? OR status = 'processing')", (r["phone"], t0 - 86400)).fetchone()["n"]
                    if per >= c["per_phone_daily"]:
                        if t.execute("UPDATE sms_queue SET status = 'failed', error_code = 'phone_limit', error_msg = ?, finished_at = ? WHERE id = ? AND status = 'pending'",
                                     ("تجاوز الحد اليومي لهذا الرقم", A.now_iso(), r["id"])).rowcount == 1:
                            log(t, "warn", "phone_limit", r["id"], dev["id"])
                        continue
                    claim = uuid.uuid4().hex
                    # مقارنة وتبديل: لا ينجح إلا جهاز واحد حتى لو تزامن طلبان
                    if t.execute("UPDATE sms_queue SET status = 'processing', attempts = attempts + 1, device_id = ?, claim_id = ?, lease_until = ?, "
                                 "error_code = NULL, error_msg = NULL WHERE id = ? AND status = 'pending'", (dev["id"], claim, lease, r["id"])).rowcount == 1:
                        out.append(msg_out(r, False, claim, r["attempts"] + 1))
            left = t.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE status IN ('pending','processing')").fetchone()["n"]
        poll = c["active_poll_seconds"] if (out or (left and not limited)) else (120 if limited else c["idle_poll_seconds"])
        return jsonify({"ok": True, "messages": out, "paused": False, "limited": limited, "poll_after": poll, "server_time": t0, "lease_seconds": c["lease_seconds"]})

    @app.post(PREFIX + "result")
    @device_required
    def api_sms_result():
        """تأكيد نتيجة رسالة. آمن للتكرار: نفس النتيجة مرتين تعيد ok دون أثر. outcome: sent | failed | retry (retry = ثبت أن شيئاً لم يُرسَل)."""
        dev = g.sms_device
        data = A.body()
        try:
            qid = int(data.get("id"))
        except (TypeError, ValueError):
            raise ApiError("معرّف غير صالح")
        claim = str(data.get("claim_id") or "")[:64]
        outcome = data.get("outcome")
        if outcome not in ("sent", "failed", "retry"):
            raise ApiError("نتيجة غير صالحة")
        code = re.sub(r"[^A-Za-z0-9_.:-]", "", str(data.get("error_code") or ""))[:40] or None
        msg = "".join(ch for ch in str(data.get("error") or "") if ch >= " ")[:200] or None
        t0 = now()
        with tx() as t:
            t.lock("sms_q:%d" % qid)
            r = t.execute("SELECT * FROM sms_queue WHERE id = ?", (qid,)).fetchone()
            if not r or r["device_id"] != dev["id"]:
                raise ApiError("الرسالة غير موجودة", 404)
            if r["claim_id"] != claim:
                raise ApiError("حجز قديم؛ أُعيد حجز هذه الرسالة", 409, code="stale_claim")
            st = r["status"]
            if outcome == "sent":
                if st == "sent":
                    return jsonify({"ok": True, "status": "sent", "duplicate": True})
                if st == "processing" or (st == "failed" and r["error_code"] == "lease_expired"):   # الإبلاغ المتأخر بالحقيقة يصحّح الإحالة للمراجعة
                    t.execute("UPDATE sms_queue SET status = 'sent', sent_at = ?, sent_ts = ?, finished_at = ?, error_code = NULL, error_msg = NULL, needs_review = 0 WHERE id = ?",
                              (A.now_iso(), t0, A.now_iso(), qid))
                    log(t, "info" if st == "processing" else "warn", "sent" if st == "processing" else "late_sent", qid, dev["id"])
                    return jsonify({"ok": True, "status": "sent"})
                raise ApiError("حالة الرسالة لا تسمح بهذا التأكيد", 409, code="bad_state", state=st)
            if outcome == "failed":
                if st == "failed":
                    return jsonify({"ok": True, "status": "failed", "duplicate": True})
                if st != "processing":
                    raise ApiError("حالة الرسالة لا تسمح بهذا التأكيد", 409, code="bad_state", state=st)
                review = 1 if code in ("unknown_outcome", "lease_expired") else 0
                t.execute("UPDATE sms_queue SET status = 'failed', error_code = ?, error_msg = ?, needs_review = ?, finished_at = ? WHERE id = ?",
                          (code or "failed", msg, review, A.now_iso(), qid))
                log(t, "error", "failed", qid, dev["id"], f"{code or ''} {msg or ''}")
                return jsonify({"ok": True, "status": "failed"})
            # retry
            if st == "pending":
                return jsonify({"ok": True, "status": "pending", "duplicate": True})
            if st != "processing":
                raise ApiError("حالة الرسالة لا تسمح بهذا التأكيد", 409, code="bad_state", state=st)
            if r["attempts"] >= r["max_attempts"]:
                t.execute("UPDATE sms_queue SET status = 'failed', error_code = ?, error_msg = ?, finished_at = ? WHERE id = ?",
                          ("max_attempts", f"{code or ''} {msg or ''}".strip()[:200], A.now_iso(), qid))
                log(t, "error", "max_attempts", qid, dev["id"], f"{code or ''} {msg or ''}")
                return jsonify({"ok": True, "status": "failed"})
            wait = BACKOFF[min(r["attempts"] - 1, len(BACKOFF) - 1)]
            t.execute("UPDATE sms_queue SET status = 'pending', next_attempt_at = ?, error_code = ?, error_msg = ?, lease_until = NULL WHERE id = ?",
                      (t0 + wait, code, msg, qid))
            log(t, "warn", "retry", qid, dev["id"], f"{code or ''} +{wait}s")
            return jsonify({"ok": True, "status": "pending", "retry_after": wait})

    # ------------------------------------------------------------ نقاط الإدارة (مشرف الدير فقط)
    def device_row(r, c, t0):
        seen = r["last_seen_ts"]
        return {"id": r["id"], "name": r["name"], "active": bool(r["active"]), "created_at": r["created_at"], "last_seen_at": r["last_seen_at"],
                "online": bool(r["active"] and seen and t0 - seen <= max(180, 3 * c["idle_poll_seconds"])), "info": r["info"]}

    @app.get("/api/sms/status")
    @A.abbot_required
    @guard
    def api_sms_status():
        d, t0 = db(), now()
        c = cfg(d)
        counts = {k: 0 for k in ("pending", "processing", "sent", "failed")}
        for r in d.execute("SELECT status, COUNT(*) AS n FROM sms_queue GROUP BY status").fetchall():
            counts[r["status"]] = r["n"]
        items = [{"id": r["id"], "kind": r["kind"], "to": mask(r["phone"]), "status": r["status"], "attempts": r["attempts"], "created_at": r["created_at"],
                  "sent_at": r["sent_at"], "error_code": r["error_code"], "error_msg": r["error_msg"], "needs_review": bool(r["needs_review"]),
                  "preview": r["body"][:40]}
                 for r in d.execute("SELECT * FROM sms_queue ORDER BY id DESC LIMIT 40").fetchall()]
        logs = [{"ts": r["ts"], "level": r["level"], "event": r["event"], "queue_id": r["queue_id"], "detail": r["detail"]}
                for r in d.execute("SELECT * FROM sms_log ORDER BY id DESC LIMIT 30").fetchall()]
        return jsonify({"config": c, "test_ok": test_ok(d), "counts": counts,
                        "sent_hour": d.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE sent_ts >= ?", (t0 - 3600,)).fetchone()["n"],
                        "sent_day": d.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE sent_ts >= ?", (t0 - 86400,)).fetchone()["n"],
                        "devices": [device_row(r, c, t0) for r in d.execute("SELECT * FROM sms_devices ORDER BY id").fetchall()],
                        "items": items, "log": logs})

    @app.post("/api/sms/devices")
    @A.abbot_required
    @guard
    def api_sms_device_create():
        name = A.clean(A.body().get("name"), 40, "اسم الجهاز")
        d = db()
        if d.execute("SELECT COUNT(*) AS n FROM sms_devices WHERE active = 1").fetchone()["n"] >= MAX_DEVICES:
            raise ApiError(f"الحد الأقصى {MAX_DEVICES} أجهزة فعّالة. ألغِ جهازاً أولاً.", 409)
        token = "dsms_" + secrets.token_urlsafe(32)   # يظهر مرة واحدة فقط؛ لا يُخزَّن إلا مُجزَّأً
        with tx() as t:
            did = t.execute("INSERT INTO sms_devices(name, token_hash, created_at, created_by) VALUES (?,?,?,?)",
                            (name, hashlib.sha256(token.encode()).hexdigest(), A.now_iso(), g.user["id"])).lastrowid
            A.audit("sms.device.create", "sms_device", did, {"name": name})
            log(t, "info", "device_created", None, did, name)
        return jsonify({"ok": True, "id": did, "name": name, "token": token,
                        "note": "انسخ الرمز الآن وضعه في إعدادات الهاتف فقط. لن يظهر مرة أخرى."}), 201

    @app.post("/api/sms/devices/<int:did>/revoke")
    @A.abbot_required
    @guard
    def api_sms_device_revoke(did):
        with tx() as t:
            if t.execute("UPDATE sms_devices SET active = 0, revoked_at = ? WHERE id = ? AND active = 1", (A.now_iso(), did)).rowcount != 1:
                raise ApiError("الجهاز غير موجود أو مُلغى سابقاً", 404)
            A.audit("sms.device.revoke", "sms_device", did, {})
            log(t, "warn", "device_revoked", None, did)
        return jsonify({"ok": True})

    @app.post("/api/sms/test")
    @A.abbot_required
    @guard
    def api_sms_test():
        """رسالة اختبار واحدة إلى رقم يكتبه المشرف. شرط لتفعيل الإرسال الجماعي."""
        data, d = A.body(), db()
        c = cfg(d)
        if not c["enabled"]:
            raise ApiError("فعّل الإرسال أولاً (الإعدادات ← تفعيل)، ثم أرسل رسالة الاختبار.", 409)
        if not d.execute("SELECT 1 FROM sms_devices WHERE active = 1").fetchone():
            raise ApiError("لا يوجد جهاز مسجَّل. أنشئ جهازاً أولاً.", 409)
        phone = A.phone_check(data.get("phone"))
        text = sms_text(data.get("text") or "رسالة اختبار من نظام الدير. إن وصلتك فالربط يعمل.", c["max_len"])
        if d.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE kind = 'test' AND created_at >= ?", (A.now_iso()[:10],)).fetchone()["n"] >= MAX_TESTS_PER_DAY:
            raise ApiError(f"الحد {MAX_TESTS_PER_DAY} رسائل اختبار يومياً", 429)
        with tx() as t:
            qid = t.execute("INSERT INTO sms_queue(dedupe_key, kind, phone, body, status, created_at, created_by, gateway_id) VALUES (?,?,?,?, 'pending', ?,?,?)",
                            ("test:" + uuid.uuid4().hex, "test", phone, text, A.now_iso(), g.user["id"], "deir-" + secrets.token_hex(10))).lastrowid
            A.audit("sms.test", "sms_queue", qid, {"to": mask(phone)})
        return jsonify({"ok": True, "id": qid}), 201

    @app.post("/api/sms/settings")
    @A.abbot_required
    @guard
    def api_sms_settings():
        data, d = A.body(), db()
        cur, new = cfg(d), {}
        for k, v in data.items():
            if k not in CFG:
                continue
            if isinstance(v, bool):
                v = int(v)
            n = A.to_int(v, k, CFG[k][1], CFG[k][2])
            new[k] = n
        if not new:
            raise ApiError("لا إعدادات صالحة")
        eff = {**cur, **new}
        if eff["bulk_enabled"] and not eff["enabled"]:
            if "bulk_enabled" in new:
                raise ApiError("فعّل الإرسال أولاً", 409)
            new["bulk_enabled"] = eff["bulk_enabled"] = 0   # إيقاف الإرسال يوقف الجماعي أيضاً
        if new.get("bulk_enabled") and not test_ok(d):
            raise ApiError("لا يمكن تفعيل الإرسال الجماعي قبل نجاح رسالة اختبار واحدة (تصل فعلاً وتُؤكَّد «sent»).", 409, code="test_required")
        if eff["hourly_limit"] > eff["daily_limit"]:
            raise ApiError("الحد الساعي لا يتجاوز اليومي")
        with tx() as t:
            for k, v in new.items():
                t.execute("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", ("sms_" + k, str(v)))
            A.audit("sms.settings", "settings", "sms", new)
            log(t, "info", "settings", None, None, str(new))
        return jsonify({"ok": True, "config": cfg(db())})

    @app.post("/api/sms/queue/<int:qid>/retry")
    @A.abbot_required
    @guard
    def api_sms_retry(qid):
        confirm = A.body().get("confirm_duplicate_risk") is True
        with tx() as t:
            t.lock("sms_q:%d" % qid)
            r = t.execute("SELECT * FROM sms_queue WHERE id = ?", (qid,)).fetchone()
            if not r:
                raise ApiError("الرسالة غير موجودة", 404)
            if r["status"] != "failed":
                raise ApiError("تُعاد المحاولة للرسائل الفاشلة فقط", 409)
            if r["needs_review"] and not confirm:
                raise ApiError("قد تكون هذه الرسالة وصلت فعلاً (النتيجة مجهولة). تأكد من الهاتف أولاً، ثم أعد الطلب مع confirm_duplicate_risk.", 409, code="duplicate_risk")
            # معرّف جديد للبوابة: الإعادة قرار بشري واعٍ، ولا يجوز أن ترفضها البوابة كمعرّف مكرر
            t.execute("UPDATE sms_queue SET status = 'pending', attempts = 0, next_attempt_at = 0, error_code = NULL, error_msg = NULL, needs_review = 0, "
                      "claim_id = NULL, lease_until = NULL, finished_at = NULL, gateway_id = ? WHERE id = ?", ("deir-" + secrets.token_hex(10), qid))
            A.audit("sms.retry", "sms_queue", qid, {"confirmed_risk": confirm})
        return jsonify({"ok": True})

    @app.post("/api/sms/queue/<int:qid>/cancel")
    @A.abbot_required
    @guard
    def api_sms_cancel(qid):
        with tx() as t:
            if t.execute("UPDATE sms_queue SET status = 'failed', error_code = 'cancelled', error_msg = 'أُلغيت يدوياً', finished_at = ? WHERE id = ? AND status = 'pending'",
                         (A.now_iso(), qid)).rowcount != 1:
                raise ApiError("تُلغى الرسائل المعلّقة فقط", 409)
            A.audit("sms.cancel", "sms_queue", qid, {})
        return jsonify({"ok": True})

    @app.post("/api/sms/announcements/<int:aid>/enqueue")
    @A.abbot_required
    @guard
    def api_sms_enqueue_announcement(aid):
        """جدولة SMS لإعلان واتساب موجود: للموافقين فقط. مرفوض قبل تفعيل الجماعي (الذي يشترط نجاح رسالة اختبار)."""
        d = db()
        c = cfg(d)
        if not (c["enabled"] and c["bulk_enabled"]) or not test_ok(d):
            raise ApiError("الإرسال الجماعي غير مفعّل. أرسل رسالة اختبار واحدة وتأكد من وصولها ثم فعّله من الإعدادات.", 409, code="bulk_disabled")
        a = d.execute("SELECT * FROM wa_announcements WHERE id = ?", (aid,)).fetchone()
        if not a:
            raise ApiError("الإعلان غير موجود", 404)
        data = A.body()
        override = data.get("text")
        # الموافقة المطلوبة هي موافقة SMS المستقلة (sms_consent) وليست موافقة واتساب؛ وللعضو رقم وهو فعّال
        sql, ps = ("SELECT id, phone FROM members WHERE active = 1 AND sms_consent = 1 AND phone IS NOT NULL AND phone <> ''", [])
        if a["line_id"]:
            sql += " AND line_id = ?"; ps.append(a["line_id"])
        recips = d.execute(sql + " ORDER BY id", ps).fetchall()
        if len(recips) > MAX_BULK:
            raise ApiError(f"عدد المستلمين {len(recips)} يتجاوز {MAX_BULK} في الدفعة. اختر خطاً محدداً.", 400)
        names = {r["id"]: r["full_name"] for r in d.execute("SELECT id, full_name FROM members WHERE id IN (%s)" % ",".join(str(int(r["id"])) for r in recips)).fetchall()} if recips else {}
        queued = dup = 0
        with tx() as t:
            for m in recips:
                text = sms_text(A.wa_text(override or a["message"], names.get(m["id"], "")), c["max_len"])
                cur = t.execute("INSERT INTO sms_queue(dedupe_key, kind, phone, body, member_id, announcement_id, status, created_at, created_by, gateway_id) "
                                "VALUES (?,?,?,?,?,?, 'pending', ?,?,?) ON CONFLICT(dedupe_key) DO NOTHING",
                                (f"ann:{aid}:m:{m['id']}", "announcement", m["phone"], text, m["id"], aid, A.now_iso(), g.user["id"], "deir-" + secrets.token_hex(10)))
                if cur.rowcount == 1:
                    queued += 1
                else:
                    dup += 1
            A.audit("sms.enqueue", "wa_announcement", aid, {"queued": queued, "duplicates_skipped": dup})
        return jsonify({"ok": True, "queued": queued, "duplicates_skipped": dup}), 201
