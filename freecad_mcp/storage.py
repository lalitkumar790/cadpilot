"""Apify Key-Value Store artifact upload and SSRF-guarded FCStd downloader."""
from __future__ import annotations

import contextlib
import contextvars
import ipaddress
import os
import re
import socket
import uuid
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

MAX_INPUT_BYTES = int(os.environ.get("CADPILOT_MAX_INPUT_BYTES", str(25 * 1024 * 1024)))
DOWNLOAD_TIMEOUT_SECONDS = float(os.environ.get("CADPILOT_DOWNLOAD_TIMEOUT", "15"))
_SAFE_KEY_RE = re.compile(r"[^A-Za-z0-9._-]+")

UploadFn = Callable[[str, bytes, str], Awaitable[str]]
_upload_fn_var: contextvars.ContextVar[UploadFn | None] = contextvars.ContextVar(
    "cadpilot_upload_fn", default=None
)


class StorageError(RuntimeError):
    """Raised when artifact upload or source CAD download fails."""


@contextlib.contextmanager
def override_upload_fn(upload_fn: UploadFn | None) -> Iterator[None]:
    """Temporarily override KV Store uploads (used by unit/integration tests)."""
    token = _upload_fn_var.set(upload_fn)
    try:
        yield
    finally:
        _upload_fn_var.reset(token)


def _is_at_home() -> bool:
    return os.environ.get("APIFY_IS_AT_HOME", "").strip().lower() in {"1", "true"}


def _sanitize_key(filename: str) -> str:
    cleaned = _SAFE_KEY_RE.sub("_", filename.strip()).strip("_.")
    return cleaned or "artifact.bin"


def make_artifact_key(filename: str) -> str:
    """Create a collision-free, tenant-isolated Key-Value Store key."""
    return f"cadpilot_{uuid.uuid4().hex[:16]}_{_sanitize_key(filename)}"


async def upload_artifacts(artifacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Upload binary CAD artifacts to Apify Key-Value Store and return metadata + URLs.

    On Apify (or when an upload override is bound), each artifact is stored via
    ``Actor.set_value`` (and its public URL resolved via the default Key-Value
    Store). Outside Apify with no override, optional ``CADPILOT_LOCAL_ARTIFACT_DIR``
    can persist files locally; otherwise URLs are omitted safely.
    """
    if not artifacts:
        return []

    upload_fn = _upload_fn_var.get()
    published: list[dict[str, Any]] = []

    if upload_fn is not None:
        for art in artifacts:
            key = make_artifact_key(art["filename"])
            url = await upload_fn(key, art["data"], art["content_type"])
            published.append(
                {
                    "format": art["format"],
                    "filename": art["filename"],
                    "key": key,
                    "content_type": art["content_type"],
                    "size_bytes": art["size_bytes"],
                    "download_url": url,
                }
            )
        return published

    if _is_at_home():
        from apify import Actor

        kvs = await Actor.open_key_value_store()
        for art in artifacts:
            key = make_artifact_key(art["filename"])
            await Actor.set_value(key, art["data"], content_type=art["content_type"])
            public_url = await kvs.get_public_url(key)
            published.append(
                {
                    "format": art["format"],
                    "filename": art["filename"],
                    "key": key,
                    "content_type": art["content_type"],
                    "size_bytes": art["size_bytes"],
                    "download_url": public_url,
                }
            )
        return published

    local_dir_env = os.environ.get("CADPILOT_LOCAL_ARTIFACT_DIR", "").strip()
    local_dir = Path(local_dir_env) if local_dir_env else None
    if local_dir is not None:
        local_dir.mkdir(parents=True, exist_ok=True)

    for art in artifacts:
        key = make_artifact_key(art["filename"])
        url: str | None = None
        if local_dir is not None:
            dest = local_dir / key
            dest.write_bytes(art["data"])
            url = dest.resolve().as_uri()
        published.append(
            {
                "format": art["format"],
                "filename": art["filename"],
                "key": key,
                "content_type": art["content_type"],
                "size_bytes": art["size_bytes"],
                "download_url": url,
                "note": (
                    "Running outside Apify (APIFY_IS_AT_HOME not set); "
                    "public download URLs are generated automatically on Apify Standby."
                    if url is None
                    else "Saved to CADPILOT_LOCAL_ARTIFACT_DIR."
                ),
            }
        )
    return published


def validate_source_url(url: str) -> str:
    """Validate that a remote ``source_fcstd_url`` is safe to fetch (SSRF guard)."""
    raw = (url or "").strip()
    parsed = urlparse(raw)
    allow_local = os.environ.get("CADPILOT_ALLOW_LOCAL_URLS", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }

    allowed_schemes = {"https", "http"} if allow_local else {"https"}
    if parsed.scheme.lower() not in allowed_schemes:
        raise StorageError(
            f"Unsupported URL scheme '{parsed.scheme}'. Only HTTPS URLs are allowed."
        )
    if not parsed.hostname:
        raise StorageError("source_fcstd_url must include a valid hostname.")

    if not allow_local:
        try:
            infos = socket.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise StorageError(f"Could not resolve hostname '{parsed.hostname}': {exc}") from exc
        for info in infos:
            ip_str = info[4][0]
            ip = ipaddress.ip_address(ip_str)
            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_reserved
                or ip.is_multicast
                or ip.is_unspecified
            ):
                raise StorageError(
                    f"Blocked private/reserved address resolved from '{parsed.hostname}'."
                )
    return raw


async def download_fcstd(url: str) -> bytes:
    """Safely download a ``.FCStd`` file from ``url`` with size and timeout limits."""
    safe_url = validate_source_url(url)
    chunks: list[bytes] = []
    total = 0

    try:
        async with httpx.AsyncClient(
            timeout=DOWNLOAD_TIMEOUT_SECONDS,
            follow_redirects=False,
        ) as client:
            async with client.stream("GET", safe_url) as resp:
                if resp.is_redirect:
                    raise StorageError("Redirects are not allowed for source_fcstd_url.")
                if resp.status_code != 200:
                    raise StorageError(
                        f"Failed to download source_fcstd_url (HTTP {resp.status_code})."
                    )
                content_length = resp.headers.get("content-length")
                if content_length and content_length.isdigit() and int(content_length) > MAX_INPUT_BYTES:
                    raise StorageError(
                        f"source_fcstd_url exceeds maximum allowed size ({MAX_INPUT_BYTES} bytes)."
                    )
                async for chunk in resp.aiter_bytes(chunk_size=65536):
                    total += len(chunk)
                    if total > MAX_INPUT_BYTES:
                        raise StorageError(
                            f"source_fcstd_url exceeds maximum allowed size ({MAX_INPUT_BYTES} bytes)."
                        )
                    chunks.append(chunk)
    except StorageError:
        raise
    except httpx.HTTPError as exc:
        raise StorageError(f"Error downloading source_fcstd_url: {exc}") from exc

    data = b"".join(chunks)
    if not data:
        raise StorageError("Downloaded source_fcstd_url file is empty.")
    return data
