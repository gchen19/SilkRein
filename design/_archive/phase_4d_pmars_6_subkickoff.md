# Phase 4d-pmars-6 sub-kickoff — Seed corpus + loader

Companion to `design/phase_4d_pmars_strategy.md`. This slice
ships **the corpus loader infrastructure** plus a **minimal seed
corpus (≥2 canary templates)**. Per the strategy doc, corpus authoring
itself is an ongoing curation effort; this slice gates the loader
contract so future template authoring can land incrementally.

## Why this before pmars-3

Pmars-3 (matching) needs templates to match against. Without a corpus
loader, every matching test would have to construct templates inline
in Python. The loader gives us:

1. A stable file layout for templates (so curation can happen by an
   author who isn't hacking on the matcher).
2. A clean separation between "template format / serialization" and
   "matching algorithm."
3. A reusable smoke-test surface — the corpus-coverage test (no
   duplicate names / IDs) is a single function regardless of how
   the corpus grows.

## Corpus layout (locked)

```
pmars_corpus/                  # repo-root, NOT under kicad_mcp/
├── README.md                  # authoring guide for corpus contributors
├── <template_name>/
│   ├── manifest.json          # required: id, name, role, source[, netlist]
│   └── template.kicad_sch     # optional: KiCad-native authoring path
└── ...
```

`pmars_corpus/` is at the repo root (not nested under `kicad_mcp/`)
so it's collocated with `solar_charger/`, `references/`, etc. — it's
input data, not Python code. (Note: `kicad_mcp/corpus/` is unrelated
— that's phase-10b footprint extraction.)

### `manifest.json` schema

```json
{
  "id": "resistor_divider",
  "name": "Resistor divider",
  "role": "passive",
  "description": "Two-resistor voltage divider, output tap at the mid-point.",
  "source": "silkroute",
  "version": "1.0.0",
  "netlist": {
    "boxes": [
      {"box_id": "R1", "left_pin_count": 1, "right_pin_count": 1,
       "width_grid": 2, "height_grid": 1},
      {"box_id": "R2", "left_pin_count": 1, "right_pin_count": 1,
       "width_grid": 2, "height_grid": 1}
    ],
    "connections": [
      {"connected_ports": [
        {"box_id": "R1", "pin_number": "1"},
        {"net_id": "VIN"}
      ]},
      {"connected_ports": [
        {"box_id": "R1", "pin_number": "2"},
        {"box_id": "R2", "pin_number": "1"},
        {"net_id": "VOUT"}
      ]},
      {"connected_ports": [
        {"box_id": "R2", "pin_number": "2"},
        {"net_id": "GND"}
      ]}
    ]
  },
  "layout": {
    "grid_pitch_mm": 2.54,
    "box_positions": {"R1": [0, 0], "R2": [0, 2]}
  }
}
```

Required fields: `id`, `name`, `role`, `source`, `version`.
Optional: `description`, `netlist`, `layout`.

If `netlist` is omitted, the loader extracts it from
`template.kicad_sch` via `kicad_mcp.authoring.sch_extractor.extract_spec`
+ `from_circuitspec` (KiCad-native path, Decision #4 of the strategy
doc). If `netlist` IS present in the manifest, it takes precedence —
this is the "manifest-only" path that lets curators define small
templates without authoring a full `.kicad_sch`.

`layout` is also optional. When absent, the loader produces an empty
`CircuitBuilder` (every box at `(0, 0)`) — useful for matching
against; not for stitching. Stitching (pmars-5) requires layout to
be present.

## Module surface

`kicad_mcp/authoring/pmars/corpus.py`:

```python
@dataclass(frozen=True)
class Template:
    id: str
    name: str
    role: str
    source: str         # "silkroute" | "tscircuit/designNNN" | …
    version: str
    description: str
    netlist: InputNetlist
    layout: CircuitBuilder

def load_corpus(path: Path) -> tuple[Template, ...]:
    """Walk ``path``, load every ``<name>/manifest.json``, return tuple
    of Templates sorted by id."""

def load_template(manifest_path: Path) -> Template:
    """Load a single template from its manifest path."""
```

## Decisions locked

| # | Decision |
|---|---|
| 1 | **Manifest-only path AND KiCad-native path both supported.** Strategy-doc Decision #4 says corpus is KiCad-native, but for v1 of the loader we accept inline-netlist manifests too — small-scale curators can ship a 2-3 part template without authoring a full .kicad_sch. The decision is relaxed to "KiCad-native is preferred but not required." |
| 2 | **Templates live at `pmars_corpus/` at repo root**, not nested under `kicad_mcp/`. |
| 3 | **Templates are immutable (frozen dataclasses).** Pmars-4 (adapt) returns NEW templates per edit op (strategy-doc Decision #5). |
| 4 | **`role` must be a value in `ROLE_ENUM`** OR the special string `"composite"` (template that bridges multiple roles, e.g. boost_converter). Validated in the loader. |
| 5 | **`version` is semver-ish but not enforced.** Strategy-doc open-question; for now it's a freeform string that the matcher logs but doesn't act on. |
| 6 | **Initial canaries: `resistor_divider` + `rc_filter` (manifest-only)**. Both 2-part templates that exercise the loader without requiring KiCad authoring. KiCad-native authoring lands as the corpus grows. |
| 7 | **Extraction from `.kicad_sch` reuses existing `extract_spec`** — no duplication. The extracted dict goes through `parse_spec(strict=False)` then `from_circuitspec`. |

## Tests

- `test_load_template_manifest_only` — the inline-netlist path.
- `test_load_template_validates_role` — role outside `ROLE_ENUM ∪ {composite}` raises.
- `test_load_template_missing_required_field` — missing `id`/`name`/`role`/`source`/`version` raises.
- `test_load_corpus_empty_dir` — returns empty tuple.
- `test_load_corpus_no_duplicates` — two templates sharing an `id` → loader raises.
- `test_seed_corpus_resistor_divider` — verify the actual seed template files load.
- `test_seed_corpus_rc_filter` — same for the second canary.
- `test_load_corpus_returns_sorted` — output is sorted by `id`.

KiCad-native path test (`test_load_template_from_kicad_sch`) deferred
to the first time we author a `.kicad_sch` template — leaving it
unimplemented but documented.

## Out of scope for pmars-6 v1

- Authoring 10 hand-laid-out KiCad-native templates (curation work,
  separate task per the strategy doc).
- Per-template extract round-trip benchmarks (lands when KiCad-native
  templates are authored).
- Automated corpus generation from existing designs (LLM extraction —
  see strategy doc "Out of scope").
- Versioning migrations (open-question in strategy doc).

## Exit criteria

- [ ] `kicad_mcp.authoring.pmars.corpus` package importable.
- [ ] Manifest-only path: ≥2 seed templates load + match their stated
      role.
- [ ] `load_corpus` rejects duplicates + invalid roles.
- [ ] `pmars_corpus/README.md` documents the authoring workflow for
      future contributors.
- [ ] No regression on existing 534-test suite.
