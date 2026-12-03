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
    application.include_router(auth_router)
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
