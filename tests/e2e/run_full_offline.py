"""اختبار متصفح للعمل دون إنترنت في كل الأقسام: قراءة محلية، إضافة/تعديل محلي، مزامنة عند العودة، تعارض، منع التكرار، وصلاحيات المسؤول."""
import os, sys, json, subprocess, tempfile, sqlite3, shutil, time
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(os.path.dirname(HERE))
OUT = tempfile.mkdtemp(prefix="deir-e2e-out-"); DATA = tempfile.mkdtemp(prefix="deir-e2e-")
from playwright.sync_api import sync_playwright
ENV = {**os.environ, "DEIR_E2E_OUT": OUT, "DEIR_DATA_DIR": DATA, "DEIR_SECRET_KEY": "e2e-key", "DEIR_BACKUP_EVERY_HOURS": "0", "DEIR_PORT": "8081", "DEIR_HOST": "127.0.0.1"}
for k in ("DATABASE_URL", "DEIR_PG_SHIM"): ENV.pop(k, None)
subprocess.run([sys.executable, os.path.join(HERE, "seed.py")], env=ENV, check=True, cwd=ROOT, stdout=subprocess.DEVNULL)
srv = subprocess.Popen([sys.executable, "app.py"], env=ENV, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
BASE = "http://127.0.0.1:8081"; OK = []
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
def db(q, *a):
    con = sqlite3.connect(DATA + "/deir.db"); r = con.execute(q, a).fetchall(); con.close(); return r
def idb_count(page, store):
    return page.evaluate("""(s) => new Promise(r => { const o = indexedDB.open('deir_data'); o.onupgradeneeded = () => { o.transaction.abort(); r(0); };   /* لا نُنشئ القاعدة بأنفسنا: قاعدة فارغة من الاختبار تُفسد فتح التطبيق لها */ o.onsuccess = () => { try { const t = o.result.transaction(s).objectStore(s).count(); t.onsuccess = () => r(t.result); } catch (e) { r(-1); } }; o.onerror = () => r(-1); })""", store)
try:
    for _ in range(50):
        try:
            import urllib.request; urllib.request.urlopen(BASE + "/api/ping", timeout=1); break
        except Exception: time.sleep(0.2)
    with sync_playwright() as p:
        br = p.chromium.launch(); ctx = br.new_context(viewport={"width": 1000, "height": 900}, locale="ar"); pg = ctx.new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(BASE); pg.wait_for_selector("input[name=username]")
        pg.fill("input[name=username]", "abbot"); pg.fill("input[name=password]", "Abbot#Pass1"); pg.click("button[type=submit]"); pg.wait_for_selector(".app")
        check("local copy saved after online login (members+cards encrypted)", poll(lambda: idb_count(pg, "cache") >= 8), idb_count(pg, "cache"))
        raw = pg.evaluate("""() => new Promise(r => { const o = indexedDB.open('deir_data'); o.onupgradeneeded = () => { o.transaction.abort(); r(0); };   /* لا نُنشئ القاعدة بأنفسنا: قاعدة فارغة من الاختبار تُفسد فتح التطبيق لها */ o.onsuccess = () => { const q = o.result.transaction('cache').objectStore('cache').getAll(); q.onsuccess = () => r(JSON.stringify(q.result.map(x => Object.keys(x)))); }; })""")
        check("cache entries are ciphertext only", '"ct"' in raw and "full_name" not in raw)
        time.sleep(1.5); pg.reload(); pg.wait_for_selector(".app"); time.sleep(2)
        # ---- انقطاع
        ctx.set_offline(True); pg.reload(); pg.wait_for_selector("input[name=username]", timeout=15000)
        pg.fill("input[name=username]", "abbot"); pg.fill("input[name=password]", "Abbot#Pass1"); pg.click("button[type=submit]")
        pg.wait_for_selector(".app", timeout=15000); time.sleep(1)
        pg.evaluate("location.hash='#/members'"); pg.wait_for_selector("table", timeout=15000)
        txt = pg.inner_text("#view")
        check("offline: members list from local copy", "مينا جرجس" in txt and "كيرلس ناجي" in txt, txt[:200])
        pg.evaluate("location.hash='#/supervisors'"); time.sleep(1.2)
        check("offline: supervisors/lines page opens", "خط1" in pg.inner_text("#view"), pg.inner_text("#view")[:150])
        pg.evaluate("location.hash='#/reports'"); time.sleep(1.5)
        check("offline: reports from local data", "خط" in pg.inner_text("#view") or "الحضور" in pg.inner_text("#view"))
        pg.evaluate("location.hash='#/cards?ids=" + str(db("SELECT id FROM members ORDER BY id")[0][0]) + "'"); time.sleep(1.5)
        check("offline: card prepared from local data", pg.locator(".card-print, .id-card, .pcard, [class*=card]").count() > 0 and "تعذّر" not in pg.inner_text("#view"), pg.inner_text("#view")[:150])
        pg.evaluate("location.hash='#/scan'"); time.sleep(1.2)
        check("offline: scan page opens for abbot", pg.locator("#ev").count() == 1)
        # ---- إضافة وتعديل دون إنترنت
        pg.evaluate("location.hash='#/members'"); pg.wait_for_selector("#add"); n0 = db("SELECT COUNT(*) FROM members")[0][0]
        mid0 = db("SELECT id, region, age FROM members ORDER BY id LIMIT 1")[0]
        pg.evaluate("""async (lid) => { const f = new FormData(); f.append('full_name','سمعان بولس إسحق'); f.append('region','الوادي'); f.append('age','17'); f.append('phone','0771987654'); f.append('wa_consent','1'); f.append('line_id', lid); await App.api('/members', {method:'POST', form:f}); }""", db("SELECT id FROM lines ORDER BY id")[0][0])
        pg.evaluate("""async (id) => { const f = new FormData(); f.append('full_name', (await App.api('/members/'+id)).member.full_name); f.append('region','المحلية'); f.append('age','16'); f.append('phone', '0771987655'); await App.api('/members/'+id, {method:'PUT', form:f}); }""", mid0[0])
        res = pg.evaluate("""async (lid) => { const out = []; const t = async (fn) => { try { await fn(); out.push('queued'); } catch (e) { out.push(e.status); } };
          const mk = (ph) => { const f = new FormData(); f.append('full_name','اسم آخر كامل'); f.append('region','x'); f.append('age','20'); f.append('line_id', lid); if (ph !== null) f.append('phone', ph); return f; };
          await t(() => App.api('/members', {method:'POST', form: mk(null)}));
          await t(() => App.api('/members', {method:'POST', form: mk('12')}));
          await t(() => App.api('/members', {method:'POST', form: mk('0771987654')}));
          return out; }""", db("SELECT id FROM lines ORDER BY id")[0][0])
        check("offline: phone required / validated / unique (instant feedback)", res == [400, 400, 409], res)
        check("offline add/edit do not touch the server", db("SELECT COUNT(*) FROM members")[0][0] == n0)
        check("queued locally (2 ops)", idb_count(pg, "ops") == 2)
        pg.evaluate("location.hash='#/members?x=1'"); time.sleep(1); pg.evaluate("location.hash='#/members'"); time.sleep(1.2)
        t = pg.inner_text("#view")
        check("offline: new + edited member visible locally as pending", "سمعان بولس إسحق" in t and "قيد المزامنة" in t)
        pg.evaluate("location.hash='#/sync'"); pg.wait_for_selector(".wa-row", timeout=8000)
        check("sync page lists pending ops", pg.locator(".wa-row").count() == 2 and "بانتظار الإرسال" in pg.inner_text("#view"))
        # ---- تعارض: الخادم يتغير من جهاز آخر
        rq = p.request.new_context(base_url=BASE); cs = rq.get("/api/session").json()["csrf"]; cs = rq.post("/api/login", data={"phone": "abbot", "password": "Abbot#Pass1"}, headers={"X-CSRF-Token": cs}).json()["csrf"]
        r = rq.put(f"/api/members/{mid0[0]}", multipart={"full_name": db("SELECT full_name FROM members WHERE id=?", mid0[0])[0][0], "region": "من جهاز آخر", "age": str(mid0[2])}, headers={"X-CSRF-Token": cs})
        check("other device changed the same member meanwhile", r.ok, r.text())
        pg.evaluate("window.__sn=0")
        # ---- عودة الاتصال: مزامنة تلقائية
        ctx.set_offline(False)
        check("auto-sync after reconnect: one new member, no duplicates", poll(lambda: db("SELECT COUNT(*) FROM members")[0][0] == n0 + 1, 40), db("SELECT COUNT(*) FROM members")[0][0])
        poll(lambda: db("SELECT age FROM members WHERE id=?", mid0[0])[0][0] == 16, 40)   # العمليات تُرسَل بالتتابع: التعديل بعد الإضافة
        row = db("SELECT region, age FROM members WHERE id=?", mid0[0])[0]
        check("conflict: server value kept for region, my non-conflicting age applied", row[0] == "من جهاز آخر" and row[1] == 16, row)
        check("offline-added member synced with normalized phone + consent time", db("SELECT phone, wa_consent, wa_consent_at FROM members WHERE full_name = 'سمعان بولس إسحق'")[0][0] == "967771987654" and db("SELECT wa_consent_at FROM members WHERE full_name = 'سمعان بولس إسحق'")[0][0] is not None)
        check("conflicting local value preserved in audit", poll(lambda: any("المحلية" in x[0] for x in db("SELECT details FROM audit_log WHERE action='member.conflict'"))))
        pg.evaluate("location.hash='#/sync'"); pg.wait_for_selector(".wa-row", timeout=10000); time.sleep(1)
        t = pg.inner_text("#view")
        check("sync page shows synced + conflict needing review", "تمت المزامنة" in t and "تعارض" in t, t[:300])
        pg.evaluate("App.data.sync()"); time.sleep(1.5)
        check("re-sync does not duplicate", db("SELECT COUNT(*) FROM members")[0][0] == n0 + 1)
        check("sync_ops recorded server side", db("SELECT COUNT(*) FROM sync_ops")[0][0] >= 2)
        check("no JS page errors", not errs, errs[:3])
        pg.screenshot(path=OUT + "/sync.png", full_page=True)
        br.close()
        # ---- مسؤول بصلاحية اطلاع فقط دون إنترنت
        br = p.chromium.launch(); ctx = br.new_context(viewport={"width": 1000, "height": 900}, locale="ar"); pg = ctx.new_page()
        pg.on("pageerror", lambda e: errs.append(str(e)))
        oid = db("SELECT id FROM officials WHERE full_name = 'سالم عبدالله بافضل'")[0][0]
        a = p.request.new_context(base_url=BASE); c1 = a.get("/api/session").json()["csrf"]; c1 = a.post("/api/login", data={"phone": "abbot", "password": "Abbot#Pass1"}, headers={"X-CSRF-Token": c1}).json()["csrf"]
        H = {"X-CSRF-Token": c1}
        check("official account", a.post(f"/api/org/officials/{oid}/account", data={"phone": "771600001", "password": "Temp#Pass12"}, headers=H).status == 201)
        a.put(f"/api/permissions/{oid}", data={"section": "members", "actions": ["view"]}, headers=H)
        o = p.request.new_context(base_url=BASE); c2 = o.get("/api/session").json()["csrf"]; c2 = o.post("/api/login", data={"phone": "771600001", "password": "Temp#Pass12"}, headers={"X-CSRF-Token": c2}).json()["csrf"]
        o.post("/api/password", data={"old_password": "Temp#Pass12", "new_password": "New#Pass1234"}, headers={"X-CSRF-Token": c2})
        pg.goto(BASE); pg.wait_for_selector("input[name=username]"); pg.fill("input[name=username]", "771600001"); pg.fill("input[name=password]", "New#Pass1234"); pg.click("button[type=submit]"); pg.wait_for_selector(".app")
        check("official: local copy saved", poll(lambda: idb_count(pg, "cache") >= 2))
        time.sleep(1.5); pg.reload(); pg.wait_for_selector(".app"); time.sleep(1.5)
        ctx.set_offline(True); pg.reload(); pg.wait_for_selector("input[name=username]", timeout=15000)
        pg.fill("input[name=username]", "771600001"); pg.fill("input[name=password]", "New#Pass1234"); pg.click("button[type=submit]"); pg.wait_for_selector(".app", timeout=15000); time.sleep(1)
        pg.evaluate("location.hash='#/members'"); pg.wait_for_selector("table", timeout=15000)
        check("official offline: view works, add button hidden", pg.locator("#add").is_hidden() and "مينا جرجس" in pg.inner_text("#view"))
        res = pg.evaluate("""async () => { try { const f = new FormData(); f.append('full_name','اسم مزور كامل'); f.append('region','x'); f.append('age','20'); f.append('line_id','1'); await App.api('/members', {method:'POST', form:f}); return 'queued'; } catch (e) { return 'denied:' + e.status; } }""")
        check("official cannot queue an operation beyond his permissions", res == "denied:403" and idb_count(pg, "ops") == 0, res)
        pg.evaluate("location.hash='#/permissions'"); check("official cannot open permissions page offline", poll(lambda: "permissions" not in pg.evaluate("location.hash")))
        res = pg.evaluate("""async () => { try { await App.api('/permissions/1', {method:'PUT', body:{preset:'all'}}); return 'ok'; } catch (e) { return 'denied'; } }""")
        check("sensitive operations refused offline", res == "denied")
        check("no JS page errors (official)", not errs, errs[:3]); print("shots:", OUT); br.close()
finally:
    srv.terminate(); shutil.rmtree(DATA, ignore_errors=True)
bad = [n for n, ok in OK if not ok]
print(f"\n{len(OK)-len(bad)}/{len(OK)} passed"); sys.exit(1 if bad else 0)
