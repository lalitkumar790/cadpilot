"""HTTP integration tests for /, /health, and Streamable HTTP /mcp JSON-RPC."""
from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from freecad_mcp.app import create_app
from freecad_mcp.billing import EVENT_GENERATE, override_charge_fn
from freecad_mcp.storage import override_upload_fn

MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}


@pytest.mark.asyncio
async def test_root_readiness_probe_and_health():
    app = create_app(json_response=True)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        probe = await client.get("/", headers={"x-apify-container-server-readiness-probe": "1"})
        assert probe.status_code == 200
        assert probe.text == "OK"

        meta = await client.get("/")
        assert meta.status_code == 200
        body = meta.json()
        assert body["name"] == "cadpilot"
        assert len(body["tools"]) == 9
        assert body["arbitrary_python_exec"] is False

        health = await client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "healthy"


@pytest.mark.asyncio
async def test_mcp_tools_list_and_tools_call_forwards_billing_header():
    app = create_app(json_response=True)
    charge_calls: list[dict[str, Any]] = []
    upload_calls: list[tuple[str, int, str]] = []

    async def fake_charge(**kwargs: Any) -> None:
        charge_calls.append(kwargs)

    async def fake_upload(key: str, data: bytes, content_type: str) -> str:
        upload_calls.append((key, len(data), content_type))
        return f"https://api.apify.com/v2/key-value-stores/test/records/{key}"

    fake_response = {
        "ok": True,
        "active_object": "Box",
        "created_objects": ["Box"],
        "objects": [{"name": "Box", "label": "Box", "type": "Part::Box"}],
        "geometry": {
            "valid_brep": True,
            "volume_mm3": 8000.0,
            "bounding_box_mm": {"length_x": 20.0, "width_y": 20.0, "height_z": 20.0},
            "printable": True,
            "warnings": [],
        },
        "artifacts": [],
    }
    fake_raw_artifacts = [
        {
            "format": "step",
            "filename": "box.step",
            "size_bytes": 12,
            "content_type": "application/step",
            "data": b"ISO-10303-21",
        },
        {
            "format": "stl",
            "filename": "box.stl",
            "size_bytes": 8,
            "content_type": "model/stl",
            "data": b"solid bx",
        },
    ]

    # Run Starlette lifespan so StreamableHTTPSessionManager task group starts cleanly.
    async with app.app.app.router.lifespan_context(app.app.app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            init_resp = await client.post(
                "/mcp",
                headers=MCP_HEADERS,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "pytest", "version": "1.0"},
                    },
                },
            )
            assert init_resp.status_code == 200
            assert init_resp.json()["result"]["serverInfo"]["name"] == "cadpilot"

            list_resp = await client.post(
                "/mcp",
                headers=MCP_HEADERS,
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            )
            assert list_resp.status_code == 200
            tool_names = {t["name"] for t in list_resp.json()["result"]["tools"]}
            assert len(tool_names) == 9
            assert "create_primitive" in tool_names
            assert "validate_printability" in tool_names
            assert "run_python" not in tool_names

            with override_charge_fn(fake_charge), override_upload_fn(fake_upload), patch(
                "freecad_mcp.tools.cloud.DEFAULT_RUNNER.execute",
                new=AsyncMock(return_value=(fake_response, fake_raw_artifacts)),
            ):
                call_resp = await client.post(
                    "/mcp",
                    headers={**MCP_HEADERS, "X-Actor-Request-ID": "standby-req-999"},
                    json={
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {
                            "name": "create_primitive",
                            "arguments": {"shape": "box", "length": 20, "width": 20, "height": 20},
                        },
                    },
                )
            assert call_resp.status_code == 200
            result = call_resp.json()["result"]
            assert result.get("isError", False) is False
            payload = json.loads(result["content"][0]["text"])
            assert payload["billed_event"] == EVENT_GENERATE
            assert payload["charged"] is True
            assert len(payload["artifacts"]) == 2
            assert payload["artifacts"][0]["download_url"].startswith(
                "https://api.apify.com/v2/key-value-stores/"
            )

    assert charge_calls == [
        {
            "event_name": EVENT_GENERATE,
            "count": 1,
            "request_id": "standby-req-999",
        }
    ]
    assert {ct for _, _, ct in upload_calls} == {"application/step", "model/stl"}
