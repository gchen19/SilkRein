"""Phase 17 T5a on a REAL part — the TPS61235 AGND/PGND ground split.

The shipped T5a split/slot levers were proven on SYNTHETIC fixtures (a generic
SOIC-8 regulator stand-in, ``phase17_slot_ground``). This proves the single-IC slot
on the **genuine TPS61235PRWLR** (real ``RWL0009A`` 2.5×2.5 mm VQFN-HR footprint +
real pinout, both generated from the datasheet by ``tests/_tps61235_assets.py``,
#445), end-to-end through the production ``build_project`` /
datasheet-recipe path, via the bundled ``tps61235_split`` library recipe.

The datasheet (SLVSCK4A §11) calls for separate analog (AGND, pin 5) and power
(PGND, pin 1) grounds joined at a single point. On a 2.5 mm package the two pins are
~2 mm apart on one GND net, so the two-region ``shape="split"`` refuses (overlapping
bboxes) — this is the ``shape="slot"`` single-IC case (a notched/severed plane with a
tie neck). The slot isolates the analog domain — the AGND pad + the CC compensation
network's grounds — from the power return, leaving them joined only at the tie / star.

⚠ **Single-ground-plane (2-layer) demonstration, by design.** A slot on F.Cu only
steers current when the slotted plane is the *sole* GND return. The main
``tps61235.json`` recipe is a 4-layer PDN stack (solid PGND planes on In1+B.Cu) — a
solid inner plane would bypass an F.Cu slot once stitch-vias route, so the split and
the multi-layer plane stack are mutually-exclusive grounding strategies. This recipe /
test uses the split strategy: GND poured as ONE slotted F.Cu plane. See the
``tps61235_split.json`` ``_comment`` and ``design/phase17_session6_findings.md``.

Aggressor = U1.1 (PGND, the boost di/dt return); victim = U1.5 (AGND, the quiet analog
ground); reference / star = the tie pad C2.2 (a VOUT output-bulk-cap ground). Lower DC
transfer impedance Z_t (``grade_ground_coupling``) = less power-return current coupled
into the analog reference = the win the DC-spreading / continuity graders score WORSE
(which is why T5a needed *this* metric).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe, compile_recipes, library_recipe, library_recipes)
from kicad_mcp.authoring.recipes.coupling_grader import (
    compare_coupling, grade_ground_coupling)
from kicad_mcp.cli import KiCadCli

# Real RWL0009A footprint registration + real TPS61235PRWLR symbol — reused from
# the shipped T2 (SW inner-layer) test, so this test grades the genuine part too.
from .test_sw_inner_layer import LIB_SYMBOLS, _register
from tests.conftest import seeded_footprints


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    """Restore the RWL0009A catalog entry ``_register()`` seeds once this
    module is done, so it cannot leak into later tests in the same worker
    (#445: it moved the switcher keep-out corpus hash)."""
    with seeded_footprints("RWL0009A"):
        yield


_AGG = ("U1", "1")     # PGND — the boost power-return (di/dt aggressor)
_VIC = ("U1", "5")     # AGND — the quiet analog ground (victim)
_REF = ("C2", "2")     # the tie / star ground (a VOUT output-bulk-cap ground)


def _spec() -> dict:
    """The TPS61235 boost hot-loop sub-circuit on the real part, **2-layer** so the
    single slotted F.Cu GND pour is the sole GND return (no inner plane to bypass it).
    Identical wiring to the T2 spec; CC = the R1/C5 compensation network (the analog
    domain the slot isolates)."""
    return {
        "board": {"layers": 2, "fab_profile": "jlcpcb_2layer"},
        "parts": [
            {"ref": "U1", "value": "TPS61235PRWLR", "footprint": "RWL0009A"},
            {"ref": "L1", "value": "2.2uH", "footprint": "1206"},
            {"ref": "C1", "value": "10uF", "footprint": "0603"},
            {"ref": "C2", "value": "22uF", "footprint": "0805"},
            {"ref": "C3", "value": "22uF", "footprint": "0805"},
            {"ref": "C4", "value": "22uF", "footprint": "0805"},
            {"ref": "R1", "value": "100k", "footprint": "0402"},
            {"ref": "C5", "value": "100pF", "footprint": "0402"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["U1", "3"], ["U1", "7"], ["C1", "1"], ["L1", "1"]]},
            {"name": "SW", "nodes": [["U1", "2"], ["L1", "2"]]},
            {"name": "VOUT", "nodes": [["U1", "9"], ["U1", "6"],
                                       ["C2", "1"], ["C3", "1"], ["C4", "1"]]},
            {"name": "CC", "nodes": [["U1", "4"], ["R1", "1"], ["C5", "1"]]},
            {"name": "GND", "nodes": [["U1", "1"], ["U1", "5"], ["C1", "2"], ["C2", "2"],
                                      ["C3", "2"], ["C4", "2"], ["R1", "2"], ["C5", "2"]]},
        ],
    }


def _solid_recipe():
    """The fair baseline: the same recipe but GND poured as one CONTINUOUS
    solid F.Cu plane — the unslotted return the slot is judged against.

    Was ``shape="island"`` until ae21ec2 (phase17 EXP-B, 2026-06-09)
    re-defined islands as per-pad-cluster zones (single-linkage 7.5 mm),
    which leaves this board's spread-out GND pads on DISCONNECTED islands
    — not a solid baseline (grader rightly reports pads unreachable).
    ``"plane"`` is what this baseline always meant."""
    from kicad_mcp.authoring.recipes.schema import (
        LayoutRecipe, PourSpec)
    rec = library_recipe("tps61235_split")
    return LayoutRecipe(
        part_match=rec.part_match, name="tps61235-solid-baseline",
        pin_map=rec.pin_map, companions=rec.companions, hot_loop=rec.hot_loop,
        pours=[PourSpec(net_role="GND", layers=["F.Cu"], shape="plane",
                        style="solid")])


def _build(tmp_path, recipe) -> Path:
    res = build_project(_spec(), tmp_path / "p", project_name="t", place_board=True,
                        layout_recipes=[recipe], extra_lib_symbols=LIB_SYMBOLS)
    return Path(res["files"]["pcb"])


# --- the recipe is in the library + binds the real part --------------------


def test_split_recipe_in_library():
    names = {r.name for r in library_recipes()}
    assert any("AGND/PGND ground split" in n for n in names)
    r = library_recipe("tps61235_split")
    assert r.part_match.value_regex == "TPS6123[56]"
    slots = [p for p in r.pours if p.shape == "slot"]
    assert len(slots) == 1
    assert slots[0].isolate_signal_roles == ["CC"]
    assert slots[0].isolate_ground_role == "AGND"


def test_real_part_binds_split_recipe():
    _register()
    bound = bind_recipe(parse_spec(_spec(), strict=True),
                        library_recipe("tps61235_split"))[0]
    assert bound.ic_ref == "U1" and bound.ic_value == "TPS61235PRWLR"
    assert not bound.unresolved


def test_role_based_isolate_resolves_analog_domain():
    """The pin-function-keyed slot resolves to the analog domain's ground: the AGND
    pad (pin 5, via isolate_ground_role) + the CC-net parts' grounds (R1.2, C5.2) —
    NOT the PGND pad (pin 1), which stays in the main power region. R1 (the CC comp
    resistor) is anchored near the CC pin so the analog cluster co-locates."""
    _register()
    comp = compile_recipes(parse_spec(_spec(), strict=True), ["tps61235_split"])
    assert not comp.warnings, comp.warnings
    assert "R1" in comp.anchored_refs           # CC comp resistor anchored (role=resistor)
    slot = [p for p in comp.pour_specs if p.get("shape") == "slot"]
    assert len(slot) == 1, comp.pour_specs
    assert slot[0]["isolate_pads"] == ["C5.2", "R1.2", "U1.5"], slot[0]
    assert "U1.1" not in slot[0]["isolate_pads"], "PGND pad must stay in the power region"
    assert slot[0]["tie_pad"] == "C2.2"


# --- the headline: the slot beats the solid plane on the real geometry ------


def test_split_beats_solid_plane_on_real_part(tmp_path):
    """THE acceptance: on the genuine RWL0009A geometry the slotted GND plane couples
    markedly less boost-return current into the analog ground than the solid plane —
    a lower Z_t (~60% with the bay cut).

    UN-QUARANTINED 2026-06-12: the 5bb56e0 side_hint placement interleaves the
    analog pad group (U1.5/C5/R1) with main-GND pads (C4) on BOTH axes, so no
    straight slot can fence the analog domain (and U1.1, PGND on the IC itself,
    blocks the x-axis for ANY placement). _slot_outlines now falls back to an
    edge-anchored BAY — a gap-wide notch reaching the nearest plane edge whose
    interior holds exactly the analog pads, every cut line through an empty pad
    corridor — so the slot is placement-aware instead of fighting side_hint
    fidelity."""
    _register()
    split = grade_ground_coupling(
        _build(tmp_path / "split", "tps61235_split"), return_net="GND",
        aggressor_pad=_AGG, victim_pad=_VIC, reference_pad=_REF)
    solid = grade_ground_coupling(
        _build(tmp_path / "solid", _solid_recipe()), return_net="GND",
        aggressor_pad=_AGG, victim_pad=_VIC, reference_pad=_REF)
    assert split.reachable and solid.reachable, (split.note, solid.note)
    assert solid.transfer_impedance_ohm > 0.0, "the solid plane must couple the return"
    cmp = compare_coupling(split, solid)
    assert cmp.isolation_improved, cmp.to_dict()
    assert cmp.reduction_pct is not None and cmp.reduction_pct > 20.0, cmp.to_dict()


def test_split_board_is_drc_clean(tmp_path):
    """The real-part split board (real footprint + slot + tie) must be manufacturable
    — DRC error-clean (the RWL0009A's 0.16 mm pad gaps are handled by the build's
    clearance rules)."""
    _register()
    pcb = _build(tmp_path, "tps61235_split")
    report = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json",
                            schematic_parity=False)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors
