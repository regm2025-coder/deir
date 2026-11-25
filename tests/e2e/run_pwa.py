"""اختبار PWA وزر «تثبيت التطبيق»: صحة manifest والأيقونات، قابلية التثبيت (CDP)، Service Worker، ظهور الزر، نافذة التثبيت الرسمية (prompt)،
تعليمات Android وiPhone/Safari والحاسوب، إخفاء الزر في الوضع المستقل، وعمل التطبيق دون إنترنت بعد التثبيت. التشغيل: python3 tests/e2e/run_pwa.py"""
import os, sys, json, subprocess, tempfile, time, urllib.request, io
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(os.path.dirname(HERE))
OUT = tempfile.mkdtemp(prefix="deir-pwa-out-"); DATA = tempfile.mkdtemp(prefix="deir-pwa-")
from playwright.sync_api import sync_playwright
PORT = os.environ.get("E2E_PORT", "8086")
ENV = {**os.environ, "DEIR_E2E_OUT": OUT, "DEIR_DATA_DIR": DATA, "DEIR_SECRET_KEY": "k", "DEIR_BACKUP_EVERY_HOURS": "0", "DEIR_PORT": PORT, "DEIR_HOST": "127.0.0.1"}
for k in ("DATABASE_URL", "DEIR_PG_SHIM"): ENV.pop(k, None)
subprocess.run([sys.executable, os.path.join(HERE, "seed.py")], env=ENV, check=True, cwd=ROOT, stdout=subprocess.DEVNULL)
srv = subprocess.Popen([sys.executable, "app.py"], env=ENV, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
BASE = f"http://127.0.0.1:{PORT}"; R = []
def check(n, c, x=""):
    R.append(bool(c)); print(("PASS " if c else "FAIL ") + n + (" :: " + str(x)[:300] if (x and not c) else ""))
def poll(fn, t=20):
    s = time.time()
    while time.time() - s < t:
        try:
            if fn(): return True
        except Exception: pass
        time.sleep(.2)
    return False
def login(pg):
    pg.goto(BASE); pg.wait_for_selector("input[name=username]")
    pg.fill("input[name=username]", "abbot"); pg.fill("input[name=password]", "Abbot#Pass1"); pg.click("button[type=submit]"); pg.wait_for_selector(".app")
try:
    for _ in range(60):
        try: urllib.request.urlopen(BASE + "/api/ping", timeout=1); break
        except Exception: time.sleep(.3)
    # ---- manifest والأيقونات
    mf = json.load(urllib.request.urlopen(BASE + "/manifest.webmanifest"))
    check("manifest name = نظام الدير", mf["name"] == "نظام الدير")
    check("display standalone, start_url / and scope /", mf["display"] == "standalone" and mf["start_url"] == "/" and mf["scope"] == "/")
    check("rtl/ar + theme + background", mf["dir"] == "rtl" and mf["lang"] == "ar" and mf["theme_color"] and mf["background_color"])
    from PIL import Image
    sizes_ok = True; purposes = set()
    for ic in mf["icons"]:
        im = Image.open(io.BytesIO(urllib.request.urlopen(BASE + ic["src"]).read())); purposes.add(ic.get("purpose"))
        if f"{im.size[0]}x{im.size[1]}" != ic["sizes"]: sizes_ok = False
    have = {i["sizes"] for i in mf["icons"]}
    check("icons 192 + 512 exist with true sizes", {"192x192", "512x512"} <= have and sizes_ok)
    check("maskable icon provided", "maskable" in purposes)
    with sync_playwright() as p:
        br = p.chromium.launch()
        ctx = br.new_context(viewport={"width": 412, "height": 900}, locale="ar"); pg = ctx.new_page(); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        login(pg)
        check("service worker controls the page", poll(lambda: pg.evaluate("navigator.serviceWorker.controller !== null || false")) or (pg.reload() and poll(lambda: pg.evaluate("!!navigator.serviceWorker.controller"))))
        pg.wait_for_selector(".app")
        # قابلية التثبيت كما يراها Chrome نفسه
        cdp = ctx.new_cdp_session(pg)
        try:
            ie = cdp.send("Page.getInstallabilityErrors").get("installabilityErrors", [])
            check("Chrome reports no installability errors", ie == [], ie)
        except Exception as e: check("installability check available", False, e)
        # الزر ظاهر في القائمة الجانبية ويحمل الاسم والأيقونة
        pg.evaluate("document.querySelector('.app').classList.add('drawer-open')")
        btn = pg.locator(".sidebar .nav-install")
        check("install button visible in sidebar with icon + label", btn.is_visible() and btn.inner_text().strip() == "تثبيت التطبيق" and btn.locator("svg").count() == 1)
        # beforeinstallprompt حقيقي الشكل: نبثّ حدثاً بنفس الواجهة؛ الزر يجب أن يستدعي prompt() فعلاً ولا يعرض دليلاً
        pg.evaluate("""() => { window.__prompted = 0; const e = new Event('beforeinstallprompt', {cancelable: true}); e.prompt = async () => { window.__prompted++; }; e.userChoice = Promise.resolve({outcome: 'accepted'}); window.dispatchEvent(e); window.__bip = e; }""")
        check("beforeinstallprompt captured (default prevented)", pg.evaluate("window.__bip.defaultPrevented") and pg.evaluate("DeirInstall.canPrompt()"))
        btn.click(); poll(lambda: pg.evaluate("window.__prompted") == 1)
        check("click calls the official prompt() once, no fake install dialog", pg.evaluate("window.__prompted") == 1 and pg.locator(".modal").count() == 0)
        check("event is consumed (cannot be re-used)", not pg.evaluate("DeirInstall.canPrompt()"))
        # بعد استهلاك الحدث: تعليمات يدوية
        pg.evaluate("document.querySelector('.app').classList.add('drawer-open')"); pg.locator(".sidebar .nav-install").click()
        check("fallback: manual instructions modal when browser not ready", poll(lambda: pg.locator(".modal .install-steps").count() == 1), pg.inner_text("body")[:200])
        pg.screenshot(path=OUT + "/install_guide_desktop.png"); pg.keyboard.press("Escape")
        # appinstalled يخفي الزر
        pg.evaluate("window.dispatchEvent(new Event('appinstalled'))")
        check("appinstalled hides the button", poll(lambda: pg.locator(".nav-install").is_hidden()))
        check("no JS errors (desktop)", not errs, errs)
        ctx.close()
        # ---- Android Chrome بلا حدث التثبيت: تعليمات Chrome
        dev = p.devices["Pixel 7"]; c2 = br.new_context(**dev, locale="ar"); p2 = c2.new_page(); login(p2)
        p2.evaluate("document.querySelector('.app').classList.add('drawer-open')"); p2.locator(".sidebar .nav-install").click()
        poll(lambda: p2.locator(".modal").count() == 1); t = p2.locator(".modal").inner_text()
        check("Android: instructions mention ⋮ and «تثبيت التطبيق»/«إضافة إلى الشاشة الرئيسية»", "تثبيت التطبيق" in t and "إضافة إلى الشاشة الرئيسية" in t and "⋮" in t, t)
        p2.screenshot(path=OUT + "/install_guide_android.png"); c2.close()
        # ---- iPhone Safari
        dev = p.devices["iPhone 14"]; c3 = br.new_context(**dev, locale="ar"); p3 = c3.new_page(); login(p3)
        p3.evaluate("document.querySelector('.app').classList.add('drawer-open')"); p3.locator(".sidebar .nav-install").click()
        poll(lambda: p3.locator(".modal").count() == 1); t = p3.locator(".modal").inner_text()
        check("iPhone Safari: share → إضافة إلى الشاشة الرئيسية", "مشاركة" in t and "إضافة إلى الشاشة الرئيسية" in t and "Safari" in t, t)
        check("iPhone: button is a plain button, not an app-store redirect", p3.locator(".sidebar .nav-install").evaluate("e => e.tagName") == "BUTTON" and "apps.apple.com" not in p3.content() and "play.google.com" not in p3.content())
        p3.screenshot(path=OUT + "/install_guide_iphone.png"); c3.close()
        # ---- التطبيق المثبَّت (وضع مستقل): الزر مخفي، ويعمل دون إنترنت بعد الفتح
        c4 = br.new_context(viewport={"width": 412, "height": 900}, locale="ar"); p4 = c4.new_page(); 
        # Chromium بلا واجهة لا يدعم محاكاة display-mode، فنحاكي ما يعيده المتصفح المثبَّت: matchMedia(display-mode: standalone) = true
        p4.add_init_script("const _mm = window.matchMedia.bind(window); window.matchMedia = (q) => /display-mode:\\s*standalone/.test(q) ? Object.assign(_mm('all'), {matches: true, media: q}) : _mm(q);")
        login(p4)
        check("standalone (installed) mode: install button hidden", poll(lambda: p4.locator(".nav-install").count() == 1 and p4.locator(".nav-install").is_hidden()))
        poll(lambda: p4.evaluate("!!navigator.serviceWorker.controller") or p4.reload() and False); time.sleep(8)   # يترك التخزين المحلي يكتمل
        c4.set_offline(True); p4.reload(); ok = poll(lambda: p4.locator("input[name=username]").count() == 1 or p4.locator(".app").count() == 1, 20)
        check("installed app opens offline (shell from service worker)", ok, p4.inner_text("body")[:150])
        p4.fill("input[name=username]", "abbot"); p4.fill("input[name=password]", "Abbot#Pass1"); p4.click("button[type=submit]")
        check("offline login still works after install", poll(lambda: p4.locator(".app").count() == 1, 20))
        p4.evaluate("location.hash='#/members'"); check("offline: members page opens", poll(lambda: p4.locator("#view table").count() == 1 or p4.locator("#view .m-row, #view tbody tr").count() > 0, 20), p4.inner_text("#view")[:150])
        c4.close(); br.close()
finally:
    srv.terminate()
print(f"{sum(R)}/{len(R)} passed  out={OUT}"); sys.exit(0 if all(R) else 1)
