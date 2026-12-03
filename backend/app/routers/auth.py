"""Family session endpoints and the boundary for legacy administrator routes."""

import hashlib
import hmac
import os
from contextlib import closing
from dataclasses import asdict
from math import ceil
from time import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from ..auth import AuthStore, Principal
from ..config import current_settings
from . import legacy

router = APIRouter(prefix="/api/v1/auth", tags=["identity"])
COOKIE = "cinema_session"


def store():
    settings = current_settings.get()
    if settings:
        return AuthStore(settings.database_path, session_ttl=settings.session_ttl)
    return AuthStore(legacy.DATA / "cinema.sqlite")


def initialized(repo):
    with closing(legacy.connect(repo.path)) as con:
        return con.execute("SELECT 1 FROM members LIMIT 1").fetchone() is not None


def csrf_token(raw):
    return hashlib.sha256(("csrf:" + raw).encode()).hexdigest()


def check_origin(request, *, required=True):
    origin = request.headers.get("origin")
    if not required and origin is None:
        return
    if origin != f"{request.url.scheme}://{request.url.netloc}":
        raise HTTPException(403, "请求来源校验失败")


def check_csrf(request, raw):
    check_origin(request)
    supplied = request.headers.get("x-csrf-token", "").encode()
    if not hmac.compare_digest(supplied, csrf_token(raw).encode()):
        raise HTTPException(403, "请求来源校验失败")


def resolve_request(request: Request) -> Principal:
    authorization = request.headers.get("authorization")
    if authorization is not None:
        raw = authorization[7:] if authorization.startswith("Bearer ") else ""
        mode = "device"
    else:
        raw = request.cookies.get(COOKIE, "")
        mode = "web"
    if not raw or len(raw) > 512:
        raise HTTPException(401, "请登录")
    session = store().resolve_session(raw, mode=mode)
    if session is None:
        raise HTTPException(401, "会话已过期或撤销")
    if mode == "web" and request.method not in ("GET", "HEAD", "OPTIONS"):
        check_csrf(request, raw)
    principal, request.state.session_id = session
    request.state.principal = principal
    return principal


def require_member_admin(actor: Principal = Depends(resolve_request)) -> Principal:
    if actor.role != "admin":
        raise HTTPException(403, "需要管理员权限")
    return actor


def require_admin(request: Request):
    if not initialized(store()):
        return legacy.authorize(request.headers.get("authorization", ""))
    return require_member_admin(resolve_request(request))


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=1024)


class Bootstrap(Credentials):
    password: str = Field(min_length=12, max_length=1024)


class Login(Credentials):
    device_id: str = Field(min_length=1, max_length=200)
    mode: str = Field(default="web", pattern="^(web|device)$")


class Refresh(BaseModel):
    refresh_token: str = Field(min_length=1, max_length=512)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=12, max_length=1024)


class FamilyStatus(BaseModel):
    initialized: bool


class CommonSession(BaseModel):
    id: str
    expires_at: float


class WebSession(CommonSession):
    csrf_token: str


class DeviceSession(CommonSession):
    access_token: str
    refresh_token: str
    refresh_expires_at: float


class SessionRecord(CommonSession):
    user_id: str
    device_id: str
    mode: str
    refresh_expires_at: float | None
    revoked: bool
    current: bool


def web_session(session, request, response):
    public = session.copy()
    raw = public.pop("access_token")
    response.set_cookie(
        COOKIE,
        raw,
        httponly=True,
        secure=request.url.scheme == "https",
        samesite="strict",
        max_age=max(0, ceil(public["expires_at"] - time())),
    )
    return {**public, "csrf_token": csrf_token(raw)}


@router.get("/status", response_model=FamilyStatus)
def status(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"initialized": initialized(store())}


@router.post("/bootstrap", status_code=201, response_model=FamilyStatus)
def bootstrap(body: Bootstrap, request: Request, response: Response):
    check_origin(request, required=False)
    settings = current_settings.get()
    configured = settings.cinema_token if settings else os.getenv("CINEMA_TOKEN", "")
    supplied = request.headers.get("authorization", "").encode()
    if len(configured) < 24 or not hmac.compare_digest(
        supplied, ("Bearer " + configured).encode()
    ):
        raise HTTPException(401, "初始化口令无效")
    repo = store()
    try:
        repo.bootstrap(body.username, body.password)
    except ValueError as exc:
        raise HTTPException(409 if initialized(repo) else 422, str(exc)) from exc
    response.headers["Cache-Control"] = "no-store"
    return {"initialized": True}


@router.post("/login", response_model=WebSession | DeviceSession)
def login(body: Login, request: Request, response: Response):
    check_origin(request, required=False)
    try:
        session = store().login(
            body.username,
            body.password,
            device_id=body.device_id,
            mode=body.mode,
        )
    except PermissionError as exc:
        raise HTTPException(401, "登录失败或暂时受限") from exc
    except ValueError as exc:
        raise HTTPException(422, "登录参数无效") from exc
    response.headers["Cache-Control"] = "no-store"
    return web_session(session, request, response) if body.mode == "web" else session


@router.get("/me", response_model=Principal)
def me(
    request: Request, response: Response, actor: Principal = Depends(resolve_request)
):
    response.headers["Cache-Control"] = "no-store"
    if "authorization" not in request.headers and (raw := request.cookies.get(COOKIE)):
        response.headers["X-CSRF-Token"] = csrf_token(raw)
    return asdict(actor)


@router.post("/refresh", response_model=WebSession | DeviceSession)
def refresh(request: Request, response: Response, body: Refresh | None = None):
    response.headers["Cache-Control"] = "no-store"
    try:
        if body:
            check_origin(request, required=False)
            return store().refresh_device(body.refresh_token)
        raw = request.cookies.get(COOKIE, "")
        if not raw or len(raw) > 512:
            raise HTTPException(401, "请登录")
        check_csrf(request, raw)
        return web_session(store().refresh_web(raw), request, response)
    except PermissionError as exc:
        raise HTTPException(401, "会话已过期或撤销") from exc


@router.post("/logout")
def logout(
    request: Request, response: Response, actor: Principal = Depends(resolve_request)
):
    try:
        store().revoke(actor, request.state.session_id)
    except PermissionError as exc:
        raise HTTPException(401, "会话已过期或撤销") from exc
    response.delete_cookie(COOKIE)
    return {"message": "已退出"}


@router.get("/sessions", response_model=list[SessionRecord])
def sessions(
    request: Request,
    response: Response,
    user_id: str | None = Query(None, alias="userId", min_length=1, max_length=64),
    actor: Principal = Depends(resolve_request),
):
    try:
        rows = store().list_sessions(actor, user_id)
    except PermissionError as exc:
        raise HTTPException(403, "无法查看此成员的会话") from exc
    response.headers["Cache-Control"] = "no-store"
    return [row | {"current": row["id"] == request.state.session_id} for row in rows]


@router.delete("/sessions/{session_id}", status_code=204)
def revoke_session(
    session_id: str,
    request: Request,
    response: Response,
    actor: Principal = Depends(resolve_request),
):
    try:
        store().revoke(actor, session_id)
    except PermissionError as exc:
        raise HTTPException(403, "无法撤销此会话") from exc
    if session_id == request.state.session_id:
        response.delete_cookie(COOKIE)


@router.post("/password", status_code=204)
def change_password(
    body: PasswordChange,
    response: Response,
    actor: Principal = Depends(resolve_request),
):
    try:
        store().change_password(actor, body.current_password, body.new_password)
    except PermissionError as exc:
        raise HTTPException(403, "当前密码无效或会话已撤销") from exc
    response.delete_cookie(COOKIE)
