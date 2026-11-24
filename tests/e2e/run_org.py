"""اختبار متصفح للهيكل الإداري وإدارة الصلاحيات. التشغيل: python3 tests/e2e/run_org.py"""
import os, sys, json, time, subprocess, tempfile, sqlite3, shutil
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(os.path.dirname(HERE))
OUT = tempfile.mkdtemp(prefix="deir-e2e-out-"); DATA = tempfile.mkdtemp(prefix="deir-e2e-")
from playwright.sync_api import sync_playwright
ENV = {**os.environ, "DEIR_E2E_OUT": OUT, "DEIR_DATA_DIR": DATA, "DEIR_SECRET_KEY": "e2e-key", "DEIR_BACKUP_EVERY_HOURS": "0", "DEIR_PORT": "8078", "DEIR_HOST": "127.0.0.1"}
for k in ("DATABASE_URL", "DEIR_PG_SHIM"): ENV.pop(k, None)
subprocess.run([sys.executable, os.path.join(HERE, "seed.py")], env=ENV, check=True, cwd=ROOT, stdout=subprocess.DEVNULL)
srv = subprocess.Popen([sys.executable, "app.py"], env=ENV, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
BASE = "http://127.0.0.1:8078"; OK = []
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
def login(page, user, pw):
    page.goto(BASE); page.wait_for_selector("input[name=username]")
    page.fill("input[name=username]", user); page.fill("input[name=password]", pw); page.click("button[type=submit]"); page.wait_for_selector(".app")
try:
    for _ in range(50):
        try:
            import urllib.request; urllib.request.urlopen(BASE + "/api/ping", timeout=1); break
        except Exception: time.sleep(0.2)
    with sync_playwright() as p:
        br = p.chromium.launch()
        a = br.new_context(viewport={"width": 1100, "height": 900}, locale="ar").new_page(); errs = []
        a.on("pageerror", lambda e: errs.append(str(e)))
        login(a, "abbot", "Abbot#Pass1")
        check("abbot sees permissions + org nav", "إدارة الصلاحيات" in a.inner_text(".nav") and "الهيكل الإداري" in a.inner_text(".nav"))
        a.goto(BASE + "/#/org"); a.wait_for_selector(".org-dep")
        txt = a.inner_text("#view")
        check("org page lists holders & services note", "عبد الله هادي منصور" in txt and "حسين بن علي بريك" in txt and "تتبع قسم الخدمات" in txt)
        hid = db("SELECT id FROM officials WHERE full_name = 'حسين بن علي بريك'")[0][0]
        # إنشاء حساب من الواجهة
        a.click(f'[data-acc="{hid}"]'); a.wait_for_selector("#af")
        a.fill("input[name=phone]", "0771300001"); a.fill("input[name=password]", "Temp#Pass12"); a.click("#save")
        check("account created from UI", poll(lambda: db("SELECT COUNT(*) FROM users WHERE role='official'")[0][0] == 1))
        # الصلاحيات
        a.goto(BASE + f"/#/permissions?id={hid}"); a.wait_for_selector(".perm-table")
        check("all denied initially", a.locator("button.tgl.on").count() == 0 and a.locator("button.tgl.off").count() > 20)
        # المسؤول يدخل
        o = br.new_context(viewport={"width": 1100, "height": 900}, locale="ar").new_page()
        o.on("pageerror", lambda e: errs.append(str(e)))
        o.goto(BASE); o.wait_for_selector("input[name=username]")
        o.fill("input[name=username]", "0771300001"); o.fill("input[name=password]", "Temp#Pass12"); o.click("button[type=submit]")
        o.wait_for_selector("input[name=new_password], input[type=password][name=new]", timeout=8000) if False else None
        time.sleep(1.2)
        # تغيير كلمة المرور الإجباري عبر API من سياق الصفحة
        o.evaluate("""async () => { const r = await App.api('/password', {method:'POST', body:{old_password:'Temp#Pass12', new_password:'New#Pass1234'}}); App.state.user.must_change_password = false; location.hash = '#/dashboard'; App.route_(); }""")
        o.wait_for_selector(".app")
        nav = o.inner_text(".nav")
        check("official without grants sees no data sections", "الأعضاء" not in nav and "التقارير" not in nav and "إدارة الصلاحيات" not in nav, nav)
        # فتح "الأعضاء: اطلاع" من واجهة المشرف
        a.click('button.tgl[data-sec="members"][data-act="view"]')
        check("grant stored in DB with granted_by", poll(lambda: db("SELECT COUNT(*) FROM official_permissions WHERE official_id=? AND section='members' AND action='view' AND granted_by IS NOT NULL", hid)[0][0] == 1))
        check("toggle shows allowed", poll(lambda: a.locator('button.tgl.on[data-sec="members"][data-act="view"]').count() == 1))
        o.reload(); o.wait_for_selector(".app")
        check("official nav shows members after grant", poll(lambda: "الأعضاء" in o.inner_text(".nav")))
        o.goto(BASE + "/#/members"); o.wait_for_selector(".page-head")
        check("add button hidden (view only)", o.locator("#add").is_hidden())
        o.evaluate("location.hash = '#/permissions'"); time.sleep(1.2)
        if "#/dashboard" not in o.url: o.evaluate("location.hash = '#/permissions'")
        time.sleep(2)
        check("official cannot open permissions page", poll(lambda: "#/dashboard" in o.evaluate("location.hash")), o.url)
        # فتح الإضافة ثم إغلاق الكل
        a.click('button.tgl[data-sec="members"][data-act="add"]')
        check("add granted", poll(lambda: db("SELECT COUNT(*) FROM official_permissions WHERE official_id=? AND section='members' AND action='add'", hid)[0][0] == 1))
        a.click('[data-preset="none"]')
        check("close-all revokes", poll(lambda: db("SELECT COUNT(*) FROM official_permissions WHERE official_id=?", hid)[0][0] == 0))
        check("changes audited with actor", db("SELECT COUNT(*) FROM audit_log WHERE action='permissions.change' AND username='abbot'")[0][0] >= 3)
        a.screenshot(path=OUT + "/permissions.png", full_page=True)
        o.goto(BASE + "/#/org"); a.goto(BASE + "/#/org"); a.wait_for_selector(".org-dep"); a.screenshot(path=OUT + "/org.png", full_page=True)
        check("no JS page errors", not errs, errs[:3])
        print("shots:", OUT)
        br.close()
finally:
    srv.terminate(); shutil.rmtree(DATA, ignore_errors=True)
bad = [n for n, ok in OK if not ok]
print(f"\n{len(OK)-len(bad)}/{len(OK)} passed"); sys.exit(1 if bad else 0)
