"""ASGI / Starlette HTTP application for Apify Standby Streamable HTTP MCP mode."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Route

# Ensure tools, resources, and prompts are registered before building the HTTP app.
import freecad_mcp.prompts  # noqa: F401
import freecad_mcp.resources  # noqa: F401
import freecad_mcp.tools  # noqa: F401
from freecad_mcp.billing import bind_request_id
from freecad_mcp.catalog import CAPABILITIES
from freecad_mcp.server import SERVER_NAME, SERVER_VERSION, mcp_server


class ActorRequestIdMiddleware:
    """Pure ASGI middleware extracting ``X-Actor-Request-ID`` into ``contextvars``."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        request_id: str | None = None
        for raw_name, raw_value in scope.get("headers") or []:
            if raw_name.lower() == b"x-actor-request-id":
                request_id = raw_value.decode("latin-1")
                break

        with bind_request_id(request_id):
            await self.app(scope, receive, send)


async def _root_handler(request: Request) -> Response:
    if request.headers.get("x-apify-container-server-readiness-probe"):
        return PlainTextResponse("OK", status_code=200)
    return JSONResponse(
        {
            "name": SERVER_NAME,
            "version": SERVER_VERSION,
            "status": "ok",
            "transports": {
                "streamableHttp": "/mcp",
            },
            "tools": [
                "check_engine_status",
                "create_primitive",
                "build_cad_model",
                "boolean_operation",
                "transform_object",
                "apply_feature",
                "export_model",
                "inspect_model",
                "validate_printability",
            ],
            "resources": [
                "cadpilot://capabilities",
                "cadpilot://materials",
                "cadpilot://dfm-rules",
            ],
            "prompts": [
                "design-enclosure",
                "design-bracket",
                "audit-for-3d-print",
            ],
            "arbitrary_python_exec": False,
            "monetization": {
                "model": "pay-per-event",
                "events": CAPABILITIES["pricing_events"],
            },
        }
    )


async def _health_handler(_request: Request) -> Response:
    return JSONResponse(
        {
            "status": "healthy",
            "name": SERVER_NAME,
            "version": SERVER_VERSION,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    )


def create_app(*, json_response: bool = True) -> Starlette:
    """Build the stateless Streamable HTTP ``/mcp`` Starlette application."""
    mcp_app = mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=json_response,
        stateless_http=True,
        # Apify Standby sits behind a reverse proxy with custom *.apify.actor hosts.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    # Prepend metadata/readiness routes on the Starlette app so lifespan stays intact.
    mcp_app.routes.insert(0, Route("/health", endpoint=_health_handler, methods=["GET"]))
    mcp_app.routes.insert(0, Route("/", endpoint=_root_handler, methods=["GET"]))

    app: Any = ActorRequestIdMiddleware(mcp_app)
    app = CORSMiddleware(
        app,
        allow_origins=["*"],
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["Mcp-Session-Id"],
    )
    return app
