import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"
# عامل واحد عمداً: SQLite بكاتب واحد، وحدود المحاولات والنسخ الاحتياطي في الذاكرة.
# الأداء كافٍ لمئات المشرفين بفضل الخيوط.
workers = 1
threads = int(os.environ.get("DEIR_THREADS", "8"))
timeout = 60
graceful_timeout = 30
accesslog = "-"
errorlog = "-"
forwarded_allow_ips = "*"   # الخادم خلف وكيل المنصة (HTTPS ينتهي عنده)
