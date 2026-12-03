"""Administrator-only family member management."""

from sqlite3 import IntegrityError
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from ..auth import Principal, RevisionConflict
from .auth import Bootstrap, require_member_admin, store

router = APIRouter(prefix="/api/v1/members", tags=["identity"])
Role = Literal["admin", "member", "child"]


class MemberRecord(BaseModel):
    id: str
    username: str
    role: Role
    jellyfin_user_id: str | None
    policy_revision: int
    max_rating: int
    timezone: str
    active: bool


class NewMember(Bootstrap):
    role: Role
    jellyfin_user_id: str | None = Field(default=None, min_length=1, max_length=200)


class MemberPatch(BaseModel):
    policy_revision: int = Field(ge=1, strict=True)
    role: Role | None = None
    active: bool | None = Field(default=None, strict=True)
    jellyfin_user_id: str | None = Field(default=None, min_length=1, max_length=200)
    max_rating: int | None = Field(default=None, ge=0, le=21, strict=True)
    timezone: str | None = Field(default=None, min_length=1, max_length=128)


@router.get("", response_model=list[MemberRecord])
def list_members(response: Response, actor: Principal = Depends(require_member_admin)):
    try:
        rows = store().list_members(actor)
    except PermissionError as exc:
        raise HTTPException(403, "需要管理员权限") from exc
    response.headers["Cache-Control"] = "no-store"
    return rows


@router.post("", status_code=201, response_model=MemberRecord)
def create_member(body: NewMember, actor: Principal = Depends(require_member_admin)):
    try:
        repo = store()
        principal = repo.create_member(
            actor,
            body.username,
            body.password,
            body.role,
            jellyfin_user_id=body.jellyfin_user_id,
        )
        return {
            "id": principal.user_id,
            "username": repo.username(body.username),
            "role": principal.role,
            "jellyfin_user_id": principal.jellyfin_user_id,
            "policy_revision": principal.policy_revision,
            "max_rating": principal.max_rating,
            "timezone": principal.timezone,
            "active": True,
        }
    except PermissionError as exc:
        raise HTTPException(403, "需要管理员权限") from exc
    except (IntegrityError, RevisionConflict) as exc:
        raise HTTPException(409, "账号或 Jellyfin 用户已存在") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.patch("/{member_id}", response_model=MemberRecord)
def update_member(
    member_id: str,
    body: MemberPatch,
    actor: Principal = Depends(require_member_admin),
):
    changes = body.model_dump(exclude_unset=True, exclude={"policy_revision"})
    if any(
        value is None and key != "jellyfin_user_id" for key, value in changes.items()
    ):
        raise HTTPException(422, "策略字段不能为空")
    try:
        return store().update_member(actor, member_id, changes, body.policy_revision)
    except PermissionError as exc:
        raise HTTPException(403, "需要管理员权限") from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except (RevisionConflict, IntegrityError) as exc:
        raise HTTPException(
            409,
            str(exc) if isinstance(exc, RevisionConflict) else "Jellyfin 用户已存在",
        ) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
