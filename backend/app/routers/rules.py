"""Revision-checked household quality policy administration."""

import json
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator

from ..rules import read_policy, profile_available
from ..subscriptions import FamilyStore
from .auth import require_member_admin, resolve_request, store

router = APIRouter(prefix="/api/v1/rules", tags=["rules"])


class Policy(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    kind: Literal["tv", "movie"]
    quality_profile_id: int = Field(gt=0, strict=True)
    min_size: int | None = Field(default=None, ge=0)
    max_size: int | None = Field(default=None, ge=0)
    languages: list[str] = Field(default_factory=list)
    resolutions: list[str] = Field(default_factory=list)
    subtitle_languages: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_predicate(self):
        if (
            self.min_size is not None
            and self.max_size is not None
            and self.min_size > self.max_size
        ):
            raise ValueError("Invalid size interval")
        for entries in (self.languages, self.resolutions, self.subtitle_languages):
            if any(not entry.strip() for entry in entries):
                raise ValueError("Empty policy term")
        return self


class Patch(BaseModel):
    revision: int = Field(ge=1)
    enabled: bool
    definition: Policy | None = None


def record(con, actor, policy_id):
    policy = read_policy(con, policy_id)
    con.execute(
        "INSERT INTO quality_policy_history VALUES(?,?,?,?)",
        (policy_id, policy["revision"], actor.user_id, json.dumps(policy)),
    )
    return policy


def definition(body):
    return json.dumps(
        dict(body.model_dump(), engine="sonarr" if body.kind == "tv" else "radarr")
    )


@router.get("")
def list_policies(actor=Depends(resolve_request)):
    repo = FamilyStore(store().path)
    with repo.transaction() as con:
        actor = repo.actor(con, actor)
        return [
            read_policy(con, row[0])
            for row in con.execute(
                "SELECT id FROM quality_policies WHERE enabled=1 OR ?='admin' ORDER BY rowid",
                (actor.role,),
            )
        ]


@router.post("", status_code=201)
def create(body: Policy, actor=Depends(require_member_admin)):
    repo = FamilyStore(store().path)
    with repo.transaction() as con:
        repo.actor(con, actor)
        key = uuid.uuid4().hex
        con.execute(
            "INSERT INTO quality_policies VALUES(?,1,1,?)", (key, definition(body))
        )
        return record(con, actor, key)


@router.patch("/{policy_id}")
def change(policy_id: str, body: Patch, actor=Depends(require_member_admin)):
    repo = FamilyStore(store().path)
    with repo.transaction() as con:
        repo.actor(con, actor)
        updated = con.execute(
            "UPDATE quality_policies SET revision=revision+1,enabled=?,definition=coalesce(?,definition) WHERE id=? AND revision=?",
            (
                body.enabled,
                definition(body.definition) if body.definition else None,
                policy_id,
                body.revision,
            ),
        )
        if not updated.rowcount:
            raise HTTPException(409, "规则版本已变化")
        return record(con, actor, policy_id)


@router.post("/{policy_id}/check")
async def check(policy_id: str, actor=Depends(require_member_admin)):
    repo = FamilyStore(store().path)
    with repo.transaction() as con:
        repo.actor(con, actor)
        try:
            policy = read_policy(con, policy_id)
        except ValueError:
            raise HTTPException(404, "规则不存在")
    try:
        return {"available": await profile_available(policy)}
    except ConnectionError:
        raise HTTPException(502, "引擎配置无法验证")
