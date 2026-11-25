"""قياس أداء الواجهة في Chromium بمحاكاة هاتف Android (Pixel 7) مع كبح المعالج والشبكة، على خادم PostgreSQL بتأخير صناعي.
يقيس: فتح التطبيق (بارد/دافئ)، الدخول، كل صفحة (زمن حتى ظهور المحتوى + عدد طلبات API + حجم المنقول)، فتح نموذج إضافة عضو، زمن حفظ عضو.
python3 tests/perf/client_perf.py --rtt-ms 40 --net 4g --label before --out result.json"""
import os, sys, json, time, argparse, subprocess, tempfile, urllib.request
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ap = argparse.ArgumentParser(); ap.add_argument("--rtt-ms", type=float, default=40); ap.add_argument("--net", default="4g"); ap.add_argument("--cpu", type=float, default=4)
ap.add_argument("--label", default="run"); ap.add_argument("--out"); ap.add_argument("--members", type=int, default=300); ap.add_argument("--port", default="8090"); a = ap.parse_args()
NET = {"fast": (0, 50e6/8, 50e6/8), "4g": (60, 9e6/8, 4.5e6/8), "slow4g": (150, 1.6e6/8, 0.75e6/8), "3g": (300, 0.4e6/8, 0.4e6/8)}[a.net]
DB = "deir_cperf"; B = "/usr/lib/postgresql/16/bin"
subprocess.run(["/var/tmp/pgtest/ensure.sh"]); 
for c in ([B + "/dropdb", "-h", "127.0.0.1", "-p", "54329", "--force", "--if-exists", DB], [B + "/createdb", "-h", "127.0.0.1", "-p", "54329", DB]):
    subprocess.run(["runuser", "-u", "postgres", "--"] + c, stderr=subprocess.DEVNULL)
URL = f"postgresql://postgres@127.0.0.1:54329/{DB}"
ENV = {**os.environ, "DEIR_PG_SHIM": "1", "DATABASE_URL": URL, "DEIR_SECRET_KEY": "perf", "DEIR_BACKUP_EVERY_HOURS": "0", "DEIR_PORT": a.port, "DEIR_PERF_RTT_MS": "0", "DEIR_DATA_DIR": tempfile.mkdtemp()}
# تهيئة البيانات بلا تأخير
seed = f'''
import os,sys; sys.path.insert(0,{ROOT!r})
import app as A
A.init_db(); c=A.app.test_client(); cs=c.get("/api/session").json["csrf"]; H=lambda:{{"X-CSRF-Token":cs}}
assert c.post("/api/setup",json={{"username":"abbot","password":"Abbot#Pass1","full_name":"مشرف الدير"}},headers=H()).status_code==200
cs=c.post("/api/login",json={{"phone":"abbot","password":"Abbot#Pass1"}},headers=H()).json["csrf"]
for i in range(1,4): assert c.post("/api/supervisors",json={{"phone":"77110000%d"%i,"password":"Temp#Pass12","full_name":"مشرف %d"%i,"line_name":"خط%d"%i,"region":"المنطقة"}},headers=H()).status_code==201
L=[l["id"] for l in c.get("/api/lines").json["lines"]]
for i in range({a.members}): assert c.post("/api/members",data={{"full_name":"عضو تجريبي رقم %d"%i,"region":"الحي %d"%(i%5),"age":"15","phone":"771%06d"%(500000+i),"line_id":str(L[i%3])}},headers=H()).status_code==201
'''
subprocess.run([sys.executable, "-c", seed], env=ENV, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
srv = subprocess.Popen([sys.executable, os.path.join(ROOT, "tests/perf/serve_rtt.py")], env={**ENV, "DEIR_PERF_RTT_MS": str(a.rtt_ms)}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
BASE = f"http://127.0.0.1:{a.port}"
from playwright.sync_api import sync_playwright
R = {"label": a.label, "rtt_ms": a.rtt_ms, "net": a.net, "cpu": a.cpu}
def poll(fn, t=60):
    s = time.time()
    while time.time() - s < t:
        try:
            if fn(): return True
        except Exception: pass
        time.sleep(.05)
    return False
try:
    for _ in range(100):
        try: urllib.request.urlopen(BASE + "/api/ping", timeout=1); break
        except Exception: time.sleep(.3)
    with sync_playwright() as p:
        br = p.chromium.launch(); dev = p.devices["Pixel 7"]; ctx = br.new_context(**dev, locale="ar"); pg = ctx.new_page()
        cdp = ctx.new_cdp_session(pg); cdp.send("Network.enable")
        cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": NET[0], "downloadThroughput": NET[1], "uploadThroughput": NET[2]})
        cdp.send("Emulation.setCPUThrottlingRate", {"rate": a.cpu})
        reqs = []; pg.on("response", lambda r: reqs.append((r.url.replace(BASE, ""), r.status)) if True else None)
        pg.add_init_script("performance.setResourceTimingBufferSize(5000)")
        APIJS = "performance.getEntriesByType('resource').filter(e=>e.name.includes('/api/')).map(e=>e.name.replace(location.origin,''))"
        def mark(): return len(pg.evaluate(APIJS))
        def api_since(n): return pg.evaluate(APIJS)[n:]
        def mark0(): return 0
        t0 = time.perf_counter(); pg.goto(BASE + "/", wait_until="commit"); pg.wait_for_selector("input[name=username]", timeout=90000)
        R["cold_open_to_login_ms"] = round((time.perf_counter() - t0) * 1000)
        bytes_cold = pg.evaluate("performance.getEntriesByType('resource').reduce((s,e)=>s+(e.encodedBodySize||0),0)"); R["cold_transfer_kb"] = round(bytes_cold / 1024); R["cold_requests"] = len(reqs)
        R["js_css_kb"] = round(pg.evaluate("performance.getEntriesByType('resource').filter(e=>/\\.(js|css)/.test(e.name)).reduce((s,e)=>s+(e.encodedBodySize||0),0)") / 1024)
        pg.fill("input[name=username]", "abbot"); pg.fill("input[name=password]", "Abbot#Pass1"); n = mark(); t0 = time.perf_counter()
        pg.click("button[type=submit]"); pg.wait_for_selector(".app .stat-grid, .app #view h1", timeout=90000); poll(lambda: pg.locator("#view .loading").count() == 0)
        R["login_to_dashboard_ms"] = round((time.perf_counter() - t0) * 1000); R["login_api_calls"] = len(api_since(n))
        time.sleep(15)    # يترك التحميل المسبق يعمل
        R["first_15s_after_login_api_calls"] = len(api_since(n)); R["first_15s_after_login_kb"] = round(pg.evaluate("performance.getEntriesByType('resource').filter(e=>e.name.includes('/api/')).reduce((s,e)=>s+(e.encodedBodySize||0),0)") / 1024)
        # فتح دافئ (SW + جلسة)
        n = 0; t0 = time.perf_counter(); pg.goto(BASE + "/", wait_until="commit"); pg.wait_for_selector(".app #view h1", timeout=90000); poll(lambda: pg.locator("#view .loading").count() == 0)
        R["warm_open_to_dashboard_ms"] = round((time.perf_counter() - t0) * 1000); R["warm_open_api_calls"] = len(api_since(n))
        time.sleep(10)
        R["warm_open_api_calls_after_10s"] = len(api_since(n))
        pages = [("dashboard", "#/dashboard"), ("members", "#/members"), ("reports", "#/reports"), ("supervisors", "#/supervisors"), ("events", "#/events"), ("org", "#/org"), ("permissions", "#/permissions"), ("whatsapp", "#/whatsapp"), ("audit", "#/audit"), ("settings", "#/settings")]
        R["pages"] = {}
        for name, h in pages:
            n = mark(); t0 = time.perf_counter(); pg.evaluate(f"location.hash='{h}'")
            ok = poll(lambda: pg.locator("#view .loading").count() == 0 and pg.locator("#view h1, #view .empty").count() > 0, 90)
            R["pages"][name] = {"ms": round((time.perf_counter() - t0) * 1000), "api_calls": len(api_since(n)), "ok": ok and "حدث خطأ" not in pg.inner_text("#view")}
            time.sleep(.6)
        # الرجوع إلى الأعضاء (تنقل ثانٍ إلى صفحة زارها المستخدم)
        pg.evaluate("location.hash='#/dashboard'"); time.sleep(1.5); n = mark(); t0 = time.perf_counter(); pg.evaluate("location.hash='#/members'")
        poll(lambda: pg.locator("#view table tbody tr, #view .m-row, #view .member-row").count() > 0 or pg.locator("#view .loading").count() == 0, 90)
        R["members_revisit_ms"] = round((time.perf_counter() - t0) * 1000); R["members_revisit_api_calls"] = len(api_since(n))
        # نموذج الإضافة + الحفظ
        pg.evaluate("location.hash='#/members'"); pg.wait_for_selector("#add", timeout=60000); poll(lambda: pg.locator("#view .loading").count() == 0)
        t0 = time.perf_counter(); pg.click("#add"); pg.wait_for_selector("#mf input[name=full_name]", timeout=30000); R["add_form_open_ms"] = round((time.perf_counter() - t0) * 1000)
        pg.fill("input[name=full_name]", "سمعان بولس إسحق"); pg.fill("input[name=region]", "الوادي") if pg.locator("input[name=region]").count() else None
        pg.fill("input[name=age]", "17"); pg.fill("input[name=phone]", "0779123456")
        if pg.locator("select[name=line_id]").count(): pg.select_option("select[name=line_id]", index=1)
        n = mark(); t0 = time.perf_counter(); pg.click("#save")
        poll(lambda: pg.locator("#mf").count() == 0, 90); R["save_member_ms"] = round((time.perf_counter() - t0) * 1000); R["save_member_api_calls"] = api_since(n)
        R["save_post_request_ms"] = round(pg.evaluate("(()=>{const e=performance.getEntriesByType('resource').filter(x=>x.name.endsWith('/api/members')&&x.initiatorType==='fetch').pop();return e?e.duration:-1})()"))
        # تنقل سريع متتابع (٦ تنقلات)
        t0 = time.perf_counter()
        for h in ("#/reports", "#/members", "#/supervisors", "#/dashboard", "#/members", "#/events"):
            pg.evaluate(f"location.hash='{h}'"); poll(lambda: pg.locator("#view .loading").count() == 0, 60)
        R["six_navigations_ms"] = round((time.perf_counter() - t0) * 1000)
        br.close()
finally:
    srv.terminate()
print(json.dumps(R, ensure_ascii=False, indent=1))
if a.out: json.dump(R, open(a.out, "w"), ensure_ascii=False, indent=1)
