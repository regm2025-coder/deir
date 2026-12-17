"""SMS من الواجهة إلى الشريحة (محاكاة): متصفح Chromium حقيقي ← خادم الدير ← عامل Termux الحقيقي ← بوابة وهمية على 127.0.0.1.
يتحقق من: إنشاء جهاز ورمزه، قفل الجماعي حتى ينجح اختبار واحد، وصول الرسالة الواحدة للبوابة مرة واحدة، صفحة SMS دون إنترنت، وسلامة بقية الصفحات.
SQLite افتراضياً، وPostgreSQL مع DEIR_E2E_PG=1 وDATABASE_URL."""
import json, os, sys, subprocess, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "tools", "termux"))
import deir_sms_worker as W
from playwright.sync_api import sync_playwright
OUT = tempfile.mkdtemp(prefix="deir-sms-out-"); DATA = tempfile.mkdtemp(prefix="deir-sms-")
PORT = os.environ.get("E2E_PORT", "8086")
ENV = {**os.environ, "DEIR_E2E_OUT": OUT, "DEIR_DATA_DIR": DATA, "DEIR_SECRET_KEY": "e2e-key", "DEIR_BACKUP_EVERY_HOURS": "0", "DEIR_PORT": PORT, "DEIR_HOST": "127.0.0.1"}
if not os.environ.get("DEIR_E2E_PG"):
    for k in ("DATABASE_URL", "DEIR_PG_SHIM"): ENV.pop(k, None)
subprocess.run([sys.executable, os.path.join(HERE, "seed.py")], env=ENV, check=True, cwd=ROOT, stdout=subprocess.DEVNULL)
srv = subprocess.Popen([sys.executable, "app.py"], env=ENV, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
BASE = f"http://127.0.0.1:{PORT}"; R = []
POSTS = []
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}"); POSTS.append((self.headers.get("Authorization"), b))
        out = json.dumps({"id": b.get("id"), "state": "Pending"}).encode(); self.send_response(202); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
    def do_GET(self): self.send_response(404); self.send_header("Content-Length", "0"); self.end_headers()
gw = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=gw.serve_forever, daemon=True).start()
def check(n, c, x=""):
    R.append(bool(c)); print(("PASS " if c else "FAIL ") + n + (" :: " + str(x)[:300] if (x and not c) else ""))
def poll(fn, t=30):
    s = time.time()
    while time.time() - s < t:
        try:
            if fn(): return True
        except Exception: pass
        time.sleep(.25)
    return False
try:
    for _ in range(60):
        try:
            import urllib.request; urllib.request.urlopen(BASE + "/api/ping", timeout=1); break
        except Exception: time.sleep(.3)
    with sync_playwright() as p:
        br = p.chromium.launch(); ctx = br.new_context(viewport={"width": 420, "height": 900}, locale="ar"); pg = ctx.new_page()
        errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(BASE); pg.wait_for_selector("input[name=username]")
        pg.fill("input[name=username]", "abbot"); pg.fill("input[name=password]", "Abbot#Pass1"); pg.click("button[type=submit]"); pg.wait_for_selector(".app")
        check("SMS entry in menu for abbot", pg.locator('a[href="#/sms"]').count() >= 1)
        pg.evaluate("location.hash='#/sms'"); pg.wait_for_selector("#t-on", timeout=15000)
        t = pg.inner_text("#view")
        check("page opens: sending off, bulk off + locked", "الإرسال متوقف" in t and "الجماعي متوقف" in t and pg.locator("#t-bulk").is_disabled())
        pg.click("#nd"); pg.fill("#ndf input[name=name]", "هاتف الدير"); pg.click("#ndf button[type=submit]"); pg.wait_for_selector("#tkv", timeout=10000)
        tok = pg.input_value("#tkv"); check("device token shown once (dsms_…)", tok.startswith("dsms_") and len(tok) > 40, tok[:8])
        pg.click("#cl"); pg.wait_for_selector("#t-on")
        check("device listed", "هاتف الدير" in pg.inner_text("#view"))
        check("token not shown again after reload", tok not in pg.content())
        check("test button disabled until sending enabled", pg.locator("#tf button[type=submit]").is_disabled())
        pg.click("#t-on"); poll(lambda: "الإرسال مفعّل" in pg.inner_text("#view"), 10)
        check("sending enabled", "الإرسال مفعّل" in pg.inner_text("#view") and pg.locator("#t-bulk").is_disabled())
        cfg = {"DEIR_URL": BASE, "DEVICE_TOKEN": tok, "GATEWAY_URL": f"http://127.0.0.1:{gw.server_address[1]}", "GATEWAY_USER": "sms", "GATEWAY_PASS": "pw-on-phone-only", "SEND_GAP_SECONDS": "0"}
        w = W.Worker(cfg, journal=W.Journal(os.path.join(tempfile.mkdtemp(), "j.jsonl")), sleep=lambda s: None, log=lambda *a: None)
        check("worker selftest ok (token valid, sending enabled)", w.server("GET", "ping")[1].get("enabled") is True)
        w.cycle(); check("nothing queued ⇒ nothing sent to the gateway", POSTS == [])
        pg.fill("#tf input[name=phone]", "777123456"); pg.click("#tf button[type=submit]")
        check("test message queued (pending)", poll(lambda: "بانتظار الهاتف" in pg.inner_text("#view"), 10), pg.inner_text("#view")[:200])
        w.cycle()
        check("gateway got exactly ONE message, correct number, creds on phone only", len(POSTS) == 1 and POSTS[0][1]["phoneNumbers"] == ["+967777123456"] and POSTS[0][0].startswith("Basic "), POSTS)
        w.cycle(); w.cycle(); check("repeated polls never resend", len(POSTS) == 1)
        pg.click("#rf"); check("UI shows sent", poll(lambda: "أُرسلت" in pg.inner_text("#view"), 10))
        check("bulk now unlockable", poll(lambda: not pg.locator("#t-bulk").is_disabled(), 10))
        check("no gateway password anywhere in the page", "pw-on-phone-only" not in pg.content())
        # دون إنترنت
        ctx.set_offline(True); pg.reload(); pg.wait_for_selector("input[name=username]", timeout=15000)
        pg.fill("input[name=username]", "abbot"); pg.fill("input[name=password]", "Abbot#Pass1"); pg.click("button[type=submit]")
        try: pg.wait_for_selector(".app", timeout=15000)
        except Exception: pass
        pg.evaluate("location.hash='#/sms'"); poll(lambda: pg.inner_text("#view").strip() != "", 15); time.sleep(1)
        t = pg.inner_text("#view"); check("offline: SMS page shows clear internet-required message (no crash)", "الإنترنت" in t and "undefined" not in t and "TypeError" not in t, t[:200])
        ctx.set_offline(False); time.sleep(1)
        pg.evaluate("location.hash='#/dashboard'"); time.sleep(1); pg.evaluate("location.hash='#/sms'")
        check("back online: page works again", poll(lambda: pg.locator("#t-on").count() == 1, 20))
        for r in ("#/dashboard", "#/members", "#/whatsapp", "#/audit", "#/settings"):
            pg.evaluate(f"location.hash='{r}'"); time.sleep(.8)
            check(f"existing page {r} still opens", pg.inner_text("#view").strip() != "" and "TypeError" not in pg.inner_text("#view"))
        check("no uncaught JS errors", not errs, errs)
        br.close()
finally:
    srv.terminate(); gw.shutdown()
print(f"{sum(R)}/{len(R)} passed"); sys.exit(0 if all(R) else 1)
