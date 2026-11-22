/* نظام الدير — شاشة مسح بطاقات الحضور (كاميرا QR) مع إدخال يدوي وطابور عند انقطاع الإنترنت */
(() => {
  "use strict";
  const { html, $, icon, api, toast, busy } = App;
  const QKEY = "deir_scan_queue", EKEY = "deir_scan_event", RKEY = "deir_scan_rejected";
  const readJ = (k) => { try { return JSON.parse(localStorage.getItem(k) || "[]"); } catch { return []; } };
  const writeJ = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* */ } };
  const readQ = () => readJ(QKEY), writeQ = (q) => writeJ(QKEY, q);
  const uid = () => (App.state.user ? App.state.user.id : null);
  // طابور هذا المستخدم فقط: لا تُنسب عمليات مشرف إلى مشرف آخر يستخدم الجوال نفسه
  const mine = () => readQ().filter((it) => it.uid === uid());
  const newOp = () => (crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(16) + "-" + Math.random().toString(16).slice(2) + "-" + Math.random().toString(16).slice(2));
  let flushing = false;

  // إرسال العمليات المحفوظة عند عودة الاتصال. كل عملية بمعرّف فريد فلا تتكرر حتى لو أُعيد إرسالها،
  // والخادم يحتفظ بأقدم وقت مسح عند تعدد الجوالات.
  async function flushQueue(onDone) {
    if (flushing || !App.state.user) return;
    flushing = true;
    try {
      let sent = 0, dup = 0, rejected = 0;
      for (;;) {
        const it = mine()[0];
        if (!it) break;
        const drop = () => writeQ(readQ().filter((x) => x.op_id !== it.op_id));
        try {
          const r = await api("/attendance/scan", { method: "POST", body: { event_id: it.event_id, code: it.code, method: it.method, offline_ts: it.ts, op_id: it.op_id } });
          r.status === "duplicate" ? dup++ : sent++;
          drop();
        } catch (e) {
          if (e.network || e.status === 401 || e.status === 403 || e.status === 429) break; // نحاول لاحقاً
          rejected++;
          writeJ(RKEY, [...readJ(RKEY), { code: it.method === "manual" ? it.code : "بطاقة QR", ev: it.event_id, at: it.ts, msg: e.message }].slice(-30));
          drop();
        }
      }
      if (sent + dup + rejected) toast(`تمت مزامنة الحضور المحفوظ: ${sent} جديد، ${dup} مسجّل سابقاً${rejected ? "، " + rejected + " مرفوض" : ""}`, rejected ? "warn" : "ok", 6000);
      onDone && onDone();
    } finally { flushing = false; }
  }
  document.addEventListener("app:online", () => flushQueue(() => document.dispatchEvent(new Event("scan:queue"))));

  App.route("/scan", async (view) => {
    App.setTitle("مسح الحضور");
    const events = await App.events(true);
    const saved = Number(localStorage.getItem(EKEY));
    let eventId = events.find((e) => e.id === saved) ? saved : (events.find((e) => e.is_open) || events[0]).id;
    const recent = [];
    let stream = null, running = false, busyScan = false, last = { code: "", at: 0 }, audio = null, detector = null, canvas = null, ctx = null, timer = null;

    view.innerHTML = html`<div class="page-head"><div><h1>مسح بطاقات الحضور</h1><p>اختر المناسبة ثم وجّه الكاميرا إلى رمز QR في البطاقة</p></div></div>
      <div class="scan-layout"><div class="stack">
        <section class="card"><div class="field"><label for="ev">المناسبة</label><select id="ev" class="select">${events.map((e) => html`<option value="${e.id}" ${e.id === eventId ? "selected" : ""}>${e.name}${e.is_open ? "" : " (مغلقة)"}</option>`)}</select></div>
          <div class="cam" style="margin-top:1rem" id="cam"><video id="vid" playsinline muted hidden></video><div class="frame" id="frm" hidden></div>
            <div class="ph" id="ph">${icon("camera")}<p>الكاميرا متوقفة</p><p class="small">اضغط «تشغيل الكاميرا» وامنح المتصفح الإذن</p></div></div>
          <div class="row" style="margin-top:1rem"><button class="btn lg grow" id="go">${icon("camera")} تشغيل الكاميرا</button><button class="btn ghost lg" id="stop" hidden>إيقاف</button></div>
          <div id="camerr" class="alert" style="margin-top:.8rem" hidden></div></section>
        <section class="card"><h3 style="margin-bottom:.6rem">إدخال يدوي (عند تعطل الكاميرا)</h3>
          <form id="mf" class="row" style="flex-wrap:nowrap"><input id="mi" class="input" inputmode="search" placeholder="رقم العضوية أو الاسم" autocomplete="off" aria-label="رقم العضوية أو الاسم"><button class="btn" type="submit">تسجيل</button></form>
          <div id="sug" class="suggest" hidden></div><p class="hint" style="margin-top:.4rem">يُسجَّل اسمك كمسؤول عن العملية.</p></section></div>
        <div class="stack"><div id="result" class="result" aria-live="polite"><p class="muted center" style="padding-top:2.2rem">${icon("scan")}<br>بانتظار مسح بطاقة…</p></div>
          <div id="qinfo" class="alert" hidden></div>
          <section class="card"><h3 style="margin-bottom:.5rem">آخر العمليات في هذه الجلسة</h3><ul class="recent" id="recent"><li class="muted">لا توجد عمليات بعد</li></ul></section></div></div>`.s;

    const sel = $("#ev"), resultEl = $("#result");
    sel.onchange = () => { eventId = Number(sel.value); localStorage.setItem(EKEY, eventId); last = { code: "", at: 0 }; };

    // ---------- أصوات
    function beep(kind) {
      try {
        audio = audio || new (window.AudioContext || window.webkitAudioContext)();
        const seq = { ok: [[880, 0.12]], dup: [[520, 0.12], [520, 0.12]], err: [[220, 0.35]] }[kind];
        let t = audio.currentTime;
        seq.forEach(([f, d]) => { const o = audio.createOscillator(), g = audio.createGain(); o.frequency.value = f; g.gain.value = 0.18; o.connect(g); g.connect(audio.destination); o.start(t); o.stop(t + d); t += d + 0.07; });
      } catch { /* */ }
      if (navigator.vibrate) navigator.vibrate(kind === "ok" ? 80 : [80, 60, 80]);
    }

    function showResult(kind, r, text) {
      const p = r && r.member;
      resultEl.className = "result " + kind;
      resultEl.innerHTML = html`<div class="big">${icon(kind === "ok" ? "check" : kind === "dup" ? "alert" : "x")} ${text}</div>
        ${p ? html`<div class="person">${p.photo ? html`<img src="${p.photo}" alt="">` : html`<span class="avatar">${App.initials(p.full_name)}</span>`}
          <div><b>${p.full_name}</b><div>المنطقة: ${p.region}</div><div>الخط: ${p.line_name}</div><div class="muted small">رقم العضوية: <span class="num">${p.member_no}</span></div>
          <div class="small" style="margin-top:.3rem">${r.event ? r.event.name : ""}</div>
          ${kind === "dup" ? html`<div class="small" style="margin-top:.3rem"><b>سُجّل في ${App.fmtTime(r.first.at)} بواسطة ${r.first.by}</b></div>`
            : html`<div class="small muted" style="margin-top:.3rem">${App.fmtTime(r.first.at)} — بواسطة ${r.first.by}</div>`}</div></div>` : ""}`.s;
    }
    function pushRecent(kind, name) {
      recent.unshift({ kind, name, at: new Date().toISOString() }); recent.length = Math.min(recent.length, 12);
      $("#recent").innerHTML = recent.map((x) => `<li><span>${App.esc(x.name)}</span><span class="${x.kind === "ok" ? "pill-ok" : ""}">${{ ok: "حاضر", dup: "مكرر", err: "خطأ", q: "محفوظ" }[x.kind]} · ${App.esc(App.fmtTime(x.at))}</span></li>`).join("");
    }
    function queueInfo() {
      const n = mine().length, rej = readJ(RKEY), el = $("#qinfo"); if (!el) return;
      el.hidden = !n && !rej.length;
      el.innerHTML = (n ? `${n} عملية حضور محفوظة على هذا الجهاز بانتظار الاتصال. <button class="btn sm" id="sync">مزامنة الآن</button>` : "")
        + (rej.length ? `<div style="margin-top:.4rem"><b>${rej.length} عملية محفوظة رُفضت عند المزامنة:</b><ul style="margin:.3rem 0">${rej.slice(-5).map((x) => `<li>${App.esc(x.code)} — ${App.esc(x.msg)}</li>`).join("")}</ul><button class="btn sm ghost" id="clr">إخفاء</button></div>` : "");
      const b = $("#sync"); if (b) b.onclick = () => busy(b, () => flushQueue(queueInfo));
      const c = $("#clr"); if (c) c.onclick = () => { writeJ(RKEY, []); queueInfo(); };
    }
    document.addEventListener("scan:queue", queueInfo);

    // ---------- التسجيل
    async function record(code, method) {
      if (busyScan) return; busyScan = true;
      const op = newOp();
      try {
        const r = await api("/attendance/scan", { method: "POST", body: { event_id: eventId, code, method, op_id: op } });
        if (r.status === "ok") { showResult("ok", r, "تم تسجيل الحضور"); beep("ok"); pushRecent("ok", r.member.full_name); }
        else { showResult("dup", r, "سبق تسجيل الحضور"); beep("dup"); pushRecent("dup", r.member.full_name); }
      } catch (e) {
        if (e.network) {
          // نفس البطاقة في نفس المناسبة محفوظة سابقاً على هذا الجهاز: لا نكررها
          const q = readQ();
          if (!q.some((x) => x.uid === uid() && x.event_id === eventId && x.code === code)) { q.push({ op_id: op, uid: uid(), event_id: eventId, code, method, ts: Date.now() }); writeQ(q); }
          queueInfo();
          resultEl.className = "result dup"; resultEl.innerHTML = html`<div class="big">${icon("alert")} لا يوجد اتصال</div><p>حُفظ الحضور على هذا الجهاز وسيُرسل تلقائياً عند عودة الاتصال.</p>`.s;
          beep("dup"); pushRecent("q", method === "manual" ? "رقم " + code : "بطاقة QR");
        } else { showResult("err", null, e.message); beep("err"); pushRecent("err", e.message); }
      } finally { busyScan = false; }
    }

    // ---------- الكاميرا
    async function start() {
      const err = $("#camerr"); err.hidden = true;
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        err.textContent = "هذا المتصفح أو الاتصال لا يسمح بالكاميرا. افتح التطبيق عبر HTTPS (أو localhost) واستخدم الإدخال اليدوي مؤقتاً."; err.hidden = false; return;
      }
      try {
        audio = audio || new (window.AudioContext || window.webkitAudioContext)();
        stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } }, audio: false });
      } catch (e) {
        err.textContent = e.name === "NotAllowedError" ? "تم رفض إذن الكاميرا. فعّله من إعدادات المتصفح ثم أعد المحاولة، أو استخدم الإدخال اليدوي." : "تعذّر تشغيل الكاميرا (" + (e.name || "خطأ") + "). استخدم الإدخال اليدوي.";
        err.hidden = false; return;
      }
      const v = $("#vid"); v.srcObject = stream; await v.play().catch(() => {});
      v.hidden = false; $("#frm").hidden = false; $("#ph").hidden = true; $("#go").hidden = true; $("#stop").hidden = false;
      if ("BarcodeDetector" in window) { try { detector = new BarcodeDetector({ formats: ["qr_code"] }); } catch { detector = null; } }
      if (!detector) { try { await App.loadScript("/static/vendor/jsQR.js"); } catch { err.textContent = "تعذّر تحميل قارئ QR."; err.hidden = false; } }
      canvas = document.createElement("canvas"); ctx = canvas.getContext("2d", { willReadFrequently: true });
      running = true; tick();
    }
    function stop() {
      running = false; clearTimeout(timer);
      if (stream) stream.getTracks().forEach((t) => t.stop()); stream = null;
      const v = $("#vid"); if (v) { v.srcObject = null; v.hidden = true; }
      const f = $("#frm"), ph = $("#ph"), go = $("#go"), st = $("#stop");
      if (f) { f.hidden = true; ph.hidden = false; go.hidden = false; st.hidden = true; }
    }
    async function tick() {
      if (!running) return;
      const v = $("#vid");
      try {
        if (v && v.readyState >= 2 && !busyScan) {
          let code = "";
          if (detector) { const r = await detector.detect(v); if (r.length) code = r[0].rawValue; }
          else if (window.jsQR) {
            const sc = Math.min(1, 640 / v.videoWidth); canvas.width = Math.round(v.videoWidth * sc); canvas.height = Math.round(v.videoHeight * sc);
            ctx.drawImage(v, 0, 0, canvas.width, canvas.height);
            const im = ctx.getImageData(0, 0, canvas.width, canvas.height), r = jsQR(im.data, im.width, im.height, { inversionAttempts: "attemptBoth" });
            if (r) code = r.data;
          }
          if (code) onCode(code);
        }
      } catch { /* إطار فاشل */ }
      timer = setTimeout(tick, 110);
    }
    function onCode(code) {
      const now = Date.now();
      if (code === last.code && now - last.at < 4000) return;
      last = { code, at: now };
      if (!/^DEIR1\.\d+\.[A-Za-z0-9_-]+$/.test(code)) { showResult("err", null, "هذا الرمز ليس بطاقة عضوية"); beep("err"); return; }
      record(code, "qr");
    }
    $("#go").onclick = start; $("#stop").onclick = stop;

    // ---------- يدوي
    const mi = $("#mi"), sug = $("#sug");
    $("#mf").onsubmit = (e) => {
      e.preventDefault();
      const t = mi.value.trim().replace(/[٠-٩]/g, (d) => "٠١٢٣٤٥٦٧٨٩".indexOf(d));
      if (!/^\d{3,12}$/.test(t)) return toast("اكتب رقم العضوية، أو ابحث بالاسم واختر من القائمة", "warn");
      busy(e.submitter, async () => { await record(t, "manual"); mi.value = ""; sug.hidden = true; });
    };
    mi.oninput = App.debounce(async () => {
      const t = mi.value.trim();
      if (t.length < 2 || /^[\d٠-٩]+$/.test(t)) { sug.hidden = true; return; }
      try {
        const r = await api("/members?per=8&q=" + encodeURIComponent(t));
        sug.hidden = !r.items.length;
        sug.innerHTML = r.items.map((m) => `<button type="button" data-no="${m.member_no}"><span><b>${App.esc(m.full_name)}</b><br><span class="small muted">${App.esc(m.line_name)} · ${App.esc(m.region)}</span></span><span class="num">${m.member_no}</span></button>`).join("");
        sug.querySelectorAll("button").forEach((b) => (b.onclick = async () => { await record(b.dataset.no, "manual"); mi.value = ""; sug.hidden = true; }));
      } catch { sug.hidden = true; }
    }, 250);

    queueInfo(); flushQueue(queueInfo);
    const qt = setInterval(() => { if (navigator.onLine && mine().length) flushQueue(queueInfo); }, 20000);
    return () => { stop(); clearInterval(qt); document.removeEventListener("scan:queue", queueInfo); };
  });

  // مزامنة عند فتح التطبيق
  App.flushScanQueue = () => flushQueue();
})();
