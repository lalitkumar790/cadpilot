# CADPilot — Headless FreeCAD MCP Server (Cloud v1.0 / v4.0)

A hosted, stateless, multi-tenant **Model Context Protocol (MCP)** server powered by **headless FreeCAD** (`freecad-python3` subprocess isolation), deployed on **Apify Standby Mode** with **Streamable HTTP** (`/mcp`), **Pay-Per-Event billing**, **Apify Key-Value Store** artifact delivery (`.FCStd`, `.STEP`, `.STL`), and built-in **3D-printability / DFM validation**.

No local FreeCAD installation or GUI required.

---

## Quick Connect (Copy-Paste MCP Client Config)

Add to **Claude Desktop**, **Cursor**, **Windsurf**, or any Streamable HTTP MCP client:

```json
{
  "mcpServers": {
    "cadpilot": {
      "url": "https://sikarwar-lalit--cadpilot.apify.actor/mcp",
      "headers": {
        "Authorization": "Bearer <YOUR_APIFY_TOKEN>"
      }
    }
  }
}
```

> Replace `<YOUR_APIFY_TOKEN>` with your Apify API token. For local development, run `python3 -m freecad_mcp.main` and point your client at `http://localhost:3000/mcp` (billing is skipped automatically outside Apify).

---

## Pricing (Apify Pay-Per-Event)

| Event | Price (USD) | Triggered By |
|---|---:|---|
| `apify-actor-start` | `$0.00005` | Automatic on Standby Actor start |
| `cad-query` | `$0.01` | `inspect_model`, `validate_printability` |
| `cad-generate` | `$0.05` | `create_primitive`, `build_cad_model`, `boolean_operation`, `transform_object`, `apply_feature`, `export_model` |
| *(free)* | `$0.00` | `check_engine_status` (and failed tool calls are never billed) |

---

## MCP Tools (9)

Every geometry-producing tool runs inside an isolated `/tmp/cadpilot-<uuid>` subprocess with a hard timeout and `finally` cleanup, uploads requested `.FCStd`, `.STEP`, and `.STL` artifacts to the **Apify Key-Value Store**, and returns direct download URLs plus bounding box, volume, surface area, center of mass, estimated mass, mesh integrity, and DFM warnings.

1. **`check_engine_status()`** — *(Free)* Reports headless FreeCAD version, module availability (`MeshPart`, `Sketcher`), and server readiness.
2. **`create_primitive(shape, ...)`** — Creates a `box`, `cylinder`, `sphere`, `cone`, `torus`, or `wedge` (optionally positioned/rotated and chained onto `source_fcstd_url`). Returns KV Store URLs + geometry & DFM metrics.
3. **`build_cad_model(operations[], ...)`** — Executes an ordered declarative CAD recipe atomically in one headless job (primitives, sketches, `pad`, `revolution`, `loft`, `sweep`, booleans, transforms, `fillet`, `chamfer`, `hole`, `shell`). Returns KV Store URLs + full validation report.
4. **`boolean_operation(source_fcstd_url, operation, ...)`** — Runs `union`, `cut`, or `intersection` on objects inside an existing `.FCStd` artifact URL.
5. **`transform_object(source_fcstd_url, action, object_name, ...)`** — Applies `move`, `rotate`, `copy`, `array`, `linear_pattern`, `polar_pattern`, `mirror`, or `delete` to an object in an existing `.FCStd` artifact URL.
6. **`apply_feature(source_fcstd_url, feature, object_name, ...)`** — Adds `fillet`, `chamfer`, `hole` (`simple`, `counterbore`, `countersink`), or `shell` using explicit 1-based `edge_indices`/`face_indices` or geometric selectors (`all`, `top`, `bottom`, `vertical`, `horizontal`, `left`, `right`, `front`, `back`).
7. **`export_model(source_fcstd_url, formats?, object_names?, ...)`** — Exports an existing `.FCStd` document to `.STEP`, `.STL`, and/or `.FCStd` with configurable `mesh_deflection`.
8. **`inspect_model(source_fcstd_url, object_name?, compare_object?, material?)`** — Lists objects and reports bounding box, volume, surface area, center of mass, optional estimated mass, and center/minimum surface distance between two objects.
9. **`validate_printability(source_fcstd_url, object_name?, build_volume_mm?, min_wall_mm?)`** — Checks B-Rep validity (`isValid()`), positive volume, mesh watertightness (`isSolid()`), manifold edges, self-intersections, build-plate fit, minimum wall heuristics, and aspect ratio warnings.

> **Multi-step chaining:** Every modeling tool accepts an optional `source_fcstd_url` (HTTPS). Pass the `.fcstd` `download_url` returned by a previous call to iteratively inspect, modify, fillet, shell, or re-export with zero shared server state between tenants.

---

## MCP Resources (3) & Prompts (3)

### Resources
- `cadpilot://capabilities` — Supported primitives, booleans, transforms, features, export formats, selectors, and PPE pricing.
- `cadpilot://materials` — Material densities (g/cm³), manufacturing processes, minimum wall thickness, and recommended clearances (`PLA`, `PETG`, `ABS`, `ASA`, `Nylon`, `TPU`, `Aluminum 6061`, `Stainless 304`, `Brass`).
- `cadpilot://dfm-rules` — Default build volume, tolerances, wall heuristics, and mesh integrity checks.

### Workflow Prompts
- **`design-enclosure`** (`length_mm`, `width_mm`, `height_mm`, `wall_mm`, `material`) — Models a shelled electronics enclosure and validates printability.
- **`design-bracket`** (`width_mm`, `base_length_mm`, `vertical_height_mm`, `thickness_mm`, `hole_diameter_mm`, `material`) — Builds a parametric L-bracket with mounting holes, fillets, and mass properties.
- **`audit-for-3d-print`** (`source_fcstd_url`, `material`, `build_volume_mm`) — Runs `inspect_model` + `validate_printability` and reports actionable DFM fixes.

---

## Example Prompts

- *"Check CADPilot engine status and list supported materials."*
- *"Build a 60 × 40 × 10 mm PETG base plate with a centered 10 mm through-hole and 2 mm top fillet. Export STEP, STL, and FCStd."*
- *"Design a 100 × 70 × 35 mm electronics enclosure with 2.5 mm walls and verify it is watertight and fits a 220 × 220 × 250 mm build plate."*
- *"Using the FCStd URL from the last step, apply a 1.5 mm chamfer to the vertical edges and report the updated mass in Aluminum 6061."*
- *"Validate this FCStd model for 3D printing and list any non-manifold or thin-wall warnings."*

---

## Architecture & Security

- **Stateless & Multi-Tenant Safe:** Every tool call spawns an isolated headless FreeCAD worker subprocess (`freecad_mcp.engine.freecad_worker`) in `/tmp/cadpilot-<uuid>` with `QT_QPA_PLATFORM=offscreen`, hard per-job timeout (`CADPILOT_TIMEOUT_SECONDS`, default `30s`), concurrency limiting (`CADPILOT_MAX_WORKERS`, default `2`), and guaranteed `finally` directory cleanup.
- **No Arbitrary Python Execution:** The legacy desktop `run_python` tool is completely excluded from the hosted cloud server.
- **SSRF Protection:** `source_fcstd_url` enforces HTTPS and blocks private/loopback/link-local/reserved IPs with strict download size (`25 MB`) and timeout (`15s`) limits and redirects disabled.
- **Multi-Tenant Billing:** Extracts `X-Actor-Request-ID` per HTTP request via `contextvars` and forwards `request_id` to `Actor.charge(event_name=..., count=1, request_id=...)` (omitting `request_id` only when unset locally).
- **HTTP Endpoints:**
  - `POST /mcp` — Stateless Streamable HTTP MCP endpoint
  - `GET /` — Apify Standby readiness probe (`x-apify-container-server-readiness-probe`) & service metadata
  - `GET /health` — JSON health check

---

## Local Development & Docker

```bash
# Install locally (requires FreeCAD Python bindings for live CAD execution)
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Run tests
pytest tests/

# Run local HTTP MCP server on http://localhost:3000/mcp
python3 -m freecad_mcp.main

# Build & run the headless FreeCAD Docker image
docker build -t cadpilot-mcp .
docker run --rm -p 3000:3000 cadpilot-mcp
```

---

## Legacy Local Desktop Mode

The desktop FreeCAD add-on (`AICopilot/`) and Windows setup helpers (`scripts/`) remain intact in this repository for students who prefer connecting Claude Desktop directly to a local FreeCAD GUI instance. They are excluded from the cloud Docker image via `.dockerignore`. See [SAMPLE_PROMPTS.md](SAMPLE_PROMPTS.md) and [SECURITY.md](SECURITY.md) for local desktop notes.
