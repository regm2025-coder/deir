#!/usr/bin/env python3
"""نظام الدير — إدارة الأعضاء والخطوط والبطاقات والمناسبات والحضور.

الخادم: Flask + SQLite. كل الصلاحيات تُفرض هنا في الخادم، وليس في الواجهة.
أوامر سطر الأوامر:
    python app.py init-db                 إنشاء قاعدة البيانات
    python app.py create-admin            إنشاء حساب مشرف الدير الأول
    python app.py run                     تشغيل خادم التطوير (للإنتاج استخدم gunicorn)
    python app.py backup [--out DIR]      نسخة احتياطية (قاعدة + صور)
    python app.py list-backups            عرض النسخ المتوفرة
    python app.py restore FILE --yes      استعادة نسخة (الخادم متوقف)
المناسبات الست ثابتة نهائياً: لا يوجد أي أمر أو واجهة لتغيير أسمائها.
"""
import base64
import datetime as dt
import getpass
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sys
import threading
import time
import unicodedata
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from zoneinfo import ZoneInfo

from flask import Flask, g, jsonify, request, send_file, send_from_directory, session
from PIL import Image, ImageOps
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

import backup as bk
import database as DB
import pdfgen

PROD = os.environ.get("DEIR_ENV") == "production"
USE_PG = DB.BACKEND == "postgres"      # PostgreSQL (Neon) عند ضبط DATABASE_URL، وإلا SQLite المحلية
ON_VERCEL = bool(os.environ.get("VERCEL"))
BASE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DEIR_DATA_DIR") or (Path("/tmp/deir") if USE_PG else BASE / "instance"))
BACKUP_DIR = Path(os.environ.get("DEIR_BACKUP_DIR") or DATA_DIR / "backups")
DB_PATH = DATA_DIR / "deir.db"
UPLOAD_DIR = DATA_DIR / "uploads"
STATIC_DIR = BASE / "static"
if not USE_PG:  # مع PostgreSQL لا نكتب على القرص إطلاقاً (نظام ملفات Vercel للقراءة فقط)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

try:
    LOCAL_TZ = ZoneInfo(os.environ.get("DEIR_TZ", "Asia/Aden"))
except Exception:  # noqa: BLE001
    LOCAL_TZ = dt.timezone.utc

# حد جسم الطلب في Vercel هو 4.5MB، لذلك نخفض حد الصورة هناك (الواجهة تصغّر الصور أصلاً إلى ≤900px)
MAX_UPLOAD = int(float(os.environ.get("DEIR_MAX_UPLOAD_MB", "3.5" if ON_VERCEL else "6")) * 1024 * 1024)
ALLOWED_IMG = {"JPEG", "PNG", "WEBP", "GIF"}
FIRST_MEMBER_NO = 100001
Image.MAX_IMAGE_PIXELS = 40_000_000

app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD + 512 * 1024
app.config["JSON_AS_ASCII"] = False
if PROD or os.environ.get("DEIR_BEHIND_PROXY") == "1":
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)


def _load_secret():
    env = os.environ.get("DEIR_SECRET_KEY")
    if env:
        return env
    if USE_PG:
        raise SystemExit("DEIR_SECRET_KEY مطلوب عند استخدام PostgreSQL (لا يوجد قرص دائم لحفظ مفتاح الجلسات).")
    f = DATA_DIR / "secret.key"
    if not f.exists():
        f.write_text(secrets.token_hex(32))
        try:
            f.chmod(0o600)
        except OSError:
            pass
    return f.read_text().strip()


app.secret_key = _load_secret()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=PROD or os.environ.get("DEIR_SECURE_COOKIES") == "1",
    SESSION_COOKIE_NAME="deir_session",
    PERMANENT_SESSION_LIFETIME=dt.timedelta(hours=12),
)


# ------------------------------------------------------------------ قاعدة البيانات
def connect():
    return DB.connect(DB_PATH)


def db():
    if "db" not in g:
        g.db = connect()
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    d = g.pop("db", None)
    if d is not None:
        d.close()


@contextmanager
def tx():
    d = db()
    d.begin()
    try:
        yield d
        d.commit()
    except BaseException:
        try:
            d.rollback()
        except DB.Error:
            pass
        raise


_PLACEHOLDER_EVENT = re.compile(r"^المناسبة (الأولى|الثانية|الثالثة|الرابعة|الخامسة|السادسة)$")


def event_names():
    """أسماء المناسبات الست: من DEIR_EVENT_NAMES (مفصولة بـ |) أو من events.json. تُستخدم مرة واحدة عند إنشاء القاعدة."""
    env = os.environ.get("DEIR_EVENT_NAMES")
    names = [n.strip() for n in env.split("|")] if env else json.loads((BASE / "events.json").read_text(encoding="utf-8"))
    names = [str(n).strip() for n in names]
    if len(names) != 6 or len(set(names)) != 6 or not all(names):
        raise SystemExit("أسماء المناسبات يجب أن تكون ستة أسماء مختلفة وغير فارغة (DEIR_EVENT_NAMES أو events.json)")
    return names


def init_db():
    c = connect()
    DB.init_schema(c, BASE)
    if c.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0:
        names = event_names()
        # الأسماء تُثبَّت نهائياً بعد هذه اللحظة؛ نمنع الإنشاء الإنتاجي بأسماء مؤقتة
        if PROD and all(_PLACEHOLDER_EVENT.match(n) for n in names) and os.environ.get("DEIR_ALLOW_PLACEHOLDER_EVENTS") != "1":
            c.close()
            raise SystemExit("رفض الإنشاء: أسماء المناسبات ما زالت مؤقتة وستُثبَّت نهائياً. "
                             "ضع الأسماء الحقيقية في DEIR_EVENT_NAMES (مثال: \"اسم1|اسم2|...|اسم6\") ثم أعد التشغيل.")
        for i, n in enumerate(names, 1):
            c.execute("INSERT INTO events(id, name) VALUES (?, ?)", (i, n))
    c.execute("INSERT INTO settings(key, value) VALUES ('monastery_name', 'الدير') ON CONFLICT(key) DO NOTHING")
    seed_org(c)
    c.close()


_lock_handle = None


def startup_checks():
    """فحوص التخزين الدائم والقفل. تُستدعى قبل init_db عند التشغيل."""
    global _lock_handle
    if USE_PG:  # لا قرص ولا قفل ملفات: القاعدة خارجية ودائمة
        if PROD and not os.environ.get("DEIR_SECRET_KEY"):
            raise SystemExit("DEIR_SECRET_KEY مطلوب في الإنتاج.")
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    probe = DATA_DIR / ".write-test"
    try:
        probe.write_text("ok")
        probe.unlink()
    except OSError as e:
        raise SystemExit(f"مجلد البيانات غير قابل للكتابة: {DATA_DIR} ({e})")
    if PROD:
        if not os.environ.get("DEIR_DATA_DIR"):
            raise SystemExit("في الإنتاج يجب ضبط DEIR_DATA_DIR على مسار قرص دائم (Volume).")
        if not os.path.ismount(DATA_DIR) and os.environ.get("DEIR_ALLOW_NON_MOUNT") != "1":
            raise SystemExit(f"{DATA_DIR} ليس نقطة تركيب لقرص دائم؛ بياناتك قد تضيع عند إعادة النشر. "
                             "ركّب Volume على هذا المسار، أو إن كانت الاستضافة تحفظه فعلاً فاضبط DEIR_ALLOW_NON_MOUNT=1.")
    try:  # قفل مشترك: يمنع الاستعادة أثناء عمل الخادم
        import fcntl
        _lock_handle = open(DATA_DIR / ".deir.lock", "a")
        fcntl.flock(_lock_handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except (ImportError, OSError):
        pass


def start_backup_thread():
    hours = float(os.environ.get("DEIR_BACKUP_EVERY_HOURS", "24"))
    keep = int(os.environ.get("DEIR_BACKUP_KEEP", "14"))
    if hours <= 0 or USE_PG:  # مع PostgreSQL النسخ عبر scripts/backup_pg.sh (pg_dump)
        return

    def loop():
        time.sleep(45)
        while True:
            try:
                existing = bk.list_backups(BACKUP_DIR)
                newest = existing[-1].stat().st_mtime if existing else 0
                if time.time() - newest >= hours * 3600:
                    path, _ = bk.make_backup(DATA_DIR, BACKUP_DIR, keep=keep)
                    app.logger.info("backup created: %s", path.name)
            except Exception:  # noqa: BLE001
                app.logger.exception("scheduled backup failed")
            time.sleep(600)

    threading.Thread(target=loop, name="deir-backup", daemon=True).start()


# ------------------------------------------------------------------ أخطاء
class ApiError(Exception):
    def __init__(self, message, status=400, **extra):
        super().__init__(message)
        self.message, self.status, self.extra = message, status, extra


@app.errorhandler(ApiError)
def _api_error(e):
    return jsonify({"error": e.message, **e.extra}), e.status


@app.errorhandler(413)
def _too_large(_e):
    return jsonify({"error": f"حجم الملف كبير جداً (الحد {MAX_UPLOAD / 1048576:g} ميغابايت)"}), 413


@app.errorhandler(404)
def _nf(_e):
    if request.path.startswith("/api/"):
        return jsonify({"error": "غير موجود"}), 404
    if request.path.startswith("/static/"):
        return "Not found", 404
    return send_from_directory(STATIC_DIR, "index.html")


@app.errorhandler(405)
def _mna(_e):
    return jsonify({"error": "الطريقة غير مسموحة"}), 405


@app.errorhandler(Exception)
def _unhandled(e):
    from werkzeug.exceptions import HTTPException

    if isinstance(e, HTTPException):
        return jsonify({"error": e.description}), e.code
    app.logger.exception("unhandled error")
    return jsonify({"error": "حدث خطأ غير متوقع في الخادم"}), 500


# ------------------------------------------------------------------ أدوات
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_MARKS = re.compile("[ً-ٰٟـ]")


def now_iso():
    n = dt.datetime.now(dt.timezone.utc)
    return n.strftime("%Y-%m-%dT%H:%M:%S.") + f"{n.microsecond // 1000:03d}Z"


def fmt_local(iso):
    if not iso:
        return ""
    try:
        d = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return d.astimezone(LOCAL_TZ).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return iso


def norm_name(s):
    s = unicodedata.normalize("NFKC", s or "")
    s = _MARKS.sub("", s)
    s = re.sub("[أإآٱ]", "ا", s)
    s = s.replace("ى", "ي").replace("ة", "ه")
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


def clean(v, maxlen=120, label="القيمة", required=True):
    v = re.sub(r"\s+", " ", str(v or "")).strip()
    v = "".join(ch for ch in v if unicodedata.category(ch)[0] != "C")
    if required and not v:
        raise ApiError(f"{label} مطلوب")
    if len(v) > maxlen:
        raise ApiError(f"{label} طويل جداً (الحد {maxlen} حرفاً)")
    return v


def to_int(v, label="القيمة", lo=None, hi=None):
    try:
        n = int(str(v).translate(_DIGITS).strip())
    except (TypeError, ValueError):
        raise ApiError(f"{label} غير صالح")
    if (lo is not None and n < lo) or (hi is not None and n > hi):
        raise ApiError(f"{label} خارج النطاق المسموح")
    return n


def body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def like_escape(s):
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


PHONE_CC = os.environ.get("DEIR_PHONE_CC", "967")  # رمز الدولة الافتراضي (اليمن)
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def phone_canon(raw):
    """يوحّد رقم الجوال إلى أرقام فقط مع رمز الدولة (مثال: 967771234567) أو يعيد None إن لم يكن صالحاً.
    يقبل الأرقام العربية والمسافات والشرطات و+ و00، وصيغة محلية بصفر أول أو بدونه (9 أرقام)."""
    d = re.sub(r"[\s\-().+\u200e\u200f]", "", str(raw or "").translate(_AR_DIGITS))
    if not d.isdigit():
        return None
    if d.startswith("00"):
        d = d[2:]
    elif d.startswith("0"):
        d = PHONE_CC + d[1:]
    elif len(d) == 9:
        d = PHONE_CC + d
    if d.startswith(PHONE_CC):
        local = d[len(PHONE_CC):]
        if len(local) != 9 or local[0] != "7":  # جوال يمني: 9 أرقام تبدأ بـ 7
            return None
        return d
    return d if 8 <= len(d) <= 15 and d[0] != "0" else None


def phone_check(raw):
    p = phone_canon(raw)
    if not p:
        raise ApiError("رقم الجوال غير صالح. مثال: 777123456 أو 0777123456 أو +967777123456")
    return p


def check_password_rules(pw, username=""):
    if not isinstance(pw, str) or len(pw) < 8:
        raise ApiError("كلمة المرور يجب ألا تقل عن 8 أحرف")
    if len(pw) > 128:
        raise ApiError("كلمة المرور طويلة جداً")
    if username and pw.lower() == username.lower():
        raise ApiError("كلمة المرور يجب ألا تطابق اسم المستخدم")


def pw_stamp(h):
    return hashlib.sha256(h.encode()).hexdigest()[:16]


def audit(action, entity="", entity_id="", details=None, username=None, user_id=None):
    u = g.get("user")
    if u is not None and username is None:
        username, user_id = u["username"], u["id"]
    db().execute(
        "INSERT INTO audit_log(ts, user_id, username, action, entity, entity_id, details, ip) VALUES (?,?,?,?,?,?,?,?)",
        (now_iso(), user_id, username or "-", action, entity, str(entity_id),
         json.dumps(details, ensure_ascii=False) if details is not None else "",
         request.remote_addr or ""),
    )


# ------------------------------------------------------------------ الجلسات والأمان
@app.before_request
def _security():
    if request.path.startswith("/api/sms/device/"):   # نقاط الهاتف: رمز جهاز مستقل (Bearer) لا جلسة ولا كوكيز ولا CSRF
        return None
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.path.startswith("/api/"):
        sent = request.headers.get("X-CSRF-Token", "")
        if not hmac.compare_digest(sent, session.get("csrf", "")):
            raise ApiError("انتهت صلاحية الجلسة، حدّث الصفحة وحاول مرة أخرى", 403)


@app.after_request
def _headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "same-origin"
    resp.headers["Permissions-Policy"] = "camera=(self), microphone=(), geolocation=()"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; connect-src 'self'; font-src 'self'; object-src 'none'; "
        "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
    )
    if PROD:
        resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    if request.path.startswith("/api/") and "Cache-Control" not in resp.headers:
        resp.headers["Cache-Control"] = "no-store"
    return resp


def current_user():
    if "user" in g:
        return g.user
    u = None
    uid = session.get("uid")
    if uid:
        row = db().execute("SELECT * FROM users WHERE id = ? AND active = 1", (uid,)).fetchone()
        if row and hmac.compare_digest(session.get("pv", ""), pw_stamp(row["password_hash"])):
            u = row
        else:
            session.pop("uid", None)
    g.user = u
    return u


def login_required(f):
    @wraps(f)
    def w(*a, **k):
        u = current_user()
        if not u:
            raise ApiError("يجب تسجيل الدخول", 401)
        if u["must_change_password"] and request.endpoint not in ("api_password", "api_logout", "api_session"):
            raise ApiError("يجب تغيير كلمة المرور أولاً", 403, must_change_password=True)
        return f(*a, **k)
    return w


def abbot_required(f):
    @wraps(f)
    @login_required
    def w(*a, **k):
        u = current_user()
        if u["role"] != "abbot" and not (u["role"] == "official" and request.endpoint in PERM_MAP):
            raise ApiError("هذه العملية لمشرف الدير فقط", 403)
        return f(*a, **k)
    return w


def full_scope(u):
    """من يرى كل الخطوط (مشرف الدير والمسؤولون بعد التحقق من صلاحيتهم). مشرف الخط مقيَّد بخطه."""
    return u["role"] in ("abbot", "official")


def user_line(u):
    cache = g.setdefault("_user_line", {})   # مرة واحدة لكل طلب (كانت تُنفَّذ عند كل scope_sql)
    if u["id"] not in cache:
        cache[u["id"]] = db().execute("SELECT * FROM lines WHERE supervisor_id = ?", (u["id"],)).fetchone()
    return cache[u["id"]]


def scope_sql(u, alias="m"):
    """شرط تقييد الأعضاء حسب صلاحية المستخدم."""
    if full_scope(u):
        return "1=1", []
    ln = user_line(u)
    if not ln:
        return "0=1", []
    return f"{alias}.line_id = ?", [ln["id"]]


def can_access_member(u, member):
    if full_scope(u):
        return True
    ln = user_line(u)
    return bool(ln and ln["id"] == member["line_id"])


def user_public(u):
    ln = user_line(u) if u["role"] == "line_supervisor" else None
    return {
        "id": u["id"], "username": u["username"], "phone": u["phone"], "role": u["role"], "full_name": u["full_name"],
        "has_photo": bool(u["photo"]), "must_change_password": bool(u["must_change_password"]),
        "line": {"id": ln["id"], "name": ln["name"], "region": ln["region"]} if ln else None,
        **org_public(u),
    }


# ------------------------------------------------------------------ الصور
def save_image(storage, max_side=600):
    data = storage.read(MAX_UPLOAD + 1)
    if not data:
        raise ApiError("الملف فارغ")
    if len(data) > MAX_UPLOAD:
        raise ApiError(f"حجم الصورة كبير جداً (الحد {MAX_UPLOAD / 1048576:g} ميغابايت)")
    try:
        probe = Image.open(io.BytesIO(data))
        if probe.format not in ALLOWED_IMG:
            raise ApiError("نوع الصورة غير مدعوم (JPEG أو PNG أو WEBP)")
        probe.verify()
        im = Image.open(io.BytesIO(data))
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        else:
            im = im.convert("RGB")
        im.thumbnail((max_side, max_side))
    except ApiError:
        raise
    except Exception:  # noqa: BLE001
        raise ApiError("تعذّر قراءة الصورة، تأكد أنها صورة صالحة")
    name = secrets.token_hex(16) + ".jpg"
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=86, optimize=True)
    photo_put(name, buf.getvalue())
    return name


# تخزين الصور: ملفات في SQLite المحلية، أو جدول photos (BYTEA) في PostgreSQL فتُنسخ وتُستعاد مع القاعدة
_PHOTO_RE = re.compile(r"[0-9a-f]{32}\.jpg")


def photo_put(name, data):
    if USE_PG:
        db().execute("INSERT INTO photos(name, data) VALUES (?, ?)", (name, data))
    else:
        (UPLOAD_DIR / name).write_bytes(data)


def photo_get(name):
    if not name or not _PHOTO_RE.fullmatch(name):
        return None
    if USE_PG:
        r = db().execute("SELECT data FROM photos WHERE name = ?", (name,)).fetchone()
        return bytes(r["data"]) if r else None
    try:
        return (UPLOAD_DIR / name).read_bytes()
    except OSError:
        return None


def remove_file(name):
    if name and _PHOTO_RE.fullmatch(name):
        try:
            if USE_PG:
                db().execute("DELETE FROM photos WHERE name = ?", (name,))
            else:
                (UPLOAD_DIR / name).unlink()
        except (OSError, DB.Error):
            pass


def photo_response(name):
    data = photo_get(name)
    if data is None:
        raise ApiError("لا توجد صورة", 404)
    r = send_file(io.BytesIO(data), mimetype="image/jpeg", max_age=0)
    r.headers["Cache-Control"] = "private, max-age=86400"
    return r


def thumb_data(name, size=220):
    data = photo_get(name)
    if data is None:
        return None
    try:
        im = Image.open(io.BytesIO(data))
        im.thumbnail((size, size))
        b = io.BytesIO()
        im.save(b, "JPEG", quality=80)
        return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()
    except Exception:  # noqa: BLE001
        return None


# ------------------------------------------------------------------ الصفحات
@app.get("/")
def index():
    r = send_from_directory(STATIC_DIR, "index.html")
    r.headers["Cache-Control"] = "no-cache"
    return r


@app.get("/healthz")
def healthz():
    try:
        d = db()
        if d.execute("SELECT COUNT(*) FROM events").fetchone()[0] != 6:
            return jsonify({"status": "error", "reason": "schema_not_initialised"}), 503
        return jsonify({"status": "ok", "db": DB.BACKEND})
    except Exception:  # noqa: BLE001
        return jsonify({"status": "error"}), 503


@app.get("/sw.js")
def sw():
    r = send_from_directory(STATIC_DIR, "sw.js", mimetype="application/javascript")
    r.headers["Cache-Control"] = "no-cache"
    r.headers["Service-Worker-Allowed"] = "/"
    return r


@app.get("/manifest.webmanifest")
def manifest():
    return send_from_directory(STATIC_DIR, "manifest.webmanifest", mimetype="application/manifest+json")


@app.get("/api/logo")
def logo():
    row = db().execute("SELECT value FROM settings WHERE key = 'logo'").fetchone()
    if row and photo_get(row["value"]) is not None:
        return photo_response(row["value"])
    return send_from_directory(STATIC_DIR / "img", "emblem.svg", mimetype="image/svg+xml")


# ------------------------------------------------------------------ تسجيل الدخول
def setting(key, default=""):
    r = db().execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return r["value"] if r else default


@app.get("/api/session")
def api_session():
    d = db()
    u = current_user()
    st = {r["key"]: r["value"] for r in d.execute("SELECT key, value FROM settings WHERE key IN ('monastery_name', 'logo')")}   # استعلام واحد بدل اثنين
    return jsonify({
        "csrf": session["csrf"],
        "setup_needed": False if u else d.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0,   # مستخدم مسجَّل ⇒ الإعداد منتهٍ حتماً
        "setup_code_required": bool(os.environ.get("DEIR_SETUP_CODE")),
        "user": user_public(u) if u else None,
        "monastery_name": st.get("monastery_name", "الدير"),
        "logo_v": st.get("logo", "default"),
        "server_time_ms": int(time.time() * 1000),
        "phone_cc": PHONE_CC,
    })


@app.get("/api/ping")
def api_ping():
    """فحص اتصال خفيف للواجهة (لا يتطلب دخولاً ولا يكشف بيانات)."""
    return jsonify({"ok": True, "server_time_ms": int(time.time() * 1000)})


@app.post("/api/setup")
def api_setup():
    data = body()
    code = os.environ.get("DEIR_SETUP_CODE")
    if code and not hmac.compare_digest(str(data.get("setup_code", "")), code):
        raise ApiError("رمز الإعداد غير صحيح", 403)
    username = clean(data.get("username"), 40, "اسم المستخدم")
    if not re.fullmatch(r"[A-Za-z0-9_.\-]{3,40}", username):
        raise ApiError("اسم المستخدم: 3 إلى 40 حرفاً إنجليزياً أو أرقاماً أو (_ . -)")
    full_name = clean(data.get("full_name"), 120, "الاسم الكامل")
    pw = data.get("password")
    check_password_rules(pw, username)
    with tx() as d:
        d.lock("setup")
        if d.execute("SELECT COUNT(*) FROM users").fetchone()[0] != 0:
            raise ApiError("تم إعداد النظام مسبقاً", 409)
        cur = d.execute(
            "INSERT INTO users(username, password_hash, role, full_name) VALUES (?,?, 'abbot', ?)",
            (username, generate_password_hash(pw), full_name))
        d.execute("INSERT INTO audit_log(ts, user_id, username, action, entity, entity_id, ip) VALUES (?,?,?,?,?,?,?)",
                  (now_iso(), cur.lastrowid, username, "setup.create_admin", "user", cur.lastrowid, request.remote_addr or ""))
    return jsonify({"ok": True})


_DUMMY_HASH = generate_password_hash("dummy-password-for-timing")


def login_blocked(username, ip):
    since = int(time.time()) - 600
    d = db()
    by_pair = d.execute("SELECT COUNT(*) FROM login_attempts WHERE ts > ? AND ok = 0 AND username = ? AND ip = ?",
                        (since, username.lower(), ip)).fetchone()[0]
    by_ip = d.execute("SELECT COUNT(*) FROM login_attempts WHERE ts > ? AND ok = 0 AND ip = ?", (since, ip)).fetchone()[0]
    return by_pair >= 5 or by_ip >= 20


@app.post("/api/login")
def api_login():
    data = body()
    ident = str(data.get("phone", data.get("username", ""))).strip()[:60]
    pw = str(data.get("password", ""))[:200]
    ip = request.remote_addr or ""
    d = db()
    phone = phone_canon(ident)
    key = phone or ident.lower()
    if login_blocked(key, ip):
        raise ApiError("محاولات كثيرة خاطئة. انتظر 10 دقائق ثم حاول مرة أخرى", 429)
    row = None
    if phone:
        row = d.execute("SELECT * FROM users WHERE phone = ? AND active = 1", (phone,)).fetchone()
    if row is None and ident:
        # توافق مع الحسابات القائمة: مشرف الدير (باسم المستخدم) ومن لم يُسجَّل جواله بعد
        row = d.execute("SELECT * FROM users WHERE lower(username) = lower(?) AND active = 1 "
                        "AND (role = 'abbot' OR phone IS NULL)", (ident,)).fetchone()
    ok = check_password_hash(row["password_hash"] if row else _DUMMY_HASH, pw) and row is not None
    d.execute("INSERT INTO login_attempts(username, ip, ts, ok) VALUES (?,?,?,?)", (key, ip, int(time.time()), int(ok)))
    d.execute("DELETE FROM login_attempts WHERE ts < ?", (int(time.time()) - 86400,))
    if not ok:
        audit("login.failed", "user", "", {"login": key}, username=key or "-")
        raise ApiError("رقم الجوال أو كلمة المرور غير صحيحة", 401)
    session.clear()
    session.permanent = True
    session["uid"] = row["id"]
    session["pv"] = pw_stamp(row["password_hash"])
    session["csrf"] = secrets.token_urlsafe(24)
    g.user = row
    audit("login.ok", "user", row["id"])
    return jsonify({"ok": True, "csrf": session["csrf"], "user": user_public(row)})


@app.post("/api/logout")
def api_logout():
    u = current_user()
    if u:
        audit("logout", "user", u["id"])
    session.clear()
    session["csrf"] = secrets.token_urlsafe(24)
    return jsonify({"ok": True, "csrf": session["csrf"]})


@app.post("/api/password")
@login_required
def api_password():
    u = current_user()
    data = body()
    if not check_password_hash(u["password_hash"], str(data.get("old_password", ""))):
        raise ApiError("كلمة المرور الحالية غير صحيحة", 403)
    new = data.get("new_password")
    check_password_rules(new, u["phone"] or u["username"])
    if new == data.get("old_password"):
        raise ApiError("اختر كلمة مرور مختلفة عن الحالية")
    h = generate_password_hash(new)
    with tx() as d:
        d.execute("UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?", (h, u["id"]))
        audit("password.change", "user", u["id"])
    session["pv"] = pw_stamp(h)
    return jsonify({"ok": True})


# ------------------------------------------------------------------ الإعدادات
@app.put("/api/settings")
@abbot_required
def api_settings():
    name = clean(body().get("monastery_name"), 80, "اسم الدير")
    with tx() as d:
        d.execute("INSERT INTO settings(key, value) VALUES ('monastery_name', ?) "
                  "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (name,))
        audit("settings.update", "settings", "monastery_name", {"monastery_name": name})
    return jsonify({"ok": True, "monastery_name": name})


@app.post("/api/settings/logo")
@abbot_required
def api_logo_upload():
    f = request.files.get("logo")
    if not f:
        raise ApiError("اختر ملف الشعار")
    new = save_image(f, 500)
    old = setting("logo", "")
    with tx() as d:
        d.execute("INSERT INTO settings(key, value) VALUES ('logo', ?) "
                  "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (new,))
        audit("settings.logo", "settings", "logo")
    remove_file(old)
    return jsonify({"ok": True, "logo_v": new})


# ------------------------------------------------------------------ مشرفو الخطوط والخطوط
def line_rows(u):
    sql = """SELECT l.id, l.name, l.region, l.supervisor_id, su.full_name AS supervisor_name, su.phone AS supervisor_phone,
                    su.active AS supervisor_active, (su.photo IS NOT NULL) AS supervisor_has_photo,
                    (SELECT COUNT(*) FROM members m WHERE m.line_id = l.id AND m.active = 1) AS members_count
             FROM lines l LEFT JOIN users su ON su.id = l.supervisor_id"""
    params = []
    if not full_scope(u):
        sql += " WHERE l.supervisor_id = ?"
        params.append(u["id"])
    sql += " ORDER BY l.name"
    return [dict(r) for r in db().execute(sql, params)]


@app.get("/api/lines")
@login_required
def api_lines():
    return jsonify({"lines": line_rows(current_user())})


def username_check(username):
    username = clean(username, 40, "اسم المستخدم")
    if not re.fullmatch(r"[A-Za-z0-9_.\-]{3,40}", username):
        raise ApiError("اسم المستخدم: 3 إلى 40 حرفاً إنجليزياً أو أرقاماً أو (_ . -)")
    return username


@app.post("/api/supervisors")
@abbot_required
def api_supervisor_create():
    data = body()
    phone = phone_check(data.get("phone"))
    full_name = clean(data.get("full_name"), 120, "اسم المشرف")
    line_name = clean(data.get("line_name"), 80, "اسم الخط")
    region = clean(data.get("region"), 80, "المنطقة")
    pw = data.get("password")
    check_password_rules(pw, phone)
    try:
        with tx() as d:
            # اسم المستخدم الداخلي = رقم الجوال (لا يظهر ولا يُستخدم للدخول)
            cur = d.execute(
                "INSERT INTO users(username, phone, password_hash, role, full_name, must_change_password, created_by) "
                "VALUES (?,?,?, 'line_supervisor', ?, 1, ?)",
                (phone, phone, generate_password_hash(pw), full_name, current_user()["id"]))
            uid = cur.lastrowid
            lc = d.execute("INSERT INTO lines(name, region, supervisor_id) VALUES (?,?,?)", (line_name, region, uid))
            audit("supervisor.create", "user", uid, {"phone": phone, "line": line_name, "line_id": lc.lastrowid})
    except DB.IntegrityError as e:
        msg = str(e)
        if "users.phone" in msg or "users.username" in msg:
            raise ApiError("رقم الجوال مسجّل لمشرف آخر", 409)
        if "lines.name" in msg:
            raise ApiError("يوجد خط بنفس الاسم", 409)
        raise
    return jsonify({"ok": True, "id": uid, "line_id": lc.lastrowid}), 201


@app.put("/api/supervisors/<int:uid>")
@abbot_required
def api_supervisor_update(uid):
    data = body()
    d = db()
    sup = d.execute("SELECT * FROM users WHERE id = ? AND role = 'line_supervisor'", (uid,)).fetchone()
    if not sup:
        raise ApiError("المشرف غير موجود", 404)
    ln = user_line(sup)
    fields, changes = {}, {}
    if "full_name" in data:
        fields["full_name"] = clean(data["full_name"], 120, "اسم المشرف")
    if "active" in data:
        fields["active"] = 1 if data["active"] else 0
    if data.get("phone"):
        fields["phone"] = phone_check(data["phone"])
    pw = data.get("new_password")
    if pw:
        check_password_rules(pw, fields.get("phone") or sup["phone"] or sup["username"])
        fields["password_hash"] = generate_password_hash(pw)
        fields["must_change_password"] = 1
    try:
        with tx() as t:
            if fields:
                t.execute("UPDATE users SET " + ", ".join(f"{k} = ?" for k in fields) + " WHERE id = ?",
                          [*fields.values(), uid])
                changes = {k: ("***" if k == "password_hash" else v) for k, v in fields.items()}
            if ln and ("line_name" in data or "region" in data):
                nm = clean(data.get("line_name", ln["name"]), 80, "اسم الخط")
                rg = clean(data.get("region", ln["region"]), 80, "المنطقة")
                t.execute("UPDATE lines SET name = ?, region = ? WHERE id = ?", (nm, rg, ln["id"]))
                changes.update({"line_name": nm, "region": rg})
            audit("supervisor.update", "user", uid, changes)
    except DB.IntegrityError as e:
        if "users.phone" in str(e):
            raise ApiError("رقم الجوال مسجّل لمشرف آخر", 409)
        raise ApiError("يوجد خط بنفس الاسم", 409)
    if "phone" in fields and fields["phone"] != sup["phone"] and hasattr(sys.modules[__name__], "sms_staff_phone_changed"):
        sms_staff_phone_changed("user", uid, fields["phone"])    # الموافقة كانت على الرقم القديم
    return jsonify({"ok": True})


@app.post("/api/lines")
@abbot_required
def api_line_create():
    data = body()
    name = clean(data.get("name"), 80, "اسم الخط")
    region = clean(data.get("region"), 80, "المنطقة")
    try:
        with tx() as d:
            cur = d.execute("INSERT INTO lines(name, region) VALUES (?,?)", (name, region))
            audit("line.create", "line", cur.lastrowid, {"name": name, "region": region})
    except DB.IntegrityError:
        raise ApiError("يوجد خط بنفس الاسم", 409)
    return jsonify({"ok": True, "id": cur.lastrowid}), 201


@app.put("/api/lines/<int:lid>")
@abbot_required
def api_line_update(lid):
    data = body()
    d = db()
    ln = d.execute("SELECT * FROM lines WHERE id = ?", (lid,)).fetchone()
    if not ln:
        raise ApiError("الخط غير موجود", 404)
    name = clean(data.get("name", ln["name"]), 80, "اسم الخط")
    region = clean(data.get("region", ln["region"]), 80, "المنطقة")
    sup = ln["supervisor_id"]
    if "supervisor_id" in data:
        sup = data["supervisor_id"] or None
        if sup is not None:
            sup = to_int(sup, "المشرف")
            u = d.execute("SELECT id FROM users WHERE id = ? AND role = 'line_supervisor'", (sup,)).fetchone()
            if not u:
                raise ApiError("المشرف غير موجود", 404)
    conflicts = []
    base = data.get("_base")
    if isinstance(base, dict):  # دمج على مستوى الحقل لتعديل قادم من جهاز دون إنترنت
        mine = {"name": name, "region": region, "supervisor_id": sup}
        cur = {"name": ln["name"], "region": ln["region"], "supervisor_id": ln["supervisor_id"]}
        for k in list(mine):
            if k not in base or mine[k] == base[k]:
                mine[k] = cur[k]
            elif cur[k] != base[k] and cur[k] != mine[k]:
                conflicts.append({"field": k, "mine": mine[k], "theirs": cur[k]})
                mine[k] = cur[k]
        name, region, sup = mine["name"], mine["region"], mine["supervisor_id"]
    try:
        with tx() as t:
            t.execute("UPDATE lines SET name = ?, region = ?, supervisor_id = ? WHERE id = ?", (name, region, sup, lid))
            audit("line.update", "line", lid, {"name": name, "region": region, "supervisor_id": sup})
            if conflicts:
                audit("line.conflict", "line", lid, {"conflicts": conflicts})
    except DB.IntegrityError as e:
        if "supervisor_id" in str(e):
            raise ApiError("هذا المشرف مسؤول عن خط آخر", 409)
        raise ApiError("يوجد خط بنفس الاسم", 409)
    return jsonify({"ok": True, "conflicts": conflicts})


@app.get("/api/supervisors")
@abbot_required
def api_supervisors():
    rows = db().execute("""SELECT u.id, u.username, u.phone, u.full_name, u.active, u.must_change_password, (u.photo IS NOT NULL) AS has_photo,
                                  l.id AS line_id, l.name AS line_name, l.region
                           FROM users u LEFT JOIN lines l ON l.supervisor_id = u.id
                           WHERE u.role = 'line_supervisor' ORDER BY u.full_name""").fetchall()
    return jsonify({"supervisors": [dict(r) for r in rows]})


@app.put("/api/profile")
@login_required
def api_profile():
    u = current_user()
    data = body()
    full_name = clean(data.get("full_name", u["full_name"]), 120, "الاسم")
    try:
        with tx() as d:
            d.execute("UPDATE users SET full_name = ? WHERE id = ?", (full_name, u["id"]))
            det = {"full_name": full_name}
            ln = user_line(u)
            if u["role"] == "line_supervisor" and ln and ("line_name" in data or "region" in data):
                nm = clean(data.get("line_name", ln["name"]), 80, "اسم الخط")
                rg = clean(data.get("region", ln["region"]), 80, "المنطقة")
                d.execute("UPDATE lines SET name = ?, region = ? WHERE id = ?", (nm, rg, ln["id"]))
                det.update({"line_name": nm, "region": rg})
            audit("profile.update", "user", u["id"], det)
    except DB.IntegrityError:
        raise ApiError("يوجد خط بنفس الاسم", 409)
    return jsonify({"ok": True})


def set_user_photo(uid, storage):
    d = db()
    new = save_image(storage)
    old = d.execute("SELECT photo FROM users WHERE id = ?", (uid,)).fetchone()["photo"]
    with tx() as t:
        t.execute("UPDATE users SET photo = ? WHERE id = ?", (new, uid))
        audit("user.photo", "user", uid)
    remove_file(old)


@app.post("/api/profile/photo")
@login_required
def api_profile_photo():
    f = request.files.get("photo")
    if not f:
        raise ApiError("اختر صورة")
    set_user_photo(current_user()["id"], f)
    return jsonify({"ok": True})


@app.post("/api/supervisors/<int:uid>/photo")
@abbot_required
def api_supervisor_photo(uid):
    if not db().execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone():
        raise ApiError("المستخدم غير موجود", 404)
    f = request.files.get("photo")
    if not f:
        raise ApiError("اختر صورة")
    set_user_photo(uid, f)
    return jsonify({"ok": True})


@app.get("/api/users/<int:uid>/photo")
@login_required
def api_user_photo(uid):
    u = current_user()
    r = db().execute("SELECT id, photo, role FROM users WHERE id = ?", (uid,)).fetchone()
    if not r:
        raise ApiError("غير موجود", 404)
    if not full_scope(u) and u["id"] != uid:
        raise ApiError("غير مسموح", 403)
    return photo_response(r["photo"])


# ------------------------------------------------------------------ الأعضاء
def member_dict(r):
    return {
        "id": r["id"], "member_no": r["member_no"], "full_name": r["full_name"], "region": r["region"], "age": r["age"],
        "line_id": r["line_id"], "line_name": r["line_name"], "supervisor_name": r["supervisor_name"],
        "has_photo": bool(r["photo"]), "photo_v": r["updated_at"], "active": bool(r["active"]), "created_at": r["created_at"],
        "phone": r["phone"], "phone_missing": not r["phone"], "wa_consent": bool(r["wa_consent"]), "sms_consent": bool(r["sms_consent"]),
        "wa_consent_at": r["wa_consent_at"], "wa_withdrawn_at": r["wa_withdrawn_at"],
    }


MEMBER_SELECT = """SELECT m.*, l.name AS line_name, su.full_name AS supervisor_name
                   FROM members m JOIN lines l ON l.id = m.line_id LEFT JOIN users su ON su.id = l.supervisor_id"""


def get_member(mid):
    r = db().execute(MEMBER_SELECT + " WHERE m.id = ?", (mid,)).fetchone()
    if not r:
        raise ApiError("العضو غير موجود", 404)
    if not can_access_member(current_user(), r):
        raise ApiError("ليس لديك صلاحية على هذا العضو", 403)
    return r


@app.get("/api/members")
@login_required
def api_members():
    u = current_user()
    sc, params = scope_sql(u)
    where = [sc]
    q = request.args.get("q", "").strip()
    if q:
        qd = q.translate(_DIGITS)
        if qd.isdigit():
            where.append("(CAST(m.member_no AS TEXT) LIKE ? ESCAPE '\\' OR m.name_norm LIKE ? ESCAPE '\\' OR (LENGTH(?) >= 6 AND m.phone LIKE ? ESCAPE '\\'))")
            params += [like_escape(qd) + "%", "%" + like_escape(norm_name(q)) + "%", qd, "%" + like_escape(qd.lstrip("0")) + "%"]
        else:
            where.append("m.name_norm LIKE ? ESCAPE '\\'")
            params.append("%" + like_escape(norm_name(q)) + "%")
    if request.args.get("line_id"):
        where.append("m.line_id = ?")
        params.append(to_int(request.args["line_id"], "الخط"))
    if request.args.get("region"):
        where.append("m.region = ?")
        params.append(request.args["region"])
    status = request.args.get("status", "active")
    if status == "active":
        where.append("m.active = 1")
    elif status == "inactive":
        where.append("m.active = 0")
    if request.args.get("no_phone") == "1":
        where.append("(m.phone IS NULL OR m.phone = '')")
    page = max(1, to_int(request.args.get("page", 1), "الصفحة"))
    per = min(100, max(5, to_int(request.args.get("per", 25), "العدد")))
    d = db()
    # استعلام واحد: الصفحة + الإجمالي (نافذة COUNT OVER) + عدد من بلا جوال (استعلام فرعي ثابت) — كانت ٣ رحلات إلى القاعدة
    rows = d.execute("SELECT x.*, COUNT(*) OVER () AS _total, (SELECT COUNT(*) FROM members m WHERE " + sc + " AND m.active = 1 AND (m.phone IS NULL OR m.phone = '')) AS _missing FROM ("
                     + MEMBER_SELECT + " WHERE " + " AND ".join(where) + ") x ORDER BY x.full_name LIMIT ? OFFSET ?",
                     [*scope_sql(u)[1], *params, per, (page - 1) * per]).fetchall()
    if rows:
        total, missing = rows[0]["_total"], rows[0]["_missing"]
    else:   # صفحة فارغة (خلف النهاية أو بلا نتائج): نحسب الإجمالي بشكل منفصل
        total = d.execute("SELECT COUNT(*) FROM members m WHERE " + " AND ".join(where), params).fetchone()[0]
        missing = d.execute("SELECT COUNT(*) FROM members m WHERE " + sc + " AND m.active = 1 AND (m.phone IS NULL OR m.phone = '')", scope_sql(u)[1]).fetchone()[0]
    return jsonify({"items": [member_dict(r) for r in rows], "total": total, "page": page, "per": per, "missing_phone": missing})


@app.get("/api/regions")
@login_required
def api_regions():
    sc, params = scope_sql(current_user())
    rows = db().execute(f"SELECT DISTINCT m.region FROM members m WHERE {sc} AND m.active = 1 ORDER BY m.region", params).fetchall()
    return jsonify({"regions": [r["region"] for r in rows]})


@app.get("/api/members/<int:mid>")
@login_required
def api_member(mid):
    return jsonify({"member": member_dict(get_member(mid))})


def parse_member_form(u, existing=None):
    f = request.form
    full_name = clean(f.get("full_name"), 120, "الاسم الكامل")
    if len(full_name.split(" ")) < 2:
        raise ApiError("اكتب الاسم الكامل (اسمان على الأقل)")
    region = clean(f.get("region"), 80, "المنطقة")
    age = to_int(f.get("age"), "العمر", 1, 120)
    if full_scope(u):
        line_id = to_int(f.get("line_id", existing["line_id"] if existing else ""), "الخط")
        li = db().execute("SELECT l.name, su.full_name AS sup FROM lines l LEFT JOIN users su ON su.id = l.supervisor_id WHERE l.id = ?", (line_id,)).fetchone()
        if not li:
            raise ApiError("الخط غير موجود", 404)
        g.line_info = (li["name"], li["sup"])
    else:
        ln = user_line(u)
        if not ln:
            raise ApiError("حسابك غير مرتبط بخط", 403)
        if f.get("line_id") and to_int(f.get("line_id"), "الخط") != ln["id"]:
            raise ApiError("لا يمكنك التسجيل أو النقل إلى خط آخر", 403)
        line_id = ln["id"]
        g.line_info = (ln["name"], u["full_name"])
    return full_name, region, age, line_id


def parse_member_extra(existing=None):
    """رقم الجوال (إلزامي عند التسجيل) وموافقة واتساب (اختيارية، الافتراضي: غير موافق)."""
    f = request.form
    raw = f.get("phone")
    if existing is None:
        if not str(raw or "").strip():
            raise ApiError("رقم الجوال مطلوب لتسجيل العضو")
        phone = phone_check(raw)
    elif raw is None:
        phone = existing["phone"]            # حقل لم يُرسَل (عميل قديم): يبقى كما هو
    elif not str(raw).strip():
        if existing["phone"]:
            raise ApiError("لا يمكن إزالة رقم الجوال المسجّل. عدّله أو اتركه كما هو")
        phone = None                         # عضو قديم بلا رقم: يمكن تعديل بقية بياناته دون إلزامه
    else:
        phone = phone_check(raw)
    c = f.get("wa_consent")
    consent = bool(existing["wa_consent"]) if c is None and existing else (str(c).lower() in ("1", "true", "on"))
    if consent and not phone:
        raise ApiError("سجّل رقم الجوال قبل تسجيل الموافقة على تنبيهات واتساب")
    sc = f.get("sms_consent")
    sms_consent = bool(existing["sms_consent"]) if sc is None and existing else (str(sc).lower() in ("1", "true", "on"))
    if (consent or sms_consent) and not phone:
        raise ApiError("سجّل رقم الجوال قبل تفعيل الموافقة على التنبيهات")
    return phone, consent, sms_consent


def phone_taken(phone, exclude_id=None):
    if phone and db().execute("SELECT 1 FROM members WHERE phone = ? AND id <> ?", (phone, exclude_id or 0)).fetchone():
        raise ApiError("رقم الجوال هذا مسجّل لمستفيد آخر", 409, code="phone_taken")


def consent_values(old, consent, u):
    """(wa_consent, wa_consent_at, wa_consent_by, wa_withdrawn_at): وقت المنح أو السحب يُسجَّل عند أي تغيير فقط."""
    was = bool(old["wa_consent"]) if old else False
    if consent and not was:
        return 1, now_iso(), u["id"], None
    if not consent and was:
        return 0, None, None, now_iso()
    if old:
        return (1 if was else 0), old["wa_consent_at"], old["wa_consent_by"], old["wa_withdrawn_at"]
    return 0, None, None, None


def find_duplicates(u, name_norm, exclude_id=None):
    rows = db().execute(
        "SELECT m.id, m.member_no, m.full_name, m.age, m.line_id, l.name AS line_name FROM members m "
        "JOIN lines l ON l.id = m.line_id WHERE m.name_norm = ? AND m.active = 1 AND m.id <> ?",
        (name_norm, exclude_id or 0)).fetchall()
    out = []
    for r in rows:
        if can_access_member(u, r):
            out.append({"member_no": r["member_no"], "full_name": r["full_name"], "age": r["age"], "line_name": r["line_name"]})
        else:
            out.append({"member_no": None, "full_name": None, "age": None, "line_name": "خط آخر"})
    return out


@app.post("/api/members")
@login_required
def api_member_create():
    u = current_user()
    full_name, region, age, line_id = parse_member_form(u)
    phone, consent, sms_consent = parse_member_extra()
    phone_taken(phone)
    nn = norm_name(full_name)
    force = request.form.get("force") == "1"
    dups = find_duplicates(u, nn)
    if dups and not force:
        raise ApiError("يوجد شخص مسجّل بنفس الاسم. هل تريد المتابعة؟", 409, code="duplicate", matches=dups)
    photo = save_image(request.files["photo"]) if request.files.get("photo") else None
    wc = consent_values(None, consent, u)
    token, ts = secrets.token_urlsafe(9), now_iso()
    try:
        for attempt in range(8):
            try:
                with tx() as d:
                    # رقم العضوية يُحسب داخل INSERT نفسه (بدل قفل + استعلام MAX = رحلتان إضافيتان إلى القاعدة)؛ والتزامن يحميه القيد UNIQUE مع إعادة المحاولة
                    row = d.execute(
                        "INSERT INTO members(member_no, qr_token, full_name, name_norm, region, age, photo, line_id, created_at, created_by, updated_at, updated_by, "
                        "phone, wa_consent, wa_consent_at, wa_consent_by, wa_withdrawn_at, sms_consent) "
                        "SELECT COALESCE(MAX(member_no) + 1, ?), ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,? FROM members RETURNING id, member_no",
                        (FIRST_MEMBER_NO, token, full_name, nn, region, age, photo, line_id, ts, u["id"], ts, u["id"], phone, *wc, 1 if sms_consent else 0)).fetchone()
                    mid, no = row["id"], row["member_no"]
                    audit("member.create", "member", mid,
                          {"member_no": no, "full_name": full_name, "line_id": line_id, "forced_duplicate": bool(dups), "wa_consent": consent})
                break
            except DB.IntegrityError as e:
                if "member_no" in str(e) and attempt < 7:   # سباق على الرقم نفسه مع طلب آخر: نعيد الحساب
                    continue
                raise
    except DB.IntegrityError as e:
        remove_file(photo)
        if "phone" in str(e):
            raise ApiError("رقم الجوال هذا مسجّل لمستفيد آخر", 409, code="phone_taken")
        raise
    except Exception:
        remove_file(photo)
        raise
    ln_name, sup = g.line_info
    return jsonify({"ok": True, "member": member_dict({
        "id": mid, "member_no": no, "full_name": full_name, "region": region, "age": age, "line_id": line_id, "line_name": ln_name, "supervisor_name": sup,
        "photo": photo, "updated_at": ts, "active": 1, "created_at": ts, "phone": phone, "wa_consent": wc[0], "wa_consent_at": wc[1], "wa_withdrawn_at": wc[3], "sms_consent": 1 if sms_consent else 0})}), 201


@app.put("/api/members/<int:mid>")
@login_required
def api_member_update(mid):
    u = current_user()
    old = get_member(mid)
    full_name, region, age, line_id = parse_member_form(u, old)
    phone, consent, sms_consent = parse_member_extra(old)
    nn = norm_name(full_name)
    if nn != old["name_norm"] and request.form.get("force") != "1":
        dups = find_duplicates(u, nn, mid)
        if dups:
            raise ApiError("يوجد شخص مسجّل بنفس الاسم. هل تريد المتابعة؟", 409, code="duplicate", matches=dups)
    photo = old["photo"]
    new_photo = save_image(request.files["photo"]) if request.files.get("photo") else None
    conflicts = []
    base = None
    try:
        base = json.loads(request.form.get("_base") or "null")
    except ValueError:
        base = None
    if isinstance(base, dict):  # تعديل قادم من جهاز كان دون إنترنت: دمج على مستوى الحقل دون فقد أي تعديل
        mine = {"full_name": full_name, "region": region, "age": age, "line_id": line_id, "phone": phone, "wa_consent": 1 if consent else 0, "sms_consent": 1 if sms_consent else 0}
        for k in list(mine):
            if k not in base or mine[k] == base[k]:
                mine[k] = old[k]            # لم يعدّله هذا الجهاز ⇒ نُبقي القيمة الحالية على الخادم
            elif old[k] != base[k] and old[k] != mine[k]:
                conflicts.append({"field": k, "mine": mine[k], "theirs": old[k]})  # عُدّل في مكانين بقيمتين مختلفتين
                mine[k] = old[k]
        full_name, region, age, line_id = mine["full_name"], mine["region"], mine["age"], mine["line_id"]
        phone, consent, sms_consent = mine["phone"], bool(mine["wa_consent"]), bool(mine["sms_consent"])
        if not phone:
            consent = sms_consent = False
        nn = norm_name(full_name)
    if phone != old["phone"]:
        phone_taken(phone, mid)
    changes = {k: v for k, v in {"full_name": full_name, "region": region, "age": age, "line_id": line_id, "phone": phone}.items()
               if v != old[k]}
    wc = consent_values(old, consent, u)
    if wc[0] != old["wa_consent"]:
        changes["wa_consent"] = bool(wc[0])
    if sms_consent != bool(old["sms_consent"]):
        changes["sms_consent"] = sms_consent
    if new_photo:
        changes["photo"] = "updated"
    try:
        with tx() as d:
            d.execute("UPDATE members SET full_name=?, name_norm=?, region=?, age=?, line_id=?, photo=?, updated_at=?, updated_by=?, "
                      "phone=?, wa_consent=?, wa_consent_at=?, wa_consent_by=?, wa_withdrawn_at=?, sms_consent=? WHERE id=?",
                      (full_name, nn, region, age, line_id, new_photo or photo, now_iso(), u["id"], phone, *wc, 1 if sms_consent else 0, mid))
            if not sms_consent and old["sms_consent"]:
                d.execute("UPDATE sms_queue SET status = 'failed', error_code = 'consent_withdrawn', error_msg = ?, finished_at = ? WHERE member_id = ? AND status = 'pending'", ("سُحبت موافقة SMS", now_iso(), mid))
            if not wc[0] and old["wa_consent"]:   # سُحبت الموافقة: تُلغى التنبيهات المعلّقة فوراً
                d.execute("UPDATE wa_deliveries SET status = 'skipped', updated_at = ?, updated_by = ? WHERE member_id = ? AND status IN ('pending','opened','failed')",
                          (now_iso(), u["id"], mid))
            audit("member.update", "member", mid, changes)
            if conflicts:  # القيمة المرفوضة محفوظة هنا ليراجعها المشرف ولا تضيع
                audit("member.conflict", "member", mid, {"conflicts": conflicts})
    except DB.IntegrityError as e:
        remove_file(new_photo)
        if "phone" in str(e):
            raise ApiError("رقم الجوال هذا مسجّل لمستفيد آخر", 409, code="phone_taken")
        raise
    except Exception:
        remove_file(new_photo)
        raise
    if new_photo:
        remove_file(photo)
    return jsonify({"ok": True, "member": member_dict(get_member(mid)), "conflicts": conflicts})


@app.post("/api/members/<int:mid>/active")
@abbot_required
def api_member_active(mid):
    m = get_member(mid)
    val = 1 if body().get("active") else 0
    with tx() as d:
        d.execute("UPDATE members SET active = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                  (val, now_iso(), current_user()["id"], mid))
        audit("member.activate" if val else "member.deactivate", "member", mid, {"member_no": m["member_no"]})
    return jsonify({"ok": True})


@app.get("/api/members/<int:mid>/attendance")
@login_required
def api_member_attendance(mid):
    get_member(mid)
    rows = db().execute(
        "SELECT e.id, e.name, a.scanned_at, a.scanned_by_name, a.method FROM events e "
        "LEFT JOIN attendance a ON a.event_id = e.id AND a.member_id = ? ORDER BY e.id", (mid,)).fetchall()
    return jsonify({"events": [dict(r) for r in rows]})


@app.get("/api/members/<int:mid>/photo")
@login_required
def api_member_photo(mid):
    return photo_response(get_member(mid)["photo"])


@app.get("/api/cards")
@login_required
def api_cards():
    u = current_user()
    sc, params = scope_sql(u)
    where = [sc, "m.active = 1"]
    if request.args.get("ids"):
        ids = [to_int(x, "المعرّف") for x in request.args["ids"].split(",") if x.strip()][:500]
        if not ids:
            raise ApiError("لا توجد بطاقات للطباعة")
        where.append("m.id IN (" + ",".join("?" * len(ids)) + ")")
        params += ids
    elif request.args.get("line_id"):
        where.append("m.line_id = ?")
        params.append(to_int(request.args["line_id"], "الخط"))
    else:
        raise ApiError("حدد الأعضاء أو الخط")
    rows = db().execute(MEMBER_SELECT + " WHERE " + " AND ".join(where) + " ORDER BY l.name, m.full_name LIMIT 1000", params).fetchall()
    if not rows:
        raise ApiError("لا توجد بطاقات مطابقة ضمن صلاحياتك", 404)
    with tx():
        audit("offline.prefetch.cards" if request.args.get("prefetch") == "1" else "cards.print", "member", "", {"count": len(rows)})
    return jsonify({
        "monastery_name": setting("monastery_name", "الدير"), "logo_v": setting("logo", "default"),
        "cards": [{**member_dict(r), "qr": f"DEIR1.{r['member_no']}.{r['qr_token']}"} for r in rows],
    })


# ------------------------------------------------------------------ المناسبات
def event_dict(r):
    return {"id": r["id"], "name": r["name"], "event_date": r["event_date"], "event_time": r["event_time"], "reminder_message": r["reminder_message"], "is_open": bool(r["is_open"]), "notes": r["notes"]}


@app.get("/api/offline/bundle")
@login_required
def api_offline_bundle():
    """حزمة العمل دون اتصال لمشرف الخط: المناسبات + أعضاء خطه فقط (بصمة SHA-256 لرمز QR لا الرمز نفسه)."""
    u = current_user()
    rows = []
    if full_scope(u):
        rows = db().execute("SELECT member_no, qr_token, full_name, region, active FROM members ORDER BY member_no").fetchall()
    else:
        ln = user_line(u)
        if ln:
            rows = db().execute("SELECT member_no, qr_token, full_name, region, active FROM members WHERE line_id = ? ORDER BY member_no",
                                (ln["id"],)).fetchall()
    evs = db().execute("SELECT * FROM events ORDER BY id").fetchall()
    return jsonify({
        "server_time_ms": int(time.time() * 1000),
        "user": user_public(u),
        "events": [event_dict(e) for e in evs],
        "members": [{"no": r["member_no"], "name": r["full_name"], "region": r["region"], "active": bool(r["active"]),
                     "h": hashlib.sha256(r["qr_token"].encode()).hexdigest()} for r in rows],
    })


@app.get("/api/events")
@login_required
def api_events():
    rows = db().execute("SELECT * FROM events ORDER BY id").fetchall()
    return jsonify({"events": [event_dict(r) for r in rows]})


@app.put("/api/events/<int:eid>")
@abbot_required
def api_event_update(eid):
    data = body()
    d = db()
    ev = d.execute("SELECT * FROM events WHERE id = ?", (eid,)).fetchone()
    if not ev:
        raise ApiError("المناسبة غير موجودة", 404)
    if "name" in data and data["name"] != ev["name"]:
        raise ApiError("لا يمكن تغيير أسماء المناسبات الست", 403)
    date = ev["event_date"]
    if "event_date" in data:
        date = (data["event_date"] or "").strip() or None
        if date:
            try:
                dt.date.fromisoformat(date)
            except ValueError:
                raise ApiError("تاريخ غير صالح")
    is_open = ev["is_open"] if "is_open" not in data else (1 if data["is_open"] else 0)
    notes = ev["notes"] if "notes" not in data else clean(data["notes"], 300, "الملاحظات", required=False)
    event_time = ev["event_time"] if "event_time" not in data else clean(data["event_time"], 5, "وقت المناسبة", required=False)
    if event_time and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", event_time):
        raise ApiError("وقت المناسبة غير صالح")
    reminder_message = ev["reminder_message"] if "reminder_message" not in data else clean(data["reminder_message"], 450, "نص التذكير", required=False)
    with tx() as t:
        t.execute("UPDATE events SET event_date=?, event_time=?, reminder_message=?, is_open=?, notes=?, updated_at=?, updated_by=? WHERE id=?",
                  (date, event_time, reminder_message, is_open, notes, now_iso(), current_user()["id"], eid))
        audit("event.update", "event", eid, {"event_date": date, "event_time": event_time, "is_open": is_open, "notes": notes})
    return jsonify({"ok": True})


# ------------------------------------------------------------------ الحضور
_manual_hits = {}
QR_RE = re.compile(r"^DEIR1\.(\d{1,12})\.([A-Za-z0-9_\-]{8,40})$")
OP_RE = re.compile(r"^[0-9A-Za-z\-]{16,64}$")
DEV_RE = re.compile(r"^[0-9A-Za-z\-_]{8,64}$")


def _person(member):
    return {"id": member["id"], "member_no": member["member_no"], "full_name": member["full_name"],
            "region": member["region"], "line_name": member["line_name"], "photo": thumb_data(member["photo"])}


def _scan_reply(status, member, ev, first, extra=None):
    out = {"status": status, "message": "تم تسجيل الحضور" if status == "ok" else "سبق تسجيل الحضور",
           "member": _person(member), "event": {"id": ev["id"], "name": ev["name"]},
           "first": {"at": first["scanned_at"], "by": first["scanned_by_name"]}}
    out.update(extra or {})
    return jsonify(out)


def _replay(op_id, u):
    """عملية أُرسلت سابقاً (إعادة إرسال بعد انقطاع): نعيد نتيجتها دون تسجيل جديد."""
    d = db()
    prev = d.execute("SELECT * FROM attendance_scans WHERE op_id = ?", (op_id,)).fetchone()
    if not prev:
        return None
    if prev["scanned_by"] != u["id"]:
        raise ApiError("معرّف العملية مستخدم من حساب آخر", 409)
    member = d.execute(MEMBER_SELECT + " WHERE m.id = ?", (prev["member_id"],)).fetchone()
    ev = d.execute("SELECT * FROM events WHERE id = ?", (prev["event_id"],)).fetchone()
    cur = d.execute("SELECT scanned_at, scanned_by_name FROM attendance WHERE event_id = ? AND member_id = ?",
                    (prev["event_id"], prev["member_id"])).fetchone() or prev
    return _scan_reply("duplicate" if prev["result"] == "duplicate" else "ok", member, ev, cur, {"replayed": True})


@app.post("/api/attendance/scan")
@login_required
def api_scan():
    u = current_user()
    data = body()
    eid = to_int(data.get("event_id"), "المناسبة", 1, 6)
    method = data.get("method", "qr")
    code = str(data.get("code", "")).strip()[:100]
    op_id = data.get("op_id")
    if op_id is not None and not (isinstance(op_id, str) and OP_RE.match(op_id)):
        raise ApiError("معرّف العملية غير صالح")
    device_id = data.get("device_id")
    if device_id is not None and not (isinstance(device_id, str) and DEV_RE.match(device_id)):
        raise ApiError("معرّف الجهاز غير صالح")
    d = db()

    def fail(msg, status=400, **extra):
        if method == "manual":  # حتى المحاولات الفاشلة تُوثَّق
            audit("attendance.manual_failed", "attendance", "", {"event_id": eid, "input": code[:30], "reason": extra.get("code") or msg})
        raise ApiError(msg, status, **extra)

    ev = d.execute("SELECT * FROM events WHERE id = ?", (eid,)).fetchone()
    if not ev:
        raise ApiError("المناسبة غير موجودة", 404)
    if op_id:
        r = _replay(op_id, u)
        if r:
            return r
    if method == "qr":
        m = QR_RE.match(code)
        if not m:
            fail("هذا الرمز ليس بطاقة عضوية صالحة", 400, code="invalid_card")
        member = d.execute(MEMBER_SELECT + " WHERE m.member_no = ?", (int(m.group(1)),)).fetchone()
        if not member or not hmac.compare_digest(member["qr_token"], m.group(2)):
            fail("بطاقة غير صالحة أو غير معروفة", 404, code="invalid_card")
    elif method == "manual":
        # حد المحاولات محسوب من سجل العمليات (لا ذاكرة محلية) فيصلح مع نسخ خادم متعددة
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=60)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        recent = d.execute("SELECT COUNT(*) FROM audit_log WHERE user_id = ? AND action LIKE 'attendance.manual%' AND ts > ?",
                           (u["id"], cutoff)).fetchone()[0]
        if recent >= 40:
            fail("محاولات إدخال يدوي كثيرة، انتظر دقيقة", 429, code="rate_limited")
        no = to_int(code, "رقم العضوية", 0, 10**12)
        member = d.execute(MEMBER_SELECT + " WHERE m.member_no = ?", (no,)).fetchone()
        if not member:
            fail("لا يوجد عضو بهذا الرقم", 404, code="not_found")
    else:
        raise ApiError("طريقة غير معروفة")
    if not member["active"]:
        fail("هذا العضو معطّل ولا يمكن تسجيل حضوره", 409, code="inactive")

    scanned_at, offline = now_iso(), 0
    client_ts = None
    try:  # وقت ساعة الجهاز الخام: يُحفظ للتدقيق فقط ولا يُعتمد وحده كوقت للحضور
        cts = float(data.get("client_ts"))
        if abs(cts / 1000.0 - time.time()) < 400 * 86400:
            client_ts = dt.datetime.fromtimestamp(cts / 1000.0, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    ots = data.get("offline_ts")
    if ots:
        try:
            t = float(ots) / 1000.0
            if time.time() - 7 * 86400 <= t <= time.time() + 300:
                scanned_at = dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
                offline = 1
        except (TypeError, ValueError, OverflowError, OSError):
            pass
    if not ev["is_open"]:
        # مسح دون اتصال تم قبل إغلاق المناسبة يُقبل؛ غير ذلك يُرفض
        if not (offline and ev["updated_at"] and scanned_at <= ev["updated_at"]):
            fail("تسجيل الحضور مغلق لهذه المناسبة", 409, code="closed")

    received = now_iso()
    try:
        with tx() as t:
            t.lock(f"att:{eid}:{member['id']}")  # يسلسل مسحين متزامنين لنفس العضو والمناسبة
            existing = t.execute("SELECT * FROM attendance WHERE event_id = ? AND member_id = ?", (eid, member["id"])).fetchone()
            superseded = None
            if existing is None:
                result = "recorded"
            elif offline and scanned_at < existing["scanned_at"]:
                # هذا المسح أقدم (جوال آخر مزامن متأخراً): نحتفظ بأقدم وقت حضور فعلي
                superseded = dict(existing)
                t.execute("DELETE FROM attendance WHERE id = ?", (existing["id"],))
                result = "superseded"
            else:
                result = "duplicate"
            if result != "duplicate":
                cur = t.execute(
                    "INSERT INTO attendance(event_id, member_id, scanned_at, scanned_by, scanned_by_name, method, offline) VALUES (?,?,?,?,?,?,?)",
                    (eid, member["id"], scanned_at, u["id"], u["full_name"], method, offline))
                att_id = cur.lastrowid
            else:
                att_id = existing["id"]
            t.execute(
                "INSERT INTO attendance_scans(op_id, event_id, member_id, scanned_at, received_at, scanned_by, scanned_by_name, method, offline, result, device_id, client_ts) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (op_id, eid, member["id"], scanned_at, received, u["id"], u["full_name"], method, offline, result, device_id, client_ts))
            det = {"event_id": eid, "event": ev["name"], "member_no": member["member_no"], "member": member["full_name"],
                   "method": method, "offline": offline, "scanned_at": scanned_at, "result": result}
            if offline:
                det.update({"device": device_id, "client_ts": client_ts, "received_at": received})
            if method == "manual":
                audit("attendance.manual" if result != "duplicate" else "attendance.manual_duplicate", "attendance", att_id, det)
            elif result != "duplicate":
                audit("attendance.record", "attendance", att_id, det)
            if superseded:
                audit("attendance.superseded", "attendance", att_id,
                      {**det, "earlier_replaced": {"at": superseded["scanned_at"], "by": superseded["scanned_by_name"], "method": superseded["method"]}})
    except DB.IntegrityError:
        if op_id:  # سباق: وصلت العملية نفسها مرتين في آن واحد
            r = _replay(op_id, u)
            if r:
                return r
        raise
    if result == "duplicate":
        return _scan_reply("duplicate", member, ev, existing)
    return _scan_reply("ok", member, ev, {"scanned_at": scanned_at, "scanned_by_name": u["full_name"]},
                       {"superseded_earlier": True} if superseded else None)


@app.delete("/api/attendance/<int:aid>")
@abbot_required
def api_attendance_delete(aid):
    d = db()
    r = d.execute("SELECT a.*, m.member_no FROM attendance a JOIN members m ON m.id = a.member_id WHERE a.id = ?", (aid,)).fetchone()
    if not r:
        raise ApiError("السجل غير موجود", 404)
    with tx() as t:
        t.execute("DELETE FROM attendance WHERE id = ?", (aid,))
        audit("attendance.delete", "attendance", aid, {"event_id": r["event_id"], "member_no": r["member_no"],
                                                       "was_scanned_by": r["scanned_by_name"], "was_at": r["scanned_at"]})
    return jsonify({"ok": True})


# ------------------------------------------------------------------ الإحصائيات والتقارير
@app.get("/api/stats")
@login_required
def api_stats():
    u = current_user()
    d = db()
    sc, params = scope_sql(u)
    members_total = d.execute(f"SELECT COUNT(*) FROM members m WHERE m.active = 1 AND {sc}", params).fetchone()[0]
    per_line = [dict(r) for r in d.execute(
        f"""SELECT l.id, l.name, l.region, su.full_name AS supervisor_name, COUNT(m.id) AS members
            FROM lines l LEFT JOIN users su ON su.id = l.supervisor_id
            LEFT JOIN members m ON m.line_id = l.id AND m.active = 1
            {'' if u['role'] == 'abbot' else 'WHERE l.supervisor_id = ' + str(int(u['id']))}
            GROUP BY l.id, l.name, l.region, su.full_name ORDER BY l.name""")]
    per_event = []
    pres = {r["event_id"]: r["n"] for r in d.execute(   # حضور كل المناسبات باستعلام واحد (كان استعلاماً لكل مناسبة)
        f"SELECT a.event_id, COUNT(*) AS n FROM attendance a JOIN members m ON m.id = a.member_id WHERE m.active = 1 AND {sc} GROUP BY a.event_id", params)}
    for e in d.execute("SELECT * FROM events ORDER BY id"):
        present = pres.get(e["id"], 0)
        per_event.append({"id": e["id"], "name": e["name"], "event_date": e["event_date"], "is_open": bool(e["is_open"]),
                          "present": present, "absent": max(0, members_total - present),
                          "rate": round(100.0 * present / members_total, 1) if members_total else 0})
    out = {"members_total": members_total, "per_line": per_line, "per_event": per_event, "scope": u["role"]}
    if u["role"] == "abbot":
        r = d.execute("SELECT (SELECT COUNT(*) FROM users WHERE role = 'line_supervisor' AND active = 1) AS s, (SELECT COUNT(*) FROM lines) AS l").fetchone()
        out["supervisors_total"], out["lines_total"] = r["s"], r["l"]
    return jsonify(out)


def resolve_line_scope(u, line_id):
    """يعيد معرّف الخط المسموح للتقرير (الخط الخاص بالمشرف دائماً)."""
    if full_scope(u):
        return int(line_id) if line_id else None
    ln = user_line(u)
    if not ln:
        raise ApiError("حسابك غير مرتبط بخط", 403)
    if line_id and int(line_id) != ln["id"]:
        raise ApiError("ليس لديك صلاحية على هذا الخط", 403)
    return ln["id"]


def event_report(u, eid, line_id):
    d = db()
    ev = d.execute("SELECT * FROM events WHERE id = ?", (eid,)).fetchone()
    if not ev:
        raise ApiError("المناسبة غير موجودة", 404)
    lid = resolve_line_scope(u, line_id)
    where, params = ["m.active = 1"], []
    sc, sp = scope_sql(u)
    where.append(sc)
    params += sp
    if lid:
        where.append("m.line_id = ?")
        params.append(lid)
    rows = d.execute(
        f"""SELECT m.id, m.member_no, m.full_name, m.region, l.name AS line_name,
                   a.id AS att_id, a.scanned_at, a.scanned_by_name, a.method
            FROM members m JOIN lines l ON l.id = m.line_id
            LEFT JOIN attendance a ON a.member_id = m.id AND a.event_id = ?
            WHERE {' AND '.join(where)} ORDER BY (a.id IS NULL), l.name, m.full_name""", [eid, *params]).fetchall()
    items = [dict(r) for r in rows]
    present = sum(1 for r in items if r["att_id"])
    total = len(items)
    return {"event": event_dict(ev), "line_id": lid, "items": items,
            "totals": {"total": total, "present": present, "absent": total - present,
                       "rate": round(100.0 * present / total, 1) if total else 0}}


def line_report(u, lid):
    d = db()
    lid = resolve_line_scope(u, lid)
    if not lid:
        raise ApiError("حدد الخط")
    ln = d.execute("SELECT l.*, su.full_name AS supervisor_name FROM lines l LEFT JOIN users su ON su.id = l.supervisor_id WHERE l.id = ?",
                   (lid,)).fetchone()
    if not ln:
        raise ApiError("الخط غير موجود", 404)
    events = [event_dict(e) for e in d.execute("SELECT * FROM events ORDER BY id")]
    members = [dict(r) for r in d.execute(
        "SELECT id, member_no, full_name, region, age FROM members WHERE line_id = ? AND active = 1 ORDER BY full_name", (lid,))]
    att = {}
    for r in d.execute("SELECT a.member_id, a.event_id, a.scanned_at FROM attendance a JOIN members m ON m.id = a.member_id WHERE m.line_id = ?", (lid,)):
        att[(r["member_id"], r["event_id"])] = r["scanned_at"]
    for m in members:
        m["events"] = {e["id"]: att.get((m["id"], e["id"])) for e in events}
        m["count"] = sum(1 for v in m["events"].values() if v)
    return {"line": {"id": ln["id"], "name": ln["name"], "region": ln["region"], "supervisor_name": ln["supervisor_name"]},
            "events": events, "members": members}


def summary_report(u):
    d = db()
    events = [event_dict(e) for e in d.execute("SELECT * FROM events ORDER BY id")]
    lines = [dict(r) for r in d.execute(
        """SELECT l.id, l.name, l.region, su.full_name AS supervisor_name,
                  (SELECT COUNT(*) FROM members m WHERE m.line_id = l.id AND m.active = 1) AS members
           FROM lines l LEFT JOIN users su ON su.id = l.supervisor_id ORDER BY l.name""")]
    if not full_scope(u):
        ln = user_line(u)
        lines = [x for x in lines if ln and x["id"] == ln["id"]]
    cnt = {}
    for r in d.execute("SELECT m.line_id, a.event_id, COUNT(*) AS c FROM attendance a JOIN members m ON m.id = a.member_id WHERE m.active = 1 GROUP BY m.line_id, a.event_id"):
        cnt[(r["line_id"], r["event_id"])] = r["c"]
    for x in lines:
        x["events"] = {e["id"]: cnt.get((x["id"], e["id"]), 0) for e in events}
    return {"events": events, "lines": lines}


@app.get("/api/reports/event/<int:eid>")
@login_required
def api_report_event(eid):
    return jsonify(event_report(current_user(), eid, request.args.get("line_id")))


@app.get("/api/reports/line/<int:lid>")
@login_required
def api_report_line(lid):
    return jsonify(line_report(current_user(), lid))


@app.get("/api/reports/summary")
@login_required
def api_report_summary():
    return jsonify(summary_report(current_user()))


# ------------------------------------------------------------------ التصدير
GOLD_HEX = "B5882A"

def _xlsx(sheets, filename):
    """sheets: قائمة (اسم الورقة، عناوين الأعمدة، الصفوف، أسطر علوية)."""
    import openpyxl   # استيراد متأخر: ~٩٠ms من إقلاع الدالة على Vercel لا يحتاجها إلا التصدير
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    _thin = Side(style="thin", color="E0D3AA")
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, headers, rows, top in sheets:
        ws = wb.create_sheet(re.sub(r"[\[\]\*\?/\\:]", " ", name)[:31])
        ws.sheet_view.rightToLeft = True
        r = 1
        for line in top:
            c = ws.cell(row=r, column=1, value=line)
            c.font = Font(name="Tajawal", bold=(r == 1), size=13 if r == 1 else 11, color="5A4A1E")
            r += 1
        r += 1 if top else 0
        hr = r
        for ci, h in enumerate(headers, 1):
            c = ws.cell(row=hr, column=ci, value=h)
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor=GOLD_HEX)
            c.alignment = Alignment(horizontal="center", vertical="center")
            c.border = Border(top=_thin, bottom=_thin, left=_thin, right=_thin)
        for ri, row in enumerate(rows, hr + 1):
            for ci, v in enumerate(row, 1):
                c = ws.cell(row=ri, column=ci)
                c.value = v
                if isinstance(v, str):
                    c.data_type = "s"  # لا تُفسَّر النصوص كمعادلات
                c.alignment = Alignment(horizontal="center" if ci > 2 else "right", vertical="center")
                c.border = Border(top=_thin, bottom=_thin, left=_thin, right=_thin)
                if (ri - hr) % 2 == 0:
                    c.fill = PatternFill("solid", fgColor="FBF6E6")
        for ci, h in enumerate(headers, 1):
            width = max([len(str(h))] + [len(str(rw[ci - 1])) for rw in rows if ci - 1 < len(rw)]) + 4
            ws.column_dimensions[openpyxl.utils.get_column_letter(ci)].width = min(max(width, 10), 45)
        ws.freeze_panes = ws.cell(row=hr + 1, column=1)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=filename,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _pdf(title, subtitle, columns, rows, filename, summary=None):
    data = pdfgen.table_pdf(title, subtitle, columns, rows, footer_note=setting("monastery_name", "الدير"), summary_lines=summary)
    return send_file(io.BytesIO(data), as_attachment=True, download_name=filename, mimetype="application/pdf")


def _stamp():
    return dt.datetime.now(LOCAL_TZ).strftime("%Y-%m-%d_%H%M")


def event_table(rep):
    headers = ["م", "رقم العضوية", "الاسم", "المنطقة", "الخط", "الحالة", "وقت الحضور", "سجّله", "الطريقة"]
    rows = []
    for i, r in enumerate(rep["items"], 1):
        rows.append([i, r["member_no"], r["full_name"], r["region"], r["line_name"],
                     "حاضر" if r["att_id"] else "غائب", fmt_local(r["scanned_at"]), r["scanned_by_name"] or "",
                     {"qr": "QR", "manual": "يدوي"}.get(r["method"], "")])
    return headers, rows


@app.get("/api/export/event/<int:eid>.<fmt>")
@login_required
def api_export_event(eid, fmt):
    rep = event_report(current_user(), eid, request.args.get("line_id"))
    headers, rows = event_table(rep)
    t = rep["totals"]
    title = f"كشف حضور: {rep['event']['name']}"
    sub = [f"المنشأ: {fmt_local(now_iso())}"]
    summ = [f"الإجمالي {t['total']}  |  الحاضرون {t['present']}  |  الغائبون {t['absent']}  |  نسبة الحضور {t['rate']}%"]
    audit_export("event", eid, fmt)
    name = f"attendance_event{eid}_{_stamp()}"
    if fmt == "xlsx":
        return _xlsx([("كشف الحضور", headers, rows, [title, *summ, *sub])], name + ".xlsx")
    if fmt == "pdf":
        cols = [(headers[0], 0.5, "center"), (headers[1], 1.2, "center"), (headers[2], 3, "right"), (headers[3], 1.6, "right"),
                (headers[4], 1.6, "right"), (headers[5], 1, "center"), (headers[6], 1.7, "center"), (headers[7], 2, "right"), (headers[8], 1, "center")]
        return _pdf(title, sub, cols, rows, name + ".pdf", summ)
    raise ApiError("صيغة غير مدعومة", 404)


@app.get("/api/export/line/<int:lid>.<fmt>")
@login_required
def api_export_line(lid, fmt):
    rep = line_report(current_user(), lid)
    ev = rep["events"]
    headers = ["م", "رقم العضوية", "الاسم", "المنطقة", "العمر", *[e["name"] for e in ev], "مرات الحضور"]
    rows = []
    for i, m in enumerate(rep["members"], 1):
        rows.append([i, m["member_no"], m["full_name"], m["region"], m["age"],
                     *["حاضر" if m["events"][e["id"]] else "-" for e in ev], m["count"]])
    ln = rep["line"]
    title = f"كشف الخط: {ln['name']}"
    sub = [f"المنطقة: {ln['region']}   المشرف: {ln['supervisor_name'] or '-'}", f"المنشأ: {fmt_local(now_iso())}"]
    audit_export("line", lid, fmt)
    name = f"line{lid}_{_stamp()}"
    if fmt == "xlsx":
        return _xlsx([("كشف الخط", headers, rows, [title, *sub])], name + ".xlsx")
    if fmt == "pdf":
        cols = [(headers[0], 0.5, "center"), (headers[1], 1.2, "center"), (headers[2], 3, "right"), (headers[3], 1.5, "right"),
                (headers[4], 0.7, "center"), *[(h, 1.1, "center") for h in headers[5:-1]], (headers[-1], 1, "center")]
        return _pdf(title, sub, cols, rows, name + ".pdf")
    raise ApiError("صيغة غير مدعومة", 404)


@app.get("/api/export/summary.<fmt>")
@login_required
def api_export_summary(fmt):
    rep = summary_report(current_user())
    ev = rep["events"]
    headers = ["الخط", "المشرف", "المنطقة", "عدد الأعضاء", *[e["name"] for e in ev]]
    rows = [[x["name"], x["supervisor_name"] or "-", x["region"], x["members"],
             *[f"{x['events'][e['id']]} / {x['members']}" for e in ev]] for x in rep["lines"]]
    tot = sum(x["members"] for x in rep["lines"])
    rows.append(["الإجمالي", "", "", tot, *[f"{sum(x['events'][e['id']] for x in rep['lines'])} / {tot}" for e in ev]])
    title = "ملخص الحضور حسب الخط والمناسبة"
    sub = [f"المنشأ: {fmt_local(now_iso())}"]
    audit_export("summary", 0, fmt)
    name = f"summary_{_stamp()}"
    if fmt == "xlsx":
        return _xlsx([("الملخص", headers, rows, [title, *sub])], name + ".xlsx")
    if fmt == "pdf":
        cols = [(headers[0], 2, "right"), (headers[1], 2, "right"), (headers[2], 1.5, "right"), (headers[3], 1, "center"),
                *[(h, 1.3, "center") for h in headers[4:]]]
        return _pdf(title, sub, cols, rows, name + ".pdf")
    raise ApiError("صيغة غير مدعومة", 404)


def audit_export(kind, ident, fmt):
    with tx():
        audit("export", kind, ident, {"format": fmt})


# ------------------------------------------------------------------ تنبيهات واتساب (يدوية عبر WhatsApp Business — لا API ولا إرسال تلقائي)
WA_STATUS_LABEL = {"pending": "لم يُبلَّغ بعد", "opened": "فُتح واتساب (بانتظار التأكيد)", "sent": "أُكِّد الإرسال",
                   "failed": "تعذّر الإرسال", "skipped": "أُلغي (سُحبت الموافقة)"}


def wa_need(action):
    """مشرف الخط: يطّلع ويتابع أعضاء خطه فقط. المسؤول: بالصلاحية. الإنشاء للمشرف العام/المسؤول المأذون فقط."""
    u = current_user()
    if u["role"] == "line_supervisor" and action in ("view", "edit"):
        return u
    need("whatsapp", action)
    return u


def wa_number(phone):
    return re.sub(r"\D", "", phone or "")


def wa_text(msg, full_name):
    first = (full_name or "").split(" ")[0]
    return (msg or "").replace("{الاسم}", first)


def wa_url(phone, text):
    from urllib.parse import quote
    return f"https://wa.me/{wa_number(phone)}?text={quote(text, safe='')}"


def wa_compose(title, date, time_, location):
    lines = ["السلام عليكم ورحمة الله وبركاته", "{الاسم}، نخبركم بـ «" + title + "»"]
    if date:
        lines.append("📅 التاريخ: " + date)
    if time_:
        lines.append("🕐 الوقت: " + time_)
    if location:
        lines.append("📍 الموقع: " + location)
    lines.append("نسأل الله لكم التوفيق. (للتوقف عن استقبال التنبيهات أخبروا مشرف خطكم)")
    return "\n".join(lines)


def eligible_members(d, line_id=None):  # من وافق صراحةً وله رقم فقط (اختيار خط معيّن اختياري)
    sql = ("SELECT m.id, m.line_id, m.phone, l.name AS line_name FROM members m JOIN lines l ON l.id = m.line_id "
           "WHERE m.active = 1 AND m.wa_consent = 1 AND m.phone IS NOT NULL")
    ps = []
    if line_id:
        sql += " AND m.line_id = ?"
        ps.append(line_id)
    return d.execute(sql + " ORDER BY l.name, m.member_no", ps).fetchall()


def assign_groups(d, ann_id, size):
    """تقسيم المستفيدين إلى مجموعات: لكل خط مجموعة، وتُقسَّم الكبيرة إلى دفعات بحجم أقصاه size."""
    rows = d.execute("SELECT x.id, x.line_id, l.name AS line_name FROM wa_deliveries x JOIN members m ON m.id = x.member_id "
                     "JOIN lines l ON l.id = x.line_id WHERE x.announcement_id = ? ORDER BY l.name, m.member_no", (ann_id,)).fetchall()
    per = {}
    for r in rows:
        per.setdefault(r["line_id"], []).append(r)
    for lid, lst in per.items():
        chunks = (len(lst) + size - 1) // size
        for i, r in enumerate(lst):
            label = r["line_name"] if chunks == 1 else f"{r['line_name']} — دفعة {i // size + 1}"
            d.execute("UPDATE wa_deliveries SET group_label = ? WHERE id = ?", (label, r["id"]))


def wa_counts(d, ann_id, line_id=None):
    sql = "SELECT status, COUNT(*) AS n FROM wa_deliveries WHERE announcement_id = ?"
    ps = [ann_id]
    if line_id:
        sql += " AND line_id = ?"
        ps.append(line_id)
    c = {k: 0 for k in WA_STATUS_LABEL}
    for r in d.execute(sql + " GROUP BY status", ps):
        c[r["status"]] = r["n"]
    c["total"] = sum(c.values())
    return c


def wa_scope_line(u):
    if full_scope(u):
        return None
    ln = user_line(u)
    if not ln:
        raise ApiError("حسابك غير مرتبط بخط", 403)
    return ln["id"]


@app.get("/api/wa/announcements")
@login_required
def api_wa_list():
    u = wa_need("view")
    d = db()
    lid = wa_scope_line(u)
    out = []
    for a in d.execute("SELECT a.*, u.full_name AS by_name FROM wa_announcements a LEFT JOIN users u ON u.id = a.created_by ORDER BY a.id DESC LIMIT 200"):
        out.append({"id": a["id"], "title": a["title"], "event_date": a["event_date"], "event_time": a["event_time"], "location": a["location"],
                    "created_at": a["created_at"], "by": a["by_name"], "counts": wa_counts(d, a["id"], lid)})
    return jsonify({"items": out, "can_create": can("whatsapp", "add", u)})


@app.get("/api/wa/announcements/<int:aid>")
@login_required
def api_wa_get(aid):
    u = wa_need("view")
    d = db()
    a = d.execute("SELECT * FROM wa_announcements WHERE id = ?", (aid,)).fetchone()
    if not a:
        raise ApiError("الإعلان غير موجود", 404)
    lid = wa_scope_line(u)
    sql = ("SELECT x.id, x.group_label, x.status, x.phone, x.opened_at, x.updated_at, m.full_name, m.member_no, m.wa_consent, l.name AS line_name, "
           "uu.full_name AS by_name FROM wa_deliveries x JOIN members m ON m.id = x.member_id JOIN lines l ON l.id = x.line_id "
           "LEFT JOIN users uu ON uu.id = x.updated_by WHERE x.announcement_id = ?")
    ps = [aid]
    if lid:
        sql += " AND x.line_id = ?"
        ps.append(lid)
    items = []
    for r in d.execute(sql + " ORDER BY l.name, m.member_no", ps):
        ok = r["wa_consent"] == 1 and r["status"] != "skipped"
        items.append({"id": r["id"], "group": r["group_label"], "status": r["status"], "status_label": WA_STATUS_LABEL[r["status"]],
                      "full_name": r["full_name"], "member_no": r["member_no"], "line": r["line_name"], "phone": r["phone"],
                      "consent": bool(r["wa_consent"]), "updated_at": r["updated_at"], "by": r["by_name"],
                      "url": wa_url(r["phone"], wa_text(a["message"], r["full_name"])) if ok else None})
    # من لا يُرسل إليهم لعدم الموافقة/الرقم (أسماء فقط)
    msql = "SELECT m.member_no, m.full_name, m.phone, m.wa_consent, l.name AS line_name FROM members m JOIN lines l ON l.id = m.line_id WHERE m.active = 1 AND (m.wa_consent = 0 OR m.phone IS NULL)"
    mps = []
    if lid:
        msql += " AND m.line_id = ?"
        mps.append(lid)
    excl = [{"member_no": r["member_no"], "full_name": r["full_name"], "line": r["line_name"],
             "reason": "لا رقم جوال" if not r["phone"] else "لم يوافق على التنبيهات"} for r in d.execute(msql + " ORDER BY l.name, m.member_no", mps)]
    return jsonify({"announcement": {k: a[k] for k in ("id", "title", "event_date", "event_time", "location", "message", "group_size", "created_at")},
                    "counts": wa_counts(d, aid, lid), "items": items, "excluded": excl, "status_labels": WA_STATUS_LABEL,
                    "can_sync": can("whatsapp", "add", u)})


@app.post("/api/wa/announcements")
@login_required
def api_wa_create():
    u = wa_need("add")
    data = body()
    title = clean(data.get("title"), 120, "اسم المناسبة")
    date = str(data.get("event_date") or "").strip()
    time_ = str(data.get("event_time") or "").strip()
    if date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        raise ApiError("صيغة التاريخ غير صحيحة")
    if time_ and not re.fullmatch(r"\d{2}:\d{2}", time_):
        raise ApiError("صيغة الوقت غير صحيحة")
    location = clean(data.get("location") or "", 200, "الموقع", required=False)
    message = str(data.get("message") or "").strip()[:2000] or wa_compose(title, date, time_, location)
    size = to_int(data.get("group_size", 40), "حجم المجموعة", 5, 256)
    ev = data.get("event_id")
    ev = to_int(ev, "المناسبة", 1, 6) if ev not in (None, "") else None
    ln = data.get("line_id")
    ln = to_int(ln, "الخط") if ln not in (None, "") else None
    if ln and not db().execute("SELECT 1 FROM lines WHERE id = ?", (ln,)).fetchone():
        raise ApiError("الخط غير موجود", 404)
    with tx() as t:
        aid = t.execute("INSERT INTO wa_announcements(title, event_id, event_date, event_time, location, message, group_size, line_id, created_at, created_by) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?)", (title, ev, date, time_, location, message, size, ln, now_iso(), u["id"])).lastrowid
        n = 0
        for m in eligible_members(t, ln):
            t.execute("INSERT INTO wa_deliveries(announcement_id, member_id, line_id, group_label, phone, status) VALUES (?,?,?,?,?, 'pending')",
                      (aid, m["id"], m["line_id"], m["line_name"], m["phone"]))
            n += 1
        assign_groups(t, aid, size)
        audit("wa.announcement.create", "wa_announcement", aid, {"title": title, "recipients": n, "line_id": ln})
    return jsonify({"ok": True, "id": aid, "recipients": n}), 201


@app.post("/api/wa/announcements/<int:aid>/sync")
@login_required
def api_wa_sync(aid):
    """يضيف من وافق بعد إنشاء الإعلان. لا يمسّ حالات من سبق إبلاغهم."""
    wa_need("add")
    d = db()
    a = d.execute("SELECT * FROM wa_announcements WHERE id = ?", (aid,)).fetchone()
    if not a:
        raise ApiError("الإعلان غير موجود", 404)
    with tx() as t:
        have = {r["member_id"] for r in t.execute("SELECT member_id FROM wa_deliveries WHERE announcement_id = ?", (aid,))}
        added = 0
        for m in eligible_members(t, a["line_id"]):
            if m["id"] in have:
                continue
            t.execute("INSERT INTO wa_deliveries(announcement_id, member_id, line_id, group_label, phone, status) VALUES (?,?,?,?,?, 'pending')",
                      (aid, m["id"], m["line_id"], m["line_name"], m["phone"]))
            added += 1
        # من أعاد الموافقة بعد إلغاء ⇒ يعود «لم يُبلَّغ»
        t.execute("UPDATE wa_deliveries SET status = 'pending', updated_at = ? WHERE announcement_id = ? AND status = 'skipped' AND member_id IN "
                  "(SELECT id FROM members WHERE wa_consent = 1 AND phone IS NOT NULL AND active = 1)", (now_iso(), aid))
        assign_groups(t, aid, a["group_size"])
        audit("wa.announcement.sync", "wa_announcement", aid, {"added": added})
    return jsonify({"ok": True, "added": added})


def _delivery(did):
    d = db()
    r = d.execute("SELECT x.*, m.full_name, m.wa_consent, m.phone AS m_phone, m.active AS m_active, a.message FROM wa_deliveries x "
                  "JOIN members m ON m.id = x.member_id JOIN wa_announcements a ON a.id = x.announcement_id WHERE x.id = ?", (did,)).fetchone()
    if not r:
        raise ApiError("السجل غير موجود", 404)
    u = current_user()
    lid = wa_scope_line(u)
    if lid and r["line_id"] != lid:
        raise ApiError("ليس لديك صلاحية على هذا المستفيد", 403)
    return r


@app.post("/api/wa/deliveries/<int:did>/open")
@login_required
def api_wa_open(did):
    """يجهّز رابط واتساب. لا يعني أن الرسالة أُرسلت — التأكيد يدوي لاحقاً."""
    wa_need("edit")
    r = _delivery(did)
    if not r["wa_consent"] or not r["m_phone"] or not r["m_active"]:
        raise ApiError("هذا العضو لم يوافق على استقبال التنبيهات (أو لا رقم له). لا يمكن الإرسال إليه", 409)
    with tx() as t:
        if r["status"] in ("pending", "failed", "skipped", "opened"):
            t.execute("UPDATE wa_deliveries SET status = 'opened', phone = ?, opened_at = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                      (r["m_phone"], now_iso(), now_iso(), current_user()["id"], did))
        audit("wa.open", "wa_delivery", did, {"member": r["full_name"]})
    return jsonify({"ok": True, "url": wa_url(r["m_phone"], wa_text(r["message"], r["full_name"])),
                    "status": "sent" if r["status"] == "sent" else "opened"})


@app.post("/api/wa/deliveries/<int:did>/status")
@login_required
def api_wa_status(did):
    wa_need("edit")
    st = body().get("status")
    if st not in ("sent", "failed", "pending"):
        raise ApiError("حالة غير صالحة")
    r = _delivery(did)
    if st == "sent" and r["status"] not in ("opened", "sent"):
        raise ApiError("افتح واتساب أولاً ثم أكّد الإرسال بعد أن ترسل الرسالة فعلاً", 409)
    if st == "sent" and not r["wa_consent"]:
        raise ApiError("هذا العضو لم يوافق على استقبال التنبيهات", 409)
    if st != "sent" and r["status"] == "sent":
        raise ApiError("أُكِّد إرسالها سابقاً ولا يمكن التراجع", 409)
    if r["status"] == "skipped":
        raise ApiError("أُلغي هذا السجل لسحب الموافقة", 409)
    with tx() as t:
        t.execute("UPDATE wa_deliveries SET status = ?, updated_at = ?, updated_by = ? WHERE id = ?", (st, now_iso(), current_user()["id"], did))
        audit("wa.status", "wa_delivery", did, {"member": r["full_name"], "from": r["status"], "to": st})
    return jsonify({"ok": True, "status": st, "status_label": WA_STATUS_LABEL[st]})


@app.get("/api/wa/members")
@login_required
def api_wa_members():
    u = wa_need("view")
    q = (request.args.get("q") or "").strip()
    cons = request.args.get("consent", "")
    sql = ("SELECT m.id, m.member_no, m.full_name, m.phone, m.wa_consent, m.wa_consent_at, l.name AS line_name, l.id AS line_id "
           "FROM members m JOIN lines l ON l.id = m.line_id WHERE m.active = 1")
    ps = []
    sc, sp = scope_sql(u)
    sql += " AND " + sc
    ps += sp
    if request.args.get("line_id"):
        sql += " AND m.line_id = ?"
        ps.append(to_int(request.args.get("line_id"), "الخط"))
    if cons in ("0", "1"):
        sql += " AND m.wa_consent = ?"
        ps.append(int(cons))
    if q:
        sql += " AND (m.name_norm LIKE ? OR CAST(m.member_no AS TEXT) = ?)"
        ps += ["%" + norm_name(q) + "%", q]
    rows = db().execute(sql + " ORDER BY l.name, m.member_no LIMIT 400", ps).fetchall()
    return jsonify({"items": [{"id": r["id"], "member_no": r["member_no"], "full_name": r["full_name"], "phone": r["phone"],
                               "consent": bool(r["wa_consent"]), "consent_at": r["wa_consent_at"], "line_name": r["line_name"]} for r in rows],
                    "can_edit": u["role"] == "line_supervisor" or can("whatsapp", "edit", u)})


@app.put("/api/wa/members/<int:mid>")
@login_required
def api_wa_member_set(mid):
    """تسجيل رقم الجوال وموافقة العضو على التنبيهات (لا تُفعَّل إلا بإقرار صريح). سحب الموافقة يلغي كل التنبيهات المعلّقة له."""
    u = wa_need("edit")
    data = body()
    m = get_member(mid)
    phone = m["phone"]
    if "phone" in data:
        phone = phone_check(data["phone"]) if str(data["phone"] or "").strip() else None
    consent = bool(m["wa_consent"])
    if "consent" in data:
        consent = bool(data["consent"])
    if consent and not phone:
        raise ApiError("سجّل رقم الجوال أولاً قبل تسجيل الموافقة")
    changed_consent = consent != bool(m["wa_consent"])
    if phone != m["phone"]:
        phone_taken(phone, mid)
    wc = consent_values(m, consent, u)
    with tx() as t:
        t.execute("UPDATE members SET phone = ?, wa_consent = ?, wa_consent_at = ?, wa_consent_by = ?, wa_withdrawn_at = ? WHERE id = ?", (phone, *wc, mid))
        if not consent:
            t.execute("UPDATE wa_deliveries SET status = 'skipped', updated_at = ?, updated_by = ? WHERE member_id = ? AND status IN ('pending','opened','failed')",
                      (now_iso(), u["id"], mid))
        audit("wa.consent" if changed_consent else "wa.phone", "member", mid, {"member": m["full_name"], "consent": consent, "has_phone": bool(phone)})
    return jsonify({"ok": True, "consent": consent, "phone": phone})


# ------------------------------------------------------------------ الهيكل الإداري والصلاحيات المرنة
_ALL = ["view", "add", "edit", "delete", "print", "approve"]
SECTIONS = [  # (الرمز، الاسم، الإجراءات المتاحة في هذا القسم)
    ("members", "الأعضاء والمستفيدون", ["view", "add", "edit", "print"]),
    ("lines", "الخطوط", ["view", "add", "edit", "print"]),
    ("squares", "المربعات", _ALL),
    ("feeding", "مواقع التغذية", _ALL),
    ("events", "المناسبات", ["view", "edit", "print"]),
    ("attendance", "تسجيل الحضور ومسح QR", ["view", "add", "delete", "print"]),
    ("reports", "التقارير والإحصائيات", ["view", "print"]),
    ("minutes", "محاضر الاجتماعات", _ALL),
    ("decisions", "القرارات والتوصيات", _ALL),
    ("tasks", "المهام والمتابعة", _ALL),
    ("services", "الخدمات والتجهيزات", _ALL),
    ("supervisors", "مشرفو الخطوط", ["view", "add", "edit"]),
    ("org", "الهيكل الإداري", ["view", "add", "edit", "delete"]),
    ("whatsapp", "تنبيهات واتساب", ["view", "add", "edit"]),
]
SECTION_LABEL = {c: l for c, l, _ in SECTIONS}
SECTION_ACTIONS = {c: a for c, _, a in SECTIONS}
ACTION_LABELS = {"view": "الاطلاع", "add": "الإضافة", "edit": "التعديل", "delete": "الحذف", "print": "الطباعة والتصدير", "approve": "الاعتماد"}
DEPARTMENTS = [  # (الرمز، الاسم، ملاحظة)
    ("general", "الإشراف العام", ""),
    ("advisory", "اللجنة الاستشارية والمرجعية", ""),
    ("lines", "قسم الخطوط", ""),
    ("services", "قسم الخدمات", "إدارة مواقع التغذية تتبع قسم الخدمات، وليست تابعة مباشرة للجنة الدير."),
    ("squares", "المربعات", ""),
    ("followup", "المتابعة", ""),
]
ORG_POSITIONS = [  # (code, title, department)
    ("general_supervisor", "المشرف العام للدير", "general"),
    ("deputy_general", "نائب المشرف العام", "general"),
    ("advisory_member", "عضو اللجنة الاستشارية والمرجعية", "advisory"),
    ("lines_supervisor", "مشرف الخطوط", "lines"),
    ("lines_deputy", "نائب مشرف الخطوط", "lines"),
    ("feeding_supervisor", "مشرف مواقع التغذية", "services"),
    ("feeding_deputy", "نائب مشرف مواقع التغذية", "services"),
    ("squares_supervisor", "مشرف المربعات", "squares"),
    ("followup_officer", "مسؤول المتابعة", "followup"),
]
ORG_PEOPLE = [  # (الاسم، [رموز المناصب]) — الشخص الواحد يحمل عدة مناصب بسجل واحد
    ("عبد الله هادي منصور", ["general_supervisor"]),
    ("صالح محفوظ بريك", ["deputy_general", "advisory_member"]),
    ("حسن مصطفى بنسميط", ["advisory_member"]),
    ("خالد هود باجبير", ["advisory_member", "feeding_supervisor"]),
    ("سالم عبدالله بافضل", ["advisory_member"]),
    ("صبري مبارك باعوضان", ["lines_supervisor"]),
    ("حسين بن علي بريك", ["lines_deputy", "followup_officer"]),
    ("فاضل محمد بافضل أبو سقاف", ["feeding_deputy"]),
    ("علي عبد الله الدويله بافضل", ["squares_supervisor"]),
]


def seed_org(d):
    """يزرع الهيكل الإداري مرة واحدة فقط (لا يعيد زرعه إن عدّله مشرف الدير أو حذف منه)."""
    if d.execute("SELECT 1 FROM settings WHERE key = 'org_seeded'").fetchone():
        return
    ids = {}
    for i, (code, title, dept) in enumerate(ORG_POSITIONS, 1):
        row = d.execute("SELECT id FROM org_positions WHERE code = ?", (code,)).fetchone()
        ids[code] = row["id"] if row else d.execute("INSERT INTO org_positions(code, title, department, sort_order) VALUES (?,?,?,?)", (code, title, dept, i)).lastrowid
    for name, codes in ORG_PEOPLE:
        row = d.execute("SELECT id FROM officials WHERE lower(full_name) = lower(?)", (name,)).fetchone()
        oid = row["id"] if row else d.execute("INSERT INTO officials(full_name) VALUES (?)", (name,)).lastrowid
        for c in codes:
            if not d.execute("SELECT 1 FROM official_positions WHERE official_id = ? AND position_id = ?", (oid, ids[c])).fetchone():
                d.execute("INSERT INTO official_positions(official_id, position_id) VALUES (?, ?)", (oid, ids[c]))
    d.execute("INSERT INTO settings(key, value) VALUES ('org_seeded', '1')")


def perm_set(u):
    """مجموعة {(القسم، الإجراء)} الممنوحة لمسؤول (مفعّل فقط). لغير المسؤولين: فارغة."""
    cache = g.get("_perm_cache")
    if cache and cache[0] == u["id"]:
        return cache[1]
    out = set()
    if u["role"] == "official":
        for r in db().execute("SELECT p.section, p.action FROM official_permissions p JOIN officials o ON o.id = p.official_id "
                              "WHERE o.user_id = ? AND o.active = 1", (u["id"],)):
            out.add((r["section"], r["action"]))
    g._perm_cache = (u["id"], out)
    return out


def can(section, action="view", u=None):
    """هل يملك المستخدم الإجراء؟ مشرف الدير: نعم دائماً. المسؤول: بالمنح فقط، ولا إجراء بلا «الاطلاع» في القسم نفسه."""
    u = u or current_user()
    if not u:
        return False
    if u["role"] == "abbot":
        return True
    if u["role"] != "official":
        return False
    ps = perm_set(u)
    return (section, action) in ps and (action == "view" or (section, "view") in ps)


def need(section, action="view"):
    if not can(section, action):
        raise ApiError(f"ليست لديك صلاحية «{ACTION_LABELS[action]}» في قسم «{SECTION_LABEL[section]}»", 403)


def org_public(u):
    """ما يحتاجه الواجهة: صلاحيات المسؤول ومناصبه (لا أسرار)."""
    if u["role"] == "abbot":
        return {"perms": {"*": True}, "official": None}
    if u["role"] != "official":
        return {"perms": {}, "official": None}
    perms = {}
    for sec, act in perm_set(u):
        if can(sec, act, u):
            perms.setdefault(sec, []).append(act)
    o = db().execute("SELECT id FROM officials WHERE user_id = ?", (u["id"],)).fetchone()
    titles = []
    if o:
        titles = [r["title"] for r in db().execute("SELECT p.title FROM official_positions op JOIN org_positions p ON p.id = op.position_id "
                                                   "WHERE op.official_id = ? ORDER BY p.sort_order", (o["id"],))]
    return {"perms": perms, "official": {"id": o["id"] if o else None, "positions": titles}}


# خريطة النقاط: من يصل إليها من المسؤولين وبأي صلاحية (أي واحدة من البدائل تكفي). أي نقطة غير مذكورة محجوبة عن المسؤولين.
# (api_lines متاحة لشاشات الأعضاء والمسح والتقارير لأنها تحتاج قائمة الخطوط)
PERM_MAP = {
    "api_lines": [("lines", "view"), ("members", "view"), ("attendance", "add"), ("reports", "view"), ("whatsapp", "view")], "api_line_create": [("lines", "add")], "api_line_update": [("lines", "edit")],
    "api_supervisors": [("supervisors", "view")], "api_supervisor_create": [("supervisors", "add")],
    "api_supervisor_update": [("supervisors", "edit")], "api_supervisor_photo": [("supervisors", "edit")],
    "api_members": [("members", "view")], "api_regions": [("members", "view")], "api_member": [("members", "view")],
    "api_member_create": [("members", "add")], "api_member_update": [("members", "edit")], "api_member_active": [("members", "edit")],
    "api_member_attendance": [("members", "view")], "api_member_photo": [("members", "view")], "api_cards": [("members", "print")],
    "api_events": [("events", "view"), ("attendance", "view"), ("attendance", "add"), ("whatsapp", "add")], "api_event_update": [("events", "edit")],
    "api_scan": [("attendance", "add")], "api_offline_bundle": [("attendance", "add")], "api_attendance_delete": [("attendance", "delete")],
    "api_stats": [("reports", "view")], "api_report_event": [("reports", "view")], "api_report_line": [("reports", "view")],
    "api_report_summary": [("reports", "view")],
    "api_export_event": [("reports", "print")], "api_export_line": [("reports", "print")], "api_export_summary": [("reports", "print")],
    "api_wa_list": [("whatsapp", "view")], "api_wa_get": [("whatsapp", "view")], "api_wa_members": [("whatsapp", "view")],
    "api_wa_create": [("whatsapp", "add")], "api_wa_sync": [("whatsapp", "add")], "api_wa_open": [("whatsapp", "edit")],
    "api_wa_status": [("whatsapp", "edit")], "api_wa_member_set": [("whatsapp", "edit")],
    "api_org": [("org", "view")], "api_org_official_create": [("org", "add")], "api_org_official_update": [("org", "edit")],
    "api_org_official_delete": [("org", "delete")], "api_org_position_create": [("org", "add")],
}
OFFICIAL_SELF = {"api_session", "api_logout", "api_password", "api_profile", "api_profile_photo", "api_user_photo", "api_ping",
                 "api_login", "api_setup", "api_logo"}


@app.before_request
def official_gate():
    """الفرض على الخادم: المسؤول لا يصل إلا إلى نقاط منحه إياها مشرف الدير (إخفاء الأزرار لا يكفي)."""
    if not request.path.startswith("/api/"):
        return None
    u = current_user()
    if not u or u["role"] != "official" or request.endpoint in OFFICIAL_SELF:
        return None
    alts = PERM_MAP.get(request.endpoint)
    if alts is None:
        raise ApiError("هذه العملية لمشرف الدير فقط", 403)
    if not any(can(s_, a_, u) for s_, a_ in alts):
        need(*alts[0])
    return None


@app.before_request
def op_replay():
    """عملية قادمة من الطابور المحلي بمعرّف فريد: إن سبق نجاحها نعيد النتيجة نفسها دون تنفيذ ثانٍ (يمنع تكرار الأعضاء/الحضور)."""
    op = request.headers.get("X-Op-Id")
    if not op or request.method not in ("POST", "PUT") or not request.path.startswith("/api/"):
        return None
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", op):
        raise ApiError("معرّف العملية غير صالح")
    u = current_user()
    if not u:
        return None
    r = db().execute("SELECT status_code, response FROM sync_ops WHERE op_id = ? AND user_id = ?", (op, u["id"])).fetchone()
    if r:
        resp = app.response_class(r["response"], status=r["status_code"], mimetype="application/json")
        resp.headers["X-Replayed"] = "1"
        return resp
    return None


@app.after_request
def op_record(resp):
    op = request.headers.get("X-Op-Id")
    if (op and request.method in ("POST", "PUT") and 200 <= resp.status_code < 300 and not resp.headers.get("X-Replayed")
            and request.path.startswith("/api/") and re.fullmatch(r"[A-Za-z0-9_-]{16,64}", op) and g.get("user")):
        try:
            with tx() as t:
                t.execute("INSERT INTO sync_ops(op_id, user_id, method, path, status_code, response, created_at) VALUES (?,?,?,?,?,?,?)",
                          (op, g.user["id"], request.method, request.path, resp.status_code, resp.get_data(as_text=True), now_iso()))
        except Exception:  # سباق نادر: سُجّلت للتو
            pass
    return resp


def _position_ids(raw):
    if not isinstance(raw, list):
        raise ApiError("المناصب غير صالحة")
    ids = []
    for x in raw[:20]:
        pid = to_int(x, "المنصب")
        if not db().execute("SELECT 1 FROM org_positions WHERE id = ?", (pid,)).fetchone():
            raise ApiError("منصب غير موجود", 404)
        if pid not in ids:
            ids.append(pid)
    return ids


def official_dicts(rows, d, admin):
    """بيانات المسؤولين بأربعة استعلامات ثابتة (بدل ٣ استعلامات لكل مسؤول) — مهم مع Neon لأن كل استعلام رحلة شبكة."""
    pos, accts = {}, {}
    for x in d.execute("SELECT official_id, position_id FROM official_positions"):
        pos.setdefault(x["official_id"], []).append(x["position_id"])
    if admin:
        for a in d.execute("SELECT id, active, must_change_password FROM users WHERE id IN (SELECT user_id FROM officials WHERE user_id IS NOT NULL)"):
            accts[a["id"]] = {"active": bool(a["active"]), "must_change_password": bool(a["must_change_password"])}
    out = {}
    for r in rows:
        o = {"id": r["id"], "full_name": r["full_name"], "active": bool(r["active"]), "position_ids": pos.get(r["id"], []),
             "has_account": r["user_id"] is not None}
        if admin:
            o["phone"] = r["phone"]
            if r["user_id"]:
                o["account"] = accts.get(r["user_id"])
        out[r["id"]] = o
    return out


def official_dict(r, d, admin):
    return official_dicts([r], d, admin)[r["id"]]


@app.get("/api/org")
@login_required
def api_org():
    u = current_user()
    need("org", "view")
    d = db()
    pos = d.execute("SELECT * FROM org_positions ORDER BY sort_order, id").fetchall()
    offs = d.execute("SELECT * FROM officials ORDER BY id").fetchall()
    admin = can("org", "edit", u)
    odicts = official_dicts(offs, d, admin)
    depts = []
    for code, label, note in DEPARTMENTS:
        plist = []
        for p in pos:
            if p["department"] != code:
                continue
            holders = [{"id": o["id"], "full_name": o["full_name"], "active": bool(o["active"])} for o in offs if p["id"] in odicts[o["id"]]["position_ids"]]
            plist.append({"id": p["id"], "title": p["title"], "holders": holders})
        depts.append({"code": code, "label": label, "note": note, "positions": plist})
    return jsonify({"departments": depts, "officials": list(odicts.values()),
                    "positions": [{"id": p["id"], "title": p["title"], "department": p["department"]} for p in pos],
                    "can": {a: can("org", a, u) for a in ("add", "edit", "delete")}, "is_general": u["role"] == "abbot"})


@app.post("/api/org/officials")
@login_required
def api_org_official_create():
    data = body()
    full_name = clean(data.get("full_name"), 120, "اسم المسؤول")
    if len(full_name.split()) < 2:
        raise ApiError("اكتب الاسم الكامل (اسمان على الأقل)")
    pids = _position_ids(data.get("position_ids", []))
    try:
        with tx() as d:
            oid = d.execute("INSERT INTO officials(full_name, created_by) VALUES (?, ?)", (full_name, current_user()["id"])).lastrowid
            for pid in pids:
                d.execute("INSERT INTO official_positions(official_id, position_id) VALUES (?, ?)", (oid, pid))
            audit("org.official.create", "official", oid, {"full_name": full_name, "position_ids": pids})
    except DB.IntegrityError:
        raise ApiError("هذا المسؤول مسجّل مسبقاً بالاسم نفسه", 409)
    return jsonify({"ok": True, "id": oid}), 201


@app.put("/api/org/officials/<int:oid>")
@login_required
def api_org_official_update(oid):
    data = body()
    d = db()
    o = d.execute("SELECT * FROM officials WHERE id = ?", (oid,)).fetchone()
    if not o:
        raise ApiError("المسؤول غير موجود", 404)
    full_name = clean(data.get("full_name", o["full_name"]), 120, "اسم المسؤول")
    active = 1 if data.get("active", bool(o["active"])) else 0
    pids = _position_ids(data["position_ids"]) if "position_ids" in data else None
    try:
        with tx() as t:
            old = [x["position_id"] for x in t.execute("SELECT position_id FROM official_positions WHERE official_id = ?", (oid,))]
            t.execute("UPDATE officials SET full_name = ?, active = ? WHERE id = ?", (full_name, active, oid))
            if pids is not None:
                t.execute("DELETE FROM official_positions WHERE official_id = ?", (oid,))
                for pid in pids:
                    t.execute("INSERT INTO official_positions(official_id, position_id) VALUES (?, ?)", (oid, pid))
            if o["user_id"] and active != o["active"]:  # تعطيل المسؤول يوقف دخوله أيضاً
                t.execute("UPDATE users SET active = ? WHERE id = ?", (active, o["user_id"]))
            audit("org.official.update", "official", oid, {"full_name": full_name, "active": active,
                  "positions_before": old, "positions_after": pids if pids is not None else old})
    except DB.IntegrityError:
        raise ApiError("يوجد مسؤول آخر بالاسم نفسه", 409)
    return jsonify({"ok": True})


@app.delete("/api/org/officials/<int:oid>")
@login_required
def api_org_official_delete(oid):
    d = db()
    o = d.execute("SELECT * FROM officials WHERE id = ?", (oid,)).fetchone()
    if not o:
        raise ApiError("المسؤول غير موجود", 404)
    if o["user_id"]:
        raise ApiError("للمسؤول حساب دخول. عطّله بدلاً من حذفه", 409)
    with tx() as t:
        t.execute("DELETE FROM official_permissions WHERE official_id = ?", (oid,))
        t.execute("DELETE FROM official_positions WHERE official_id = ?", (oid,))
        t.execute("DELETE FROM officials WHERE id = ?", (oid,))
        audit("org.official.delete", "official", oid, {"full_name": o["full_name"]})
    return jsonify({"ok": True})


@app.post("/api/org/positions")
@login_required
def api_org_position_create():
    data = body()
    title = clean(data.get("title"), 80, "اسم المنصب")
    dept = data.get("department")
    if dept not in [c for c, _, _ in DEPARTMENTS]:
        raise ApiError("القسم غير صالح")
    with tx() as d:
        mx = d.execute("SELECT COALESCE(MAX(sort_order), 0) FROM org_positions").fetchone()[0]
        pid = d.execute("INSERT INTO org_positions(code, title, department, sort_order) VALUES (?,?,?,?)",
                        ("custom_" + secrets.token_hex(4), title, dept, mx + 1)).lastrowid
        audit("org.position.create", "position", pid, {"title": title, "department": dept})
    return jsonify({"ok": True, "id": pid}), 201


# ---- حسابات دخول المسؤولين (مشرف الدير فقط)
@app.post("/api/org/officials/<int:oid>/account")
@abbot_required
def api_org_account_create(oid):
    data = body()
    d = db()
    o = d.execute("SELECT * FROM officials WHERE id = ?", (oid,)).fetchone()
    if not o:
        raise ApiError("المسؤول غير موجود", 404)
    if o["user_id"]:
        raise ApiError("للمسؤول حساب دخول بالفعل", 409)
    phone = phone_check(data.get("phone"))
    pw = data.get("password")
    check_password_rules(pw, phone)
    try:
        with tx() as t:
            uid = t.execute("INSERT INTO users(username, phone, password_hash, role, full_name, must_change_password, created_by) "
                            "VALUES (?,?,?, 'official', ?, 1, ?)",
                            (phone, phone, generate_password_hash(pw), o["full_name"], current_user()["id"])).lastrowid
            t.execute("UPDATE officials SET user_id = ?, phone = ? WHERE id = ?", (uid, phone, oid))
            audit("org.account.create", "official", oid, {"phone": phone, "user_id": uid})
    except DB.IntegrityError as e:
        if "users." in str(e):
            raise ApiError("رقم الجوال مسجّل لحساب آخر", 409)
        raise
    return jsonify({"ok": True, "user_id": uid}), 201


@app.put("/api/org/officials/<int:oid>/account")
@abbot_required
def api_org_account_update(oid):
    data = body()
    d = db()
    o = d.execute("SELECT * FROM officials WHERE id = ?", (oid,)).fetchone()
    if not o or not o["user_id"]:
        raise ApiError("لا يوجد حساب لهذا المسؤول", 404)
    fields, changes = {}, {}
    if "active" in data:
        fields["active"] = 1 if data["active"] else 0
        changes["active"] = fields["active"]
    if data.get("phone"):
        fields["phone"] = fields["username"] = phone_check(data["phone"])
        changes["phone"] = fields["phone"]
    if data.get("new_password"):
        check_password_rules(data["new_password"], fields.get("phone") or o["phone"] or "")
        fields["password_hash"] = generate_password_hash(data["new_password"])
        fields["must_change_password"] = 1
        changes["password_reset"] = True
    if not fields:
        raise ApiError("لا توجد تغييرات")
    try:
        with tx() as t:
            t.execute("UPDATE users SET " + ", ".join(f"{k} = ?" for k in fields) + " WHERE id = ?", (*fields.values(), o["user_id"]))
            if "phone" in fields:
                t.execute("UPDATE officials SET phone = ? WHERE id = ?", (fields["phone"], oid))
            audit("org.account.update", "official", oid, changes)
    except DB.IntegrityError:
        raise ApiError("رقم الجوال مسجّل لحساب آخر", 409)
    if "phone" in fields and fields["phone"] != o["phone"] and hasattr(sys.modules[__name__], "sms_staff_phone_changed"):
        sms_staff_phone_changed("official", oid, fields["phone"])
    return jsonify({"ok": True})


# ---- إدارة الصلاحيات (المشرف العام فقط — لا يستطيع أي مسؤول منح نفسه أو غيره شيئاً)
def grants_of(d, oid):
    out = {}
    for r in d.execute("SELECT section, action FROM official_permissions WHERE official_id = ? ORDER BY section", (oid,)):
        out.setdefault(r["section"], []).append(r["action"])
    return out


def grants_all(d):
    out = {}
    for r in d.execute("SELECT official_id, section, action FROM official_permissions ORDER BY section"):
        out.setdefault(r["official_id"], {}).setdefault(r["section"], []).append(r["action"])
    return out


def normalize_actions(section, actions):
    allowed = SECTION_ACTIONS[section]
    s_ = {a for a in actions if a in allowed}
    if s_ and "view" not in s_:
        s_.add("view")  # لا تعديل ولا إضافة بلا اطلاع
    return s_


@app.get("/api/permissions")
@abbot_required
def api_permissions():
    d = db()
    offs = d.execute("SELECT * FROM officials ORDER BY id").fetchall()
    pos = {p["id"]: p["title"] for p in d.execute("SELECT id, title FROM org_positions")}
    res, ods, gr = [], official_dicts(offs, d, True), grants_all(d)
    for o in offs:
        od = ods[o["id"]]
        res.append({"id": o["id"], "full_name": o["full_name"], "active": bool(o["active"]), "has_account": od["has_account"],
                    "account": od.get("account"), "phone": o["phone"],
                    "positions": [pos[i] for i in od["position_ids"] if i in pos], "grants": gr.get(o["id"], {})})
    return jsonify({"sections": [{"code": c, "label": l, "actions": a} for c, l, a in SECTIONS], "actions": ACTION_LABELS, "officials": res})


@app.get("/api/permissions/log")
@abbot_required
def api_permissions_log():
    rows = db().execute("SELECT ts, username, action, entity_id, details FROM audit_log WHERE action LIKE 'permissions.%' ORDER BY id DESC LIMIT 60").fetchall()
    out = []
    for r in rows:
        try:
            det = json.loads(r["details"] or "{}")
        except ValueError:
            det = {}
        out.append({"ts": r["ts"], "by": r["username"], "official_id": r["entity_id"], "action": r["action"], **det})
    return jsonify({"items": out})


@app.put("/api/permissions/<int:oid>")
@abbot_required
def api_permissions_set(oid):
    data = body()
    u = current_user()
    d = db()
    o = d.execute("SELECT * FROM officials WHERE id = ?", (oid,)).fetchone()
    if not o:
        raise ApiError("المسؤول غير موجود", 404)
    if o["user_id"] == u["id"]:
        raise ApiError("لا يمكن تعديل صلاحيات حسابك", 403)
    want = {}
    if "preset" in data:
        p = data["preset"]
        if p not in ("none", "view", "all"):
            raise ApiError("خيار غير صالح")
        for c, _, acts in SECTIONS:
            want[c] = set() if p == "none" else ({"view"} if p == "view" else set(acts))
    else:
        sec = data.get("section")
        if sec not in SECTION_ACTIONS:
            raise ApiError("القسم غير صالح")
        acts = data.get("actions")
        if not isinstance(acts, list) or any(a not in ACTION_LABELS for a in acts):
            raise ApiError("الإجراءات غير صالحة")
        want[sec] = set(acts)
    with tx() as t:
        cur = grants_of(t, oid)
        for sec, acts in want.items():
            new = normalize_actions(sec, acts)
            old = set(cur.get(sec, []))
            add, rem = sorted(new - old), sorted(old - new)
            if not add and not rem:
                continue
            for a in rem:
                t.execute("DELETE FROM official_permissions WHERE official_id = ? AND section = ? AND action = ?", (oid, sec, a))
            for a in add:
                t.execute("INSERT INTO official_permissions(official_id, section, action, granted_by, granted_at) VALUES (?,?,?,?,?)",
                          (oid, sec, a, u["id"], now_iso()))
            audit("permissions.change", "official", oid, {"official": o["full_name"], "section": sec, "section_label": SECTION_LABEL[sec],
                                                          "added": [ACTION_LABELS[a] for a in add], "removed": [ACTION_LABELS[a] for a in rem]})
        grants = grants_of(t, oid)
    return jsonify({"ok": True, "grants": grants})


# ------------------------------------------------------------------ سجل العمليات
@app.get("/api/audit")
@abbot_required
def api_audit():
    page = max(1, to_int(request.args.get("page", 1), "الصفحة"))
    per = 50
    d = db()
    where, params = [], []
    if request.args.get("action"):
        where.append("action = ?")
        params.append(request.args["action"][:60])
    if request.args.get("q"):
        where.append("(lower(username) LIKE lower(?) ESCAPE '\\' OR lower(action) LIKE lower(?) ESCAPE '\\' OR lower(details) LIKE lower(?) ESCAPE '\\')")
        s = "%" + like_escape(request.args["q"][:60]) + "%"
        params += [s, s, s]
    w = (" WHERE " + " AND ".join(where)) if where else ""
    total = d.execute("SELECT COUNT(*) FROM audit_log" + w, params).fetchone()[0]
    rows = d.execute("SELECT * FROM audit_log" + w + " ORDER BY id DESC LIMIT ? OFFSET ?", [*params, per, (page - 1) * per]).fetchall()
    return jsonify({"items": [dict(r) for r in rows], "total": total, "page": page, "per": per})


# ------------------------------------------------------------------ النسخ الاحتياطي
@app.get("/api/backups")
@abbot_required
def api_backups():
    if USE_PG:
        return jsonify({"items": [], "external": True,
                        "message": "قاعدة البيانات على PostgreSQL (Neon). النسخ الاحتياطي عبر GitHub Actions (Neon backup) أو scripts/backup_pg.sh."})
    items = [{"name": p.name, "size": p.stat().st_size, "at": dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc).isoformat()}
             for p in reversed(bk.list_backups(BACKUP_DIR))]
    return jsonify({"items": items[:30]})


@app.post("/api/backups/download")
@abbot_required
def api_backup_download():
    """ينشئ نسخة جديدة ويرسلها للمشرف (للحفظ خارج الخادم). تحتوي بيانات شخصية: احفظها بأمان."""
    if USE_PG:
        raise ApiError("النسخ الاحتياطي مع PostgreSQL يتم بسكربت scripts/backup_pg.sh (pg_dump) من جهازك.", 501)
    keep = int(os.environ.get("DEIR_BACKUP_KEEP", "14"))
    try:
        path, manifest = bk.make_backup(DATA_DIR, BACKUP_DIR, keep=keep)
    except bk.BackupError as e:
        raise ApiError(str(e), 500)
    with tx():
        audit("backup.download", "backup", path.name, {"photos": len(manifest["photos"])})
    return send_file(path, as_attachment=True, download_name=path.name, mimetype="application/gzip")


# ------------------------------------------------------------------ طابور SMS (نقاط جديدة فقط؛ لا تمسّ ما سبق)
import sms  # noqa: E402
sms.register(sys.modules[__name__])


# ------------------------------------------------------------------ تحقق ما بعد التهيئة (أعداد فقط، لا بيانات شخصية تُطبع)
CORE_TABLES = ("users", "lines", "members", "events", "attendance", "attendance_scans", "wa_announcements", "wa_deliveries", "audit_log", "sync_ops")
REQUIRED = {"members": ("phone", "wa_consent", "sms_consent"), "events": ("event_time", "reminder_message"),
            "sms_devices": ("token_hash",), "sms_queue": ("dedupe_key", "status", "gateway_id", "recipient_type", "recipient_id"), "sms_log": ("event",),
            "staff_sms_consent": ("subject_type", "subject_id", "consent", "phone", "granted_at", "revoked_at"), "staff_sms_consent_log": ("action", "at", "by_user")}


def _columns(c, table):
    if USE_PG:
        return {r[0] for r in c.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = ?", (table,)).fetchall()}
    return {r[1] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}


def schema_snapshot():
    """أعداد الصفوف في الجداول الأساسية الموجودة قبل التهيئة (None = الجدول غير موجود بعد)."""
    c = connect()
    try:
        out = {}
        for t in CORE_TABLES:
            out[t] = c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] if _columns(c, t) else None
        return out
    finally:
        c.close()


def verify_schema(before):
    c = connect(); ok = True
    try:
        print("— التحقق من الأعمدة والجداول المطلوبة —")
        for t, cols in REQUIRED.items():
            have = _columns(c, t)
            for col in cols:
                good = col in have; ok &= good
                print(("OK   " if good else "FAIL ") + f"{t}.{col}")
        print("— سلامة البيانات: عدد الصفوف قبل ← بعد —")
        for t in CORE_TABLES:
            after = c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            b = before.get(t)
            good = b is None or after >= b; ok &= good
            print(("OK   " if good else "FAIL ") + f"{t}: {'-' if b is None else b} ← {after}")
        d = c.execute("SELECT COUNT(*) FROM members WHERE sms_consent <> 0").fetchone()[0]
        good = d == 0 or (before.get("members") or 0) > 0; ok &= good
        print(("OK   " if d == 0 else "NOTE ") + f"members بموافقة SMS مفعّلة: {d} (يجب أن تكون 0 بعد أول تهيئة: الموافقة غير مفعّلة افتراضياً)")
        n = c.execute("SELECT COUNT(*) FROM staff_sms_consent WHERE consent = 1").fetchone()[0]
        print(("OK   " if n == 0 else "NOTE ") + f"موظفون بموافقة SMS مسجَّلة: {n} (0 عند أول تهيئة؛ الافتراضي غير موافق)")
        print("النتيجة:", "نجاح" if ok else "فشل")
        return ok
    finally:
        c.close()


# ------------------------------------------------------------------ سطر الأوامر
def cli():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "init-db":
        startup_checks()
        before = schema_snapshot()
        init_db()
        print("تم تجهيز قاعدة البيانات:", "PostgreSQL" if USE_PG else DB_PATH)
        if not verify_schema(before):
            raise SystemExit("فشل التحقق بعد التهيئة (راجع الأسطر أعلاه). لا تدمج ولا تنشر.")
    elif cmd == "create-admin":
        startup_checks()
        init_db()
        username = input("اسم المستخدم (إنجليزي): ").strip()
        full_name = input("الاسم الكامل: ").strip()
        pw = getpass.getpass("كلمة المرور (8 أحرف على الأقل): ")
        if pw != getpass.getpass("أعد كتابة كلمة المرور: "):
            raise SystemExit("كلمتا المرور غير متطابقتين")
        with app.test_request_context():
            try:
                username = username_check(username)
                check_password_rules(pw, username)
            except ApiError as e:
                raise SystemExit(e.message)
        c = connect()
        c.execute("INSERT INTO users(username, password_hash, role, full_name) VALUES (?,?, 'abbot', ?)",
                  (username, generate_password_hash(pw), full_name))
        c.execute("INSERT INTO audit_log(ts, username, action, entity) VALUES (?,?,?,?)", (now_iso(), username, "cli.create_admin", "user"))
        print("تم إنشاء مشرف الدير:", username)
    elif cmd in ("backup", "list-backups", "restore") and USE_PG:
        raise SystemExit("مع PostgreSQL استخدم scripts/backup_pg.sh و scripts/restore_pg.sh (pg_dump / pg_restore).")
    elif cmd == "backup":
        out = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else BACKUP_DIR
        path, mf = bk.make_backup(DATA_DIR, out, keep=int(os.environ.get("DEIR_BACKUP_KEEP", "14")))
        print(f"تم إنشاء النسخة: {path}  (صور: {len(mf['photos'])})")
        if mf["photos_referenced_but_missing"]:
            print("تنبيه: صور مذكورة في القاعدة وغير موجودة:", len(mf["photos_referenced_but_missing"]))
    elif cmd == "list-backups":
        for p in bk.list_backups(BACKUP_DIR):
            print(f"{p.name}  {p.stat().st_size / 1024:.0f} KB")
    elif cmd == "restore":
        if len(sys.argv) < 3 or "--yes" not in sys.argv:
            raise SystemExit("الاستخدام: python app.py restore FILE --yes   (أوقف الخادم أولاً؛ تُحفظ البيانات الحالية في pre-restore-*)")
        try:
            import fcntl
            lk = open(DATA_DIR / ".deir.lock", "a")
            fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:
            pass
        except OSError:
            raise SystemExit("الخادم يعمل حالياً على هذه البيانات. أوقفه ثم أعد المحاولة.")
        try:
            mf, prev = bk.restore_backup(sys.argv[2], DATA_DIR)
        except bk.BackupError as e:
            raise SystemExit("فشلت الاستعادة (لم يتغير شيء): " + str(e))
        print(f"تمت الاستعادة من نسخة {mf['created_utc']} — صور: {len(mf['photos'])}. البيانات السابقة محفوظة في {prev}")
    elif cmd == "run":
        if PROD:
            raise SystemExit("في الإنتاج استخدم gunicorn (انظر Dockerfile). خادم التطوير غير مخصص للإنتاج.")
        startup_checks()
        init_db()
        start_backup_thread()
        host = os.environ.get("DEIR_HOST", "127.0.0.1")
        port = int(os.environ.get("DEIR_PORT", "8000"))
        app.run(host=host, port=port, threaded=True)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    cli()
else:
    startup_checks()
    if not USE_PG:  # على PostgreSQL يُطبَّق المخطط مرة واحدة بالأمر: python app.py init-db
        init_db()
    start_backup_thread()
