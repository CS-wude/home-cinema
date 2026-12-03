"""Personal task inspection and explicit retry of approved synchronization intent."""

import hashlib, json, time
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from ..contracts import TaskRecord
from ..auth import Principal, authorize_media
from ..personal import PersonalStore
from .auth import resolve_request, store

router = APIRouter(prefix="/api/v1/tasks", tags=["tasks"])


def version(row):
    return hashlib.sha256(
        json.dumps([row["state"], row["attempts"], row["updated_at"]]).encode()
    ).hexdigest()


def permitted(con, repo, principal, household=False):
    actor = repo.actor(con, principal)
    if household:
        if actor.role != "admin":
            raise PermissionError()
        con.execute(
            "INSERT INTO identity_audit(actor_id,target_id,action,created_at) VALUES(?,?,?,?)",
            (actor.user_id, "household", "tasks.inspect", time.time()),
        )
        return {
            r["id"]: True
            for r in con.execute(
                "SELECT id FROM jobs ORDER BY updated_at DESC LIMIT 100"
            )
        }
    ids = {}
    for row in con.execute(
        "SELECT r.task_id,r.media_key,c.rating,s.active,s.revision,r.scope,s.scope AS active_scope FROM media_requests r JOIN media_catalog c USING(media_key) LEFT JOIN subscriptions s ON s.user_id=r.requester_id AND s.media_key=r.media_key WHERE r.requester_id=? AND r.task_id IS NOT NULL",
        (actor.user_id,),
    ):
        try:
            authorize_media(actor, rating=row["rating"])
        except PermissionError:
            continue
        ids[row["task_id"]] = bool(
            row["active"] and row["scope"] == row["active_scope"]
        )
    if actor.role != "child":
        for row in con.execute(
            "SELECT id FROM source_transfers WHERE user_id=?", (actor.user_id,)
        ):
            ids[row[0]] = False
    for row in con.execute(
        "SELECT j.id FROM jobs j JOIN offline_grants g ON j.operation_key='offline:'||g.id WHERE g.user_id=? AND g.policy_revision=?",
        (actor.user_id, actor.policy_revision),
    ):
        ids[row[0]] = False
    return ids


def public(row, retry):
    return {
        key: row[key]
        for key in (
            "id",
            "kind",
            "state",
            "attempts",
            "error_code",
            "created_at",
            "updated_at",
        )
    } | {
        "needs_reconcile": bool(row["needs_reconcile"]),
        "version": version(row),
        "can_retry": bool(
            retry
            and row["kind"] == "sync_subscription"
            and row["state"] in ("failed", "retry_wait")
        ),
    }


@router.get("", response_model=list[TaskRecord])
def listing(household: bool = False, actor: Principal = Depends(resolve_request)):
    repo = PersonalStore(store().path)
    with repo.transaction() as con:
        try:
            ids = permitted(con, repo, actor, household)
        except PermissionError:
            raise HTTPException(403, "需要管理员明确选择家庭任务范围")
        rows = []
        keys = list(ids)
        for offset in range(0, len(keys), 500):
            group = keys[offset : offset + 500]
            rows.extend(
                con.execute(
                    "SELECT * FROM jobs WHERE id IN ("
                    + ",".join("?" for _ in group)
                    + ") ORDER BY updated_at DESC LIMIT 100",
                    group,
                ).fetchall()
            )
        return [
            public(row, ids[row["id"]])
            for row in sorted(rows, key=lambda r: r["updated_at"], reverse=True)[:100]
        ]


class Retry(BaseModel):
    version: str = Field(min_length=64, max_length=64)


@router.post("/{id}/retry", response_model=TaskRecord)
def retry(
    id: str,
    body: Retry,
    household: bool = False,
    actor: Principal = Depends(resolve_request),
):
    repo = PersonalStore(store().path)
    with repo.transaction() as con:
        try:
            ids = permitted(con, repo, actor, household)
        except PermissionError:
            raise HTTPException(403, "需要管理员权限")
        if id not in ids:
            raise HTTPException(404, "任务不存在")
        row = con.execute("SELECT * FROM jobs WHERE id=?", (id,)).fetchone()
        if (
            not row
            or not public(row, ids[id])["can_retry"]
            or version(row) != body.version
        ):
            raise HTTPException(409, "任务状态已变化，或需要从下载入口重新创建授权")
        con.execute(
            "UPDATE jobs SET state='pending',attempts=0,needs_reconcile=1,next_run_at=?,lease_until=NULL,worker_id=NULL,lease_token=NULL,error_code=NULL,updated_at=? WHERE id=?",
            (time.time(), time.time(), id),
        )
        return public(
            con.execute("SELECT * FROM jobs WHERE id=?", (id,)).fetchone(), True
        )
