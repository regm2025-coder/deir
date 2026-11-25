"""يشغّل التطبيق مع تأخير صناعي لكل استعلام PostgreSQL ولكل اتصال جديد، لمحاكاة Neon البعيد في اختبارات الأداء.
DEIR_PERF_RTT_MS=40 DEIR_PG_SHIM=1 DATABASE_URL=... DEIR_PORT=8090 python3 tests/perf/serve_rtt.py"""
import os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, ROOT)
import app as A, database as DB
RTT = float(os.environ.get("DEIR_PERF_RTT_MS", "0")) / 1000
if DB.BACKEND == "postgres" and RTT:
    oe = DB._PgConn.execute
    def ex(self, sql, params=()): time.sleep(RTT); return oe(self, sql, params)
    DB._PgConn.execute = ex
    oi = DB._PgConn._open
    def op(self): time.sleep(RTT * 4); return oi(self)
    DB._PgConn._open = op
A.init_db()
A.app.run(host="127.0.0.1", port=int(os.environ.get("DEIR_PORT", "8090")), threaded=True, use_reloader=False)
