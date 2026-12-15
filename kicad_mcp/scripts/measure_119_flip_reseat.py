"""#119 — after an enclosure flip, re-seat some companions or re-pack the board?

A measurement, not a mechanism. When the enclosure head-room flip turns a
chiral IC onto the back, ``place_board`` ships option A (SR-3519,
``pcb/enclosure_side_first.py``): the cascade runs again with the IC on the back
from the start, so every part may move. This script builds the two selective
arms the issue asks about as **prototypes inside this script** and scores them
against A on the same rulers:

* ``inplace`` — the IC turned in place, nothing re-seated (``MAX_RERUNS`` = 0:
  the board ``main`` returned before SR-3519). A reference: it breaks
  ``max_dist_mm``.
* ``A`` — what ships: the full re-pack.
* ``arm1`` — re-seat EVERY companion of the flipped IC (its relative anchors,
  its declared ``decouples`` caps and the ones the placer inferred), keep the
  rest of the front-side packing.
* ``arm2`` — re-seat only the companions with a ``max_dist_mm`` or a hot-loop /
  loop constraint (``on_hot_loop``, ``loop_orient``); the others stay where the
  front-side pass put them.

**How an arm is built.** Take the ``inplace`` board. Every part NOT being
re-seated — the flipped IC included, at the back-side pose the in-place board
gives it — is pinned with a hard absolute constraint (``x_mm`` / ``y_mm`` /
``rotation_deg``, ``lock=True``) at that board's pose. The re-seated
companions keep their own constraints (relative anchors, decoupler snap). The
cascade then runs once with the IC on the back from the start
(``backside_relocate_refs``), exactly as A's second pass does — so a re-seated
companion is seated, legalized and refined by the same code as under A, and the
only difference from A is that the rest of the board is held. With an empty
re-seat set the arm must reproduce the ``inplace`` board pad for pad; the
script checks that (``identity``) before it trusts an arm.

**Rulers** (all read from the pads the board file has, ``parts_as_placed``):

* ``bbox`` — parts courtyard bounding-box area (mm²);
* ``hpwl`` — ``BoardScore.hpwl`` (mm);
* ``rav`` — ``relative_anchor_violation`` count against the ORIGINAL
  constraints (an arm's pins replace some of them, so the placer's own score
  cannot be used), with the board score's own rule: a companion's nearest pad
  farther than ``max_dist_mm`` from its anchor pin;
* ``loop`` — hot-loop area / perimeter / pin-to-cap run, the T2b quad
  ``placer_cascade._loop_orient_metrics`` computes (the grader's quantity, read
  off positions). On the SR-3513 fixture no companion is declared on a hot
  loop, so its C1 quad (U1 anchor pin -> C1.1 -> C1.2 -> nearest U1 GND pin) is
  scored as if it were — a synthetic loop, labelled so;
* ``lmount`` — sum over the flipped IC's anchored companions of
  ``silkroute.analysis.analysis.ac_pdn.mounting_loop_inductance(pin_to_cap,
  cap_to_gnd)`` (nH): pin-to-cap = anchor pin to the companion's ``face_pad``,
  cap-to-gnd = the companion's ground pad to the nearest IC pad on that ground
  net (the grader's ``on_layer`` return — the board is unrouted, so it has no
  vias), plane depth fixed at 0.2 mm for every arm. Companions with no ground
  pad are skipped. On tps56a37 the recipe grader's ``hot_loop_inductance_nh`` /
  ``hot_loop_area_mm2`` on the emitted ``.kicad_pcb`` are printed beside it as a
  cross-check (``--grade``).

Fixtures: the SR-3513 board (``tests/test_backside_scoring_3513.py::_spec(
"SOT-23-6", 6)``, U1 SOIC-8 2.0 mm tall against a 0.9 mm top budget, C1
anchored to U1.<pin> ``max_dist_mm`` 2.0), and the tps56a37 recipe build in an
80 x 80 x 6 mm enclosure with U1 2.0 mm tall (intent refine, seed 0), without and
with ``loop_orient_trial``. The tps56a37 land pattern is a withheld third-party
file (``THIRD_PARTY_NOTICES.md``): pass its directory with ``--tps-footprints``
or the tps56a37 rows are skipped.

    cd kicad_mcp
    PYTHONPATH=.:<each ../packages/*/src> .venv/bin/python \\
        scripts/measure_119_flip_reseat.py [--json out.json] [--emit-dir DIR] \\
        [--tps-footprints DIR] [--grade] [--rows-3513 all]
"""
from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import sys
import warnings
from dataclasses import replace
from pathlib import Path

warnings.simplefilter("ignore")
HERE = Path(__file__).resolve().parent.parent           # kicad_mcp/
sys.path.insert(0, str(HERE))

from silkroute.analysis.analysis.ac_pdn import mounting_loop_inductance  # noqa: E402
from silkroute.core.constraints import Constraint, Constraints  # noqa: E402
from silkroute.layout.authoring.pcb import enclosure_side_first as esf  # noqa: E402
from silkroute.layout.authoring.pcb import placer_cascade as pc  # noqa: E402
from silkroute.layout.authoring.pcb.back_side_settle import parts_as_placed  # noqa: E402
from silkroute.layout.authoring.pcb.placer_anchor_geom import (  # noqa: E402
    _is_ground_net,
    _relative_anchors,
)

from kicad_mcp.authoring import pcb_writer  # noqa: E402
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry  # noqa: E402
from kicad_mcp.authoring.pcb import footprint_geom as geom  # noqa: E402
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig, place_board  # noqa: E402
from kicad_mcp.authoring.pcb.intent_objective import build_intent_plan  # noqa: E402
from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec  # noqa: E402
from kicad_mcp.authoring.recipes import bind_recipe, grade_recipe_compliance, library_recipe  # noqa: E402
from kicad_mcp.authoring.recipes.compiler import compile_recipes  # noqa: E402
from kicad_mcp.footprints.parse import parse_kicad_mod  # noqa: E402

PLANE_DEPTH_MM = 0.2
LIB_3513 = HERE / "tests" / "fixtures" / "backside_flip_3506" / "lib"
FIX = HERE / "tests" / "datasets" / "hand_authored_references"
ENC_3513 = {"internal_size_mm": [50, 40, 6.0], "standoff_height_mm": 3.0,
            "top_clearance_mm": 0.5, "bottom_clearance_mm": 0.5}
ENC_TPS = {"internal_size_mm": [80, 80, 6.0], "standoff_height_mm": 3.0,
           "top_clearance_mm": 0.5, "bottom_clearance_mm": 0.5}


# ---- the fixtures -----------------------------------------------------------

class Case:
    """One board: what is placed, with which config, and what the IC is."""

    def __init__(self, name, circuit, cons, cfg, heights, enclosure, ic, *,
                 synthetic_loop=False, bound=None):
        self.name, self.circuit, self.cons, self.cfg = name, circuit, cons, cfg
        self.heights, self.enclosure, self.ic = heights, enclosure, ic
        self.synthetic_loop, self.bound = synthetic_loop, bound
        self.front = {p.ref: p for p in circuit.parts}
        self.rel = _relative_anchors(cons, self.front)
        self.net_of = {(str(r), str(pd)): n.name
                       for n in (circuit.nets or ()) for (r, pd) in n.nodes}

    def place(self, cfg=None, cons=None):
        return place_board(self.circuit, config=cfg or self.cfg,
                           constraints=self.cons if cons is None else cons,
                           enclosure=self.enclosure, part_heights=self.heights)


def case_3513(pin: str, refine: bool, *, c2_decouples: bool = False) -> Case:
    """``c2_decouples`` declares C2 (on U1.8's net, unanchored) a ``decouples``
    cap of U1 — the only way this fixture has a companion arm 1 re-seats and
    arm 2 does not (a supplementary row, not the issue's fixture)."""
    os.environ["KICAD_FOOTPRINT_DIR"] = str(LIB_3513)
    sys.path.insert(0, str(HERE / "tests"))
    from test_backside_scoring_3513 import _spec
    spec = _spec("SOT-23-6", 6)
    if c2_decouples:
        spec["parts"][5]["decouples"] = "U1.8"
    circuit = parse_spec(spec, strict=False)
    cons = Constraints(version=1, path=Path("x"), fixed={
        "C1": Constraint(ref="C1", relative_to="U1", relative_pin=pin, side="near",
                         max_dist_mm=2.0, orient=True, face_pad="1")})
    heights = {p.ref: 0.5 for p in circuit.parts} | {"U1": 2.0}
    return Case(f"sr3513 pin{pin} refine={int(refine)}{' C2-decouples' if c2_decouples else ''}",
                circuit, cons,
                BoardPlacerConfig(refine=refine), heights, ENC_3513, "U1",
                synthetic_loop=True)


def case_tps(fp_dir: Path, trial: bool, *, tall: bool = True) -> Case:
    os.environ.pop("KICAD_FOOTPRINT_DIR", None)
    for mod in sorted(fp_dir.glob("*.kicad_mod")):
        if mod.stem not in pcb_writer.FOOTPRINT_CATALOG:
            pcb_writer.FOOTPRINT_CATALOG[mod.stem], _ = footprint_to_catalog_entry(
                parse_kicad_mod(mod))
    spec = json.loads((FIX / "tps56a37" / "spec.json").read_text())
    spec.setdefault("board", {"layers": 4, "fab_profile": "jlcpcb_4layer"})
    circuit = parse_spec(spec)
    rec = library_recipe("tps56a37")
    compiled = compile_recipes(circuit, [rec])
    plans = [p for p in (build_intent_plan(b, circuit) for b in compiled.bound)
             if not p.is_empty()]
    cfg = BoardPlacerConfig(refine=True, refine_objective="intent", intent_plan=plans,
                            intent_loop_gate=True, intent_anchor_w=0.2, refine_seed=0,
                            loop_orient_trial=trial,
                            **({} if trial else {"loop_orient_force": {}}))
    heights = {p.ref: 0.5 for p in circuit.parts}
    if tall:
        heights["U1"] = 2.0
    return Case(f"tps56a37 trial={int(trial)}{'' if tall else ' unflipped'}", circuit,
                compiled.constraints, cfg, heights, ENC_TPS, "U1",
                bound=bind_recipe(circuit, rec)[0])


# ---- the arms ---------------------------------------------------------------

@contextlib.contextmanager
def in_place(front_reading: bool = False):
    """No side-first re-run: the flipped IC is turned in place (pre-SR-3519).
    ``front_reading`` also restores the pre-SR-3519 reading of the opt-in
    orientation searches (the circuit's front-side pads)."""
    was, was_read = esf.MAX_RERUNS, pc._as_placed
    esf.MAX_RERUNS = 0
    if front_reading:
        pc._as_placed = lambda _pl, by_ref: by_ref
    try:
        yield
    finally:
        esf.MAX_RERUNS, pc._as_placed = was, was_read


def companions(case: Case, base) -> tuple[list[str], list[str]]:
    """(every companion of the flipped IC, the constrained subset)."""
    ic = case.ic
    inferred = base.report.get("decouples_inferred") or {}
    if not inferred:   # the report nests it under a stage on some trees
        for v in base.report.values():
            if isinstance(v, dict) and "decouples_inferred" in v:
                inferred = v["decouples_inferred"]
    decoup = {p.ref for p in case.circuit.parts
              if p.decouples and p.decouples.split(".", 1)[0] == ic}
    decoup |= {r for r, tgt in inferred.items() if str(tgt).split(".", 1)[0] == ic}
    anchors = [a for a in case.rel if a.ic_ref == ic]
    every = sorted({a.ref for a in anchors} | decoup)
    constrained = sorted({a.ref for a in anchors
                          if a.max_dist_mm is not None or a.on_hot_loop or a.loop_orient})
    return every, constrained


def reseat(case: Case, base, refs) -> object:
    """The prototype arm: ``base`` (the in-place board) with every part outside
    ``refs`` pinned at its pose there, and the cascade run once with the IC on
    the back from the start."""
    fixed = {r: c for r, c in case.cons.fixed.items() if r in refs}
    for ref, (x, y) in base.positions.items():
        if ref in refs:
            continue
        fixed[ref] = Constraint(ref=ref, x_mm=x, y_mm=y,
                                rotation_deg=base.rotations.get(ref, 0.0), lock=True,
                                reason="#119 prototype: keep the front-side packing")
    cons = Constraints(version=case.cons.version, path=case.cons.path, fixed=fixed)
    cfg = replace(case.cfg, backside_relocate_refs=frozenset(
        case.cfg.backside_relocate_refs or ()) | frozenset(base.back_posed_refs))
    return case.place(cfg, cons)


# ---- the rulers -------------------------------------------------------------

def _placed(case, pl) -> dict:
    return {p.ref: p for p in parts_as_placed(pl, case.circuit.parts)}


def _pads(part, pl):
    return geom.pad_world_positions(part, at=pl.positions[part.ref],
                                    rot_deg=pl.rotations.get(part.ref, part.rotation_deg))


def pad_table(case, pl) -> dict:
    by = _placed(case, pl)
    return {(r, n): xy for r, p in by.items() if r in pl.positions
            for n, xy in _pads(p, pl).items()}


def bbox_area(case, pl) -> float:
    rs = [geom.courtyard_rect_world(p, at=pl.positions[r],
                                    rot_deg=pl.rotations.get(r, p.rotation_deg))
          for r, p in _placed(case, pl).items() if r in pl.positions]
    return ((max(r[2] for r in rs) - min(r[0] for r in rs))
            * (max(r[3] for r in rs) - min(r[1] for r in rs)))


def anchor_rows(case, pl) -> list[dict]:
    """Per original relative anchor: nearest companion pad to its pin."""
    pads = pad_table(case, pl)
    out = []
    for a in case.rel:
        pin = pads.get((a.ic_ref, str(a.pin)))
        cp = [xy for (r, _n), xy in pads.items() if r == a.ref]
        if pin is None or not cp:
            continue
        d = min(math.dist(pin, xy) for xy in cp)
        out.append({"ref": a.ref, "pin": f"{a.ic_ref}.{a.pin}", "dist_mm": round(d, 3),
                    "max_mm": a.max_dist_mm,
                    "violation": a.max_dist_mm is not None and d > a.max_dist_mm})
    return out


def loop_metrics(case, pl) -> tuple[float, float, float]:
    rel = case.rel
    if case.synthetic_loop:
        rel = [replace(a, on_hot_loop=True) for a in rel]
    # _loop_orient_metrics reads through _as_placed itself (SR-3519 part 2)
    return pc._loop_orient_metrics(case.circuit, pl, rel, case.front, case.net_of)


def l_mount_nh(case, pl) -> float:
    pads = pad_table(case, pl)
    total = 0.0
    for a in case.rel:
        if a.ic_ref != case.ic or a.face_pad is None or a.pin is None:
            continue
        cap = {pd: nm for (r, pd), nm in case.net_of.items() if r == a.ref}
        gnd = [pd for pd, nm in cap.items() if _is_ground_net(nm)]
        pin, face = pads.get((a.ic_ref, str(a.pin))), pads.get((a.ref, str(a.face_pad)))
        if not gnd or pin is None or face is None:
            continue
        g = pads.get((a.ref, gnd[0]))
        ic_g = [pads[(a.ic_ref, pd)] for (r, pd), nm in case.net_of.items()
                if r == a.ic_ref and nm == cap[gnd[0]] and (a.ic_ref, pd) in pads]
        if g is None or not ic_g:
            continue
        total += mounting_loop_inductance(
            math.dist(pin, face), min(math.dist(g, q) for q in ic_g),
            plane_depth_mm=PLANE_DEPTH_MM) * 1e9
    return total


def emit(case, pl, out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    pcb = out / "placed.kicad_pcb"
    build_pcb(pl.apply_to(case.circuit), pcb, emit_project=False)
    return pcb


def file_pads(pcb: Path) -> dict:
    """``(ref, pad) -> world centre`` read straight off the board file."""
    from silkroute.core import sexpr
    out = {}
    for fp in sexpr.find_all(sexpr.load(pcb), "footprint"):
        ref = next(str(n[2]) for n in sexpr.find_all(fp, "property")
                   if str(n[1]) == "Reference")
        at = sexpr.first(fp, "at")
        fx, fy = float(at[1]), float(at[2])
        t = math.radians(-(float(at[3]) if len(at) > 3 else 0.0))
        for pad in sexpr.find_all(fp, "pad"):
            pat = sexpr.first(pad, "at")
            px, py = float(pat[1]), float(pat[2])
            out.setdefault((ref, str(pad[1])), (
                fx + px * math.cos(t) - py * math.sin(t),
                fy + px * math.sin(t) + py * math.cos(t)))
    return out


def measure(case, pl, arm, *, emit_dir=None, grade=False) -> dict:
    area, perim, run = loop_metrics(case, pl)
    rows = anchor_rows(case, pl)
    row = {"case": case.name, "arm": arm, "back": sorted(pl.backside_refs),
           "bbox_mm2": round(bbox_area(case, pl), 2), "hpwl_mm": round(pl.score.hpwl, 2),
           "rav": sum(r["violation"] for r in rows),
           "placer_violations": sorted(v.kind for v in pl.score.constraint_violations),
           "loop_area_mm2": round(area, 3), "loop_perim_mm": round(perim, 3),
           "loop_run_mm": round(run, 3), "lmount_nh": round(l_mount_nh(case, pl), 3),
           "anchors": rows,
           "trial_taken": (pl.report.get("loop_orient_trial") or {}).get("taken"),
           "positions": {r: [round(x, 4), round(y, 4), round(pl.rotations.get(r, 0.0), 2)]
                         for r, (x, y) in sorted(pl.positions.items())}}
    if emit_dir is not None:
        pcb = emit(case, pl, Path(emit_dir) / case.name.replace(" ", "_").replace("=", "") / arm)
        fp, mine = file_pads(pcb), pad_table(case, pl)
        row["file_pad_err_mm"] = round(max(math.dist(fp[k], mine[k]) for k in mine if k in fp), 6)
        row["pcb"] = str(pcb)
        if grade and case.bound is not None:
            g = grade_recipe_compliance(pcb, case.bound, case.circuit,
                                        plane_depth_mm=PLANE_DEPTH_MM)
            row["grader"] = {"hot_loop_area_mm2": round(g.hot_loop_area_mm2, 3),
                             "hot_loop_perimeter_mm": round(g.hot_loop_perimeter_mm, 3),
                             "hot_loop_inductance_nh": round(g.hot_loop_inductance_nh, 3),
                             "hot_loop_placement_inductance_nh":
                                 round(g.hot_loop_placement_inductance_nh, 3)}
    return row


def moved(a, b, refs=None) -> list[str]:
    return sorted(r for r in a.positions
                  if (refs is None or r in refs)
                  and (math.dist(a.positions[r], b.positions.get(r, (1e9, 1e9))) > 1e-6
                       or abs(a.rotations.get(r, 0) - b.rotations.get(r, 0)) > 1e-6))


def run_case(case, *, emit_dir=None, grade=False, front_reading_row=False) -> list[dict]:
    out = []
    with in_place():
        base = case.place()
    if not base.back_posed_refs:
        print(f"[{case.name}] nothing flipped: back={sorted(base.backside_refs)}", flush=True)
        return [measure(case, base, "unflipped", emit_dir=emit_dir, grade=grade)]
    every, constrained = companions(case, base)
    print(f"[{case.name}] flipped={sorted(base.back_posed_refs)} companions all={every} "
          f"constrained={constrained}", flush=True)
    # harness check: re-seating nothing must give the in-place board back
    ident = reseat(case, base, frozenset())
    diff = moved(ident, base)
    print(f"   identity (re-seat nothing == in place): moved={diff}", flush=True)
    rows = [("inplace", base)]
    if front_reading_row:
        with in_place(front_reading=True):
            rows.append(("inplace_front_reading", case.place()))
    rows.append(("A", case.place()))
    arm1 = reseat(case, base, frozenset(every))
    rows.append(("arm1", arm1))
    if constrained == every:
        print("   arm2 == arm1 here: every companion is constrained", flush=True)
        rows.append(("arm2", arm1))
    else:
        rows.append(("arm2", reseat(case, base, frozenset(constrained))))
    for arm, pl in rows:
        r = measure(case, pl, arm, emit_dir=emit_dir, grade=grade)
        r["identity_moved"] = diff
        r["moved_vs_inplace"] = moved(pl, base)
        out.append(r)
        print(f"   {arm:22s} bbox={r['bbox_mm2']:7.2f} hpwl={r['hpwl_mm']:6.2f} rav={r['rav']} "
              f"loop(a,p,run)=({r['loop_area_mm2']:.3f}, {r['loop_perim_mm']:.3f}, "
              f"{r['loop_run_mm']:.3f}) Lmount={r['lmount_nh']:.3f} nH "
              f"anchors={[(a['ref'], a['dist_mm']) for a in r['anchors']]} "
              f"moved={r['moved_vs_inplace']} trial={r['trial_taken']}"
              + (f" grader={r['grader']}" if "grader" in r else "")
              + (f" file_err={r['file_pad_err_mm']}" if "file_pad_err_mm" in r else ""),
              flush=True)
    return out


# ---- the EM reading (``--em``) ------------------------------------------------
#
# The hot-loop inductance the IC sees, full-wave: the board is emitted with
# pours (F.Cu / In1 / In2 / B.Cu all GND — ``build_pcb`` makes In2 a VIN plane,
# which this reading turns into a second GND plane so the VIN connection is
# routed copper whose shape the placement decides), routed by Freerouting and
# refilled, and every hot-loop cap is replaced by a copper strap across its
# pads (a cap is inductive at these frequencies; the strap leaves the board's
# copper as the loop). One vertical lumped port sits at the IC's VIN pin,
# between it and the nearest GND plane. ``Im(Z_in) / 2 pi f`` well below the
# loop's first resonance is the loop inductance: IC VIN pin -> its via ->
# the caps -> their GND vias -> the planes -> back under the pin.

EM_LOOP_CAPS = ("C1", "C2")        # tps56a37's ``on_hot_loop`` companions
EM_PIN = ("U1", "8")               # TPS56A37 VIN
EM_F_READ_HZ = (100e6, 200e6, 300e6, 500e6)
#: The board's thinnest z cell sets a ~1.7e-14 s CFL step, and an openEMS Gauss
#: pulse lasts ~1/f_c: a 10 MHz-2 GHz band is a 172k-step excitation (hours on a
#: loaded box). DC-10 GHz is 34k steps; the budget is four excitations, and the
#: inductance is read far below f_max where the pulse still has energy.
EM_F_MAX_HZ = 10e9
EM_TIMESTEPS = 140_000
#: lambda/10 at 10 GHz is lambda/50 at 2 GHz: the read band (<= 0.5 GHz) is
#: still over-resolved, and the mesh is ~0.4 M cells instead of ~7 M.
EM_LAMBDA_FRAC = 10


def em_board(case, pl, out: Path) -> Path:
    """Emit ``pl`` with pours and a project, In2 turned into GND."""
    import re
    out.mkdir(parents=True, exist_ok=True)
    pcb = out / f"{out.name}.kicad_pcb"
    build_pcb(pl.apply_to(case.circuit), pcb, generate_pours=True, pour_power_planes=True,
              generate_stitching=True, emit_project=True)
    text = pcb.read_text()
    gnd = re.search(r'\(net (\d+) "GND"\)', text).group(1)
    text, n = re.subn(r'\(zone\n\t\t\(net \d+\)\n\t\t\(net_name "[^"]+"\)\n\t\t\(layer "In2.Cu"\)',
                      f'(zone\n\t\t(net {gnd})\n\t\t(net_name "GND")\n\t\t(layer "In2.Cu")', text)
    if n != 1:
        raise RuntimeError(f"expected one In2.Cu zone, found {n}")
    pcb.write_text(text)
    return pcb


def em_route(pcb: Path) -> tuple[Path, dict]:
    """Freerouting (the ``autoroute`` tool's default engine), then a refill."""
    from silkroute.core.cli import KiCadCli
    from silkroute.server.tools.routing import autoroute
    res = autoroute(str(pcb))
    routed = Path(res.get("pcb_out") or pcb.with_suffix(".routed.kicad_pcb"))
    fill = KiCadCli().refill_zones(routed)
    summary = {k: res.get(k) for k in ("ok", "unrouted", "drc_delta", "engine_chosen", "error")
               if k in res}
    summary["refill_ok"] = getattr(fill, "ok", None)
    return routed, summary


def _file_pad_geom(pcb: Path, ref: str, pad_no: str) -> dict:
    """World centre, size and layer of one pad, read off the board file."""
    from silkroute.core import sexpr
    for fp in sexpr.find_all(sexpr.load(pcb), "footprint"):
        if next(str(n[2]) for n in sexpr.find_all(fp, "property")
                if str(n[1]) == "Reference") != ref:
            continue
        at = sexpr.first(fp, "at")
        frot = float(at[3]) if len(at) > 3 else 0.0
        t = math.radians(-frot)
        for pad in sexpr.find_all(fp, "pad"):
            if str(pad[1]) != pad_no:
                continue
            pat, size = sexpr.first(pad, "at"), sexpr.first(pad, "size")
            px, py = float(pat[1]), float(pat[2])
            prot = float(pat[3]) if len(pat) > 3 else frot
            layer = str(sexpr.first(fp, "layer")[1])
            w, h = float(size[1]), float(size[2])
            # the pad's local x axis lies along world x when (prot mod 180) == 0
            along_x = round(prot / 90.0) % 2 == 0
            return {"at": (float(at[1]) + px * math.cos(t) - py * math.sin(t),
                           float(at[2]) + px * math.sin(t) + py * math.cos(t)),
                    "w_world_x": w if along_x else h, "h_world_y": h if along_x else w,
                    "layer": layer}
    raise KeyError((ref, pad_no))


def em_strap(pcb: Path, caps=EM_LOOP_CAPS) -> None:
    """A 0.5 mm copper strap across each cap's two pads, on the cap's layer, on
    the GND net (it joins the cap's GND pad; a net-0 track is not drawn)."""
    import re
    text = pcb.read_text().rstrip()
    m = re.search(r'\(net (\d+) "GND"\)', text)    # net-table form, else by name
    gnd = m.group(1) if m else '"GND"'
    if not text.endswith(")"):
        raise RuntimeError(f"{pcb}: not a board file")
    segs = []
    for ref in caps:
        a, b = _file_pad_geom(pcb, ref, "1"), _file_pad_geom(pcb, ref, "2")
        segs.append(f'\t(segment (start {a["at"][0]:.4f} {a["at"][1]:.4f}) '
                    f'(end {b["at"][0]:.4f} {b["at"][1]:.4f}) (width 0.5) '
                    f'(layer "{a["layer"]}") (net {gnd}))')
    pcb.write_text(text[:-1] + "\n".join(segs) + "\n)\n")


def em_region(pcb: Path, refs, margin_mm: float = 2.0) -> tuple:
    pads = file_pads(pcb)
    xs = [xy[0] for (r, _n), xy in pads.items() if r in refs]
    ys = [xy[1] for (r, _n), xy in pads.items() if r in refs]
    return (min(xs) - margin_mm, min(ys) - margin_mm, max(xs) + margin_mm, max(ys) + margin_mm)


def em_solve(pcb: Path, sim_dir: Path, port_min_mm: float | None = None) -> dict:
    """One solve: the port at the IC's VIN pin to the nearest GND plane.

    ``port_min_mm`` floors the port width. The tps56a37 VIN pad is a custom
    comb pad that the catalog path emits as its 5 um anchor (#183), so the
    default port is that wide; the floor is the sensitivity check on it."""
    from silkroute.em.openems.run_ports import simulate_ports
    pin = _file_pad_geom(pcb, *EM_PIN)
    ref_layer = "In2.Cu" if pin["layer"] == "B.Cu" else "In1.Cu"
    narrow_x = pin["w_world_x"] <= pin["h_world_y"]
    width = min(pin["w_world_x"], pin["h_world_y"])
    port = {"at": list(pin["at"]), "width_mm": max(width, port_min_mm or 0.0),
            "axis": "x" if narrow_x else "y", "signal_layer": pin["layer"],
            "ref_layer": ref_layer, "z0": 50.0}
    region = em_region(pcb, {EM_PIN[0], *EM_LOOP_CAPS})
    res = simulate_ports(pcb, [port], signal_layer=pin["layer"], ref_layer=ref_layer,
                         f_max_hz=EM_F_MAX_HZ, f_min_hz=10e6, n_freq=1000, region_mm=region,
                         lambda_frac=EM_LAMBDA_FRAC,
                         stitch_crop_nets=["GND"], nr_timesteps=EM_TIMESTEPS,
                         excitation_multiple=4.0, end_criteria=1e-4, sim_dir=str(sim_dir))
    out = {"ok": res.get("ok"), "port": port, "region_mm": [round(v, 3) for v in region],
           "engine_health": (res.get("engine_health") or {}).get("verdict"),
           "warnings": res.get("warnings"), "error": res.get("error"),
           "refused": res.get("refused"), "mesh": res.get("mesh")}
    z = res.get("z_in_freq_ohm")
    if z:
        f = z["freq_hz"]
        out["l_nh"] = {}
        for fr in EM_F_READ_HZ:
            i = min(range(len(f)), key=lambda k: abs(f[k] - fr))
            out["l_nh"][f"{fr / 1e6:.0f}MHz"] = round(z["im"][i] / (2 * math.pi * f[i]) * 1e9, 4)
            out.setdefault("z_ohm", {})[f"{fr / 1e6:.0f}MHz"] = [round(z["re"][i], 4),
                                                                 round(z["im"][i], 4)]
    return out


def run_em(fp_dir: Path, out: Path, arms, stage: str, port_min_mm: float | None = None) -> dict:
    """``stage``: ``route`` (emit + route + strap, no solver) or ``solve`` (one
    solve per arm, in turn — the caller holds the box's one-solve rule)."""
    case = case_tps(fp_dir, True)
    with in_place():
        base = case.place()
    every, constrained = companions(case, base)
    boards = {"A": lambda: case.place(), "inplace": lambda: base,
              "arm1": lambda: reseat(case, base, frozenset(every)),
              "arm2": lambda: reseat(case, base, frozenset(constrained))}
    result = {}
    for arm in arms:
        d = out / f"tps56a37_{arm}"
        routed = d / f"{d.name}.routed.kicad_pcb"
        if stage == "route":
            pl = boards[arm]()
            pcb = em_board(case, pl, d)
            routed, summary = em_route(pcb)
            em_strap(routed)
            result[arm] = {"routed": str(routed), "route": summary,
                           "rulers": {k: v for k, v in measure(case, pl, arm).items()
                                      if k not in ("positions", "anchors")}}
        else:
            tag = f"_port{port_min_mm:g}" if port_min_mm else ""
            result[arm] = em_solve(routed, d / f"sim{tag}", port_min_mm)
        print(arm, json.dumps(result[arm], default=str)[:1500], flush=True)
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--em", type=Path, help="EM reading work dir (tps56a37, trial on)")
    ap.add_argument("--em-arms", default="A,arm1")
    ap.add_argument("--em-stage", choices=("route", "solve"), default="route")
    ap.add_argument("--em-port-min-mm", type=float, default=None,
                    help="floor the EM port width (sensitivity check, see em_solve)")
    ap.add_argument("--json", type=Path)
    ap.add_argument("--emit-dir", type=Path, help="emit every arm's .kicad_pcb here")
    ap.add_argument("--grade", action="store_true", help="recipe grader on tps56a37")
    ap.add_argument("--tps-footprints", type=Path,
                    default=FIX / "tps56a37" / "footprints")
    ap.add_argument("--rows-3513", choices=("issue", "all"), default="issue",
                    help="issue: pin 1, refine off; all: pins 1/4/5/8 x refine")
    ap.add_argument("--only", choices=("3513", "tps"), default=None)
    a = ap.parse_args(argv)
    if a.em:
        res = run_em(a.tps_footprints, a.em, a.em_arms.split(","), a.em_stage,
                     a.em_port_min_mm)
        if a.json:
            a.json.write_text(json.dumps(res, indent=1, default=str))
        return 0
    results = []
    if a.only in (None, "3513"):
        grid = ([("1", False)] if a.rows_3513 == "issue"
                else [(p, r) for r in (False, True) for p in ("1", "4", "5", "8")])
        for pin, refine in grid:
            results += run_case(case_3513(pin, refine), emit_dir=a.emit_dir)
        for refine in (False, True):
            results += run_case(case_3513("1", refine, c2_decouples=True),
                                emit_dir=a.emit_dir)
    if a.only in (None, "tps"):
        if not any(a.tps_footprints.glob("*.kicad_mod")):
            print(f"tps56a37 skipped: no land pattern in {a.tps_footprints} "
                  "(a withheld third-party file; pass --tps-footprints)")
        else:
            for trial in (False, True):
                ref = case_tps(a.tps_footprints, trial, tall=False)
                results += run_case(ref, emit_dir=a.emit_dir, grade=a.grade)
                results += run_case(case_tps(a.tps_footprints, trial), emit_dir=a.emit_dir,
                                    grade=a.grade, front_reading_row=trial)
    if a.json:
        a.json.write_text(json.dumps(results, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
