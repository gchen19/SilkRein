# Phase 10c — 3D model attachment (V1: library-lookup tier)

Closes the "footprint has no 3D" gap by reusing existing STEP libraries:
the KiCad AppImage bundles 7,236 `.step` files (~2.1 GB) covering
essentially every standard package family, and Phase 10b's DigiKey tier
already extracts UL `.step` files into `<out_dir>/<slug>/`. V1 does
no 3D generation — it indexes those sources, attaches the right STEP
to each `.kicad_mod`, and validates that the model's bounding box
matches the footprint courtyard.

No runtime dep on FreeCAD or any CAD kernel. DriftPin is used at test
time only as an authoritative validator (skipped when absent). V2 (hand-
rolled body primitives via pure-Python STEP/WRL writers) is a separate
follow-up and not in scope here.

## Coverage check (already verified)

- Bundled KiCad 10 libraries: **7,236 STEP files across 105 `.3dshapes/`**.
- Solar_charger 12-footprint sweep: **9 HIT against bundled, 3 HIT against
  on-disk UL files** (BQ25622, TPS61235, Phoenix terminal — these ship
  `.stp` alongside their `.kicad_mod` in `ul_*/`), 1 expected MISS
  (TestPoint — flat copper, no meaningful 3D).
- Effective V1 coverage on real designs: ~100%.

## File layout

```
kicad_mcp/threed/
  __init__.py         # public API: attach_3d, find_model, validate_aabb
  index.py            # build & cache {footprint_stem: step_path} dict
  resolve.py          # namespace alias rules + family fallback
  attach.py           # write (model …) block into .kicad_mod
  validate.py         # pure-Python STEP AABB extractor + courtyard check
  install.py          # one-shot AppImage extract + KICAD_3DMODEL_DIR hint
  driftpin_check.py   # OPTIONAL test-time FreeCAD validator
tests/
  test_threed_index.py
  test_threed_resolve.py
  test_threed_attach.py
  test_threed_validate.py
  test_threed_solar_charger.py     # end-to-end against the 12 real footprints
```

Total ~600 LOC excluding tests. No new third-party deps.

## Module responsibilities

### `index.py` — find every STEP we know about

```python
@dataclass(frozen=True)
class ModelEntry:
    path: Path                 # absolute path to .step / .stp
    stem: str                  # filename without extension
    library: str               # e.g. "Package_SO" — directory name minus .3dshapes
    source: str                # "kicad_bundled" | "ul_on_disk" | "user"

def build_index(
    kicad_3dmodel_dir: Optional[Path] = None,    # defaults to env var
    ul_search_roots: Sequence[Path] = (),        # e.g. [out_dir, library_dir]
    extra_roots: Sequence[Path] = (),
) -> dict[str, list[ModelEntry]]:
    """Walk every known source, return {stem: [entries]} keyed by stem
    (case-sensitive — matches KiCad's footprint naming convention).
    Multiple entries per stem when the same name lives in more than one
    library; resolve.py picks one via priority rules.
    """
```

- Cached: `~/.cache/kicad_mcp/threed_index.json`, invalidated by
  mtime of any indexed root + version field. Stale-cache rebuild is
  ~2-3 s for the full bundled tree on first run; sub-50 ms after.
- `kicad_3dmodel_dir` discovery order: explicit arg → `$KICAD_3DMODEL_DIR`
  → conventional paths (`/usr/share/kicad/3dmodels`, `~/.local/share/kicad/3dmodels`).
  When only the live AppImage mount is present (`/tmp/.mount_kicad*`), log
  a warning pointing to `install.py` because that mount is ephemeral.

### `resolve.py` — alias rules

```python
@dataclass(frozen=True)
class ResolveRule:
    name: str
    match: Callable[[FootprintSpec], bool]
    candidates: Callable[[FootprintSpec], list[str]]   # stems to try in order

DEFAULT_RULES = [
    # kicad_mcp:* namespace → upstream Package_* libraries
    ResolveRule("twopad_smd",  ..., lambda s: [f"R_{s.size_code}_{s.metric_code}Metric",
                                                f"C_{s.size_code}_{s.metric_code}Metric"]),
    ResolveRule("soic",        ..., lambda s: [f"SOIC-{s.pincount}_{s.body_w}x{s.body_l}mm_P{s.pitch}mm"]),
    ResolveRule("tssop",       ..., lambda s: [f"TSSOP-{s.pincount}_{s.body_w}x{s.body_l}mm_P{s.pitch}mm"]),
    ResolveRule("qfn",         ..., lambda s: [f"QFN-{s.pincount}-1EP_{s.body_w}x{s.body_l}mm_P{s.pitch}mm_EP{s.ep_w}x{s.ep_l}mm",
                                                 f"QFN-{s.pincount}_{s.body_w}x{s.body_l}mm_P{s.pitch}mm"]),
    ResolveRule("sot23",       ..., lambda s: [f"SOT-23-{s.pincount}"]),
    ResolveRule("sod",         ..., lambda s: [f"D_{s.package_family}_{s.body_w}x{s.body_l}mm_P{s.pitch}mm"]),
    ResolveRule("to220",       ..., lambda s: [f"TO-220-{s.pincount}_Vertical",
                                                 f"TO-220-{s.pincount}_Horizontal_TabDown"]),
    ResolveRule("bga",         ..., lambda s: [f"BGA-{s.pincount}_{s.body_w}x{s.body_l}mm_Layout{s.rows}x{s.cols}_P{s.pitch}mm"]),
    # ... one per family
]

def resolve(spec: FootprintSpec, index: dict[str, list[ModelEntry]]) -> Optional[ModelEntry]:
    """Try alias candidates in order; first index hit wins. Returns None
    when no rule matches OR no candidate has an indexed entry.
    """
```

**Source priority when a stem has multiple entries:**
1. `ul_on_disk` (most specific — came with the actual MPN)
2. `user` (explicit `extra_roots` override)
3. `kicad_bundled` (generic per-family fallback)

`FootprintSpec` is built from either the existing `FootprintExtraction`
(LLM tier) or directly from the parametric generator's input — both already
carry the dimensions we need. Add a `to_spec()` helper to each generator.

### `attach.py` — emit the `(model …)` block

```python
def attach_model(
    kicad_mod_path: Path,
    model_path: Path,
    *,
    offset_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
    rotate_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
    scale_xyz: tuple[float, float, float] = (1.0, 1.0, 1.0),
    path_style: str = "kiprjmod",   # "kiprjmod" | "kicad_3dmodel_dir" | "absolute"
    in_place: bool = True,
) -> AttachResult:
    """Append a (model …) block to the footprint. Path is rewritten per
    path_style; mirrors the convention KiCad's own libraries use.
    """
```

- Existing `(model …)` blocks for the same path are replaced, not duplicated
  (idempotent regeneration).
- Path styles:
  - `kiprjmod` — `${KIPRJMOD}/<rel>` for the per-slug layout
  - `kicad_3dmodel_dir` — `${KICAD_3DMODEL_DIR}/<lib>/<stem>.step` for the shared library
  - `absolute` — only for ad-hoc / debug; default off
- Block format matches UL's emission (see solar_charger/ul_*/KiCADv6/*.kicad_mod
  for reference: `(model "…" (offset (xyz 0 0 0)) (scale …) (rotate …))`).

### `validate.py` — pure-Python STEP AABB check

```python
@dataclass(frozen=True)
class AabbCheckResult:
    ok: bool
    model_bbox_mm: tuple[float, float, float]      # x, y, z extents
    courtyard_bbox_mm: tuple[float, float]         # x, y from .kicad_mod
    delta_pct: tuple[float, float]                 # signed % difference per axis
    warnings: list[str]

def validate_aabb(step_path: Path, kicad_mod_path: Path, *, tolerance_pct: float = 15.0):
    """Read STEP cartesian_points, compute AABB, compare against footprint
    courtyard. Refuses with a warning when delta > tolerance_pct on any
    horizontal axis (Z is informational only — package heights vary).
    """
```

STEP AP214 stores vertex positions as `CARTESIAN_POINT('',(x,y,z))`. A
pure-Python regex sweep over the file extracts every coordinate triple
in seconds for sub-MB STEP files. We don't need to parse topology — just
extents — so we skip the full BREP graph entirely.

Tolerance default `15%` is generous because:
- Bundled KiCad models include lead extents (gull-wing tips), our courtyard
  doesn't always
- Cosmetic body chamfers shift the bbox a few %
- Catches gross errors (wrong-size model attached) without flagging legitimate
  family-fallback hits

Refusal is a warning, not a hard fail — the (model …) block is still
written; the caller decides whether to ship.

### `install.py` — one-shot bundled-model extract

```python
def extract_appimage_models(
    appimage_path: Path,
    cache_dir: Path = Path("~/.local/share/kicad_mcp/3dmodels").expanduser(),
    force: bool = False,
) -> ExtractResult:
    """Run `<appimage> --appimage-extract` in a tmpdir, copy
    share/kicad/3dmodels/ into cache_dir, print the
    `export KICAD_3DMODEL_DIR=…` hint. ~2 min wall, ~2 GB disk.
    """

def detect_kicad_3dmodel_dir() -> Optional[Path]:
    """Try $KICAD_3DMODEL_DIR, conventional install paths, then the
    cache_dir from extract_appimage_models. Returns None when nothing
    is found — index.py falls through to UL-on-disk only.
    """
```

CLI: `python -m kicad_mcp.threed install [--appimage PATH] [--cache-dir DIR]`

First-run UX from `generate_part`: when no `KICAD_3DMODEL_DIR` is set
AND no cache is found, emit one warning on the GeneratePartResult
(`"3D model lookup disabled: run `python -m kicad_mcp.threed install`
to enable"`) and continue without attaching. Don't fail the whole part.

### `driftpin_check.py` — optional FreeCAD-backed validator

```python
def driftpin_available() -> tuple[bool, str]:
    """True iff `driftpin` is on PATH AND `driftpin ping` succeeds."""

def validate_with_freecad(step_path: Path) -> FreeCadValidationResult:
    """Open STEP via DriftPin, return parse-success + mass_properties.BoundBox.
    Shells out to `driftpin run` with a small script; ~3 s per call.
    Used in `tests/test_threed_validate.py` as ground truth for the
    pure-Python AABB extractor on a handful of representative STEPs.
    """
```

This is **test infrastructure only** — imported by `tests/`, never by
`kicad_mcp/threed/__init__.py`. Tests using it carry
`@pytest.mark.skipif(not driftpin_available()[0], reason=…)` so the
suite stays green on machines without FreeCAD.

The contract being tested: "our pure-Python AABB matches FreeCAD's
OpenCASCADE AABB to within 0.01 mm on every axis for these N reference
STEPs." Pass that on the bundled SOIC-8 / QFN-32 / 0603 / BGA-256 samples
and we trust the pure-Python reader for everything else.

## Integration with `generate_part`

Two extension points in `kicad_mcp/extraction/generate_part.py`:

### 1. New `attach_3d` parameter

```python
def generate_part(
    part_number: str,
    *,
    # … existing args …
    attach_3d: bool = True,
    threed_index: Optional[dict[str, list[ModelEntry]]] = None,
) -> GeneratePartResult:
```

- Default on; opt-out for callers that explicitly want a footprint-only
  bundle.
- `threed_index` is the cached index from `build_index()`. When None,
  `_build_outputs` builds-or-loads it. Pass an existing one when batch-
  generating many parts to amortize the index load.

### 2. New step in `_build_outputs`

After the footprint write (line 1062) and before the symbol build:

```python
# --- 3D model attachment ----------------------------------------------
if attach_3d:
    from ..threed import attach_3d_model
    spec = _spec_from_extraction(extraction)
    threed_res = attach_3d_model(
        kicad_mod_path=fp_res.path,
        spec=spec,
        index=threed_index,
        out_root=out_root,
        slug=slug,
        library_dir=library_dir,
    )
    if threed_res.ok:
        result.kicad_3d_path = threed_res.step_path
        result.kicad_3d_source = threed_res.source       # "kicad_bundled" | "ul_on_disk"
    result.warnings.extend(f"3d: {w}" for w in threed_res.warnings)
```

`attach_3d_model` is the orchestrator:
1. Resolve via `resolve.py` — get the chosen `ModelEntry`
2. Copy/symlink the `.step` to the configured output location
   (per-slug or shared `.3dshapes/`)
3. Write the `(model …)` block via `attach.py`
4. Validate AABB; record warnings

### 3. `GeneratePartResult` additions

```python
@dataclass
class GeneratePartResult:
    # … existing fields …
    kicad_3d_path: Optional[Path] = None
    kicad_3d_source: Optional[str] = None      # which tier hit
```

### 4. Library-registration extension

`_register_extraction_with_library` already copies the `.kicad_mod` to
`<library_dir>/<namespace>.pretty/`. Add a parallel copy:

```python
if result.kicad_3d_path and result.kicad_3d_path.is_file():
    shared_3d = library_dir / f"{footprint_lib_namespace}.3dshapes"
    shared_3d.mkdir(exist_ok=True)
    dest = shared_3d / result.kicad_3d_path.name
    shutil.copyfile(result.kicad_3d_path, dest)
    # Rewrite the (model …) block in the COPIED footprint to use
    # ${KICAD_3DMODEL_DIR}/<namespace>.3dshapes/<file>.step
    attach.attach_model(
        shared_pretty / result.kicad_mod_path.name,
        dest,
        path_style="kicad_3dmodel_dir",
    )
```

Per-slug bundle still uses `${KIPRJMOD}/…` paths; shared-library bundle
uses `${KICAD_3DMODEL_DIR}/…`. Both work, matching the layout for
which they'll be used.

**Since #801** the name written is `${KICAD10_3DMODEL_DIR}`, which KiCad 10
defines by itself; it does not resolve the unversioned name unless that is
exported. The unversioned name is still read.

### 5. `library_server/installer.py` hint

Currently prints the 3 lib-table rows. Append a fourth hint when a
`.3dshapes/` dir exists:

```
# Add to your shell rc:
export KICAD_3DMODEL_DIR=<library_dir>
```

## MCP tools

Three new tools on `server.py`:

```python
@mcp.tool()
def attach_3d_model(kicad_mod_path: str, spec_overrides: dict = {}) -> dict:
    """Attach a 3D model to an existing .kicad_mod using the lookup index.
    Standalone version of what generate_part does inline."""

@mcp.tool()
def find_3d_model(footprint_stem: str) -> dict:
    """Return all index entries for a stem — useful for the agent to
    inspect what's available before attaching."""

@mcp.tool()
def install_3d_library(appimage_path: str = "", cache_dir: str = "") -> dict:
    """One-shot AppImage extract; sets up KICAD_3DMODEL_DIR-targetable cache."""
```

`generate_part` and `describe_part` get a `has_3d_model: bool` field in
their introspection output (describe_part's existing `generated_output`
section).

## Test plan

### Unit

- `test_threed_index.py` — synthetic tmp tree with N fake `.step` files;
  assert the index round-trips, picks priority correctly, handles missing
  KICAD_3DMODEL_DIR cleanly.
- `test_threed_resolve.py` — golden-fixture: for each generator family,
  assert the candidate stems are computed correctly; assert real bundled
  stems hit (when KICAD_3DMODEL_DIR is set; skip otherwise).
- `test_threed_attach.py` — round-trip a synthetic `.kicad_mod`, assert
  the (model …) block lands in the right place with the right path
  style; assert idempotent rewrite (same path twice = one block, not two).
- `test_threed_validate.py` — pure-Python AABB on hand-crafted minimal
  STEP files where extents are known; the DriftPin cross-check (if
  available) validates on 4 representative real STEPs.

### Integration

- `test_threed_solar_charger.py` — for each of solar_charger's 12 footprint
  references, run resolve → attach → validate; assert ≥ 11/12 succeed
  (TestPoint expected miss). This is the V1 acceptance bar.
- `test_generate_part_attaches_3d.py` — extend the existing LM358
  checkpoint-hit test: assert `kicad_3d_path` is set and the emitted
  `.kicad_mod` contains a `(model …)` block pointing at the right stem
  in `Package_SO.3dshapes/`.

### Regression

- Phase 10b suite must stay green with `attach_3d=True` defaults
  (currently 383 passing — no test asserts absence of a model block).
- Phase 5 `export_fab_package(include_3d=True)` on a generate_part-emitted
  bundle should now include the IC bodies in `board.step`, not just the
  KiCad outline + pad copper. Verify visually on the Phase 8 LPF.

## What V1 explicitly does NOT do

- No 3D generation. Parts whose footprint stem doesn't match any indexed
  STEP get a `warnings.append("no 3D model found for stem X")` and no
  `(model …)` block — `attach_3d=True` is best-effort.
- No `.wrl` emission. KiCad 10 bundle ships zero WRL files; the raytracer
  derives material from STEP. Adding WRL is V2 work if KiCad's raytracer
  output is ever judged inadequate.
- No model rotation/offset auto-derivation. Default `(0,0,0)` offset+rotate
  matches the bundled libs' convention (they're authored to KiCad's pad-1
  centroid). Per-stem corrections can be added to the resolve rules later.
- No git-clone of upstream `kicad/packages3D`. The AppImage's bundled
  copy is the same content. Add upstream-git as V2 fallback only if
  someone needs models newer than their installed KiCad.

## What V2 might add

- Pure-Python WRL / STEP writers for parametric body primitives, covering
  the long-tail parts that aren't in bundled libs and aren't on UL.
  DriftPin promoted from "test validator" to "reference implementation
  oracle" — emit via FreeCAD, snapshot the byte output, hand-roll a
  Python writer that produces equivalent files.
- LibraryBackend variant that fetches kicad/packages3D directly when a
  newer version of a model is needed.
- Render-pane integration: `render_part` shows a STEP-derived isometric
  view alongside the symbol + footprint SVGs.
- Auto-derive per-stem rotate/offset corrections by comparing the
  STEP's centroid to the footprint's pad-1 location.

## Open questions deferred (don't block V1)

- How to handle KiCad's `.glb` support added in 9+ — should we ever
  prefer GLB when both are indexed? Probably not; STEP is still the
  mechanical-truth format.
- Should `attach_3d=True` be the default when `library_dir=` is set, but
  off for per-slug? Currently default-on uniformly; revisit if shared
  library writes become a perf concern.
- Solar_charger source has 3 footprints with bespoke project-local
  libraries (BQ25622, TPS61235, Phoenix). Those work today via the
  UL-on-disk source; check that round-tripping a `generate_part(BQ25622)`
  hits the same STEP rather than a generic QFN fallback.
