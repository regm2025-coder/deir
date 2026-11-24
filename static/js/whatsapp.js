/* نظام الدير — تنبيهات واتساب: إعلانات المناسبات، موافقة المستفيدين، ومتابعة من أُبلغ.
   الإرسال يدوي عبر تطبيق WhatsApp Business على جوال المسؤول (رابط wa.me). لا API ولا إرسال تلقائي، ولا يُسجَّل «أُرسل» إلا بتأكيد يدوي. */
(() => {
  "use strict";
  const { html, $, $$, icon, api, toast, busy, modal, esc } = App;
  const fv = (fd, k) => String(fd.get(k) || "").trim();
  const ST_CLS = { pending: "gray", opened: "warn", sent: "ok", failed: "err", skipped: "gray" };
  const compose = (t, d, tm, loc, rem) => ["السلام عليكم ورحمة الله وبركاته", rem ? "{الاسم}، نذكّركم بموعد «" + t + "»" : "{الاسم}، نخبركم بـ «" + t + "»", d && "📅 التاريخ: " + d, tm && "🕐 الوقت: " + tm, loc && "📍 الموقع: " + loc,
    "نسأل الله لكم التوفيق. (للتوقف عن استقبال التنبيهات أخبروا مشرف خطكم)"].filter(Boolean).join("\n");

  App.route("/whatsapp", async (view, q) => {
    App.setTitle("تنبيهات واتساب");
    if (q.id) return detail(view, Number(q.id));
    const tab = q.tab === "members" ? "members" : "ann";
    view.innerHTML = html`<div class="page-head"><div><h1>تنبيهات واتساب</h1><p>إعلانات المناسبات للمستفيدين الموافقين فقط، وتُرسل يدوياً عبر WhatsApp Business.</p></div></div>
      <div class="tabs"><a class="tab ${tab === "ann" ? "active" : ""}" href="#/whatsapp">الإعلانات</a><a class="tab ${tab === "members" ? "active" : ""}" href="#/whatsapp?tab=members">أرقام وموافقات المستفيدين</a></div>
      <div id="wa-body"><div class="loading"><span class="spinner"></span></div></div>`.s;
    return tab === "ann" ? annList($("#wa-body")) : memberList($("#wa-body"));
  }, { perm: [["whatsapp", "view"]] });

  async function annList(box) {
    const d = await api("/wa/announcements");
    const evs = d.can_create ? await App.events().catch(() => []) : [];
    box.innerHTML = html`${d.can_create ? html`<div class="row" style="margin-bottom:1rem"><button class="btn" id="newann">${icon("plus")} إعلان جديد</button></div>
      <div class="card" style="margin-bottom:1rem"><div class="card-head"><h3>تذكير بمواعيد المناسبات</h3></div><p class="muted small">اضغط مناسبة لتجهيز رسالة تذكير لها (للموافقين فقط، أو لخط معيّن)، ثم أرسلها يدوياً.</p>
        <div class="row" style="flex-wrap:wrap;gap:.5rem">${evs.map((e) => html`<button class="chip-btn" data-rem="${e.id}">${e.name}${e.event_date ? " • " + String(e.event_date).slice(0, 10) : ""}</button>`)}</div></div>` : ""}
      <div class="card"><div class="card-head"><h3>سجل الإعلانات</h3></div>
      ${d.items.length ? html`<div class="table-wrap"><table class="table stack-m"><thead><tr><th>المناسبة</th><th>التاريخ والوقت</th><th>الإبلاغ</th><th></th></tr></thead><tbody>
        ${d.items.map((a) => html`<tr><td data-l="المناسبة"><b>${a.title}</b><div class="small muted">${a.location || ""}</div></td>
          <td data-l="الموعد">${a.event_date || "—"} ${a.event_time || ""}</td>
          <td data-l="الإبلاغ"><span class="badge ok">${a.counts.sent} أُكِّد</span> <span class="badge warn">${a.counts.opened} بانتظار التأكيد</span> <span class="badge gray">${a.counts.pending} لم يُبلَّغ</span></td>
          <td><a class="btn sm ghost" href="#/whatsapp?id=${a.id}">فتح</a></td></tr>`)}</tbody></table></div>` : html`<div class="empty"><p>لا توجد إعلانات سابقة</p></div>`}</div>`.s;
    const b = $("#newann"); if (b) b.onclick = () => annModal();
    $$("[data-rem]").forEach((x) => (x.onclick = () => annModal(evs.find((e) => e.id == x.dataset.rem))));
  }

  async function annModal(pre) {
    const events = await App.events(), lines = App.state.user.role === "line_supervisor" ? [] : await App.lines();
    const m = modal({
      title: "إعلان مناسبة جديد",
      body: html`<form id="af" class="form-grid">
        <div class="field full"><label>المناسبة (اختياري: يملأ الاسم والتاريخ)</label><select class="select" name="event_id"><option value="">— مناسبة أخرى —</option>${events.map((e) => html`<option value="${e.id}" data-n="${e.name}" data-d="${e.event_date || ""}">${e.name}</option>`)}</select></div>
        ${lines.length ? html`<div class="field full"><label>المستفيدون</label><select class="select" name="line_id"><option value="">كل الموافقين في جميع الخطوط</option>${lines.map((l) => html`<option value="${l.id}">الموافقون في خط: ${l.name}</option>`)}</select></div>` : ""}
        <div class="field full"><label>اسم المناسبة</label><input class="input" name="title" required></div>
        <div class="field"><label>التاريخ</label><input class="input" type="date" name="event_date"></div>
        <div class="field"><label>الوقت</label><input class="input" type="time" name="event_time"></div>
        <div class="field full"><label>الموقع</label><input class="input" name="location"></div>
        <div class="field full"><label>نص الرسالة (<code>{الاسم}</code> يُستبدل باسم المستفيد الأول)</label><textarea class="input" name="message" rows="7"></textarea></div>
        <div class="field"><label>أقصى حجم للمجموعة</label><input class="input" type="number" name="group_size" min="5" max="256" value="40"></div>
        <div class="full"><p class="muted small">يُنشأ الإعلان لمن وافق على التنبيهات فقط. لا يُرسل شيء تلقائياً: ستفتح واتساب لكل مستفيد وترسل بنفسك ثم تؤكد.</p><div id="msg" class="alert err" hidden></div></div></form>`,
      foot: html`<button class="btn" id="save">إنشاء الإعلان</button><button class="btn ghost" data-close>إلغاء</button>`,
    });
    const f = $("#af", m.el); let edited = false;
    const refresh = () => { if (!edited) f.message.value = compose(f.title.value, f.event_date.value, f.event_time.value, f.location.value, !!pre); };
    if (pre) { f.event_id.value = String(pre.id); f.title.value = "تذكير: " + pre.name; if (pre.event_date) f.event_date.value = String(pre.event_date).slice(0, 10); }
    f.message.addEventListener("input", () => (edited = true));
    ["title", "event_date", "event_time", "location"].forEach((k) => f[k].addEventListener("input", refresh));
    f.event_id.addEventListener("change", () => { const o = f.event_id.selectedOptions[0]; if (o && o.dataset.n) { f.title.value = o.dataset.n; if (o.dataset.d) f.event_date.value = o.dataset.d.slice(0, 10); } refresh(); });
    refresh();
    $("#save", m.el).onclick = (e) => busy(e.currentTarget, async () => {
      const fd = new FormData(f), msg = $("#msg", m.el); msg.hidden = true;
      try {
        const r = await api("/wa/announcements", { method: "POST", body: { event_id: fd.get("event_id") || null, line_id: fd.get("line_id") || null, title: fv(fd, "title"), event_date: fv(fd, "event_date"), event_time: fv(fd, "event_time"), location: fv(fd, "location"), message: String(fd.get("message") || "").trim(), group_size: Number(fd.get("group_size")) } });
        m.close(); toast(`تم الإنشاء: ${r.recipients} مستفيد موافق`); location.hash = "#/whatsapp?id=" + r.id;
      } catch (err) { msg.textContent = err.message; msg.hidden = false; }
    });
  }

  async function detail(view, id) {
    let filter = "all", d;
    async function load() { d = await api("/wa/announcements/" + id); draw(); }
    function draw() {
      const a = d.announcement, c = d.counts;
      const rows = d.items.filter((x) => filter === "all" || x.status === filter);
      const groups = {}; rows.forEach((x) => (groups[x.group] = groups[x.group] || []).push(x));
      view.innerHTML = html`<div class="page-head"><div><h1>${a.title}</h1><p>${a.event_date || ""} ${a.event_time || ""} ${a.location ? "• " + a.location : ""}</p></div>
        <div class="row"><a class="btn ghost" href="#/whatsapp">السجل</a>${d.can_sync ? html`<button class="btn ghost" id="sync">إضافة من وافقوا حديثاً</button>` : ""}</div></div>
        <div class="alert info small">الرسالة لا تُعدّ مُرسَلة إلا بعد أن تؤكد أنت ذلك يدوياً. لا يُرسل النظام شيئاً بنفسه.</div>
        <div class="card"><div class="row" style="gap:.5rem;flex-wrap:wrap">
          ${[["all", "الكل", c.total], ["pending", "لم يُبلَّغ", c.pending], ["opened", "بانتظار التأكيد", c.opened], ["sent", "أُكِّد", c.sent], ["failed", "تعذّر", c.failed], ["skipped", "أُلغي", c.skipped]].map(([k, l, n]) => html`<button class="chip-btn ${filter === k ? "active" : ""}" data-f="${k}">${l} (${n})</button>`)}</div>
          <details style="margin-top:.8rem"><summary class="muted small">نص الرسالة</summary><pre class="wa-msg">${a.message}</pre></details></div>
        ${Object.keys(groups).length ? Object.keys(groups).map((g) => html`<section class="card" style="margin-top:1rem"><div class="card-head"><h3>${g}</h3><span class="badge">${groups[g].length}</span></div>
          ${groups[g].map((x) => html`<div class="wa-row"><div class="grow"><b>${x.full_name}</b> <span class="muted small">#${x.member_no} • <span dir="ltr">${x.phone}</span></span>
            <div><span class="badge ${ST_CLS[x.status]}">${x.status_label}</span>${x.updated_at && x.by ? html` <span class="muted small">${x.by} • ${App.fmtTime(x.updated_at)}</span>` : ""}</div></div>
            <div class="row" style="gap:.35rem">
              ${x.url && x.status !== "sent" ? html`<a class="btn sm" data-open="${x.id}" href="${x.url}" target="_blank" rel="noopener noreferrer">فتح واتساب</a>` : ""}
              ${x.status === "opened" ? html`<button class="btn sm ghost" data-st="sent" data-id="${x.id}">أرسلتُها ✓</button><button class="btn sm ghost" data-st="failed" data-id="${x.id}">تعذّر</button>` : ""}
              ${x.status === "failed" ? html`<button class="btn sm ghost" data-st="pending" data-id="${x.id}">إعادة</button>` : ""}</div></div>`)}</section>`)
          : html`<div class="empty" style="margin-top:1rem"><p>لا توجد سجلات في هذه الحالة</p></div>`}
        ${d.excluded.length ? html`<details class="card" style="margin-top:1rem"><summary><b>غير مشمولين (${d.excluded.length})</b> <span class="muted small">لم يوافقوا أو لا رقم لهم — لن يُرسل إليهم</span></summary>
          ${d.excluded.map((x) => html`<div class="wa-row"><div class="grow">${x.full_name} <span class="muted small">#${x.member_no} • ${x.line}</span></div><span class="badge gray">${x.reason}</span></div>`)}</details>` : ""}`.s;
      $$("[data-f]").forEach((b) => (b.onclick = () => { filter = b.dataset.f; draw(); }));
      // الرابط يُفتح مباشرة بنقرة المستخدم (لا يُحجب كنافذة منبثقة)، وفي الخلفية نسجّل «فُتح» فقط
      $$("[data-open]").forEach((b) => b.addEventListener("click", () => { api(`/wa/deliveries/${b.dataset.open}/open`, { method: "POST" }).then(load).catch((e) => toast(e.message)); }));
      $$("[data-st]").forEach((b) => (b.onclick = () => busy(b, async () => { try { await api(`/wa/deliveries/${b.dataset.id}/status`, { method: "POST", body: { status: b.dataset.st } }); await load(); } catch (e) { toast(e.message); } })));
      const s = $("#sync"); if (s) s.onclick = () => busy(s, async () => { try { const r = await api(`/wa/announcements/${id}/sync`, { method: "POST" }); toast(r.added ? `أُضيف ${r.added}` : "لا جديد"); await load(); } catch (e) { toast(e.message); } });
    }
    await load();
  }

  async function memberList(box) {
    const f = { q: "", consent: "", line_id: "" };
    const lines = App.state.user.role === "line_supervisor" ? [] : await App.lines();
    box.innerHTML = html`<div class="toolbar"><div class="field wide"><label>بحث</label><input id="wq" class="input" type="search" placeholder="الاسم أو رقم العضوية"></div>
      ${lines.length ? html`<div class="field"><label>الخط</label><select id="wl" class="select"><option value="">كل الخطوط</option>${lines.map((l) => html`<option value="${l.id}">${l.name}</option>`)}</select></div>` : ""}
      <div class="field"><label>الموافقة</label><select id="wc" class="select"><option value="">الكل</option><option value="1">موافق</option><option value="0">غير موافق</option></select></div></div>
      <div id="wlist" class="card"></div>`.s;
    let t;
    async function load() {
      const p = new URLSearchParams(Object.entries(f).filter(([, v]) => v));
      const d = await api("/wa/members?" + p);
      const wl_ = $("#wlist"); if (!wl_) return;
      wl_.innerHTML = d.items.length ? html`<div class="table-wrap"><table class="table stack-m"><thead><tr><th>العضو</th><th>الخط</th><th>الجوال</th><th>الموافقة</th><th></th></tr></thead><tbody>
        ${d.items.map((m) => html`<tr><td data-l="العضو"><b>${m.full_name}</b> <span class="muted small">#${m.member_no}</span></td><td data-l="الخط">${m.line_name}</td>
          <td data-l="الجوال"><span dir="ltr">${m.phone || "—"}</span></td>
          <td data-l="الموافقة"><span class="badge ${m.consent ? "ok" : "gray"}">${m.consent ? "موافق" : "غير موافق"}</span></td>
          <td>${d.can_edit ? html`<button class="btn sm ghost" data-m="${m.id}">${icon("edit")} تعديل</button>` : ""}</td></tr>`)}</tbody></table></div>` : html`<div class="empty"><p>لا نتائج</p></div>`;
      $$("[data-m]").forEach((b) => (b.onclick = () => consentModal(d.items.find((x) => x.id == b.dataset.m), load)));
    }
    $("#wq").oninput = (e) => { clearTimeout(t); t = setTimeout(() => { f.q = e.target.value.trim(); load(); }, 300); };
    const wl = $("#wl"); if (wl) wl.onchange = (e) => { f.line_id = e.target.value; load(); };
    $("#wc").onchange = (e) => { f.consent = e.target.value; load(); };
    await load();
  }

  function consentModal(mem, reload) {
    const m = modal({
      title: "جوال وموافقة: " + mem.full_name,
      body: html`<form id="cf" class="form-grid"><div class="field full"><label>رقم الجوال (واتساب)</label><input class="input" name="phone" inputmode="tel" dir="ltr" value="${mem.phone || ""}" placeholder="771234567"></div>
        <div class="field full"><label class="chk"><input type="checkbox" name="consent" ${mem.consent ? "checked" : ""}> أُقرّ بأن صاحب الرقم وافق صراحةً على استقبال تنبيهات المناسبات عبر واتساب</label>
          <p class="muted small">لا تُفعّل الموافقة إلا بعد أخذها منه فعلاً. بإلغائها تُلغى تنبيهاته المعلّقة فوراً.</p></div>
        <div class="full"><div id="msg" class="alert err" hidden></div></div></form>`,
      foot: html`<button class="btn" id="save">حفظ</button><button class="btn ghost" data-close>إلغاء</button>`,
    });
    $("#save", m.el).onclick = (e) => busy(e.currentTarget, async () => {
      const fd = new FormData($("#cf", m.el)), msg = $("#msg", m.el); msg.hidden = true;
      try { await api("/wa/members/" + mem.id, { method: "PUT", body: { phone: fv(fd, "phone"), consent: fd.has("consent") } }); m.close(); toast("تم الحفظ"); reload(); }
      catch (err) { msg.textContent = err.message; msg.hidden = false; }
    });
  }
})();
