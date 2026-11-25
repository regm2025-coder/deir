"""اختبار تصميم بطاقة العضوية: العنوان، الشعار، مربع رقم العضوية، حذف الجوال، الطباعة (PDF). التشغيل: python3 tests/e2e/run_card.py"""
import os, sys, json, time, subprocess, tempfile
HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(os.path.dirname(HERE))
OUT = os.environ.get("CARD_OUT") or tempfile.mkdtemp(prefix="deir-card-out-"); os.makedirs(OUT, exist_ok=True)
DATA = tempfile.mkdtemp(prefix="deir-card-")
from playwright.sync_api import sync_playwright
ENV = {**os.environ, "DEIR_E2E_OUT": OUT, "DEIR_DATA_DIR": DATA, "DEIR_SECRET_KEY": "k", "DEIR_BACKUP_EVERY_HOURS": "0", "DEIR_PORT": "8078", "DEIR_HOST": "127.0.0.1"}
for k in ("DATABASE_URL", "DEIR_PG_SHIM"): ENV.pop(k, None)
subprocess.run([sys.executable, os.path.join(HERE, "seed.py")], env=ENV, check=True, cwd=ROOT, stdout=subprocess.DEVNULL)
M = json.load(open(OUT + "/members.json"))
srv = subprocess.Popen([sys.executable, "app.py"], env=ENV, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
BASE = "http://127.0.0.1:8078"; R = []
def check(n, c, x=""):
    R.append(bool(c)); print(("PASS " if c else "FAIL ") + n + (" :: " + str(x) if x and not c else ""))
try:
    for _ in range(50):
        try:
            import urllib.request; urllib.request.urlopen(BASE + "/api/session"); break
        except Exception: time.sleep(.3)
    with sync_playwright() as p:
        b = p.chromium.launch(); ctx = b.new_context(viewport={"width": 1000, "height": 900}, device_scale_factor=3); pg = ctx.new_page()
        errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(BASE + "/"); pg.wait_for_selector("input")
        pg.fill("input[name=phone], input[name=username], #lu", "abbot") if pg.locator("input[name=phone], input[name=username], #lu").count() else None
        pg.locator("input[type=password]").fill("Abbot#Pass1"); pg.locator("button[type=submit]").first.click(); pg.wait_for_selector(".nav", timeout=15000)
        ids = ",".join(str(i) for i in range(1, 4))
        pg.goto(BASE + f"/#/cards?ids={ids}"); pg.wait_for_selector(".idcard", timeout=15000); time.sleep(1)
        pg.select_option("#lay", "single"); time.sleep(.8)
        c = pg.locator(".idcard").first
        t = c.inner_text()
        check("title exact", c.locator(".hd b").inner_text().strip() == "لجنة الدير بدار المصطفى بتريم", t)
        check("no phone on card", "الجوال" not in t and "07" not in t and "9677" not in c.inner_html())
        check("member number in box", c.locator(".nobox b").inner_text().strip().isdigit() and "رقم العضوية" in c.locator(".nobox").inner_text())
        check("motto under box", c.locator(".motto").inner_text().strip() == "من خدم قدم" and c.locator(".nobox").evaluate("e=>e.nextElementSibling.className") == "motto")
        check("QR and photo present", c.locator(".qr svg").count() == 1 and c.locator("img.ph, div.ph").count() == 1)
        check("RTL", pg.evaluate("getComputedStyle(document.querySelector('.idcard')).direction") == "rtl")
        ov = pg.evaluate("""()=>[...document.querySelectorAll('.idcard')].map(c=>{const r=c.getBoundingClientRect();return [...c.querySelectorAll('.hd b,.nobox,.motto,.nm,.kv')].filter(e=>{const x=e.getBoundingClientRect();return x.right>r.right+1||x.left<r.left-1||x.bottom>r.bottom+1||e.scrollWidth>e.clientWidth+1||e.scrollHeight>e.clientHeight+1}).length})""")
        check("no overflow", sum(ov) == 0, ov)
        pg.locator(".sheet").first.screenshot(path=OUT + "/card_single.png")
        pg.select_option("#lay", "sheet"); time.sleep(.8)
        pg.locator(".sheet").first.screenshot(path=OUT + "/card_sheet.png")
        pg.emulate_media(media="print"); pdf = pg.pdf(prefer_css_page_size=True, print_background=True); open(OUT + "/cards_print.pdf", "wb").write(pdf)
        check("print PDF A4 generated", pdf[:4] == b"%PDF" and len(pdf) > 5000)
        pg.emulate_media(media="screen")
        check("no JS errors", not errs, errs)
        # الهاتف: معاينة وطباعة على Pixel 7 + اسم طويل
        ph = b.new_context(**p.devices["Pixel 7"]); pp = ph.new_page()
        pp.goto(BASE + "/"); pp.wait_for_selector("input"); pp.locator("input[type=password]").fill("Abbot#Pass1")
        pp.locator("input:not([type=password])").first.fill("abbot"); pp.locator("button[type=submit]").first.click(); pp.wait_for_selector(".nav,#menu,.topbar", timeout=15000)
        pp.goto(BASE + f"/#/cards?ids={ids}"); pp.wait_for_selector(".idcard", timeout=15000); time.sleep(1); pp.select_option("#lay", "single"); time.sleep(.8)
        pp.screenshot(path=OUT + "/card_phone.png")
        pp.evaluate("()=>{const c=document.querySelector('.idcard');c.querySelector('.nm').classList.add('lg');c.querySelector('.kv.ln').classList.add('lg');c.querySelector('.nm').textContent='عبد الرحمن بن محمد الحداد الشيباني';c.querySelector('.kv.ln b').textContent='خط الإمام الحداد الشرقي الكبير'}")
        check("phone: long name+line fit", pp.evaluate("()=>{const c=document.querySelector('.idcard'),r=c.getBoundingClientRect();return [...c.querySelectorAll('.info *')].every(e=>{const x=e.getBoundingClientRect();return x.bottom<=c.querySelector('.ft').getBoundingClientRect().top+3&&x.right<=r.right+1})}"))
        pp.locator(".sheet").first.screenshot(path=OUT + "/card_phone_long.png")
        pp.emulate_media(media="print"); pdf2 = pp.pdf(prefer_css_page_size=True, print_background=True); check("phone print PDF", pdf2[:4] == b"%PDF")
        b.close()
finally:
    srv.terminate()
print(f"{sum(R)}/{len(R)} passed  out={OUT}"); sys.exit(0 if all(R) else 1)
