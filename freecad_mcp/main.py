"""Entry point for CADPilot MCP Server.

Modes:
- ``http`` (default on Apify Standby or when ``CADPILOT_TRANSPORT=http``):
  Serves stateless Streamable HTTP ``/mcp`` and ``/health`` via Uvicorn.
- ``stdio`` (when ``CADPILOT_TRANSPORT=stdio``):
  Serves MCP over stdio for local development.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys

import uvicorn

# Import tools, resources, and prompts before starting any transport.
import freecad_mcp.prompts  # noqa: F401
import freecad_mcp.resources  # noqa: F401
import freecad_mcp.tools  # noqa: F401
from freecad_mcp.app import create_app
from freecad_mcp.server import mcp_server

logger = logging.getLogger("freecad_mcp.main")


def _is_at_home() -> bool:
    return os.environ.get("APIFY_IS_AT_HOME", "").strip().lower() in {"1", "true"}


async def _serve_http() -> None:
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(
        os.environ.get("ACTOR_WEB_SERVER_PORT")
        or os.environ.get("PORT")
        or "3000"
    )
    app = create_app(json_response=True)
    config = uvicorn.Config(app, host=host, port=port, log_level="info")
    server = uvicorn.Server(config)

    if _is_at_home():
        from apify import Actor

        async with Actor:
            logger.info("Starting CADPilot Apify Standby MCP server on %s:%d", host, port)
            await server.serve()
    else:
        logger.info("Starting CADPilot local HTTP MCP server on %s:%d (billing disabled)", host, port)
        await server.serve()


def run() -> None:
    transport = os.environ.get("CADPILOT_TRANSPORT", "http").strip().lower()
    try:
        if transport == "stdio":
            mcp_server.run(transport="stdio")
        else:
            asyncio.run(_serve_http())
    except KeyboardInterrupt:
        sys.exit(0)
    except Exception:
        logger.exception("cadpilot server crashed")
        sys.exit(1)


if __name__ == "__main__":
    run()
