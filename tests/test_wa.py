import os, sys, tempfile, unittest, io

TMP = tempfile.mkdtemp()
os.environ["DEIR_DATA_DIR"] = TMP
os.environ["DEIR_BACKUP_EVERY_HOURS"] = "0"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A  # noqa: E402
from PIL import Image  # noqa: E402


_PH = [770000000]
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


def png():
    b = io.BytesIO(); Image.new("RGB", (200, 260), (190, 150, 60)).save(b, "PNG"); b.seek(0); return b


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        A.DB_PATH = __import__("pathlib").Path(tempfile.mkdtemp()) / "deir.db"   # قاعدة خاصة بكل ملف: `unittest discover` يشغّل الجميع في عملية واحدة
        A.init_db()
        cls.ab = C(); cls.ab.post("/api/setup", {"username": "abbot", "password": "Abbot#Pass1", "full_name": "مشرف الدير"}); cls.ab.login("abbot", "Abbot#Pass1")
        cls.sup = {}
        for ph, ln in (("771500001", "خط أ"), ("771500002", "خط ب")):
            r = cls.ab.post("/api/supervisors", {"phone": ph, "password": "Temp#Pass12", "full_name": "مشرف " + ln, "line_name": ln, "region": "م"}); assert r.status_code == 201, r.json
            c = C(); c.login(ph, "Temp#Pass12"); c.post("/api/password", {"old_password": "Temp#Pass12", "new_password": "New#Pass1234"}); cls.sup[ln] = c
        cls.mem = {}
        for i, (nm, ln) in enumerate((("مينا جرجس سمعان", "خط أ"), ("بيشوي سمير فهمي", "خط أ"), ("كيرلس ناجي عادل", "خط ب"), ("مرقس يوسف ثابت", "خط ب"))):
            r = cls.sup[ln].post("/api/members", data={"full_name": nm, "region": "ح", "age": "15", "phone": next_phone(), "photo": (png(), "a.png")}, content_type="multipart/form-data")
            assert r.status_code == 201, r.json
            cls.mem[nm.split()[0]] = r.json["member"]["id"]
        cls.con = A.connect()
        cls.con.execute("UPDATE members SET phone = NULL")   # أعضاء قدامى بلا أرقام (حالة الترقية)

    def consent(self, name, line, phone="0771234567", on=True):
        r = self.sup[line].put(f"/api/wa/members/{self.mem[name]}", {"phone": phone, "consent": on}); self.assertEqual(r.status_code, 200, r.json); return r

    def test_01_consent_scope_and_validation(self):
        self.assertEqual(self.sup["خط ب"].put(f"/api/wa/members/{self.mem['مينا']}", {"phone": "0771234567", "consent": True}).status_code, 403)  # عضو خط آخر
        self.assertEqual(self.sup["خط أ"].put(f"/api/wa/members/{self.mem['مينا']}", {"consent": True}).status_code, 400)  # لا رقم
        self.assertEqual(self.sup["خط أ"].put(f"/api/wa/members/{self.mem['مينا']}", {"phone": "123", "consent": True}).status_code, 400)
        r = self.consent("مينا", "خط أ", "0771234567"); self.assertEqual(r.json["phone"], "967771234567")
        self.consent("كيرلس", "خط ب", "771234568")
        lst = self.sup["خط أ"].get("/api/wa/members").json["items"]
        self.assertEqual({x["full_name"] for x in lst}, {"مينا جرجس سمعان", "بيشوي سمير فهمي"})  # نطاق الخط فقط

    def test_02_announcement_only_consenting_and_groups(self):
        self.assertEqual(self.sup["خط أ"].post("/api/wa/announcements", {"title": "قداس"}).status_code, 403)  # المشرف لا ينشئ
        r = self.ab.post("/api/wa/announcements", {"title": "قداس العيد", "event_date": "2026-12-25", "event_time": "07:30", "location": "الكنيسة"})
        self.assertEqual(r.status_code, 201, r.json); self.assertEqual(r.json["recipients"], 2)
        aid = r.json["id"]
        d = self.ab.get(f"/api/wa/announcements/{aid}").json
        names = {x["full_name"] for x in d["items"]}
        self.assertEqual(names, {"مينا جرجس سمعان", "كيرلس ناجي عادل"})
        self.assertEqual({x["group"] for x in d["items"]}, {"خط أ", "خط ب"})
        self.assertEqual({x["full_name"] for x in d["excluded"]}, {"بيشوي سمير فهمي", "مرقس يوسف ثابت"})
        self.assertTrue(all(x["status"] == "pending" for x in d["items"]))
        self.assertIn("2026-12-25", d["announcement"]["message"]); self.assertIn("{الاسم}", d["announcement"]["message"])
        self.assertTrue(all(x["url"].startswith("https://wa.me/967771234") for x in d["items"]))
        # المشرف يرى خطه فقط
        ds = self.sup["خط أ"].get(f"/api/wa/announcements/{aid}").json
        self.assertEqual([x["full_name"] for x in ds["items"]], ["مينا جرجس سمعان"]); self.assertEqual(ds["counts"]["total"], 1)
        type(self).aid = aid; type(self).did = ds["items"][0]["id"]

    def test_03_sent_requires_open_then_confirmation(self):
        c = self.sup["خط أ"]
        self.assertEqual(c.post(f"/api/wa/deliveries/{self.did}/status", {"status": "sent"}).status_code, 409)  # لم يفتح واتساب
        r = c.post(f"/api/wa/deliveries/{self.did}/open"); self.assertEqual(r.status_code, 200)
        self.assertIn("wa.me/967771234567?text=", r.json["url"]); self.assertIn("%D9%85%D9%8A%D9%86%D8%A7", r.json["url"])  # الاسم الأول مخصَّص
        self.assertEqual(r.json["status"], "opened")  # الفتح ≠ الإرسال
        self.assertEqual(c.get(f"/api/wa/announcements/{self.aid}").json["counts"]["sent"], 0)
        self.assertEqual(c.post(f"/api/wa/deliveries/{self.did}/status", {"status": "sent"}).status_code, 200)
        self.assertEqual(c.get(f"/api/wa/announcements/{self.aid}").json["counts"]["sent"], 1)
        self.assertEqual(c.post(f"/api/wa/deliveries/{self.did}/status", {"status": "failed"}).status_code, 409)  # لا تراجع عن المؤكَّد
        self.assertEqual(self.sup["خط ب"].post(f"/api/wa/deliveries/{self.did}/open").status_code, 403)  # خط آخر
        self.assertGreaterEqual(self.con.execute("SELECT COUNT(*) FROM audit_log WHERE action IN ('wa.open','wa.status')").fetchone()[0], 2)

    def test_04_withdraw_consent_blocks_sending(self):
        c = self.sup["خط أ"]; self.consent("بيشوي", "خط أ", "0771234569")
        # إعلان جديد ثم سحب الموافقة قبل الإرسال
        aid = self.ab.post("/api/wa/announcements", {"title": "اجتماع"}).json["id"]
        did = [x for x in c.get(f"/api/wa/announcements/{aid}").json["items"] if x["full_name"].startswith("بيشوي")][0]["id"]
        self.consent("بيشوي", "خط أ", "0771234569", on=False)
        r = c.post(f"/api/wa/deliveries/{did}/open"); self.assertEqual(r.status_code, 409)
        self.assertEqual(c.post(f"/api/wa/deliveries/{did}/status", {"status": "sent"}).status_code, 409)
        it = [x for x in c.get(f"/api/wa/announcements/{aid}").json["items"] if x["id"] == did][0]
        self.assertEqual(it["status"], "skipped"); self.assertIsNone(it["url"])
        # إعادة الموافقة ثم sync تعيده «لم يُبلَّغ»
        self.consent("بيشوي", "خط أ", "0771234569", on=True)
        self.assertEqual(self.ab.post(f"/api/wa/announcements/{aid}/sync").status_code, 200)
        it = [x for x in c.get(f"/api/wa/announcements/{aid}").json["items"] if x["id"] == did][0]
        self.assertEqual(it["status"], "pending")

    def test_05_db_level_blocks_non_consenting(self):
        mid = self.mem["مرقس"]  # لم يوافق
        with self.assertRaises(Exception):
            self.con.execute("INSERT INTO wa_deliveries(announcement_id, member_id, line_id, group_label, phone, status) VALUES (?,?,?,?,?, 'pending')",
                             (self.aid, mid, 1, "x", "967771234500"))
        # لا يصير «sent» من «pending» مباشرة حتى لو تجاوز أحدٌ الخادم
        row = self.con.execute("SELECT id FROM wa_deliveries WHERE status = 'pending' LIMIT 1").fetchone()
        with self.assertRaises(Exception):
            self.con.execute("UPDATE wa_deliveries SET status = 'sent' WHERE id = ?", (row["id"],))

    def test_06_history_and_permissions_for_officials(self):
        h = self.ab.get("/api/wa/announcements").json
        self.assertGreaterEqual(len(h["items"]), 2); self.assertTrue(h["can_create"])
        self.assertEqual(h["items"][-1]["title"], "قداس العيد"); self.assertEqual(h["items"][-1]["counts"]["sent"], 1)
        # مسؤول بلا صلاحية ⇒ 403 ثم بحسب المنح
        oid = {o["full_name"]: o["id"] for o in self.ab.get("/api/org").json["officials"]}["سالم عبدالله بافضل"]
        self.assertEqual(self.ab.post(f"/api/org/officials/{oid}/account", {"phone": "771500009", "password": "Temp#Pass12"}).status_code, 201)
        o = C(); o.login("771500009", "Temp#Pass12"); o.post("/api/password", {"old_password": "Temp#Pass12", "new_password": "New#Pass1234"})
        self.assertEqual(o.get("/api/wa/announcements").status_code, 403)
        self.ab.put(f"/api/permissions/{oid}", {"section": "whatsapp", "actions": ["view"]})
        self.assertEqual(o.get("/api/wa/announcements").status_code, 200)
        self.assertEqual(o.post("/api/wa/announcements", {"title": "س"}).status_code, 403)
        self.assertEqual(o.post(f"/api/wa/deliveries/{self.did}/open").status_code, 403)
        self.ab.put(f"/api/permissions/{oid}", {"section": "whatsapp", "actions": ["view", "add", "edit"]})
        self.assertEqual(o.post("/api/wa/announcements", {"title": "إعلان المسؤول"}).status_code, 201)

    def test_07_validation(self):
        self.assertEqual(self.ab.post("/api/wa/announcements", {"title": ""}).status_code, 400)
        self.assertEqual(self.ab.post("/api/wa/announcements", {"title": "س", "event_date": "غدا"}).status_code, 400)
        self.assertEqual(self.ab.post("/api/wa/announcements", {"title": "س", "event_time": "7pm"}).status_code, 400)

    def test_08_large_line_split_into_batches(self):
        lid = self.con.execute("SELECT line_id FROM members WHERE id = ?", (self.mem["مينا"],)).fetchone()["line_id"]
        c = self.sup["خط أ"]
        for i in range(6):
            r = c.post("/api/members", data={"full_name": f"عضو{chr(0x0661 + i)} اختبار كبير", "region": "ح", "age": "20", "phone": next_phone(), "photo": (png(), "a.png")}, content_type="multipart/form-data")
            self.assertEqual(r.status_code, 201, r.json)
            self.assertEqual(c.put(f"/api/wa/members/{r.json['member']['id']}", {"phone": f"07712340{i}0", "consent": True}).status_code, 200)
        aid = self.ab.post("/api/wa/announcements", {"title": "دفعات", "group_size": 5}).json["id"]
        d = c.get(f"/api/wa/announcements/{aid}").json
        groups = sorted({x["group"] for x in d["items"] if x["line"] == "خط أ"})
        self.assertEqual(len(groups), 2); self.assertTrue(all("دفعة" in g for g in groups))
        self.assertLessEqual(max(sum(1 for x in d["items"] if x["group"] == g) for g in groups), 5)


if __name__ == "__main__":
    unittest.main(verbosity=2)
