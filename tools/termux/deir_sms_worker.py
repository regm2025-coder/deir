#!/usr/bin/env python3
"""عامل SMS لنظام الدير على Termux (مكتبة بايثون القياسية فقط).

يتصل بالخادم دورياً (اتصال صادر فقط)، يسحب الرسائل المعلّقة، ويرسلها عبر SMS Gateway المحلي 127.0.0.1:8080،
ثم يؤكد النتيجة. بيانات دخول البوابة تبقى في ملف الإعداد على الهاتف فقط ولا تُرسل للخادم.

الضمانات: «مرة واحدة على الأكثر».
  - قبل كل إرسال يُكتب في دفتر محلي (journal) أن الرسالة «قيد الإرسال»، وبعده «أُرسلت».
  - عند الإعادة/الانهيار يُسأل الدفتر والبوابة (GET /message/<ref>) قبل أي إرسال؛ لا تُرسل رسالة مرتين.
  - معرّف الرسالة ref يُمرَّر إلى البوابة كـ id فترفض التكرار (409).
  - النتيجة المجهولة لا تُعاد تلقائياً: تُبلَّغ للخادم failed/unknown_outcome لمراجعة المشرف.

الأوامر:  python deir_sms_worker.py [run|once|selftest]
"""
import json
import os
import random
import re
import socket
import sys
import time
import urllib.error
import urllib.request
from base64 import b64encode
from pathlib import Path

VERSION = "1.0"
HOME = Path(os.environ.get("DEIR_SMS_HOME", Path.home() / ".config" / "deir-sms"))
CONF = HOME / "config.env"
JOURNAL = HOME / "journal.jsonl"
NUM_RE = re.compile(r"^\+\d{8,15}$")


def load_config(path=CONF):
    cfg = {}
    if Path(path).exists():
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip().strip('"').strip("'")
    for k in list(cfg):
        cfg[k] = os.environ.get(k, cfg[k])
    return cfg


class Journal:
    """دفتر محلي بأسلوب الإلحاق: آخر سطر لكل معرّف رسالة هو حالته. يُزامَن إلى القرص عند كل كتابة."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.state = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").splitlines():
                try:
                    e = json.loads(line)
                    self.state[e["id"]] = e
                except (ValueError, KeyError):
                    continue
        self.compact()

    def put(self, mid, state, **kw):
        e = {"id": mid, "state": state, "ts": int(time.time()), **kw}
        self.state[mid] = {**self.state.get(mid, {}), **e}
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(self.state[mid], ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def get(self, mid):
        return self.state.get(mid)

    def compact(self, keep_days=14):
        cut = time.time() - keep_days * 86400
        self.state = {k: v for k, v in self.state.items() if v.get("ts", 0) >= cut or v.get("reported") is False}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(v, ensure_ascii=False) + "\n" for v in self.state.values()), encoding="utf-8")
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass


class GatewayDown(Exception):
    """تعذّر الاتصال بالبوابة قبل أي إرسال (رفض اتصال/مهلة اتصال): يثبت أن شيئاً لم يُرسَل."""


class Worker:
    def __init__(self, cfg, journal=None, sleep=time.sleep, log=print):
        self.cfg = cfg
        self.url = cfg["DEIR_URL"].rstrip("/")
        self.token = cfg["DEVICE_TOKEN"]
        self.gw = cfg.get("GATEWAY_URL", "http://127.0.0.1:8080").rstrip("/")
        self.gw_path = cfg.get("GATEWAY_PATH", "/message")
        self.gw_auth = "Basic " + b64encode(f"{cfg.get('GATEWAY_USER', 'sms')}:{cfg['GATEWAY_PASS']}".encode()).decode()
        self.gap = float(cfg.get("SEND_GAP_SECONDS", "8"))
        self.sim = cfg.get("SIM_NUMBER", "")
        self.j = journal or Journal(HOME / "journal.jsonl")
        self.sleep, self.log = sleep, log
        self.gw_auth_failed = False

    # ---------------------------------------------------------- الخادم
    def server(self, method, path, body=None, timeout=25):
        req = urllib.request.Request(self.url + "/api/sms/device/" + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json", "User-Agent": "deir-sms-worker/" + VERSION})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except ValueError:
                return e.code, {}

    # ---------------------------------------------------------- البوابة
    def gateway(self, method, path, body=None, timeout=20):
        req = urllib.request.Request(self.gw + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": self.gw_auth, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
        except urllib.error.URLError as e:
            if isinstance(e.reason, (ConnectionRefusedError, socket.gaierror)) or (isinstance(e.reason, socket.timeout) and "connect" in str(e.reason)):
                raise GatewayDown(str(e.reason))
            raise   # قراءة/مهلة وسط الطلب: نتيجة مجهولة

    def gateway_has(self, ref):
        """هل قبلت البوابة هذا المعرّف سابقاً؟ True/False، أو None إن تعذّر الجزم."""
        try:
            st, _ = self.gateway("GET", f"{self.gw_path}/{ref}", timeout=10)
        except Exception:
            return None
        return True if st == 200 else False if st == 404 else None

    # ---------------------------------------------------------- معالجة رسالة
    def report(self, m, outcome, code=None, error=None):
        """يبلّغ الخادم؛ يبقى في الدفتر «غير مبلَّغ» إن فشل الاتصال ويُعاد لاحقاً. 409 (حجز قديم) يُطوى."""
        mid = str(m["id"])
        self.j.put(mid, self.j.get(mid)["state"] if self.j.get(mid) else outcome, claim_id=m["claim_id"], outcome=outcome, code=code, error=error, reported=False)
        try:
            st, r = self.server("POST", "result", {"id": m["id"], "claim_id": m["claim_id"], "outcome": outcome, "error_code": code, "error": error})
        except Exception as e:
            self.log(f"[تحذير] تعذّر تبليغ النتيجة للرسالة {mid}: {e} — ستُعاد لاحقاً")
            return False
        if st in (200, 404, 409):
            self.j.put(mid, outcome, reported=True)
            return True
        self.log(f"[تحذير] الخادم ردّ {st} على نتيجة الرسالة {mid}")
        return False

    def flush_unreported(self):
        for mid, e in list(self.j.state.items()):
            if e.get("reported") is False and e.get("outcome") and e.get("claim_id"):
                self.report({"id": int(mid), "claim_id": e["claim_id"]}, e["outcome"], e.get("code"), e.get("error"))

    def send_one(self, m):
        mid, ref = str(m["id"]), m["ref"]
        if not NUM_RE.match(m["to"]):
            return self.report(m, "failed", "bad_number", "رقم غير صالح")
        e = self.j.get(mid)
        if e and e.get("claim_id") == m["claim_id"] and e.get("outcome"):   # قرار سابق لم يصل الخادم: أعد تبليغه فقط
            return self.report(m, e["outcome"], e.get("code"), e.get("error"))
        if e and e.get("state") in ("sending", "unknown"):                  # انهيار وسط الإرسال: لا نخمّن
            has = self.gateway_has(ref)
            if has is True:
                self.j.put(mid, "sent", claim_id=m["claim_id"])
                return self.report(m, "sent", None, None)
            if has is None:
                return self.report(m, "failed", "unknown_outcome", "انقطع العامل أثناء الإرسال والبوابة لا تجيب")
            # has is False: ثبت أن البوابة لم تقبلها ⇒ آمن الإرسال الآن
        if e and e.get("state") == "sent" and e.get("outcome") is None:
            return self.report(m, "sent", None, None)
        payload = {"id": ref, "textMessage": {"text": m["text"]}, "phoneNumbers": [m["to"]]}
        if self.sim.isdigit():
            payload["simNumber"] = int(self.sim)
        self.j.put(mid, "sending", claim_id=m["claim_id"], ref=ref)
        try:
            st, raw = self.gateway("POST", self.gw_path, payload)
        except GatewayDown as ex:
            self.j.put(mid, "retry", claim_id=m["claim_id"])
            return self.report(m, "retry", "gateway_down", str(ex)[:120])
        except Exception as ex:                                             # مهلة قراءة/انقطاع وسط الطلب: مجهول
            self.sleep(3)
            has = self.gateway_has(ref)
            if has is True:
                self.j.put(mid, "sent", claim_id=m["claim_id"])
                return self.report(m, "sent")
            if has is False:
                self.j.put(mid, "retry", claim_id=m["claim_id"])
                return self.report(m, "retry", "gateway_timeout_not_accepted", str(ex)[:120])
            self.j.put(mid, "unknown", claim_id=m["claim_id"])
            return self.report(m, "failed", "unknown_outcome", "لا يمكن الجزم بوصول الرسالة للبوابة")
        if st in (200, 201, 202, 409):                                      # 409 = المعرّف مقبول سابقاً
            self.j.put(mid, "sent", claim_id=m["claim_id"])
            return self.report(m, "sent", None, None)
        if st in (401, 403):
            self.gw_auth_failed = True
            self.j.put(mid, "retry", claim_id=m["claim_id"])
            return self.report(m, "retry", "gateway_auth", "بيانات دخول البوابة على الهاتف غير صحيحة")
        if 400 <= st < 500:
            self.j.put(mid, "failed", claim_id=m["claim_id"])
            return self.report(m, "failed", f"gateway_http_{st}", raw[:120].decode("utf-8", "replace"))
        has = self.gateway_has(ref)                                         # 5xx: هل قبلتها قبل الخطأ؟
        if has is True:
            self.j.put(mid, "sent", claim_id=m["claim_id"])
            return self.report(m, "sent")
        if has is False:
            self.j.put(mid, "retry", claim_id=m["claim_id"])
            return self.report(m, "retry", f"gateway_http_{st}", "خطأ مؤقت في البوابة")
        self.j.put(mid, "unknown", claim_id=m["claim_id"])
        return self.report(m, "failed", "unknown_outcome", f"خطأ {st} من البوابة والنتيجة مجهولة")

    # ---------------------------------------------------------- دورة واحدة
    def cycle(self):
        """سحب + إرسال. يعيد (عدد المعالَج، الانتظار المقترح بالثواني)."""
        self.flush_unreported()
        st, r = self.server("POST", "claim", {"max": int(self.cfg.get("BATCH", "5")), "info": f"termux worker {VERSION}"})
        if st == 401:
            raise SystemExit("رمز الجهاز مرفوض (أُلغي أو خاطئ). أنشئ رمزاً جديداً من لوحة الدير وحدّث config.env")
        if st != 200:
            self.log(f"[تحذير] الخادم ردّ {st}")
            return 0, 60
        done = 0
        for i, m in enumerate(r.get("messages", [])):
            if i:
                self.sleep(self.gap + random.uniform(0, self.gap / 2))      # فاصل عشوائي بين الرسائل
            self.send_one(m)
            done += 1
            if self.gw_auth_failed:
                break
        if self.gw_auth_failed:
            self.gw_auth_failed = False
            return done, 600
        return done, max(5, min(int(r.get("poll_after", 600)), 3600))

    def run(self):
        self.log(f"deir-sms-worker {VERSION} يعمل → {self.url}")
        fails = 0
        while True:
            try:
                n, wait = self.cycle()
                fails = 0
            except SystemExit:
                raise
            except Exception as e:
                fails += 1
                wait = min(300, 15 * 2 ** min(fails, 5))
                self.log(f"[تحذير] فشل الاتصال بالخادم ({e}); إعادة بعد {wait}ث")
            self.sleep(wait + random.uniform(0, 2))

    def selftest(self):
        """فحص دون إرسال أي رسالة: الخادم + رمز الجهاز + البوابة المحلية."""
        ok = True
        try:
            st, r = self.server("GET", "ping")
            print("الخادم:", "✓ الرمز صالح، الجهاز «%s»، الإرسال %s" % (r.get("device"), "مفعّل" if r.get("enabled") else "متوقف (فعّله من لوحة الدير)") if st == 200 else f"✗ رد {st}")
            ok &= st == 200
        except Exception as e:
            print("الخادم: ✗", e); ok = False
        try:
            st, _ = self.gateway("GET", "/health")
            print("البوابة:", "✓ تعمل" if st in (200, 204) else f"؟ ردّ {st} على /health (غير حاسم)")
        except Exception as e:
            print("البوابة: ✗ لا تستجيب على", self.gw, "-", e); ok = False
        return ok


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "run"
    cfg = load_config()  # noqa
    missing = [k for k in ("DEIR_URL", "DEVICE_TOKEN", "GATEWAY_PASS") if not cfg.get(k)]
    if missing:
        raise SystemExit(f"ملف الإعداد {CONF} ينقصه: {', '.join(missing)}  (شغّل install.sh)")
    w = Worker(cfg)
    if cmd == "selftest":
        return 0 if w.selftest() else 1
    if cmd == "once":
        print(w.cycle()); return 0
    w.run()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
