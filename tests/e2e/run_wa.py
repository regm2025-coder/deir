"""اختبار متصفح لتنبيهات واتساب. التشغيل: python3 tests/e2e/run_wa.py"""
import os, sys, subprocess, tempfile, sqlite3, shutil, time
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(os.path.dirname(HERE))
OUT = tempfile.mkdtemp(prefix="deir-e2e-out-"); DATA = tempfile.mkdtemp(prefix="deir-e2e-")
from playwright.sync_api import sync_playwright
ENV = {**os.environ, "DEIR_E2E_OUT": OUT, "DEIR_DATA_DIR": DATA, "DEIR_SECRET_KEY": "e2e-key", "DEIR_BACKUP_EVERY_HOURS": "0", "DEIR_PORT": "8080", "DEIR_HOST": "127.0.0.1"}
for k in ("DATABASE_URL", "DEIR_PG_SHIM"): ENV.pop(k, None)
subprocess.run([sys.executable, os.path.join(HERE, "seed.py")], env=ENV, check=True, cwd=ROOT, stdout=subprocess.DEVNULL)
srv = subprocess.Popen([sys.executable, "app.py"], env=ENV, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
BASE = "http://127.0.0.1:8080"; OK = []
def check(n, c, x=""):
    OK.append((n, bool(c))); print(("PASS " if c else "FAIL ") + n + (" :: " + str(x) if (x and not c) else ""))
def poll(fn, t=15):
    s = time.time()
    while time.time() - s < t:
        try:
            if fn(): return True
        except Exception: pass
        time.sleep(0.2)
    return False
def db(q, *a):
    con = sqlite3.connect(DATA + "/deir.db"); r = con.execute(q, a).fetchall(); con.close(); return r
try:
    for _ in range(50):
        try:
            import urllib.request; urllib.request.urlopen(BASE + "/api/ping", timeout=1); break
        except Exception: time.sleep(0.2)
    with sync_playwright() as p:
        br = p.chromium.launch(); pg = br.new_context(viewport={"width": 390, "height": 800}, locale="ar").new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(BASE); pg.wait_for_selector("input[name=username]")
        pg.fill("input[name=username]", "abbot"); pg.fill("input[name=password]", "Abbot#Pass1"); pg.click("button[type=submit]"); pg.wait_for_selector(".app")
        pg.evaluate("location.hash='#/whatsapp?tab=members'"); pg.wait_for_selector("[data-m]")
        pg.click("[data-m] >> nth=0"); pg.wait_for_selector("#cf")
        pg.fill("input[name=phone]", "0771234567"); pg.click("#save")
        check("phone saved but consent stays off by default", poll(lambda: db("SELECT COUNT(*) FROM members WHERE phone = '967771234567'")[0][0] == 1) and db("SELECT COUNT(*) FROM members WHERE wa_consent=1")[0][0] == 0)
        pg.wait_for_selector("[data-m]"); pg.click("[data-m] >> nth=0"); pg.wait_for_selector("#cf"); pg.check("input[name=consent]"); pg.click("#save")
        check("consent recorded with time", poll(lambda: db("SELECT COUNT(*) FROM members WHERE wa_consent=1 AND wa_consent_at IS NOT NULL")[0][0] == 1))
        pg.evaluate("location.hash='#/whatsapp'"); pg.wait_for_selector("#newann"); pg.click("#newann"); pg.wait_for_selector("#af")
        pg.fill("input[name=title]", "حفل التكريم"); pg.fill("input[name=location]", "قاعة الدير"); pg.fill("input[name=event_date]", "2026-12-20"); pg.fill("input[name=event_time]", "18:30")
        check("message auto-composed", "قاعة الدير" in pg.input_value("textarea[name=message]"))
        pg.click("#save"); pg.wait_for_selector("[data-open]")
        check("only the consenting member is a recipient", db("SELECT COUNT(*) FROM wa_deliveries")[0][0] == 1)
        href = pg.get_attribute("[data-open]", "href")
        check("wa.me link with prefilled text", href.startswith("https://wa.me/967771234567?text=") and "%D8%AD%D9%81%D9%84" in href, href)
        check("nothing claimed sent before confirmation", db("SELECT status FROM wa_deliveries")[0][0] == "pending" and "أُكِّد (1)" not in pg.inner_text("#view"))
        pg.evaluate("document.querySelector('[data-open]').addEventListener('click', e => e.preventDefault())")
        pg.click("[data-open]")
        check("opening WhatsApp records 'opened' only", poll(lambda: db("SELECT status FROM wa_deliveries")[0][0] == "opened"))
        pg.wait_for_selector('[data-st="sent"]'); pg.click('[data-st="sent"]')
        check("manual confirmation records 'sent'", poll(lambda: db("SELECT status FROM wa_deliveries")[0][0] == "sent"))
        pg.screenshot(path=OUT + "/wa_detail.png", full_page=True)
        pg.evaluate("location.hash='#/whatsapp'"); pg.wait_for_selector("table")
        check("history lists announcement", "حفل التكريم" in pg.inner_text("#view"))
        pg.screenshot(path=OUT + "/wa_list.png", full_page=True)
        check("no horizontal overflow", pg.evaluate("document.documentElement.scrollWidth") <= 390)
        check("no JS page errors", not errs, errs[:3]); print("shots:", OUT); br.close()
finally:
    srv.terminate(); shutil.rmtree(DATA, ignore_errors=True)
bad = [n for n, ok in OK if not ok]
print(f"\n{len(OK)-len(bad)}/{len(OK)} passed"); sys.exit(1 if bad else 0)
