"""اختبار متصفح حقيقي (Playwright/Chromium) لوضع العمل دون إنترنت: فتح التطبيق، دخول دون اتصال، مسح، منع التكرار،
تعارض جهازين، مزامنة تلقائية، وعدم ادّعاء النجاح قبل تأكيد الخادم.   التشغيل: python3 tests/e2e/run.py"""
import os, sys, json, time, subprocess, tempfile, sqlite3, shutil
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(os.path.dirname(HERE))
OUT = tempfile.mkdtemp(prefix="deir-e2e-out-")
from playwright.sync_api import sync_playwright
DATA = tempfile.mkdtemp(prefix="deir-e2e-")
ENV = {**os.environ, "DEIR_E2E_OUT": OUT, "DEIR_DATA_DIR": DATA, "DEIR_SECRET_KEY": "e2e-key", "DEIR_BACKUP_EVERY_HOURS": "0", "DEIR_PORT": "8077", "DEIR_HOST": "127.0.0.1"}
for k in ("DATABASE_URL", "DEIR_PG_SHIM"): ENV.pop(k, None)
subprocess.run([sys.executable, os.path.join(HERE, "seed.py")], env=ENV, check=True, cwd=ROOT)
M = json.load(open(OUT + "/members.json"))
m1, m2, m3 = M
srv = subprocess.Popen([sys.executable, "app.py"], env=ENV, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
BASE = "http://127.0.0.1:8077"
OK = []
def check(name, cond, extra=""):
    OK.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name + (" :: " + str(extra) if (extra and not cond) else ""))
def waitfor(fn, timeout=20):
    t = time.time()
    while time.time() - t < timeout:
        try:
            if fn(): return True
        except Exception: pass
        time.sleep(0.25)
    return False
def db(q, *a):
    con = sqlite3.connect(DATA + "/deir.db"); r = con.execute(q, a).fetchall(); con.close(); return r
try:
    for _ in range(50):
        try:
            import urllib.request; urllib.request.urlopen(BASE + "/api/ping", timeout=1); break
        except Exception: time.sleep(0.2)
    with sync_playwright() as p:
        br = p.chromium.launch()
        ctx = br.new_context(viewport={"width": 390, "height": 800}, locale="ar")
        page = ctx.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.goto(BASE)
        page.wait_for_selector("input[name=username]")
        check("login label is phone", "رقم الجوال" in page.inner_text(".auth-card"))
        page.fill("input[name=username]", "0771100001"); page.fill("input[name=password]", "New#Pass123"); page.click("button[type=submit]")
        page.wait_for_selector(".app")
        page.evaluate("navigator.serviceWorker.ready.then(() => true)")
        for _ in range(40):
            n = page.evaluate("""() => new Promise(r => { const o = indexedDB.open('deir_offline'); o.onsuccess = () => { const t = o.result.transaction('rosters').objectStore('rosters').count(); t.onsuccess = () => r(t.result); }; o.onerror = () => r(0); })""")
            if n: break
            time.sleep(0.25)
        check("roster+profile saved after first online login", n == 1)
        page.reload(); page.wait_for_selector(".app")  # الآن الصفحة تحت سيطرة الـ Service Worker
        time.sleep(1)
        dump = page.evaluate("""() => new Promise(r => { const o = indexedDB.open('deir_offline'); o.onsuccess = () => { const db = o.result; const out = {}; let left = 0; const names = [...db.objectStoreNames]; left = names.length;
          names.forEach(n => { const q = db.transaction(n).objectStore(n).getAll(); q.onsuccess = () => { out[n] = q.result; if (!--left) r(JSON.stringify(out) + JSON.stringify(Object.entries(localStorage))); }; }); }; })""")
        check("no plaintext password in local storage", "New#Pass123" not in dump)
        check("roster has only own line (2 members), no raw tokens", dump.count('"no":') == 2 and m1["token"] not in dump and m3["token"] not in dump and m3["name"] not in dump)
        # ---- انقطاع
        ctx.set_offline(True)
        page.reload()
        page.wait_for_selector("input[name=username]", timeout=15000)
        check("app opens offline (service worker) -> offline login", "وضع عدم الاتصال" in page.inner_text(".auth-card"))
        page.fill("input[name=username]", "771100001"); page.fill("input[name=password]", "wrong-pass"); page.click("button[type=submit]")
        page.wait_for_selector("#msg:not([hidden])")
        check("offline wrong password rejected", "غير صحيحة" in page.inner_text("#msg"))
        page.fill("input[name=username]", "771100009"); page.fill("input[name=password]", "New#Pass123"); page.click("button[type=submit]")
        page.wait_for_selector("#msg:not([hidden])")
        check("offline unknown phone rejected", "لا توجد بيانات" in page.inner_text("#msg"))
        page.fill("input[name=username]", "+967 771 100 001"); page.fill("input[name=password]", "New#Pass123"); page.click("button[type=submit]")
        page.wait_for_selector("#ev", timeout=15000)
        check("offline login ok -> scan page", True)
        check("chip shows offline", "غير متصل" in page.inner_text("#sync-chip"))
        navs = page.eval_on_selector_all(".nav a", "els => els.filter(e => e.offsetParent !== null).map(e => e.dataset.nav)")
        page.goto(BASE + "/#/dashboard"); time.sleep(0.6)
        check("offline: other pages now open from the local copy (no forced redirect)", page.evaluate("location.hash") == "#/dashboard", page.evaluate("location.hash"))
        page.goto(BASE + "/#/scan"); page.wait_for_selector("#mi", timeout=10000)
        # مسح يدوي
        page.fill("#mi", str(m1["no"])); page.press("#mi", "Enter")
        waitfor(lambda: "حُفظ على الجهاز" in page.inner_text("#result"))
        check("manual scan saved locally with name", m1["name"] in page.inner_text("#result"))
        page.fill("#mi", str(m1["no"])); page.press("#mi", "Enter")
        waitfor(lambda: "مسجّل على هذا الجهاز" in page.inner_text("#result"))
        check("same member+event blocked on same device", True)
        R = lambda js: page.evaluate(js)
        r = R(f"App.off.enqueue({{event_id:1, method:'qr', code:{json.dumps(m2['qr'])}}})")
        check("qr scan (own line) queued", r.get("ok") and r["item"]["name"] == m2["name"], r)
        r = R(f"App.off.enqueue({{event_id:1, method:'qr', code:'DEIR1.{m2['no']}.AAAAAAAAAAAA'}})")
        check("forged qr rejected offline", r.get("reject"), r)
        r = R(f"App.off.enqueue({{event_id:1, method:'qr', code:'hello'}})")
        check("garbage qr rejected", r.get("reject"), r)
        r = R(f"App.off.enqueue({{event_id:1, method:'qr', code:{json.dumps(m3['qr'])}}})")
        check("qr of other line queued without exposing its data", r.get("ok") and r["item"]["name"] is None, r)
        r = R(f"App.off.enqueue({{event_id:1, method:'qr', code:{json.dumps(m3['qr'])}}})")
        check("duplicate qr same device blocked", r.get("dup"), r)
        r = R(f"App.off.enqueue({{event_id:2, method:'qr', code:{json.dumps(m2['qr'])}}})")
        check("same member other event allowed", r.get("ok"), r)
        time.sleep(0.5)
        chip = page.inner_text("#sync-chip")
        check("pending counter visible (4)", "4" in chip and "بانتظار" in chip, chip)
        check("pending items have unique ids", len(set(R("App.off.list(App.state.user.id).then(l=>l.map(x=>x.op_id))"))) == 4)
        item = R("App.off.list(App.state.user.id).then(l=>l[l.length-1])")
        check("item has event, member_no, device, time", all(item.get(k) for k in ("event_id", "member_no", "device_id", "ts", "op_id")), item)
        page.screenshot(path=OUT + "/offline_scan.png")
        # ---- جهاز/مشرف آخر يسجل أثناء الانقطاع
        rq = p.request.new_context(base_url=BASE)
        s = rq.get("/api/session").json(); cs = s["csrf"]
        lg = rq.post("/api/login", data={"phone": "771100002", "password": "New#Pass123"}, headers={"X-CSRF-Token": cs}); cs = lg.json()["csrf"]
        # m2: سجّله الجهاز الآخر قبل ساعة (أقدم) ⇒ عمليتنا ستكون مكررة
        r = rq.post("/api/attendance/scan", data={"event_id": 1, "code": m2["qr"], "offline_ts": int((time.time() - 3600) * 1000), "op_id": "other-device-op-0001", "device_id": "dev-other-device"}, headers={"X-CSRF-Token": cs})
        check("other device recorded m2 earlier", r.json()["status"] == "ok", r.text())
        # m1: سجّله الآخر الآن (أحدث من مسحنا) ⇒ عمليتنا أقدم وتحل محله
        r = rq.post("/api/attendance/scan", data={"event_id": 1, "code": m1["qr"], "op_id": "other-device-op-0002"}, headers={"X-CSRF-Token": cs})
        check("other device recorded m1 later", r.json()["status"] == "ok", r.text())
        # ---- عودة الاتصال مع فشل الخادم: لا نجاح مزعوم
        page.route("**/api/attendance/scan", lambda route: route.fulfill(status=500, content_type="application/json", body='{"error":"server down"}'))
        ctx.set_offline(False)
        page.evaluate("window.dispatchEvent(new Event('online'))")
        waitfor(lambda: page.evaluate("!App.state.offline"))
        time.sleep(1.5)
        c1 = R("App.off.counts()")
        check("auto re-login after reconnect (no stored password)", R("!!App.state.user && !App.state.offline"))
        check("server 500 -> nothing marked synced, all still pending", c1["pending"] == 4 and c1["synced"] == 0, c1)
        page.unroute("**/api/attendance/scan")
        page.evaluate("App.off.sync()")
        for _ in range(60):
            c2 = R("App.off.counts()")
            if c2["pending"] == 0: break
            time.sleep(0.3)
        check("all synced after server confirms", c2["pending"] == 0, c2)
        L = {x["member_no"] * 10 + x["event_id"]: x for x in R("App.off.list(App.state.user.id)")}
        check("m1 (ours older) synced", L[m1["no"] * 10 + 1]["status"] == "synced", L[m1["no"] * 10 + 1])
        check("m2 (other device earlier) flagged for review", L[m2["no"] * 10 + 1]["status"] == "review" and "مسبقاً" in L[m2["no"] * 10 + 1]["msg"], L[m2["no"] * 10 + 1])
        check("m3 synced", L[m3["no"] * 10 + 1]["status"] == "synced")
        check("m2 other event synced", L[m2["no"] * 10 + 2]["status"] == "synced")
        check("synced items no longer hold qr code", all("code" not in x for x in L.values()))
        # ---- قاعدة البيانات
        att = {(r[0], r[1]): r for r in db("SELECT a.event_id, m.member_no, a.scanned_by_name, a.offline, a.scanned_at FROM attendance a JOIN members m ON m.id=a.member_id")}
        check("m1 attendance kept as earliest (by sup1)", att[(1, m1["no"])][2] == "مشرف خط1", att.get((1, m1["no"])))
        check("m2 attendance stays with earlier other-device record", att[(1, m2["no"])][2] == "مشرف خط2", att.get((1, m2["no"])))
        check("exactly one attendance per (event,member)", len(db("SELECT event_id, member_id FROM attendance GROUP BY event_id, member_id HAVING COUNT(*)>1")) == 0)
        scans = db("SELECT result, device_id, client_ts, offline FROM attendance_scans")
        check("attempt log keeps all attempts incl. duplicate + superseded", {r[0] for r in scans} >= {"recorded", "duplicate", "superseded"}, scans)
        check("device_id & client_ts stored for offline ops", sum(1 for r in scans if r[1] and r[1].startswith("dev-") and r[2]) >= 4, scans)
        check("supersede audited", db("SELECT COUNT(*) FROM audit_log WHERE action='attendance.superseded'")[0][0] >= 1)
        # ---- إعادة الإرسال لا تكرر
        before = db("SELECT COUNT(*) FROM attendance_scans")[0][0]
        R("App.off.sync()"); time.sleep(0.5)
        rq2 = p.request.new_context(base_url=BASE)
        s2 = rq2.get("/api/session").json()["csrf"]; l2 = rq2.post("/api/login", data={"phone": "771100001", "password": "New#Pass123"}, headers={"X-CSRF-Token": s2}); s2 = l2.json()["csrf"]
        op = L[m1["no"] * 10 + 1]["op_id"]
        rr = rq2.post("/api/attendance/scan", data={"event_id": 1, "code": m1["qr"], "op_id": op}, headers={"X-CSRF-Token": s2})
        check("replay of same op_id is idempotent", rr.ok and db("SELECT COUNT(*) FROM attendance_scans")[0][0] == before, rr.text())
        page.reload(); page.wait_for_selector(".app"); page.goto(BASE + "/#/scan"); page.wait_for_selector("#ev")
        time.sleep(1)
        panel = page.inner_text("#qinfo")
        check("UI shows statuses (synced/review) after reload", "تمت المزامنة" in panel and "تحتاج مراجعة" in panel, panel[:200])
        page.screenshot(path=OUT + "/online_after_sync.png", full_page=True)
        # ---- قفل المحاولات دون اتصال
        ctx.set_offline(True); page.evaluate("App.logout()"); time.sleep(0.8); page.reload(); page.wait_for_selector("input[name=username]")
        for i in range(5):
            page.fill("input[name=username]", "771100001"); page.fill("input[name=password]", "bad-pass-" + str(i)); page.click("button[type=submit]"); time.sleep(0.5)
        page.fill("input[name=username]", "771100001"); page.fill("input[name=password]", "New#Pass123"); page.click("button[type=submit]"); time.sleep(0.6)
        check("offline lockout after 5 wrong attempts", "انتظر" in page.inner_text("#msg"), page.inner_text("#msg"))
        check("no JS page errors", not errs, errs[:3])
        br.close()
finally:
    srv.terminate()
    shutil.rmtree(DATA, ignore_errors=True)
bad = [n for n, ok in OK if not ok]
print(f"\n{len(OK)-len(bad)}/{len(OK)} passed"); sys.exit(1 if bad else 0)
