"""توليد ملفات PDF عربية (RTL) باستخدام reportlab مع تشكيل الحروف يدوياً.

reportlab لا يدعم تشكيل الحروف العربية ولا الاتجاه الثنائي، لذلك نحوّل النص إلى
أشكال العرض (Presentation Forms-B) ونرتّبه بصرياً قبل رسمه بخط Tajawal.
"""
import io
import os
import re

from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

BASE = os.path.dirname(os.path.abspath(__file__))
FONT_DIR = os.path.join(BASE, "static", "fonts")
_registered = False

GOLD = (0.69, 0.53, 0.13)
GOLD_LIGHT = (0.98, 0.95, 0.85)
TEXT = (0.17, 0.15, 0.10)
LINE = (0.88, 0.83, 0.68)


def _register():
    global _registered
    if not _registered:
        pdfmetrics.registerFont(TTFont("Tajawal", os.path.join(FONT_DIR, "Tajawal-Regular.ttf")))
        pdfmetrics.registerFont(TTFont("Tajawal-Bold", os.path.join(FONT_DIR, "Tajawal-Bold.ttf")))
        _registered = True


# ---------------------------------------------------------------- التشكيل
# الحرف: (رمز الشكل المنفصل، هل يتصل بما بعده)
_LETTERS = {
    "ء": (0xFE80, False, False),
    "آ": (0xFE81, False, True), "أ": (0xFE83, False, True),
    "ؤ": (0xFE85, False, True), "إ": (0xFE87, False, True),
    "ئ": (0xFE89, True, True), "ا": (0xFE8D, False, True),
    "ب": (0xFE8F, True, True), "ة": (0xFE93, False, True),
    "ت": (0xFE95, True, True), "ث": (0xFE99, True, True),
    "ج": (0xFE9D, True, True), "ح": (0xFEA1, True, True),
    "خ": (0xFEA5, True, True), "د": (0xFEA9, False, True),
    "ذ": (0xFEAB, False, True), "ر": (0xFEAD, False, True),
    "ز": (0xFEAF, False, True), "س": (0xFEB1, True, True),
    "ش": (0xFEB5, True, True), "ص": (0xFEB9, True, True),
    "ض": (0xFEBD, True, True), "ط": (0xFEC1, True, True),
    "ظ": (0xFEC5, True, True), "ع": (0xFEC9, True, True),
    "غ": (0xFECD, True, True), "ف": (0xFED1, True, True),
    "ق": (0xFED5, True, True), "ك": (0xFED9, True, True),
    "ل": (0xFEDD, True, True), "م": (0xFEE1, True, True),
    "ن": (0xFEE5, True, True), "ه": (0xFEE9, True, True),
    "و": (0xFEED, False, True), "ى": (0xFEEF, False, True),
    "ي": (0xFEF1, True, True),
}
# (iso, dual, joins_from_right)  -- الأخير: هل لها شكل نهائي يتصل بما قبلها
_LAM_ALEF = {"آ": (0xFEF5, 0xFEF6), "أ": (0xFEF7, 0xFEF8),
             "إ": (0xFEF9, 0xFEFA), "ا": (0xFEFB, 0xFEFC)}
_MARKS = re.compile("[ً-ٰٟـ]")  # تشكيل وتطويل
_ARABIC = re.compile("[؀-ۿ]")


def _shape(word: str) -> str:
    """يحوّل كلمة عربية إلى أشكال العرض بترتيب منطقي (من اليمين لليسار)."""
    word = _MARKS.sub("", word)
    out = []
    n = len(word)
    prev_dual = False  # الحرف السابق يتصل بما بعده
    i = 0
    while i < n:
        ch = word[i]
        info = _LETTERS.get(ch)
        if info is None:
            out.append(ch)
            prev_dual = False
            i += 1
            continue
        base, dual, _ = info
        # لام + ألف
        if ch == "ل" and i + 1 < n and word[i + 1] in _LAM_ALEF:
            iso, fin = _LAM_ALEF[word[i + 1]]
            out.append(chr(fin if prev_dual else iso))
            prev_dual = False
            i += 2
            continue
        nxt = word[i + 1] if i + 1 < n else ""
        next_joins = nxt in _LETTERS and nxt != "ء"
        if dual:
            if prev_dual and next_joins:
                form = base + 3
            elif prev_dual:
                form = base + 1
            elif next_joins:
                form = base + 2
            else:
                form = base
        else:
            form = base + 1 if (prev_dual and ch != "ء") else base
        # الشكل المنفصل في خط Tajawal هو الرمز الأصلي للحرف (لا يوجد FE80..)
        out.append(ch if form == base else chr(form))
        prev_dual = dual
        i += 1
    return "".join(out)


_RUN = re.compile(r"([؀-ۿ]+)|([0-9A-Za-z][0-9A-Za-z.:/@_\-+]*)|(\s+)|(.)", re.S)


def ar(text) -> str:
    """نص منطقي → نص جاهز للرسم بصرياً في سياق RTL."""
    if text is None:
        return ""
    text = str(text)
    if not _ARABIC.search(text):
        # لا عربي: نصوص لاتينية/أرقام تبقى كما هي
        return text
    runs = []
    for m in _RUN.finditer(text):
        a, l, sp, other = m.groups()
        if a:
            runs.append(("A", _shape(a)[::-1]))
        elif l:
            runs.append(("L", l))
        elif sp:
            runs.append(("N", sp))
        else:
            runs.append(("N", other))
    runs.reverse()
    return "".join(r[1] for r in runs)


# ---------------------------------------------------------------- الجداول
def _fit(c, text, font, size, max_w):
    """يصغّر الخط أو يقصّ النص ليناسب العرض."""
    s = size
    while s > 6 and stringWidth(text, font, s) > max_w:
        s -= 0.5
    if stringWidth(text, font, s) <= max_w:
        return text, s
    while len(text) > 1 and stringWidth(text + "…", font, s) > max_w:
        text = text[:-1]
    return text + "…", s


def table_pdf(title, subtitle_lines, columns, rows, footer_note="", summary_lines=None):
    """يبني PDF لجدول عربي.

    columns: قائمة (العنوان، نسبة العرض، المحاذاة) بترتيب منطقي؛ العمود الأول عند أقصى اليمين.
    rows: قائمة صفوف (قيم نصية).
    """
    _register()
    wide = len(columns) > 6
    pagesize = landscape(A4) if wide else A4
    W, H = pagesize
    margin = 28
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=pagesize)
    c.setTitle(re.sub(r"[^\w\s\-]", "", str(title)) or "report")

    total_ratio = sum(col[1] for col in columns)
    usable = W - 2 * margin
    widths = [usable * col[1] / total_ratio for col in columns]
    # x لكل عمود (من اليمين)
    xs = []
    x = W - margin
    for w in widths:
        xs.append((x - w, x))
        x -= w

    row_h = 19
    head_h = 22
    page_no = [0]

    def header():
        page_no[0] += 1
        y = H - margin
        c.setFillColorRGB(*GOLD)
        c.rect(margin, y - 4, usable, 4, stroke=0, fill=1)
        y -= 26
        c.setFillColorRGB(*TEXT)
        c.setFont("Tajawal-Bold", 17)
        c.drawRightString(W - margin, y, ar(title))
        y -= 8
        c.setFont("Tajawal", 10)
        for line in subtitle_lines:
            y -= 15
            c.setFillColorRGB(0.35, 0.31, 0.22)
            c.drawRightString(W - margin, y, ar(line))
        if summary_lines and page_no[0] == 1:
            for line in summary_lines:
                y -= 15
                c.setFillColorRGB(*GOLD)
                c.setFont("Tajawal-Bold", 10)
                c.drawRightString(W - margin, y, ar(line))
        y -= 14
        # رأس الجدول
        c.setFillColorRGB(*GOLD)
        c.rect(margin, y - head_h + 6, usable, head_h, stroke=0, fill=1)
        c.setFillColorRGB(1, 1, 1)
        for (x0, x1), col in zip(xs, columns):
            t, s = _fit(c, ar(col[0]), "Tajawal-Bold", 10, x1 - x0 - 8)
            c.setFont("Tajawal-Bold", s)
            if col[2] == "center":
                c.drawCentredString((x0 + x1) / 2, y - head_h + 12, t)
            else:
                c.drawRightString(x1 - 5, y - head_h + 12, t)
        return y - head_h + 6

    def footer():
        c.setFont("Tajawal", 8)
        c.setFillColorRGB(0.5, 0.46, 0.36)
        c.drawCentredString(W / 2, 14, ar(f"صفحة {page_no[0]}"))
        if footer_note:
            c.drawRightString(W - margin, 14, ar(footer_note))

    y = header()
    for idx, row in enumerate(rows):
        if y - row_h < margin + 10:
            footer()
            c.showPage()
            y = header()
        if idx % 2 == 0:
            c.setFillColorRGB(*GOLD_LIGHT)
            c.rect(margin, y - row_h, usable, row_h, stroke=0, fill=1)
        c.setFillColorRGB(*TEXT)
        for (x0, x1), col, val in zip(xs, columns, row):
            t, s = _fit(c, ar(val), "Tajawal", 10, x1 - x0 - 8)
            c.setFont("Tajawal", s)
            if col[2] == "center":
                c.drawCentredString((x0 + x1) / 2, y - row_h + 6, t)
            else:
                c.drawRightString(x1 - 5, y - row_h + 6, t)
        c.setStrokeColorRGB(*LINE)
        c.setLineWidth(0.3)
        c.line(margin, y - row_h, W - margin, y - row_h)
        y -= row_h
    if not rows:
        c.setFillColorRGB(0.5, 0.46, 0.36)
        c.setFont("Tajawal", 11)
        c.drawCentredString(W / 2, y - 24, ar("لا توجد بيانات"))
    footer()
    c.save()
    return buf.getvalue()
