"""PCB placement/routing TOY corpus (SR-1045, lane 9 of SR-1009).

Every placement lever in the lane gates on Freerouting, and the boards where
levers *disagree* route in minutes-to-an-hour (tps59124 ≈ 51 min per run), so
the honest oracle is priced out of every-PR use. This module is the cheap
substitute: each toy isolates ONE failure class the lane has already hit on a
frontier board, on a board that routes in seconds, with

* a **known answer** — an analytic optimum or a bound the placer must meet;
* a **bad arm** — a perturbation of the placed board the metric MUST reject
  (a gate that passes under sabotage is vacuous);
* an **FR floor** recorded in ``tests/goldens/pcb/pcb_ledger.json`` by
  ``scripts/pcb_bench.py`` and ratcheted by ``tests/test_pcb_toys.py``.

The definitions here are the contract. ``tests/datasets/pcb_toys/<name>.json``
are the checked-in renderings of :data:`TOYS` (``pcb_bench.py --regen-fixtures``)
so a generator change moves a fixture deliberately, never silently.

Toys (the table in SR-1045)::

    decap_ladder      T1  proximity vs budget; floor_limited reporting
    buck_hot_loop     T2  loop_min mounting inductance (analytic L_max)
    buck_fb_isolation T3  FB↔SW isolation AND FB routability (Phase 19 in miniature)
    which_edge        T4  J_VIN left / J_VOUT right — IC edge from circuit flow
    chain_pack        T6  6 unequal passives on a chain — linear order is HPWL-optimal
    crossing_2l       T7  4 two-pin nets with 2 unavoidable crossings — 2 vias, 0 unrouted
    boxed_pad         T8  a pad boxed on 3 sides — diagnose says placement_bound
    rail_ladder_{1,2,4} T9 T2 replicated per rail — multi-rail residual at toy scale

T5 (``mcu_decoupling_congestion``) already exists as a hand-authored-reference
fixture + library recipe; the ledger rows it under the same schema.
"""
from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

# --------------------------------------------------------------------------
# spec generators
# --------------------------------------------------------------------------

_BOARD_2L = {"layers": 2, "fab_profile": "generic_2layer",
             "design_rules": {"default_track_width_mm": 0.25,
                              "default_clearance_mm": 0.2,
                              "min_track_width_mm": 0.15,
                              "min_clearance_mm": 0.15}}


def _part(ref, value, fp, **kw):
    d = {"ref": ref, "value": value, "footprint": fp}
    d.update({k: v for k, v in kw.items() if v is not None})
    return d


def _net(name, nodes, **kw):
    d = {"name": name, "nodes": [list(n) for n in nodes]}
    d.update(kw)
    return d


def spec_decap_ladder() -> dict:
    """T1 — SOIC-8 regulator-like IC; C1/C2 decouple VIN/VOUT at 1.0 mm, C3
    decouples EN at 0.3 mm — a budget BELOW the 0603 package floor, so the
    scorer must report ``floor_limited`` rather than a miss."""
    parts = [
        _part("U1", "TOYREG", "SOIC-8"),
        _part("C1", "10u", "0805", decouples="U1.1"),
        _part("C2", "10u", "0805", decouples="U1.8"),
        _part("C3", "100n", "0603", decouples="U1.3"),
    ]
    nets = [
        _net("VIN", [("U1", "1"), ("C1", "1")]),
        _net("VOUT", [("U1", "8"), ("C2", "1")]),
        _net("EN", [("U1", "3"), ("C3", "1")]),
        _net("GND", [("U1", "4"), ("U1", "5"), ("C1", "2"), ("C2", "2"), ("C3", "2")]),
    ]
    return {"board": dict(_BOARD_2L), "parts": parts, "nets": nets}


RECIPE_DECAP_LADDER = {
    "name": "toy decap ladder",
    "part_match": {"value_regex": "^TOYREG$"},
    "pin_map": {"VIN": "1", "EN": "3", "GND": "4", "VOUT": "8"},
    "companions": [
        {"net_role": "VIN", "role": "decouple", "side": "near", "max_dist_mm": 1.0,
         "gnd_stitch": True},
        {"net_role": "VOUT", "role": "decouple", "side": "near", "max_dist_mm": 1.0,
         "gnd_stitch": True},
        {"net_role": "EN", "role": "decouple", "side": "near", "max_dist_mm": 0.3},
    ],
    "layout_considerations": [
        {"rule": 1, "type": "decouple", "net_role": "VIN", "role": "decouple",
         "max_dist_mm": 1.0, "cite": "toy: derived from decouples"},
        {"rule": 2, "type": "decouple", "net_role": "VOUT", "role": "decouple",
         "max_dist_mm": 1.0, "cite": "toy: derived from decouples"},
        {"rule": 3, "type": "decouple", "net_role": "EN", "role": "decouple",
         "max_dist_mm": 0.3, "cite": "toy: budget below the 0603 floor on purpose"},
    ],
}


def _buck_parts(i: int, *, fb: bool) -> tuple[list, list]:
    """One buck rail ``i`` (1-based): SOIC-8 controller, Cin, L, Cout, Cboot
    [+ FB divider]. Refs are suffixed per rail so T9 can stack them."""
    s = "" if i == 1 else str(i)
    U, CIN, L, COUT, CB = f"U{i}", f"C{1 if i == 1 else 10 * i + 1}", f"L{i}", \
        f"C{2 if i == 1 else 10 * i + 2}", f"C{3 if i == 1 else 10 * i + 3}"
    parts = [
        _part(U, "TOYBUCK", "SOIC-8", subsystem=f"rail{s}"),
        _part(CIN, "10u", "0805", subsystem=f"rail{s}", decouples=f"{U}.1"),
        _part(L, "4.7u", "1206", subsystem=f"rail{s}"),
        _part(COUT, "22u", "0805", subsystem=f"rail{s}"),
        _part(CB, "100n", "0603", subsystem=f"rail{s}", decouples=f"{U}.5"),
    ]
    nets = [
        _net(f"VIN{s}", [(U, "1"), (CIN, "1")]),
        _net(f"SW{s}", [(U, "2"), (L, "1"), (CB, "2")]),
        _net(f"PGND{s}", [(U, "3"), (CIN, "2"), (COUT, "2")]),
        _net(f"BOOT{s}", [(U, "5"), (CB, "1")]),
        _net(f"VOUT{s}", [(L, "2"), (COUT, "1")]),
    ]
    if fb:
        R1, R2 = f"R{1 if i == 1 else 10 * i + 1}", f"R{2 if i == 1 else 10 * i + 2}"
        parts += [_part(R1, "100k", "0603", subsystem=f"rail{s}"),
                  _part(R2, "10k", "0603", subsystem=f"rail{s}")]
        nets[-1]["nodes"].append([R1, "1"])
        nets += [_net(f"FB{s}", [(U, "4"), (R1, "2"), (R2, "1")]),
                 _net(f"AGND{s}", [(U, "8"), (R2, "2")])]
    else:
        nets += [_net(f"FB{s}", [(U, "4")])]   # single-node: FB unused on this toy
    return parts, nets


def spec_buck(*, fb: bool = False, rails: int = 1) -> dict:
    parts, nets = [], []
    for i in range(1, rails + 1):
        p, n = _buck_parts(i, fb=fb)
        parts += p
        nets += n
    return {"board": dict(_BOARD_2L), "parts": parts, "nets": nets}


def _recipe_buck(*, fb: bool) -> dict:
    comps = [
        {"net_role": "VIN", "role": "decouple", "side": "near", "max_dist_mm": 1.0,
         "order": 0, "gnd_stitch": True},
        {"net_role": "SW", "role": "inductor", "side": "near", "max_dist_mm": 2.0},
        {"net_role": "VOUT", "role": "output", "side": "near", "max_dist_mm": 3.0,
         "gnd_stitch": True},
        {"net_role": "BOOT", "role": "boot", "side": "near", "max_dist_mm": 1.0},
    ]
    lcs = [
        {"rule": 1, "type": "loop_min", "nets": ["VIN", "PGND"],
         "cite": "toy: Cin→VIN→SW→PGND commutation loop"},
        {"rule": 2, "type": "decouple", "net_role": "VIN", "role": "decouple",
         "max_dist_mm": 1.0, "cite": "toy: derived from decouples"},
        {"rule": 3, "type": "decouple", "net_role": "BOOT", "role": "boot",
         "max_dist_mm": 1.0, "cite": "toy: derived from decouples"},
    ]
    if fb:
        comps += [{"net_role": "FB", "role": "resistor", "side": "near",
                   "max_dist_mm": 2.0}]
        lcs += [{"rule": 4, "type": "isolation", "sensitive": "FB", "noisy": "SW",
                 "min_clearance_mm": 1.5,
                 "cite": "toy: FB divider away from SW (the Phase-19 tps61235 FB crowd)"}]
    return {
        "name": "toy buck" + (" + FB" if fb else ""),
        "part_match": {"value_regex": "^TOYBUCK$"},
        "pin_map": {"VIN": "1", "SW": "2", "PGND": "3", "FB": "4", "BOOT": "5",
                    "AGND": "8"},
        "companions": comps,
        "hot_loop": ["VIN", "PGND"],
        "electricals": {"vin_v": 12.0, "i_out_a": 2.0, "t_edge_ns": 5.0,
                        "ring_fraction": 0.25},
        "layout_considerations": lcs,
    }


RECIPE_BUCK = _recipe_buck(fb=False)
RECIPE_BUCK_FB = _recipe_buck(fb=True)


_HDR2 = "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"


def spec_which_edge() -> dict:
    """T4 — J1 (VIN) LOCKED at the left edge, J2 (VOUT) at the right (via the
    ``.constraints.json`` sidecar — the ``edge`` anchor lands THT pads inside
    the 0.5 mm edge clearance, a separate placer defect); U1 between them with
    VIN on pin 1 (left column) and VOUT on pin 8 (right column). The circuit
    flow fixes the IC's orientation: VIN-side pads must face J1. A 180° flip
    is the analytic loser."""
    parts = [
        _part("J1", "VIN_IN", _HDR2, role="connector"),
        _part("J2", "VOUT_OUT", _HDR2, role="connector"),
        _part("U1", "TOYREG", "SOIC-8"),
        _part("C1", "10u", "0805", decouples="U1.1"),
        _part("C2", "10u", "0805", decouples="U1.8"),
    ]
    nets = [
        _net("VIN", [("J1", "1"), ("U1", "1"), ("C1", "1")], direction="in",
             driver="J1/1"),
        _net("VOUT", [("U1", "8"), ("C2", "1"), ("J2", "1")], direction="out",
             driver="U1/8"),
        _net("GND", [("J1", "2"), ("J2", "2"), ("U1", "4"), ("U1", "5"),
                     ("C1", "2"), ("C2", "2")]),
    ]
    return {"board": dict(_BOARD_2L, size_mm=[36.0, 24.0]), "parts": parts, "nets": nets}


CHAIN_FPS = ["1206", "0402", "0805", "0603", "1206", "0402"]


def spec_chain_pack() -> dict:
    """T6 — six passives of unequal size on a series chain R1-R2-…-R6. The
    HPWL-optimal arrangement is the chain laid out in order; any interleaving
    pays for a back-track. The per-``pack_order`` arms (SR-1013) are the
    candidates this toy ranks."""
    parts = [_part(f"R{i}", "1k", CHAIN_FPS[i - 1], subsystem="chain")
             for i in range(1, 7)]
    nets = [_net("IN", [("R1", "1")])]
    nets.extend(_net(f"N{i}", [(f"R{i}", "2"), (f"R{i + 1}", "1")]) for i in range(1, 6))
    nets.append(_net("OUT", [("R6", "2")]))
    return {"board": dict(_BOARD_2L), "parts": parts, "nets": nets}


def spec_crossing_2l() -> dict:
    """T7 — FIXED positions (no placer): four 0603s in the board's corners,
    net A joining the top-left to the bottom-right outer pad and net B the
    top-right to the bottom-left. Inside a rectangle those two paths must
    cross, so on 2 layers the minimum is ONE layer change for one net: exactly
    2 vias, 0 unconnected. A router regression shows as extra vias or an
    unrouted net."""
    parts = [
        # outer pads sit exactly at the 0.5 mm edge-clearance line, so no
        # track can slip between a corner pad and the board edge
        _part("R1", "1k", "0603", pcb_at_mm=[1.8, 1.0], pcb_rotation_deg=0),
        _part("R2", "1k", "0603", pcb_at_mm=[16.2, 1.0], pcb_rotation_deg=0),
        _part("R3", "1k", "0603", pcb_at_mm=[1.8, 15.0], pcb_rotation_deg=0),
        _part("R4", "1k", "0603", pcb_at_mm=[16.2, 15.0], pcb_rotation_deg=0),
    ]
    nets = [
        _net("A", [("R1", "1"), ("R4", "2")]),   # TL outer ↔ BR outer
        _net("B", [("R2", "2"), ("R3", "1")]),   # TR outer ↔ BL outer
    ]
    return {"board": dict(_BOARD_2L, size_mm=[18.0, 16.0]), "parts": parts, "nets": nets}


def spec_boxed_pad() -> dict:
    """T8 — FIXED positions: QFN-16 (0.5 mm pitch, exposed pad) pin 2 — a
    NON-corner pin on the left column — hemmed on every side: pins 1 and 3 at
    0.25 mm, the EP inward at 0.25 mm, and R1's pad 0.55 mm outward. On the
    board's rules (0.2 mm clearance, 0.25 mm track) an escape needs 0.65 mm, so
    nothing fits and no via does either. Courtyards do not overlap (0.55 >
    the two 0.25 margins), so the board is DRC-clean unrouted; the BOXED net
    (pin 2 → R9) simply has no escape. KRT must classify it
    ``placement_bound`` (no rippable blocker), FR must leave exactly it
    unrouted (floor 1). This is the bq25622 ``U1.15/17/9`` residue class."""
    ux, uy = 10.0, 8.0
    parts = [
        _part("U1", "TOYQFN", "QFN-16", pcb_at_mm=[ux, uy]),
        # pin 2 centre (ux-1.35, uy-0.25), outer edge ux-1.70; R1 horizontal,
        # its pad-2 inner edge at ux-2.25 ⇒ 0.55 mm gap, pad spans uy-0.75..uy+0.25
        _part("R1", "1k", "0603", pcb_at_mm=[ux - 3.525, uy - 0.25], pcb_rotation_deg=0),
        _part("R2", "1k", "0603", pcb_at_mm=[4.0, 13.0], pcb_rotation_deg=0),
        _part("R9", "1k", "0603", pcb_at_mm=[18.0, 12.0], pcb_rotation_deg=0),
    ]
    nets = [
        _net("BOXED", [("U1", "2"), ("R9", "1")]),
        _net("Y", [("U1", "7"), ("R9", "2")]),
        _net("Z", [("R1", "1"), ("R2", "1")]),
        _net("W", [("R1", "2"), ("R2", "2")]),
    ]
    # no narrower track is allowed: at 0.15 mm KRT 0.26 finds a way out, one KiCad passes (#1373)
    rules = dict(_BOARD_2L["design_rules"], min_track_width_mm=0.25)
    return {"board": dict(_BOARD_2L, size_mm=[22.0, 16.0], design_rules=rules),
            "parts": parts, "nets": nets}


def spec_adjacent_pins() -> dict:
    """T10 — a TPS62130-shaped buck (QFN-16, 0.5 mm pitch) whose recipe packs
    the companions BARE (``tight_decaps``) with corner hints: output cap SW,
    SS cap SE, bulk E, bypass NE, inductor W — and three 0603s on the S edge
    anchored to ADJACENT pins: R3 (PG pull-up → pin 4), R1/R2 (FB divider →
    pin 5). Nothing fits pad-to-pin for all of them at once, so the row must
    spread. The TPS62130 walkthrough (SR-1222) is exactly this: the companions
    landed pad-on-pad and, because a hard anchor freezes the companion together
    with its IC, the legalizer skipped them and the board shipped with three
    ``shorting_items``. Known answer: NO cross-net pad overlap on the placed
    board (main@6631d9bb: 4 shorting_items)."""
    parts = [
        _part("U1", "TOYQFN", "QFN-16"),
        _part("L1", "2u2", "1206"),
        _part("C1", "10u", "0805"),
        _part("C3", "22u", "0805"),
        _part("C5", "3n3", "0603"),
        _part("C7", "100n", "0603"),
        _part("R1", "100k", "0603"),
        _part("R2", "10k", "0603"),
        _part("R3", "100k", "0603"),
    ]
    nets = [
        _net("VIN", [("U1", "11"), ("U1", "12"), ("C1", "1"), ("C7", "1")]),
        _net("SW", [("U1", "1"), ("U1", "2"), ("L1", "1")]),
        _net("VOUT", [("L1", "2"), ("C3", "1"), ("U1", "14"), ("R1", "1"), ("R3", "1")]),
        _net("FB", [("U1", "5"), ("R1", "2"), ("R2", "1")]),
        _net("PG", [("U1", "4"), ("R3", "2")]),
        _net("SS", [("U1", "9"), ("C5", "1")]),
        _net("GND", [("U1", "6"), ("U1", "15"), ("U1", "16"), ("U1", "17"),
                     ("C1", "2"), ("C3", "2"), ("C5", "2"), ("C7", "2"), ("R2", "2")]),
    ]
    return {"board": dict(_BOARD_2L), "parts": parts, "nets": nets}


RECIPE_ADJACENT_PINS = {
    "name": "toy adjacent-pin companions (tight)",
    "part_match": {"value_regex": "^TOYQFN$"},
    "pin_map": {"SW": "1", "PG": "4", "FB": "5", "AGND": "6", "SS": "9", "VIN": "11",
                "VOS": "14", "PGND": "15", "EP": "17"},
    "companions": [
        {"net_role": "VIN", "role": "bulk", "side": "near", "max_dist_mm": 2.0,
         "order": 0, "gnd_stitch": True, "side_hint": "E"},
        {"net_role": "VIN", "role": "decouple", "side": "near", "max_dist_mm": 1.0,
         "order": 1, "gnd_stitch": True, "side_hint": "NE"},
        {"net_role": "SW", "role": "inductor", "side": "near", "max_dist_mm": 2.5,
         "side_hint": "W"},
        {"net_role": "VOUT", "role": "output", "side": "near", "max_dist_mm": 2.0,
         "gnd_stitch": True, "side_hint": "SW"},
        {"net_role": "SS", "role": "decouple", "side": "near", "max_dist_mm": 1.5,
         "gnd_stitch": True, "side_hint": "SE"},
        {"net_role": "FB", "role": "resistor", "side": "near", "max_dist_mm": 1.5,
         "order": 0, "side_hint": "S"},
        {"net_role": "FB", "role": "resistor", "side": "near", "max_dist_mm": 2.0,
         "order": 1, "gnd_stitch": True, "side_hint": "S"},
        {"net_role": "PG", "role": "pullup", "side": "near", "max_dist_mm": 2.5,
         "side_hint": "S"},
    ],
    "hot_loop": ["VIN", "PGND"],
    "tight_decaps": True,
    "layout_considerations": [
        {"rule": 1, "type": "decouple", "net_role": "SS", "role": "decouple",
         "max_dist_mm": 1.5, "cite": "toy: SS cap close to the IC (TPS62130 §11.1)"},
        {"rule": 2, "type": "decouple", "net_role": "VOUT", "role": "output",
         "max_dist_mm": 2.0, "cite": "toy: output cap at the pins (TPS62130 §11.1)"},
    ],
}


# --------------------------------------------------------------------------
# toy registry
# --------------------------------------------------------------------------

@dataclass
class ToyDef:
    name: str
    tag: str                      # T1..T10
    isolates: str
    spec: Callable[[], dict]
    recipe: dict | None = None
    placed: bool = True           # False ⇒ positions are fixed in the spec
    # bad arms: name -> {ref: (dx, dy)} applied to the PLACED board
    bad_arms: dict = field(default_factory=dict)
    fr_timeout_s: float = 120.0
    tier: str = "A"               # A = every PR, B = nightly FR, C = manual
    # kwargs for the KRT probe (a toy whose design rules differ from KRT's
    # defaults must hand them over, else the probe routes a different board)
    diag_kw: dict = field(default_factory=dict)
    # ``.constraints.json`` sidecar entries written next to the build (absolute
    # locks for parts the toy pins, e.g. T4's connectors)
    constraints: list = field(default_factory=list)


TOYS: dict[str, ToyDef] = {
    "decap_ladder": ToyDef(
        "decap_ladder", "T1", "decouple proximity vs budget; floor_limited",
        spec_decap_ladder, RECIPE_DECAP_LADDER,
        bad_arms={"c1_far": {"C1": (6.0, 0.0)}}),
    "buck_hot_loop": ToyDef(
        "buck_hot_loop", "T2", "loop_min mounting inductance vs analytic L_max",
        lambda: spec_buck(fb=False), RECIPE_BUCK,
        bad_arms={"cin_far": {"C1": (-8.0, 0.0)}}),
    "buck_fb_isolation": ToyDef(
        "buck_fb_isolation", "T3", "FB↔SW isolation AND FB routability",
        lambda: spec_buck(fb=True), RECIPE_BUCK_FB,
        bad_arms={"fb_on_sw": {"R1": None, "R2": None}}),   # resolved at runtime
    "which_edge": ToyDef(
        "which_edge", "T4", "IC edge assignment from circuit flow",
        spec_which_edge, None,
        bad_arms={"ic_flipped": {"U1": "flip180"}},
        constraints=[{"ref": "J1", "x_mm": 3.0, "y_mm": 12.0, "rotation_deg": 0.0,
                      "lock": True},
                     {"ref": "J2", "x_mm": 33.0, "y_mm": 12.0, "rotation_deg": 0.0,
                      "lock": True}]),
    "chain_pack": ToyDef(
        "chain_pack", "T6", "packing order vs wirelength on a chain",
        spec_chain_pack, None,
        bad_arms={"r6_stretched": {"R6": (8.0, 0.0)}}),
    "crossing_2l": ToyDef(
        "crossing_2l", "T7", "minimal via count on 2 unavoidable crossings",
        spec_crossing_2l, None, placed=False),
    "boxed_pad": ToyDef(
        "boxed_pad", "T8", "placement_bound vs congestion classification",
        spec_boxed_pad, None, placed=False,
        diag_kw={"clearance": 0.2, "track_width": 0.25}),
    "adjacent_pin_companions": ToyDef(
        "adjacent_pin_companions", "T10",
        "companions on adjacent fine-pitch pins must not stack",
        spec_adjacent_pins, recipe=RECIPE_ADJACENT_PINS,
        bad_arms={"stacked": {"R2": "onto:R3"}}),
    "rail_ladder_1": ToyDef(
        "rail_ladder_1", "T9", "multi-rail residual x1", lambda: spec_buck(rails=1),
        RECIPE_BUCK),
    "rail_ladder_2": ToyDef(
        "rail_ladder_2", "T9", "multi-rail residual x2", lambda: spec_buck(rails=2),
        RECIPE_BUCK, fr_timeout_s=240.0),
    "rail_ladder_4": ToyDef(
        "rail_ladder_4", "T9", "multi-rail residual x4", lambda: spec_buck(rails=4),
        RECIPE_BUCK, fr_timeout_s=480.0, tier="B"),
}


def default_fixture_dir() -> Path:
    return Path(__file__).resolve().parents[7] / "kicad_mcp" / "tests" / "datasets" / "pcb_toys"


def render_fixture(name: str) -> dict:
    t = TOYS[name]
    return {"name": name, "tag": t.tag, "isolates": t.isolates,
            "placed": t.placed, "circuit_spec": t.spec(), "recipe": t.recipe}


def write_fixtures(out_dir: Path | None = None) -> list[Path]:
    d = Path(out_dir or default_fixture_dir())
    d.mkdir(parents=True, exist_ok=True)
    written = []
    for name in TOYS:
        p = d / f"{name}.json"
        p.write_text(json.dumps(render_fixture(name), indent=2, sort_keys=True) + "\n")
        written.append(p)
    return written


# --------------------------------------------------------------------------
# build + measure
# --------------------------------------------------------------------------

def _circuit(spec: dict):
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec
    return parse_spec(spec, strict=True)


def _bound(circuit, recipe: dict | None):
    if recipe is None:
        return None, None
    from silkrein.layout.authoring.recipes import bind_recipe, load_recipe
    rec = load_recipe(dict(recipe))
    b = bind_recipe(circuit, rec)
    return rec, (b[0] if b else None)


_FP_BLOCK = re.compile(
    r'\(footprint "[^"]+"(?:(?!\(footprint )[\s\S])*?'
    r'\(at (-?[\d.]+) (-?[\d.]+)(?: (-?[\d.]+))?\)(?:(?!\(footprint )[\s\S])*?'
    r'\(property "Reference" "([^"]+)"')
_GR_RECT = re.compile(
    r'\(gr_rect\s*\(start (-?[\d.]+) (-?[\d.]+)\)\s*\(end (-?[\d.]+) (-?[\d.]+)\)')


def read_poses(pcb_path: Path) -> dict[str, tuple[float, float, float]]:
    """{ref: (x, y, rot)} of every footprint in an emitted board."""
    out = {}
    for m in _FP_BLOCK.finditer(Path(pcb_path).read_text()):
        x, y, rot, ref = m.groups()
        out[ref] = (float(x), float(y), float(rot or 0.0))
    return out


def read_outline_bbox(pcb_path: Path) -> tuple[float, float, float, float] | None:
    m = _GR_RECT.search(Path(pcb_path).read_text())
    if not m:
        return None
    x0, y0, x1, y1 = map(float, m.groups())
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def _with_poses(circuit, poses: dict):
    parts = []
    for p in circuit.parts:
        if p.ref in poses:
            x, y, rot = poses[p.ref]
            parts.append(replace(p, pcb_at_mm=(x, y), pcb_rotation_deg=rot))
        else:
            parts.append(p)
    return replace(circuit, parts=parts)


@dataclass
class ToyBuild:
    name: str
    arm: str | None
    pcb: Path
    circuit: object            # the parsed spec (un-posed)
    placed_circuit: object     # poses read back from ``pcb``
    recipe: object
    bound: object
    outline_bbox: tuple | None
    report: dict


def build_toy(name: str, out_dir: Path, *, arm: str | None = None,
              build_kw: dict | None = None) -> ToyBuild:
    """Build one toy under ``out_dir``.

    Placed toys go through the SAME path the MCP ``build_project`` tool takes
    (``place_board=True`` + the toy's inline recipe as ``layout_recipes``), so
    the toy measures what an agent gets. Fixed-position toys emit straight from
    their ``pcb_at_mm``. ``arm`` names a bad arm: the placed board is read back,
    perturbed, and re-emitted with ``build_pcb`` (no placer), so the metric is
    asked to reject a known-worse board. ``build_kw`` is forwarded to
    ``build_project`` (e.g. a placer knob under test)."""
    from silkrein.authoring.authoring.project_builder import build_project
    from silkrein.layout.authoring.pcb.board_emit import build_pcb

    t = TOYS[name]
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    spec = t.spec()
    circuit = _circuit(spec)
    rec, bound = _bound(circuit, t.recipe)
    report: dict = {}
    if t.constraints:
        side = out_dir / name / f"{name}.constraints.json"
        side.parent.mkdir(parents=True, exist_ok=True)
        side.write_text(json.dumps({"version": 1, "fixed": list(t.constraints)}, indent=2))
    # SR-1728: the toy is a BOARD; build only that (this used to pin
    # engine="legacy" as the fastest way to a board on the spec's rules).
    if t.placed:
        kw = {"place_board": True, "schematic": False}
        if t.recipe is not None:
            kw["layout_recipes"] = [dict(t.recipe)]
        kw.update(build_kw or {})
        res = build_project(spec, out_dir / name, project_name=name, **kw)
        base_pcb = Path(res["files"]["pcb"])
        report = {"layout_recipes": res.get("layout_recipes")}
    else:
        # fixed toys still go through build_project so the spec's design
        # rules land in the .kicad_pro/.kicad_dru (build_pcb alone emits a
        # board on KiCad defaults — 0.2 mm clearance — not the toy's rules)
        kw = {"place_board": False, "schematic": False}
        kw.update(build_kw or {})
        res = build_project(spec, out_dir / name, project_name=name, **kw)
        base_pcb = Path(res["files"]["pcb"])
    poses = read_poses(base_pcb)
    placed = _with_poses(circuit, poses)
    pcb = base_pcb
    if arm:
        placed = _apply_bad_arm(t, placed, arm, base_pcb)
        pcb = out_dir / f"{name}.{arm}.kicad_pcb"
        build_pcb(placed, pcb, place_board=False)  # a bad arm may STACK parts on purpose (SR-1794)
    return ToyBuild(name, arm, pcb, circuit, placed, rec, bound,
                    read_outline_bbox(pcb), report)


def _pose(placed, ref):
    p = next(x for x in placed.parts if x.ref == ref)
    return (p.pcb_at_mm or p.at_mm), (p.pcb_rotation_deg
                                      if p.pcb_rotation_deg is not None
                                      else p.rotation_deg)


def _apply_bad_arm(t: ToyDef, placed, arm: str, base_pcb: Path):
    moves = t.bad_arms[arm]
    parts = list(placed.parts)
    by = {p.ref: i for i, p in enumerate(parts)}

    def setpose(ref, at=None, rot=None):
        p = parts[by[ref]]
        kw = {}
        if at is not None:
            kw["pcb_at_mm"] = (float(at[0]), float(at[1]))
        if rot is not None:
            kw["pcb_rotation_deg"] = float(rot)
        parts[by[ref]] = replace(p, **kw)

    if t.name == "buck_fb_isolation" and arm == "fb_on_sw":
        # park the divider right on the inductor's SW pad: violates isolation
        pads = _pads_from_pcb(base_pcb)
        sx, sy = pads[("L1", "1")]
        setpose("R1", at=(sx - 1.0, sy + 1.3), rot=0.0)
        setpose("R2", at=(sx + 1.0, sy + 1.3), rot=0.0)
        return replace(placed, parts=parts)
    for ref, mv in moves.items():
        (x, y), rot = _pose(placed, ref)
        if isinstance(mv, str) and mv.startswith("onto:"):
            # T10 sabotage: drop ``ref`` exactly onto ``other`` (the frozen-pair
            # stack SR-1222 shipped) — pads coincide, the known answer must fail.
            other = mv.split(":", 1)[1]
            (ox, oy), orot = _pose(placed, other)
            setpose(ref, at=(ox, oy), rot=orot)
            continue
        if mv == "flip180":
            setpose(ref, rot=(rot + 180.0) % 360.0)
        elif isinstance(mv, str) and mv.startswith("swap:"):
            other = mv.split(":", 1)[1]
            (ox, oy), orot = _pose(placed, other)
            setpose(ref, at=(ox, oy), rot=orot)
            setpose(other, at=(x, y), rot=rot)
        else:
            dx, dy = mv
            setpose(ref, at=(x + dx, y + dy))
    return replace(placed, parts=parts)


# --- route-free metrics ------------------------------------------------------

def _pads_from_pcb(pcb_path: Path) -> dict:
    """{(ref, pad): (x, y)} read back from the emitted board (world mm)."""
    from silkrein.analysis.analysis.pdn import _parse_pads
    from silkrein.core import sexpr
    pads = _parse_pads(sexpr.load(Path(pcb_path)))
    return {k: tuple(v.world_at) for k, v in pads.items()}


def board_score_of(b: ToyBuild) -> dict:
    """The tiered placement score (hard tiers + HPWL) of the built board,
    computed from the poses read back — so a bad arm is scored the same way."""
    from silkrein.layout.authoring.pcb.board_score import score_board
    pos = {p.ref: p.pcb_at_mm for p in b.placed_circuit.parts if p.pcb_at_mm}
    rot = {p.ref: (p.pcb_rotation_deg or 0.0) for p in b.placed_circuit.parts}
    bbox = b.outline_bbox or (0.0, 0.0, 1e3, 1e3)
    s = score_board(b.placed_circuit.parts, pos, rot, bbox,
                    nets=b.placed_circuit.nets)
    return {"lex": list(s.lex_tuple()), "hpwl": round(s.hpwl, 3)}


def considerations_of(b: ToyBuild) -> dict | None:
    """``score_layout_considerations`` over the built board; None without a
    recipe. Always reports ``n_rules`` / ``n_applicable`` (the SR-1010 review
    note: a mean over nothing must not read as compliance)."""
    if b.recipe is None or b.bound is None:
        return None
    from silkrein.layout.authoring.recipes import score_layout_considerations
    s = score_layout_considerations(b.pcb, b.bound, b.placed_circuit, part=b.name)
    checks = [{"rule": c.rule, "type": c.type, "tier": c.tier,
               "applicable": c.applicable, "satisfied": c.satisfied,
               "margin": round(c.margin, 4), "measured": c.measured,
               "threshold": c.threshold, "detail": c.detail}
              for c in s.checks]
    app = [c for c in checks if c["applicable"]]
    return {"n_rules": len(checks), "n_applicable": len(app),
            "mean": (round(s.mean, 4) if app else None),
            "placement_mean": (round(s.placement_mean, 4) if app else None),
            "verdict": ("no_rules" if not app else
                        "ok" if all(c["satisfied"] for c in app) else "violated"),
            "checks": checks}


def _known_decap_ladder(b: ToyBuild, cons: dict) -> dict:
    en = next(c for c in cons["checks"] if c["rule"] == 3)
    return {"ok": cons["verdict"] == "ok",
            "detail": {"verdict": cons["verdict"],
                       "placement_mean": cons["placement_mean"], "en_rule": en}}


def _known_buck_loop(b: ToyBuild, cons: dict) -> dict:
    loops = [c for c in cons["checks"] if c["type"] == "loop_min"]
    # strict: the grader's ``satisfied`` is soft (it passed 17.3 nH against a
    # 15 nH budget on the bad arm, SR-1052); the toy holds the budget itself
    within = all(c["measured"] is not None and c["threshold"] is not None
                 and c["measured"] <= c["threshold"] for c in loops)
    return {"ok": cons["verdict"] == "ok" and within,
            "detail": {"verdict": cons["verdict"],
                       "placement_mean": cons["placement_mean"], "loop_min": loops}}


def _known_fb_isolation(b: ToyBuild, cons: dict) -> dict:
    iso = next(c for c in cons["checks"] if c["type"] == "isolation")
    return {"ok": cons["verdict"] == "ok" and iso["satisfied"],
            "detail": {"verdict": cons["verdict"],
                       "placement_mean": cons["placement_mean"], "isolation": iso}}


def _known_routing_toy(b: ToyBuild, cons: dict | None) -> dict:
    return {"ok": True, "detail": {"note": "routing toy - judged by FR/KRT"}}


def _known_no_pad_short(b: ToyBuild, cons: dict | None) -> dict:
    """T10: no two DIFFERENT-net pads overlap on the placed board (the SR-1222
    short class a rule score cannot see). The considerations verdict is
    reported alongside so the ledger shows what spreading the row cost."""
    from silkrein.authoring.authoring.recipes.place_best import _has_pad_short
    short = _has_pad_short(Path(b.pcb), b.placed_circuit)
    return {"ok": not short,
            "detail": {"pad_short": short,
                       "verdict": (cons or {}).get("verdict"),
                       "placement_mean": (cons or {}).get("placement_mean")}}


_KNOWN: dict[str, Callable] = {
    "decap_ladder": _known_decap_ladder,
    "buck_hot_loop": _known_buck_loop,
    "rail_ladder_1": _known_buck_loop,
    "rail_ladder_2": _known_buck_loop,
    "rail_ladder_4": _known_buck_loop,
    "buck_fb_isolation": _known_fb_isolation,
    "which_edge": lambda b, cons: _known_which_edge(b),
    "chain_pack": lambda b, cons: _known_chain(b),
    "crossing_2l": _known_routing_toy,
    "boxed_pad": _known_routing_toy,
    "adjacent_pin_companions": _known_no_pad_short,
}


def known_answer(b: ToyBuild) -> dict:
    """The toy's KNOWN-ANSWER check on the built board: ``{ok, detail}``."""
    fn = _KNOWN.get(b.name)
    if fn is None:
        return {"ok": False, "detail": {"error": f"no known-answer rule for {b.name}"}}
    return fn(b, considerations_of(b))


def _known_which_edge(b: ToyBuild) -> dict:
    """U1's VIN pad (1) must be nearer J1 than its VOUT pad (8) is, and the
    VOUT pad nearer J2 — i.e. the IC faces the flow. The flipped arm pays the
    IC width twice."""
    pads = _pads_from_pcb(b.pcb)
    j1, j2 = pads[("J1", "1")], pads[("J2", "1")]
    vin, vout = pads[("U1", "1")], pads[("U1", "8")]
    d = lambda a, c: math.hypot(a[0] - c[0], a[1] - c[1])  # noqa: E731
    faces = d(vin, j1) < d(vout, j1) and d(vout, j2) < d(vin, j2)
    return {"ok": faces, "detail": {"vin_to_j1": round(d(vin, j1), 3),
                                    "vout_to_j1": round(d(vout, j1), 3),
                                    "vout_to_j2": round(d(vout, j2), 3),
                                    "vin_to_j2": round(d(vin, j2), 3)}}


def _chain_hpwl(pads: dict) -> float:
    total = 0.0
    for i in range(1, 6):
        a, c = pads[(f"R{i}", "2")], pads[(f"R{i + 1}", "1")]
        total += abs(a[0] - c[0]) + abs(a[1] - c[1])
    return total


def _known_chain(b: ToyBuild) -> dict:
    """The HPWL-optimal layout of a chain is the chain in ORDER: project each
    part's centre onto the R1→R6 axis and require the sequence to be
    monotone. ``chain_hpwl`` is the ratchet number (lower is better)."""
    pads = _pads_from_pcb(b.pcb)
    centres = []
    for i in range(1, 7):
        a, c = pads[(f"R{i}", "1")], pads[(f"R{i}", "2")]
        centres.append(((a[0] + c[0]) / 2.0, (a[1] + c[1]) / 2.0))
    ax, ay = centres[-1][0] - centres[0][0], centres[-1][1] - centres[0][1]
    n = math.hypot(ax, ay) or 1.0
    proj = [((x - centres[0][0]) * ax + (y - centres[0][1]) * ay) / n
            for x, y in centres]
    monotone = all(proj[i] < proj[i + 1] for i in range(5))
    return {"ok": monotone, "detail": {"chain_hpwl": round(_chain_hpwl(pads), 3),
                                       "projection": [round(v, 2) for v in proj]}}


def route_free_metrics(b: ToyBuild) -> dict:
    """One ledger row's route-free half: hard tiers, HPWL, rule compliance,
    the known-answer verdict."""
    cons = considerations_of(b)
    ka = known_answer(b)
    row = {"placed": TOYS[b.name].placed, "known_ok": ka["ok"], "known": ka["detail"]}
    row.update(board_score_of(b))
    if cons is not None:
        row["considerations"] = {k: cons[k] for k in
                                 ("n_rules", "n_applicable", "mean",
                                  "placement_mean", "verdict")}
    return row


# --- routers -----------------------------------------------------------------

def _count_copper(pcb_path: Path) -> dict:
    txt = Path(pcb_path).read_text()
    vias = len(re.findall(r"\(via\s", txt))
    seg = re.compile(r"\(segment\s*\(start (-?[\d.]+) (-?[\d.]+)\)\s*\(end (-?[\d.]+) (-?[\d.]+)\)")
    length = 0.0
    for m in seg.finditer(txt):
        x0, y0, x1, y1 = map(float, m.groups())
        length += math.hypot(x1 - x0, y1 - y0)
    return {"vias": vias, "track_mm": round(length, 2)}


def diagnose(b: ToyBuild, **kw) -> dict:
    """KRT read-only probe: which nets fail and whether the failure is
    ``placement_bound`` (the T8 classification canary). ``already_connected``
    names the nets KRT had nothing to route on, because a pour on the pads' own
    layer joins them; they are in none of the ``summary`` counts (#356)."""
    from silkrein.route.autorouter.routability import diagnose_routability
    kw = dict(TOYS[b.name].diag_kw, **kw)
    r = diagnose_routability(b.pcb, **kw)
    return {"available": bool(r.get("available", r.get("ok"))),
            "failed": [f.get("net") for f in (r.get("failed") or [])],
            "placement_bound": r.get("placement_bound") or [],
            "already_connected": (r.get("census") or {}).get("already_connected") or [],
            "summary": r.get("summary")}


def route_toy(b: ToyBuild, *, timeout_s: float | None = None,
              passes: int = 25) -> dict:
    """Route with Freerouting (FR-alone: no cooperative finish, no fanout —
    the manufacturable arm) and DRC the result. Returns the M5 shape:
    ``floor = unconnected + drc_errors`` plus vias / track length / seconds.

    ``vias`` counts what the ROUTER added. The build emits its own — a poured
    ground net is stitched before any route (#163) — and those are reported as
    ``vias_built``, not charged to the router (#398)."""
    import time

    from silkrein.core.cli import KiCadCli
    from silkrein.route.autorouter import FreeroutingJarBackend, autoroute
    t = TOYS[b.name]
    backend = FreeroutingJarBackend()
    ok, why = backend.available()
    if not ok:
        return {"ok": False, "reason": why}
    routed = b.pcb.with_suffix(".routed.kicad_pcb")
    built = _count_copper(b.pcb)["vias"]
    t0 = time.time()
    out = autoroute(b.pcb, backend, options={"threads": 1, "passes": passes},
                    timeout_s=timeout_s or t.fr_timeout_s, out_pcb=routed)
    secs = round(time.time() - t0, 1)
    if not out.get("ok"):
        return {"ok": False, "stage": out.get("stage"), "reason": out.get("reason"),
                "secs": secs}
    cli = KiCadCli()
    res = cli.drc(routed, report_path=routed.with_suffix(".drc.json"),
                  schematic_parity=False, rules_from=(routed, b.pcb))
    from silkrein.core.run_report import no_report_reason, read_report
    if (rep := read_report(res)) is None:
        return {"ok": False, "stage": "drc", "reason": no_report_reason(res), "secs": secs}
    unc = rep.get("unconnected_items", []) or []
    errs = [v for v in rep.get("violations", []) if v.get("severity") == "error"]
    row = {"ok": True, "unconnected": len(unc), "drc_errors": len(errs),
           "floor": len(unc) + len(errs), "secs": secs,
           "jar": str(getattr(backend, "version", "")), "routed": str(routed)}
    row.update(_count_copper(routed))
    row["vias_built"] = built
    row["vias"] = max(0, row["vias"] - built)
    return row


# --------------------------------------------------------------------------
# ledger ratchet (shared by scripts/pcb_bench.py and tests/test_pcb_toys.py)
# --------------------------------------------------------------------------

HPWL_TOL = 0.02   # HPWL is deterministic; 2 % absorbs float drift only


def ledger_path() -> Path:
    return (Path(__file__).resolve().parents[7] / "kicad_mcp" / "tests" / "goldens"
            / "pcb" / "pcb_ledger.json")


def load_ledger() -> dict:
    p = ledger_path()
    return json.loads(p.read_text()) if p.exists() else {"schema": 1, "boards": {}}


#: Ledger schema 2 (SR-1530): per-board router results live under
#: ``routers.<engine>``, so the ratchet has an ENGINE axis and can tell "this
#: engine regressed on this board" from "this board regressed". Schema 1 wrote a
#: single ``fr`` blob (one Freerouting floor per toy, no KRT column at all), and
#: those rows are still live — :func:`routers_of` folds the legacy key in as the
#: ``fr`` engine so an un-blessed ledger keeps ratcheting exactly as before.
LEGACY_FR_ENGINE = "fr"


def routers_of(row: dict) -> dict:
    """``{engine: result}`` for a ledger row or a fresh entry, both schemas.

    A schema-1 ``fr`` blob reads as engine ``fr``. An explicit ``routers.fr``
    wins over the legacy key, so a blessed row is never double-counted.
    """
    out = {}
    legacy = row.get(LEGACY_FR_ENGINE)
    if legacy:
        out[LEGACY_FR_ENGINE] = legacy
    out.update({eng: res for eng, res in (row.get("routers") or {}).items() if res})
    return out


def compare_entry(entry: dict, floor: dict) -> list[str]:
    """Regressions of a fresh ``entry`` against its ledger ``floor`` row
    (empty = clean). Improvements are not regressions — the bench reports
    them as raise candidates so a bless is a deliberate commit."""
    regs: list[str] = []
    rf, rf0 = entry["route_free"], floor.get("route_free", {})
    if rf0.get("lex") is not None and list(rf["lex"]) > list(rf0["lex"]):
        regs.append(f"hard tiers {rf0['lex']} -> {rf['lex']}")
    if rf0.get("hpwl") is not None and rf["hpwl"] > rf0["hpwl"] * (1 + HPWL_TOL) + 1e-9:
        regs.append(f"hpwl {rf0['hpwl']} -> {rf['hpwl']}")
    if rf0.get("known_ok") and not rf["known_ok"]:
        regs.append("known answer LOST")
    c, c0 = rf.get("considerations"), rf0.get("considerations")
    if c and c0:
        if c0.get("verdict") == "ok" and c.get("verdict") != "ok":
            regs.append(f"considerations verdict {c0['verdict']} -> {c['verdict']}")
        if (c0.get("placement_mean") is not None and c.get("placement_mean") is not None
                and c["placement_mean"] < c0["placement_mean"] - 0.02):
            regs.append(f"placement_mean {c0['placement_mean']} -> {c['placement_mean']}")
    for arm, a0 in (floor.get("arms") or {}).items():
        a = (entry.get("arms") or {}).get(arm)
        if a is not None and a0.get("known_ok") is False and a.get("known_ok"):
            regs.append(f"bad arm {arm} is no longer rejected (gate went vacuous)")
    # SR-1530: one comparison per ENGINE. A floor row with no matching fresh
    # measurement is NOT a regression — the engine simply was not run this time
    # (the nightly runs cheap engines every night and frontier boards weekly),
    # and reporting that as red would make the lane cry wolf until someone
    # stopped reading it.
    regs.extend(compare_routers(routers_of(entry), routers_of(floor)))
    k, k0 = entry.get("krt"), floor.get("krt")
    if (k and k0 and k0.get("available") and k.get("available")
            and sorted(k.get("placement_bound") or []) != sorted(k0.get("placement_bound") or [])):
        regs.append(f"KRT placement_bound {k0.get('placement_bound')} -> "
                    f"{k.get('placement_bound')}")
    return regs


def improvements_of(entry: dict, floor: dict) -> list[str]:
    out = []
    rf, rf0 = entry["route_free"], floor.get("route_free", {})
    if rf0.get("hpwl") is not None and rf["hpwl"] < rf0["hpwl"] * (1 - HPWL_TOL):
        out.append(f"hpwl {rf0['hpwl']} -> {rf['hpwl']}")
    if rf0.get("known_ok") is False and rf["known_ok"]:
        out.append("known answer GAINED")
    if rf0.get("lex") is not None and list(rf["lex"]) < list(rf0["lex"]):
        out.append(f"hard tiers {rf0['lex']} -> {rf['lex']}")
    out.extend(router_improvements(routers_of(entry), routers_of(floor)))
    return out


def compare_routers(fresh_r: dict, floor_r: dict) -> list[str]:
    """Per-ENGINE regressions of fresh ``{engine: result}`` against the
    ledgered one (empty = clean). Shared by :func:`compare_entry` (a toy
    entry) and ``pcb_bench.py --ratchet-bench`` (SR-1530 item 3: a night's
    ``router_bench`` rows, which carry no ``route_free`` block).

    A floor row with no matching fresh measurement is NOT a regression — the
    engine simply was not run this time (the nightly runs cheap engines every
    night and frontier boards weekly), and a ``floor: None`` on either side
    (ran and every rep failed) is not comparable, so it is skipped too rather
    than read as 0.
    """
    regs: list[str] = []
    for eng in sorted(floor_r):
        r0, r = floor_r[eng], fresh_r.get(eng)
        if not r:
            continue
        if r0.get("floor") is not None and r.get("floor") is not None \
                and r["floor"] > r0["floor"]:
            regs.append(f"{eng} floor {r0['floor']} -> {r['floor']}")
        if r0.get("vias") is not None and r.get("vias") is not None \
                and r["vias"] > r0["vias"]:
            regs.append(f"{eng} vias {r0['vias']} -> {r['vias']}")
    return regs


def router_improvements(fresh_r: dict, floor_r: dict) -> list[str]:
    """Per-engine floor drops — raise candidates, never auto-blessed."""
    out: list[str] = []
    for eng in sorted(floor_r):
        r0, r = floor_r[eng], fresh_r.get(eng)
        if r and r0.get("floor") is not None and r.get("floor") is not None \
                and r["floor"] < r0["floor"]:
            out.append(f"{eng} floor {r0['floor']} -> {r['floor']}")
    return out
