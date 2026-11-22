"""النسخ الاحتياطي والاستعادة لنظام الدير (قاعدة SQLite + الصور).

- النسخ يستخدم واجهة النسخ المتزامن في SQLite فيكون متسقاً والخادم يعمل.
- كل أرشيف (tar.gz) يحوي: deir.db و uploads/*.jpg و manifest.json ببصمات SHA-256.
- لا يتضمن secret.key عمداً (سرّ الجلسات لا يُنسخ مع البيانات).
- الاستعادة تتحقق من البصمات وسلامة القاعدة قبل أي تغيير، وتحتفظ بالبيانات الحالية في مجلد pre-restore.
"""
import datetime as dt
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import tarfile
import tempfile
from pathlib import Path

FORMAT = 1
PHOTO_RE = re.compile(r"^[0-9a-f]{32}\.jpg$")
ARCHIVE_RE = re.compile(r"^deir-backup-\d{8}T\d{6}Z\.tar\.gz$")
REQUIRED_TABLES = {"users", "lines", "members", "events", "attendance", "audit_log", "settings"}


class BackupError(Exception):
    pass


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _integrity(db_path):
    c = sqlite3.connect(db_path)
    try:
        ok = c.execute("PRAGMA integrity_check").fetchone()[0]
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        events = c.execute("SELECT COUNT(*) FROM events").fetchone()[0] if "events" in tables else -1
        refs = set()
        for sql in ("SELECT photo FROM users", "SELECT photo FROM members", "SELECT value FROM settings WHERE key = 'logo'"):
            try:
                refs |= {r[0] for r in c.execute(sql) if r[0]}
            except sqlite3.Error:
                pass
    finally:
        c.close()
    if ok != "ok":
        raise BackupError("فشل فحص سلامة قاعدة البيانات: " + str(ok))
    if not REQUIRED_TABLES <= tables:
        raise BackupError("القاعدة ناقصة الجداول: " + ", ".join(sorted(REQUIRED_TABLES - tables)))
    if events != 6:
        raise BackupError("عدد المناسبات في النسخة ليس 6")
    return refs


def list_backups(out_dir):
    out_dir = Path(out_dir)
    if not out_dir.exists():
        return []
    return sorted((p for p in out_dir.iterdir() if ARCHIVE_RE.match(p.name)), key=lambda p: p.name)


def make_backup(data_dir, out_dir, keep=None):
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    db_path = data_dir / "deir.db"
    if not db_path.exists():
        raise BackupError("قاعدة البيانات غير موجودة: " + str(db_path))
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    final = out_dir / f"deir-backup-{stamp}.tar.gz"
    part = out_dir / (final.name + ".part")
    with tempfile.TemporaryDirectory(dir=out_dir) as tmp:
        snap = Path(tmp) / "deir.db"
        src = sqlite3.connect(db_path, timeout=60)
        dst = sqlite3.connect(snap)
        try:
            src.backup(dst)  # لقطة متسقة أثناء عمل الخادم
        finally:
            dst.close()
            src.close()
        refs = _integrity(snap)
        uploads = data_dir / "uploads"
        photos = sorted(p for p in uploads.iterdir() if p.is_file() and PHOTO_RE.match(p.name)) if uploads.exists() else []
        have = {p.name for p in photos}
        manifest = {
            "format": FORMAT, "created_utc": stamp, "db_sha256": _sha256(snap),
            "photos": {p.name: _sha256(p) for p in photos},
            "photos_referenced_but_missing": sorted(refs - have),
        }
        with tarfile.open(part, "w:gz") as tf:
            tf.add(snap, arcname="deir.db")
            for p in photos:
                tf.add(p, arcname="uploads/" + p.name)
            data = json.dumps(manifest, ensure_ascii=False, indent=1).encode()
            info = tarfile.TarInfo("manifest.json")
            info.size = len(data)
            info.mtime = int(dt.datetime.now().timestamp())
            tf.addfile(info, io.BytesIO(data))
    os.replace(part, final)
    try:
        final.chmod(0o600)
    except OSError:
        pass
    if keep:
        for old in list_backups(out_dir)[:-keep]:
            old.unlink(missing_ok=True)
    return final, manifest


def verify_archive(archive, workdir):
    """يفك الأرشيف بأمان إلى workdir ويتحقق من كل شيء. يعيد manifest."""
    archive, workdir = Path(archive), Path(workdir)
    if not archive.exists():
        raise BackupError("ملف النسخة غير موجود")
    (workdir / "uploads").mkdir(parents=True, exist_ok=True)
    total = 0
    with tarfile.open(archive, "r:gz") as tf:
        for m in tf.getmembers():
            name = m.name
            if not m.isreg():
                raise BackupError("عنصر غير مسموح في الأرشيف: " + name)
            ok = name in ("deir.db", "manifest.json") or (name.startswith("uploads/") and PHOTO_RE.match(name[8:]))
            if not ok:
                raise BackupError("اسم غير مسموح في الأرشيف: " + name)
            total += m.size
            if total > 20 * 1024**3:
                raise BackupError("حجم الأرشيف غير معقول")
            with tf.extractfile(m) as src, open(workdir / name, "wb") as dst:
                shutil.copyfileobj(src, dst)
    mpath = workdir / "manifest.json"
    if not mpath.exists() or not (workdir / "deir.db").exists():
        raise BackupError("الأرشيف ناقص (deir.db أو manifest.json)")
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    if manifest.get("format") != FORMAT:
        raise BackupError("إصدار صيغة النسخة غير مدعوم")
    if _sha256(workdir / "deir.db") != manifest["db_sha256"]:
        raise BackupError("بصمة قاعدة البيانات غير مطابقة — الأرشيف تالف")
    files = {p.name for p in (workdir / "uploads").iterdir()}
    if files != set(manifest["photos"]):
        raise BackupError("قائمة الصور لا تطابق الـ manifest")
    for n, h in manifest["photos"].items():
        if _sha256(workdir / "uploads" / n) != h:
            raise BackupError("صورة تالفة: " + n)
    _integrity(workdir / "deir.db")
    return manifest


def restore_backup(archive, data_dir):
    """يستعيد النسخة إلى data_dir. يجب أن يكون الخادم متوقفاً (يتحقق المستدعي من القفل)."""
    data_dir = Path(data_dir)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    work = data_dir / f".restore-{stamp}"
    work.mkdir(parents=True)
    try:
        manifest = verify_archive(archive, work)
        prev = data_dir / f"pre-restore-{stamp}"
        prev.mkdir()
        for n in ("deir.db", "deir.db-wal", "deir.db-shm"):
            if (data_dir / n).exists():
                shutil.move(str(data_dir / n), prev / n)
        if (data_dir / "uploads").exists():
            shutil.move(str(data_dir / "uploads"), prev / "uploads")
        shutil.move(str(work / "deir.db"), data_dir / "deir.db")
        shutil.move(str(work / "uploads"), data_dir / "uploads")
        return manifest, prev
    finally:
        shutil.rmtree(work, ignore_errors=True)
