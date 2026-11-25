"""كل صفحات التطبيق دون إنترنت بحساب المشرف العام، بعد تحميل البيانات متصلاً ثم قطع الشبكة، وبحالات بيانات محلية ناقصة/قديمة:
حزمة المسح غير موجودة، بصيغة قديمة بلا events، مناسبات فارغة، عملية مُلغاة في طابور المزامنة… لا يجوز أن تظهر أي صفحة رسالة خطأ برمجي (Cannot read properties…).
python3 tests/e2e/run_offline_pages.py"""
import os, sys, json, subprocess, tempfile, time, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(os.path.dirname(HERE))
OUT = tempfile.mkdtemp(prefix="deir-offp-out-"); DATA = tempfile.mkdtemp(prefix="deir-offp-")
from playwright.sync_api import sync_playwright
PORT = os.environ.get("E2E_PORT", "8087")
ENV = {**os.environ, "DEIR_E2E_OUT": OUT, "DEIR_DATA_DIR": DATA, "DEIR_SECRET_KEY": "k", "DEIR_BACKUP_EVERY_HOURS": "0", "DEIR_PORT": PORT, "DEIR_HOST": "127.0.0.1"}
if not os.environ.get("DEIR_E2E_PG"):
    for k in ("DATABASE_URL", "DEIR_PG_SHIM"): ENV.pop(k, None)
subprocess.run([sys.executable, os.path.join(HERE, "seed.py")], env=ENV, check=True, cwd=ROOT, stdout=subprocess.DEVNULL)
srv = subprocess.Popen([sys.executable, "app.py"], env=ENV, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
BASE = f"http://127.0.0.1:{PORT}"; R = []
ROUTES = ["dashboard", "members", "members?no_phone=1", "cards?ids=1,2", "sync", "scan", "reports", "reports?tab=line", "reports?tab=summary", "supervisors", "events",
          "whatsapp", "org", "permissions", "audit", "settings"]
BAD = ("Cannot read", "undefined", "is not a function", "is not iterable", "TypeError", "null")
def check(n, c, x=""):
    R.append(bool(c)); print(("PASS " if c else "FAIL ") + n + (" :: " + str(x)[:400] if (x and not c) else ""))
def poll(fn, t=25):
    s = time.time()
    while time.time() - s < t:
        try:
            if fn(): return True
        except Exception: pass
        time.sleep(.2)
    return False
def sweep(pg, tag, routes=ROUTES):
    bad = []
    for r in routes:
        pg.evaluate(f"location.hash='#/{r}'"); poll(lambda: pg.locator("#view .loading").count() == 0, 12); time.sleep(.3)
        t = pg.inner_text("#view").strip()
        if (not t) or any(b in t for b in BAD) or pg.locator("#view [data-retry]").count():
            bad.append((r, t[:120].replace("\n", " ")))
    check(f"{tag}: all {len(routes)} pages open offline", not bad, bad)
    return bad
def relogin(pg):   # إعادة تحميل الصفحة دون إنترنت ثم الدخول المحلي بالحساب المحفوظ على الجهاز
    pg.reload(); pg.wait_for_selector("input[name=username], .app", timeout=20000)
    if pg.locator("input[name=username]").count():
        pg.fill("input[name=username]", "abbot"); pg.fill("input[name=password]", "Abbot#Pass1"); pg.click("button[type=submit]")
    pg.wait_for_selector(".app", timeout=20000); time.sleep(1.2)
JS_OP = """([db, store, op, arg]) => new Promise((res, rej) => { const o = indexedDB.open(db); o.onerror = () => rej('open');
  o.onsuccess = () => { const d = o.result, rw = op === 'keys' || op === 'all' ? 'readonly' : 'readwrite', t = d.transaction(store, rw), s = t.objectStore(store);
    if (op === 'keys') { const q = s.getAllKeys(); q.onsuccess = () => res(q.result); }
    else if (op === 'all') { const q = s.getAll(); q.onsuccess = () => res(q.result); }
    else if (op === 'clear') s.clear();
    else if (op === 'delete') s.delete(arg);
    else if (op === 'put') s.put(arg);
    else if (op === 'strip_events') { s.getAll().onsuccess = (e) => e.target.result.forEach((x) => { delete x.events; s.put(x); }); }
    if (!(op === 'keys' || op === 'all')) t.oncomplete = () => res(1); }; })"""
def idb(pg, db, store, op, arg=None):   # CSP يمنع eval: عمليات IndexedDB ثابتة
    return pg.evaluate(JS_OP, [db, store, op, arg])

try:
    for _ in range(60):
        try: urllib.request.urlopen(BASE + "/api/ping", timeout=1); break
        except Exception: time.sleep(.3)
    with sync_playwright() as p:
        br = p.chromium.launch(); ctx = br.new_context(viewport={"width": 412, "height": 900}, locale="ar"); pg = ctx.new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(BASE); pg.wait_for_selector("input[name=username]")
        pg.fill("input[name=username]", "abbot"); pg.fill("input[name=password]", "Abbot#Pass1"); pg.click("button[type=submit]"); pg.wait_for_selector(".app")
        # 1) بعد الدخول المتصل: نتأكد أن البيانات المحلية اكتملت (الأعضاء + المناسبات + حزمة المسح) قبل قطع الشبكة
        pre = poll(lambda: "1|prefetch_at" in idb(pg, "deir_data", "cache", "keys"), 60)
        check("online login: local data store completed (prefetch_at)", pre)
        keys = idb(pg, "deir_data", "cache", "keys")
        check("IndexedDB holds members_all, /events, /lines", all(k in keys for k in ("1|members_all", "1|/events", "1|/lines")), keys)
        ros = idb(pg, "deir_offline", "rosters", "all")
        check("scan roster saved with events array", ros and isinstance(ros[0].get("events"), list) and len(ros[0]["events"]) > 0, ros and list(ros[0].keys()))
        # 2) قطع الشبكة والدخول المحلي ثم كل الصفحات
        ctx.set_offline(True); pg.reload(); pg.wait_for_selector("input[name=username]", timeout=20000)
        pg.fill("input[name=username]", "abbot"); pg.fill("input[name=password]", "Abbot#Pass1"); pg.click("button[type=submit]"); pg.wait_for_selector(".app", timeout=20000)
        poll(lambda: pg.evaluate("App.state.offline === true"), 10)
        sweep(pg, "baseline")
        # 3) حزمة المسح بصيغة قديمة (بلا events) — كانت تجعل App.events تعيد undefined فيسقط events[0]
        idb(pg, "deir_offline", "rosters", "strip_events")
        relogin(pg)
        sweep(pg, "legacy roster without events", ["reports", "reports?tab=line", "scan", "dashboard", "members"])
        # 4) حزمة المسح محذوفة بالكامل
        idb(pg, "deir_offline", "rosters", "clear")
        relogin(pg)
        sweep(pg, "no roster at all", ["reports", "scan", "dashboard", "members", "events"])
        # 5) مناسبات المسح فارغة وكاش /events محذوف: يجب رسالة واضحة لا انهيار
        idb(pg, "deir_data", "cache", "delete", "1|/events")
        relogin(pg)
        sweep(pg, "no events anywhere", ["reports", "scan"])
        pg.evaluate("location.hash='#/scan'"); time.sleep(1)
        check("no events: clear explanatory message (not fake data)", "مناسبات" in pg.inner_text("#view") and "الإنترنت" in pg.inner_text("#view"), pg.inner_text("#view")[:200])
        # 6) عملية مُلغاة (discarded) في طابور المزامنة — حالة غير معروفة لجدول التسميات
        pg.evaluate("location.hash='#/members'"); poll(lambda: pg.locator("#add").count() == 1, 15)
        idb(pg, "deir_data", "ops", "put", {"op_id": "x-disc", "uid": 1, "kind": "member.update", "status": "discarded", "created": int(time.time() * 1000), "target": 1})
        idb(pg, "deir_data", "ops", "put", {"op_id": "x-odd", "uid": 1, "kind": "member.update", "status": "brand_new_status", "created": int(time.time() * 1000), "target": 1})
        pg.evaluate("location.hash='#/sync'"); time.sleep(1.2)
        check("sync page tolerates discarded/unknown op statuses", "Cannot read" not in pg.inner_text("#view") and pg.locator("#view [data-retry]").count() == 0, pg.inner_text("#view")[:200])
        # 7) العودة للاتصال: الصفحات تُحمَّل من الخادم من جديد دون أخطاء
        ctx.set_offline(False); time.sleep(3)
        check("no uncaught JS errors across the whole run", not errs, errs[:3])
        br.close()
finally:
    srv.terminate()
print(f"{sum(R)}/{len(R)} passed"); sys.exit(0 if all(R) else 1)
