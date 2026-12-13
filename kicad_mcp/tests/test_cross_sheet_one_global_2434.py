"""SR-2434 — a hierarchy's sub-sheets take the single sheet's one-global-label path, and a
wire escape no longer runs through a neighbouring pin's flag.

Before: ``build_multi_sheet_project`` styled every SR-545-promoted sheet-local net
``global`` — the ``"all"`` mode SR-1797 measured worse on 17 of 21 builds — and never
passed ``one_global_nets``; ``single_sheet_global_labels`` was ignored on a hierarchy.
And on 4 of the 9 ``tests/datasets/cross_sheet`` sub-sheets the escape of a wire
leaving the pin under a cross-sheet flag ran one grid off the pin column, straight
through the flag's outline (``wire_across_label_flag``, the eyeball lens's SOFT), while
the same spec built flat was clean.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring.project_builder import build_project
from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.schematic_inspect import _lens_kwargs

DS = Path(__file__).parent / "datasets/cross_sheet"
FIXTURES = sorted(p.name.replace(".spec.json", "") for p in DS.glob("*.spec.json"))
# SR-2495: rp2040_flash_gpio (SR-2436) drew 15 different-net wire-across-flag crossings
# until the solve was told which promoted nets ship as a flag; it is gated with the rest.
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
EYE = _lens_kwargs("eyeball", detect_net_merge=True, detect_annotation_stack=False)


def _spec(name: str) -> dict:
    return json.loads((DS / f"{name}.spec.json").read_text())


def _labels(sch: Path) -> dict[str, list[str]]:
    """``{net: [kind, ...]}`` of every label on the sheet."""
    out: dict[str, list[str]] = {}
    for kind, name in re.findall(r'^\t\((label|global_label|hierarchical_label) "([^"]+)"',
                                 sch.read_text(), re.MULTILINE):
        out.setdefault(name, []).append(kind)
    return out


def _across(sch: Path) -> list[str]:
    sc = score_schematic(sch, **EYE)
    return [v.description for v in sc.lethal + sc.hard + sc.soft + sc.cosmetic
            if v.kind.value == "wire_across_label_flag"]


@needs_cli
@pytest.mark.parametrize("name", FIXTURES)
def test_no_sub_sheet_draws_a_flag_across_a_wire_and_the_promotion_is_one_label(tmp_path, name):
    """The gate: 0 ``wire_across_label_flag`` per sub-sheet with the lens on, and each
    promoted sheet-local net carries exactly one ``global_label``."""
    res = build_project(_spec(name), str(tmp_path), project_name=name)
    assert "wire_across_flags" not in res, res.get("wire_across_flags")
    cross = set(res["cross_sheet_nets"])
    for sub in res["sub_sheets"]:
        sch = Path(sub["path"])
        assert _across(sch) == [], f"{name}/{sub['name']}"
        report = sub.get("one_global_label")
        if report is None:
            continue                         # a sheet with no sheet-local net to promote
        assert report["guard"] == "passed" and not report.get("reverted"), report
        kinds = _labels(sch)
        for net in report["promoted"]:
            assert net not in cross
            assert kinds[net].count("global_label") == 1, (net, kinds[net])


@needs_cli
def test_the_knob_is_honoured_per_sheet(tmp_path):
    """``"all"`` is the pre-SR-2434 emission (every label of the net a flag), ``False``
    leaves the sheet-local net plain, and a bad value is refused as on a single sheet.
    The cross-sheet net keeps its flag on both sheets whatever the knob says."""
    spec = _spec("mixed_local_and_global")
    kinds_by_mode = {}
    for mode in ("all", False):
        out = tmp_path / str(mode)
        res = build_project(spec, str(out), project_name="m", single_sheet_global_labels=mode)
        sub = next(s for s in res["sub_sheets"] if s["name"] == "sheet_a")
        assert "one_global_label" not in sub
        kinds_by_mode[mode] = _labels(Path(sub["path"]))
        assert "global_label" in kinds_by_mode[mode]["SIG_AB"]
    assert set(kinds_by_mode["all"]["SIG_LOCAL_A"]) == {"global_label"}
    assert "global_label" not in kinds_by_mode[False].get("SIG_LOCAL_A", [])
    with pytest.raises(ValueError, match="single_sheet_global_labels"):
        build_project(spec, str(tmp_path / "bad"), project_name="m",
                      single_sheet_global_labels="some")


def test_the_mode_table():
    from kicad_mcp.authoring.sch.hierarchy import sheet_local_promotion_mode
    assert sheet_local_promotion_mode("one") == "one"
    assert sheet_local_promotion_mode(True) == "all"
    assert sheet_local_promotion_mode("all") == "all"
    assert sheet_local_promotion_mode(False) is False
    with pytest.raises(ValueError):
        sheet_local_promotion_mode("some")


def test_one_global_nets_for_sheet_is_this_sheets_share():
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.hierarchy import one_global_nets_for_sheet
    circuit = parse_spec(_spec("mixed_local_and_global"), strict=False)
    one = {"SIG_LOCAL_A", "SIG_LOCAL_B"}
    assert one_global_nets_for_sheet(circuit, one, {"U1", "R1"}) == {"SIG_LOCAL_A": "bidirectional"}
    assert one_global_nets_for_sheet(circuit, one, {"U2", "R2"}) == {"SIG_LOCAL_B": "bidirectional"}
    assert one_global_nets_for_sheet(circuit, set(), {"U1", "R1"}) is None


# --- the flag outline the router reserves -------------------------------------------

def _two_pin_circuit():
    from kicad_mcp.authoring.pcb_writer import parse_spec
    return parse_spec({
        "parts": [{"ref": "U1", "value": "X", "footprint": "SOIC-8"},
                  {"ref": "R1", "value": "1k", "footprint": "0603"}],
        "nets": [{"name": "SIG", "nodes": [["U1", "1"]]},
                 {"name": "LOAD", "nodes": [["U1", "2"], ["R1", "1"]]}],
    }, strict=False)


def _pin_xy(ref, pad):
    return {("U1", "1"): (10.0, 10.0), ("U1", "2"): (10.0, 12.54),
            ("R1", "1"): (40.0, 12.54)}.get((ref, pad))


def _pin_outward(ref, pad):
    return (-1.0, 0.0) if ref == "U1" else (0.0, -1.0)


def test_the_flag_outline_is_reserved_only_for_a_hex_single_pin_label_net():
    from kicad_mcp.authoring.sch_gd.layer1_geometry.flag_keepout import single_pin_flag_keepouts
    circuit = _two_pin_circuit()
    render = {"SIG": "label", "LOAD": "wire"}
    assert single_pin_flag_keepouts(circuit, render, frozenset(), _pin_xy, _pin_outward) == {}
    out = single_pin_flag_keepouts(circuit, render, frozenset({"SIG"}), _pin_xy, _pin_outward)
    assert set(out) == {"SIG"}
    x0, y0, x1, y1 = out["SIG"]
    # grows LEFT from the pin tip (text outward), at least a stub plus the hex glyph deep,
    # and no wider than a pin row either side of the pin.
    assert x1 == pytest.approx(10.0, abs=0.3) and x0 < 10.0 - 2.54 - 3.3
    assert y0 < 10.0 < y1 and (y1 - y0) < 2.6
    # a hex net rendered as a WIRE, or with two pins here, reserves nothing
    assert single_pin_flag_keepouts(circuit, {"SIG": "label", "LOAD": "wire"},
                                    frozenset({"LOAD"}), _pin_xy, _pin_outward) == {}


def test_the_escape_lengths_follow_the_longest_outline():
    from kicad_mcp.authoring.sch_gd.ir import Geometry
    from kicad_mcp.authoring.sch_gd.layer1_geometry.flag_keepout import (
        flag_escape_lengths,
        with_flag_keepouts,
    )
    g = Geometry()
    assert flag_escape_lengths(g) == (1.27,)
    bodies = {"U1": (0.0, 0.0, 5.0, 5.0)}
    assert with_flag_keepouts(bodies, g) is bodies
    g.flag_keepouts = {"SIG": (0.0, 0.0, 10.78, 2.54)}
    assert flag_escape_lengths(g) == (1.27, 9 * 1.27)
    assert with_flag_keepouts(bodies, g) == {**bodies, "__flag__SIG": (0.0, 0.0, 10.78, 2.54)}


def test_the_escape_fan_is_unchanged_at_one_length_and_longer_after():
    from kicad_mcp.authoring.sch_gd.layer1_geometry.escape_candidates import _escape_candidates
    a, b, esc = (10.0, 10.0), (40.0, 20.0), (-1.0, 0.0)
    one = list(_escape_candidates(a, b, esc, None))
    assert one == list(_escape_candidates(a, b, esc, None, (1.27,)))
    assert any(c[1] == (8.73, 10.0) for c in one)
    both = list(_escape_candidates(a, b, esc, None, (1.27, 11.43)))
    assert both[:len(one)] == one
    assert any(c[1] == (-1.43, 10.0) for c in both)


def test_a_sub_sheets_single_pin_promoted_nets_are_flags_to_the_solve():
    """SR-2495: a promoted sheet-local net with one pin on a SUB-sheet is sized and kept
    out as the flag it will ship as; a two-pin one is not (the promotion picks which
    label), and a single sheet gets nothing (SR-2135 measured the re-sizing there)."""
    from kicad_mcp.authoring.sch.gd_bridge import _sub_sheet_single_pin_flag_nets
    circuit = _two_pin_circuit()
    promoted = {"SIG": "bidirectional", "LOAD": "bidirectional"}
    assert _sub_sheet_single_pin_flag_nets(circuit, promoted, sub_sheet=True) == {"SIG"}
    assert _sub_sheet_single_pin_flag_nets(circuit, promoted, sub_sheet=False) == frozenset()
    assert _sub_sheet_single_pin_flag_nets(circuit, None, sub_sheet=True) == frozenset()
    assert _sub_sheet_single_pin_flag_nets(
        circuit, {"LOAD": "bidirectional"}, sub_sheet=True) == frozenset()


# --- the netlist guard on a sub-sheet -----------------------------------------------

def test_a_sub_sheets_instances_are_re_rooted_for_the_netlist(tmp_path):
    """KiCad drops every net nothing names from a sub-sheet it loads on its own (its
    instances sit under the project's root); the netlist the promotion guards with
    re-roots them at the file's uuid. A root sheet is untouched."""
    from kicad_mcp.authoring.sch.one_global_label import _as_own_root
    sub = ('(kicad_sch\n\t(version 20250114)\n\t(uuid "aaaa")\n\t(symbol\n'
           '\t\t(uuid "bbbb")\n\t\t(instances\n\t\t\t(project "x"\n'
           '\t\t\t\t(path "/root/inst"\n\t\t\t\t\t(reference "R1")\n)))))\n')
    assert '(path "/aaaa"' in _as_own_root(sub) and '(path "/root/inst"' not in _as_own_root(sub)
    root = sub.replace("/root/inst", "/aaaa")
    assert _as_own_root(root) == root
    flat = '(kicad_sch\n\t(uuid "aaaa")\n\t(sheet_instances\n\t\t(path "/"\n\t\t\t(page "1")))\n)\n'
    assert _as_own_root(flat) == flat


# --- the build-result scan ------------------------------------------------------------

def test_the_scan_reports_a_flag_across_a_foreign_wire_per_sheet(tmp_path):
    from kicad_mcp.authoring.emit_scans import _scan_wires_across_flags
    from kicad_mcp.authoring.sch.emit import emit_global_label, emit_label, emit_wire_segment
    pin = (40.0, 20.0)
    blocks = [emit_wire_segment((50.0, 20.0), pin, "00000000-0000-4000-8000-000000000001"),
              emit_wire_segment((20.0, 22.54), (40.0, 22.54),
                                "00000000-0000-4000-8000-000000000002"),
              emit_label("AIN2", (20.0, 22.54), "00000000-0000-4000-8000-000000000800",
                         justify="right", rotation_deg=180),
              emit_global_label("AIN1", pin, "00000000-0000-4000-8000-000000000900",
                                rotation_deg=270, justify="right")]
    (tmp_path / "s.kicad_sch").write_text(
        "(kicad_sch\n" + "".join(b + "\n" for b in blocks) + ")\n")
    (tmp_path / "clean.kicad_sch").write_text(
        "(kicad_sch\n" + blocks[0] + "\n" + blocks[3] + "\n)\n")
    rep = _scan_wires_across_flags(tmp_path)
    assert rep["total"] == 1 and rep["different_net"] == 1
    assert rep["items"] == [{"sheet": "s.kicad_sch", "net": "AIN1", "over": "AIN2",
                             "different_net": True}]
    assert _scan_wires_across_flags(tmp_path / "nowhere") == {
        "total": 0, "different_net": 0, "items": []}
