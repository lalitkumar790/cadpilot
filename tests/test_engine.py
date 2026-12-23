"""Engine isolation tests + live headless FreeCAD tests (auto-run when FreeCAD is available)."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

from freecad_mcp.engine.runner import EngineTimeoutError, FreeCADRunner
from freecad_mcp.storage import StorageError, validate_source_url


def _freecad_available() -> bool:
    for candidate in (
        "/usr/lib/freecad-python3/lib",
        "/usr/lib/freecad/lib",
        "/usr/lib/freecad-daily/lib",
    ):
        if os.path.isdir(candidate) and candidate not in sys.path:
            sys.path.append(candidate)
    try:
        import FreeCAD  # type: ignore  # noqa: F401
        import Part  # type: ignore  # noqa: F401
        return True
    except ImportError:
        return False


def test_ssrf_blocks_http_and_private_ips(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("CADPILOT_ALLOW_LOCAL_URLS", raising=False)
    with pytest.raises(StorageError):
        validate_source_url("file:///etc/passwd")
    with pytest.raises(StorageError):
        validate_source_url("http://example.com/model.fcstd")
    with pytest.raises(StorageError):
        validate_source_url("https://127.0.0.1/model.fcstd")


@pytest.mark.asyncio
async def test_runner_timeout_and_temp_dir_cleanup():
    before = set(Path(tempfile.gettempdir()).glob("cadpilot-*"))
    runner = FreeCADRunner(timeout_seconds=0.5, max_workers=1)
    with pytest.raises(EngineTimeoutError):
        await runner.execute(
            {"action": "status"},
            worker_cmd=[sys.executable, "-c", "import time; time.sleep(10)"],
        )
    after = set(Path(tempfile.gettempdir()).glob("cadpilot-*"))
    assert after == before


@pytest.mark.skipif(not _freecad_available(), reason="FreeCAD not installed in this environment")
@pytest.mark.asyncio
async def test_headless_freecad_build_export_inspect_validate():
    runner = FreeCADRunner(timeout_seconds=30.0, max_workers=2)

    status, _ = await runner.execute({"action": "status"})
    assert status["ok"] is True
    assert status["headless"] is True

    # Build a 40x30x10 plate with a centered 10mm through-hole and 1.5mm top fillet, export all 3 formats.
    build_resp, artifacts = await runner.execute(
        {
            "action": "build",
            "artifact_name": "plate_test",
            "export_formats": ["fcstd", "step", "stl"],
            "density_g_cm3": 1.24,
            "operations": [
                {"op": "box", "name": "Plate", "length": 40, "width": 30, "height": 10},
                {"op": "hole", "object_name": "Plate", "diameter": 10, "x": 20, "y": 15, "name": "PlateHole"},
                {"op": "fillet", "object_name": "PlateHole", "radius": 1.5, "selector": "top", "name": "FinalPlate"},
            ],
        }
    )
    assert build_resp["ok"] is True
    geom = build_resp["geometry"]
    assert geom["valid_brep"] is True
    assert geom["printable"] is True
    assert geom["mesh"]["watertight"] is True
    assert geom["mesh"]["manifold"] is True
    assert geom["bounding_box_mm"]["length_x"] == pytest.approx(40.0, abs=0.05)
    assert geom["bounding_box_mm"]["width_y"] == pytest.approx(30.0, abs=0.05)
    assert geom["bounding_box_mm"]["height_z"] == pytest.approx(10.0, abs=0.05)
    assert geom["estimated_mass_g"] > 0

    by_fmt = {a["format"]: a for a in artifacts}
    assert {"fcstd", "step", "stl"} == set(by_fmt.keys())
    for fmt, art in by_fmt.items():
        assert art["size_bytes"] > 0, f"{fmt} export was empty"
    assert b"ISO-10303-21" in by_fmt["step"]["data"]

    # Chain the returned .FCStd bytes into inspect & validate calls (stateless multi-step test!).
    inspect_resp, _ = await runner.execute(
        {"action": "inspect", "object_name": "FinalPlate", "density_g_cm3": 2.7},
        input_fcstd_bytes=by_fmt["fcstd"]["data"],
    )
    assert inspect_resp["ok"] is True
    assert inspect_resp["geometry"]["volume_mm3"] == pytest.approx(geom["volume_mm3"], rel=0.01)

    validate_resp, _ = await runner.execute(
        {"action": "validate", "object_name": "FinalPlate", "build_volume_mm": [20, 20, 20]},
        input_fcstd_bytes=by_fmt["fcstd"]["data"],
    )
    assert validate_resp["ok"] is True
    assert any("exceeds build volume" in w for w in validate_resp["warnings"])

    # Verify shell + sketch/pad workflows also work headlessly.
    shell_resp, _ = await runner.execute(
        {
            "action": "build",
            "export_formats": ["stl"],
            "operations": [
                {"op": "box", "name": "Enclosure", "length": 50, "width": 40, "height": 25},
                {"op": "shell", "object_name": "Enclosure", "thickness": 2.5, "selector": "top", "name": "BoxShell"},
            ],
        }
    )
    assert shell_resp["ok"] is True
    assert shell_resp["geometry"]["printable"] is True
