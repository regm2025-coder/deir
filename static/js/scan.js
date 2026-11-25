/* نظام الدير — شاشة مسح بطاقات الحضور (كاميرا QR) مع إدخال يدوي وطابور عند انقطاع الإنترنت */
(() => {
  "use strict";
  const { html, $, icon, api, toast, busy } = App;
  const EKEY = "deir_scan_event";
  const newOp = () => (crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(16) + "-" + Math.random().toString(16).slice(2) + "-" + Math.random().toString(16).slice(2));
  // الطابور والمزامنة في offline.js (IndexedDB). لا يُعلَن نجاح المزامنة إلا بعد ردّ الخادم.

  App.route("/scan", async (view) => {
    App.setTitle("مسح الحضور");
    const events = await App.events(true);
    if (!events.length) { App.noEvents(view, "مسح الحضور"); return; }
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
          <section id="qinfo" class="card" hidden></section>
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
    const queueInfo = () => App.off.renderPanel($("#qinfo")).catch(() => {});
    document.addEventListener("off:change", queueInfo);

    // ---------- التسجيل
    async function record(code, method) {
      if (busyScan) return; busyScan = true;
      const op = newOp();
      try {
        if (!App.state.offline) {
          try {
            const r = await api("/attendance/scan", { method: "POST", body: { event_id: eventId, code, method, op_id: op, device_id: await App.off.deviceId() } });
            if (r.status === "ok") { showResult("ok", r, "تم تسجيل الحضور"); beep("ok"); pushRecent("ok", r.member.full_name); }
            else { showResult("dup", r, "سبق تسجيل الحضور"); beep("dup"); pushRecent("dup", r.member.full_name); }
            return;
          } catch (e) {
            if (!e.network) { showResult("err", null, e.message); beep("err"); pushRecent("err", e.message); return; }
            App.off.markNetworkFailure(); // انقطع الاتصال: نحفظ العملية محلياً بنفس المعرّف (فلا تتكرر إن كان الطلب قد وصل)
          }
        }
        const r = await App.off.enqueue({ event_id: eventId, method, code, op_id: op });
        if (r.reject) { showResult("err", null, r.msg); beep("err"); pushRecent("err", r.msg); return; }
        const it = r.item, nm = it.name || (method === "manual" ? "رقم " + it.member_no : "بطاقة رقم " + it.member_no);
        resultEl.className = "result dup";
        if (r.dup) {
          resultEl.innerHTML = html`<div class="big">${icon("alert")} مسجّل على هذا الجهاز</div><p><b>${nm}</b> سبق مسحه لهذه المناسبة على هذا الجهاز (${{ pending: "بانتظار المزامنة", synced: "تمت مزامنته", review: "يحتاج مراجعة" }[it.status]}).</p>`.s;
          beep("dup"); pushRecent("dup", nm); return;
        }
        resultEl.innerHTML = html`<div class="big">${icon("alert")} حُفظ على الجهاز — لم يُرسل بعد</div>
          <p><b>${nm}</b>${it.region ? html` — ${it.region}` : ""}</p><p class="small">المناسبة: ${it.event_name}. سيُرسل تلقائياً عند عودة الإنترنت، ولا يُعدّ مسجّلاً في الخادم قبل تأكيده.</p>`.s;
        beep("dup"); pushRecent("q", nm);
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

    queueInfo();
    if (!App.state.offline) App.off.sync({ quiet: false });
    return () => { stop(); document.removeEventListener("off:change", queueInfo); };
  });

  // مزامنة عند فتح التطبيق
  App.flushScanQueue = () => App.off.sync();
})();
