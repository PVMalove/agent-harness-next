"""The console FastAPI application: plain-text pages, /ws and the security middleware."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, Response
from starlette.exceptions import HTTPException

from harness.orchestration.core.logging_context import log_guard_event

from ..domain.batch_logs import (
    BatchLogInvalid,
    BatchLogLedgerUnavailable,
    BatchLogNotFound,
)
from . import Runtime
from .admission import download_authenticated
from .security import REJECTED, SecurityMiddleware
from .static import mount_static
from .websocket import register_websocket

PAGE = "Console server\n"
_logger = logging.getLogger("harness.console.backend.api.app")
_SOURCE_CONTEXT = "harness.console.backend.api.app"


def create_app(runtime: Runtime) -> FastAPI:
    app = FastAPI(
        title="Harness console server",
        version="1",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        debug=False,
    )

    @app.exception_handler(HTTPException)
    async def rejected(request: Request, exc: HTTPException) -> PlainTextResponse:
        # Log only status, method, and path — never query_string, Cookie, or Authorization.
        log_guard_event(
            _logger,
            "http.exception",
            "HTTP exception %s %s -> %s",
            request.method,
            request.url.path,
            exc.status_code,
            level=logging.WARNING,
            source_context=_SOURCE_CONTEXT,
            status=exc.status_code,
            method=request.method,
            path=request.url.path,
        )
        return PlainTextResponse(REJECTED.decode(), status_code=exc.status_code)

    async def page() -> PlainTextResponse:
        return PlainTextResponse(PAGE)

    app.add_api_route(
        "/health/live",
        page,
        methods=["GET"],
        response_class=PlainTextResponse,
        summary="Liveness of the console server",
        operation_id="health_live",
    )

    async def batch_logs_zip(request: Request, batch_id: str) -> Response:
        if not download_authenticated(request.headers.raw, runtime.port, runtime.token):
            return PlainTextResponse(REJECTED.decode(), status_code=401)
        service = runtime.router.batch_logs
        if service is None:
            return PlainTextResponse("Batch logs unavailable\n", status_code=503)
        try:
            archive = await service.archive(batch_id)
        except BatchLogInvalid:
            return PlainTextResponse("Invalid batch id\n", status_code=400)
        except BatchLogNotFound:
            return PlainTextResponse("Batch not found\n", status_code=404)
        except BatchLogLedgerUnavailable:
            return PlainTextResponse("Ledger unavailable\n", status_code=503)
        return Response(
            content=archive.data,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{archive.filename}"',
            },
        )

    app.add_api_route("/health/live", page, methods=["HEAD"], include_in_schema=False)
    app.add_api_route(
        "/api/batches/{batch_id}/logs.zip",
        batch_logs_zip,
        methods=["GET"],
        summary="Download redacted logs of a batch as a zip archive",
        operation_id="batch_logs_zip",
    )
    register_websocket(app, runtime)
    # Registered last: /health/live, /api/* and /ws keep priority over the build mounted at "/".
    if not mount_static(app, runtime):
        app.add_api_route("/", page, methods=["GET", "HEAD"], include_in_schema=False)
    app.add_middleware(SecurityMiddleware, runtime=runtime)
    return app
