# SR-712 exporter half — the fill is the copper, and the mesh does not have to know

**2026-08-22.** Slice 1 (`openems_712_filled_polygon_2026-08-01.md`) landed the
fill-aware parse and the non-meshing consumers; slice 2
(`openems_712_decimation_2026-08-01.md`) measured that decimation cannot make a
fill meshable and sketched a forced-line policy instead (§4). This is that
policy, shipped, with the two traps it uncovered on the way.

## 1. The policy

`export_to_csxcad(pour_geometry="auto")`:

1. **Draw the fill islands as exact geometry** — one `AddLinPoly` per
   `filled_polygon` per layer (`pdn.zone_copper_polygons`). CSXCAD rasterizes
   a 12 695-vertex polygon onto whatever grid exists; the geometry costs
   nothing at mesh time.
2. **Do not force a line per fill vertex.** The forced-line set is the
   outline path's: pour *outline* vertices (a handful, every one a real
   feature) plus the track/pad/via ± clearance edges the exporter already
   computed for its carves. Those edges are where the fill's boundary runs
   along the copper under test — which is the only boundary detail the mesh
   needs on-grid. The fill's own arcs, relief spokes and island edges
   rasterize on the grid they fall in.
3. **Do not draw the reconstructions.** Track carves, pad carves, via
   anti-pads and keepout boxes are not emitted in fill mode — the fill already
   has every one of those voids, exactly. They are counted as
   `summary["pour_geometry"]["carve_hints"]` because their edges still go to
   the mesher.
4. **Refuse a fill that is not the filler's answer for this routing.**
   `pdn.detect_stale_fills` runs first (memoised on the file's identity —
   ~3 s on solar_charger, and the region planner re-exports per rung); any hit
   drops the whole board to the outline path with a warning that names the
   copper. `pour_geometry="fill"` overrides that, flagged; `"outline"` forces
   the old path for A/B work.

Measured consequences, no solver needed:

| board | mode | islands / vertices drawn | forced lines vs outline path | reconstructions |
|---|---|---|---|---|
| all 11 `examples/phase_7c_openems` | fill | = outline (fills are synthetic, see §3) | **identical** | 0 drawn (were 0–2 anti-pads) |
| `tag_pcb_antenna` | fill | 3 / 3 650 | identical + the keepout boundary | 0 drawn (were 114 carves + 26 anti-pads) |
| `solar_charger` (after §2) | fill | 42 / 44 733 | **identical** | 0 drawn (were 1 054 carves + 767 anti-pads) |

The SR-662 keepout is subsumed: on the antenna board, 361 probe points inside
`ANTENNA_KEEPOUT` on each layer are all inside the GND *outline* and **none**
inside the GND *fill* — with `honor_copper_keepouts` off. The carve that took
a 3.7 M-cell setup solve to validate is now a property of the input.

## 2. solar_charger's fill was stale — since SR-559

`detect_stale_fills` found 8 hits on the testbed: `+5V` tracks on B.Cu inside
the GND fill. Not a false positive — `fdf0bbd0` (SR-559, 2026-08-08) rerouted
+5V off the In2.Cu plane and did not refill. Every fill consumer since has
been reading a B.Cu plane with no clearance around +5V.

`KiCadCli.refill_zones` (`kicad-cli pcb drc --refill-zones --save-board`)
fixes the fill in 6 s and **rewrites the file format** — `(version 20241229)`
→ `20260206`, `generator_version "10.0"`, new `tenting`/`covering`/`plugging`
syntax: 6 472 non-fill lines. That is a migration of the integration testbed,
not a refill, and it is not what SR-559 owed. The committed fix transplants the
19 zones' `filled_polygon` blocks (matched by zone uuid) into the original
file: the diff is fills only (7 non-`xy` lines, all `(layer …)` tags because
the island count per layer changed), format untouched, 43 → 42 islands,
35 981 → 44 733 vertices, 0 stale.

⚠ The 08-01 numbers in the issue and the earlier design notes (35 981
vertices, coverage 0.0000–0.9412 on the ten high-speed nets) were measured on
the stale fill. The continuity gate's verdicts did not change with the fresh
fill (the tests still pass), but any number quoted from that fill should be
re-measured before it is used as a baseline.

## 3. Every study fixture's fill is synthetic — and a via check is what catches it

`test_export_via_transition_fixture_geometry` failed in fill mode:
`via_antipads == 0`. Correct for fill mode — except that `via_transition`'s
"fill" is a solid rectangle **with no anti-pad hole around the signal via**.
It was never computed by a filler: the authoring emitters write a
`filled_polygon` equal to the zone outline (`ifa.py`, `xtalk.py`,
`distributed_elements.py`), and all 11 `examples/phase_7c_openems` boards carry
one. Trusting it would short the signal via to In1/In2 in the model, silently,
on the fixture that exists to measure a via transition.

`detect_stale_fills` checked tracks and pads. A via through a plane is neither,
and it is exactly the copper a synthetic fill fails to clear. It now checks
vias: `via_transition` reads stale (→ outline path, unchanged mesh and
geometry, test passes as before); the other ten fixtures have no foreign copper
crossing their planes and read clean — their fills *are* their outlines, so
fill mode draws the identical polygon. Real fills (bq25622, lt3045,
tag_int_antenna, tag_pcb_antenna, refilled solar_charger) have the hole and
read clean. 0 false positives, 1 true positive the old check missed.

## 4. Rasterization risk, and the gate for it

What fill mode trades: a feature the forced lines do not capture (a relief
spoke, an island neck) rasterizes at the local cell size and can vanish or
bridge. The instrument for that is the pre-solve PEC-connectivity check
(`diagnose.check_rasterized_connectivity`), which grades the exact
rasterization the solve would use. Measured here on `tag_int_antenna`
(2-layer, real fills, 132 tracks / 42 vias), fill vs outline:

| setup | mode | mesh | PEC points | verdict | setup wall |
|---|---|---|---|---|---|
| whole board, λ/30 = 0.94 mm (0.25 mm traces) | outline | 531×463×21, 5.16 M | 924 622 | **fails** — GND not isolated, 3 bridge clusters on B.Cu | 112 s |
| | fill | **identical** | 860 784 (−7 %) | **fails** the same way — bridges at different places, because the copper differs | 71 s |
| 12×13 mm crop round `RESET_N`'s first port, 0.3 mm, crop-edge GND stitching | outline | 394×414×46, 7.50 M | 525 843 | **passes** — port on metal, GND isolated | 30.7 s |
| | fill | **identical** | 425 154 (−19 %) | **passes** — port on metal, GND isolated | 13.8 s |

Three things to read out of that. The mesh is identical in every row — the
forced-line policy holds on a real filled board, not just on the fixtures.
At a mesh too coarse for the board the gate fails in both modes, which is
the gate doing its job, not fill mode adding a failure. At a mesh that
resolves the copper, fill mode passes with 19 % less PEC in the model — the
thermal reliefs, clearances and anti-pads the outline path filled in — and
sets up 2.2× faster because it draws no carve primitives (the outline path
emitted 114 track carves and 26 anti-pads on this board's sibling).

## 5. Not shipped

* **Thermal-relief fidelity on coarse grids.** A relief spoke is ~0.3 mm; the
  background grid at λ/30 is ~0.9 mm at 5 GHz. Whether a same-net via still
  connects to its plane through rasterized spokes is the connectivity gate's
  call per setup, not a guarantee of this policy. The outline path modeled
  the connection as solid, which was wrong the other way.
* **`_crop_stitch_points` and the copper-extent bbox still read outlines.**
  Containment tests for crop-edge stitching and the board bbox are
  outline-based and conservative; nothing here needed them to change.
* **Region clip of a fractured ring** is Sutherland–Hodgman against a convex
  rectangle. It is correct for the area but can emit zero-area slivers
  where a void crosses the crop edge; those are filtered by area. A crop
  edge through a slit produces a valid but odd-looking ring.

## 6. Carried forward

* **A synthetic artifact that looks like a measurement is worse than none.**
  The emitters' placeholder fills made every fixture look pre-filled; the
  first consumer that trusted one would have shorted a via. Anything that
  writes `filled_polygon` without running the filler should say so in the
  file, or not write it.
* **"Refill" is a format migration on a newer KiCad.** Check the version
  line before committing what a CLI wrote back.
* **An upper bound that happened to agree is still an upper bound.** The
  continuity verdicts survived the fresh fill, which is luck, not a property.
