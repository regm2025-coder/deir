/* نظام الدير — الأعضاء: القائمة والبحث والتصفية والإضافة والتعديل والعرض */
(() => {
  "use strict";
  const { html, $, $$, icon, api, toast, busy, modal, confirm } = App;
  const DRAFT = "deir_member_draft";
  const val = (fd, k) => String(fd.get(k) || "").trim();

  App.route("/members", async (view, q) => {
    App.setTitle("الأعضاء");
    const u = App.state.user, ab = u.role !== "line_supervisor", cn = (a) => u.role === "line_supervisor" || App.can("members", a);
    // طلب قائمة الأعضاء يبدأ فوراً بالتوازي مع الخطوط والمناطق (كان ينتظرهما ثم يطلب القائمة: رحلة إضافية كاملة قبل ظهور أي عضو)
    const p0 = new URLSearchParams({ line_id: q.line_id || "", status: "active", page: 1, per: 25, no_phone: q.no_phone === "1" ? "1" : "" });
    for (const [k, v] of [...p0]) if (!v) p0.delete(k);
    let firstReq = api("/members?" + p0).catch(() => null);
    const [lines, { regions }] = await Promise.all([App.lines(), api("/regions")]);
    const f = { q: "", line_id: q.line_id || "", region: "", status: "active", page: 1, per: 25, no_phone: q.no_phone === "1" ? "1" : "" };
    const selected = new Set();
    let items = [], total = 0, missing = 0;

    view.innerHTML = html`<div class="page-head"><div><h1>الأعضاء</h1><p>${ab ? "كل الأعضاء في جميع الخطوط" : "أعضاء خطك: " + (u.line ? u.line.name : "")}</p></div>
      <div class="row"><button class="btn" id="add" ${cn("add") ? "" : "hidden"}>${icon("plus")} إضافة عضو</button></div></div>
      <div class="toolbar">
        <div class="field wide"><label for="sq">بحث بالاسم أو رقم العضوية</label><input id="sq" class="input" type="search" placeholder="اكتب الاسم أو الرقم…" autocomplete="off"></div>
        ${ab ? html`<div class="field"><label for="sl">الخط</label><select id="sl" class="select"><option value="">كل الخطوط</option>${lines.map((l) => html`<option value="${l.id}" ${l.id == f.line_id ? "selected" : ""}>${l.name}</option>`)}</select></div>` : ""}
        <div class="field"><label for="sr">المنطقة</label><select id="sr" class="select"><option value="">كل المناطق</option>${regions.map((r) => html`<option>${r}</option>`)}</select></div>
        ${ab ? html`<div class="field"><label for="ss">الحالة</label><select id="ss" class="select"><option value="active">النشطون</option><option value="inactive">المعطّلون</option><option value="all">الكل</option></select></div>` : ""}
      </div>
      <div id="phone-warn"></div>
      <div class="row between" style="margin-bottom:.8rem"><div class="row"><button class="btn ghost sm" id="pr-sel" disabled ${cn("print") ? "" : "hidden"}>${icon("print")} طباعة بطاقات المحددين (<span id="sc">0</span>)</button>
        <button class="btn ghost sm" id="pr-line" ${cn("print") ? "" : "hidden"}>${icon("id")} طباعة كل بطاقات ${ab ? "الخط المختار" : "الخط"}</button></div><span class="muted small" id="tot"></span></div>
      <div id="list"></div>`.s;

    async function load() {
      const p = new URLSearchParams({ q: f.q, line_id: f.line_id, region: f.region, status: f.status, page: f.page, per: f.per, no_phone: f.no_phone });
      for (const [k, v] of [...p]) if (!v) p.delete(k);
      let r = null; if (firstReq) { r = await firstReq; firstReq = null; }
      if (!r) r = await api("/members?" + p);
      items = r.items; total = r.total; missing = r.missing_phone || 0; draw();
    }
    function draw() {
      const pages = Math.max(1, Math.ceil(total / f.per));
      $("#tot").textContent = `${total} عضو`;
      $("#phone-warn").innerHTML = missing || f.no_phone ? html`<div class="alert warn" style="margin-bottom:.8rem">${missing ? html`${missing} عضواً مسجلاً بلا رقم جوال. استكمال الرقم مطلوب (لا يُعطَّل أحد بسببه).` : "لا يوجد أعضاء بلا رقم جوال."}
        <button class="link-btn" id="np-toggle">${f.no_phone ? "عرض الكل" : "عرض من لا رقم لهم"}</button></div>`.s : "";
      const npt = $("#np-toggle"); if (npt) npt.onclick = () => { f.no_phone = f.no_phone ? "" : "1"; f.page = 1; load(); };
      $("#sc").textContent = selected.size; $("#pr-sel").disabled = !selected.size;
      $("#list").innerHTML = html`${items.length ? html`<div class="table-wrap"><table class="t stack-m"><thead><tr><th style="width:38px"><input type="checkbox" id="all" aria-label="تحديد الكل" ${items.every((i) => selected.has(i.id)) ? "checked" : ""}></th><th>العضو</th><th>رقم العضوية</th><th>المنطقة</th><th class="c">العمر</th><th>الخط</th><th></th></tr></thead><tbody>
        ${items.map((m) => html`<tr><td><input type="checkbox" data-sel="${m.id}" aria-label="تحديد ${m.full_name}" ${selected.has(m.id) ? "checked" : ""}></td>
          <td class="first"><div class="who-cell">${App.avatar(App.memberPhoto(m), m.full_name)}<div><b>${m.full_name}</b>${m.active ? "" : html`<span class="badge err">معطّل</span>`}${m.pending ? html` <span class="badge warn">قيد المزامنة</span>` : ""}<br>${m.phone ? html`<span class="small muted" dir="ltr">${App.fmtPhoneLocal(m.phone)}</span>` : html`<span class="badge warn">بلا رقم جوال</span>`}</div></div></td>
          <td data-l="رقم العضوية"><span class="num">${m.member_no}</span></td><td data-l="المنطقة">${m.region}</td><td class="c" data-l="العمر">${m.age}</td>
          <td data-l="الخط">${m.line_name}${m.supervisor_name ? html`<br><span class="small muted">${m.supervisor_name}</span>` : ""}</td>
          <td><div class="row" style="gap:.35rem"><button class="btn sm ghost" data-view="${m.id}">${icon("eye")} عرض</button><button class="btn sm ghost" data-edit="${m.id}" ${cn("edit") ? "" : "hidden"}>${icon("edit")} تعديل</button>
          ${m.active && cn("print") ? html`<a class="btn sm ghost" href="#/cards?ids=${m.id}">${icon("id")} بطاقة</a>` : ""}</div></td></tr>`)}</tbody></table></div>
        <div class="pager"><span class="muted small">صفحة ${f.page} من ${pages}</span><div class="row"><button class="btn sm ghost" id="pp" ${f.page <= 1 ? "disabled" : ""}>السابق</button><button class="btn sm ghost" id="np" ${f.page >= pages ? "disabled" : ""}>التالي</button></div></div>`
        : html`<div class="empty">${icon("users")}<p>${f.q || f.region || f.line_id ? "لا توجد نتائج مطابقة" : "لا يوجد أعضاء مسجلون بعد"}</p></div>`}`.s;
      const all = $("#all"); if (all) all.onchange = () => { items.forEach((i) => (all.checked ? selected.add(i.id) : selected.delete(i.id))); draw(); };
      $$("[data-sel]").forEach((c) => (c.onchange = () => { c.checked ? selected.add(+c.dataset.sel) : selected.delete(+c.dataset.sel); $("#sc").textContent = selected.size; $("#pr-sel").disabled = !selected.size; }));
      $$("[data-view]").forEach((b) => (b.onclick = () => viewModal(+b.dataset.view)));
      $$("[data-edit]").forEach((b) => (b.onclick = () => formModal(items.find((i) => i.id == b.dataset.edit))));
      const pp = $("#pp"); if (pp) { pp.onclick = () => { f.page--; load(); }; $("#np").onclick = () => { f.page++; load(); }; }
    }
    $("#sq").oninput = App.debounce((e) => { f.q = e.target.value.trim(); f.page = 1; load(); }, 250);
    if (ab) { $("#sl").onchange = (e) => { f.line_id = e.target.value; f.page = 1; load(); }; $("#ss").onchange = (e) => { f.status = e.target.value; f.page = 1; load(); }; }
    $("#sr").onchange = (e) => { f.region = e.target.value; f.page = 1; load(); };
    $("#add").onclick = () => formModal(null);
    $("#pr-sel").onclick = () => { location.hash = "#/cards?ids=" + [...selected].slice(0, 500).join(","); };
    $("#pr-line").onclick = () => {
      const id = ab ? f.line_id : u.line && u.line.id;
      if (!id) return toast("اختر الخط أولاً من قائمة التصفية", "warn");
      location.hash = "#/cards?line=" + id;
    };
    await load();
    if (q.add) formModal(null);

    async function reload() { const rp = api("/regions"), lp = load(); const r = await rp; const sr = $("#sr"); if (sr) { const cur = f.region; sr.innerHTML = '<option value="">كل المناطق</option>' + r.regions.map((x) => `<option ${x === cur ? "selected" : ""}>${App.esc(x)}</option>`).join(""); } await lp; }

    // ---------- نموذج الإضافة/التعديل
    function formModal(m) {
      const edit = !!m;
      let draft = {};
      if (!edit) { try { draft = JSON.parse(localStorage.getItem(DRAFT) || "{}"); } catch { draft = {}; } }
      const v = (k) => (edit ? m[k] : draft[k]) ?? "";
      const supOf = (id) => { const l = lines.find((x) => x.id == id); return l && l.supervisor_name ? l.supervisor_name : "—"; };
      const lineId = edit ? m.line_id : ab ? draft.line_id || (lines[0] && lines[0].id) || "" : u.line && u.line.id;
      const mod = modal({
        wide: true, title: edit ? "تعديل بيانات: " + m.full_name : "إضافة عضو جديد",
        body: html`<form id="mf" class="form-grid" novalidate>
          <div class="field full"><label for="mn">الاسم الكامل</label><input id="mn" class="input" name="full_name" required maxlength="120" value="${v("full_name")}" autocomplete="off"></div>
          <div class="field"><label for="mr">المنطقة</label><input id="mr" class="input" name="region" required maxlength="80" value="${v("region")}" list="regs" autocomplete="off"><datalist id="regs">${regions.map((r) => html`<option value="${r}">`)}</datalist></div>
          <div class="field"><label for="mp">رقم الجوال ${edit && !m.phone ? "(غير مسجّل — استكمله)" : "(إلزامي)"}</label><input id="mp" class="input" name="phone" type="tel" inputmode="tel" dir="ltr" autocomplete="off" placeholder="777123456" ${edit && !m.phone ? "" : "required"} value="${edit ? (m.phone ? App.fmtPhoneLocal(m.phone) : "") : draft.phone ?? ""}"><span class="hint">يقبل 777123456 أو 0777123456 أو +967777123456</span></div>
          <div class="field"><label for="ma">العمر</label><input id="ma" class="input" name="age" type="number" inputmode="numeric" min="1" max="120" required value="${v("age")}"></div>
          ${ab ? html`<div class="field"><label for="ml">اسم الخط</label><select id="ml" class="select" name="line_id" required>${lines.map((l) => html`<option value="${l.id}" ${l.id == lineId ? "selected" : ""}>${l.name}</option>`)}</select></div>`
            : html`<div class="field"><label>اسم الخط</label><input class="input" value="${u.line ? u.line.name : ""}" disabled></div>`}
          <div class="field"><label>المشرف المسؤول</label><input class="input" id="msup" value="${ab ? supOf(lineId) : u.full_name}" disabled></div>
          <div class="field"><label>رقم العضوية</label><input class="input" dir="ltr" value="${edit ? m.member_no : "يُنشأ تلقائياً عند الحفظ"}" disabled></div>
          <div class="field full"><label class="chk"><input type="checkbox" name="wa_consent" ${edit && m.wa_consent ? "checked" : ""}> أوافق على استقبال تنبيهات واتساب</label>
            <span class="hint">اختياري تماماً وليس شرطاً للتسجيل، ويمكن تغييره لاحقاً. لا يُرسَل أي تنبيه لمن لم يوافق.${edit && m.wa_consent_at ? " موافقته مسجّلة في " + App.fmtTime(m.wa_consent_at) + "." : ""}${edit && m.wa_withdrawn_at ? " سُحبت موافقته في " + App.fmtTime(m.wa_withdrawn_at) + "." : ""}</span></div>
          <div class="field full"><label class="chk"><input type="checkbox" name="sms_consent" ${edit && m.sms_consent ? "checked" : ""}> أوافق على استقبال رسائل SMS للتذكير بالمناسبات</label><span class="hint">موافقة مستقلة عن واتساب، وغير مفعّلة تلقائياً.</span></div>
          <div class="full">${App.photoPickerHtml("الصورة الشخصية")}</div>
          <div class="full"><div id="msg" class="alert err" hidden></div></div></form>`,
        foot: html`<button class="btn" id="save" data-busy="جارٍ الحفظ…">${edit ? "حفظ التعديلات" : "تسجيل العضو"}</button><button class="btn ghost" data-close>إلغاء</button>${!edit ? html`<span class="hint">تُحفظ المسودة تلقائياً على هذا الجهاز</span>` : ""}`,
      });
      const form = $("#mf", mod.el), getPhoto = App.photoPicker(form, { currentUrl: edit ? App.memberPhoto(m) : null });
      if (ab) $("#ml", mod.el).onchange = (e) => ($("#msup", mod.el).value = supOf(e.target.value));
      if (!edit) form.addEventListener("input", () => { const fd = new FormData(form); try { localStorage.setItem(DRAFT, JSON.stringify({ full_name: val(fd, "full_name"), region: val(fd, "region"), age: val(fd, "age"), line_id: val(fd, "line_id"), phone: val(fd, "phone") })); } catch { /* */ } });
      const send = async (force) => {
        const fd = new FormData(form), msg = $("#msg", mod.el); msg.hidden = true;
        const out = new FormData();
        if (!edit && !val(fd, "phone")) { msg.textContent = "رقم الجوال مطلوب لتسجيل العضو"; msg.hidden = false; $("#mp", mod.el).focus(); return; }
        ["full_name", "region", "age", "phone"].forEach((k) => out.append(k, val(fd, k)));
        out.append("wa_consent", fd.has("wa_consent") ? "1" : "0");
        out.append("sms_consent", fd.has("sms_consent") ? "1" : "0");
        if (ab) out.append("line_id", val(fd, "line_id"));
        if (force) out.append("force", "1");
        const ph = getPhoto(); if (ph) out.append("photo", ph, "photo.jpg");
        try {
          const r = await api(edit ? "/members/" + m.id : "/members", { method: edit ? "PUT" : "POST", form: out });
          if (!edit) localStorage.removeItem(DRAFT);
          mod.close();
          // النجاح يُعلَن فقط بعد تأكيد الخادم؛ أما إن حُفظ على الجهاز بانتظار الاتصال فنقولها صراحةً
          if (r && r.queued) toast("حُفظ على هذا الجهاز وسيُرسَل تلقائياً عند عودة الاتصال", "warn", 5000);
          else toast(edit ? "تم حفظ التعديلات" : "تم تسجيل العضو وإنشاء رقم العضوية");
          reload();   // تحديث القائمة في الخلفية: لا ينتظره المستخدم بعد تأكيد الحفظ
        } catch (err) {
          if (err.data && err.data.code === "duplicate") {
            const list = err.data.matches.map((x) => (x.full_name ? `${x.full_name} — رقم ${x.member_no} — ${x.line_name}` : `يوجد اسم مطابق في ${x.line_name}`));
            if (await confirm(html`<p>${err.message}</p><ul>${list.map((t) => html`<li>${t}</li>`)}</ul>`, { okText: "نعم، هذا شخص مختلف — تابع", title: "تنبيه: احتمال تكرار" })) return send(true);
          } else { msg.textContent = err.message; msg.hidden = false; }
        }
      };
      $("#save", mod.el).onclick = (e) => busy(e.currentTarget, () => send(false));
    }

    // ---------- عرض عضو
    async function viewModal(id) {
      const [{ member: m }, { events }] = await Promise.all([api("/members/" + id), api(`/members/${id}/attendance`)]).catch((e) => { toast(e.message, "err"); return [{}, {}]; });
      if (!m) return;
      const mod = modal({
        wide: true, title: "بيانات العضو",
        body: html`<div class="row" style="align-items:flex-start;gap:1.2rem">${App.avatar(App.memberPhoto(m), m.full_name, "lg sq")}
          <div class="grow"><h2>${m.full_name}</h2><p class="muted">رقم العضوية: <b class="num">${m.member_no}</b> ${m.active ? html`<span class="badge ok">نشط</span>` : html`<span class="badge err">معطّل</span>`}</p>
          <div class="form-grid" style="margin-top:.8rem"><div><span class="label">المنطقة</span><div>${m.region}</div></div><div><span class="label">العمر</span><div>${m.age}</div></div>
          <div><span class="label">الخط</span><div>${m.line_name}</div></div><div><span class="label">المشرف المسؤول</span><div>${m.supervisor_name || "—"}</div></div>
          <div><span class="label">تاريخ التسجيل</span><div>${App.fmtDate(m.created_at)}</div></div>
          <div><span class="label">رقم الجوال</span><div>${m.phone ? html`<span dir="ltr">${App.fmtPhoneLocal(m.phone)}</span>` : html`<span class="badge warn">غير مسجّل</span>`}</div></div>
          <div><span class="label">تنبيهات واتساب</span><div>${m.wa_consent ? html`<span class="badge ok">موافق</span> <span class="small muted">${m.wa_consent_at ? App.fmtTime(m.wa_consent_at) : ""}</span>` : html`<span class="badge gray">غير موافق</span>${m.wa_withdrawn_at ? html` <span class="small muted">سُحبت ${App.fmtTime(m.wa_withdrawn_at)}</span>` : ""}`}</div></div></div></div></div>
          <h3 style="margin:1.2rem 0 .6rem">سجل الحضور</h3><div class="table-wrap"><table class="t"><thead><tr><th>المناسبة</th><th class="c">الحضور</th><th>الوقت</th><th>سجّله</th></tr></thead><tbody>
          ${events.map((e) => html`<tr><td>${e.name}</td><td class="c">${e.scanned_at ? html`<span class="badge ok">حاضر</span>` : html`<span class="badge gray">لم يحضر</span>`}</td><td>${e.scanned_at ? App.fmtTime(e.scanned_at) : "—"}</td><td>${e.scanned_by_name || "—"}</td></tr>`)}</tbody></table></div>`,
        foot: html`${m.active ? html`<a class="btn" href="#/cards?ids=${m.id}" data-close>${icon("id")} طباعة البطاقة</a>` : ""}<button class="btn ghost" id="ed">${icon("edit")} تعديل</button>
          ${ab && cn("edit") ? html`<button class="btn ${m.active ? "danger" : "ghost"}" id="tg">${m.active ? "تعطيل العضو" : "إعادة تفعيل"}</button>` : ""}<button class="btn ghost" data-close>إغلاق</button>`,
      });
      $("#ed", mod.el).onclick = () => { mod.close(); formModal(m); };
      const tg = $("#tg", mod.el);
      if (tg) tg.onclick = async () => {
        if (!m.active || (await confirm(`تعطيل ${m.full_name}؟ لن يظهر في الإحصائيات ولن يُقبل مسح بطاقته. يمكن إعادة تفعيله لاحقاً.`, { okText: "تعطيل", danger: true })))
          busy(tg, async () => { await api(`/members/${m.id}/active`, { method: "POST", body: { active: !m.active } }); mod.close(); toast(m.active ? "تم التعطيل" : "تمت إعادة التفعيل"); load(); });
      };
    }
  });
})();
