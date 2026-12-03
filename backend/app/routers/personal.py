from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from ..contracts import CalendarItem, FavoriteRecord, Snapshot, NotificationPreferences
from ..auth import Principal
from ..personal import PersonalStore
from ..calendar import calendar_for
from .auth import resolve_request, store

router = APIRouter(prefix="/api/v1/family", tags=["personal"])


def repo():
    return PersonalStore(store().path)


class Favorite(BaseModel):
    media_key: dict


class Read(BaseModel):
    last_sequence: int = Field(ge=0, strict=True)


class Preferences(BaseModel):
    enabled: bool = True
    email: str | None = None
    webhook: str | None = None
    quiet_start: int | None = Field(default=None, ge=0, lt=1440)
    quiet_end: int | None = Field(default=None, ge=0, lt=1440)
    timezone: str = "UTC"


def invalid(exc):
    if isinstance(exc, PermissionError):
        raise HTTPException(403, "内容超出成员权限")
    raise HTTPException(422, "个人设置或作品编号无效")


@router.get("/favorites", response_model=list[FavoriteRecord])
def favorites(actor: Principal = Depends(resolve_request)):
    return repo().favorites(actor)


@router.post("/favorites", response_model=FavoriteRecord)
def favorite(body: Favorite, actor: Principal = Depends(resolve_request)):
    try:
        return repo().favorite(actor, body.media_key)
    except (ValueError, PermissionError) as exc:
        invalid(exc)


@router.delete("/favorites")
def unfavorite(media_key: str, actor: Principal = Depends(resolve_request)):
    try:
        return repo().unfavorite(actor, media_key)
    except (ValueError, PermissionError) as exc:
        invalid(exc)


@router.get("/calendar", response_model=list[CalendarItem])
async def calendar(
    start: datetime, end: datetime, actor: Principal = Depends(resolve_request)
):
    try:
        return await calendar_for(repo(), actor, start, end)
    except ValueError:
        raise HTTPException(422, "请使用包含时区且不超过31天的日期范围")


@router.get("/tracking", response_model=list[Snapshot])
def tracking(actor: Principal = Depends(resolve_request)):
    return repo().tracking(actor)


@router.post("/notifications/read")
def read(body: Read, actor: Principal = Depends(resolve_request)):
    return repo().read_notifications(actor, body.last_sequence)


@router.get("/notification-preferences", response_model=NotificationPreferences)
def preferences(actor: Principal = Depends(resolve_request)):
    return repo().configure(actor, {})


@router.put("/notification-preferences", response_model=NotificationPreferences)
def configure(body: Preferences, actor: Principal = Depends(resolve_request)):
    try:
        return repo().configure(
            actor,
            {
                k: ("" if v is None and k in ("email", "webhook") else v)
                for k, v in body.model_dump(exclude_unset=True).items()
            },
        )
    except (ValueError, KeyError):
        raise HTTPException(422, "通知地址、时区或免打扰设置无效")


@router.get("/subscriptions/{subscription_id}/episodes")
async def episode_tracking(
    subscription_id: str, actor: Principal = Depends(resolve_request)
):
    from ..reconcile import subscription_episodes

    try:
        return await subscription_episodes(repo(), actor, subscription_id)
    except PermissionError:
        raise HTTPException(403, "不能访问该订阅")
    except ConnectionError:
        raise HTTPException(503, "引擎状态暂时不可用")
