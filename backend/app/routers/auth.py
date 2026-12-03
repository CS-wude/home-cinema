"""Session boundary. Existing broad media routes remain administrator-only."""

import hashlib
from dataclasses import asdict
from contextlib import closing
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from ..auth import AuthStore, Principal
from ..config import current_settings
from . import legacy

router = APIRouter(prefix="/api/v1/auth", tags=["identity"])


def store():
    settings = current_settings.get()
    return AuthStore(
        settings.database_path if settings else legacy.DATA / "cinema.sqlite"
    )


def initialized(repo):
    with closing(legacy.connect(repo.path)) as con:
        return con.execute("SELECT 1 FROM members LIMIT 1").fetchone() is not None


def resolve_request(request: Request):
    bearer = request.headers.get("authorization", "")
    raw = (
        bearer[7:]
        if bearer.startswith("Bearer ")
        else request.cookies.get("cinema_session", "")
    )
    if not raw or len(raw) > 512:
        raise HTTPException(401, "请登录")
    principal = store().resolve(raw)
    if principal is None:
        raise HTTPException(401, "会话已过期或撤销")
    if not bearer and request.method not in ("GET", "HEAD", "OPTIONS"):
        expected = hashlib.sha256(("csrf:" + raw).encode()).hexdigest()
        import hmac

        if not hmac.compare_digest(
            request.headers.get("x-csrf-token", ""), expected
        ) or request.headers.get("origin") != str(request.base_url).rstrip("/"):
            raise HTTPException(403, "请求来源校验失败")
    return principal


def require_admin(request: Request):
    repo = store()
    if not initialized(repo):
        return legacy.authorize(request.headers.get("authorization", ""))
    actor = resolve_request(request)
    if actor.role != "admin":
        raise HTTPException(403, "需要管理员权限")
    return actor


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=1024)
    device_id: str = Field(min_length=1, max_length=200)
    mode: str = Field(default="web", pattern="^(web|device)$")


@router.post("/login")
def login(body: Login, request: Request, response: Response):
    origin = request.headers.get("origin")
    if origin and origin != str(request.base_url).rstrip("/"):
        raise HTTPException(403, "请求来源校验失败")
    try:
        session = store().login(body.username, body.password, device_id=body.device_id)
    except PermissionError:
        raise HTTPException(401, "登录失败或暂时受限")
    except ValueError:
        raise HTTPException(422, "登录参数无效")
    response.headers["Cache-Control"] = "no-store"
    if body.mode == "device":
        return session
    token = session.pop("access_token")
    response.set_cookie(
        "cinema_session",
        token,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
        max_age=86400,
    )
    return {
        **session,
        "csrf_token": hashlib.sha256(("csrf:" + token).encode()).hexdigest(),
    }


@router.get("/me")
def me(actor: Principal = Depends(resolve_request)):
    return asdict(actor)


@router.post("/logout")
def logout(
    request: Request, response: Response, actor: Principal = Depends(resolve_request)
):
    raw = (
        request.headers.get("authorization", "")[7:]
        if request.headers.get("authorization", "").startswith("Bearer ")
        else request.cookies.get("cinema_session", "")
    )
    repo = store()
    with repo.transaction() as con:
        row = con.execute(
            "SELECT id FROM sessions WHERE token_hash=?",
            (hashlib.sha256(raw.encode()).hexdigest(),),
        ).fetchone()
    if row:
        repo.revoke(actor, row["id"])
    response.delete_cookie("cinema_session")
    return {"message": "已退出"}
