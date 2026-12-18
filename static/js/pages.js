/* نظام الدير — الصفحات: الدخول، لوحة التحكم، المشرفون، الملف، المناسبات، التقارير، السجل، الإعدادات */
(() => {
  "use strict";
  const { html, raw, $, $$, icon, api, toast, busy, modal, confirm, esc } = App;
  const submit = (form, fn) => form.addEventListener("submit", (e) => { e.preventDefault(); busy(form.querySelector("[type=submit]"), () => fn(new FormData(form))); });
  const fieldVal = (fd, k) => String(fd.get(k) || "").trim();

  // ============ الدخول والإعداد الأول
  App.pages.auth = () => {
    const st = App.state;
    const setup = st.setup && st.setup.needed && !st.offlineLogin;
    $("#app").innerHTML = html`<div class="auth"><div class="auth-card">
      <img class="logo" src="${App.logoUrl()}" alt="">
      <h1>${st.name}</h1><p class="sub">${setup ? "الإعداد الأول: أنشئ حساب مشرف الدير" : st.offlineLogin ? "وضع عدم الاتصال — سجّل الدخول بحسابك المحفوظ على هذا الجهاز" : "تسجيل الدخول إلى نظام الدير"}</p>
      <form id="f" class="stack" autocomplete="on" novalidate>
        ${setup ? html`<div class="field"><label for="fn">الاسم الكامل</label><input id="fn" class="input" name="full_name" required autocomplete="name"></div>` : ""}
        <div class="field"><label for="un">${setup ? "اسم المستخدم" : "رقم الجوال"}</label><input id="un" class="input" dir="ltr" name="username" required autocomplete="${setup ? "username" : "tel"}" ${setup ? "" : html`inputmode="tel" placeholder="777123456"`} autocapitalize="none" spellcheck="false">${setup ? "" : html`<span class="hint">مشرف الدير الرئيسي يمكنه إدخال اسم المستخدم بدلاً من الرقم</span>`}</div>
        <div class="field"><label for="pw">كلمة المرور</label><input id="pw" class="input" dir="ltr" type="password" name="password" required autocomplete="${setup ? "new-password" : "current-password"}"></div>
        ${setup ? html`<div class="field"><label for="pw2">تأكيد كلمة المرور</label><input id="pw2" class="input" dir="ltr" type="password" name="password2" autocomplete="new-password"><span class="hint">8 أحرف على الأقل</span></div>
          ${st.setup.codeRequired ? html`<div class="field"><label for="sc">رمز الإعداد (من إعدادات الخادم)</label><input id="sc" class="input" dir="ltr" name="setup_code" autocomplete="off"></div>` : ""}` : ""}
        <div id="msg" class="alert err" hidden></div>
        <button class="btn lg block" type="submit">${setup ? "إنشاء الحساب والدخول" : "دخول"}</button>
      </form></div></div>`.s;
    const f = $("#f"), msg = $("#msg");
    const fail = (t) => { msg.textContent = t; msg.hidden = false; };
    f.addEventListener("submit", (e) => {
      e.preventDefault(); msg.hidden = true;
      const fd = new FormData(f);
      busy($("[type=submit]", f), async () => {
        try {
          if (setup) {
            if (fieldVal(fd, "password") !== fieldVal(fd, "password2")) return fail("كلمتا المرور غير متطابقتين");
            await api("/setup", { method: "POST", body: { username: fieldVal(fd, "username"), full_name: fieldVal(fd, "full_name"), password: fd.get("password"), setup_code: fieldVal(fd, "setup_code") } });
          }
          if (st.offlineLogin) {
            const o = await App.off.login(fieldVal(fd, "username"), fd.get("password"));
            if (!o.ok) return fail(o.msg);
            st.offlineLogin = false; location.hash = App.state.user && App.state.user.role === "line_supervisor" ? "#/scan" : "#/dashboard"; App.route_(); return;
          }
          const r = await api("/login", { method: "POST", body: { phone: fieldVal(fd, "username"), password: fd.get("password") } });
          App.state.csrf = r.csrf; await App.refreshSession(); App.state.setup = { needed: false };
          App.off && App.off.afterLogin(r.user, fd.get("password"));
          location.hash = "#/dashboard"; App.route_();
        } catch (err) { fail(err.message); }
      });
    });
  };

  App.pages.forcePassword = () => {
    $("#app").innerHTML = html`<div class="auth"><div class="auth-card"><img class="logo" src="${App.logoUrl()}" alt="">
      <h1>تغيير كلمة المرور</h1><p class="sub">لأمان حسابك، اختر كلمة مرور جديدة قبل المتابعة</p>
      <form id="f" class="stack"><div class="field"><label>كلمة المرور الحالية</label><input class="input" dir="ltr" type="password" name="old" autocomplete="current-password" required></div>
      <div class="field"><label>كلمة المرور الجديدة</label><input class="input" dir="ltr" type="password" name="n1" autocomplete="new-password" required><span class="hint">8 أحرف على الأقل</span></div>
      <div class="field"><label>تأكيد الجديدة</label><input class="input" dir="ltr" type="password" name="n2" autocomplete="new-password" required></div>
      <div id="msg" class="alert err" hidden></div>
      <button class="btn lg block" type="submit">حفظ ومتابعة</button><button class="btn ghost block" type="button" id="out">تسجيل الخروج</button></form></div></div>`.s;
    $("#out").onclick = App.logout;
    const f = $("#f"), msg = $("#msg");
    f.addEventListener("submit", (e) => {
      e.preventDefault(); const fd = new FormData(f); msg.hidden = true;
      busy($("[type=submit]", f), async () => {
        if (fd.get("n1") !== fd.get("n2")) { msg.textContent = "كلمتا المرور غير متطابقتين"; msg.hidden = false; return; }
        try {
          await api("/password", { method: "POST", body: { old_password: fd.get("old"), new_password: fd.get("n1") } });
          App.off && App.off.updatePassword(fd.get("n1"));
          App.state.user.must_change_password = false; toast("تم تغيير كلمة المرور"); location.hash = "#/dashboard"; App.route_();
        } catch (err) { msg.textContent = err.message; msg.hidden = false; }
      });
    });
  };

  // ============ لوحة التحكم
  App.route("/dashboard", async (view) => {
    App.setTitle("لوحة التحكم");
    const u = App.state.user, ab = u.role !== "line_supervisor";
    if (!App.can("reports", "view") && u.role === "official") {
      App.setTitle("لوحة التحكم");
      const pr = u.perms || {};
      view.innerHTML = html`<div class="page-head"><div><h1>مرحباً ${u.full_name}</h1><p>${(u.official && u.official.positions.join(" • ")) || ""}</p></div></div>
        <div class="card"><h3>صلاحياتك الحالية</h3>${Object.keys(pr).length ? html`<p class="muted">${Object.keys(pr).length} قسماً مفتوحاً لك. استخدم القائمة للوصول إليها.</p>` : html`<p class="muted">لم تُمنح صلاحيات بعد. يمكن لمشرف الدير فتحها لك في أي وقت.</p>`}</div>`;
      return;
    }
    const s = await api("/stats");
    const maxM = Math.max(1, ...s.per_line.map((l) => l.members));
    view.innerHTML = html`
      <div class="page-head"><div><h1>لوحة التحكم</h1><p>مرحباً ${u.full_name}${!ab && u.line ? " — " + u.line.name : ""}</p></div>
        <div class="row"><a class="btn" href="#/scan" ${App.can("attendance","add")||App.state.user.role==="line_supervisor"?"":"hidden"}>${icon("scan")} مسح الحضور</a><a class="btn ghost" href="#/members?add=1" ${App.can("members","add")?"":"hidden"}>${icon("plus")} إضافة عضو</a>
        <button class="icon-btn" id="rf" title="تحديث" aria-label="تحديث">${icon("refresh")}</button></div></div>
      <div class="tiles">
        <div class="tile"><div class="k">${icon("users")} ${ab ? "إجمالي الأعضاء المسجلين" : "أعضاء خطك"}</div><div class="v">${s.members_total}</div></div>
        ${ab ? html`<div class="tile"><div class="k">${icon("shield")} مشرفو الخطوط</div><div class="v">${s.supervisors_total}</div></div>
          <div class="tile"><div class="k">${icon("line")} عدد الخطوط</div><div class="v">${s.lines_total}</div></div>` : ""}
        <div class="tile"><div class="k">${icon("chart")} أعلى نسبة حضور</div><div class="v">${Math.max(0, ...s.per_event.map((e) => e.rate))}%</div></div>
      </div>
      <section class="card" style="margin-top:1.4rem"><div class="card-head"><h2>الحضور حسب المناسبة</h2><a href="#/reports">التقارير التفصيلية ←</a></div>
        <div class="events-grid">${s.per_event.map((e) => html`<div class="ev"><h3><span>${e.name}</span>${e.is_open ? html`<span class="badge ok">مفتوح</span>` : html`<span class="badge gray">مغلق</span>`}</h3>
          ${e.event_date ? html`<div class="small muted">${App.fmtDate(e.event_date)}</div>` : ""}
          <div class="nums"><div><b>${e.present}</b><span>حاضر</span></div><div><b>${e.absent}</b><span>غائب</span></div><div><b>${e.rate}%</b><span>نسبة الحضور</span></div></div>
          <div class="meter" role="progressbar" aria-valuenow="${e.rate}" aria-valuemin="0" aria-valuemax="100"><i style="width:${e.rate}%"></i></div></div>`)}</div></section>
      <section class="card" style="margin-top:1.4rem"><div class="card-head"><h2>الأعضاء في كل خط</h2></div>
        ${s.per_line.length ? html`<div class="bars">${s.per_line.map((l) => html`<a class="b" href="#/reports?tab=line&line=${l.id}" style="color:inherit;text-decoration:none">
          <span><b>${l.name}</b><br><span class="small muted">${l.supervisor_name || "بلا مشرف"}</span></span>
          <div class="meter"><i style="width:${(100 * l.members) / maxM}%"></i></div><span class="n">${l.members}</span></a>`)}</div>`
          : html`<div class="empty">${icon("users")}<p>لا توجد خطوط بعد${ab ? ". ابدأ بإضافة مشرف خط من «المشرفون والخطوط»." : "."}</p></div>`}</section>`.s;
    $("#rf").onclick = App.route_;
  });

  // ============ المشرفون والخطوط (مشرف الدير)
  App.route("/supervisors", async (view) => {
    App.setTitle("المشرفون والخطوط");
    async function load() {
      const [{ lines }, { supervisors }] = await Promise.all([api("/lines"), api("/supervisors")]);
      const orphan = supervisors.filter((s) => !s.line_id);
      view.innerHTML = html`<div class="page-head"><div><h1>المشرفون والخطوط</h1><p>إضافة مشرفي الخطوط وإدارة حساباتهم وخطوطهم</p></div>
        <div class="row"><button class="btn" id="addsup" ${App.can("supervisors","add")?"":"hidden"}>${icon("plus")} إضافة مشرف وخط</button><button class="btn ghost" id="addline" ${App.can("lines","add")?"":"hidden"}>${icon("plus")} خط بدون مشرف</button></div></div>
        <div class="table-wrap"><table class="t stack-m"><thead><tr><th>الخط</th><th>المنطقة</th><th>المشرف</th><th class="c">الأعضاء</th><th class="c">الحالة</th><th></th></tr></thead><tbody>
        ${lines.map((l) => html`<tr><td class="first" data-l="الخط"><b>${l.name}</b></td><td data-l="المنطقة">${l.region || "—"}</td>
          <td data-l="المشرف">${l.supervisor_id ? html`<div class="who-cell">${App.avatar(l.supervisor_has_photo ? `/api/users/${l.supervisor_id}/photo` : null, l.supervisor_name, "sm")}<div><b>${l.supervisor_name}</b><span class="num" dir="ltr">${App.fmtPhone(l.supervisor_phone)}</span></div></div>` : html`<span class="muted">بلا مشرف</span>`}</td>
          <td class="c" data-l="الأعضاء">${l.members_count}</td>
          <td class="c" data-l="الحالة">${l.supervisor_id ? (l.supervisor_active ? html`<span class="badge ok">نشط</span>` : html`<span class="badge err">معطّل</span>`) : html`<span class="badge gray">—</span>`}</td>
          <td><div class="row" style="gap:.4rem">${l.supervisor_id ? html`<button class="btn sm ghost" data-sup="${l.supervisor_id}">${icon("edit")} المشرف</button>` : ""}
            <button class="btn sm ghost" data-line="${l.id}">${icon("line")} الخط</button>
            <a class="btn sm ghost" href="#/members?line_id=${l.id}">${icon("users")} الأعضاء</a></div></td></tr>`)}
        ${orphan.map((s) => html`<tr><td data-l="الخط"><span class="muted">بلا خط</span></td><td>—</td><td data-l="المشرف"><b>${s.full_name}</b> <span class="num muted" dir="ltr">${App.fmtPhone(s.phone)}</span></td><td class="c">0</td>
          <td class="c">${s.active ? html`<span class="badge ok">نشط</span>` : html`<span class="badge err">معطّل</span>`}</td><td><button class="btn sm ghost" data-sup="${s.id}">${icon("edit")} المشرف</button></td></tr>`)}
        </tbody></table>${lines.length || orphan.length ? "" : html`<div class="empty">${icon("shield")}<p>لم تُضف خطوط بعد</p></div>`}</div>`.s;
      $("#addsup").onclick = () => supModal(null);
      $("#addline").onclick = () => lineModal(null);
      $$("[data-sup]").forEach((b) => (b.onclick = () => supModal(supervisors.find((s) => s.id == b.dataset.sup))));
      $$("[data-line]").forEach((b) => (b.onclick = () => lineModal(lines.find((l) => l.id == b.dataset.line), supervisors)));
    }
    const genPw = () => { const a = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"; const r = crypto.getRandomValues(new Uint32Array(10)); return [...r].map((x) => a[x % a.length]).join("") + "#7"; };
    function supModal(s) {
      const edit = !!s;
      const m = modal({
        title: edit ? "تعديل المشرف: " + s.full_name : "إضافة مشرف خط وخطه",
        body: html`<form id="sf" class="form-grid" novalidate>
          <div class="field"><label>الاسم الكامل للمشرف</label><input class="input" name="full_name" required value="${edit ? s.full_name : ""}"></div>
          <div class="field"><label>رقم الجوال (للدخول)</label><input class="input" dir="ltr" name="phone" type="tel" inputmode="tel" required autocomplete="off" placeholder="777123456" value="${edit && s.phone ? App.fmtPhone(s.phone) : ""}">${edit && !s.phone ? html`<span class="hint">حساب قديم بلا رقم جوال: أضف الرقم ليدخل به</span>` : ""}</div>
          <div class="field"><label>اسم الخط</label><input class="input" name="line_name" required value="${edit ? s.line_name || "" : ""}" ${edit && !s.line_id ? "disabled" : ""}></div>
          <div class="field"><label>المنطقة</label><input class="input" name="region" required value="${edit ? s.region || "" : ""}" ${edit && !s.line_id ? "disabled" : ""}></div>
          <div class="field full"><label>${edit ? "كلمة مرور جديدة (اتركها فارغة بلا تغيير)" : "كلمة المرور المؤقتة"}</label>
            <div class="row"><input class="input grow" dir="ltr" name="password" id="pwf" autocomplete="new-password" ${edit ? "" : "required"} style="flex:1">
            <button type="button" class="btn ghost sm" id="gen">${icon("key")} توليد</button></div>
            <span class="hint">سيُطلب من المشرف تغييرها عند أول دخول. سلّمها له بشكل آمن.</span></div>
          ${edit ? html`<div class="field full"><label class="switch"><input type="checkbox" name="active" ${s.active ? "checked" : ""}> الحساب نشط (يستطيع الدخول)</label></div>` : ""}
          <div class="full">${App.photoPickerHtml("صورة المشرف (اختياري)")}</div>
          <div class="full"><div id="msg" class="alert err" hidden></div></div></form>`,
        foot: html`<button class="btn" id="save">${edit ? "حفظ التعديلات" : "إنشاء الحساب"}</button><button class="btn ghost" data-close>إلغاء</button>`,
      });
      const f = $("#sf", m.el), getPhoto = App.photoPicker(f, { currentUrl: edit && s.has_photo ? `/api/users/${s.id}/photo` : null });
      $("#gen", m.el).onclick = () => { const p = $("#pwf", m.el); p.value = genPw(); p.select(); };
      $("#save", m.el).onclick = (e) => busy(e.currentTarget, async () => {
        const fd = new FormData(f), msg = $("#msg", m.el); msg.hidden = true;
        try {
          let id = s && s.id;
          if (edit) {
            const body = { full_name: fieldVal(fd, "full_name"), active: fd.has("active") };
            if (fieldVal(fd, "phone")) body.phone = fieldVal(fd, "phone");
            if (s.line_id) { body.line_name = fieldVal(fd, "line_name"); body.region = fieldVal(fd, "region"); }
            if (fieldVal(fd, "password")) body.new_password = fd.get("password");
            await api("/supervisors/" + id, { method: "PUT", body });
          } else {
            const r = await api("/supervisors", { method: "POST", body: { full_name: fieldVal(fd, "full_name"), phone: fieldVal(fd, "phone"), password: fd.get("password"), line_name: fieldVal(fd, "line_name"), region: fieldVal(fd, "region") } });
            id = r.id;
          }
          const ph = getPhoto();
          if (ph) { const pf = new FormData(); pf.append("photo", ph, "photo.jpg"); await api(`/supervisors/${id}/photo`, { method: "POST", form: pf }); }
          m.close(); toast(edit ? "تم حفظ التعديلات" : "تم إنشاء حساب المشرف وخطه"); load();
        } catch (err) { msg.textContent = err.message; msg.hidden = false; }
      });
    }
    function lineModal(l, sups = []) {
      const edit = !!l;
      const free = sups.filter((s) => !s.line_id || (l && s.line_id === l.id));
      const m = modal({
        title: edit ? "تعديل الخط: " + l.name : "إضافة خط بدون مشرف",
        body: html`<form id="lf" class="form-grid"><div class="field"><label>اسم الخط</label><input class="input" name="name" required value="${edit ? l.name : ""}"></div>
          <div class="field"><label>المنطقة</label><input class="input" name="region" required value="${edit ? l.region : ""}"></div>
          ${edit ? html`<div class="field full"><label>المشرف المسؤول</label><select class="select" name="supervisor_id"><option value="">— بلا مشرف —</option>
            ${free.map((s) => html`<option value="${s.id}" ${l.supervisor_id === s.id ? "selected" : ""}>${s.full_name}${s.phone ? " (" + App.fmtPhone(s.phone) + ")" : ""}</option>`)}</select></div>` : ""}
          <div class="full"><div id="msg" class="alert err" hidden></div></div></form>`,
        foot: html`<button class="btn" id="save">حفظ</button><button class="btn ghost" data-close>إلغاء</button>`,
      });
      $("#save", m.el).onclick = (e) => busy(e.currentTarget, async () => {
        const fd = new FormData($("#lf", m.el)), msg = $("#msg", m.el); msg.hidden = true;
        try {
          const body = { name: fieldVal(fd, "name"), region: fieldVal(fd, "region") };
          if (edit) { body.supervisor_id = fd.get("supervisor_id") ? Number(fd.get("supervisor_id")) : null; await api("/lines/" + l.id, { method: "PUT", body }); }
          else await api("/lines", { method: "POST", body });
          m.close(); toast("تم الحفظ"); load();
        } catch (err) { msg.textContent = err.message; msg.hidden = false; }
      });
    }
    await load();
  }, { roles: ["abbot", "official"], perm: [["supervisors", "view"]] });

  // ============ الملف الشخصي
  App.route("/profile", async (view) => {
    App.setTitle("ملفي الشخصي");
    await App.refreshSession();
    const u = App.state.user, sup = u.role === "line_supervisor";
    view.innerHTML = html`<div class="page-head"><div><h1>ملفي الشخصي</h1><p>${u.role === "abbot" ? "مشرف الدير" : "مشرف خط"}</p></div></div>
      <div class="events-grid" style="grid-template-columns:repeat(auto-fit,minmax(320px,1fr))">
      <section class="card"><div class="card-head"><h2>البيانات الشخصية</h2></div><form id="pf" class="stack">
        <div class="field"><label>الاسم الكامل</label><input class="input" name="full_name" required value="${u.full_name}"></div>
        ${sup && u.line ? html`<div class="field"><label>اسم الخط</label><input class="input" name="line_name" required value="${u.line.name}"></div>
          <div class="field"><label>المنطقة</label><input class="input" name="region" required value="${u.line.region}"></div>` : ""}
        <div class="field"><label>${u.phone ? "رقم الجوال" : "اسم المستخدم"}</label><input class="input" dir="ltr" value="${u.phone ? App.fmtPhone(u.phone) : u.username}" disabled></div>
        ${App.photoPickerHtml("صورتي")}
        <button class="btn" type="submit">حفظ</button></form></section>
      <section class="card"><div class="card-head"><h2>تغيير كلمة المرور</h2></div><form id="wf" class="stack">
        <div class="field"><label>الحالية</label><input class="input" dir="ltr" type="password" name="old" autocomplete="current-password" required></div>
        <div class="field"><label>الجديدة</label><input class="input" dir="ltr" type="password" name="n1" autocomplete="new-password" required><span class="hint">8 أحرف على الأقل</span></div>
        <div class="field"><label>تأكيد الجديدة</label><input class="input" dir="ltr" type="password" name="n2" autocomplete="new-password" required></div>
        <button class="btn" type="submit">تغيير كلمة المرور</button></form></section></div>`.s;
    const pf = $("#pf"), getPhoto = App.photoPicker(pf, { currentUrl: u.has_photo ? `/api/users/${u.id}/photo?v=${Date.now()}` : null });
    submit(pf, async (fd) => {
      const body = { full_name: fieldVal(fd, "full_name") };
      if (sup && u.line) { body.line_name = fieldVal(fd, "line_name"); body.region = fieldVal(fd, "region"); }
      await api("/profile", { method: "PUT", body });
      const ph = getPhoto();
      if (ph) { const f = new FormData(); f.append("photo", ph, "photo.jpg"); await api("/profile/photo", { method: "POST", form: f }); }
      await App.refreshSession(); document.querySelector(".app")?.remove(); toast("تم حفظ بياناتك"); App.route_();
    });
    submit($("#wf"), async (fd) => {
      if (fd.get("n1") !== fd.get("n2")) return toast("كلمتا المرور غير متطابقتين", "err");
      await api("/password", { method: "POST", body: { old_password: fd.get("old"), new_password: fd.get("n1") } });
          App.off && App.off.updatePassword(fd.get("n1"));
      $("#wf").reset(); toast("تم تغيير كلمة المرور");
    });
  });

  // ============ المناسبات الست (مشرف الدير)
  App.route("/events", async (view) => {
    App.setTitle("المناسبات");
    const events = await App.events(true);
    view.innerHTML = html`<div class="page-head"><div><h1>المناسبات الست</h1><p>المناسبات ثابتة: لا تُضاف ولا تُحذف ولا تتغير أسماؤها. يمكنك تحديد التاريخ وفتح/إغلاق تسجيل الحضور.</p></div></div>
      <div class="events-grid">${events.map((e) => html`<form class="ev" data-id="${e.id}"><h3><span>${icon("lock")} ${e.name}</span><span class="badge gray">${e.id}/6</span></h3>
        <div class="stack" style="margin-top:.8rem"><div class="field"><label>التاريخ</label><input class="input" type="date" name="event_date" value="${e.event_date || ""}"></div>
        <div class="field"><label>وقت المناسبة</label><input class="input" type="time" name="event_time" value="${e.event_time || ""}"></div>
        <div class="field full"><label>نص تذكير SMS (قبل المناسبة بـ24 ساعة)</label><textarea class="input" name="reminder_message" rows="3" maxlength="450">${e.reminder_message || "تذكير من لجنة الدير: نذكّركم بموعد [اسم المناسبة] يوم [التاريخ] الساعة [الوقت]. نرجو الالتزام بالحضور في الموعد. نسعد بمشاركتكم."}</textarea><span class="hint">المتغيرات: [اسم المناسبة]، [التاريخ]، [الوقت].</span></div>
        <div class="field"><label>ملاحظات</label><input class="input" name="notes" maxlength="300" value="${e.notes || ""}"></div>
        <label class="switch"><input type="checkbox" name="is_open" ${e.is_open ? "checked" : ""}> تسجيل الحضور مفتوح</label>
        <div class="row"><button class="btn sm" type="submit">${icon("check")} حفظ</button><a class="btn sm ghost" href="#/reports?tab=event&event=${e.id}">الكشف</a></div></div></form>`)}</div>`.s;
    $$("form.ev").forEach((f) => submit(f, async (fd) => {
      await api("/events/" + f.dataset.id, { method: "PUT", body: { event_date: fd.get("event_date") || "", event_time: fd.get("event_time") || "", reminder_message: fieldVal(fd, "reminder_message"), notes: fieldVal(fd, "notes"), is_open: fd.has("is_open") } });
      await App.events(true); toast("تم حفظ المناسبة");
    }));
  }, { roles: ["abbot", "official"], perm: [["events", "view"]] });

  // ============ التقارير
  App.route("/reports", async (view, q) => {
    App.setTitle("التقارير");
    const ab = App.state.user.role !== "line_supervisor";
    const [events, lines] = await Promise.all([App.events(), App.lines()]);
    if (!events.length) { App.noEvents(view, "التقارير"); return; }   // لا مناسبات (محلياً أو على الخادم): رسالة واضحة بدل الانهيار على events[0]
    let tab = ["event", "line", "summary"].includes(q.tab) ? q.tab : "event";
    let eventId = q.event || events[0].id, lineId = q.line || (ab ? "" : lines[0] && lines[0].id) || (lines[0] && lines[0].id) || "";
    const exp = (base) => html`<a class="btn ghost" href="${base}.xlsx" download>${icon("download")} Excel</a><a class="btn ghost" href="${base}.pdf" download>${icon("download")} PDF</a><button class="btn ghost" id="prt">${icon("print")} طباعة</button>`;
    const ph = (t) => html`<div class="print-only print-head"><h2>${App.state.name}</h2><div>${t}</div><div class="small">${App.fmtTime(new Date().toISOString())}</div></div>`;
    const stat = (label, v) => html`<div class="tile"><div class="k">${label}</div><div class="v">${v}</div></div>`;

    async function draw() {
      const tabs = [["event", "حسب المناسبة"], ["line", "حسب الخط"], ...(ab ? [["summary", "ملخص الخطوط والمناسبات"]] : [])];
      view.innerHTML = html`<div class="page-head no-print"><div><h1>التقارير والكشوفات</h1><p>تصدير إلى Excel وPDF أو الطباعة</p></div></div>
        <div class="tabs no-print">${tabs.map(([k, l]) => html`<button data-tab="${k}" class="${k === tab ? "active" : ""}">${l}</button>`)}</div><div id="rep"><div class="loading"><span class="spinner"></span></div></div>`.s;
      $$("[data-tab]").forEach((b) => (b.onclick = () => { tab = b.dataset.tab; draw(); }));
      const rep = $("#rep");
      try {
        if (tab === "event") await eventTab(rep); else if (tab === "line") await lineTab(rep); else await summaryTab(rep);
      } catch (e) { rep.innerHTML = html`<div class="alert err">${e.message}</div>`.s; }
      const p = $("#prt"); if (p) p.onclick = () => window.print();
    }
    async function eventTab(rep) {
      const qs = ab && lineId ? "?line_id=" + lineId : "";
      const r = await api(`/reports/event/${eventId}${qs}`), t = r.totals;
      rep.innerHTML = html`<div class="toolbar no-print"><div class="field"><label>المناسبة</label><select class="select" id="se">${events.map((e) => html`<option value="${e.id}" ${e.id == eventId ? "selected" : ""}>${e.name}</option>`)}</select></div>
        ${ab ? html`<div class="field"><label>الخط</label><select class="select" id="sl"><option value="">كل الخطوط</option>${lines.map((l) => html`<option value="${l.id}" ${l.id == lineId ? "selected" : ""}>${l.name}</option>`)}</select></div>` : ""}
        <div class="row">${exp(`/api/export/event/${eventId}`.replace(/$/, ""))}</div></div>${ph("كشف حضور: " + r.event.name)}
        <div class="tiles" style="margin-bottom:1rem">${stat("الإجمالي", t.total)}${stat("الحاضرون", t.present)}${stat("الغائبون", t.absent)}${stat("نسبة الحضور", t.rate + "%")}</div>
        <div class="table-wrap"><table class="t stack-m"><thead><tr><th>#</th><th>رقم العضوية</th><th>الاسم</th><th>المنطقة</th><th>الخط</th><th class="c">الحالة</th><th>وقت الحضور</th><th>سجّله</th><th class="no-print"></th></tr></thead><tbody>
        ${r.items.map((i, n) => html`<tr><td data-l="#">${n + 1}</td><td data-l="رقم العضوية"><span class="num">${i.member_no}</span></td><td class="first"><b>${i.full_name}</b></td><td data-l="المنطقة">${i.region}</td><td data-l="الخط">${i.line_name}</td>
          <td class="c" data-l="الحالة">${i.att_id ? html`<span class="badge ok">حاضر</span>` : html`<span class="badge err">غائب</span>`}</td>
          <td data-l="الوقت">${i.scanned_at ? App.fmtTime(i.scanned_at) : "—"}</td><td data-l="سجّله">${i.scanned_by_name || "—"}${i.method === "manual" ? " (يدوي)" : ""}</td>
          <td class="no-print">${ab && i.att_id ? html`<button class="btn sm danger" data-del="${i.att_id}" data-n="${i.full_name}">إلغاء الحضور</button>` : ""}</td></tr>`)}</tbody></table>
        ${r.items.length ? "" : html`<div class="empty">${icon("users")}<p>لا يوجد أعضاء</p></div>`}</div>`.s;
      const href = (x) => `/api/export/event/${eventId}.${x}${qs}`;
      $$("a[download]", rep).forEach((a, i) => (a.href = href(i ? "pdf" : "xlsx")));
      $("#se").onchange = (e) => { eventId = e.target.value; draw(); };
      if (ab) $("#sl").onchange = (e) => { lineId = e.target.value; draw(); };
      $$("[data-del]", rep).forEach((b) => (b.onclick = async () => {
        if (await confirm(html`إلغاء تسجيل حضور <b>${b.dataset.n}</b> في هذه المناسبة؟ سيُدوَّن ذلك في سجل العمليات.`, { okText: "إلغاء الحضور", danger: true }))
          busy(b, async () => { await api("/attendance/" + b.dataset.del, { method: "DELETE" }); toast("أُلغي تسجيل الحضور"); draw(); });
      }));
    }
    async function lineTab(rep) {
      if (!lineId && lines[0]) lineId = lines[0].id;
      if (!lineId) { rep.innerHTML = html`<div class="empty">${icon("line")}<p>لا توجد خطوط</p></div>`.s; return; }
      const r = await api("/reports/line/" + lineId);
      rep.innerHTML = html`<div class="toolbar no-print">${ab ? html`<div class="field"><label>الخط</label><select class="select" id="sl">${lines.map((l) => html`<option value="${l.id}" ${l.id == lineId ? "selected" : ""}>${l.name}</option>`)}</select></div>` : ""}
        <div class="row">${exp("")}</div></div>${ph("كشف الخط: " + r.line.name)}
        <p style="margin-bottom:.8rem"><b>${r.line.name}</b> — ${r.line.region || ""} — المشرف: ${r.line.supervisor_name || "—"} — الأعضاء: ${r.members.length}</p>
        <div class="table-wrap"><table class="t matrix"><thead><tr><th>#</th><th>رقم العضوية</th><th>الاسم</th><th>المنطقة</th><th class="c">العمر</th>${r.events.map((e) => html`<th class="c">${e.name}</th>`)}<th class="c">المرات</th></tr></thead><tbody>
        ${r.members.map((m, n) => html`<tr><td>${n + 1}</td><td><span class="num">${m.member_no}</span></td><td><b>${m.full_name}</b></td><td>${m.region}</td><td class="c">${m.age}</td>
          ${r.events.map((e) => html`<td class="c">${m.events[e.id] ? html`<span class="pill-ok" title="${App.fmtTime(m.events[e.id])}">✓</span>` : html`<span class="pill-no">—</span>`}</td>`)}<td class="c"><b>${m.count}</b></td></tr>`)}</tbody></table>
        ${r.members.length ? "" : html`<div class="empty">${icon("users")}<p>لا يوجد أعضاء في هذا الخط</p></div>`}</div>`.s;
      $$("a[download]", rep).forEach((a, i) => (a.href = `/api/export/line/${lineId}.${i ? "pdf" : "xlsx"}`));
      if (ab) $("#sl").onchange = (e) => { lineId = e.target.value; draw(); };
    }
    async function summaryTab(rep) {
      const r = await api("/reports/summary");
      const tot = r.lines.reduce((a, l) => a + l.members, 0);
      rep.innerHTML = html`<div class="toolbar no-print"><div class="row">${exp("")}</div></div>${ph("ملخص الحضور حسب الخط والمناسبة")}
        <div class="table-wrap"><table class="t matrix"><thead><tr><th>الخط</th><th>المشرف</th><th class="c">الأعضاء</th>${r.events.map((e) => html`<th class="c">${e.name}</th>`)}</tr></thead><tbody>
        ${r.lines.map((l) => html`<tr><td><b>${l.name}</b></td><td>${l.supervisor_name || "—"}</td><td class="c">${l.members}</td>${r.events.map((e) => html`<td class="c">${l.events[e.id]} / ${l.members}</td>`)}</tr>`)}
        <tr style="background:var(--gold-50);font-weight:700"><td>الإجمالي</td><td></td><td class="c">${tot}</td>${r.events.map((e) => html`<td class="c">${r.lines.reduce((a, l) => a + l.events[e.id], 0)} / ${tot}</td>`)}</tr></tbody></table></div>`.s;
      $$("a[download]", rep).forEach((a, i) => (a.href = `/api/export/summary.${i ? "pdf" : "xlsx"}`));
    }
    await draw();
  });

  // ============ سجل العمليات
  const ACT = {
    "login.ok": "تسجيل دخول", "login.failed": "محاولة دخول فاشلة", logout: "تسجيل خروج", "password.change": "تغيير كلمة المرور",
    "setup.create_admin": "إنشاء مشرف الدير", "supervisor.create": "إضافة مشرف خط", "supervisor.update": "تعديل مشرف خط",
    "line.create": "إضافة خط", "line.update": "تعديل خط", "profile.update": "تعديل الملف الشخصي", "user.photo": "تغيير صورة مستخدم",
    "member.create": "إضافة عضو", "member.update": "تعديل عضو", "member.deactivate": "تعطيل عضو", "member.activate": "تفعيل عضو",
    "event.update": "تعديل مناسبة", "attendance.record": "تسجيل حضور (QR)", "attendance.manual": "تسجيل حضور يدوي", "attendance.manual_duplicate": "إدخال يدوي مكرر",
    "attendance.manual_failed": "إدخال يدوي فاشل", "attendance.superseded": "اعتماد أقدم وقت مسح", "attendance.delete": "إلغاء حضور", "backup.download": "تنزيل نسخة احتياطية", "cards.print": "طباعة بطاقات",
    export: "تصدير كشف", "settings.update": "تعديل الإعدادات", "settings.logo": "تغيير الشعار",
  };
  App.route("/audit", async (view) => {
    App.setTitle("سجل العمليات");
    let page = 1, q = "", action = "";
    view.innerHTML = html`<div class="page-head"><div><h1>سجل العمليات</h1><p>كل عملية إدارية مع اسم من نفّذها ووقتها (للإضافة فقط)</p></div></div>
      <div class="toolbar"><div class="field wide"><label>بحث (مستخدم / تفاصيل)</label><input class="input" id="aq"></div>
      <div class="field"><label>نوع العملية</label><select class="select" id="aa"><option value="">الكل</option>${Object.entries(ACT).map(([k, v]) => html`<option value="${k}">${v}</option>`)}</select></div></div><div id="al"></div>`.s;
    async function load() {
      const r = await api(`/audit?page=${page}&q=${encodeURIComponent(q)}&action=${encodeURIComponent(action)}`), pages = Math.max(1, Math.ceil(r.total / r.per));
      $("#al").innerHTML = html`<div class="table-wrap"><table class="t"><thead><tr><th>الوقت</th><th>المستخدم</th><th>العملية</th><th>التفاصيل</th><th>IP</th></tr></thead><tbody>
        ${r.items.map((i) => html`<tr><td class="nowrap">${App.fmtTime(i.ts)}</td><td>${i.username}</td><td>${ACT[i.action] || i.action}</td><td class="small muted" style="max-width:420px;word-break:break-word" dir="auto">${i.details}</td><td class="small num">${i.ip}</td></tr>`)}</tbody></table></div>
        <div class="pager"><span class="muted">${r.total} سجل</span><div class="row"><button class="btn sm ghost" id="pp" ${page <= 1 ? "disabled" : ""}>السابق</button><span>${page} / ${pages}</span><button class="btn sm ghost" id="np" ${page >= pages ? "disabled" : ""}>التالي</button></div></div>`.s;
      $("#pp").onclick = () => { page--; load(); }; $("#np").onclick = () => { page++; load(); };
    }
    $("#aq").oninput = App.debounce((e) => { q = e.target.value.trim(); page = 1; load(); });
    $("#aa").onchange = (e) => { action = e.target.value; page = 1; load(); };
    await load();
  }, { roles: ["abbot"] });

  // ============ الإعدادات
  App.route("/settings", async (view) => {
    App.setTitle("إعدادات الدير");
    view.innerHTML = html`<div class="page-head"><div><h1>إعدادات الدير</h1><p>الاسم والشعار يظهران في البطاقات المطبوعة وفي التطبيق</p></div></div>
      <section class="card" style="max-width:560px"><form id="sf" class="stack"><div class="field"><label>اسم الدير</label><input class="input" name="name" required maxlength="80" value="${App.state.name}"></div>
      <div class="field"><label>شعار الدير</label><div class="photo-pick"><span data-prev><img class="avatar sq" style="width:84px;height:84px;object-fit:contain;background:#fff" src="${App.logoUrl()}" alt=""></span>
        <div><input type="file" id="lg" accept="image/*" class="input"><div class="hint">يُفضّل شعار مربع بخلفية شفافة أو بيضاء</div></div></div></div>
      <button class="btn" type="submit">حفظ</button></form></section>
      <section class="card" style="max-width:560px;margin-top:1.2rem"><div class="card-head"><h2>النسخ الاحتياطي</h2></div>
        <p class="muted small">تُنشأ نسخة تلقائية يومياً على الخادم. للحماية الكاملة نزّل نسخة دورية واحفظها خارج الخادم. النسخة تحتوي بيانات شخصية وصوراً، فاحفظها بأمان.</p>
        <div class="row" style="margin:.8rem 0"><button class="btn" id="bk">${icon("download")} إنشاء وتنزيل نسخة الآن</button></div>
        <div id="bl" class="small muted">جارٍ تحميل قائمة النسخ…</div></section>`.s;
    let logoBlob = null;
    (async () => {
      try { const r = await api("/backups"); if (r.external) { $("#bk").style.display = "none"; $("#bl").textContent = r.message || "النسخ الاحتياطي يتم على قاعدة البيانات (Neon)."; return; } $("#bl").innerHTML = r.items.length ? `آخر النسخ على الخادم:<ul style="margin:.3rem 0">${r.items.slice(0, 5).map((b) => `<li>${App.esc(App.fmtTime(b.at))} — ${(b.size / 1024).toFixed(0)} KB</li>`).join("")}</ul>` : "لا توجد نسخ على الخادم بعد."; } catch { $("#bl").textContent = ""; }
    })();
    $("#bk").onclick = (e) => busy(e.currentTarget, async () => {
      const r = await fetch("/api/backups/download", { method: "POST", credentials: "same-origin", headers: { "X-CSRF-Token": App.state.csrf } });
      if (!r.ok) { const j = await r.json().catch(() => ({})); throw new Error(j.error || "تعذّر إنشاء النسخة"); }
      const name = (r.headers.get("Content-Disposition") || "").match(/filename\*?=(?:UTF-8'')?"?([^";]+)/);
      const a = document.createElement("a"); a.href = URL.createObjectURL(await r.blob()); a.download = name ? decodeURIComponent(name[1]) : "deir-backup.tar.gz"; a.click();
      toast("تم إنشاء النسخة وتنزيلها");
    });
    $("#lg").onchange = async (e) => {
      const f = e.target.files[0]; if (!f) return;
      logoBlob = await App.prepImage(f, 600); $("[data-prev] img").src = URL.createObjectURL(logoBlob);
    };
    submit($("#sf"), async (fd) => {
      await api("/settings", { method: "PUT", body: { monastery_name: fieldVal(fd, "name") } });
      if (logoBlob) { const f = new FormData(); f.append("logo", logoBlob, "logo.jpg"); await api("/settings/logo", { method: "POST", form: f }); }
      await App.refreshSession(); document.querySelector(".app")?.remove(); toast("تم حفظ الإعدادات"); App.route_();
    });
  }, { roles: ["abbot"] });
})();
