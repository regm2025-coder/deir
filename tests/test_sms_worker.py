"""عامل Termux الحقيقي ضد خادم الدير الحقيقي (خيط محلي) وبوابة SMS وهمية على 127.0.0.1: يختبر منع التكرار وكل مسارات الفشل."""
import json, os, pathlib, sys, tempfile, threading, unittest
from base64 import b64encode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TMP = tempfile.mkdtemp()
os.environ["DEIR_DATA_DIR"] = TMP
os.environ["DEIR_BACKUP_EVERY_HOURS"] = "0"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, "tools", "termux"))
import app as A  # noqa: E402
import deir_sms_worker as W  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

GW_USER, GW_PASS = "sms", "gw-secret-pass-xyz"


class Gateway:
    """بوابة وهمية: تسجّل ما يصلها وتتحكم بالرد."""
    def __init__(self):
        self.posts, self.gets, self.known = [], [], set()
        self.mode, self.get_mode = "ok", "auto"
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def _auth(self): return self.headers.get("Authorization") == "Basic " + b64encode(f"{GW_USER}:{GW_PASS}".encode()).decode()
            def _send(self, code, obj=None):
                b = json.dumps(obj or {}).encode(); self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                if not self._auth() or outer.mode == "401": return self._send(401)
                outer.posts.append(body)
                if outer.mode == "409": return self._send(409)
                if outer.mode == "500": return self._send(500)
                if outer.mode == "400": return self._send(400, {"error": "bad"})
                if outer.mode == "500_accepted": outer.known.add(body["id"]); return self._send(500)
                outer.known.add(body["id"]); self._send(202, {"id": body["id"], "state": "Pending"})
            def do_GET(self):
                outer.gets.append(self.path)
                if self.path.startswith("/message/"):
                    if outer.get_mode == "500": return self._send(500)
                    return self._send(200 if self.path.rsplit("/", 1)[1] in outer.known else 404)
                self._send(200)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H); self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()


class C:
    def __init__(self):
        self.c = A.app.test_client(); self.csrf = self.c.get("/api/session").json["csrf"]
    def post(self, u, js=None):
        return self.c.post(u, json=js or {}, headers={"X-CSRF-Token": self.csrf})
    def login(self, p, pw):
        x = self.post("/api/login", {"phone": p, "password": pw}); self.csrf = x.json.get("csrf", self.csrf)


class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._old_db = A.DB_PATH; A.DB_PATH = pathlib.Path(tempfile.mkdtemp()) / "deir.db"   # قاعدة خاصة (unittest discover عملية واحدة)
        A.init_db()
        cls.ab = C(); cls.ab.post("/api/setup", {"username": "abbot", "password": "Abbot#Pass1", "full_name": "مشرف الدير"}); cls.ab.login("abbot", "Abbot#Pass1")
        cls.ab.post("/api/sms/settings", {"enabled": 1, "batch_max": 5})
        cls.tok = cls.ab.post("/api/sms/devices", {"name": "هاتف"}).json["token"]
        cls.srv = make_server("127.0.0.1", 0, A.app, threaded=True); cls.port = cls.srv.server_port
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.con = A.connect(); cls.gw = Gateway()

    @classmethod
    def tearDownClass(cls): cls.srv.shutdown(); cls.srv.server_close(); cls.con.close(); A.DB_PATH = cls._old_db

    def setUp(self):
        self.con.execute("DELETE FROM sms_queue"); self.gw.posts.clear(); self.gw.gets.clear(); self.gw.known.clear(); self.gw.mode = "ok"; self.gw.get_mode = "auto"
        self.jpath = os.path.join(tempfile.mkdtemp(), "j.jsonl")

    def worker(self, port=None, url=None, **cfg):
        c = {"DEIR_URL": url or f"http://127.0.0.1:{self.port}", "DEVICE_TOKEN": self.tok, "GATEWAY_URL": f"http://127.0.0.1:{port or self.gw.port}",
             "GATEWAY_USER": GW_USER, "GATEWAY_PASS": GW_PASS, "SEND_GAP_SECONDS": "0", **cfg}
        return W.Worker(c, journal=W.Journal(self.jpath), sleep=lambda s: None, log=lambda *a: None)

    def enqueue(self, phone="967771234567", text="مرحباً"):
        import secrets
        return self.con.execute("INSERT INTO sms_queue(dedupe_key, kind, phone, body, status, created_at, gateway_id) VALUES (?,?,?,?, 'pending', ?, ?)",
                                ("k" + secrets.token_hex(6), "manual", phone, text, A.now_iso(), "deir-" + secrets.token_hex(8))).lastrowid

    def row(self, q): return self.con.execute("SELECT * FROM sms_queue WHERE id = ?", (q,)).fetchone()

    def test_01_happy_path_payload_and_auth(self):
        q = self.enqueue(text="نص عربي"); n, wait = self.worker().cycle()
        self.assertEqual(n, 1); self.assertEqual(self.row(q)["status"], "sent")
        p = self.gw.posts[0]; self.assertEqual(p["phoneNumbers"], ["+967771234567"]); self.assertEqual(p["textMessage"]["text"], "نص عربي"); self.assertEqual(p["id"], self.row(q)["gateway_id"])
        # بيانات البوابة لا تصل الخادم/القاعدة إطلاقاً
        blob = str([tuple(r) for r in self.con.execute("SELECT * FROM sms_queue").fetchall()]) + str([tuple(r) for r in self.con.execute("SELECT * FROM sms_log").fetchall()]) + str([tuple(r) for r in self.con.execute("SELECT * FROM sms_devices").fetchall()])
        self.assertNotIn(GW_PASS, blob)

    def test_02_gateway_down_is_retried_safely_never_sent(self):
        q = self.enqueue(); dead = Gateway(); port = dead.port; dead.srv.shutdown(); dead.srv.server_close()
        w = self.worker(port=port); w.cycle()
        r = self.row(q); self.assertEqual((r["status"], r["error_code"], r["attempts"]), ("pending", "gateway_down", 1))
        self.con.execute("UPDATE sms_queue SET next_attempt_at = 0 WHERE id = ?", (q,))
        self.worker().cycle()                                                   # البوابة عادت
        self.assertEqual(self.row(q)["status"], "sent"); self.assertEqual(len(self.gw.posts), 1)

    def test_03_crash_mid_send_gateway_has_it_no_duplicate(self):
        q = self.enqueue(); w = self.worker()
        m = W.Worker.server(w, "POST", "claim", {})[1]["messages"][0]            # حُجزت ثم «انهار» العامل بعد الكتابة في الدفتر وبعد قبول البوابة
        w.j.put(str(q), "sending", claim_id=m["claim_id"], ref=m["ref"]); self.gw.known.add(m["ref"])
        w2 = self.worker(); w2.cycle()                                          # عامل جديد يقرأ الدفتر
        self.assertEqual(self.row(q)["status"], "sent"); self.assertEqual(self.gw.posts, [])   # لم يُرسَل ثانية

    def test_04_crash_mid_send_gateway_never_got_it_sends_once(self):
        q = self.enqueue(); w = self.worker()
        m = w.server("POST", "claim", {})[1]["messages"][0]; w.j.put(str(q), "sending", claim_id=m["claim_id"], ref=m["ref"])
        self.worker().cycle(); self.assertEqual(self.row(q)["status"], "sent"); self.assertEqual(len(self.gw.posts), 1)

    def test_05_crash_and_gateway_silent_goes_to_review_not_resend(self):
        q = self.enqueue(); w = self.worker()
        m = w.server("POST", "claim", {})[1]["messages"][0]; w.j.put(str(q), "sending", claim_id=m["claim_id"], ref=m["ref"]); self.gw.get_mode = "500"
        self.worker().cycle(); r = self.row(q)
        self.assertEqual((r["status"], r["error_code"], r["needs_review"]), ("failed", "unknown_outcome", 1)); self.assertEqual(self.gw.posts, [])

    def test_06_gateway_500_variants(self):
        q = self.enqueue(); self.gw.mode = "500"; self.worker().cycle()          # لم تقبلها ⇒ إعادة آمنة
        self.assertEqual((self.row(q)["status"], self.row(q)["error_code"]), ("pending", "gateway_http_500"))
        q2 = self.enqueue(); self.gw.mode = "500_accepted"; self.worker().cycle()  # قبلتها ثم 500 ⇒ تُعتبر مُرسَلة
        self.assertEqual(self.row(q2)["status"], "sent")
        q3 = self.enqueue(); self.gw.mode = "500"; self.gw.get_mode = "500"; self.worker().cycle()   # مجهول ⇒ مراجعة
        self.assertEqual((self.row(q3)["status"], self.row(q3)["needs_review"]), ("failed", 1))

    def test_07_duplicate_409_400_401_and_bad_number(self):
        q = self.enqueue(); self.gw.mode = "409"; self.worker().cycle(); self.assertEqual(self.row(q)["status"], "sent")
        q = self.enqueue(); self.gw.mode = "400"; self.worker().cycle(); self.assertEqual((self.row(q)["status"], self.row(q)["error_code"]), ("failed", "gateway_http_400"))
        q = self.enqueue(); self.gw.mode = "401"; n, wait = self.worker().cycle()
        self.assertEqual((self.row(q)["status"], self.row(q)["error_code"], wait), ("pending", "gateway_auth", 600))
        self.gw.mode = "ok"; self.con.execute("DELETE FROM sms_queue"); q = self.enqueue(phone="12ab"); self.worker().cycle()
        self.assertEqual((self.row(q)["status"], self.row(q)["error_code"]), ("failed", "bad_number")); self.assertEqual(len([p for p in self.gw.posts if p["phoneNumbers"] == ["+12ab"]]), 0)

    def test_08_server_unreachable_when_reporting_then_flushed_without_resend(self):
        q = self.enqueue(); w = self.worker(); real = w.server; state = {"fail": False}
        def flaky(method, path, body=None, timeout=25):
            if path == "result" and state["fail"]: raise OSError("net down")
            return real(method, path, body, timeout)
        w.server = flaky
        orig = w.send_one
        def send_then_cut(m): state["fail"] = True; return orig(m)
        w.send_one = send_then_cut; w.cycle()
        self.assertEqual(self.row(q)["status"], "processing"); self.assertEqual(len(self.gw.posts), 1)   # أُرسلت لكن التبليغ لم يصل
        state["fail"] = False; w.send_one = orig; w.cycle()                                              # الدورة التالية تبلّغ فقط
        self.assertEqual(self.row(q)["status"], "sent"); self.assertEqual(len(self.gw.posts), 1)
        w2 = self.worker(); w2.cycle(); self.assertEqual(len(self.gw.posts), 1)                          # حتى بعد إعادة تشغيل العامل

    def test_09_lost_claim_response_resume_sends_once(self):
        q = self.enqueue(); w = self.worker()
        w.server("POST", "claim", {})                                          # الردّ ضاع: العامل لم يعرف
        w.cycle()                                                              # الدورة التالية تستأنف المحجوز
        self.assertEqual(self.row(q)["status"], "sent"); self.assertEqual(len(self.gw.posts), 1)

    def test_10_batch_gap_and_revoked_token_stops_worker(self):
        for _ in range(3): self.enqueue()
        slept = []; w = self.worker(SEND_GAP_SECONDS="8"); w.sleep = slept.append; w.cycle()
        self.assertEqual(len(self.gw.posts), 3); self.assertEqual(len(slept), 2); self.assertTrue(all(s >= 8 for s in slept))   # فاصل بين الرسائل
        self.ab.post(f"/api/sms/devices/{self.con.execute('SELECT id FROM sms_devices').fetchone()['id']}/revoke")
        with self.assertRaises(SystemExit): self.worker().cycle()


if __name__ == "__main__":
    unittest.main(verbosity=2)
