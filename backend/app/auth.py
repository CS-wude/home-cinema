"""Local family identity. Raw credentials never enter public member records."""

import hashlib
import hmac
import secrets
import time
import uuid
from dataclasses import dataclass
from .jobs import JobStore


@dataclass(frozen=True)
class Principal:
    user_id: str
    role: str
    policy_revision: int
    timezone: str
    jellyfin_user_id: str | None = None
    max_rating: int = 12


def password_hash(password):
    if not 12 <= len(password) <= 1024:
        raise ValueError("Password length must be 12..1024")
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), bytes.fromhex(salt), 600000
    ).hex()
    return salt + ":" + digest


def verify_password(password, encoded):
    if len(password) > 1024:
        return False
    salt, digest = encoded.split(":")
    actual = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), bytes.fromhex(salt), 600000
    ).hex()
    return hmac.compare_digest(actual, digest)


def authorize_media(principal: Principal, *, rating: int | None, action="view"):
    if principal.role == "child" and (rating is None or rating > principal.max_rating):
        raise PermissionError("Media outside member policy")
    if action in ("manage", "download_control") and principal.role != "admin":
        raise PermissionError("Administrator required")


class AuthStore(JobStore):
    @staticmethod
    def principal(row):
        return Principal(
            row["id"],
            row["role"],
            row["policy_revision"],
            row["timezone"],
            row["jellyfin_user_id"],
            row["max_rating"],
        )

    @staticmethod
    def username(value):
        value = value.strip().casefold()
        if not value or len(value) > 64 or any(ord(c) < 32 for c in value):
            raise ValueError("Invalid username")
        return value

    def bootstrap(self, username, password):
        encoded = password_hash(password)
        username = self.username(username)
        with self.transaction() as con:
            if con.execute("SELECT 1 FROM members LIMIT 1").fetchone():
                raise ValueError("Family already initialized")
            member_id = uuid.uuid4().hex
            con.execute(
                "INSERT INTO members(id,username,password_hash,role) VALUES(?,?,?,?)",
                (member_id, username, encoded, "admin"),
            )
            return self.principal(
                con.execute("SELECT * FROM members WHERE id=?", (member_id,)).fetchone()
            )

    def create_member(self, actor, username, password, role, *, jellyfin_user_id=None):
        if role not in ("admin", "member", "child"):
            raise ValueError("Invalid role")
        encoded = password_hash(password)
        username = self.username(username)
        with self.transaction() as con:
            owner = con.execute(
                "SELECT * FROM members WHERE id=?", (actor.user_id,)
            ).fetchone()
            if (
                not owner
                or not owner["active"]
                or owner["role"] != "admin"
                or owner["policy_revision"] != actor.policy_revision
            ):
                raise PermissionError("Administrator required")
            member_id = uuid.uuid4().hex
            con.execute(
                "INSERT INTO members(id,username,password_hash,role,jellyfin_user_id) VALUES(?,?,?,?,?)",
                (member_id, username, encoded, role, jellyfin_user_id),
            )
            return self.principal(
                con.execute("SELECT * FROM members WHERE id=?", (member_id,)).fetchone()
            )

    def login(self, username, password, *, device_id, now=None):
        now = time.time() if now is None else now
        username = self.username(username)
        if not device_id or len(device_id) > 200:
            raise ValueError("Invalid device ID")
        failed = False
        result = None
        with self.transaction() as con:
            limit = con.execute(
                "SELECT * FROM login_limits WHERE username=?", (username,)
            ).fetchone()
            if limit and now - limit["window_start"] < 900 and limit["failures"] >= 5:
                raise PermissionError("Login temporarily limited")
            member = con.execute(
                "SELECT * FROM members WHERE username=?", (username,)
            ).fetchone()
            if (
                not member
                or not member["active"]
                or not verify_password(password, member["password_hash"])
            ):
                start = (
                    limit["window_start"]
                    if limit and now - limit["window_start"] < 900
                    else now
                )
                count = (
                    limit["failures"] + 1
                    if limit and start == limit["window_start"]
                    else 1
                )
                con.execute(
                    "INSERT INTO login_limits VALUES(?,?,?) ON CONFLICT(username) DO UPDATE SET failures=excluded.failures,window_start=excluded.window_start",
                    (username, count, start),
                )
                failed = True
            else:
                con.execute("DELETE FROM login_limits WHERE username=?", (username,))
                token = secrets.token_urlsafe(32)
                session_id = uuid.uuid4().hex
                con.execute(
                    "INSERT INTO sessions(id,user_id,token_hash,device_id,expires_at,policy_revision) VALUES(?,?,?,?,?,?)",
                    (
                        session_id,
                        member["id"],
                        hashlib.sha256(token.encode()).hexdigest(),
                        device_id,
                        now + 86400,
                        member["policy_revision"],
                    ),
                )
                result = {
                    "id": session_id,
                    "access_token": token,
                    "expires_at": now + 86400,
                }
        if failed:
            raise PermissionError("Invalid credentials")
        return result

    def resolve(self, token, *, now=None):
        now = time.time() if now is None else now
        with self.transaction() as con:
            row = con.execute(
                "SELECT members.* FROM sessions JOIN members ON members.id=sessions.user_id WHERE token_hash=? AND sessions.revoked=0 AND expires_at>? AND members.active=1 AND members.policy_revision=sessions.policy_revision",
                (hashlib.sha256(token.encode()).hexdigest(), now),
            ).fetchone()
            return self.principal(row) if row else None

    def revoke(self, actor, session_id):
        with self.transaction() as con:
            member = con.execute(
                "SELECT * FROM members WHERE id=? AND active=1 AND policy_revision=?",
                (actor.user_id, actor.policy_revision),
            ).fetchone()
            session = con.execute(
                "SELECT * FROM sessions WHERE id=?", (session_id,)
            ).fetchone()
            if (
                not member
                or not session
                or (member["role"] != "admin" and session["user_id"] != actor.user_id)
            ):
                raise PermissionError("Session not accessible")
            con.execute("UPDATE sessions SET revoked=1 WHERE id=?", (session_id,))
