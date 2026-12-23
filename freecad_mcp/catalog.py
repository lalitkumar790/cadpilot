"""Static catalog data for CADPilot MCP resources and material calculations."""
from __future__ import annotations

from typing import Any

MATERIALS: dict[str, dict[str, Any]] = {
    "pla": {
        "name": "PLA",
        "density_g_cm3": 1.24,
        "process": "FDM",
        "min_wall_mm": 1.2,
        "recommended_clearance_mm": 0.25,
        "notes": "Easy to print, rigid, low heat resistance (~55-60 C).",
    },
    "petg": {
        "name": "PETG",
        "density_g_cm3": 1.27,
        "process": "FDM",
        "min_wall_mm": 1.2,
        "recommended_clearance_mm": 0.3,
        "notes": "Tough, chemical resistant, better temperature tolerance than PLA (~75-80 C).",
    },
    "abs": {
        "name": "ABS",
        "density_g_cm3": 1.04,
        "process": "FDM",
        "min_wall_mm": 1.5,
        "recommended_clearance_mm": 0.3,
        "notes": "Good impact and heat resistance (~95 C); enclose chamber to reduce warping.",
    },
    "asa": {
        "name": "ASA",
        "density_g_cm3": 1.07,
        "process": "FDM",
        "min_wall_mm": 1.5,
        "recommended_clearance_mm": 0.3,
        "notes": "UV- and weather-resistant alternative to ABS for outdoor enclosures.",
    },
    "nylon": {
        "name": "Nylon (PA6/PA12)",
        "density_g_cm3": 1.14,
        "process": "FDM / SLS",
        "min_wall_mm": 1.2,
        "recommended_clearance_mm": 0.3,
        "notes": "High wear resistance and toughness; hygroscopic (dry filament before printing).",
    },
    "tpu": {
        "name": "TPU 95A",
        "density_g_cm3": 1.21,
        "process": "FDM",
        "min_wall_mm": 1.6,
        "recommended_clearance_mm": 0.4,
        "notes": "Flexible elastomer for gaskets, bumpers, and vibration dampers.",
    },
    "aluminum_6061": {
        "name": "Aluminum 6061-T6",
        "density_g_cm3": 2.70,
        "process": "CNC",
        "min_wall_mm": 1.0,
        "recommended_clearance_mm": 0.05,
        "notes": "Lightweight, machinable structural alloy; add internal corner radii >= tool radius.",
    },
    "stainless_304": {
        "name": "Stainless Steel 304",
        "density_g_cm3": 8.00,
        "process": "CNC / Sheet Metal",
        "min_wall_mm": 1.0,
        "recommended_clearance_mm": 0.05,
        "notes": "Corrosion-resistant structural steel; higher weight and machining cost.",
    },
    "brass": {
        "name": "Brass C360",
        "density_g_cm3": 8.49,
        "process": "CNC",
        "min_wall_mm": 0.8,
        "recommended_clearance_mm": 0.05,
        "notes": "Free-machining alloy ideal for threaded inserts, bushings, and fittings.",
    },
}

DEFAULT_DFM_RULES: dict[str, Any] = {
    "default_build_volume_mm": [220.0, 220.0, 250.0],
    "min_wall_thickness_mm": 1.2,
    "min_feature_dimension_mm": 0.8,
    "max_recommended_aspect_ratio": 12.0,
    "recommended_fdm_tolerance_mm": 0.25,
    "recommended_press_fit_clearance_mm": 0.1,
    "recommended_sliding_fit_clearance_mm": 0.3,
    "max_unsupported_overhang_deg": 45.0,
    "mesh_checks": [
        "brep_shape_valid",
        "positive_volume",
        "mesh_is_solid_watertight",
        "mesh_no_non_manifolds",
        "mesh_no_self_intersections",
        "bounding_box_within_build_volume",
        "min_bounding_dimension_check",
    ],
}

CAPABILITIES: dict[str, Any] = {
    "service": "CADPilot Headless FreeCAD Cloud MCP Server",
    "version": "4.0.0",
    "cloud_api_version": "1.0",
    "mode": "stateless-multi-tenant-standby",
    "arbitrary_python_exec": False,
    "svg_preview": False,
    "supported_primitives": ["box", "cylinder", "sphere", "cone", "torus", "wedge"],
    "supported_booleans": ["union", "cut", "intersection"],
    "supported_transforms": [
        "move",
        "rotate",
        "copy",
        "array",
        "mirror",
        "linear_pattern",
        "polar_pattern",
        "delete",
    ],
    "supported_features": ["fillet", "chamfer", "hole", "shell"],
    "supported_sketch_ops": ["create_sketch", "pad", "revolution", "loft", "sweep"],
    "supported_export_formats": ["fcstd", "step", "stl"],
    "selector_keywords": {
        "edges": ["all", "vertical", "horizontal", "top", "bottom"],
        "faces": ["all", "top", "bottom", "left", "right", "front", "back"],
    },
    "pricing_events": {
        "apify-actor-start": 0.00005,
        "cad-query": 0.01,
        "cad-generate": 0.05,
        "check_engine_status": 0.0,
    },
    "isolation": {
        "per_request_temp_dir": True,
        "subprocess_per_call": True,
        "default_timeout_seconds": 30,
        "default_max_workers": 2,
    },
}


def resolve_material_density(
    material: str | None = None,
    density_g_cm3: float | None = None,
) -> tuple[str | None, float | None]:
    """Return ``(material_name, density_g_cm3)`` from explicit density or material key."""
    if density_g_cm3 is not None and density_g_cm3 > 0:
        return (material or "Custom", float(density_g_cm3))
    if not material:
        return (None, None)
    key = material.strip().lower().replace("-", "_").replace(" ", "_")
    entry = MATERIALS.get(key)
    if entry:
        return (entry["name"], float(entry["density_g_cm3"]))
    # Partial alias matching
    for mat_key, mat_val in MATERIALS.items():
        if key in mat_key or mat_key.startswith(key):
            return (mat_val["name"], float(mat_val["density_g_cm3"]))
    return (None, None)
