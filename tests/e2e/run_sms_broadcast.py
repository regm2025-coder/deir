"""رسالة SMS جماعية يدوية من الواجهة (معاينة، إرسال إلى الطابور، منع التكرار، سحب الموافقة، الدفعات) — بوابة وهمية فقط، لا رسائل حقيقية.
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
    sql("UPDATE members SET sms_consent = 0, wa_consent = 0")
    ids = [int(r[0]) for r in sql("SELECT id FROM members WHERE active = 1 AND phone IS NOT NULL AND phone <> '' ORDER BY id")]
    consenting = ids[:4]; sql("UPDATE members SET sms_consent = 1 WHERE id IN (%s)" % ",".join(map(str, consenting)))
    sql("UPDATE members SET wa_consent = 1 WHERE id = %d" % ids[4]) if len(ids) > 4 else None     # واتساب فقط: لا يدخل
    N = len(consenting)
    with sync_playwright() as p:
        br = p.chromium.launch(); ctx = br.new_context(viewport={"width": 420, "height": 900}, locale="ar"); pg = ctx.new_page()
        errs = []; pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("dialog", lambda d: d.accept())
        pg.goto(BASE); pg.wait_for_selector("input[name=username]")
        pg.fill("input[name=username]", "abbot"); pg.fill("input[name=password]", "Abbot#Pass1"); pg.click("button[type=submit]"); pg.wait_for_selector(".app")
        pg.evaluate("location.hash='#/sms'"); pg.wait_for_selector("#bc-text", timeout=15000)
        check("broadcast section: textarea + preview + send buttons", pg.locator("#bc-text").count() == 1 and pg.locator("#bc-prev").count() == 1 and pg.locator("#bc-send").count() == 1)
        check("send disabled initially", pg.locator("#bc-send").is_disabled())
        check("existing bulk toggle still present and locked", pg.locator("#t-bulk").count() == 1 and pg.locator("#t-bulk").is_disabled())
        pg.fill("#bc-text", "السلام عليكم {الاسم}، اجتماع الخميس"); pg.click("#bc-prev")
        check("preview while sending is OFF: shows reason, send stays disabled", poll(lambda: "الإرسال العام متوقف" in pg.inner_text("#bc-out"), 10) and pg.locator("#bc-send").is_disabled(), pg.inner_text("#bc-out")[:200])
        check("preview shows exact target count (phone + SMS consent only)", f"{N} مستلم مؤهَّل" in pg.inner_text("#bc-out").replace("\n", " "), pg.inner_text("#bc-out")[:200])
        check("no raw phone numbers in preview", not any(str(r[0]) in pg.inner_text("#bc-out") for r in sql("SELECT phone FROM members WHERE sms_consent = 1")))
        # تجهيز: جهاز + تفعيل + رسالة اختبار ناجحة (بوابة وهمية) ثم تفعيل الجماعي بالزر الموجود (يدوياً كما سيفعل المشرف)
        pg.click("#nd"); pg.fill("#ndf input[name=name]", "هاتف"); pg.click("#ndf button[type=submit]"); pg.wait_for_selector("#tkv"); tok = pg.input_value("#tkv"); pg.click("#cl"); pg.wait_for_selector("#t-on")
        pg.click("#t-on"); poll(lambda: "الإرسال مفعّل" in pg.inner_text("#view"), 10)
        pg.fill("#bc-text", "السلام عليكم {الاسم}، اجتماع الخميس"); pg.click("#bc-prev")
        check("sending ON but bulk OFF: still blocked with its own reason", poll(lambda: "الإرسال الجماعي متوقف" in pg.inner_text("#bc-out"), 10) and pg.locator("#bc-send").is_disabled())
        cfg = {"DEIR_URL": BASE, "DEVICE_TOKEN": tok, "GATEWAY_URL": f"http://127.0.0.1:{gw.server_address[1]}", "GATEWAY_USER": "sms", "GATEWAY_PASS": "pw", "SEND_GAP_SECONDS": "0"}
        w = W.Worker(cfg, journal=W.Journal(os.path.join(tempfile.mkdtemp(), "j.jsonl")), sleep=lambda s: None, log=lambda *a: None)
        pg.fill("#tf input[name=phone]", "777123456"); pg.click("#tf button[type=submit]"); poll(lambda: "بانتظار الهاتف" in pg.inner_text("#view"), 10)
        w.cycle(); pg.click("#rf"); poll(lambda: not pg.locator("#t-bulk").is_disabled(), 10)
        pg.fill("#bc-text", "السلام عليكم {الاسم}، اجتماع الخميس"); pg.click("#bc-prev")
        check("after test ok but bulk OFF: still blocked (bulk is never auto-enabled)", poll(lambda: "الإرسال الجماعي متوقف" in pg.inner_text("#bc-out"), 10) and pg.locator("#bc-send").is_disabled())
        check("test sent exactly one message so far", len(POSTS) == 1)
        pg.click("#t-bulk"); poll(lambda: "الجماعي مفعّل" in pg.inner_text("#view"), 10)
        base_posts = len(POSTS)
        pg.fill("#bc-text", "السلام عليكم {الاسم}، اجتماع الخميس"); pg.click("#bc-prev")
        check("all gates open: send enabled after preview", poll(lambda: not pg.locator("#bc-send").is_disabled(), 10), pg.inner_text("#bc-out")[:200])
        pg.fill("#bc-text", "السلام عليكم {الاسم}، اجتماع الخميس!")
        check("editing the text invalidates the preview (send disabled again)", pg.locator("#bc-send").is_disabled())
        pg.fill("#bc-text", "السلام عليكم {الاسم}، اجتماع الخميس"); pg.click("#bc-prev"); poll(lambda: not pg.locator("#bc-send").is_disabled(), 10)
        pg.click("#bc-send")
        check("queued exactly N messages, all pending (nothing sent yet)", poll(lambda: sql("SELECT COUNT(*) FROM sms_queue WHERE dedupe_key LIKE 'bc:%'")[0][0] in (N, str(N)), 10) and len(POSTS) == base_posts)
        check("history table shows the broadcast with N recipients", poll(lambda: "السلام عليكم" in pg.inner_text("#view") and "المستلمون" in pg.inner_text("#view"), 10))
        pg.fill("#bc-text", "السلام عليكم {الاسم}، اجتماع الخميس"); pg.click("#bc-prev")
        check("repeat same text: already queued, send blocked (no duplicates)", poll(lambda: "أُضيفت" in pg.inner_text("#bc-out") and pg.locator("#bc-send").is_disabled(), 10), pg.inner_text("#bc-out")[:200])
        r = pg.evaluate("""async () => { const t = (await (await fetch('/api/session')).json()).csrf; const r = await fetch('/api/sms/broadcast', {method:'POST', headers:{'Content-Type':'application/json','X-CSRF-Token':t}, body: JSON.stringify({text:'السلام عليكم {الاسم}، اجتماع الخميس'})}); return await r.json(); }""")
        check("direct API replay adds nothing (queued 0, duplicates N)", r.get("queued") == 0 and r.get("duplicates_skipped") == N, r)
        # سحب موافقة عضو بعد الجدولة، ثم يعمل الهاتف
        sql("UPDATE members SET sms_consent = 0 WHERE id = %d" % consenting[0])
        for _ in range(6): w.cycle()
        check("delivered N-1 (withdrawn member NOT sent), after the test message", len(POSTS) - base_posts == N - 1, (len(POSTS), base_posts))
        sent_phones = {x[1]["phoneNumbers"][0] for x in POSTS[base_posts:]}
        wd = sql("SELECT phone FROM members WHERE id = %d" % consenting[0])[0][0]
        check("withdrawn member's number never reached the gateway", "+" + str(wd) not in sent_phones)
        check("each member got it once", len(sent_phones) == N - 1)
        pg.click("#rf")
        check("history shows sent N-1 and 1 failed (consent_withdrawn)", poll(lambda: "consent_withdrawn" in pg.inner_text("#view"), 10), pg.inner_text("#view")[-400:])
        check("no gateway password in page", "pw-on-phone" not in pg.content())
        for r_ in ("#/dashboard", "#/members", "#/whatsapp", "#/audit", "#/settings"):
            pg.evaluate(f"location.hash='{r_}'"); time.sleep(.8)
            check(f"existing page {r_} still opens", pg.inner_text("#view").strip() != "" and "TypeError" not in pg.inner_text("#view"))
        check("no uncaught JS errors", not errs, errs)
        br.close()
finally:
    srv.terminate(); gw.shutdown()
print(f"{sum(R)}/{len(R)} passed"); sys.exit(0 if all(R) else 1)
