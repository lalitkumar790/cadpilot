"""Async subprocess runner for isolated, multi-tenant headless FreeCAD jobs."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any


class EngineError(RuntimeError):
    """Raised when the headless FreeCAD worker fails."""


class EngineTimeoutError(EngineError):
    """Raised when the headless FreeCAD worker exceeds its timeout."""


def _default_max_workers() -> int:
    try:
        return max(1, int(os.environ.get("CADPILOT_MAX_WORKERS", "2")))
    except ValueError:
        return 2


def _default_timeout() -> float:
    try:
        return max(1.0, float(os.environ.get("CADPILOT_TIMEOUT_SECONDS", "30")))
    except ValueError:
        return 30.0


class FreeCADRunner:
    """Runs headless FreeCAD operations in isolated ``/tmp/cadpilot-<uuid>`` directories."""

    def __init__(
        self,
        *,
        python_executable: str | None = None,
        max_workers: int | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        self.python_executable = python_executable or os.environ.get(
            "CADPILOT_FREECAD_PYTHON", sys.executable
        )
        self.max_workers = max_workers if max_workers is not None else _default_max_workers()
        self.timeout_seconds = (
            timeout_seconds if timeout_seconds is not None else _default_timeout()
        )
        self._semaphore: asyncio.Semaphore | None = None
        self._semaphore_loop: asyncio.AbstractEventLoop | None = None

    def _get_semaphore(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._semaphore is None or self._semaphore_loop is not loop:
            self._semaphore = asyncio.Semaphore(self.max_workers)
            self._semaphore_loop = loop
        return self._semaphore

    async def execute(
        self,
        payload: dict[str, Any],
        *,
        input_fcstd_bytes: bytes | None = None,
        timeout_seconds: float | None = None,
        worker_cmd: list[str] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Run a single headless FreeCAD request in an isolated temp directory.

        Returns ``(response_dict, artifacts_with_bytes)`` where each artifact
        item contains ``format``, ``filename``, ``size_bytes``, ``content_type``,
        and ``data`` (bytes). The temporary directory is always deleted in a
        ``finally`` block.
        """
        timeout = timeout_seconds if timeout_seconds is not None else self.timeout_seconds
        job_dir = Path(tempfile.gettempdir()) / f"cadpilot-{uuid.uuid4().hex}"
        sem = self._get_semaphore()

        async with sem:
            try:
                job_dir.mkdir(parents=True, exist_ok=False)
                freecad_home = job_dir / "home"
                freecad_home.mkdir(exist_ok=True)

                req_payload = dict(payload)
                if input_fcstd_bytes is not None:
                    input_path = job_dir / "input.fcstd"
                    input_path.write_bytes(input_fcstd_bytes)
                    req_payload["input_fcstd_path"] = str(input_path)

                req_path = job_dir / "request.json"
                resp_path = job_dir / "response.json"
                req_path.write_text(json.dumps(req_payload), encoding="utf-8")

                env = os.environ.copy()
                env["HOME"] = str(freecad_home)
                env["XDG_CONFIG_HOME"] = str(freecad_home / ".config")
                env["XDG_DATA_HOME"] = str(freecad_home / ".local" / "share")
                env["XDG_CACHE_HOME"] = str(freecad_home / ".cache")
                env["QT_QPA_PLATFORM"] = "offscreen"
                env["PYTHONDONTWRITEBYTECODE"] = "1"
                # Guarantee repo root is importable inside the worker subprocess.
                repo_root = str(Path(__file__).resolve().parents[2])
                existing_pp = env.get("PYTHONPATH", "")
                env["PYTHONPATH"] = (
                    f"{repo_root}{os.pathsep}{existing_pp}" if existing_pp else repo_root
                )

                cmd = worker_cmd or [
                    self.python_executable,
                    "-m",
                    "freecad_mcp.engine.freecad_worker",
                    str(req_path),
                    str(resp_path),
                ]

                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    cwd=str(job_dir),
                    env=env,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    start_new_session=True,
                )

                try:
                    stdout, stderr = await asyncio.wait_for(
                        proc.communicate(), timeout=timeout
                    )
                except asyncio.TimeoutError as exc:
                    try:
                        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    await proc.communicate()
                    raise EngineTimeoutError(
                        f"Headless FreeCAD job timed out after {timeout:.1f}s."
                    ) from exc

                if not resp_path.exists():
                    err_text = stderr.decode("utf-8", errors="replace").strip()
                    out_text = stdout.decode("utf-8", errors="replace").strip()
                    detail = err_text or out_text or f"exit code {proc.returncode}"
                    raise EngineError(f"Headless FreeCAD worker exited unexpectedly: {detail}")

                response = json.loads(resp_path.read_text(encoding="utf-8"))
                if not response.get("ok"):
                    raise EngineError(response.get("error") or "Unknown FreeCAD worker error.")

                artifacts: list[dict[str, Any]] = []
                for art in response.get("artifacts", []):
                    art_path = Path(art["path"])
                    data = art_path.read_bytes()
                    artifacts.append(
                        {
                            "format": art["format"],
                            "filename": art["filename"],
                            "size_bytes": len(data),
                            "content_type": art["content_type"],
                            "data": data,
                        }
                    )
                response["artifacts"] = [
                    {k: v for k, v in a.items() if k != "data"} for a in artifacts
                ]
                return response, artifacts
            finally:
                shutil.rmtree(job_dir, ignore_errors=True)


DEFAULT_RUNNER = FreeCADRunner()
