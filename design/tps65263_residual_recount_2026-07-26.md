# tps65263 residual re-count — SR-118 re-scoped by measurement (2026-07-26)

Epic SR-121's last technical slice, SR-118, was written against a **2-item** residual
(“VOUT1 F.Cu stub 0.72 mm short of its microvia; VOUT3 routed on B.Cu but the
wide-vip microvia only spans F.Cu↔In1.Cu”). This session re-measured tps65263 on
`main@c3773c06` before attempting either fix. **Neither item is what the board
leaves open today**, and one of the two arms the epic compared against turns out
not to be the router configuration its documentation claims. This doc records the
re-count, the root cause of the largest surprise, and what SR-118 becomes.

## Where it was measured, and why not here

The Linux box was saturated (load ≈ 79) by the **self-hosted CI runner** executing
`pytest -m "freerouting or bbox or slow"` — precisely the condition
`design/epic121_next_kickoff_2026-07-02.md` warns makes an FR count uninterpretable,
and it also trips the never-run-two-FR-jobs-at-once rule. All numbers below were
therefore taken on **windows-box / WSL2** (load ≈ 4–8, no other FR user), the
same lane SR-120's lt7826 baseline used: KiCad 10.0.0, Freerouting **2.2.4** jar +
OpenJDK 25.0.3, KRT 0.15.11, repo at `origin/main@c3773c06`, `-mt 1`.

## The measurement

`FANOUT=0 scripts/fr_residual_count.py tps65263 3` — gallery flow (best-seed
placement → build with the route plan → route → `local_power_pours` → refill →
count top-level `unconnected_items`):

```
run 1  before 71  after 9   212.4 s
run 2  before 71  after 9   200.9 s
run 3  before 71  after 9   225.1 s
after_samples [9, 9, 9]
```

**Deterministic — zero spread.** Build side is unchanged from the epic's
description: `via_in_pad_fanout="wide"` stamps **13** microvias, `thermal_via_field`
stamps **61** vias, `requires_hdi=True`.

The full-flow arm (`FANOUT` unset, i.e. fanout search *and* cooperative finish
enabled) gives the **same** `[9, 9, 9]`, reported variant `baseline`.

Per-arm breakdown from an instrumented run (each arm scored *after* the local power
pours — which `_route_best` does not do; it compares pre-pour counts):

| arm | vias added | after pours | DRC errors |
|---|---|---|---|
| FR-alone | — | **9** | 4 |
| via-in-pad:plane | 5 | **6** | **10** |
| via-in-pad:full | 26 | **8** | not taken |
| cooperative (FR bulk + KRT finish) | — | **9** (`ok: true`, 232 s) | — |

The cooperative arm demonstrably **ran** and did not improve on 9, so the FR-alone
number is not an artifact of skipping it (finding 2). `via-in-pad:full` reaches 8
only by adding 26 more microvias — the mirage the epic's own lesson names. Note also
that `_route_best` compares arms on the **pre-pour** count (10 for `full` vs 9 for
baseline) and so discards `full` even though it scores better after pours — a latent
selection quirk, recorded but not acted on here.

### ⚠ Do not read this as "the board regressed 2 → 9"

That was my first reading and the plane arm refutes it. Once the dead arm is repaired
(finding 3) it reaches **6**, and its residual contains

```
Track [VOUT3] on B.Cu, length 6.3235 mm  ||  Micro via [VOUT3] on F.Cu - In1.Cu
```

— which is **verbatim SR-118's second item** ("VOUT3 routed on B.Cu, the wide-vip
microvia spans F.Cu↔In1.Cu and cannot reach it"). So the epic's 2-item residual was
measured on a plane-arm-like configuration, and the *committed* harness could not
reproduce it because that arm never ran. The 9 is best read as **"what the committed
harness can currently reach"**, not as a board regression. The gap between 6 and the
recorded 2 is still unexplained; `fr_residual_count.py` (2026-07-02) is itself a
*recreation* of the lost `_fr_board.py` the original numbers came from, so the two
are not known to be the same instrument.

The plane arm is **not** a manufacturable win either: its 5 extra vias are stamped
`0.30 mm / 0.15 mm drill` as **through** vias (`F.Cu`–`B.Cu`), which is the drill
fiction — 5 × `drill_out_of_range` + 5 × `hole_clearance`, 10 DRC errors against
the 4 on the FR-alone board. tps65263 pours GND on **B.Cu**, so a laser microvia
(which can only reach In1.Cu) cannot substitute. Repairing the arm makes it
*visible and honestly judged*, which is the point; it does not hand us a win.

### The 9, itemised

Identities pulled from the routed board's DRC report (the count alone hides them):

| # | unconnected pair | class |
|---|---|---|
| 1 | `Micro via [VIN]` ↔ `Pad 12 [VIN] of U1` | wide-net escape gap |
| 2 | `Pad 32 [VIN] of U1` ↔ `Micro via [VIN]` | wide-net escape gap |
| 3 | `Track [VIN] on In1.Cu (1.0 mm)` ↔ `Pad 32 [VIN] of U1` | wide-net escape gap |
| 4 | `Track [FB3] on F.Cu (2.78 mm)` ↔ `Pad 19 [FB3] of U1` | signal companion→pin |
| 5 | `Zone [VOUT3] on F.Cu` ↔ `Zone [VOUT3] on F.Cu` | **pour emit artifact** |
| 6 | `Pad 1 [VOUT3] of R5` ↔ `Zone [VOUT3] on F.Cu` | VOUT3 genuinely unrouted |
| 7 | `Zone [VOUT1] on F.Cu` ↔ `Zone [VOUT1] on F.Cu` | **pour emit artifact** |
| 8 | `Pad 24 [SS1] of U1` ↔ `Pad 1 [SS1] of C11` | signal companion→pin, no track |
| 9 | `Pad 25 [BST1] of U1` ↔ `Pad 2 [BST1] of C8` | boot companion→pin, no track |

DRC on the same board: **4 `hole_clearance` errors** (a GND thermal-field via against
a VIN microvia, ×4), plus warnings — 93 `hole_to_hole`, 9 `isolated_copper`,
8 `via_dangling`.

So the residual is not "the last two via stubs". It is three VIN escape gaps, three
companion→pin runs (FB3/SS1/BST1 — the class the epic's ch1/ch2/ch3 re-hints closed,
now partly back), one genuinely-unrouted VOUT3, and **two items that are not routing
failures at all**.

## Finding 1 — two of the nine are pour emit artifacts, by design

`Zone [VOUT1] ↔ Zone [VOUT1]` and `Zone [VOUT3] ↔ Zone [VOUT3]` are **orphan fill
islands**: copper that holds no pad, no via and no track. Instrumenting the routed
board (`_net_filled_islands` / `_net_pad_positions` / `_net_via_positions`):

```
VOUT1: 7 F.Cu islands, 4 pads, 3 vias   -> islands 1,2,5,6 hold nothing
VOUT3: 6 F.Cu islands, 4 pads, 1 via    -> islands 1,2,3,4 hold nothing
VOUT2: 4 F.Cu islands                   -> 1 holds nothing
```

Nine empty islands — matching the nine `isolated_copper` warnings exactly.

This is **deliberate**. `local_power_pour_specs`
(`authoring/recipes/hot_loop.py:1728`) stamps every local power pour with
`island_removal_mode: 1`, documented as:

> `island_removal_mode` is 1 so a pour that can't form one connected island
> (PMID's corridor split — the measured floor-1 residue) is REPORTED by DRC, not
> silently dropped.

The phase-18 intent is sound. The problem is the **channel**: that diagnostic is
delivered through `unconnected_items`, which is also the routing-residual metric, so
a fill-fragmentation signal is indistinguishable from an unrouted net in every number
this epic ever quoted. On tps65263 it is 2 of 9 (**22 %**).

### Why the SR-116 stitcher does not absorb them

`stitch_floating_power_islands` (the SR-116 fix) accepted **zero** stitches here. Its
candidate generator `_floating()` only considers islands that hold **a pad and no
via** — an orphan sliver holds no pad, so it is never a candidate. For the two
islands that *do* qualify, both remedies are wrong for this board:

- the **via** remedy "ties down to the net's inner plane" — tps65263's recipe pours
  **only GND, on B.Cu**, so VOUT1/VOUT3 have no plane to tie to and the via lands in
  foreign copper;
- the **bridge** remedy runs a 0.2 mm F.Cu wire pad→pad to the nearest same-net
  island — for VOUT1 that is ≈15 mm across congested F.Cu.

Every candidate was correctly rejected by the DRC gate. The stitcher is not broken;
it is aimed at a different failure (adp5052's stranded pad-bearing PVIN islands) and
is structurally unable to see this one.

### Blast radius beyond the harness

`stitch_floating_power_islands` is called **only** from
`scripts/render_nogold_wiring.py`. The product's own routability metric —
`route_floor_distance` (M5) in `authoring/recipes/placement_suite.py:694` — stamps
the same `local_power_pour_specs` pours and **never stitches**, then returns
`unconnected_items + DRC_errors` as its floor distance. So **M5 scores placements
partly on copper-fill artifacts**, on every board carrying `local_power_pours`. That
is the real finding here, and it is bigger than SR-118.

## Finding 2 — `FANOUT=0` is FR-alone, not "the cheap variant"

`_route_best` returns at

```python
if not try_fanout or best[2] == 0:
    return best
```

which sits **before both** the via-in-pad fanout loop **and** the KRT cooperative
finish. So `FANOUT=0` disables the cooperative route too. The harness docstring
described it only as "skip the best-of via-in-pad search", and SR-120's lt7826
comment describes its FANOUT=0 baseline as an "FR+KRT cooperative route" — it was
not one.

Consequences: a FANOUT=0 number and a full-flow number are **not comparable**, and
the cooperative finish cannot presently be exercised without also paying for the
fanout search. Both docstrings are corrected in this branch; the early return itself
is left alone on purpose — every recorded FANOUT=0 baseline (SR-116 adp5052 = 7,
SR-120 lt7826 = 1) was measured with it, and silently changing it would invalidate
them. Splitting the gates is filed separately.

Note the recipe's own `via_in_pad_fanout="wide"` is a **build** knob and is
unaffected by `FANOUT`: the 13 microvias are stamped in both arms.

## Finding 3 — the `via-in-pad:plane` arm never fired, for the whole epic

`_route_best` chose that arm's nets with

```python
poured = set(re.findall(r'\(zone\b[^)]*?\(net_name "([^"]+)"', placed.read_text()))
```

`[^)]*?` cannot cross the `)` of the `(net 2)` that precedes `(net_name …)`, so it
does not match the build-time pour form. It also does not match the KiCad-10 /
`stamp_zone_pours` form, which puts the **name in the net slot**:
`(zone (net "VOUT2") (layer "F.Cu") …)`. Checked against both, plus a keepout:

```
harness regex on build-time zone : []      product _poured_net_names : ['GND']
harness regex on stamped zone    : []      product _poured_net_names : []
```

An empty `nets` makes `generate_via_in_pad_fanout` match no pads and emit no vias,
so the arm `continue`s. The instrumented run printed exactly that on a board that
pours GND:

```
poured nets on placed board: []
{"arm": "via-in-pad:plane", "skipped": "no vias"}
```

So **every epic measurement that reports having tried "plane" mode tried nothing.**
Note this is *not* the same code path as the recipe's `via_in_pad_fanout="plane"`
build knob — that one goes through the product's `_poured_net_names`, which does read
the build-time form. The 06-29 design note's claim that plane mode "stamped 0 vias →
measured no-op (11/11/11)" concerns the build knob and is unaffected.

Fixed here by `_poured_nets()`, a windowed reader handling both forms and skipping
keepouts. **A latent twin is left alone deliberately:** the product's
`_poured_net_names` reads only the `(net_name …)` form and would miss a post-route
stamped pour — currently harmless because it is only ever called on a build-time
board, and changing product code here would need a gate train.

## What SR-118 becomes

Its stated premise is **arm-dependent**, which is the real discovery. On the arm the
committed harness actually runs (FR-alone / cooperative), neither item exists: VOUT1
is routed pad → through-via → In2.Cu → through-via → caps, and VOUT3 carries exactly
one F.Cu segment, i.e. it is not routed at all rather than routed on the wrong layer.
On the repaired plane arm, SR-118's VOUT3 item is reproduced verbatim. So the issue was
never wrong — it was written against a configuration the harness silently stopped
producing.

Acceptance updated to **FR residual ≤ 5 on a named, reproducible arm, with the
finding-1 pour artifacts excluded, DRC-error-clean (no drill fiction), ×3 stable** —
not the old "≤ 1", which was set against a residual whose arm was not recorded.
**Every future number here must name its arm**; that is the lesson this slice cost.

The tractable, ordered work the re-count exposes:

1. **Take pour artifacts out of the routing metric** (biggest, and product-facing —
   it corrupts M5, not just this harness). Keep the phase-18 fragmentation signal,
   move it off `unconnected_items`.
2. **VIN escape ×3** — the wide-net class the epic's wide-vip lever was built for,
   reopened at U1 pads 1/12/32.
3. **FB3 / SS1 / BST1** — companion→pin, the class the recipe re-hints closed at
   06-29; worth checking whether a placement change since has undone the hint.
4. **The 4 `hole_clearance` errors** — GND thermal-field via vs VIN microvia. New
   since SR-119 broadened the field; a manufacturability regression, not a residual.

## Standing lessons this adds

- **A residual number is meaningless without the arm that produced it.** The same
  board, same commit, same box measures 9, 8 or 6 depending on which of four router
  arms ran — and one of the four was silently dead. SR-118's premise looked stale
  against one arm and reproduced verbatim on another.
- **Re-measure an issue's premise before implementing it** — and when the re-measure
  disagrees, suspect the instrument before declaring a regression. I drafted
  "regressed 2 → 9" and the repaired plane arm refuted it within the hour.
- **A count is not a residual until you itemise it.** 22 % of this one was copper
  that was never going to be routed because it isn't connected to anything.
- **Check what a measurement flag actually gates**, not what its name says
  (finding 2), and **check that the arm you think you are measuring actually runs**
  (finding 3 — one of four arms had been dead the entire epic, reporting "skipped"
  nowhere because nothing printed).
- **Regex-scraping S-expressions is how all three of these bugs happened.** The
  poured-net probe, its product twin, and the pour-artifact confusion all come from
  reading `.kicad_pcb` text with a single-line pattern instead of the `sexpr` parser
  the repo already has. Prefer `sexpr`; where a window-scrape is kept for speed,
  unit-test it against **every** form the project emits, not the one in front of you.
