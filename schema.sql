-- نظام الدير: مخطط قاعدة البيانات (SQLite)
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS settings (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

-- المستخدمون: مشرف الدير (abbot) ومشرفو الخطوط (line_supervisor) والمسؤولون (official: صلاحياتهم من جدول official_permissions)
CREATE TABLE IF NOT EXISTS users (
  id                   INTEGER PRIMARY KEY AUTOINCREMENT,
  username             TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password_hash        TEXT NOT NULL,                      -- scrypt/pbkdf2 مملّح، لا نص مكشوف
  role                 TEXT NOT NULL CHECK (role IN ('abbot', 'line_supervisor', 'official')),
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
  updated_by  INTEGER REFERENCES users(id),
  sms_consent INTEGER NOT NULL DEFAULT 0 CHECK (sms_consent IN (0, 1))
);
CREATE INDEX IF NOT EXISTS idx_members_line   ON members(line_id);
CREATE INDEX IF NOT EXISTS idx_members_norm   ON members(name_norm);
CREATE INDEX IF NOT EXISTS idx_members_region ON members(region);

-- المناسبات الست الثابتة
CREATE TABLE IF NOT EXISTS events (
  id         INTEGER PRIMARY KEY CHECK (id BETWEEN 1 AND 6),
  name       TEXT NOT NULL UNIQUE,
  event_date TEXT,
  event_time TEXT NOT NULL DEFAULT '',
  reminder_message TEXT NOT NULL DEFAULT 'تذكير من لجنة الدير: نذكّركم بموعد [اسم المناسبة] يوم [التاريخ] الساعة [الوقت]. نرجو الالتزام بالحضور في الموعد. نسعد بمشاركتكم.',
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


-- ===== الهيكل الإداري والصلاحيات المرنة =====
CREATE TABLE IF NOT EXISTS org_positions (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  code       TEXT NOT NULL UNIQUE,
  title      TEXT NOT NULL,
  department TEXT NOT NULL CHECK (department IN ('general','advisory','lines','services','squares','followup')),
  sort_order INTEGER NOT NULL DEFAULT 0
);

-- الشخص الواحد = سجل واحد مهما تعدّدت مناصبه (بلا حسابات مكررة)
CREATE TABLE IF NOT EXISTS officials (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  full_name  TEXT NOT NULL,
  phone      TEXT,
  user_id    INTEGER UNIQUE REFERENCES users(id),
  active     INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
  created_by INTEGER REFERENCES users(id)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_officials_name ON officials(lower(full_name));

CREATE TABLE IF NOT EXISTS official_positions (
  official_id INTEGER NOT NULL REFERENCES officials(id),
  position_id INTEGER NOT NULL REFERENCES org_positions(id),
  PRIMARY KEY (official_id, position_id)
);

-- وجود الصف = الصلاحية مفتوحة. المنح لا يملكه إلا مشرف الدير (يفرضه المشغّل أدناه حتى لو أخطأ كود التطبيق)
CREATE TABLE IF NOT EXISTS official_permissions (
  official_id INTEGER NOT NULL REFERENCES officials(id),
  section     TEXT NOT NULL,
  action      TEXT NOT NULL CHECK (action IN ('view','add','edit','delete','print','approve')),
  granted_by  INTEGER NOT NULL REFERENCES users(id),
  granted_at  TEXT NOT NULL,
  PRIMARY KEY (official_id, section, action)
);

CREATE TRIGGER IF NOT EXISTS trg_perm_only_abbot_grants
BEFORE INSERT ON official_permissions
WHEN (SELECT role FROM users WHERE id = NEW.granted_by) IS NOT 'abbot'
BEGIN SELECT RAISE(ABORT, 'منح الصلاحيات لمشرف الدير فقط'); END;

CREATE TRIGGER IF NOT EXISTS trg_official_account_role_ins
BEFORE INSERT ON officials
WHEN NEW.user_id IS NOT NULL AND (SELECT role FROM users WHERE id = NEW.user_id) IS NOT 'official'
BEGIN SELECT RAISE(ABORT, 'حساب المسؤول يجب أن يكون من نوع مسؤول'); END;

CREATE TRIGGER IF NOT EXISTS trg_official_account_role_upd
BEFORE UPDATE OF user_id ON officials
WHEN NEW.user_id IS NOT NULL AND (SELECT role FROM users WHERE id = NEW.user_id) IS NOT 'official'
BEGIN SELECT RAISE(ABORT, 'حساب المسؤول يجب أن يكون من نوع مسؤول'); END;

-- تنبيهات واتساب: إعلانات المناسبات وحالة إبلاغ كل مستفيد (الإرسال يدوي عبر WhatsApp Business؛ لا API ولا إرسال تلقائي)
CREATE TABLE IF NOT EXISTS wa_announcements (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  title      TEXT NOT NULL,
  event_id   INTEGER REFERENCES events(id),
  event_date TEXT NOT NULL DEFAULT '',
  event_time TEXT NOT NULL DEFAULT '',
  location   TEXT NOT NULL DEFAULT '',
  message    TEXT NOT NULL,
  group_size INTEGER NOT NULL DEFAULT 40 CHECK (group_size BETWEEN 5 AND 256),
  created_at TEXT NOT NULL,
  created_by INTEGER REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS wa_deliveries (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  announcement_id INTEGER NOT NULL REFERENCES wa_announcements(id),
  member_id       INTEGER NOT NULL REFERENCES members(id),
  line_id         INTEGER NOT NULL REFERENCES lines(id),
  group_label     TEXT NOT NULL,
  phone           TEXT NOT NULL,
  status          TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','opened','sent','failed','skipped')),
  opened_at       TEXT,
  updated_at      TEXT,
  updated_by      INTEGER REFERENCES users(id),
  UNIQUE (announcement_id, member_id)
);
CREATE INDEX IF NOT EXISTS idx_wa_del_ann ON wa_deliveries(announcement_id);

-- مزامنة العمل دون إنترنت: كل عملية قادمة من جهاز لها معرّف فريد؛ إعادة إرسالها تعيد النتيجة نفسها ولا تُنفَّذ مرتين
CREATE TABLE IF NOT EXISTS sync_ops (
  op_id       TEXT NOT NULL,
  user_id     INTEGER NOT NULL REFERENCES users(id),
  method      TEXT NOT NULL,
  path        TEXT NOT NULL,
  status_code INTEGER NOT NULL,
  response    TEXT NOT NULL,
  created_at  TEXT NOT NULL,
  PRIMARY KEY (op_id, user_id)
);

-- ===== طابور رسائل SMS (بوابة على هاتف أندرويد تسحب منه عبر اتصال صادر فقط). إضافة بحتة: لا تمسّ أي جدول قائم =====
-- الجهاز: رمز مستقل يُخزَّن مُجزَّأً (SHA-256) فقط؛ الرمز الخام يظهر مرة واحدة عند الإنشاء.
CREATE TABLE IF NOT EXISTS sms_devices (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  name         TEXT NOT NULL,
  token_hash   TEXT NOT NULL UNIQUE,
  active       INTEGER NOT NULL DEFAULT 1,
  created_at   TEXT NOT NULL,
  created_by   INTEGER REFERENCES users(id),
  last_seen_at TEXT,
  last_seen_ts INTEGER,
  info         TEXT NOT NULL DEFAULT '',
  revoked_at   TEXT
);
-- الحالات: pending → processing → sent | failed. dedupe_key فريد فلا تتكرر الرسالة نفسها عند إعادة الإنشاء.
CREATE TABLE IF NOT EXISTS sms_queue (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  dedupe_key      TEXT NOT NULL UNIQUE,
  kind            TEXT NOT NULL DEFAULT 'manual' CHECK (kind IN ('test','manual','announcement')),
  phone           TEXT NOT NULL,
  body            TEXT NOT NULL,
  member_id       INTEGER REFERENCES members(id),
  announcement_id INTEGER REFERENCES wa_announcements(id),
  status          TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','processing','sent','failed')),
  attempts        INTEGER NOT NULL DEFAULT 0,
  max_attempts    INTEGER NOT NULL DEFAULT 3,
  device_id       INTEGER REFERENCES sms_devices(id),
  claim_id        TEXT,
  lease_until     INTEGER,
  next_attempt_at INTEGER NOT NULL DEFAULT 0,
  created_at      TEXT NOT NULL,
  created_by      INTEGER REFERENCES users(id),
  sent_at         TEXT,
  sent_ts         INTEGER,
  finished_at     TEXT,
  error_code      TEXT,
  error_msg       TEXT,
  needs_review    INTEGER NOT NULL DEFAULT 0,
  gateway_id      TEXT,
  recipient_type  TEXT,                      -- NULL/member = عضو (member_id) | user | official: موظف بلا ربط بـ member_id
  recipient_id    INTEGER
);
CREATE INDEX IF NOT EXISTS idx_sms_q_status ON sms_queue(status, next_attempt_at, id);
CREATE INDEX IF NOT EXISTS idx_sms_q_sent ON sms_queue(sent_ts);
CREATE INDEX IF NOT EXISTS idx_sms_q_phone ON sms_queue(phone, sent_ts);
-- سجل الأحداث والأخطاء (لا يحوي نصوص الرسائل ولا الرموز)
CREATE TABLE IF NOT EXISTS sms_log (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  ts        TEXT NOT NULL,
  level     TEXT NOT NULL DEFAULT 'info',
  event     TEXT NOT NULL,
  queue_id  INTEGER,
  device_id INTEGER,
  detail    TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_sms_log_ts ON sms_log(id);

-- ===== موافقة موظفي الدير على استقبال SMS (مستقلة عن موافقة الأعضاء). إضافة بحتة. الافتراضي «غير موافق»: لا صف = لا موافقة.
-- subject_type: user (مدير abbot أو مشرف خط line_supervisor) | official (مسؤول بمنصب في قسم general أو advisory). بلا مفتاح أجنبي لأن المرجع متعدد الجداول.
CREATE TABLE IF NOT EXISTS staff_sms_consent (
  subject_type TEXT NOT NULL CHECK (subject_type IN ('user','official')),
  subject_id   INTEGER NOT NULL,
  consent      INTEGER NOT NULL DEFAULT 0 CHECK (consent IN (0,1)),
  phone        TEXT,                                  -- الرقم الذي وُوفق عليه؛ تغيّر الرقم يُسقط الموافقة
  granted_at   TEXT,
  granted_by   INTEGER REFERENCES users(id),
  source       TEXT,
  attested     INTEGER NOT NULL DEFAULT 0,            -- 1 = سُجّلت بعد أخذ موافقة الشخص نفسه
  revoked_at   TEXT,
  revoked_by   INTEGER REFERENCES users(id),
  updated_at   TEXT NOT NULL,
  PRIMARY KEY (subject_type, subject_id)
);
-- سجل للإضافة فقط: كل منح وكل إلغاء يبقى ولا يُحذف
CREATE TABLE IF NOT EXISTS staff_sms_consent_log (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  subject_type TEXT NOT NULL CHECK (subject_type IN ('user','official')),
  subject_id   INTEGER NOT NULL,
  action       TEXT NOT NULL CHECK (action IN ('grant','revoke')),
  at           TEXT NOT NULL,
  by_user      INTEGER REFERENCES users(id),
  source       TEXT,
  attested     INTEGER NOT NULL DEFAULT 0,
  phone        TEXT,
  note         TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_staff_consent_log ON staff_sms_consent_log(subject_type, subject_id, id);
CREATE TRIGGER IF NOT EXISTS trg_staff_consent_log_no_update BEFORE UPDATE ON staff_sms_consent_log BEGIN SELECT RAISE(ABORT, 'سجل الموافقات للإضافة فقط'); END;
CREATE TRIGGER IF NOT EXISTS trg_staff_consent_log_no_delete BEFORE DELETE ON staff_sms_consent_log BEGIN SELECT RAISE(ABORT, 'سجل الموافقات للإضافة فقط'); END;
