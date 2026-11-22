"""خطوة البناء على Vercel: ينسخ static/ إلى public/static (الملفات الثابتة تُخدم من public/**).
لا يحذف شيئاً من الأصل؛ ينسخ فقط."""
import shutil
from pathlib import Path

base = Path(__file__).resolve().parent
src, dst = base / "static", base / "public" / "static"
dst.parent.mkdir(exist_ok=True)
shutil.copytree(src, dst, dirs_exist_ok=True)
print(f"copied {src} -> {dst}")
