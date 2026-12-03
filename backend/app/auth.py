"""Local family identity. Raw credentials never enter public member records."""

import hashlib
import hmac
import re
import secrets
import time
import uuid
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from .jobs import JobStore


ACCESS_TTL = 86400
REFRESH_TTL = 30 * 86400


GUID = re.compile(
    r"(?:[0-9a-f]{32}|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})",
    re.ASCII,
)
LEGACY_JELLYFIN_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}", re.ASCII)


def canonical_jellyfin_id(value):
    if value is None:
        return None
    if not isinstance(value, str) or not value.isascii():
        raise ValueError("Jellyfin 用户 ID 无效")
    normalized = value.strip().lower()
    possible_guid = normalized
    if (normalized.startswith("{") and normalized.endswith("}")) or (
        normalized.startswith("(") and normalized.endswith(")")
    ):
        possible_guid = normalized[1:-1]
    if GUID.fullmatch(possible_guid):
        return uuid.UUID(possible_guid).hex
    if LEGACY_JELLYFIN_ID.fullmatch(normalized):
        return normalized
    raise ValueError("Jellyfin 用户 ID 无效")


def stored_jellyfin_id(value):
    try:
        return canonical_jellyfin_id(value)
    except ValueError:
        return None


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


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
    def __init__(self, path, *, session_ttl=ACCESS_TTL):
        super().__init__(path)
        self.session_ttl = session_ttl

    @staticmethod
    def principal(row, *, verified_mapping=None):
        return Principal(
            row["id"],
            row["role"],
            row["policy_revision"],
            row["timezone"],
            verified_mapping,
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
            self._audit(con, member_id, member_id, "member.bootstrap")
            return self.principal(
                con.execute("SELECT * FROM members WHERE id=?", (member_id,)).fetchone()
            )

    def create_member(self, actor, username, password, role, *, jellyfin_user_id=None):
        jellyfin_user_id = canonical_jellyfin_id(jellyfin_user_id)
        if role not in ("admin", "member", "child"):
            raise ValueError("Invalid role")
        encoded = password_hash(password)
        username = self.username(username)
        with self.transaction() as con:
            self._actor(con, actor, admin=True)
            self._check_mapping(con, jellyfin_user_id)
            member_id = uuid.uuid4().hex
            con.execute(
                "INSERT INTO members(id,username,password_hash,role,jellyfin_user_id) VALUES(?,?,?,?,?)",
                (member_id, username, encoded, role, jellyfin_user_id),
            )
            self._audit(con, actor.user_id, member_id, "member.create")
            return self.principal(
                con.execute(
                    "SELECT * FROM members WHERE id=?", (member_id,)
                ).fetchone(),
                verified_mapping=jellyfin_user_id,
            )

    def login(self, username, password, *, device_id, mode="device", now=None):
        now = time.time() if now is None else now
        username = self.username(username)
        if mode not in ("web", "device"):
            raise ValueError("Invalid session mode")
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
                ttl = REFRESH_TTL if mode == "device" else self.session_ttl
                result = self._session_tokens(uuid.uuid4().hex, now, mode, now + ttl)
                con.execute(
                    """INSERT INTO sessions(
                         id,user_id,device_id,policy_revision,mode,
                         token_hash,expires_at,refresh_hash,refresh_expires_at
                       ) VALUES(?,?,?,?,?,?,?,?,?)""",
                    (
                        result["id"],
                        member["id"],
                        device_id,
                        member["policy_revision"],
                        mode,
                        *self._stored_tokens(result),
                    ),
                )
        if failed:
            raise PermissionError("Invalid credentials")
        return result

    def _session_tokens(self, session_id, now, mode, refresh_deadline):
        result = {
            "id": session_id,
            "access_token": secrets.token_urlsafe(32),
            "expires_at": min(now + self.session_ttl, refresh_deadline),
        }
        if mode == "device":
            result.update(
                refresh_token=secrets.token_urlsafe(32),
                refresh_expires_at=refresh_deadline,
            )
        return result

    @staticmethod
    def _stored_tokens(session):
        refresh = session.get("refresh_token")
        return (
            token_hash(session["access_token"]),
            session["expires_at"],
            token_hash(refresh) if refresh else None,
            session.get("refresh_expires_at"),
        )

    def _rotate(self, con, session_id, now, mode, refresh_deadline):
        result = self._session_tokens(session_id, now, mode, refresh_deadline)
        con.execute(
            "UPDATE sessions SET token_hash=?,expires_at=?,refresh_hash=?,refresh_expires_at=?,mode=? WHERE id=?",
            (*self._stored_tokens(result), mode, session_id),
        )
        return result

    def refresh_device(self, raw, *, now=None):
        now = time.time() if now is None else now
        with self.transaction() as con:
            row = con.execute(
                """SELECT s.id,s.refresh_expires_at FROM sessions s
                   JOIN members m ON m.id=s.user_id
                   WHERE s.refresh_hash=? AND s.mode='device' AND s.refresh_expires_at>?
                     AND s.revoked=0 AND m.active=1 AND m.policy_revision=s.policy_revision""",
                (token_hash(raw), now),
            ).fetchone()
            if not row:
                raise PermissionError("Invalid refresh credential")
            return self._rotate(
                con, row["id"], now, "device", row["refresh_expires_at"]
            )

    def refresh_web(self, raw):
        now = time.time()
        with self.transaction() as con:
            row = self._access_session(con, raw, now, "web")
            if not row:
                raise PermissionError("Invalid web session")
            return self._rotate(
                con, row["session_id"], now, "web", now + self.session_ttl
            )

    @staticmethod
    def _access_session(con, raw, now, mode):
        return con.execute(
            """SELECT m.*,s.id AS session_id FROM sessions s JOIN members m ON m.id=s.user_id
               WHERE s.token_hash=? AND s.revoked=0 AND s.expires_at>? AND m.active=1
                 AND m.policy_revision=s.policy_revision
                 AND (? IS NULL OR s.mode=? OR (s.mode='device' AND s.refresh_expires_at IS NULL))""",
            (token_hash(raw), now, mode, mode),
        ).fetchone()

    def resolve_session(self, raw, *, now=None, mode=None):
        now = time.time() if now is None else now
        with self.transaction() as con:
            row = self._access_session(con, raw, now, mode)
            if not row:
                return None
            mapping = stored_jellyfin_id(row["jellyfin_user_id"])
            if self._mapping_in_use(con, mapping, row["id"]):
                mapping = None
            return self.principal(row, verified_mapping=mapping), row["session_id"]

    def resolve(self, token, *, now=None):
        session = self.resolve_session(token, now=now)
        return session[0] if session else None

    @staticmethod
    def _actor(con, actor, *, admin=False):
        member = con.execute(
            "SELECT * FROM members WHERE id=? AND active=1 AND policy_revision=?",
            (actor.user_id, actor.policy_revision),
        ).fetchone()
        if not member or (admin and member["role"] != "admin"):
            raise PermissionError("Member not authorized")
        return member

    @staticmethod
    def _audit(con, actor_id, target_id, action):
        con.execute(
            "INSERT INTO identity_audit(actor_id,target_id,action,created_at) VALUES(?,?,?,?)",
            (actor_id, target_id, action, time.time()),
        )

    @staticmethod
    def _mapping_in_use(con, canonical_id, member_id):
        if canonical_id is None:
            return False
        mappings = con.execute(
            "SELECT jellyfin_user_id FROM members WHERE id<>? AND jellyfin_user_id IS NOT NULL",
            (member_id,),
        )
        return any(
            stored_jellyfin_id(row["jellyfin_user_id"]) == canonical_id
            for row in mappings
        )

    def _check_mapping(self, con, jellyfin_user_id, member_id=""):
        if self._mapping_in_use(con, jellyfin_user_id, member_id):
            raise RevisionConflict("Jellyfin 用户已存在")

    @staticmethod
    def _public_member(row):
        return {
            key: row[key]
            for key in (
                "id",
                "username",
                "role",
                "jellyfin_user_id",
                "policy_revision",
                "max_rating",
                "timezone",
                "active",
            )
        } | {"active": bool(row["active"])}

    def list_members(self, actor):
        with self.transaction() as con:
            self._actor(con, actor, admin=True)
            rows = con.execute("SELECT * FROM members ORDER BY username")
            return [self._public_member(row) for row in rows]

    def update_member(self, actor, member_id, changes, revision):
        if not changes or not changes.keys() <= {
            "role",
            "active",
            "jellyfin_user_id",
            "max_rating",
            "timezone",
        }:
            raise ValueError("Invalid policy fields")
        if "jellyfin_user_id" in changes:
            changes = {
                **changes,
                "jellyfin_user_id": canonical_jellyfin_id(changes["jellyfin_user_id"]),
            }
        if "timezone" in changes:
            try:
                ZoneInfo(changes["timezone"])
            except (ValueError, ZoneInfoNotFoundError) as exc:
                raise ValueError("Invalid timezone") from exc
        with self.transaction() as con:
            self._actor(con, actor, admin=True)
            existing = con.execute(
                "SELECT * FROM members WHERE id=?", (member_id,)
            ).fetchone()
            if not existing:
                raise LookupError("Member not found")
            if existing["policy_revision"] != revision:
                raise RevisionConflict("Policy revision has changed")
            if (
                existing["active"]
                and existing["role"] == "admin"
                and (
                    not changes.get("active", True)
                    or changes.get("role", "admin") != "admin"
                )
            ):
                other = con.execute(
                    "SELECT 1 FROM members WHERE id<>? AND role='admin' AND active=1",
                    (member_id,),
                ).fetchone()
                if not other:
                    raise RevisionConflict("The last administrator must remain active")
            actual = {k: v for k, v in changes.items() if existing[k] != v}
            if not actual:
                return self._public_member(existing)
            if "jellyfin_user_id" in actual:
                self._check_mapping(con, actual["jellyfin_user_id"], member_id)
            columns = ", ".join(f"{key}=?" for key in actual)
            con.execute(
                f"UPDATE members SET {columns}, policy_revision=policy_revision+1 WHERE id=?",
                (*actual.values(), member_id),
            )
            con.execute("UPDATE sessions SET revoked=1 WHERE user_id=?", (member_id,))
            self._audit(con, actor.user_id, member_id, "member.policy.update")
            row = con.execute(
                "SELECT * FROM members WHERE id=?", (member_id,)
            ).fetchone()
            return self._public_member(row)

    def change_password(self, actor, current, replacement):
        encoded = password_hash(replacement)
        with self.transaction() as con:
            member = self._actor(con, actor)
            if not verify_password(current, member["password_hash"]):
                raise PermissionError("Invalid password")
            con.execute(
                "UPDATE members SET password_hash=?,policy_revision=policy_revision+1 WHERE id=?",
                (encoded, actor.user_id),
            )
            con.execute(
                "UPDATE sessions SET revoked=1 WHERE user_id=?", (actor.user_id,)
            )
            self._audit(con, actor.user_id, actor.user_id, "member.password.change")

    def list_sessions(self, actor, user_id=None):
        with self.transaction() as con:
            self._actor(
                con, actor, admin=user_id is not None and user_id != actor.user_id
            )
            if user_id and user_id != actor.user_id:
                self._audit(con, actor.user_id, user_id, "session.list")
            rows = con.execute(
                """SELECT id,user_id,device_id,mode,expires_at,refresh_expires_at,revoked
                   FROM sessions WHERE user_id=? ORDER BY expires_at DESC""",
                (user_id or actor.user_id,),
            )
            return [dict(row) | {"revoked": bool(row["revoked"])} for row in rows]

    def revoke(self, actor, session_id):
        with self.transaction() as con:
            member = self._actor(con, actor)
            session = con.execute(
                "SELECT * FROM sessions WHERE id=?", (session_id,)
            ).fetchone()
            if not session or (
                member["role"] != "admin" and session["user_id"] != actor.user_id
            ):
                raise PermissionError("Session not accessible")
            con.execute("UPDATE sessions SET revoked=1 WHERE id=?", (session_id,))
            self._audit(con, actor.user_id, session["user_id"], "session.revoke")


class RevisionConflict(ValueError):
    pass
