"""MCP Resources exposing CADPilot capabilities, material library, and DFM rules."""
from __future__ import annotations

import json

from freecad_mcp.catalog import CAPABILITIES, DEFAULT_DFM_RULES, MATERIALS
from freecad_mcp.server import mcp_server


@mcp_server.resource(
    "cadpilot://capabilities",
    name="capabilities",
    title="CADPilot Cloud Capabilities",
    description="Supported primitives, booleans, transforms, features, export formats, and PPE pricing.",
    mime_type="application/json",
)
def get_capabilities() -> str:
    return json.dumps(CAPABILITIES, indent=2)


@mcp_server.resource(
    "cadpilot://materials",
    name="materials",
    title="Engineering Material Densities & Print Guidelines",
    description="Densities (g/cm³), manufacturing processes, minimum walls, and clearances for common materials.",
    mime_type="application/json",
)
def get_materials() -> str:
    return json.dumps(MATERIALS, indent=2)


@mcp_server.resource(
    "cadpilot://dfm-rules",
    name="dfm-rules",
    title="3D-Printability & DFM Validation Rules",
    description="Default build volume, wall thickness, tolerance, and mesh integrity checks.",
    mime_type="application/json",
)
def get_dfm_rules() -> str:
    return json.dumps(DEFAULT_DFM_RULES, indent=2)
