"""The 9 core stateless, multi-tenant cloud MCP tools for CADPilot."""
from __future__ import annotations

import json
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from freecad_mcp.billing import EVENT_GENERATE, EVENT_QUERY, charge_event
from freecad_mcp.catalog import CAPABILITIES, resolve_material_density
from freecad_mcp.engine.runner import DEFAULT_RUNNER, EngineError
from freecad_mcp.server import mcp_server
from freecad_mcp.storage import StorageError, download_fcstd, upload_artifacts

DEFAULT_EXPORT_FORMATS = ["fcstd", "step", "stl"]


def _format_json(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2)


async def _run_job(
    payload: dict[str, Any],
    *,
    billing_event: str | None,
    source_fcstd_url: str | None = None,
    upload: bool = False,
) -> str:
    """Execute a headless FreeCAD job, upload artifacts if any, then bill on success."""
    try:
        input_bytes = await download_fcstd(source_fcstd_url) if source_fcstd_url else None
        response, raw_artifacts = await DEFAULT_RUNNER.execute(
            payload, input_fcstd_bytes=input_bytes
        )
        if upload and raw_artifacts:
            response["artifacts"] = await upload_artifacts(raw_artifacts)
        if billing_event is not None:
            response["billed_event"] = billing_event
            response["charged"] = await charge_event(billing_event, count=1)
        else:
            response["billed_event"] = None
            response["charged"] = False
        return _format_json(response)
    except (EngineError, StorageError, ValueError) as exc:
        raise ToolError(str(exc)) from exc


def _resolve_density(
    material: str | None,
    material_density_g_cm3: float | None,
) -> tuple[str | None, float | None]:
    return resolve_material_density(material=material, density_g_cm3=material_density_g_cm3)


@mcp_server.tool()
async def check_engine_status() -> str:
    """Check headless FreeCAD engine readiness, version, and capabilities. Free / unbilled."""
    try:
        response, _ = await DEFAULT_RUNNER.execute({"action": "status"})
        response["service"] = CAPABILITIES["service"]
        response["version"] = CAPABILITIES["version"]
        response["arbitrary_python_exec"] = False
        response["billed_event"] = None
        response["charged"] = False
        return _format_json(response)
    except EngineError as exc:
        raise ToolError(str(exc)) from exc


@mcp_server.tool()
async def create_primitive(
    shape: str = "box",
    length: float = 20.0,
    width: float = 20.0,
    height: float = 20.0,
    radius: float = 10.0,
    radius1: float = 10.0,
    radius2: float = 3.0,
    x: float = 0.0,
    y: float = 0.0,
    z: float = 0.0,
    rotation_axis: str | None = None,
    rotation_angle: float | None = None,
    name: str | None = None,
    source_fcstd_url: str | None = None,
    export_formats: list[str] | None = None,
    material: str | None = None,
    mesh_deflection: float = 0.1,
) -> str:
    """Create a 3D primitive solid (box, cylinder, sphere, cone, torus, or wedge).

    Optionally chains onto an existing document via ``source_fcstd_url``.
    Returns Apify Key-Value Store download URLs plus geometry & DFM metrics.
    """
    op: dict[str, Any] = {
        "op": "primitive",
        "shape": shape,
        "length": length,
        "width": width,
        "height": height,
        "radius": radius,
        "radius1": radius1,
        "radius2": radius2,
        "x": x,
        "y": y,
        "z": z,
        "name": name or shape.capitalize(),
    }
    if rotation_axis is not None and rotation_angle is not None:
        op["rotation_axis"] = rotation_axis
        op["rotation_angle"] = rotation_angle

    mat_name, density = _resolve_density(material, None)
    payload: dict[str, Any] = {
        "action": "build",
        "operations": [op],
        "export_formats": export_formats or DEFAULT_EXPORT_FORMATS,
        "artifact_name": name or shape,
        "mesh_deflection": mesh_deflection,
        "density_g_cm3": density,
    }
    result_str = await _run_job(
        payload,
        billing_event=EVENT_GENERATE,
        source_fcstd_url=source_fcstd_url,
        upload=True,
    )
    if mat_name:
        parsed = json.loads(result_str)
        parsed["material"] = mat_name
        return _format_json(parsed)
    return result_str


@mcp_server.tool()
async def build_cad_model(
    operations: list[dict[str, Any]],
    artifact_name: str = "cad_model",
    source_fcstd_url: str | None = None,
    export_objects: list[str] | None = None,
    export_formats: list[str] | None = None,
    material: str | None = None,
    material_density_g_cm3: float | None = None,
    build_volume_mm: list[float] | None = None,
    min_wall_mm: float = 1.2,
    mesh_deflection: float = 0.1,
) -> str:
    """Build a complete multi-step parametric CAD model atomically in one headless call.

    ``operations`` is an ordered list of declarative CAD steps, e.g.:
    - ``{"op": "box", "name": "Plate", "length": 60, "width": 40, "height": 10}``
    - ``{"op": "cylinder", "name": "Pin", "radius": 5, "height": 20, "x": 30, "y": 20}``
    - ``{"op": "cut", "base": "Plate", "tools": ["Pin"], "name": "PlateWithHole"}``
    - ``{"op": "fillet", "object_name": "PlateWithHole", "radius": 2, "selector": "top"}``
    - ``{"op": "shell", "object_name": "Enclosure", "thickness": 2, "selector": "top"}``
    - ``{"op": "create_sketch", "name": "Sk1", "plane": "XY", "profile": {"type": "rectangle", "width": 40, "height": 20}}``
    - ``{"op": "pad", "sketch_name": "Sk1", "length": 15, "name": "Pad1"}``

    Returns Apify Key-Value Store URLs (.fcstd, .step, .stl) plus geometry & DFM validation.
    """
    if not operations:
        raise ToolError("'operations' must contain at least one CAD operation.")
    mat_name, density = _resolve_density(material, material_density_g_cm3)
    payload: dict[str, Any] = {
        "action": "build",
        "operations": operations,
        "artifact_name": artifact_name,
        "export_objects": export_objects,
        "export_formats": export_formats or DEFAULT_EXPORT_FORMATS,
        "density_g_cm3": density,
        "build_volume_mm": build_volume_mm,
        "min_wall_mm": min_wall_mm,
        "mesh_deflection": mesh_deflection,
    }
    result_str = await _run_job(
        payload,
        billing_event=EVENT_GENERATE,
        source_fcstd_url=source_fcstd_url,
        upload=True,
    )
    if mat_name:
        parsed = json.loads(result_str)
        parsed["material"] = mat_name
        return _format_json(parsed)
    return result_str


@mcp_server.tool()
async def boolean_operation(
    source_fcstd_url: str,
    operation: str = "cut",
    base: str | None = None,
    tools: list[str] | None = None,
    objects: list[str] | None = None,
    name: str | None = None,
    export_formats: list[str] | None = None,
    mesh_deflection: float = 0.1,
) -> str:
    """Apply a boolean union, cut, or intersection to objects inside a .FCStd artifact."""
    payload: dict[str, Any] = {
        "action": "boolean",
        "operation": operation,
        "base": base,
        "tools": tools or [],
        "objects": objects or [],
        "name": name,
        "artifact_name": name or f"boolean_{operation}",
        "export_formats": export_formats or DEFAULT_EXPORT_FORMATS,
        "mesh_deflection": mesh_deflection,
    }
    return await _run_job(
        payload,
        billing_event=EVENT_GENERATE,
        source_fcstd_url=source_fcstd_url,
        upload=True,
    )


@mcp_server.tool()
async def transform_object(
    source_fcstd_url: str,
    action: str,
    object_name: str,
    x: float = 0.0,
    y: float = 0.0,
    z: float = 0.0,
    axis: str = "z",
    angle: float = 90.0,
    count: int = 3,
    spacing: float = 10.0,
    plane: str = "YZ",
    center: list[float] | None = None,
    name: str | None = None,
    export_formats: list[str] | None = None,
    mesh_deflection: float = 0.1,
) -> str:
    """Transform an object inside a .FCStd artifact.

    Supported actions: ``move``, ``rotate``, ``copy``, ``array``, ``linear_pattern``,
    ``polar_pattern``, ``mirror``, ``delete``.
    """
    payload: dict[str, Any] = {
        "action": "build",
        "operations": [
            {
                "op": "transform",
                "action": action,
                "object_name": object_name,
                "x": x,
                "y": y,
                "z": z,
                "axis": axis,
                "angle": angle,
                "count": count,
                "spacing": spacing,
                "plane": plane,
                "center": center or [0.0, 0.0, 0.0],
                "name": name,
            }
        ],
        "artifact_name": name or f"{object_name}_{action}",
        "export_formats": export_formats or DEFAULT_EXPORT_FORMATS,
        "mesh_deflection": mesh_deflection,
    }
    return await _run_job(
        payload,
        billing_event=EVENT_GENERATE,
        source_fcstd_url=source_fcstd_url,
        upload=True,
    )


@mcp_server.tool()
async def apply_feature(
    source_fcstd_url: str,
    feature: str,
    object_name: str,
    selector: str | None = None,
    edge_indices: list[int] | None = None,
    face_indices: list[int] | None = None,
    radius: float = 1.0,
    distance: float = 1.0,
    thickness: float = 2.0,
    diameter: float = 6.0,
    depth: float | None = None,
    x: float | None = None,
    y: float | None = None,
    z: float | None = None,
    hole_type: str = "simple",
    cb_diameter: float | None = None,
    cb_depth: float | None = None,
    outward: bool = False,
    name: str | None = None,
    export_formats: list[str] | None = None,
    mesh_deflection: float = 0.1,
) -> str:
    """Apply a parametric dress-up or solid feature (fillet, chamfer, hole, or shell).

    Uses explicit 1-based ``edge_indices``/``face_indices`` or geometric selectors
    (edges: ``all``, ``top``, ``bottom``, ``vertical``, ``horizontal``;
    faces: ``top``, ``bottom``, ``left``, ``right``, ``front``, ``back``, ``all``).
    """
    feat_op: dict[str, Any] = {
        "op": "feature",
        "feature": feature,
        "object_name": object_name,
        "selector": selector,
        "edge_indices": edge_indices,
        "face_indices": face_indices,
        "radius": radius,
        "distance": distance,
        "thickness": thickness,
        "diameter": diameter,
        "hole_type": hole_type,
        "outward": outward,
        "name": name,
    }
    if depth is not None:
        feat_op["depth"] = depth
    if x is not None:
        feat_op["x"] = x
    if y is not None:
        feat_op["y"] = y
    if z is not None:
        feat_op["z"] = z
    if cb_diameter is not None:
        feat_op["cb_diameter"] = cb_diameter
    if cb_depth is not None:
        feat_op["cb_depth"] = cb_depth

    payload: dict[str, Any] = {
        "action": "build",
        "operations": [feat_op],
        "artifact_name": name or f"{object_name}_{feature}",
        "export_formats": export_formats or DEFAULT_EXPORT_FORMATS,
        "mesh_deflection": mesh_deflection,
    }
    return await _run_job(
        payload,
        billing_event=EVENT_GENERATE,
        source_fcstd_url=source_fcstd_url,
        upload=True,
    )


@mcp_server.tool()
async def export_model(
    source_fcstd_url: str,
    formats: list[str] | None = None,
    object_names: list[str] | None = None,
    artifact_name: str = "exported_model",
    mesh_deflection: float = 0.1,
) -> str:
    """Export an existing .FCStd model to STEP, STL, and/or FCStd on Apify Key-Value Store."""
    payload: dict[str, Any] = {
        "action": "export",
        "object_names": object_names,
        "export_formats": formats or DEFAULT_EXPORT_FORMATS,
        "artifact_name": artifact_name,
        "mesh_deflection": mesh_deflection,
    }
    return await _run_job(
        payload,
        billing_event=EVENT_GENERATE,
        source_fcstd_url=source_fcstd_url,
        upload=True,
    )


@mcp_server.tool()
async def inspect_model(
    source_fcstd_url: str,
    object_name: str | None = None,
    compare_object: str | None = None,
    material: str | None = None,
    material_density_g_cm3: float | None = None,
) -> str:
    """List objects and compute bounding box, volume, surface area, center of mass, and distance."""
    mat_name, density = _resolve_density(material, material_density_g_cm3)
    payload: dict[str, Any] = {
        "action": "inspect",
        "object_name": object_name,
        "compare_object": compare_object,
        "density_g_cm3": density,
    }
    result_str = await _run_job(
        payload,
        billing_event=EVENT_QUERY,
        source_fcstd_url=source_fcstd_url,
        upload=False,
    )
    if mat_name:
        parsed = json.loads(result_str)
        parsed["material"] = mat_name
        return _format_json(parsed)
    return result_str


@mcp_server.tool()
async def validate_printability(
    source_fcstd_url: str,
    object_name: str | None = None,
    build_volume_mm: list[float] | None = None,
    min_wall_mm: float = 1.2,
    mesh_deflection: float = 0.1,
    material: str | None = None,
    material_density_g_cm3: float | None = None,
) -> str:
    """Validate B-Rep integrity, watertight/manifold mesh, build-plate fit, and DFM warnings."""
    mat_name, density = _resolve_density(material, material_density_g_cm3)
    payload: dict[str, Any] = {
        "action": "validate",
        "object_name": object_name,
        "build_volume_mm": build_volume_mm,
        "min_wall_mm": min_wall_mm,
        "mesh_deflection": mesh_deflection,
        "density_g_cm3": density,
    }
    result_str = await _run_job(
        payload,
        billing_event=EVENT_QUERY,
        source_fcstd_url=source_fcstd_url,
        upload=False,
    )
    if mat_name:
        parsed = json.loads(result_str)
        parsed["material"] = mat_name
        return _format_json(parsed)
    return result_str
