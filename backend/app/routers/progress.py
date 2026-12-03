from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from ..contracts import ProgressRecord
from ..auth import Principal
from ..progress import ProgressStore
from .auth import resolve_request, store

router = APIRouter(prefix="/api/v1", tags=["progress"])


class Update(BaseModel):
    item_id: str = Field(min_length=1, max_length=64)
    session_id: str = Field(min_length=1, max_length=128)
    device_id: str = Field(min_length=1, max_length=200)
    sequence: int = Field(ge=0, le=2**63 - 1, strict=True)
    position_ticks: int = Field(ge=0, le=2**63 - 1, strict=True)
    duration_ticks: int = Field(ge=0, le=2**63 - 1, strict=True)
    finished: bool = Field(default=False, strict=True)


@router.post("/progress", response_model=ProgressRecord)
async def save(body: Update, actor: Principal = Depends(resolve_request)):
    from ..playback import get_authorized_session

    await get_authorized_session(body.session_id, actor)
    try:
        return ProgressStore(store().path).save_progress(actor, body.model_dump())
    except PermissionError:
        raise HTTPException(403, "播放会话不可访问")
    except ValueError:
        raise HTTPException(422, "播放进度无效")


@router.get("/me/progress", response_model=list[ProgressRecord])
async def progress(actor: Principal = Depends(resolve_request)):
    import asyncio
    from ..playback import entitled_item

    semaphore = asyncio.Semaphore(4)

    async def permitted(row):
        async with semaphore:
            try:
                await entitled_item(actor, row["item_id"])
                return row
            except HTTPException as exc:
                if exc.status_code in (401, 403, 404):
                    return None
                raise

    rows = ProgressStore(store().path).list_progress(actor)
    return [
        row for row in await asyncio.gather(*(permitted(row) for row in rows)) if row
    ]
