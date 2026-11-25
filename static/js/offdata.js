/* نظام الدير — العمل دون إنترنت في كل الأقسام (طبقة البيانات).
 *  - ذاكرة محلية مشفّرة (AES-GCM بمفتاح غير قابل للتصدير مخزّن في IndexedDB): نسخة من آخر بيانات رآها المستخدم + نسخة كاملة للأعضاء والبطاقات.
 *  - قائمة عمليات محلية (إضافة/تعديل عضو، تفعيل/تعطيل، إضافة/تعديل خط) تُرسل تلقائياً عند عودة الاتصال بمعرّف فريد لكل عملية
 *    (X-Op-Id) فلا تتكرر، ويتحقق الخادم من الصلاحيات ويدمج التعديلات على مستوى الحقل دون فقد أي قيمة.
 *  - العمليات الحساسة (حذف الحضور، الصلاحيات، الحسابات، الهيكل، الاعتماد…) لا تُنفَّذ دون إنترنت إطلاقاً.
 * يجب تحميله بعد core.js وقبل بقية الملفات (يستبدل App.api). */
(() => {
  "use strict";
  const App = window.App, raw = App.api, { toast } = App;
  const D = (App.data = { supported: !!(window.indexedDB && window.crypto && crypto.subtle) });
  const TE = new TextEncoder(), TD = new TextDecoder();
  const newId = () => (crypto.randomUUID ? crypto.randomUUID().replace(/-/g, "") : Date.now().toString(16) + Math.random().toString(16).slice(2)) + Math.random().toString(36).slice(2, 8);
  const uid = () => (App.state.user ? App.state.user.id : null);

  // ---------- IndexedDB (deir_data)
  let dbp = null;
  const open = () => dbp || (dbp = new Promise((res, rej) => {
    const r = indexedDB.open("deir_data", 1);
    r.onupgradeneeded = () => { const d = r.result; d.createObjectStore("keys", { keyPath: "k" }); d.createObjectStore("cache", { keyPath: "k" }); d.createObjectStore("ops", { keyPath: "op_id" }).createIndex("by_uid", "uid"); };
    r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error);
  }));
  const wrap = (r) => new Promise((res, rej) => { r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error); });
  const st = async (n, m = "readonly") => (await open()).transaction(n, m).objectStore(n);

  // ---------- التشفير
  let keyP = null;
  const devKey = () => keyP || (keyP = (async () => {
    const got = await wrap((await st("keys")).get("dev"));
    if (got) return got.key;
    const key = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]);
    await wrap((await st("keys", "readwrite")).put({ k: "dev", key }));
    return key;
  })());
  const seal = async (obj) => { const iv = crypto.getRandomValues(new Uint8Array(12)); return { iv, ct: await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await devKey(), TE.encode(JSON.stringify(obj))) }; };
  const unseal = async (rec) => JSON.parse(TD.decode(await crypto.subtle.decrypt({ name: "AES-GCM", iv: rec.iv }, await devKey(), rec.ct)));

  // ---------- الذاكرة المحلية
  const ck = (key) => uid() + "|" + key;
  async function cPut(key, val) {
    if (!D.supported || !uid()) return;
    try { const s = await seal(val); await wrap((await st("cache", "readwrite")).put({ k: ck(key), at: Date.now(), ...s })); } catch { /* اختياري */ }
  }
  async function cGet(key) {
    if (!D.supported || !uid()) return undefined;
    try { const r = await wrap((await st("cache")).get(ck(key))); return r ? await unseal(r) : undefined; } catch { return undefined; }
  }
  D.cacheAge = async () => { const r = await wrap((await st("cache")).get(ck("members_all"))).catch(() => null); return r ? r.at : 0; };

  // ---------- الأدوات
  const normName = (s) => String(s || "").normalize("NFKC").replace(/[ً-ْـ]/g, "").replace(/[أإآ]/g, "ا").replace(/ى/g, "ي").replace(/ة/g, "ه").toLowerCase().replace(/\s+/g, " ").trim();
  const AR = "٠١٢٣٤٥٦٧٨٩";
  const digits = (s) => String(s).replace(/[٠-٩]/g, (c) => AR.indexOf(c));
  const blobToB64 = (b) => new Promise((res, rej) => { const f = new FileReader(); f.onload = () => res(String(f.result).split(",")[1] || ""); f.onerror = rej; f.readAsDataURL(b); });
  const b64ToBlob = (s, t = "image/jpeg") => { const bin = atob(s), a = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) a[i] = bin.charCodeAt(i); return new Blob([a], { type: t }); };
  const miss = () => new App.ApiError("هذه البيانات لم تُحفظ على الجهاز بعد. افتحها مرة واحدة أثناء الاتصال بالإنترنت.", 0);
  const needNet = () => new App.ApiError("هذه العملية حساسة وتتطلب اتصالاً بالإنترنت لتحقق الخادم منها.", 0);

  // ---------- العمليات القابلة للحفظ المحلي
  const QMAP = [
    { re: /^\/members$/, method: "POST", kind: "member.create", perm: ["members", "add"], sup: true },
    { re: /^\/members\/(-?\d+)$/, method: "PUT", kind: "member.update", perm: ["members", "edit"], sup: true },
    { re: /^\/members\/(\d+)\/active$/, method: "POST", kind: "member.active", perm: ["members", "edit"], sup: false },
    { re: /^\/lines$/, method: "POST", kind: "line.create", perm: ["lines", "add"], sup: false },
    { re: /^\/lines\/(\d+)$/, method: "PUT", kind: "line.update", perm: ["lines", "edit"], sup: false },
  ];
  const qmatch = (method, path) => { for (const q of QMAP) { const m = q.method === method && path.match(q.re); if (m) return { ...q, id: m[1] ? Number(m[1]) : null }; } return null; };
  const localAllowed = (q) => { const u = App.state.user; if (!u) return false; if (u.role === "abbot") return true; if (u.role === "line_supervisor") return q.sup; return App.can(q.perm[0], q.perm[1]); };

  const allOps = async () => { try { return await wrap((await st("ops")).getAll()); } catch { return []; } };
  const myOps = async () => (await allOps()).filter((o) => o.uid === uid());
  const openOp = async (o) => ({ ...o, ...(await unseal(o)) });
  const putOp = async (o, payload) => {
    const s = payload ? await seal(payload) : null;
    await wrap((await st("ops", "readwrite")).put(s ? { ...o, iv: s.iv, ct: s.ct } : o));
  };
  const ACTIVE = new Set(["pending", "syncing", "failed", "conflict"]);
  D.pendingCount = async () => (await myOps()).filter((o) => o.status === "pending" || o.status === "syncing").length;
  D.unresolvedCount = async () => (await myOps()).filter((o) => o.status === "failed" || o.status === "conflict").length;
  const bump = () => { document.dispatchEvent(new Event("data:change")); document.dispatchEvent(new Event("off:change")); };

  async function serialize(opts) {
    if (opts.form) { const f = {}; let photo = null; for (const [k, v] of opts.form.entries()) { if (v instanceof Blob) photo = await blobToB64(v); else f[k] = v; } return { fields: f, photo }; }
    return { fields: opts.body || {}, photo: null };
  }
  const FIELDS = ["full_name", "region", "age", "line_id", "phone", "wa_consent"];
  const cphone = (v) => { const s = String(v || "").trim(); return s && App.off && App.off.canonPhone ? App.off.canonPhone(s) : null; };
  
  async function enqueue(q, path, opts, opId) {
    if (!localAllowed(q)) throw new App.ApiError("ليست لديك صلاحية هذه العملية (الصلاحيات المحفوظة على الجهاز).", 403);
    const { fields, photo } = await serialize(opts);
    if ((q.kind === "member.create" || q.kind === "member.update") && fields.phone) {   // لا تكرار لرقم الجوال: نتحقق فوراً من النسخة المحلية
      const c = cphone(fields.phone);
      if (!c) throw new App.ApiError("رقم الجوال غير صالح. مثال: 777123456 أو 0777123456 أو +967777123456", 400);
      const ds = (await membersLocal()) || [];
      if (ds.some((m) => m.phone === c && m.id !== q.id)) throw new App.ApiError("رقم الجوال هذا مسجّل لمستفيد آخر", 409);
    }
    if (q.kind === "member.create" && !String(fields.phone || "").trim()) throw new App.ApiError("رقم الجوال مطلوب لتسجيل العضو", 400);
    const ops = await myOps(), live = ops.filter((o) => ACTIVE.has(o.status) && o.status !== "syncing");
    let label = "";
    if (q.kind === "member.create") label = "إضافة عضو: " + fields.full_name;
    if (q.kind === "line.create") label = "إضافة خط: " + fields.name;
    let base = null;
    if (q.kind === "member.update" || q.kind === "member.active" || q.kind === "line.update") {
      if (q.kind === "member.update" && q.id < 0) {          // تعديل عضو لم يُرسَل بعد ⇒ يدخل في عملية إضافته
        const tgt = live.find((o) => o.kind === "member.create" && o.temp_id === q.id);
        if (tgt) { const p = await openOp(tgt); p.fields = { ...p.fields, ...fields }; if (photo) p.photo = photo; await putOp({ op_id: tgt.op_id, uid: tgt.uid, kind: tgt.kind, status: "pending", created: tgt.created, temp_id: tgt.temp_id }, { fields: p.fields, photo: p.photo, label: "إضافة عضو: " + p.fields.full_name }); bump(); return { ok: true, queued: true, member: tempMember(p.fields, tgt.temp_id) }; }
      }
      if (q.kind === "member.update") {
        const ds = (await cGet("members_all")) || [], m = ds.find((x) => x.id === q.id);
        base = m ? { full_name: m.full_name, region: m.region, age: m.age, line_id: m.line_id, phone: m.phone || null, wa_consent: m.wa_consent ? 1 : 0 } : null;
        label = "تعديل عضو: " + (m ? m.full_name : "#" + q.id);
      } else if (q.kind === "member.active") {
        const ds = (await cGet("members_all")) || [], m = ds.find((x) => x.id === q.id);
        label = (fields.active ? "إعادة تفعيل: " : "تعطيل: ") + (m ? m.full_name : "#" + q.id);
      } else {
        const ls = ((await cGet("/lines")) || {}).lines || [], l = ls.find((x) => x.id === q.id);
        base = l ? { name: l.name, region: l.region, supervisor_id: l.supervisor_id } : null;
        label = "تعديل خط: " + (l ? l.name : "#" + q.id);
      }
    }
    const temp_id = q.kind === "member.create" ? -(Date.now() % 1e9) : q.kind === "line.create" ? -(Date.now() % 1e9) : undefined;
    await putOp({ op_id: opId, uid: uid(), kind: q.kind, status: "pending", created: Date.now(), target: q.id, temp_id }, { fields, photo, base, label, path, method: opts.method || "POST" });
    bump(); toast("حُفظت العملية على الجهاز وستُرسل تلقائياً عند عودة الاتصال", "warn", 5000);
    if (q.kind === "member.create") return { ok: true, queued: true, member: tempMember(fields, temp_id) };
    return { ok: true, queued: true, id: temp_id };
  }
  const tempMember = (f, id) => ({ id, member_no: "قيد المزامنة", full_name: f.full_name, region: f.region, age: Number(f.age) || 0, line_id: Number(f.line_id) || 0, line_name: "", supervisor_name: null, has_photo: false, active: true, pending: true,
    phone: cphone(f.phone), phone_missing: !cphone(f.phone), wa_consent: f.wa_consent === "1" || f.wa_consent === 1, wa_consent_at: null, wa_withdrawn_at: null });

  // ---------- المحلّلات المحلية للقراءة
  async function membersLocal() {
    let ds = await cGet("members_all");
    if (!ds) return null;
    ds = ds.map((m) => ({ ...m }));
    const lines = ((await cGet("/lines")) || {}).lines || [], lname = (id) => (lines.find((l) => l.id === id) || {}).name || "";
    for (const o of (await myOps()).filter((x) => ACTIVE.has(x.status)).sort((a, b) => a.created - b.created)) {
      let p; try { p = await openOp(o); } catch { continue; }
      if (o.kind === "member.create") ds.push({ ...tempMember(p.fields, o.temp_id), line_name: lname(Number(p.fields.line_id)) });
      else if (o.kind === "member.update") { const m = ds.find((x) => x.id === o.target); if (m) { for (const k of FIELDS) if (p.fields[k] !== undefined && p.fields[k] !== "") m[k] = k === "age" || k === "line_id" ? Number(p.fields[k]) : k === "phone" ? cphone(p.fields[k]) || m.phone : k === "wa_consent" ? p.fields[k] === "1" || p.fields[k] === 1 : p.fields[k];
        m.phone_missing = !m.phone; m.line_name = lname(m.line_id) || m.line_name; m.pending = true; } }
      else if (o.kind === "member.active") { const m = ds.find((x) => x.id === o.target); if (m) { m.active = !!p.fields.active; m.pending = true; } }
    }
    return ds;
  }
  async function linesLocal() {
    const c = await cGet("/lines"); if (!c) return null;
    const ls = c.lines.map((l) => ({ ...l }));
    for (const o of (await myOps()).filter((x) => ACTIVE.has(x.status))) {
      let p; try { p = await openOp(o); } catch { continue; }
      if (o.kind === "line.update") { const l = ls.find((x) => x.id === o.target); if (l) Object.assign(l, p.fields); }
      if (o.kind === "line.create") ls.push({ id: o.temp_id, name: p.fields.name, region: p.fields.region, supervisor_id: null, members_count: 0, pending: true });
    }
    return { lines: ls };
  }
  async function localGet(path) {
    const [p, qs] = path.split("?"), q = new URLSearchParams(qs || "");
    if (p === "/members") {
      const ds = await membersLocal(); if (!ds) throw miss();
      let r = ds; const s = q.get("status") || "active";
      if (s === "active") r = r.filter((m) => m.active); else if (s === "inactive") r = r.filter((m) => !m.active);
      if (q.get("line_id")) r = r.filter((m) => m.line_id === Number(q.get("line_id")));
      if (q.get("region")) r = r.filter((m) => m.region === q.get("region"));
      const missing = ds.filter((m) => m.active && !m.phone).length;
      if (q.get("no_phone") === "1") r = r.filter((m) => !m.phone);
      const t = (q.get("q") || "").trim();
      if (t) { const td = digits(t); r = r.filter((m) => (/^\d+$/.test(td) && (String(m.member_no).startsWith(td) || (m.phone || "").includes(td.replace(/^0/, "")))) || normName(m.full_name).includes(normName(t))); }
      r.sort((a, b) => a.full_name.localeCompare(b.full_name, "ar"));
      const per = Math.min(100, Math.max(5, Number(q.get("per")) || 25)), page = Math.max(1, Number(q.get("page")) || 1);
      return { items: r.slice((page - 1) * per, page * per), total: r.length, page, per, missing_phone: missing };
    }
    let m;
    if ((m = p.match(/^\/members\/(-?\d+)$/))) { const ds = await membersLocal(); const x = ds && ds.find((y) => y.id === Number(m[1])); if (!x) throw miss(); return { member: x }; }
    if ((m = p.match(/^\/members\/(\d+)\/attendance$/))) { return (await cGet(path)) || { events: [] }; }
    if (p === "/regions") { const ds = await membersLocal(); if (!ds) throw miss(); return { regions: [...new Set(ds.filter((x) => x.active).map((x) => x.region))].sort((a, b) => a.localeCompare(b, "ar")) }; }
    if (p === "/lines") { const l = await linesLocal(); if (!l) throw miss(); return l; }
    if (p === "/cards") {
      const cards = await cGet("cards_all"), meta = await cGet("cards_meta"), ds = await membersLocal();
      if (!cards || !ds) throw miss();
      let list;
      if (q.get("ids")) list = q.get("ids").split(",").map(Number).map((id) => cards[id]).filter(Boolean);
      else if (q.get("line_id")) list = ds.filter((x) => x.line_id === Number(q.get("line_id")) && x.active).map((x) => cards[x.id]).filter(Boolean);
      else throw new App.ApiError("حدد الأعضاء أو الخط", 400);
      if (!list.length) throw new App.ApiError("لا توجد بطاقات محفوظة مطابقة (الأعضاء المضافون حديثاً تظهر بطاقاتهم بعد المزامنة).", 404);
      return { monastery_name: (meta || {}).monastery_name || App.state.name, logo_v: (meta || {}).logo_v, cards: list };
    }
    const c = await cGet(path); if (c === undefined) throw miss(); return c;
  }

  // ---------- واجهة الخادم المستبدَلة
  const core = async (path, opts = {}) => {
    const method = (opts.method || "GET").toUpperCase();
    if (method === "GET") {
      const internal = /^\/(session|ping|offline\/|login)/.test(path);
      if (!D.supported || !App.state.user || internal && App.state.offline) return raw(path, opts);
      if (App.state.offline) return localGet(path);
      // الشبكة معروفة الانقطاع (فحص الاتصال فشل): اقرأ محلياً مباشرة دون انتظار مهلة، وإن لم توجد نسخة جرّب الشبكة
      if (!internal && App.off && App.off.online === false) { try { return await localGet(path); } catch { /* جرّب الشبكة */ } }
      opts = { ...opts, timeout: opts.timeout || 6000 };
      try { const r = await raw(path, opts); if (!internal && !/^\/(members(\/\d+)?(\?|$)|cards|regions)/.test(path)) cPut(path, r); return r; }
      catch (e) {
        if (!e.network || internal) throw e;
        try { const r = await localGet(path); App.off && App.off.markNetworkFailure && App.off.markNetworkFailure(); return r; }   // انقطع الاتصال: من النسخة المحلية
        catch (le) {
          // لا نسخة محلية. إن كان الجهاز متصلاً فالمشكلة بطء/تعليق في الاستجابة لا غياب الإنترنت: نعيد المحاولة مرة بمهلة أطول بدل رسالة «لم تُحفظ بعد»
          if (e.timeout && navigator.onLine !== false && !(App.off && App.off.online === false)) {
            console.warn("[api] لا نسخة محلية لـ", path, "— إعادة المحاولة بمهلة أطول");
            const r = await raw(path, { ...opts, timeout: 30000 }); if (!/^\/(members(\/\d+)?(\?|$)|cards|regions)/.test(path)) cPut(path, r); return r;
          }
          if (navigator.onLine !== false && !(App.off && App.off.online === false)) throw e;   // الخطأ الحقيقي (انتهاء المهلة…) لا رسالة النسخة المحلية
          throw le;
        }
      }
    }
    const q = D.supported && App.state.user ? qmatch(method, path) : null;
    if (!q) { if (App.state.offline && App.state.user && !/^\/(login|logout|session|password|profile|attendance\/scan)/.test(path)) throw needNet(); return raw(path, opts); }
    const opId = "op" + newId();
    if (App.state.offline || (App.off && App.off.online === false)) return enqueue(q, path, opts, opId);
    try { const r = await raw(path, { ...opts, headers: { "X-Op-Id": opId }, timeout: 15000 }); D.afterWrite(q, path, r); return r; }
    catch (e) { if (e.network) return enqueue(q, path, opts, opId); throw e; }
  };

  // ---------- ذاكرة قصيرة العمر (٢٠ ثانية) للبيانات المرجعية الصغيرة التي تطلبها صفحات كثيرة (الخطوط، المناطق، المناسبات…)
  // + دمج الطلبات المتطابقة الجارية في طلب واحد. تُفرَّغ فور أي عملية كتابة، فلا يرى المستخدم بيانات قديمة بعد تعديله.
  const MEMO = new Map(), MEMO_RE = /^\/(lines|regions|events|supervisors|org)$/, MEMO_TTL = 20000;
  const inflight = new Map();
  App.api = (path, opts = {}) => {
    const method = (opts.method || "GET").toUpperCase();
    if (method !== "GET") {
      return core(path, opts).then((r) => { MEMO.clear(); return r; }, (e) => { MEMO.clear(); throw e; });
    }
    if (App.state.offline || opts.fresh) return core(path, opts);
    const key = (App.state.user ? App.state.user.id : "") + "|" + path;
    const hit = MEMO.get(key);
    if (hit && MEMO_RE.test(path) && Date.now() - hit.t < MEMO_TTL) return Promise.resolve(structuredClone(hit.v));
    if (inflight.has(key)) return inflight.get(key).then((v) => structuredClone(v));
    const p = core(path, opts).then((r) => { if (MEMO_RE.test(path)) MEMO.set(key, { t: Date.now(), v: r }); return r; });
    inflight.set(key, p); const done = () => inflight.delete(key); p.then(done, done);
    return p.then((v) => structuredClone(v));
  };
  D.memoClear = () => MEMO.clear();

  // ---------- المزامنة
  let syncing = false;
  async function sendOp(o) {
    const p = await openOp(o), q = qmatch(p.method, p.path) || {};
    let path = p.path, opts = { method: p.method, headers: { "X-Op-Id": o.op_id } };
    if (o.kind === "member.create" || o.kind === "member.update") {
      const f = new FormData(); for (const [k, v] of Object.entries(p.fields)) if (v !== undefined && v !== null) f.append(k, v);
      if (p.photo) f.append("photo", b64ToBlob(p.photo), "photo.jpg");
      if (o.kind === "member.update") { if (p.base) f.append("_base", JSON.stringify(p.base)); }
      opts.form = f;
    } else {
      opts.body = { ...p.fields }; if (o.kind === "line.update" && p.base) opts.body._base = p.base;
    }
    if (o.kind === "member.update" && o.target < 0) throw new Error("عملية تعديل لعضو غير مُرسَل");
    return raw(path, opts);
  }
  D.sync = async () => {
    if (syncing || !D.supported || !App.state.user || App.state.offline || !navigator.onLine) return { skipped: true };
    syncing = true; let done = 0;
    try {
      const todo = (await myOps()).filter((o) => o.status === "pending" || o.status === "syncing").sort((a, b) => a.created - b.created);
      for (const o of todo) {
        await putOp({ ...o, status: "syncing" }, null);
        try {
          const r = await sendOp(o);
          const conflicts = r.conflicts || [];
          await putOp({ ...o, status: conflicts.length ? "conflict" : "synced", synced_at: Date.now(), result: { conflicts, id: (r.member && r.member.id) || r.id || null, replayed: false } }, null);
          done++;
        } catch (e) {
          if (e.network) { await putOp({ ...o, status: "pending" }, null); break; }
          if (e.status === 401) { await putOp({ ...o, status: "pending" }, null); break; }
          await putOp({ ...o, status: "failed", error: e.message, code: e.data && e.data.code, status_code: e.status, failed_at: Date.now() }, null);
        }
        bump();
      }
      if (done) { toast(`تمت مزامنة ${done} عملية مع الخادم`, "ok", 4500); await D.prefetch(true); }
    } finally { syncing = false; bump(); }
    return { done };
  };
  D.retry = async (id) => { const o = await wrap((await st("ops")).get(id)); if (o && (o.status === "failed" || o.status === "conflict")) { await putOp({ ...o, status: "pending", error: undefined }, null); bump(); D.sync(); } };
  D.force = async (id) => { const o = await wrap((await st("ops")).get(id)); if (!o) return; const p = await openOp(o); p.fields.force = "1"; await putOp({ ...o, status: "pending", error: undefined }, { fields: p.fields, photo: p.photo, base: p.base, label: p.label, path: p.path, method: p.method }); bump(); D.sync(); };
  D.discard = async (id) => { const o = await wrap((await st("ops")).get(id)); if (o && o.status !== "synced") { await putOp({ ...o, status: "discarded" }, null); bump(); } };
  D.list = async () => { const out = []; for (const o of (await myOps()).sort((a, b) => b.created - a.created)) { try { const p = await openOp(o); out.push({ ...o, label: p.label, fields: p.fields, base: p.base }); } catch { out.push({ ...o, label: "(تعذّر فك التشفير)" }); } } return out; };
  D.wipe = async () => { for (const n of ["cache", "ops"]) await wrap((await st(n, "readwrite")).clear()); try { const ks = await caches.keys(); await Promise.all(ks.filter((k) => k.startsWith("deir-photos")).map((k) => caches.delete(k))); } catch { /* */ } bump(); };

  // ---------- التحميل المسبق لحفظ نسخة محلية
  let lastPre = 0, pre = false;
  const get = async (p) => { try { const r = await raw(p); await cPut(p, r); return r; } catch { return null; } };
  const pool = async (items, n, fn) => { let i = 0; await Promise.all(Array.from({ length: Math.min(n, items.length) }, async () => { while (i < items.length) await fn(items[i++]); })); };
  const PRE_TTL = 10 * 60e3;
  D.prefetch = async (force = false) => {
    if (pre || !D.supported || !App.state.user || App.state.offline || !navigator.onLine) return;
    if (!force && Date.now() - lastPre < PRE_TTL) return;
    // وقت آخر تحميل محفوظ على الجهاز: لا نعيد تنزيل كل شيء عند كل فتح للتطبيق (كانت ~٣٠ طلباً و~١ م.ب عند كل فتح)
    if (!force) { const at = await cGet("prefetch_at"); if (at && Date.now() - at < PRE_TTL && (await cGet("members_all"))) { lastPre = at; return; } }
    pre = true;
    try {
      const u = App.state.user;
      // ١) الأعضاء أولاً (الأهم دون إنترنت) — صفحات متوازية بعد الأولى
      let all = [], ok = true;
      try {
        const first = await raw("/members?status=all&per=100&page=1"); all = first.items.slice();
        const pages = Math.ceil(first.total / 100), rest = Array.from({ length: Math.max(0, pages - 1) }, (_, i) => i + 2), got = {};
        await pool(rest, 3, async (pg) => { got[pg] = (await raw(`/members?status=all&per=100&page=${pg}`)).items; });
        for (const pg of rest) all = all.concat(got[pg] || []);
        if (all.length < first.total) ok = false;
      } catch { ok = false; }
      if (ok) await cPut("members_all", all);
      // ٢) بقية البيانات المرجعية بتوازٍ محدود (٣ طلبات معاً) بدل طلب واحد بعد الآخر
      const base = ["/lines", "/events", "/stats", "/reports/summary"];
      if (u.role !== "line_supervisor") base.push("/supervisors", "/org", "/wa/announcements");
      if (u.role === "abbot") base.push("/permissions", "/permissions/log", "/audit?page=1&q=&action=");
      const res = {}; await pool(base, 3, async (p) => { res[p] = await get(p); });
      const jobs = [];
      for (const e of ((res["/events"] || {}).events || [])) jobs.push("/reports/event/" + e.id);
      for (const l of ((res["/lines"] || {}).lines || [])) jobs.push("/reports/line/" + l.id);
      await pool(jobs, 3, get);
      if (ok) {
        const act = all.filter((m) => m.active), cards = {}; let meta = null, cok = true;
        const chunks = []; for (let i = 0; i < act.length; i += 100) chunks.push(act.slice(i, i + 100));
        await pool(chunks, 2, async (ch) => {
          try { const r = await raw(`/cards?prefetch=1&ids=${ch.map((m) => m.id).join(",")}`); meta = { monastery_name: r.monastery_name, logo_v: r.logo_v }; r.cards.forEach((c) => (cards[c.id] = c)); } catch (e) { if (e.status !== 403) cok = false; }
        });
        if (Object.keys(cards).length && cok) { await cPut("cards_all", cards); await cPut("cards_meta", meta); }
        // الصور: فقط غير المحفوظة بعد (عنوانها يحمل رقم نسخة فلا حاجة لإعادة جلب المحفوظ)
        let pc = null; try { pc = await caches.open("deir-photos-v1"); } catch { /* */ }
        const pics = []; for (const m of all.filter((x) => x.has_photo)) { const url = App.memberPhoto(m); if (!pc || !(await pc.match(url))) pics.push(url); }
        await pool(pics, 4, async (url) => { try { await fetch(url, { credentials: "same-origin" }); } catch { /* */ } });
      }
      lastPre = Date.now(); await cPut("prefetch_at", lastPre); document.dispatchEvent(new Event("data:change"));
    } finally { pre = false; }
  };
  D.age = () => lastPre;
  // تحديث خفيف (الأعضاء والخطوط فقط) بعد كل عملية ناجحة حتى لا تتأخر النسخة المحلية
  // بعد كتابة ناجحة: نحدّث النسخة المحلية بالعنصر المتغيّر وحده (بدل إعادة تنزيل كل الأعضاء بعد كل حفظ)
  D.afterWrite = async (q, path, r) => {
    try {
      if (q.kind === "member.create" && r && r.member) { const ds = (await cGet("members_all")) || null; if (ds) { ds.push(r.member); await cPut("members_all", ds); } }
      else if (q.kind === "member.update" || q.kind === "member.active") {
        const g = await raw("/members/" + q.id), ds = await cGet("members_all");
        if (ds && g && g.member) { const i = ds.findIndex((x) => x.id === q.id); if (i >= 0) ds[i] = g.member; else ds.push(g.member); await cPut("members_all", ds); }
      } else if (q.kind.startsWith("line.")) await get("/lines");
      if (q.kind.startsWith("member.")) await get("/lines");   // أعداد الأعضاء في الخطوط
      document.dispatchEvent(new Event("data:change"));
    } catch { D.refreshMembers(); }
  };
  D.refreshMembers = async () => {
    try {
      await get("/lines"); let page = 1, all = [];
      for (;;) { const r = await raw(`/members?status=all&per=100&page=${page}`); all = all.concat(r.items); if (all.length >= r.total || !r.items.length) break; page++; }
      await cPut("members_all", all); document.dispatchEvent(new Event("data:change"));
    } catch { /* */ }
  };

  // ---------- مشغّلات تلقائية
  const tick = () => { if (App.state.user && !App.state.offline && navigator.onLine) { D.sync().then(() => D.prefetch()); } };
  setInterval(tick, 20000);
  window.addEventListener("online", () => setTimeout(tick, 1500));
  document.addEventListener("app:online", () => setTimeout(tick, 1000));
  // ---------- صفحة حالة المزامنة
  const KIND = { "member.create": "إضافة عضو", "member.update": "تعديل عضو", "member.active": "تفعيل/تعطيل عضو", "line.create": "إضافة خط", "line.update": "تعديل خط" };
  const ST = { pending: ["بانتظار الإرسال", "warn"], syncing: ["جارٍ الإرسال", "warn"], synced: ["تمت المزامنة", "ok"], failed: ["فشلت", "err"], conflict: ["تمت مع تعارض يحتاج مراجعة", "err"], discarded: ["مُلغاة", "gray"] };
  const FL = { full_name: "الاسم", region: "المنطقة", age: "العمر", line_id: "الخط", name: "اسم الخط", supervisor_id: "المشرف" };
  App.route("/sync", async (view) => {
    const { html, $, $$, icon, busy, confirm } = App;
    App.setTitle("حالة المزامنة");
    async function draw() {
      const ops = await D.list(), att = App.off && App.off.counts ? await App.off.counts() : { pending: 0, review: 0 };
      const n = (s) => ops.filter((o) => o.status === s).length, age = D.age();
      view.innerHTML = html`<div class="page-head"><div><h1>حالة المزامنة</h1><p>${App.state.offline || !navigator.onLine ? "أنت تعمل دون إنترنت" : "متصل"} • آخر تحديث للنسخة المحلية: ${age ? App.fmtTime(new Date(age).toISOString()) : "—"}</p></div>
        <div class="row"><button class="btn" id="sn" ${App.state.offline ? "disabled" : ""}>${icon("refresh")} مزامنة الآن</button><button class="btn ghost" id="pf" ${App.state.offline ? "disabled" : ""}>تحديث النسخة المحلية</button></div></div>
        ${App.state.noOfflineProfile ? html`<div class="alert warn">الدخول دون إنترنت غير مفعّل بعد على هذا الجهاز: سجّل الخروج ثم سجّل الدخول مرة واحدة وأنت متصل بالإنترنت.</div>` : ""}
        <div class="stat-grid"><div class="card"><b>${n("pending") + n("syncing")}</b><br><span class="muted small">عمليات بانتظار الإرسال</span></div>
          <div class="card"><b>${att.pending || 0}</b><br><span class="muted small">عمليات حضور بانتظار الإرسال</span></div>
          <div class="card"><b>${n("failed")}</b><br><span class="muted small">فشلت</span></div><div class="card"><b>${n("conflict") + (att.review || 0)}</b><br><span class="muted small">تحتاج مراجعة</span></div></div>
        <div class="card" style="margin-top:1rem"><div class="card-head"><h3>العمليات المحلية</h3></div>
        ${ops.length ? ops.map((o) => html`<div class="wa-row"><div class="grow"><b>${o.label || KIND[o.kind]}</b> <span class="muted small">${App.fmtTime(new Date(o.created).toISOString())}</span>
          <div><span class="badge ${(ST[o.status] || ["", ""])[1]}">${(ST[o.status] || [o.status === "discarded" ? "مُلغاة" : String(o.status), ""])[0]}</span> ${o.error ? html`<span class="small" style="color:var(--danger)">${o.error}</span>` : ""}</div>
          ${(o.result && o.result.conflicts || []).map((c) => html`<div class="small">تعارض في «${FL[c.field] || c.field}»: قيمتك المحلية <b>${c.mine}</b> لم تُطبَّق لأن الخادم عُدِّل إلى <b>${c.theirs}</b>. القيمة محفوظة في سجل العمليات للمراجعة.</div>`)}</div>
          <div class="row" style="gap:.35rem">${o.status === "failed" && o.code === "duplicate" ? html`<button class="btn sm" data-force="${o.op_id}">إرسال رغم التشابه</button>` : ""}
            ${o.status === "failed" ? html`<button class="btn sm ghost" data-retry="${o.op_id}">إعادة المحاولة</button>` : ""}
            ${["failed", "conflict", "pending"].includes(o.status) ? html`<button class="btn sm ghost" data-drop="${o.op_id}">تجاهل</button>` : ""}</div></div>`) : html`<div class="empty"><p>لا توجد عمليات محلية</p></div>`}</div>
        <p class="muted small" style="margin-top:1rem">العمليات الحساسة (الصلاحيات، الحسابات، الحذف، الاعتماد…) لا تُحفظ محلياً ولا تُنفَّذ إلا متصلاً. كل عملية تُراجَع صلاحياتها في الخادم عند الإرسال.</p>`.s;
      $("#sn").onclick = (e) => busy(e.currentTarget, async () => { await D.sync(); if (App.off && App.off.sync) await App.off.sync({ quiet: false }); await draw(); });
      $("#pf").onclick = (e) => busy(e.currentTarget, async () => { await D.prefetch(true); toast("تم تحديث النسخة المحلية"); await draw(); });
      $$("[data-retry]").forEach((b) => (b.onclick = async () => { await D.retry(b.dataset.retry); await draw(); }));
      $$("[data-force]").forEach((b) => (b.onclick = async () => { await D.force(b.dataset.force); await draw(); }));
      $$("[data-drop]").forEach((b) => (b.onclick = async () => { if (await confirm("تجاهل هذه العملية؟ لن تُرسَل إلى الخادم.", { okText: "تجاهل", danger: true })) { await D.discard(b.dataset.drop); await draw(); } }));
    }
    const h = () => draw(); document.addEventListener("data:change", h);
    await draw();
    return () => document.removeEventListener("data:change", h);
  });
})();
