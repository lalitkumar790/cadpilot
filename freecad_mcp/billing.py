"""Multi-tenant Apify Pay-Per-Event (PPE) billing with contextvars propagation."""
from __future__ import annotations

import contextlib
import contextvars
import os
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

# Stores incoming X-Actor-Request-ID per HTTP request across async tool execution.
_request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "cadpilot_actor_request_id", default=None
)

# Optional test/runtime override for Actor.charge.
ChargeFn = Callable[..., Awaitable[Any]]
_charge_fn_var: contextvars.ContextVar[ChargeFn | None] = contextvars.ContextVar(
    "cadpilot_charge_fn", default=None
)

EVENT_QUERY = "cad-query"
EVENT_GENERATE = "cad-generate"


def extract_actor_request_id(value: str | None) -> str | None:
    """Return a trimmed non-empty ``X-Actor-Request-ID`` header value or ``None``."""
    if not isinstance(value, str):
        return None
    trimmed = value.strip()
    return trimmed if trimmed else None


def get_current_request_id() -> str | None:
    """Return the active ``X-Actor-Request-ID`` for the current async context."""
    return _request_id_var.get()


@contextlib.contextmanager
def bind_request_id(request_id: str | None) -> Iterator[None]:
    """Bind ``X-Actor-Request-ID`` for the duration of a request context."""
    token = _request_id_var.set(extract_actor_request_id(request_id))
    try:
        yield
    finally:
        _request_id_var.reset(token)


@contextlib.contextmanager
def override_charge_fn(charge_fn: ChargeFn | None) -> Iterator[None]:
    """Temporarily override charging (used by unit/integration tests)."""
    token = _charge_fn_var.set(charge_fn)
    try:
        yield
    finally:
        _charge_fn_var.reset(token)


def is_billing_active() -> bool:
    """True when running inside Apify with PPE billing enabled."""
    ppe_enabled = os.environ.get("APIFY_PAY_PER_EVENT_ENABLED", "true").strip().lower() != "false"
    is_at_home = os.environ.get("APIFY_IS_AT_HOME", "").strip().lower() in {"1", "true"}
    return ppe_enabled and is_at_home


async def charge_event(
    event_name: str,
    *,
    count: int = 1,
    request_id: str | None = None,
    charge_fn: ChargeFn | None = None,
) -> bool:
    """Charge an Apify Pay-Per-Event item for the current tenant request.

    - Forwards ``request_id`` from the explicit argument or ``contextvars``
      when present (multi-tenant Standby / Server Actor mode).
    - Omits ``request_id`` entirely when unset (local / single-tenant runs).
    - Skips charging when running outside Apify unless a custom ``charge_fn``
      is injected.
    """
    resolved_request_id = (
        extract_actor_request_id(request_id)
        if request_id is not None
        else get_current_request_id()
    )
    active_charge_fn = charge_fn or _charge_fn_var.get()

    kwargs: dict[str, Any] = {"event_name": event_name, "count": count}
    if resolved_request_id is not None:
        kwargs["request_id"] = resolved_request_id

    if active_charge_fn is not None:
        await active_charge_fn(**kwargs)
        return True

    if not is_billing_active():
        return False

    from apify import Actor

    await Actor.charge(**kwargs)
    return True
