// نظام الدير — زر «تثبيت التطبيق» (PWA). يُحمَّل أولاً ليلتقط beforeinstallprompt قبل تسجيل الدخول.
// لا تثبيت وهمياً: على Chrome/Android نعرض نافذة التثبيت الرسمية عبر prompt()، وإلا نشرح الخطوات اليدوية حسب المتصفح.
(() => {
  let deferred = null, installedNow = false;
  const standalone = () => installedNow || ["standalone", "fullscreen", "minimal-ui"].some((m) => matchMedia(`(display-mode: ${m})`).matches) || navigator.standalone === true;
  const ua = navigator.userAgent || "";
  const isIOS = /iphone|ipad|ipod/i.test(ua) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const isIOSSafari = isIOS && !/crios|fxios|edgios|opios|gsa\//i.test(ua);
  const isAndroid = /android/i.test(ua);
  const isSamsung = /samsungbrowser/i.test(ua);
  const isFirefox = /firefox|fxios/i.test(ua);

  function refresh() {
    document.querySelectorAll("[data-install]").forEach((b) => { b.hidden = standalone(); });   // مثبَّت ويعمل مستقلاً: لا حاجة للزر
  }
  const App_ = () => window.App;

  window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); deferred = e; refresh(); });
  window.addEventListener("appinstalled", () => {
    deferred = null; installedNow = true; refresh();
    App_() && App_().toast("تم تثبيت التطبيق على جهازك", "ok");
  });
  matchMedia("(display-mode: standalone)").addEventListener && matchMedia("(display-mode: standalone)").addEventListener("change", refresh);

  const step = (n, t) => `<li><b class="num">${n}</b><span>${t}</span></li>`;
  function guide() {
    let title = "تثبيت التطبيق", lead, steps;
    if (!window.isSecureContext) {
      lead = "التثبيت يتطلب اتصالاً آمناً (https). افتح التطبيق من رابطه الرسمي ثم أعد المحاولة."; steps = [];
    } else if (isIOS && !isIOSSafari) {
      lead = "على iPhone يتم التثبيت من متصفح Safari فقط.";
      steps = [step(1, "افتح رابط نظام الدير في <b>Safari</b>."), step(2, "اتّبع الخطوات التالية: اضغط <b>مشاركة</b> ثم <b>إضافة إلى الشاشة الرئيسية</b>.")];
    } else if (isIOS) {
      lead = "على iPhone يُضاف التطبيق إلى الشاشة الرئيسية من Safari:";
      steps = [step(1, "اضغط زر <b>مشاركة</b> <span aria-hidden=\"true\">⬆︎</span> في أسفل الشاشة (أو أعلاها على iPad)."),
        step(2, "مرّر القائمة واختر <b>إضافة إلى الشاشة الرئيسية</b>."), step(3, "اضغط <b>إضافة</b> في أعلى الشاشة، ثم افتح «الدير» من الشاشة الرئيسية.")];
    } else if (isFirefox) {
      lead = isAndroid ? "في Firefox على Android:" : "متصفح Firefox على الحاسوب لا يدعم تثبيت التطبيقات. استعمل Chrome أو Edge.";
      steps = isAndroid ? [step(1, "اضغط قائمة المتصفح <b>⋮</b>."), step(2, "اختر <b>تثبيت</b> أو <b>إضافة إلى الشاشة الرئيسية</b>.")] : [];
    } else if (isSamsung) {
      lead = "في متصفح Samsung Internet:";
      steps = [step(1, "اضغط قائمة المتصفح <b>☰</b>."), step(2, "اختر <b>إضافة الصفحة إلى</b> ثم <b>الشاشة الرئيسية</b>."), step(3, "اضغط <b>إضافة</b>.")];
    } else if (isAndroid) {
      lead = "المتصفح لم يعرض نافذة التثبيت تلقائياً. ثبّت التطبيق يدوياً من Chrome:";
      steps = [step(1, "اضغط قائمة المتصفح <b>⋮</b> أعلى الشاشة."), step(2, "اختر <b>تثبيت التطبيق</b> (أو <b>إضافة إلى الشاشة الرئيسية</b>)."),
        step(3, "أكّد بالضغط على <b>تثبيت</b>. إن لم يظهر الخياران فاترك الصفحة مفتوحة قليلاً ثم أعد المحاولة، أو تأكد من أنك لا تتصفح في وضع التخفّي.")];
    } else {
      lead = "من Chrome أو Edge على الحاسوب:";
      steps = [step(1, "ابحث عن أيقونة <b>التثبيت</b> في طرف شريط العنوان، أو افتح القائمة <b>⋮</b>."), step(2, "اختر <b>تثبيت نظام الدير</b> ثم <b>تثبيت</b>.")];
    }
    return { title, body: `<p>${lead}</p>${steps.length ? `<ol class="install-steps">${steps.join("")}</ol>` : ""}
      <p class="small muted">بعد التثبيت يفتح التطبيق بشاشة كاملة من أيقونة «الدير» ويعمل دون إنترنت كما هو في المتصفح.</p>` };
  }

  async function install() {
    const A = App_();
    if (standalone()) { A.toast("التطبيق مثبت بالفعل", "ok"); return; }
    if (deferred) {
      const ev = deferred; deferred = null;   // الحدث يُستعمل مرة واحدة
      try {
        await ev.prompt();
        const { outcome } = await ev.userChoice;
        if (outcome === "accepted") A.toast("جارٍ تثبيت التطبيق…", "ok");
        else A.toast("أُلغي التثبيت. يمكنك المحاولة لاحقاً من نفس الزر.", "warn");
      } catch { /* يُعرض الدليل اليدوي */ { const g = guide(); A.modal({ title: g.title, body: A.raw(g.body) }); } }
      return;
    }
    const g = guide();
    A.modal({ title: g.title, body: A.raw(g.body) });
  }

  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-install]"); if (!b) return;
    e.preventDefault(); const app = document.querySelector(".app"); app && app.classList.remove("drawer-open");
    install();
  });
  window.DeirInstall = { refresh, install, canPrompt: () => !!deferred, isStandalone: standalone };
  document.addEventListener("DOMContentLoaded", refresh);
})();
