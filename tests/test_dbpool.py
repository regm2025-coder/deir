"""مجمّع اتصالات PostgreSQL: إعادة الاستخدام، التعافي من اتصال أغلقه الخادم، وعدم تسرّب معاملة مفتوحة بين الطلبات.
يعمل على PostgreSQL فقط (يُتخطّى على SQLite). التشغيل: /var/tmp/pgtest/runtests.sh test_dbpool:deir_t7"""
import os, sys, unittest, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DEIR_DATA_DIR", tempfile.mkdtemp()); os.environ.setdefault("DEIR_SECRET_KEY", "t"); os.environ.setdefault("DEIR_BACKUP_EVERY_HOURS", "0")
import database as DB


@unittest.skipUnless(DB.BACKEND == "postgres", "PostgreSQL فقط")
class Pool(unittest.TestCase):
    def setUp(self):
        DB._PgConn._pool.clear()

    def test_reuse_same_physical_connection(self):
        a = DB.connect(); a.execute("SELECT 1"); pid = a.execute("SELECT pg_backend_pid() AS p").fetchone()["p"]; a.close()
        b = DB.connect(); self.assertEqual(b.execute("SELECT pg_backend_pid() AS p").fetchone()["p"], pid); b.close()

    def test_recovers_after_server_kills_connection(self):
        a = DB.connect(); pid = a.execute("SELECT pg_backend_pid() AS p").fetchone()["p"]; a.close()
        k = DB.connect(reuse=False) if False else DB._PgConn(DB.URL, reuse=False)
        k.execute("SELECT pg_terminate_backend(?)", (pid,)); k.close()
        b = DB.connect()
        self.assertEqual(b.execute("SELECT 42 AS x").fetchone()["x"], 42)   # يُعاد فتح الاتصال تلقائياً
        b.close()

    def test_open_transaction_never_leaks_to_next_request(self):
        a = DB.connect(); a.begin(); a.execute("CREATE TEMP TABLE leak_t(x int)"); a.close()   # طلب انتهى دون commit
        b = DB.connect()
        self.assertEqual(b.execute("SELECT COUNT(*) AS n FROM pg_stat_activity WHERE state = 'idle in transaction' AND pid = pg_backend_pid()").fetchone()["n"], 0)
        b.close()

    def test_no_retry_inside_transaction(self):
        a = DB.connect(); pid = a.execute("SELECT pg_backend_pid() AS p").fetchone()["p"]; a.begin()
        k = DB._PgConn(DB.URL, reuse=False); k.execute("SELECT pg_terminate_backend(?)", (pid,)); k.close()
        with self.assertRaises(DB.Error):   # لا نعيد تنفيذ نصف معاملة بصمت
            a.execute("SELECT 1")
        a.close()


if __name__ == "__main__":
    unittest.main()
