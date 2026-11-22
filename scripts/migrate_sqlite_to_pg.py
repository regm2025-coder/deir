#!/usr/bin/env python3
"""ترحيل بيانات نظام الدير من SQLite إلى PostgreSQL (Neon) — قراءة فقط من المصدر، لا حذف إطلاقاً.

الاستخدام (من جهازك، بعد python app.py init-db على القاعدة الهدف):
    export DATABASE_URL="postgresql://...direct-host...?sslmode=require"   # الرابط المباشر (ليس -pooler)
    python scripts/migrate_sqlite_to_pg.py --source deir-backup-XXXX.tar.gz --dry-run   # تجربة وتراجع كامل
    python scripts/migrate_sqlite_to_pg.py --source deir-backup-XXXX.tar.gz             # التنفيذ الفعلي

المصدر: أرشيف نسخة احتياطية (tar.gz من backup.py) أو ملف deir.db (ومعه مجلد uploads بجواره إن وُجد).
الضمانات: يرفض إن لم تكن القاعدة الهدف فارغة؛ المعاملة واحدة (إما كله أو لا شيء)؛
يحفظ المعرّفات ورموز QR والأوقات كما هي؛ يتحقق من الأعداد وبصمة الأعضاء والصور قبل الإتمام.
"""
import argparse
import hashlib
import os
import re
import sqlite3
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DEIR_SECRET_KEY", "migration-tool")
import database as D  # noqa: E402

PHOTO_RE = re.compile(r"^[0-9a-f]{32}\.jpg$")
COLS = {
    "users": ["id", "username", "password_hash", "role", "full_name", "photo", "active", "must_change_password", "created_at"],
    "lines": ["id", "name", "region", "supervisor_id", "created_at"],
    "members": ["id", "member_no", "qr_token", "full_name", "name_norm", "region", "age", "photo", "line_id", "active",
                "created_at", "created_by", "updated_at", "updated_by"],
    "attendance": ["id", "event_id", "member_id", "scanned_at", "scanned_by", "scanned_by_name", "method", "offline"],
    "audit_log": ["id", "ts", "user_id", "username", "action", "entity", "entity_id", "details", "ip"],
    "attendance_scans": ["id", "op_id", "event_id", "member_id", "scanned_at", "received_at", "scanned_by", "scanned_by_name",
                         "method", "offline", "result"],
}
ORDER = ["users", "lines", "members", "attendance", "audit_log", "attendance_scans"]


def open_source(path, tmp):
    p = Path(path)
    if not p.exists():
        sys.exit(f"المصدر غير موجود: {p}")
    if p.name.endswith(".tar.gz"):
        with tarfile.open(p) as tf:
            for m in tf.getmembers():
                n = m.name
                if not (m.isfile() and (n == "deir.db" or (n.startswith("uploads/") and PHOTO_RE.match(n[8:])))):
                    continue
                tf.extract(m, tmp, filter="data") if sys.version_info >= (3, 12) else tf.extract(m, tmp)
        return Path(tmp) / "deir.db", Path(tmp) / "uploads"
    return p, p.parent / "uploads"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--dry-run", action="store_true", help="نفّذ كل شيء ثم تراجع (لا يُحفظ شيء)")
    a = ap.parse_args()
    if D.BACKEND != "postgres":
        sys.exit("اضبط DATABASE_URL على قاعدة PostgreSQL الهدف (الرابط المباشر).")

    with tempfile.TemporaryDirectory() as tmp:
        dbfile, updir = open_source(a.source, tmp)
        src = sqlite3.connect(f"file:{dbfile}?mode=ro", uri=True)
        src.row_factory = sqlite3.Row
        if src.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            sys.exit("فحص سلامة قاعدة المصدر فشل؛ لن يُنفَّذ الترحيل.")
        dst = D.connect()

        for t in ORDER:
            n = dst.execute(f"SELECT COUNT(*) AS n FROM {t}").fetchone()["n"]
            if n:
                sys.exit(f"القاعدة الهدف ليست فارغة (الجدول {t} فيه {n} صف). لن يُكتب شيء.")
        ev_src = {r["id"]: r for r in src.execute("SELECT * FROM events ORDER BY id")}
        ev_dst = {r["id"]: r for r in dst.execute("SELECT * FROM events ORDER BY id")}
        if set(ev_src) != set(ev_dst) or any(ev_src[i]["name"] != ev_dst[i]["name"] for i in ev_src):
            sys.exit("أسماء المناسبات في المصدر لا تطابق الهدف. اضبط DEIR_EVENT_NAMES كما في المصدر ثم أعد python app.py init-db "
                     "على قاعدة جديدة.\n  المصدر: " + " | ".join(r["name"] for r in ev_src.values()) +
                     "\n  الهدف : " + " | ".join(r["name"] for r in ev_dst.values()))

        counts = {}
        dst.begin()
        try:
            for t in ORDER:
                cols = list(COLS[t])
                if t == "users" and "phone" in [c[1] for c in src.execute("PRAGMA table_info(users)")]:
                    cols.append("phone")
                rows = src.execute(f"SELECT {', '.join(cols)} FROM {t} ORDER BY id").fetchall()
                ins = [c for c in cols]
                if t == "users":  # created_by يُضبط بعد إدخال الجميع (مرجع ذاتي)
                    pass
                q = f"INSERT INTO {t}({', '.join(ins)}) VALUES ({', '.join('?' * len(ins))})"
                for r in rows:
                    dst.execute(q, tuple(r[c] for c in cols))
                counts[t] = len(rows)
            for r in src.execute("SELECT id, created_by FROM users WHERE created_by IS NOT NULL"):
                dst.execute("UPDATE users SET created_by = ? WHERE id = ?", (r["created_by"], r["id"]))
            for r in ev_src.values():
                dst.execute("UPDATE events SET event_date=?, is_open=?, notes=?, updated_at=?, updated_by=? WHERE id=?",
                            (r["event_date"], r["is_open"], r["notes"], r["updated_at"], r["updated_by"], r["id"]))
            for r in src.execute("SELECT key, value FROM settings"):
                dst.execute("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                            (r["key"], r["value"]))
            photos = sorted(p for p in updir.iterdir() if PHOTO_RE.match(p.name)) if updir.exists() else []
            for p in photos:
                dst.execute("INSERT INTO photos(name, data) VALUES (?, ?)", (p.name, p.read_bytes()))
            counts["photos"] = len(photos)
            for t in ORDER:  # مزامنة عدّادات المعرّفات كي لا تتعارض الإدخالات الجديدة
                dst.execute("SELECT setval(pg_get_serial_sequence(?, 'id'), GREATEST((SELECT COALESCE(MAX(id), 0) FROM " + t + "), 1), "
                            "(SELECT COUNT(*) > 0 FROM " + t + "))", (t,))

            # ---- التحقق قبل الإتمام
            bad = []
            for t in ORDER:
                n = dst.execute(f"SELECT COUNT(*) AS n FROM {t}").fetchone()["n"]
                s = src.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                if n != s:
                    bad.append(f"{t}: مصدر {s} ≠ هدف {n}")

            def digest(rows):
                return hashlib.sha256("\n".join("|".join(str(x) for x in r) for r in rows).encode()).hexdigest()
            q = "SELECT id, member_no, qr_token, full_name, line_id, active FROM members ORDER BY id"
            if digest([tuple(r[i] for i in range(len(r))) for r in src.execute(q)]) != digest([tuple(r[i] for i in range(len(r))) for r in dst.execute(q).fetchall()]):
                bad.append("بصمة الأعضاء (الأرقام/الرموز/الأسماء) غير متطابقة")
            q = "SELECT id, event_id, member_id, scanned_at, method FROM attendance ORDER BY id"
            if digest([tuple(r[i] for i in range(len(r))) for r in src.execute(q)]) != digest([tuple(r[i] for i in range(len(r))) for r in dst.execute(q).fetchall()]):
                bad.append("بصمة سجل الحضور غير متطابقة")
            ph = dst.execute("SELECT COUNT(*) AS n FROM photos").fetchone()["n"]
            if ph != counts["photos"]:
                bad.append("عدد الصور غير متطابق")
            if bad:
                raise RuntimeError("؛ ".join(bad))
        except Exception as e:  # noqa: BLE001
            dst.rollback()
            sys.exit(f"فشل الترحيل وتم التراجع كاملاً (لم يُحفظ شيء): {e}")

        if a.dry_run:
            dst.rollback()
            print("[تجربة] نجح كل شيء ثم تم التراجع (لم يُحفظ شيء):", counts)
        else:
            dst.commit()
            print("تم الترحيل والتحقق بنجاح:", counts)
        print("المصدر لم يُعدَّل ولم يُحذف منه شيء.")


if __name__ == "__main__":
    main()
