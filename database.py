"""طبقة قاعدة البيانات: PostgreSQL (Neon) عند ضبط DATABASE_URL، وإلا SQLite المحلية.

الهدف: بقاء كود app.py كما هو تقريباً (execute / fetchone / fetchall / lastrowid / صفوف بالاسم والفهرس).
- SQLite: للتطوير المحلي وللنسخة الحالية (لا تغيير في سلوكها).
- PostgreSQL: وضع الإنتاج على Vercel + Neon. الاتصال لكل طلب، تلقائي الحفظ، والمعاملات صريحة (begin/commit).
"""
import os
import re
import sqlite3
import threading
import time
from pathlib import Path

URL = os.environ.get("DATABASE_URL", "").strip()
BACKEND = "postgres" if URL else "sqlite"

# الجداول التي لها عمود id يُعاد بعد INSERT ليعمل cursor.lastrowid كما في SQLite
_ID_TABLES = {"users", "lines", "members", "events", "attendance", "audit_log", "login_attempts", "attendance_scans", "officials", "org_positions", "wa_announcements", "wa_deliveries", "sms_devices", "sms_queue", "sms_log", "staff_sms_consent_log"}
_INSERT_RE = re.compile(r"^\s*INSERT\s+INTO\s+([a-z_]+)", re.I)

# أسماء القيود في PostgreSQL ← المفاتيح التي يبحث عنها app.py في رسالة الخطأ (كما في SQLite)
_CONSTRAINT_KEYS = {
    "uq_users_username": "users.username",
    "uq_lines_name": "lines.name",
    "uq_lines_supervisor": "lines.supervisor_id",
    "uq_users_phone": "users.phone",
    "uq_officials_name": "officials.full_name", "uq_members_phone": "members.phone",
    "members_member_no_key": "members.member_no",
    "members_qr_token_key": "members.qr_token",
    "attendance_event_id_member_id_key": "attendance.event_id, attendance.member_id",
    "attendance_scans_op_id_key": "attendance_scans.op_id",
}

if BACKEND == "sqlite":
    Error = sqlite3.Error
    DatabaseError = sqlite3.DatabaseError
    IntegrityError = sqlite3.IntegrityError
else:
    class Error(Exception):
        pass

    class DatabaseError(Error):
        pass

    class IntegrityError(DatabaseError):
        pass


# ---------------------------------------------------------------- SQLite
class _SqliteConn:
    backend = "sqlite"

    def __init__(self, path):
        self.c = sqlite3.connect(path, timeout=20, isolation_level=None)
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA foreign_keys = ON")

    def execute(self, sql, params=()):
        return self.c.execute(sql, params)

    def executescript(self, text):
        return self.c.executescript(text)

    def begin(self):
        self.c.execute("BEGIN IMMEDIATE")

    def commit(self):
        self.c.execute("COMMIT")

    def rollback(self):
        self.c.execute("ROLLBACK")

    def lock(self, key):  # BEGIN IMMEDIATE يسلسل الكتّاب أصلاً
        return None

    def close(self):
        self.c.close()


# ---------------------------------------------------------------- PostgreSQL
class Row(dict):
    """صف يدعم row["col"] و row[0] و dict(row). الفهرس الرقمي موضعي حتى لو تكررت أسماء الأعمدة."""
    __slots__ = ("_t",)

    def __init__(self, names, values):
        super().__init__(zip(names, values))
        self._t = tuple(values)

    def __getitem__(self, k):
        if isinstance(k, int):
            return self._t[k]
        return dict.__getitem__(self, k)


def _translate(sql, has_params):
    """? → %s مع تجاهل النصوص بين علامتي اقتباس، وتهريب % الأصلية."""
    if not has_params:
        return sql
    out, quote = [], False
    for ch in sql:
        if ch == "'":
            quote = not quote
            out.append(ch)
        elif ch == "%":
            out.append("%%")
        elif ch == "?" and not quote:
            out.append("%s")
        else:
            out.append(ch)
    return "".join(out)


def _constraint(exc):
    diag = getattr(exc, "diag", None)
    return getattr(diag, "constraint_name", None) or getattr(exc, "constraint", None)


def _wrap_error(exc):
    state = getattr(exc, "sqlstate", None) or ""
    msg = str(exc)
    if state.startswith("23"):
        key = _CONSTRAINT_KEYS.get(_constraint(exc) or "", _constraint(exc) or "")
        return IntegrityError(f"{msg} [{key}]")
    return DatabaseError(msg)


class _PgCursor:
    def __init__(self, rows, rowcount, lastrowid):
        self._rows, self.rowcount, self.lastrowid = rows, rowcount, lastrowid
        self._i = 0

    def fetchone(self):
        if self._i < len(self._rows):
            self._i += 1
            return self._rows[self._i - 1]
        return None

    def fetchall(self):
        rest = self._rows[self._i:]
        self._i = len(self._rows)
        return rest

    def __iter__(self):
        while True:
            r = self.fetchone()
            if r is None:
                return
            yield r


_driver = None


def _load_driver():
    global _driver
    if _driver is None:
        try:
            import psycopg
            _driver = ("psycopg", psycopg)
        except ImportError:
            if os.environ.get("DEIR_PG_SHIM") == "1":  # للاختبار المحلي فقط (tests/pgshim.py)
                import sys
                sys.path.insert(0, str(Path(__file__).resolve().parent / "tests"))
                import pgshim
                _driver = ("shim", pgshim)
            else:
                raise SystemExit("حزمة psycopg غير مثبتة: pip install 'psycopg[binary]'")
    return _driver


class _PgConn:
    backend = "postgres"
    # إعادة استخدام الاتصال داخل نفس العملية/الخيط: فتح اتصال جديد بـ Neon (TCP + TLS + مصادقة) يكلّف عدة رحلات شبكة في كل طلب.
    # نمثّل «طلب» جديداً بكائن _PgConn جديد، لكن الاتصال الفعلي self.c يُعاد استخدامه ما دام سليماً ويُعاد فتحه تلقائياً عند انقطاعه.
    MAX_IDLE = float(os.environ.get("DEIR_DB_MAX_IDLE", "240"))   # أطول خمول (ثوانٍ) قبل فتح اتصال جديد بدل الاعتماد على اتصال ربما أغلقه Neon
    _pool, _lock, POOL_MAX = [], threading.Lock(), int(os.environ.get("DEIR_DB_POOL", "4"))

    def __init__(self, url, reuse=True):
        name, drv = _load_driver()
        self._drv, self._url, self._tx, self.reuse = drv, url, False, reuse
        self.c = None
        while reuse and self.c is None:
            with _PgConn._lock:
                slot = _PgConn._pool.pop() if _PgConn._pool else None
            if slot is None:
                break
            if slot["url"] == url and not getattr(slot["c"], "closed", False) and time.monotonic() - slot["used"] < self.MAX_IDLE:
                self.c = slot["c"]
            else:
                self._drop(slot["c"])
        if self.c is None:
            self.c = self._open()

    @staticmethod
    def _drop(c):
        try:
            c.close()
        except Exception:  # noqa: BLE001
            pass

    def _open(self):
        name, drv = self._drv_name(), self._drv
        try:
            if name == "psycopg":
                return drv.connect(self._url, autocommit=True, prepare_threshold=None, connect_timeout=15)
            return drv.connect(self._url)
        except drv.Error as e:
            raise DatabaseError("تعذّر الاتصال بقاعدة البيانات: " + str(e).strip()[:200]) from None

    def _drv_name(self):
        return _load_driver()[0]

    def _conn_lost(self, e):
        if getattr(self.c, "closed", False) or getattr(self.c, "broken", False):
            return True
        for n in ("OperationalError", "InterfaceError"):
            t = getattr(self._drv, n, None)
            if t and isinstance(e, t) and not getattr(e, "sqlstate", None):
                return True
        st = getattr(e, "sqlstate", "") or ""
        if st.startswith("08") or st in ("57P01", "57P02", "57P03"):
            return True
        m = str(e).lower()
        return any(x in m for x in ("server closed the connection", "terminating connection", "no connection to the server", "connection not open", "connection already closed", "connection is closed"))

    def _reconnect(self):
        self._drop(self.c)
        self.c = self._open()

    def execute(self, sql, params=()):
        has_params = bool(params)
        q = _translate(sql, has_params)
        m = _INSERT_RE.match(q)
        returning = bool(m and m.group(1).lower() in _ID_TABLES and "returning" not in q.lower())
        if returning:
            q = q.rstrip().rstrip(";") + " RETURNING id"
        for attempt in (0, 1):
            try:
                cur = self.c.execute(q, tuple(params) if has_params else None)
                names = [c.name for c in cur.description] if cur.description else []
                rows = [Row(names, r) for r in cur.fetchall()] if names else []
                rowcount = cur.rowcount
                break
            except self._drv.Error as e:
                # اتصال مُعاد استخدامه أغلقه الخادم (Neon يوقف الحوسبة عند الخمول): نعيد الفتح مرة، وفقط خارج معاملة مفتوحة حتى لا يُنفَّذ نصفها
                if attempt == 0 and not self._tx and self._conn_lost(e):
                    self._reconnect()
                    continue
                raise _wrap_error(e) from None
        last = rows[0]["id"] if returning and rows else None
        return _PgCursor([] if returning else rows, rowcount, last)

    def executescript(self, text):
        try:
            self.c.execute(text)
        except self._drv.Error as e:
            raise _wrap_error(e) from None

    def begin(self):
        self.execute("BEGIN")
        self._tx = True

    def commit(self):
        try:
            self.execute("COMMIT")
        finally:
            self._tx = False

    def rollback(self):
        try:
            self.execute("ROLLBACK")
        finally:
            self._tx = False

    def lock(self, key):
        """قفل استشاري على مستوى المعاملة (آمن مع Neon pooler). يُحرَّر عند COMMIT/ROLLBACK."""
        self.execute("SELECT pg_advisory_xact_lock(hashtextextended(?, 0))", (str(key),))

    def close(self):
        """نهاية الطلب: يعود الاتصال السليم إلى المجمّع ليستعمله الطلب التالي (دون معاملة مفتوحة)، وما زاد عن الحد يُغلق."""
        c, self.c = self.c, None
        if c is None:
            return
        if self.reuse and not getattr(c, "closed", False):
            ok = True
            if self._tx:
                try:
                    c.execute("ROLLBACK")
                except Exception:  # noqa: BLE001
                    ok = False
                self._tx = False
            if ok:
                with _PgConn._lock:
                    if len(_PgConn._pool) < _PgConn.POOL_MAX:
                        _PgConn._pool.append({"c": c, "url": self._url, "used": time.monotonic()})
                        return
        self._drop(c)


# ---------------------------------------------------------------- الواجهة العامة
def connect(sqlite_path=None):
    if BACKEND == "postgres":
        return _PgConn(URL)
    return _SqliteConn(sqlite_path)


def _sqlite_allow_official_role(conn):
    """يوسّع قيد الدور في جدول users ليقبل 'official' دون فقد بيانات (إعادة بناء الجدول وفق إجراء SQLite الرسمي)."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'users'").fetchone()
    if not row or "'official'" in row[0]:
        return
    old = row[0]
    new = old.replace("CHECK (role IN ('abbot', 'line_supervisor'))", "CHECK (role IN ('abbot', 'line_supervisor', 'official'))")
    new = re.sub(r'^CREATE TABLE\s+"?users"?', "CREATE TABLE users_new", new, count=1)
    if "'official'" not in new or "users_new" not in new:
        raise RuntimeError("تعذّر ترحيل جدول users: صيغة غير متوقعة")
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("PRAGMA legacy_alter_table = ON")  # لا يعيد فحص المشغّلات التي تشير إلى users أثناء إعادة التسمية
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(new)
        conn.execute("INSERT INTO users_new SELECT * FROM users")
        conn.execute("DROP TABLE users")
        conn.execute("ALTER TABLE users_new RENAME TO users")
        if conn.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("فحص المفاتيح الأجنبية فشل بعد ترحيل users")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.execute("PRAGMA legacy_alter_table = OFF")
        conn.execute("PRAGMA foreign_keys = ON")


def _sqlite_whatsapp(conn):
    """أعمدة موافقة واتساب للأعضاء + محفّزات المنع، + رفع قيد أقسام الصلاحيات القديم دون فقد بيانات."""
    mcols = [r[1] for r in conn.execute("PRAGMA table_info(members)").fetchall()]
    for col, ddl in (("phone", "TEXT"), ("wa_consent", "INTEGER NOT NULL DEFAULT 0"), ("wa_consent_at", "TEXT"),
                     ("wa_consent_by", "INTEGER REFERENCES users(id)"), ("wa_withdrawn_at", "TEXT"), ("sms_consent", "INTEGER NOT NULL DEFAULT 0")):
        if col not in mcols:
            conn.execute(f"ALTER TABLE members ADD COLUMN {col} {ddl}")
    ecols = [r[1] for r in conn.execute("PRAGMA table_info(events)").fetchall()]
    for col, ddl in (("event_time", "TEXT NOT NULL DEFAULT ''"), ("reminder_message", "TEXT NOT NULL DEFAULT 'تذكير من لجنة الدير: نذكّركم بموعد [اسم المناسبة] يوم [التاريخ] الساعة [الوقت]. نرجو الالتزام بالحضور في الموعد. نسعد بمشاركتكم.'")):
        if col not in ecols:
            conn.execute(f"ALTER TABLE events ADD COLUMN {col} {ddl}")
    acols = [r[1] for r in conn.execute("PRAGMA table_info(wa_announcements)").fetchall()]
    if "line_id" not in acols:
        conn.execute("ALTER TABLE wa_announcements ADD COLUMN line_id INTEGER REFERENCES lines(id)")
    try:  # لا تكرار لرقم الجوال بين المستفيدين. إن وُجد تكرار قديم يبقى المنع على مستوى التطبيق ولا تفشل التهيئة.
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_members_phone ON members(phone) WHERE phone IS NOT NULL")
    except sqlite3.IntegrityError:
        pass
    ok = "NOT EXISTS (SELECT 1 FROM members WHERE id = NEW.member_id AND wa_consent = 1 AND phone IS NOT NULL)"
    conn.execute(f"CREATE TRIGGER IF NOT EXISTS trg_wa_consent_ins BEFORE INSERT ON wa_deliveries WHEN {ok} "
                 "BEGIN SELECT RAISE(ABORT, 'لا موافقة على استقبال التنبيهات'); END")
    conn.execute(f"CREATE TRIGGER IF NOT EXISTS trg_wa_consent_upd BEFORE UPDATE OF status ON wa_deliveries "
                 f"WHEN NEW.status IN ('opened','sent') AND NEW.status IS NOT OLD.status AND {ok} "
                 "BEGIN SELECT RAISE(ABORT, 'لا موافقة على استقبال التنبيهات'); END")
    conn.execute("CREATE TRIGGER IF NOT EXISTS trg_wa_sent_after_open BEFORE UPDATE OF status ON wa_deliveries "
                 "WHEN NEW.status = 'sent' AND OLD.status NOT IN ('opened','sent') "
                 "BEGIN SELECT RAISE(ABORT, 'لا يُسجَّل الإرسال قبل فتح واتساب وتأكيده'); END")
    sql = (conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='official_permissions'").fetchone() or [""])[0] or ""
    rebuilt = False
    if "CHECK (section IN" in sql:
        rebuilt = True
        conn.execute("PRAGMA foreign_keys = OFF")
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("ALTER TABLE official_permissions RENAME TO official_permissions_old")
            new = re.sub(r"CHECK \(section IN \([^)]*\)\)", "", sql.replace("official_permissions", "official_permissions", 1))
            conn.execute(new)
            conn.execute("INSERT INTO official_permissions SELECT * FROM official_permissions_old")
            conn.execute("DROP TABLE official_permissions_old")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.execute("PRAGMA foreign_keys = ON")
    return rebuilt


def init_schema(conn, base_dir):
    base_dir = Path(base_dir)
    if BACKEND == "postgres":
        conn.executescript((base_dir / "schema_pg.sql").read_text(encoding="utf-8"))
    else:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = FULL")
        conn.executescript((base_dir / "schema.sql").read_text(encoding="utf-8"))
        # ترحيل متوافق: إضافة عمود الجوال لقواعد قديمة دون المساس بالبيانات
        cols = [r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
        if "phone" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN phone TEXT")
        _sqlite_allow_official_role(conn)
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_users_phone ON users(phone) WHERE phone IS NOT NULL")
        if _sqlite_whatsapp(conn):  # أُعيد بناء جدول فقد محفّزاته مع الحذف ⇒ نعيد إنشاءها (idempotent)
            conn.executescript((base_dir / "schema.sql").read_text(encoding="utf-8"))
        qcols = [r[1] for r in conn.execute("PRAGMA table_info(sms_queue)").fetchall()]   # ترحيل إضافي: أعمدة مستلمي الموظفين (بلا مفتاح أجنبي)
        for col, ddl in (("recipient_type", "TEXT"), ("recipient_id", "INTEGER")):
            if qcols and col not in qcols:
                conn.execute(f"ALTER TABLE sms_queue ADD COLUMN {col} {ddl}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sms_q_recipient ON sms_queue(recipient_type, recipient_id)")
        scols = [r[1] for r in conn.execute("PRAGMA table_info(attendance_scans)").fetchall()]
        for col in ("device_id", "client_ts"):  # بيانات الجهاز ووقته الخام لعمليات دون اتصال
            if col not in scols:
                conn.execute(f"ALTER TABLE attendance_scans ADD COLUMN {col} TEXT")
