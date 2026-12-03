import base64
import time
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from cryptography.hazmat.primitives.asymmetric.ec import (
    EllipticCurvePublicKey,
    SECP256R1,
)
from ..auth import Principal
from ..notifications import NotificationStore
from ..push import capabilities, validate_endpoint
from .auth import resolve_request, store
from .offline import device, require_registration_session

router = APIRouter(prefix="/api/v1/push", tags=["push"])


class Keys(BaseModel):
    p256dh: str = Field(pattern=r"^[A-Za-z0-9_-]{87}=?$")
    auth: str = Field(pattern=r"^[A-Za-z0-9_-]{22}(==)?$")


class Subscription(BaseModel):
    endpoint: str = Field(max_length=4096)
    keys: Keys


class Registration(BaseModel):
    device_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,200}$")
    subscription: Subscription


@router.get("/capabilities")
def available(actor: Principal = Depends(resolve_request)):
    return capabilities()


@router.post("/web")
def subscribe(
    body: Registration, request: Request, actor: Principal = Depends(resolve_request)
):
    device(request, body.device_id)
    if not capabilities()["web_enabled"]:
        raise HTTPException(409, "Web Push 尚未启用")
    try:
        validate_endpoint(body.subscription.endpoint)
        key = base64.urlsafe_b64decode(body.subscription.keys.p256dh + "==")
        EllipticCurvePublicKey.from_encoded_point(SECP256R1(), key)
    except ValueError:
        raise HTTPException(422, "订阅地址或密钥无效")
    repo = NotificationStore(store().path)
    with repo.transaction() as con:
        require_registration_session(con, request, actor, body.device_id)
        con.execute(
            """INSERT INTO web_push_devices VALUES(?,?,?,?) ON CONFLICT(user_id,device_id)
            DO UPDATE SET token_cipher=excluded.token_cipher""",
            (
                actor.user_id,
                body.device_id,
                repo.encrypt(body.subscription.model_dump()),
                time.time(),
            ),
        )
    return {"id": body.device_id}


@router.delete("/web/{id}", status_code=204)
def unsubscribe(id: str, request: Request, actor: Principal = Depends(resolve_request)):
    device(request, id)
    with store().transaction() as con:
        con.execute(
            "DELETE FROM web_push_devices WHERE user_id=? AND device_id=?",
            (actor.user_id, id),
        )
