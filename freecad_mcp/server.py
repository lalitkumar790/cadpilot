"""Core MCP server instance for CADPilot Headless FreeCAD Cloud MCP Server."""
from __future__ import annotations

import logging

from mcp.server.mcpserver import MCPServer

from freecad_mcp import __version__

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("freecad_mcp")

SERVER_NAME = "cadpilot"
SERVER_VERSION = __version__

mcp_server = MCPServer(
    name=SERVER_NAME,
    title="CADPilot Headless FreeCAD MCP Server",
    description=(
        "Stateless, multi-tenant headless FreeCAD MCP server for parametric 3D modeling, "
        "boolean/feature operations, printability/DFM validation, and STEP/STL/FCStd export "
        "via Apify Key-Value Store."
    ),
    version=SERVER_VERSION,
    website_url="https://apify.com/sikarwar_lalit/cadpilot",
    instructions=(
        "CADPilot runs headless FreeCAD in isolated per-request sandboxes. "
        "Every geometry tool returns Apify Key-Value Store download URLs (.fcstd, .step, .stl) "
        "along with bounding-box, volume, mass, and 3D-printability/DFM diagnostics. "
        "Chain multi-step edits by passing the returned .fcstd download_url as source_fcstd_url "
        "into follow-up calls, or build complete parts atomically with build_cad_model."
    ),
)
