// نظام الدير — Service Worker: يخزّن واجهة التطبيق (HTML/CSS/JS/خطوط/أيقونات/مكتبة QR) ليعمل دون إنترنت.
// لا تُخزَّن بيانات الأعضاء ولا أي طلب /api (باستثناء شعار الدير غير الحساس). عمليات الحضور تُحفظ في IndexedDB لا هنا.
const CACHE = "deir-shell-v19";
const SHELL = ["/", "/static/css/app.css", "/static/js/install.js", "/static/js/core.js", "/static/js/offdata.js", "/static/js/offline.js", "/static/js/pages.js", "/static/js/members.js", "/static/js/org.js", "/static/js/whatsapp.js", "/static/js/sms.js",
  "/static/js/scan.js", "/static/js/cards.js", "/static/js/boot.js", "/static/img/emblem.svg", "/static/img/icon-192.png", "/static/img/icon-512.png",
  "/static/vendor/qrcode.js", "/static/vendor/jsQR.js", "/static/fonts/Tajawal-Regular.ttf", "/static/fonts/Tajawal-Medium.ttf",
  "/static/fonts/Tajawal-Bold.ttf", "/static/fonts/Tajawal-ExtraBold.ttf", "/manifest.webmanifest"];

self.addEventListener("install", (e) => {
  // cache:"reload" يتجاوز ذاكرة HTTP لضمان نسخة طازجة من كل ملف
  e.waitUntil(caches.open(CACHE).then((c) => Promise.all(SHELL.map((u) => fetch(new Request(u, { cache: "reload" })).then((r) => (r.ok ? c.put(u, r) : 0)).catch(() => {})))).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE && !k.startsWith("deir-photos")).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
// الواجهة «من الذاكرة أولاً» ثم تحديث في الخلفية: تفتح فوراً حتى لو كانت الشبكة معلّقة (Wi‑Fi/VPN بلا إنترنت) ودون إنترنت تماماً
const swr = (e, cacheName, key, req, opts) => {
  const net = fetch(req).then((res) => { if (res.ok) { const copy = res.clone(); caches.open(cacheName).then((c) => c.put(key, copy)); } return res; });
  e.respondWith(caches.open(cacheName).then((c) => c.match(key, opts)).then((hit) => {
    if (hit) { e.waitUntil(net.catch(() => {})); return hit; }
    return net;
  }));
};
self.addEventListener("fetch", (e) => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== location.origin) return;
  if (/^\/api\/(members|users)\/\d+\/photo$/.test(url.pathname)) {
    // عنوان الصورة يحمل رقم نسختها (v=…) فإن وُجدت في الذاكرة فهي نهائية: نعيدها فوراً دون طلب تحقق من الخادم (كان طلباً لكل صورة في كل عرض)
    if (url.searchParams.get("v")) return e.respondWith(caches.open("deir-photos-v1").then((c) => c.match(req).then((hit) => hit || fetch(req).then((res) => { if (res.ok) c.put(req, res.clone()); return res; }))));
    return swr(e, "deir-photos-v1", req, req, { ignoreSearch: false });
  }
  const isLogo = url.pathname === "/api/logo";
  if (url.pathname.startsWith("/api/") && !isLogo) return;
  const key = req.mode === "navigate" ? "/" : isLogo ? "/api/logo" : req;
  swr(e, CACHE, key, req, { ignoreSearch: true });
});
