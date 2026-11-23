/* نظام الدير — الإقلاع */
(async () => {
  "use strict";
  if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "localhost" || location.hostname === "127.0.0.1")) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  try {
    await App.off.initDone;
    await App.refreshSession();
    App.off.setNet(true);
  } catch (e) {
    // لا اتصال: إن وُجد حساب مشرف محفوظ على هذا الجهاز نعرض تسجيل الدخول دون إنترنت بدل شاشة الخطأ
    if (e.network) {
      App.off.setNet(false);
      if (await App.off.hasProfiles()) {
        App.state.user = null; App.state.setup = { needed: false }; App.state.offlineLogin = true;
        App.setTitle(""); App.route_(); return;
      }
    }
    document.getElementById("app").innerHTML = `<div class="auth"><div class="auth-card"><h1>تعذّر الاتصال</h1><p class="sub">${App.esc(e.message)}</p>
      <p class="sub small">لاستخدام التطبيق دون إنترنت يجب تسجيل الدخول مرة واحدة عبر الإنترنت على هذا الجهاز.</p>
      <button class="btn lg block" id="retry">إعادة المحاولة</button></div></div>`;
    document.getElementById("retry").onclick = () => location.reload();
    return;
  }
  App.setTitle("");
  App.route_();
  if (App.state.user) App.flushScanQueue && App.flushScanQueue();
})();
