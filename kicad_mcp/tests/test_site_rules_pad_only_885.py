"""#885 — the build's pad-only hole rules hold a new via only where KiCad does.

``read_site_rules`` took the largest minimum of each kind anywhere in the ``.kicad_dru``.
``pad_hole_to_hole`` (0.45 mm on ``jlcpcb_hdi_6layer``) then spaced every return-path via
0.45 mm from every hole, and ``pad_hole_to_track`` (0.28 mm) held one beside any copper.

The danger is the other direction, a via KiCad refuses, so ``kicad-cli pcb drc`` after a
refill, under the board's own rules, is the oracle; each control shows it has teeth here.
"""
from __future__ import annotations

import shutil
from collections import Counter
from dataclasses import replace
from itertools import count
from pathlib import Path

import pytest
from silkrein.authoring.authoring.return_path import add_return_path_vias
from silkrein.authoring.authoring.return_path_sites import SiteChecker, read_site_rules
from silkrein.authoring.project_file import ensure_project_file
from silkrein.core.authoring.component_hole_rule import PITCH_RULE, TRACK_RULE
from silkrein.core.drc import run_drc
from silkrein.core.sexpr import insert_before_final_paren
from silkrein.layout.authoring.pcb_writer import _emit_via

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

_COPPER = {2: ["F.Cu", "B.Cu"], 4: ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"],
           6: ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]}
#: profile -> (layers, via, drill). Vias thin enough for the hole rules to bind before the
#: copper clearance does.
CASES = {"jlcpcb_2layer": (2, 0.45, 0.3), "jlcpcb_4layer": (4, 0.45, 0.3),
         "jlcpcb_hdi_6layer": (6, 0.3, 0.15)}
HDI = "jlcpcb_hdi_6layer"
#: What KiCad says of that via's own size on 2 layers, wherever it stands: not counted.
_OWN_SIZE = ("via_diameter", "annular_width")
_UID = count(1)


def _uuid() -> str:
    return f"00000000-0000-0000-0885-{next(_UID):012d}"


def _via(x: float, y: float, net: int, size: float, drill: float) -> str:
    return (f'\t(via (at {x} {y}) (size {size}) (drill {drill}) (layers "F.Cu" "B.Cu") '
            f'(net {net}) (uuid "{_uuid()}"))')


def _part(ref: str, x: float, y: float, size: str, drill: str | None, net=(3, "OTHER")) -> str:
    """A one-pad footprint: plated through on ``drill``, or SMD for ``None``. The pad is a
    rectangle, whose copper the checker measures exactly."""
    kind = "smd rect" if drill is None else "thru_hole rect"
    layers = '"F.Cu"' if drill is None else '"*.Cu"'
    hole = "" if drill is None else f"(drill {drill}) "
    return (f'\t(footprint "t:{ref}" (layer "F.Cu") (uuid "{_uuid()}") (at {x} {y})\n'
            f'\t\t(property "Reference" "{ref}" (at 0 0 0) (layer "F.Fab") (uuid "{_uuid()}"))\n'
            f'\t\t(pad "1" {kind} (at 0 0) (size {size}) {hole}(layers {layers}) '
            f'(net {net[0]} "{net[1]}") (uuid "{_uuid()}")))')


def _board(path: Path, profile: str, items: list[str], w: float = 16, h: float = 12) -> Path:
    """A board poured with GND on every layer, with the project files of ``profile``."""
    layers = _COPPER[CASES[profile][0]]
    ids = {"F.Cu": 0, "B.Cu": 2, "In1.Cu": 4, "In2.Cu": 6, "In3.Cu": 8, "In4.Cu": 10}
    table = " ".join(f'({ids[ly]} "{ly}" signal)' for ly in layers)
    pts = f"(xy 1 1) (xy {w - 1} 1) (xy {w - 1} {h - 1}) (xy 1 {h - 1})"
    pours = [f'\t(zone (net 2) (net_name "GND") (layer "{ly}") (uuid "{_uuid()}") '
             '(hatch edge 0.5) (connect_pads (clearance 0.2)) (min_thickness 0.25) '
             '(fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5) (island_removal_mode 1)) '
             f'(polygon (pts {pts})))' for ly in layers]
    body = "\n".join([
        '\t(net 0 "")', '\t(net 1 "HS_SIG")', '\t(net 2 "GND")', '\t(net 3 "OTHER")',
        (f'\t(gr_rect (start 0 0) (end {w} {h}) (stroke (width 0.1) (type solid)) '
         f'(layer "Edge.Cuts") (uuid "{_uuid()}"))'), *items, *pours])
    path.write_text('(kicad_pcb\n\t(version 20241229)\n\t(generator "t")\n'
                    '\t(general (thickness 1.6))\n\t(paper "A4")\n'
                    f'\t(layers {table} (25 "Edge.Cuts" user) (35 "F.Fab" user))\n'
                    f'\t(setup (pad_to_mask_clearance 0))\n{body}\n)\n')
    made = ensure_project_file(path, fab_profile=profile)
    assert made["ok"], made
    return path


def _dru(pcb: Path) -> Path:
    return pcb.with_suffix(".kicad_dru")


def _drop_pad_rules(pcb: Path) -> None:
    for rule in (PITCH_RULE, TRACK_RULE):
        rule.merge(_dru(pcb), None)


def _with_vias(src: Path, dst: Path, sites, size: float, drill: float) -> Path:
    dst.write_text(insert_before_final_paren(src.read_text(), [
        _emit_via(2, x, y, size_mm=size, drill_mm=drill) for x, y in sites]))
    assert ensure_project_file(dst, rules_from=src)["ok"]
    assert _dru(dst).read_text() == _dru(src).read_text()
    return dst


def _errors(pcb: Path) -> Counter:
    res = run_drc(pcb, schematic_parity=False, refill_zones=True,
                  report_path=pcb.with_suffix(".drc.json"))
    assert res.report is not None, res.stderr
    return Counter(v["type"] for v in res.report["violations"]
                   if v["severity"] == "error" and v["type"] not in _OWN_SIZE)


# --- what is read from the file ------------------------------------------------------

@pytest.mark.parametrize("profile, hole_to_hole, beside_pad", [
    ("jlcpcb_2layer", 0.5, 0.28), ("jlcpcb_4layer", 0.5, 0.28), (HDI, 0.25, 0.28)])
def test_a_pad_only_rule_is_no_floor_for_every_via(tmp_path, profile, hole_to_hole, beside_pad):
    pcb = _board(tmp_path / "b.kicad_pcb", profile, [])
    text = _dru(pcb).read_text()
    assert TRACK_RULE.find(text) and bool(PITCH_RULE.find(text)) is (profile == HDI)
    rules = read_site_rules(pcb)
    assert (rules.hole_to_hole_mm, rules.hole_clearance_mm) == (hole_to_hole, 0.25)
    assert (rules.hole_clearance(False), rules.hole_clearance(True)) == (0.25, beside_pad)
    assert rules.as_dict()["component_pad_hole_clearance_mm"] == beside_pad
    assert rules.source == "project+dru"


def _rule(name: str, constraint: str, mm: float, condition: str | None) -> str:
    cond = f'\n\t(condition "{condition}")' if condition else ""
    return f'(rule "{name}"\n\t(constraint {constraint} (min {mm}mm)){cond})\n'


@pytest.mark.parametrize("added", [
    _rule("mine", "hole_to_hole", 0.6, None),
    _rule("mine", "hole_to_hole", 0.6, "A.NetClass == 'HV'"),
    _rule("mine", "hole_to_hole", 0.6, "A.Type == 'Pad' && B.Type == 'Pad'"),   # not interpreted
    _rule(PITCH_RULE.name, "hole_to_hole", 0.6, None),
    _rule(PITCH_RULE.name, "hole_to_hole", 0.6, PITCH_RULE.condition + " || A.Type == 'Via'"),
])
@pytest.mark.parametrize("first", [True, False])
def test_a_users_own_rule_is_taken_at_its_largest(tmp_path, added, first):
    pcb = _board(tmp_path / "b.kicad_pcb", HDI, [])
    head, rest = _dru(pcb).read_text().split("\n", 1)
    _dru(pcb).write_text(f"{head}\n{added}{rest}" if first else f"{head}\n{rest}{added}")
    assert read_site_rules(pcb).hole_to_hole_mm == 0.6


def test_a_users_hole_clearance_is_held_everywhere(tmp_path):
    pcb = _board(tmp_path / "b.kicad_pcb", "jlcpcb_4layer", [])
    with _dru(pcb).open("a") as f:
        f.write(_rule(TRACK_RULE.name, "hole_clearance", 0.4, "A.Type == 'Pad'"))
    rules = read_site_rules(pcb)
    assert rules.hole_clearance(False) == rules.hole_clearance(True) == 0.4


def test_the_builds_rule_is_followed_at_another_value(tmp_path):
    pcb = _board(tmp_path / "b.kicad_pcb", "jlcpcb_4layer", [])
    TRACK_RULE.merge(_dru(pcb), 0.35)
    rules = read_site_rules(pcb)
    assert (rules.hole_clearance(False), rules.hole_clearance(True)) == (0.25, 0.35)


# --- the sites -------------------------------------------------------------------------

def _via_field(size: float, drill: float) -> list[str]:
    """64 vias on a 0.8 mm grid, every second one on the signal net."""
    return [_via(round(4 + 0.8 * i, 3), round(3 + 0.8 * j, 3), 3 if (i + j) % 2 else 1, size, drill)
            for i in range(8) for j in range(8)]


def test_the_pad_rule_costs_a_dense_hdi_field_no_companion(tmp_path):
    _n, size, drill = CASES[HDI]
    added = []
    for name in ("as_built", "no_pad_rule"):
        pcb = _board(tmp_path / f"{name}.kicad_pcb", HDI, _via_field(size, drill))
        if added:
            _drop_pad_rules(pcb)
        res = add_return_path_vias(pcb, tmp_path / f"{name}_out.kicad_pcb", ["HS_SIG"],
                                   via_size_mm=size, via_drill_mm=drill, radius_mm=0.35,
                                   existing_ok_mm=0.0, verify_nets=False)
        added.append(res["added"])
        assert res["skipped"] == []
    assert added[0] == added[1] > 20


def _around_pads() -> list[str]:
    """Component pads (round hole and slot), a via drawn as a pad and an SMD pad."""
    return [_part("J1", 4, 4, "1.7 1.7", "1.0"), _part("J2", 8, 4, "0.8 0.8", "0.4"),
            _part("J3", 12, 4, "1.2 2.2", "oval 0.6 1.6"), _part("V1", 4, 8, "0.6 0.6", "0.3"),
            _part("R1", 8, 8, "1 1", None), _part("G1", 12, 8, "1.7 1.7", "1.0", (2, "GND"))]


def _pack(pcb: Path, size: float, drill: float, rules=None) -> list[tuple[float, float]]:
    """As many GND vias as the checker lets onto a 0.07 mm raster."""
    checker = SiteChecker(pcb, "GND", via_size_mm=size, via_drill_mm=drill, rules=rules)
    out: list[tuple[float, float]] = []
    for j in range(115):
        for i in range(172):
            at = (round(2 + 0.07 * i, 4), round(2 + 0.07 * j, 4))
            if checker.check(*at, checker.order, out) is None:
                out.append(at)
    return out


@needs_cli
@pytest.mark.parametrize("profile", CASES)
def test_kicad_accepts_every_site(tmp_path, profile):
    _n, size, drill = CASES[profile]
    pcb = _board(tmp_path / "b.kicad_pcb", profile, _around_pads())
    before = _errors(pcb)
    sites = _pack(pcb, size, drill)
    assert len(sites) > 80
    after = _errors(_with_vias(pcb, tmp_path / "packed.kicad_pcb", sites, size, drill))
    assert after == before, f"new DRC errors: {after - before}"

    if profile != HDI:      # control: never holding a via to the rule places illegal ones
        blind = replace(read_site_rules(pcb), pad_hole_to_track_mm=0.0)
        bad = _with_vias(pcb, tmp_path / "blind.kicad_pcb",
                         _pack(pcb, size, drill, blind), size, drill)
        assert (_errors(bad) - before)["hole_clearance"] > 0


@needs_cli
@pytest.mark.parametrize("pad, hole, gap_from, size, drill, refused", [
    ("1.7 1.7", "1.0", 0.85 + 0.15, 0.45, 0.3, True),      # the via's hole to the pad's copper
    ("0.6 0.6", "0.5", 0.25 + 0.4, 0.8, 0.3, True),        # the pad's hole to the via's copper
    ("0.6 0.6", "0.3", 0.30 + 0.15, 0.45, 0.3, False),     # a via drawn as a pad
    ("1 1", None, 0.50 + 0.15, 0.45, 0.3, False),          # an SMD pad
])
def test_the_rule_binds_where_kicad_binds_it(tmp_path, pad, hole, gap_from, size, drill, refused):
    """0.265 mm of hole clearance: over the board's 0.25, under the pad rule's 0.28."""
    pcb = _board(tmp_path / "b.kicad_pcb", "jlcpcb_4layer", [_part("J1", 6, 6, pad, hole)])
    at = (round(6 + gap_from + 0.265, 4), 6.0)
    checker = SiteChecker(pcb, "GND", via_size_mm=size, via_drill_mm=drill)
    checker.rules = replace(checker.rules, clearance_mm=0.0, hole_to_hole_mm=0.0,
                            class_clearance_mm={}, default_class_clearance_mm=0.0)
    why = checker.check(*at, checker.order)
    out = _with_vias(pcb, tmp_path / "out.kicad_pcb", [at], size, drill)
    assert (_errors(out)["hole_clearance"] > 0) is refused
    assert (why == "hole_clearance: pad J1.1") is refused
