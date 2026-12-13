"""SR-3225 — ``check_ampacity`` checks the vias on a net, not only its traces.

In the buck_5v_2a eval an agent ran ``check_ampacity_tool``, was told the 2 A
path passed, and the grader then failed one via at a 34.8 °C rise against a
20 °C budget: ``check_ampacity`` read ``pcb["tracks"]`` only, so the via barrel
— usually the narrowest copper on a power path — was never looked at. It now
runs :func:`check_via_ampacity` (the function the grader's ``via_ampacity``
check calls) on the same nets and folds the verdict in; a via it cannot size
or cannot assign a current to is *unchecked*, never passed.

Pure-synthetic ``.kicad_pcb`` text, no external binaries.
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

from kicad_mcp.analysis.pdn import check_ampacity, check_via_ampacity

REPO_ROOT = Path(__file__).resolve().parents[2]
BUDGET_C = 20.0


def _write_board(path: Path, *, drill_mm: float | None = 0.3, width_mm: float = 2.0,
                 stray_via: bool = False) -> Path:
    """R1.1 (F.Cu) → wide F.Cu trace → one through via → wide B.Cu trace → R2.1.

    At 2 A a 2 mm, 1 oz trace rises ~2 °C (well within 20 °C) while a 0.3 mm
    drill barrel rises ~50 °C: the eval's shape — traces pass, the via fails.
    ``stray_via`` adds a second via on the net that no copper joins to the rest.
    """
    drill = "" if drill_mm is None else f"(drill {drill_mm})"
    size = (drill_mm or 0.3) + 0.3

    def pad(ref, x, layer):
        return (
            f'\t(footprint "kicad_mcp:R_0603" (layer "F.Cu") (at {x} 50)\n'
            f'\t\t(property "Reference" "{ref}" (at 0 -1.5 0) (layer "F.SilkS"))\n'
            f'\t\t(pad "1" smd rect (at 0 0) (size 0.9 1) (layers "{layer}") (net 1 "VBUS")))')

    lines = [
        "(kicad_pcb", "\t(version 20241229)", '\t(generator "kicad_mcp_test")',
        "\t(general (thickness 1.6))", '\t(paper "A4")',
        ('\t(layers (0 "F.Cu" signal) (1 "In1.Cu" signal) (2 "In2.Cu" signal) '
         '(31 "B.Cu" signal) (44 "Edge.Cuts" user))'),
        '\t(net 0 "")', '\t(net 1 "VBUS")',
        pad("R1", 100, "F.Cu"), pad("R2", 110, "B.Cu"),
        f'\t(via (at 105 50) (size {size}) {drill} (layers "F.Cu" "B.Cu") (net 1))',
        f'\t(segment (start 100 50) (end 105 50) (width {width_mm}) (layer "F.Cu") (net 1))',
        f'\t(segment (start 105 50) (end 110 50) (width {width_mm}) (layer "B.Cu") (net 1))',
    ]
    if stray_via:
        lines.append(f'\t(via (at 130 70) (size {size}) {drill} '
                     f'(layers "F.Cu" "B.Cu") (net 1))')
    lines.append(")")
    path.write_text("\n".join(lines) + "\n")
    return path


_LOAD = {"source": {"ref": "R1", "pad": "1"},
         "sinks": [{"ref": "R2", "pad": "1", "current_a": 0.3}]}


def test_a_hot_via_fails_a_net_whose_traces_pass(tmp_path):
    """The eval's failure, reproduced: every trace is within budget, the via is
    not, and the roll-up the agent reads must say so."""
    pcb = _write_board(tmp_path / "buck.kicad_pcb")
    res = check_ampacity(pcb, {"VBUS": 2.0}, allowed_temp_rise_c=BUDGET_C)
    assert res["ok"], res
    assert res["traces_within_budget"] is True
    assert res["all_within_budget"] is False
    net = res["nets"][0]
    assert net["traces_within_budget"] is True
    assert net["all_within_budget"] is False
    assert net["vias"]["via_count"] == 1
    assert net["vias"]["hot_via_count"] == 1
    assert res["vias"]["checked"] is True
    (hot,) = res["vias"]["hot_vias"]
    assert hot["net"] == "VBUS"
    assert hot["at_mm"] == [105.0, 50.0]
    assert hot["drill_mm"] == 0.3
    assert hot["temp_rise_c"] > BUDGET_C
    assert res["worst_via"]["temp_rise_c"] == hot["temp_rise_c"]


def test_the_tool_and_the_grader_compute_the_same_via_rise(tmp_path):
    """The grader's via_ampacity row calls check_via_ampacity(pcb, currents,
    allowed_temp_rise_c=…); the folded result must carry exactly its number
    and verdict, so the agent sees what it will be graded on."""
    pcb = _write_board(tmp_path / "buck.kicad_pcb")
    tool = check_ampacity(pcb, {"VBUS": 2.0}, allowed_temp_rise_c=BUDGET_C)
    grader = check_via_ampacity(pcb, {"VBUS": 2.0}, allowed_temp_rise_c=BUDGET_C)
    assert grader["ok"], grader
    gnet = grader["nets"][0]
    assert tool["worst_via"] == grader["worst"]
    assert tool["nets"][0]["vias"]["all_within_budget"] is gnet["all_within_budget"] is False


def test_grader_scores_the_via_once(tmp_path):
    """The rubric's `ampacity` row stays trace-only (vias are its own
    `via_ampacity` row), so a hot via fails exactly one grader check."""
    sys.path.insert(0, str(REPO_ROOT / "evals"))
    import grade
    pcb = _write_board(tmp_path / "buck.kicad_pcb")
    nets = [{"pattern": "^VBUS$", "current_a": 2.0}]
    got = grade.grade_si(pcb, {
        "ampacity": {"nets": nets, "allowed_temp_rise_c": BUDGET_C},
        "via_ampacity": {"nets": nets, "allowed_temp_rise_c": BUDGET_C}})
    assert not got["pass"]
    failed = [c["check"] for c in got["checks"] if not c["pass"]]
    assert failed == ["via ampacity VBUS"], got["checks"]


def test_a_via_big_enough_for_the_current_passes(tmp_path):
    pcb = _write_board(tmp_path / "buck.kicad_pcb", drill_mm=1.0)
    res = check_ampacity(pcb, {"VBUS": 2.0}, allowed_temp_rise_c=BUDGET_C)
    assert res["all_within_budget"] is True
    assert res["vias"]["hot_vias"] == []
    assert res["vias"]["unchecked_vias"] == []
    assert res["vias"]["vias_checked"] == 1


def test_a_via_with_no_drill_is_unchecked_never_passed(tmp_path):
    pcb = _write_board(tmp_path / "buck.kicad_pcb", drill_mm=None)
    res = check_ampacity(pcb, {"VBUS": 2.0}, allowed_temp_rise_c=BUDGET_C)
    assert res["traces_within_budget"] is True
    assert res["all_within_budget"] is None
    assert res["nets"][0]["all_within_budget"] is None
    (unc,) = res["vias"]["unchecked_vias"]
    assert unc["net"] == "VBUS"
    assert "drill" in unc["unchecked_reason"]
    assert any("unchecked" in w for w in res["warnings"])


def test_a_via_the_solve_never_reaches_is_unchecked_not_zero_amps(tmp_path):
    """Under `loads`, a via no copper joins to the source used to be reported
    at 0 A — a free pass. Its current is undetermined, so it is unchecked."""
    pcb = _write_board(tmp_path / "buck.kicad_pcb", drill_mm=1.0, stray_via=True)
    vres = check_via_ampacity(pcb, loads={"VBUS": _LOAD},
                              allowed_temp_rise_c=BUDGET_C)
    assert vres["ok"], vres
    by_at = {tuple(v["at_mm"]): v for v in vres["nets"][0]["vias"]}
    stray = by_at[(130.0, 70.0)]
    assert stray["current_a"] is None
    assert stray["current_unknown"] is True
    assert stray["within_budget"] is None
    assert by_at[(105.0, 50.0)]["within_budget"] is True
    assert vres["nets"][0]["unchecked_vias"] == [stray]

    res = check_ampacity(pcb, loads={"VBUS": _LOAD}, allowed_temp_rise_c=BUDGET_C)
    assert res["all_within_budget"] is None
    assert [v["at_mm"] for v in res["vias"]["unchecked_vias"]] == [[130.0, 70.0]]


def test_include_vias_false_is_the_old_trace_only_check(tmp_path):
    pcb = _write_board(tmp_path / "buck.kicad_pcb")
    res = check_ampacity(pcb, {"VBUS": 2.0}, allowed_temp_rise_c=BUDGET_C,
                         include_vias=False)
    assert res["all_within_budget"] is True
    assert res["vias"] == {"checked": False, "reason": "include_vias=False"}
    assert "vias" not in res["nets"][0]
    assert "worst_via" not in res


def test_the_mcp_tool_checks_vias_and_says_so():
    """The tool forwards include_vias / via_plating_um and its description (what
    the agent reads to pick and trust it) says vias are checked. Read from the
    source: the tools module needs the MCP runtime to import."""
    src = (REPO_ROOT / "packages" / "silkroute" / "src" / "silkroute" / "server" / "tools"
           / "signal_integrity.py").read_text()
    fn = next(n for n in ast.parse(src).body
              if isinstance(n, ast.FunctionDef) and n.name == "check_ampacity_tool")
    params = {a.arg: d for a, d in zip(fn.args.args[-len(fn.args.defaults):],
                                       fn.args.defaults, strict=True)}
    assert ast.literal_eval(params["include_vias"]) is True
    doc = ast.get_docstring(fn)
    assert "TRACES AND VIAS" in doc
    assert "unchecked_vias" in doc and "hot_vias" in doc
    call = next(n for n in ast.walk(fn) if isinstance(n, ast.Call)
                and getattr(n.func, "id", None) == "check_ampacity")
    assert {k.arg for k in call.keywords} >= {"include_vias", "via_plating_um"}
