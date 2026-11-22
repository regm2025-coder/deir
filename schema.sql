-- نظام الدير: مخطط قاعدة البيانات (SQLite)
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS settings (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

-- المستخدمون: مشرف الدير (abbot) ومشرفو الخطوط (line_supervisor)
CREATE TABLE IF NOT EXISTS users (
  id                   INTEGER PRIMARY KEY AUTOINCREMENT,
  username             TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password_hash        TEXT NOT NULL,                      -- scrypt/pbkdf2 مملّح، لا نص مكشوف
  role                 TEXT NOT NULL CHECK (role IN ('abbot', 'line_supervisor')),
  full_name            TEXT NOT NULL,
  photo                TEXT,
  active               INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
  must_change_password INTEGER NOT NULL DEFAULT 0 CHECK (must_change_password IN (0, 1)),
  created_at           TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  created_by           INTEGER REFERENCES users(id)
);

-- الخطوط: لكل خط مشرف واحد كحد أقصى، ولكل مشرف خط واحد
CREATE TABLE IF NOT EXISTS lines (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  name          TEXT NOT NULL UNIQUE COLLATE NOCASE,
  region        TEXT NOT NULL DEFAULT '',
  supervisor_id INTEGER UNIQUE REFERENCES users(id),
  created_at    TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- الأعضاء
CREATE TABLE IF NOT EXISTS members (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  member_no   INTEGER NOT NULL UNIQUE,                     -- رقم العضوية (تلقائي، فريد، ثابت)
  qr_token    TEXT NOT NULL UNIQUE,                        -- سرّ فريد داخل رمز QR (يمنع تزوير الرموز من الأرقام)
  full_name   TEXT NOT NULL,
  name_norm   TEXT NOT NULL,                               -- الاسم بعد التطبيع لكشف التكرار والبحث
  region      TEXT NOT NULL,
  age         INTEGER NOT NULL CHECK (age BETWEEN 1 AND 120),
  photo       TEXT,
  line_id     INTEGER NOT NULL REFERENCES lines(id),
  active      INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
  created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  created_by  INTEGER REFERENCES users(id),
  updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  updated_by  INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS idx_members_line   ON members(line_id);
CREATE INDEX IF NOT EXISTS idx_members_norm   ON members(name_norm);
CREATE INDEX IF NOT EXISTS idx_members_region ON members(region);

-- المناسبات الست الثابتة
CREATE TABLE IF NOT EXISTS events (
  id         INTEGER PRIMARY KEY CHECK (id BETWEEN 1 AND 6),
  name       TEXT NOT NULL UNIQUE,
  event_date TEXT,
  is_open    INTEGER NOT NULL DEFAULT 1 CHECK (is_open IN (0, 1)),
  notes      TEXT NOT NULL DEFAULT '',
  updated_at TEXT,
  updated_by INTEGER REFERENCES users(id)
);

-- سجلات الحضور: سجل مستقل لكل مناسبة، ولا يتكرر العضو في المناسبة نفسها
CREATE TABLE IF NOT EXISTS attendance (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id        INTEGER NOT NULL REFERENCES events(id),
  member_id       INTEGER NOT NULL REFERENCES members(id),
  scanned_at      TEXT NOT NULL,
  scanned_by      INTEGER NOT NULL REFERENCES users(id),
  scanned_by_name TEXT NOT NULL,
  method          TEXT NOT NULL CHECK (method IN ('qr', 'manual')),
  offline         INTEGER NOT NULL DEFAULT 0 CHECK (offline IN (0, 1)),
  UNIQUE (event_id, member_id)
);
CREATE INDEX IF NOT EXISTS idx_att_member ON attendance(member_id);

-- سجل العمليات الإدارية (للإضافة فقط)
CREATE TABLE IF NOT EXISTS audit_log (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  ts         TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  user_id    INTEGER REFERENCES users(id),
  username   TEXT NOT NULL,
  action     TEXT NOT NULL,
  entity     TEXT NOT NULL DEFAULT '',
  entity_id  TEXT NOT NULL DEFAULT '',
  details    TEXT NOT NULL DEFAULT '',
  ip         TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts);

CREATE TABLE IF NOT EXISTS login_attempts (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT NOT NULL,
  ip       TEXT NOT NULL,
  ts       INTEGER NOT NULL,
  ok       INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_login_ts ON login_attempts(ts);

-- ===== قيود تفرضها قاعدة البيانات نفسها =====

-- المناسبات الست: لا إضافة ولا حذف ولا تغيير اسم ولا تغيير رقم
CREATE TRIGGER IF NOT EXISTS trg_events_no_insert
BEFORE INSERT ON events WHEN (SELECT COUNT(*) FROM events) >= 6
BEGIN SELECT RAISE(ABORT, 'عدد المناسبات ثابت (6)'); END;

CREATE TRIGGER IF NOT EXISTS trg_events_no_delete
BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'لا يمكن حذف مناسبة'); END;

CREATE TRIGGER IF NOT EXISTS trg_events_no_rename
BEFORE UPDATE OF name, id ON events
WHEN NEW.name <> OLD.name OR NEW.id <> OLD.id
BEGIN SELECT RAISE(ABORT, 'لا يمكن تغيير اسم المناسبة'); END;

-- رقم العضوية ورمز QR لا يتغيران بعد الإنشاء
CREATE TRIGGER IF NOT EXISTS trg_members_immutable_ids
BEFORE UPDATE OF member_no, qr_token ON members
WHEN NEW.member_no <> OLD.member_no OR NEW.qr_token <> OLD.qr_token
BEGIN SELECT RAISE(ABORT, 'رقم العضوية ورمز QR ثابتان'); END;

CREATE TRIGGER IF NOT EXISTS trg_members_no_delete
BEFORE DELETE ON members
BEGIN SELECT RAISE(ABORT, 'لا يُحذف الأعضاء، يمكن تعطيلهم فقط'); END;

-- سجل الحضور لا يُعدَّل (الإلغاء يتم بالحذف مع تدوينه في سجل العمليات)
CREATE TRIGGER IF NOT EXISTS trg_attendance_no_update
BEFORE UPDATE ON attendance
BEGIN SELECT RAISE(ABORT, 'سجل الحضور لا يُعدَّل'); END;

-- سجل العمليات للإضافة فقط
CREATE TRIGGER IF NOT EXISTS trg_audit_no_update
BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'سجل العمليات للإضافة فقط'); END;

CREATE TRIGGER IF NOT EXISTS trg_audit_no_delete
BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'سجل العمليات للإضافة فقط'); END;

-- ===== سجل كل عمليات المسح (للإضافة فقط) =====
-- يحفظ كل محاولة مسح من أي جوال: وقت المسح، المشرف، الطريقة، ونتيجتها.
-- op_id فريد لكل عملية من الجوال فيمنع تسجيلها مرتين إذا أُعيد إرسالها بعد انقطاع.
CREATE TABLE IF NOT EXISTS attendance_scans (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  op_id           TEXT UNIQUE,
  event_id        INTEGER NOT NULL REFERENCES events(id),
  member_id       INTEGER NOT NULL REFERENCES members(id),
  scanned_at      TEXT NOT NULL,                 -- وقت المسح الفعلي (من الجوال إن كان دون اتصال)
  received_at     TEXT NOT NULL,                 -- وقت وصول العملية للخادم
  scanned_by      INTEGER NOT NULL REFERENCES users(id),
  scanned_by_name TEXT NOT NULL,
  method          TEXT NOT NULL CHECK (method IN ('qr', 'manual')),
  offline         INTEGER NOT NULL DEFAULT 0 CHECK (offline IN (0, 1)),
  result          TEXT NOT NULL CHECK (result IN ('recorded', 'duplicate', 'superseded'))
);
CREATE INDEX IF NOT EXISTS idx_scans_em ON attendance_scans(event_id, member_id);

CREATE TRIGGER IF NOT EXISTS trg_scans_no_update
BEFORE UPDATE ON attendance_scans
BEGIN SELECT RAISE(ABORT, 'سجل المسح للإضافة فقط'); END;

CREATE TRIGGER IF NOT EXISTS trg_scans_no_delete
BEFORE DELETE ON attendance_scans
BEGIN SELECT RAISE(ABORT, 'سجل المسح للإضافة فقط'); END;
