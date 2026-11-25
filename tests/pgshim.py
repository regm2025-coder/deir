"""مهيّئ اختبار فقط: يتصل بـ PostgreSQL عبر libpq باستخدام ctypes عندما لا تتوفر حزمة psycopg.

لا يُستخدم في الإنتاج (الإنتاج يستخدم psycopg). يُفعَّل بالمتغير DEIR_PG_SHIM=1.
يعيد صفوفاً كمجموعات (tuples) مثل psycopg، ويرفع Error له sqlstate وconstraint مثل psycopg.
"""
import ctypes
import re

_lib = ctypes.CDLL("libpq.so.5")
_c = ctypes
_lib.PQconnectdb.restype = _c.c_void_p
_lib.PQconnectdb.argtypes = [_c.c_char_p]
_lib.PQstatus.argtypes = [_c.c_void_p]
_lib.PQerrorMessage.restype = _c.c_char_p
_lib.PQerrorMessage.argtypes = [_c.c_void_p]
_lib.PQexec.restype = _c.c_void_p
_lib.PQexec.argtypes = [_c.c_void_p, _c.c_char_p]
_lib.PQexecParams.restype = _c.c_void_p
_lib.PQexecParams.argtypes = [_c.c_void_p, _c.c_char_p, _c.c_int, _c.c_void_p, _c.POINTER(_c.c_char_p),
                              _c.POINTER(_c.c_int), _c.POINTER(_c.c_int), _c.c_int]
_lib.PQresultStatus.argtypes = [_c.c_void_p]
_lib.PQresultErrorField.restype = _c.c_char_p
_lib.PQresultErrorField.argtypes = [_c.c_void_p, _c.c_int]
_lib.PQntuples.argtypes = [_c.c_void_p]
_lib.PQnfields.argtypes = [_c.c_void_p]
_lib.PQfname.restype = _c.c_char_p
_lib.PQfname.argtypes = [_c.c_void_p, _c.c_int]
_lib.PQftype.argtypes = [_c.c_void_p, _c.c_int]
_lib.PQgetvalue.restype = _c.c_void_p
_lib.PQgetvalue.argtypes = [_c.c_void_p, _c.c_int, _c.c_int]
_lib.PQgetlength.argtypes = [_c.c_void_p, _c.c_int, _c.c_int]
_lib.PQgetisnull.argtypes = [_c.c_void_p, _c.c_int, _c.c_int]
_lib.PQcmdTuples.restype = _c.c_char_p
_lib.PQcmdTuples.argtypes = [_c.c_void_p]
_lib.PQclear.argtypes = [_c.c_void_p]
_lib.PQfinish.argtypes = [_c.c_void_p]

COMMAND_OK, TUPLES_OK, EMPTY = 1, 2, 0
_INT_OIDS, _FLOAT_OIDS, BYTEA, BOOL = {20, 21, 23, 26}, {700, 701, 1700}, 17, 16


class _Col:
    def __init__(self, name):
        self.name = name


class Error(Exception):
    def __init__(self, message, sqlstate=None, constraint=None):
        super().__init__(message)
        self.sqlstate, self.constraint = sqlstate, constraint


class _Cursor:
    def __init__(self, rows, names, rowcount):
        self._rows, self.rowcount = rows, rowcount
        self.description = [_Col(n) for n in names] if names is not None else None

    def fetchall(self):
        return self._rows


def _param(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return b"true" if v else b"false"
    if isinstance(v, (bytes, bytearray, memoryview)):
        return b"\\x" + bytes(v).hex().encode()
    return str(v).encode("utf-8")


def _convert(oid, raw):
    if oid in _INT_OIDS:
        return int(raw)
    if oid in _FLOAT_OIDS:
        return float(raw)
    if oid == BOOL:
        return raw == b"t"
    if oid == BYTEA:
        return bytes.fromhex(raw[2:].decode())
    return raw.decode("utf-8")


class Connection:
    def __init__(self, url):
        self._p = _lib.PQconnectdb(url.encode())
        if _lib.PQstatus(self._p) != 0:
            msg = (_lib.PQerrorMessage(self._p) or b"").decode(errors="replace")
            _lib.PQfinish(self._p)
            self._p = None
            raise Error(msg, None)

    def execute(self, sql, params=None):
        q = sql.encode("utf-8")
        if params is None:
            res = _lib.PQexec(self._p, q)
        else:
            n = [0]

            def sub(m):
                if m.group(0) == "%%":
                    return "%"
                n[0] += 1
                return f"${n[0]}"

            q = re.sub(r"%%|%s", sub, sql).encode("utf-8")
            vals = [_param(v) for v in params]
            arr = (_c.c_char_p * len(vals))(*vals)
            res = _lib.PQexecParams(self._p, q, len(vals), None, arr, None, None, 0)
        try:
            st = _lib.PQresultStatus(res)
            if st not in (COMMAND_OK, TUPLES_OK, EMPTY):
                f = lambda code: (_lib.PQresultErrorField(res, ord(code)) or b"").decode("utf-8", "replace")  # noqa: E731
                msg = f("M")
                if not msg:   # لا حقول خطأ من الخادم = غالباً انقطع الاتصال نفسه: نأخذ رسالة libpq (مثل psycopg.OperationalError)
                    _lib.PQerrorMessage.restype = _c.c_char_p
                    msg = (_lib.PQerrorMessage(self._p) or b"").decode("utf-8", "replace").strip() or "query failed"
                raise Error(msg, f("C") or None, f("n") or None)
            if st != TUPLES_OK:
                tup = _lib.PQcmdTuples(res)
                return _Cursor([], None, int(tup) if tup else -1)
            nf, nt = _lib.PQnfields(res), _lib.PQntuples(res)
            names = [_lib.PQfname(res, i).decode() for i in range(nf)]
            oids = [_lib.PQftype(res, i) for i in range(nf)]
            rows = []
            for r in range(nt):
                row = []
                for i in range(nf):
                    if _lib.PQgetisnull(res, r, i):
                        row.append(None)
                    else:
                        raw = _c.string_at(_lib.PQgetvalue(res, r, i), _lib.PQgetlength(res, r, i))
                        row.append(_convert(oids[i], raw))
                rows.append(tuple(row))
            return _Cursor(rows, names, nt)
        finally:
            _lib.PQclear(res)

    def close(self):
        if self._p:
            _lib.PQfinish(self._p)
            self._p = None


def connect(url):
    return Connection(url)
