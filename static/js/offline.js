/* نظام الدير — وضع العمل دون إنترنت (المرحلة الأولى: فتح التطبيق + مسح البطاقات + تسجيل الحضور).
 *
 * التخزين: IndexedDB (deir_offline)
 *   meta     : معرّف الجهاز، مرجع وقت الخادم، بيانات الهوية البصرية
 *   profiles : حساب مشرف الخط لهذا الجهاز: مدقِّق كلمة مرور PBKDF2 (ملح + بصمة) — لا كلمة مرور ولا كوكي جلسة
 *   rosters  : المناسبات وأعضاء خط المشرف فقط (بصمة SHA-256 لرمز QR لا الرمز نفسه)
 *   queue    : عمليات الحضور (pending → synced | review) بمعرّف فريد لكل عملية
 * لا يُعلَن نجاح المزامنة إلا بعد ردّ ناجح من الخادم.
 */
(() => {
  "use strict";
  const App = window.App, { api, toast } = App;
  const MAX_OFFLINE_DAYS = 7, PBKDF2_ITER = 150000, KEEP_SYNCED_MS = 3 * 86400e3;
  const off = (App.off = { online: navigator.onLine, cc: "967" });
  const enc = new TextEncoder();
  const b64 = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf)));
  const unb64 = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
  const hex = (buf) => [...new Uint8Array(buf)].map((x) => x.toString(16).padStart(2, "0")).join("");
  const sha256hex = async (t) => hex(await crypto.subtle.digest("SHA-256", enc.encode(t)));
  const newId = () => (crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(16) + "-" + Math.random().toString(16).slice(2) + "-" + Math.random().toString(16).slice(2));

  // ---------- IndexedDB
  let dbp = null;
  const open = () => dbp || (dbp = new Promise((res, rej) => {
    const r = indexedDB.open("deir_offline", 1);
    r.onupgradeneeded = () => {
      const d = r.result;
      d.createObjectStore("meta", { keyPath: "k" });
      d.createObjectStore("profiles", { keyPath: "phone" });
      d.createObjectStore("rosters", { keyPath: "uid" });
      const q = d.createObjectStore("queue", { keyPath: "op_id" });
      q.createIndex("by_dk", "dk", { unique: true }); // منع تسجيل العضو نفسه في المناسبة نفسها على الجهاز
      q.createIndex("by_uid", "uid");
    };
    r.onsuccess = () => res(r.result);
    r.onerror = () => rej(r.error);
  }));
  const wrap = (r) => new Promise((res, rej) => { r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error); });
  const store = async (n, mode = "readonly") => (await open()).transaction(n, mode).objectStore(n);
  const kvGet = async (k) => { const r = await wrap((await store("meta")).get(k)); return r ? r.v : undefined; };
  const kvSet = async (k, v) => wrap((await store("meta", "readwrite")).put({ k, v }));
  const fire = () => { document.dispatchEvent(new Event("off:change")); refreshChip(); };
  off.supported = !!window.indexedDB && !!(window.crypto && crypto.subtle);

  // ---------- معرّف الجهاز ووقت موثوق (مرجع وقت الخادم + المدة المنقضية)
  let anchor = null, deviceId = null;
  off.deviceId = async () => {
    if (deviceId) return deviceId;
    deviceId = await kvGet("device_id");
    if (!deviceId) { deviceId = "dev-" + newId(); await kvSet("device_id", deviceId); }
    return deviceId;
  };
  async function noteServerTime(ms) {
    if (!ms) return;
    anchor = { server: ms, device: Date.now() };
    try { await kvSet("anchor", anchor); } catch { /* */ }
  }
  // لا نعتمد ساعة الهاتف وحدها: نبني الوقت على آخر وقت خادم معروف + الزمن المنقضي، ونوسم الحالات المشكوك فيها
  off.now = () => {
    if (!anchor) return { ts: Date.now(), suspect: true };
    const el = Date.now() - anchor.device;
    if (el < 0) return { ts: anchor.server, suspect: true }; // عُدِّلت الساعة إلى الوراء
    return { ts: anchor.server + el, suspect: false };
  };

  // ---------- أدوات الجوال (مطابقة لمنطق الخادم)
  const AR = "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹";
  off.canonPhone = (raw) => {
    let d = String(raw || "").replace(/[٠-٩۰-۹]/g, (c) => AR.indexOf(c) % 10).replace(/[\s\-().+‎‏]/g, "");
    if (!/^\d+$/.test(d)) return null;
    const cc = off.cc;
    if (d.startsWith("00")) d = d.slice(2); else if (d.startsWith("0")) d = cc + d.slice(1); else if (d.length === 9) d = cc + d;
    if (d.startsWith(cc)) { const l = d.slice(cc.length); return l.length === 9 && l[0] === "7" ? d : null; }
    return d.length >= 8 && d.length <= 15 && d[0] !== "0" ? d : null;
  };

  // ---------- مدقِّق كلمة المرور (PBKDF2) — لا تُخزَّن كلمة المرور
  async function derive(pw, salt, iter) {
    const k = await crypto.subtle.importKey("raw", enc.encode(pw), "PBKDF2", false, ["deriveBits"]);
    return b64(await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt, iterations: iter }, k, 256));
  }
  const pkeyOf = (u) => (u && (u.phone || (u.username ? "u:" + String(u.username).toLowerCase() : null))) || null;
  async function saveProfile(user, pw) {
    if (!off.supported || !user || !pkeyOf(user) || user.must_change_password) return;
    const salt = crypto.getRandomValues(new Uint8Array(16));
    const verifier = await derive(pw, salt, PBKDF2_ITER); // قبل فتح المعاملة (تُغلق المعاملة عند أي await خارجي)
    const prev = await wrap((await store("profiles")).get(pkeyOf(user)));
    await wrap((await store("profiles", "readwrite")).put({
      phone: pkeyOf(user), uid: user.id, user, salt: b64(salt), iter: PBKDF2_ITER, verifier,
      saved_at: prev ? prev.saved_at : Date.now(), last_online_at: Date.now(),
    }));
  }
  async function touchProfile(user) {
    const p = await wrap((await store("profiles")).get(pkeyOf(user)));
    if (p) { p.user = user; p.last_online_at = Date.now(); await wrap((await store("profiles", "readwrite")).put(p)); }
  }
  const hasProfile = async () => off.supported && (await wrap((await store("profiles")).count())) > 0;
  off.hasProfiles = () => hasProfile().catch(() => false);

  async function refreshBundle(user) {
    const b = await api("/offline/bundle");
    await noteServerTime(b.server_time_ms);
    await wrap((await store("rosters", "readwrite")).put({ uid: user.id, events: Array.isArray(b.events) ? b.events : [], members: Array.isArray(b.members) ? b.members : [], saved_at: Date.now() }));
  }

  // تحديث حزمة المسح والنسخة المحلية بعد أن يرى المستخدم صفحته: مؤجَّل، ولا يُكرَّر إن كانت النسخة حديثة (الوقت محفوظ على الجهاز)
  const BUNDLE_TTL = 10 * 60e3;
  function bgRefresh(user, force) {
    setTimeout(async () => {
      try {
        const at = (await kvGet("bundle_at:" + user.id)) || 0;
        const ros = await rosterOf(user.id).catch(() => null), broken = !ros || !Array.isArray(ros.events);   // حزمة ناقصة/بصيغة قديمة: تُجدَّد فوراً
        if (force || broken || Date.now() - at > BUNDLE_TTL) { await refreshBundle(user); await kvSet("bundle_at:" + user.id, Date.now()); }
      } catch { /* اختياري */ }
      App.data && App.data.prefetch(force);
    }, force ? 1500 : 3500);
  }

  // بعد دخول ناجح عبر الإنترنت
  off.afterLogin = async (user, pw) => {
    if (!off.supported || !user) return;
    try { await saveProfile(user, pw); bgRefresh(user, true); } catch (e) { console.warn("offline profile not saved:", e && e.message); /* اختياري: لا يعطّل الدخول */ }
    fire();
  };
  // عند فتح التطبيق بجلسة سارية عبر الإنترنت
  off.afterSession = async (s) => {
    off.cc = s.phone_cc || off.cc;
    await noteServerTime(s.server_time_ms);
    try { await kvSet("brand", { name: s.monastery_name, logoV: s.logo_v, cc: off.cc }); } catch { /* */ }
    const u = s.user;
    if (off.supported && u && !u.must_change_password) {
      // جلسة قائمة قبل التحديث: لا ملف دخول محلي بعد (كلمة المرور لا تُعرف إلا عند تسجيل الدخول). نُنبّه المستخدم مرة.
      try {
        const has = await wrap((await store("profiles")).get(pkeyOf(u)));
        App.state.noOfflineProfile = !has;
        if (!has && !off._warned) { off._warned = true; toast("لتفعيل الدخول دون إنترنت على هذا الجهاز: سجّل الخروج ثم الدخول مرة واحدة وأنت متصل", "warn", 9000); }
      } catch { /* */ }
      try { await touchProfile(u); } catch { /* */ }
      bgRefresh(u, false);   // في الخلفية وبعد عرض الصفحة الأولى: لا يؤخّر فتح التطبيق (كان ينتظر /offline/bundle ثم ~٣٠ طلباً)
    }
  };
  off.updatePassword = async (pw) => {
    try { const u = { ...App.state.user, must_change_password: false }; await saveProfile(u, pw); await refreshBundle(u); } catch { /* */ }
    fire();
  };

  // ---------- تسجيل الدخول دون اتصال
  let memPw = null, memPhone = null;
  const lockInfo = async () => (await kvGet("fails")) || { n: 0, until: 0 };
  off.login = async (ident, pw) => {
    const bad = { ok: false, msg: "رقم الجوال أو كلمة المرور غير صحيحة" };
    const lk = await lockInfo();
    if (lk.until > Date.now()) return { ok: false, msg: "محاولات كثيرة خاطئة. انتظر " + Math.ceil((lk.until - Date.now()) / 60000) + " دقيقة" };
    const phone = off.canonPhone(ident) || (/^[A-Za-z0-9_.-]{2,40}$/.test(String(ident || "").trim()) ? "u:" + String(ident).trim().toLowerCase() : null);
    const p = phone && (await wrap((await store("profiles")).get(phone)));
    if (!p) return { ok: false, msg: "لا توجد بيانات محفوظة لهذا الرقم على هذا الجهاز. سجّل الدخول عبر الإنترنت مرة واحدة أولاً." };
    const v = await derive(String(pw || ""), unb64(p.salt), p.iter);
    if (v !== p.verifier) {
      const n = lk.n + 1;
      await kvSet("fails", { n: n >= 5 ? 0 : n, until: n >= 5 ? Date.now() + 5 * 60000 : 0 });
      return bad;
    }
    await kvSet("fails", { n: 0, until: 0 });
    if (Date.now() - p.last_online_at > MAX_OFFLINE_DAYS * 86400e3) {
      return { ok: false, msg: `انتهت مهلة العمل دون إنترنت (${MAX_OFFLINE_DAYS} أيام). اتصل بالإنترنت وسجّل الدخول لتجديدها.` };
    }
    memPw = String(pw); memPhone = phone && phone.startsWith("u:") ? String(ident).trim() : phone; // في الذاكرة فقط لإعادة تسجيل الدخول تلقائياً عند عودة الاتصال
    App.state.user = p.user; App.state.offline = true; App.state.csrf = "";
    const brand = await kvGet("brand"); if (brand) Object.assign(App.state, { name: brand.name, logoV: brand.logoV });
    fire();
    return { ok: true };
  };
  off.forget = async () => {
    if ((await off.counts()).pending || (App.data && (await App.data.pendingCount() + (await App.data.unresolvedCount())))) return { ok: false, msg: "توجد عمليات لم تُزامَن أو تحتاج مراجعة. زامنها أولاً حتى لا تضيع." };
    for (const n of ["profiles", "rosters", "queue"]) await wrap((await store(n, "readwrite")).clear());
    if (App.data) await App.data.wipe();
    fire(); return { ok: true };
  };
  off.afterLogout = () => { App.state.offline = false; memPw = null; memPhone = null; };

  // ---------- المناسبات دون اتصال
  const rosterOf = async (uid) => (await wrap((await store("rosters")).get(uid))) || null;
  const origEvents = App.events;
  App.events = async (force = false) => {
    // مصدر المناسبات دون إنترنت: حزمة المسح المحلية إن كانت سليمة (مصفوفة غير فارغة)، وإلا النسخة المحلية لقائمة المناسبات. لا نُرجع undefined أبداً.
    // (السبب الجذري لـ «reading '0'»: حزمة محفوظة بصيغة قديمة بلا events كانت تُرجَع كما هي فتنهار التقارير والمسح)
    const fromRoster = async () => { const r = await rosterOf(App.state.user.id).catch(() => null); return r && Array.isArray(r.events) && r.events.length ? r.events : null; };
    if (App.state.offline) {
      let ev = await fromRoster();
      if (!ev) { try { ev = (await App.api("/events")).events; } catch { ev = null; } }
      App.state.events = Array.isArray(ev) ? ev : []; return App.state.events;
    }
    try { return await origEvents(force); }
    catch (e) {
      if (!e.network || !App.state.user) throw e;
      const ev = await fromRoster();
      if (ev) { App.state.events = ev; return ev; }
      throw e;
    }
  };
  const origRefresh = App.refreshSession;
  App.refreshSession = async () => { const s = await origRefresh(); await off.afterSession(s); return s; };

  // ---------- طابور العمليات
  const QR = /^DEIR1\.(\d{1,12})\.([A-Za-z0-9_-]{8,40})$/;
  const allQ = async () => wrap((await store("queue")).getAll());
  off.list = async (uid) => (await allQ()).filter((x) => x.uid === uid).sort((a, b) => b.created_at - a.created_at);
  off.counts = async () => {
    const q = (await allQ()).filter((x) => !App.state.user || x.uid === App.state.user.id);
    return { pending: q.filter((x) => x.status === "pending").length, review: q.filter((x) => x.status === "review").length, synced: q.filter((x) => x.status === "synced").length };
  };

  // يضيف عملية حضور محلية. يعيد {ok,item} أو {dup,item} أو {reject,msg}
  off.enqueue = async ({ event_id, method, code, op_id }) => {
    const u = App.state.user;
    const ev = ((await rosterOf(u.id)) || { events: [] }).events.find((e) => e.id === event_id) || App.state.events.find((e) => e.id === event_id);
    if (!ev) return { reject: true, msg: "المناسبة غير معروفة على هذا الجهاز" };
    if (!ev.is_open) return { reject: true, msg: "تسجيل الحضور مغلق لهذه المناسبة" };
    let no;
    const roster = ((await rosterOf(u.id)) || { members: [] }).members;
    if (method === "qr") {
      const m = QR.exec(code);
      if (!m) return { reject: true, msg: "هذا الرمز ليس بطاقة عضوية صالحة" };
      no = Number(m[1]);
      const mem = roster.find((x) => x.no === no);
      if (mem && mem.h !== (await sha256hex(m[2]))) return { reject: true, msg: "بطاقة غير صالحة" }; // رمز مزوَّر لعضو من خطي
    } else {
      no = Number(String(code).replace(/[٠-٩]/g, (c) => AR.indexOf(c)));
      if (!Number.isInteger(no) || no < 0) return { reject: true, msg: "رقم العضوية غير صالح" };
    }
    const mem = roster.find((x) => x.no === no) || null;
    if (mem && !mem.active) return { reject: true, msg: "هذا العضو معطّل ولا يمكن تسجيل حضوره", member: mem };
    const t = off.now();
    const item = {
      op_id: op_id || newId(), uid: u.id, event_id, event_name: ev.name, member_no: no, name: mem ? mem.name : null, region: mem ? mem.region : null,
      code: String(code), method, ts: Math.round(t.ts), ts_raw: Date.now(), clock_suspect: t.suspect, device_id: await off.deviceId(),
      status: "pending", created_at: Date.now(), dk: `${event_id}:${no}`,
    };
    try { await wrap((await store("queue", "readwrite")).add(item)); }
    catch (e) {
      if (e && e.name === "ConstraintError") { const ex = await wrap((await store("queue")).index("by_dk").get(item.dk)); return { dup: true, item: ex }; }
      throw e;
    }
    fire();
    return { ok: true, item };
  };

  const put = async (it) => wrap((await store("queue", "readwrite")).put(it));
  async function finish(it, status, msg, extra = {}) {
    const x = { ...it, ...extra, status, msg, synced_at: Date.now() };
    delete x.code; // لم يعد الرمز لازماً
    if (status === "review") delete x.dk; // لا نمنع إعادة المحاولة بعد رفض الخادم
    await put(x);
  }

  // ---------- المزامنة (لا تُحذف العملية ولا تُوسم متزامنة إلا بعد ردّ الخادم)
  let syncing = false;
  off.sync = async ({ quiet = false } = {}) => {
    if (syncing || !App.state.user || App.state.offline) return { skipped: true };
    syncing = true;
    const out = { synced: 0, review: 0, left: 0 };
    try {
      const mine = (await off.list(App.state.user.id)).filter((x) => x.status === "pending").sort((a, b) => a.created_at - b.created_at);
      for (const it of mine) {
        try {
          const r = await api("/attendance/scan", { method: "POST", body: { event_id: it.event_id, code: it.code, method: it.method, op_id: it.op_id, offline_ts: it.ts, client_ts: it.ts_raw, device_id: it.device_id } });
          const base = { name: r.member ? r.member.full_name : it.name, region: r.member ? r.member.region : it.region };
          if (r.status === "duplicate") {
            await finish(it, "review", `سُجّل الحضور مسبقاً بواسطة ${r.first.by} (${App.fmtTime(r.first.at)}). اعتُمدت العملية الأقدم وحُفظت محاولتك في السجل.`, base); out.review++;
          } else {
            await finish(it, "synced", r.superseded_earlier ? "اعتُمد وقتك لأنه أقدم من تسجيل سابق" : "تم الحفظ في الخادم", base); out.synced++;
          }
        } catch (e) {
          if (e.network || [401, 403, 429].includes(e.status) || e.status >= 500) { out.left = mine.length - out.synced - out.review; if (e.status === 401) off.needLogin = true; break; }
          await finish(it, "review", e.message || "رفض الخادم العملية", {}); out.review++; // رفض نهائي: تحتاج مراجعة
        }
      }
      // تنظيف سجلات قديمة متزامنة
      for (const x of await allQ()) if (x.status === "synced" && Date.now() - x.synced_at > KEEP_SYNCED_MS) await wrap((await store("queue", "readwrite")).delete(x.op_id));
    } finally { syncing = false; fire(); }
    if (!quiet) {
      if (out.synced) toast(`تمت المزامنة: حُفظت ${out.synced} عملية حضور في الخادم`, "ok", 6000);
      if (out.review) toast(`${out.review} عملية تحتاج إلى مراجعة — افتح صفحة المسح لعرضها`, "warn", 7000);
    }
    return out;
  };
  off.dismiss = async (opId) => { const it = await wrap((await store("queue")).get(opId)); if (it && it.status !== "pending") { await wrap((await store("queue", "readwrite")).delete(opId)); fire(); } };

  // ترحيل طابور النسخة السابقة (localStorage) إلى IndexedDB دون فقدان
  async function migrateLegacy() {
    let old = []; try { old = JSON.parse(localStorage.getItem("deir_scan_queue") || "[]"); } catch { /* */ }
    if (!old.length) return;
    const dev = await off.deviceId();
    for (const o of old) {
      const m = QR.exec(String(o.code)); const no = m ? Number(m[1]) : Number(o.code);
      if (!Number.isInteger(no)) continue;
      const ev = (App.state.events || []).find((e) => e.id === o.event_id);
      try {
        await wrap((await store("queue", "readwrite")).add({ op_id: o.op_id, uid: o.uid, event_id: o.event_id, event_name: ev ? ev.name : "مناسبة " + o.event_id, member_no: no, name: null, region: null,
          code: String(o.code), method: o.method, ts: o.ts, ts_raw: o.ts, clock_suspect: true, device_id: dev, status: "pending", created_at: o.ts || Date.now(), dk: `${o.event_id}:${no}` }));
      } catch { /* مكرر */ }
    }
    try { localStorage.removeItem("deir_scan_queue"); } catch { /* */ }
  }

  // ---------- فحص الاتصال الفعلي (navigator.onLine وحده غير موثوق)
  async function ping() {
    const c = new AbortController(), t = setTimeout(() => c.abort(), 4000);
    try { const r = await fetch("/api/ping", { cache: "no-store", signal: c.signal }); if (!r.ok) return false; const j = await r.json(); await noteServerTime(j.server_time_ms); return true; }
    catch { return false; } finally { clearTimeout(t); }
  }
  off.setNet = (v) => { if (off.online !== v) { off.online = v; App.online = v; const b = document.getElementById("offline-banner"); if (b) b.hidden = v; fire(); if (v) document.dispatchEvent(new Event("app:online")); } };
  off.markNetworkFailure = () => off.setNet(false);

  // عودة الاتصال أثناء العمل في وضع عدم الاتصال: دخول تلقائي بكلمة المرور المحفوظة في الذاكرة فقط ثم مزامنة
  async function reconnect() {
    if (!App.state.offline) return;
    if (!memPw) { App.state.offline = false; App.state.user = null; off.needLogin = true; toast("عاد الاتصال. سجّل الدخول لإرسال العمليات المحفوظة", "warn", 8000); App.route_(); return; }
    try {
      App.state.csrf = (await api("/session")).csrf; // رمز CSRF جديد قبل الدخول
      const r = await api("/login", { method: "POST", body: { phone: memPhone, password: memPw } });
      App.state.csrf = r.csrf; App.state.offline = false; memPw = null;
      await App.refreshSession(); fire(); App.route_();
      await off.sync(); App.data && App.data.sync().then(() => App.data.prefetch(true));
    } catch (e) {
      if (e.network) return;
      App.state.offline = false; App.state.user = null; memPw = null;
      toast("عاد الاتصال لكن تعذّر تسجيل الدخول (" + e.message + "). سجّل الدخول من جديد لإرسال العمليات المحفوظة", "warn", 9000); App.route_();
    }
  }
  document.addEventListener("app:online", () => { if (App.state.offline) reconnect(); else off.sync(); });
  window.addEventListener("online", async () => { if (await ping()) off.setNet(true); });
  window.addEventListener("offline", () => off.setNet(false));
  setInterval(async () => {
    const ok = await ping(); off.setNet(ok);
    if (ok) { if (App.state.offline) reconnect(); else if (App.state.user) { const c = await off.counts(); if (c.pending) off.sync({ quiet: false }); } }
  }, 15000);

  // ---------- مؤشر الحالة
  let chip = null;
  async function refreshChip() {
    if (!chip) return;
    let c = { pending: 0, review: 0 }; try { c = await off.counts(); } catch { /* */ }
    chip.className = "sync-chip " + (off.online ? "on" : "off") + (c.review ? " has-review" : "");
    chip.innerHTML = `<i class="dot"></i><b>${off.online ? "متصل" : "غير متصل"}</b>` +
      (c.pending ? `<span class="n" title="عمليات بانتظار المزامنة">${c.pending} بانتظار المزامنة</span>` : "") +
      (c.review ? `<span class="n rv" title="تحتاج إلى مراجعة">${c.review} تحتاج مراجعة</span>` : "");
    chip.setAttribute("aria-label", `${off.online ? "متصل" : "غير متصل"}، ${c.pending} بانتظار المزامنة، ${c.review} تحتاج مراجعة`);
  }
  function mountChip() {
    chip = document.createElement("button"); chip.type = "button"; chip.id = "sync-chip"; chip.className = "sync-chip";
    chip.onclick = () => { if (App.state.user) { if (location.hash !== "#/scan") location.hash = "#/scan"; } };
    document.body.appendChild(chip); refreshChip();
  }
  if (document.body) mountChip(); else document.addEventListener("DOMContentLoaded", mountChip);
  if (!off.supported) off.setNet = () => {};

  // ---------- تحضير عند الإقلاع
  off.init = async () => { if (!off.supported) return; try { await migrateLegacy(); const b = await kvGet("brand"); if (b) { if (b.cc) off.cc = b.cc; Object.assign(App.state, { name: b.name || App.state.name, logoV: b.logoV || "" }); } const a = await kvGet("anchor"); if (a) anchor = a; } catch { /* */ } refreshChip(); };
  off.initDone = off.init();

  // لوحة العمليات المحلية (تُعرض في صفحة المسح)
  const LBL = { pending: ["معلقة", "warn"], synced: ["تمت المزامنة", "ok"], review: ["تحتاج مراجعة", "err"] };
  off.renderPanel = async (el) => {
    const uid = App.state.user.id, list = (await off.list(uid)).slice(0, 40), c = await off.counts();
    const esc = App.esc;
    el.hidden = !list.length;
    if (!list.length) return;
    el.innerHTML = `<div class="row" style="justify-content:space-between;align-items:center;gap:.5rem"><h3 style="margin:0">عمليات هذا الجهاز</h3>
      ${c.pending && off.online && !App.state.offline ? `<button class="btn sm" data-sync>مزامنة الآن</button>` : ""}</div>
      ${c.pending ? `<p class="small" style="margin:.4rem 0"><b>${c.pending}</b> عملية بانتظار المزامنة${off.online ? "" : " — ستُرسل تلقائياً عند عودة الإنترنت"}.</p>` : ""}
      ${c.review ? `<div class="alert warn" style="margin:.4rem 0">${c.review} عملية تحتاج إلى مراجعتك (تعارض أو رفض من الخادم).</div>` : ""}
      <ul class="oplist">${list.map((x) => `<li class="op ${x.status}"><div><b>${esc(x.name || "عضو رقم " + x.member_no)}</b>
        <div class="small muted">${esc(x.event_name)} · رقم ${x.member_no} · ${esc(App.fmtTime(new Date(x.ts).toISOString()))}</div>
        ${x.msg ? `<div class="small">${esc(x.msg)}</div>` : ""}</div>
        <div class="opr"><span class="badge ${(LBL[x.status] || ["", ""])[1]}">${(LBL[x.status] || [x.status, ""])[0]}</span>${x.status !== "pending" ? `<button class="btn sm ghost" data-dismiss="${esc(x.op_id)}">تم الاطلاع</button>` : ""}</div></li>`).join("")}</ul>`;
    const s = el.querySelector("[data-sync]"); if (s) s.onclick = () => App.busy(s, () => off.sync());
    el.querySelectorAll("[data-dismiss]").forEach((b) => (b.onclick = () => off.dismiss(b.dataset.dismiss)));
  };
})();
