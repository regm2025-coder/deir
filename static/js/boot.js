/* نظام الدير — الإقلاع */
(async () => {
  "use strict";
  if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "localhost" || location.hostname === "127.0.0.1")) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  try {
    await App.refreshSession();
  } catch (e) {
    document.getElementById("app").innerHTML = `<div class="auth"><div class="auth-card"><h1>تعذّر الاتصال</h1><p class="sub">${App.esc(e.message)}</p>
      <button class="btn lg block" onclick="location.reload()">إعادة المحاولة</button></div></div>`;
    return;
  }
  App.setTitle("");
  App.route_();
  if (App.state.user) App.flushScanQueue && App.flushScanQueue();
})();
