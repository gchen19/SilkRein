"""SR-3151 — a solder-mask ``material`` that no longer states the second thickness.

JLCPCB publishes two mask thicknesses and KiCad's stackup holds one, so the
second rides in the mask layer's free-text ``material`` (SR-3120). Decision on
SR-3151: keep it there, and WARN when the string no longer parses. Before, a
board whose string was edited in KiCad's Board Setup was read as a
one-thickness mask and nothing said so.

What is pinned here:

* a string the emitter wrote parses, and nothing warns;
* an edited string on a board that should state a second thickness warns —
  naming the layer, the string found and the figure used instead — at the
  reader and on every surface that reads impedance under the mask;
* a board that never had a second thickness stays quiet, the tracked boards
  included;
* ``kicad-cli pcb upgrade --force`` (KiCad re-saving the file) keeps the figure.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from silkroute.core.analysis.mask_material import (
    CODE,
    RESULT_KEY,
    mask_warning_messages,
    mask_warnings,
)
from silkroute.core.authoring.board_spec_stackup_check import validate_pcb_against_fab

from kicad_mcp.analysis.impedance import (
    SolderMask,
    analyze_impedance,
    analyze_length_match,
    layer_geometry,
    line_reading,
    over_laminate_in,
    parse_stackup,
)
from kicad_mcp.analysis.rf_rules import check_rf_structure_layout
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.impedance_coupon import emit_impedance_coupons
from kicad_mcp.fab_stackup import render_order_note, stackup_record

_KICAD_CLI = shutil.which("kicad-cli")
needs_kicad = pytest.mark.skipif(_KICAD_CLI is None, reason="kicad-cli not on PATH")

JLC = SolderMask(0.01524, 3.8, 0.03048)
OURS = '(material "solder mask, 0.03048 mm over laminate")'
REPO = Path(__file__).resolve().parents[2]


def _spec(**board) -> dict:
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "0603", "at_mm": [100, 50]},
            {"ref": "J1", "value": "RF", "footprint": "0603", "at_mm": [110, 50]}],
        "nets": [{"name": "RF_FEED", "nodes": [["U1", "1"], ["J1", "1"]]},
                 {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"]]}],
        "board": {"layers": 4, **board}}


@pytest.fixture(scope="module")
def jlc_board(tmp_path_factory) -> Path:
    """A board on JLC04161H-3313 with the fab's two-thickness mask, as built."""
    out = tmp_path_factory.mktemp("jlc")
    build_project(_spec(fab_profile="jlcpcb_4layer"), out, project_name="j", schematic=False)
    return out / "j.kicad_pcb"


def _edited(src: Path, dst_dir: Path, *edits: tuple[str, str, int]) -> Path:
    """A copy of ``src`` (with its project) after ``(old, new, count)`` edits."""
    dst = dst_dir / "e.kicad_pcb"
    text = src.read_text()
    for old, new, count in edits:
        assert text.count(old) >= max(count, 1), old
        text = text.replace(old, new, count if count > 0 else -1)
    dst.write_text(text)
    shutil.copy(src.with_suffix(".kicad_pro"), dst.with_suffix(".kicad_pro"))
    return dst


def _masks(pcb: Path) -> tuple[SolderMask, SolderMask]:
    stack = parse_stackup(pcb)
    return stack[0].mask, stack[-1].mask


# --- parses ------------------------------------------------------------------------

def test_the_emitted_string_parses_and_nothing_warns(jlc_board):
    assert jlc_board.read_text().count(OURS) == 2
    assert over_laminate_in("solder mask, 0.03048 mm over laminate") == 0.03048
    top, bottom = _masks(jlc_board)
    assert top == JLC and bottom == JLC
    assert top.material_warning is None and bottom.material_warning is None
    assert "material_warning" not in top.to_dict()
    assert mask_warnings(parse_stackup(jlc_board)) == []
    rep = analyze_impedance(jlc_board)
    assert RESULT_KEY not in rep and rep["warnings"] == []
    assert RESULT_KEY not in analyze_length_match(jlc_board, groups={})
    rec = stackup_record(jlc_board, "jlcpcb_4layer")
    assert RESULT_KEY not in rec["impedance"]
    assert validate_pcb_against_fab(jlc_board, "jlcpcb_4layer")["warnings"] == []


# --- a hand-edited string warns ----------------------------------------------------

def test_a_material_picked_in_board_setup_warns_with_layer_string_and_figure(
        jlc_board, tmp_path):
    """KiCad's own mask materials are "Epoxy" / "Liquid Ink" / "Dry Film"."""
    pcb = _edited(jlc_board, tmp_path, (OURS, '(material "Dry Film")', 1))
    top, bottom = _masks(pcb)
    assert bottom == JLC and bottom.material_warning is None      # untouched side
    assert top.over_laminate_mm is None and top.thickness_mm == 0.01524
    w = top.material_warning
    assert w["code"] == CODE and w["layer"] == "F.Mask" and w["material"] == "Dry Film"
    assert w["evidence"] == "fab_catalog" and w["expected_over_laminate_mm"] == 0.03048
    assert w["using"]["over_copper_mm"] == w["using"]["over_laminate_mm"] == 0.01524
    msg = w["message"]
    assert msg.startswith('F.Mask: (material "Dry Film") does not state')
    assert "JLC04161H-3313" in msg and "Using 0.01524 mm" in msg
    assert 'Restore it with (material "solder mask, 0.03048 mm over laminate")' in msg
    assert mask_warnings(parse_stackup(pcb)) == [w]
    # the figure the warning names is the one the reading is taken on
    geo = layer_geometry(parse_stackup(pcb), "F.Cu")
    assert geo["mask"]["material_warning"] == w and "over_laminate_mm" not in geo["mask"]
    one = line_reading(geo, 0.12)
    two = line_reading(layer_geometry(parse_stackup(jlc_board), "F.Cu"), 0.12)
    assert one["mask"]["material_warning"] == w
    assert one["z0_masked_ohm"] > two["z0_masked_ohm"] * 1.005     # a thinner coat reads higher


@pytest.mark.parametrize(("new", "material", "evidence"), [
    ('(material "Dry Film")', "Dry Film", "fab_catalog"),
    ('(material "solder mask, 0.03048 mm over the laminate")',
     "solder mask, 0.03048 mm over the laminate", "fab_catalog"),
    ('(material "solder mask, 0 mm over laminate")',
     "solder mask, 0 mm over laminate", "fab_catalog"),
])
def test_both_sides_edited_both_warn(jlc_board, tmp_path, new, material, evidence):
    pcb = _edited(jlc_board, tmp_path, (OURS, new, 0))
    found = mask_warnings(parse_stackup(pcb))
    assert [w["layer"] for w in found] == ["F.Mask", "B.Mask"]
    assert {w["material"] for w in found} == {material}
    assert {w["evidence"] for w in found} == {evidence}


def test_a_deleted_material_on_the_fabs_own_mask_figures_warns(jlc_board, tmp_path):
    """"Not specified" in Board Setup writes no (material) at all; what is left
    is exactly the fab's published thickness and dk on the fab's stackup."""
    pcb = _edited(jlc_board, tmp_path, (f"\t\t\t\t{OURS}\n", "", 0))
    found = mask_warnings(parse_stackup(pcb))
    assert [w["layer"] for w in found] == ["F.Mask", "B.Mask"]
    assert all(w["material"] is None and "no (material)" in w["message"] for w in found)


def _custom_spec(**mask) -> dict:
    """A stackup no fab publishes, with the spec's own mask."""
    return _spec(layers=2, stackup=[
        {"name": "F.Cu", "kind": "copper", "thickness_mm": 0.035},
        {"name": "dielectric 1", "kind": "dielectric", "thickness_mm": 0.9, "epsilon_r": 4.2},
        {"name": "B.Cu", "kind": "copper", "thickness_mm": 0.035}], **mask)


def test_off_catalog_the_other_side_or_a_near_miss_string_is_the_evidence(tmp_path):
    src = tmp_path / "src"
    build_project(_custom_spec(mask_thickness_mm=0.02, mask_epsilon_r=3.5,
                               mask_over_laminate_mm=0.035),
                  src, project_name="c", schematic=False)
    ours = '(material "solder mask, 0.035 mm over laminate")'
    assert _masks(src / "c.kicad_pcb")[0] == SolderMask(0.02, 3.5, 0.035)
    one = tmp_path / "one"
    one.mkdir()
    (w,) = mask_warnings(parse_stackup(
        _edited(src / "c.kicad_pcb", one, (ours, '(material "Epoxy")', 1))))
    assert (w["layer"], w["evidence"], w["expected_over_laminate_mm"]) == (
        "F.Mask", "other_mask_layer", 0.035)
    assert "B.Mask of the same board states 0.035 mm" in w["message"]
    both = tmp_path / "both"
    both.mkdir()
    found = mask_warnings(parse_stackup(_edited(
        src / "c.kicad_pcb", both, (ours, '(material "LPI, 35 um over substrate")', 0))))
    assert [(w["layer"], w["evidence"], w["expected_over_laminate_mm"]) for w in found] == [
        ("F.Mask", "material_text", None), ("B.Mask", "material_text", None)]
    assert all("Restore it" not in w["message"] and "Using 0.02 mm" in w["message"]
               for w in found)


# --- every surface that reads impedance under the mask carries it ------------------

def test_the_readers_and_the_fab_surfaces_carry_the_warning(jlc_board, tmp_path):
    pcb = _edited(jlc_board, tmp_path, (OURS, '(material "Dry Film")', 0))
    want = mask_warnings(parse_stackup(pcb))
    texts = mask_warning_messages(parse_stackup(pcb))
    assert len(want) == 2 and texts == [w["message"] for w in want]

    rep = analyze_impedance(pcb)
    assert rep[RESULT_KEY] == want and rep["warnings"] == texts
    assert rep["solder_mask"]["F.Cu"]["material_warning"] == want[0]
    lm = analyze_length_match(pcb, groups={})
    assert lm[RESULT_KEY] == want and lm["warnings"] == texts

    rf = check_rf_structure_layout(pcb, f_max_hz=2.4e9, nets=["RF_FEED"],
                                   rules=("controlled_impedance_feed",))
    assert rf["rules"]["controlled_impedance_feed"][RESULT_KEY] == want
    assert all(t in rf["warnings"] for t in texts)

    rec = stackup_record(pcb, "jlcpcb_4layer")
    assert rec["determined"] and rec["name"] == "JLC04161H-3313"   # the layers still match
    assert rec["impedance"][RESULT_KEY] == want
    assert all(t in rec["impedance"]["notes"] for t in texts)
    note = " ".join(render_order_note(rec, "e").split())
    assert 'F.Mask: (material "Dry Film") does not state' in note

    fab = validate_pcb_against_fab(pcb, "jlcpcb_4layer")
    mask_rows = [w for w in fab["warnings"] if w["rule"] == "solder_mask"]
    assert [w["detail"] for w in mask_rows] == want and fab["ok"]
    assert all(w["requested"] == "Dry Film" and w["message"] in texts for w in mask_rows)

    c = emit_impedance_coupons(pcb, tmp_path / "coupon.kicad_pcb", run_drc=False,
                               classes=[{"name": "RF", "z0_ohm": 50, "layer": "F.Cu"}])
    assert c["ok"], c
    assert c[RESULT_KEY] == want and all(t in c["warnings"] for t in texts)
    # the coupon copies the board's (stackup) verbatim, so a read of it says so too
    routed = analyze_impedance(c["coupon_pcb"], targets={"RF": 50.0})
    assert routed[RESULT_KEY] == want
    net = next(n for n in routed["nets"] if n["net"] == "RF")
    assert net["mask"]["material_warning"] == want[0]


def test_the_fab_package_warning_list_carries_it(jlc_board, tmp_path):
    from types import SimpleNamespace

    from kicad_mcp.fab_stackup import add_to_package
    pcb = _edited(jlc_board, tmp_path, (OURS, '(material "Dry Film")', 1))
    pkg = SimpleNamespace(stackup=None, warnings=[])
    assert add_to_package(pkg, pcb, tmp_path, fab_profile="jlcpcb_4layer",
                          project_name="e") is not None
    (mine,) = [w for w in pkg.warnings if "F.Mask" in w]
    assert mine.startswith('stackup: F.Mask: (material "Dry Film") does not state')
    assert mine[len("stackup: "):] in pkg.stackup["warnings"]


# --- a board that never had one stays quiet ----------------------------------------

def _quiet(pcb: Path) -> None:
    assert mask_warnings(parse_stackup(pcb)) == []
    rep = analyze_impedance(pcb)
    assert RESULT_KEY not in rep and rep["warnings"] == []
    assert RESULT_KEY not in stackup_record(pcb)["impedance"]


def test_no_declared_mask_stays_quiet(tmp_path):
    build_project(_spec(), tmp_path, project_name="g", schematic=False)
    assert _masks(tmp_path / "g.kicad_pcb") == (None, None)
    _quiet(tmp_path / "g.kicad_pcb")


def test_a_one_thickness_mask_the_spec_chose_on_a_fab_stackup_stays_quiet(tmp_path):
    """The spec overrides the catalog mask with one thickness: no material is
    written, and the figures are not the fab's — nothing was lost."""
    build_project(_spec(fab_profile="jlcpcb_4layer", mask_thickness_mm=0.02,
                        mask_epsilon_r=3.5),
                  tmp_path, project_name="s", schematic=False)
    pcb = tmp_path / "s.kicad_pcb"
    assert "(material" not in pcb.read_text().split('"F.Mask"')[1].split('"F.Cu"')[0]
    assert _masks(pcb) == (SolderMask(0.02, 3.5), SolderMask(0.02, 3.5))
    assert stackup_record(pcb, "jlcpcb_4layer")["name"] == "JLC04161H-3313"
    _quiet(pcb)


def test_a_fab_that_publishes_one_thickness_stays_quiet(tmp_path):
    src = tmp_path / "src"
    build_project(_spec(fab_profile="oshpark_4layer"), src, project_name="o", schematic=False)
    pcb = src / "o.kicad_pcb"
    assert _masks(pcb)[0] == SolderMask(0.0152, 4.5)
    _quiet(pcb)
    # … and so does that board with KiCad's own material picked on its masks
    tail = '(epsilon_r 4.5)\n\t\t\t)\n\t\t\t(layer "F.Cu"'
    edited = _edited(pcb, tmp_path, (tail, '(material "Dry Film")\n\t\t\t\t' + tail, 1))
    assert '(material "Dry Film")' in edited.read_text()
    _quiet(edited)


def test_a_kicad_material_on_a_stackup_no_fab_publishes_stays_quiet(tmp_path):
    src = tmp_path / "src"
    build_project(_custom_spec(mask_thickness_mm=0.02, mask_epsilon_r=3.3),
                  src, project_name="c", schematic=False)
    eps = "\t\t\t\t(epsilon_r 3.3)\n"
    pcb = _edited(src / "c.kicad_pcb", tmp_path,
                  (eps, '\t\t\t\t(material "Dry Film")\n' + eps, 0))
    assert pcb.read_text().count('(material "Dry Film")') == 2
    assert _masks(pcb) == (SolderMask(0.02, 3.3), SolderMask(0.02, 3.3))
    _quiet(pcb)


def test_no_tracked_board_warns():
    """Measured at SR-3151: 184 tracked boards, 3 declare a mask, 2 carry the
    second thickness, 0 warn."""
    listed = subprocess.run(["git", "ls-files", "-z", "*.kicad_pcb"], cwd=REPO,
                            capture_output=True, text=True, check=False)
    files = [f for f in listed.stdout.split("\0") if f]
    if listed.returncode != 0 or not files:
        pytest.skip("not a git checkout")
    declared, warned = 0, []
    for name in files:
        stack = parse_stackup(REPO / name)
        declared += any(ly.mask is not None for ly in stack)
        if mask_warnings(stack):
            warned.append(name)
    assert warned == []
    assert declared >= 3          # the scan did read boards that declare a mask


# --- KiCad's own save keeps the figure ---------------------------------------------

def test_a_paste_entry_renamed_dielectric_is_still_paste(jlc_board, tmp_path):
    """#132: KiCad 10.0.8+ resaves this board's stackup paste entries (the layer table
    has no paste layer) as ``"dielectric N"`` with a thickness of 0, FR4 and εr 4.5,
    still typed "… Solder Paste". Read by name they were two phantom dielectrics on
    the outside of the stack, and the outer layers stopped being the copper."""
    shape = ('(layer "dielectric {n}"\n\t\t\t\t(type "{side} Solder Paste")\n'
             '\t\t\t\t(thickness 0)\n\t\t\t\t(material "FR4")\n\t\t\t\t(epsilon_r 4.5)\n'
             '\t\t\t\t(loss_tangent 0.02)')
    resaved = _edited(
        jlc_board, tmp_path,
        ('(layer "F.Paste"\n\t\t\t\t(type "Top Solder Paste")',
         shape.format(n=1, side="Top"), 1),
        ('(layer "B.Paste"\n\t\t\t\t(type "Bottom Solder Paste")',
         shape.format(n=5, side="Bottom"), 1))
    assert resaved.read_text().count("(thickness 0)") == 2
    assert parse_stackup(resaved) == parse_stackup(jlc_board)
    assert _masks(resaved) == (JLC, JLC)
    assert mask_warnings(parse_stackup(resaved)) == []


@needs_kicad
def test_a_kicad_resave_keeps_the_second_thickness(jlc_board, tmp_path):
    saved = _edited(jlc_board, tmp_path)
    subprocess.run([_KICAD_CLI, "pcb", "upgrade", "--force", str(saved)],
                   capture_output=True, timeout=120, check=True)
    text = saved.read_text()
    assert text != jlc_board.read_text()            # KiCad did rewrite the file
    assert text.count(OURS) == 2
    assert _masks(saved) == (JLC, JLC)
    assert mask_warnings(parse_stackup(saved)) == []
    assert RESULT_KEY not in analyze_impedance(saved)


@needs_kicad
def test_a_kicad_resave_of_an_edited_board_still_warns(jlc_board, tmp_path):
    saved = _edited(jlc_board, tmp_path, (OURS, '(material "Dry Film")', 0))
    subprocess.run([_KICAD_CLI, "pcb", "upgrade", "--force", str(saved)],
                   capture_output=True, timeout=120, check=True)
    found = mask_warnings(parse_stackup(saved))
    assert [(w["layer"], w["material"]) for w in found] == [
        ("F.Mask", "Dry Film"), ("B.Mask", "Dry Film")]
