"""Phase 16 Thread C (slice 2) — gate routing with crosstalk spacing.

The validated crosstalk spacing (slice 1) becomes an enforceable routing
constraint: aggressor (high-dV/dt: clock / switch-node) ↔ victim (sensitive:
reset / feedback) nets get a KiCad ``.kicad_dru`` clearance rule. KiCad
``pcb drc`` loads ``<board>.kicad_dru`` and enforces it (verified here), so the
rule actually gates routing. ``build_project(crosstalk_rules=True)`` writes the
sidecar; default-off writes none.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.circuit_to_netgraph import circuit_to_netgraph
from kicad_mcp.analysis.annotate import annotate
from kicad_mcp.analysis.layout_rules import (
    derive_crosstalk_rules, render_crosstalk_dru,
)
from kicad_mcp.analysis.impedance import (
    parse_stackup, crosstalk_spacing_for_layer,
)
from kicad_mcp.cli import KiCadCli


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


def _graph(nets, parts=None):
    parts = parts or [
        {"ref": f"R{i}", "value": "1k", "footprint": "0402", "symbol": "Device:R"}
        for i in range(1, 7)
    ]
    g = circuit_to_netgraph(parse_spec({"parts": parts, "nets": nets}))
    annotate(g)
    return g


# --- classification --------------------------------------------------------

def test_clock_aggressor_vs_reset_feedback_victim():
    g = _graph([
        {"name": "CLK", "nodes": [["R1", "1"], ["R2", "1"]]},
        {"name": "RESET", "nodes": [["R3", "1"], ["R4", "1"]]},
        {"name": "AMP_FB", "nodes": [["R5", "1"], ["R6", "1"]]},  # feedback (signal)
        {"name": "DATA0", "nodes": [["R1", "2"], ["R3", "2"]]},
    ])
    rules = derive_crosstalk_rules(g, min_spacing_mm=0.5)
    pairs = {(r.aggressor, r.victim) for r in rules}
    assert ("CLK", "RESET") in pairs
    assert ("CLK", "AMP_FB") in pairs
    # the plain data net is neither aggressor nor victim
    assert not any("DATA0" in (r.aggressor, r.victim) for r in rules)
    assert all(r.min_spacing_mm == 0.5 for r in rules)


def test_no_rules_without_a_pair():
    only_aggr = _graph([{"name": "CLK", "nodes": [["R1", "1"], ["R2", "1"]]}])
    assert derive_crosstalk_rules(only_aggr, min_spacing_mm=0.5) == []
    only_vic = _graph([{"name": "RESET", "nodes": [["R1", "1"], ["R2", "1"]]}])
    assert derive_crosstalk_rules(only_vic, min_spacing_mm=0.5) == []


def test_nonpositive_spacing_no_rules():
    g = _graph([
        {"name": "CLK", "nodes": [["R1", "1"], ["R2", "1"]]},
        {"name": "RESET", "nodes": [["R3", "1"], ["R4", "1"]]},
    ])
    assert derive_crosstalk_rules(g, min_spacing_mm=0.0) == []


# --- .kicad_dru rendering --------------------------------------------------

def test_render_dru_well_formed():
    from kicad_mcp.analysis.layout_rules import CrosstalkRule
    dru = render_crosstalk_dru([CrosstalkRule("CLK", "RESET", 0.47, "why")])
    assert dru.startswith("(version 1)")
    assert "(rule \"xtalk_CLK_RESET\"" in dru
    assert "A.NetName == 'CLK' && B.NetName == 'RESET'" in dru
    assert "(constraint clearance (min 0.47mm))" in dru


def test_render_dru_empty_is_valid():
    assert render_crosstalk_dru([]).strip() == "(version 1)"


# --- KiCad enforces it (the proof it gates routing) ------------------------

def _board_with_close_pair(path: Path, gap_mm: float):
    """A board with a CLK pad and a RESET pad ``gap_mm`` apart edge-to-edge."""
    x_b = 10 + 0.5 + gap_mm + 0.5  # 0.5mm pads: edge gap = gap_mm
    body = f"""(kicad_pcb
\t(version 20241229)
\t(generator "t")
\t(general (thickness 1.6))
\t(paper "A4")
\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
\t(net 0 "")
\t(net 1 "CLK")
\t(net 2 "RESET")
\t(footprint "f:A" (layer "F.Cu") (at 10 10)
\t\t(pad "1" smd rect (at 0 0) (size 0.5 0.5) (layers "F.Cu") (net 1 "CLK")))
\t(footprint "f:B" (layer "F.Cu") (at {x_b} 10)
\t\t(pad "1" smd rect (at 0 0) (size 0.5 0.5) (layers "F.Cu") (net 2 "RESET")))
\t(gr_rect (start 0 0) (end 40 20) (stroke (width 0.1) (type solid)) (layer "Edge.Cuts"))
)
"""
    path.write_text(body)
    return path


def test_dru_is_enforced_by_drc(cli: KiCadCli, tmp_path: Path):
    from kicad_mcp.analysis.layout_rules import CrosstalkRule
    pcb = _board_with_close_pair(tmp_path / "b.kicad_pcb", gap_mm=1.0)

    # no rule → the 1 mm gap clears the default clearance
    clean = cli.drc(pcb, report_path=tmp_path / "d0.json", schematic_parity=False,
                    allow_builtin_rules=True)
    assert [v for v in clean.report["violations"] if v["severity"] == "error"] == []

    # add a 3 mm crosstalk rule → the 1 mm gap now violates it
    (tmp_path / "b.kicad_dru").write_text(
        render_crosstalk_dru([CrosstalkRule("CLK", "RESET", 3.0, "x")]))
    flagged = cli.drc(pcb, report_path=tmp_path / "d1.json", schematic_parity=False,
                      allow_builtin_rules=True)
    errs = [v for v in flagged.report["violations"] if v["severity"] == "error"]
    assert any(v["type"] == "clearance" for v in errs), errs


def test_provenance_comment_does_not_break_kicads_dru_parser(cli: KiCadCli,
                                                             tmp_path: Path):
    """SR-702 renders the coupling model as a `#` comment above each rule. If
    KiCad's DRU parser choked on that, provenance would silently disable the
    clearance rule it annotates — a worse outcome than having no provenance.
    So assert the annotated rule is still ENFORCED, not merely accepted."""
    from kicad_mcp.analysis.layout_rules import CrosstalkRule
    pcb = _board_with_close_pair(tmp_path / "b.kicad_pcb", gap_mm=1.0)
    rule = CrosstalkRule(
        "CLK", "RESET", 3.0, "x",
        provenance=("[width_aware model] ⚠ the resulting geometry is "
                    "outside the measured envelope — w_over_h=0.131"))
    dru_text = render_crosstalk_dru([rule])
    assert dru_text.count("#") == 1, dru_text
    (tmp_path / "b.kicad_dru").write_text(dru_text)

    flagged = cli.drc(pcb, report_path=tmp_path / "d.json",
                      schematic_parity=False, allow_builtin_rules=True)
    errs = [v for v in flagged.report["violations"] if v["severity"] == "error"]
    assert any(v["type"] == "clearance" for v in errs), (
        f"the commented rule must still be enforced; got {errs}")


# --- build_project wiring --------------------------------------------------

# SR-1729: these builds used to pass ``parse_spec(...)`` and rode ``engine="auto"``'s SILENT
# fallback to the legacy schematic writer. Only the board side matters here, so they are
# ``schematic=False`` builds of the dict now — sub-second, no schematic engine at all.
def _spec(board_layers=2):
    return {
        "parts": [
            {"ref": f"R{i}", "value": "1k", "footprint": "0402", "symbol": "Device:R"}
            for i in range(1, 5)
        ],
        "nets": [
            {"name": "CLK", "nodes": [["R1", "1"], ["R2", "1"]]},
            {"name": "RESET", "nodes": [["R3", "1"], ["R4", "1"]]},
            {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"], ["R3", "2"], ["R4", "2"]]},
        ],
        "board": {"layers": board_layers, "size_mm": [40.0, 30.0]},
    }


def test_build_project_writes_dru(tmp_path: Path):
    res = build_project(_spec(), tmp_path, project_name="amp", schematic=False,
                        crosstalk_rules=True)
    dru = tmp_path / "amp.kicad_dru"
    assert dru.exists()
    assert res["files"]["dru"] == str(dru)
    text = dru.read_text()
    assert "A.NetName == 'CLK' && B.NetName == 'RESET'" in text
    # spacing matches the stackup-derived value for F.Cu
    stack = parse_stackup(tmp_path / "amp.kicad_pcb")
    s = crosstalk_spacing_for_layer(stack, "F.Cu", 0.1)
    assert f"(min {s:.4g}mm)" in text


def test_build_project_default_no_dru(tmp_path: Path):
    res = build_project(_spec(), tmp_path, project_name="amp", schematic=False)
    assert not (tmp_path / "amp.kicad_dru").exists()
    assert res["files"].get("dru") is None


def test_emit_crosstalk_dru_helper_none_without_pair(tmp_path: Path):
    # board with a clock but no victim → no rules → no file
    spec = {
        "parts": [{"ref": "R1", "value": "1k", "footprint": "0402", "symbol": "Device:R"},
                  {"ref": "R2", "value": "1k", "footprint": "0402", "symbol": "Device:R"}],
        "nets": [{"name": "CLK", "nodes": [["R1", "1"], ["R2", "1"]]},
                 {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"]]}],
        "board": {"layers": 2, "size_mm": [20.0, 20.0]},
    }
    build_project(spec, tmp_path, project_name="p", schematic=False, crosstalk_rules=True)
    assert not (tmp_path / "p.kicad_dru").exists()


# ---------------------------------------------------------------------------
# crosstalk_model selector, end to end through build_project — issue SR-702
# ---------------------------------------------------------------------------

def test_default_model_dru_is_byte_identical(tmp_path: Path):
    """The default path must not move. Four spellings, one file.

    SR-590 added ``crosstalk_extrapolate`` and an envelope gate in front of the
    clearance; the ``ipc`` default has no measured envelope to leave, so it
    must not reach the gate in either flag position.
    """
    texts = []
    for i, kw in enumerate(({}, {"crosstalk_model": "ipc"},
                            {"crosstalk_extrapolate": True},
                            {"crosstalk_model": "ipc",
                             "crosstalk_extrapolate": True})):
        out = tmp_path / f"v{i}"
        build_project(_spec(), out, project_name="amp", schematic=False,
                      crosstalk_rules=True, **kw)
        texts.append((out / "amp.kicad_dru").read_text())
    assert len(set(texts)) == 1, texts
    # ...and the historical rationale carries no model tag and no SR-590 verdict.
    assert "model]" not in texts[0]
    assert "envelope" not in texts[0]


def _dru_spacing(text):
    return float(re.search(r"\(min ([0-9.]+)mm\)", text).group(1))


def test_model_choice_changes_the_enforced_dru_clearance(tmp_path: Path):
    """The whole point: a different measured model writes a different
    enforceable clearance, and the file records which one produced it.

    On the 4-layer stackup (h = 0.1 mm to In1.Cu, 0.2 mm default track) the
    implied w/h = 2.0 and s/h ~ 0.6-1.0 sit INSIDE both measured envelopes, so
    SR-590's gate stays out of the way and each model sizes its own number. The
    2-layer fixture this used to run on is w/h = 0.13 — outside every envelope
    — and now falls back; see
    ``test_out_of_envelope_model_is_refused_and_sized_from_ipc_instead``.
    """
    made = {}
    for model in ("ipc", "calibrated", "width_aware"):
        out = tmp_path / model
        build_project(_spec(board_layers=4), out,
                      project_name="amp", schematic=False,
                      crosstalk_rules=True, crosstalk_model=model)
        made[model] = (out / "amp.kicad_dru").read_text()

    # The width-BLIND calibrated terms are strictly less pessimistic than IPC,
    # so they always ask for less room.
    assert _dru_spacing(made["ipc"]) > _dru_spacing(made["calibrated"])
    assert len({_dru_spacing(t) for t in made.values()}) == 3

    # Only a non-default model is tagged; IPC output stays as it always was.
    assert "model]" not in made["ipc"]
    for model in ("calibrated", "width_aware"):
        assert f"[{model} model]" in made[model], made[model]
    for text in made.values():
        assert "A.NetName == 'CLK' && B.NetName == 'RESET'" in text
        # in-envelope: nothing was refused, nothing extrapolated.
        assert "REFUSED" not in text and "EXTRAPOLATED" not in text


def test_width_aware_is_not_uniformly_less_pessimistic_than_ipc(tmp_path: Path):
    """MEASURED, and a trap worth pinning: `A(w/h) = 0.2067·(w/h)^-0.4817` RISES
    as traces narrow, so on this fixture (w/h ~ 0.13, a thin default track over
    a thick 2-layer core) the width-aware model predicts MORE coupling than IPC
    and demands MORE spacing — the opposite of the microstrip headline.

    That geometry is far outside the measured w/h ∈ [0.5, 2.0] envelope, which
    is exactly why the rule carries the extrapolation warning. Enrolling this
    model by default would therefore TIGHTEN clearances on thin-track boards,
    not relax them — a fact any enrollment decision has to start from.

    SR-590: reaching that extrapolated number now takes ``crosstalk_extrapolate``
    — the measurement is unchanged, but it is no longer what an unqualified
    ``crosstalk_model="width_aware"`` writes into the board."""
    build_project(_spec(), tmp_path / "wa", project_name="amp", schematic=False,
                  crosstalk_rules=True, crosstalk_model="width_aware",
                  crosstalk_extrapolate=True)
    build_project(_spec(), tmp_path / "ipc", project_name="amp", schematic=False,
                  crosstalk_rules=True, crosstalk_model="ipc")
    wa = (tmp_path / "wa" / "amp.kicad_dru").read_text()
    ipc = (tmp_path / "ipc" / "amp.kicad_dru").read_text()

    assert _dru_spacing(wa) > _dru_spacing(ipc)
    assert "outside the measured envelope" in wa
    assert "w_over_h" in wa
    # ...and the conservative default said nothing, because it extrapolates
    # nothing: the IPC form has no width term to leave its envelope.
    assert "outside the measured envelope" not in ipc


def test_width_aware_dru_matches_the_reported_spacing(tmp_path: Path):
    """The number in the file is the number the model says — no rounding
    surprise between the report and the rendered rule.

    SR-590: measured on the IN-ENVELOPE 4-layer fixture, so what is compared is
    the width-aware number actually written. On the 2-layer fixture this used
    to run on, the file now (correctly) carries the IPC fallback instead."""
    spec = _spec(board_layers=4)
    build_project(spec, tmp_path, project_name="amp", schematic=False,
                  crosstalk_rules=True, crosstalk_model="width_aware")
    text = (tmp_path / "amp.kicad_dru").read_text()
    stack = parse_stackup(tmp_path / "amp.kicad_pcb")
    from kicad_mcp.analysis.impedance import crosstalk_spacing_report
    from kicad_mcp.authoring.board_spec import resolve_design_rules
    w = resolve_design_rules(parse_spec(spec).board).default_track_width_mm
    rep = crosstalk_spacing_report(stack, "F.Cu", 0.1, model="width_aware",
                                   width_mm=w)
    assert rep["model"] == "width_aware"
    assert f"(min {rep['spacing_mm']:.4g}mm)" in text


def test_dru_records_an_envelope_warning_rather_than_hiding_it(tmp_path: Path):
    """A geometry outside the measured grid still gets a rule — refusing to
    route the board would be worse — but the .kicad_dru says so."""
    from kicad_mcp.analysis.layout_rules import (
        crosstalk_dru_rules,
        derive_crosstalk_rules,
    )

    g = _graph([
        {"name": "CLK", "nodes": [["R1", "1"], ["R2", "1"]]},
        {"name": "RESET", "nodes": [["R3", "1"], ["R4", "1"]]},
    ])
    rules = derive_crosstalk_rules(
        g, min_spacing_mm=0.5, model="width_aware",
        warnings=[("the resulting geometry is outside the measured "
                   "envelope — w_over_h=0.200 outside the measured "
                   "[0.5, 2.0]")])
    assert len(rules) == 1
    assert "[width_aware model]" in rules[0].rationale
    assert "⚠" in rules[0].rationale
    assert "outside the measured envelope" in rules[0].rationale
    assert "outside the measured envelope" in "\n".join(crosstalk_dru_rules(rules))


# ---------------------------------------------------------------------------
# the envelope gate — issue SR-590
#
# The models were CALIBRATED over a bounded (s/h, w/h) grid. Outside it they
# extrapolate, and `crosstalk_spacing_report` has always said so — but nothing
# branched on the verdict, so an unvalidated model still wrote an enforceable
# router clearance into the .kicad_dru. These pin the branch.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("model", ["calibrated", "width_aware"])
def test_out_of_envelope_model_is_refused_and_sized_from_ipc_instead(
        tmp_path: Path, model: str):
    """The 2-layer fixture is w/h = 0.13 — a thin default track over a 1.53 mm
    core, outside BOTH measured envelopes (w/h ∈ [0.5, 2.0] microstrip). The
    clearance must come from the model that has no envelope to leave."""
    out = tmp_path / model
    res = build_project(_spec(), out, project_name="amp", schematic=False,
                        crosstalk_rules=True, crosstalk_model=model)
    ipc_out = tmp_path / "ipc"
    build_project(_spec(), ipc_out, project_name="amp", schematic=False,
                  crosstalk_rules=True, crosstalk_model="ipc")

    text = (out / "amp.kicad_dru").read_text()
    ipc_text = (ipc_out / "amp.kicad_dru").read_text()
    # the ENFORCED number is the IPC one, not the extrapolated one
    assert _dru_spacing(text) == _dru_spacing(ipc_text)
    # ...and it is not tagged with a model it did not use
    assert f"[{model} model]" not in text

    # the rationale names the model, the geometry, and the envelope it left
    assert "REFUSED" in text
    assert f"crosstalk_model={model!r}" in text
    assert "w/h=0.1307" in text and "kind=microstrip" in text
    assert "[0.5, 2.0]" in text
    assert "crosstalk_extrapolate=True" in text, "the escape hatch is named"

    # ...and the structured verdict rides in the result, not only in a comment
    gate = res["crosstalk"]["envelope_gate"]
    assert gate["within"] is False
    assert gate["action"] == "fallback_to_ipc"
    assert gate["model_requested"] == model and gate["model"] == "ipc"
    assert gate["w_over_h"] == pytest.approx(0.1307, abs=1e-3)
    assert gate["spacing_mm_requested_model"] != gate["spacing_mm"]
    assert any(v.startswith("w_over_h=") for v in gate["violations"])
    assert gate["warning"] in res["warnings"], \
        "the refusal must reach the one warnings list a caller reads"


@pytest.mark.parametrize("model", ["calibrated", "width_aware"])
def test_in_envelope_geometry_is_untouched_by_the_envelope_gate(
        tmp_path: Path, model: str):
    """Negative control. The 4-layer stackup (h = 0.1 mm, 0.2 mm track) is
    w/h = 2.0, s/h ~ 0.6-1.0 — inside the measured grid. The requested model
    sizes the rule, nothing is warned, nothing falls back."""
    out = tmp_path / model
    res = build_project(_spec(board_layers=4), out,
                        project_name="amp", schematic=False, crosstalk_rules=True,
                        crosstalk_model=model)
    ipc_out = tmp_path / "ipc"
    build_project(_spec(board_layers=4), ipc_out,
                  project_name="amp", schematic=False, crosstalk_rules=True,
                  crosstalk_model="ipc")

    text = (out / "amp.kicad_dru").read_text()
    assert _dru_spacing(text) != _dru_spacing((ipc_out / "amp.kicad_dru").read_text())
    assert f"[{model} model]" in text
    assert "REFUSED" not in text and "EXTRAPOLATED" not in text

    gate = res["crosstalk"]["envelope_gate"]
    assert gate["within"] is True and gate["action"] == "none"
    assert gate["model"] == model
    assert res["crosstalk"]["warnings"] == []
    assert not [w for w in res["warnings"] if "crosstalk" in w]


def test_extrapolate_opt_in_restores_the_pre_590_number_and_still_warns(
        tmp_path: Path):
    """The escape hatch is real (the extrapolated model sizes the rule again)
    and is not a silence switch — the verdict still rides in the file and in
    the result."""
    res = build_project(_spec(), tmp_path, project_name="amp", schematic=False,
                        crosstalk_rules=True, crosstalk_model="width_aware",
                        crosstalk_extrapolate=True)
    text = (tmp_path / "amp.kicad_dru").read_text()
    assert "[width_aware model]" in text
    assert "EXTRAPOLATED" in text and "outside the measured envelope" in text

    gate = res["crosstalk"]["envelope_gate"]
    assert gate["within"] is False and gate["action"] == "extrapolated"
    assert gate["model"] == "width_aware"
    assert _dru_spacing(text) == pytest.approx(gate["spacing_mm"], abs=5e-4)
    assert gate["warning"] in res["warnings"]
    # exactly one notice about the envelope — the gate's verdict supersedes the
    # bare "geometry is outside" string rather than doubling it.
    assert len([w for w in res["crosstalk"]["warnings"]
                if "outside the measured envelope" in w]) == 1


def test_stripline_calibrated_fallback_survives_the_envelope_gate(tmp_path: Path):
    """A model that ALREADY degraded to 'ipc' (calibrated has no width-blind
    stripline form) has nothing left to refuse — and its own warning must not
    be eaten by the gate."""
    from kicad_mcp.analysis.impedance import StackLayer, crosstalk_spacing_report
    from kicad_mcp.authoring.net_settings import _crosstalk_envelope_gate

    stack = [
        StackLayer(name="F.Cu", kind="copper", thickness_mm=0.035, eps_r=None),
        StackLayer(name="d1", kind="dielectric", thickness_mm=0.1, eps_r=4.5),
        StackLayer(name="In1.Cu", kind="copper", thickness_mm=0.035, eps_r=None),
        StackLayer(name="d2", kind="dielectric", thickness_mm=1.2, eps_r=4.5),
        StackLayer(name="B.Cu", kind="copper", thickness_mm=0.035, eps_r=None),
    ]
    rep = crosstalk_spacing_report(stack, "In1.Cu", 0.05, model="calibrated")
    assert rep["model"] == "ipc" and any("never fitted" in w
                                         for w in rep["warnings"])
    gated = _crosstalk_envelope_gate(rep, stack, "In1.Cu", 0.05,
                                     extrapolate=False)
    assert gated["spacing_mm"] == rep["spacing_mm"]
    assert gated["envelope_gate"]["action"] == "none"
    assert any("never fitted" in w for w in gated["warnings"])
