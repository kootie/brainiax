import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from datetime import date, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ["BRAINIAX_DB"] = os.path.join(TMP, "test.db")
os.environ["BRAINIAX_MEDIA"] = os.path.join(TMP, "media")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server  # noqa: E402

MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 4096
CHECKS = list(server.COMPLIANCE_ITEMS)


class Client:
    def __init__(self, port):
        self.port, self.cookie = port, None

    def call(self, method, path, body=None, raw=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        h = {"Content-Type": "application/json", **(headers or {})}
        if self.cookie:
            h["Cookie"] = self.cookie
        conn.request(method, path, data, h)
        res = conn.getresponse()
        payload = res.read()
        cookie = res.getheader("Set-Cookie")
        if cookie:
            self.cookie = cookie.split(";")[0] if "=;" not in cookie and "Max-Age=0" not in cookie else None
        try:
            return res.status, json.loads(payload)
        except ValueError:
            return res.status, payload

    def get(self, path, **kw):
        return self.call("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.call("POST", path, body if body is not None else {}, **kw)


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        server.create_user("Boss", "admin", "254700000001", "adminpass1")
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        shutil.rmtree(TMP, ignore_errors=True)

    def user(self, role, name="User"):
        type(self).n += 1
        c = Client(self.port)
        phone = f"2547{10000000 + self.n:08d}"[:12]
        status, _ = c.post("/api/signup", {"name": name, "phone": phone, "password": "password1", "role": role})
        self.assertEqual(status, 200)
        c.phone = phone
        return c

    def admin(self):
        c = Client(self.port)
        self.assertEqual(c.post("/api/login", {"phone": "0700000001", "password": "adminpass1", "role": "admin"})[0], 200)
        return c

    def pay_and_confirm(self, client, admin, body):
        status, res = client.post("/api/payments", body)
        self.assertEqual(status, 201, res)
        pid = res["payment"]["id"]
        code = f"T{pid:09d}"
        self.assertEqual(client.post(f"/api/payments/{pid}/code", {"code": code})[0], 200)
        self.assertEqual(admin.post(f"/api/admin/payments/{pid}/confirm")[0], 200)
        return pid

    def film(self, maker, admin, upload=True):
        body = {"title": "Test Film", "genre": "Drama", "synopsis": "A story.", "rating": "PG", "checklist": CHECKS}
        self.assertEqual(maker.post("/api/films", body)[0], 201)
        films = maker.get("/api/dashboard")[1]["films"]
        fid = films[0]["id"]
        if upload:
            self.assertEqual(maker.call("POST", f"/api/films/{fid}/video", raw=MP4, headers={"Content-Type": "video/mp4"})[0], 202)
            for _ in range(100):
                if maker.get("/api/dashboard")[1]["films"][0]["video_status"] == "READY":
                    break
                threading.Event().wait(0.1)
            self.assertEqual(admin.post(f"/api/admin/films/{fid}/approve")[0], 200)
        return fid

    # ---- auth ---------------------------------------------------------
    def test_auth_and_lockout(self):
        c = self.user("viewer")
        self.assertEqual(c.get("/api/me")[1]["user"]["role"], "viewer")
        c.post("/api/logout")
        self.assertIsNone(c.get("/api/me")[1]["user"])
        for _ in range(5):
            c.post("/api/login", {"phone": c.phone, "password": "wrongwrong", "role": "viewer"})
        self.assertEqual(c.post("/api/login", {"phone": c.phone, "password": "password1", "role": "viewer"})[0], 429)

    def test_admin_cannot_self_signup(self):
        c = Client(self.port)
        self.assertEqual(c.post("/api/signup", {"name": "X Y", "phone": "0711111111", "password": "password1", "role": "admin"})[0], 400)

    # ---- compliance ----------------------------------------------------
    def test_compliance_required(self):
        maker, admin = self.user("filmmaker"), self.admin()
        bad = {"title": "No Checks", "genre": "Drama", "synopsis": "A story.", "rating": "PG", "checklist": CHECKS[:2]}
        self.assertEqual(maker.post("/api/films", bad)[0], 400)
        self.film(maker, admin, upload=False)
        fid = maker.get("/api/dashboard")[1]["films"][0]["id"]
        self.assertEqual(admin.post(f"/api/admin/films/{fid}/approve")[0], 409)  # no video yet

    # ---- video ---------------------------------------------------------
    def test_playback_requires_subscription(self):
        maker, admin, viewer = self.user("filmmaker"), self.admin(), self.user("viewer")
        fid = self.film(maker, admin)
        self.assertEqual(viewer.get(f"/api/films/{fid}/stream")[0], 402)
        self.pay_and_confirm(viewer, admin, {"kind": "viewer", "plan": "daily"})
        status, body = viewer.get(f"/api/films/{fid}/stream", headers={"Range": "bytes=0-99"})
        self.assertEqual((status, len(body)), (206, 100))
        self.assertEqual(Client(self.port).get(f"/api/films/{fid}/stream")[0], 401)
        self.assertEqual(maker.get(f"/api/films/{fid}/stream")[0], 200)

    def test_rejects_non_video_upload(self):
        maker = self.user("filmmaker")
        maker.post("/api/films", {"title": "Bad", "genre": "Drama", "synopsis": "A story.", "rating": "PG", "checklist": CHECKS})
        fid = maker.get("/api/dashboard")[1]["films"][0]["id"]
        self.assertEqual(maker.call("POST", f"/api/films/{fid}/video", raw=b"x" * 4096)[0], 400)

    # ---- earnings and payouts -----------------------------------------
    def test_earnings_and_payout(self):
        maker, admin, viewer = self.user("filmmaker"), self.admin(), self.user("viewer")
        fid = self.film(maker, admin)
        self.pay_and_confirm(viewer, admin, {"kind": "viewer", "plan": "monthly"})
        viewer.get(f"/api/films/{fid}/stream")
        earn = maker.get("/api/dashboard")[1]["earnings"]
        self.assertGreater(earn["subscriptions"], 0)
        self.assertEqual(maker.post("/api/payouts", {"amount": earn["available"] + 1})[0], 400)
        self.assertEqual(maker.post("/api/payouts", {"amount": earn["available"]})[0], 201)
        self.assertEqual(maker.get("/api/dashboard")[1]["earnings"]["available"], 0)
        pid = admin.get("/api/admin/payouts")[1]["payouts"][0]["id"]
        self.assertEqual(admin.post(f"/api/admin/payouts/{pid}/paid", {"code": "bad"})[0], 400)
        self.assertEqual(admin.post(f"/api/admin/payouts/{pid}/paid", {"code": "QWERT12345"})[0], 200)

    # ---- advertising ---------------------------------------------------
    def test_ad_schedule_conflict_and_impressions(self):
        maker, admin, viewer = self.user("filmmaker"), self.admin(), self.user("viewer")
        a1, a2 = self.user("advertiser"), self.user("advertiser")
        slot = "Milele mid-roll"
        start = date.today().isoformat()
        end = (date.today() + timedelta(days=3)).isoformat()
        p1 = self.pay_and_confirm(a1, admin, {"kind": "ad", "target": slot})
        self.assertEqual(a1.post(f"/api/ads/{p1}/schedule", {"start": start, "end": end, "creative": "Buy our soda"})[0], 200)
        p2 = a2.post("/api/payments", {"kind": "ad", "target": slot})[1]["payment"]["id"]
        self.assertEqual(a2.post(f"/api/ads/{p2}/schedule", {"start": start, "end": end, "creative": "Buy our tea"})[0], 409)
        self.assertEqual(a1.post(f"/api/ads/{p1}/schedule", {"start": "2001-01-01", "end": end, "creative": "Buy our soda"})[0], 400)
        fid = self.film(maker, admin)
        self.pay_and_confirm(viewer, admin, {"kind": "viewer", "plan": "daily"})
        self.assertEqual(viewer.get(f"/api/films/{fid}/ad")[1]["ad"]["creative"], "Buy our soda")
        sched = a1.get("/api/dashboard")[1]["schedules"][str(p1)]
        self.assertEqual(sched["impressions"], 1)

    # ---- investment escrow ---------------------------------------------
    def test_escrow_flow(self):
        maker, admin, inv = self.user("filmmaker"), self.admin(), self.user("crowdfunder")
        maker.post("/api/campaigns", {"title": "Camp", "goal": 100000, "investor_pct": 40, "synopsis": "Story here"})
        cid = maker.get("/api/dashboard")[1]["campaigns"][0]["id"]
        self.assertEqual(inv.post("/api/payments", {"kind": "investment", "campaign_id": cid, "amount": 1000, "accept_terms": server.TERMS_VERSION})[0], 400)
        admin.post(f"/api/admin/campaigns/{cid}/approve")
        self.assertEqual(inv.post("/api/payments", {"kind": "investment", "campaign_id": cid, "amount": 1000})[0], 400)  # terms
        self.assertEqual(inv.post("/api/payments", {"kind": "investment", "campaign_id": cid, "amount": 90000, "accept_terms": server.TERMS_VERSION})[0], 400)  # over pool
        body = {"kind": "investment", "campaign_id": cid, "amount": 10000, "accept_terms": server.TERMS_VERSION}
        pid = self.pay_and_confirm(inv, admin, body)
        pid2 = self.pay_and_confirm(inv, admin, {**body, "amount": 5000})
        self.assertEqual(maker.post(f"/api/campaigns/{cid}/milestones", {"title": "Shoot", "pct": 60})[0], 201)
        self.assertEqual(maker.post(f"/api/campaigns/{cid}/milestones", {"title": "Edit", "pct": 50})[0], 400)
        mid = maker.get("/api/dashboard")[1]["campaigns"][0]["milestones"][0]["id"]
        self.assertEqual(admin.post(f"/api/admin/milestones/{mid}/release")[0], 409)  # not submitted
        self.assertEqual(maker.post(f"/api/milestones/{mid}/submit", {"evidence": "Wrapped principal photography"})[0], 200)
        self.assertEqual(inv.post(f"/api/payments/{pid2}/refund")[0], 200)
        self.assertEqual(admin.post(f"/api/admin/investments/{pid2}/refund")[0], 200)
        status, res = admin.post(f"/api/admin/milestones/{mid}/release")
        self.assertEqual((status, res["amount"]), (200, 6000))  # 60% of the remaining 10,000
        report = admin.get("/api/admin/escrow")[1]["campaigns"][0]
        self.assertEqual((report["held"], report["released"]), (10000, 6000))
        self.assertEqual(admin.post(f"/api/admin/investments/{pid}/refund")[0], 409)  # funds released

    # ---- password reset ------------------------------------------------
    def test_password_reset(self):
        c, admin = self.user("viewer"), self.admin()
        c.post("/api/password/request", {"phone": c.phone})
        rid = [r for r in admin.get("/api/admin/resets")[1]["resets"] if r["phone"] == server.normalize_phone(c.phone)][0]["id"]
        code = admin.post(f"/api/admin/resets/{rid}/issue")[1]["code"]
        anon = Client(self.port)
        self.assertEqual(anon.post("/api/password/reset", {"phone": c.phone, "code": "00000000", "password": "newpassword1"})[0], 400)
        self.assertEqual(anon.post("/api/password/reset", {"phone": c.phone, "code": code, "password": "newpassword1"})[0], 200)
        self.assertEqual(anon.post("/api/password/reset", {"phone": c.phone, "code": code, "password": "another1234"})[0], 400)  # single use
        self.assertEqual(anon.post("/api/login", {"phone": c.phone, "password": "newpassword1", "role": "viewer"})[0], 200)

    def test_unknown_phone_reset_is_silent(self):
        self.assertEqual(Client(self.port).post("/api/password/request", {"phone": "0799999999"})[0], 200)

    # ---- misc ----------------------------------------------------------
    def test_till_and_admin_only(self):
        c = self.user("viewer")
        self.assertEqual(c.get("/api/admin/stats")[0], 403)
        self.assertEqual(Client(self.port).get("/api/settings")[1]["till"], "555555")

    def test_duplicate_mpesa_code_rejected(self):
        a, b = self.user("viewer"), self.user("viewer")
        p1 = a.post("/api/payments", {"kind": "viewer", "plan": "daily"})[1]["payment"]["id"]
        p2 = b.post("/api/payments", {"kind": "viewer", "plan": "daily"})[1]["payment"]["id"]
        self.assertEqual(a.post(f"/api/payments/{p1}/code", {"code": "ABCDE12345"})[0], 200)
        self.assertEqual(b.post(f"/api/payments/{p2}/code", {"code": "ABCDE12345"})[0], 409)


if __name__ == "__main__":
    unittest.main()
