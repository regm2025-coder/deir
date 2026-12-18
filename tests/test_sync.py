import io, json, os, sys, tempfile, unittest

TMP = tempfile.mkdtemp()
os.environ["DEIR_DATA_DIR"] = TMP
os.environ["DEIR_BACKUP_EVERY_HOURS"] = "0"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A  # noqa: E402
from PIL import Image  # noqa: E402


def png():
    b = io.BytesIO(); Image.new("RGB", (120, 160), (190, 150, 60)).save(b, "PNG"); b.seek(0); return b


_PH = [770000000]
def next_phone():
    _PH[0] += 1
    return str(_PH[0])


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


def form(**f):
    d = {k: str(v) for k, v in f.items()}; d.setdefault("phone", next_phone()); d["photo"] = (png(), "p.png"); return d


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        A.DB_PATH = __import__("pathlib").Path(tempfile.mkdtemp()) / "deir.db"   # قاعدة خاصة بكل ملف: `unittest discover` يشغّل الجميع في عملية واحدة
        A.init_db()
        cls.ab = C(); cls.ab.post("/api/setup", {"username": "abbot", "password": "Abbot#Pass1", "full_name": "مشرف الدير"}); cls.ab.login("abbot", "Abbot#Pass1")
        r = cls.ab.post("/api/supervisors", {"phone": "771500001", "password": "Temp#Pass12", "full_name": "مشرف أ", "line_name": "خط أ", "region": "م"})
        cls.line = r.json["line_id"]
        cls.sup = C(); cls.sup.login("771500001", "Temp#Pass12"); cls.sup.post("/api/password", {"old_password": "Temp#Pass12", "new_password": "New#Pass1234"})
        cls.con = A.connect()

    def mk(self, c, name, op, **kw):
        return c.post("/api/members", op=op, data=form(full_name=name, region="الحي", age=20, line_id=self.line, **kw), content_type="multipart/form-data")

    def test_01_create_is_idempotent(self):
        r1 = self.mk(self.sup, "يوسف عادل سمعان", "op-create-0000000001")
        r2 = self.mk(self.sup, "يوسف عادل سمعان", "op-create-0000000001")
        self.assertEqual((r1.status_code, r2.status_code), (201, 201))
        self.assertEqual(r2.headers.get("X-Replayed"), "1")
        self.assertEqual(r1.json["member"]["id"], r2.json["member"]["id"])
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM members WHERE full_name = 'يوسف عادل سمعان'").fetchone()[0], 1)

    def test_02_field_level_merge_no_data_loss(self):
        mid = self.mk(self.sup, "مرقس بولس جرجس", "op-create-0000000002").json["member"]["id"]
        base = {"full_name": "مرقس بولس جرجس", "region": "الحي", "age": 20}
        # جهاز آخر عدّل المنطقة والعمر على الخادم أثناء غياب هذا الجهاز
        self.ab.put(f"/api/members/{mid}", data=form(full_name="مرقس بولس جرجس", region="الشمال", age=21, line_id=self.line), content_type="multipart/form-data")
        # الجهاز الذي كان دون إنترنت: غيّر الاسم والمنطقة (قيمة مختلفة) ولم يمس العمر
        r = self.sup.put(f"/api/members/{mid}", op="op-update-000000002", data={**form(full_name="مرقس بولس جرجس الأول", region="الجنوب", age=20, line_id=self.line), "_base": json.dumps(base)},
                         content_type="multipart/form-data")
        self.assertEqual(r.status_code, 200, r.json)
        m = r.json["member"]
        self.assertEqual(m["full_name"], "مرقس بولس جرجس الأول")      # تعديل لم يتعارض ⇒ طُبّق
        self.assertEqual(m["age"], 21)                                   # عدّله الآخر فقط ⇒ لم يُدَس
        self.assertEqual(m["region"], "الشمال")                          # تعارض ⇒ بقيت قيمة الخادم
        self.assertEqual([c["field"] for c in r.json["conflicts"]], ["region"])
        self.assertEqual(r.json["conflicts"][0]["mine"], "الجنوب")       # القيمة المحلية لم تضع
        rows = self.con.execute("SELECT details FROM audit_log WHERE action = 'member.conflict'").fetchall()
        self.assertTrue(any("الجنوب" in x["details"] for x in rows))
        r2 = self.sup.put(f"/api/members/{mid}", op="op-update-000000002", data=form(full_name="x y", region="z", age=5, line_id=self.line), content_type="multipart/form-data")
        self.assertEqual(r2.headers.get("X-Replayed"), "1")

    def test_03_line_merge(self):
        base = {"name": "خط أ", "region": "م", "supervisor_id": None}
        lid = self.line
        cur = self.con.execute("SELECT supervisor_id FROM lines WHERE id = ?", (lid,)).fetchone()[0]
        base["supervisor_id"] = cur
        self.ab.put(f"/api/lines/{lid}", {"name": "خط أ", "region": "منطقة جديدة"})
        r = self.ab.put(f"/api/lines/{lid}", {"name": "خط أ المعدّل", "region": "منطقة أخرى", "_base": base}, op="op-line-0000000003")
        self.assertEqual(r.status_code, 200, r.json)
        row = self.con.execute("SELECT name, region FROM lines WHERE id = ?", (lid,)).fetchone()
        self.assertEqual((row["name"], row["region"]), ("خط أ المعدّل", "منطقة جديدة"))
        self.assertEqual([c["field"] for c in r.json["conflicts"]], ["region"])

    def test_04_official_cannot_exceed_permissions_on_replay(self):
        oid = {o["full_name"]: o["id"] for o in self.ab.get("/api/org").json["officials"]}["سالم عبدالله بافضل"]
        self.assertEqual(self.ab.post(f"/api/org/officials/{oid}/account", {"phone": "771500002", "password": "Temp#Pass12"}).status_code, 201)
        o = C(); o.login("771500002", "Temp#Pass12"); o.post("/api/password", {"old_password": "Temp#Pass12", "new_password": "New#Pass1234"})
        self.ab.put(f"/api/permissions/{oid}", {"section": "members", "actions": ["view"]})
        mid = self.con.execute("SELECT id FROM members LIMIT 1").fetchone()[0]
        d = dict(form(full_name="اسم جديد كامل", region="ر", age=22, line_id=self.line))
        r = o.put(f"/api/members/{mid}", op="op-official-00000004", data=d, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM sync_ops WHERE op_id = 'op-official-00000004'").fetchone()[0], 0)  # الرفض لا يُخزَّن
        self.ab.put(f"/api/permissions/{oid}", {"section": "members", "actions": ["view", "edit"]})
        r = o.put(f"/api/members/{mid}", op="op-official-00000004", data=dict(form(full_name="اسم جديد كامل", region="ر", age=22, line_id=self.line)), content_type="multipart/form-data")
        self.assertEqual(r.status_code, 200, r.json)
        self.assertEqual(o.get("/api/offline/bundle").status_code, 403)   # لا «إضافة حضور» ⇒ لا حزمة مسح
        self.ab.put(f"/api/permissions/{oid}", {"section": "attendance", "actions": ["view", "add"]})
        b = o.get("/api/offline/bundle"); self.assertEqual(b.status_code, 200)
        self.assertGreaterEqual(len(b.json["members"]), 2)
        self.assertNotIn("qr_token", json.dumps(b.json))

    def test_05_prefetch_cards_not_audited_as_print(self):
        ids = ",".join(str(r[0]) for r in self.con.execute("SELECT id FROM members").fetchall())
        n0 = self.con.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'cards.print'").fetchone()[0]
        self.assertEqual(self.ab.get(f"/api/cards?ids={ids}&prefetch=1").status_code, 200)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'cards.print'").fetchone()[0], n0)
        self.assertGreaterEqual(self.con.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'offline.prefetch.cards'").fetchone()[0], 1)

    def test_06_bad_op_id_and_other_user_isolation(self):
        r = self.mk(self.sup, "كيرلس سمير فرج", "short")
        self.assertEqual(r.status_code, 400)
        r1 = self.ab.put(f"/api/lines/{self.line}", {"name": "خط أ المعدّل"}, op="op-shared-00000000006")
        self.assertEqual(r1.status_code, 200)
        # المعرّف نفسه من مستخدم آخر لا يعيد نتيجة الأول
        r2 = self.sup.put(f"/api/lines/{self.line}", {"name": "غير مسموح"}, op="op-shared-00000000006")
        self.assertNotEqual(r2.headers.get("X-Replayed"), "1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
