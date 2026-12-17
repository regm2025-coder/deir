/* نظام الدير — النواة: أدوات، واجهة برمجية، موجّه، إطار التطبيق */
(() => {
  "use strict";
  const App = (window.App = { state: { user: null, csrf: "", name: "الدير", logoV: "", events: [] }, pages: {}, online: navigator.onLine });

  // ---------- قوالب آمنة (تهريب تلقائي)
  const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ESC[c]);
  class Raw { constructor(s) { this.s = s; } toString() { return this.s; } }
  const raw = (s) => new Raw(s);
  const val = (v) => (v instanceof Raw ? v.s : Array.isArray(v) ? v.map(val).join("") : v == null || v === false ? "" : esc(v));
  const html = (strs, ...vals) => new Raw(strs.reduce((o, s, i) => o + s + (i < vals.length ? val(vals[i]) : ""), ""));
  Object.assign(App, { esc, raw, html, Raw });
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  Object.assign(App, { $, $$ });

  // ---------- أيقونات
  const IC = {
    home: '<path d="M3 11l9-8 9 8"/><path d="M5 10v10h14V10"/>',
    users: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c.5-4 3-6 6.5-6s6 2 6.5 6"/><circle cx="17.5" cy="9" r="2.5"/><path d="M17 14c2.5.2 4 1.8 4.5 5"/>',
    scan: '<path d="M4 8V5a1 1 0 011-1h3M16 4h3a1 1 0 011 1v3M20 16v3a1 1 0 01-1 1h-3M8 20H5a1 1 0 01-1-1v-3"/><path d="M4 12h16"/>',
    calendar: '<rect x="3.5" y="5" width="17" height="15" rx="2"/><path d="M8 3v4M16 3v4M3.5 10h17"/>',
    chart: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    chat: '<path d="M4 5h16v11H9l-5 4z"/><path d="M8 9h8M8 12h5"/>',
    org: '<circle cx="12" cy="5" r="2.5"/><circle cx="5" cy="19" r="2.5"/><circle cx="19" cy="19" r="2.5"/><path d="M12 7.5V13M12 13H5v3.5M12 13h7v3.5"/>',
    key: '<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M16 7l3 3M14 9l2 2"/>',
    shield: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
    user: '<circle cx="12" cy="8" r="4"/><path d="M4 21c.5-4.5 4-7 8-7s7.5 2.5 8 7"/>',
    log: '<path d="M6 3h9l4 4v14H6z"/><path d="M14 3v5h5M9 13h7M9 17h7"/>',
    settings: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2"/>',
    print: '<path d="M7 9V3h10v6M7 17H4v-7h16v7h-3"/><rect x="7" y="14" width="10" height="7"/>',
    search: '<circle cx="11" cy="11" r="6.5"/><path d="M16 16l5 5"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/>',
    check: '<path d="M5 12.5l4.5 4.5L19 7"/>',
    x: '<path d="M6 6l12 12M18 6L6 18"/>',
    download: '<path d="M12 4v11M7 11l5 5 5-5M5 20h14"/>',
    camera: '<path d="M4 8h3l1.5-2.5h7L17 8h3v11H4z"/><circle cx="12" cy="13" r="3.5"/>',
    menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
    more: '<circle cx="5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="19" cy="12" r="1.2"/>',
    logout: '<path d="M10 4H5v16h5M15 8l4 4-4 4M19 12H9"/>',
    install: '<rect x="7" y="3" width="10" height="18" rx="2"/><path d="M12 8v6M9.5 11.5L12 14l2.5-2.5"/>',
    lock: '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 018 0v3"/>',
    id: '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="9" cy="11" r="2"/><path d="M6.5 16c.5-1.5 1.5-2 2.5-2s2 .5 2.5 2M14 10h4M14 13h4"/>',
    alert: '<path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17v.5"/>',
    refresh: '<path d="M20 11a8 8 0 10-2.3 5.7M20 5v6h-6"/>',
    eye: '<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    key: '<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M16 7l3 3"/>',
    line: '<path d="M4 6h16M4 12h10M4 18h16"/>',
  };
  App.icon = (name, cls = "") => raw(`<svg class="ic ${cls}" viewBox="0 0 24 24" aria-hidden="true">${IC[name] || ""}</svg>`);

  // ---------- تنسيقات
  const dtf = new Intl.DateTimeFormat("ar-u-nu-latn", { dateStyle: "medium", timeStyle: "short" });
  const df = new Intl.DateTimeFormat("ar-u-nu-latn", { dateStyle: "medium" });
  App.fmtPhone = (p) => (p ? "+" + p : "—");
  App.fmtPhoneLocal = (p) => (p ? (String(p).startsWith("967") ? "0" + String(p).slice(3) : "+" + p) : "—");
  App.fmtTime = (iso) => { if (!iso) return "—"; const d = new Date(iso); return isNaN(d) ? iso : dtf.format(d); };
  App.fmtDate = (iso) => { if (!iso) return "—"; const d = new Date(iso.length === 10 ? iso + "T00:00:00" : iso); return isNaN(d) ? iso : df.format(d); };
  App.debounce = (fn, ms = 300) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
  App.initials = (n) => (String(n || "?").trim().split(/\s+/).slice(0, 2).map((w) => w[0]).join("") || "?");
  App.avatar = (url, name, cls = "") => url
    ? html`<img class="avatar ${cls}" src="${url}" alt="" loading="lazy" data-fallback="${App.initials(name)}">`
    : html`<span class="avatar ${cls}" aria-hidden="true">${App.initials(name)}</span>`;
  document.addEventListener("error", (e) => {
    const t = e.target;
    if (t.tagName === "IMG" && t.dataset.fallback !== undefined) {
      const s = document.createElement("span"); s.className = t.className; s.textContent = t.dataset.fallback; t.replaceWith(s);
    }
  }, true);
  App.memberPhoto = (m) => (m.has_photo ? `/api/members/${m.id}/photo?v=${encodeURIComponent(m.photo_v || "")}` : null);

  // ---------- رسائل
  App.toast = (msg, type = "ok", ms = 3800) => {
    const el = document.createElement("div");
    el.className = "toast " + (type === "ok" ? "" : type);
    el.setAttribute("role", type === "err" ? "alert" : "status");
    el.textContent = msg;
    $("#toasts").appendChild(el);
    setTimeout(() => el.remove(), ms);
  };

  // ---------- واجهة الخادم
  class ApiError extends Error {
    constructor(message, status, data) { super(message); this.status = status; this.data = data || {}; this.network = status === 0; }
  }
  App.ApiError = ApiError;
  App.api = async (path, { method = "GET", body, form, headers, timeout = 25000 } = {}) => {
    const opts = { method, credentials: "same-origin", headers: { "X-CSRF-Token": App.state.csrf, ...(headers || {}) } };
    if (form) opts.body = form;
    else if (body !== undefined) { opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(body); }
    let r;
    // مهلة للطلب: الشبكة «المتصلة بلا إنترنت» (Wi‑Fi أو VPN ميّت) تعلّق الطلب ولا تفشله، فنقطعه ليعمل الرجوع للنسخة المحلية
    const ac = typeof AbortController === "function" ? new AbortController() : null, tm = ac ? setTimeout(() => ac.abort(), timeout) : 0;
    if (ac) opts.signal = ac.signal;
    try { r = await fetch("/api" + path, opts); }
    catch (fe) {
      const timedOut = !!(ac && ac.signal.aborted);
      clearTimeout(tm); console.error("[api] فشل الطلب", method, path, timedOut ? "(انتهت المهلة " + timeout + "ms)" : "", fe);
      const ne = new ApiError(timedOut && navigator.onLine !== false ? "انتهت مهلة الاتصال بالخادم. الخادم بطيء أو الشبكة ضعيفة؛ حاول مرة أخرى." : (navigator.onLine === false ? "لا يوجد اتصال بالإنترنت. دخول مشرف الدير والمسؤولين يتطلب الإنترنت؛ مشرف الخط يستطيع الدخول دون اتصال بعد دخوله مرة واحدة." : "تعذّر الاتصال بالخادم. تحقق من الإنترنت وحاول مرة أخرى."), 0); ne.timeout = timedOut; throw ne; }
    let data = {};
    try { data = await r.json(); } catch { /* غير JSON */ }
    clearTimeout(tm);
    if (!r.ok) {
      if (r.status === 401 && App.state.user) { App.state.user = null; App.toast("انتهت الجلسة، سجّل الدخول من جديد", "warn"); route(); }
      if (r.status === 403 && data.must_change_password && App.state.user) { App.state.user.must_change_password = true; route(); }
      throw new ApiError(data.error || "حدث خطأ غير متوقع", r.status, data);
    }
    return data;
  };
  // يشغّل دالة غير متزامنة على زر مع تعطيله وإظهار الأخطاء
  App.busy = async (btn, fn) => {
    const old = btn ? btn.innerHTML : "";
    if (btn && btn.disabled) return undefined;   // ضغطة مكررة أثناء تنفيذ سابق: تُتجاهل فلا يتكرر طلب الحفظ
    if (btn) { btn.disabled = true; btn.innerHTML = '<span class="spinner" style="width:18px;height:18px;border-width:2px"></span>' + (btn.dataset.busy ? " " + btn.dataset.busy : ""); }
    try { return await fn(); }
    catch (e) { if (!(e instanceof ApiError) || e.status !== 401) App.toast(e.message || "حدث خطأ", "err", 5000); return undefined; }
    finally { if (btn) { btn.disabled = false; btn.innerHTML = old; } }
  };

  App.loadScript = (() => {
    const done = {};
    return (src) => done[src] || (done[src] = new Promise((res, rej) => {
      const s = document.createElement("script"); s.src = src; s.onload = res; s.onerror = () => { delete done[src]; rej(new Error("تعذّر تحميل مكتبة")); };
      document.head.appendChild(s);
    }));
  })();

  // ---------- النوافذ
  App.modal = ({ title, body, foot, wide = false, onMount, onClose }) => {
    const root = $("#modal-root");
    const ov = document.createElement("div");
    ov.className = "overlay";
    ov.innerHTML = `<div class="modal ${wide ? "wide" : ""}" role="dialog" aria-modal="true" aria-label="${esc(title)}">
      <div class="modal-head"><h2>${esc(title)}</h2><button type="button" class="icon-btn" data-close aria-label="إغلاق">${App.icon("x")}</button></div>
      <div class="modal-body">${val(body)}</div>${foot ? `<div class="modal-foot">${val(foot)}</div>` : ""}</div>`;
    const prevFocus = document.activeElement;
    const ctl = {
      el: ov,
      close: (v) => { ov.remove(); document.removeEventListener("keydown", onKey); prevFocus && prevFocus.focus && prevFocus.focus(); onClose && onClose(v); },
    };
    const onKey = (e) => { if (e.key === "Escape") ctl.close(); };
    document.addEventListener("keydown", onKey);
    ov.addEventListener("mousedown", (e) => { if (e.target === ov) ctl.close(); });
    ov.addEventListener("click", (e) => { if (e.target.closest("[data-close]")) ctl.close(); });
    root.appendChild(ov);
    const first = ov.querySelector("input:not([type=hidden]),select,textarea") || ov.querySelector(".modal-foot .btn");
    first && first.focus();
    onMount && onMount(ov, ctl);
    return ctl;
  };
  App.confirm = (message, { okText = "تأكيد", danger = false, title = "تأكيد العملية" } = {}) =>
    new Promise((resolve) => {
      let answered = false;
      const m = App.modal({
        title, body: html`<p>${message}</p>`,
        foot: html`<button class="btn ${danger ? "danger" : ""}" data-ok>${okText}</button><button class="btn ghost" data-close>إلغاء</button>`,
        onClose: () => { if (!answered) resolve(false); },
      });
      m.el.querySelector("[data-ok]").onclick = () => { answered = true; m.close(); resolve(true); };
    });

  // ---------- الصور
  App.prepImage = async (file, max = 900) => {
    try {
      const bmp = await createImageBitmap(file, { imageOrientation: "from-image" });
      const s = Math.min(1, max / Math.max(bmp.width, bmp.height));
      const c = document.createElement("canvas");
      c.width = Math.round(bmp.width * s); c.height = Math.round(bmp.height * s);
      const ctx = c.getContext("2d"); ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, c.width, c.height); ctx.drawImage(bmp, 0, 0, c.width, c.height);
      const blob = await new Promise((r) => c.toBlob(r, "image/jpeg", 0.86));
      return blob || file;
    } catch { return file; }
  };
  // مكوّن اختيار صورة: يعيد دالة تُرجع الملف المختار (أو null)
  App.photoPicker = (root, { currentUrl, name }) => {
    const prev = root.querySelector("[data-prev]"), input = root.querySelector("input[type=file]");
    let blob = null;
    if (currentUrl) prev.innerHTML = `<img class="avatar" src="${esc(currentUrl)}" alt="">`;
    input.addEventListener("change", async () => {
      const f = input.files[0]; if (!f) return;
      if (!/^image\//.test(f.type)) { App.toast("اختر ملف صورة", "err"); input.value = ""; return; }
      blob = await App.prepImage(f);
      prev.innerHTML = `<img class="avatar" alt="">`;
      prev.firstChild.src = URL.createObjectURL(blob);
    });
    return () => blob;
  };
  App.photoPickerHtml = (label = "الصورة الشخصية") => html`<div class="field"><label>${label}</label>
    <div class="photo-pick"><span data-prev><span class="avatar" aria-hidden="true">${App.icon("camera")}</span></span>
    <div><input type="file" accept="image/*" class="input" aria-label="${label}"><div class="hint">JPEG أو PNG — تُصغَّر تلقائياً قبل الرفع</div></div></div></div>`;

  // ---------- الموجّه
  const routes = {};
  App.route = (path, fn, opts = {}) => { routes[path] = { fn, ...opts }; };
  let cleanup = null, routeToken = 0;
  App.parseHash = () => {
    const h = location.hash.slice(1) || "/dashboard";
    const [path, qs] = h.split("?");
    return { path, q: Object.fromEntries(new URLSearchParams(qs || "")) };
  };
  App.go = (h) => { if (location.hash === h) route(); else location.hash = h; };

  // الصلاحيات: مشرف الدير كل شيء؛ المسؤول بحسب ما مُنح؛ مشرف الخط بنطاق خطه (الخادم هو المرجع، هذا للعرض فقط)
  App.can = (sec, act = "view") => {
    const u = App.state.user; if (!u) return false;
    if (u.role === "abbot") return true;
    if (u.role !== "official") return false;
    const p = (u.perms || {})[sec] || [];
    return p.includes(act);
  };
  const allowed = (n, u) => {
    if (n.roles && !n.roles.includes(u.role)) return false;
    if (u.role === "official" && n.perm && !n.perm.some(([s, a]) => App.can(s, a))) return false;
    return true;
  };
  const NAV = [
    { path: "/dashboard", label: "لوحة التحكم", icon: "home" },
    { path: "/members", label: "الأعضاء", icon: "users", perm: [["members", "view"]] },
    { path: "/sync", label: "حالة المزامنة", icon: "refresh" },
    { path: "/scan", label: "مسح الحضور", icon: "scan", perm: [["attendance", "add"]] },
    { path: "/reports", label: "التقارير", icon: "chart", perm: [["reports", "view"]] },
    { path: "/supervisors", label: "المشرفون والخطوط", icon: "shield", roles: ["abbot", "official"], perm: [["supervisors", "view"]] },
    { path: "/events", label: "المناسبات", icon: "calendar", roles: ["abbot", "official"], perm: [["events", "view"]] },
    { path: "/whatsapp", label: "تنبيهات واتساب", icon: "chat", perm: [["whatsapp", "view"]] },
    { path: "/sms", label: "رسائل SMS", icon: "chat", roles: ["abbot"] },
    { path: "/org", label: "الهيكل الإداري", icon: "org", roles: ["abbot", "official"], perm: [["org", "view"]] },
    { path: "/permissions", label: "إدارة الصلاحيات", icon: "key", roles: ["abbot"] },
    { path: "/audit", label: "سجل العمليات", icon: "log", roles: ["abbot"] },
    { path: "/settings", label: "إعدادات الدير", icon: "settings", roles: ["abbot"] },
    { path: "/profile", label: "ملفي الشخصي", icon: "user" },
  ];
  const logoUrl = () => `/api/logo?v=${encodeURIComponent(App.state.logoV || "")}`;
  App.logoUrl = logoUrl;

  function mountShell() {
    const u = App.state.user;
    if (document.querySelector(".app") && document.querySelector(".app").dataset.uid === String(u.id)) {
      const b = $(".brand b"); if (b) b.textContent = App.state.name;
      return;
    }
    const nav = NAV.filter((n) => allowed(n, u));
    const roleLabel = u.role === "abbot" ? "مشرف الدير" : u.role === "official" ? ((u.official && u.official.positions.join(" • ")) || "مسؤول") : `مشرف خط${u.line ? " — " + u.line.name : ""}`;
    $("#app").innerHTML = html`<div class="app" data-uid="${u.id}">
      <div class="scrim" data-act="drawer"></div>
      <aside class="sidebar no-print" aria-label="القائمة الرئيسية">
        <div class="brand"><img src="${logoUrl()}" alt=""><div><b>${App.state.name}</b><span>نظام الدير</span></div></div>
        <nav class="nav">${nav.map((n) => html`<a href="#${n.path}" data-nav="${n.path}">${App.icon(n.icon)}<span>${n.label}</span></a>`)}</nav>
        <button type="button" class="nav-install" data-install hidden>${App.icon("install")}<span>تثبيت التطبيق</span></button>
        <div class="userbox">${App.avatar(u.has_photo ? `/api/users/${u.id}/photo` : null, u.full_name, "sm")}
          <div class="who grow"><b>${u.full_name}</b><span>${roleLabel}</span></div>
          <button class="icon-btn" data-act="logout" title="تسجيل الخروج" aria-label="تسجيل الخروج">${App.icon("logout")}</button></div>
      </aside>
      <div class="main">
        <header class="topbar no-print"><button class="icon-btn" data-act="drawer" aria-label="القائمة">${App.icon("menu")}</button>
          <img src="${logoUrl()}" alt=""><b>${App.state.name}</b></header>
        <main class="content" id="view" tabindex="-1"></main>
      </div>
      <nav class="bottom-nav no-print" aria-label="تنقل سريع">
        <a href="#/dashboard" data-nav="/dashboard">${App.icon("home")}<span>الرئيسية</span></a>
        <a href="#/members" data-nav="/members">${App.icon("users")}<span>الأعضاء</span></a>
        <a href="#/scan" data-nav="/scan" class="fab"><span class="disc">${App.icon("scan")}</span><span>مسح</span></a>
        <a href="#/reports" data-nav="/reports">${App.icon("chart")}<span>التقارير</span></a>
        <button data-act="drawer">${App.icon("more")}<span>المزيد</span></button>
      </nav></div>`.s;
    window.DeirInstall && window.DeirInstall.refresh();
    const app = $(".app");
    app.addEventListener("click", (e) => {
      const a = e.target.closest("[data-act]");
      if (a) {
        if (a.dataset.act === "drawer") app.classList.toggle("drawer-open");
        if (a.dataset.act === "logout") App.logout();
      } else if (e.target.closest("[data-nav]")) app.classList.remove("drawer-open");
    });
  }

  App.logout = async () => {
    try { const r = await App.api("/logout", { method: "POST" }); App.state.csrf = r.csrf; } catch { /* تجاهل */ }
    App.state.user = null; App.off && App.off.afterLogout(); $("#app").innerHTML = ""; location.hash = ""; route();
  };

  async function route() {
    const my = ++routeToken;
    if (cleanup) { try { cleanup(); } catch { /* */ } cleanup = null; }
    if (!App.state.user) return App.pages.auth();
    if (App.state.user.must_change_password) return App.pages.forcePassword();
    mountShell();
    const { path, q } = App.parseHash();
    $(".app").classList.toggle("offline-mode", !!App.state.offline);
        const r = routes[path];
    if (!r || !allowed(r, App.state.user)) { location.hash = "#/dashboard"; return; }
    $$("[data-nav]").forEach((a) => a.classList.toggle("active", a.dataset.nav === path));
    const view = $("#view");
    view.innerHTML = '<div class="loading"><span class="spinner"></span></div>';
    window.scrollTo(0, 0);
    try {
      const c = await r.fn(view, q);
      if (my !== routeToken) { c && c(); return; }
      cleanup = typeof c === "function" ? c : null;
    } catch (e) {
      if (my !== routeToken) return;
      view.innerHTML = html`<div class="empty">${App.icon("alert")}<p>${e.message || "تعذّر تحميل الصفحة"}</p>
        <p style="margin-top:1rem"><button class="btn ghost" data-retry>${App.icon("refresh")} إعادة المحاولة</button></p></div>`.s;
      view.querySelector("[data-retry]").onclick = route;
    }
  }
  App.route_ = route;
  window.addEventListener("hashchange", route);

  // ---------- الاتصال
  const banner = () => { const b = $("#offline-banner"); if (b) b.hidden = navigator.onLine; };
  window.addEventListener("online", () => { App.online = true; banner(); document.dispatchEvent(new Event("app:online")); });
  window.addEventListener("offline", () => { App.online = false; banner(); });
  banner();

  App.refreshSession = async () => {
    const s = await App.api("/session", { timeout: 4500 });
    Object.assign(App.state, { csrf: s.csrf, user: s.user, name: s.monastery_name, logoV: s.logo_v, setup: { needed: s.setup_needed, codeRequired: s.setup_code_required } });
    return s;
  };
  App.events = async (force = false) => {
    if (force || !App.state.events.length) App.state.events = (await App.api("/events")).events || [];
    return App.state.events;
  };
  // لا مناسبات للعرض: إن كان الجهاز دون إنترنت فالسبب أن قائمة المناسبات لم تُحمَّل بعد على الجهاز (لا نعرض بيانات وهمية)
  App.noEvents = (view, what) => {
    const off = App.state.offline || navigator.onLine === false;
    view.innerHTML = html`<div class="empty">${App.icon("calendar")}<p>${off
      ? `لا توجد مناسبات محفوظة على هذا الجهاز لعرض «${what}». افتح التطبيق مرة واحدة أثناء الاتصال بالإنترنت ثم أعد المحاولة.`
      : "لا توجد مناسبات بعد. أضِف مناسبة من صفحة «المناسبات» أولاً."}</p></div>`.s;
  };
  App.lines = async () => (await App.api("/lines")).lines || [];
  App.setTitle = (t) => { document.title = t ? `${t} — ${App.state.name}` : App.state.name; };
})();
