// نظام الدير — Service Worker: يخزّن واجهة التطبيق فقط (لا تُخزَّن بيانات الأعضاء ولا طلبات /api)
const CACHE = "deir-shell-v2";
const SHELL = ["/", "/static/css/app.css", "/static/js/core.js", "/static/js/pages.js", "/static/js/members.js", "/static/js/scan.js",
  "/static/js/cards.js", "/static/js/boot.js", "/static/img/emblem.svg", "/static/vendor/qrcode.js", "/static/vendor/jsQR.js",
  "/static/fonts/Tajawal-Regular.ttf", "/static/fonts/Tajawal-Medium.ttf", "/static/fonts/Tajawal-Bold.ttf", "/static/fonts/Tajawal-ExtraBold.ttf", "/manifest.webmanifest"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => Promise.all(SHELL.map((u) => c.add(u).catch(() => {})))).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== location.origin || url.pathname.startsWith("/api/")) return;
  e.respondWith(
    fetch(req).then((res) => {
      if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(req.mode === "navigate" ? "/" : req, copy)); }
      return res;
    }).catch(() => caches.match(req.mode === "navigate" ? "/" : req).then((r) => r || Response.error()))
  );
});
