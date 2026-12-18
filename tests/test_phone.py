import io, json, os, sys, tempfile, unittest

TMP = tempfile.mkdtemp()
os.environ["DEIR_DATA_DIR"] = TMP
os.environ["DEIR_BACKUP_EVERY_HOURS"] = "0"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A  # noqa: E402


class C:
    def __init__(self):
        self.c = A.app.test_client(); self.csrf = self.c.get("/api/session").json["csrf"]
    def h(self, op=None):
        h = {"X-CSRF-Token": self.csrf}
        if op: h["X-Op-Id"] = op
        return h
    def post(self, u, js=None, op=None, **kw): return self.c.post(u, headers=self.h(op), **({"json": js} if js is not None else {}), **kw)
    def put(self, u, js=None, op=None, **kw): return self.c.put(u, headers=self.h(op), **({"json": js} if js is not None else {}), **kw)
    def get(self, u): return self.c.get(u)
    def login(self, p, pw):
        x = self.post("/api/login", {"phone": p, "password": pw}); self.csrf = x.json.get("csrf", self.csrf); return x


def mem(c, **f):
    d = {"full_name": "عضو تجريبي كامل", "region": "ح", "age": "15"}; d.update({k: str(v) for k, v in f.items() if v is not None})
    return c.post("/api/members", data=d, content_type="multipart/form-data")
def upd(c, mid, **f):
    return c.put(f"/api/members/{mid}", data={k: str(v) for k, v in f.items()}, content_type="multipart/form-data")


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        A.DB_PATH = __import__("pathlib").Path(tempfile.mkdtemp()) / "deir.db"   # قاعدة خاصة بكل ملف: `unittest discover` يشغّل الجميع في عملية واحدة
        A.init_db()
        cls.ab = C(); cls.ab.post("/api/setup", {"username": "abbot", "password": "Abbot#Pass1", "full_name": "مشرف الدير"}); cls.ab.login("abbot", "Abbot#Pass1")
        cls.sup = {}; cls.line = {}
        for ph, ln in (("771500001", "خط أ"), ("771500002", "خط ب")):
            r = cls.ab.post("/api/supervisors", {"phone": ph, "password": "Temp#Pass12", "full_name": "مشرف " + ln, "line_name": ln, "region": "م"})
            cls.line[ln] = r.json["line_id"]
            c = C(); c.login(ph, "Temp#Pass12"); c.post("/api/password", {"old_password": "Temp#Pass12", "new_password": "New#Pass1234"}); cls.sup[ln] = c
        cls.con = A.connect()

    def test_01_phone_required_and_validated(self):
        a = self.sup["خط أ"]
        r = mem(a, full_name="أول عضو جديد"); self.assertEqual(r.status_code, 400); self.assertIn("رقم الجوال", r.json["error"])
        self.assertEqual(mem(a, full_name="أول عضو جديد", phone="  ").status_code, 400)
        self.assertEqual(mem(a, full_name="أول عضو جديد", phone="12345").status_code, 400)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM members WHERE full_name = 'أول عضو جديد'").fetchone()[0], 0)
        r = mem(a, full_name="أول عضو جديد", phone="٠٧٧١٢٣٤٥٦٧"); self.assertEqual(r.status_code, 201, r.json)   # أرقام عربية وصفر أول
        m = r.json["member"]
        self.assertEqual(m["phone"], "967771234567")
        self.assertFalse(m["wa_consent"]); self.assertIsNone(m["wa_consent_at"])   # الافتراضي: غير موافق

    def test_02_unique_phone_everywhere(self):
        a, b = self.sup["خط أ"], self.sup["خط ب"]
        r = mem(b, full_name="ثاني عضو جديد", phone="+967 771 234 567")
        self.assertEqual(r.status_code, 409); self.assertEqual(r.json.get("code"), "phone_taken")
        self.assertNotIn("أول", json.dumps(r.json, ensure_ascii=False))   # لا نكشف صاحب الرقم لخط آخر
        ok = mem(b, full_name="ثاني عضو جديد", phone="771234568").json["member"]
        r = upd(b, ok["id"], full_name="ثاني عضو جديد", region="ح", age=15, phone="0771234567")
        self.assertEqual(r.status_code, 409)
        with self.assertRaises(Exception):   # على مستوى القاعدة أيضاً
            self.con.execute("UPDATE members SET phone = '967771234567' WHERE id = ?", (ok["id"],))

    def test_03_consent_optional_timestamps_and_withdrawal(self):
        a = self.sup["خط أ"]
        m = mem(a, full_name="ثالث عضو جديد", phone="771234569", wa_consent="1").json["member"]
        self.assertTrue(m["wa_consent"]); self.assertTrue(m["wa_consent_at"]); self.assertIsNone(m["wa_withdrawn_at"])
        ann = self.ab.post("/api/wa/announcements", {"title": "مناسبة", "event_date": "2026-12-01"}).json["id"]
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM wa_deliveries WHERE announcement_id = ? AND member_id = ?", (ann, m["id"])).fetchone()[0], 1)
        r = upd(a, m["id"], full_name="ثالث عضو جديد", region="ح", age=15, phone="771234569", wa_consent="0")
        self.assertEqual(r.status_code, 200, r.json); mm = r.json["member"]
        self.assertFalse(mm["wa_consent"]); self.assertIsNone(mm["wa_consent_at"]); self.assertTrue(mm["wa_withdrawn_at"])
        st = self.con.execute("SELECT status FROM wa_deliveries WHERE announcement_id = ? AND member_id = ?", (ann, m["id"])).fetchone()[0]
        self.assertEqual(st, "skipped")                      # لا تنبيه لمن سحب موافقته
        ann2 = self.ab.post("/api/wa/announcements", {"title": "مناسبة 2"}).json["id"]
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM wa_deliveries WHERE announcement_id = ? AND member_id = ?", (ann2, m["id"])).fetchone()[0], 0)
        r = upd(a, m["id"], full_name="ثالث عضو جديد", region="ح", age=15, phone="771234569", wa_consent="1")
        self.assertTrue(r.json["member"]["wa_consent_at"]); self.assertIsNone(r.json["member"]["wa_withdrawn_at"])   # تغيير لاحق مسموح
        acts = [x[0] for x in self.con.execute("SELECT action FROM audit_log WHERE entity = 'member' AND entity_id = ?", (str(m["id"]),)).fetchall()]
        self.assertIn("member.update", acts)

    def test_04_legacy_members_kept_flagged_and_completable(self):
        a = self.sup["خط أ"]
        m = mem(a, full_name="رابع عضو قديم", phone="771234570").json["member"]
        self.con.execute("UPDATE members SET phone = NULL WHERE id = ?", (m["id"],))     # عضو قديم بلا رقم
        g = a.get(f"/api/members/{m['id']}").json["member"]
        self.assertTrue(g["phone_missing"]); self.assertTrue(g["active"])
        r = upd(a, m["id"], full_name="رابع عضو قديم", region="الحي الجديد", age=16)       # تعديل غير الرقم لا يُمنع
        self.assertEqual(r.status_code, 200, r.json); self.assertTrue(r.json["member"]["phone_missing"])
        lst = a.get("/api/members?no_phone=1").json
        self.assertIn(m["id"], [x["id"] for x in lst["items"]]); self.assertGreaterEqual(lst["missing_phone"], 1)
        r = upd(a, m["id"], full_name="رابع عضو قديم", region="الحي الجديد", age=16, wa_consent="1")
        self.assertEqual(r.status_code, 400)                                               # لا موافقة بلا رقم
        r = upd(a, m["id"], full_name="رابع عضو قديم", region="الحي الجديد", age=16, phone="771234570")
        self.assertEqual(r.status_code, 200); self.assertFalse(r.json["member"]["phone_missing"])
        self.assertEqual(upd(a, m["id"], full_name="رابع عضو قديم", region="ح", age=16, phone="").status_code, 400)   # لا يُزال رقم مسجّل
        self.assertNotIn(m["id"], [x["id"] for x in a.get("/api/members?no_phone=1").json["items"]])

    def test_05_cards_have_phone_and_line_targeting(self):
        a, b = self.sup["خط أ"], self.sup["خط ب"]
        ma = mem(a, full_name="خامس عضو جديد", phone="771234571", wa_consent="1").json["member"]
        mb = mem(b, full_name="سادس عضو جديد", phone="771234572", wa_consent="1").json["member"]
        cards = a.get(f"/api/cards?ids={ma['id']}").json["cards"]
        self.assertEqual(cards[0]["phone"], "967771234571")
        ann = self.ab.post("/api/wa/announcements", {"title": "خط ب فقط", "line_id": self.line["خط ب"]}).json
        ids = [r[0] for r in self.con.execute("SELECT member_id FROM wa_deliveries WHERE announcement_id = ?", (ann["id"],)).fetchall()]
        self.assertIn(mb["id"], ids); self.assertNotIn(ma["id"], ids)
        # المزامنة اللاحقة تلتزم بالخط نفسه
        self.ab.post(f"/api/wa/announcements/{ann['id']}/sync")
        ids = [r[0] for r in self.con.execute("SELECT member_id FROM wa_deliveries WHERE announcement_id = ?", (ann["id"],)).fetchall()]
        self.assertNotIn(ma["id"], ids)

    def test_06_offline_replay_merges_phone(self):
        a = self.sup["خط أ"]
        m = mem(a, full_name="سابع عضو جديد", phone="771234573", op="op-phone-0000000001").json["member"] if False else mem(a, full_name="سابع عضو جديد", phone="771234573").json["member"]
        base = {"full_name": m["full_name"], "region": m["region"], "age": m["age"], "phone": "967771234573", "wa_consent": 0}
        upd(self.ab, m["id"], full_name=m["full_name"], region=m["region"], age=m["age"], phone="771234580")     # جهاز آخر غيّر الرقم
        r = a.put(f"/api/members/{m['id']}", op="op-phone-0000000002", data={"full_name": m["full_name"], "region": m["region"], "age": "17", "phone": "771234579",
                  "wa_consent": "1", "_base": json.dumps(base)}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 200, r.json); mm = r.json["member"]
        self.assertEqual(mm["phone"], "967771234580")                       # الرقم تعارض ⇒ بقيت قيمة الخادم
        self.assertEqual([c["field"] for c in r.json["conflicts"]], ["phone"])
        self.assertEqual(mm["age"], 17); self.assertTrue(mm["wa_consent"])   # ما لم يتعارض طُبّق

if __name__ == "__main__":
    unittest.main(verbosity=2)
