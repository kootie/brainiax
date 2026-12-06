#!/usr/bin/env python3
"""Brainiax server: static files + account/login API (stdlib only).

Run:  python3 server.py [--port 8000]
Admin: python3 server.py create-admin "Name" 0712345678
"""
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from datetime import date, timedelta
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("BRAINIAX_DB", ROOT / "brainiax.db"))
STATIC = {"/": "index.html", "/index.html": "index.html", "/brainiax-ai.html": "brainiax-ai.html",
          "/brainiax.jpeg": "brainiax.jpeg"}
TYPES = {".html": "text/html; charset=utf-8", ".jpeg": "image/jpeg"}
MEDIA = Path(os.environ.get("BRAINIAX_MEDIA", ROOT / "media"))
MAX_VIDEO = 300 * 1024 * 1024
ROLES = {"viewer", "filmmaker", "advertiser", "crowdfunder"}
SESSION_COOKIE = "brainiax_session"
SESSION_TTL = 60 * 60 * 24 * 14
MAX_FAILS, LOCK_SECONDS = 5, 300
db_lock = threading.RLock()


def connect():
    con = sqlite3.connect(DB_PATH, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY, phone TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
            role TEXT NOT NULL, pw_salt BLOB NOT NULL, pw_hash BLOB NOT NULL,
            failed INTEGER NOT NULL DEFAULT 0, locked_until REAL NOT NULL DEFAULT 0,
            created_at REAL NOT NULL, suspended INTEGER NOT NULL DEFAULT 0,
            sub_until REAL NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
            kind TEXT NOT NULL, plan TEXT, target TEXT, amount INTEGER NOT NULL,
            ref TEXT UNIQUE NOT NULL, payer_phone TEXT, mpesa_code TEXT UNIQUE,
            status TEXT NOT NULL DEFAULT 'PENDING', created_at REAL NOT NULL,
            reviewed_by INTEGER, reviewed_at REAL);
        CREATE TABLE IF NOT EXISTS films (
            id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), title TEXT NOT NULL,
            genre TEXT NOT NULL, synopsis TEXT NOT NULL, release_date TEXT, status TEXT NOT NULL DEFAULT 'PENDING',
            created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS campaigns (
            id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), title TEXT NOT NULL,
            budget INTEGER NOT NULL, investor_pct INTEGER NOT NULL, synopsis TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'PENDING', created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS interests (
            id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), campaign TEXT NOT NULL,
            amount INTEGER NOT NULL, created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS audit (
            id INTEGER PRIMARY KEY, admin_id INTEGER, action TEXT NOT NULL, detail TEXT, at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
            expires_at REAL NOT NULL);
    """)
    con.executescript("""
        CREATE TABLE IF NOT EXISTS views (
            id INTEGER PRIMARY KEY, film_id INTEGER NOT NULL, user_id INTEGER NOT NULL, at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS ad_schedules (
            id INTEGER PRIMARY KEY, payment_id INTEGER UNIQUE NOT NULL REFERENCES payments(id),
            start TEXT NOT NULL, "end" TEXT NOT NULL, creative TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS impressions (
            id INTEGER PRIMARY KEY, schedule_id INTEGER NOT NULL, film_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL, at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS payouts (
            id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), amount INTEGER NOT NULL,
            phone TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'REQUESTED', mpesa_code TEXT,
            created_at REAL NOT NULL, reviewed_at REAL);
        CREATE TABLE IF NOT EXISTS milestones (
            id INTEGER PRIMARY KEY, campaign_id INTEGER NOT NULL REFERENCES campaigns(id), title TEXT NOT NULL,
            pct INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'PENDING', evidence TEXT, amount INTEGER NOT NULL DEFAULT 0,
            created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS resets (
            id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), requested_at REAL NOT NULL,
            code_hash TEXT, expires_at REAL NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0, done INTEGER NOT NULL DEFAULT 0);
    """)
    migrate = {"users": [("suspended", "INTEGER NOT NULL DEFAULT 0"), ("sub_until", "REAL NOT NULL DEFAULT 0")],
               "films": [("video_path", "TEXT"), ("video_status", "TEXT NOT NULL DEFAULT 'NONE'"), ("rating", "TEXT"),
                         ("kfcb_ref", "TEXT"), ("checklist", "TEXT")],
               "payments": [("campaign_id", "INTEGER"), ("terms_version", "TEXT"), ("refund_requested", "INTEGER NOT NULL DEFAULT 0")]}
    for table, columns in migrate.items():
        have = {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}
        for col, decl in columns:
            if col not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
    con.commit()
    return con


DB = connect()

TILL_NUMBER = "555555"  # placeholder Buy Goods till; change in Platform settings
DEFAULT_SETTINGS = {"till": TILL_NUMBER, "daily": 20, "monthly": 300, "creator_monthly": 300,
                    "sub_share": 50, "ad_share": 70, "refund": "Refund to original M-Pesa source"}
AD_SLOTS = {"The Long Way Home pre-roll": 2000, "Milele mid-roll": 450, "Saltwater pre-roll": 1500}
PLAN_DAYS = {"daily": 1, "monthly": 30}
RATINGS = ("GE", "PG", "13", "16", "18")
COMPLIANCE_ITEMS = {
    "rating": "I have classified this film and will obtain KFCB classification before public release",
    "rights": "I own, or hold written licences for, all rights in this film",
    "music": "All music and footage are licensed or original",
    "releases": "I hold signed releases from cast, crew and locations",
    "content": "The film contains no hate speech, incitement or unlawfully explicit content",
}
MIN_PAYOUT = 100
MIN_INVESTMENT = 500
TERMS_VERSION = "draft-1"
INVESTMENT_TERMS = (
    "DRAFT TERMS - NOT LEGAL ADVICE. These terms must be reviewed by a qualified Kenyan advocate (including any "
    "Capital Markets Authority requirements) before real investor money is accepted.\n"
    "1. Nature: you contribute funds toward a film project's investor pool and, in return, may share in the film's "
    "eligible net revenue recorded on Brainiax, pro rata to your contribution, up to the campaign's investor percentage.\n"
    "2. No guarantee: returns are not guaranteed and you may lose all of the money you contribute.\n"
    "3. Escrow: contributions are held by Brainiax and released to the filmmaker only as milestones are submitted and "
    "approved by a Brainiax administrator.\n"
    "4. Refunds: you may request a refund while no milestone has been released for the campaign; approved refunds are "
    "returned to your original M-Pesa number under the platform refund policy.\n"
    "5. Payment: contributions are paid to the Brainiax till and count only after an administrator confirms your M-Pesa code.\n"
    "6. Governing law: the laws of Kenya.")
REFUND_POLICIES = {"Refund to original M-Pesa source", "Platform credit (configurable)"}


def get_settings():
    with db_lock:
        rows = DB.execute("SELECT key,value FROM settings").fetchall()
    out = dict(DEFAULT_SETTINGS)
    for r in rows:
        if r["key"] in out:
            out[r["key"]] = type(DEFAULT_SETTINGS[r["key"]])(r["value"])
    return out


def audit(admin_id, action, detail=""):
    DB.execute("INSERT INTO audit (admin_id,action,detail,at) VALUES (?,?,?,?)",
               (admin_id, action, detail, time.time()))


def payment_dict(row):
    keys = ("id", "kind", "plan", "target", "amount", "ref", "payer_phone", "mpesa_code", "status", "created_at",
            "campaign_id", "refund_requested")
    d = {k: row[k] for k in keys}
    if "name" in row.keys():
        d["user"] = row["name"]
        d["user_phone"] = row["phone"]
    return d


def hash_password(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)


def normalize_phone(value):
    phone = re.sub(r"[^\d+]", "", str(value or ""))
    if phone.startswith("+254"):
        phone = phone[1:]
    elif phone.startswith("0"):
        phone = "254" + phone[1:]
    return phone if re.fullmatch(r"254[17]\d{8}", phone) else None


def public_user(row):
    return {"name": row["name"], "role": row["role"], "phone": row["phone"],
            "sub_until": row["sub_until"] if row["sub_until"] > time.time() else 0}


def create_user(name, role, phone, password):
    salt = secrets.token_bytes(16)
    with db_lock, DB:
        DB.execute("INSERT INTO users (phone,name,role,pw_salt,pw_hash,created_at) VALUES (?,?,?,?,?,?)",
                   (phone, name, role, salt, hash_password(password, salt), time.time()))


def new_session(user_id):
    token = secrets.token_urlsafe(32)
    with db_lock, DB:
        DB.execute("DELETE FROM sessions WHERE expires_at < ?", (time.time(),))
        DB.execute("INSERT INTO sessions VALUES (?,?,?)",
                   (hashlib.sha256(token.encode()).hexdigest(), user_id, time.time() + SESSION_TTL))
    return token


def transcode(fid, src):
    """Re-encode to 720p H.264 MP4 when ffmpeg exists; otherwise serve the original."""
    final = src
    if shutil.which("ffmpeg"):
        out = src.with_name(f"{fid}-web.mp4")
        cmd = ["ffmpeg", "-y", "-i", str(src), "-vf", "scale=-2:'min(720,ih)'", "-c:v", "libx264", "-preset", "veryfast",
               "-crf", "26", "-c:a", "aac", "-movflags", "+faststart", str(out)]
        try:
            if subprocess.run(cmd, capture_output=True, timeout=3600).returncode == 0 and out.is_file():
                src.unlink(missing_ok=True)
                final = out
        except (OSError, subprocess.TimeoutExpired):
            out.unlink(missing_ok=True)
    with db_lock, DB:
        DB.execute("UPDATE films SET video_path=?, video_status='READY' WHERE id=?", (final.name, fid))


class Handler(BaseHTTPRequestHandler):
    server_version = "Brainiax"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    def send_response(self, code, message=None):
        self._sent = True
        super().send_response(code, message)

    def send(self, status, body=b"", ctype="application/json", extra=()):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        if self.headers.get("X-Forwarded-Proto") == "https":
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def json(self, status, data, extra=()):
        self.send(status, json.dumps(data).encode(), extra=extra)

    def cookie_header(self, token, max_age):
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        return ("Set-Cookie", f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}{secure}")

    def current_token(self):
        jar = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        return jar[SESSION_COOKIE].value if SESSION_COOKIE in jar else None

    def current_user(self):
        token = self.current_token()
        if not token:
            return None
        with db_lock:
            return DB.execute(
                "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>? AND u.suspended=0",
                (hashlib.sha256(token.encode()).hexdigest(), time.time())).fetchone()

    def read_json(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 10_000:
                return None
            data = json.loads(self.rfile.read(length))
            return data if isinstance(data, dict) else None
        except (ValueError, json.JSONDecodeError):
            return None

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/me":
            user = self.current_user()
            return self.json(200, {"user": public_user(user) if user else None})
        if path == "/api/catalog":
            return self.catalog()
        if path == "/api/terms":
            return self.json(200, {"version": TERMS_VERSION, "text": INVESTMENT_TERMS, "min": MIN_INVESTMENT})
        if path == "/api/compliance":
            return self.json(200, {"items": COMPLIANCE_ITEMS, "ratings": RATINGS})
        if path.startswith("/api/"):
            return self.api("GET", path)
        name = STATIC.get(path)
        if not name:
            return self.send(404, b'{"error":"Not found"}')
        file = ROOT / name
        self.send(200, file.read_bytes(), TYPES[file.suffix])

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        origin = self.headers.get("Origin")
        if origin and origin.split("://", 1)[-1] != self.headers.get("Host"):
            return self.json(403, {"error": "Cross-origin request blocked."})
        if path == "/api/logout":
            token = self.current_token()
            if token:
                with db_lock, DB:
                    DB.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))
            return self.json(200, {"ok": True}, [self.cookie_header("", 0)])
        m = re.fullmatch(r"/api/films/(\d+)/video", path)
        if m:
            user = self.current_user()
            if not user or user["role"] != "filmmaker":
                return self.json(401, {"error": "Sign in with a filmmaker account."})
            return self.upload_video(user, int(m[1]))
        if path in ("/api/password/request", "/api/password/reset"):
            body = self.read_json()
            if body is None:
                return self.json(400, {"error": "Invalid request."})
            return self.password_request(body) if path.endswith("request") else self.password_reset(body)
        if path not in ("/api/signup", "/api/login"):
            return self.api("POST", path)
        body = self.read_json()
        if body is None:
            return self.json(400, {"error": "Invalid request."})
        phone = normalize_phone(body.get("phone"))
        password = body.get("password")
        if not phone:
            return self.json(400, {"error": "Enter a valid Kenyan mobile number, such as 0712 345 678."})
        if not isinstance(password, str) or not 8 <= len(password) <= 128:
            return self.json(400, {"error": "Password must be 8 to 128 characters."})
        return self.signup(body, phone, password) if path == "/api/signup" else self.login(body, phone, password)

    def api(self, method, path):
        user = self.current_user()
        if path == "/api/settings" and method == "GET":
            cfg = get_settings()
            return self.json(200, {k: cfg[k] for k in ("till", "daily", "monthly", "creator_monthly")} | {"ad_slots": AD_SLOTS})
        if not user:
            return self.json(401, {"error": "Sign in required."})
        m = re.fullmatch(r"/api/films/(\d+)/(stream|ad)", path)
        if m and method == "GET":
            return self.stream(user, int(m[1])) if m[2] == "stream" else self.serve_ad(user, int(m[1]))
        body = self.read_json() if method == "POST" and int(self.headers.get("Content-Length", 0) or 0) else {}
        if body is None:
            return self.json(400, {"error": "Invalid request."})
        if path == "/api/dashboard" and method == "GET":
            return self.dashboard(user)
        if method == "POST" and path in ("/api/films", "/api/campaigns", "/api/interests"):
            return self.create_item(user, path.rsplit("/", 1)[1], body)
        if method == "POST":
            for pattern, handler in ((r"/api/ads/(\d+)/schedule", self.schedule_ad), (r"/api/campaigns/(\d+)/milestones", self.add_milestone),
                                     (r"/api/milestones/(\d+)/submit", self.submit_milestone)):
                m = re.fullmatch(pattern, path)
                if m:
                    return handler(user, int(m[1]), body)
            m = re.fullmatch(r"/api/payments/(\d+)/refund", path)
            if m:
                return self.request_refund(user, int(m[1]))
            if path == "/api/payouts":
                return self.request_payout(user, body)
        if path == "/api/payments" and method == "GET":
            with db_lock:
                rows = DB.execute("SELECT * FROM payments WHERE user_id=? ORDER BY id DESC", (user["id"],)).fetchall()
            return self.json(200, {"payments": [payment_dict(r) for r in rows]})
        if path == "/api/payments" and method == "POST":
            return self.create_payment(user, body)
        m = re.fullmatch(r"/api/payments/(\d+)/code", path)
        if m and method == "POST":
            return self.submit_code(user, int(m[1]), body)
        if path.startswith("/api/admin/"):
            if user["role"] != "admin":
                return self.json(403, {"error": "Administrator access required."})
            return self.admin_api(user, method, path, body)
        return self.json(404, {"error": "Not found"})

    def dashboard(self, user):
        uid, now = user["id"], time.time()
        with db_lock:
            q = lambda sql: [dict(r) for r in DB.execute(sql, (uid,)).fetchall()]
            data = {"role": user["role"], "sub_until": user["sub_until"] if user["sub_until"] > now else 0,
                    "payments": [payment_dict(r) for r in DB.execute(
                        "SELECT * FROM payments WHERE user_id=? ORDER BY id DESC", (uid,)).fetchall()],
                    "interests": q("SELECT campaign,amount,created_at FROM interests WHERE user_id=? ORDER BY id DESC")}
            data["approved_campaigns"] = [
                {"id": r["id"], "title": r["title"], "detail": f"{r['investor_pct']}% of KES {r['budget']:,} budget"}
                for r in DB.execute("SELECT id,title,budget,investor_pct FROM campaigns WHERE status='APPROVED' ORDER BY id DESC")]
            if user["role"] == "advertiser":
                data["schedules"] = {r["payment_id"]: dict(r) for r in DB.execute(
                    "SELECT s.payment_id,s.start,s.\"end\",s.creative,(SELECT COUNT(*) FROM impressions i WHERE i.schedule_id=s.id) impressions"
                    " FROM ad_schedules s JOIN payments p ON p.id=s.payment_id WHERE p.user_id=?", (uid,))}
            if user["role"] == "filmmaker":
                data["films"] = q("SELECT id,title,genre,status,video_status,rating,created_at,"
                                  "(SELECT COUNT(*) FROM views v WHERE v.film_id=films.id) views FROM films WHERE user_id=? ORDER BY id DESC")
                data["campaigns"] = q("SELECT id,title,budget,investor_pct,status,created_at FROM campaigns WHERE user_id=? ORDER BY id DESC")
                for c in data["campaigns"]:
                    c["raised"] = DB.execute("SELECT COALESCE(SUM(amount),0) t FROM payments WHERE kind='investment' AND status='CONFIRMED'"
                                             " AND campaign_id=?", (c["id"],)).fetchone()["t"]
                    c["milestones"] = [dict(r) for r in DB.execute(
                        "SELECT id,title,pct,status,amount FROM milestones WHERE campaign_id=? ORDER BY id", (c["id"],))]
                data["earnings"] = self.earnings(uid)
                data["payouts"] = q("SELECT id,amount,status,mpesa_code,created_at FROM payouts WHERE user_id=? ORDER BY id DESC")
        return self.json(200, data)

    def create_item(self, user, kind, body):
        text = lambda k, lo, hi: (str(body.get(k) or "").strip() if lo <= len(str(body.get(k) or "").strip()) <= hi else None)
        now = time.time()
        try:
            if kind == "interests":
                amount = int(body.get("amount"))
                campaign = text("campaign", 2, 120)
                if amount < 50 or not campaign:
                    raise ValueError
                sql, args = "INSERT INTO interests (user_id,campaign,amount,created_at) VALUES (?,?,?,?)", (user["id"], campaign, amount, now)
            else:
                if user["role"] != "filmmaker":
                    return self.json(403, {"error": "Only filmmaker accounts can do this."})
                title, synopsis = text("title", 2, 120), text("synopsis", 5, 2000)
                if not title or not synopsis:
                    raise ValueError
                if kind == "films":
                    genre = body.get("genre") if body.get("genre") in ("Drama", "Documentary", "Comedy", "Thriller") else None
                    if not genre:
                        raise ValueError
                    release = str(body.get("release") or "")[:10] or None
                    rating = body.get("rating")
                    checked = body.get("checklist")
                    if rating not in RATINGS or not isinstance(checked, list) or set(checked) != set(COMPLIANCE_ITEMS):
                        return self.json(400, {"error": "Choose a rating and confirm every compliance statement."})
                    kfcb = str(body.get("kfcb_ref") or "").strip()[:60] or None
                    sql, args = ("INSERT INTO films (user_id,title,genre,synopsis,release_date,created_at,rating,kfcb_ref,checklist)"
                                 " VALUES (?,?,?,?,?,?,?,?,?)",
                                 (user["id"], title, genre, synopsis, release, now, rating, kfcb, json.dumps(sorted(checked))))
                else:
                    budget, pct = int(body.get("goal")), int(body.get("investor_pct"))
                    if budget < 1000 or not 1 <= pct <= 40:
                        raise ValueError
                    sql, args = ("INSERT INTO campaigns (user_id,title,budget,investor_pct,synopsis,created_at) VALUES (?,?,?,?,?,?)",
                                 (user["id"], title, budget, pct, synopsis, now))
        except (ValueError, TypeError):
            return self.json(400, {"error": "Please check the details you entered."})
        with db_lock, DB:
            DB.execute(sql, args)
        self.json(201, {"ok": True})

    def create_payment(self, user, body):
        cfg = get_settings()
        kind, plan, target = body.get("kind"), body.get("plan"), body.get("target")
        if kind == "viewer" and plan in PLAN_DAYS:
            amount = cfg["daily"] if plan == "daily" else cfg["monthly"]
        elif kind == "creator" and plan == "monthly":
            if user["role"] != "filmmaker":
                return self.json(403, {"error": "Only filmmaker accounts can buy a filmmaker plan."})
            amount = cfg["creator_monthly"]
        elif kind == "investment":
            return self.create_investment(user, body, cfg)
        elif kind == "ad" and target in AD_SLOTS:
            if user["role"] != "advertiser":
                return self.json(403, {"error": "Only advertiser accounts can book ad slots."})
            plan, amount = None, AD_SLOTS[target]
        else:
            return self.json(400, {"error": "Invalid payment request."})
        payer = normalize_phone(body.get("payer_phone")) or user["phone"]
        ref = "BRX" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
        with db_lock, DB:
            cur = DB.execute("INSERT INTO payments (user_id,kind,plan,target,amount,ref,payer_phone,created_at)"
                             " VALUES (?,?,?,?,?,?,?,?)", (user["id"], kind, plan, target, amount, ref, payer, time.time()))
            row = DB.execute("SELECT * FROM payments WHERE id=?", (cur.lastrowid,)).fetchone()
        self.json(201, {"payment": payment_dict(row), "till": cfg["till"]})

    def create_investment(self, user, body, cfg):
        if user["role"] != "crowdfunder":
            return self.json(403, {"error": "Only investor accounts can invest."})
        if body.get("accept_terms") != TERMS_VERSION:
            return self.json(400, {"error": "You must read and accept the investment terms."})
        try:
            amount, cid = int(body.get("amount")), int(body.get("campaign_id"))
        except (TypeError, ValueError):
            return self.json(400, {"error": "Invalid investment request."})
        with db_lock, DB:
            camp = DB.execute("SELECT * FROM campaigns WHERE id=? AND status='APPROVED'", (cid,)).fetchone()
            if not camp or amount < MIN_INVESTMENT:
                return self.json(400, {"error": f"Choose an approved campaign and invest at least KES {MIN_INVESTMENT}."})
            raised = DB.execute("SELECT COALESCE(SUM(amount),0) t FROM payments WHERE kind='investment' AND campaign_id=?"
                                " AND status IN ('PENDING','SUBMITTED','CONFIRMED')", (cid,)).fetchone()["t"]
            room = camp["budget"] * camp["investor_pct"] // 100 - raised
            if amount > room:
                return self.json(400, {"error": f"Only KES {max(room, 0)} remains in this campaign's investor pool."})
            ref = "BRX" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(6))
            cur = DB.execute("INSERT INTO payments (user_id,kind,target,amount,ref,payer_phone,created_at,campaign_id,terms_version)"
                             " VALUES (?,?,?,?,?,?,?,?,?)", (user["id"], "investment", camp["title"], amount, ref, user["phone"],
                                                              time.time(), cid, TERMS_VERSION))
            row = DB.execute("SELECT * FROM payments WHERE id=?", (cur.lastrowid,)).fetchone()
        self.json(201, {"payment": payment_dict(row), "till": cfg["till"]})

    def submit_code(self, user, pid, body):
        code = str(body.get("code") or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{10}", code):
            return self.json(400, {"error": "Enter the 10-character M-Pesa confirmation code from your SMS."})
        try:
            with db_lock, DB:
                cur = DB.execute("UPDATE payments SET mpesa_code=?, status='SUBMITTED' WHERE id=? AND user_id=?"
                                 " AND status IN ('PENDING','SUBMITTED')", (code, pid, user["id"]))
        except sqlite3.IntegrityError:
            return self.json(409, {"error": "That M-Pesa code has already been used."})
        if not cur.rowcount:
            return self.json(404, {"error": "Payment not found or already reviewed."})
        self.json(200, {"ok": True, "status": "SUBMITTED"})

    def admin_api(self, admin, method, path, body):
        now = time.time()
        if path == "/api/admin/stats" and method == "GET":
            cfg = get_settings()
            with db_lock:
                roles = {r["role"]: r["n"] for r in DB.execute("SELECT role, COUNT(*) n FROM users GROUP BY role")}
                subs = DB.execute("SELECT COUNT(*) n FROM users WHERE sub_until>?", (now,)).fetchone()["n"]
                st = {r["status"]: r["n"] for r in DB.execute("SELECT status, COUNT(*) n FROM payments GROUP BY status")}
                payouts_pending = DB.execute("SELECT COUNT(*) n FROM payouts WHERE status='REQUESTED'").fetchone()["n"]
                review = DB.execute("SELECT (SELECT COUNT(*) FROM films WHERE status='PENDING') f,"
                                    " (SELECT COUNT(*) FROM campaigns WHERE status='PENDING') c").fetchone()
                gross = {r["kind"]: r["t"] for r in DB.execute(
                    "SELECT kind, SUM(amount) t FROM payments WHERE status='CONFIRMED' GROUP BY kind")}
            sub_gross = gross.get("viewer", 0) + gross.get("creator", 0)
            ad_gross = gross.get("ad", 0)
            sub_creator = sub_gross * cfg["sub_share"] // 100
            ad_creator = ad_gross * cfg["ad_share"] // 100
            return self.json(200, {"roles": roles, "active_subscriptions": subs, "payment_status": st, "payouts_pending": payouts_pending, "films_pending": review["f"], "campaigns_pending": review["c"],
                                   "till": cfg["till"],
                                   "subscriptions": {"gross": sub_gross, "creator": sub_creator, "platform": sub_gross - sub_creator, "share": cfg["sub_share"]},
                                   "ads": {"gross": ad_gross, "creator": ad_creator, "platform": ad_gross - ad_creator, "share": cfg["ad_share"]}})
        self._sent = False
        for extra in (self.admin_money, self.admin_resets):
            extra(admin, method, path, body)
            if self._sent:
                return
        if path == "/api/admin/escrow" and method == "GET":
            return self.escrow_report()
        if path == "/api/admin/payments" and method == "GET":
            with db_lock:
                rows = DB.execute("SELECT p.*, u.name, u.phone FROM payments p JOIN users u ON u.id=p.user_id"
                                  " ORDER BY p.id DESC LIMIT 200").fetchall()
            return self.json(200, {"payments": [payment_dict(r) for r in rows]})
        m = re.fullmatch(r"/api/admin/payments/(\d+)/(confirm|reject)", path)
        if m and method == "POST":
            return self.review_payment(admin, int(m[1]), m[2])
        if path == "/api/admin/films" and method == "GET":
            with db_lock:
                rows = DB.execute("SELECT f.id,f.title,f.genre,f.synopsis,f.status,f.created_at,f.rating,f.kfcb_ref,f.checklist,f.video_status,u.name FROM films f"
                                  " JOIN users u ON u.id=f.user_id ORDER BY f.id DESC LIMIT 200").fetchall()
            return self.json(200, {"films": [dict(r) for r in rows]})
        if path == "/api/admin/campaigns" and method == "GET":
            with db_lock:
                rows = DB.execute("SELECT c.id,c.title,c.budget,c.investor_pct,c.synopsis,c.status,c.created_at,u.name"
                                  " FROM campaigns c JOIN users u ON u.id=c.user_id ORDER BY c.id DESC LIMIT 200").fetchall()
                interests = DB.execute("SELECT i.campaign,i.amount,i.created_at,u.name FROM interests i"
                                       " JOIN users u ON u.id=i.user_id ORDER BY i.id DESC LIMIT 200").fetchall()
            return self.json(200, {"campaigns": [dict(r) for r in rows], "interests": [dict(r) for r in interests]})
        m = re.fullmatch(r"/api/admin/(films|campaigns)/(\d+)/(approve|reject)", path)
        if m and method == "POST":
            table, rid, action = m[1], int(m[2]), m[3]
            status = "APPROVED" if action == "approve" else "REJECTED"
            with db_lock, DB:
                if table == "films" and status == "APPROVED" and not DB.execute(
                        "SELECT 1 FROM films WHERE id=? AND video_status='READY'", (rid,)).fetchone():
                    return self.json(409, {"error": "The film's video must be uploaded and processed before approval."})
                cur = DB.execute(f"UPDATE {table} SET status=? WHERE id=? AND status='PENDING'", (status, rid))
                if cur.rowcount:
                    audit(admin["id"], f"{table[:-1]}.{action}", f"{table[:-1]} {rid}")
            return self.json(200 if cur.rowcount else 409, {"ok": bool(cur.rowcount)})
        if path == "/api/admin/users" and method == "GET":
            with db_lock:
                rows = DB.execute("SELECT id,name,phone,role,suspended,sub_until,created_at FROM users ORDER BY id DESC LIMIT 500").fetchall()
            return self.json(200, {"users": [dict(r) | {"sub_active": r["sub_until"] > now} for r in rows]})
        m = re.fullmatch(r"/api/admin/users/(\d+)/(suspend|restore)", path)
        if m and method == "POST":
            uid, action = int(m[1]), m[2]
            if uid == admin["id"]:
                return self.json(400, {"error": "You cannot suspend your own account."})
            with db_lock, DB:
                cur = DB.execute("UPDATE users SET suspended=? WHERE id=?", (1 if action == "suspend" else 0, uid))
                if cur.rowcount and action == "suspend":
                    DB.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
                if cur.rowcount:
                    audit(admin["id"], f"user.{action}", f"user {uid}")
            return self.json(200 if cur.rowcount else 404, {"ok": bool(cur.rowcount)})
        if path == "/api/admin/audit" and method == "GET":
            with db_lock:
                rows = DB.execute("SELECT a.action,a.detail,a.at,u.name FROM audit a LEFT JOIN users u ON u.id=a.admin_id"
                                  " ORDER BY a.id DESC LIMIT 100").fetchall()
            return self.json(200, {"audit": [dict(r) for r in rows]})
        if path == "/api/admin/settings":
            if method == "GET":
                return self.json(200, get_settings())
            return self.save_settings(admin, body)
        return self.json(404, {"error": "Not found"})

    def review_payment(self, admin, pid, action):
        with db_lock, DB:
            p = DB.execute("SELECT * FROM payments WHERE id=?", (pid,)).fetchone()
            if not p:
                return self.json(404, {"error": "Payment not found."})
            if p["status"] != "SUBMITTED":
                return self.json(409, {"error": "Only payments with a submitted M-Pesa code can be reviewed."})
            status = "CONFIRMED" if action == "confirm" else "REJECTED"
            DB.execute("UPDATE payments SET status=?, reviewed_by=?, reviewed_at=? WHERE id=?",
                       (status, admin["id"], time.time(), pid))
            if status == "CONFIRMED" and p["kind"] in ("viewer", "creator"):
                u = DB.execute("SELECT sub_until FROM users WHERE id=?", (p["user_id"],)).fetchone()
                start = max(time.time(), u["sub_until"])
                DB.execute("UPDATE users SET sub_until=? WHERE id=?",
                           (start + PLAN_DAYS[p["plan"]] * 86400, p["user_id"]))
            audit(admin["id"], f"payment.{action}", f"{p['ref']} KES {p['amount']} code {p['mpesa_code']}")
        self.json(200, {"ok": True, "status": status})

    def save_settings(self, admin, body):
        clean = {}
        try:
            for key, lo, hi in (("daily", 10, 20), ("monthly", 1, 100000), ("creator_monthly", 1, 100000),
                                ("sub_share", 0, 100), ("ad_share", 0, 100)):
                if key in body:
                    value = int(body[key])
                    if not lo <= value <= hi:
                        raise ValueError(key)
                    clean[key] = value
        except (ValueError, TypeError) as err:
            return self.json(400, {"error": f"Invalid value for {err}."})
        if "till" in body:
            if not re.fullmatch(r"\d{5,7}", str(body["till"])):
                return self.json(400, {"error": "Till number must be 5 to 7 digits."})
            clean["till"] = str(body["till"])
        if body.get("refund") in REFUND_POLICIES:
            clean["refund"] = body["refund"]
        with db_lock, DB:
            for k, v in clean.items():
                DB.execute("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, str(v)))
            audit(admin["id"], "settings.update", json.dumps(clean))
        self.json(200, get_settings())

    # ---- media -------------------------------------------------------
    def upload_video(self, user, fid):
        with db_lock:
            film = DB.execute("SELECT * FROM films WHERE id=? AND user_id=?", (fid, user["id"])).fetchone()
        if not film or film["status"] == "REJECTED":
            return self.json(404, {"error": "Film not found."})
        length = int(self.headers.get("Content-Length", 0) or 0)
        if not 1024 <= length <= MAX_VIDEO:
            return self.json(413, {"error": "Video must be between 1 KB and 300 MB."})
        MEDIA.mkdir(exist_ok=True)
        tmp = MEDIA / f"{fid}.upload"
        remaining, head = length, b""
        with open(tmp, "wb") as out:
            while remaining:
                chunk = self.rfile.read(min(1 << 20, remaining))
                if not chunk:
                    break
                head = head or chunk[:16]
                out.write(chunk)
                remaining -= len(chunk)
        ext = ".mp4" if head[4:8] == b"ftyp" else ".webm" if head[:4] == b"\x1a\x45\xdf\xa3" else None
        if remaining or not ext:
            tmp.unlink(missing_ok=True)
            return self.json(400, {"error": "Upload an MP4 or WebM video."})
        final = MEDIA / f"{fid}-src{ext}"
        tmp.replace(final)
        with db_lock, DB:
            DB.execute("UPDATE films SET video_path=?, video_status='PROCESSING' WHERE id=?", (final.name, fid))
        threading.Thread(target=transcode, args=(fid, final), daemon=True).start()
        self.json(202, {"ok": True, "status": "PROCESSING"})

    def can_watch(self, user, film):
        if user["role"] == "admin" or film["user_id"] == user["id"]:
            return True
        return film["status"] == "APPROVED" and user["sub_until"] > time.time()

    def stream(self, user, fid):
        with db_lock:
            film = DB.execute("SELECT * FROM films WHERE id=?", (fid,)).fetchone()
        if not film or not film["video_path"] or film["video_status"] != "READY":
            return self.json(404, {"error": "Video not available."})
        if not self.can_watch(user, film):
            return self.json(402, {"error": "An active viewing plan is required to watch."})
        file = MEDIA / film["video_path"]
        if not file.is_file():
            return self.json(404, {"error": "Video not available."})
        size = file.stat().st_size
        start, end = 0, size - 1
        rng = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if rng and (rng[1] or rng[2]):
            if rng[1]:
                start = int(rng[1])
                end = int(rng[2]) if rng[2] else end
            else:
                start = max(0, size - int(rng[2]))
            end = min(end, size - 1)
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
        if start == 0 and user["role"] != "admin" and film["user_id"] != user["id"]:
            with db_lock, DB:
                recent = DB.execute("SELECT 1 FROM views WHERE film_id=? AND user_id=? AND at>?",
                                    (fid, user["id"], time.time() - 3600)).fetchone()
                if not recent:
                    DB.execute("INSERT INTO views (film_id,user_id,at) VALUES (?,?,?)", (fid, user["id"], time.time()))
        partial = bool(rng)
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", "video/webm" if file.suffix == ".webm" else "video/mp4")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        try:
            with open(file, "rb") as fh:
                fh.seek(start)
                left = end - start + 1
                while left:
                    chunk = fh.read(min(1 << 18, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def catalog(self):
        with db_lock:
            rows = DB.execute("SELECT f.id,f.title,f.genre,f.synopsis,f.rating,u.name creator FROM films f"
                              " JOIN users u ON u.id=f.user_id WHERE f.status='APPROVED' AND f.video_status='READY'"
                              " ORDER BY f.id DESC LIMIT 100").fetchall()
        self.json(200, {"films": [dict(r) for r in rows]})

    # ---- advertising -------------------------------------------------
    def schedule_ad(self, user, pid, body):
        try:
            start, end = date.fromisoformat(str(body.get("start"))), date.fromisoformat(str(body.get("end")))
        except ValueError:
            return self.json(400, {"error": "Choose valid start and end dates."})
        creative = str(body.get("creative") or "").strip()
        if start < date.today() or end < start or (end - start).days > 90 or not 5 <= len(creative) <= 200:
            return self.json(400, {"error": "Dates must be today or later, at most 90 days long, with a 5-200 character message."})
        with db_lock, DB:
            pay = DB.execute("SELECT * FROM payments WHERE id=? AND user_id=? AND kind='ad'", (pid, user["id"])).fetchone()
            if not pay or pay["status"] == "REJECTED":
                return self.json(404, {"error": "Booking not found."})
            clash = DB.execute(
                "SELECT 1 FROM ad_schedules s JOIN payments p ON p.id=s.payment_id WHERE p.target=? AND p.id!=?"
                " AND p.status!='REJECTED' AND s.start<=? AND s.\"end\">=?",
                (pay["target"], pid, end.isoformat(), start.isoformat())).fetchone()
            if clash:
                return self.json(409, {"error": "That slot is already booked for some of those dates."})
            DB.execute("INSERT INTO ad_schedules (payment_id,start,\"end\",creative) VALUES (?,?,?,?)"
                       " ON CONFLICT(payment_id) DO UPDATE SET start=excluded.start, \"end\"=excluded.\"end\", creative=excluded.creative",
                       (pid, start.isoformat(), end.isoformat(), creative))
        self.json(200, {"ok": True})

    def serve_ad(self, user, fid):
        today = date.today().isoformat()
        with db_lock, DB:
            film = DB.execute("SELECT * FROM films WHERE id=?", (fid,)).fetchone()
            if not film or not self.can_watch(user, film):
                return self.json(200, {"ad": None})
            row = DB.execute(
                "SELECT s.id, s.creative, u.name, (SELECT COUNT(*) FROM impressions i WHERE i.schedule_id=s.id) n"
                " FROM ad_schedules s JOIN payments p ON p.id=s.payment_id JOIN users u ON u.id=p.user_id"
                " WHERE p.status='CONFIRMED' AND s.start<=? AND s.\"end\">=? ORDER BY n, s.id LIMIT 1", (today, today)).fetchone()
            if not row:
                return self.json(200, {"ad": None})
            if user["role"] != "admin" and film["user_id"] != user["id"]:
                DB.execute("INSERT INTO impressions (schedule_id,film_id,user_id,at) VALUES (?,?,?,?)",
                           (row["id"], fid, user["id"], time.time()))
        self.json(200, {"ad": {"creative": row["creative"], "advertiser": row["name"]}})

    # ---- earnings and payouts ---------------------------------------
    def earnings(self, uid):
        cfg = get_settings()
        gross = {r["kind"]: r["t"] for r in DB.execute(
            "SELECT kind, SUM(amount) t FROM payments WHERE status='CONFIRMED' GROUP BY kind")}
        sub_pool = (gross.get("viewer", 0) + gross.get("creator", 0)) * cfg["sub_share"] // 100
        ad_pool = gross.get("ad", 0) * cfg["ad_share"] // 100
        share = lambda table: (
            DB.execute(f"SELECT COUNT(*) n FROM {table} t JOIN films f ON f.id=t.film_id WHERE f.user_id=?", (uid,)).fetchone()["n"],
            DB.execute(f"SELECT COUNT(*) n FROM {table}").fetchone()["n"])
        mine_v, all_v = share("views")
        mine_i, all_i = share("impressions")
        subs = sub_pool * mine_v // all_v if all_v else 0
        ads = ad_pool * mine_i // all_i if all_i else 0
        taken = DB.execute("SELECT COALESCE(SUM(amount),0) t FROM payouts WHERE user_id=? AND status IN ('REQUESTED','PAID')",
                           (uid,)).fetchone()["t"]
        return {"views": mine_v, "impressions": mine_i, "subscriptions": subs, "ads": ads,
                "total": subs + ads, "paid_out": taken, "available": subs + ads - taken}

    def request_payout(self, user, body):
        if user["role"] != "filmmaker":
            return self.json(403, {"error": "Only filmmaker accounts earn payouts."})
        try:
            amount = int(body.get("amount"))
        except (TypeError, ValueError):
            return self.json(400, {"error": "Enter a payout amount."})
        with db_lock, DB:
            avail = self.earnings(user["id"])["available"]
            if amount < MIN_PAYOUT or amount > avail:
                return self.json(400, {"error": f"Payout must be between KES {MIN_PAYOUT} and your available KES {avail}."})
            DB.execute("INSERT INTO payouts (user_id,amount,phone,created_at) VALUES (?,?,?,?)",
                       (user["id"], amount, user["phone"], time.time()))
        self.json(201, {"ok": True})

    # ---- investment escrow ------------------------------------------
    def add_milestone(self, user, cid, body):
        title, pct = str(body.get("title") or "").strip(), body.get("pct")
        if not 3 <= len(title) <= 120 or not isinstance(pct, int) or not 1 <= pct <= 100:
            return self.json(400, {"error": "Enter a milestone title and a percentage from 1 to 100."})
        with db_lock, DB:
            camp = DB.execute("SELECT * FROM campaigns WHERE id=? AND user_id=? AND status='APPROVED'", (cid, user["id"])).fetchone()
            if not camp:
                return self.json(404, {"error": "Approved campaign not found."})
            used = DB.execute("SELECT COALESCE(SUM(pct),0) t FROM milestones WHERE campaign_id=?", (cid,)).fetchone()["t"]
            if used + pct > 100:
                return self.json(400, {"error": f"Milestones cannot exceed 100% (currently {used}%)."})
            DB.execute("INSERT INTO milestones (campaign_id,title,pct,created_at) VALUES (?,?,?,?)", (cid, title, pct, time.time()))
        self.json(201, {"ok": True})

    def submit_milestone(self, user, mid, body):
        evidence = str(body.get("evidence") or "").strip()
        if not 5 <= len(evidence) <= 500:
            return self.json(400, {"error": "Describe the evidence of completion (5-500 characters)."})
        with db_lock, DB:
            cur = DB.execute("UPDATE milestones SET status='SUBMITTED', evidence=? WHERE id=? AND status='PENDING'"
                             " AND campaign_id IN (SELECT id FROM campaigns WHERE user_id=?)", (evidence, mid, user["id"]))
        self.json(200 if cur.rowcount else 404, {"ok": bool(cur.rowcount)})

    def request_refund(self, user, pid):
        with db_lock, DB:
            p = DB.execute("SELECT * FROM payments WHERE id=? AND user_id=? AND kind='investment' AND status='CONFIRMED'",
                           (pid, user["id"])).fetchone()
            if not p:
                return self.json(404, {"error": "Confirmed investment not found."})
            if DB.execute("SELECT 1 FROM milestones WHERE campaign_id=? AND status='RELEASED'", (p["campaign_id"],)).fetchone():
                return self.json(409, {"error": "Funds have already been released for this campaign, so it is no longer refundable."})
            DB.execute("UPDATE payments SET refund_requested=1 WHERE id=?", (pid,))
        self.json(200, {"ok": True})

    def escrow_report(self):
        with db_lock:
            out = []
            for c in DB.execute("SELECT c.id,c.title,c.budget,c.investor_pct,u.name FROM campaigns c"
                                " JOIN users u ON u.id=c.user_id WHERE c.status='APPROVED' ORDER BY c.id DESC").fetchall():
                invs = [dict(r) for r in DB.execute(
                    "SELECT p.id,p.amount,p.status,p.refund_requested,p.ref,p.mpesa_code,u.name FROM payments p JOIN users u ON u.id=p.user_id"
                    " WHERE p.kind='investment' AND p.campaign_id=? ORDER BY p.id DESC", (c["id"],)).fetchall()]
                ms = [dict(r) for r in DB.execute("SELECT id,title,pct,status,evidence,amount FROM milestones WHERE campaign_id=? ORDER BY id", (c["id"],)).fetchall()]
                out.append({"id": c["id"], "title": c["title"], "filmmaker": c["name"], "target": c["budget"] * c["investor_pct"] // 100,
                            "held": sum(i["amount"] for i in invs if i["status"] == "CONFIRMED"),
                            "released": sum(m["amount"] for m in ms if m["status"] == "RELEASED"),
                            "investments": invs, "milestones": ms})
        self.json(200, {"campaigns": out})

    def admin_money(self, admin, method, path, body):
        m = re.fullmatch(r"/api/admin/milestones/(\d+)/(release|reject)", path)
        if m and method == "POST":
            mid, action = int(m[1]), m[2]
            with db_lock, DB:
                ms = DB.execute("SELECT * FROM milestones WHERE id=? AND status='SUBMITTED'", (mid,)).fetchone()
                if not ms:
                    return self.json(409, {"error": "Only submitted milestones can be reviewed."})
                if action == "reject":
                    DB.execute("UPDATE milestones SET status='PENDING' WHERE id=?", (mid,))
                    audit(admin["id"], "milestone.reject", f"milestone {mid}")
                    return self.json(200, {"ok": True})
                held = DB.execute("SELECT COALESCE(SUM(amount),0) t FROM payments WHERE kind='investment' AND status='CONFIRMED'"
                                  " AND campaign_id=?", (ms["campaign_id"],)).fetchone()["t"]
                done = DB.execute("SELECT COALESCE(SUM(amount),0) t FROM milestones WHERE campaign_id=? AND status='RELEASED'",
                                  (ms["campaign_id"],)).fetchone()["t"]
                amount = max(0, min(held * ms["pct"] // 100, held - done))
                DB.execute("UPDATE milestones SET status='RELEASED', amount=? WHERE id=?", (amount, mid))
                audit(admin["id"], "milestone.release", f"milestone {mid} KES {amount} (send from till to filmmaker)")
            return self.json(200, {"ok": True, "amount": amount})
        m = re.fullmatch(r"/api/admin/investments/(\d+)/refund", path)
        if m and method == "POST":
            with db_lock, DB:
                p = DB.execute("SELECT * FROM payments WHERE id=? AND kind='investment' AND status='CONFIRMED'", (int(m[1]),)).fetchone()
                if not p:
                    return self.json(404, {"error": "Confirmed investment not found."})
                if DB.execute("SELECT 1 FROM milestones WHERE campaign_id=? AND status='RELEASED'", (p["campaign_id"],)).fetchone():
                    return self.json(409, {"error": "Funds were already released for this campaign."})
                DB.execute("UPDATE payments SET status='REFUNDED', refund_requested=0 WHERE id=?", (p["id"],))
                audit(admin["id"], "investment.refund", f"{p['ref']} KES {p['amount']} to {p['payer_phone']}")
            return self.json(200, {"ok": True})
        if path == "/api/admin/payouts" and method == "GET":
            with db_lock:
                rows = DB.execute("SELECT o.*, u.name FROM payouts o JOIN users u ON u.id=o.user_id ORDER BY o.id DESC LIMIT 200").fetchall()
            return self.json(200, {"payouts": [dict(r) for r in rows]})
        m = re.fullmatch(r"/api/admin/payouts/(\d+)/(paid|reject)", path)
        if m and method == "POST":
            status = "PAID" if m[2] == "paid" else "REJECTED"
            body = body or {}
            code = str(body.get("code") or "").strip().upper()
            if status == "PAID" and not re.fullmatch(r"[A-Z0-9]{10}", code):
                return self.json(400, {"error": "Enter the 10-character M-Pesa code of the payout you sent."})
            with db_lock, DB:
                cur = DB.execute("UPDATE payouts SET status=?, mpesa_code=?, reviewed_at=? WHERE id=? AND status='REQUESTED'",
                                 (status, code or None, time.time(), int(m[1])))
                if cur.rowcount:
                    audit(admin["id"], f"payout.{m[2]}", f"payout {m[1]} {code}")
            return self.json(200 if cur.rowcount else 409, {"ok": bool(cur.rowcount)})
        if path == "/api/admin/ads" and method == "GET":
            with db_lock:
                rows = DB.execute(
                    "SELECT p.id,p.target,p.amount,p.status,p.ref,u.name,s.start,s.\"end\",s.creative,"
                    " (SELECT COUNT(*) FROM impressions i WHERE i.schedule_id=s.id) impressions"
                    " FROM payments p JOIN users u ON u.id=p.user_id LEFT JOIN ad_schedules s ON s.payment_id=p.id"
                    " WHERE p.kind='ad' ORDER BY p.id DESC LIMIT 200").fetchall()
            return self.json(200, {"ads": [dict(r) for r in rows]})

    # ---- password reset ---------------------------------------------
    def password_request(self, body):
        phone = normalize_phone(body.get("phone"))
        with db_lock, DB:
            user = DB.execute("SELECT id FROM users WHERE phone=? AND role!='admin'", (phone,)).fetchone() if phone else None
            recent = user and DB.execute("SELECT 1 FROM resets WHERE user_id=? AND done=0 AND requested_at>?",
                                         (user["id"], time.time() - 600)).fetchone()
            if user and not recent:
                DB.execute("INSERT INTO resets (user_id,requested_at) VALUES (?,?)", (user["id"], time.time()))
        self.json(200, {"ok": True, "message": "If that number has an account, an administrator will contact you with a reset code."})

    def password_reset(self, body):
        phone, code, password = normalize_phone(body.get("phone")), str(body.get("code") or ""), body.get("password")
        if not isinstance(password, str) or not 8 <= len(password) <= 128:
            return self.json(400, {"error": "Password must be 8 to 128 characters."})
        bad = {"error": "Invalid or expired reset code."}
        with db_lock, DB:
            row = phone and DB.execute(
                "SELECT r.* FROM resets r JOIN users u ON u.id=r.user_id WHERE u.phone=? AND r.done=0 AND r.code_hash IS NOT NULL"
                " AND r.expires_at>? ORDER BY r.id DESC LIMIT 1", (phone, time.time())).fetchone()
            if not row or row["attempts"] >= 5:
                return self.json(400, bad)
            if not hmac.compare_digest(row["code_hash"], hashlib.sha256(code.encode()).hexdigest()):
                DB.execute("UPDATE resets SET attempts=attempts+1 WHERE id=?", (row["id"],))
                return self.json(400, bad)
            salt = secrets.token_bytes(16)
            DB.execute("UPDATE users SET pw_salt=?, pw_hash=?, failed=0, locked_until=0 WHERE id=?",
                       (salt, hash_password(password, salt), row["user_id"]))
            DB.execute("UPDATE resets SET done=1 WHERE id=?", (row["id"],))
            DB.execute("DELETE FROM sessions WHERE user_id=?", (row["user_id"],))
        self.json(200, {"ok": True})

    def admin_resets(self, admin, method, path, body):
        if path == "/api/admin/resets" and method == "GET":
            with db_lock:
                rows = DB.execute("SELECT r.id,r.requested_at,r.expires_at,u.name,u.phone,(r.code_hash IS NOT NULL) issued FROM resets r"
                                  " JOIN users u ON u.id=r.user_id WHERE r.done=0 ORDER BY r.id DESC LIMIT 50").fetchall()
            return self.json(200, {"resets": [dict(r) for r in rows]})
        m = re.fullmatch(r"/api/admin/resets/(\d+)/issue", path)
        if m and method == "POST":
            code = "".join(secrets.choice("0123456789") for _ in range(8))
            with db_lock, DB:
                cur = DB.execute("UPDATE resets SET code_hash=?, expires_at=?, attempts=0 WHERE id=? AND done=0",
                                 (hashlib.sha256(code.encode()).hexdigest(), time.time() + 1800, int(m[1])))
                if cur.rowcount:
                    audit(admin["id"], "reset.issue", f"reset {m[1]}")
            if not cur.rowcount:
                return self.json(404, {"error": "Request not found."})
            return self.json(200, {"code": code})

    def signup(self, body, phone, password):
        name = str(body.get("name") or "").strip()
        role = body.get("role")
        if not 2 <= len(name) <= 80:
            return self.json(400, {"error": "Enter your name or business name (2-80 characters)."})
        if role not in ROLES:
            return self.json(400, {"error": "Choose a valid account type."})
        try:
            create_user(name, role, phone, password)
        except sqlite3.IntegrityError:
            return self.json(409, {"error": "An account already uses this phone number. Choose Sign in instead."})
        return self.start_session(phone)

    def login(self, body, phone, password):
        with db_lock:
            user = DB.execute("SELECT * FROM users WHERE phone=?", (phone,)).fetchone()
        generic = {"error": "Incorrect phone number, account type, or password."}
        if not user:
            hash_password(password, b"\0" * 16)  # equalise timing
            return self.json(401, generic)
        if user["suspended"]:
            return self.json(403, {"error": "This account is suspended. Contact support."})
        if user["locked_until"] > time.time():
            return self.json(429, {"error": "Too many failed attempts. Try again in a few minutes."})
        ok = hmac.compare_digest(hash_password(password, user["pw_salt"]), user["pw_hash"])
        if ok and body.get("role") == user["role"]:
            with db_lock, DB:
                DB.execute("UPDATE users SET failed=0, locked_until=0 WHERE id=?", (user["id"],))
            return self.start_session(phone)
        if not ok:
            fails = user["failed"] + 1
            lock = time.time() + LOCK_SECONDS if fails >= MAX_FAILS else 0
            with db_lock, DB:
                DB.execute("UPDATE users SET failed=?, locked_until=? WHERE id=?",
                           (0 if lock else fails, lock, user["id"]))
        return self.json(401, generic)

    def start_session(self, phone):
        with db_lock:
            user = DB.execute("SELECT * FROM users WHERE phone=?", (phone,)).fetchone()
        token = new_session(user["id"])
        self.json(200, {"user": public_user(user)}, [self.cookie_header(token, SESSION_TTL)])


def main():
    if len(sys.argv) >= 4 and sys.argv[1] == "create-admin":
        phone = normalize_phone(sys.argv[3])
        if not phone:
            sys.exit("Invalid Kenyan phone number.")
        password = getpass.getpass("Admin password (min 8 chars): ")
        if len(password) < 8:
            sys.exit("Password too short.")
        create_user(sys.argv[2], "admin", phone, password)
        print("Admin created.")
        return
    if len(sys.argv) >= 3 and sys.argv[1] == "reset-password":
        phone = normalize_phone(sys.argv[2])
        password = getpass.getpass("New password (min 8 chars): ")
        if not phone or len(password) < 8:
            sys.exit("Invalid phone number or password too short.")
        salt = secrets.token_bytes(16)
        with db_lock, DB:
            cur = DB.execute("UPDATE users SET pw_salt=?, pw_hash=?, failed=0, locked_until=0 WHERE phone=?",
                             (salt, hash_password(password, salt), phone))
            if cur.rowcount:
                DB.execute("DELETE FROM sessions WHERE user_id=(SELECT id FROM users WHERE phone=?)", (phone,))
        sys.exit("Password updated." if cur.rowcount else "No such account.")
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8000
    host = sys.argv[sys.argv.index("--host") + 1] if "--host" in sys.argv else "127.0.0.1"
    print(f"Brainiax running at http://{host}:{port}")
    ThreadingHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
