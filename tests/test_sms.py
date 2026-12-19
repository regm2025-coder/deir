import hashlib, io, os, pathlib, sys, tempfile, time, unittest

TMP = tempfile.mkdtemp()
os.environ["DEIR_DATA_DIR"] = TMP
os.environ["DEIR_BACKUP_EVERY_HOURS"] = "0"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A  # noqa: E402
from PIL import Image  # noqa: E402

_PH = [770100000]
def next_phone():
    _PH[0] += 1
    return str(_PH[0])


class C:
    def __init__(self):
        self.c = A.app.test_client(); self.csrf = self.c.get("/api/session").json["csrf"]
    def r(self, m, u, **kw): return getattr(self.c, m)(u, headers={"X-CSRF-Token": self.csrf}, **kw)
    def post(self, u, js=None, **kw): return self.r("post", u, **kw) if "data" in kw else self.r("post", u, json=js if js is not None else {}, **kw)
    def put(self, u, js): return self.r("put", u, json=js)
    def get(self, u): return self.c.get(u)
    def login(self, p, pw):
        x = self.post("/api/login", {"phone": p, "password": pw}); self.csrf = x.json.get("csrf", self.csrf); return x


class Dev:
    """جهاز: لا جلسة ولا CSRF، رمز Bearer فقط."""
    def __init__(self, token):
        self.c = A.app.test_client(); self.t = token
    def h(self): return {"Authorization": "Bearer " + self.t}
    def post(self, u, js=None): return self.c.post("/api/sms/device/" + u, json=js if js is not None else {}, headers=self.h())
    def get(self, u): return self.c.get("/api/sms/device/" + u, headers=self.h())


def png():
    b = io.BytesIO(); Image.new("RGB", (200, 260), (190, 150, 60)).save(b, "PNG"); b.seek(0); return b


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # قاعدة خاصة بهذا الملف: `unittest discover` يشغّل كل الاختبارات في عملية واحدة بتطبيق واحد، فلا نلوّث غيرنا ولا نتأثر بهم
        cls._old_db = A.DB_PATH; A.DB_PATH = pathlib.Path(tempfile.mkdtemp()) / "deir.db"
        A.init_db()
        cls.ab = C(); cls.ab.post("/api/setup", {"username": "abbot", "password": "Abbot#Pass1", "full_name": "مشرف الدير"}); cls.ab.login("abbot", "Abbot#Pass1")
        r = cls.ab.post("/api/supervisors", {"phone": "771600001", "password": "Temp#Pass12", "full_name": "مشرف", "line_name": "خط س", "region": "م"}); assert r.status_code == 201, r.json
        cls.sup = C(); cls.sup.login("771600001", "Temp#Pass12"); cls.sup.post("/api/password", {"old_password": "Temp#Pass12", "new_password": "New#Pass1234"})
        cls.con = A.connect()

    @classmethod
    def tearDownClass(cls):
        cls.con.close(); A.DB_PATH = cls._old_db

    def reset_queue(self):
        self.con.execute("DELETE FROM sms_queue"); self.con.execute("DELETE FROM sms_log")

    def settings(self, **kw):
        r = self.ab.post("/api/sms/settings", kw); self.assertEqual(r.status_code, 200, r.json); return r

    def status(self): return self.ab.get("/api/sms/status").json

    def enqueue_raw(self, phone, text="نص", kind="manual", key=None, **kw):
        import secrets
        qid = self.con.execute("INSERT INTO sms_queue(dedupe_key, kind, phone, body, status, created_at, gateway_id) VALUES (?,?,?,?, 'pending', ?, ?)",
                               (key or "k:" + secrets.token_hex(6), kind, phone, text, A.now_iso(), "deir-" + secrets.token_hex(8))).lastrowid
        return qid

    # ---------------------------------------------------------------- ترتيب مهم: الأجهزة ثم الاختبار ثم الجماعي
    def test_01_device_token_lifecycle_and_storage(self):
        self.assertEqual(self.ab.post("/api/sms/devices", {"name": ""}).status_code, 400)
        r = self.ab.post("/api/sms/devices", {"name": "هاتف المكتب"}); self.assertEqual(r.status_code, 201, r.json)
        tok = r.json["token"]; T.tok, T.did = tok, r.json["id"]
        self.assertTrue(tok.startswith("dsms_") and len(tok) > 40)
        row = self.con.execute("SELECT token_hash FROM sms_devices WHERE id = ?", (T.did,)).fetchone()
        self.assertEqual(row["token_hash"], hashlib.sha256(tok.encode()).hexdigest())      # مُجزَّأ فقط
        dump = " ".join(str(tuple(x)) for x in self.con.execute("SELECT * FROM sms_devices").fetchall())
        self.assertNotIn(tok, dump)
        self.assertNotIn(tok, str(self.status()))                                          # لا يظهر في الواجهة بعد الإنشاء
        self.assertEqual(Dev(tok).get("ping").status_code, 200)
        self.assertTrue(self.status()["devices"][0]["online"])

    def test_02_auth_boundaries(self):
        for h in ({}, {"Authorization": "Bearer "}, {"Authorization": "Bearer wrong-token-wrong-token-wrong"}, {"Authorization": "Basic " + T.tok}):
            r = A.app.test_client().get("/api/sms/device/ping", headers=h); self.assertEqual(r.status_code, 401, h)
        r = A.app.test_client().post("/api/sms/device/claim", json={}); self.assertEqual(r.status_code, 401)
        # الرمز لا يفتح أي نقطة إدارية، وجلسة المشرف لا تعمل كرمز جهاز
        self.assertEqual(A.app.test_client().get("/api/sms/status", headers={"Authorization": "Bearer " + T.tok}).status_code, 401)
        self.assertEqual(A.app.test_client().get("/api/members", headers={"Authorization": "Bearer " + T.tok}).status_code, 401)
        self.assertEqual(self.ab.c.get("/api/sms/device/ping").status_code, 401)
        # الجهاز لا يحتاج CSRF ولا يضع كوكي جلسة
        r = A.app.test_client().post("/api/sms/device/claim", json={}, headers={"Authorization": "Bearer " + T.tok}); self.assertEqual(r.status_code, 200)
        self.assertNotIn("Set-Cookie", r.headers)
        # بينما بقية الواجهة ما زالت تتطلب CSRF
        self.assertEqual(self.ab.c.post("/api/sms/settings", json={"enabled": 1}).status_code, 403)

    def test_03_admin_only(self):
        for m, u in (("get", "/api/sms/status"), ("post", "/api/sms/devices"), ("post", "/api/sms/test"), ("post", "/api/sms/settings"), ("post", "/api/sms/queue/1/retry")):
            self.assertEqual(getattr(self.sup, "get" if m == "get" else "post")(u).status_code if m == "get" else self.sup.post(u, {}).status_code, 403, u)
            an = C()   # زائر بجلسة وCSRF صالحين لكن غير مسجَّل
            self.assertEqual((an.get(u) if m == "get" else an.post(u, {})).status_code, 401, u)

    def test_04_disabled_by_default_and_test_flow_required(self):
        self.reset_queue()
        c = self.status()["config"]; self.assertEqual((c["enabled"], c["bulk_enabled"]), (0, 0))
        self.enqueue_raw("967771111111")
        r = Dev(T.tok).post("claim"); self.assertTrue(r.json["paused"]); self.assertEqual(r.json["messages"], [])      # متوقف ⇒ لا يخرج شيء
        self.assertEqual(self.ab.post("/api/sms/test", {"phone": "771234567"}).status_code, 409)                         # الاختبار يتطلب التفعيل
        self.assertEqual(self.ab.post("/api/sms/settings", {"bulk_enabled": 1}).status_code, 409)                        # الجماعي مرفوض
        self.settings(enabled=1)
        self.assertEqual(self.ab.post("/api/sms/settings", {"bulk_enabled": 1}).json.get("code"), "test_required")
        self.assertEqual(self.ab.post("/api/sms/test", {"phone": "12"}).status_code, 400)
        self.assertEqual(self.ab.post("/api/sms/test", {"phone": "771234567", "text": "x" * 500}).status_code, 400)
        self.reset_queue()
        r = self.ab.post("/api/sms/test", {"phone": "0771234567"}); self.assertEqual(r.status_code, 201, r.json); qid = r.json["id"]
        row = self.con.execute("SELECT phone, status, kind FROM sms_queue WHERE id = ?", (qid,)).fetchone()
        self.assertEqual((row["phone"], row["status"], row["kind"]), ("967771234567", "pending", "test"))
        d = Dev(T.tok); cl = d.post("claim").json
        self.assertEqual(len(cl["messages"]), 1); m = cl["messages"][0]
        self.assertEqual((m["to"], m["resume"], m["attempt"]), ("+967771234567", False, 1)); self.assertTrue(m["ref"].startswith("deir-"))
        # الجماعي ما زال مرفوضاً حتى تُؤكَّد رسالة الاختبار
        self.assertEqual(self.ab.post("/api/sms/settings", {"bulk_enabled": 1}).status_code, 409)
        self.assertEqual(d.post("result", {"id": qid, "claim_id": m["claim_id"], "outcome": "sent"}).json["status"], "sent")
        self.settings(bulk_enabled=1)
        self.assertEqual(self.status()["config"]["bulk_enabled"], 1)
        self.settings(enabled=0)                                                    # إيقاف الإرسال يوقف الجماعي أيضاً
        self.assertEqual(self.status()["config"]["bulk_enabled"], 0)
        self.settings(enabled=1)

    def test_05_claim_marks_processing_once_and_resumes_own(self):
        self.reset_queue(); self.settings(enabled=1)
        a = self.enqueue_raw("967771000001"); b = self.enqueue_raw("967771000002")
        d = Dev(T.tok)
        c1 = d.post("claim").json["messages"]; self.assertEqual([m["id"] for m in c1], [a, b])
        self.assertTrue(all(m["attempt"] == 1 and not m["resume"] for m in c1))
        st = {r["id"]: r["status"] for r in self.con.execute("SELECT id, status FROM sms_queue").fetchall()}; self.assertEqual(set(st.values()), {"processing"})
        # ضاع ردّ الشبكة: الطلب التالي يعيد نفس الرسائل بنفس الحجز كـ resume (لا رسالة جديدة ولا حجز ثانٍ)
        c2 = d.post("claim").json["messages"]
        self.assertEqual([(m["id"], m["claim_id"], m["resume"], m["attempt"]) for m in c2], [(m["id"], m["claim_id"], True, 1) for m in c1])
        # جهاز آخر لا يرى المحجوز
        r = self.ab.post("/api/sms/devices", {"name": "ثانٍ"}); d2 = Dev(r.json["token"])
        self.assertEqual(d2.post("claim").json["messages"], [])
        self.assertEqual(d2.post("result", {"id": a, "claim_id": c1[0]["claim_id"], "outcome": "sent"}).status_code, 404)    # ليست له
        self.ab.post(f"/api/sms/devices/{r.json['id']}/revoke")
        self.assertEqual(d2.get("ping").status_code, 401)                                                                      # الرمز الملغى مرفوض

    def test_06_result_idempotent_and_state_machine(self):
        self.reset_queue(); self.settings(enabled=1)
        q = self.enqueue_raw("967771000003"); d = Dev(T.tok)
        m = d.post("claim").json["messages"][0]; body = {"id": q, "claim_id": m["claim_id"], "outcome": "sent"}
        self.assertEqual(d.post("result", {**body, "claim_id": "bad"}).status_code, 409)       # حجز خاطئ
        self.assertEqual(d.post("result", {**body, "outcome": "boom"}).status_code, 400)
        self.assertEqual(d.post("result", {"id": "x", "outcome": "sent"}).status_code, 400)
        self.assertEqual(d.post("result", {**body, "id": 99999999}).status_code, 404)
        r1 = d.post("result", body); r2 = d.post("result", body)
        self.assertEqual((r1.status_code, r1.json["status"]), (200, "sent")); self.assertTrue(r2.json["duplicate"])
        self.assertEqual(d.post("result", {**body, "outcome": "failed"}).status_code, 409)     # لا تراجع عن «sent»
        self.assertEqual(d.post("result", {**body, "outcome": "retry"}).status_code, 409)
        row = self.con.execute("SELECT status, sent_ts, error_code FROM sms_queue WHERE id = ?", (q,)).fetchone(); self.assertEqual(row["status"], "sent"); self.assertTrue(row["sent_ts"])
        self.assertEqual(d.post("claim").json["messages"], [])                                  # المُرسَلة لا تُسحب ثانية

    def test_07_retry_only_when_safe_and_max_attempts(self):
        self.reset_queue(); self.settings(enabled=1)
        q = self.enqueue_raw("967771000004"); d = Dev(T.tok)
        for attempt in (1, 2):
            m = d.post("claim").json["messages"][0]; self.assertEqual(m["attempt"], attempt)
            r = d.post("result", {"id": q, "claim_id": m["claim_id"], "outcome": "retry", "error_code": "gateway_down"}); self.assertEqual(r.json["status"], "pending")
            self.assertEqual(d.post("result", {"id": q, "claim_id": m["claim_id"], "outcome": "retry"}).json["duplicate"], True)
            self.assertEqual(d.post("claim").json["messages"], [])                              # التراجع الزمني: لا تُسحب فوراً
            self.con.execute("UPDATE sms_queue SET next_attempt_at = 0 WHERE id = ?", (q,))
        m = d.post("claim").json["messages"][0]; self.assertEqual(m["attempt"], 3)
        r = d.post("result", {"id": q, "claim_id": m["claim_id"], "outcome": "retry", "error_code": "gateway_down"}); self.assertEqual(r.json["status"], "failed")
        row = self.con.execute("SELECT status, error_code, needs_review FROM sms_queue WHERE id = ?", (q,)).fetchone()
        self.assertEqual((row["status"], row["error_code"], row["needs_review"]), ("failed", "max_attempts", 0))

    def test_08_expired_lease_never_auto_resends(self):
        self.reset_queue(); self.settings(enabled=1)
        q = self.enqueue_raw("967771000005"); d = Dev(T.tok)
        m = d.post("claim").json["messages"][0]
        self.con.execute("UPDATE sms_queue SET lease_until = 1 WHERE id = ?", (q,))             # انتهت المهلة والنتيجة مجهولة
        self.assertEqual(d.post("claim").json["messages"], [])                                  # لا إعادة إرسال تلقائية
        row = self.con.execute("SELECT status, needs_review, error_code FROM sms_queue WHERE id = ?", (q,)).fetchone()
        self.assertEqual((row["status"], row["needs_review"], row["error_code"]), ("failed", 1, "lease_expired"))
        # إعادة يدوية: تتطلب تأكيد خطر التكرار صراحةً
        r = self.ab.post(f"/api/sms/queue/{q}/retry"); self.assertEqual((r.status_code, r.json["code"]), (409, "duplicate_risk"))
        # الهاتف أبلغ لاحقاً بالحقيقة (وصلت): تُصحَّح الحالة ولا حاجة لإعادة
        self.assertEqual(d.post("result", {"id": q, "claim_id": m["claim_id"], "outcome": "sent"}).json["status"], "sent")
        self.assertEqual(self.con.execute("SELECT needs_review FROM sms_queue WHERE id = ?", (q,)).fetchone()["needs_review"], 0)
        # حالة مجهولة أخرى ثم إعادة مؤكدة ⇒ معرّف بوابة جديد
        q2 = self.enqueue_raw("967771000006"); m2 = d.post("claim").json["messages"][0]
        old_ref = m2["ref"]
        d.post("result", {"id": q2, "claim_id": m2["claim_id"], "outcome": "failed", "error_code": "unknown_outcome"})
        self.assertEqual(self.con.execute("SELECT needs_review FROM sms_queue WHERE id = ?", (q2,)).fetchone()["needs_review"], 1)
        self.assertEqual(self.ab.post(f"/api/sms/queue/{q2}/retry", {"confirm_duplicate_risk": True}).status_code, 200)
        m3 = d.post("claim").json["messages"][0]; self.assertEqual(m3["id"], q2); self.assertNotEqual(m3["ref"], old_ref); self.assertEqual(m3["attempt"], 1)

    def test_09_rate_limits(self):
        self.reset_queue(); self.settings(enabled=1, hourly_limit=4, daily_limit=6, per_phone_daily=2, batch_max=3)
        d = Dev(T.tok)
        ids = [self.enqueue_raw("96777200%04d" % i) for i in range(8)]
        c1 = d.post("claim").json["messages"]; self.assertEqual(len(c1), 3)                    # حد الدفعة
        for m in c1: d.post("result", {"id": m["id"], "claim_id": m["claim_id"], "outcome": "sent"})
        c2 = d.post("claim").json["messages"]; self.assertEqual(len(c2), 1)                    # الحد الساعي 4
        d.post("result", {"id": c2[0]["id"], "claim_id": c2[0]["claim_id"], "outcome": "sent"})
        r = d.post("claim").json; self.assertEqual(r["messages"], []); self.assertTrue(r["limited"]); self.assertGreaterEqual(r["poll_after"], 60)
        self.assertEqual(self.status()["sent_hour"], 4)
        # حد الرقم الواحد: رقم ثالث لنفس المستلم يُرفض
        self.reset_queue(); self.settings(hourly_limit=50, daily_limit=100, per_phone_daily=2)
        for i in range(3): self.enqueue_raw("967773000000")
        got = d.post("claim").json["messages"]; self.assertEqual(len(got), 2)
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE error_code = 'phone_limit'").fetchone()["n"], 1)
        self.settings(batch_max=5)

    def mk_member(self, name, phone, sms=False, wa=False):
        r = self.sup.post("/api/members", data={"full_name": name, "region": "ح", "age": "15", "phone": next_phone(), "photo": (png(), "a.png")}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 201, r.json); mid = r.json["member"]["id"]
        self.con.execute("UPDATE members SET phone = ?, sms_consent = ?, wa_consent = ? WHERE id = ?", (phone, 1 if sms else 0, 1 if wa else 0, mid))
        return mid

    def test_10_dedupe_enqueue_sms_consent_and_bulk_gate(self):
        self.reset_queue()
        self.settings(enabled=1)
        # موافقة SMS مستقلة عن واتساب: (sms فقط) ✓، (واتساب فقط) ✗، (لا شيء) ✗
        m_sms = self.mk_member("مينا جرجس سمعان", "967771500111", sms=True)
        m_both = self.mk_member("بيشوي سمير فهمي", "967771500112", sms=True, wa=True)
        self.mk_member("كيرلس ناجي عادل", "967771500113", wa=True)
        self.mk_member("مرقس فادي ناصر", "967771500114")
        r = self.ab.post("/api/wa/announcements", {"title": "قداس", "event_date": "2026-12-25", "event_time": "07:00", "location": "الكنيسة"}); self.assertEqual(r.status_code, 201, r.json); aid = r.json["id"]
        r = self.ab.post(f"/api/sms/announcements/{aid}/enqueue", {}); self.assertEqual((r.status_code, r.json["code"]), (409, "bulk_disabled"))   # قبل الاختبار والتفعيل
        self.assertEqual(self.sup.post(f"/api/sms/announcements/{aid}/enqueue", {}).status_code, 403)
        q = self.ab.post("/api/sms/test", {"phone": "771234567"}).json["id"]; d = Dev(T.tok)
        m = d.post("claim").json["messages"][0]; d.post("result", {"id": q, "claim_id": m["claim_id"], "outcome": "sent"})
        self.settings(bulk_enabled=1)
        r = self.ab.post(f"/api/sms/announcements/{aid}/enqueue", {}); self.assertEqual((r.status_code, r.json["queued"]), (201, 2))   # موافقو SMS فقط
        r = self.ab.post(f"/api/sms/announcements/{aid}/enqueue", {}); self.assertEqual((r.json["queued"], r.json["duplicates_skipped"]), (0, 2))   # لا تكرار
        rows = self.con.execute("SELECT phone, body, member_id FROM sms_queue WHERE kind = 'announcement' ORDER BY id").fetchall()
        self.assertEqual(sorted(x["phone"] for x in rows), ["967771500111", "967771500112"])
        self.assertTrue(any("مينا" in x["body"] for x in rows)); self.assertNotIn("{الاسم}", " ".join(x["body"] for x in rows))
        self.assertEqual(self.ab.post(f"/api/sms/announcements/{aid}/enqueue", {"text": "ي" * 600}).status_code, 400)
        # سحب الموافقة بعد الجدولة: لا تخرج الرسالة (فحص لحظة السحب) حتى لو لم يُلغها أحد
        self.con.execute("UPDATE members SET sms_consent = 0 WHERE id = ?", (m_sms,))
        got = d.post("claim").json["messages"]
        self.assertEqual([x["to"] for x in got], ["+967771500112"])
        self.assertEqual(self.con.execute("SELECT error_code FROM sms_queue WHERE member_id = ?", (m_sms,)).fetchone()["error_code"], "consent_withdrawn")
        # تعطيل العضو أو تغيير رقمه بعد الجدولة يمنع الإرسال لرقم قديم
        self.con.execute("UPDATE sms_queue SET status = 'pending', claim_id = NULL WHERE member_id = ?", (m_both,))
        self.con.execute("UPDATE members SET phone = '967771599999' WHERE id = ?", (m_both,))
        self.assertEqual(d.post("claim").json["messages"], [])
        self.assertEqual(self.ab.get(f"/api/wa/announcements/{aid}").status_code, 200)          # واتساب الحالي سليم

    def test_10b_member_api_stores_sms_consent_and_withdrawal_cancels_pending(self):
        self.reset_queue(); self.settings(enabled=1)
        r = self.sup.post("/api/members", data={"full_name": "ماركو يوسف رزق", "region": "ح", "age": "15", "phone": "0771777001", "sms_consent": "1", "photo": (png(), "a.png")}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 201, r.json); mid = r.json["member"]["id"]
        self.assertTrue(r.json["member"]["sms_consent"]); self.assertFalse(r.json["member"]["wa_consent"])          # مستقلتان
        self.assertEqual(self.con.execute("SELECT sms_consent, wa_consent FROM members WHERE id = ?", (mid,)).fetchone()["sms_consent"], 1)
        r = self.sup.post("/api/members", data={"full_name": "يوحنا سامي لبيب", "region": "ح", "age": "15", "sms_consent": "1", "photo": (png(), "a.png")}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 400)                                                                      # الرقم مطلوب للتسجيل
        self.enqueue_raw("967771777001", key="ann:9:m:%d" % mid); self.con.execute("UPDATE sms_queue SET member_id = ? WHERE dedupe_key LIKE 'ann:9:%'", (mid,))
        r = self.sup.r("put", f"/api/members/{mid}", data={"full_name": "ماركو يوسف رزق", "region": "ح", "age": "15", "phone": "0771777001", "sms_consent": "0"}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 200, r.json)
        self.assertEqual(self.con.execute("SELECT status, error_code FROM sms_queue WHERE member_id = ?", (mid,)).fetchone()["error_code"], "consent_withdrawn")   # أُلغيت المعلّقة فوراً

    def test_10c_event_reminder_24h_once_only_with_sms_consent_after_test(self):
        import datetime as dt
        self.reset_queue(); self.settings(enabled=1, bulk_enabled=0)
        self.con.execute("DELETE FROM sms_queue"); self.con.execute("UPDATE members SET sms_consent = 0")
        ok = self.mk_member("إبرام وديع صموئيل", "967771800001", sms=True); self.mk_member("لوقا هاني ميخائيل", "967771800002", wa=True)
        tz = getattr(A, "LOCAL_TZ", __import__("zoneinfo").ZoneInfo("Asia/Aden")); soon = dt.datetime.now(tz) + dt.timedelta(hours=10)
        self.con.execute("UPDATE events SET event_date = ?, event_time = ?, is_open = 1, reminder_message = ? WHERE id = 1",
                         (soon.date().isoformat(), soon.strftime("%H:%M"), "تذكير {name}: [اسم المناسبة] يوم [التاريخ] الساعة [الوقت]"))
        d = Dev(T.tok)
        self.assertEqual(d.post("claim").json["messages"], [])                                                 # الجماعي غير مفعّل ⇒ لا تذكيرات
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM sms_queue").fetchone()["n"], 0)
        q = self.ab.post("/api/sms/test", {"phone": "771234567"}).json["id"]; m = d.post("claim").json["messages"][0]
        d.post("result", {"id": q, "claim_id": m["claim_id"], "outcome": "sent"}); self.settings(bulk_enabled=1)
        got = d.post("claim").json["messages"]
        self.assertEqual([x["to"] for x in got], ["+967771800001"])                                            # موافق SMS فقط
        self.assertIn("إبرام", got[0]["text"]); self.assertNotIn("[", got[0]["text"]); self.assertIn(soon.date().isoformat(), got[0]["text"])
        d.post("result", {"id": got[0]["id"], "claim_id": got[0]["claim_id"], "outcome": "sent"})
        for _ in range(3): d.post("claim")
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE dedupe_key LIKE 'event:%'").fetchone()["n"], 1)   # تذكير واحد لا يتكرر
        # خارج نافذة الـ24 ساعة: لا شيء
        far = dt.datetime.now(tz) + dt.timedelta(days=5)
        self.con.execute("DELETE FROM sms_queue WHERE dedupe_key LIKE 'event:%'")
        self.con.execute("UPDATE events SET event_date = ?, event_time = ? WHERE id = 1", (far.date().isoformat(), far.strftime("%H:%M")))
        d.post("claim"); self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE dedupe_key LIKE 'event:%'").fetchone()["n"], 0)
        self.con.execute("UPDATE events SET event_date = NULL, event_time = '' WHERE id = 1")

    def test_11_cancel_and_status_masks_numbers_and_logs_errors(self):
        self.reset_queue(); self.settings(enabled=1)
        q = self.enqueue_raw("967771999999", "سري جداً: كلمة سر 12345")
        self.assertEqual(self.ab.post(f"/api/sms/queue/{q}/cancel").status_code, 200)
        self.assertEqual(self.ab.post(f"/api/sms/queue/{q}/cancel").status_code, 409)
        q2 = self.enqueue_raw("967771888888"); d = Dev(T.tok); m = d.post("claim").json["messages"][0]
        d.post("result", {"id": q2, "claim_id": m["claim_id"], "outcome": "failed", "error_code": "gateway_http_400", "error": "bad"})
        s = self.status(); blob = str(s)
        self.assertNotIn("967771888888", blob); self.assertIn("967••••888", blob)                    # الأرقام مقنَّعة
        self.assertTrue(any(x["event"] == "failed" for x in s["log"]))                              # سجل الأخطاء
        self.assertNotIn("12345", str(s["log"]))                                                    # لا نصوص الرسائل في السجل
        r = self.ab.post("/api/sms/queue/%d/retry" % q2); self.assertEqual(r.status_code, 200)       # فشل غير مجهول: إعادة مباشرة
        for bad in ({"hourly_limit": 0}, {"daily_limit": 999999}, {"hourly_limit": 100, "daily_limit": 10}):
            self.assertEqual(self.ab.post("/api/sms/settings", bad).status_code, 400, bad)

    def test_12_existing_system_unaffected(self):
        # تسجيل الدخول والمزامنة والواجهة الحالية كما هي، وطلبات الجهاز لا تفتح جلسة
        c = C(); self.assertEqual(c.login("abbot", "Abbot#Pass1").status_code, 200)
        self.assertEqual(c.get("/api/session").status_code, 200)
        self.assertEqual(c.get("/api/members").status_code, 200)
        self.assertEqual(self.sup.get("/api/sms/status").status_code, 403)
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"], 2)

    def test_13_revoke_stops_device_and_no_secret_in_audit(self):
        r = self.ab.post("/api/sms/devices", {"name": "مؤقت"}); tok, did = r.json["token"], r.json["id"]
        self.assertEqual(Dev(tok).post("claim").status_code, 200)
        self.assertEqual(self.ab.post(f"/api/sms/devices/{did}/revoke").status_code, 200)
        self.assertEqual(self.ab.post(f"/api/sms/devices/{did}/revoke").status_code, 404)
        self.assertEqual(Dev(tok).post("claim").status_code, 401)
        allaudit = str(self.con.execute("SELECT details FROM audit_log").fetchall()) + str([tuple(x) for x in self.con.execute("SELECT * FROM sms_log").fetchall()])
        self.assertNotIn(tok, allaudit)
        for i in range(5): self.ab.post("/api/sms/devices", {"name": "د%d" % i})
        self.assertEqual(self.ab.post("/api/sms/devices", {"name": "زائد"}).status_code, 409)   # حد الأجهزة

    # ---------------------------------------------------------------- رسالة جماعية يدوية
    def mark_test_ok(self):
        import secrets
        self.con.execute("INSERT INTO sms_queue(dedupe_key, kind, phone, body, status, created_at, sent_at, sent_ts, gateway_id) VALUES (?, 'test', '967770000000', 'اختبار', 'sent', ?, ?, ?, ?)",
                         ("test:" + secrets.token_hex(6), A.now_iso(), A.now_iso(), int(time.time()), "deir-" + secrets.token_hex(6)))

    def bc_world(self):
        """عالم صغير: A,B موافقان برقم (خط 1)، C موافق بلا رقم، D واتساب فقط، E موافق لكنه معطّل، F موافق في خط آخر. يُنشأ مرة ويُعاد ضبطه كل مرة."""
        self.reset_queue()
        if not getattr(T, "bc_ids", None):
            self.con.execute("UPDATE members SET sms_consent = 0, wa_consent = 0")
            T.bc_ids = {n: self.mk_member(f"عضو {n} اسم ثالث", "96777000" + str(ord(n)), sms=False) for n in "ABCDEF"}
            r = self.ab.post("/api/supervisors", {"phone": "771600777", "password": "Temp#Pass12", "full_name": "مشرف ثانٍ", "line_name": "خط ص", "region": "م"}); assert r.status_code == 201, r.json
            T.other_line = self.con.execute("SELECT id FROM lines WHERE name = 'خط ص'").fetchone()["id"]
            T.line1 = self.con.execute("SELECT line_id FROM members WHERE id = ?", (T.bc_ids["A"],)).fetchone()["line_id"]
        ids = T.bc_ids
        self.con.execute("UPDATE members SET sms_consent = 0, wa_consent = 0 WHERE id IN (%s)" % ",".join(str(i) for i in ids.values()))
        for i, n in enumerate("ABCDEF", 1):
            self.con.execute("UPDATE members SET phone = ?, active = 1, line_id = ?, sms_consent = ?, wa_consent = ? WHERE id = ?",
                             ("9677719%05d" % i, T.other_line if n == "F" else T.line1, 1 if n in "ABCEF" else 0, 1 if n == "D" else 0, ids[n]))
        self.con.execute("UPDATE members SET phone = NULL WHERE id = ?", (ids["C"],)); self.con.execute("UPDATE members SET active = 0 WHERE id = ?", (ids["E"],))
        return ids

    def test_14_broadcast_blocked_unless_enabled_bulk_and_test_ok(self):
        ids = self.bc_world(); self.settings(enabled=0); self.settings(enabled=0)
        for code, setup in (("disabled", lambda: None), ("bulk_disabled", lambda: self.settings(enabled=1)), ("test_required", lambda: self.con.execute("UPDATE settings SET value = '1' WHERE key = 'sms_bulk_enabled'") or self.con.execute("INSERT INTO settings(key, value) SELECT 'sms_bulk_enabled', '1' WHERE NOT EXISTS (SELECT 1 FROM settings WHERE key = 'sms_bulk_enabled')"))):
            setup()
            pv = self.ab.post("/api/sms/broadcast/preview", {"text": "إعلان"}).json
            self.assertFalse(pv["can_send"], code); self.assertEqual(pv["blocked_code"], code)
            r = self.ab.post("/api/sms/broadcast", {"text": "إعلان"}); self.assertEqual((r.status_code, r.json["code"]), (409, code))
            self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM sms_queue").fetchone()["n"], 0)         # لا شيء أُضيف
        self.assertEqual(self.status()["config"]["bulk_enabled"], 1 if True else 0)                              # لم يُفعَّل الجماعي من هذه الميزة

    def test_15_broadcast_preview_counts_only_phone_and_active_sms_consent(self):
        ids = self.bc_world(); self.mark_test_ok(); self.settings(enabled=1, bulk_enabled=1)
        before = self.con.execute("SELECT COUNT(*) AS n FROM sms_queue").fetchone()["n"]
        pv = self.ab.post("/api/sms/broadcast/preview", {"text": "مرحباً {الاسم}"}).json
        self.assertEqual(pv["targets"], 3)                                          # A,B,F فقط (C بلا رقم، D بلا موافقة SMS، E معطّل)
        self.assertEqual(sorted(x["name"][:5] for x in pv["sample"]), ["عضو A", "عضو B", "عضو F"])
        self.assertTrue(all("••••" in x["phone"] and "96777" not in x["phone"].replace("967", "", 1)[:0] for x in pv["sample"]))
        self.assertNotIn("96777190001", str(pv))                                    # الأرقام مقنَّعة
        self.assertTrue(pv["can_send"]); self.assertIsNone(pv["blocked_reason"])
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM sms_queue").fetchone()["n"], before)           # المعاينة لا تكتب شيئاً
        one = self.ab.post("/api/sms/broadcast/preview", {"text": "x", "line_id": T.other_line}).json; self.assertEqual(one["targets"], 1)
        two = self.ab.post("/api/sms/broadcast/preview", {"text": "x", "line_id": T.line1}).json; self.assertEqual(two["targets"], 2)
        self.assertEqual(self.ab.post("/api/sms/broadcast/preview", {"text": ""}).json["blocked_code"], "text_required")
        self.assertEqual(self.ab.post("/api/sms/broadcast/preview", {"text": "ي" * 600}).status_code, 400)

    def test_16_broadcast_send_queues_once_no_duplicates_and_personalizes(self):
        ids = self.bc_world(); self.mark_test_ok(); self.settings(enabled=1, bulk_enabled=1)
        r = self.ab.post("/api/sms/broadcast", {"text": "السلام عليكم {الاسم}، اجتماع غداً"}); self.assertEqual(r.status_code, 201, r.json)
        self.assertEqual((r.json["targets"], r.json["queued"], r.json["duplicates_skipped"]), (3, 3, 0)); bid = r.json["bid"]
        rows = self.con.execute("SELECT status, body, kind, member_id FROM sms_queue WHERE dedupe_key LIKE ?", (f"bc:{bid}:m:%",)).fetchall()
        self.assertEqual({x["status"] for x in rows}, {"pending"}); self.assertTrue(all("عضو" in x["body"] and "{الاسم}" not in x["body"] for x in rows))
        # إعادة الضغط/المحاولة (نفس النص ولو بمسافات مختلفة) لا تضيف شيئاً
        for txt in ("السلام عليكم {الاسم}، اجتماع غداً", "  السلام عليكم   {الاسم}،  اجتماع غداً "):
            r2 = self.ab.post("/api/sms/broadcast", {"text": txt}); self.assertEqual((r2.status_code, r2.json["queued"], r2.json["duplicates_skipped"]), (201, 0, 3))
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE kind = 'announcement'").fetchone()["n"], 3)
        pv = self.ab.post("/api/sms/broadcast/preview", {"text": "السلام عليكم {الاسم}، اجتماع غداً"}).json
        self.assertEqual((pv["already_queued"], pv["new"], pv["can_send"], pv["blocked_code"]), (3, 0, False, "already_queued"))
        # نص مختلف = رسالة جديدة مشروعة
        self.assertEqual(self.ab.post("/api/sms/broadcast", {"text": "تذكير: اجتماع غداً"}).json["queued"], 3)
        # عضو أعطى موافقته بعد الإرسال الأول: يُضاف وحده عند إعادة النص نفسه
        self.con.execute("UPDATE members SET sms_consent = 1 WHERE id = ?", (ids["D"],))
        r3 = self.ab.post("/api/sms/broadcast", {"text": "السلام عليكم {الاسم}، اجتماع غداً"}); self.assertEqual((r3.json["queued"], r3.json["duplicates_skipped"]), (1, 3))
        self.assertEqual(self.status()["config"]["bulk_enabled"], 1)
        self.assertEqual(self.ab.post("/api/sms/broadcast", {"text": ""}).status_code, 400)
        self.assertEqual(self.ab.post("/api/sms/broadcast", {"text": "ي" * 600}).status_code, 400)

    def test_17_broadcast_respects_consent_at_delivery_and_batches_and_limits(self):
        ids = self.bc_world(); self.mark_test_ok(); self.settings(enabled=1, bulk_enabled=1, hourly_limit=3, daily_limit=50, per_phone_daily=3, batch_max=2)
        self.assertEqual(self.ab.post("/api/sms/broadcast", {"text": "إعلان مهم"}).json["queued"], 3)
        self.con.execute("UPDATE members SET sms_consent = 0 WHERE id = ?", (ids["B"],))          # سحب الموافقة بعد الجدولة
        d = Dev(T.tok); got = d.post("claim").json["messages"]
        self.assertEqual(len(got), 2)                                                              # حجم الدفعة
        phones = {m["to"] for m in got}
        self.assertNotIn("+" + self.con.execute("SELECT phone FROM members WHERE id = ?", (ids["B"],)).fetchone()["phone"], phones)
        for m in got: d.post("result", {"id": m["id"], "claim_id": m["claim_id"], "outcome": "sent"})
        self.assertEqual(d.post("claim").json["messages"], [])                                     # لا بقية: B سُحبت موافقته
        self.assertEqual(self.con.execute("SELECT error_code FROM sms_queue WHERE member_id = ? AND kind = 'announcement'", (ids["B"],)).fetchone()["error_code"], "consent_withdrawn")
        # السعة: الحد اليومي يرفض ما يتجاوزه صراحةً
        self.settings(daily_limit=4)      # أُرسل 3 (اختبار + 2)، فالمتاح 1 والمستهدف الجديد 2
        r = self.ab.post("/api/sms/broadcast", {"text": "رسالة أخرى مختلفة"}); self.assertEqual((r.status_code, r.json["code"]), (409, "over_capacity"))
        pv = self.ab.post("/api/sms/broadcast/preview", {"text": "رسالة أخرى مختلفة"}).json; self.assertEqual(pv["blocked_code"], "over_capacity")
        import sms as S
        old = S.MAX_BULK; S.MAX_BULK = 1; self.settings(daily_limit=500)
        try:
            r = self.ab.post("/api/sms/broadcast", {"text": "ثالثة مختلفة"}); self.assertEqual((r.status_code, r.json["code"]), (409, "over_limit"))
            self.assertEqual(self.ab.post("/api/sms/broadcast", {"text": "ثالثة مختلفة", "line_id": T.other_line}).status_code, 201)
        finally: S.MAX_BULK = old
        self.settings(hourly_limit=30, daily_limit=200, batch_max=5)

    def test_18_broadcast_status_permissions_and_summary(self):
        ids = self.bc_world(); self.mark_test_ok(); self.settings(enabled=1, bulk_enabled=1, batch_max=5, hourly_limit=30, daily_limit=200)
        bid = self.ab.post("/api/sms/broadcast", {"text": "حالة الإرسال"}).json["bid"]
        d = Dev(T.tok); got = d.post("claim").json["messages"]; self.assertEqual(len(got), 3)
        d.post("result", {"id": got[0]["id"], "claim_id": got[0]["claim_id"], "outcome": "sent"})
        d.post("result", {"id": got[1]["id"], "claim_id": got[1]["claim_id"], "outcome": "failed", "error_code": "gateway_http_400"})
        st = self.ab.get(f"/api/sms/broadcast/{bid}").json
        self.assertEqual((st["total"], st["counts"]["sent"], st["counts"]["failed"], st["counts"]["processing"]), (3, 1, 1, 1)); self.assertEqual(st["errors"], {"gateway_http_400": 1})
        top = self.status()["broadcasts"][0]; self.assertEqual((top["bid"], top["total"], top["counts"]["sent"]), (bid, 3, 1))
        self.assertNotIn("96777", str(self.status()["broadcasts"]))
        self.assertEqual(self.ab.get("/api/sms/broadcast/bad").status_code, 400); self.assertEqual(self.ab.get("/api/sms/broadcast/%s-2020-01-01" % ("0" * 12)).status_code, 404)
        for m, u, js in (("post", "/api/sms/broadcast", {"text": "x"}), ("post", "/api/sms/broadcast/preview", {"text": "x"}), ("get", f"/api/sms/broadcast/{bid}", None)):
            self.assertEqual((self.sup.get(u) if m == "get" else self.sup.post(u, js)).status_code, 403, u)
            an = C(); self.assertEqual((an.get(u) if m == "get" else an.post(u, js)).status_code, 401, u)
            self.assertEqual((A.app.test_client().get(u, headers={"Authorization": "Bearer " + T.tok}) if m == "get" else A.app.test_client().post(u, json=js, headers={"Authorization": "Bearer " + T.tok})).status_code, (401, 403)[m == "post"], u)   # رمز الجهاز لا يفتح الإدارة (POST بلا CSRF يُرفض 403، وGET بلا جلسة 401)

    # ---------------------------------------------------------------- فئات وخطوط وأشخاص في الرسالة الجماعية
    def aud_world(self):
        """يضيف موظفين: مسؤول في إدارة الدير والمجلس الاستشاري معاً (تداخل)، ومسؤول استشاري فقط، ومسؤول معطّل. تُعاد تهيئتها كل مرة."""
        ids = self.bc_world(); self.mark_test_ok(); self.settings(enabled=1, bulk_enabled=1, hourly_limit=30, daily_limit=200, batch_max=5)
        c = self.con
        for code, title, dept in (("t_gen", "منصب إدارة", "general"), ("t_adv", "منصب لجنة", "advisory"), ("t_lines", "منصب خطوط", "lines")):
            if not c.execute("SELECT 1 FROM org_positions WHERE code = ?", (code,)).fetchone():
                c.execute("INSERT INTO org_positions(code, title, department, sort_order) VALUES (?,?,?,99)", (code, title, dept))
        pid = {r["code"]: r["id"] for r in c.execute("SELECT id, code FROM org_positions WHERE code LIKE 't\\_%' ESCAPE '\\'").fetchall()}
        if not getattr(T, "org_ids", None):
            T.org_ids = {}
            for k, (name, phone) in {"both": ("مسؤول مشترك الفئتين", "96777600001"), "adv": ("مسؤول لجنة فقط", "96777600002"), "off": ("مسؤول معطّل", "96777600003"), "lin": ("مسؤول خطوط", "96777600004")}.items():
                T.org_ids[k] = c.execute("INSERT INTO officials(full_name, phone, active) VALUES (?,?,1)", (name, phone)).lastrowid
            for o, ps in (("both", ("t_gen", "t_adv")), ("adv", ("t_adv",)), ("off", ("t_gen",)), ("lin", ("t_lines",))):
                for p in ps:
                    c.execute("INSERT INTO official_positions(official_id, position_id) VALUES (?,?)", (T.org_ids[o], pid[p]))
        c.execute("UPDATE officials SET active = CASE WHEN id = ? THEN 0 ELSE 1 END WHERE id IN (%s)" % ",".join(str(i) for i in T.org_ids.values()), (T.org_ids["off"],))
        return ids

    def pv(self, **spec):
        r = self.ab.post("/api/sms/broadcast/preview", {"text": spec.pop("text", "إعلان فئات"), **spec}); self.assertEqual(r.status_code, 200, r.json); return r.json

    def test_19_roles_are_the_real_ones_and_staff_never_receive(self):
        ids = self.aud_world()
        roles = {r["role"] for r in self.con.execute("SELECT DISTINCT role FROM users").fetchall()}
        self.assertTrue(roles <= {"abbot", "line_supervisor", "official"}, roles)                        # لا أدوار غير الثلاثة الفعلية
        p = self.pv(audiences=["admins", "line_supervisors", "management", "committee"])
        self.assertEqual(p["targets"], 0)                                                               # لا سجل موافقة SMS للموظفين ⇒ لا يُرسل لهم
        self.assertFalse(p["can_send"]); self.assertEqual(p["blocked_code"], "no_recipients")
        self.assertGreaterEqual(p["excluded_by_reason"]["no_consent"], 4)
        names = {x["name"] for x in p["excluded"]}
        self.assertIn("مسؤول مشترك الفئتين", names); self.assertIn("مسؤول لجنة فقط", names)
        self.assertNotIn("مسؤول خطوط", names)                                                            # قسم الخطوط ليس من الفئتين
        self.assertIn("مسؤول معطّل", {x["name"] for x in p["excluded"] if x["reason"] == "inactive"})
        self.assertEqual(self.ab.post("/api/sms/broadcast", {"text": "x", "audiences": ["management", "committee"]}).status_code, 400)
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE kind = 'announcement'").fetchone()["n"], 0)
        # حتى لو اختير الموظف بالاسم أو مُنح رقماً: لا إرسال
        r = self.ab.post("/api/sms/broadcast", {"text": "x", "people": ["o:%d" % T.org_ids["both"]]}); self.assertEqual(r.status_code, 400)
        # الحسابات: abbot و line_supervisor
        adm = self.pv(audiences=["admins"]); self.assertEqual(adm["by_audience"], {"المدراء": self.con.execute("SELECT COUNT(*) AS n FROM users WHERE role = 'abbot'").fetchone()["n"]})
        ls = self.pv(audiences=["line_supervisors"]); self.assertEqual(ls["by_audience"]["مشرفو الخطوط"], self.con.execute("SELECT COUNT(*) AS n FROM users WHERE role = 'line_supervisor'").fetchone()["n"])

    def test_20_multiple_lines_members_audience_and_name_selection(self):
        ids = self.aud_world()
        self.assertEqual(self.pv(audiences=["members"])["targets"], 3)
        self.assertEqual(self.pv(audiences=["members"], line_ids=[T.line1, T.other_line])["targets"], 3)
        self.assertEqual(self.pv(audiences=["members"], line_ids=[T.other_line])["targets"], 1)
        self.assertEqual(self.pv(line_ids=[T.line1])["targets"], 2)                                      # خطوط بلا فئة «الأعضاء» تضيف أعضاءها
        self.assertEqual(self.pv(audiences=[], line_ids=[], people=[])["targets"], 0)                    # لا اختيار = لا مستلمين (ليس «الكل»)
        p = self.pv(people=["m:%d" % ids["A"], "m:%d" % ids["F"]]); self.assertEqual(p["targets"], 2)
        self.assertEqual(sorted(x["name"][:5] for x in p["sample"]), ["عضو A", "عضو F"])
        # محدَّد بالاسم لكن بلا موافقة/رقم/معطّل: يظهر مستبعَداً بسببه
        q = self.pv(people=["m:%d" % ids[k] for k in "ACDE"])
        self.assertEqual(q["targets"], 1)
        self.assertEqual({x["name"][:5]: x["reason"] for x in q["excluded"]}, {"عضو C": "no_phone", "عضو D": "no_consent", "عضو E": "inactive"})
        # السلوك القديم محفوظ: line_id وحده، وبلا حقول جديدة = كل الأعضاء
        self.assertEqual(self.ab.post("/api/sms/broadcast/preview", {"text": "x", "line_id": T.other_line}).json["targets"], 1)
        self.assertEqual(self.ab.post("/api/sms/broadcast/preview", {"text": "x"}).json["targets"], 3)
        # بحث بالاسم
        s = self.ab.get("/api/sms/broadcast/people?q=" + "عضو A").json["items"]
        self.assertTrue(any(x["key"] == "m:%d" % ids["A"] and x["consent"] and x["type"] == "عضو" for x in s)); self.assertNotIn("96777190001", str(s))
        self.assertEqual(self.ab.get("/api/sms/broadcast/people?q=ع").json["items"], [])
        st = self.ab.get("/api/sms/broadcast/people?q=" + "مسؤول لجنة").json["items"]; self.assertTrue(any(x["type"] == "مسؤول" and not x["consent"] for x in st))

    def test_21_overlapping_recipients_are_merged_and_queued_once(self):
        ids = self.aud_world()
        sp = {"audiences": ["members", "management", "committee"], "line_ids": [T.line1], "people": ["m:%d" % ids["A"], "m:%d" % ids["B"], "o:%d" % T.org_ids["both"], "o:%d" % T.org_ids["both"]]}
        p = self.pv(**sp)
        self.assertEqual(p["targets"], 2)                                                                # A وB مرة واحدة ولو ذُكرا في «الأعضاء» والخط والاسم
        self.assertEqual(p["unique_people"], self.con.execute("SELECT COUNT(*) AS n FROM members WHERE line_id = ?", (T.line1,)).fetchone()["n"] + self.con.execute("SELECT COUNT(DISTINCT op.official_id) AS n FROM official_positions op JOIN org_positions p ON p.id = op.position_id WHERE p.department IN ('general','advisory')").fetchone()["n"])   # أعضاء الخط + مسؤولو القسمين مرة واحدة لكل شخص
        both = [x for x in p["excluded"] if x["name"] == "مسؤول مشترك الفئتين"]
        self.assertEqual(len(both), 1); self.assertEqual(sorted(both[0]["cats"]), sorted(["إدارة الدير", "لجنة الدير", "محدَّد بالاسم"]))   # ظهر مرة واحدة بكل فئاته
        self.assertGreaterEqual(p["duplicates_merged"], 4)
        a = [x for x in p["sample"] if x["name"].startswith("عضو A")][0]; self.assertEqual(sorted(a["cats"]), sorted(["الأعضاء", "محدَّد بالاسم"]))
        r = self.ab.post("/api/sms/broadcast", {"text": "رسالة التداخل", "expected": p["targets"], **sp}); self.assertEqual((r.status_code, r.json["targets"], r.json["queued"]), (201, 2, 2), r.json)
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE kind = 'announcement'").fetchone()["n"], 2)
        # اختيار مختلف بنفس النص يتقاطع مع من أُرسل لهم: لا تكرار للعضو نفسه
        r2 = self.ab.post("/api/sms/broadcast", {"text": "رسالة التداخل", "audiences": ["members"]}); self.assertEqual((r2.json["queued"], r2.json["duplicates_skipped"]), (1, 2))
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE kind = 'announcement' AND member_id IN (%s)" % ",".join(str(ids[k]) for k in "AB")).fetchone()["n"], 2)
        keys = [x["dedupe_key"] for x in self.con.execute("SELECT dedupe_key FROM sms_queue WHERE kind = 'announcement'").fetchall()]; self.assertEqual(len(keys), len(set(keys)))
        phones = {x["phone"] for x in self.con.execute("SELECT phone FROM sms_queue WHERE kind = 'announcement'").fetchall()}
        self.assertFalse(phones & {"96777600001", "96777600002"})                                        # لا أرقام موظفين في الطابور

    def test_22_consent_and_limits_still_enforced_with_selections(self):
        ids = self.aud_world()
        sp = {"audiences": ["members"], "line_ids": [T.line1, T.other_line]}
        p = self.pv(**sp); self.assertEqual(p["targets"], 3)
        self.con.execute("UPDATE members SET sms_consent = 0 WHERE id = ?", (ids["B"],))                  # سُحبت الموافقة بعد المعاينة
        r = self.ab.post("/api/sms/broadcast", {"text": "فئات", "expected": 3, **sp}); self.assertEqual((r.status_code, r.json["code"]), (409, "recipients_changed"))
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE kind = 'announcement'").fetchone()["n"], 0)
        r = self.ab.post("/api/sms/broadcast", {"text": "فئات", "expected": 2, **sp}); self.assertEqual((r.status_code, r.json["queued"]), (201, 2))
        self.assertNotIn(ids["B"], [x["member_id"] for x in self.con.execute("SELECT member_id FROM sms_queue WHERE kind = 'announcement'").fetchall()])
        # الحدود والبوابات نفسها: السعة، الحد الأقصى، تعطيل الجماعي
        self.settings(hourly_limit=2, daily_limit=2)
        r = self.ab.post("/api/sms/broadcast", {"text": "نص ثانٍ", "audiences": ["members"]}); self.assertEqual((r.status_code, r.json["code"]), (409, "over_capacity"))
        self.settings(hourly_limit=30, daily_limit=200)
        import sms as S
        old = S.MAX_BULK; S.MAX_BULK = 1
        try:
            self.assertEqual(self.ab.post("/api/sms/broadcast", {"text": "نص ثالث", "audiences": ["members"]}).json["code"], "over_limit")
        finally: S.MAX_BULK = old
        self.settings(bulk_enabled=0)
        r = self.ab.post("/api/sms/broadcast", {"text": "نص رابع", "audiences": ["members"]}); self.assertEqual((r.status_code, r.json["code"]), (409, "bulk_disabled"))
        self.settings(bulk_enabled=1)
        # لحظة السحب: موافقة مسحوبة بعد الجدولة لا تُرسل
        self.reset_queue(); self.mark_test_ok(); r = self.ab.post("/api/sms/broadcast", {"text": "سحب", **sp}); self.assertEqual(r.status_code, 201, r.json); self.con.execute("UPDATE members SET sms_consent = 0 WHERE id = ?", (ids["A"],))
        got = Dev(T.tok).post("claim").json["messages"]; self.assertEqual(len(got), 1)                    # F فقط (A سُحبت وB بلا موافقة أصلاً)

    def test_23_selection_validation_and_permissions(self):
        self.aud_world()
        for bad in ({"audiences": ["everyone"]}, {"audiences": "members"}, {"people": ["x:1"]}, {"people": ["m:1; DROP"]}, {"line_ids": ["a"]}, {"people": ["m:%d" % i for i in range(1, 400)]}, {"line_ids": list(range(1, 100))}):
            self.assertEqual(self.ab.post("/api/sms/broadcast/preview", {"text": "x", **bad}).status_code, 400, bad)
        for m, u, js in (("get", "/api/sms/broadcast/people?q=عضو", None), ("post", "/api/sms/broadcast/preview", {"text": "x", "audiences": ["members"]}), ("post", "/api/sms/broadcast", {"text": "x", "audiences": ["members"]})):
            self.assertEqual((self.sup.get(u) if m == "get" else self.sup.post(u, js)).status_code, 403, u)
            an = C(); self.assertEqual((an.get(u) if m == "get" else an.post(u, js)).status_code, 401, u)
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE kind = 'announcement'").fetchone()["n"], 0)
        self.assertEqual(self.status()["config"]["bulk_enabled"], 1)                                      # لم يُغيَّر أي إعداد

    # ---------------------------------------------------------------- موافقات الموظفين
    def staff_world(self):
        ids = self.aud_world()
        c = self.con
        c.execute("DELETE FROM staff_sms_consent")                       # جدول الحالة فقط؛ السجل للإضافة فقط ولا يُحذف
        T.ab_id = c.execute("SELECT id FROM users WHERE role = 'abbot' LIMIT 1").fetchone()["id"]
        T.sup_id = c.execute("SELECT id FROM users WHERE role = 'line_supervisor' AND phone LIKE '%771600001' ORDER BY id LIMIT 1").fetchone()["id"]
        c.execute("UPDATE users SET phone = ?, active = 1 WHERE id = ?", ("967771111001", T.ab_id))
        c.execute("UPDATE users SET active = 1 WHERE id = ?", (T.sup_id,))
        for k, ph in (("both", "96777600001"), ("adv", "96777600002"), ("lin", "96777600004")):
            c.execute("UPDATE officials SET phone = ?, active = 1 WHERE id = ?", (ph, T.org_ids[k]))
        return ids

    def grant(self, typ, sid, **kw):
        body = {"consent": True, "source": "in_person", "attested": True}; body.update(kw)
        return self.ab.post(f"/api/sms/staff/{typ}/{sid}/consent", body)

    def test_24_staff_default_not_consenting_and_listing(self):
        self.staff_world()
        mc = self.con.execute("SELECT COUNT(*) AS n FROM members WHERE sms_consent = 1").fetchone()["n"]
        r = self.ab.get("/api/sms/staff"); self.assertEqual(r.status_code, 200, r.json); j = r.json
        self.assertEqual((j["granted"], j["eligible"]), (0, 0))                     # لا أحد موافق تلقائياً
        self.assertTrue(all(x["state"] == "none" and not x["consent"] and not x["eligible"] for x in j["items"]))
        cats = {c for x in j["items"] for c in x["cats"]}; self.assertEqual(cats, {"المدراء", "مشرفو الخطوط", "إدارة الدير", "لجنة الدير"})
        names = {x["name"] for x in j["items"]}
        self.assertIn("مسؤول مشترك الفئتين", names); self.assertNotIn("مسؤول خطوط", names)   # قسم الخطوط غير مشمول
        both = [x for x in j["items"] if x["name"] == "مسؤول مشترك الفئتين"]; self.assertEqual(len(both), 1); self.assertEqual(sorted(both[0]["cats"]), ["إدارة الدير", "لجنة الدير"])
        self.assertNotIn("96777600001", str(j))                                     # أرقام مقنَّعة
        self.assertEqual([x["name"] for x in self.ab.get("/api/sms/staff?q=" + "لجنة فقط").json["items"]], ["مسؤول لجنة فقط"])
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM staff_sms_consent").fetchone()["n"], 0)
        # الأعضاء لم يتأثروا
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM members WHERE sms_consent = 1").fetchone()["n"], mc)

    def test_25_grant_requirements_fields_and_permissions(self):
        self.staff_world(); o = T.org_ids["both"]
        base = f"/api/sms/staff/official/{o}/consent"
        self.assertEqual(self.ab.post(base, {"consent": True, "attested": True}).json["code"], "source_required")
        self.assertEqual(self.ab.post(base, {"consent": True, "source": "in_person"}).json["code"], "attestation_required")
        self.assertEqual(self.ab.post(base, {"consent": True, "source": "in_person", "attested": "yes"}).status_code, 400)   # إقرار صريح true فقط
        self.assertEqual(self.ab.post(base, {"consent": True, "source": "bogus", "attested": True}).status_code, 400)
        self.assertEqual(self.ab.post(base, {"source": "in_person"}).status_code, 400)
        self.con.execute("UPDATE officials SET phone = NULL WHERE id = ?", (o,))
        self.assertEqual(self.grant("official", o).json["code"], "no_phone")
        self.con.execute("UPDATE officials SET phone = '96777600001' WHERE id = ?", (o,))
        self.assertEqual(self.grant("official", T.org_ids["lin"]).status_code, 404)             # قسم الخطوط غير مؤهَّل
        self.assertEqual(self.grant("official", 99999).status_code, 404); self.assertEqual(self.grant("member", 1).status_code, 400)
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM staff_sms_consent").fetchone()["n"], 0)   # المرفوض لا يترك أثراً
        r = self.grant("official", o); self.assertEqual((r.status_code, r.json["changed"], r.json["item"]["consent"], r.json["item"]["state"]), (200, True, True, "granted"), r.json)
        row = self.con.execute("SELECT * FROM staff_sms_consent WHERE subject_type = 'official' AND subject_id = ?", (o,)).fetchone()
        self.assertEqual((row["consent"], row["granted_by"], row["source"], row["attested"], row["phone"], row["revoked_at"]), (1, T.ab_id, "in_person", 1, "96777600001", None))
        self.assertTrue(row["granted_at"])
        it = r.json["item"]; self.assertEqual((it["granted_by"], it["source"], it["attested"]), ("مشرف الدير", "مباشرة (وجهاً لوجه)", True))
        lg = self.con.execute("SELECT * FROM staff_sms_consent_log WHERE subject_type = 'official' AND subject_id = ?", (o,)).fetchall()
        self.assertEqual([(x["action"], x["by_user"], x["attested"]) for x in lg][-1], ("grant", T.ab_id, 1))
        n = len(lg); self.assertFalse(self.grant("official", o).json["changed"])                 # لا تكرار في السجل
        self.assertEqual(len(self.con.execute("SELECT 1 FROM staff_sms_consent_log WHERE subject_type = 'official' AND subject_id = ?", (o,)).fetchall()), n)
        # مدير ومشرف خط
        self.assertEqual(self.grant("user", T.ab_id, source="phone_call").status_code, 200); self.assertEqual(self.grant("user", T.sup_id, source="written").status_code, 200)
        self.assertEqual(self.ab.get("/api/sms/staff").json["granted"], 3)
        # الصلاحيات: مشرف الخط والزائر لا يملكان شيئاً
        for call in (lambda c: c.get("/api/sms/staff"), lambda c: c.post(base, {"consent": True, "source": "in_person", "attested": True}), lambda c: c.get(f"/api/sms/staff/official/{o}/history")):
            self.assertEqual(call(self.sup).status_code, 403); self.assertEqual(call(C()).status_code, 401)

    def test_26_revoke_keeps_history_and_regrant(self):
        self.staff_world(); o = T.org_ids["adv"]
        self.grant("official", o, note="أخذها المدير"); before = self.con.execute("SELECT granted_at, granted_by FROM staff_sms_consent WHERE subject_id = ? AND subject_type = 'official'", (o,)).fetchone()
        r = self.ab.post(f"/api/sms/staff/official/{o}/consent", {"consent": False}); self.assertEqual((r.status_code, r.json["changed"], r.json["item"]["state"], r.json["item"]["consent"]), (200, True, "revoked", False), r.json)
        row = self.con.execute("SELECT * FROM staff_sms_consent WHERE subject_type = 'official' AND subject_id = ?", (o,)).fetchone()
        self.assertEqual((row["consent"], row["revoked_by"], row["granted_at"], row["granted_by"]), (0, T.ab_id, before["granted_at"], before["granted_by"]))   # سجل المنح السابق باقٍ
        self.assertTrue(row["revoked_at"]); it = r.json["item"]; self.assertEqual(it["revoked_by"], "مشرف الدير"); self.assertTrue(it["granted_at"] and it["revoked_at"])
        self.assertFalse(self.ab.post(f"/api/sms/staff/official/{o}/consent", {"consent": False}).json["changed"])           # إلغاء مكرر: لا أثر
        h = self.ab.get(f"/api/sms/staff/official/{o}/history").json["items"]; self.assertEqual([x["action"] for x in h], ["revoke", "grant"]); self.assertEqual(h[1]["by"], "مشرف الدير")
        # السجل لا يُعدَّل ولا يُحذف
        for q in ("UPDATE staff_sms_consent_log SET note = 'x'", "DELETE FROM staff_sms_consent_log"):
            with self.assertRaises(Exception): self.con.execute(q)
        self.assertEqual(self.grant("official", o, source="written").status_code, 200)                                       # إعادة المنح بعد الإلغاء
        row = self.con.execute("SELECT consent, revoked_at, source FROM staff_sms_consent WHERE subject_type = 'official' AND subject_id = ?", (o,)).fetchone(); self.assertEqual((row["consent"], row["revoked_at"], row["source"]), (1, None, "written"))
        self.assertEqual(len(self.ab.get(f"/api/sms/staff/official/{o}/history").json["items"]), 3)
        # تغيّر الرقم يُسقط الموافقة دون حذف شيء
        self.con.execute("UPDATE officials SET phone = '96777699999' WHERE id = ?", (o,))
        it = [x for x in self.ab.get("/api/sms/staff").json["items"] if x["id"] == o and x["type"] == "official"][0]; self.assertEqual((it["consent"], it["state"], it["eligible"]), (False, "stale", False))

    def test_27_broadcast_uses_staff_consent_and_excludes_others(self):
        ids = self.staff_world()
        self.grant("user", T.ab_id); self.grant("official", T.org_ids["both"])
        sp = {"audiences": ["admins", "line_supervisors", "management", "committee"]}
        p = self.pv(**sp)
        self.assertEqual(p["targets"], 2); self.assertEqual({x["name"] for x in p["sample"]}, {"مشرف الدير", "مسؤول مشترك الفئتين"})
        ex = {x["name"]: x["reason"] for x in p["excluded"]}
        self.assertEqual(ex["مسؤول لجنة فقط"], "no_consent"); self.assertEqual(ex["مسؤول معطّل"], "inactive")
        self.assertTrue(any(v == "no_consent" for k, v in ex.items() if k == "مشرف"))                      # مشرف الخط لم يوافق
        # حتى لو اختاره المدير بالاسم: غير الموافق مستبعَد
        q = self.pv(people=["o:%d" % T.org_ids["adv"], "u:%d" % T.sup_id, "o:%d" % T.org_ids["both"]]); self.assertEqual(q["targets"], 1)
        # تداخل: الموافق في فئتين وبالاسم يُحسب مرة
        t = self.pv(audiences=["management", "committee"], people=["o:%d" % T.org_ids["both"]]); self.assertEqual(t["targets"], 1)
        self.assertEqual(sorted(t["sample"][0]["cats"]), sorted(["إدارة الدير", "لجنة الدير", "محدَّد بالاسم"]))
        # أعضاء وموظفون معاً
        m = self.pv(audiences=["members", "admins"], people=["o:%d" % T.org_ids["both"]]); self.assertEqual(m["targets"], 3 + 2)
        r = self.ab.post("/api/sms/broadcast", {"text": "إعلان للموظفين", "expected": 2, **sp}); self.assertEqual((r.status_code, r.json["queued"]), (201, 2), r.json)
        rows = self.con.execute("SELECT * FROM sms_queue WHERE kind = 'announcement' ORDER BY id").fetchall()
        self.assertEqual(sorted((x["recipient_type"], x["recipient_id"], x["member_id"]) for x in rows), sorted([("user", T.ab_id, None), ("official", T.org_ids["both"], None)]))
        self.assertTrue(all(x["dedupe_key"].startswith("bc:") and (":u:" in x["dedupe_key"] or ":o:" in x["dedupe_key"]) for x in rows))
        r2 = self.ab.post("/api/sms/broadcast", {"text": "إعلان للموظفين", **sp}); self.assertEqual((r2.json["queued"], r2.json["duplicates_skipped"]), (0, 2))   # لا تكرار
        if not A.USE_PG:
            self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])   # PostgreSQL يفرض المفاتيح لحظياً
        # رقم مشترك بين عضو وموظف: يصله مرة واحدة
        self.con.execute("UPDATE members SET phone = '967771111001' WHERE id = ?", (ids["A"],))
        d = self.pv(audiences=["admins"], people=["m:%d" % ids["A"]]); self.assertEqual(d["targets"], 1); self.assertEqual(d["excluded_by_reason"]["duplicate_phone"], 1)
        self.con.execute("UPDATE members SET phone = ? WHERE id = ?", ("96777000" + str(ord("A")), ids["A"]))

    def test_28_consent_rechecked_when_phone_pulls_and_revoke_cancels_pending(self):
        self.staff_world(); self.grant("user", T.ab_id); self.grant("official", T.org_ids["both"]); self.grant("official", T.org_ids["adv"]); self.grant("user", T.sup_id)
        sp = {"audiences": ["admins", "line_supervisors", "management", "committee"]}
        r = self.ab.post("/api/sms/broadcast", {"text": "فحص السحب", **sp}); self.assertEqual((r.status_code, r.json["queued"]), (201, 4), r.json)
        # 1) إلغاء عبر الواجهة يلغي المعلّق فوراً
        c = self.ab.post(f"/api/sms/staff/official/{T.org_ids['adv']}/consent", {"consent": False}); self.assertEqual(c.json["cancelled_pending"], 1)
        st = {(x["recipient_type"], x["recipient_id"]): (x["status"], x["error_code"]) for x in self.con.execute("SELECT * FROM sms_queue WHERE kind = 'announcement'").fetchall()}
        self.assertEqual(st[("official", T.org_ids["adv"])], ("failed", "consent_withdrawn")); self.assertEqual(sum(1 for v in st.values() if v[0] == "pending"), 3)
        # 2) تغييرات تتجاوز الواجهة (سحب مباشر في القاعدة، رقم تغيّر، تعطيل): تُلتقط لحظة السحب
        self.con.execute("UPDATE staff_sms_consent SET consent = 0 WHERE subject_type = 'user' AND subject_id = ?", (T.sup_id,))
        self.con.execute("UPDATE officials SET phone = '96777611111' WHERE id = ?", (T.org_ids["both"],))
        got = Dev(T.tok).post("claim").json["messages"]
        self.assertEqual(len(got), 1); self.assertEqual(got[0]["to"], "+967771111001")                              # المدير وحده سليم
        fails = {(x["recipient_type"], x["recipient_id"]): x["error_code"] for x in self.con.execute("SELECT * FROM sms_queue WHERE kind = 'announcement' AND status = 'failed'").fetchall()}
        self.assertEqual(fails, {("official", T.org_ids["adv"]): "consent_withdrawn", ("user", T.sup_id): "consent_withdrawn", ("official", T.org_ids["both"]): "consent_withdrawn"})
        # 3) تعطيل موظف بعد الجدولة
        self.reset_queue(); self.mark_test_ok(); self.con.execute("UPDATE officials SET phone = '96777600001' WHERE id = ?", (T.org_ids["both"],)); self.grant("official", T.org_ids["both"])
        self.ab.post("/api/sms/broadcast", {"text": "ثانية", "audiences": ["management"]})
        self.con.execute("UPDATE officials SET active = 0 WHERE id = ?", (T.org_ids["both"],)); self.assertEqual(Dev(T.tok).post("claim").json["messages"], [])
        self.con.execute("UPDATE officials SET active = 1 WHERE id = ?", (T.org_ids["both"],))

    def test_29_nothing_else_changed(self):
        self.staff_world()
        members = [tuple(x) for x in self.con.execute("SELECT id, sms_consent, wa_consent, phone, active FROM members ORDER BY id").fetchall()]
        cfg = [tuple(x) for x in self.con.execute("SELECT key, value FROM settings WHERE key LIKE 'sms_%' ORDER BY key").fetchall()]
        dev = [tuple(x) for x in self.con.execute("SELECT id, token_hash, revoked_at FROM sms_devices ORDER BY id").fetchall()]
        self.grant("user", T.ab_id); self.ab.post(f"/api/sms/staff/user/{T.ab_id}/consent", {"consent": False}); self.grant("official", T.org_ids["both"])
        self.assertEqual(members, [tuple(x) for x in self.con.execute("SELECT id, sms_consent, wa_consent, phone, active FROM members ORDER BY id").fetchall()])
        self.assertEqual(cfg, [tuple(x) for x in self.con.execute("SELECT key, value FROM settings WHERE key LIKE 'sms_%' ORDER BY key").fetchall()])
        self.assertEqual(dev, [tuple(x) for x in self.con.execute("SELECT id, token_hash, revoked_at FROM sms_devices ORDER BY id").fetchall()])

    def test_30_migration_is_additive_and_idempotent(self):
        if A.USE_PG:
            self.skipTest("ترحيل SQLite فقط؛ ترحيل PostgreSQL يغطيه init-db على قاعدة جديدة وقديمة في CI")
        import sqlite3, database as D
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "tests", "fixtures", "schema_before_staff_consent.sql"), encoding="utf-8") as fh:
            old = fh.read()   # مخطط ما قبل الميزة (مجمَّد)
        path = pathlib.Path(tempfile.mkdtemp()) / "old.db"; con = sqlite3.connect(path); con.row_factory = sqlite3.Row; con.execute("PRAGMA foreign_keys = ON")
        con.executescript(old)
        con.execute("INSERT INTO sms_queue(dedupe_key, kind, phone, body, status, created_at, gateway_id) VALUES ('old:1','manual','967770000001','قديمة','pending','2026-01-01T00:00:00Z','g1')")
        con.commit()
        self.assertNotIn("recipient_type", [r[1] for r in con.execute("PRAGMA table_info(sms_queue)")])
        for _ in range(2):                                                                                         # مرتان: idempotent
            D.init_schema(con, root)
        cols = [r[1] for r in con.execute("PRAGMA table_info(sms_queue)")]
        self.assertIn("recipient_type", cols); self.assertIn("recipient_id", cols)
        row = con.execute("SELECT dedupe_key, body, status, recipient_type FROM sms_queue").fetchall(); self.assertEqual([tuple(x) for x in row], [("old:1", "قديمة", "pending", None)])   # القديم سليم
        self.assertEqual(con.execute("SELECT COUNT(*) FROM staff_sms_consent").fetchone()[0], 0)
        self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
        con.close()

    # ---------------------------------------------------------------- مراجعة نهائية: صلاحيات وإسقاط الرقم وتكرار الرقم والسحب
    def test_00_fresh_database_has_no_staff_consent(self):
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM staff_sms_consent").fetchone()["n"], 0)
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM staff_sms_consent_log").fetchone()["n"], 0)
        A.init_db(); A.init_db()                                                                                   # إعادة التهيئة لا تنشئ موافقات
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM staff_sms_consent").fetchone()["n"], 0)

    def test_31_only_abbot_can_manage_staff_consent(self):
        self.staff_world()
        self.assertFalse([k for k in A.PERM_MAP if "sms" in k], "لا يجوز لأي صلاحية تفويضية أن تصل لنقاط SMS")
        routes = [r for r in A.app.url_map.iter_rules() if r.rule.startswith("/api/sms/staff") or r.rule.startswith("/api/sms/broadcast")]
        self.assertGreaterEqual(len(routes), 6)
        # مسؤول بحساب وبكل الصلاحيات التفويضية الممنوحة: يبقى ممنوعاً
        r = self.ab.post("/api/org/officials", {"full_name": "مسؤول الصلاحيات الكاملة"}); self.assertEqual(r.status_code, 201, r.json); oid = r.json["id"]
        self.assertEqual(self.ab.post(f"/api/org/officials/{oid}/account", {"phone": "771700011", "password": "Temp#Pass12"}).status_code, 201)
        off = C(); off.login("771700011", "Temp#Pass12"); off.post("/api/password", {"old_password": "Temp#Pass12", "new_password": "New#Pass1234"})
        secs = {}
        for v in A.PERM_MAP.values():
            for sec, act in v: secs.setdefault(sec, set()).add(act)
        for sec, acts in secs.items():
            self.ab.put(f"/api/permissions/{oid}", {"section": sec, "actions": sorted(acts)})
        self.assertEqual(off.get("/api/session").json["user"]["role"], "official")
        calls = [("get", "/api/sms/staff"), ("get", "/api/sms/staff/user/%d/history" % T.ab_id), ("get", "/api/sms/broadcast/people?q=مشرف"),
                 ("post", "/api/sms/staff/user/%d/consent" % T.ab_id), ("post", "/api/sms/broadcast/preview"), ("post", "/api/sms/broadcast"), ("get", "/api/sms/status")]
        payload = {"consent": True, "source": "in_person", "attested": True, "text": "x", "audiences": ["members"]}
        for who, cl in (("official", off), ("supervisor", self.sup), ("anon", C())):
            for m, u in calls:
                x = cl.get(u) if m == "get" else cl.post(u, payload)
                self.assertEqual(x.status_code, 401 if who == "anon" else 403, (who, u, x.status_code))
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM staff_sms_consent").fetchone()["n"], 0)       # لم يُكتب شيء
        # CSRF: طلب بلا رمز من الجلسة الصحيحة مرفوض
        bad = self.ab.c.post("/api/sms/staff/user/%d/consent" % T.ab_id, json=payload); self.assertEqual(bad.status_code, 403)
        self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM staff_sms_consent").fetchone()["n"], 0)

    def test_32_phone_change_revokes_permanently_and_cancels_pending(self):
        self.staff_world()
        r = self.ab.post("/api/supervisors", {"phone": "771700021", "password": "Temp#Pass12", "full_name": "مشرف تغيير الرقم", "line_name": "خط تغيير", "region": "م"}); self.assertEqual(r.status_code, 201, r.json)
        uid = self.con.execute("SELECT id FROM users WHERE phone LIKE '%771700021'").fetchone()["id"]
        self.assertEqual(self.grant("user", uid).status_code, 200)
        self.mark_test_ok(); q = self.ab.post("/api/sms/broadcast", {"text": "قبل تغيير الرقم", "people": ["u:%d" % uid]}); self.assertEqual(q.json["queued"], 1, q.json)
        old = self.con.execute("SELECT phone FROM users WHERE id = ?", (uid,)).fetchone()["phone"]
        self.assertEqual(self.ab.put(f"/api/supervisors/{uid}", {"phone": "771700022"}).status_code, 200)
        row = self.con.execute("SELECT consent, revoked_at, revoked_by FROM staff_sms_consent WHERE subject_type = 'user' AND subject_id = ?", (uid,)).fetchone()
        self.assertEqual(row["consent"], 0); self.assertTrue(row["revoked_at"])
        h = self.ab.get(f"/api/sms/staff/user/{uid}/history").json["items"]; self.assertEqual([x["action"] for x in h], ["revoke", "grant"])
        self.assertEqual(self.con.execute("SELECT status, error_code FROM sms_queue WHERE recipient_id = ? AND recipient_type = 'user'", (uid,)).fetchone()["error_code"], "consent_withdrawn")   # المعلّق أُلغي
        # إعادة الرقم القديم لا تُحيي الموافقة القديمة
        self.assertEqual(self.ab.put(f"/api/supervisors/{uid}", {"phone": old.lstrip("+")[-9:]}).status_code, 200)
        it = [x for x in self.ab.get("/api/sms/staff").json["items"] if x["id"] == uid and x["type"] == "user"][0]; self.assertEqual((it["consent"], it["state"]), (False, "revoked"))
        self.assertEqual(self.pv(people=["u:%d" % uid])["targets"], 0)
        # تعديل غير الرقم (الاسم) لا يمسّ الموافقة
        self.grant("user", uid); self.assertEqual(self.ab.put(f"/api/supervisors/{uid}", {"full_name": "مشرف اسم جديد"}).status_code, 200)
        self.assertTrue(self.con.execute("SELECT consent FROM staff_sms_consent WHERE subject_type = 'user' AND subject_id = ?", (uid,)).fetchone()["consent"])
        # مسؤول بحساب: تغيير الرقم من لوحة المؤسسة
        r = self.ab.post("/api/org/officials", {"full_name": "مسؤول رقم يتغير"}); oid = r.json["id"]
        self.ab.post(f"/api/org/officials/{oid}/account", {"phone": "771700031", "password": "Temp#Pass12"})
        pid = self.con.execute("SELECT id FROM org_positions WHERE department = 'general' ORDER BY id LIMIT 1").fetchone()["id"]
        self.con.execute("INSERT INTO official_positions(official_id, position_id) VALUES (?,?)", (oid, pid))
        self.assertEqual(self.grant("official", oid).status_code, 200)
        self.assertEqual(self.ab.put(f"/api/org/officials/{oid}/account", {"phone": "771700032"}).status_code, 200)
        self.assertEqual(self.con.execute("SELECT consent FROM staff_sms_consent WHERE subject_type = 'official' AND subject_id = ?", (oid,)).fetchone()["consent"], 0)

    def test_33_same_number_for_member_and_staff_is_sent_once(self):
        ids = self.staff_world(); self.grant("user", T.ab_id)
        ph = self.con.execute("SELECT phone FROM users WHERE id = ?", (T.ab_id,)).fetchone()["phone"]
        r = self.ab.post("/api/sms/broadcast", {"text": "نص الرقم المشترك", "audiences": ["admins"]}); self.assertEqual(r.json["queued"], 1)
        self.con.execute("UPDATE members SET phone = ? WHERE id = ?", (ph, ids["A"]))
        try:
            p = self.pv(text="نص الرقم المشترك", audiences=["members"]); self.assertEqual((p["already_queued"], p["new"]), (1, 2))   # A أُرسل لرقمه عبر المدير
            r = self.ab.post("/api/sms/broadcast", {"text": "نص الرقم المشترك", "audiences": ["members"]}); self.assertEqual((r.json["queued"], r.json["duplicates_skipped"]), (2, 1))
            self.assertEqual(self.con.execute("SELECT COUNT(*) AS n FROM sms_queue WHERE kind = 'announcement' AND phone = ?", (ph,)).fetchone()["n"], 1)
            r = self.ab.post("/api/sms/broadcast", {"text": "نص الرقم المشترك", "audiences": ["members", "admins"]}); self.assertEqual(r.json["queued"], 0)
        finally:
            self.con.execute("UPDATE members SET phone = ? WHERE id = ?", ("96777000" + str(ord("A")), ids["A"]))

    def test_34_retry_cannot_resurrect_revoked_staff_and_in_flight_is_reported(self):
        self.staff_world(); self.grant("user", T.ab_id); self.grant("official", T.org_ids["both"])
        self.ab.post("/api/sms/broadcast", {"text": "اختبار إعادة", "audiences": ["admins", "management"]})
        qid = self.con.execute("SELECT id FROM sms_queue WHERE recipient_type = 'official' AND recipient_id = ?", (T.org_ids["both"],)).fetchone()["id"]
        r = self.ab.post(f"/api/sms/staff/official/{T.org_ids['both']}/consent", {"consent": False, "source": "<script>"}); self.assertEqual((r.json["cancelled_pending"], r.json["in_flight"]), (1, 0))
        self.assertEqual(self.con.execute("SELECT source FROM staff_sms_consent_log WHERE subject_type = 'official' AND subject_id = ? ORDER BY id DESC", (T.org_ids["both"],)).fetchone()["source"], "admin_panel")
        self.assertEqual(self.ab.post(f"/api/sms/queue/{qid}/retry", {}).status_code, 200)                      # المدير أعادها يدوياً
        got = Dev(T.tok).post("claim").json["messages"]; self.assertEqual([m["to"] for m in got], ["+967771111001"])   # المدير الموافق وحده؛ الملغى لا يخرج حتى بالإعادة
        self.assertEqual(self.con.execute("SELECT status, error_code FROM sms_queue WHERE id = ?", (qid,)).fetchone()["error_code"], "consent_withdrawn")
        # رسالة سُحبت فعلاً (processing) لا يمكن استردادها: تُبلَّغ كـ in_flight ولا تُحصى ملغاة
        r = self.ab.post(f"/api/sms/staff/user/{T.ab_id}/consent", {"consent": False}); self.assertEqual((r.json["cancelled_pending"], r.json["in_flight"]), (0, 1))
        for k in ("granted_at", "granted_by"): self.assertTrue(self.con.execute(f"SELECT {k} FROM staff_sms_consent WHERE subject_type = 'user' AND subject_id = ?", (T.ab_id,)).fetchone()[k])


if __name__ == "__main__":
    unittest.main(verbosity=2)
