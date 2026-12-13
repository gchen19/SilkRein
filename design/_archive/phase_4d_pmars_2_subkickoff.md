# Phase 4d-pmars-2 sub-kickoff — InputNetlist + CircuitBuilder primitives

Companion to `design/phase_4d_pmars_strategy.md`. This doc locks scope
+ decisions for the **first concrete PMARS slice**: pure-Python data
primitives that every later stage (matching, adapt, stitch) consumes.

## Why this first

Per the strategy doc's recommended ordering:
> 4d-pmars-2 (primitives) → 4d-pmars-1 (partitioner) → 4d-pmars-6
> (seed corpus) → 4d-pmars-3 (matching) → 4d-pmars-4 (adapt) →
> 4d-pmars-5 (stitch)

Primitives come first because they're standalone-testable with no
corpus dependency, no matching dependency, and no schematic-render
dependency. Get the data shape right; everything downstream is a pure
function over these types.

This slice ships **no behavior changes** to existing code paths.
`build_project` / `infer_and_partition_subsystems_to_sheets` /
generative placer continue to work identically. PMARS is opt-in (per
strategy-doc Decision #1) and isn't wired into emit yet.

## Scope

Three modules under `kicad_mcp/authoring/pmars/`:

| Module | Exports | Lines (target) |
|---|---|---|
| `netlist.py` | `InputNetlist`, `Box`, `Connection`, `PortRef`, `from_circuitspec`, `to_circuitspec` | ~250 |
| `normalize.py` | `normalize_netlist`, `NormalizedNetlist` | ~80 |
| `builder.py` | `CircuitBuilder`, `from_netlist`, `to_circuitspec` (CircuitBuilder method) | ~200 |

Plus a subpackage `__init__.py` exporting the public surface and a
test file `tests/test_pmars_primitives.py`.

## Data model — netlist.py

Mirrors tscircuit's `InputNetlist` shape (see
`schematic-match-adapt`), in our pure-Python flavor. Frozen
dataclasses to encourage immutability.

```python
@dataclass(frozen=True)
class PortRef:
    """A reference to one pin on a Box, OR a net handle.

    Exactly one of (box_id + pin_number) or net_id is set. Net handles
    let a Connection say 'pin X is on net N' rather than enumerating
    every pin pair in the connection.
    """
    box_id: Optional[str]
    pin_number: Optional[str]
    net_id: Optional[str]

@dataclass(frozen=True)
class Box:
    """A part as the matcher sees it — pin counts per side + grid size.

    Pin counts are per-side (left/right/top/bottom) so a matcher can
    reject a candidate that has a 4-pin chip on the left vs a template
    with a 3-pin chip on the left. width_grid/height_grid are the
    discrete-grid footprint (1 unit per pin pitch on the active side).
    """
    box_id: str           # PartSpec.ref
    left_pin_count: int
    right_pin_count: int
    top_pin_count: int
    bottom_pin_count: int
    width_grid: int
    height_grid: int

@dataclass(frozen=True)
class Connection:
    """A set of pins (and optionally a net handle) all electrically connected.

    For matching, a Connection IS the net — there's no separate Net
    object. tscircuit folded "net" into "connection with a net_id" and
    we follow.
    """
    connected_ports: tuple[PortRef, ...]

@dataclass(frozen=True)
class InputNetlist:
    boxes: tuple[Box, ...]
    connections: tuple[Connection, ...]
```

### CircuitSpec → InputNetlist (`from_circuitspec`)

- One `Box` per `PartSpec`. Side counts:
  - For 2-pin passives (R/C/L) we currently emit pins on left/right
    (KiCad-symbol default); `left_pin_count=1`, `right_pin_count=1`,
    others 0.
  - For multi-pin ICs we don't yet know per-side pin assignments
    (the `lib_symbol` parsing isn't on this slice). Side-count
    derivation **is deferred** to a follow-up; for this slice, treat
    every non-2-pin part as `width_grid=ceil(sqrt(N))`,
    `height_grid=ceil(sqrt(N))`, all pins on `left_pin_count=N`,
    others 0. This is intentionally conservative — it produces
    matches that are too permissive on side-count for ICs but
    correct for passives. Post-`pmars-3` matching will pull from
    `lib_symbol` directly.
- One `Connection` per `NetSpec`. `connected_ports` is a tuple of
  `PortRef(box_id=ref, pin_number=pad, net_id=None)`, plus a single
  `PortRef(net_id=net.name, ...)` last entry so matching can see the
  net handle.

### InputNetlist → CircuitSpec (`to_circuitspec`)

- One `PartSpec` per `Box`. `value=""`, `footprint="0603"`,
  `at_mm=(0,0)` defaults — this is for round-trip + matching, NOT
  for emit. Caller is responsible for repopulating real values.
- One `NetSpec` per `Connection`. `nodes` from `connected_ports`
  filtered to the (box_id, pin_number) entries. `name` from the
  `net_id` PortRef if present, else synthesized `"net_<idx>"`.

### Tests (per-stage canary, exit criteria)

- `test_from_circuitspec_minimal` — 2-part / 1-net spec → InputNetlist
  with 2 boxes + 1 connection.
- `test_to_circuitspec_round_trip` — `to_circuitspec(from_circuitspec(s))`
  preserves part refs + net names + node memberships. Layout fields
  (`at_mm`, `rotation_deg`) reset to defaults — round-trip is
  **netlist-only**, not layout. Document this in the docstring so
  future-self doesn't regress.
- `test_from_circuitspec_passive_pin_sides` — R + C with pads "1"/"2"
  produce `left_pin_count=1, right_pin_count=1`.
- `test_from_circuitspec_ic_conservative` — 8-pin IC produces
  `left_pin_count=8`, others 0 (conservative path; flagged in
  docstring as "tightened in pmars-3").

## Data model — normalize.py

```python
@dataclass(frozen=True)
class NormalizedNetlist:
    """Sort-canonical InputNetlist for similarity-distance comparison.

    Same data as InputNetlist, but with deterministic ordering:
    - boxes sorted by (left, right, top, bottom, width, height) tuple
      then by box_id (lexicographic)
    - connections sorted by canonical port-set hash
    - port-refs within each connection sorted by (box_id, pin_number),
      net handles last
    - box_ids and net_ids re-issued as 'B0'..'BN' / 'N0'..'NM' so
      cosmetic name differences don't perturb the hash
    """
    netlist: InputNetlist
```

`normalize_netlist(n)` is a pure function. Two structurally
identical netlists (same boxes, connections, ports — but different
ref names + ordering) MUST produce byte-identical
NormalizedNetlist (after `repr()`).

### Tests

- `test_normalize_deterministic_under_shuffle` — build a netlist,
  shuffle boxes/connections/port-refs, normalize both, expect equal.
- `test_normalize_renames_box_ids` — two netlists differing only in
  box_id ("U1"→"U7") normalize equal.
- `test_normalize_distinguishes_topology` — netlist A has R + C in
  parallel; netlist B has R + C in series. Normalized != .

## Data model — builder.py

```python
@dataclass
class CircuitBuilder:
    """Discrete-grid layout of an InputNetlist.

    Each box gets a grid coordinate (gx, gy) — integers, no fractional
    placement at this layer. Pin assignments per side are implicit
    from the Box's per-side pin counts (pmars-2 doesn't ship per-pin
    side overrides).

    Connections become 'connection paths' — for now a path is just
    the list of port refs; routing those into orthogonal segments is
    a 4d-pmars-5 (stitch) concern.
    """
    netlist: InputNetlist
    box_positions: dict[str, tuple[int, int]]   # box_id -> (gx, gy)
    grid_pitch_mm: float = 2.54  # default 100mil — KiCad schematic grid
```

- `from_netlist(n) -> CircuitBuilder` builds an empty layout (all
  positions `(0, 0)`).
- `place_box(box_id, gx, gy)` mutates one position. Returns self for
  chaining.
- `to_circuitspec(circuit_spec_template=None) -> CircuitSpec` writes
  positions back to a CircuitSpec. If a template is supplied, port
  values + footprints from it. Otherwise emits a minimal spec.
  `at_mm = (gx * grid_pitch_mm, gy * grid_pitch_mm)`.

### Tests

- `test_builder_empty_layout` — `from_netlist(n)` puts all boxes at
  `(0,0)`.
- `test_builder_place_box` — placing 3 boxes on a 5×5 grid produces
  the expected coords.
- `test_builder_to_circuitspec_grid_pitch` — `(2, 3)` at default
  pitch → `at_mm=(5.08, 7.62)`.
- `test_builder_ascii_render_stable` — placeholder ASCII grid
  serialization; deterministic snapshot.

## Public surface (`__init__.py`)

```python
from .netlist import (
    Box, Connection, InputNetlist, PortRef,
    from_circuitspec, to_circuitspec,
)
from .normalize import NormalizedNetlist, normalize_netlist
from .builder import CircuitBuilder

__all__ = [
    "Box", "CircuitBuilder", "Connection", "InputNetlist",
    "NormalizedNetlist", "PortRef",
    "from_circuitspec", "normalize_netlist", "to_circuitspec",
]
```

## Decisions locked for this slice

| # | Decision |
|---|---|
| 1 | **Frozen dataclasses everywhere.** PMARS data is immutable; mutation happens only through new instances. CircuitBuilder is the one mutable type (placement state), and even there `apply_edit` returns a new instance per strategy-doc Decision #5. |
| 2 | **IC pin-side derivation deferred.** Conservative `left_pin_count=N, others=0` for non-2-pin parts. Full per-side derivation (from `lib_symbol`) is a pmars-3 concern when matching exposes the need. Documented in `from_circuitspec` docstring. |
| 3 | **Round-trip is netlist-only, not layout.** `to_circuitspec(from_circuitspec(s))` preserves refs / pads / net membership. Layout fields (`at_mm`, `rotation_deg`, `subsystem`, etc.) reset to defaults. Tested + documented. |
| 4 | **`normalize_netlist` re-issues box_ids and net_ids.** Cosmetic name differences mustn't affect similarity scoring. Box_ids renamed to `B0..BN` in topology-sort order; net_ids to `N0..NM`. |
| 5 | **No schematic-emit hooks in this slice.** `to_circuitspec` produces a CircuitSpec, and that spec works through existing `build_sch` paths IF the caller fills value+footprint. We do not add a `build_via_pmars` entry point in this slice — that's pmars-5 (stitch) territory. |
| 6 | **Test file is a single `test_pmars_primitives.py`.** Splitting per-module is premature when total ~30 tests fit in one file. Resplit when the file crosses ~600 lines. |

## Out of scope for pmars-2

- Matching / similarity scoring (pmars-3).
- Edit operations (pmars-4).
- Stitching matched blocks with residual generative placement (pmars-5).
- Corpus authoring (pmars-6).
- Partitioning a CircuitSpec into match candidates (pmars-1).
- Per-pin side derivation for ICs (pmars-3).
- Wiring `build_via_pmars` into MCP-tool surface (pmars-5).

## Exit criteria for closing pmars-2

- [ ] `kicad_mcp.authoring.pmars` package importable; public surface stable.
- [ ] `from_circuitspec` + `to_circuitspec` round-trip preserves part-refs, net-names, node memberships on the solar_charger spec.
- [ ] `normalize_netlist` produces byte-identical output for shuffled-input pairs (10× canary).
- [ ] `CircuitBuilder.from_netlist(n).to_circuitspec()` emits a valid CircuitSpec that passes `build_project` (parts + nets present, even if positions are stub `at_mm=(0,0)`).
- [ ] All new tests pass; no regression on existing 504-test suite.

## Renders / visual-evaluation hook

PMARS renders land under `renders/phase_4d_pmars/<sub-phase>/<label>/`.
For pmars-2 there's nothing to render visually (pure data primitives),
but we set up the folder + README so pmars-3+ visual snapshots have
a place to land. The user evaluates "did PMARS improve anything?"
against a paired-rendering convention:

```
renders/phase_4d_pmars/
├── README.md
└── pmars_2_primitives/
    └── (no PNGs — primitives are non-visual; placeholder file
        documents the empty render set so we don't think it's lost)
```

Visual evaluation kicks in at pmars-5 (stitch) once a corpus +
matching pipeline can produce a rendered schematic from PMARS
output.
