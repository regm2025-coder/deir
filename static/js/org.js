/* نظام الدير — الهيكل الإداري وإدارة الصلاحيات */
(() => {
  "use strict";
  const { html, $, $$, icon, api, toast, busy, modal, confirm } = App;
  const fv = (fd, k) => String(fd.get(k) || "").trim();

  // ============ الهيكل الإداري
  App.route("/org", async (view) => {
    App.setTitle("الهيكل الإداري");
    const u = App.state.user, isGen = u.role === "abbot";
    async function load() {
      const d = await api("/org");
      const byId = Object.fromEntries(d.officials.map((o) => [o.id, o]));
      view.innerHTML = html`<div class="page-head"><div><h1>الهيكل الإداري</h1><p>المناصب والمسؤولون في الدير</p></div>
        <div class="row">${d.can.add ? html`<button class="btn" id="addo">${icon("plus")} إضافة مسؤول</button><button class="btn ghost" id="addp">${icon("plus")} إضافة منصب</button>` : ""}</div></div>
        <div class="org-grid">${d.departments.map((dep) => html`<section class="card org-dep">
          <div class="card-head"><h3>${dep.label}</h3></div>
          ${dep.note ? html`<div class="alert info small">${dep.note}</div>` : ""}
          ${dep.positions.length ? dep.positions.map((p) => html`<div class="org-pos"><b>${p.title}</b>
            <div class="org-holders">${p.holders.length ? p.holders.map((h) => html`<span class="badge ${h.active ? "" : "gray"}">${h.full_name}</span>`) : html`<span class="muted small">شاغر</span>`}</div></div>`) : html`<p class="muted small">لا مناصب</p>`}
        </section>`)}</div>
        <div class="card" style="margin-top:1rem"><div class="card-head"><h3>المسؤولون</h3></div><div class="table-wrap"><table class="table"><thead><tr><th>الاسم</th><th>المناصب</th><th>الحالة</th><th>حساب الدخول</th><th></th></tr></thead><tbody>
          ${d.officials.map((o) => html`<tr><td data-l="الاسم"><b>${o.full_name}</b></td>
            <td data-l="المناصب">${o.position_ids.map((i) => (d.positions.find((p) => p.id === i) || {}).title).filter(Boolean).join(" • ")}</td>
            <td data-l="الحالة"><span class="badge ${o.active ? "ok" : "gray"}">${o.active ? "نشط" : "معطّل"}</span></td>
            <td data-l="الحساب">${o.has_account ? html`<span class="badge ok">له حساب</span>` : html`<span class="badge warn">بلا حساب</span>`}</td>
            <td><div class="row">${d.can.edit ? html`<button class="btn sm ghost" data-edit="${o.id}">${icon("edit")} تعديل</button>` : ""}
              ${isGen && !o.has_account ? html`<button class="btn sm" data-acc="${o.id}">${icon("key")} إنشاء حساب</button>` : ""}
              ${isGen && o.has_account ? html`<button class="btn sm ghost" data-accedit="${o.id}">${icon("key")} الحساب</button>` : ""}
              ${isGen ? html`<a class="btn sm ghost" href="#/permissions?id=${o.id}">الصلاحيات</a>` : ""}</div></td></tr>`)}</tbody></table></div></div>`.s;
      if (d.can.add) {
        $("#addo").onclick = () => officialModal(null, d);
        $("#addp").onclick = () => positionModal(d);
      }
      $$("[data-edit]").forEach((b) => (b.onclick = () => officialModal(byId[b.dataset.edit], d)));
      $$("[data-acc]").forEach((b) => (b.onclick = () => accountModal(byId[b.dataset.acc], false)));
      $$("[data-accedit]").forEach((b) => (b.onclick = () => accountModal(byId[b.dataset.accedit], true)));
    }
    function posChecks(d, sel) {
      return html`<div class="field full"><label>المناصب (يمكن اختيار أكثر من منصب لنفس الشخص)</label><div class="checks">
        ${d.positions.map((p) => html`<label class="chk"><input type="checkbox" name="pos" value="${p.id}" ${sel.includes(p.id) ? "checked" : ""}> ${p.title}</label>`)}</div></div>`;
    }
    function officialModal(o, d) {
      const edit = !!o;
      const m = modal({
        title: edit ? "تعديل: " + o.full_name : "إضافة مسؤول",
        body: html`<form id="of" class="form-grid"><div class="field full"><label>الاسم الكامل</label><input class="input" name="full_name" required value="${edit ? o.full_name : ""}"></div>
          ${posChecks(d, edit ? o.position_ids : [])}
          ${edit ? html`<div class="field full"><label class="chk"><input type="checkbox" name="active" ${o.active ? "checked" : ""}> نشط (تعطيله يوقف دخوله أيضاً)</label></div>` : ""}
          <div class="full"><div id="msg" class="alert err" hidden></div></div></form>`,
        foot: html`<button class="btn" id="save">حفظ</button>${edit && d.can.delete && !o.has_account ? html`<button class="btn danger" id="del">حذف</button>` : ""}<button class="btn ghost" data-close>إلغاء</button>`,
      });
      const body = () => { const fd = new FormData($("#of", m.el)); return { full_name: fv(fd, "full_name"), position_ids: fd.getAll("pos").map(Number), ...(edit ? { active: fd.has("active") } : {}) }; };
      $("#save", m.el).onclick = (e) => busy(e.currentTarget, async () => {
        const msg = $("#msg", m.el); msg.hidden = true;
        try { await api(edit ? "/org/officials/" + o.id : "/org/officials", { method: edit ? "PUT" : "POST", body: body() }); m.close(); toast("تم الحفظ"); load(); }
        catch (err) { msg.textContent = err.message; msg.hidden = false; }
      });
      const del = $("#del", m.el);
      if (del) del.onclick = async () => { if (await confirm(`حذف ${o.full_name}؟`, { okText: "حذف", danger: true })) busy(del, async () => { try { await api("/org/officials/" + o.id, { method: "DELETE" }); m.close(); toast("تم الحذف"); load(); } catch (err) { toast(err.message); } }); };
    }
    function positionModal(d) {
      const m = modal({
        title: "إضافة منصب",
        body: html`<form id="pf" class="form-grid"><div class="field"><label>اسم المنصب</label><input class="input" name="title" required></div>
          <div class="field"><label>القسم</label><select class="select" name="department">${d.departments.map((x) => html`<option value="${x.code}">${x.label}</option>`)}</select></div>
          <div class="full"><div id="msg" class="alert err" hidden></div></div></form>`,
        foot: html`<button class="btn" id="save">حفظ</button><button class="btn ghost" data-close>إلغاء</button>`,
      });
      $("#save", m.el).onclick = (e) => busy(e.currentTarget, async () => {
        const fd = new FormData($("#pf", m.el)), msg = $("#msg", m.el); msg.hidden = true;
        try { await api("/org/positions", { method: "POST", body: { title: fv(fd, "title"), department: fd.get("department") } }); m.close(); toast("تمت الإضافة"); load(); }
        catch (err) { msg.textContent = err.message; msg.hidden = false; }
      });
    }
    function accountModal(o, edit) {
      const m = modal({
        title: (edit ? "حساب الدخول: " : "إنشاء حساب دخول: ") + o.full_name,
        body: html`<form id="af" class="form-grid"><div class="field"><label>رقم الجوال (اسم الدخول)</label><input class="input" name="phone" inputmode="tel" dir="ltr" value="${edit && o.phone ? o.phone : ""}" required></div>
          <div class="field"><label>${edit ? "كلمة مرور مؤقتة جديدة (اختياري)" : "كلمة مرور مؤقتة"}</label><input class="input" name="password" type="text" dir="ltr" autocomplete="off" ${edit ? "" : "required"}></div>
          ${edit ? html`<div class="field full"><label class="chk"><input type="checkbox" name="active" ${o.account && o.account.active ? "checked" : ""}> الحساب مفعّل</label></div>` : ""}
          <div class="full"><p class="muted small">يُطلب من المسؤول تغيير كلمة المرور عند أول دخول. حساب واحد لكل شخص مهما تعددت مناصبه.</p><div id="msg" class="alert err" hidden></div></div></form>`,
        foot: html`<button class="btn" id="save">حفظ</button><button class="btn ghost" data-close>إلغاء</button>`,
      });
      $("#save", m.el).onclick = (e) => busy(e.currentTarget, async () => {
        const fd = new FormData($("#af", m.el)), msg = $("#msg", m.el); msg.hidden = true;
        try {
          if (edit) {
            const b = { active: fd.has("active") }; if (fv(fd, "phone")) b.phone = fv(fd, "phone"); if (fd.get("password")) b.new_password = fd.get("password");
            await api(`/org/officials/${o.id}/account`, { method: "PUT", body: b });
          } else await api(`/org/officials/${o.id}/account`, { method: "POST", body: { phone: fv(fd, "phone"), password: fd.get("password") } });
          m.close(); toast("تم الحفظ"); load();
        } catch (err) { msg.textContent = err.message; msg.hidden = false; }
      });
    }
    await load();
  }, { roles: ["abbot", "official"], perm: [["org", "view"]] });

  // ============ إدارة الصلاحيات (المشرف العام فقط)
  App.route("/permissions", async (view, q) => {
    App.setTitle("إدارة الصلاحيات");
    let sel = Number(q.id) || null, data;
    async function load() {
      data = await api("/permissions");
      if (!sel || !data.officials.find((o) => o.id === sel)) sel = data.officials[0] && data.officials[0].id;
      draw();
    }
    async function setPerm(body) {
      try { await api("/permissions/" + sel, { method: "PUT", body }); await load(); toast("تم تحديث الصلاحيات"); } catch (err) { toast(err.message); }
    }
    function draw() {
      const o = data.officials.find((x) => x.id === sel);
      view.innerHTML = html`<div class="page-head"><div><h1>إدارة الصلاحيات</h1><p>افتح أو أغلق أي صلاحية لأي مسؤول في أي وقت. كل تغيير يُسجَّل باسمك ووقته.</p></div></div>
        <div class="perm-layout"><aside class="card perm-list"><div class="card-head"><h3>المسؤولون</h3></div>
          ${data.officials.map((x) => html`<button class="perm-off ${x.id === sel ? "active" : ""}" data-sel="${x.id}"><b>${x.full_name}</b><span class="small muted">${x.positions.join(" • ") || "بلا منصب"}</span>
            <span class="badge ${x.has_account ? "ok" : "warn"}">${x.has_account ? "له حساب" : "بلا حساب"}</span></button>`)}</aside>
        <div class="perm-main">${o ? html`<div class="card"><div class="card-head"><div><h2>${o.full_name}</h2><p class="muted">${o.positions.join(" • ")}</p></div>
            <div class="row"><button class="btn ghost sm" data-preset="none">إغلاق الكل</button><button class="btn ghost sm" data-preset="view">اطلاع فقط</button><button class="btn sm" data-preset="all">فتح الكل</button></div></div>
            ${!o.has_account ? html`<div class="alert warn">لا يملك هذا المسؤول حساب دخول بعد، فلن تُطبَّق الصلاحيات حتى تنشئ له حساباً من صفحة الهيكل الإداري.</div>` : ""}
            ${!o.active ? html`<div class="alert err">هذا المسؤول معطّل، فكل صلاحياته موقوفة.</div>` : ""}
            <div class="table-wrap"><table class="table perm-table"><thead><tr><th>القسم</th>${Object.keys(data.actions).map((a) => html`<th class="c">${data.actions[a]}</th>`)}</tr></thead><tbody>
              ${data.sections.map((s) => html`<tr><td data-l="القسم"><b>${s.label}</b><div class="row" style="gap:.3rem;margin-top:.2rem"><button class="link-btn small" data-sec="${s.code}" data-v="all">فتح</button><button class="link-btn small" data-sec="${s.code}" data-v="none">إغلاق</button></div></td>
                ${Object.keys(data.actions).map((a) => {
                  if (!s.actions.includes(a)) return html`<td class="c na" data-l="${data.actions[a]}" aria-label="غير متاح">—</td>`;
                  const on = (o.grants[s.code] || []).includes(a);
                  return html`<td class="c" data-l="${data.actions[a]}"><button class="tgl ${on ? "on" : "off"}" data-sec="${s.code}" data-act="${a}" aria-pressed="${on}" aria-label="${s.label}: ${data.actions[a]}">${on ? "مسموح" : "ممنوع"}</button></td>`;
                })}</tr>`)}</tbody></table></div>
            <p class="muted small">الإضافة والتعديل والحذف والطباعة والاعتماد لا تعمل دون «الاطلاع» في القسم نفسه، لذا يُفتح الاطلاع تلقائياً. حسابك أنت (المشرف العام) غير مقيَّد.</p></div>
          <div class="card" style="margin-top:1rem"><div class="card-head"><h3>آخر تغييرات الصلاحيات</h3></div><div id="plog" class="muted small">جارٍ التحميل…</div></div>` : html`<div class="empty"><p>لا يوجد مسؤولون</p></div>`}</div></div>`.s;
      $$("[data-sel]").forEach((b) => (b.onclick = () => { sel = Number(b.dataset.sel); draw(); }));
      $$("[data-preset]").forEach((b) => (b.onclick = async () => {
        if (b.dataset.preset === "all" && !(await confirm("فتح كل الصلاحيات لهذا المسؤول؟", { okText: "فتح الكل" }))) return;
        setPerm({ preset: b.dataset.preset });
      }));
      $$("button.tgl").forEach((b) => (b.onclick = () => {
        const cur = new Set(o.grants[b.dataset.sec] || []); const a = b.dataset.act;
        cur.has(a) ? cur.delete(a) : cur.add(a);
        if (a === "view" && !cur.has("view")) cur.clear(); // إغلاق الاطلاع يغلق القسم كله
        setPerm({ section: b.dataset.sec, actions: [...cur] });
      }));
      $$("button[data-v]").forEach((b) => (b.onclick = () => {
        const s = data.sections.find((x) => x.code === b.dataset.sec);
        setPerm({ section: s.code, actions: b.dataset.v === "all" ? s.actions : [] });
      }));
      if (o) api("/permissions/log").then((r) => {
        const el = $("#plog"); if (!el) return;
        const rows = r.items.filter((i) => String(i.official_id) === String(sel));
        el.innerHTML = rows.length ? html`<ul class="plog">${rows.slice(0, 15).map((i) => html`<li><b>${i.section_label || ""}</b>: ${i.added && i.added.length ? "فُتح ← " + i.added.join("، ") + " " : ""}${i.removed && i.removed.length ? "أُغلق ← " + i.removed.join("، ") : ""}
          <span class="muted"> — ${i.by} • ${App.fmtTime(i.ts)}</span></li>`)}</ul>`.s : "لا تغييرات مسجّلة بعد.";
      }).catch(() => {});
    }
    await load();
  }, { roles: ["abbot"] });
})();
