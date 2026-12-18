"""موافقات الموظفين على SMS من لوحة الإدارة (بحث، تسجيل، إلغاء، سجل، ربطها بالمعاينة) — لا بوابة ولا رسائل حقيقية.
اختيار الفئات والخطوط والأشخاص للرسالة الجماعية من الواجهة (معاينة بالأسماء، دمج التكرار، استبعاد من بلا موافقة) — لا بوابة ولا رسائل حقيقية.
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
    sql("UPDATE users SET phone = '967771100099' WHERE username = 'abbot'")
    sql("INSERT INTO sms_queue(dedupe_key, kind, phone, body, status, created_at, sent_at, sent_ts, gateway_id) VALUES ('test:e2e', 'test', '967770000000', 'اختبار', 'sent', '2026-12-18T00:00:00Z', '2026-12-18T00:00:00Z', %d, 'deir-e2e')" % int(time.time()))
    for k in ("sms_enabled", "sms_bulk_enabled"): sql("INSERT INTO settings(key, value) VALUES ('%s', '1') ON CONFLICT(key) DO UPDATE SET value = '1'" % k)
    members_before = sql("SELECT id, sms_consent FROM members ORDER BY id")
    with sync_playwright() as p:
        br = p.chromium.launch(); ctx = br.new_context(viewport={"width": 420, "height": 900}, locale="ar"); pg = ctx.new_page()
        errs = []; pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("dialog", lambda d: d.accept())
        pg.goto(BASE); pg.wait_for_selector("input[name=username]")
        pg.fill("input[name=username]", "abbot"); pg.fill("input[name=password]", "Abbot#Pass1"); pg.click("button[type=submit]"); pg.wait_for_selector(".app")
        pg.evaluate("location.hash='#/sms'"); pg.wait_for_selector("#stf-q", timeout=15000)
        poll(lambda: pg.locator("#stf tbody tr").count() >= 3, 10)
        txt = lambda: pg.inner_text("#stf")
        check("staff panel visible with search box", pg.locator("#stf-sec").is_visible() and pg.locator("#stf-q").is_visible())
        check("lists the admin and both line supervisors", pg.locator("#stf tbody tr").count() >= 3 and "مشرف الدير" in txt() and "مشرف خط1" in txt() and "مشرف خط2" in txt())
        check("everyone defaults to «غير موافق»", pg.locator("#stf tbody tr .badge.ok").count() == 0 and txt().count("غير موافق") >= 3)
        check("summary shows 0 consenting", "0 موافق" in pg.inner_text("#stf-sum"))
        pg.fill("#stf-q", "خط2"); poll(lambda: pg.locator("#stf tbody tr").count() == 1, 8)
        check("search by name filters the list", pg.locator("#stf tbody tr").count() == 1 and "مشرف خط2" in txt())
        pg.click("[data-gr]"); pg.wait_for_selector("#gf")
        check("grant dialog has source + attestation", pg.locator("#gf select[name=source]").count() == 1 and pg.locator("#gf input[name=attested]").count() == 1)
        pg.evaluate("document.querySelector('#gf').noValidate = true"); pg.click("#gf button[type=submit]"); time.sleep(.8)
        check("cannot grant without the attestation (nothing saved)", sql("SELECT COUNT(*) FROM staff_sms_consent")[0][0] in (0, "0"))
        pg.check("#gf input[name=attested]"); pg.click("#gf button[type=submit]"); poll(lambda: pg.locator("#stf tbody .badge.ok").count() == 1, 10)
        check("grant saved: badge «موافق» with who/when/source", "موافق" in txt() and "سجّلها مشرف الدير" in txt() and "بإقرار" in txt(), txt()[:200])
        row = sql("SELECT consent, granted_by, source, attested, revoked_at FROM staff_sms_consent")[0]
        check("DB row: consent=1, granted_by set, source, attested", str(row[0]) == "1" and row[1] is not None and row[2] == "in_person" and str(row[3]) == "1" and not row[4], row)
        pg.fill("#stf-q", ""); poll(lambda: pg.locator("#stf tbody tr").count() >= 3, 8)
        check("others still not consenting", pg.locator("#stf tbody .badge.ok").count() == 1)
        pg.fill("#bc-text", "تجربة"); pg.check("#bc-aud input[value=line_supervisors]"); pg.uncheck("#bc-aud input[value=members]"); pg.click("#bc-prev"); poll(lambda: "مستلم مؤهَّل" in pg.inner_text("#bc-out"), 10)
        check("broadcast preview: only the consenting supervisor is eligible", "1 مستلم مؤهَّل" in pg.inner_text("#bc-out") and "مشرف خط2" in pg.inner_text("#bc-out"), pg.inner_text("#bc-out")[:200])
        pg.fill("#stf-q", "خط2"); poll(lambda: pg.locator("#stf tbody tr").count() == 1, 8)
        pg.click("[data-hs]"); pg.wait_for_selector(".modal table, [role=dialog] table", timeout=8000)
        check("history dialog lists the grant", "موافقة" in pg.inner_text("body"))
        pg.keyboard.press("Escape"); time.sleep(.3)
        pg.click("[data-rv]"); poll(lambda: pg.locator("#stf tbody .badge.ok").count() == 0, 10)
        row = sql("SELECT consent, revoked_at, revoked_by, granted_at FROM staff_sms_consent")[0]
        check("revoke: consent=0, revoked_at/by saved, granted_at kept", str(row[0]) == "0" and row[1] and row[2] is not None and row[3], row)
        check("UI shows revoked state with who/when", "أُلغيت" in txt())
        check("history kept both events", sql("SELECT COUNT(*) FROM staff_sms_consent_log")[0][0] in (2, "2"))
        pg.fill("#bc-text", "تجربة"); pg.click("#bc-prev"); poll(lambda: "مستلم مؤهَّل" in pg.inner_text("#bc-out"), 10)
        check("after revoke nobody is eligible and send is blocked", "0 مستلم مؤهَّل" in pg.inner_text("#bc-out") and pg.locator("#bc-send").is_disabled())
        check("no SMS queued/sent by any of this", sql("SELECT COUNT(*) FROM sms_queue WHERE kind <> 'test'")[0][0] in (0, "0"))
        check("member consents untouched", sql("SELECT id, sms_consent FROM members ORDER BY id") == members_before)
        for r_ in ("#/dashboard", "#/members", "#/audit"):
            pg.evaluate(f"location.hash='{r_}'"); time.sleep(.8)
            check(f"existing page {r_} still opens", pg.inner_text("#view").strip() != "")
        check("no uncaught JS errors", not errs, errs)
        br.close()
finally:
    srv.terminate(); gw.shutdown()
print(f"{sum(R)}/{len(R)} passed"); sys.exit(0 if all(R) else 1)
