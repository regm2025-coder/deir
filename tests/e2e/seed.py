"""بذور اختبار المتصفح (يُشغَّل من run.py): مشرف دير + مشرفا خطين + 3 أعضاء."""
import os, sys, io, json, sqlite3
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import app as A
from PIL import Image
A.init_db()
c = A.app.test_client(); csrf = c.get("/api/session").json["csrf"]
def post(cl, u, js=None, **kw):
    h = {"X-CSRF-Token": csrf}
    return cl.post(u, json=js, headers=h, **kw) if js is not None else cl.post(u, headers=h, **kw)
assert post(c, "/api/setup", {"username": "abbot", "password": "Abbot#Pass1", "full_name": "مشرف الدير"}).status_code == 200
r = post(c, "/api/login", {"phone": "abbot", "password": "Abbot#Pass1"}); csrf = r.json["csrf"]
for ph, ln in (("771100001", "خط1"), ("771100002", "خط2")):
    assert post(c, "/api/supervisors", {"phone": ph, "password": "Temp#Pass12", "full_name": "مشرف " + ln, "line_name": ln, "region": "م"}).status_code == 201
lines = {l["name"]: l["id"] for l in c.get("/api/lines").json["lines"]}
def png():
    b = io.BytesIO(); Image.new("RGB", (200, 260), (200, 150, 50)).save(b, "PNG"); b.seek(0); return b
for name, ln in (("مينا جرجس", "خط1"), ("بيشوي سمير", "خط1"), ("كيرلس ناجي", "خط2")):
    r = post(c, "/api/members", data={"full_name": name, "region": "الحي", "age": "15", "phone": "77100%04d" % (sum(map(ord, name)) % 10000), "line_id": str(lines[ln]), "photo": (png(), "p.png")}, content_type="multipart/form-data")
    assert r.status_code == 201, r.json
for ph in ("771100001", "771100002"):  # تغيير كلمة المرور المؤقتة
    cl = A.app.test_client(); cs = cl.get("/api/session").json["csrf"]
    r = cl.post("/api/login", json={"phone": ph, "password": "Temp#Pass12"}, headers={"X-CSRF-Token": cs}); cs = r.json["csrf"]
    assert cl.post("/api/password", json={"old_password": "Temp#Pass12", "new_password": "New#Pass123"}, headers={"X-CSRF-Token": cs}).status_code == 200
with A.app.app_context():   # عبر طبقة قاعدة التطبيق نفسها فيعمل على SQLite وPostgreSQL
    rows = [tuple(r) for r in A.db().execute("SELECT member_no, qr_token, full_name, line_id FROM members ORDER BY member_no").fetchall()]
json.dump([{"no": r[0], "qr": f"DEIR1.{r[0]}.{r[1]}", "token": r[1], "name": r[2], "line": r[3]} for r in rows], open(os.environ["DEIR_E2E_OUT"] + "/members.json", "w"), ensure_ascii=False)
print("seeded", len(rows))
