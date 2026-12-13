"""SR-92 session-1 — arbitrary even copper counts (8/12/…/32).

Three layers of proof:

* **Regression canary** — the programmatic ordinal generator reproduces the
  old hand-written 4-/6-layer layer tables byte-identically, and the 6-layer
  ordinals still match the pcbnew 10.0.0 reference fixture.
* **Structural** — parse/validation accepts even counts to 32 (per-fab caps
  still enforced), the generic stackup builder emits a symmetric physical
  stack, and it round-trips through ``impedance.parse_stackup``.
* **Empirical** — an emitted 8-/12-layer board loads in real KiCad:
  kicad-cli DRC reports no ``invalid_layer``, and gerber export of the
  *deepest* inner layer produces plots — the honest check that KiCad maps
  our generated ordinals to the layers we think they are.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.analysis import impedance
from kicad_mcp.authoring import build_pcb, build_project
from kicad_mcp.authoring.board_spec import (
    BoardSpec,
    FAB_PROFILES,
    _MATERIALS,
    _stackup_nlayer,
    parse_board_spec,
    resolve_stackup,
)
from kicad_mcp.authoring.pcb_writer import (
    _copper_layer_names,
    _emit_layers,
)
from kicad_mcp.cli import KiCadCli

requires_kicad_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not installed",
)

LINK = {
    "parts": [
        {"ref": "U1", "value": "MCU", "footprint": "0603", "at_mm": [100, 50]},
        {"ref": "J1", "value": "USB", "footprint": "0603", "at_mm": [108, 50]},
    ],
    "nets": [
        {"name": "SIG", "nodes": [["U1", "1"], ["J1", "1"]]},
        {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"]]},
    ],
}


def _with_board(board: dict) -> dict:
    return {**LINK, "board": board}


# --- regression canary: the generator reproduces the verified hand maps --------

# The exact inner-layer strings the emitter carried before SR-92 (anchored on
# solar_charger + the pcbnew 10.0.0 reference board). Restated literally here
# so the generator is checked against an independent copy, not itself.
_HAND_INNER_4 = '\t\t(4 "In1.Cu" signal)\n\t\t(6 "In2.Cu" signal)\n'
_HAND_INNER_6 = (
    '\t\t(4 "In1.Cu" signal)\n\t\t(6 "In2.Cu" signal)\n'
    '\t\t(8 "In3.Cu" signal)\n\t\t(10 "In4.Cu" signal)\n'
)


def test_generated_tables_match_old_hand_maps():
    four = _emit_layers(4)
    six = _emit_layers(6)
    assert _HAND_INNER_4 in four
    assert _HAND_INNER_6 in six
    # And nothing else changed vs the 2-layer base block.
    assert four.replace(_HAND_INNER_4, "") == _emit_layers(2)
    assert six.replace(_HAND_INNER_6, "") == _emit_layers(2)


def test_emit_layers_rejects_odd_counts():
    with pytest.raises(ValueError):
        _emit_layers(5)


def test_copper_layer_names_generic():
    assert _copper_layer_names(2) == ["F.Cu", "B.Cu"]
    assert _copper_layer_names(4) == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    names12 = _copper_layer_names(12)
    assert names12[0] == "F.Cu" and names12[-1] == "B.Cu"
    assert names12[1:-1] == [f"In{i}.Cu" for i in range(1, 11)]


def test_ordinal_arithmetic_extends_the_verified_scheme():
    """In_k = 2+2k, continuing the pcbnew-verified 4/6-layer ordinals."""
    txt = _emit_layers(12)
    for k in range(1, 11):
        assert f'({2 + 2 * k} "In{k}.Cu" signal)' in txt, k
    assert '(0 "F.Cu" signal)' in txt
    assert '(2 "B.Cu" signal)' in txt
    # No accidental over-generation.
    assert "In11.Cu" not in txt


# --- validation ----------------------------------------------------------------


@pytest.mark.parametrize("layers", [8, 12, 20, 32])
def test_parse_accepts_high_even_counts(layers):
    spec = parse_board_spec({"layers": layers, "size_mm": [30, 30]},
                            validate_fab=False)
    assert spec.layers == layers


@pytest.mark.parametrize("layers", [0, 3, 7, 34])
def test_parse_rejects_bad_counts(layers):
    with pytest.raises(ValueError, match="board.layers"):
        parse_board_spec({"layers": layers})


def test_fab_profile_cap_still_enforced():
    """The per-fab ceiling is the real guard now: a 12-layer board on the
    jlcpcb_6layer profile is rejected at parse."""
    with pytest.raises(ValueError, match="not supported by fab_profile"):
        parse_board_spec({"layers": 12, "fab_profile": "jlcpcb_6layer"},
                         validate_fab=False)


def test_jlcpcb_multilayer_profile():
    prof = FAB_PROFILES["jlcpcb_multilayer"]
    assert prof.supported_layers == (8, 10, 12, 14, 16, 18, 20)
    assert prof.controlled_impedance


# --- generic stackup builder ------------------------------------------------------


def test_nlayer_builder_structure():
    stack = _stackup_nlayer(8)
    copper = [l for l in stack if l.kind == "copper"]
    dielectric = [l for l in stack if l.kind == "dielectric"]
    assert [l.name for l in copper] == \
        ["F.Cu"] + [f"In{i}.Cu" for i in range(1, 7)] + ["B.Cu"]
    assert len(dielectric) == 7
    # symmetric: outer prepregs, equal inner cores
    assert dielectric[0].dielectric_type == "prepreg"
    assert dielectric[-1].dielectric_type == "prepreg"
    cores = [l for l in dielectric if l.dielectric_type == "core"]
    assert len(set(l.thickness_mm for l in cores)) == 1
    total = sum(l.thickness_mm for l in stack)
    assert total == pytest.approx(1.6, abs=0.02)


def test_nlayer_builder_floors_thin_cores():
    """A 32-copper stack can't hit 1.6 mm — cores are floored, not crushed."""
    stack = _stackup_nlayer(32)
    cores = [l for l in stack if l.kind == "dielectric"
             and l.dielectric_type == "core"]
    assert all(l.thickness_mm >= 0.05 for l in cores)
    assert sum(l.thickness_mm for l in stack) > 1.6


def test_resolve_stackup_falls_back_to_builder():
    stack = resolve_stackup(BoardSpec(layers=8, fab_profile="jlcpcb_multilayer"))
    assert [l.name for l in stack if l.kind == "copper"] == \
        ["F.Cu"] + [f"In{i}.Cu" for i in range(1, 7)] + ["B.Cu"]
    # 2/4/6 still resolve the hand-tuned stacks (byte-identical canary).
    six = resolve_stackup(BoardSpec(layers=6))
    assert [l.thickness_mm for l in six if l.kind == "dielectric"] == \
        [0.1, 0.2, 0.7, 0.2, 0.1]


# --- SR-92 session 4: material presets + Df surfacing -------------------------------


def _rogers_stackup(**diel_overrides) -> list[dict]:
    diel = {"name": "dielectric 1", "kind": "dielectric", "thickness_mm": 1.5,
            "material": "Rogers4350B"}
    diel.update(diel_overrides)
    return [
        {"name": "F.Cu", "kind": "copper", "thickness_mm": 0.035},
        diel,
        {"name": "B.Cu", "kind": "copper", "thickness_mm": 0.035},
    ]


def test_material_preset_resolves_dk_df():
    """A dielectric declared only by ``material`` inherits the preset Dk/Df —
    no explicit epsilon_r needed (parse no longer rejects it)."""
    spec = parse_board_spec(
        {"layers": 2, "stackup": _rogers_stackup()}, validate_fab=False)
    diel = [l for l in spec.stackup if l.kind == "dielectric"][0]
    assert diel.epsilon_r == pytest.approx(_MATERIALS["Rogers4350B"]["epsilon_r"])
    assert diel.loss_tangent == pytest.approx(_MATERIALS["Rogers4350B"]["loss_tangent"])


def test_explicit_dk_df_override_material_preset():
    spec = parse_board_spec(
        {"layers": 2,
         "stackup": _rogers_stackup(epsilon_r=3.66, loss_tangent=0.004)},
        validate_fab=False)
    diel = [l for l in spec.stackup if l.kind == "dielectric"][0]
    assert diel.epsilon_r == pytest.approx(3.66)
    assert diel.loss_tangent == pytest.approx(0.004)


def test_layer_debye_params_from_material():
    """The Df-surfacing helper fits a single-pole Debye that reproduces the
    resolved Dk/Df at the material's characterization frequency."""
    from kicad_mcp.openems import debye

    spec = parse_board_spec({"layers": 2, "stackup": _rogers_stackup()},
                            validate_fab=False)
    diel = [l for l in spec.stackup if l.kind == "dielectric"][0]
    params = debye.layer_debye_params(diel)
    f0 = _MATERIALS["Rogers4350B"]["f0_hz"]
    assert params.f0_hz == pytest.approx(f0)
    # Single pole hits Dk/Df exactly at f0 (see debye module docstring).
    assert debye.debye_eps(f0, params).real == pytest.approx(diel.epsilon_r, rel=1e-6)
    assert debye.debye_tan_delta(f0, params) == pytest.approx(
        diel.loss_tangent, rel=1e-6)


def test_material_stackup_round_trips_impedance(tmp_path: Path):
    """The emitted (material)(epsilon_r) survives a round-trip through
    impedance.parse_stackup."""
    out = tmp_path / "rogers.kicad_pcb"
    build_pcb(_with_board({"layers": 2, "stackup": _rogers_stackup()}), out)
    text = out.read_text()
    assert '(material "Rogers4350B")' in text
    stack = impedance.parse_stackup(out)
    diel = [l for l in stack if l.kind == "dielectric"]
    assert len(diel) == 1
    assert diel[0].eps_r == pytest.approx(
        _MATERIALS["Rogers4350B"]["epsilon_r"])


# --- SR-92 session 4: solder-mask thickness + surface-finish knobs ------------------


def test_surface_finish_and_mask_thickness_emitted(tmp_path: Path):
    out = tmp_path / "fin.kicad_pcb"
    build_pcb(_with_board(
        {"layers": 2, "surface_finish": "ENIG", "mask_thickness_mm": 0.02}), out)
    text = out.read_text()
    assert '(copper_finish "ENIG")' in text
    # Exactly the F.Mask + B.Mask layers carry the requested mask thickness.
    assert text.count("(thickness 0.02)") == 2


def test_finish_defaults_are_byte_identical(tmp_path: Path):
    """Omitting the knobs reproduces the legacy None/0.01 emit."""
    out = tmp_path / "def.kicad_pcb"
    build_pcb(_with_board({"layers": 2}), out)
    text = out.read_text()
    assert '(copper_finish "None")' in text
    assert text.count("(thickness 0.01)") == 2


# --- empirical: real KiCad loads the boards we emit -------------------------------


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


@requires_kicad_cli
def test_surface_finish_board_is_drc_clean(cli, tmp_path: Path):
    """KiCad loads a board carrying a real ``ENIG`` finish + thicker mask and
    DRCs clean — the honest proof the emitted knobs parse into a valid stackup."""
    build_project(
        _with_board({"layers": 2, "surface_finish": "ENIG",
                     "mask_thickness_mm": 0.02}),
        tmp_path, project_name="fin")
    pcb = tmp_path / "fin.kicad_pcb"
    assert '(copper_finish "ENIG")' in pcb.read_text()
    res = cli.drc(pcb, report_path=tmp_path / "drc.json",
                  schematic_parity=False)
    assert res.returncode == 0, res.stderr
    assert not (res.report.get("violations") or [])


@requires_kicad_cli
@pytest.mark.parametrize("layers,profile", [
    (8, "jlcpcb_multilayer"), (12, "jlcpcb_multilayer"), (16, None),
])
def test_nlayer_drc_no_structural_errors(cli, tmp_path: Path, layers, profile):
    board = {"layers": layers}
    if profile:
        board["fab_profile"] = profile
    build_project(_with_board(board), tmp_path, project_name=f"n{layers}")
    pcb = tmp_path / f"n{layers}.kicad_pcb"
    res = cli.drc(pcb, report_path=tmp_path / "drc.json",
                  schematic_parity=False)
    assert res.returncode == 0, res.stderr
    types = {v["type"] for v in (res.report.get("violations", []) or [])}
    assert "invalid_layer" not in types, sorted(types)


@requires_kicad_cli
def test_deepest_inner_layer_gerber_exports(tmp_path: Path):
    """kicad-cli plots In10.Cu off an emitted 12-layer board — the empirical
    proof the generated ordinal actually addresses that layer in real KiCad."""
    out = tmp_path / "twelve.kicad_pcb"
    build_pcb(_with_board({"layers": 12, "fab_profile": "jlcpcb_multilayer"}),
              out)
    gerb = tmp_path / "gerbers"
    gerb.mkdir()
    res = subprocess.run(
        ["kicad-cli", "pcb", "export", "gerbers",
         "--layers", "F.Cu,In1.Cu,In10.Cu,B.Cu",
         "--output", str(gerb) + "/", str(out)],
        capture_output=True, text=True, timeout=120,
    )
    assert res.returncode == 0, res.stderr
    plotted = {p.name for p in gerb.iterdir()}
    assert any("In10_Cu" in n for n in plotted), sorted(plotted)


@requires_kicad_cli
def test_12layer_stackup_round_trips_impedance(tmp_path: Path):
    out = tmp_path / "twelve.kicad_pcb"
    build_pcb(_with_board({"layers": 12, "fab_profile": "jlcpcb_multilayer"}),
              out)
    stack = impedance.parse_stackup(out)
    copper = [l for l in stack if l.kind == "copper"]
    assert [l.name for l in copper] == \
        ["F.Cu"] + [f"In{i}.Cu" for i in range(1, 11)] + ["B.Cu"]
    # deep interior layer classifies as stripline
    assert impedance.layer_geometry(stack, "In5.Cu")["kind"] == "stripline"


# --- SR-92 session 5: broader material library + per-fab finish rules ---------------


@pytest.mark.parametrize("name, dk, df", [
    ("RO4003C", 3.38, 0.0027),
    ("RT5880", 2.20, 0.0009),
    ("Isola370HR", 4.04, 0.021),
])
def test_session5_materials_resolve(name, dk, df):
    """The session-5 laminates carry their manufacturer-published nominals
    and surface onto a material-only dielectric like the session-4 ones."""
    spec = parse_board_spec(
        {"layers": 2, "stackup": _rogers_stackup(material=name)},
        validate_fab=False)
    diel = [l for l in spec.stackup if l.kind == "dielectric"][0]
    assert diel.epsilon_r == pytest.approx(dk)
    assert diel.loss_tangent == pytest.approx(df)


def test_session5_material_emits(tmp_path: Path):
    out = tmp_path / "ptfe.kicad_pcb"
    build_pcb(_with_board(
        {"layers": 2, "stackup": _rogers_stackup(material="RT5880")}), out)
    text = out.read_text()
    assert '(material "RT5880")' in text
    stack = impedance.parse_stackup(out)
    (diel,) = [l for l in stack if l.kind == "dielectric"]
    assert diel.eps_r == pytest.approx(2.20)


def test_finish_on_fab_menu_passes():
    from kicad_mcp.authoring.board_spec import validate_against_fab
    board = parse_board_spec(
        {"layers": 4, "fab_profile": "jlcpcb_4layer", "surface_finish": "ENIG"})
    report = validate_against_fab(board)
    assert report["ok"], report["violations"]


def test_finish_off_fab_menu_is_violation():
    from kicad_mcp.authoring.board_spec import validate_against_fab
    board = parse_board_spec(
        {"layers": 4, "fab_profile": "jlcpcb_4layer",
         "surface_finish": "Hard gold"},
        validate_fab=False)
    report = validate_against_fab(board)
    assert not report["ok"]
    (v,) = [v for v in report["violations"] if v["rule"] == "surface finish"]
    assert "Hard gold" in v["message"] and "jlcpcb_4layer" in v["message"]


def test_finish_none_always_passes():
    """The legacy default states no requirement — never a violation."""
    from kicad_mcp.authoring.board_spec import validate_against_fab
    board = parse_board_spec({"layers": 4, "fab_profile": "jlcpcb_4layer"})
    assert board.surface_finish == "None"
    assert validate_against_fab(board)["ok"]


def test_finish_unrestricted_profile_accepts_any():
    """An empty profile menu (generic profile / pre-session-5 profiles)
    keeps validation permissive."""
    from kicad_mcp.authoring.board_spec import validate_against_fab
    board = parse_board_spec(
        {"layers": 2, "fab_profile": "generic_2layer",
         "surface_finish": "Hard gold"})
    assert validate_against_fab(board)["ok"]


def test_finish_violation_raises_at_parse():
    """parse_board_spec's validate_fab gate refuses an off-menu finish the
    same way it refuses an under-floor trace width."""
    with pytest.raises(ValueError, match="surface finish"):
        parse_board_spec(
            {"layers": 4, "fab_profile": "jlcpcb_4layer",
             "surface_finish": "Hard gold"})
