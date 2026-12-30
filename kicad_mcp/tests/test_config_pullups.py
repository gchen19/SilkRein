"""A controller's CONFIG-PIN pull-up resistors (SMB_ALERT / PMBus / EN) get re-seated
adjacent to their IC pin after placement settles.

The pull-up's recipe ``side_hint`` is often an octant off its pin on a synthetic
footprint (tps546c23's pins 4/5/6 are on the W edge but the hints are SW), so the
edge-ring packer + legalizer drag it ~6 mm south into the analog FB/RT divider column,
stranding SMB_ALERT's R8 from pin 6. The post-settle re-snap (single-rail cluster path)
tucks each pull-up into the clear gap at its pin, oriented thin so a wide 0805 fits the
narrow channel, sliding the cohesive stack along the edge to clear the inductor. Gated
on ``cluster_output_caps`` ⇒ the gold corpus stays byte-identical, and ``_n_rails<=1``.
"""
import json
import math
from pathlib import Path

from kicad_mcp import sexpr
from kicad_mcp.analysis.pdn import _parse_pads
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb.drc_triage import triage_placement_drc
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import bind_recipe, library_recipe
from kicad_mcp.cli import KiCadCli

_SPEC = (Path(__file__).parent
         / "datasets/hand_authored_references/tps546c23/spec.json")
# R8 ties SMB_ALERT (U1 pin 6) to VIN — the config-pin pull-up the re-snap rescues.
_R8, _R8_PIN = "R8", "6"


def _r8_dist_to_pin(pcb_path):
    pads = _parse_pads(sexpr.load(Path(pcb_path)))
    pts = [pads[(_R8, str(i))].world_at for i in (1, 2) if (_R8, str(i)) in pads]
    ic = pads.get(("U1", _R8_PIN))
    if not pts or ic is None:
        return None
    c = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
    return math.hypot(c[0] - ic.world_at[0], c[1] - ic.world_at[1])


#: Seat-search step (mm) for the closest-clear-seat oracle (the placer's own
#: fallback lattice), and how far R8 may sit beyond that seat. When the edge
#: has a window for the whole pull-up stack, the stack keeps R6/R7/R8 together
#: in pin order, which costs R8 up to 1.91 mm against its own nearest seat
#: (measured over the k=8 nuisance ensemble; 1.35 mm on member 2, identical on
#: main). A STRANDED pull-up misses by 3.16-8.9 mm (main, 5 of 8 members). The
#: slack sits between the two populations, ~0.6 mm from each.
_SEAT_STEP_MM = 0.25
_SEAT_SLACK_MM = 2.5


def _footprint_poses(pcb_path) -> dict:
    """``{ref: (x, y, rot)}`` read off the emitted board."""
    out = {}
    for fp in sexpr.find_all(sexpr.load(Path(pcb_path)), "footprint"):
        ref = next((p[2] for p in sexpr.find_all(fp, "property")
                    if len(p) > 2 and p[1] == "Reference"), None)
        at = next(iter(sexpr.find_all(fp, "at")), None)
        if ref and at:
            out[str(ref)] = (float(at[1]), float(at[2]),
                             float(at[3]) if len(at) > 3 else 0.0)
    return out


def _closest_clear_seat(pcb_path, spec) -> float:
    """The nearest distance from pin 6 at which R8's body (either orientation)
    clears every OTHER part's courtyard box on the emitted board. This is the
    placer's own obstacle model: each part's real courtyard rect (``_part_rect``,
    SR-1901), the box ``_place_config_pullups`` clears against."""
    from kicad_mcp.authoring.pcb.placer_constraints import _part_rect
    by_ref = {p.ref: p for p in parse_spec(spec, strict=True).parts}
    poses = _footprint_poses(pcb_path)
    pin = _parse_pads(sexpr.load(Path(pcb_path)))[("U1", _R8_PIN)].world_at
    obstacles = [_part_rect(by_ref[ref], (x, y), rot)
                 for ref, (x, y, rot) in poses.items()
                 if ref != _R8 and ref in by_ref]
    best = math.inf
    n = 40
    for rot in (0.0, 90.0):
        for ix in range(-n, n + 1):
            for iy in range(-n, n + 1):
                cx, cy = pin[0] + ix * _SEAT_STEP_MM, pin[1] + iy * _SEAT_STEP_MM
                d = math.hypot(cx - pin[0], cy - pin[1])
                if d >= best:
                    continue
                bx0, by0, bx1, by1 = _part_rect(by_ref[_R8], (cx, cy), rot)
                if any(bx0 < x1 and x0 < bx1 and by0 < y1 and y0 < by1
                       for x0, y0, x1, y1 in obstacles):
                    continue
                best = d
    return best


def _assert_r8_at_its_closest_seat(pcb_path, spec, label=""):
    d = _r8_dist_to_pin(pcb_path)
    assert d is not None, f"{label}expected R8 + U1 pin 6 pads on the board"
    best = _closest_clear_seat(pcb_path, spec)
    assert d <= best + _SEAT_SLACK_MM + 1e-6, (
        f"{label}R8 stranded {d:.2f} mm from pin 6 although a clear seat exists at "
        f"{best:.2f} mm (pull-up re-snap left it behind)")
    return d, best


def test_pullup_resnap_pulls_smb_alert_tight_to_its_pin(tmp_path):
    """R8 (SMB_ALERT pull-up) is not stranded: it ends within ``_SEAT_SLACK_MM``
    of the closest clear seat to pin 6 that the settled board offers.

    SR-1522: this used to assert ``< 4.0 mm``, a number fitted to one basin. The
    corrected LQFN-40_RVF land (SR-1463) re-basined the board, and on the corrected
    land the W edge's first column is held by the pin-adjacent ADDR/PMBus
    resistors. On the default build the nearest clear seat for R8 is then 3.5 mm,
    while other nuisance members offer a 1.25 mm seat. A fixed number is right
    in one basin and wrong in the next. What the re-snap owes is a seat near the
    nearest one that exists, and that holds in every basin.

    It has teeth. The all-or-nothing stack re-snap on main left R8 at 6.66 mm with
    a 3.5 mm seat free (default build). 5 of the 8 nuisance members miss by
    3.2-8.9 mm. The per-part fallback (``_seat_pullups_singly``) is what makes it
    hold: the default build now seats R8 at 3.5 mm.

    Board-only build: the schematic does not touch the board (SR-1728)."""
    spec = json.loads(_SPEC.read_text())
    rec = library_recipe("tps546c23")
    res = build_project(spec, tmp_path / "b", project_name="tps546c23",
                        schematic=False, place_board=True, layout_recipes=[rec],
                        refine_seed=0, cluster_output_caps=True)
    _assert_r8_at_its_closest_seat(res["files"]["pcb"], spec)


def test_pullup_resnap_holds_across_the_nuisance_ensemble(tmp_path):
    """The same property over the SR-1720 nuisance ensemble (k=8). Three spacing
    knobs a designer would call equivalent re-basin this board, so a single
    placement says little (SR-1720). Every member must seat R8 at its closest clear
    seat."""
    from kicad_mcp.authoring.recipes.place_nuisance import nuisance_members
    spec = json.loads(_SPEC.read_text())
    rec = library_recipe("tps546c23")
    for i, m in enumerate(nuisance_members(8)):
        res = build_project(spec, tmp_path / f"n{i}", project_name="tps546c23",
                            schematic=False, place_board=True, layout_recipes=[rec],
                            refine_seed=0, cluster_output_caps=True,
                            placer_overrides=None if i == 0 else dict(m))
        _assert_r8_at_its_closest_seat(res["files"]["pcb"], spec, label=f"member {i} {m}: ")


def test_pullup_resnap_is_drc_clean_no_pullup_shorts(tmp_path):
    """The tuck must not seat a pull-up on a pad — no short/clearance violation names
    a config pull-up (the standing lesson: validate vs DRC, not the proximity score)."""
    spec = json.loads(_SPEC.read_text())
    rec = library_recipe("tps546c23")
    circuit = parse_spec(spec, strict=True)
    bound = bind_recipe(circuit, rec)[0]
    pulls = {c.ref for c in bound.companions if getattr(c, "role", None) == "pullup"}
    assert pulls, "tps546c23 recipe must bind config pull-ups"

    res = build_project(spec, tmp_path / "b", project_name="tps546c23",
                        place_board=True, layout_recipes=[rec], refine_seed=0,
                        cluster_output_caps=True, schematic=False)
    rep = KiCadCli().drc(Path(res["files"]["pcb"]),
                         schematic_parity=False).report or {}
    placement, _ = triage_placement_drc(rep)
    offending = [p for p in placement
                 if any(f"of {r} " in (i.get("description", "") + " ")
                        for r in pulls for i in p.get("items", []))]
    assert not offending, f"pull-up in a DRC short (guard failed): {offending}"


def test_pullup_resnap_off_without_cluster_flag(tmp_path):
    """Without ``cluster_output_caps`` the re-snap never runs ⇒ the gold path is
    unaffected: R8 stays in the drifted column position the lever exists to fix."""
    spec = json.loads(_SPEC.read_text())
    rec = library_recipe("tps546c23")
    res = build_project(spec, tmp_path / "b", project_name="tps546c23",
                        place_board=True, layout_recipes=[rec], refine_seed=0, schematic=False)
    d = _r8_dist_to_pin(res["files"]["pcb"])
    assert d is not None and d > 5.0, (
        f"flag-off R8 unexpectedly tight ({d:.1f} mm) — re-snap leaking into the "
        f"default/gold path")
