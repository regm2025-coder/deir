"""قياس طلبات API: عدد استعلامات قاعدة البيانات (= رحلات شبكة إلى Neon) والزمن لكل نقطة. التشغيل على PostgreSQL المحلي:
DEIR_PG_SHIM=1 DATABASE_URL=postgresql://... python3 tests/perf/bench_api.py [--rtt-ms 25] [--json out.json]
--rtt-ms يضيف تأخيراً صناعياً لكل استعلام (ومرة عند الاتصال) لمحاكاة زمن الرحلة إلى Neon."""
import os, sys, time, json, argparse
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))); sys.path.insert(0, ROOT)
ap = argparse.ArgumentParser(); ap.add_argument("--rtt-ms", type=float, default=0); ap.add_argument("--json"); ap.add_argument("--members", type=int, default=300); a = ap.parse_args()
os.environ.setdefault("DEIR_SECRET_KEY", "bench"); os.environ.setdefault("DEIR_BACKUP_EVERY_HOURS", "0")
import app as A, database as DB
A.init_db()
STAT = {"q": 0, "conn": 0}
RTT = a.rtt_ms / 1000
if DB.BACKEND == "postgres":
    oe, oi = DB._PgConn.execute, DB._PgConn._open
    def ex(self, sql, params=()):
        STAT["q"] += 1
        if RTT: time.sleep(RTT)
        return oe(self, sql, params)
    def op(self):
        STAT["conn"] += 1
        if RTT: time.sleep(RTT * 4)   # مصافحة TLS + مصادقة ≈ عدة رحلات
        return oi(self)
    DB._PgConn.execute = ex; DB._PgConn._open = op
c = A.app.test_client(); cs = c.get("/api/session").json["csrf"]
H = lambda: {"X-CSRF-Token": cs}
if c.get("/api/session").json.get("setup_needed"):
    assert c.post("/api/setup", json={"username": "abbot", "password": "Abbot#Pass1", "full_name": "مشرف الدير"}, headers=H()).status_code == 200
r = c.post("/api/login", json={"phone": "abbot", "password": "Abbot#Pass1"}, headers=H()); cs = r.json["csrf"]
lines = c.get("/api/lines").json["lines"]
if not lines:
    for i in range(1, 4):
        assert c.post("/api/supervisors", json={"phone": f"77110000{i}", "password": "Temp#Pass12", "full_name": f"مشرف {i}", "line_name": f"خط{i}", "region": "م"}, headers=H()).status_code == 201
    lines = c.get("/api/lines").json["lines"]
n0 = c.get("/api/members?per=5").json["total"]
for i in range(n0, a.members):
    r = c.post("/api/members", data={"full_name": f"عضو تجريبي {i}", "region": "الحي", "age": "15", "phone": "771%06d" % (500000 + i), "line_id": str(lines[i % len(lines)]["id"])}, headers=H())
    assert r.status_code == 201, r.json
ev = c.get("/api/events").json["events"]
mid = c.get("/api/members?per=5").json["items"][0]["id"]
EP = [("GET", "/api/session"), ("GET", "/api/stats"), ("GET", "/api/lines"), ("GET", "/api/regions"), ("GET", "/api/events"),
      ("GET", "/api/members?status=active&page=1&per=25"), ("GET", "/api/members?status=all&per=100&page=1"), (f"GET", f"/api/members/{mid}"),
      ("GET", f"/api/cards?ids={mid}"), ("GET", "/api/reports/summary"), ("GET", f"/api/reports/event/{ev[0]['id']}"), ("GET", f"/api/reports/line/{lines[0]['id']}"),
      ("GET", "/api/org"), ("GET", "/api/permissions"), ("GET", "/api/supervisors"), ("GET", "/api/audit?page=1"), ("GET", "/api/wa/announcements")]
res = []
def run(m, u, **kw):
    STAT.update(q=0, conn=0); t = time.perf_counter(); r = c.open(u, method=m, headers=H(), **kw); dt = (time.perf_counter() - t) * 1000
    return r, dt, STAT["q"], STAT["conn"]
for m, u in EP:
    run(m, u)                                  # إحماء
    ts = []; qs = 0
    for _ in range(3):
        r, dt, q, cn = run(m, u); ts.append(dt); qs = q
    res.append({"ep": u.split("?")[0] if "/members/" not in u else "/api/members/<id>", "status": r.status_code, "ms": round(sorted(ts)[1], 1), "queries": qs, "kb": round(len(r.get_data()) / 1024, 1)})
# إضافة عضو
tm = []; tq = 0
for i in range(5):
    r, dt, q, cn = run("POST", "/api/members", data={"full_name": f"عضو قياس {i} الاسم", "region": "الحي", "age": "14", "phone": "772%06d" % (600000 + i), "line_id": str(lines[0]["id"])})
    assert r.status_code == 201, r.get_json(); tm.append(dt); tq = q
res.append({"ep": "POST /api/members (إضافة عضو)", "status": 201, "ms": round(sorted(tm)[2], 1), "queries": tq, "kb": 0})
print(f"backend={DB.BACKEND} rtt={a.rtt_ms}ms members={a.members}")
print(f"{'endpoint':38}{'st':>4}{'queries':>8}{'ms':>9}{'KB':>7}")
for x in res: print(f"{x['ep']:38}{x['status']:>4}{x['queries']:>8}{x['ms']:>9}{x['kb']:>7}")
print("total queries:", sum(x["queries"] for x in res))
if a.json: json.dump(res, open(a.json, "w"), ensure_ascii=False)
