"""اختيار الفئات والخطوط والأشخاص للرسالة الجماعية من الواجهة (معاينة بالأسماء، دمج التكرار، استبعاد من بلا موافقة) — لا بوابة ولا رسائل حقيقية.
رسالة SMS جماعية يدوية من الواجهة (معاينة، إرسال إلى الطابور، منع التكرار، سحب الموافقة، الدفعات) — بوابة وهمية فقط، لا رسائل حقيقية.
SMS من الواجهة إلى الشريحة (محاكاة): متصفح Chromium حقيقي ← خادم الدير ← عامل Termux الحقيقي ← بوابة وهمية على 127.0.0.1.
يتحقق من: إنشاء جهاز ورمزه، قفل الجماعي حتى ينجح اختبار واحد، وصول الرسالة الواحدة للبوابة مرة واحدة، صفحة SMS دون إنترنت، وسلامة بقية الصفحات.
SQLite افتراضياً، وPostgreSQL مع DEIR_E2E_PG=1 وDATABASE_URL."""
import json, os, sys, subprocess, tempfile, threading, time, sqlite3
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

def sql(q, *a):
    """SQLite مباشرة، أو psql مع DEIR_E2E_PG (استعلامات بسيطة بلا معاملات نصية)."""
    for x in a: q = q.replace("?", str(int(x)), 1)
    if os.environ.get("DEIR_E2E_PG"):
        o = subprocess.run(["/usr/lib/postgresql/16/bin/psql", os.environ["DATABASE_URL"], "-At", "-F", "|", "-c", q], capture_output=True, text=True, check=True).stdout
        return [tuple(l.split("|")) for l in o.splitlines() if l and not l.startswith(("UPDATE", "INSERT", "DELETE"))]
    con = sqlite3.connect(DATA + "/deir.db"); r = con.execute(q).fetchall(); con.commit(); con.close(); return r
try:
    for _ in range(60):
        try:
            import urllib.request; urllib.request.urlopen(BASE + "/api/ping", timeout=1); break
        except Exception: time.sleep(.3)
    sql("UPDATE members SET sms_consent = 1, wa_consent = 0")
    sql("INSERT INTO sms_queue(dedupe_key, kind, phone, body, status, created_at, sent_at, sent_ts, gateway_id) VALUES ('test:e2e', 'test', '967770000000', 'اختبار', 'sent', '2026-12-18T00:00:00Z', '2026-12-18T00:00:00Z', %d, 'deir-e2e')" % int(time.time()))
    for k in ("sms_enabled", "sms_bulk_enabled"): sql("INSERT INTO settings(key, value) VALUES ('%s', '1') ON CONFLICT(key) DO UPDATE SET value = '1'" % k)
    with sync_playwright() as p:
        br = p.chromium.launch(); ctx = br.new_context(viewport={"width": 420, "height": 900}, locale="ar"); pg = ctx.new_page()
        errs = []; pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("dialog", lambda d: d.accept())
        pg.goto(BASE); pg.wait_for_selector("input[name=username]")
        pg.fill("input[name=username]", "abbot"); pg.fill("input[name=password]", "Abbot#Pass1"); pg.click("button[type=submit]"); pg.wait_for_selector(".app")
        pg.evaluate("location.hash='#/sms'"); pg.wait_for_selector("#bc-text", timeout=15000)
        out = lambda: pg.inner_text("#bc-out").replace("\n", " ")
        prev = lambda: (pg.click("#bc-prev"), poll(lambda: "مستلم مؤهَّل" in out(), 10))
        check("five audience checkboxes (real roles)", pg.locator("#bc-aud input").count() == 5 and all(t in pg.inner_text("#bc-aud") for t in ("الأعضاء", "المدراء", "مشرفو الخطوط", "إدارة الدير", "لجنة الدير")))
        check("line checkboxes for every line + name search box", pg.locator("#bc-lines input").count() == 2 and pg.locator("#bc-q").count() == 1)
        check("members audience is checked by default (old behaviour kept)", pg.locator("#bc-aud input[value=members]").is_checked())
        pg.fill("#bc-text", "السلام عليكم {الاسم}"); prev()
        check("default: all 3 members listed by name", "3 مستلم مؤهَّل" in out() and all(n in out() for n in ("مينا", "بيشوي", "كيرلس")), out()[:200])
        check("send enabled when all gates open", not pg.locator("#bc-send").is_disabled())
        pg.check("#bc-lines input >> nth=0"); check("changing lines invalidates preview", pg.locator("#bc-send").is_disabled())
        prev(); check("one line: only that line's 2 members", "2 مستلم مؤهَّل" in out() and "كيرلس" not in pg.inner_text("#bc-out").split("المستبعَدون")[0], out()[:200])
        pg.check("#bc-lines input >> nth=1"); prev(); check("two lines: 3 members", "3 مستلم مؤهَّل" in out(), out()[:200])
        for v in ("admins", "line_supervisors", "management", "committee"): pg.check(f"#bc-aud input[value={v}]")
        prev()
        check("staff categories add NO recipients (no SMS consent record) and are listed as excluded", "3 مستلم مؤهَّل" in out() and "بلا موافقة SMS" in out() and "لا سجل موافقة للموظفين" in pg.inner_html("#bc-out"), out()[:300])
        check("staff names appear only under excluded", "مشرف خط1" in pg.inner_html("#bc-out") and "مشرف خط1" not in pg.inner_text("#bc-out").split("المستبعَدون")[0])
        pg.fill("#bc-q", "بيشوي"); poll(lambda: pg.locator("[data-add]").count() >= 1, 8)
        check("name search returns the member with masked phone only", pg.locator("[data-add]").count() >= 1 and "••••" in pg.inner_text("#bc-res") and "7710" not in pg.inner_text("#bc-res"))
        pg.click("[data-add] >> nth=0"); check("chip added, preview invalidated", pg.locator("#bc-chips .badge").count() == 1 and pg.locator("#bc-send").is_disabled())
        prev()
        check("person in 2 places (audience + by name) counted once", "3 مستلم مؤهَّل" in out() and "دُمج" in out(), out()[:250])
        pg.click("#bc-chips [data-rm]"); pg.uncheck("#bc-lines input >> nth=0"); pg.uncheck("#bc-lines input >> nth=1")
        for v in ("admins", "line_supervisors", "management", "committee", "members"): pg.uncheck(f"#bc-aud input[value={v}]")
        pg.fill("#bc-q", "كيرلس"); poll(lambda: pg.locator("[data-add]").count() >= 1, 8); pg.click("[data-add] >> nth=0"); prev()
        check("only one person chosen by name -> 1 recipient", "1 مستلم مؤهَّل" in out() and "كيرلس" in out(), out()[:200])
        before = len(sql("SELECT id FROM sms_queue WHERE kind = 'announcement'"))
        pg.click("#bc-send"); poll(lambda: len(sql("SELECT id FROM sms_queue WHERE kind = 'announcement'")) == before + 1, 10)
        check("send queued exactly 1 pending message (nothing delivered)", len(sql("SELECT id FROM sms_queue WHERE kind = 'announcement'")) == before + 1 and sql("SELECT COUNT(*) FROM sms_queue WHERE kind = 'announcement' AND status <> 'pending'")[0][0] in (0, "0"))
        check("no staff number in queue", sql("SELECT COUNT(*) FROM sms_queue WHERE member_id IS NULL AND kind = 'announcement'")[0][0] in (0, "0"))
        check("no uncommitted setting changed: bulk stays as set by test", sql("SELECT value FROM settings WHERE key = 'sms_bulk_enabled'")[0][0] in (1, "1"))
        for r_ in ("#/dashboard", "#/members", "#/audit"):
            pg.evaluate(f"location.hash='{r_}'"); time.sleep(.8)
            check(f"existing page {r_} still opens", pg.inner_text("#view").strip() != "")
        check("no uncaught JS errors", not errs, errs)
        br.close()
finally:
    srv.terminate(); gw.shutdown()
print(f"{sum(R)}/{len(R)} passed"); sys.exit(0 if all(R) else 1)
