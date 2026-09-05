"""Velocity security core: users, sessions, RBAC, RLS, and the audit chain.

Design (the parts that are deliberate, not incidental):

- **Postgres is the security store** (users / sessions / dataset ownership /
  audit). The data plane stays DuckDB+parquet; nothing here touches it.
- **Row-Level Security is real**: `sessions`, `datasets_meta` and `audit_log`
  carry `FORCE ROW LEVEL SECURITY`, so even the table owner obeys the
  policies. Every request runs inside a transaction that sets
  `app.user_id` / `app.is_admin`, and the policies — not just the
  application code — decide row visibility. A bug in an endpoint cannot leak
  another user's rows.
- **Passwords**: argon2id. **Access tokens**: 15-minute HS256 JWTs carrying
  (sub, sid, role). **Refresh tokens**: opaque 256-bit values, stored
  sha256-hashed, ROTATED on every refresh; presenting a superseded token
  revokes the whole session (stolen-token replay detection).
- **Cookies**: httpOnly + SameSite=Lax (+ Secure outside dev); `Bearer` is
  accepted too so the test suites and API clients work.
- **Audit log is tamper-evident**: each row stores
  sha256(prev_hash | ts | actor | event | detail) — a hash chain anchored at
  'genesis'. /api/auth/audit/verify recomputes the whole chain.
- **Lockout**: 5 straight failures locks the account 10 minutes (in the DB,
  not the browser), and a small per-IP token bucket slows spray attempts.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import jwt as pyjwt
import psycopg2
import psycopg2.extras
import psycopg2.pool
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

# --------------------------------------------------------------- settings ---
DEV = os.environ.get("VELOCITY_DEV") == "1"
DATA_DIR = Path(os.environ.get("VELOCITY_DATA", "./data"))
DB_URL = os.environ.get(
    "VELOCITY_DB_URL", "postgresql://velocity:velocity@db:5432/velocity")
ACCESS_TTL = timedelta(minutes=15)
REFRESH_TTL = timedelta(hours=12)
LOCK_AFTER = 5
LOCK_MINUTES = 10
MIN_PW_LEN = 10

_ph = PasswordHasher()  # argon2id defaults (t=3, m=64MiB, p=4)


def _jwt_secret() -> str:
    env = os.environ.get("VELOCITY_JWT_SECRET")
    if env:
        return env
    f = DATA_DIR / ".jwt_secret"
    try:
        if f.exists():
            return f.read_text().strip()
        s = secrets.token_urlsafe(48)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(s)
        try:
            os.chmod(f, 0o600)
        except OSError:
            pass
        return s
    except OSError:
        # last resort: process-lifetime secret (tokens die on restart)
        return secrets.token_urlsafe(48)


JWT_SECRET = _jwt_secret()

# ------------------------------------------------------------------- pool ---
_pool: "psycopg2.pool.ThreadedConnectionPool | None" = None
_pool_lock = threading.Lock()


def init_db(retries: int = 60) -> None:
    """Connect (waiting for Postgres to come up) and run migrations."""
    global _pool
    last: Exception | None = None
    for _ in range(retries):
        try:
            with _pool_lock:
                _pool = psycopg2.pool.ThreadedConnectionPool(1, 8, DB_URL)
            break
        except psycopg2.OperationalError as e:  # pragma: no cover - startup race
            last = e
            time.sleep(1)
    if _pool is None:
        raise RuntimeError(f"Security store unreachable at {DB_URL!r}: {last}")
    _migrate()
    _bootstrap_admin()


class db:
    """Transaction with the caller's identity applied for RLS.

    with db(user) as cur: cur.execute(...)   # policies see app.user_id/is_admin
    with db() as cur: ...                    # system context (admin-scope)
    """

    def __init__(self, user: "dict | None" = None, system: bool = False,
                 migration: bool = False):
        self.user = user
        self.system = system
        self.migration = migration

    def __enter__(self):
        assert _pool is not None, "init_db() not called"
        self.conn = _pool.getconn()
        self.cur = self.conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        uid = str(self.user["id"]) if self.user else ""
        is_admin = "1" if (self.system or (self.user or {}).get("role") == "admin") else "0"
        self.cur.execute("SET LOCAL app.user_id = %s", (uid,))
        self.cur.execute("SET LOCAL app.is_admin = %s", (is_admin,))
        # CRUCIAL: the connection user (velocity) owns the tables and is a
        # superuser, which BYPASSES RLS even under FORCE. Drop to a plain,
        # non-superuser role for every non-DDL statement so the policies are
        # actually enforced by the database. System/admin scope still sees all
        # rows — via the policies' app.is_admin branch, not a superuser bypass.
        if not self.migration:
            self.cur.execute("SET LOCAL ROLE velocity_app")
        return self.cur

    def __exit__(self, et, ev, tb):
        try:
            if et is None:
                self.conn.commit()
            else:
                self.conn.rollback()
        finally:
            self.cur.close()
            _pool.putconn(self.conn)
        return False


MIGRATIONS = """
CREATE TABLE IF NOT EXISTS users (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    email         text UNIQUE NOT NULL,
    name          text NOT NULL DEFAULT '',
    role          text NOT NULL DEFAULT 'user' CHECK (role IN ('admin','user')),
    pw_hash       text NOT NULL,
    disabled      boolean NOT NULL DEFAULT false,
    must_change   boolean NOT NULL DEFAULT false,
    failed_attempts int NOT NULL DEFAULT 0,
    locked_until  timestamptz,
    last_login    timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS sessions (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id      uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    refresh_hash text NOT NULL,
    ip           text NOT NULL DEFAULT '',
    user_agent   text NOT NULL DEFAULT '',
    created_at   timestamptz NOT NULL DEFAULT now(),
    last_seen    timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL,
    revoked      boolean NOT NULL DEFAULT false
);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS prev_refresh_hash text NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS datasets_meta (
    dsid       text PRIMARY KEY,
    owner_id   uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name       text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS audit_log (
    seq         bigserial PRIMARY KEY,
    ts          timestamptz NOT NULL DEFAULT now(),
    actor_id    uuid,
    actor_email text NOT NULL DEFAULT '',
    event       text NOT NULL,
    detail      jsonb NOT NULL DEFAULT '{}'::jsonb,
    ip          text NOT NULL DEFAULT '',
    user_agent  text NOT NULL DEFAULT '',
    prev_hash   text NOT NULL,
    hash        text NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_event ON audit_log(event);
CREATE INDEX IF NOT EXISTS audit_actor ON audit_log(actor_email);

-- ---------------- Row-Level Security: the DATABASE enforces visibility ----
ALTER TABLE sessions       ENABLE ROW LEVEL SECURITY;
ALTER TABLE sessions       FORCE  ROW LEVEL SECURITY;
ALTER TABLE datasets_meta  ENABLE ROW LEVEL SECURITY;
ALTER TABLE datasets_meta  FORCE  ROW LEVEL SECURITY;
ALTER TABLE audit_log      ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_log      FORCE  ROW LEVEL SECURITY;

DROP POLICY IF EXISTS sessions_rls ON sessions;
CREATE POLICY sessions_rls ON sessions USING (
    current_setting('app.is_admin', true) = '1'
    OR user_id::text = current_setting('app.user_id', true)
) WITH CHECK (true);

DROP POLICY IF EXISTS datasets_rls ON datasets_meta;
CREATE POLICY datasets_rls ON datasets_meta USING (
    current_setting('app.is_admin', true) = '1'
    OR owner_id::text = current_setting('app.user_id', true)
) WITH CHECK (true);

-- audit: append-only for everyone, readable only by admins
DROP POLICY IF EXISTS audit_read ON audit_log;
CREATE POLICY audit_read ON audit_log FOR SELECT USING (
    current_setting('app.is_admin', true) = '1'
);
DROP POLICY IF EXISTS audit_write ON audit_log;
CREATE POLICY audit_write ON audit_log FOR INSERT WITH CHECK (true);
"""


GRANTS = """
DO $$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='velocity_app') THEN
        CREATE ROLE velocity_app NOLOGIN;
    END IF;
END $$;
GRANT USAGE ON SCHEMA public TO velocity_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO velocity_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO velocity_app;
"""


def _migrate() -> None:
    with db(system=True, migration=True) as cur:
        cur.execute(MIGRATIONS)
        cur.execute(GRANTS)


def _bootstrap_admin() -> None:
    email = os.environ.get("VELOCITY_ADMIN_EMAIL",
                           "admin@ddecor.com" if DEV else "")
    with db(system=True) as cur:
        cur.execute("SELECT count(*) AS n FROM users WHERE role='admin' AND NOT disabled")
        if cur.fetchone()["n"] > 0:
            return
        pw = os.environ.get("VELOCITY_ADMIN_PASSWORD",
                            "change-Me!" if DEV else "")
        generated = False
        if not email:
            email = "admin@ddecor.com"
        if not pw:
            pw = secrets.token_urlsafe(12)
            generated = True
        cur.execute(
            "INSERT INTO users(email, name, role, pw_hash, must_change) "
            "VALUES (%s, %s, 'admin', %s, %s) ON CONFLICT (email) DO UPDATE "
            "SET role='admin', disabled=false RETURNING id",
            (email.lower(), "Administrator", _ph.hash(pw), True))
    if generated:  # printed exactly once, never stored in plain text
        print(f"[velocity] BOOTSTRAP ADMIN: {email}  password: {pw}  "
              f"(you must change it on first login)", flush=True)
    audit("user.bootstrap_admin", None, {"email": email})


# ------------------------------------------------------------------ audit ---
_audit_lock = threading.Lock()


def _chain_hash(prev: str, ts: str, actor: str, event: str, detail: str) -> str:
    return hashlib.sha256(f"{prev}|{ts}|{actor}|{event}|{detail}".encode()).hexdigest()


def audit(event: str, user: "dict | None", detail: "dict | None" = None,
          request: "Request | None" = None, actor_email: str = "") -> None:
    """Append one tamper-evident row. Never raises into the caller."""
    try:
        det = json.dumps(detail or {}, default=str, sort_keys=True)
        ip = ua = ""
        if request is not None:
            ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip()
                  or (request.client.host if request.client else ""))
            ua = request.headers.get("user-agent", "")[:300]
        email = (user or {}).get("email") or actor_email
        with _audit_lock, db(system=True) as cur:
            cur.execute("SELECT hash FROM audit_log ORDER BY seq DESC LIMIT 1")
            row = cur.fetchone()
            prev = row["hash"] if row else "genesis"
            ts = datetime.now(timezone.utc).isoformat()
            h = _chain_hash(prev, ts, email, event, det)
            cur.execute(
                "INSERT INTO audit_log(ts, actor_id, actor_email, event, detail,"
                " ip, user_agent, prev_hash, hash) "
                "VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s)",
                (ts, (user or {}).get("id"), email, event, det, ip, ua, prev, h))
    except Exception as e:  # noqa: BLE001 — auditing must never break the request
        print(f"[velocity] audit write failed: {e}", flush=True)


# ------------------------------------------------------------------ tokens ---
def _mint_access(user: dict, sid: str) -> str:
    now = datetime.now(timezone.utc)
    return pyjwt.encode(
        {"sub": str(user["id"]), "email": user["email"], "role": user["role"],
         "sid": sid, "iss": "velocity", "iat": now, "exp": now + ACCESS_TTL},
        JWT_SECRET, algorithm="HS256")


def _hash_refresh(tok: str) -> str:
    return hashlib.sha256(tok.encode()).hexdigest()


def _set_cookies(resp: Response, access: str, refresh: str) -> None:
    secure = not DEV
    resp.set_cookie("velocity_at", access, httponly=True, samesite="lax",
                    secure=secure, path="/", max_age=int(ACCESS_TTL.total_seconds()))
    resp.set_cookie("velocity_rt", refresh, httponly=True, samesite="lax",
                    secure=secure, path="/api/auth",
                    max_age=int(REFRESH_TTL.total_seconds()))


def _clear_cookies(resp: Response) -> None:
    resp.delete_cookie("velocity_at", path="/")
    resp.delete_cookie("velocity_rt", path="/api/auth")


def _new_session(user: dict, request: Request) -> tuple[str, str]:
    refresh = secrets.token_urlsafe(32)
    ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip()
          or (request.client.host if request.client else ""))
    with db(system=True) as cur:
        cur.execute(
            "INSERT INTO sessions(user_id, refresh_hash, ip, user_agent, expires_at) "
            "VALUES (%s,%s,%s,%s,%s) RETURNING id",
            (user["id"], _hash_refresh(refresh), ip,
             request.headers.get("user-agent", "")[:300],
             datetime.now(timezone.utc) + REFRESH_TTL))
        sid = str(cur.fetchone()["id"])
    return sid, refresh


# ------------------------------------------------------- request identity ---
def current_user(request: Request) -> dict:
    """Resolve the caller from the access cookie or a Bearer token. 401 if none."""
    tok = request.cookies.get("velocity_at")
    if not tok:
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            tok = auth[7:].strip()
    if not tok:
        raise HTTPException(401, "Sign in required")
    try:
        claims = pyjwt.decode(tok, JWT_SECRET, algorithms=["HS256"], issuer="velocity")
    except pyjwt.PyJWTError as e:
        raise HTTPException(401, "Session expired — sign in again") from e
    with db(system=True) as cur:
        cur.execute("SELECT id, email, name, role, disabled, must_change "
                    "FROM users WHERE id=%s", (claims["sub"],))
        u = cur.fetchone()
        if u is None or u["disabled"]:
            raise HTTPException(401, "Account is disabled")
        cur.execute("SELECT revoked FROM sessions WHERE id=%s", (claims["sid"],))
        s = cur.fetchone()
        if s is None or s["revoked"]:
            raise HTTPException(401, "Session was signed out")
    u = dict(u)
    u["sid"] = claims["sid"]
    return u


def require_admin(user: dict) -> None:
    if user.get("role") != "admin":
        raise HTTPException(403, "Administrator role required")


# ------------------------------------------------- per-IP login throttle ----
_ip_hits: dict[str, list[float]] = {}
_ip_lock = threading.Lock()


def _ip_throttle(request: Request,
                 limit: int = int(os.environ.get("VELOCITY_LOGIN_RATE", "30")),
                 window: float = 60.0) -> None:
    ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip()
          or (request.client.host if request.client else "?"))
    now = time.monotonic()
    with _ip_lock:
        hits = [t for t in _ip_hits.get(ip, []) if now - t < window]
        if len(hits) >= limit:
            raise HTTPException(429, "Too many attempts — wait a minute")
        hits.append(now)
        _ip_hits[ip] = hits


# -------------------------------------------------------------- ownership ---
DSID_RE = re.compile(r"^[0-9a-f]{12}$")


def record_dataset(dsid: str, user: dict, name: str = "") -> None:
    with db(user) as cur:
        cur.execute(
            "INSERT INTO datasets_meta(dsid, owner_id, name) VALUES (%s,%s,%s) "
            "ON CONFLICT (dsid) DO NOTHING", (dsid, user["id"], name[:300]))


def visible_datasets(user: dict) -> "set[str] | None":
    """dsids this user may touch; None = everything (admin)."""
    if user.get("role") == "admin":
        return None
    with db(user) as cur:                       # RLS already filters to owner
        cur.execute("SELECT dsid FROM datasets_meta")
        return {r["dsid"] for r in cur.fetchall()}


def workflow_dsids(workflow: dict) -> "set[str]":
    out: set[str] = set()
    for n in workflow.get("nodes", []):
        cfg = n.get("config") or {}
        # `sources`: a Dynamic Input reads many uploaded files at once; each one is
        # a dataset whose ownership must be checked like any other input.
        for raw in [cfg.get("source")] + list(cfg.get("sources") or []):
            src = str(raw or "")
            if src.startswith("upload:"):
                src = src[7:]
            if DSID_RE.match(src):
                out.add(src)
    return out


def assert_workflow_access(workflow: dict, user: dict) -> None:
    allowed = visible_datasets(user)
    if allowed is None:
        return
    denied = workflow_dsids(workflow) - allowed
    if denied:
        raise HTTPException(403, "This workflow reads datasets you do not own")


def assert_dataset_access(dsid: str, user: dict) -> None:
    allowed = visible_datasets(user)
    if allowed is not None and dsid not in allowed:
        raise HTTPException(403, "Not your dataset")


def adopt_orphans(dsids: "list[str]") -> None:
    """Datasets created before user management existed go to the first admin."""
    if not dsids:
        return
    with db(system=True) as cur:
        cur.execute("SELECT id FROM users WHERE role='admin' ORDER BY created_at LIMIT 1")
        row = cur.fetchone()
        if row is None:
            return
        cur.executemany(
            "INSERT INTO datasets_meta(dsid, owner_id) VALUES (%s, %s) "
            "ON CONFLICT (dsid) DO NOTHING",
            [(d, row["id"]) for d in dsids])


# ------------------------------------------------------------------ router ---
router = APIRouter(prefix="/api/auth")

PUBLIC_PATHS = ("/health", "/api/auth/login", "/api/auth/refresh",
                "/api/auth/providers", "/docs", "/openapi.json")


class LoginReq(BaseModel):
    email: str
    password: str


@router.post("/login")
def login(body: LoginReq, request: Request, response: Response) -> dict:
    _ip_throttle(request)
    email = body.email.strip().lower()
    if any(ord(ch) < 32 for ch in email) or len(email) > 320:
        audit("auth.login.failed", None, {"reason": "malformed email"},
              request, actor_email=email[:60])
        raise HTTPException(401, "Wrong email or password")
    with db(system=True) as cur:
        cur.execute("SELECT * FROM users WHERE email=%s", (email,))
        u = cur.fetchone()
    if u is None:
        _ph.hash(body.password)                 # constant-ish time for unknown users
        audit("auth.login.failed", None, {"email": email, "reason": "no such user"},
              request, actor_email=email)
        raise HTTPException(401, "Wrong email or password")
    if u["disabled"]:
        audit("auth.login.failed", dict(u), {"reason": "disabled"}, request)
        raise HTTPException(401, "Account is disabled — contact an administrator")
    if u["locked_until"] and u["locked_until"] > datetime.now(timezone.utc):
        audit("auth.login.failed", dict(u), {"reason": "locked"}, request)
        raise HTTPException(429, "Account locked after repeated failures — try later")
    try:
        _ph.verify(u["pw_hash"], body.password)
    except VerifyMismatchError:
        with db(system=True) as cur:
            cur.execute(
                "UPDATE users SET failed_attempts=failed_attempts+1, "
                "locked_until = CASE WHEN failed_attempts+1 >= %s "
                " THEN now() + interval '%s minutes' ELSE locked_until END "
                "WHERE id=%s", (LOCK_AFTER, LOCK_MINUTES, u["id"]))
        audit("auth.login.failed", dict(u), {"reason": "bad password"}, request)
        raise HTTPException(401, "Wrong email or password") from None
    with db(system=True) as cur:
        cur.execute("UPDATE users SET failed_attempts=0, locked_until=NULL, "
                    "last_login=now() WHERE id=%s", (u["id"],))
    user = dict(u)
    sid, refresh = _new_session(user, request)
    access = _mint_access(user, sid)
    _set_cookies(response, access, refresh)
    audit("auth.login.success", user, {"session": sid}, request)
    return {"user": _public(user), "accessToken": access}


@router.post("/refresh")
def refresh(request: Request, response: Response) -> dict:
    tok = request.cookies.get("velocity_rt", "")
    if not tok:
        raise HTTPException(401, "No session")
    h = _hash_refresh(tok)
    with db(system=True) as cur:
        cur.execute("SELECT s.*, u.email, u.name, u.role, u.disabled, u.must_change "
                    "FROM sessions s JOIN users u ON u.id = s.user_id "
                    "WHERE s.refresh_hash=%s", (h,))
        s = cur.fetchone()
    if s is None:
        # a SUPERSEDED refresh token being replayed = the token leaked
        # somewhere; kill the whole session it belonged to. Done in its OWN
        # committed transaction — raising inside the block above would roll the
        # revoke back.
        with db(system=True) as cur2:
            cur2.execute("UPDATE sessions SET revoked=true "
                         "WHERE prev_refresh_hash=%s RETURNING id", (h,))
            hit = cur2.fetchone()
        if hit is not None:
            audit("session.replay_detected", None, {"session": str(hit["id"])}, request)
        raise HTTPException(401, "Session expired")
    with db(system=True) as cur:
        if s["revoked"] or s["expires_at"] < datetime.now(timezone.utc) or s["disabled"]:
            raise HTTPException(401, "Session expired")
        new_refresh = secrets.token_urlsafe(32)
        cur.execute("UPDATE sessions SET prev_refresh_hash=refresh_hash, "
                    "refresh_hash=%s, last_seen=now(), expires_at=%s WHERE id=%s",
                    (_hash_refresh(new_refresh),
                     datetime.now(timezone.utc) + REFRESH_TTL, s["id"]))
    user = {"id": s["user_id"], "email": s["email"], "name": s["name"],
            "role": s["role"], "must_change": s["must_change"]}
    access = _mint_access(user, str(s["id"]))
    _set_cookies(response, access, new_refresh)
    return {"user": _public(user), "accessToken": access}


@router.post("/logout")
def logout(request: Request, response: Response) -> dict:
    try:
        user = current_user(request)
        with db(system=True) as cur:
            cur.execute("UPDATE sessions SET revoked=true WHERE id=%s", (user["sid"],))
        audit("auth.logout", user, {}, request)
    except HTTPException:
        pass
    _clear_cookies(response)
    return {"ok": True}


@router.get("/me")
def me(request: Request) -> dict:
    return {"user": _public(current_user(request))}


class ChangePw(BaseModel):
    current: str
    new: str


@router.post("/change-password")
def change_password(body: ChangePw, request: Request) -> dict:
    user = current_user(request)
    if len(body.new) < MIN_PW_LEN:
        raise HTTPException(400, f"New password must be at least {MIN_PW_LEN} characters")
    with db(system=True) as cur:
        cur.execute("SELECT pw_hash FROM users WHERE id=%s", (user["id"],))
        row = cur.fetchone()
    try:
        _ph.verify(row["pw_hash"], body.current)
    except VerifyMismatchError:
        audit("auth.change_password.failed", user, {"reason": "wrong current"}, request)
        raise HTTPException(401, "Current password is wrong") from None
    with db(system=True) as cur:
        cur.execute("UPDATE users SET pw_hash=%s, must_change=false WHERE id=%s",
                    (_ph.hash(body.new), user["id"]))
        # every OTHER session dies with the old password
        cur.execute("UPDATE sessions SET revoked=true WHERE user_id=%s AND id<>%s",
                    (user["id"], user["sid"]))
    audit("auth.change_password", user, {}, request)
    return {"ok": True}


# ------------------------------------------------------------ admin: users --
def _public(u: dict) -> dict:
    return {"id": str(u["id"]), "email": u["email"], "name": u.get("name", ""),
            "role": u["role"], "mustChange": bool(u.get("must_change"))}


class NewUser(BaseModel):
    email: str
    name: str = ""
    role: str = "user"
    password: str = ""      # admin sets it directly; user signs in immediately


class PatchUser(BaseModel):
    name: Optional[str] = None
    role: Optional[str] = None
    disabled: Optional[bool] = None


@router.get("/users")
def list_users(request: Request) -> list[dict]:
    user = current_user(request)
    require_admin(user)
    with db(user) as cur:
        cur.execute("SELECT id, email, name, role, disabled, must_change, "
                    "failed_attempts, locked_until, last_login, created_at "
                    "FROM users ORDER BY created_at")
        return [dict(r, id=str(r["id"])) for r in cur.fetchall()]


@router.post("/users")
def create_user(body: NewUser, request: Request) -> dict:
    user = current_user(request)
    require_admin(user)
    if body.role not in ("admin", "user"):
        raise HTTPException(400, "role must be admin or user")
    email = body.email.strip().lower()
    if (any(ord(ch) < 32 for ch in email) or len(email) > 320
            or not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email)):
        raise HTTPException(400, "Not a valid email address")
    # If the admin supplies a password, use it and the user can sign in right
    # away (must_change stays false). Otherwise fall back to a one-time password
    # the admin relays (used by API clients / the test harness).
    temp = ""
    if body.password:
        if len(body.password) < MIN_PW_LEN:
            raise HTTPException(400, f"Password must be at least {MIN_PW_LEN} characters")
        pw_hash, must_change = _ph.hash(body.password), False
    else:
        temp = secrets.token_urlsafe(9)
        pw_hash, must_change = _ph.hash(temp), True
    try:
        with db(user) as cur:
            cur.execute(
                "INSERT INTO users(email, name, role, pw_hash, must_change) "
                "VALUES (%s,%s,%s,%s,%s) RETURNING id",
                (email, body.name[:120], body.role, pw_hash, must_change))
            uid = str(cur.fetchone()["id"])
    except psycopg2.errors.UniqueViolation:
        raise HTTPException(409, "A user with that email already exists") from None
    audit("user.created", user, {"email": email, "role": body.role}, request)
    out = {"id": uid, "email": email}
    if temp:
        out["tempPassword"] = temp
    return out


@router.patch("/users/{uid}")
def patch_user(uid: str, body: PatchUser, request: Request) -> dict:
    user = current_user(request)
    require_admin(user)
    if body.role is not None and body.role not in ("admin", "user"):
        raise HTTPException(400, "role must be admin or user")
    if str(user["id"]) == uid and (body.disabled or body.role == "user"):
        raise HTTPException(400, "You cannot demote or disable your own account")
    sets, vals = [], []
    for col in ("name", "role", "disabled"):
        v = getattr(body, col)
        if v is not None:
            sets.append(f"{col}=%s")
            vals.append(v)
    if not sets:
        return {"ok": True}
    with db(user) as cur:
        cur.execute(f"UPDATE users SET {', '.join(sets)} WHERE id=%s RETURNING email",
                    (*vals, uid))
        row = cur.fetchone()
        if row is None:
            raise HTTPException(404, "No such user")
        if body.disabled:
            cur.execute("UPDATE sessions SET revoked=true WHERE user_id=%s", (uid,))
    audit("user.updated", user, {"target": row["email"],
                                 "changes": body.model_dump(exclude_none=True)}, request)
    return {"ok": True}


@router.post("/users/{uid}/reset-password")
def reset_password(uid: str, request: Request) -> dict:
    user = current_user(request)
    require_admin(user)
    temp = secrets.token_urlsafe(9)
    with db(user) as cur:
        cur.execute("UPDATE users SET pw_hash=%s, must_change=true, "
                    "failed_attempts=0, locked_until=NULL WHERE id=%s RETURNING email",
                    (_ph.hash(temp), uid))
        row = cur.fetchone()
        if row is None:
            raise HTTPException(404, "No such user")
        cur.execute("UPDATE sessions SET revoked=true WHERE user_id=%s", (uid,))
    audit("user.password_reset", user, {"target": row["email"]}, request)
    return {"tempPassword": temp}


class SetPw(BaseModel):
    password: str


@router.post("/users/{uid}/set-password")
def admin_set_password(uid: str, body: SetPw, request: Request) -> dict:
    """Admin sets a specific password for a user (still forced to change it)."""
    user = current_user(request)
    require_admin(user)
    if len(body.password) < MIN_PW_LEN:
        raise HTTPException(400, f"Password must be at least {MIN_PW_LEN} characters")
    with db(user) as cur:
        cur.execute("UPDATE users SET pw_hash=%s, must_change=true, "
                    "failed_attempts=0, locked_until=NULL WHERE id=%s RETURNING email",
                    (_ph.hash(body.password), uid))
        row = cur.fetchone()
        if row is None:
            raise HTTPException(404, "No such user")
        cur.execute("UPDATE sessions SET revoked=true WHERE user_id=%s", (uid,))
    audit("user.password_set", user, {"target": row["email"]}, request)
    return {"ok": True}


@router.delete("/users/{uid}")
def delete_user(uid: str, request: Request) -> dict:
    """Permanently remove a user. Sessions and dataset-ownership rows cascade
    (FK ON DELETE CASCADE). An admin cannot delete their own account."""
    user = current_user(request)
    require_admin(user)
    if str(user["id"]) == uid:
        raise HTTPException(400, "You cannot delete your own account")
    with db(user) as cur:
        cur.execute("DELETE FROM users WHERE id=%s RETURNING email", (uid,))
        row = cur.fetchone()
        if row is None:
            raise HTTPException(404, "No such user")
    audit("user.deleted", user, {"target": row["email"]}, request)
    return {"ok": True}


# --------------------------------------------------------- admin: sessions --
@router.get("/sessions")
def list_sessions(request: Request) -> list[dict]:
    user = current_user(request)
    require_admin(user)
    with db(user) as cur:
        cur.execute("SELECT s.id, u.email, s.ip, s.user_agent, s.created_at, "
                    "s.last_seen, s.expires_at, s.revoked "
                    "FROM sessions s JOIN users u ON u.id=s.user_id "
                    "ORDER BY s.last_seen DESC LIMIT 500")
        return [dict(r, id=str(r["id"])) for r in cur.fetchall()]


@router.post("/sessions/{sid}/revoke")
def revoke_session(sid: str, request: Request) -> dict:
    user = current_user(request)
    require_admin(user)
    with db(user) as cur:
        cur.execute("UPDATE sessions SET revoked=true WHERE id=%s", (sid,))
    audit("session.revoked", user, {"session": sid}, request)
    return {"ok": True}


# ------------------------------------------------------------ admin: audit --
@router.get("/audit")
def audit_list(request: Request, event: str = "", actor: str = "",
               before: int = 0, limit: int = 200) -> list[dict]:
    user = current_user(request)
    require_admin(user)
    q = "SELECT * FROM audit_log WHERE true"
    vals: list[Any] = []
    if event:
        q += " AND event LIKE %s"
        vals.append(event + "%")
    if actor:
        q += " AND actor_email ILIKE %s"
        vals.append(f"%{actor}%")
    if before:
        q += " AND seq < %s"
        vals.append(before)
    q += " ORDER BY seq DESC LIMIT %s"
    vals.append(max(1, min(int(limit), 1000)))
    with db(user) as cur:
        cur.execute(q, vals)
        return [dict(r, actor_id=str(r["actor_id"]) if r["actor_id"] else None,
                     ts=r["ts"].isoformat()) for r in cur.fetchall()]


@router.get("/audit/verify")
def audit_verify(request: Request) -> dict:
    """Recompute the whole hash chain — proves nothing was altered or removed."""
    user = current_user(request)
    require_admin(user)
    with db(user) as cur:
        cur.execute("SELECT seq, ts, actor_email, event, detail, prev_hash, hash "
                    "FROM audit_log ORDER BY seq")
        rows = cur.fetchall()
    prev = "genesis"
    for r in rows:
        det = json.dumps(r["detail"], default=str, sort_keys=True)
        want = _chain_hash(prev, r["ts"].isoformat(), r["actor_email"],
                           r["event"], det)
        if r["prev_hash"] != prev or not hmac.compare_digest(r["hash"], want):
            return {"ok": False, "brokenAt": r["seq"], "entries": len(rows)}
        prev = r["hash"]
    return {"ok": True, "entries": len(rows)}


# ----------------------------------------------------- OIDC (Microsoft 365) --
OIDC_TENANT = os.environ.get("VELOCITY_OIDC_TENANT", "")
OIDC_CLIENT = os.environ.get("VELOCITY_OIDC_CLIENT_ID", "")
OIDC_SECRET = os.environ.get("VELOCITY_OIDC_CLIENT_SECRET", "")
OIDC_REDIRECT = os.environ.get("VELOCITY_OIDC_REDIRECT", "")


@router.get("/providers")
def providers() -> dict:
    return {"microsoft": bool(OIDC_TENANT and OIDC_CLIENT and OIDC_SECRET)}


@router.get("/oidc/microsoft/login")
def oidc_login(request: Request):
    if not (OIDC_TENANT and OIDC_CLIENT):
        raise HTTPException(404, "Microsoft sign-in is not configured")
    from urllib.parse import urlencode
    state = secrets.token_urlsafe(16)
    resp = Response(status_code=307)
    resp.headers["location"] = (
        f"https://login.microsoftonline.com/{OIDC_TENANT}/oauth2/v2.0/authorize?"
        + urlencode({"client_id": OIDC_CLIENT, "response_type": "code",
                     "redirect_uri": OIDC_REDIRECT, "scope": "openid email profile",
                     "state": state, "response_mode": "query"}))
    resp.set_cookie("velocity_oidc_state", state, httponly=True, samesite="lax",
                    secure=not DEV, max_age=600, path="/api/auth/oidc")
    return resp


@router.get("/oidc/microsoft/callback")
def oidc_callback(request: Request, code: str = "", state: str = ""):
    if not (OIDC_TENANT and OIDC_CLIENT and OIDC_SECRET):
        raise HTTPException(404, "Microsoft sign-in is not configured")
    if not code or state != request.cookies.get("velocity_oidc_state", ""):
        raise HTTPException(400, "Sign-in state mismatch — start again")
    import urllib.request as ur
    from urllib.parse import urlencode
    body = urlencode({"client_id": OIDC_CLIENT, "client_secret": OIDC_SECRET,
                      "grant_type": "authorization_code", "code": code,
                      "redirect_uri": OIDC_REDIRECT,
                      "scope": "openid email profile"}).encode()
    req = ur.Request(f"https://login.microsoftonline.com/{OIDC_TENANT}/oauth2/v2.0/token",
                     data=body)
    with ur.urlopen(req, timeout=15) as r:
        tokens = json.loads(r.read())
    jwks = pyjwt.PyJWKClient(
        f"https://login.microsoftonline.com/{OIDC_TENANT}/discovery/v2.0/keys")
    key = jwks.get_signing_key_from_jwt(tokens["id_token"])
    claims = pyjwt.decode(tokens["id_token"], key.key, algorithms=["RS256"],
                          audience=OIDC_CLIENT)
    email = (claims.get("email") or claims.get("preferred_username") or "").lower()
    if not email:
        raise HTTPException(401, "Microsoft account has no email claim")
    with db(system=True) as cur:
        cur.execute("SELECT * FROM users WHERE email=%s", (email,))
        u = cur.fetchone()
        if u is None:
            cur.execute("INSERT INTO users(email, name, role, pw_hash) "
                        "VALUES (%s,%s,'user',%s) RETURNING *",
                        (email, claims.get("name", "")[:120],
                         _ph.hash(secrets.token_urlsafe(24))))
            u = cur.fetchone()
        if u["disabled"]:
            raise HTTPException(401, "Account is disabled")
    user = dict(u)
    sid, refresh_tok = _new_session(user, request)
    access = _mint_access(user, sid)
    resp = Response(status_code=307)
    resp.headers["location"] = "/"
    _set_cookies(resp, access, refresh_tok)
    audit("auth.login.oidc", user, {"provider": "microsoft"}, request)
    return resp
