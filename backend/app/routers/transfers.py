from typing import Literal
import httpx
from ..contracts import TransferRecord
from ..config import current_settings
from ..transfers import import_staged
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from .auth import require_member_admin, resolve_request, store
from ..transfers import TransferStore

router = APIRouter(prefix="/api/v1/transfers", tags=["transfers"])


class Submission(BaseModel):
    candidate_id: str = Field(min_length=1, max_length=128)


def invoke(method, actor, *args):
    try:
        return getattr(TransferStore(store().path), method)(actor, *args)
    except PermissionError:
        raise HTTPException(403, "资源不可访问")
    except ValueError:
        raise HTTPException(409, "任务状态已变化")


@router.get("", response_model=list[TransferRecord])
def listing(actor=Depends(resolve_request)):
    return invoke("owned", actor)


@router.post("", status_code=202, response_model=TransferRecord)
def submit(body: Submission, actor=Depends(resolve_request)):
    return invoke("submit", actor, body.candidate_id)


@router.post("/{key}/retry", response_model=TransferRecord)
def retry(key: str, actor=Depends(resolve_request)):
    return invoke("owned", actor, key, "retry")


@router.post("/{key}/cancel", response_model=TransferRecord)
def cancel(key: str, actor=Depends(resolve_request)):
    return invoke("owned", actor, key, "cancel")


class Episode(BaseModel):
    order: Literal["aired"]
    season: int = Field(ge=0)
    episode: int = Field(ge=1)


class Import(BaseModel):
    media_key: dict
    episode_key: Episode | None = None


@router.post("/{key}/import", status_code=202)
def request_import(key: str, body: Import, actor=Depends(require_member_admin)):
    try:
        return import_staged(
            current_settings.get(),
            actor,
            key,
            body.media_key,
            body.episode_key.model_dump() if body.episode_key else None,
        )
    except PermissionError:
        raise HTTPException(403, "需要管理员权限")
    except (ValueError, KeyError, OSError, httpx.HTTPError):
        raise HTTPException(409, "导入尚未确认")
