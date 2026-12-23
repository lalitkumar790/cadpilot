"""Unit tests for multi-tenant X-Actor-Request-ID billing via contextvars."""
from __future__ import annotations

import asyncio
from typing import Any

import pytest

from freecad_mcp.billing import (
    EVENT_GENERATE,
    EVENT_QUERY,
    bind_request_id,
    charge_event,
    extract_actor_request_id,
    override_charge_fn,
)


def test_extract_actor_request_id():
    assert extract_actor_request_id(None) is None
    assert extract_actor_request_id("") is None
    assert extract_actor_request_id("   ") is None
    assert extract_actor_request_id("  req-abc-123  ") == "req-abc-123"


@pytest.mark.asyncio
async def test_charge_forwards_request_id_from_contextvars():
    calls: list[dict[str, Any]] = []

    async def fake_charge(**kwargs: Any) -> None:
        calls.append(kwargs)

    with override_charge_fn(fake_charge), bind_request_id("tenant-req-42"):
        charged = await charge_event(EVENT_GENERATE, count=1)

    assert charged is True
    assert calls == [
        {
            "event_name": EVENT_GENERATE,
            "count": 1,
            "request_id": "tenant-req-42",
        }
    ]


@pytest.mark.asyncio
async def test_charge_omits_request_id_when_unset():
    calls: list[dict[str, Any]] = []

    async def fake_charge(**kwargs: Any) -> None:
        calls.append(kwargs)

    with override_charge_fn(fake_charge), bind_request_id(None):
        charged = await charge_event(EVENT_QUERY, count=1)

    assert charged is True
    assert calls == [{"event_name": EVENT_QUERY, "count": 1}]
    assert "request_id" not in calls[0]


@pytest.mark.asyncio
async def test_charge_skipped_outside_apify(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("APIFY_IS_AT_HOME", raising=False)
    charged = await charge_event(EVENT_QUERY)
    assert charged is False


@pytest.mark.asyncio
async def test_charge_concurrent_tenant_isolation():
    calls: list[dict[str, Any]] = []

    async def fake_charge(**kwargs: Any) -> None:
        await asyncio.sleep(0.01)
        calls.append(kwargs)

    async def tenant_task(req_id: str, event: str) -> None:
        with bind_request_id(req_id):
            await asyncio.sleep(0.01)
            await charge_event(event)

    with override_charge_fn(fake_charge):
        await asyncio.gather(
            tenant_task("req-tenant-A", EVENT_GENERATE),
            tenant_task("req-tenant-B", EVENT_QUERY),
        )

    assert {"event_name": EVENT_GENERATE, "count": 1, "request_id": "req-tenant-A"} in calls
    assert {"event_name": EVENT_QUERY, "count": 1, "request_id": "req-tenant-B"} in calls
