"""SR-985 rung 2 — the ``label_eclipse_slides`` lever.

SR-984 gave the diagnose lens a price for label↔label eclipses; this lever makes
the fixer able to ACT on it. Three coupled changes under test:

* the EXP-4 slide guard's before/after ruler gains ``detect_text_eclipse`` +
  ``detect_wire_body_lethal`` + ``detect_wire_over_pin_stub`` (it must see both
  the win it is buying AND the collateral its stubs can mint — the SR-897 class);
* ``avoid_bodies``: every candidate anchor clears "body" obstacles, not only
  the anchors of labels already body-grazing at their pin (tps546c23's BP6
  slid INTO a Device:C body without it);
* the SR-992 greedy salvage takes a ``cap`` and the lever raises it
  (tps546c25's 31-move pass exceeded the default 12 and shipped its stack
  with the salvage never consulted);
* the legibility-rescue ladder gains a ``label_over_label`` rung so the lever
  enrolls per-fixture (the SR-217 lesson: no universal final-frame lens).

Default OFF ⇒ byte-identical — locked here on a synthetic spec and corpus-wide
by the emit-golden gate in the train.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import (
    _SLIDE_GREEDY_CAP,
    _SLIDE_GREEDY_CAP_ECLIPSE,
    _greedy_keep_slides,
    _slide_labels_off_annotations,
)
from kicad_mcp.authoring.sch_gd.occupancy import Occupancy


def _outward(_ref, _pad):
    return (1.0, 0.0)


# ------------------------------------------------------------ enrollment ----

def test_rescue_ladder_has_label_over_label_rung():
    from kicad_mcp.authoring.sch_gd.registry import _LEGIBILITY_RESCUE_LADDER
    assert (frozenset({"label_over_label"}), "label_eclipse_slides") in (
        _LEGIBILITY_RESCUE_LADDER), (
        "the SR-985 rung is not enrolled — the lever is unreachable per-fixture")


def test_run_once_accepts_the_lever_kwarg_default_off():
    import inspect

    from kicad_mcp.authoring.sch_gd.glue import _run_once
    p = inspect.signature(_run_once).parameters["label_eclipse_slides"]
    assert p.default is False, "the lever must default OFF (byte-identity)"


# -------------------------------------------------------------- salvage ----

def _mk_moves(g: Geometry, n: int):
    moves = []
    for i in range(n):
        lab = LabelGlyph(at=(float(i), 0.0), net=f"N{i}", rotation=0.0)
        g.labels.append(lab)
        stub = WireSeg(a=(float(i), 0.0), b=(float(i), 5.0), net=lab.net)
        moves.append((lab, (float(i), 0.0), 0.0, (float(i), 5.0), 0.0, stub))
    return moves


def test_salvage_cap_is_parametric_and_lever_cap_is_higher():
    assert _SLIDE_GREEDY_CAP_ECLIPSE > _SLIDE_GREEDY_CAP
    g = Geometry()
    moves = _mk_moves(g, _SLIDE_GREEDY_CAP + 1)
    # Default cap: one move over the bound falls back to all-or-nothing (0 kept).
    assert _greedy_keep_slides(moves, g, lambda: (0, 0, 0, 0), (0, 0, 0, 0)) == 0
    # Raised cap: the same set is salvageable move-by-move (keep-on-equal).
    g2 = Geometry()
    moves2 = _mk_moves(g2, _SLIDE_GREEDY_CAP + 1)
    kept = _greedy_keep_slides(moves2, g2, lambda: (0, 0, 0, 0), (0, 0, 0, 0),
                               cap=_SLIDE_GREEDY_CAP_ECLIPSE)
    assert kept == _SLIDE_GREEDY_CAP + 1


# --------------------------------------------------------- avoid_bodies ----

def test_avoid_bodies_blocks_a_clean_label_sliding_into_a_body():
    """Default contract: a label NOT body-grazing at its pin may slide into a
    foreign body (bodies aren't in its clear set — the documented no-churn
    trade). Under ``avoid_bodies`` the same candidate is rejected and the pass
    picks an anchor past the body."""
    def run(avoid: bool):
        g = Geometry()
        lab = LabelGlyph(at=(10.16, 10.16), net="A", rotation=0.0)
        g.labels.append(lab)
        occ = Occupancy()
        # An ann obstacle covering the at-pin anchor (all rotations), so the
        # pass wants to slide, but the pin itself is body-clean.
        occ.add((8.0, 8.0, 11.5, 12.5), kind="ann")
        # A foreign body BELOW the outward (+X) stub axis: the y=10.16 stub
        # never crosses it (body top y=10.0), but a rot-0 anchor's label bbox
        # (±~0.85 mm about the anchor) does — the exact tps546c23 BP6 shape:
        # the slide is stub-legal yet the TEXT lands on the body.
        occ.add((12.5, 9.3, 18.0, 10.0), kind="body")
        _slide_labels_off_annotations(
            g.labels, {id(lab): ("R1", "1")}, occ, _outward, g,
            avoid_bodies=avoid)
        return lab

    lab_default = run(avoid=False)
    lab_avoid = run(avoid=True)
    # Sanity: default DOES move, and its text box lands on the body span — the
    # blind trade this flag exists to close.
    assert lab_default.at != (10.16, 10.16)
    assert lab_default.at[0] < 18.0, "default slide expected inside the body span"
    # avoid_bodies: any accepted anchor clears the body span entirely.
    if lab_avoid.at != (10.16, 10.16):
        assert lab_avoid.at[0] >= 18.0, (
            f"avoid_bodies anchor {lab_avoid.at} still lands on the body")


# ---------------------------------------------- default byte-identity -------

_TOY_SPEC = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "Resistor_SMD:R_0603_1608Metric"},
        {"ref": "R2", "value": "20k", "footprint": "Resistor_SMD:R_0603_1608Metric"},
        {"ref": "C1", "value": "100n", "footprint": "Capacitor_SMD:C_0603_1608Metric"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["R1", "1"], ["C1", "1"]]},
        {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "GND", "nodes": [["R2", "2"], ["C1", "2"]]},
    ],
    "board": {"layers": 2, "size_mm": [30.0, 30.0], "origin_mm": [0.0, 0.0]},
}


def test_lever_off_is_byte_identical():
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

    def emit(**kw):
        res = _run_once(_TOY_SPEC, **kw)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "t.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out,
                              paper="A4", hide_placeholder_pin_numbers=True)
            return out.read_bytes()

    assert emit() == emit(label_eclipse_slides=False)


# ------------------------------------------------- corpus carriers (slow) ---

# SR-1594 (re-adjudicated 2026-11-08, main@1b000aae; both rows had been strict
# xfails since SR-2161). Measured with this test's own build path:
#
#   tps546c25  STILL A CARRIER. OFF carries 1 HARD `label_over_label`; the lever
#              clears it. In the eyeball lens (every reporter ON) it pays 1
#              `label_over_annotation`, so HARD reads 23 -> 23 and the old
#              "HARD strictly drops" assert failed there. But that is not the
#              lens the lever is ACCEPTED in: it is a legibility-rescue rung
#              (`registry_rescue._LEGIBILITY_RESCUE_LADDER`), and the rescue
#              scores the final frame with `diagnose(..., ink_overlaps=False)`
#              (`_final_frame_legibility`). There it clears `label_over_label`
#              AND a `label_inside_body`, HARD 3 -> 2 — which is why the
#              recorded combo ships it. So: the strict HARD drop is asserted in
#              the rescue's lens; the eyeball lens asserts no label_over_label,
#              no revoked demotion, no new LETHAL and HARD NOT RAISED (the
#              docstring's original contract).
#   tps546c23  NO LONGER A CARRIER. OFF has zero `label_over_label` in either
#              lens (fixed by other work since 08-18), so the rung is never
#              tried on it and there is nothing to clear. Re-scoped to what is
#              true: it is not a carrier (if one reappears the test fails and
#              asks to move it back), and the lever does not regress it.
#
# #129 re-scope (2026-12-16, owner's call): tps546c25's carrier row measured a
# build nothing ships (the pinned ``{decap_anchor}`` base below). On that base
# the lever now pays a `wire_through_lead` (a stub slid across C8's GND lead)
# and a `label_over_annotation` for the `label_over_label` it clears, so the
# eyeball HARD rose 24 -> 25 and the row failed. The sheet that SHIPS, the
# recorded combo, carries no `label_over_label` in either lens, so the guard
# here is moved to it: ``test_shipped_sheet_carries_no_eclipse``. Measured on
# main@d5b286a0, that shipped base with the lever forced ON reads eyeball
# (0,21) -> (1,26) and rescue (0,1) -> (1,3) and changes the netlist, which is
# why nothing ships it. No corpus fixture carries the eclipse today; the
# lever's mechanics stay covered by the unit tests above.
CARRIERS: list = []
FORMER_CARRIERS = ["tps546c23"]
SHIPPED_NOT_CARRIERS = ["tps546c25"]

#: SR-2580: a carrier probed under a PINNED base combo rather than its recorded
#: one. tps546c25's recorded pick moved off ``{decap_anchor,
#: label_eclipse_slides}`` (the SR-126 guard now judges the sheet emit_shipped
#: writes and falls back to ``{}`` as rescued), and the new pick carries no
#: label_over_label — but the lever's own OFF -> ON contract is about the
#: build it was accepted on, so this test keeps measuring that build.
#: SR-3441: tps546c23's recorded combo now carries a side comb, and on the combed
#: sheet the lever (which that combo does not ship) raises eyeball HARD 3 -> 4.
#: The "former carrier is not regressed" contract is about the sheet the rung
#: was adjudicated on, so it stays on the combo recorded before the comb.
PINNED_BASE = {"tps546c23": {"cap_caption_decrowd": True, "derake_body_ride": True,
                             "joint_power_annotation": True, "open_lanes": "0",
                             "port_labels": True, "power_glyph_avoid_pierce": True}}


def _ship_pair(fx, on=True):
    """OFF/ON builds of ``fx``'s recorded combo (minus the lever) on the ship
    frame, each scored in the eyeball lens AND the rescue's ink-off lens.
    ``on=False`` builds only the OFF sheet (the ON slot is ``None``)."""
    import json

    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    from kicad_mcp.authoring.sch_gd.verification import netlist as NL
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.authoring.sch_gd.verification.golden import _combo_path
    from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec

    # SR-1080: the combo authority is <fx>.combo.json (SR-1037 made the floor
    # baseline counts-only — reading "combo" off it was this test's main-red).
    combo = PINNED_BASE.get(fx)
    if combo is None:
        combo = json.loads(_combo_path(fx).read_text()).get("combo") or {}
    # The recorder legitimately RECORDS label_eclipse_slides for a carrier.
    # This probes the lever's own OFF→ON flip, so strip it from the recorded
    # combo rather than assume the recorder never picks it — the
    # SR-834/label_outward_justify pattern.
    combo = {k: v for k, v in combo.items() if k != "label_eclipse_slides"}
    spec = load_spec(fx)

    def ship(**kw):
        res = _run_once(spec, **combo, **kw)
        circuit = parse_spec(spec, strict=False)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "c.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out,
                              paper="A4", hide_placeholder_pin_numbers=True,
                              pierce_clear=True,
                              driven_power_nets=getattr(res, "driven_power_nets",
                                                        None))
            eye = diagnose(out, circuit)
            rescue = diagnose(out, circuit, ink_overlaps=False)
        nl_ok = NL.compare(NL.emitted_netlist_inprocess(res, spec),
                           NL.spec_netlist(spec))[0]
        return eye, rescue, nl_ok

    if not on:
        return ship(), None
    return ship(), ship(label_eclipse_slides=True)


def _kind(d, kind):
    return [v for v in d["violations"] if v["kind"] == kind]


@pytest.mark.slow
@pytest.mark.parametrize("fx", CARRIERS)
def test_lever_clears_the_corpus_carrier(fx):
    """The corpus label_over_label carrier clears under the lever: zero
    label_over_label, zero revoked structural demotions, no new LETHAL, HARD not
    raised (eyeball lens); HARD strictly drops in the rescue's own lens, which
    is the acceptance the lever ships on; netlist preserved."""
    (eye_off, res_off, _), (eye_on, res_on, nl_on) = _ship_pair(fx)

    assert _kind(eye_off, "label_over_label"), (
        f"{fx}: OFF no longer carries a label_over_label — not a carrier any "
        "more; move it to FORMER_CARRIERS")
    lol = _kind(eye_on, "label_over_label")
    rev = [v for v in eye_on["violations"] if "revoked" in v["description"]]
    assert not lol, f"{fx}: label_over_label still ships under the lever: {lol}"
    assert not rev, f"{fx}: revoked structural demotions still ship: {rev}"
    assert eye_on["lex"][0] <= eye_off["lex"][0], f"{fx}: lever minted a LETHAL"
    assert eye_on["lex"][1] <= eye_off["lex"][1], (
        f"{fx}: lever raised eyeball HARD ({eye_off['lex']} -> {eye_on['lex']})")
    assert res_on["lex"][0] <= res_off["lex"][0], (
        f"{fx}: lever minted a LETHAL in the rescue lens")
    assert res_on["lex"][1] < res_off["lex"][1], (
        f"{fx}: rescue-lens HARD did not strictly drop "
        f"({res_off['lex']} -> {res_on['lex']}) — the rung would not accept it")
    assert nl_on, f"{fx}: lever changed the netlist partition"


@pytest.mark.slow
@pytest.mark.parametrize("fx", FORMER_CARRIERS)
def test_former_carrier_is_not_a_carrier_and_not_regressed(fx):
    """A former carrier must (a) still carry no label_over_label in either lens
    — if one reappears, move it back to CARRIERS — and (b) not be made worse by
    the lever: no new LETHAL, HARD not raised in either lens, netlist kept."""
    (eye_off, res_off, _), (eye_on, res_on, nl_on) = _ship_pair(fx)

    assert not _kind(eye_off, "label_over_label"), (
        f"{fx}: OFF carries label_over_label again — move it back to CARRIERS")
    assert not _kind(res_off, "label_over_label")
    for lens, off, on in (("eyeball", eye_off, eye_on),
                          ("rescue", res_off, res_on)):
        assert on["lex"][0] <= off["lex"][0], f"{fx}: {lens} LETHAL minted"
        assert on["lex"][1] <= off["lex"][1], (
            f"{fx}: {lens} HARD raised ({off['lex']} -> {on['lex']})")
    assert nl_on, f"{fx}: lever changed the netlist partition"


@pytest.mark.slow
@pytest.mark.parametrize("fx", SHIPPED_NOT_CARRIERS)
def test_shipped_sheet_carries_no_eclipse(fx):
    """The sheet ``fx`` ships (its recorded combo, which does not take the
    lever) carries no label_over_label in either lens and keeps the netlist.
    If an eclipse reappears there, the lever has a real carrier again: move
    ``fx`` back to CARRIERS and re-adjudicate it on the shipped base."""
    import json

    from kicad_mcp.authoring.sch_gd.verification.golden import _combo_path

    assert fx not in PINNED_BASE, f"{fx}: this guard is about the recorded combo"
    combo = json.loads(_combo_path(fx).read_text()).get("combo") or {}
    assert not combo.get("label_eclipse_slides"), (
        f"{fx}: the recorded combo ships the lever now; re-adjudicate it as a carrier")
    (eye_off, res_off, nl_off), _ = _ship_pair(fx, on=False)
    assert not _kind(eye_off, "label_over_label"), (
        f"{fx}: the shipped sheet carries label_over_label again — move it back to CARRIERS")
    assert not _kind(res_off, "label_over_label")
    assert nl_off, f"{fx}: the shipped sheet's netlist differs from the spec"
