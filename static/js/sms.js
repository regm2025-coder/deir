/* نظام الدير — رسائل SMS (لمشرف الدير فقط): أجهزة الإرسال، رسالة اختبار، حدود الإرسال، الطابور والسجل.
   الإرسال الفعلي يتم من الهاتف عبر Termux؛ هذه الصفحة تدير الطابور فقط ولا تحوي أي بيانات دخول للبوابة. */
(() => {
  "use strict";
  const { html, $, $$, icon, api, toast, busy, modal, esc } = App;
  const ST = { pending: ["بانتظار الهاتف", "warn"], processing: ["قيد الإرسال", "warn"], sent: ["أُرسلت", "ok"], failed: ["فشلت", "err"] };
  const KIND = { test: "اختبار", manual: "يدوية", announcement: "إعلان" };

  App.route("/sms", async (view) => {
    App.setTitle("رسائل SMS");
    view.innerHTML = html`<div class="page-head"><div><h1>رسائل SMS</h1><p>طابور الرسائل. يسحبها هاتف الدير ويرسلها عبر شريحته. هذه الصفحة تحتاج اتصالاً بالإنترنت.</p></div><button class="btn ghost" id="rf">${icon("refresh")} تحديث</button></div><div id="sb"><div class="loading"><span class="spinner"></span></div></div>`.s;
    $("#rf").onclick = () => load();
    async function load() {
      let s;
      try { s = await api("/sms/status"); }
      catch (e) { $("#sb").innerHTML = html`<div class="empty"><p>${e.network ? "هذه الصفحة تتطلب الاتصال بالإنترنت." : e.message}</p></div>`.s; return; }
      const c = s.config, on = !!c.enabled, bulk = !!c.bulk_enabled;
      $("#sb").innerHTML = html`
        <section class="card" style="margin-bottom:1rem"><div class="card-head"><h3>الحالة والحدود</h3></div>
          <div class="row" style="flex-wrap:wrap;gap:.5rem;margin-bottom:.75rem">
            <span class="badge ${on ? "ok" : "gray"}">الإرسال ${on ? "مفعّل" : "متوقف"}</span><span class="badge ${bulk ? "ok" : "gray"}">الجماعي ${bulk ? "مفعّل" : "متوقف"}</span>
            <span class="badge warn">${s.counts.pending} معلّقة</span><span class="badge ok">${s.counts.sent} أُرسلت</span><span class="badge err">${s.counts.failed} فاشلة</span>
            <span class="badge gray">آخر ساعة ${s.sent_hour}/${c.hourly_limit}</span><span class="badge gray">آخر 24 ساعة ${s.sent_day}/${c.daily_limit}</span></div>
          <div class="row" style="flex-wrap:wrap;gap:.5rem"><button class="btn ${on ? "ghost" : ""}" id="t-on">${on ? "إيقاف الإرسال" : "تفعيل الإرسال"}</button>
            <button class="btn ${bulk ? "ghost" : ""}" id="t-bulk" ${!on || (!bulk && !s.test_ok) ? "disabled" : ""}>${bulk ? "إيقاف الجماعي" : "تفعيل الإرسال الجماعي"}</button></div>
          ${!s.test_ok ? html`<p class="hint">الإرسال الجماعي مقفل حتى تُرسل رسالة اختبار واحدة وتصل فعلاً (تظهر «أُرسلت»).</p>` : ""}
          <form id="lim" class="stack" style="margin-top:1rem;max-width:520px"><div class="grid-2">
            <div class="field"><label>حد الساعة</label><input class="input" name="hourly_limit" type="number" min="1" max="500" value="${c.hourly_limit}"></div>
            <div class="field"><label>حد اليوم</label><input class="input" name="daily_limit" type="number" min="1" max="2000" value="${c.daily_limit}"></div>
            <div class="field"><label>حد الرقم الواحد يومياً</label><input class="input" name="per_phone_daily" type="number" min="1" max="20" value="${c.per_phone_daily}"></div>
            <div class="field"><label>فاصل الاستعلام عند الخمول (ثانية)</label><input class="input" name="idle_poll_seconds" type="number" min="30" max="3600" value="${c.idle_poll_seconds}"><div class="hint">كل استعلام يوقظ قاعدة Neon؛ الفاصل الطويل يوفّر ساعاتها المجانية. الرسائل قد تتأخر بقدره.</div></div></div>
            <button class="btn sm" type="submit">حفظ الحدود</button></form></section>
        <section class="card" style="margin-bottom:1rem"><div class="card-head"><h3>أجهزة الإرسال</h3><button class="btn sm" id="nd">${icon("plus")} جهاز جديد</button></div>
          ${s.devices.length ? html`<div class="table-wrap"><table class="t"><thead><tr><th>الجهاز</th><th>الاتصال</th><th>آخر ظهور</th><th></th></tr></thead><tbody>${s.devices.map((d) => html`<tr><td>${d.name}</td>
            <td><span class="badge ${!d.active ? "gray" : d.online ? "ok" : "warn"}">${!d.active ? "مُلغى" : d.online ? "متصل" : "غير متصل"}</span></td><td class="small">${d.last_seen_at ? App.fmtTime(d.last_seen_at) : "—"}</td>
            <td>${d.active ? html`<button class="btn sm ghost" data-rev="${d.id}">إلغاء الرمز</button>` : ""}</td></tr>`)}</tbody></table></div>` : html`<p class="muted">لا أجهزة بعد. أنشئ جهازاً ثم ضع رمزه في إعدادات الهاتف.</p>`}</section>
        <section class="card" style="margin-bottom:1rem"><div class="card-head"><h3>رسالة اختبار واحدة</h3></div>
          <form id="tf" class="row" style="gap:.5rem;flex-wrap:wrap;align-items:flex-end"><div class="field"><label>رقم الجوال</label><input class="input" name="phone" inputmode="tel" dir="ltr" placeholder="777123456" required></div>
            <button class="btn" type="submit" ${on && s.devices.some((d) => d.active) ? "" : "disabled"}>إرسال اختبار</button></form>
          <p class="hint">يلزم تفعيل الإرسال وجهاز واحد على الأقل. الحد 5 رسائل اختبار يومياً.</p></section>
        <section class="card" style="margin-bottom:1rem"><div class="card-head"><h3>آخر الرسائل</h3></div>
          ${s.items.length ? html`<div class="table-wrap"><table class="t"><thead><tr><th>#</th><th>النوع</th><th>إلى</th><th>الحالة</th><th>المحاولات</th><th>ملاحظة</th><th></th></tr></thead><tbody>${s.items.map((i) => html`<tr><td>${i.id}</td><td>${KIND[i.kind] || i.kind}</td><td class="num" dir="ltr">${i.to}</td>
            <td><span class="badge ${ST[i.status] ? ST[i.status][1] : "gray"}">${ST[i.status] ? ST[i.status][0] : i.status}</span>${i.needs_review ? html` <span class="badge err">راجع قبل الإعادة</span>` : ""}</td><td>${i.attempts}</td><td class="small muted">${i.error_msg || i.error_code || ""}</td>
            <td>${i.status === "failed" ? html`<button class="btn sm ghost" data-retry="${i.id}" data-risk="${i.needs_review ? 1 : 0}">إعادة</button>` : i.status === "pending" ? html`<button class="btn sm ghost" data-cancel="${i.id}">إلغاء</button>` : ""}</td></tr>`)}</tbody></table></div>` : html`<p class="muted">لا رسائل بعد.</p>`}</section>
        <section class="card"><div class="card-head"><h3>سجل الأحداث والأخطاء</h3></div>
          ${s.log.length ? html`<ul class="oplist">${s.log.map((l) => html`<li class="op ${l.level === "error" ? "failed" : ""}"><div><b>${l.event}</b> <span class="small muted">${App.fmtTime(l.ts)}${l.queue_id ? " · رسالة " + l.queue_id : ""}</span><div class="small">${l.detail}</div></div></li>`)}</ul>` : html`<p class="muted">لا أحداث.</p>`}</section>`.s;
      const save = async (body, ok) => { try { await api("/sms/settings", { method: "POST", body }); toast(ok); load(); } catch (e) { toast(e.message, "err"); } };
      $("#t-on").onclick = () => save({ enabled: on ? 0 : 1 }, on ? "تم الإيقاف" : "تم التفعيل");
      $("#t-bulk").onclick = () => save({ bulk_enabled: bulk ? 0 : 1 }, bulk ? "تم إيقاف الجماعي" : "تم تفعيل الجماعي");
      $("#lim").onsubmit = (e) => { e.preventDefault(); const f = new FormData(e.target), b = {}; f.forEach((v, k) => (b[k] = Number(v))); save(b, "تم حفظ الحدود"); };
      $("#tf").onsubmit = (e) => { e.preventDefault(); const b = e.submitter; busy(b, async () => { try { await api("/sms/test", { method: "POST", body: { phone: new FormData(e.target).get("phone") } }); toast("أُضيفت رسالة الاختبار؛ سيلتقطها الهاتف في دورته القادمة"); load(); } catch (er) { toast(er.message, "err"); } }); };
      $("#nd").onclick = () => newDevice(load);
      $$("[data-rev]").forEach((b) => (b.onclick = async () => { if (!confirm("إلغاء رمز هذا الجهاز؟ سيتوقف عن الإرسال فوراً.")) return; try { await api(`/sms/devices/${b.dataset.rev}/revoke`, { method: "POST", body: {} }); load(); } catch (e) { toast(e.message, "err"); } }));
      $$("[data-cancel]").forEach((b) => (b.onclick = async () => { try { await api(`/sms/queue/${b.dataset.cancel}/cancel`, { method: "POST", body: {} }); load(); } catch (e) { toast(e.message, "err"); } }));
      $$("[data-retry]").forEach((b) => (b.onclick = async () => {
        const risk = b.dataset.risk === "1";
        if (risk && !confirm("نتيجة هذه الرسالة مجهولة وقد تكون وصلت فعلاً. تحقق من الهاتف أولاً. هل تريد إعادتها رغم خطر التكرار؟")) return;
        try { await api(`/sms/queue/${b.dataset.retry}/retry`, { method: "POST", body: risk ? { confirm_duplicate_risk: true } : {} }); load(); } catch (e) { toast(e.message, "err"); }
      }));
    }
    await load();
  }, { roles: ["abbot"] });

  function newDevice(done) {
    const m = modal({ title: "جهاز إرسال جديد", body: html`<form id="ndf" class="stack"><div class="field"><label>اسم الجهاز</label><input class="input" name="name" required maxlength="40" placeholder="هاتف الدير"></div><button class="btn" type="submit">إنشاء الرمز</button></form><div id="tk"></div>` });
    $("#ndf").onsubmit = (e) => {
      e.preventDefault();
      busy(e.submitter, async () => {
        try {
          const r = await api("/sms/devices", { method: "POST", body: { name: new FormData(e.target).get("name") } });
          $("#ndf").hidden = true;
          $("#tk").innerHTML = html`<p><b>انسخ الرمز الآن.</b> لن يظهر مرة أخرى. ضعه في إعدادات الهاتف فقط (install.sh)، ولا ترسله في أي محادثة.</p><input class="input" id="tkv" dir="ltr" readonly value="${r.token}"><div class="row" style="margin-top:.5rem"><button class="btn sm" id="cp">نسخ</button><button class="btn sm ghost" id="cl">تم</button></div>`.s;
          $("#cp").onclick = async () => { try { await navigator.clipboard.writeText(r.token); toast("تم النسخ"); } catch { $("#tkv").select(); } };
          $("#cl").onclick = () => { m.close(); done(); };
        } catch (er) { toast(er.message, "err"); }
      });
    };
  }
})();
