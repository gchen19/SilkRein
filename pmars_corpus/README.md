# pmars_corpus

Hand-authored sub-circuit templates that PMARS matches against.
See `design/phase_4d_pmars_strategy.md` for the strategy and
`design/phase_4d_pmars_6_subkickoff.md` for the loader contract.

## Layout

Each template lives in its own directory:

```
pmars_corpus/
├── README.md
├── <template_name>/
│   ├── manifest.json          # required
│   └── template.kicad_sch     # optional (KiCad-native authoring path)
└── ...
```

## manifest.json schema

Required fields:

| Field | Notes |
|---|---|
| `id` | Unique within the corpus. Snake-case. |
| `name` | Human-readable. |
| `role` | One of `kicad_mcp.authoring.ROLE_ENUM` or the special string `composite` (template that bridges multiple roles). |
| `source` | `silkroute`, `tscircuit/designNNN`, or another attribution. |
| `version` | Freeform semver-ish string (`1.0.0`). |

Optional:

| Field | Notes |
|---|---|
| `description` | One-paragraph human-readable summary. |
| `netlist` | Inline netlist — see schema below. If omitted, the loader extracts from the paired `template.kicad_sch`. |
| `layout` | `{grid_pitch_mm, box_positions: {box_id: [gx, gy]}}`. Optional; missing layout means all boxes at `(0, 0)`. |

### Inline `netlist` schema

```json
"netlist": {
  "boxes": [
    {"box_id": "R1", "left_pin_count": 1, "right_pin_count": 1,
     "width_grid": 2, "height_grid": 1}
  ],
  "connections": [
    {"connected_ports": [
      {"box_id": "R1", "pin_number": "1"},
      {"net_id": "VIN"}
    ]}
  ]
}
```

`Box` per-side pin counts default to `0`; `width_grid`/`height_grid`
default to `1`.

A `Connection.connected_ports` entry is either:

- `{"box_id": "<ref>", "pin_number": "<pad>"}` — a pin on a box, OR
- `{"net_id": "<name>"}` — the net handle.

Each connection should carry exactly one net handle and one or more
pin entries.

## Authoring workflow

### Manifest-only (small templates)

1. Create `<template_name>/manifest.json` with required fields +
   inline `netlist` + `layout`.
2. Run `pytest kicad_mcp/tests/test_pmars_primitives.py -k corpus` —
   the loader smoke test loads the new template and rejects
   duplicate IDs / invalid roles.

### KiCad-native (anything you'd actually layout in KiCad)

1. Author a `.kicad_sch` (use `build_project` with explicit
   `at_mm` placements, or hand-edit in KiCad PCB Editor).
2. Drop it as `<template_name>/template.kicad_sch`.
3. Write `<template_name>/manifest.json` WITHOUT a `netlist` field
   (loader will extract). `layout` can still be set explicitly to
   override the extracted positions.
4. Re-run the corpus tests.

## License & attribution

Templates derived from external sources (e.g. tscircuit's
`schematic-corpus`) must record the source in `manifest.json`'s
`source` field — `tscircuit/designNNN`. We treat the project-level
MIT statement as authoritative; per-repo declarations vary, so prefer
porting from repos with explicit `LICENSE` files.

Original SilkRoute templates use `source: "silkroute"`.
