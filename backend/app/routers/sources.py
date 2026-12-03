"""Source configuration is administrator-only; raw candidate search is never available to children."""

import json
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from ..contracts import SourceSummary, SourceChange, SearchPage
from ..auth import Principal
from ..sources import SearchQuery
from ..source_store import SourceStore
from .auth import resolve_request, require_member_admin, store

router = APIRouter(prefix="/api/v1/sources", tags=["sources"])
SourceType = Literal[
    "prowlarr", "jackett", "torznab", "newznab", "webdav", "local", "manual"
]


class NewSource(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    type: SourceType
    config: dict
    allowed_roles: list[Literal["admin", "member"]] = Field(
        default=["admin", "member"], max_length=2
    )


class PatchSource(BaseModel):
    revision: int = Field(ge=1, strict=True)
    name: str | None = Field(default=None, min_length=1, max_length=100)
    config: dict | None = None
    enabled: bool | None = None
    allowed_roles: list[Literal["admin", "member"]] | None = Field(
        default=None, max_length=2
    )


@router.get("", response_model=list[SourceSummary])
def list_sources(actor: Principal = Depends(resolve_request)):
    return SourceStore(store().path).list_for(actor)


@router.post("", status_code=201, response_model=SourceChange)
def create(body: NewSource, actor: Principal = Depends(require_member_admin)):
    try:
        return SourceStore(store().path).save(actor, **body.model_dump())
    except ValueError:
        raise HTTPException(422, "来源配置不正确")
    except PermissionError:
        raise HTTPException(403, "需要管理员权限")


@router.patch("/{source_id}", response_model=SourceChange)
def update(
    source_id: str, body: PatchSource, actor: Principal = Depends(require_member_admin)
):
    repo = SourceStore(store().path)
    with repo.transaction() as con:
        repo.actor(con, actor)
        row = con.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()
        if not row:
            raise HTTPException(404, "来源不存在")
        if row["revision"] != body.revision:
            raise HTTPException(409, "来源已变化，请刷新")
        config = {**repo.decrypt(row["config_cipher"]), **(body.config or {})}
        values = {
            "id": source_id,
            "revision": body.revision,
            "name": body.name or row["name"],
            "type": row["type"],
            "config": config,
            "allowed_roles": (
                body.allowed_roles
                if body.allowed_roles is not None
                else json.loads(row["allowed_roles"])
            ),
        }
    try:
        result = repo.save(actor, **values)
        if body.enabled is not None:
            with repo.transaction() as con:
                con.execute(
                    "UPDATE sources SET enabled=? WHERE id=? AND revision=?",
                    (int(body.enabled), source_id, result["revision"]),
                )
        return result
    except ValueError:
        raise HTTPException(409, "来源配置或版本无效")


@router.get("/search", response_model=SearchPage)
async def search(
    q: str = Query(min_length=1, max_length=150),
    page: int = Query(default=1, ge=1, le=10000),
    page_size: int = Query(default=50, ge=1, le=100),
    min_size: int | None = Query(default=None, ge=0),
    max_size: int | None = Query(default=None, ge=0),
    language: str | None = None,
    resolution: str | None = None,
    policy_id: str | None = None,
    source_ids: list[str] = Query(default=[]),
    sort: Literal["relevance", "size", "seeders", "date"] = "relevance",
    actor: Principal = Depends(resolve_request),
):
    try:
        return await SourceStore(store().path).search(
            actor,
            SearchQuery(
                q,
                page,
                page_size,
                min_size,
                max_size,
                language,
                resolution,
                sort,
                policy_id,
            ),
            source_ids=source_ids,
        )
    except PermissionError:
        raise HTTPException(403, "此成员不能直接浏览资源来源")
    except ValueError:
        raise HTTPException(422, "搜索条件不正确")
