/* نظام الدير — رسائل SMS (لمشرف الدير فقط): أجهزة الإرسال، رسالة اختبار، حدود الإرسال، الطابور والسجل.
   الإرسال الفعلي يتم من الهاتف عبر Termux؛ هذه الصفحة تدير الطابور فقط ولا تحوي أي بيانات دخول للبوابة. */
(() => {
  "use strict";
  const { html, $, $$, icon, api, toast, busy, modal, esc } = App;
  const ST = { pending: ["بانتظار الهاتف", "warn"], processing: ["قيد الإرسال", "warn"], sent: ["أُرسلت", "ok"], failed: ["فشلت", "err"] };
  const KIND = { test: "اختبار", manual: "يدوية", announcement: "إعلان" };

  const BC = { text: "", aud: ["members"], lines: [], people: {}, pv: null };
  const AUDS = [["members", "الأعضاء"], ["admins", "المدراء"], ["line_supervisors", "مشرفو الخطوط"], ["management", "إدارة الدير"], ["committee", "لجنة الدير"]];
  const spec = () => ({ audiences: BC.aud, line_ids: BC.lines.map(Number), people: Object.keys(BC.people) });

  App.route("/sms", async (view) => {
    App.setTitle("رسائل SMS");
    view.innerHTML = html`<div class="page-head"><div><h1>رسائل SMS</h1><p>طابور الرسائل. يسحبها هاتف الدير ويرسلها عبر شريحته. هذه الصفحة تحتاج اتصالاً بالإنترنت.</p></div><button class="btn ghost" id="rf">${icon("refresh")} تحديث</button></div><div id="sb"><div class="loading"><span class="spinner"></span></div></div>`.s;
    $("#rf").onclick = () => load();
    async function load() {
      let s;
      try { s = await api("/sms/status"); }
      catch (e) { $("#sb").innerHTML = html`<div class="empty"><p>${e.network ? "هذه الصفحة تتطلب الاتصال بالإنترنت." : e.message}</p></div>`.s; return; }
      const c = s.config, on = !!c.enabled, bulk = !!c.bulk_enabled;
      let lines = [];
      try { lines = await App.lines(); } catch { lines = []; }
      const gate = !on ? "الإرسال العام متوقف." : !bulk ? "الإرسال الجماعي متوقف." : !s.test_ok ? "لم تنجح رسالة اختبار بعد." : "";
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
        <section class="card" style="margin-bottom:1rem"><div class="card-head"><h3>رسالة جماعية</h3></div>
          <div class="stack" style="max-width:640px">
            ${gate ? html`<p class="hint" style="color:var(--danger,#b3261e)">لا يمكن الإرسال الآن: ${gate}</p>` : ""}
            <div class="field"><label>نص الرسالة (يمكن استخدام {الاسم} للاسم الأول)</label><textarea class="input" id="bc-text" rows="4" maxlength="900">${BC.text}</textarea><div class="hint" id="bc-cnt"></div></div>
            <div class="field"><label>الفئات</label><div class="row" id="bc-aud" style="gap:.75rem;flex-wrap:wrap">${AUDS.map(([k, n]) => html`<label class="row" style="gap:.3rem"><input type="checkbox" value="${k}" ${BC.aud.includes(k) ? "checked" : ""}> ${n}</label>`)}</div>
              <div class="hint">الإرسال لا يتم إلا لمن له رقم وموافقة SMS مسجَّلة. موافقة الأعضاء من بطاقة العضو، وموافقة الموظفين من قسم «موافقات الموظفين» أدناه؛ غير الموافق يُستبعَد حتى لو اخترته بالاسم.</div></div>
            <div class="field"><label>الخطوط (اختر واحداً أو أكثر؛ بلا اختيار = كل الخطوط للأعضاء)</label><div class="row" id="bc-lines" style="gap:.75rem;flex-wrap:wrap">${lines.map((l) => html`<label class="row" style="gap:.3rem"><input type="checkbox" value="${l.id}" ${BC.lines.includes(String(l.id)) ? "checked" : ""}> ${l.name}</label>`)}</div></div>
            <div class="field"><label>أشخاص بالاسم</label><input class="input" id="bc-q" placeholder="ابحث بالاسم (حرفان على الأقل)" autocomplete="off"><div id="bc-res" class="small"></div><div class="row" id="bc-chips" style="gap:.4rem;flex-wrap:wrap;margin-top:.4rem"></div></div>
            <div class="row" style="gap:.5rem;flex-wrap:wrap"><button class="btn ghost" id="bc-prev">معاينة المستلمين</button><button class="btn" id="bc-send" disabled>إرسال الرسالة الجماعية</button></div>
            <div id="bc-out"></div>
            <p class="hint">تُضاف الرسائل إلى الطابور فقط، ويرسلها الهاتف على دفعات ضمن حدود الساعة واليوم. لا تُرسَل إلا لشخص فعّال له رقم وموافقة SMS سارية (والشخص الواحد يُحسب مرة ولو انتمى لعدة فئات) (تُفحص لحظة الإرسال أيضاً). النص نفسه لا يُرسل لنفس العضو مرتين في اليوم.</p>
          </div>
          ${s.broadcasts && s.broadcasts.length ? html`<div class="table-wrap" style="margin-top:1rem"><table class="t"><thead><tr><th>الرسالة</th><th>المستلمون</th><th>بانتظار</th><th>أُرسلت</th><th>فشلت</th><th>الوقت</th></tr></thead><tbody>${s.broadcasts.map((b) => html`<tr><td class="small" dir="auto">${b.preview}</td><td>${b.total}</td><td>${b.counts.pending + b.counts.processing}</td><td>${b.counts.sent}</td>
            <td>${b.counts.failed}${Object.keys(b.errors).length ? html` <span class="small muted">(${Object.entries(b.errors).map(([k, v]) => k + " " + v).join("، ")})</span>` : ""}</td><td class="small">${App.fmtTime(b.created_at)}</td></tr>`)}</tbody></table></div>` : ""}</section>
        <section class="card" id="stf-sec" style="margin-bottom:1rem"><div class="card-head"><h3>موافقات الموظفين على استقبال SMS</h3><span class="badge gray" id="stf-sum"></span></div>
          <p class="hint">الحالة الافتراضية للجميع «غير موافق». سجّل الموافقة هنا فقط بعد أن تأخذها من الشخص نفسه. لا يصل أي موظف رسالة جماعية دون موافقة سارية، وإلغاؤها يوقف رسائله المعلّقة فوراً. السجل السابق يبقى محفوظاً.</p>
          <div class="field"><input class="input" id="stf-q" placeholder="ابحث عن موظف بالاسم أو الصفة (مدير، مشرف خط، إدارة الدير، لجنة الدير)" autocomplete="off"></div>
          <div id="stf"><div class="loading"><span class="spinner"></span></div></div></section>
        <section class="card" style="margin-bottom:1rem"><div class="card-head"><h3>آخر الرسائل</h3></div>
          ${s.items.length ? html`<div class="table-wrap"><table class="t"><thead><tr><th>#</th><th>النوع</th><th>إلى</th><th>الحالة</th><th>المحاولات</th><th>ملاحظة</th><th></th></tr></thead><tbody>${s.items.map((i) => html`<tr><td>${i.id}</td><td>${KIND[i.kind] || i.kind}</td><td class="num" dir="ltr">${i.to}</td>
            <td><span class="badge ${ST[i.status] ? ST[i.status][1] : "gray"}">${ST[i.status] ? ST[i.status][0] : i.status}</span>${i.needs_review ? html` <span class="badge err">راجع قبل الإعادة</span>` : ""}</td><td>${i.attempts}</td><td class="small muted">${i.error_msg || i.error_code || ""}</td>
            <td>${i.status === "failed" ? html`<button class="btn sm ghost" data-retry="${i.id}" data-risk="${i.needs_review ? 1 : 0}">إعادة</button>` : i.status === "pending" ? html`<button class="btn sm ghost" data-cancel="${i.id}">إلغاء</button>` : ""}</td></tr>`)}</tbody></table></div>` : html`<p class="muted">لا رسائل بعد.</p>`}</section>
        <section class="card"><div class="card-head"><h3>سجل الأحداث والأخطاء</h3></div>
          ${s.log.length ? html`<ul class="oplist">${s.log.map((l) => html`<li class="op ${l.level === "error" ? "failed" : ""}"><div><b>${l.event}</b> <span class="small muted">${App.fmtTime(l.ts)}${l.queue_id ? " · رسالة " + l.queue_id : ""}</span><div class="small">${l.detail}</div></div></li>`)}</ul>` : html`<p class="muted">لا أحداث.</p>`}</section>`.s;
      const bt = $("#bc-text"), bs = $("#bc-send"), out = $("#bc-out");
      const cnt = () => { const n = bt.value.length; $("#bc-cnt").textContent = n ? `${n} حرفاً — ${n <= 70 ? 1 : Math.ceil(n / 67)} جزء للرسالة الواحدة` : ""; };
      const stale = () => { BC.pv = null; bs.disabled = true; out.innerHTML = ""; };
      const showPv = (pv) => {
        const ba = Object.entries(pv.by_audience || {}).map(([k, v]) => `${k}: ${v}`).join("، ");
        const ex = pv.excluded_by_reason || {};
        out.innerHTML = html`<div class="card" style="padding:.75rem"><p><b>${pv.targets}</b> مستلم مؤهَّل من ${pv.unique_people} شخصاً فريداً${pv.duplicates_merged ? html` (دُمج ${pv.duplicates_merged} تكرار بين الفئات)` : ""}.${pv.already_queued ? html` منهم <b>${pv.already_queued}</b> أُضيفت لهم هذه الرسالة اليوم.` : ""}</p>
          <p class="small muted">${ba ? ba + " · " : ""}مستبعَدون: ${ex.inactive || 0} غير فعّال، ${ex.no_phone || 0} بلا رقم، ${ex.no_consent || 0} بلا موافقة SMS</p>
          <p class="small muted">الجديد: ${pv.new} · السعة المتاحة اليوم: ${pv.capacity} · ${pv.chars} حرفاً (${pv.segments_each} جزء للرسالة)${pv.hours_estimate ? ` · الإرسال يستغرق نحو ${pv.hours_estimate} ساعة` : ""}</p>
          ${pv.blocked_reason ? html`<p style="color:var(--danger,#b3261e)">${pv.blocked_reason}</p>` : ""}
          ${pv.sample.length ? html`<div class="table-wrap" style="max-height:260px;overflow:auto"><table class="t"><thead><tr><th>الاسم</th><th>الجوال</th><th>الخط</th><th>الفئة</th></tr></thead><tbody>${pv.sample.map((x) => html`<tr><td>${x.name}</td><td dir="ltr" class="num">${x.phone}</td><td>${x.line}</td><td class="small">${x.cats.join("، ")}</td></tr>`)}</tbody></table></div>${pv.targets > pv.sample.length ? html`<p class="small muted">… و${pv.targets - pv.sample.length} آخرون</p>` : ""}` : ""}
          ${pv.excluded && pv.excluded.length ? html`<details style="margin-top:.5rem"><summary class="small">المستبعَدون (${pv.excluded.length}) — لن يُرسل لهم</summary><div class="table-wrap" style="max-height:220px;overflow:auto"><table class="t"><thead><tr><th>الاسم</th><th>السبب</th><th>الفئة</th></tr></thead><tbody>${pv.excluded.map((x) => html`<tr><td>${x.name}</td><td class="small">${x.reason_label}</td><td class="small">${x.cats.join("، ")}</td></tr>`)}</tbody></table></div></details>` : ""}</div>`.s;
        bs.disabled = !pv.can_send;
      };
      const chips = () => { $("#bc-chips").innerHTML = Object.entries(BC.people).map(([k, n]) => html`<span class="badge gray" style="gap:.3rem">${n} <button type="button" class="btn sm ghost" data-rm="${k}" aria-label="إزالة" style="padding:0 .35rem">×</button></span>`.s).join(""); $$("[data-rm]").forEach((b) => (b.onclick = () => { delete BC.people[b.dataset.rm]; chips(); stale(); })); };
      $("#bc-aud").onchange = () => { BC.aud = $$("#bc-aud input:checked").map((i) => i.value); stale(); };
      $("#bc-lines").onchange = () => { BC.lines = $$("#bc-lines input:checked").map((i) => i.value); stale(); };
      let qt = null;
      $("#bc-q").oninput = (e) => {
        clearTimeout(qt); const v = e.target.value.trim(), res = $("#bc-res");
        if (v.length < 2) { res.innerHTML = ""; return; }
        qt = setTimeout(async () => {
          try {
            const r = await api("/sms/broadcast/people?q=" + encodeURIComponent(v));
            res.innerHTML = r.items.length ? r.items.map((x) => html`<div class="row" style="gap:.5rem;align-items:center"><button type="button" class="btn sm ghost" data-add="${x.key}" data-nm="${x.name}">+ إضافة</button><span>${x.name}</span><span class="muted">${x.type}${x.line ? " · " + x.line : ""}${x.phone ? " · " + x.phone : " · بلا رقم"}${x.active ? "" : " · غير فعّال"}${x.consent ? "" : " · بلا موافقة SMS"}</span></div>`.s).join("") : "لا نتائج";
            $$("[data-add]").forEach((b) => (b.onclick = () => { BC.people[b.dataset.add] = b.dataset.nm; chips(); stale(); $("#bc-q").value = ""; res.innerHTML = ""; }));
          } catch (er) { res.textContent = er.message; }
        }, 250);
      };
      chips();
      bt.value = BC.text; cnt();
      bt.oninput = () => { BC.text = bt.value; cnt(); stale(); };
      if (BC.pv) showPv(BC.pv);
      $("#bc-prev").onclick = (e) => busy(e.currentTarget, async () => {
        try { BC.pv = await api("/sms/broadcast/preview", { method: "POST", body: { text: bt.value, ...spec() } }); showPv(BC.pv); }
        catch (er) { out.innerHTML = html`<p style="color:var(--danger,#b3261e)">${er.message}</p>`.s; }
      });
      bs.onclick = async (e) => {
        const pv = BC.pv; if (!pv || !pv.can_send) return;
        if (!confirm(`سيُضاف ${pv.new} رسالة (${pv.targets} مستلماً) إلى الطابور ويرسلها الهاتف على دفعات. هل تريد المتابعة؟`)) return;
        await busy(bs, async () => {   // busy يعطّل الزر أثناء التنفيذ فيمنع الضغط المكرر؛ والخادم يمنع التكرار أيضاً
          try {
            const r = await api("/sms/broadcast", { method: "POST", body: { text: bt.value, ...spec(), expected: pv.targets } });
            toast(`أُضيفت ${r.queued} رسالة إلى الطابور${r.duplicates_skipped ? `، وتُخطّيت ${r.duplicates_skipped} مكررة` : ""}`);
            BC.pv = null; await load();
          } catch (er) { toast(er.message, "err"); stale(); }
        });
        bs.disabled = !(BC.pv && BC.pv.can_send);   // busy يُعيد تفعيل الزر دائماً؛ نعيده إلى حالته الصحيحة
      };
      const save = async (body, ok) => { try { await api("/sms/settings", { method: "POST", body }); toast(ok); load(); } catch (e) { toast(e.message, "err"); } };
      $("#t-on").onclick = () => save({ enabled: on ? 0 : 1 }, on ? "تم الإيقاف" : "تم التفعيل");
      $("#t-bulk").onclick = () => save({ bulk_enabled: bulk ? 0 : 1 }, bulk ? "تم إيقاف الجماعي" : "تم تفعيل الجماعي");
      $("#lim").onsubmit = (e) => { e.preventDefault(); const f = new FormData(e.target), b = {}; f.forEach((v, k) => (b[k] = Number(v))); save(b, "تم حفظ الحدود"); };
      $("#tf").onsubmit = (e) => { e.preventDefault(); const b = e.submitter; busy(b, async () => { try { await api("/sms/test", { method: "POST", body: { phone: new FormData(e.target).get("phone") } }); toast("أُضيفت رسالة الاختبار؛ سيلتقطها الهاتف في دورته القادمة"); load(); } catch (er) { toast(er.message, "err"); } }); };
      $("#nd").onclick = () => newDevice(load);
      staffPanel();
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

  const SSTATE = { granted: ["موافق", "ok"], none: ["غير موافق", "gray"], revoked: ["أُلغيت الموافقة", "err"], stale: ["الرقم تغيّر — غير موافق", "warn"] };
  const fdt = (v) => (v ? String(v).replace("T", " ").slice(0, 16) : "");
  function staffPanel() {
    let t = null;
    const box = $("#stf");
    async function load() {
      try {
        const r = await api("/sms/staff?q=" + encodeURIComponent($("#stf-q").value.trim()));
        $("#stf-sum").textContent = `${r.granted} موافق من ${r.total}`;
        box.innerHTML = r.items.length ? html`<div class="table-wrap"><table class="t"><thead><tr><th>الموظف</th><th>الصفة</th><th>الجوال</th><th>الحالة</th><th>التفاصيل</th><th></th></tr></thead><tbody>${r.items.map((x) => html`<tr>
          <td>${x.name}${x.active ? "" : html` <span class="badge gray">غير فعّال</span>`}</td><td class="small">${x.cats.join("، ")}</td>
          <td dir="ltr" class="num">${x.phone || "—"}</td><td><span class="badge ${SSTATE[x.state][1]}">${SSTATE[x.state][0]}</span></td>
          <td class="small muted">${x.granted_at ? html`وافق: ${fdt(x.granted_at)} · سجّلها ${x.granted_by || "—"} · ${x.source || ""}${x.attested ? " · بإقرار" : ""}` : ""}${x.revoked_at ? html`<br>أُلغيت: ${fdt(x.revoked_at)} · ${x.revoked_by || "—"}` : ""}</td>
          <td class="row" style="gap:.3rem;flex-wrap:wrap">${x.consent ? html`<button class="btn sm ghost" data-rv="${x.type}:${x.id}">إلغاء الموافقة</button>` : html`<button class="btn sm" data-gr="${x.type}:${x.id}" ${x.has_phone && x.active ? "" : "disabled"} title="${x.has_phone ? "" : "لا رقم جوال"}">تسجيل الموافقة</button>`}<button class="btn sm ghost" data-hs="${x.type}:${x.id}">السجل</button></td></tr>`)}</tbody></table></div>`.s : html`<div class="empty"><p>لا نتائج</p></div>`.s;
        const byKey = (k) => r.items.find((x) => `${x.type}:${x.id}` === k);
        $$("[data-gr]", box).forEach((b) => (b.onclick = () => grant(byKey(b.dataset.gr), r.sources, load)));
        $$("[data-rv]", box).forEach((b) => (b.onclick = async () => {
          const x = byKey(b.dataset.rv);
          if (!confirm(`إلغاء موافقة «${x.name}» على استقبال SMS؟ ستُلغى رسائله المعلّقة، ويبقى سجل الموافقة السابق.`)) return;
          try { const o = await api(`/sms/staff/${x.type}/${x.id}/consent`, { method: "POST", body: { consent: false } }); toast((o.cancelled_pending ? `أُلغيت الموافقة وأُوقفت ${o.cancelled_pending} رسالة معلّقة` : "أُلغيت الموافقة") + (o.in_flight ? ` — تنبيه: ${o.in_flight} رسالة سحبها الهاتف قبل الإلغاء وقد تصل` : "")); load(); } catch (e) { toast(e.message, "err"); }
        }));
        $$("[data-hs]", box).forEach((b) => (b.onclick = () => history(byKey(b.dataset.hs))));
      } catch (e) { box.innerHTML = html`<div class="empty"><p>${e.message}</p></div>`.s; }
    }
    $("#stf-q").oninput = () => { clearTimeout(t); t = setTimeout(load, 250); };
    load();
  }
  function grant(x, sources, done) {
    const m = modal({ title: "تسجيل موافقة SMS: " + x.name, body: html`<form id="gf" class="stack"><p class="small">الرقم: <b dir="ltr">${x.phone}</b></p>
      <div class="field"><label>مصدر الموافقة</label><select class="input" name="source" required>${Object.entries(sources).map(([k, v]) => html`<option value="${k}">${v}</option>`)}</select></div>
      <label class="row" style="gap:.4rem;align-items:flex-start"><input type="checkbox" name="attested" required> <span>أقرّ بأنني أخذت موافقة هذا الشخص نفسه على استقبال رسائل SMS من الدير على هذا الرقم.</span></label>
      <div class="field"><label>ملاحظة (اختياري)</label><input class="input" name="note" maxlength="200"></div>
      <button class="btn" type="submit">حفظ الموافقة</button></form>` });
    $("#gf").onsubmit = (e) => {
      e.preventDefault(); const f = new FormData(e.target);
      busy(e.submitter, async () => {
        try { await api(`/sms/staff/${x.type}/${x.id}/consent`, { method: "POST", body: { consent: true, source: f.get("source"), attested: f.get("attested") === "on", note: f.get("note") } }); m.close(); toast("سُجّلت الموافقة"); done(); }
        catch (er) { toast(er.message, "err"); }
      });
    };
  }
  async function history(x) {
    let items = [];
    try { items = (await api(`/sms/staff/${x.type}/${x.id}/history`)).items; } catch (e) { toast(e.message, "err"); return; }
    modal({ title: "سجل الموافقات: " + x.name, body: html`${items.length ? html`<table class="t"><thead><tr><th>الإجراء</th><th>الوقت</th><th>بواسطة</th><th>المصدر</th></tr></thead><tbody>${items.map((h) => html`<tr><td>${h.action === "grant" ? "موافقة" : "إلغاء"}</td><td dir="ltr" class="num">${fdt(h.at)}</td><td>${h.by || "—"}</td><td class="small">${h.source || ""}${h.attested ? " · بإقرار" : ""}</td></tr>`)}</tbody></table>` : html`<p>لا سجل.</p>`}` });
  }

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
