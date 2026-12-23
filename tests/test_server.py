"""Smoke tests verifying the 9 cloud tools, 3 resources, and 3 prompts."""
import asyncio
import json

import freecad_mcp.prompts  # noqa: F401
import freecad_mcp.resources  # noqa: F401
import freecad_mcp.tools  # noqa: F401
from freecad_mcp.server import mcp_server

EXPECTED_TOOLS = {
    "check_engine_status",
    "create_primitive",
    "build_cad_model",
    "boolean_operation",
    "transform_object",
    "apply_feature",
    "export_model",
    "inspect_model",
    "validate_printability",
}

EXPECTED_RESOURCES = {
    "cadpilot://capabilities",
    "cadpilot://materials",
    "cadpilot://dfm-rules",
}

EXPECTED_PROMPTS = {
    "design-enclosure",
    "design-bracket",
    "audit-for-3d-print",
}


def test_exact_cloud_tools_registered():
    tools = asyncio.run(mcp_server.list_tools())
    names = {t.name for t in tools}
    assert names == EXPECTED_TOOLS
    assert "run_python" not in names


def test_resources_registered_and_valid_json():
    resources = asyncio.run(mcp_server.list_resources())
    uris = {str(r.uri) for r in resources}
    assert uris == EXPECTED_RESOURCES
    for uri in EXPECTED_RESOURCES:
        contents = asyncio.run(mcp_server.read_resource(uri))
        assert contents
        parsed = json.loads(contents[0].content)
        assert isinstance(parsed, dict)


def test_prompts_registered():
    prompts = asyncio.run(mcp_server.list_prompts())
    names = {p.name for p in prompts}
    assert names == EXPECTED_PROMPTS
