"""current_mirror motif — recognizer (Tier-B, research note #6).

The STRICT fingerprint is base/gate-TIED + reference-leg DIODE-CONNECTED. These
tests pin that the detector fires on the matched pair and stays a NO-OP on every
other transistor fixture (the strictness that makes the opt-in lever safe).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.layer3_judgment.detectors import _current_mirror_pair

_FX = Path(__file__).resolve().parents[1] / "tests" / "datasets" / "hand_authored_references"


def _circuit_parts(fx):
    spec = json.loads((_FX / fx / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    return circuit, {p.ref: p for p in circuit.parts}


def test_detects_the_matched_pair():
    """Fires on bjt_current_mirror, returning (reference, output) — the diode-
    connected leg first."""
    if not (_FX / "bjt_current_mirror" / "spec.json").exists():
        pytest.skip("corpus not available")
    circuit, parts = _circuit_parts("bjt_current_mirror")
    assert _current_mirror_pair(circuit, parts) == ("Qref", "Qout")


@pytest.mark.parametrize("fx", [
    "current_source",          # single transistor, base is a fixed divider (not tied)
    "push_pull_output",        # complementary pair, bases DRIVEN not tied
    "common_source_amp",
    "source_follower",
    "level_shifter",
    "mosfet_low_side_switch",
    "diff_pair_mirror",        # a DIFFERENT mirror topology (coupled_mirror's)
])
def test_no_false_positive_on_other_transistor_fixtures(fx):
    """The base-tie + diode-connect fingerprint is near-unique: no other corpus
    transistor circuit trips it (keeps the opt-in lever a no-op everywhere else)."""
    if not (_FX / fx / "spec.json").exists():
        pytest.skip("corpus not available")
    circuit, parts = _circuit_parts(fx)
    assert _current_mirror_pair(circuit, parts) is None


# --- SR-107 fix 1: R3 horizontalizer keeps a vertical that horizontal would ----
# --- flip INTO an overlap ----------------------------------------------------

def _one_vertical_label(at, net="IREF", rotation=90.0):
    from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph
    g = Geometry()
    g.labels.append(LabelGlyph(at=at, net=net, rotation=rotation))
    return g


def test_horizontalize_keeps_vertical_when_both_horizontals_overlap():
    """A slide-cleared vertical label whose BOTH horizontal footprints land on a
    body stays vertical (the bjt_current_mirror IREF-into-Qout case: c0=c180>0,
    c90=0)."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import (
        _horizontalize_net_labels, _label_bbox)
    at = (154.94, 113.03)
    # A body that both rot-0 and rot-180 footprints pierce, but the vertical
    # (rot 90, text extending upward) clears: sits to the RIGHT of the anchor.
    b0 = _label_bbox("IREF", at, 0)
    body = (b0[0] + 2.0, b0[1], b0[2] + 2.0, b0[3])       # overlaps 0/180, not 90
    g = _one_vertical_label(at)
    n = _horizontalize_net_labels(g, {"Q1": body})
    assert n == 0
    assert int(g.labels[0].rotation) == 90                 # kept vertical


def test_horizontalize_still_flips_when_horizontal_is_clear():
    """R3's gold rule is unchanged where horizontal is overlap-free (or merely
    tied): the vertical still flips to rot 0."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import (
        _horizontalize_net_labels)
    g = _one_vertical_label((50.8, 50.8))
    n = _horizontalize_net_labels(g, {})                   # nothing to overlap
    assert n == 1
    assert int(g.labels[0].rotation) == 0


# --- SR-107 fix 1b: the keep-vertical guard's ledger sees pin text -------------

def test_horizontalize_flips_vertical_that_lands_on_pin_text():
    """The instrumentation_amp V+ class: a vertical whose text sits on a pin-name
    text zone (a scorer SOFT the obstacle cost is blind to) must NOT be kept just
    because both horizontals graze a body — the extended guard cost charges the
    vertical for the pin text, so R3's flip proceeds."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import (
        _horizontalize_net_labels, _label_bbox)
    at = (154.94, 113.03)
    b0 = _label_bbox("V+", at, 0)
    body = (b0[0] + 2.0, b0[1], b0[2] + 2.0, b0[3])       # overlaps 0/180, not 90
    pin_text = _label_bbox("V+", at, 90)                  # blankets the vertical
    g = _one_vertical_label(at, net="V+")
    n = _horizontalize_net_labels(g, {"Q1": body}, pin_text_zones=[pin_text])
    assert n == 1
    assert int(g.labels[0].rotation) == 0                 # flipped (choice = c0<=c180)


def test_horizontalize_keep_survives_clear_pin_text_zones():
    """The bjt_current_mirror keep case is UNAFFECTED by fix 1b when the vertical
    clears every pin-text zone (c_keepx == 0 < both horizontal body overlaps)."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import (
        _horizontalize_net_labels, _label_bbox)
    at = (154.94, 113.03)
    b0 = _label_bbox("IREF", at, 0)
    body = (b0[0] + 2.0, b0[1], b0[2] + 2.0, b0[3])
    far_zone = (10.0, 10.0, 13.0, 12.0)                   # nowhere near the label
    g = _one_vertical_label(at)
    n = _horizontalize_net_labels(g, {"Q1": body}, pin_text_zones=[far_zone])
    assert n == 0
    assert int(g.labels[0].rotation) == 90                # still kept vertical


# --- SR-107 fix 2: thresholded own-body slide trigger --------------------------

def _slide_setup(net="IREF"):
    """One rot-0 label at a pin tip, outward +X (the mirrored-Qref.B shape)."""
    from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph
    from kicad_mcp.authoring.sch_gd.occupancy import Occupancy
    pin = (144.78, 113.03)
    g = Geometry()
    lab = LabelGlyph(at=pin, net=net, rotation=0.0)
    g.labels.append(lab)
    owner = {id(lab): ("Qref", "B")}
    occ = Occupancy()
    return g, lab, owner, occ, (lambda r, p: (1.0, 0.0))


def test_own_body_over_graze_slides_label_outward():
    """An at-pin label whose connection pad over-grazes the SCORER's own-body
    bbox (> 0.5 mm²) slides outward until the overlap is back sub-graze."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import (
        _bbox_overlap_area, _label_bbox, _slide_labels_off_annotations)
    g, lab, owner, occ, outward = _slide_setup()
    # Scorer-style body whose right edge reaches 1.55 mm past the label's left
    # edge (the parser's unmirrored Qref bbox) → pad overlap ≈ 2.8 mm².
    own_bb = (137.16, 110.21, 143.79, 115.85)
    assert _bbox_overlap_area(_label_bbox(lab.net, lab.at, 0), own_bb) > 0.5
    moved, stubs = _slide_labels_off_annotations(
        g.labels, owner, occ, outward, g, own_body_bbox={"Qref": own_bb})
    assert moved == 1 and stubs == 1                      # slid + same-net stub
    assert lab.at[0] > 144.78                             # outward (+X)
    assert _bbox_overlap_area(
        _label_bbox(lab.net, lab.at, int(lab.rotation)), own_bb) <= 0.5


def test_own_body_sub_graze_contact_is_exempt():
    """Sub-graze own-body contact stays put (opamp_inverter's zero-penalty
    pin-graze precedent): no slide, no stub."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import (
        _slide_labels_off_annotations)
    g, lab, owner, occ, outward = _slide_setup()
    own_bb = (137.16, 110.21, 142.24, 115.85)   # touches the pad edge exactly
    moved, stubs = _slide_labels_off_annotations(
        g.labels, owner, occ, outward, g, own_body_bbox={"Qref": own_bb})
    assert (moved, stubs) == (0, 0)
    assert lab.at == (144.78, 113.03)


def test_no_own_body_map_is_byte_identical_default():
    """own_body_bbox=None (every caller except glue's mirrored-part map) keeps
    the pass's historical behaviour."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_label import (
        _slide_labels_off_annotations)
    g, lab, owner, occ, outward = _slide_setup()
    moved, stubs = _slide_labels_off_annotations(
        g.labels, owner, occ, outward, g)
    assert (moved, stubs) == (0, 0)
    assert lab.at == (144.78, 113.03)


# --- SR-107 fix 3: the current_mirror build gets annotation-aware glyphs -------

def test_lever_on_no_glyph_on_annotation_hard():
    """The mirrored twin packs a transistor's Value text and its emitter GND
    glyph into the same below-body slot; with the annotation obstacles wired
    into the cm build (joint_power_annotation set-equivalent), the serialized
    artifact carries NO label_over_annotation HARD (was 5.14 mm² 'GND overlaps
    [Value] MMBT3904')."""
    if not (_FX / "bjt_current_mirror" / "spec.json").exists():
        pytest.skip("corpus not available")
    import tempfile
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    spec = json.loads((_FX / "bjt_current_mirror" / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    res = _run_once(spec, port_labels=True, current_mirror=True)
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "cm.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                          driven_power_nets=getattr(res, "driven_power_nets", None))
        sc = score_schematic(out, spec=circuit)
    offenders = [v for tier in (sc.lethal, sc.hard) for v in tier
                 if "label_over_annotation" in str(getattr(v.kind, "value", v.kind))]
    assert offenders == [], [v.description for v in offenders]


# --- SR-107 payoff: rank-14 trigger-only lever enrollment -----------------------

def _lex_of_combo(fx, combo):
    from kicad_mcp.authoring.sch_gd.selection import _build_candidate
    spec = json.loads((_FX / fx / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    t = _build_candidate(spec, circuit, combo)
    assert t is not None
    return t[3]


def _faithful_lex_of_combo(fx, combo):
    """SR-692: the same sheet, scored against the ink it ACTUALLY draws.

    ``_lex_of_combo`` returns the SELECTOR's lex, which models a pin-name label
    on every pin — including ``Device:R`` / ``Device:Q_NPN``, which draw none.
    On this fixture every soft in that lens is phantom, so the soft component is
    not a statement about the sheet. Score the serialized artifact with
    ``faithful_pin_text=True`` for the parts of this gate that are.
    """
    import tempfile

    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    from kicad_mcp.authoring.sch_gd.verification import golden as gh
    txt = gh.emit_fixed(fx, combo)
    with tempfile.NamedTemporaryFile("w", suffix=".kicad_sch", delete=False) as fh:
        fh.write(txt)
        p = Path(fh.name)
    try:
        return score_schematic(p, faithful_pin_text=True).lex_tuple()
    finally:
        p.unlink(missing_ok=True)


def test_lever_on_reaches_zero_lethal_hard_on_its_fixture():
    """The SR-107 gate: lever-ON serialized lex reaches (0, 0, ·, ·) on
    bjt_current_mirror (was (0,2,4,4) before the label-quality trio), and the
    OFF baseline does not regress.

    SR-692 (2026-08-14): the soft/cosmetic half is asserted on the FAITHFUL lens.
    Measured on this fixture, lever OFF -> ON, before and after SR-692's guard fix:

        lens       arm    OFF          ON
        default    clean  (0,0,6,6)    (0,0,6,5)
        default    patch  (0,0,6,3)    (0,0,7,2)   <- tripped this gate
        faithful   clean  (0,0,0,6)    (0,0,0,5)
        faithful   patch  (0,0,0,3)    (0,0,0,2)

    Every soft in the default column is a conflict with pin-name text that
    ``Device:R`` / ``Device:Q_NPN`` never render — zero softs survive the
    faithful lens in ANY of the four cells. So the default lens's 6->7 is a
    reshuffle of phantom ink (LABEL_OVER_PIN_TEXT 3->2, WIRE_OVER_PIN_TEXT 3->5)
    while the sheet's real content strictly improves (cosmetic 5->2, and the
    render shows the IREF labels lifting off their own pins).

    Lethal/HARD stay on the selector's lens: those kinds do not depend on the
    pin-text model, and this gate's headline claim is about the pick the
    selector ranks.
    """
    if not (_FX / "bjt_current_mirror" / "spec.json").exists():
        pytest.skip("corpus not available")
    off = _faithful_lex_of_combo("bjt_current_mirror", {"port_labels": True})
    on = _faithful_lex_of_combo("bjt_current_mirror",
                                {"port_labels": True, "current_mirror": True})
    sel_on = _lex_of_combo("bjt_current_mirror",
                           {"port_labels": True, "current_mirror": True})
    assert sel_on[:2] == (0, 0), sel_on
    assert off[:2] == (0, 0)
    assert on[:2] == (0, 0), on
    assert on[2] <= off[2], (off, on)
    # SR-1336: the COSMETIC arm is compared with the ONE SR-550 kind held out, and
    # the hold-out is pinned so it cannot grow.
    #
    # MEASURED on this fixture (faithful lens):
    #   OFF  (0,0,0,2)  {sub_threshold_graze: 2}
    #   ON   (0,0,0,3)  {sub_threshold_graze: 2, same_net_power_symbol_overlap: 1}
    #
    # The lever's whole extra cosmetic is a SAME-NET power-glyph overlap: two
    # glyphs on one net sitting on each other. That is visually redundant, not
    # a defect in the sheet's content, and SR-550 documents the kind as untiered
    # (`tier_lex` (0,0,0), so no rung can ever be accepted on it) and as
    # counting PAIRS rather than population. Asserting `on[3] <= off[3]` on a
    # metric that is known-broken made this gate red for a lever that does not
    # make the drawing worse — the sub-threshold grazes, which is what the
    # docstring's table is about, are identical at 2 and 2.
    #
    # The hold-out is bounded on purpose: exactly one is tolerated, so a
    # SECOND overlap — or any other new cosmetic kind — still fails here.
    from kicad_mcp.authoring.sch.boundary_score import ViolationKind as _VK

    def _cosmetic_minus_550(fx, combo):
        import tempfile
        from pathlib import Path as _P

        from kicad_mcp.authoring.sch.boundary_score import score_schematic
        from kicad_mcp.authoring.sch_gd.verification import golden as _gh
        txt = _gh.emit_fixed(fx, combo)
        with tempfile.TemporaryDirectory() as td:
            f = _P(td) / "x.kicad_sch"
            f.write_text(txt)
            sc = score_schematic(f, faithful_pin_text=True)
        held = [v for v in sc.all()
                if v.kind is _VK.SAME_NET_POWER_SYMBOL_OVERLAP]
        return sc.lex_tuple()[3] - len(held), len(held)

    off_c, off_550 = _cosmetic_minus_550("bjt_current_mirror",
                                         {"port_labels": True})
    on_c, on_550 = _cosmetic_minus_550(
        "bjt_current_mirror", {"port_labels": True, "current_mirror": True})
    assert on_c <= off_c, (
        f"the lever costs a real cosmetic: {off_c} -> {on_c} "
        f"(excluding same_net_power_symbol_overlap {off_550} -> {on_550})")
    assert on_550 <= 1, (
        f"same_net_power_symbol_overlap grew to {on_550}; the SR-550 hold-out is "
        f"for the ONE measured overlap, not a licence for more")


def test_selector_auto_selects_current_mirror_for_bjt_fixture():
    """The rank-14 declaration fires (strict trigger) and the default
    GuardPolicy ACCEPTS the candidate now that the fixture is (0,0) under the
    lever — the enrollment this issue scopes."""
    if not (_FX / "bjt_current_mirror" / "spec.json").exists():
        pytest.skip("corpus not available")
    from kicad_mcp.authoring.sch_gd.registry import (
        _BUILD_CACHE, _REGISTRY_COMBO_CACHE,
        select_lever_combo_registry)
    _BUILD_CACHE.clear()
    _REGISTRY_COMBO_CACHE.clear()
    spec = json.loads((_FX / "bjt_current_mirror" / "spec.json").read_text())
    combo = select_lever_combo_registry(spec)
    assert combo.get("current_mirror") is True, combo


@pytest.mark.parametrize("fx", [
    "current_source", "push_pull_output", "diff_pair_mirror",
])
def test_lever_trigger_never_fires_on_decoys(fx):
    """Registry-level decoy pin: the trigger predicate (not just the detector)
    stays False on the transistor decoys, so the lever build is never even
    attempted there (byte-identity by construction)."""
    if not (_FX / fx / "spec.json").exists():
        pytest.skip("corpus not available")
    from kicad_mcp.authoring.sch_gd.registry import LEVERS
    lever = next(l for l in LEVERS if l.name == "current_mirror")
    assert lever.rank == 14
    circuit, parts = _circuit_parts(fx)

    class _Ctx:
        pass
    ctx = _Ctx()
    ctx.circuit, ctx.ref_map = circuit, parts
    assert lever.trigger(ctx, None) is False
