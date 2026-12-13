"""Phase 17 T5a (C2 slices c+d) — the split-ground beats-baseline acceptance gate.

The anti-Goodhart proof for the split-copper lever. On a purpose-built
mixed-signal star-ground fixture (a power stage — regulator U1 + bulk caps — ~10
mm from an analog stage — op-amp U2 + sense R/C — sharing one GND net), a SPLIT
ground (two copper regions joined at a single-point tie) couples LESS
power-return current into the analog reference than the equivalent SOLID plane: a
lower DC transfer impedance ``Z_t`` (``grade_ground_coupling``). That is exactly
the win the DC-spreading / continuity graders would score WORSE — which is why
the split needed *this* metric (the C2 slice-1 coupling grader) before it could
ship. Plus: the split board is DRC-clean and a recipe can express the split pour.

Fixture: ``datasets/phase17_split_ground/spec.json``. Aggressor = U1.2 (PGND, the
regulator's di/dt return); victim = U2.4 (AGND, the op-amp's quiet ground);
single-point tie / reference = C2.2 (the bulk-cap star ground).
"""
from __future__ import annotations

import json
from pathlib import Path

from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.authoring.recipes.coupling_grader import (
    compare_coupling, grade_ground_coupling)

_SPEC = Path(__file__).parent / "datasets" / "phase17_split_ground" / "spec.json"
_ISO = ["U2.4", "R1.2", "C3.2"]    # the analog stage's ground (op-amp V- + sense R/C)
_AGG = ("U1", "2")     # PGND — the regulator power-return (di/dt aggressor)
_VIC = ("U2", "4")     # AGND — the op-amp quiet ground (victim)
_TIE = ("C2", "2")     # the single-point tie / star-ground reference


def _spec() -> dict:
    return json.loads(_SPEC.read_text())


def _split(tmp: Path) -> Path:
    pcb = tmp / "split.kicad_pcb"
    build_pcb(parse_spec(_spec(), strict=True), pcb, pour_specs=[
        {"net": "GND", "layers": ["F.Cu"], "shape": "split",
         "isolate_pads": _ISO, "tie_pad": "C2.2", "style": "solid"}])
    return pcb


def _solid(tmp: Path) -> Path:
    """The fair baseline: one CONTINUOUS solid GND plane, no split.

    Was ``shape="island"`` (one hull over the net's pads) until ae21ec2
    (phase17 EXP-B, 2026-06-09) re-defined islands as per-pad-CLUSTER zones
    (single-linkage 7.5 mm): on this deliberately-sparse synthetic fixture
    that yields THREE disconnected GND islands — not a solid baseline at
    all (the grader rightly reports the pads unreachable). ``"plane"`` is
    the behavior this baseline always meant, and the real shipping
    alternative the split is judged against."""
    pcb = tmp / "solid.kicad_pcb"
    build_pcb(parse_spec(_spec(), strict=True), pcb, pour_specs=[
        {"net": "GND", "layers": ["F.Cu"], "shape": "plane",
         "style": "solid"}])
    return pcb


def test_split_beats_solid_plane_on_coupling(tmp_path):
    """THE headline: the split + single-point tie couples less power-return current
    into the analog reference than the solid plane (lower Z_t)."""
    gs = grade_ground_coupling(_split(tmp_path), return_net="GND",
                               aggressor_pad=_AGG, victim_pad=_VIC,
                               reference_pad=_TIE)
    gd = grade_ground_coupling(_solid(tmp_path), return_net="GND",
                               aggressor_pad=_AGG, victim_pad=_VIC,
                               reference_pad=_TIE)
    assert gs.reachable and gd.reachable, (gs.note, gd.note)
    assert gd.transfer_impedance_ohm > 0.0, "the solid plane must couple the return"
    cmp = compare_coupling(gs, gd)
    assert cmp.isolation_improved, cmp.to_dict()
    assert cmp.reduction_pct is not None and cmp.reduction_pct > 50.0, cmp.to_dict()


def test_split_board_is_drc_clean(tmp_path):
    """The two-region + tie emit must be manufacturable (no DRC errors)."""
    from kicad_mcp.cli import KiCadCli
    pcb = _split(tmp_path)
    report = KiCadCli().drc(pcb, report_path=tmp_path / "drc.json",
                            schematic_parity=False)
    errors = [v for v in report.report["violations"] if v.get("severity") == "error"]
    assert errors == [], errors


def test_recipe_compiler_resolves_split_pour():
    """Slice d binding: a recipe ``PourSpec(shape='split')`` compiles to a build
    pour_spec carrying the two-region fields (isolate_pads + tie) through to the
    emitter — the split is expressible via the datasheet-recipe path, not just a
    raw build_pcb call."""
    from kicad_mcp.authoring.recipes import compile_recipes
    from kicad_mcp.authoring.recipes.schema import (
        LayoutRecipe, PartMatch, PourSpec)
    rec = LayoutRecipe(
        part_match=PartMatch(value_regex="REG"),     # matches U1 (REG-3V3)
        name="split-ground-test",
        pours=[PourSpec(net_role="GND", layers=["F.Cu"], shape="split",
                        isolate_pads=_ISO, tie_pad="C2.2", style="solid")])
    comp = compile_recipes(parse_spec(_spec(), strict=True), [rec])
    split = [p for p in comp.pour_specs if p.get("shape") == "split"]
    assert len(split) == 1, comp.pour_specs
    sp = split[0]
    assert sp["net"] == "GND"
    assert sp["isolate_pads"] == _ISO
    assert sp["tie_pad"] == "C2.2"


def test_recipe_path_split_beats_solid(tmp_path):
    """End-to-end via the recipe/compiler: build the split board the compiler
    resolves and confirm it still beats the solid plane on Z_t."""
    from kicad_mcp.authoring.recipes import compile_recipes
    from kicad_mcp.authoring.recipes.schema import (
        LayoutRecipe, PartMatch, PourSpec)
    rec = LayoutRecipe(
        part_match=PartMatch(value_regex="REG"),
        name="split-ground-test",
        pours=[PourSpec(net_role="GND", layers=["F.Cu"], shape="split",
                        isolate_pads=_ISO, tie_pad="C2.2", style="solid")])
    comp = compile_recipes(parse_spec(_spec(), strict=True), [rec])
    pcb = tmp_path / "recipe_split.kicad_pcb"
    build_pcb(parse_spec(_spec(), strict=True), pcb, pour_specs=comp.pour_specs)
    gs = grade_ground_coupling(pcb, return_net="GND", aggressor_pad=_AGG,
                               victim_pad=_VIC, reference_pad=_TIE)
    gd = grade_ground_coupling(_solid(tmp_path), return_net="GND",
                               aggressor_pad=_AGG, victim_pad=_VIC,
                               reference_pad=_TIE)
    assert compare_coupling(gs, gd).isolation_improved


def _role_recipe():
    """A recipe bound to the analog IC (U2) that declares the split's isolated
    region by PIN FUNCTION — the analog input net role — not concrete ref.pads."""
    from kicad_mcp.authoring.recipes.schema import LayoutRecipe, PartMatch, PourSpec
    return LayoutRecipe(
        part_match=PartMatch(value_regex="OPA"),     # matches U2 (the op-amp)
        name="analog-split",
        pin_map={"IN": "1"},                          # U2.1 is the analog input (SIG)
        pours=[PourSpec(net_role="GND", layers=["F.Cu"], shape="split",
                        isolate_signal_roles=["IN"], tie_pad="C2.2", style="solid")])


def test_recipe_role_based_isolate_resolves():
    """The binder resolves a pin-function-keyed split (isolate_signal_roles) to the
    SAME concrete isolated ground region the hand-specified pads name — the analog
    domain's ground = the IC's + the IN-net parts' ground pads."""
    from kicad_mcp.authoring.recipes import compile_recipes
    comp = compile_recipes(parse_spec(_spec(), strict=True), [_role_recipe()])
    split = [p for p in comp.pour_specs if p.get("shape") == "split"]
    assert len(split) == 1, comp.pour_specs
    assert split[0]["isolate_pads"] == sorted(_ISO), split[0]
    assert not comp.warnings, comp.warnings


def test_role_based_split_beats_solid(tmp_path):
    """End-to-end via the pin-function-keyed recipe: build the split the binder
    resolves from roles and confirm it still beats the solid plane on Z_t."""
    from kicad_mcp.authoring.recipes import compile_recipes
    comp = compile_recipes(parse_spec(_spec(), strict=True), [_role_recipe()])
    pcb = tmp_path / "role_split.kicad_pcb"
    build_pcb(parse_spec(_spec(), strict=True), pcb, pour_specs=comp.pour_specs)
    gs = grade_ground_coupling(pcb, return_net="GND", aggressor_pad=_AGG,
                               victim_pad=_VIC, reference_pad=_TIE)
    gd = grade_ground_coupling(_solid(tmp_path), return_net="GND",
                               aggressor_pad=_AGG, victim_pad=_VIC,
                               reference_pad=_TIE)
    assert compare_coupling(gs, gd).isolation_improved
