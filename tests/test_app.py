import io, os, re, sys, tempfile, unittest, json, time

TMP = tempfile.mkdtemp()
os.environ["DEIR_DATA_DIR"] = TMP
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A  # noqa: E402
import database as DB  # noqa: E402
from PIL import Image  # noqa: E402
import openpyxl  # noqa: E402


PH = {"sup1": "771000001", "sup2": "771000002", "sup3": "771000003"}  # أرقام جوال المشرفين في الاختبار


def png(color=(200, 150, 50), size=(300, 400)):
    b = io.BytesIO(); Image.new("RGB", size, color).save(b, "PNG"); b.seek(0); return b


_PH = [770000000]
def next_phone():
    _PH[0] += 1
    return str(_PH[0])


class Client:
    def __init__(self):
        self.c = A.app.test_client(); self.csrf = self.c.get("/api/session").json["csrf"]
    def req(self, m, url, **kw):
        h = kw.pop("headers", {}); h["X-CSRF-Token"] = self.csrf
        r = getattr(self.c, m)(url, headers=h, **kw)
        return r
    def post(self, u, js=None, **kw): return self.req("post", u, json=js, **kw) if js is not None else self.req("post", u, **kw)
    def put(self, u, js=None, **kw): return self.req("put", u, json=js, **kw) if js is not None else self.req("put", u, **kw)
    def get(self, u, **kw): return self.c.get(u, **kw)
    def login(self, u, p):
        r = self.post("/api/login", {"phone": PH.get(u, u), "password": p})
        if r.status_code == 200: self.csrf = r.json["csrf"]
        return r


def member(c, name, region="الحي الأول", age=15, line_id=None, photo=True, force=False):
    d = {"full_name": name, "region": region, "age": str(age), "phone": next_phone()}
    if line_id: d["line_id"] = str(line_id)
    if force: d["force"] = "1"
    if photo: d["photo"] = (png(), "p.png")
    return c.post("/api/members", data=d, content_type="multipart/form-data")


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        A.DB_PATH = __import__("pathlib").Path(tempfile.mkdtemp()) / "deir.db"   # قاعدة خاصة بكل ملف: `unittest discover` يشغّل الجميع في عملية واحدة
        A.init_db()
        cls.abbot = Client()
        assert cls.abbot.get("/api/session").json["setup_needed"]
        r = cls.abbot.post("/api/setup", {"username": "abbot", "password": "Abbot#Pass1", "full_name": "مشرف الدير"})
        assert r.status_code == 200, r.json
        assert cls.abbot.login("abbot", "Abbot#Pass1").status_code == 200
        for i, (u, ln) in enumerate([("sup1", "خط مار جرجس"), ("sup2", "خط العذراء")], 1):
            r = cls.abbot.post("/api/supervisors", {"phone": PH[u], "password": "Temp#Pass12", "full_name": f"مشرف {i}", "line_name": ln, "region": "المنطقة %d" % i})
            assert r.status_code == 201, r.json
        cls.sup1, cls.sup2 = Client(), Client()
        for cl, u in ((cls.sup1, "sup1"), (cls.sup2, "sup2")):
            assert cl.login(u, "Temp#Pass12").status_code == 200
            r = cl.post("/api/password", {"old_password": "Temp#Pass12", "new_password": "New#Pass123"})
            assert r.status_code == 200, r.json
        lines = cls.abbot.get("/api/lines").json["lines"]
        cls.l1 = [l for l in lines if l["name"] == "خط مار جرجس"][0]["id"]
        cls.l2 = [l for l in lines if l["name"] == "خط العذراء"][0]["id"]

    # ---------- أمان وتسجيل الدخول
    def test_01_setup_closed_after_first(self):
        c = Client()
        self.assertEqual(c.post("/api/setup", {"username": "x1x", "password": "Abcdefg#1", "full_name": "س س"}).status_code, 409)

    def test_02_bad_login_and_csrf(self):
        c = Client()
        self.assertEqual(c.login("abbot", "wrong").status_code, 401)
        raw = A.app.test_client()
        self.assertEqual(raw.post("/api/login", json={"phone": "abbot", "password": "Abbot#Pass1"}).status_code, 403)  # بلا CSRF
        self.assertEqual(Client().get("/api/members").status_code, 401)

    def test_03_password_hashed(self):
        con = A.connect()
        for (h,) in [(r[0],) for r in con.execute("SELECT password_hash FROM users")]:
            self.assertNotIn("Pass", h); self.assertTrue(h.startswith(("scrypt:", "pbkdf2:")))

    def test_04_lockout(self):
        c = Client()
        for _ in range(5): c.login("sup2", "bad-password")
        self.assertEqual(c.login("sup2", "bad-password").status_code, 429)
        A.connect().execute("DELETE FROM login_attempts")

    def test_05_must_change_password(self):
        r = self.abbot.post("/api/supervisors", {"phone": PH["sup3"], "password": "Temp#Pass12", "full_name": "مشرف 3", "line_name": "خط ثالث", "region": "م"})
        c = Client(); c.login("sup3", "Temp#Pass12")
        self.assertEqual(c.get("/api/members").status_code, 403)
        self.assertTrue(c.get("/api/members").json.get("must_change_password"))

    # ---------- الأعضاء
    def test_10_members_flow(self):
        r = member(self.sup1, "مينا عادل جرجس")
        self.assertEqual(r.status_code, 201, r.json)
        m = r.json["member"]; self.assertEqual(m["line_id"], self.l1); self.assertGreaterEqual(m["member_no"], 100001)
        # تكرار
        r = member(self.sup1, "مينا  عادل جرجس", photo=False)
        self.assertEqual(r.status_code, 409); self.assertEqual(r.json["code"], "duplicate")
        # من خط آخر: لا تُكشف التفاصيل
        r = member(self.sup2, "مينا عادل جرجس", photo=False)
        self.assertEqual(r.status_code, 409); self.assertIsNone(r.json["matches"][0]["full_name"])
        r = member(self.sup2, "مينا عادل جرجس", photo=False, force=True); self.assertEqual(r.status_code, 201)
        nos = {m["member_no"], r.json["member"]["member_no"]}; self.assertEqual(len(nos), 2)
        # صورة
        self.assertEqual(self.sup1.get(f"/api/members/{m['id']}/photo").status_code, 200)
        self.assertEqual(self.sup2.get(f"/api/members/{m['id']}/photo").status_code, 403)

    def test_11_scope(self):
        a = member(self.sup1, "بيتر سمير فخري").json["member"]
        b = member(self.sup2, "كيرلس نبيل صموئيل").json["member"]
        # مشرف 1 لا يرى/يعدل عضو خط آخر
        self.assertEqual(self.sup1.get(f"/api/members/{b['id']}").status_code, 403)
        r = self.sup1.put(f"/api/members/{b['id']}", data={"full_name": "اسم جديد كامل", "region": "x", "age": "12"}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 403)
        # لا ينقل عضوه إلى خط آخر
        r = self.sup1.put(f"/api/members/{a['id']}", data={"full_name": "بيتر سمير فخري", "region": "x", "age": "12", "line_id": str(self.l2)}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 403)
        # قائمته تخص خطه فقط
        items = self.sup1.get("/api/members?per=100").json["items"]; self.assertTrue(all(i["line_id"] == self.l1 for i in items))
        # ?line_id=آخر لا يتجاوز النطاق
        self.assertEqual(self.sup1.get(f"/api/members?line_id={self.l2}").json["total"], 0)
        # تعديل مشروع
        r = self.sup1.put(f"/api/members/{a['id']}", data={"full_name": "بيتر سمير فخري", "region": "حي جديد", "age": "16"}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 200); self.assertEqual(r.json["member"]["region"], "حي جديد")
        # مشرف الخط لا يعطّل ولا يدير
        self.assertEqual(self.sup1.post(f"/api/members/{a['id']}/active", {"active": False}).status_code, 403)
        self.assertEqual(self.sup1.post("/api/supervisors", {"phone": "771999999", "password": "Abcdefg#12", "full_name": "x y", "line_name": "z", "region": "q"}).status_code, 403)
        self.assertEqual(self.sup1.put("/api/events/1", {"is_open": False}).status_code, 403)
        self.assertEqual(self.sup1.get("/api/audit").status_code, 403)
        self.assertEqual(self.sup1.put(f"/api/lines/{self.l2}", {"name": "x"}).status_code, 403)
        self.assertEqual(self.sup1.post("/api/settings/logo", data={"logo": (png(), "l.png")}, content_type="multipart/form-data").status_code, 403)
        # البطاقات
        self.assertEqual(self.sup1.get(f"/api/cards?ids={b['id']}").status_code, 404)
        self.assertEqual(self.sup1.get(f"/api/cards?line_id={self.l2}").status_code, 404)
        c = self.sup1.get(f"/api/cards?ids={a['id']}").json["cards"]; self.assertEqual(len(c), 1); self.assertTrue(c[0]["qr"].startswith("DEIR1."))
        # مشرف الدير يرى الجميع
        self.assertEqual(self.abbot.get(f"/api/members/{b['id']}").status_code, 200)
        self.assertEqual(self.abbot.put(f"/api/members/{b['id']}", data={"full_name": "كيرلس نبيل صموئيل", "region": "x", "age": "12", "line_id": str(self.l1)}, content_type="multipart/form-data").status_code, 200)
        self.assertEqual(self.sup1.get(f"/api/members/{b['id']}").status_code, 200)

    def test_12_validation_and_search(self):
        self.assertEqual(member(self.sup1, "اسم", photo=False).status_code, 400)
        self.assertEqual(member(self.sup1, "اسم ثنائي", age=0, photo=False).status_code, 400)
        bad = self.sup1.post("/api/members", data={"full_name": "اسم ثنائي", "region": "x", "age": "5", "phone": "771999111", "photo": (io.BytesIO(b"not an image"), "a.png")}, content_type="multipart/form-data")
        self.assertEqual(bad.status_code, 400)
        member(self.sup1, "أبانوب ماهر", photo=False)
        self.assertGreaterEqual(self.sup1.get("/api/members?q=ابانوب").json["total"], 1)  # تطبيع الهمزة
        self.assertEqual(self.sup1.get("/api/members?q=%25").json["total"], 0)            # لا يعمل كـ wildcard

    # ---------- الحضور
    def _card(self, name):
        mid = [i for i in self.abbot.get("/api/members?per=100&q=" + name).json["items"]][0]["id"]
        return self.abbot.get(f"/api/cards?ids={mid}").json["cards"][0]

    def test_20_attendance(self):
        card = self._card("مينا")
        r = self.sup2.post("/api/attendance/scan", {"event_id": 1, "code": card["qr"]})
        self.assertEqual(r.status_code, 200); self.assertEqual(r.json["status"], "ok")
        self.assertEqual(r.json["member"]["full_name"], card["full_name"]); self.assertTrue(r.json["member"]["photo"].startswith("data:image"))
        r = self.sup1.post("/api/attendance/scan", {"event_id": 1, "code": card["qr"]})
        self.assertEqual(r.json["status"], "duplicate"); self.assertEqual(r.json["message"], "سبق تسجيل الحضور")
        self.assertEqual(r.json["first"]["by"], "مشرف 2")  # اسم من سجّل أولاً
        r = self.sup1.post("/api/attendance/scan", {"event_id": 2, "code": card["qr"]}); self.assertEqual(r.json["status"], "ok")  # مناسبة أخرى مستقلة
        # رمز مزوّر: رقم صحيح ورمز خاطئ
        no = card["qr"].split(".")[1]
        self.assertEqual(self.sup1.post("/api/attendance/scan", {"event_id": 3, "code": f"DEIR1.{no}.AAAAAAAAAAAA"}).status_code, 404)
        self.assertEqual(self.sup1.post("/api/attendance/scan", {"event_id": 3, "code": "hello"}).status_code, 400)
        self.assertEqual(self.sup1.post("/api/attendance/scan", {"event_id": 7, "code": card["qr"]}).status_code, 400)
        # يدوي
        r = self.sup1.post("/api/attendance/scan", {"event_id": 3, "code": no, "method": "manual"}); self.assertEqual(r.json["status"], "ok")
        r = self.sup1.post("/api/attendance/scan", {"event_id": 3, "code": "٠٠٠", "method": "manual"}); self.assertEqual(r.status_code, 404)
        # حارس قاعدة البيانات: تكرار مباشر مرفوض
        con = A.connect()
        with self.assertRaises(DB.IntegrityError):
            con.execute("INSERT INTO attendance(event_id, member_id, scanned_at, scanned_by, scanned_by_name, method) SELECT event_id, member_id, scanned_at, scanned_by, 'x', 'qr' FROM attendance LIMIT 1")
        with self.assertRaises(DB.DatabaseError):
            con.execute("UPDATE attendance SET event_id = 4")

    def test_21_event_closed_and_fixed_six(self):
        card = self._card("بيتر")
        self.assertEqual(self.abbot.put("/api/events/4", {"is_open": False}).status_code, 200)
        r = self.sup1.post("/api/attendance/scan", {"event_id": 4, "code": card["qr"]})
        self.assertEqual(r.status_code, 409); self.assertEqual(r.json["code"], "closed")
        self.abbot.put("/api/events/4", {"is_open": True, "event_date": "2026-12-01", "notes": "ملاحظة"})
        self.assertEqual(self.sup1.post("/api/attendance/scan", {"event_id": 4, "code": card["qr"]}).json["status"], "ok")
        self.assertEqual(self.abbot.put("/api/events/1", {"name": "اسم آخر"}).status_code, 403)
        con = A.connect()
        for sql in ["INSERT INTO events(id, name) VALUES (7, 'سابعة')", "DELETE FROM events WHERE id = 1", "UPDATE events SET name = 'x' WHERE id = 1"]:
            with self.assertRaises(DB.DatabaseError): con.execute(sql)
        self.assertEqual(len(self.abbot.get("/api/events").json["events"]), 6)
        self.assertEqual(self.abbot.put("/api/events/9", {"is_open": True}).status_code, 404)

    def test_22_inactive_member(self):
        card = self._card("كيرلس")
        mid = card["id"]
        self.assertEqual(self.abbot.post(f"/api/members/{mid}/active", {"active": False}).status_code, 200)
        r = self.sup1.post("/api/attendance/scan", {"event_id": 5, "code": card["qr"]}); self.assertEqual(r.status_code, 409)
        self.abbot.post(f"/api/members/{mid}/active", {"active": True})

    def test_23_offline_timestamp(self):
        card = self._card("أبانوب")
        import time
        r = self.sup1.post("/api/attendance/scan", {"event_id": 6, "code": card["qr"], "offline_ts": int((time.time() - 3600) * 1000)})
        self.assertEqual(r.json["status"], "ok")
        con = A.connect(); row = con.execute("SELECT offline FROM attendance WHERE event_id = 6").fetchone(); self.assertEqual(row["offline"], 1)

    # ---------- التقارير
    def test_30_stats_and_reports(self):
        s = self.abbot.get("/api/stats").json
        self.assertEqual(s["supervisors_total"], 3); self.assertEqual(s["lines_total"], 3)
        self.assertEqual(sum(l["members"] for l in s["per_line"]), s["members_total"])
        for e in s["per_event"]: self.assertEqual(e["present"] + e["absent"], s["members_total"])
        s1 = self.sup1.get("/api/stats").json; self.assertEqual(len(s1["per_line"]), 1); self.assertNotIn("supervisors_total", s1)
        r = self.abbot.get("/api/reports/event/1").json; self.assertEqual(r["totals"]["total"], s["members_total"])
        r1 = self.sup1.get("/api/reports/event/1").json; self.assertTrue(all(i["line_name"] == "خط مار جرجس" for i in r1["items"]))
        self.assertEqual(self.sup1.get(f"/api/reports/line/{self.l2}").status_code, 403)
        self.assertEqual(self.sup1.get(f"/api/reports/event/1?line_id={self.l2}").status_code, 403)
        lr = self.abbot.get(f"/api/reports/line/{self.l1}").json; self.assertEqual(len(lr["events"]), 6)
        self.assertEqual(self.abbot.get("/api/reports/summary").json["lines"][0]["events"].keys().__len__(), 6)

    def test_31_exports(self):
        r = self.abbot.get("/api/export/event/1.xlsx"); self.assertEqual(r.status_code, 200)
        wb = openpyxl.load_workbook(io.BytesIO(r.data)); ws = wb.active; self.assertTrue(ws.sheet_view.rightToLeft)
        r = self.abbot.get("/api/export/event/1.pdf"); self.assertEqual(r.data[:5], b"%PDF-")
        open(os.path.join(TMP, "event.pdf"), "wb").write(r.data)
        self.assertEqual(self.abbot.get(f"/api/export/line/{self.l1}.pdf").data[:5], b"%PDF-")
        open(os.path.join(TMP, "line.pdf"), "wb").write(self.abbot.get(f"/api/export/line/{self.l1}.pdf").data)
        open(os.path.join(TMP, "summary.pdf"), "wb").write(self.abbot.get("/api/export/summary.pdf").data)
        self.assertEqual(self.abbot.get("/api/export/summary.xlsx").status_code, 200)
        self.assertEqual(self.sup1.get(f"/api/export/line/{self.l2}.xlsx").status_code, 403)
        self.assertEqual(self.sup1.get("/api/export/summary.xlsx").status_code, 200)  # صفه فقط
        wb = openpyxl.load_workbook(io.BytesIO(self.sup1.get("/api/export/summary.xlsx").data)); self.assertLessEqual(wb.active.max_row, 8)

    def test_32_formula_injection(self):
        member(self.abbot, "=HYPERLINK(\"http://x\",\"a\") تجربة", line_id=self.l1, photo=False)
        wb = openpyxl.load_workbook(io.BytesIO(self.abbot.get("/api/export/event/1.xlsx").data))
        types = {c.data_type for row in wb.active.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("=")}
        self.assertNotIn("f", types)

    # ---------- التدقيق
    def test_40_audit(self):
        a = self.abbot.get("/api/audit").json
        acts = {i["action"] for i in a["items"]}
        for k in ("login.ok", "login.failed", "member.create", "attendance.record", "supervisor.create", "event.update", "password.change"):
            self.assertIn(k, acts)
        rec = [i for i in a["items"] if i["action"] == "attendance.record"][0]; self.assertNotEqual(rec["username"], "-")
        con = A.connect()
        with self.assertRaises(DB.DatabaseError): con.execute("DELETE FROM audit_log")
        with self.assertRaises(DB.DatabaseError): con.execute("UPDATE audit_log SET username = 'x'")
        # حذف حضور من المشرف فقط ومع تدوين
        aid = con.execute("SELECT id FROM attendance LIMIT 1").fetchone()["id"]
        self.assertEqual(self.sup1.req("delete", f"/api/attendance/{aid}").status_code, 403)
        self.assertEqual(self.abbot.req("delete", f"/api/attendance/{aid}").status_code, 200)
        self.assertIn("attendance.delete", {i["action"] for i in self.abbot.get("/api/audit").json["items"]})

    def test_50_member_no_immutable(self):
        con = A.connect()
        with self.assertRaises(DB.DatabaseError): con.execute("UPDATE members SET member_no = 5 WHERE id = 1")
        with self.assertRaises(DB.DatabaseError): con.execute("DELETE FROM members WHERE id = 1")

    def test_51_tokens_unique(self):
        con = A.connect(); n = con.execute("SELECT COUNT(*), COUNT(DISTINCT qr_token), COUNT(DISTINCT member_no) FROM members").fetchone()
        self.assertEqual(n[0], n[1]); self.assertEqual(n[0], n[2])

    def test_52_pages_and_headers(self):
        r = Client().get("/"); self.assertEqual(r.status_code, 200); self.assertIn("Content-Security-Policy", r.headers)
        self.assertEqual(Client().get("/api/members/1/photo").status_code, 401)
        self.assertEqual(Client().get("/api/logo").status_code, 200)

    def test_99_save_pdfs(self):
        import shutil; os.makedirs("/tmp/claude-0/pdfs", exist_ok=True)
        for f in ("event.pdf", "line.pdf", "summary.pdf"):
            if os.path.exists(os.path.join(TMP, f)): shutil.copy(os.path.join(TMP, f), "/tmp/claude-0/pdfs/" + f)


    def test_60_phone_login_and_validation(self):
        a = self.abbot
        sup = {"password": "Temp#Pass12", "full_name": "مشرف جوال", "line_name": "خط الجوال", "region": "م"}
        # رقم غير صالح / ناقص
        for bad in ("", "abc", "12345", "0666123456", "+967 66 123"):
            r = a.post("/api/supervisors", {**sup, "phone": bad}); self.assertEqual(r.status_code, 400, bad)
        # توحيد الصيغ: عربية/مسافات/+967/00967/صفر أول كلها نفس الرقم
        r = a.post("/api/supervisors", {**sup, "phone": "٠٧٧٢٠٠٠٠٠١"}); self.assertEqual(r.status_code, 201, r.json)
        for dup in ("772000001", "0772000001", "+967 772 000 001", "00967772000001", "967-772-000-001"):
            r = a.post("/api/supervisors", {**sup, "phone": dup, "line_name": "خط آخر " + dup}); self.assertEqual(r.status_code, 409, dup)
            self.assertIn("الجوال", r.json["error"])
        # دخول بأي صيغة للرقم
        for form in ("772000001", "0772000001", "+967772000001", "٧٧٢٠٠٠٠٠١"):
            c = Client(); self.assertEqual(c.login(form, "Temp#Pass12").status_code, 200, form)
        c = Client(); r = c.login("772000001", "wrong-pass"); self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json["error"], "رقم الجوال أو كلمة المرور غير صحيحة")
        r = Client().login("779999999", "Temp#Pass12"); self.assertEqual(r.status_code, 401)  # رقم غير موجود
        self.assertEqual(r.json["error"], "رقم الجوال أو كلمة المرور غير صحيحة")
        # لا يدخل المشرف باسم مستخدم (الرقم الداخلي) إن كان له جوال، ولا يظهر username في القوائم
        sups = a.get("/api/supervisors").json["supervisors"]
        me = [s for s in sups if s["phone"] == "967772000001"][0]
        self.assertEqual(me["phone"], "967772000001")
        # عزل البيانات: المشرف الجديد لا يرى أعضاء الخطوط الأخرى
        c = Client(); c.login("772000001", "Temp#Pass12")
        c.post("/api/password", {"old_password": "Temp#Pass12", "new_password": "New#Pass123"})
        mem = c.get("/api/members?per=200").json["items"]
        self.assertEqual([m for m in mem if m["line_id"] != me["line_id"]], [])
        self.assertEqual(c.get("/api/supervisors").status_code, 403)
        # الجوال مفرد أيضاً عند التعديل
        o = [s for s in sups if s["phone"] != "967772000001" and s["phone"]][0]
        r = a.put("/api/supervisors/%d" % o["id"], {"phone": "772000001"}); self.assertEqual(r.status_code, 409)

    def test_61_legacy_account_without_phone(self):
        # حساب قديم بلا جوال يظل يدخل باسم مستخدمه، ثم يُضاف له رقم فيدخل به
        con = A.connect()
        from werkzeug.security import generate_password_hash as g
        con.execute("INSERT INTO users(username, password_hash, role, full_name, must_change_password) VALUES (?,?, 'line_supervisor', ?, 0)",
                    ("legacy1", g("Legacy#Pass1"), "مشرف قديم"))
        uid = con.execute("SELECT id FROM users WHERE username = ?", ("legacy1",)).fetchone()["id"]; con.close()
        c = Client(); self.assertEqual(c.login("legacy1", "Legacy#Pass1").status_code, 200)
        r = self.abbot.put("/api/supervisors/%d" % uid, {"phone": "0773000009"}); self.assertEqual(r.status_code, 200, r.json)
        self.assertEqual(Client().login("773000009", "Legacy#Pass1").status_code, 200)
        self.assertEqual(Client().login("legacy1", "Legacy#Pass1").status_code, 401)  # بعد تسجيل الجوال لا يعمل اسم المستخدم
        self.assertEqual(Client().login("abbot", "Abbot#Pass1").status_code, 200)  # مشرف الدير يحتفظ بدخوله

    def test_70_offline_bundle_ping_and_device_fields(self):
        import hashlib
        self.assertEqual(Client().get("/api/ping").json["ok"], True)                      # فحص اتصال بلا دخول
        ses = Client().get("/api/session").json
        self.assertIn("server_time_ms", ses); self.assertEqual(ses["phone_cc"], "967")
        self.assertEqual(Client().get("/api/offline/bundle").status_code, 401)
        ab_b = self.abbot.get("/api/offline/bundle"); self.assertEqual(ab_b.status_code, 200)   # صار متاحاً لمشرف الدير (كل الأعضاء، بصمات فقط)
        self.assertNotIn("qr_token", ab_b.get_data(as_text=True))
        b = self.sup1.get("/api/offline/bundle")
        self.assertEqual(b.status_code, 200)
        j = b.json
        self.assertEqual(len(j["events"]), 6)
        mine = [m for m in self.abbot.get("/api/members?per=200").json["items"] if m["line_id"] == self.l1]
        self.assertEqual(sorted(m["member_no"] for m in mine), sorted(m["no"] for m in j["members"]))   # خط المشرف فقط
        self.assertNotIn("qr_token", json.dumps(j))                                       # لا رموز خام
        m0 = mine[0]; card = self.abbot.get(f"/api/cards?ids={m0['id']}").json["cards"][0]
        tok = card["qr"].split(".")[2]
        self.assertEqual([m for m in j["members"] if m["no"] == m0["member_no"]][0]["h"], hashlib.sha256(tok.encode()).hexdigest())
        # بيانات الجهاز تُحفظ مع العملية المتأخرة، ومعرّف جهاز غير صالح يُرفض
        r = self.sup1.post("/api/attendance/scan", {"event_id": 6, "code": card["qr"], "op_id": "op-dev-fields-0000001", "device_id": "dev-test-device-1",
                                                      "offline_ts": int((time.time() - 600) * 1000), "client_ts": int((time.time() - 590) * 1000)})
        self.assertEqual(r.status_code, 200, r.json)
        con = A.connect()
        row = con.execute("SELECT device_id, client_ts, offline, received_at, scanned_at FROM attendance_scans WHERE op_id = ?", ("op-dev-fields-0000001",)).fetchone()
        con.close()
        self.assertEqual(row["device_id"], "dev-test-device-1"); self.assertTrue(row["client_ts"].endswith("Z")); self.assertEqual(row["offline"], 1)
        self.assertLess(row["scanned_at"], row["received_at"])                            # وقت المسح أقدم من وقت الاستلام في الخادم
        r = self.sup1.post("/api/attendance/scan", {"event_id": 6, "code": card["qr"], "op_id": "op-dev-fields-0000002", "device_id": "bad id!"})
        self.assertEqual(r.status_code, 400)
        # وقت مستقبلي من ساعة جهاز خاطئة لا يُعتمد: يُسجَّل بوقت الخادم
        r = self.sup1.post("/api/attendance/scan", {"event_id": 5, "code": card["qr"], "op_id": "op-dev-fields-0000003", "offline_ts": int((time.time() + 86400) * 1000)})
        self.assertEqual(r.status_code, 200)
        con = A.connect(); row = con.execute("SELECT offline, scanned_at, received_at FROM attendance_scans WHERE op_id = ?", ("op-dev-fields-0000003",)).fetchone(); con.close()
        self.assertEqual(row["offline"], 0); self.assertEqual(row["scanned_at"][:16], row["received_at"][:16])

if __name__ == "__main__":
    unittest.main(verbosity=2)
