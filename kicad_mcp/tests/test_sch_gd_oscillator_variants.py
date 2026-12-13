"""SR-395 oscillator variants — series damping-R traversal + the 32 kHz LSE tag.

The damping R breaks the old recognizer's assumption that the crystal's node
connects DIRECTLY to the MCU osc pin; ``_leg_through_r`` traverses exactly one
series R (and nothing looser). These tests pin: the traversal + leg-swap, the
strict declines, the canonical in-line emit (CANONICAL frame only — ROTATED
declines to generic, measured better than a squeezed drawing), the LSE tag
from pin NAMES via the SR-385 normalizer, and byte-stable legacy behavior on
``crystal_load_caps`` / ``crystal_rotated``.

``crystal_damping_r`` is a NAMED lethal-floor carrier (SR-104 osc-corridor
debt) — its ratchet lives in test_sch_gd_corpus_lethal_floor.py; here we pin
the measured bound so it can't silently worsen.
"""
from __future__ import annotations

import copy
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden

DAMP, LSE = "crystal_damping_r", "crystal_lse_32k"


def _circuit_cat(spec):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd._util import _catalog_for
    circuit = parse_spec(spec, strict=False)
    return circuit, _catalog_for(circuit, spec.get("_lib_symbols", {}))


def _detect(spec):
    from kicad_mcp.authoring.sch.oscillator_template import detect_oscillator_motifs
    return detect_oscillator_motifs(*_circuit_cat(spec))


@pytest.mark.parametrize("fx", [DAMP, LSE])
def test_fixture_present(fx):
    assert (golden.CORPUS / fx / "spec.json").exists()


# ---------------------------------------------------------------------------
# damping-R detection
# ---------------------------------------------------------------------------

def test_damping_r_traversal():
    (m,) = _detect(golden.load_spec(DAMP))
    assert m.damp_r_ref == "R1"
    assert m.damp_chip_net == "XTAL2"          # chip-side net
    assert m.xtal_out_net == "XTAL2_Y"         # crystal-side net
    assert m.xtal_out_pin == "6"
    assert (m.xtal_in_net, m.xtal_in_pin) == ("XTAL1", "5")
    assert m.lse is False


def test_damping_r_on_swapped_leg():
    """When the series R sits in the crystal's FIRST-listed net, the legs swap
    so the R leg is always XTAL_OUT."""
    spec = copy.deepcopy(golden.load_spec(DAMP))
    for n in spec["nets"]:
        if n["name"] == "XTAL1":
            n["nodes"] = [["U1", "5"], ["Y1", "2"], ["Cl1", "1"]]
        if n["name"] == "XTAL2":
            pass
        if n["name"] == "XTAL2_Y":
            n["nodes"] = [["R1", "2"], ["Y1", "1"], ["Cl2", "1"]]
    (m,) = _detect(spec)
    assert m.damp_r_ref == "R1"
    assert m.xtal_out_net == "XTAL2_Y"
    assert m.xtal_in_net == "XTAL1"
    # crystal pads swapped with the legs: pad 1 is now on the OUT side.
    assert (m.crystal_in_pad, m.crystal_out_pad) == ("2", "1")


def test_declines_two_series_rs():
    spec = copy.deepcopy(golden.load_spec(DAMP))
    spec["parts"].append({
        "ref": "R2", "value": "1k", "symbol": "Device:R",
        "footprint": "Resistor_SMD:R_0402_1005Metric", "subsystem": "mcu_osc",
        "sheet": "main", "at_mm": [118.0, 92.0], "purpose": "second series R"})
    for n in spec["nets"]:
        if n["name"] == "XTAL2_Y":
            n["nodes"].append(["R2", "1"])
    spec["nets"].append({"name": "XTAL2_B", "nodes": [["R2", "2"]]})
    assert _detect(spec) == []


def test_declines_r_into_non_chip():
    """The R's far net must carry the >=3-pin chip — an R to a test point or
    rail is not a damping resistor."""
    spec = copy.deepcopy(golden.load_spec(DAMP))
    for n in spec["nets"]:
        if n["name"] == "XTAL2":
            n["nodes"] = [["R1", "1"]]   # chip no longer behind the R
    assert _detect(spec) == []


def test_legacy_fixtures_detect_unchanged():
    for fx in ("crystal_load_caps", "crystal_rotated"):
        (m,) = _detect(golden.load_spec(fx))
        assert m.damp_r_ref is None and m.damp_chip_net is None
        assert m.lse is False
        assert (m.xtal_in_net, m.xtal_out_net) == ("XTAL1", "XTAL2")


# ---------------------------------------------------------------------------
# damping-R emission
# ---------------------------------------------------------------------------

def _emit(spec):
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch.oscillator_template import emit_oscillator
    circuit, cat = _circuit_cat(spec)
    parts = {p.ref: p for p in circuit.parts}
    (m,) = _detect(spec)

    def pw(ref, pad):
        try:
            return pin_world_position(parts[ref], pad, cat)
        except Exception:
            return None

    em = emit_oscillator(m, parts[m.chip_ref], cat, pw,
                         lambda r: parts[r].symbol if r in parts else None)
    return m, em


def test_emit_places_r_inline_and_owns_all_three_nets():
    m, em = _emit(golden.load_spec(DAMP))
    assert em is not None
    assert "R1" in em.positions
    assert em.handled_nets == {"XTAL1", "XTAL2", "XTAL2_Y"}
    # The R replaces the leg's straight run: its two pad targets are 7.62 mm
    # apart on the XTAL_OUT row, so its center sits on that row too.
    (rxy, rrot) = em.positions["R1"]
    (yxy, yrot) = em.positions[m.crystal_ref]
    assert abs(rxy[1] - (yxy[1] + 3.81)) < 0.01 or abs(rxy[0] - (yxy[0] + 3.81)) < 0.01


def test_emit_declines_rotated_frame_with_damping():
    """A top/bottom-edge osc pin pair (ROTATED frame) has no 7.62 mm straight
    run for the R — emit returns None and the motif falls back to generic
    (measured better than a squeezed drawing; see module docstring)."""
    from kicad_mcp.authoring.sch.oscillator_template import _ROTATED  # noqa: F401
    spec = copy.deepcopy(golden.load_spec("crystal_rotated"))
    # Insert a series R into XTAL2: U1.6 -> R -> Y1.2/Cl2.
    spec["parts"].append({
        "ref": "R1", "value": "1k", "symbol": "Device:R",
        "footprint": "Resistor_SMD:R_0402_1005Metric", "subsystem": "mcu_osc",
        "sheet": "main", "at_mm": [118.0, 92.0], "purpose": "damping R"})
    for n in spec["nets"]:
        if n["name"] == "XTAL2":
            n["nodes"] = [["U1", "6"], ["R1", "1"]]
    spec["nets"].append(
        {"name": "XTAL2_Y", "nodes": [["R1", "2"], ["Y1", "2"], ["Cl2", "1"]]})
    m, em = _emit(spec)
    assert m.damp_r_ref == "R1"
    assert em is None


def test_wrapper_member_refs_include_damping_r():
    from kicad_mcp.authoring.sch.geometry import pin_world_position
    from kicad_mcp.authoring.sch_gd.layer2_templates.oscillator import OscillatorPrimitive
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext

    spec = golden.load_spec(DAMP)
    circuit, cat = _circuit_cat(spec)
    parts = {p.ref: p for p in circuit.parts}
    ctx = TemplateContext(
        circuit=circuit, catalog=cat, part_at=parts,
        pin_world=lambda r, pd: pin_world_position(parts[r], pd, cat),
        symbol_of=lambda r: parts[r].symbol if r in parts else None)
    (match,) = OscillatorPrimitive().detect(ctx)
    assert "R1" in match.member_refs


# ---------------------------------------------------------------------------
# LSE tag
# ---------------------------------------------------------------------------

def test_lse_tag_from_pin_names():
    (m,) = _detect(golden.load_spec(LSE))
    assert m.lse is True
    assert m.damp_r_ref is None


def test_lse_requires_both_pins_named_32k():
    """Placeholder symbols (numeric names) never tag — and one 32k name alone
    isn't a pair. DON'T-FIRE posture on missing names."""
    from kicad_mcp.authoring.sch.oscillator_template import _is_lse_pin_pair
    spec = golden.load_spec(LSE)
    circuit, cat = _circuit_cat(spec)
    parts = {p.ref: p for p in circuit.parts}
    assert _is_lse_pin_pair(parts["U1"], "3", "4", cat) is True
    assert _is_lse_pin_pair(parts["U1"], "3", "5", cat) is False   # PA0 side
    assert _is_lse_pin_pair(None, "3", "4", cat) is False


# ---------------------------------------------------------------------------
# emitted-artifact bounds
# ---------------------------------------------------------------------------

def _diagnosed(fx):
    """``(lex, [(tier, kind) …])`` for the lethal/HARD findings of ``fx``'s
    auto-selected emit, scored in the EYEBALL/diagnose lens."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    spec = golden.load_spec(fx)
    res = run_on_spec(spec)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "c.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog,
                               **golden.SERIALIZE_KW))
        d = diagnose(p, parse_spec(spec, strict=False))
    return tuple(d["lex"]), sorted(
        v["kind"] for v in d["violations"] if v["tier"] in ("lethal", "hard"))


def _serialized_lex(fx):
    return _diagnosed(fx)[0]


# SR-1813 (2026-10-06) — THE OSCILLATOR TEMPLATE'S CAPTION DEBT, NAMED.
#
# Both fixtures below are posed by the oscillator template, and both carry a
# caption defect the template owns. They used to score lethal/HARD-clean only
# because the scorer priced a body × caption overlap on the two KEEPOUT BOXES;
# SR-1813 prices it on the band the caption's glyphs actually ink, and these are
# the corpus's worst such defect:
#
#   `[Reference] Cl1` × `Device:C` — the capacitor's two 0.508 mm plates run
#   through the bottom of "Cl1" and amputate the tails of the `l` and the `1`.
#   Read at 2400 dpi, `Cl1` / `C11` / `Cll` are indistinguishable. SR-1802's
#   `kicad-cli sch export svg` oracle measures 0.10154 mm² of real shared ink
#   (design/data/sch_gd_1802/nearmiss_body_x_caption.csv) where the area gate
#   saw 0.4458 mm² of box and demoted it for being 0.054 under 0.5 mm².
#
# NOT placement work. SR-1781 ran a caption-collision pass over all 101 shipped
# poses and detects AND declines this one precisely: `Cl1` and `Y1` are inside
# the oscillator template's FROZEN set (SR-951) and the need is 1.88 mm in x,
# well under one grid step. The template moves `Cl1` 13 mm and rotates it
# 0 → 270, so the pose that puts the plates through the glyphs is the
# template's. The fix is tracked in **SR-1947** (PR SR-1952), which does render
# `Cl1` readable and takes crystal_lse_32k to zero scored defects — but ships
# default OFF, because it costs +0.19 % honest area on another fixture. So the
# defect is correctly NAMED and its repair exists but is not enabled.
#
# These are EXEMPTIONS, not a relaxed bound: each test still asserts zero
# lethal and that the HARD set is EXACTLY the named kinds below. A new HARD of
# any other kind, or a second instance, still fails. Deleting an entry here
# restores the original "is clean" assertion verbatim — which is what should
# happen when SR-1947 is enabled.
_LSE_KNOWN_HARD = ["annotation_over_foreign_body"]
_DAMP_KNOWN_HARD = ["annotation_over_foreign_body", "annotation_stack_illegible"]

def test_lse_fixture_is_clean():
    """Clean apart from the ONE named template-owned caption HARD above."""
    lex, hard_kinds = _diagnosed(LSE)
    assert lex[0] == 0, f"LSE fixture grew a LETHAL: {lex}"
    assert hard_kinds == _LSE_KNOWN_HARD, (
        f"LSE fixture's lethal/HARD set moved: {hard_kinds} != {_LSE_KNOWN_HARD} "
        f"(lex {lex}). Delete the exemption when SR-1947 clears the Cl1 graze; "
        f"anything else here is a regression.")


def test_damping_fixture_ratchet():
    """crystal_damping_r is a NAMED lethal-floor carrier (SR-104 corridor debt).
    Pin the measured bound so the debt can't grow silently while the carrier
    entry exists. Measured 2026-07-21: (0,3,1,1); canonical emit beats generic
    ((1,3,1,4)) which is why it ships at all.

    SR-1813 (2026-10-06): the ≤3 HARD ceiling had gone STALE — the fixture had
    reached (0,0,1,1) on main and nobody ratcheted it down, so the gate was
    passing with three HARDs of slack and would not have reported a rise.
    Replaced by the exact-kind-set assertion, which has no slack at all: the
    two HARDs are the named template-owned caption pair above (the `Cl1` graze
    and `1k` printed over `12MHz`, 1.46 mm² of glyph band — the `1` lands
    inside the `H` and the `k` inside the `z`, so "1k" is simply gone)."""
    lex, hard_kinds = _diagnosed(DAMP)
    assert lex[0] == 0, f"damping fixture grew a LETHAL: {lex}"
    assert hard_kinds == _DAMP_KNOWN_HARD, (
        f"damping fixture's lethal/HARD set moved: {hard_kinds} != "
        f"{_DAMP_KNOWN_HARD} (lex {lex})")
