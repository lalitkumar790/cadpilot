# CADPilot — Hosted Headless FreeCAD MCP Server

[![Run on Apify Store](https://img.shields.io/badge/Run%20on-Apify%20Store-00C26F?style=for-the-badge)](https://apify.com/sikarwar_lalit/cadpilot)
[![Official MCP Registry](https://img.shields.io/badge/MCP%20Registry-io.github.lalitkumar790%2Fcadpilot-2563EB?style=for-the-badge)](https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.lalitkumar790/cadpilot)

Create, modify, inspect, and DFM-validate parametric 3D CAD models in **headless FreeCAD** directly from **Claude Desktop**, **Cursor**, **Windsurf**, or any Streamable HTTP MCP client. Exports `.STEP`, `.STL`, and `.FCStd` files with zero local FreeCAD install or GUI required.

## Quick Connect (5-Line Config)

```json
{
  "mcpServers": {
    "cadpilot": {
      "url": "https://sikarwar-lalit--cadpilot.apify.actor/mcp",
      "headers": { "Authorization": "Bearer <YOUR_APIFY_TOKEN>" }
    }
  }
}
```

**[Get started on Apify Store → `https://apify.com/sikarwar_lalit/cadpilot`](https://apify.com/sikarwar_lalit/cadpilot)**  
Replace `<YOUR_APIFY_TOKEN>` with your Apify API token.

> **Repository notice:** This public repository hosts documentation and Official MCP Registry metadata (`server.json` + OIDC publishing workflow) for `io.github.lalitkumar790/cadpilot`. The hosted cloud runtime runs on Apify Standby Mode.

---

## Pricing (Apify Pay-Per-Event)

| Event | Price (USD) | Triggered By |
|---|---:|---|
| `apify-actor-start` | `$0.00005` | Automatic on Standby Actor start |
| `cad-query` | `$0.01` | `inspect_model`, `validate_printability` |
| `cad-generate` | `$0.05` | `create_primitive`, `build_cad_model`, `boolean_operation`, `transform_object`, `apply_feature`, `export_model` |
| *(free)* | `$0.00` | `check_engine_status` (failed tool calls are never billed) |

---

## MCP Tools (9)

Every modeling call executes in an isolated, stateless worker subprocess and returns direct Apify Key-Value Store download URLs (`.FCStd`, `.STEP`, `.STL`) plus bounding box, volume, surface area, center of mass, estimated mass, mesh integrity, and DFM warnings.

1. **`check_engine_status()`** — *(Free)* Reports headless FreeCAD version, module availability (`MeshPart`, `Sketcher`), and server readiness.
2. **`create_primitive(shape, ...)`** — Creates a `box`, `cylinder`, `sphere`, `cone`, `torus`, or `wedge` (optionally positioned/rotated and chained onto `source_fcstd_url`).
3. **`build_cad_model(operations[], ...)`** — Executes an ordered declarative CAD recipe atomically (primitives, sketches, `pad`, `revolution`, `loft`, `sweep`, booleans, transforms, `fillet`, `chamfer`, `hole`, `shell`).
4. **`boolean_operation(source_fcstd_url, operation, ...)`** — Runs `union`, `cut`, or `intersection` on objects inside an existing `.FCStd` URL.
5. **`transform_object(source_fcstd_url, action, object_name, ...)`** — Applies `move`, `rotate`, `copy`, `array`, `linear_pattern`, `polar_pattern`, `mirror`, or `delete`.
6. **`apply_feature(source_fcstd_url, feature, object_name, ...)`** — Adds `fillet`, `chamfer`, `hole` (`simple`, `counterbore`, `countersink`), or `shell` via 1-based indices or geometric selectors (`all`, `top`, `bottom`, `vertical`, `horizontal`, `left`, `right`, `front`, `back`).
7. **`export_model(source_fcstd_url, formats?, object_names?, ...)`** — Exports an existing `.FCStd` document to `.STEP`, `.STL`, and/or `.FCStd` with configurable `mesh_deflection`.
8. **`inspect_model(source_fcstd_url, object_name?, compare_object?, material?)`** — Reports bounding box, volume, surface area, center of mass, estimated mass, and object-to-object clearance.
9. **`validate_printability(source_fcstd_url, object_name?, build_volume_mm?, min_wall_mm?)`** — Checks B-Rep validity, positive volume, mesh watertightness, manifold edges, self-intersections, build-plate fit, minimum wall heuristics, and aspect ratio warnings.

> **Multi-step chaining:** Pass the `.fcstd` download URL from any previous step as `source_fcstd_url` to iteratively fillet, shell, inspect, or re-export with zero shared state between tenants.

---

## Resources (3) & Prompts (3)

- **Resources:** `cadpilot://capabilities`, `cadpilot://materials` (`PLA`, `PETG`, `ABS`, `ASA`, `Nylon`, `TPU`, `Aluminum 6061`, `Stainless 304`, `Brass`), `cadpilot://dfm-rules`
- **Prompts:** `design-enclosure`, `design-bracket`, `audit-for-3d-print`

---

## Example Prompts

- *"Check CADPilot engine status and list supported materials."*
- *"Build a 60 × 40 × 10 mm PETG base plate with a centered 10 mm through-hole and 2 mm top fillet. Export STEP, STL, and FCStd."*
- *"Design a 100 × 70 × 35 mm electronics enclosure with 2.5 mm walls and verify it is watertight and fits a 220 × 220 × 250 mm build plate."*
- *"Using the FCStd URL from the last step, apply a 1.5 mm chamfer to the vertical edges and report the updated mass in Aluminum 6061."*
- *"Validate this FCStd model for 3D printing and list any non-manifold or thin-wall warnings."*

---

## License

See [LICENSE](LICENSE). Hosted cloud implementation is proprietary; this repository publishes public documentation and MCP Registry metadata only.
