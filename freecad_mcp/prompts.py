"""MCP workflow prompts for common parametric CAD and DFM tasks."""
from __future__ import annotations

from freecad_mcp.server import mcp_server


@mcp_server.prompt(
    name="design-enclosure",
    title="Design 3D-Printable Enclosure",
    description="Guided workflow to model a shelled electronics enclosure with mounting bosses/holes and validate printability.",
)
def design_enclosure(
    length_mm: str = "100",
    width_mm: str = "70",
    height_mm: str = "35",
    wall_mm: str = "2.5",
    material: str = "petg",
) -> str:
    return (
        f"Design a 3D-printable rectangular electronics enclosure with outer dimensions "
        f"{length_mm} × {width_mm} × {height_mm} mm, wall thickness {wall_mm} mm, in {material.upper()}.\n\n"
        "Steps to execute:\n"
        "1. Read `cadpilot://materials` and `cadpilot://dfm-rules` to confirm minimum wall and clearance rules.\n"
        "2. Call `build_cad_model` with:\n"
        f"   - Outer box `{length_mm} x {width_mm} x {height_mm}` mm.\n"
        f"   - `shell` feature removing the `top` face with thickness `{wall_mm}` mm.\n"
        "   - Optional corner fillet on `vertical` edges (`radius: 3` mm).\n"
        "   - Export formats: `[\"fcstd\", \"step\", \"stl\"]`.\n"
        "3. Call `validate_printability` on the returned `.fcstd` download URL to verify watertightness, "
        "manifold status, mass estimate, and DFM warnings.\n"
        "4. Present the download URLs, bounding box, estimated mass, and any recommended lid/fastener clearances."
    )


@mcp_server.prompt(
    name="design-bracket",
    title="Design Parametric Mounting Bracket",
    description="Guided workflow to build an L-bracket with mounting holes, fillets, and mass properties.",
)
def design_bracket(
    width_mm: str = "50",
    base_length_mm: str = "60",
    vertical_height_mm: str = "45",
    thickness_mm: str = "6",
    hole_diameter_mm: str = "5.5",
    material: str = "aluminum_6061",
) -> str:
    return (
        f"Design a parametric L-bracket in {material}: width {width_mm} mm, base flange {base_length_mm} mm, "
        f"vertical flange {vertical_height_mm} mm, wall thickness {thickness_mm} mm, and {hole_diameter_mm} mm mounting holes.\n\n"
        "Steps to execute:\n"
        "1. Read `cadpilot://materials` for density and minimum wall guidance.\n"
        "2. Call `build_cad_model` to create and `union` the horizontal and vertical plates, then `cut` mounting hole "
        "cylinders and apply an edge `fillet` where appropriate. Export `[\"fcstd\", \"step\", \"stl\"]`.\n"
        "3. Call `inspect_model` with `material=\""
        f"{material}\"` to report bounding box, volume, surface area, center of mass, and estimated mass.\n"
        "4. Call `validate_printability` if the bracket will be 3D-printed, and summarize all download URLs."
    )


@mcp_server.prompt(
    name="audit-for-3d-print",
    title="Audit CAD Model for 3D Printing",
    description="Inspect and DFM-audit an existing .FCStd artifact URL before slicing or manufacturing.",
)
def audit_for_3d_print(
    source_fcstd_url: str,
    material: str = "pla",
    build_volume_mm: str = "220,220,250",
) -> str:
    return (
        f"Audit the CAD model at `{source_fcstd_url}` for 3D printing in `{material}` "
        f"on a printer with build volume `{build_volume_mm}` mm.\n\n"
        "Steps to execute:\n"
        "1. Read `cadpilot://dfm-rules` and `cadpilot://materials`.\n"
        "2. Call `inspect_model` on `source_fcstd_url` with `material=\""
        f"{material}\"` to list objects, dimensions, volume, and estimated mass.\n"
        "3. Call `validate_printability` on `source_fcstd_url` passing the printer `build_volume_mm` "
        "and the material's `min_wall_mm`.\n"
        "4. Report pass/fail status, watertight/manifold check, triangle count, DFM warnings, "
        "and concrete CAD adjustments (e.g., fillet/thickness/orientation) if any issues are found."
    )
