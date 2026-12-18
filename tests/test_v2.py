import io, json, os, sqlite3, subprocess, sys, tarfile, tempfile, time, unittest, shutil

TMP = tempfile.mkdtemp()
os.environ["DEIR_DATA_DIR"] = TMP
os.environ["DEIR_BACKUP_EVERY_HOURS"] = "0"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import app as A  # noqa: E402
import backup as bk  # noqa: E402
import database as DB  # noqa: E402
PG = DB.BACKEND == 'postgres'
sqlite_only = unittest.skipIf(PG, 'اختبار خاص بـ SQLite (ملفات/نسخ/مسار الإنتاج على قرص)')
from PIL import Image  # noqa: E402


PHN = {"supa": "771000011", "supb": "771000012"}


_PH = [770000000]
def next_phone():
    _PH[0] += 1
    return str(_PH[0])


class C:
    def __init__(self):
        self.c = A.app.test_client(); self.csrf = self.c.get("/api/session").json["csrf"]
    def r(self, m, u, **kw):
        return getattr(self.c, m)(u, headers={"X-CSRF-Token": self.csrf}, **kw)
    def post(self, u, js=None, **kw): return self.r("post", u, json=js, **kw) if js is not None else self.r("post", u, **kw)
    def put(self, u, js): return self.r("put", u, json=js)
    def get(self, u): return self.c.get(u)
    def login(self, u, p):
        x = self.post("/api/login", {"phone": PHN.get(u, u), "password": p}); self.csrf = x.json.get("csrf", self.csrf); return x


def png():
    b = io.BytesIO(); Image.new("RGB", (200, 260), (190, 150, 60)).save(b, "PNG"); b.seek(0); return b


def iso_ms(t): return int(t * 1000)


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pl = __import__("pathlib")   # مجلد بيانات خاص بكل ملف: `unittest discover` يشغّل الجميع في عملية واحدة (النسخ الاحتياطي يقرأ DATA_DIR)
        A.DATA_DIR = pl.Path(tempfile.mkdtemp()); A.DB_PATH = A.DATA_DIR / "deir.db"; A.UPLOAD_DIR = A.DATA_DIR / "uploads"; A.UPLOAD_DIR.mkdir(exist_ok=True)
        A.init_db()
        cls.ab = C(); cls.ab.post("/api/setup", {"username": "abbot", "password": "Abbot#Pass1", "full_name": "مشرف الدير"}); cls.ab.login("abbot", "Abbot#Pass1")
        cls.phones = {}
        for u in ("supa", "supb"):
            cls.ab.post("/api/supervisors", {"phone": PHN[u], "password": "Temp#Pass12", "full_name": "مشرف " + u, "line_name": "خط " + u, "region": "م"})
            c = C(); c.login(u, "Temp#Pass12"); c.post("/api/password", {"old_password": "Temp#Pass12", "new_password": "New#Pass1234"}); cls.phones[u] = c
        cls.pa, cls.pb = cls.phones["supa"], cls.phones["supb"]
        r = cls.pa.post("/api/members", data={"full_name": "أنطونيوس بولس سمعان", "region": "ح", "age": "20", "phone": next_phone(), "photo": (png(), "a.png")}, content_type="multipart/form-data")
        cls.mid = r.json["member"]["id"]; cls.no = r.json["member"]["member_no"]
        cls.qr = cls.ab.get(f"/api/cards?ids={cls.mid}").json["cards"][0]["qr"]
        cls.con = A.connect()

    def rows(self, ev):
        return [dict(x) for x in self.con.execute("SELECT * FROM attendance WHERE event_id = ?", (ev,))]

    def scans(self, ev):
        return [dict(x) for x in self.con.execute("SELECT * FROM attendance_scans WHERE event_id = ? ORDER BY id", (ev,))]

    # ---- مزامنة عدة جوالات
    def test_01_older_offline_scan_wins(self):
        now = time.time()
        r = self.pb.post("/api/attendance/scan", {"event_id": 1, "code": self.qr, "op_id": "op-online-B-000000001"})   # جوال B متصل الآن
        self.assertEqual(r.json["status"], "ok")
        # جوال A مسح قبل 10 دقائق دون اتصال ثم زامن
        r = self.pa.post("/api/attendance/scan", {"event_id": 1, "code": self.qr, "op_id": "op-offline-A-00000001", "offline_ts": iso_ms(now - 600)})
        self.assertEqual(r.json["status"], "ok"); self.assertTrue(r.json["superseded_earlier"])
        rows = self.rows(1); self.assertEqual(len(rows), 1)                       # لا تكرار أبداً
        self.assertEqual(rows[0]["scanned_by_name"], "مشرف supa"); self.assertEqual(rows[0]["offline"], 1)
        self.assertLess(rows[0]["scanned_at"], A.now_iso())
        s = self.scans(1); self.assertEqual([x["result"] for x in s], ["recorded", "superseded"])
        acts = [i["action"] for i in self.ab.get("/api/audit?action=attendance.superseded").json["items"]]
        self.assertEqual(acts, ["attendance.superseded"])

    def test_02_newer_offline_scan_is_duplicate(self):
        r = self.pa.post("/api/attendance/scan", {"event_id": 2, "code": self.qr, "op_id": "op-A-first-000000002", "offline_ts": iso_ms(time.time() - 900)})
        self.assertEqual(r.json["status"], "ok")
        r = self.pb.post("/api/attendance/scan", {"event_id": 2, "code": self.qr, "op_id": "op-B-later-000000002", "offline_ts": iso_ms(time.time() - 300)})
        self.assertEqual(r.json["status"], "duplicate"); self.assertEqual(r.json["first"]["by"], "مشرف supa")
        rows = self.rows(2); self.assertEqual(len(rows), 1); self.assertEqual(rows[0]["scanned_by_name"], "مشرف supa")
        self.assertEqual([x["result"] for x in self.scans(2)], ["recorded", "duplicate"])

    def test_03_replay_is_idempotent(self):
        body = {"event_id": 3, "code": self.qr, "op_id": "op-replay-0000000003"}
        a = self.pa.post("/api/attendance/scan", body).json
        b = self.pa.post("/api/attendance/scan", body).json
        self.assertEqual(a["status"], "ok"); self.assertEqual(b["status"], "ok"); self.assertTrue(b.get("replayed"))
        self.assertEqual(len(self.scans(3)), 1); self.assertEqual(len(self.rows(3)), 1)
        self.assertEqual(self.pb.post("/api/attendance/scan", body).status_code, 409)   # معرّف عملية حساب آخر
        self.assertEqual(self.pa.post("/api/attendance/scan", {**body, "op_id": "x"}).status_code, 400)

    def test_04_closed_event_offline_rule(self):
        t_before = time.time() - 120
        time.sleep(1.1)
        self.ab.put("/api/events/4", {"is_open": False})
        r = self.pa.post("/api/attendance/scan", {"event_id": 4, "code": self.qr, "op_id": "op-closed-online-004"})
        self.assertEqual(r.status_code, 409)                                           # مسح متصل بعد الإغلاق مرفوض
        r = self.pa.post("/api/attendance/scan", {"event_id": 4, "code": self.qr, "op_id": "op-closed-offline-04", "offline_ts": iso_ms(t_before)})
        self.assertEqual(r.json["status"], "ok")                                       # مسح تم قبل الإغلاق يُقبل
        time.sleep(1.1)
        r = self.pb.post("/api/attendance/scan", {"event_id": 4, "code": self.qr, "op_id": "op-closed-offline-05", "offline_ts": iso_ms(time.time())})
        self.assertEqual(r.status_code, 409)                                           # مسح بعد الإغلاق يُرفض

    def test_05_scan_log_append_only(self):
        with self.assertRaises(DB.DatabaseError): self.con.execute("DELETE FROM attendance_scans")
        with self.assertRaises(DB.DatabaseError): self.con.execute("UPDATE attendance_scans SET result = 'recorded'")
        with self.assertRaises(DB.IntegrityError):
            self.con.execute("INSERT INTO attendance_scans(op_id,event_id,member_id,scanned_at,received_at,scanned_by,scanned_by_name,method,result) SELECT op_id,event_id,member_id,scanned_at,received_at,scanned_by,scanned_by_name,method,result FROM attendance_scans LIMIT 1")

    # ---- الإدخال اليدوي موثّق
    def test_10_manual_audited(self):
        r = self.pb.post("/api/attendance/scan", {"event_id": 5, "code": str(self.no), "method": "manual"}); self.assertEqual(r.json["status"], "ok")
        self.pb.post("/api/attendance/scan", {"event_id": 5, "code": str(self.no), "method": "manual"})
        self.pb.post("/api/attendance/scan", {"event_id": 5, "code": "999999", "method": "manual"})
        items = self.ab.get("/api/audit?q=967771000012").json["items"]
        acts = {i["action"] for i in items}
        self.assertTrue({"attendance.manual", "attendance.manual_duplicate", "attendance.manual_failed"} <= acts)
        rec = [i for i in items if i["action"] == "attendance.manual"][0]
        self.assertEqual(rec["username"], "967771000012"); self.assertTrue(rec["ts"].endswith("Z"))
        d = json.loads(rec["details"]); self.assertEqual(d["member_no"], self.no); self.assertEqual(d["method"], "manual"); self.assertIn("scanned_at", d)
        self.assertEqual(self.rows(5)[0]["method"], "manual"); self.assertEqual(self.rows(5)[0]["scanned_by_name"], "مشرف supb")
        self.assertEqual(self.pb.get("/api/audit").status_code, 403)

    # ---- النسخ الاحتياطي والاستعادة
    @sqlite_only
    def test_20_backup_restore_roundtrip(self):
        out = os.path.join(TMP, "bk")
        path, mf = bk.make_backup(A.DATA_DIR, out, keep=2)
        self.assertTrue(path.name.startswith("deir-backup-")); self.assertGreaterEqual(len(mf["photos"]), 1)
        self.assertEqual(mf["photos_referenced_but_missing"], [])
        before = self.con.execute("SELECT COUNT(*) FROM members").fetchone()[0]
        self.pa.post("/api/members", data={"full_name": "بعد النسخة تماماً", "region": "ح", "age": "9", "phone": next_phone()}, content_type="multipart/form-data")
        # استعادة في مجلد منفصل يحاكي خادماً جديداً
        tgt = os.path.join(TMP, "restored"); os.makedirs(tgt); shutil.copy(os.path.join(A.DATA_DIR, "deir.db"), tgt)
        m2, prev = bk.restore_backup(path, tgt)
        c = sqlite3.connect(os.path.join(tgt, "deir.db"))
        self.assertEqual(c.execute("SELECT COUNT(*) FROM members").fetchone()[0], before)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM attendance").fetchone()[0] > 0, True)
        self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertTrue(os.path.isdir(prev) and os.path.exists(os.path.join(prev, "deir.db")))   # القديم محفوظ
        for ph in os.listdir(os.path.join(tgt, "uploads")): self.assertTrue(os.path.getsize(os.path.join(tgt, "uploads", ph)) > 0)
        # التقليم: keep=2
        for _ in range(3):
            time.sleep(1.05); bk.make_backup(A.DATA_DIR, out, keep=2)
        self.assertEqual(len(bk.list_backups(out)), 2)

    @sqlite_only
    def test_21_tampered_and_malicious_archives_rejected(self):
        out = os.path.join(TMP, "bk2"); path, _ = bk.make_backup(A.DATA_DIR, out)
        # أرشيف تالف: نغيّر بايتاً داخل القاعدة
        bad = os.path.join(TMP, "bad.tar.gz"); w = tempfile.mkdtemp()
        with tarfile.open(path) as tf: tf.extractall(w, filter="data")
        with open(os.path.join(w, "deir.db"), "r+b") as f: f.seek(2000); b = f.read(1); f.seek(2000); f.write(bytes([b[0] ^ 0xFF]))
        with tarfile.open(bad, "w:gz") as tf:
            for n in os.listdir(w):
                if n != "uploads": tf.add(os.path.join(w, n), arcname=n)
            for n in os.listdir(os.path.join(w, "uploads")): tf.add(os.path.join(w, "uploads", n), arcname="uploads/" + n)
        tgt = os.path.join(TMP, "r2"); os.makedirs(tgt)
        with self.assertRaises(bk.BackupError): bk.restore_backup(bad, tgt)
        self.assertFalse(os.path.exists(os.path.join(tgt, "deir.db")))                  # لم يتغير شيء
        evil = os.path.join(TMP, "evil.tar.gz")
        with tarfile.open(evil, "w:gz") as tf:
            i = tarfile.TarInfo("../../evil.txt"); i.size = 1; tf.addfile(i, io.BytesIO(b"x"))
        with self.assertRaises(bk.BackupError): bk.restore_backup(evil, tgt)

    @sqlite_only
    def test_22_download_endpoint_abbot_only(self):
        self.assertEqual(self.pa.post("/api/backups/download", {}).status_code, 403)
        r = self.ab.post("/api/backups/download", {}); self.assertEqual(r.status_code, 200); self.assertEqual(r.data[:2], b"\x1f\x8b")
        self.assertIn("backup.download", {i["action"] for i in self.ab.get("/api/audit?action=backup.download").json["items"]})
        self.assertEqual(self.pa.get("/api/backups").status_code, 403)

    # ---- الإنتاج والمناسبات الثابتة
    def _run(self, env, *args):
        e = {**os.environ, **env}
        if "DEIR_EVENT_NAMES" not in env:
            e.pop("DEIR_EVENT_NAMES", None)
        cmd = [sys.executable, os.path.join(ROOT, "app.py"), *args[1:]] if args and args[0] == "cli" else [sys.executable, *args]
        return subprocess.run(cmd, capture_output=True, text=True, env=e, cwd=ROOT, timeout=60)

    @sqlite_only
    def test_30_prod_refuses_placeholder_names_and_non_mount(self):
        d = tempfile.mkdtemp()
        r = self._run({"DEIR_ENV": "production", "DEIR_DATA_DIR": d}, "-c", "import app")
        self.assertNotEqual(r.returncode, 0); self.assertIn("ليس نقطة تركيب", r.stderr)
        r = self._run({"DEIR_ENV": "production", "DEIR_DATA_DIR": d, "DEIR_ALLOW_NON_MOUNT": "1"}, "-c", "import app")
        self.assertNotEqual(r.returncode, 0); self.assertIn("أسماء المناسبات ما زالت مؤقتة", r.stderr)
        self.assertFalse(os.path.exists(os.path.join(d, "deir.db")) and sqlite3.connect(os.path.join(d, "deir.db")).execute("SELECT COUNT(*) FROM events").fetchone()[0])
        names = "ا1|ب2|ج3|د4|هـ5|و6"
        r = self._run({"DEIR_ENV": "production", "DEIR_DATA_DIR": d, "DEIR_ALLOW_NON_MOUNT": "1", "DEIR_EVENT_NAMES": names, "DEIR_BACKUP_EVERY_HOURS": "0"}, "-c", "import app; print('BOOT_OK')")
        self.assertIn("BOOT_OK", r.stdout, r.stderr)
        got = [x[0] for x in sqlite3.connect(os.path.join(d, "deir.db")).execute("SELECT name FROM events ORDER BY id")]
        self.assertEqual(got, names.split("|"))
        # إعادة التشغيل بأسماء مختلفة لا تغيّر شيئاً
        self._run({"DEIR_ENV": "production", "DEIR_DATA_DIR": d, "DEIR_ALLOW_NON_MOUNT": "1", "DEIR_EVENT_NAMES": "x1|x2|x3|x4|x5|x6", "DEIR_BACKUP_EVERY_HOURS": "0"}, "-c", "import app")
        got = [x[0] for x in sqlite3.connect(os.path.join(d, "deir.db")).execute("SELECT name FROM events ORDER BY id")]
        self.assertEqual(got, names.split("|"))

    @sqlite_only
    def test_31_no_rename_command_or_route(self):
        r = self._run({}, "cli", "rename-event", "1", "اسم")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.ab.put("/api/events/1", {"name": "اسم جديد"}).status_code, 403)
        with self.assertRaises(DB.DatabaseError): self.con.execute("UPDATE events SET name = 'x' WHERE id = 1")
        self.assertNotIn("rename", open(os.path.join(ROOT, "app.py"), encoding="utf-8").read().replace("trg_events_no_rename", ""))

    def test_32_prod_headers_and_health(self):
        self.assertEqual(self.ab.get("/healthz").json["status"], "ok")


if __name__ == "__main__":
    unittest.main(verbosity=2)
