"""Standalone headless FreeCAD worker executed inside an isolated subprocess.

Usage:
    python3 -m freecad_mcp.engine.freecad_worker <request.json> <response.json>

Zero GUI / Qt / FreeCADGui imports are used. Every invocation runs in its own
fresh process and working directory (/tmp/cadpilot-<uuid>) and closes all
FreeCAD documents before exiting.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import traceback
from pathlib import Path
from typing import Any

# Ensure Debian/Ubuntu FreeCAD Python bindings are discoverable.
for _candidate in (
    "/usr/lib/freecad-python3/lib",
    "/usr/lib/freecad/lib",
    "/usr/lib/freecad-daily/lib",
):
    if os.path.isdir(_candidate) and _candidate not in sys.path:
        sys.path.append(_candidate)

import FreeCAD  # type: ignore  # noqa: E402
import Mesh  # type: ignore  # noqa: E402
import Part  # type: ignore  # noqa: E402

try:
    import MeshPart  # type: ignore  # noqa: E402
except ImportError:
    MeshPart = None

try:
    import Sketcher  # type: ignore  # noqa: E402
except ImportError:
    Sketcher = None


_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_]+")
DEFAULT_BUILD_VOLUME = (220.0, 220.0, 250.0)


def _sanitize_name(raw: str | None, fallback: str) -> str:
    if not raw:
        return fallback
    cleaned = _SAFE_NAME_RE.sub("_", str(raw).strip()).strip("_")
    if not cleaned:
        return fallback
    if cleaned[0].isdigit():
        cleaned = f"Obj_{cleaned}"
    return cleaned[:64]


def _axis_vector(axis: str) -> FreeCAD.Vector:
    a = (axis or "z").strip().lower()
    if a == "x":
        return FreeCAD.Vector(1, 0, 0)
    if a == "y":
        return FreeCAD.Vector(0, 1, 0)
    if a == "z":
        return FreeCAD.Vector(0, 0, 1)
    raise ValueError(f"Invalid axis '{axis}'. Expected 'x', 'y', or 'z'.")


def _plane_normal(plane: str) -> FreeCAD.Vector:
    p = (plane or "YZ").strip().upper()
    if p == "YZ":
        return FreeCAD.Vector(1, 0, 0)
    if p == "XZ":
        return FreeCAD.Vector(0, 1, 0)
    if p == "XY":
        return FreeCAD.Vector(0, 0, 1)
    raise ValueError(f"Invalid plane '{plane}'. Expected 'XY', 'XZ', or 'YZ'.")


def _get_object(doc: Any, name: str | None) -> Any:
    if not name:
        shape_objs = [o for o in doc.Objects if hasattr(o, "Shape") and not o.Shape.isNull()]
        if not shape_objs:
            raise ValueError("Document contains no shape objects.")
        return shape_objs[-1]
    obj = doc.getObject(name)
    if obj is None:
        # Fallback match by Label
        for candidate in doc.Objects:
            if candidate.Label == name:
                return candidate
        available = [o.Name for o in doc.Objects]
        raise ValueError(f"Object '{name}' not found. Available objects: {available}")
    return obj


def _target_objects(doc: Any, object_names: list[str] | None = None) -> list[Any]:
    if object_names:
        return [_get_object(doc, n) for n in object_names]
    # Prefer leaf/tip objects (not consumed as Base/Tool/Shapes of another visible feature)
    consumed: set[str] = set()
    for obj in doc.Objects:
        for prop in ("Base", "Tool", "Tools", "Shapes", "Source", "Profile", "Spine"):
            if not hasattr(obj, prop):
                continue
            val = getattr(obj, prop)
            if isinstance(val, tuple) and val:
                val = val[0]
            if hasattr(val, "Name"):
                consumed.add(val.Name)
            elif isinstance(val, (list, tuple)):
                for item in val:
                    if hasattr(item, "Name"):
                        consumed.add(item.Name)
    leaves = [
        o for o in doc.Objects if hasattr(o, "Shape") and not o.Shape.isNull() and o.Name not in consumed
    ]
    if leaves:
        return leaves
    all_shapes = [o for o in doc.Objects if hasattr(o, "Shape") and not o.Shape.isNull()]
    if not all_shapes:
        raise ValueError("No exportable solid/shape objects found in document.")
    return all_shapes


def _apply_placement(obj: Any, spec: dict[str, Any]) -> None:
    x = float(spec.get("x", 0.0))
    y = float(spec.get("y", 0.0))
    z = float(spec.get("z", 0.0))
    pos = spec.get("position")
    if isinstance(pos, (list, tuple)) and len(pos) == 3:
        x, y, z = float(pos[0]), float(pos[1]), float(pos[2])
    placement = FreeCAD.Placement(obj.Placement)
    placement.Base = FreeCAD.Vector(x, y, z)
    rot_axis = spec.get("rotation_axis")
    rot_angle = spec.get("rotation_angle")
    if rot_axis is not None and rot_angle is not None:
        vec = _axis_vector(str(rot_axis)) if isinstance(rot_axis, str) else FreeCAD.Vector(*rot_axis)
        placement.Rotation = FreeCAD.Rotation(vec, float(rot_angle)).multiply(placement.Rotation)
    obj.Placement = placement


def _create_primitive(doc: Any, spec: dict[str, Any]) -> Any:
    shape_type = str(spec.get("shape", spec.get("type", "box"))).strip().lower()
    raw_name = spec.get("name")

    if shape_type == "box":
        name = _sanitize_name(raw_name, "Box")
        obj = doc.addObject("Part::Box", name)
        obj.Length = float(spec.get("length", 10.0))
        obj.Width = float(spec.get("width", 10.0))
        obj.Height = float(spec.get("height", 10.0))
        if obj.Length <= 0 or obj.Width <= 0 or obj.Height <= 0:
            raise ValueError("Box length, width, and height must all be > 0.")
    elif shape_type == "cylinder":
        name = _sanitize_name(raw_name, "Cylinder")
        obj = doc.addObject("Part::Cylinder", name)
        obj.Radius = float(spec.get("radius", 5.0))
        obj.Height = float(spec.get("height", 10.0))
        if "angle" in spec and spec["angle"] is not None:
            obj.Angle = float(spec["angle"])
        if obj.Radius <= 0 or obj.Height <= 0:
            raise ValueError("Cylinder radius and height must both be > 0.")
    elif shape_type == "sphere":
        name = _sanitize_name(raw_name, "Sphere")
        obj = doc.addObject("Part::Sphere", name)
        obj.Radius = float(spec.get("radius", 5.0))
        if obj.Radius <= 0:
            raise ValueError("Sphere radius must be > 0.")
    elif shape_type == "cone":
        name = _sanitize_name(raw_name, "Cone")
        obj = doc.addObject("Part::Cone", name)
        obj.Radius1 = float(spec.get("radius1", 10.0))
        obj.Radius2 = float(spec.get("radius2", 3.0))
        obj.Height = float(spec.get("height", 10.0))
        if obj.Radius1 < 0 or obj.Radius2 < 0 or obj.Height <= 0 or (obj.Radius1 == 0 and obj.Radius2 == 0):
            raise ValueError("Cone height must be > 0 and at least one radius must be > 0.")
    elif shape_type == "torus":
        name = _sanitize_name(raw_name, "Torus")
        obj = doc.addObject("Part::Torus", name)
        obj.Radius1 = float(spec.get("radius1", 10.0))
        obj.Radius2 = float(spec.get("radius2", 3.0))
        if obj.Radius1 <= 0 or obj.Radius2 <= 0:
            raise ValueError("Torus radius1 and radius2 must both be > 0.")
    elif shape_type == "wedge":
        name = _sanitize_name(raw_name, "Wedge")
        obj = doc.addObject("Part::Wedge", name)
        # Support both convenience (length, width, height) and explicit Part::Wedge bounds.
        if "xmax" in spec or "ymax" in spec or "zmax" in spec:
            obj.Xmin = float(spec.get("xmin", 0.0))
            obj.Ymin = float(spec.get("ymin", 0.0))
            obj.Zmin = float(spec.get("zmin", 0.0))
            obj.Xmax = float(spec.get("xmax", 10.0))
            obj.Ymax = float(spec.get("ymax", 10.0))
            obj.Zmax = float(spec.get("zmax", 10.0))
            obj.X2min = float(spec.get("x2min", obj.Xmin + (obj.Xmax - obj.Xmin) * 0.2))
            obj.X2max = float(spec.get("x2max", obj.Xmin + (obj.Xmax - obj.Xmin) * 0.8))
        else:
            length = float(spec.get("length", 10.0))
            width = float(spec.get("width", 10.0))
            height = float(spec.get("height", 10.0))
            if length <= 0 or width <= 0 or height <= 0:
                raise ValueError("Wedge length, width, and height must all be > 0.")
            obj.Xmin = 0.0
            obj.Ymin = 0.0
            obj.Zmin = 0.0
            obj.Xmax = length
            obj.Ymax = width
            obj.Zmax = height
            obj.X2min = float(spec.get("x2min", 0.0))
            obj.X2max = float(spec.get("x2max", length * 0.5))
            obj.Z2min = 0.0
            obj.Z2max = height
    else:
        raise ValueError(
            f"Unsupported primitive shape '{shape_type}'. "
            "Supported: box, cylinder, sphere, cone, torus, wedge."
        )

    if raw_name:
        obj.Label = str(raw_name)
    _apply_placement(obj, spec)
    doc.recompute()
    return obj


def _create_sketch(doc: Any, spec: dict[str, Any]) -> Any:
    if Sketcher is None:
        raise RuntimeError("Sketcher module is not available in this FreeCAD build.")
    name = _sanitize_name(spec.get("name"), "Sketch")
    plane = str(spec.get("plane", "XY")).strip().upper()
    sketch = doc.addObject("Sketcher::SketchObject", name)

    if plane == "XY":
        sketch.Placement = FreeCAD.Placement(
            FreeCAD.Vector(0, 0, float(spec.get("offset", 0.0))),
            FreeCAD.Rotation(FreeCAD.Vector(0, 0, 1), 0),
        )
    elif plane == "XZ":
        sketch.Placement = FreeCAD.Placement(
            FreeCAD.Vector(0, float(spec.get("offset", 0.0)), 0),
            FreeCAD.Rotation(FreeCAD.Vector(1, 0, 0), 90),
        )
    elif plane == "YZ":
        sketch.Placement = FreeCAD.Placement(
            FreeCAD.Vector(float(spec.get("offset", 0.0)), 0, 0),
            FreeCAD.Rotation(FreeCAD.Vector(0, 1, 0), 90),
        )
    else:
        raise ValueError(f"Invalid sketch plane '{plane}'. Expected 'XY', 'XZ', or 'YZ'.")

    profile = spec.get("profile")
    if isinstance(profile, dict):
        ptype = str(profile.get("type", "")).strip().lower()
        cx = float(profile.get("cx", 0.0))
        cy = float(profile.get("cy", 0.0))
        if ptype == "rectangle":
            w = float(profile.get("width", 10.0))
            h = float(profile.get("height", 10.0))
            x0, y0 = cx - w / 2.0, cy - h / 2.0
            pts = [
                FreeCAD.Vector(x0, y0, 0),
                FreeCAD.Vector(x0 + w, y0, 0),
                FreeCAD.Vector(x0 + w, y0 + h, 0),
                FreeCAD.Vector(x0, y0 + h, 0),
            ]
            for i in range(4):
                sketch.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]), False)
        elif ptype == "circle":
            r = float(profile.get("radius", 5.0))
            sketch.addGeometry(
                Part.Circle(FreeCAD.Vector(cx, cy, 0), FreeCAD.Vector(0, 0, 1), r), False
            )
        elif ptype == "polygon":
            points = profile.get("points") or []
            if len(points) < 3:
                raise ValueError("Polygon profile requires at least 3 [x, y] points.")
            vecs = [FreeCAD.Vector(float(p[0]), float(p[1]), 0) for p in points]
            for i in range(len(vecs)):
                sketch.addGeometry(Part.LineSegment(vecs[i], vecs[(i + 1) % len(vecs)]), False)
        else:
            raise ValueError(
                f"Unsupported sketch profile type '{ptype}'. Expected 'rectangle', 'circle', or 'polygon'."
            )
    doc.recompute()
    return sketch


def _wire_from_sketch(sketch: Any) -> Part.Wire:
    if sketch.Shape.Wires:
        return sketch.Shape.Wires[0]
    edges = sketch.Shape.Edges
    if not edges:
        raise ValueError(f"Sketch '{sketch.Name}' contains no geometry.")
    return Part.Wire(Part.__sortEdges__(edges))


def _pad_sketch(doc: Any, spec: dict[str, Any]) -> Any:
    sketch = _get_object(doc, spec.get("sketch_name"))
    length = float(spec.get("length", 10.0))
    name = _sanitize_name(spec.get("name"), "Pad")
    wire = _wire_from_sketch(sketch)
    face = Part.Face(wire)
    normal = sketch.Placement.Rotation.multVec(FreeCAD.Vector(0, 0, 1))
    solid = face.extrude(normal * length)
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = solid
    if spec.get("name"):
        obj.Label = str(spec["name"])
    doc.recompute()
    return obj


def _revolve_sketch(doc: Any, spec: dict[str, Any]) -> Any:
    sketch = _get_object(doc, spec.get("sketch_name"))
    angle = float(spec.get("angle", 360.0))
    axis_vec = _axis_vector(str(spec.get("axis", "z")))
    name = _sanitize_name(spec.get("name"), "Revolution")
    wire = _wire_from_sketch(sketch)
    face = Part.Face(wire)
    solid = face.revolve(FreeCAD.Vector(0, 0, 0), axis_vec, angle)
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = solid
    if spec.get("name"):
        obj.Label = str(spec["name"])
    doc.recompute()
    return obj


def _loft_profiles(doc: Any, spec: dict[str, Any]) -> Any:
    names = spec.get("sketches") or []
    if len(names) < 2:
        raise ValueError("Loft requires at least 2 sketch names.")
    wires = [_wire_from_sketch(_get_object(doc, n)) for n in names]
    is_solid = bool(spec.get("solid", True))
    ruled = bool(spec.get("ruled", False))
    loft_shape = Part.makeLoft(wires, is_solid, ruled)
    name = _sanitize_name(spec.get("name"), "Loft")
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = loft_shape
    if spec.get("name"):
        obj.Label = str(spec["name"])
    doc.recompute()
    return obj


def _sweep_path(doc: Any, spec: dict[str, Any]) -> Any:
    profile_obj = _get_object(doc, spec.get("profile_sketch"))
    path_obj = _get_object(doc, spec.get("path_sketch"))
    profile_wire = _wire_from_sketch(profile_obj)
    path_wire = _wire_from_sketch(path_obj)
    is_solid = bool(spec.get("solid", True))
    sweep_shape = path_wire.makePipeShell([profile_wire], is_solid, True)
    name = _sanitize_name(spec.get("name"), "Sweep")
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = sweep_shape
    if spec.get("name"):
        obj.Label = str(spec["name"])
    doc.recompute()
    return obj


def _boolean_op(doc: Any, spec: dict[str, Any]) -> Any:
    op = str(spec.get("operation", "union")).strip().lower()
    raw_name = spec.get("name")

    if op in ("union", "fuse"):
        names = spec.get("objects") or []
        if not names and spec.get("base") and spec.get("tools"):
            names = [spec["base"], *list(spec["tools"])]
        if len(names) < 2:
            raise ValueError("Boolean union requires at least 2 object names.")
        objs = [_get_object(doc, n) for n in names]
        name = _sanitize_name(raw_name, "Fusion")
        fusion = doc.addObject("Part::MultiFuse", name)
        fusion.Shapes = objs
        if raw_name:
            fusion.Label = str(raw_name)
        doc.recompute()
        return fusion

    if op in ("cut", "subtract", "difference"):
        base_name = spec.get("base")
        tool_names = spec.get("tools") or []
        if not base_name or not tool_names:
            raise ValueError("Boolean cut requires 'base' and a non-empty 'tools' list.")
        current = _get_object(doc, base_name)
        for idx, tool_name in enumerate(tool_names):
            tool_obj = _get_object(doc, tool_name)
            cut_name = _sanitize_name(
                raw_name if idx == len(tool_names) - 1 else f"{raw_name or 'Cut'}_{idx + 1}",
                f"Cut_{idx + 1}",
            )
            cut = doc.addObject("Part::Cut", cut_name)
            cut.Base = current
            cut.Tool = tool_obj
            if raw_name and idx == len(tool_names) - 1:
                cut.Label = str(raw_name)
            doc.recompute()
            current = cut
        return current

    if op in ("intersection", "common"):
        names = spec.get("objects") or []
        if not names and spec.get("base") and spec.get("tools"):
            names = [spec["base"], *list(spec["tools"])]
        if len(names) < 2:
            raise ValueError("Boolean intersection requires at least 2 object names.")
        objs = [_get_object(doc, n) for n in names]
        name = _sanitize_name(raw_name, "Common")
        common = doc.addObject("Part::MultiCommon", name)
        common.Shapes = objs
        if raw_name:
            common.Label = str(raw_name)
        doc.recompute()
        return common

    raise ValueError(f"Unsupported boolean operation '{op}'. Expected 'union', 'cut', or 'intersection'.")


def _transform_object(doc: Any, spec: dict[str, Any]) -> Any:
    action = str(spec.get("action", "")).strip().lower()
    obj_name = spec.get("object_name")
    obj = _get_object(doc, obj_name)

    if action == "move":
        dx = float(spec.get("x", 0.0))
        dy = float(spec.get("y", 0.0))
        dz = float(spec.get("z", 0.0))
        pl = FreeCAD.Placement(obj.Placement)
        pl.Base = pl.Base.add(FreeCAD.Vector(dx, dy, dz))
        obj.Placement = pl
        doc.recompute()
        return obj

    if action == "rotate":
        axis_vec = _axis_vector(str(spec.get("axis", "z")))
        angle = float(spec.get("angle", 90.0))
        pl = FreeCAD.Placement(obj.Placement)
        pl.Rotation = FreeCAD.Rotation(axis_vec, angle).multiply(pl.Rotation)
        obj.Placement = pl
        doc.recompute()
        return obj

    if action == "copy":
        name = _sanitize_name(spec.get("name"), f"{obj.Name}_Copy")
        copied = doc.addObject("Part::Feature", name)
        copied.Shape = obj.Shape.copy()
        pl = FreeCAD.Placement(obj.Placement)
        pl.Base = pl.Base.add(
            FreeCAD.Vector(float(spec.get("x", 0.0)), float(spec.get("y", 0.0)), float(spec.get("z", 0.0)))
        )
        copied.Placement = pl
        if spec.get("name"):
            copied.Label = str(spec["name"])
        doc.recompute()
        return copied

    if action in ("array", "linear_pattern"):
        count = int(spec.get("count", 3))
        if count < 2 or count > 100:
            raise ValueError("Pattern count must be between 2 and 100.")
        spacing = float(spec.get("spacing", 10.0))
        axis = str(spec.get("axis", "x"))
        step = _axis_vector(axis) * spacing
        name = _sanitize_name(spec.get("name"), f"{obj.Name}_Pattern")
        shapes = []
        for i in range(count):
            s = obj.Shape.copy()
            s.translate(step * i)
            shapes.append(s)
        compound = Part.makeCompound(shapes)
        pat = doc.addObject("Part::Feature", name)
        pat.Shape = compound
        if spec.get("name"):
            pat.Label = str(spec["name"])
        doc.recompute()
        return pat

    if action == "polar_pattern":
        count = int(spec.get("count", 4))
        if count < 2 or count > 100:
            raise ValueError("Polar pattern count must be between 2 and 100.")
        total_angle = float(spec.get("angle", 360.0))
        axis_vec = _axis_vector(str(spec.get("axis", "z")))
        center_raw = spec.get("center", [0.0, 0.0, 0.0])
        center = FreeCAD.Vector(float(center_raw[0]), float(center_raw[1]), float(center_raw[2]))
        step_angle = total_angle / count if abs(total_angle - 360.0) < 1e-6 else total_angle / (count - 1)
        shapes = []
        for i in range(count):
            s = obj.Shape.copy()
            s.rotate(center, axis_vec, step_angle * i)
            shapes.append(s)
        compound = Part.makeCompound(shapes)
        name = _sanitize_name(spec.get("name"), f"{obj.Name}_PolarPattern")
        pat = doc.addObject("Part::Feature", name)
        pat.Shape = compound
        if spec.get("name"):
            pat.Label = str(spec["name"])
        doc.recompute()
        return pat

    if action == "mirror":
        plane = str(spec.get("plane", "YZ"))
        normal = _plane_normal(plane)
        name = _sanitize_name(spec.get("name"), f"{obj.Name}_Mirror")
        mirrored = obj.Shape.mirror(FreeCAD.Vector(0, 0, 0), normal)
        feat = doc.addObject("Part::Feature", name)
        feat.Shape = mirrored
        if spec.get("name"):
            feat.Label = str(spec["name"])
        doc.recompute()
        return feat

    if action == "delete":
        doc.removeObject(obj.Name)
        doc.recompute()
        return None

    raise ValueError(
        f"Unsupported transform action '{action}'. "
        "Expected: move, rotate, copy, array, linear_pattern, polar_pattern, mirror, delete."
    )


def _select_edges(shape: Any, selector: str | None, edge_indices: list[int] | None) -> list[int]:
    edges = list(shape.Edges)
    if not edges:
        raise ValueError("Object has no edges.")
    if edge_indices:
        valid = []
        for idx in edge_indices:
            i = int(idx)
            if 1 <= i <= len(edges):
                valid.append(i)
            else:
                raise ValueError(f"Edge index {i} out of range (1..{len(edges)}).")
        return valid

    sel = (selector or "all").strip().lower()
    if sel == "all":
        return list(range(1, len(edges) + 1))

    bb = shape.BoundBox
    tol = max(1e-4, 1e-4 * bb.DiagonalLength)
    selected: list[int] = []
    for idx, edge in enumerate(edges, start=1):
        ebb = edge.BoundBox
        if sel == "top" and abs(ebb.ZMin - bb.ZMax) <= tol and abs(ebb.ZMax - bb.ZMax) <= tol:
            selected.append(idx)
        elif sel == "bottom" and abs(ebb.ZMin - bb.ZMin) <= tol and abs(ebb.ZMax - bb.ZMin) <= tol:
            selected.append(idx)
        elif sel == "vertical" and ebb.ZLength > tol and ebb.XLength <= tol and ebb.YLength <= tol:
            selected.append(idx)
        elif sel == "horizontal" and ebb.ZLength <= tol and (ebb.XLength > tol or ebb.YLength > tol):
            selected.append(idx)
    if not selected:
        raise ValueError(f"Selector '{sel}' matched 0 edges out of {len(edges)}.")
    return selected


def _select_faces(shape: Any, selector: str | None, face_indices: list[int] | None) -> list[Any]:
    faces = list(shape.Faces)
    if not faces:
        raise ValueError("Object has no faces.")
    if face_indices:
        selected = []
        for idx in face_indices:
            i = int(idx)
            if 1 <= i <= len(faces):
                selected.append(faces[i - 1])
            else:
                raise ValueError(f"Face index {i} out of range (1..{len(faces)}).")
        return selected

    sel = (selector or "top").strip().lower()
    if sel == "all":
        return faces

    bb = shape.BoundBox
    tol = max(1e-4, 1e-4 * bb.DiagonalLength)
    selected = []
    for face in faces:
        fbb = face.BoundBox
        if sel == "top" and abs(fbb.ZMin - bb.ZMax) <= tol and abs(fbb.ZMax - bb.ZMax) <= tol:
            selected.append(face)
        elif sel == "bottom" and abs(fbb.ZMin - bb.ZMin) <= tol and abs(fbb.ZMax - bb.ZMin) <= tol:
            selected.append(face)
        elif sel == "left" and abs(fbb.XMin - bb.XMin) <= tol and abs(fbb.XMax - bb.XMin) <= tol:
            selected.append(face)
        elif sel == "right" and abs(fbb.XMin - bb.XMax) <= tol and abs(fbb.XMax - bb.XMax) <= tol:
            selected.append(face)
        elif sel == "front" and abs(fbb.YMin - bb.YMin) <= tol and abs(fbb.YMax - bb.YMin) <= tol:
            selected.append(face)
        elif sel == "back" and abs(fbb.YMin - bb.YMax) <= tol and abs(fbb.YMax - bb.YMax) <= tol:
            selected.append(face)
    if not selected:
        raise ValueError(f"Selector '{sel}' matched 0 faces out of {len(faces)}.")
    return selected


def _apply_feature(doc: Any, spec: dict[str, Any]) -> Any:
    feature = str(spec.get("feature", "")).strip().lower()
    obj = _get_object(doc, spec.get("object_name"))
    raw_name = spec.get("name")

    if feature == "fillet":
        radius = float(spec.get("radius", 1.0))
        if radius <= 0:
            raise ValueError("Fillet radius must be > 0.")
        edge_indices = _select_edges(obj.Shape, spec.get("selector"), spec.get("edge_indices"))
        target_edges = [obj.Shape.Edges[i - 1] for i in edge_indices]
        new_shape = obj.Shape.makeFillet(radius, target_edges)
        name = _sanitize_name(raw_name, f"{obj.Name}_Fillet")
        feat = doc.addObject("Part::Feature", name)
        feat.Shape = new_shape
        if raw_name:
            feat.Label = str(raw_name)
        doc.recompute()
        return feat

    if feature == "chamfer":
        distance = float(spec.get("distance", 1.0))
        if distance <= 0:
            raise ValueError("Chamfer distance must be > 0.")
        edge_indices = _select_edges(obj.Shape, spec.get("selector"), spec.get("edge_indices"))
        target_edges = [obj.Shape.Edges[i - 1] for i in edge_indices]
        new_shape = obj.Shape.makeChamfer(distance, target_edges)
        name = _sanitize_name(raw_name, f"{obj.Name}_Chamfer")
        feat = doc.addObject("Part::Feature", name)
        feat.Shape = new_shape
        if raw_name:
            feat.Label = str(raw_name)
        doc.recompute()
        return feat

    if feature == "hole":
        diameter = float(spec.get("diameter", 6.0))
        if diameter <= 0:
            raise ValueError("Hole diameter must be > 0.")
        bb = obj.Shape.BoundBox
        depth = spec.get("depth")
        if depth is None:
            hole_depth = bb.ZLength + 2.0
            z_base = bb.ZMin - 1.0
        else:
            hole_depth = float(depth) + 1.0
            z_base = float(spec.get("z", bb.ZMax - float(depth)))
        x = float(spec.get("x", (bb.XMin + bb.XMax) / 2.0))
        y = float(spec.get("y", (bb.YMin + bb.YMax) / 2.0))
        hole_type = str(spec.get("hole_type", "simple")).strip().lower()
        hole_shape = Part.makeCylinder(diameter / 2.0, hole_depth, FreeCAD.Vector(x, y, z_base))

        if hole_type == "counterbore":
            cb_d = float(spec.get("cb_diameter", diameter * 1.8))
            cb_h = float(spec.get("cb_depth", diameter * 0.6))
            cb_shape = Part.makeCylinder(cb_d / 2.0, cb_h + 1.0, FreeCAD.Vector(x, y, bb.ZMax - cb_h))
            hole_shape = hole_shape.fuse(cb_shape)
        elif hole_type == "countersink":
            cs_d = float(spec.get("cb_diameter", diameter * 1.8))
            cs_h = float(spec.get("cb_depth", (cs_d - diameter) / 2.0))
            cs_shape = Part.makeCone(
                diameter / 2.0,
                cs_d / 2.0,
                cs_h,
                FreeCAD.Vector(x, y, bb.ZMax - cs_h),
            )
            hole_shape = hole_shape.fuse(cs_shape)

        new_shape = obj.Shape.cut(hole_shape)
        name = _sanitize_name(raw_name, f"{obj.Name}_Hole")
        feat = doc.addObject("Part::Feature", name)
        feat.Shape = new_shape
        if raw_name:
            feat.Label = str(raw_name)
        doc.recompute()
        return feat

    if feature == "shell":
        thickness = float(spec.get("thickness", 2.0))
        if thickness <= 0:
            raise ValueError("Shell thickness must be > 0.")
        # Positive thickness grows outward in OCCT; negative carves inward.
        signed_t = -abs(thickness) if not spec.get("outward", False) else abs(thickness)
        face_selector = spec.get("selector")
        face_indices = spec.get("face_indices")
        faces_to_remove = (
            _select_faces(obj.Shape, face_selector, face_indices)
            if (face_selector or face_indices)
            else _select_faces(obj.Shape, "top", None)
        )
        new_shape = obj.Shape.makeThickness(faces_to_remove, signed_t, 1e-3)
        name = _sanitize_name(raw_name, f"{obj.Name}_Shell")
        feat = doc.addObject("Part::Feature", name)
        feat.Shape = new_shape
        if raw_name:
            feat.Label = str(raw_name)
        doc.recompute()
        return feat

    raise ValueError(
        f"Unsupported feature '{feature}'. Expected: fillet, chamfer, hole, or shell."
    )


def _execute_operation(doc: Any, op: dict[str, Any]) -> Any:
    kind = str(op.get("op", op.get("operation", op.get("kind", "")))).strip().lower()
    if kind in ("primitive", "box", "cylinder", "sphere", "cone", "torus", "wedge"):
        spec = dict(op)
        if kind != "primitive":
            spec["shape"] = kind
        return _create_primitive(doc, spec)
    if kind in ("union", "fuse", "cut", "subtract", "difference", "intersection", "common"):
        spec = dict(op)
        spec["operation"] = kind
        return _boolean_op(doc, spec)
    if kind == "boolean":
        return _boolean_op(doc, op)
    if kind in ("move", "rotate", "copy", "array", "linear_pattern", "polar_pattern", "mirror", "delete"):
        spec = dict(op)
        spec["action"] = kind
        return _transform_object(doc, spec)
    if kind == "transform":
        return _transform_object(doc, op)
    if kind in ("fillet", "chamfer", "hole", "shell"):
        spec = dict(op)
        spec["feature"] = kind
        return _apply_feature(doc, spec)
    if kind == "feature":
        return _apply_feature(doc, op)
    if kind == "create_sketch":
        return _create_sketch(doc, op)
    if kind == "pad":
        return _pad_sketch(doc, op)
    if kind == "revolution":
        return _revolve_sketch(doc, op)
    if kind == "loft":
        return _loft_profiles(doc, op)
    if kind == "sweep":
        return _sweep_path(doc, op)
    raise ValueError(f"Unsupported operation '{kind}'.")


def _shape_to_mesh(shape: Any, deflection: float = 0.1) -> Any:
    if MeshPart is not None:
        return MeshPart.meshFromShape(
            Shape=shape,
            LinearDeflection=float(deflection),
            AngularDeflection=0.5,
            Relative=False,
        )
    pts, facets = shape.tessellate(float(deflection))
    mesh = Mesh.Mesh()
    for f in facets:
        mesh.addFacet(pts[f[0]], pts[f[1]], pts[f[2]])
    return mesh


def _center_of_mass(shape: Any) -> FreeCAD.Vector:
    """Compute CenterOfMass safely across Part.Solid and Part.Compound (FreeCAD 0.20)."""
    if hasattr(shape, "CenterOfMass"):
        return shape.CenterOfMass
    solids = getattr(shape, "Solids", None) or []
    total_vol = 0.0
    weighted = FreeCAD.Vector(0, 0, 0)
    for solid in solids:
        vol = float(solid.Volume)
        if vol > 0 and hasattr(solid, "CenterOfMass"):
            total_vol += vol
            weighted = weighted.add(solid.CenterOfMass * vol)
    if total_vol > 0:
        return weighted * (1.0 / total_vol)
    return shape.BoundBox.Center


def _compute_metrics(
    shape: Any,
    *,
    density_g_cm3: float | None = None,
    deflection: float = 0.1,
    build_volume_mm: list[float] | None = None,
    min_wall_mm: float = 1.2,
    check_mesh: bool = True,
) -> dict[str, Any]:
    bb = shape.BoundBox
    volume_mm3 = float(shape.Volume)
    area_mm2 = float(sum(f.Area for f in shape.Faces))
    com = _center_of_mass(shape) if volume_mm3 > 0 else FreeCAD.Vector(0, 0, 0)
    is_valid = bool(shape.isValid())

    metrics: dict[str, Any] = {
        "valid_brep": is_valid,
        "solid_count": len(shape.Solids),
        "face_count": len(shape.Faces),
        "edge_count": len(shape.Edges),
        "bounding_box_mm": {
            "x_min": round(float(bb.XMin), 3),
            "x_max": round(float(bb.XMax), 3),
            "y_min": round(float(bb.YMin), 3),
            "y_max": round(float(bb.YMax), 3),
            "z_min": round(float(bb.ZMin), 3),
            "z_max": round(float(bb.ZMax), 3),
            "length_x": round(float(bb.XLength), 3),
            "width_y": round(float(bb.YLength), 3),
            "height_z": round(float(bb.ZLength), 3),
        },
        "volume_mm3": round(volume_mm3, 3),
        "volume_cm3": round(volume_mm3 / 1000.0, 4),
        "surface_area_mm2": round(area_mm2, 3),
        "center_of_mass_mm": {
            "x": round(float(com.x), 3),
            "y": round(float(com.y), 3),
            "z": round(float(com.z), 3),
        },
    }

    if density_g_cm3 is not None and density_g_cm3 > 0:
        metrics["density_g_cm3"] = round(float(density_g_cm3), 3)
        metrics["estimated_mass_g"] = round((volume_mm3 / 1000.0) * float(density_g_cm3), 3)

    warnings: list[str] = []
    if not is_valid:
        warnings.append("B-Rep shape failed FreeCAD isValid() check; inspect booleans/fillets.")
    if volume_mm3 <= 0:
        warnings.append("Shape has zero or negative volume (not a closed solid).")

    dims = [float(bb.XLength), float(bb.YLength), float(bb.ZLength)]
    bv = tuple(build_volume_mm) if (build_volume_mm and len(build_volume_mm) == 3) else DEFAULT_BUILD_VOLUME
    if dims[0] > bv[0] or dims[1] > bv[1] or dims[2] > bv[2]:
        warnings.append(
            f"Bounding box ({dims[0]:.1f} x {dims[1]:.1f} x {dims[2]:.1f} mm) exceeds "
            f"build volume ({bv[0]:.1f} x {bv[1]:.1f} x {bv[2]:.1f} mm)."
        )
    min_dim = min(dims)
    max_dim = max(dims)
    if 0 < min_dim < min_wall_mm:
        warnings.append(
            f"Minimum overall dimension ({min_dim:.2f} mm) is below recommended minimum wall ({min_wall_mm:.2f} mm)."
        )
    if min_dim > 0 and (max_dim / min_dim) > 12.0:
        warnings.append(
            f"High aspect ratio ({max_dim / min_dim:.1f}:1); part may warp or require brims/supports."
        )

    if check_mesh and volume_mm3 > 0:
        mesh = _shape_to_mesh(shape, deflection=deflection)
        is_watertight = bool(mesh.isSolid())
        has_non_manifolds = bool(mesh.hasNonManifolds())
        has_self_intersections = False
        try:
            has_self_intersections = bool(mesh.hasSelfIntersections())
        except Exception:
            has_self_intersections = False

        metrics["mesh"] = {
            "triangles": int(mesh.CountFacets),
            "vertices": int(mesh.CountPoints),
            "watertight": is_watertight,
            "manifold": not has_non_manifolds,
            "has_self_intersections": has_self_intersections,
            "deflection_mm": float(deflection),
        }
        if not is_watertight:
            warnings.append("Mesh is NOT watertight (isSolid() returned False); slicers may fail to fill it.")
        if has_non_manifolds:
            warnings.append("Mesh contains non-manifold edges/vertices.")
        if has_self_intersections:
            warnings.append("Mesh contains self-intersecting facets.")

    metrics["printable"] = (
        is_valid
        and volume_mm3 > 0
        and metrics.get("mesh", {}).get("watertight", True)
        and metrics.get("mesh", {}).get("manifold", True)
        and not metrics.get("mesh", {}).get("has_self_intersections", False)
    )
    metrics["warnings"] = warnings
    return metrics


def _export_outputs(
    doc: Any,
    job_dir: Path,
    export_objs: list[Any],
    formats: list[str],
    deflection: float,
    base_name: str,
) -> list[dict[str, Any]]:
    artifacts: list[dict[str, Any]] = []
    seen: set[str] = set()
    stem = _sanitize_name(base_name, "model").lower()
    for fmt_raw in formats:
        fmt = fmt_raw.strip().lower().lstrip(".")
        if fmt in ("stp",):
            fmt = "step"
        if fmt in seen:
            continue
        seen.add(fmt)

        if fmt == "fcstd":
            out_path = job_dir / f"{stem}.fcstd"
            doc.saveAs(str(out_path))
            content_type = "application/x-freecad"
        elif fmt == "step":
            out_path = job_dir / f"{stem}.step"
            Part.export(export_objs, str(out_path))
            content_type = "application/step"
        elif fmt == "stl":
            out_path = job_dir / f"{stem}.stl"
            if len(export_objs) == 1:
                mesh = _shape_to_mesh(export_objs[0].Shape, deflection=deflection)
            else:
                compound = Part.makeCompound([o.Shape for o in export_objs])
                mesh = _shape_to_mesh(compound, deflection=deflection)
            mesh.write(str(out_path))
            content_type = "model/stl"
        else:
            raise ValueError(f"Unsupported export format '{fmt}'. Expected: fcstd, step, stl.")

        artifacts.append(
            {
                "format": fmt,
                "filename": out_path.name,
                "path": str(out_path),
                "size_bytes": out_path.stat().st_size,
                "content_type": content_type,
            }
        )
    return artifacts


def _handle_request(req: dict[str, Any], job_dir: Path) -> dict[str, Any]:
    action = str(req.get("action", "")).strip().lower()
    if action == "status":
        ver = FreeCAD.Version()
        return {
            "ok": True,
            "freecad_version": ".".join(str(x) for x in ver[:3]),
            "freecad_build": ver[3] if len(ver) > 3 else "",
            "headless": True,
            "meshpart_available": MeshPart is not None,
            "sketcher_available": Sketcher is not None,
        }

    input_fcstd = req.get("input_fcstd_path")
    doc = None
    try:
        if input_fcstd:
            doc = FreeCAD.openDocument(str(input_fcstd))
        else:
            doc = FreeCAD.newDocument("CADPilotJob")

        deflection = float(req.get("mesh_deflection", 0.1))
        density = req.get("density_g_cm3")
        density_f = float(density) if density is not None else None
        build_volume = req.get("build_volume_mm")
        min_wall = float(req.get("min_wall_mm", 1.2))
        formats = req.get("export_formats") or []

        if action == "build":
            ops = req.get("operations") or []
            if not ops:
                raise ValueError("'operations' must contain at least one modeling operation.")
            last_obj = None
            created_names: list[str] = []
            for op in ops:
                result_obj = _execute_operation(doc, op)
                if result_obj is not None:
                    last_obj = result_obj
                    created_names.append(result_obj.Name)
            export_objs = _target_objects(doc, req.get("export_objects") or ([last_obj.Name] if last_obj else None))
            combined = (
                export_objs[0].Shape
                if len(export_objs) == 1
                else Part.makeCompound([o.Shape for o in export_objs])
            )
            artifacts = _export_outputs(
                doc, job_dir, export_objs, formats, deflection, req.get("artifact_name", "model")
            )
            return {
                "ok": True,
                "active_object": export_objs[-1].Name,
                "created_objects": created_names,
                "objects": [
                    {"name": o.Name, "label": o.Label, "type": o.TypeId}
                    for o in doc.Objects
                    if hasattr(o, "Shape")
                ],
                "geometry": _compute_metrics(
                    combined,
                    density_g_cm3=density_f,
                    deflection=deflection,
                    build_volume_mm=build_volume,
                    min_wall_mm=min_wall,
                ),
                "artifacts": artifacts,
            }

        if action == "boolean":
            res_obj = _boolean_op(doc, req)
            export_objs = [res_obj]
            artifacts = _export_outputs(
                doc, job_dir, export_objs, formats, deflection, req.get("artifact_name", res_obj.Name)
            )
            return {
                "ok": True,
                "active_object": res_obj.Name,
                "objects": [{"name": o.Name, "label": o.Label, "type": o.TypeId} for o in doc.Objects if hasattr(o, "Shape")],
                "geometry": _compute_metrics(
                    res_obj.Shape,
                    density_g_cm3=density_f,
                    deflection=deflection,
                    build_volume_mm=build_volume,
                    min_wall_mm=min_wall,
                ),
                "artifacts": artifacts,
            }

        if action == "transform":
            res_obj = _transform_object(doc, req)
            export_objs = [res_obj] if res_obj is not None else _target_objects(doc, None)
            combined = (
                export_objs[0].Shape
                if len(export_objs) == 1
                else Part.makeCompound([o.Shape for o in export_objs])
            )
            artifacts = _export_outputs(
                doc,
                job_dir,
                export_objs,
                formats,
                deflection,
                req.get("artifact_name", export_objs[-1].Name),
            )
            return {
                "ok": True,
                "active_object": res_obj.Name if res_obj is not None else None,
                "objects": [{"name": o.Name, "label": o.Label, "type": o.TypeId} for o in doc.Objects if hasattr(o, "Shape")],
                "geometry": _compute_metrics(
                    combined,
                    density_g_cm3=density_f,
                    deflection=deflection,
                    build_volume_mm=build_volume,
                    min_wall_mm=min_wall,
                ),
                "artifacts": artifacts,
            }

        if action == "feature":
            res_obj = _apply_feature(doc, req)
            artifacts = _export_outputs(
                doc, job_dir, [res_obj], formats, deflection, req.get("artifact_name", res_obj.Name)
            )
            return {
                "ok": True,
                "active_object": res_obj.Name,
                "objects": [{"name": o.Name, "label": o.Label, "type": o.TypeId} for o in doc.Objects if hasattr(o, "Shape")],
                "geometry": _compute_metrics(
                    res_obj.Shape,
                    density_g_cm3=density_f,
                    deflection=deflection,
                    build_volume_mm=build_volume,
                    min_wall_mm=min_wall,
                ),
                "artifacts": artifacts,
            }

        if action == "export":
            export_objs = _target_objects(doc, req.get("object_names"))
            artifacts = _export_outputs(
                doc,
                job_dir,
                export_objs,
                formats or ["step", "stl", "fcstd"],
                deflection,
                req.get("artifact_name", export_objs[-1].Name),
            )
            combined = (
                export_objs[0].Shape
                if len(export_objs) == 1
                else Part.makeCompound([o.Shape for o in export_objs])
            )
            return {
                "ok": True,
                "exported_objects": [o.Name for o in export_objs],
                "geometry": _compute_metrics(
                    combined,
                    density_g_cm3=density_f,
                    deflection=deflection,
                    build_volume_mm=build_volume,
                    min_wall_mm=min_wall,
                ),
                "artifacts": artifacts,
            }

        if action == "inspect":
            objs = [
                {"name": o.Name, "label": o.Label, "type": o.TypeId}
                for o in doc.Objects
                if hasattr(o, "Shape")
            ]
            target = _get_object(doc, req.get("object_name"))
            result: dict[str, Any] = {
                "ok": True,
                "object_name": target.Name,
                "objects": objs,
                "geometry": _compute_metrics(
                    target.Shape,
                    density_g_cm3=density_f,
                    deflection=deflection,
                    build_volume_mm=build_volume,
                    min_wall_mm=min_wall,
                    check_mesh=False,
                ),
            }
            compare_name = req.get("compare_object")
            if compare_name:
                other = _get_object(doc, compare_name)
                com1 = _center_of_mass(target.Shape)
                com2 = _center_of_mass(other.Shape)
                min_dist = target.Shape.distToShape(other.Shape)[0]
                result["comparison"] = {
                    "compare_object": other.Name,
                    "center_to_center_distance_mm": round(float(com1.distanceToPoint(com2)), 3),
                    "minimum_surface_distance_mm": round(float(min_dist), 3),
                }
            return result

        if action == "validate":
            target = _get_object(doc, req.get("object_name"))
            metrics = _compute_metrics(
                target.Shape,
                density_g_cm3=density_f,
                deflection=deflection,
                build_volume_mm=build_volume,
                min_wall_mm=min_wall,
                check_mesh=True,
            )
            return {
                "ok": True,
                "object_name": target.Name,
                "printable": metrics["printable"],
                "warnings": metrics["warnings"],
                "geometry": metrics,
            }

        raise ValueError(f"Unsupported worker action '{action}'.")
    finally:
        if doc is not None:
            try:
                FreeCAD.closeDocument(doc.Name)
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 2:
        sys.stderr.write("Usage: python3 -m freecad_mcp.engine.freecad_worker <request.json> <response.json>\n")
        return 2
    req_path = Path(args[0]).resolve()
    resp_path = Path(args[1]).resolve()
    job_dir = resp_path.parent
    try:
        request = json.loads(req_path.read_text(encoding="utf-8"))
        response = _handle_request(request, job_dir)
    except Exception as exc:
        response = {
            "ok": False,
            "error": str(exc),
            "error_type": type(exc).__name__,
            "traceback": traceback.format_exc(limit=5),
        }
    resp_path.write_text(json.dumps(response), encoding="utf-8")
    return 0 if response.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
