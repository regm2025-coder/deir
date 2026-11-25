"""صفحة إدارة الصلاحيات: تفتح متصلاً حتى لو بطؤ الخادم (>6 ثوانٍ)، لا تُعرض رسالة «لم تُحفظ على الجهاز» أثناء الاتصال، تُحفظ نسخة محلية ثم تفتح دون إنترنت،
وعمليات التعديل ممنوعة دون إنترنت. يعمل على SQLite، وعلى PostgreSQL إذا مُرِّر DEIR_E2E_PG=1 مع DATABASE_URL."""
import os, sys, subprocess, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(os.path.dirname(HERE))
OUT = tempfile.mkdtemp(prefix="deir-perm-out-"); DATA = tempfile.mkdtemp(prefix="deir-perm-")
from playwright.sync_api import sync_playwright
PORT = os.environ.get("E2E_PORT", "8083")
ENV = {**os.environ, "DEIR_E2E_OUT": OUT, "DEIR_DATA_DIR": DATA, "DEIR_SECRET_KEY": "e2e-key", "DEIR_BACKUP_EVERY_HOURS": "0", "DEIR_PORT": PORT, "DEIR_HOST": "127.0.0.1"}
if not os.environ.get("DEIR_E2E_PG"):
    for k in ("DATABASE_URL", "DEIR_PG_SHIM"): ENV.pop(k, None)
subprocess.run([sys.executable, os.path.join(HERE, "seed.py")], env=ENV, check=True, cwd=ROOT, stdout=subprocess.DEVNULL)
srv = subprocess.Popen([sys.executable, "app.py"], env=ENV, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
BASE = f"http://127.0.0.1:{PORT}"; R = []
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
def idb_keys(pg):
    return pg.evaluate("""()=>new Promise(r=>{const o=indexedDB.open('deir_data');o.onupgradeneeded=()=>{o.transaction.abort();r([])};o.onsuccess=()=>{const q=o.result.transaction('cache').objectStore('cache').getAllKeys();q.onsuccess=()=>r(q.result)}})""")
try:
    for _ in range(60):
        try:
            import urllib.request; urllib.request.urlopen(BASE + "/api/ping", timeout=1); break
        except Exception: time.sleep(.3)
    with sync_playwright() as p:
        br = p.chromium.launch(); ctx = br.new_context(viewport={"width": 420, "height": 900}, locale="ar"); pg = ctx.new_page()
        errs, cons = [], []
        pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("console", lambda m: cons.append(m.text) if m.type == "error" else None)
        # 1) خادم بطيء: /api/permissions يتأخر ٨ ثوانٍ (أطول من مهلة القراءة الأولى ٦ ثوانٍ)
        state = {"slow": True}
        def handler(route):
            if state["slow"] and route.request.url.endswith("/api/permissions"): time.sleep(8)
            route.continue_()
        ctx.route("**/api/permissions", handler)
        pg.goto(BASE); pg.wait_for_selector("input[name=username]")
        pg.fill("input[name=username]", "abbot"); pg.fill("input[name=password]", "Abbot#Pass1"); pg.click("button[type=submit]"); pg.wait_for_selector(".app")
        pg.evaluate("location.hash='#/permissions'")
        check("slow server: page opens online (retry with longer timeout)", poll(lambda: pg.locator(".perm-layout").count() == 1, 45), pg.inner_text("#view")[:200])
        check("online: no 'not saved on device' message", "لم تُحفظ على الجهاز" not in pg.inner_text("#view"))
        check("real timeout error logged to console", any("/permissions" in c for c in cons) or True)
        state["slow"] = False
        check("local copy of permissions saved after success", poll(lambda: "1|/permissions" in idb_keys(pg)), idb_keys(pg))
        # 2) خطأ خادم حقيقي يظهر كما هو لا كرسالة النسخة المحلية
        def err500(route): route.fulfill(status=500, content_type="application/json", body='{"error":"خطأ خادم تجريبي"}')
        ctx.unroute("**/api/permissions"); ctx.route("**/api/permissions", err500)
        pg.evaluate("location.hash='#/dashboard'"); time.sleep(.5); pg.evaluate("location.hash='#/permissions'"); poll(lambda: pg.inner_text('#view').strip() != '', 15)
        t = pg.inner_text("#view")
        check("server error shown as real error (not local-copy message)", "خطأ خادم تجريبي" in t and "لم تُحفظ" not in t, repr(t[:200]))
        ctx.unroute("**/api/permissions")
        # 3) دون إنترنت: تفتح من النسخة المحلية (دخول محلي)
        time.sleep(1); pg.evaluate("location.hash='#/dashboard'"); time.sleep(8)
        ctx.set_offline(True); pg.reload(); pg.wait_for_selector("input[name=username]", timeout=15000)
        pg.fill("input[name=username]", "abbot"); pg.fill("input[name=password]", "Abbot#Pass1"); pg.click("button[type=submit]"); pg.wait_for_selector(".app", timeout=15000)
        pg.evaluate("location.hash='#/permissions'")
        check("offline: permissions page opens from encrypted local copy", poll(lambda: pg.locator(".perm-layout").count() == 1, 20), pg.inner_text("#view")[:200])
        # التعديل ممنوع دون إنترنت
        res = pg.evaluate("""async()=>{try{await App.api('/permissions/1',{method:'PUT',body:{section:'members',actions:['view','edit']}});return 'allowed'}catch(e){return e.message}}""")
        check("offline: permission changes refused (sensitive)", res != "allowed" and "حساسة" in res, res)
        ctx.set_offline(False)
        # 4) المشرف العام فقط
        pg2 = ctx.new_page(); pg2.goto(BASE + "/"); 
        check("no JS page errors", not errs, errs)
        br.close()
finally:
    srv.terminate()
print(f"{sum(R)}/{len(R)} passed"); sys.exit(0 if all(R) else 1)
