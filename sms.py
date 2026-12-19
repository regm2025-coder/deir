"""طابور رسائل SMS لنظام الدير — المسار: Vercel ← الطابور ← الهاتف (Termux) ← SMS Gateway المحلي ← الشريحة.

المبادئ:
- الهاتف هو من يتصل بالخادم (اتصال صادر فقط)؛ لا منفذ مفتوح على الهاتف ولا نفق.
- بيانات دخول SMS Gateway لا تصل إلى الخادم أبداً (تبقى على الهاتف).
- رمز الجهاز مستقل عن جلسات المستخدمين، يُخزَّن مُجزَّأً فقط، ويُلغى بزر.
- «مرة واحدة على الأكثر»: لا تُعاد رسالة قد تكون خرجت فعلاً دون تأكيد بشري. الإعادة التلقائية فقط حين يُثبَت أن شيئاً لم يُرسَل.
- الحالات: pending → processing → sent | failed.
"""
import datetime as _dt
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
                if "sms_" in m and ("no such table" in m or "does not exist" in m or "no such column" in m or "has no column" in m):
                    raise ApiError("جداول SMS غير مهيأة بعد. شغّل «Neon init» (أو python app.py init-db) مرة واحدة — إضافة آمنة لا تمسّ البيانات.", 503, code="sms_not_migrated")
                raise
        return w

    def rget(r, k):
        try:
            return r[k]
        except (KeyError, IndexError):   # قاعدة لم تُرحَّل بعد: لا عمود recipient_type ⇒ الرسالة لعضو
            return None

    STAFF_DEPT = {"general": "إدارة الدير", "advisory": "لجنة الدير"}
    SRC = {"in_person": "مباشرة (وجهاً لوجه)", "phone_call": "مكالمة هاتفية", "written": "كتابياً", "message": "رسالة نصية أو محادثة"}

    def staff_official_ids(d):
        """المسؤولون الذين يحق لهم الموافقة: منصب في قسم general أو advisory."""
        return {r["official_id"] for r in d.execute("SELECT DISTINCT op.official_id FROM official_positions op JOIN org_positions p ON p.id = op.position_id WHERE p.department IN ('general','advisory')").fetchall()}

    def consent_valid(row, phone):
        """موافقة سارية = صف موافق، والرقم الحالي هو الرقم الذي وُوفق عليه (تغيّره يُسقطها)."""
        return bool(row and row["consent"] == 1 and phone and row["phone"] == phone)

    def staff_ok(d, typ, sid, phone):
        if typ == "user":
            u = d.execute("SELECT active, phone, role FROM users WHERE id = ?", (sid,)).fetchone()
            if not u or not u["active"] or u["role"] not in ("abbot", "line_supervisor") or not u["phone"] or u["phone"] != phone:
                return False
        else:
            o = d.execute("SELECT o.active, o.phone, u.active AS uact FROM officials o LEFT JOIN users u ON u.id = o.user_id WHERE o.id = ?", (sid,)).fetchone()
            if not o or not o["active"] or o["uact"] not in (None, 1) or not o["phone"] or o["phone"] != phone or sid not in staff_official_ids(d):
                return False
        row = d.execute("SELECT consent, phone FROM staff_sms_consent WHERE subject_type = ? AND subject_id = ?", (typ, sid)).fetchone()
        return consent_valid(row, phone)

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
                    if rget(r, "recipient_type") in ("user", "official"):   # موظف: موافقته وفعاليته ورقمه تُفحص لحظة السحب أيضاً
                        if not staff_ok(t, r["recipient_type"], r["recipient_id"], r["phone"]):
                            if t.execute("UPDATE sms_queue SET status = 'failed', error_code = 'consent_withdrawn', error_msg = ?, finished_at = ? WHERE id = ? AND status = 'pending'",
                                         ("لا توجد موافقة SMS سارية لهذا الموظف", A.now_iso(), r["id"])).rowcount == 1:
                                log(t, "warn", "consent_withdrawn", r["id"], dev["id"])
                            continue
                    elif r["member_id"]:   # الموافقة تُفحص لحظة السحب أيضاً: من سحبها بعد الجدولة لا تصله رسالة، أيّاً كان مصدر الرسالة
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
        return jsonify({"config": c, "test_ok": test_ok(d), "counts": counts, "broadcasts": recent_broadcasts(d),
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

    # ------------------------------------------------------------ رسالة جماعية يدوية (من صفحة «رسائل SMS»)
    BID_RE = re.compile(r"^[0-9a-f]{12}-\d{4}-\d{2}-\d{2}$")

    def bid_for(text):
        """معرّف الرسالة الجماعية = بصمة النص + يوم عدن. نفس النص في نفس اليوم لا يُرسَل لنفس العضو مرتين (ضغط مكرر/إعادة محاولة)."""
        tz = getattr(A, "LOCAL_TZ", None) or __import__("zoneinfo").ZoneInfo("Asia/Aden")
        norm = " ".join(str(text).split())
        return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12] + "-" + _dt.datetime.now(tz).date().isoformat()

    AUD = {"members": "الأعضاء", "admins": "المدراء", "line_supervisors": "مشرفو الخطوط", "management": "إدارة الدير", "committee": "لجنة الدير"}
    # الأدوار الفعلية في النظام: users.role ∈ {abbot, line_supervisor, official}، والمسؤولون (officials) لهم مناصب في أقسام org_positions.department.
    # المدراء = حسابات abbot · مشرفو الخطوط = حسابات line_supervisor · إدارة الدير = مسؤولون بمنصب في القسم general · لجنة الدير = مسؤولون بمنصب في القسم advisory
    # الموافقة: الأعضاء members.sms_consent، والموظفون staff_sms_consent (يسجلها مشرف الدير؛ الافتراضي غير موافق وتسقط بتغيّر الرقم).
    REASON = {"inactive": "غير فعّال", "no_phone": "بلا رقم", "no_consent": "بلا موافقة SMS", "duplicate_phone": "رقمه مكرر لمستلم آخر في الاختيار"}
    MAX_LINES, MAX_PEOPLE, MAX_SHOWN = 60, 300, 500
    PKEY = re.compile(r"^([muo]):(\d{1,9})$")

    def spec_from(data):
        """يقرأ اختيار المستلمين. بلا أي اختيار جديد يُعامَل الطلب كالسابق: كل الأعضاء (أو خط واحد line_id)."""
        raw_aud = data.get("audiences"); raw_lines = data.get("line_ids"); raw_people = data.get("people")
        if raw_aud is None and raw_lines is None and raw_people is None:
            lid = A.to_int(data["line_id"], "الخط", 1, 10**9) if data.get("line_id") not in (None, "", 0, "0") else None
            return {"audiences": ["members"], "line_ids": [lid] if lid else [], "people": []}
        if not all(isinstance(x, list) for x in (raw_aud or [], raw_lines or [], raw_people or [])):
            raise ApiError("صيغة الاختيار غير صالحة", 400)
        aud = []
        for x in raw_aud or []:
            if x not in AUD:
                raise ApiError("فئة غير معروفة", 400)
            if x not in aud:
                aud.append(x)
        if len(raw_lines or []) > MAX_LINES or len(raw_people or []) > MAX_PEOPLE:
            raise ApiError("عدد الخطوط أو الأشخاص المحدّدين كبير جداً", 400)
        lines_ = sorted({A.to_int(x, "الخط", 1, 10**9) for x in raw_lines or []})
        people = []
        for x in raw_people or []:
            if not isinstance(x, str) or not PKEY.match(x):
                raise ApiError("شخص غير صالح", 400)
            if x not in people:
                people.append(x)
        return {"audiences": aud, "line_ids": lines_, "people": people}

    def resolve(d, spec):
        """يحلّ الاختيار إلى مستلمين فريدين: الشخص الواحد يظهر مرة واحدة ولو انتمى لأكثر من فئة. المؤهَّل = فعّال + رقم + موافقة SMS (أعضاء فقط)."""
        people = {}; raw = {}; dups = [0]
        staff_in = any(x in spec["audiences"] for x in ("admins", "line_supervisors", "management", "committee")) or any(k[0] in "uo" for k in spec["people"])
        cmap = {(r["subject_type"], r["subject_id"]): r for r in d.execute("SELECT subject_type, subject_id, consent, phone FROM staff_sms_consent").fetchall()} if staff_in else {}
        off_ok = staff_official_ids(d) if staff_in else set()

        def add(key, kind, row_id, name, phone, line, active, consent, cat):
            raw[cat] = raw.get(cat, 0) + 1
            p = people.get(key)
            if p is None:
                if kind == "u":
                    consent = consent_valid(cmap.get(("user", row_id)), phone)
                elif kind == "o":
                    consent = row_id in off_ok and consent_valid(cmap.get(("official", row_id)), phone)
                people[key] = {"key": key, "kind": kind, "id": row_id, "name": name, "phone": phone or "", "line": line or "", "active": bool(active),
                               "consent": bool(consent), "cats": [cat]}
            elif cat not in p["cats"]:
                p["cats"].append(cat); dups[0] += 1

        def members(where, ps, cat):
            for r in d.execute("SELECT m.id, m.full_name, m.phone, m.active, m.sms_consent, l.name AS line_name FROM members m JOIN lines l ON l.id = m.line_id WHERE " + where + " ORDER BY m.id", ps).fetchall():
                add(f"m:{r['id']}", "m", r["id"], r["full_name"], r["phone"], r["line_name"], r["active"], r["sms_consent"], cat)

        lines_ = spec["line_ids"]; inl = ",".join(str(int(x)) for x in lines_)
        if lines_:
            members(f"m.line_id IN ({inl})", [], "الأعضاء" if "members" in spec["audiences"] else "الخطوط")
        elif "members" in spec["audiences"]:
            members("1 = 1", [], AUD["members"])
        for role, cat in (("abbot", "admins"), ("line_supervisor", "line_supervisors")):
            if cat in spec["audiences"]:
                for r in d.execute("SELECT u.id, u.full_name, u.phone, u.active, l.name AS line_name FROM users u LEFT JOIN lines l ON l.supervisor_id = u.id WHERE u.role = ? ORDER BY u.id", (role,)).fetchall():
                    add(f"u:{r['id']}", "u", r["id"], r["full_name"], r["phone"], r["line_name"], r["active"], False, AUD[cat])
        for dept, cat in (("general", "management"), ("advisory", "committee")):
            if cat in spec["audiences"]:
                for r in d.execute("SELECT DISTINCT o.id, o.full_name, o.phone, o.active, u.active AS uact FROM officials o JOIN official_positions op ON op.official_id = o.id "
                                   "JOIN org_positions p ON p.id = op.position_id LEFT JOIN users u ON u.id = o.user_id WHERE p.department = ? ORDER BY o.id", (dept,)).fetchall():
                    add(f"o:{r['id']}", "o", r["id"], r["full_name"], r["phone"], "", r["active"] and r["uact"] in (None, 1), False, AUD[cat])
        ids = {"m": [], "u": [], "o": []}
        for k in spec["people"]:
            m_ = PKEY.match(k); ids[m_.group(1)].append(int(m_.group(2)))
        if ids["m"]:
            members(f"m.id IN ({','.join(map(str, ids['m']))})", [], "محدَّد بالاسم")
        if ids["u"]:
            for r in d.execute(f"SELECT u.id, u.full_name, u.phone, u.active, l.name AS line_name FROM users u LEFT JOIN lines l ON l.supervisor_id = u.id WHERE u.role IN ('abbot','line_supervisor') AND u.id IN ({','.join(map(str, ids['u']))}) ORDER BY u.id").fetchall():
                add(f"u:{r['id']}", "u", r["id"], r["full_name"], r["phone"], r["line_name"], r["active"], False, "محدَّد بالاسم")
        if ids["o"]:
            for r in d.execute(f"SELECT o.id, o.full_name, o.phone, o.active, u.active AS uact FROM officials o LEFT JOIN users u ON u.id = o.user_id WHERE o.id IN ({','.join(map(str, ids['o']))}) ORDER BY o.id").fetchall():
                add(f"o:{r['id']}", "o", r["id"], r["full_name"], r["phone"], "", r["active"] and r["uact"] in (None, 1), False, "محدَّد بالاسم")
        elig, excl, seen = [], [], set()
        for p in people.values():
            reason = "inactive" if not p["active"] else "no_phone" if not p["phone"] else "no_consent" if not p["consent"] else None
            if not reason:
                ph = re.sub(r"\D", "", p["phone"])[-9:]      # الرقم نفسه لشخصين (عضو وموظف مثلاً) يصله مرة واحدة فقط
                if ph in seen:
                    reason = "duplicate_phone"
                seen.add(ph)
            if reason:
                excl.append({**p, "reason": reason})
            else:
                elig.append(p)
        return {"eligible": elig, "excluded": excl, "unique": len(people), "raw": raw, "dups": dups[0]}

    def gate_reason(d, c):
        if not c["enabled"]:
            return "الإرسال العام متوقف. فعّله من «الحالة والحدود».", "disabled"
        if not c["bulk_enabled"]:
            return "الإرسال الجماعي متوقف. فعّله بعد نجاح رسالة الاختبار.", "bulk_disabled"
        if not test_ok(d):
            return "لم تنجح رسالة اختبار بعد. أرسل رسالة اختبار واحدة وتأكد من وصولها.", "test_required"
        return None, None

    def capacity(d, c):
        t0 = now()
        sent_d = d.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE sent_ts >= ?", (t0 - 86400,)).fetchone()["n"]
        backlog = d.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE status IN ('pending','processing')").fetchone()["n"]
        return max(0, c["daily_limit"] - sent_d - backlog)

    def bc_args(d, c, data, need_text):
        raw = str(data.get("text") or "")
        text = sms_text(raw, c["max_len"]) if (raw.strip() or need_text) else ""
        return text, spec_from(data)

    def p9(phone):
        return re.sub(r"\D", "", phone or "")[-9:]

    def queued_for(d, pre):
        """ما أُضيف فعلاً بهذه الرسالة اليوم: المفاتيح والأرقام. الرقم نفسه لا تصله الرسالة مرتين ولو اختلف المستلم (عضو ثم موظف مثلاً)."""
        rs = d.execute("SELECT dedupe_key, phone FROM sms_queue WHERE dedupe_key LIKE ?", (pre + "%",)).fetchall()
        return {r["dedupe_key"] for r in rs}, {p9(r["phone"]) for r in rs}

    def spec_view(spec):
        return {"audiences": spec["audiences"], "lines": len(spec["line_ids"]), "people": len(spec["people"])}

    @app.get("/api/sms/broadcast/people")
    @A.abbot_required
    @guard
    def api_sms_broadcast_people():
        """بحث بالاسم لاختيار أشخاص بعينهم (أعضاء، حسابات، مسؤولون). لا أرقام كاملة: مقنَّعة فقط، ويُبيَّن هل لهم موافقة SMS."""
        q = (request.args.get("q") or "").strip()
        if len(q) < 2:
            return jsonify({"ok": True, "items": []})
        d = db(); nq = "%" + A.norm_name(q).replace("%", "").replace("_", "") + "%"; lq = "%" + q.replace("%", "").replace("_", "").lower() + "%"
        out = []
        for r in d.execute("SELECT m.id, m.full_name, m.phone, m.active, m.sms_consent, l.name AS ln FROM members m JOIN lines l ON l.id = m.line_id WHERE m.name_norm LIKE ? ORDER BY m.full_name LIMIT 15", (nq,)).fetchall():
            out.append({"key": f"m:{r['id']}", "name": r["full_name"], "type": "عضو", "line": r["ln"], "phone": mask(r["phone"]) if r["phone"] else "", "active": bool(r["active"]), "consent": bool(r["sms_consent"])})
        for r in d.execute("SELECT u.id, u.full_name, u.phone, u.active, u.role, l.name AS ln FROM users u LEFT JOIN lines l ON l.supervisor_id = u.id WHERE u.role IN ('abbot','line_supervisor') AND lower(u.full_name) LIKE ? ORDER BY u.full_name LIMIT 10", (lq,)).fetchall():
            out.append({"key": f"u:{r['id']}", "name": r["full_name"], "type": "مدير" if r["role"] == "abbot" else "مشرف خط", "line": r["ln"] or "", "phone": mask(r["phone"]) if r["phone"] else "", "active": bool(r["active"]), "consent": staff_ok(d, "user", r["id"], r["phone"])})
        for r in d.execute("SELECT o.id, o.full_name, o.phone, o.active FROM officials o WHERE lower(o.full_name) LIKE ? ORDER BY o.full_name LIMIT 10", (lq,)).fetchall():
            out.append({"key": f"o:{r['id']}", "name": r["full_name"], "type": "مسؤول", "line": "", "phone": mask(r["phone"]) if r["phone"] else "", "active": bool(r["active"]), "consent": staff_ok(d, "official", r["id"], r["phone"])})
        return jsonify({"ok": True, "items": out})

    @app.post("/api/sms/broadcast/preview")
    @A.abbot_required
    @guard
    def api_sms_broadcast_preview():
        """معاينة دون أي كتابة: المستلمون بأسمائهم (أرقام مقنَّعة) وأعدادهم والمستبعَدون وأسبابهم وسبب المنع إن وُجد."""
        d = db(); c = cfg(d)
        text, spec = bc_args(d, c, A.body(), False)
        rs = resolve(d, spec); rows = rs["eligible"]
        considered = rs["unique"]
        active = considered - sum(1 for p in rs["excluded"] if p["reason"] == "inactive")
        with_phone = active - sum(1 for p in rs["excluded"] if p["reason"] == "no_phone")
        already = 0
        if text and rows:
            pre = f"bc:{bid_for(text)}:"
            have, hph = queued_for(d, pre)
            already = sum(1 for r in rows if f"{pre}{r['key']}" in have or p9(r["phone"]) in hph)
        reason, code = gate_reason(d, c)
        cap = capacity(d, c)
        new = len(rows) - already
        if not reason:
            if not text:
                reason, code = "اكتب نص الرسالة أولاً.", "text_required"
            elif not rows:
                reason, code = "لا يوجد مستلمون مؤهَّلون (فعّال + رقم + موافقة SMS).", "no_recipients"
            elif new == 0:
                reason, code = "أُضيفت هذه الرسالة لكل المستهدفين اليوم؛ لا جديد.", "already_queued"
            elif len(rows) > MAX_BULK:
                reason, code = f"عدد المستهدفين {len(rows)} يتجاوز {MAX_BULK} في الرسالة الواحدة. قلّل الاختيار.", "over_limit"
            elif new > cap:
                reason, code = f"يتجاوز السعة المتاحة اليوم ({cap}) حسب الحد اليومي والطابور الحالي. قلّل الاختيار أو انتظر.", "over_capacity"
        seg = 0 if not text else (1 if len(text) <= 70 else -(-len(text) // 67))
        by_reason = {k: sum(1 for p in rs["excluded"] if p["reason"] == k) for k in REASON}
        return jsonify({"ok": True, "targets": len(rows), "new": new, "already_queued": already, "active_members": active, "with_phone": with_phone,
                        "excluded_no_phone": active - with_phone, "excluded_no_consent": with_phone - len(rows),
                        "unique_people": considered, "duplicates_merged": rs["dups"], "by_audience": rs["raw"], "excluded_by_reason": by_reason, "spec": spec_view(spec),
                        "can_send": reason is None, "blocked_reason": reason, "blocked_code": code, "capacity": cap, "chars": len(text), "segments_each": seg,
                        "hours_estimate": -(-new // max(1, c["hourly_limit"])) if new else 0, "max_len": c["max_len"],
                        "sample": [{"key": r["key"], "name": r["name"], "phone": mask(r["phone"]), "line": r["line"], "cats": r["cats"]} for r in rows[:MAX_SHOWN]],
                        "excluded": [{"key": r["key"], "name": r["name"], "line": r["line"], "cats": r["cats"], "reason": r["reason"],
                                      "reason_label": REASON[r["reason"]]} for r in rs["excluded"][:MAX_SHOWN]]})

    @app.post("/api/sms/broadcast")
    @A.abbot_required
    @guard
    def api_sms_broadcast_send():
        """يضيف الرسالة الجماعية إلى الطابور فقط (pending). الإرسال الفعلي يتم من الهاتف بحدود الدفعة والساعة واليوم، وتُفحص الموافقة لحظة السحب."""
        d = db(); c = cfg(d)
        reason, code = gate_reason(d, c)
        if reason:
            raise ApiError(reason, 409, code=code)
        data = A.body()
        text, spec = bc_args(d, c, data, True)
        rows = resolve(d, spec)["eligible"]
        if not rows:
            raise ApiError("لا يوجد مستلمون مؤهَّلون (فعّال + رقم + موافقة SMS).", 400, code="no_recipients")
        if data.get("expected") is not None and A.to_int(data["expected"], "العدد المتوقع", 0, 10**9) != len(rows):
            raise ApiError(f"تغيّر عدد المستلمين منذ المعاينة ({len(rows)} الآن). أعد المعاينة.", 409, code="recipients_changed")
        if len(rows) > MAX_BULK:
            raise ApiError(f"عدد المستهدفين {len(rows)} يتجاوز {MAX_BULK} في الرسالة الواحدة. قلّل الاختيار.", 409, code="over_limit")
        bid = bid_for(text); pre = f"bc:{bid}:"
        have, hph = queued_for(d, pre)
        new = [r for r in rows if f"{pre}{r['key']}" not in have and p9(r["phone"]) not in hph]
        cap = capacity(d, c)
        if new and len(new) > cap:
            raise ApiError(f"عدد الجديد {len(new)} يتجاوز السعة المتاحة اليوم ({cap}) حسب الحد اليومي والطابور الحالي.", 409, code="over_capacity", capacity=cap)
        queued = dup = 0
        with tx() as t:
            skip = {m["key"] for m in rows} - {m["key"] for m in new}
            dup += len(skip)
            for m in rows:
                if m["key"] in skip:
                    continue
                body = sms_text(A.wa_text(text, m["name"]), c["max_len"])
                member = m["kind"] == "m"
                cur = t.execute("INSERT INTO sms_queue(dedupe_key, kind, phone, body, member_id, recipient_type, recipient_id, status, created_at, created_by, gateway_id) "
                                "VALUES (?, 'announcement', ?, ?, ?, ?, ?, 'pending', ?, ?, ?) ON CONFLICT(dedupe_key) DO NOTHING",
                                (f"{pre}{m['key']}", m["phone"], body, m["id"] if member else None, None if member else ("user" if m["kind"] == "u" else "official"),
                                 None if member else m["id"], A.now_iso(), g.user["id"], "deir-" + secrets.token_hex(10)))
                if cur.rowcount == 1:
                    queued += 1
                else:
                    dup += 1
            A.audit("sms.broadcast", "sms_broadcast", bid, {"targets": len(rows), "queued": queued, "duplicates_skipped": dup, **spec_view(spec)})
            log(t, "info", "broadcast_queued", None, None, f"{bid} queued={queued} dup={dup}")
        return jsonify({"ok": True, "bid": bid, "targets": len(rows), "queued": queued, "duplicates_skipped": dup}), 201

    # ------------------------------------------------------------ موافقات الموظفين (مشرف الدير فقط)
    def staff_list(d):
        cm = {(r["subject_type"], r["subject_id"]): r for r in d.execute(
            "SELECT c.*, g.full_name AS granted_name, v.full_name AS revoked_name FROM staff_sms_consent c LEFT JOIN users g ON g.id = c.granted_by LEFT JOIN users v ON v.id = c.revoked_by").fetchall()}
        out = []

        def item(typ, sid, name, phone, active, cats, line):
            row = cm.get((typ, sid)); ok = consent_valid(row, phone)
            state = "granted" if ok else ("stale" if row and row["consent"] == 1 else "revoked" if row and row["revoked_at"] else "none")
            out.append({"key": f"{'u' if typ == 'user' else 'o'}:{sid}", "type": typ, "id": sid, "name": name, "cats": cats, "line": line or "", "phone": mask(phone) if phone else "",
                        "has_phone": bool(phone), "active": bool(active), "consent": ok, "state": state,
                        "eligible": bool(ok and active and phone), "granted_at": row["granted_at"] if row else None, "granted_by": row["granted_name"] if row else None,
                        "source": SRC.get(row["source"], row["source"]) if row and row["source"] else None, "attested": bool(row and row["attested"]),
                        "revoked_at": row["revoked_at"] if row else None, "revoked_by": row["revoked_name"] if row else None})
        for r in d.execute("SELECT u.id, u.full_name, u.phone, u.active, u.role, l.name AS ln FROM users u LEFT JOIN lines l ON l.supervisor_id = u.id WHERE u.role IN ('abbot','line_supervisor') ORDER BY u.role, u.full_name").fetchall():
            item("user", r["id"], r["full_name"], r["phone"], r["active"], ["المدراء" if r["role"] == "abbot" else "مشرفو الخطوط"], r["ln"])
        depts = {}
        for r in d.execute("SELECT DISTINCT op.official_id, p.department FROM official_positions op JOIN org_positions p ON p.id = op.position_id WHERE p.department IN ('general','advisory')").fetchall():
            depts.setdefault(r["official_id"], set()).add(r["department"])
        for r in d.execute("SELECT o.id, o.full_name, o.phone, o.active, u.active AS uact FROM officials o LEFT JOIN users u ON u.id = o.user_id ORDER BY o.full_name").fetchall():
            if r["id"] in depts:
                item("official", r["id"], r["full_name"], r["phone"], bool(r["active"]) and r["uact"] in (None, 1), [STAFF_DEPT[k] for k in ("general", "advisory") if k in depts[r["id"]]], "")
        return out

    @app.get("/api/sms/staff")
    @A.abbot_required
    @guard
    def api_sms_staff_list():
        d = db(); items = staff_list(d)
        q = (request.args.get("q") or "").strip().lower()
        if q:
            items = [x for x in items if q in x["name"].lower() or any(q in c for c in x["cats"])]
        return jsonify({"ok": True, "items": items, "sources": SRC, "total": len(items), "granted": sum(1 for x in items if x["consent"]),
                        "eligible": sum(1 for x in items if x["eligible"])})

    def staff_subject(d, typ, sid):
        """الموظف المستحق للموافقة فقط: مدير/مشرف خط، أو مسؤول بمنصب في إدارة الدير أو لجنة الدير."""
        if typ not in ("user", "official"):
            raise ApiError("نوع غير صالح", 400)
        for x in staff_list(d):
            if x["type"] == typ and x["id"] == sid:
                return x
        raise ApiError("الموظف غير موجود ضمن الفئات المؤهَّلة (مدير، مشرف خط، إدارة الدير، لجنة الدير)", 404)

    REVOKE_SRC = set(SRC) | {"admin_panel", "phone_changed"}

    def revoke_in_tx(t, typ, sid, who, source, note=""):
        """يلغي موافقة سارية ويحفظ التاريخ ويوقف المعلّق. يعيد (changed, cancelled, in_flight)."""
        ts = A.now_iso()
        cur = t.execute("SELECT consent, phone FROM staff_sms_consent WHERE subject_type = ? AND subject_id = ?", (typ, sid)).fetchone()
        if not cur or cur["consent"] != 1:
            return False, 0, 0
        t.execute("UPDATE staff_sms_consent SET consent = 0, revoked_at = ?, revoked_by = ?, updated_at = ? WHERE subject_type = ? AND subject_id = ?", (ts, who, ts, typ, sid))
        t.execute("INSERT INTO staff_sms_consent_log(subject_type, subject_id, action, at, by_user, source, attested, phone, note) VALUES (?,?, 'revoke', ?,?,?,0,?,?)",
                  (typ, sid, ts, who, source, cur["phone"], note[:200]))
        # الرسائل المعلّقة التي لم تُسحب بعد لا تخرج أبداً
        cancelled = t.execute("UPDATE sms_queue SET status = 'failed', error_code = 'consent_withdrawn', error_msg = ?, finished_at = ? WHERE recipient_type = ? AND recipient_id = ? AND status = 'pending'",
                              ("سُحبت موافقة SMS", ts, typ, sid)).rowcount
        flight = t.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE recipient_type = ? AND recipient_id = ? AND status = 'processing'", (typ, sid)).fetchone()["n"]
        log(t, "info", "staff_consent_revoked", None, None, f"{typ}:{sid} src={source} cancelled={cancelled} in_flight={flight}")
        return True, cancelled, flight

    def on_staff_phone_change(typ, sid, new_phone):
        """يُستدعى بعد حفظ تغيير رقم موظف: الموافقة كانت على الرقم القديم، فتُلغى نهائياً (لا تعود لو أُعيد الرقم القديم). لا تكسر شيئاً إن لم تُرحَّل القاعدة."""
        try:
            with tx() as t:
                t.lock("sms_claim")
                row = t.execute("SELECT consent, phone FROM staff_sms_consent WHERE subject_type = ? AND subject_id = ?", (typ, sid)).fetchone()
                if row and row["consent"] == 1 and row["phone"] != new_phone:
                    revoke_in_tx(t, typ, sid, g.user["id"] if getattr(g, "user", None) else None, "phone_changed", "تغيّر رقم الموظف")
                    A.audit("sms.staff_consent_revoke", "staff_sms_consent", f"{typ}:{sid}", {"reason": "phone_changed"})
        except Exception as e:   # noqa: BLE001 — جدول غير مرحَّل أو خطأ عابر: فحص الرقم لحظة السحب يبقى خط الدفاع
            app.logger.warning("staff consent phone-change check skipped: %s", e)
    A.sms_staff_phone_changed = on_staff_phone_change

    @app.post("/api/sms/staff/<typ>/<int:sid>/consent")
    @A.abbot_required
    @guard
    def api_sms_staff_consent(typ, sid):
        """يسجّل مشرف الدير موافقة موظف أو إلغاءها نيابةً عنه. المنح يتطلب إقرار أخذ الموافقة ومصدراً؛ والإلغاء لا يحذف شيئاً."""
        data = A.body(); who = g.user["id"]; ts = A.now_iso()
        want = data.get("consent")
        if want not in (True, False, 1, 0) or isinstance(want, float):
            raise ApiError("حدّد consent: true أو false", 400)
        src = str(data.get("source") or "")
        if want:
            if src not in SRC:
                raise ApiError("اختر مصدر الموافقة (مباشرة، مكالمة، كتابياً، رسالة)", 400, code="source_required")
            if data.get("attested") is not True:
                raise ApiError("يجب الإقرار بأن الموافقة أُخذت من الشخص نفسه.", 400, code="attestation_required")
        cancelled = flight = 0
        with tx() as t:
            t.lock("sms_claim")                      # يتسلسل مع سحب الهاتف: لا يُسحب شيء بين فحص الموافقة وإلغائها
            x = staff_subject(t, typ, sid)
            if want:
                phone = (t.execute("SELECT phone FROM " + ("users" if typ == "user" else "officials") + " WHERE id = ?", (sid,)).fetchone() or {})["phone"]
                if not phone:
                    raise ApiError("لا يمكن تسجيل الموافقة: لا رقم جوال لهذا الموظف.", 400, code="no_phone")
                if not x["active"]:
                    raise ApiError("الموظف غير فعّال.", 400, code="inactive")
                if x["consent"]:
                    return jsonify({"ok": True, "changed": False, "item": x})
                note = str(data.get("note") or "")[:200]
                t.execute("INSERT INTO staff_sms_consent(subject_type, subject_id, consent, phone, granted_at, granted_by, source, attested, revoked_at, revoked_by, updated_at) "
                          "VALUES (?,?,1,?,?,?,?,1,NULL,NULL,?) ON CONFLICT(subject_type, subject_id) DO UPDATE SET consent = 1, phone = excluded.phone, granted_at = excluded.granted_at, "
                          "granted_by = excluded.granted_by, source = excluded.source, attested = 1, revoked_at = NULL, revoked_by = NULL, updated_at = excluded.updated_at",
                          (typ, sid, phone, ts, who, src, ts))
                t.execute("INSERT INTO staff_sms_consent_log(subject_type, subject_id, action, at, by_user, source, attested, phone, note) VALUES (?,?, 'grant', ?,?,?,1,?,?)", (typ, sid, ts, who, src, phone, note))
                A.audit("sms.staff_consent_grant", "staff_sms_consent", f"{typ}:{sid}", {"source": src})
            else:
                rsrc = src if src in REVOKE_SRC else "admin_panel"
                changed, cancelled, flight = revoke_in_tx(t, typ, sid, who, rsrc, str(data.get("note") or ""))
                if not changed:
                    return jsonify({"ok": True, "changed": False, "item": x})
                A.audit("sms.staff_consent_revoke", "staff_sms_consent", f"{typ}:{sid}", {"cancelled_pending": cancelled, "in_flight": flight})
        return jsonify({"ok": True, "changed": True, "cancelled_pending": cancelled, "in_flight": flight, "item": staff_subject(db(), typ, sid)})

    @app.get("/api/sms/staff/<typ>/<int:sid>/history")
    @A.abbot_required
    @guard
    def api_sms_staff_history(typ, sid):
        d = db(); staff_subject(d, typ, sid)
        rows = d.execute("SELECT l.id, l.action, l.at, l.source, l.attested, l.note, u.full_name AS by_name FROM staff_sms_consent_log l LEFT JOIN users u ON u.id = l.by_user "
                         "WHERE l.subject_type = ? AND l.subject_id = ? ORDER BY l.id DESC LIMIT 100", (typ, sid)).fetchall()
        return jsonify({"ok": True, "items": [{"id": r["id"], "action": r["action"], "at": r["at"], "by": r["by_name"], "source": SRC.get(r["source"], r["source"]), "attested": bool(r["attested"]), "note": r["note"]} for r in rows]})

    def bc_summary(rows):
        out = {"pending": 0, "processing": 0, "sent": 0, "failed": 0}
        errs = {}
        for r in rows:
            out[r["status"]] += 1
            if r["status"] == "failed" and r["error_code"]:
                errs[r["error_code"]] = errs.get(r["error_code"], 0) + 1
        return out, errs

    def recent_broadcasts(d):
        groups = {}
        for r in d.execute("SELECT dedupe_key, status, error_code, body, created_at FROM sms_queue WHERE dedupe_key LIKE 'bc:%' ORDER BY id DESC LIMIT 1500").fetchall():
            bid = r["dedupe_key"].split(":")[1]
            gp = groups.setdefault(bid, {"rows": [], "body": r["body"], "created_at": r["created_at"]})
            gp["rows"].append(r)
        out = []
        for bid, gp in list(groups.items())[:5]:
            counts, errs = bc_summary(gp["rows"])
            out.append({"bid": bid, "total": len(gp["rows"]), "counts": counts, "errors": errs, "preview": gp["body"][:40], "created_at": gp["created_at"]})
        return out

    @app.get("/api/sms/broadcast/<bid>")
    @A.abbot_required
    @guard
    def api_sms_broadcast_status(bid):
        if not BID_RE.match(bid):
            raise ApiError("معرّف غير صالح", 400)
        rows = db().execute("SELECT status, error_code FROM sms_queue WHERE dedupe_key LIKE ?", (f"bc:{bid}:%",)).fetchall()
        if not rows:
            raise ApiError("غير موجودة", 404)
        counts, errs = bc_summary(rows)
        return jsonify({"bid": bid, "total": len(rows), "counts": counts, "errors": errs})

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
