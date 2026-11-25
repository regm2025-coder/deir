"""شبكة «ميتة لكن متصلة» (Wi‑Fi/VPN بلا إنترنت: الطلبات تعلق ولا تفشل) على جهاز Pixel 7 المحاكى — أصعب حالات الهاتف.
التشغيل: python3 tests/e2e/run_hang.py"""
import os, sys, subprocess, tempfile, sqlite3, shutil, time, asyncio, threading
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(os.path.dirname(HERE))
OUT = tempfile.mkdtemp(prefix="deir-e2e-out-"); DATA = tempfile.mkdtemp(prefix="deir-e2e-")
from playwright.sync_api import sync_playwright
ENV = {**os.environ, "DEIR_E2E_OUT": OUT, "DEIR_DATA_DIR": DATA, "DEIR_SECRET_KEY": "e2e-key", "DEIR_BACKUP_EVERY_HOURS": "0", "DEIR_PORT": "8082", "DEIR_HOST": "127.0.0.1"}
for k in ("DATABASE_URL", "DEIR_PG_SHIM"): ENV.pop(k, None)
subprocess.run([sys.executable, os.path.join(HERE, "seed.py")], env=ENV, check=True, cwd=ROOT, stdout=subprocess.DEVNULL)
srv = subprocess.Popen([sys.executable, "app.py"], env=ENV, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
BASE = "http://127.0.0.1:8090"; OK = []; BLACKHOLE = {"on": False}
def check(n, c, x=""):
    OK.append((n, bool(c))); print(("PASS " if c else "FAIL ") + n + (" :: " + str(x)[:300] if (x and not c) else ""))
def poll(fn, t=20):
    s = time.time()
    while time.time() - s < t:
        try:
            if fn(): return True
        except Exception: pass
        time.sleep(0.25)
    return False
def idb_count(page, store):
    return page.evaluate("""(s) => new Promise(r => { const o = indexedDB.open('deir_data'); o.onupgradeneeded = () => { o.transaction.abort(); r(0); };   /* لا نُنشئ القاعدة بأنفسنا: قاعدة فارغة من الاختبار تُفسد فتح التطبيق لها */ o.onsuccess = () => { try { const t = o.result.transaction(s).objectStore(s).count(); t.onsuccess = () => r(t.result); } catch (e) { r(-1); } }; o.onerror = () => r(-1); })""", store)

# وسيط TCP: عند التفعيل يبتلع كل شيء (لا ردّ ولا إغلاق) كشبكة ميتة
async def pipe(r, w, direction):
    try:
        while True:
            d = await r.read(65536)
            if not d: break
            if BLACKHOLE["on"]: continue
            w.write(d); await w.drain()
    except Exception: pass
    finally:
        try: w.close()
        except Exception: pass
async def handle(cr, cw):
    if BLACKHOLE["on"]:
        try:
            while await cr.read(65536): pass
        except Exception: pass
        return
    try: ur, uw = await asyncio.open_connection("127.0.0.1", 8082)
    except Exception: cw.close(); return
    await asyncio.gather(pipe(cr, uw, "up"), pipe(ur, cw, "down"))
def run_proxy():
    loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
    s = loop.run_until_complete(asyncio.start_server(handle, "127.0.0.1", 8090)); loop.run_forever()
threading.Thread(target=run_proxy, daemon=True).start()
try:
    for _ in range(50):
        try:
            import urllib.request; urllib.request.urlopen("http://127.0.0.1:8082/api/ping", timeout=1); break
        except Exception: time.sleep(0.2)
    with sync_playwright() as p:
        br = p.chromium.launch(); ctx = br.new_context(**p.devices["Pixel 7"], locale="ar"); pg = ctx.new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(BASE); pg.wait_for_selector("input[name=username]")
        pg.fill("input[name=username]", "abbot"); pg.fill("input[name=password]", "Abbot#Pass1"); pg.click("button[type=submit]"); pg.wait_for_selector(".app")
        check("local copy ready", poll(lambda: idb_count(pg, "cache") >= 8, 40), idb_count(pg, "cache"))
        time.sleep(2); pg.reload(); pg.wait_for_selector(".app")
        check("service worker controls the page", poll(lambda: pg.evaluate("!!navigator.serviceWorker.controller")))
        cached = pg.evaluate("caches.keys().then(async ks => { let n = []; for (const k of ks) n.push(...(await (await caches.open(k)).keys()).map(r => new URL(r.url).pathname)); return n; })")
        need = ["/", "/static/js/core.js", "/static/js/offdata.js", "/static/js/members.js", "/static/js/org.js", "/static/js/whatsapp.js", "/static/css/app.css", "/static/vendor/qrcode.js"]
        check("all app files are in the SW cache", all(x in cached for x in need), [x for x in need if x not in cached])
        # ---- (أ) الشبكة ماتت والتطبيق مفتوح: التنقل بين الأقسام
        BLACKHOLE["on"] = True; t0 = time.time()
        pg.evaluate("location.hash='#/members'")
        ok = poll(lambda: "مينا جرجس" in pg.inner_text("#view"), 25)
        check("hung network: members page opens from local copy", ok, pg.inner_text("#view")[:120])
        print("   members opened after %.1fs" % (time.time() - t0))
        for h, needle in (("#/supervisors", "خط1"), ("#/reports", "التقارير والكشوفات"), ("#/sync", "حالة المزامنة"), ("#/org", "الهيكل"), ("#/dashboard", "")):
            pg.evaluate(f"location.hash='{h}'"); good = poll(lambda: needle in pg.inner_text("#view") and "spinner" not in pg.inner_html("#view")[:300], 25)
            check("hung network: " + h + " opens", good, pg.inner_text("#view")[:100])
        # ---- (ب) إعادة فتح التطبيق والشبكة ميتة
        t0 = time.time(); pg.goto(BASE, wait_until="commit", timeout=60000)
        ok = poll(lambda: pg.locator("input[name=username]").count() == 1, 40)
        check("hung network: app opens (offline login screen) after reopening", ok, pg.inner_text("body")[:150])
        print("   login screen after %.1fs" % (time.time() - t0))
        if ok:
            pg.fill("input[name=username]", "abbot"); pg.fill("input[name=password]", "Abbot#Pass1"); pg.click("button[type=submit]"); pg.wait_for_selector(".app", timeout=15000)
            pg.evaluate("location.hash='#/members'")
            check("after reopening: abbot offline login + members list", poll(lambda: "مينا جرجس" in pg.inner_text("#view"), 25), pg.inner_text("#view")[:120])
            check("abbot permissions kept (all sections in nav)", all(x in (pg.text_content(".nav") or "") for x in ("الأعضاء", "إدارة الصلاحيات", "التقارير")))
        BLACKHOLE["on"] = False
        check("no JS page errors", not errs, errs[:3]); print("shots:", OUT); br.close()
finally:
    srv.terminate(); shutil.rmtree(DATA, ignore_errors=True)
bad = [n for n, ok in OK if not ok]
print(f"\n{len(OK)-len(bad)}/{len(OK)} passed"); sys.exit(1 if bad else 0)
