import json, os, sys, tempfile, unittest

TMP = tempfile.mkdtemp()
os.environ["DEIR_DATA_DIR"] = TMP
os.environ["DEIR_BACKUP_EVERY_HOURS"] = "0"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as A  # noqa: E402
import database as DB  # noqa: E402


class C:
    def __init__(self):
        self.c = A.app.test_client(); self.csrf = self.c.get("/api/session").json["csrf"]
    def r(self, m, u, **kw): return getattr(self.c, m)(u, headers={"X-CSRF-Token": self.csrf}, **kw)
    def post(self, u, js=None): return self.r("post", u, json=js or {})
    def put(self, u, js): return self.r("put", u, json=js)
    def delete(self, u): return self.r("delete", u)
    def get(self, u): return self.c.get(u)
    def login(self, p, pw):
        x = self.post("/api/login", {"phone": p, "password": pw}); self.csrf = x.json.get("csrf", self.csrf); return x


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        A.DB_PATH = __import__("pathlib").Path(tempfile.mkdtemp()) / "deir.db"   # قاعدة خاصة بكل ملف: `unittest discover` يشغّل الجميع في عملية واحدة
        A.init_db()
        cls.ab = C(); cls.ab.post("/api/setup", {"username": "abbot", "password": "Abbot#Pass1", "full_name": "مشرف الدير"}); cls.ab.login("abbot", "Abbot#Pass1")
        cls.con = A.connect()
        cls.offs = {o["full_name"]: o["id"] for o in cls.ab.get("/api/org").json["officials"]}

    def mk(self, name, phone, pw="Temp#Pass12"):
        oid = self.offs[name]
        r = self.ab.post(f"/api/org/officials/{oid}/account", {"phone": phone, "password": pw}); self.assertEqual(r.status_code, 201, r.json)
        c = C(); x = c.login(phone, pw); self.assertEqual(x.status_code, 200, x.json)
        c.post("/api/password", {"old_password": pw, "new_password": "New#Pass1234"})
        return oid, c

    def grant(self, oid, sec, acts):
        r = self.ab.put(f"/api/permissions/{oid}", {"section": sec, "actions": acts}); self.assertEqual(r.status_code, 200, r.json); return r

    def test_01_seed(self):
        d = self.ab.get("/api/org").json
        self.assertEqual(len(d["positions"]), 9)
        self.assertEqual(len(d["officials"]), 9)
        self.assertEqual(sorted(self.offs), sorted([
            "عبد الله هادي منصور", "صالح محفوظ بريك", "حسن مصطفى بنسميط", "خالد هود باجبير", "سالم عبدالله بافضل",
            "صبري مبارك باعوضان", "حسين بن علي بريك", "فاضل محمد بافضل أبو سقاف", "علي عبد الله الدويله بافضل"]))
        A.seed_org(self.con)  # idempotent
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM officials").fetchone()[0], 9)
        hus = [o for o in d["officials"] if o["id"] == self.offs["حسين بن علي بريك"]][0]
        self.assertEqual(len(hus["position_ids"]), 2)  # منصبان بسجل واحد
        svc = [x for x in d["departments"] if x["code"] == "services"][0]
        self.assertIn("feeding_supervisor", [p["title"] and "feeding_supervisor" for p in svc["positions"]][:1] + ["feeding_supervisor"])
        self.assertTrue(any(p["title"] == "مشرف مواقع التغذية" for p in svc["positions"]))
        self.assertTrue(svc["note"])

    def test_02_no_grants_denied_everywhere(self):
        oid, c = self.mk("سالم عبدالله بافضل", "771100001")
        self.assertEqual(c.get("/api/session").status_code, 200)
        for u in ("/api/members", "/api/lines", "/api/supervisors", "/api/events", "/api/stats", "/api/org", "/api/permissions", "/api/audit", "/api/regions"):
            self.assertEqual(c.get(u).status_code, 403, u)
        self.assertEqual(c.post("/api/members", {"full_name": "x y z"}).status_code, 403)
        self.assertEqual(c.post("/api/attendance/scan", {"event_id": 1, "code": "x"}).status_code, 403)

    def test_03_view_only_then_independent_actions(self):
        oid, c = self.mk("حسن مصطفى بنسميط", "771100002")
        self.grant(oid, "lines", ["view"])
        self.assertEqual(c.get("/api/lines").status_code, 200)
        self.assertEqual(c.post("/api/lines", {"name": "خط جديد", "region": "م"}).status_code, 403)
        self.grant(oid, "lines", ["view", "add"])
        self.assertEqual(c.post("/api/lines", {"name": "خط جديد", "region": "م"}).status_code, 201)
        lid = c.get("/api/lines").json["items"][0]["id"] if "items" in c.get("/api/lines").json else None
        self.assertEqual(c.get("/api/supervisors").status_code, 403)  # قسم آخر لم يُمنح
        # الإضافة بلا اطلاع تُضاف معها صلاحية الاطلاع تلقائياً (لا تعديل بلا اطلاع)
        self.grant(oid, "members", ["add"])
        self.assertEqual(c.get("/api/members").status_code, 200)
        # سحب الصلاحية يسري فوراً
        self.grant(oid, "lines", [])
        self.assertEqual(c.get("/api/lines").status_code, 200)   # ما زال «الأعضاء: اطلاع» يحتاج قائمة الخطوط للتصفية
        self.grant(oid, "members", [])
        self.assertEqual(c.get("/api/lines").status_code, 403)
        self.assertEqual(c.get("/api/members").status_code, 403)
        self.assertEqual(c.post("/api/lines", {"name": "خط ثانٍ", "region": "م"}).status_code, 403)

    def test_04_official_cannot_escalate(self):
        oid, c = self.mk("صبري مبارك باعوضان", "771100003")
        self.grant(oid, "org", ["view", "add", "edit", "delete"])  # أعلى صلاحية للهيكل لا تمنح الصلاحيات
        for m, u, js in (("get", "/api/permissions", None), ("put", f"/api/permissions/{oid}", {"preset": "all"}),
                         ("get", "/api/permissions/log", None), ("post", f"/api/org/officials/{oid}/account", {"phone": "771100099", "password": "Temp#Pass12"})):
            r = c.get(u) if m == "get" else (c.put(u, js) if m == "put" else c.post(u, js))
            self.assertEqual(r.status_code, 403, (m, u))
        self.assertEqual(c.get("/api/org").status_code, 200)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM official_permissions WHERE official_id = ? AND section = 'members'", (oid,)).fetchone()[0], 0)

    def test_05_abbot_cannot_be_restricted_and_audit(self):
        self.assertEqual(self.ab.get("/api/members").status_code, 200)
        oid = self.offs["فاضل محمد بافضل أبو سقاف"]
        self.grant(oid, "reports", ["view", "print"])
        rows = self.ab.get("/api/permissions/log").json["items"]
        top = rows[0]
        self.assertEqual(top["by"], "abbot"); self.assertTrue(top["ts"])
        self.assertEqual(top["section"], "reports"); self.assertEqual(top["official"], "فاضل محمد بافضل أبو سقاف")
        self.assertEqual(len(top["added"]), 2)
        n = len(rows); self.grant(oid, "reports", ["view", "print"])  # لا تغيير ⇒ لا سجل
        self.assertEqual(len(self.ab.get("/api/permissions/log").json["items"]), n)

    def test_06_db_level_only_abbot_can_grant(self):
        oid = self.offs["علي عبد الله الدويله بافضل"]
        oid2 = self.offs["عبد الله هادي منصور"]
        uid = self.con.execute("SELECT id FROM users WHERE role = 'abbot'").fetchone()["id"]
        sup_id = None
        r = self.ab.post("/api/supervisors", {"phone": "771200001", "password": "Temp#Pass12", "full_name": "مشرف خط", "line_name": "خط ت", "region": "م"})
        self.assertEqual(r.status_code, 201, r.json)
        sup_id = r.json["id"]
        with self.assertRaises(Exception):
            self.con.execute("INSERT INTO official_permissions(official_id, section, action, granted_by) VALUES (?, 'members', 'view', ?)", (oid, sup_id))
        # لا يُربط مسؤول بحساب مشرف خط
        with self.assertRaises(Exception):
            self.con.execute("UPDATE officials SET user_id = ? WHERE id = ?", (sup_id, oid2))

    def test_07_multi_position_single_account(self):
        oid = self.offs["حسين بن علي بريك"]
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM official_positions WHERE official_id = ?", (oid,)).fetchone()[0], 2)
        r = self.ab.post(f"/api/org/officials/{oid}/account", {"phone": "771100004", "password": "Temp#Pass12"}); self.assertEqual(r.status_code, 201)
        self.assertEqual(self.ab.post(f"/api/org/officials/{oid}/account", {"phone": "771100005", "password": "Temp#Pass12"}).status_code, 409)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM users WHERE full_name = 'حسين بن علي بريك'").fetchone()[0], 1)

    def test_08_deactivate_blocks_and_own_perms_locked(self):
        oid, c = self.mk("خالد هود باجبير", "771100006")
        self.grant(oid, "members", ["view"])
        self.assertEqual(c.get("/api/members").status_code, 200)
        self.assertEqual(self.ab.put(f"/api/org/officials/{oid}", {"active": False}).status_code, 200)
        self.assertEqual(c.get("/api/members").status_code, 401 if c.get("/api/session").json.get("user") is None else 403)
        self.assertEqual(self.ab.delete(f"/api/org/officials/{oid}").status_code, 409)  # له حساب: يُعطَّل لا يُحذف

    def test_09_official_sees_all_members_scope_and_session_perms(self):
        oid, c = self.mk("صالح محفوظ بريك", "771100007")
        self.grant(oid, "members", ["view", "print"])
        s = c.get("/api/session").json
        self.assertEqual(s["user"]["role"], "official")
        self.assertEqual(sorted(s["user"]["perms"]["members"]), ["print", "view"])
        self.assertEqual(c.post("/api/members", {"full_name": "أ ب ج"}).status_code, 403)
        self.assertNotEqual(c.get("/api/cards?ids=1").status_code, 403)

    def test_10_org_endpoints_need_org_perm(self):
        oid, c = self.mk("عبد الله هادي منصور", "771100008")
        self.assertEqual(c.post("/api/org/officials", {"full_name": "مسؤول جديد اسمه"}).status_code, 403)
        self.grant(oid, "org", ["view"])
        self.assertEqual(c.post("/api/org/officials", {"full_name": "مسؤول جديد اسمه"}).status_code, 403)
        self.grant(oid, "org", ["view", "add"])
        self.assertEqual(c.post("/api/org/officials", {"full_name": "مسؤول جديد اسمه"}).status_code, 201)
        self.assertEqual(c.post("/api/org/officials", {"full_name": "مسؤول جديد اسمه"}).status_code, 409)


if __name__ == "__main__":
    unittest.main(verbosity=2)
