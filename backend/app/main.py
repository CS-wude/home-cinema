"""Application factory with legacy compatibility and versioned API boundaries."""

from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from fastapi.responses import JSONResponse
from .config import Settings, current_settings
from .contracts import ErrorEnvelope, ApiError
from .db import migrate_database
from .routers import legacy
from .routers.capabilities import router as capabilities_router
from .routers.tasks import router as tasks_router
from .routers.push import router as push_router
from .routers.rules import router as rules_router
from .routers.images import router as images_router
from .routers.transfers import router as transfers_router
from .routers.storage import router as storage_router
from .routers.offline import router as offline_router
from .routers.personal import router as personal_router
from .routers.sources import router as sources_router
from .routers.playback import router as playback_router
from .routers.progress import router as progress_router
from .routers.family import router as family_router
from .routers.members import router as members_router
from .routers.auth import router as auth_router, require_admin


def create_app(settings: Settings | None = None) -> FastAPI:
    application = FastAPI(title="幕间 · 家庭影院", version="0.2.0")
    mounts = []
    for route in legacy.app.router.routes[4:]:
        if not isinstance(route, APIRoute):
            mounts.append(route)
            continue
        application.add_api_route(
            route.path,
            route.endpoint,
            methods=list(route.methods),
            dependencies=route.dependencies,
            response_model=route.response_model,
            operation_id=route.unique_id,
            name=route.name,
        )
        application.add_api_route(
            "/api/v1" + route.path.removeprefix("/api"),
            route.endpoint,
            methods=list(route.methods),
            dependencies=route.dependencies,
            response_model=route.response_model,
            operation_id=route.name + "_v1",
            name=route.name + "_v1",
            responses={
                code: {"model": ErrorEnvelope}
                for code in (401, 403, 404, 422, 502, 503, 504)
            },
        )
    application.include_router(playback_router)
    application.include_router(progress_router)
    application.include_router(offline_router)
    application.include_router(storage_router)
    application.include_router(transfers_router)
    application.include_router(images_router)
    application.include_router(rules_router)
    application.include_router(push_router)
    application.include_router(tasks_router)
    application.include_router(capabilities_router)
    application.include_router(sources_router)
    application.include_router(family_router)
    application.include_router(personal_router)
    application.include_router(auth_router)
    application.include_router(members_router)
    application.dependency_overrides[legacy.authorize] = require_admin
    application.router.routes.extend(mounts)

    @application.exception_handler(HTTPException)
    async def http_error(request, exc):
        if request.url.path.startswith("/api/v1/"):
            codes = {
                401: "unauthorized",
                403: "forbidden",
                404: "not_found",
                422: "invalid_request",
                502: "upstream_error",
                503: "unavailable",
                504: "upstream_timeout",
            }
            body = ErrorEnvelope(
                error=ApiError(
                    code=codes.get(exc.status_code, "request_failed"),
                    message=exc.detail if isinstance(exc.detail, str) else "请求失败",
                    retryable=exc.status_code in (502, 503, 504),
                )
            ).model_dump()
        else:
            body = {"detail": exc.detail}
        return JSONResponse(body, status_code=exc.status_code, headers=exc.headers)

    @application.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        if request.url.path.startswith("/api/v1/"):
            return JSONResponse(
                ErrorEnvelope(
                    error=ApiError(
                        code="invalid_request",
                        message="请求参数不正确",
                        retryable=False,
                    )
                ).model_dump(),
                status_code=422,
            )
        # Never reflect input values that may contain credentials.
        return JSONResponse({"detail": "请求参数不正确"}, status_code=422)

    @application.middleware("http")
    async def private_responses(request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "private, no-store"
            response.headers["Vary"] = "Cookie, Authorization"
        else:
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' blob:; worker-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
            )
        actor = getattr(request.state, "principal", None)
        if (
            actor
            and actor.role == "admin"
            and request.method not in ("GET", "HEAD", "OPTIONS")
        ):
            from .routers.auth import store as auth_store

            with auth_store().transaction() as con:
                con.execute(
                    "INSERT INTO identity_audit(actor_id,target_id,action,created_at) VALUES(?,?,?,?)",
                    (
                        actor.user_id,
                        "administration",
                        (
                            request.method + " " + request.scope.get("route").path
                            if request.scope.get("route")
                            else request.method + " api"
                        ),
                        __import__("time").time(),
                    ),
                )
        return response

    if settings is not None:
        migrate_database(settings.database_path)
        application.state.settings = settings

        @application.middleware("http")
        async def configure_request(request, call_next):
            token = current_settings.set(settings)
            try:
                return await call_next(request)
            finally:
                current_settings.reset(token)

    return application


app = create_app()
