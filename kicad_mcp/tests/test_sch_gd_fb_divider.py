"""Detect/emit + arbitration + lever-accept for the fb_divider motif (SR-401).

The fb_divider Primitive recognizes a regulator's feedback divider — an
``FB``-stem net carrying one >=3-pin IC, a top leg to a non-rail net and a bottom
leg to GND — and poses it as a column attached to the FB pin.

Ships OPT-IN behind the rank-16 lever for the same measured reason as
``bootstrap_cap`` (SR-404): it repositions parts inside an already-solved layout,
which is globally cascade-prone.

**Pose: occupancy-aware corridor search** (SR-401, sharing SR-419's
``pose_corridor`` helper). The old fixed pose cleared a fixture's LETHAL only by
jamming the column into occupied space and adding wire_through_own_power_body
HARDs; the pose now ranks corridor candidates against a bodies+pins+stub-rays
occupancy pool and takes the least-occupied one, so it wins by strictly reducing
serialized (lethal, HARD) — see LEDGER — and declines (byte-identical)
where no clean corridor exists. Multi-channel PMICs decline entirely (deferred
to SR-402); see MULTI_CHANNEL.
"""
from __future__ import annotations

import json
import pathlib

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden
from tests import _lever_ledger as L
from tests import _withheld_data
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)

# Measured: 18 instances across 11 fixtures.
EXPECTED = {
    "adp5052": [("FB1", "R1", "R2", None), ("FB2", "R3", "R4", None),
                ("FB3", "R5", "R6", None), ("FB4", "R7", "R8", None),
                ("FB5", "R9", "R10", None)],
    "lmr33630": [("FB", "R1", "R2", None)],
    # The feedforward-cap variant (C_ff across R_top) — carried as a flag.
    "lt8640":  [("FB", "R1", "R2", "C8")],
    "lt8640s": [("FB", "R1", "R2", "C8")],
    "regulator_with_fb_and_indicator": [("FB", "Rfb1", "Rfb2", None)],
    "tps56a37": [("FB", "R1", "R2", None)],
    "tps59124": [("VFB1", "R5", "R2", None), ("VFB2", "R6", "R4", None)],
    "tps61088": [("FB", "R1", "R2", None)],
    "tps61235": [("FB", "R5", "R6", None)],
    "tps65263": [("FB1", "R1", "R2", None), ("FB2", "R3", "R4", None),
                 ("FB3", "R5", "R6", None)],
    "tps7h4012": [("VSNS", "R1", "R2", None)],
}

# Shapes that are NOT dividers and must never match. All live in the corpus.
NEGATIVES = {
    "tps546c23": "fixed-output — FB tied to VOUT, no bottom leg",
    "ltm4644": "set-resistors — FB1-4 are a single R to GND, no top leg",
    "lt3045": "SET is a set-resistor + cap to GND, not a divider",
    "tl431_shunt_ref": "tl431_shunt_ref owns its setpoint divider",
    "bias_string": "rail->GND ladder into high-Z inputs, top net IS a rail",
}


def _prim():
    from kicad_mcp.authoring.sch_gd.layer2_templates.fb_divider import (
        FbDividerPrimitive)
    return FbDividerPrimitive()


def _ctx(fixture: str):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext
    circuit = parse_spec(golden.load_spec(fixture), strict=False)
    parts = {p.ref: p for p in circuit.parts}
    return TemplateContext(
        circuit=circuit, catalog=None, part_at=parts,
        pin_world=lambda r, p: None,
        symbol_of=lambda r: parts[r].symbol if r in parts else None,
        use_fb_divider=True,
    )


@pytest.mark.parametrize("fx", sorted(EXPECTED))
def test_detect_fires_on_every_corpus_instance(fx):
    got = sorted((m.meta["fb_net"], m.meta["r_top"], m.meta["r_bot"],
                  m.meta["c_ff"]) for m in _prim().detect(_ctx(fx)))
    assert got == sorted(EXPECTED[fx]), f"{fx}: divider instances drifted"


@pytest.mark.parametrize("fx", sorted(NEGATIVES))
def test_non_divider_shapes_never_match(fx):
    assert _prim().detect(_ctx(fx)) == [], f"{fx}: {NEGATIVES[fx]}"


def test_buck_output_is_downstream_of_the_inductor():
    """Regression guard for the bug that made this motif match only adp5052's
    LDO channel: on a BUCK the output node sits after the output inductor
    (SW -> L -> VOUT), so the regulator IC is NOT on the top net. Any recognizer
    that requires the IC on VOUT silently loses every buck channel."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    circuit = parse_spec(golden.load_spec("lmr33630"), strict=False)
    vout = next(n for n in circuit.nets if n.name == "VOUT")
    assert not any(r == "U1" for r, _ in vout.nodes), (
        "lmr33630 VOUT now touches U1 — re-check the fb_divider top-leg test")
    assert _prim().detect(_ctx("lmr33630"))


def test_no_false_trigger_outside_the_measured_set():
    prim = _prim()
    offenders = {}
    for d in sorted(golden.CORPUS.iterdir()):
        if not d.is_dir() or not (d / "spec.json").exists() or d.name in EXPECTED:
            continue
        ms = prim.detect(_ctx(d.name))
        if ms:
            offenders[d.name] = [m.meta["fb_net"] for m in ms]
    assert offenders == {}, f"fb_divider false-triggered: {offenders}"


def test_detector_and_primitive_agree_corpus_wide():
    """The rank-16 lever trigger must fire on exactly what the Primitive matches."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.layer3_judgment.detectors import (
        _has_fb_divider_column)
    mismatched = {}
    for d in sorted(golden.CORPUS.iterdir()):
        if not d.is_dir() or not (d / "spec.json").exists():
            continue
        circuit = parse_spec(golden.load_spec(d.name), strict=False)
        probe = _has_fb_divider_column(circuit, {p.ref: p for p in circuit.parts})
        prim = bool(_prim().detect(_ctx(d.name)))
        if probe != prim:
            mismatched[d.name] = (probe, prim)
    assert mismatched == {}, f"trigger/Primitive disagree: {mismatched}"


# The rank-16 lever's ledger: one row per SINGLE-CHANNEL carrier, in every frame
# that has an opinion about it (`tests/_lever_ledger.py` defines the frames;
# multi-channel carriers decline byte-identically and are asserted as such
# below, which is stronger than a row).
#
#   selector + verdict   THE GATE. `selection._build_candidate(...)[3]` for `{}`
#                        and `{fb_divider}`, judged by the registry's own `Lever`
#                        (`_fb_divider_trigger`, `_fb_divider_improves`, the
#                        default GuardPolicy, the SR-770 netlist floor).
#   eyeball              a second opinion, asserted, never the gate:
#                        `corpus_render.diagnose` on the `golden.SERIALIZE_KW`
#                        emit, every eyeball reporter ON.
#   ships                the recorded combo golden carries the lever.
#
# RE-SCOPED 2026-11-19 (SR-2519, main@d621ada5). Until then this ledger gated on
# the eyeball lens alone (`LEVER_ACCEPTS` = {tps7h4012, lt8640}, `LEVER_DECLINES`
# = [tps56a37]) under a comment naming "the registry's accept gate". The
# registry never reads that lens. In its own frame lt8640 is NOT an accept —
# the pose clears both HARDs, (0,2)->(0,0), and the guard policy still declines
# it — and lmr33630, absent from the old ledger, IS one. The five carriers the
# old ledger left out are rows now. Earlier per-kind reads of the eyeball rows
# (SR-1097, SR-2218, SR-1594) are in `git log -p`; the one eyeball row that moved
# since is tps7h4012, (1,19)->(0,19) => (1,20)->(0,20): SR-2755's reader-only HARD
# `wire_along_own_pin`, 1 in BOTH arms — ruler, not geometry. The old row was
# red on main@d621ada5; these rows run in the nightly tier only.
#
# How to read a red row:
#   * `selector` / `verdict` moved  -> the lever's standing with the registry
#     changed; read both arms per kind before re-recording.
#   * only `eyeball` moved          -> a reporter or a late emit actor moved.
#     Name the kind, re-record, re-derive `LENSES_DISAGREE`; the verdict is
#     unaffected by construction.
#
# `ships` is NOT implied by any other column, and that is the point of
# recording it. The lever ships on four fixtures since SR-3138 (two before it).
# tps56a37 gets it through the lever's own fold accept on the
# `{decap_anchor, pin_anchor}` seed (SR-3369; until then SR-2035 shipped the same
# combo by weighing the candidate the guard had declined on candidate-frame
# overlay alone). tps61235, lmr33630 and tps7h4012 get it through the SR-599
# rescue rung keyed on `divider_as_floaters`, after selection
# (`test_rescue_fb_divider.py` holds tps7h4012's). tps7h4012's fold is not
# re-run here (cost); its `{decap_anchor, pin_anchor}` event is ACCEPT since
# SR-3369 too, and the accepted closure ties the incumbent, so the rescued pick
# still ships.
_R = L.Row
LEDGER = {
    #             selector {} -> {lever}  verdict        eyeball {} -> {lever}    ships
    # SR-3138 (the lane arrangement) moved five rows; see the note under LEDGER.
    # SR-3441: ships True -> False. The side comb is kept on the selector's pick
    # before its ladder ({connection_aware_orient, pin_anchor}) and hangs R1 and
    # R2 on the FB pin itself, so the SR-599 guard's fb_divider is never reached.
    # SR-3383 (`wire_through_lead`, a wire across a small part's lead, priced
    # HARD): eyeball {} (0,6) -> (0,8), two of them; {fb_divider} has none.
    "lmr33630":  _R(((0, 4), (0, 0)),  L.GUARD,      ((0, 8),  (0, 5)),  False),
    # SR-3369: GUARD -> ACCEPT. The only declining dimension was candidate-frame
    # overlay (0 -> 1); the lever's `overlay_final_frame` re-judges it on the
    # final frame, 0 -> 0. #129: ships False -> True — with
    # annotation_over_annotation HARD the pick is {decap_anchor, fb_divider,
    # open_lanes, pin_anchor} (blind-judged for the new sheet).
    # SR-3383: one `wire_through_lead` in each arm.
    "lt8640":    _R(((0, 2), (0, 0)),  L.ACCEPT,     ((0, 12), (0, 7)),  True),
    # SR-3383: eyeball (0,9) -> (0,10) and (0,10) -> (0,11), one `wire_through_lead`
    # in each arm.
    "lt8640s":   _R(((0, 0), (0, 0)),  L.NO_TRIGGER, ((0, 10), (0, 11)), False),
    # SR-3166: `on` (1,0) -> (0,0), eyeball (1,5) -> (0,3). The tap ran through C4,
    # a VOUT bypass cap centred on the FB row; `lane_open` steps it off the row.
    # #662: eyeball {} (0,8) -> (0,9), #559's `lead_through_label` (C2's lead through
    # the VOUT label) on an unchanged sheet. The pose has none; still disagrees.
    # #366: eyeball {fb_divider} (0,3) -> (1,3), the spec and not the engine. Its LED was
    # wired backwards; with D1 the right way round the GND PWR_FLAG stands elsewhere and a
    # wire of the pose crosses that glyph (`wire_over_power_glyph` 0 -> 1). The code of
    # before gives the same on the corrected spec. The pose never ships here.
    "regulator_with_fb_and_indicator":
                 _R(((0, 0), (0, 0)),  L.NO_TRIGGER, ((0, 9),  (1, 3)),  False),
    # SR-2873: eyeball {fb_divider} (0,9) -> (0,8) — SR-2827 (a glyph's stub run
    # back along its pin) took a `wire_along_own_pin` HARD off the pose.
    # #942: eyeball {fb_divider} (2,3) -> (1,3), #129's re-tier; the {} sheet is
    # byte-identical. Two things moved on the pose's sheet (rendered, both builds):
    # C3's GND PWR_FLAG leaves AGND's glyph for C3's own GND stub, so
    # `unnamed_wire_over_power_glyph` (LETHAL) and `wire_through_own_power_body`
    # (HARD) go, and C1's value caption now sits on the FB tap: `label_over_annotation`
    # (HARD) 0 -> 1. Left: `label_struck_by_own_wire` x2 and the LETHAL
    # `wire_through_body`, the tap drawn through R4 (the SR-3138 note below). That is
    # a real fault of the LONE pose, counted here and not approved: GUARD declines
    # it, and the shipped combo's sheet draws the tap clear of R4.
    "tps56a37":  _R(((3, 2), (1, 1)),  L.GUARD,      ((0, 5),  (1, 3)),  True),
    # SR-3535 (``same_ink.COUNT_ON_DRAWN_LINE`` on): eyeball {fb_divider} (0,12) ->
    # (0,13). One more `label_struck_by_own_wire` and `label_on_connector_strip`;
    # the `split_wire_crossing` and `label_crossed_by_foreign_wire` it carried go.
    # #760: eyeball {fb_divider} (0,13) -> (0,11). #642 seats the lane past the
    # pin-name strip: two `power_symbol_inside_body` go.
    "tps61088":  _R(((0, 1), (0, 1)),  L.NO_GAIN,    ((0, 11), (0, 11)), False),
    "tps61235":  _R(((0, 0), (0, 0)),  L.NO_TRIGGER, ((0, 4),  (0, 5)),  True),
    # SR-2845: ships True -> False. The pick moved to {connection_aware_orient,
    # pin_anchor} under the legibility refine's power-stub keep-out.
    # SR-3138: ships False -> True (the SR-599 rescue rung adds it to that pick).
    # SR-3535 (``same_ink.COUNT_ON_DRAWN_LINE`` on): the lone pose's two
    # `split_wire_crossing`s, which sat on a vertex, now count as
    # `inter_net_wire_crossing`s: `on` (1,0) -> (3,0), eyeball {fb_divider}
    # (1,17) -> (3,17). Still NO_GAIN, and it leaves `LENSES_DISAGREE` (the
    # eyeball lens reads the pose as worse now too). The shipped sheet is
    # untouched: the pick composes the pose with `pin_anchor`.
    # SR-3383: eyeball {fb_divider} (3,17) -> (3,19), two `wire_through_lead`s on
    # the lone pose; {} has none.
    # #129: eyeball (1,20) -> (1,21) and (3,19) -> (3,20), one
    # `annotation_over_annotation` SOFT -> HARD in each arm. Still worse in both
    # lenses, so `LENSES_DISAGREE` is unchanged.
    # #760: #642 seats the lane past the pin-name strip. `on` (3,0) -> (1,0), two of
    # the three `inter_net_wire_crossing`s go; eyeball {fb_divider} (3,20) -> (1,19),
    # the same two, two `wire_through_lead`s fewer and one `label_struck_by_own_wire`
    # more. Still NO_GAIN, but better in the eyeball lens: back in `LENSES_DISAGREE`.
    "tps7h4012": _R(((1, 0), (1, 0)),  L.NO_GAIN,    ((1, 21), (1, 19)), True),
}
# SR-3138 — what the lane arrangement did to these rows. They judge the lever
# ALONE against `{}`, a build with no `pin_anchor` and no decap anchoring, which
# is not a sheet any of these fixtures ships:
#   * lmr33630 (0,4)->(0,2) ACCEPT  =>  (0,4)->(0,0) GUARD: both HARDs clear and
#     a guard dimension now declines it. It ships through the SR-599 rescue rung.
#   * tps61088 `on` (0,4) => (0,1); eyeball (0,16) => (0,12).
#   * regulator_with_fb_and_indicator `on` (0,3) => (1,0): the lone pose draws a
#     wire through a body (`wire_through_body`). The trigger never asks here.
#   * tps56a37 `on` (0,3) => (1,1), and tps7h4012 `on` (0,0) => (1,0), ACCEPT =>
#     NO_GAIN. Both ship the pose composed with `pin_anchor`, LETHAL-free.
# The three lone-pose LETHALs are a follow-up issue, not a shipped defect.
# SR-3166 took the first off (regulator_with_fb_and_indicator, see its row). The
# other two stand: on tps56a37 the tap's lane is R4's, and R4's own lane seat is
# blocked by a part flung behind the IC (R3's MODE lead); on tps7h4012 the
# LETHAL is a GND wire the router draws after the pose.
# Rows where the eyeball lens lands on the other side of the accept gate from
# the registry's verdict. lmr33630's history here: ACCEPT while the reader's
# lens saw the pose MINT two LETHALs (before SR-2841); GUARD under SR-2841's shipped
# hold; ACCEPT again with SR-2857, which took the LETHALs off the sheet — see
# `SHIPPED`; GUARD since SR-3138. lt8640 left the set with SR-3369 (its verdict is
# ACCEPT now, the side the eyeball lens was already on).
# regulator_with_fb_and_indicator was in it from SR-3166, (0, 9) -> (0, 3), until #366
# turned its LED round: (0, 9) -> (1, 3) is no gain. tps7h4012 left the set with
# SR-3535 (its lone pose reads worse in the eyeball lens too) and is back since #642
# (#760): (1, 21) -> (1, 19) there, no gain in the selector frame. The set is
# DERIVED from the rows (`test_ledger_names_every_row_where_the_lenses_disagree`).
LENSES_DISAGREE = {"lmr33630", "tps7h4012"}

# SR-2841 — what `GuardPolicy.lethal_shipped_hold` reads, for the row it was
# declared on: (lethal, HARD) of the sheets `{}` and `{fb_divider}` SHIP, as
# (selector ruler, ink lens), each (off, on). The candidate frame builds with
# `glyph_pierce_refine` OFF and reads lmr33630 (0,4) -> (0,2).
#
# Until SR-2857 the `{fb_divider}` sheet shipped (1,3) / (2,4): the default-on
# refine re-faced two GND glyphs on the posed column, that cleared a HARD, and
# the crossing-trunk -> label conversion that runs next (L3, gated on no tier
# rising) then refused to convert BOOT's trunk (HARD 1 -> 2 where it had read
# 2 -> 2), so the trunk shipped across a foreign wire: an
# `inter_net_wire_crossing` the selector's OWN ruler prices, plus a reader-only
# `unnamed_wire_over_power_glyph` under ink. The refine's gate now also holds
# crossings and `power_glyph_on_label` on the sheet as it ships, L3 included,
# so it keeps one of the two re-faces and the sheet is LETHAL-free in both
# lenses. The hold stays declared as the backstop and no longer decides a row.
SHIPPED = {
    # SR-3138: `{fb_divider}` ships (0,0) / (0,2); was (0,3) / (0,4).
    # SR-3383: the `{}` sheet's ink lens (0,6) -> (0,8), two `wire_through_lead`s.
    "lmr33630": (((0, 1), (0, 0)), ((0, 8), (0, 2))),
}

# Multi-channel PMICs (>1 recognized divider). Posing each channel independently
# regresses them hard (adp5052 measured (0,2,11,36) -> (4,5,17,67), +4 LETHAL),
# so detect() flags them multi_channel and emit() declines — congruent per-channel
# posing is SR-402 (multi_channel_repeat). Mirrors compensation_network's guard.
MULTI_CHANNEL = ("adp5052", "tps65263", "tps59124")

# What the REAL selection asks of the lever. The rows above judge it alone
# against `{}` — a pair no fold on these fixtures ever weighs: the fold consults
# the lever at rank 16, against whatever ranks 1-15 composed, once per seed the
# absolute-floor rescue re-folds from. Recorded for the fixtures whose selection
# is cheap enough to re-run here (0.2-4 min; tps61088 measured 16 min and
# tps7h4012 more, and `test_sch_gd_registry` owns their picks). Each value:
# (the distinct questions asked, in first-asked order; whether the registry's
# returned combo carries the lever).
_E = L.FoldEvent
FOLD = {
    # lmr33630's selector-frame row above is never weighed by the fold: the
    # composed pick is already (0, 0) when rank 16 is reached, so the trigger
    # declines (which is why SR-2841's hold moved no pick).
    "lmr33630": ((
        _E(L.NO_TRIGGER, ("connection_aware_orient", "pin_anchor"), (0, 0), None),
    ), False),
    # #129: asked now, and picked. With annotation_over_annotation HARD the
    # composed pick at rank 16 is no longer (0, 0): the {decap_anchor,
    # pin_anchor} seed accepts (0,1) -> (0,0) and the returned combo carries
    # the lever (blind-judged for the new sheet).
    "lt8640": ((
        _E(L.ACCEPT, ("decap_anchor", "pin_anchor"), (0, 1), (0, 0)),
        # #760: `on` (0,2) -> (0,1) with #642's seats past the pin-name strip.
        _E(L.NO_GAIN, ("connection_aware_orient", "pin_anchor"), (0, 1), (0, 1)),
    ), True),
    "lt8640s": ((
        _E(L.NO_TRIGGER, ("pin_anchor", "port_labels"), (0, 0), None),
    ), False),
    "regulator_with_fb_and_indicator": ((
        _E(L.NO_TRIGGER, ("decap_anchor", "lane_arbiter", "pin_anchor"),
           (0, 0), None),
    ), False),
    # SR-3369: the `{decap_anchor, pin_anchor}` seed's event GUARD -> ACCEPT.
    # (1,0)->(0,0) was declined on candidate-frame overlay alone (2 -> 4; final
    # frame 0 -> 0), so the lever's own accept now ships the combo SR-2035 used
    # to recover from the declined candidates. The other seed's GUARD stays:
    # HARD rises there too, and the lens re-judges only a sole-overlay decline.
    # SR-3535: the fold now asks seven questions, five of them on seeds that
    # carry `port_labels`, and the `{decap_anchor, pin_anchor, port_labels}`
    # seed ACCEPTs (1,1) -> (0,1).
    # The `{decap_anchor, pin_anchor}` ACCEPT that ships the lever stands.
    "tps56a37": ((
        _E(L.NO_TRIGGER, ("decap_anchor", "port_labels"), (0, 0), None),
        _E(L.GUARD, ("port_labels",), (3, 2), (1, 1)),
        _E(L.GUARD, ("align_decaps", "port_labels"), (3, 2), (1, 1)),
        _E(L.GUARD, ("joint_power_annotation", "port_labels"), (3, 2), (1, 1)),
        _E(L.GUARD, ("connection_aware_orient", "port_labels"), (2, 0), (1, 1)),
        _E(L.ACCEPT, ("decap_anchor", "pin_anchor", "port_labels"), (1, 1), (0, 1)),
        _E(L.ACCEPT, ("decap_anchor", "pin_anchor"), (1, 0), (0, 0)),
    ), True),
    # Never asked past the trigger, not in the registry's combo, and it SHIPS
    # the lever: the SR-599 rescue rung adds it after selection.
    "tps61235": ((
        _E(L.NO_TRIGGER, ("pin_anchor",), (0, 0), None),
    ), False),
}


def test_ledger_covers_every_single_channel_carrier():
    assert sorted(LEDGER) == sorted(set(EXPECTED) - set(MULTI_CHANNEL))
    assert set(FOLD) <= set(LEDGER)


def test_ledger_names_every_row_where_the_lenses_disagree():
    """Static: the disagreement set is derived from the rows, so a re-record
    that flips a side cannot land without this named set moving with it."""
    assert {fx for fx, row in LEDGER.items() if L.lenses_disagree(row)} \
        == LENSES_DISAGREE


def test_ledger_verdicts_are_the_shape_the_registry_declares():
    """Static cross-check of each recorded verdict against its recorded pair:
    the trigger needs a residual (lethal, HARD) on the chosen build and the
    Improvement is a strict (lethal, HARD) drop."""
    for fx, row in LEDGER.items():
        off, on = row.selector
        assert (row.verdict == L.NO_TRIGGER) == (off == (0, 0)), fx
        if row.verdict != L.NO_TRIGGER:
            assert (row.verdict in (L.ACCEPT, L.GUARD)) == (on < off), fx


def test_ledger_ships_column_is_the_recorded_combo():
    assert {fx: bool(L.shipped_combo(fx).get("fb_divider")) for fx in LEDGER} \
        == {fx: row.ships for fx, row in LEDGER.items()}


@pytest.mark.slow
@pytest.mark.parametrize("fx", sorted(LEDGER))
def test_lever_verdict_in_the_selector_frame(fx):
    """THE GATE: the registry's own `Lever`, on the selector's own frame."""
    got = L.selector_frame(fx, "fb_divider")
    assert got == (LEDGER[fx].selector, LEDGER[fx].verdict), (
        f"{fx}: selector frame now reads {got}, recorded "
        f"{(LEDGER[fx].selector, LEDGER[fx].verdict)} — see 'How to read a red "
        "row' above LEDGER")


@pytest.mark.slow
@pytest.mark.parametrize("fx", sorted(LEDGER))
def test_lever_in_the_eyeball_lens(fx):
    """The second opinion. Never the gate: the registry does not read this lens."""
    got = L.eyeball_lens(fx, "fb_divider")
    assert got == LEDGER[fx].eyeball, (
        f"{fx}: eyeball lens now reads {got}, recorded {LEDGER[fx].eyeball} — a "
        "reporter or a late emit actor moved; name the kind, re-record, and "
        "re-derive LENSES_DISAGREE. The verdict does not depend on this lens.")


@pytest.mark.slow
@pytest.mark.parametrize("fx", sorted(SHIPPED))
def test_posed_sheet_ships_lethal_free_and_the_hold_is_a_backstop(fx, monkeypatch):
    """SR-2857: the pose's shipped sheet carries no LETHAL in either lens, so the
    SR-2841 hold has nothing to decline — and the hold is still wired: the same
    candidate is declined the moment the shipped sheet is reported to carry more
    LETHALs than the incumbent's.

    SR-3138: lmr33630's lone-lever verdict is GUARD now (another guard dimension
    declines it), so "the lever ACCEPTS" is asserted only where the row says
    ACCEPT. No `SHIPPED` row does today (lt8640's does since SR-3369, but it is
    not a `SHIPPED` row); the hold's own decline is still held by the unit
    tests below, and by this test again the day a `SHIPPED` row accepts."""
    from kicad_mcp.authoring.sch_gd import ship_guard
    lever, ctx = L.registry_lever("fb_divider"), L._ctx(fx)
    assert lever.guard.lethal_shipped_hold
    shipped = L.shipped_lens(fx, "fb_divider")
    assert shipped == SHIPPED[fx]
    assert [lens[1][0] for lens in shipped] == [0, 0], shipped
    off, on = L._candidate(fx, ()), L._candidate(fx, ("fb_divider",))
    assert ship_guard.shipped_lethal_holds(ctx.spec, on[0], off[0])
    assert lever.accept(ctx, on, off) == (LEDGER[fx].verdict == L.ACCEPT)
    monkeypatch.setattr(ship_guard, "shipped_lethal_holds", lambda *a: False)
    assert not lever.accept(ctx, on, off)


def test_shipped_lethal_hold_keeps_the_pick_when_a_side_is_unmeasurable(monkeypatch):
    """A veto must not fire on a harness error (the SR-770 floor's posture)."""
    from kicad_mcp.authoring.sch_gd import ship_guard
    lex = {(): (0, 1, 0, 0), (("fb_divider", True),): (1, 0, 0, 0)}
    monkeypatch.setattr(ship_guard, "shipped_diag_lex",
                        lambda spec, combo: lex.get(tuple(sorted(combo.items()))))
    assert not ship_guard.shipped_lethal_holds({}, {"fb_divider": True}, {})
    assert ship_guard.shipped_lethal_holds({}, {}, {"fb_divider": True})
    assert ship_guard.shipped_lethal_holds({}, {"fb_divider": True}, {"x": True})
    assert ship_guard.shipped_lethal_holds({}, {"x": True}, {})


@pytest.mark.slow
@pytest.mark.parametrize("fx", sorted(FOLD))
def test_what_the_real_fold_asks_of_the_lever(fx):
    """`select_lever_combo_registry` itself, with the lever swapped for a
    recording proxy — the questions it was asked, and whether it was picked.

    tps56a37 and tps61235 cite vendor symbols the public repository leaves out
    (SR-3571); without them every build fails and the fold, which treats a
    failed build as "no candidate", asks nothing — so the test skips there."""
    _withheld_data.require_spec(golden.load_spec(fx))
    events, combo = L.fold_events(fx, "fb_divider")
    assert (events, bool(combo.get("fb_divider"))) == FOLD[fx], (
        f"{fx}: the fold now asks {events} and returns {sorted(combo)}")


def _emit_text(fx, **combo):
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    res = _run_once(golden.load_spec(fx), **combo)
    return serialize(res.geometry, res.parts, res.catalog, **golden.SERIALIZE_KW)


@pytest.mark.slow
@pytest.mark.parametrize("fx", MULTI_CHANNEL)
def test_multi_channel_declines_byte_identical(fx):
    """A multi-channel carrier must emit byte-identically with the lever on:
    the pose declines rather than pose N columns that each look locally fine and
    collectively regress. Deferred to SR-402."""
    assert len(_prim().detect(_ctx(fx))) > 1, f"{fx}: expected >1 divider"
    assert _emit_text(fx, fb_divider=True) == _emit_text(fx), (
        f"{fx}: fb_divider changed a multi-channel emit — it must decline")


# The carriers on which the pose's OWN job is asserted: the two the old ledger
# accepted plus tps56a37, which ships the lever (SR-1594).
FLOATERS_CLEARED = ("lt8640", "tps56a37", "tps7h4012")


@pytest.mark.slow
def test_divider_as_floaters_cleared_where_the_pose_is_used():
    """The pose exists to eliminate `divider_as_floaters`; on these single-channel
    carriers it goes to 0. (Multi-channel carriers keep their default count —
    they decline; see the byte-identity test above.)"""
    measured = {fx: L.eyeball_kind_count(fx, "divider_as_floaters", "fb_divider")
                for fx in FLOATERS_CLEARED}
    assert all(v == 0 for v in measured.values()), (
        f"divider_as_floaters not cleared by the pose: {measured}")
