# Phase 11d — real footprints into the emitted board (implementation)

**Branch:** `phase-11d-real-footprints` (worktree `~/SilkRoute-phase11d`,
forked from `origin/main` @ `d5ad50a`). Companion to the kickoff doc
`phase_11d_real_footprints_kickoff.md` (the *why*); this is the *how* + the
scoping correction discovered while reading the code.

## Scoping correction (the one thing the kickoff under-states)

The kickoff says 11d is "glue + fallback policy, not new research" because
"build_project already takes external libs" (`extra_lib_symbols`). That is
true for the **schematic** side only.

**PCB emission is catalog-only.** `pcb_writer.build_pcb` →
`_emit_footprint(part, …)` inlines pad geometry straight out of
`FOOTPRINT_CATALOG[part.footprint]` (a dict `{pads:[(num,(x,y),(w,h))…],
attr, namespace}`). There is **no path** today that lets `build_pcb` read an
external `.kicad_mod` and emit its pads. `parse_spec(strict=False)` only
relaxes the *schematic* footprint-string check; `_emit_footprint` and
`_compute_pad_bbox` still index `FOOTPRINT_CATALOG` unconditionally and would
`KeyError` on an unknown key.

So the foundation of 11d is a **`.kicad_mod` → catalog-entry adapter**, not
just wiring. Good news: the parser already exists
(`footprints/parse.py:parse_kicad_mod` → `Footprint`/`Pad` with number,
position_mm, rotation_deg, size_mm, pad_type, shape, drill). The adapter
converts a parsed `Footprint` into the catalog-entry shape and registers it
into `FOOTPRINT_CATALOG` under an owned-lib key. Every existing emit / DRC /
bbox path then works **unchanged**.

### Adapter rules (catalog entry from a parsed Footprint)
- One `(num, (x,y), (w,h))` tuple per pad, in file order.
- **Bake per-pad rotation into the size** for axis-aligned cases: a pad with
  `(at x y 90)` or `270` swaps `(w,h)` → `(h,w)` so the emitted axis-aligned
  roundrect has the correct footprint bbox (matches how `_qfn_pads` already
  pre-swaps top/bottom rows). Non-orthogonal rotations (45° etc.) keep the
  raw size and are flagged (rare for jellybeans; documented limitation).
- `attr` = the footprint's `attr` (smd / through_hole), passed through.
- `namespace` = the real footprint name (so the emitted block is labelled
  with the genuine land pattern, e.g. `C_0805_2012Metric`).

### Hard V1 boundary: SMD only
`_emit_pad` hardcodes `smd roundrect` + `(layers F.Cu F.Paste F.Mask)` — it
**cannot represent drills / thru-hole pads**. A fetched footprint containing
any `thru_hole`/`np_thru_hole` pad therefore **falls back to generic** with a
logged reason (`thru_hole_unsupported`). Extending `_emit_pad` to emit drills
+ paired layers is a clean follow-up slice, deliberately out of V1 (the
exit-criterion part — TPS62840 + 0805 passives — is all SMD).

## Design

### D1 — `authoring/footprint_resolver.py`
`resolve_circuit_footprints(circuit, pretty_dir, *, fetch_fn=None,
validate=True, backend="lcsc") -> (annotated_circuit, FootprintReport)`

- Operates on the **11c-annotated circuit dict** (parts carrying `mpn` +
  `package`), mirroring `mpn_resolver.resolve_circuit_mpns`.
- `fetch_fn` injectable (default = `registry.fetch_footprint` bound to the
  backend). Signature `fetch_fn(part_number, pretty_dir, *, manufacturer) ->
  FetchResult`. → fully offline-testable with a fake returning a
  `.kicad_mod` path (mirrors 11c's `search_fn`).
- For each part with an `mpn`: fetch → `parse_kicad_mod` → adapter →
  register catalog entry under key `f"{lib_name}:{safe_stem(mpn)}"` →
  rewrite `part["footprint"]` to that key. Never raises.
- Returns the annotated circuit + a `FootprintReport` (resolved / fallback
  with per-part reason). Deterministic: keys from MPN, geometry from file.

### D2 — fallback + validation (inside D1's loop)
Per-part fallback to the generic catalog (keep the part's existing/computed
generic footprint) when: no MPN; design-dependent; fetch fails / not on
LCSC; footprint has thru-hole pads; `validate_footprint` fails (pad overlaps
/ zero pads); or pad count ≠ expected pin count (when known). Every fallback
is recorded with a reason — **no silent generic substitution.**

### D3 — wiring: `circuit_to_spec(..., use_real_footprints=False)`
**Correction to the kickoff's "build_project flag":** `build_project` takes
a *spec* (post-`circuit_to_spec`), which has already dropped per-part
`mpn`/`package`, so it's the wrong layer to resolve footprints. The honest
home is **`circuit_to_spec`** — it owns footprint selection and already takes
`packages=`. New opt-in params there: `use_real_footprints=False` (default,
mirrors 11c `resolve_mpn=False`), `footprint_pretty_dir`, `footprint_fetch_fn`.
When on, `circuit_to_spec` runs `resolve_circuit_footprints` on the circuit,
which **registers the real entries into the module-level `FOOTPRINT_CATALOG`**
and rewrites each resolvable part's `footprint`. A downstream
`build_project(spec, strict_footprints=True)` then emits the real lands with
no flag of its own — the keys are already in the catalog, so the strict check
passes. Default-off → generic keys → byte-identical specs/boards (canary).
Global registration is idempotent + content-keyed (same MPN → same file →
same entry), so it can't contaminate a later generic build in the same
process.

### D4 — `tests/test_phase11d_real_footprints.py`
Fake-fetch unit tests (adapter geometry incl. rotation-swap; resolver
rewrite; each fallback branch; validation gate). One `kicad-cli`-gated e2e:
build a resolved part with `use_real_footprints=True`, assert emitted pad
geometry ≠ generic catalog and `kicad-cli pcb drc` clean. Optional
network-gated live-LCSC smoke (`@pytest.mark.skipif` on no network), like the
11c live check.

### D5 — MCP surface
Sibling `resolve_circuit_footprints` MCP tool in `server.py` (parallels
`resolve_circuit_mpns`), returning the report + the owned `.pretty` path.
Bump the tool count + `server.py` docs.

## Exit criterion (from kickoff)
TPS62840 + 0805/1008 passives: `build_project(…, use_real_footprints=True)`
emits a `.kicad_pcb` whose passive lands are the real LCSC land patterns
(pad-geometry diff vs generic catalog + `kicad-cli pcb drc` clean), a
per-part real-vs-fallback report, and **every existing build_project test
byte-identical** (flag default off).

## Env / process notes (this worktree)
- Isolated venv at `.venv` (NOT a symlink): the shared main venv's editable
  finder hard-maps `kicad_mcp` → the main checkout, and it's a meta-path
  finder that wins over PYTHONPATH — a symlinked venv silently tests the
  wrong tree. This worktree has its own `pip install -e .` so worktree source
  wins. Run tests from `kicad_mcp/` cwd via `.venv/bin/python -m pytest`.
- Concurrent agents are active elsewhere; stage paths **explicitly**
  (never `git add -A`), commit via `git commit -F <file>`.
- LCSC (tier 4, no key) is the V1 CAD source. DigiKey/UL gated (see
  `phase_10b_retrieval_coverage_findings.md`).
