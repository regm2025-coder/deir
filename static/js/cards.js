/* نظام الدير — البطاقات الشخصية وطباعتها (مقاس CR80: 85.6×54 مم) */
(() => {
  "use strict";
  const { html, $, $$, icon, api, toast, esc } = App;
  const LKEY = "deir_card_layout";

  // رمز QR كمسار SVG واحد (حواف حادة للطباعة) مع هامش هادئ 3 وحدات
  function qrSvg(text) {
    const qr = qrcode(0, "M"); qr.addData(text); qr.make();
    const n = qr.getModuleCount(), m = 3; let d = "";
    for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) if (qr.isDark(r, c)) d += `M${c + m} ${r + m}h1v1h-1z`;
    return `<svg viewBox="0 0 ${n + 2 * m} ${n + 2 * m}" shape-rendering="crispEdges" role="img" aria-label="رمز QR"><rect width="100%" height="100%" fill="#fff"/><path d="${d}" fill="#000"/></svg>`;
  }
  const CARD_TITLE = "لجنة الدير بدار المصطفى بتريم", CARD_MOTTO = "من خدم قدم";
  const cardHtml = (c, name, logo) => `<div class="idcard">
    <div class="hd"><img src="${esc(logo)}" alt=""><div><b>${CARD_TITLE}</b><small>بطاقة عضوية</small></div></div>
    <div class="bd">
      ${c.has_photo ? `<img class="ph" src="${esc(App.memberPhoto(c))}" alt="">` : `<div class="ph">${esc(App.initials(c.full_name))}</div>`}
      <div class="info"><div class="nm${String(c.full_name).length > 20 ? " lg" : ""}">${esc(c.full_name)}</div>
        <div class="kv"><i>المنطقة:</i> ${esc(c.region)}</div><div class="kv ln${String(c.line_name || "").length > 14 ? " lg" : ""}"><i>الخط:</i> <b>${esc(c.line_name)}</b></div>
        <div class="nobox"><span>رقم العضوية</span><b>${esc(c.member_no)}</b></div>
        <div class="motto">${CARD_MOTTO}</div></div>
      <div class="qr">${qrSvg(c.qr)}</div></div>
    <div class="ft"></div></div>`;

  App.route("/cards", async (view, q) => {
    App.setTitle("طباعة البطاقات");
    if (!q.ids && !q.line) { location.hash = "#/members"; return; }
    await App.loadScript("/static/vendor/qrcode.js");
    const data = await api("/cards?" + (q.ids ? "ids=" + encodeURIComponent(q.ids) : "line_id=" + encodeURIComponent(q.line)));
    let layout = localStorage.getItem(LKEY) === "single" ? "single" : "sheet";
    const logo = App.logoUrl();
    const pageStyle = document.createElement("style"); pageStyle.id = "page-style"; document.head.appendChild(pageStyle);

    function render() {
      localStorage.setItem(LKEY, layout);
      pageStyle.textContent = layout === "sheet" ? "@page{size:A4 portrait;margin:0}" : "@page{size:85.6mm 54mm;margin:0}";
      const cards = data.cards.map((c) => cardHtml(c, data.monastery_name, logo));
      let sheets = "";
      if (layout === "sheet") for (let i = 0; i < cards.length; i += 10) sheets += `<div class="sheet">${cards.slice(i, i + 10).join("")}</div>`;
      else sheets = cards.map((c) => `<div class="sheet single">${c}</div>`).join("");
      view.innerHTML = html`<div class="page-head no-print"><div><h1>طباعة البطاقات</h1><p>${data.cards.length} بطاقة جاهزة للطباعة</p></div>
          <div class="row"><div class="field" style="min-width:230px"><label for="lay">إعداد الطباعة</label><select id="lay" class="select"><option value="sheet" ${layout === "sheet" ? "selected" : ""}>ورقة A4 — 10 بطاقات في الصفحة</option><option value="single" ${layout === "single" ? "selected" : ""}>بطاقة في كل صفحة (طابعة بطاقات 85.6×54 مم)</option></select></div>
          <button class="btn lg" id="pr">${icon("print")} طباعة</button><a class="btn ghost lg" href="#/members">رجوع</a></div></div>
        <div class="alert no-print" style="margin-bottom:1rem">للحصول على طباعة دقيقة: اختر المقياس «100%» (بدون «ملاءمة للصفحة») وأوقف «الرؤوس والتذييلات» وفعّل «الرسومات الخلفية» في نافذة الطباعة. مقاس البطاقة 85.6×54 مم (CR80).</div>
        <div class="cards-wrap" id="cw">${raw(sheets)}</div>`.s;
      fit();
      $("#lay").onchange = (e) => { layout = e.target.value; render(); };
      $("#pr").onclick = async () => {
        const imgs = $$("#cw img").filter((i) => !i.complete);
        await Promise.all(imgs.map((i) => i.decode().catch(() => {})));
        window.print();
      };
    }
    const raw = App.raw;
    function fit() {
      const w = ($("#view") ? $("#view").clientWidth : window.innerWidth) - 8, need = layout === "sheet" ? 794 : 324;
      $$(".sheet").forEach((s) => s.style.setProperty("--zoom", Math.min(1, w / need).toFixed(3)));
    }
    window.addEventListener("resize", fit);
    render();
    return () => { pageStyle.remove(); window.removeEventListener("resize", fit); };
  });
})();
