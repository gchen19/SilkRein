#!/usr/bin/env python3
"""Per-board gallery FR unrouted-count harness (epic SR-121 routing-residual work).

Recreates the (uncommitted, since-lost) ``_fr_board.py`` from the
``render_nogold_wiring`` internals so FR residual counts are reproducible and
*committed*. Routes a board through the exact gallery flow the epic measures with:
best-seed placement -> build with the route plan -> FR+KRT cooperative route
(``route_nets=["*","!GND"]``) -> local power-island pours -> refill -> count
top-level ``unconnected_items``. Run it N times for the epic's ×3 sample.

    cd kicad_mcp
    FREEROUTING_JAVA=/path/to/jdk25/bin/java \
        .venv/bin/python scripts/fr_residual_count.py <board> [N=3]

Env knobs (added 2026-07-02 for the SR-119 EPAD-field validation):
  FANOUT=0   Skip the best-of via-in-pad fanout search. ⚠ With COOP unset this
             preserves the historical coupling: the cooperative finish is skipped
             too, so plain ``FANOUT=0`` is *FR-alone* — every recorded FANOUT=0
             baseline (SR-116 adp5052 = 7, SR-120 lt7826 = 1, tps65263 = 9) is an
             FR-alone number. NEVER compare it against a full-flow one; name the
             arm when quoting (SR-118's lesson). The recipe's own
             ``via_in_pad_fanout="wide"`` is a *build* knob and is unaffected:
             it still stamps under FANOUT=0.
  COOP=0/1   SR-613 — select the KRT cooperative finish INDEPENDENTLY of the
             fanout search. Unset (default) follows FANOUT, byte-identical to
             the old behaviour. The four arms:
               FANOUT=0        (COOP unset)  -> FR-alone
               FANOUT=0 COOP=1               -> FR + cooperative finish (the
                                                manufacturable arm — no fanout
                                                microvia best-of)
               FANOUT=1 COOP=0               -> FR + fanout search only
               FANOUT=1        (COOP unset)  -> full flow
  THERMAL=0  Force build_kw["thermal_via_field"]=False, i.e. route the board WITHOUT
             its EPAD thermal via field — WITHOUT editing the recipe, so with- and
             without-field runs can run concurrently under matched contention.

⚠ The ``after`` count is ``unconnected_items`` only — it is SHORT- and DRC-BLIND.
``_route_best`` with ``try_fanout=True`` optimizes exactly this count, so it will
happily pick a ``via-in-pad:full`` variant that reaches a low count by stamping
non-HDI 0.15 mm microvia holes (28 DRC errors on adp5052). For a MANUFACTURABLE
claim, use FANOUT=0 (the baseline variant) AND DRC the routed board separately.
See design/epic121_next_kickoff_2026-07-02.md.

Pour-artifact note (SR-612, fixed): ``local_power_pours`` hulls now stamp at
``island_removal_mode=0``, so orphan fill islands — copper holding no pad, no via
and no track — never ship and no longer land in ``unconnected_items`` as
``Zone [X] <-> Zone [X]`` pairs (measured tps65263 2026-07-26: they were 2 of 9).
The phase-18 fragmentation signal now rides its own channel: the harness's
``lpp`` list carries ``frag:NET:N`` entries (N = filled-island count, >1 =
fragmented), and a genuinely split pad-bearing pour still reports as unconnected.
⚠ Numbers recorded BEFORE this change include the artifacts — re-baseline before
comparing. See design/tps65263_residual_recount_2026-07-26.md.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent          # .../kicad_mcp/scripts
PKG = HERE.parent                               # .../kicad_mcp
for p in (str(PKG), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from render_nogold_wiring import (_best_seed, _route_best,           # noqa: E402
                                  _apply_local_power_pours, _count_unrouted)
from render_nogold_placements import PARTS                           # noqa: E402
from kicad_mcp.autorouter import FreeroutingJarBackend               # noqa: E402
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend  # noqa: E402
from kicad_mcp.authoring import build_project                        # noqa: E402
from kicad_mcp.cli import KiCadCli                                   # noqa: E402

FANOUT = os.environ.get("FANOUT", "1") != "0"
# SR-613: COOP unset (None) = follow FANOUT (the historical coupling); "0"/"1"
# select the KRT cooperative finish independently of the fanout search.
_COOP_ENV = os.environ.get("COOP", "")
COOP = None if _COOP_ENV == "" else _COOP_ENV != "0"
THERMAL_OFF = os.environ.get("THERMAL", "1") == "0"
# SR-308: ROUTABILITY_SELECT picks the placement candidate lexicographically by
# (arbiter routability, quality score) over {seeds} x {strip_unreliable_side_
# hints off, on} instead of quality score over {seeds} alone — the selector
# under FR validation. "1"/"fr" = plain-FR probe arbiter (the measured-faithful
# one); "krt" = KRT oracle (research only, measured-negative on SR-297 arms).
# Default OFF = the shipped score-only selection.
_RS = os.environ.get("ROUTABILITY_SELECT", "0")
ROUTABILITY_SELECT = False if _RS in ("0", "") else ("fr" if _RS == "1" else _RS)


def main(name: str, n: int) -> int:
    backend = FreeroutingJarBackend()
    ok, why = backend.available()
    if not ok:
        print(f"FR unavailable: {why} (set FREEROUTING_JAVA to a JDK 25)", file=sys.stderr)
        return 3
    krt = KiCadRoutingToolsBackend()
    if not krt.available()[0]:
        krt = None

    results = []
    for i in range(n):
        t0 = time.time()
        # Gallery boards carry their build module in the PARTS row (lt7826 ->
        # tests/lt7826_build.py); module=None only resolves boards with a
        # committed corpus spec.json (SR-120's fixture-gap trap).
        module = next((m for n, _s, m, *_ in PARTS if n == name), None)
        spec, rec, lib, seed, qual, build_kw, strip = _best_seed(
            name, name, module, routability_select=ROUTABILITY_SELECT)
        if THERMAL_OFF:
            build_kw = dict(build_kw)
            build_kw["thermal_via_field"] = False
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            res = build_project(spec, td / name, project_name=name, place_board=True,
                                layout_recipes=[rec], extra_lib_symbols=lib,
                                refine_seed=seed, signal_taxonomy=True, **build_kw)
            placed = Path(res["files"]["pcb"])
            routed, before, after, variant = _route_best(
                placed, spec, name, backend, td, name,
                try_fanout=(FANOUT and not strip), krt_backend=krt,
                # strip boards route GND as traces; the cooperative finish
                # excludes GND as a plane, so never force it there.
                try_coop=(None if COOP is None else (COOP and not strip)))
            lpp = _apply_local_power_pours(routed, spec, name, KiCadCli()) if not strip else []
            if lpp:
                after = _count_unrouted(routed, KiCadCli())
            results.append(after)
            fanout_on = FANOUT and not strip
            coop_on = (fanout_on if COOP is None else (COOP and not strip)) \
                and krt is not None
            arm = "fr" + ("+fanout" if fanout_on else "") + ("+coop" if coop_on else "")
            print(json.dumps(dict(
                board=name, run=i + 1, before=before, after=after, variant=variant,
                arm=arm,                        # SR-613: every number names its arm
                lpp=lpp, seed=seed,
                strip_arm=bool(build_kw.get("strip_unreliable_side_hints")),
                thermal_stamped=res.get("layout_recipes", {}).get("thermal_via_field_stamped"),
                secs=round(time.time() - t0, 1))), flush=True)
    print(json.dumps(dict(board=name, after_samples=results,
                          best=min(results), worst=max(results))), flush=True)
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 3))
