"""#406 (Stage 2 of #365) — a declared cluster motif steers the build.

One test (group) per acceptance bullet of the issue:

* every converted motif: declaring it on its corpus fixture's parts holds its
  precondition without a build, comes back ``applied``, and draws the same sheet the
  recognizer path draws (the same cluster with no ``motif``);
* a fixture whose recognizer engagement lever selection drops today (``ams1117``: the
  connector-IC compaction takes the decaps from the decoupler) engages when declared;
* a declaration the parts cannot form raises ``motif_not_applicable`` naming the failed
  precondition — and the pure check (no build) reports the same finding;
* inside the Layer-2 pass another recognizer may not place a declared cluster's parts;
* the cluster ``title`` is the box caption; the board-grouping effect of a cluster over
  parts with no ``subsystem`` is pinned.

A spec with no ``motif`` is byte-identical by construction (every entry returns before
parsing); the corpus goldens of the gate train hold that.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from silkroute.core.sch_build_error import SchematicBuildError
from silkroute.schematic.authoring.sch_gd import declared_motif_steer as steer
from silkroute.schematic.authoring.sch_gd.declared_motif_check import registered_motif_names
from silkroute.schematic.authoring.sch_gd.layer2_templates.declared import STEERABLE

from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.symbol_lib import SymbolNotFound


def _lib_present(sym: str) -> bool:
    try:
        SymbolCatalog().ensure(sym)
    except SymbolNotFound:
        return False
    return True


_HAS_OPAMP = _lib_present("Amplifier_Operational:LM358")

#: motif -> (fixture, cluster name = the parts' own subsystem, the motif's parts). The
#: cluster restates the fixture's grouping, so with or without ``motif`` it draws the
#: base sheet; the difference between the two is the declaration alone.
CONVERTED = {
    "decoupler": ("opamp_inverting", "amp", ["Cvp", "Cvn"]),
    "ferrite_bead_pi": ("ferrite_bead_pi", "afe", ["FB1", "C1", "C2"]),
    "lc_output_filter": ("lc_output_filter", "power", ["L1", "C1"]),
    "opamp_integrator": ("opamp_integrator", "amp", ["U1", "Rin", "Cf"]),
    "opamp_inverting": ("opamp_inverting", "amp", ["U1", "Rin", "Rf"]),
    "opamp_mfb": ("mfb_lp_10k", None, None),
    "opamp_noninverting": ("opamp_noninverting", "amp", ["U1", "Rf", "Rg"]),
    "por_rc": ("por_rc", "supervisor", ["R1", "C1"]),
    "rc_highpass": ("rc_highpass", "afe", ["R1", "C1"]),
    "rc_lowpass": ("rc_lowpass", "afe", ["R1", "C1"]),
}
_OPAMP_FIXTURES = {"opamp_inverting", "opamp_integrator", "opamp_noninverting", "mfb_lp_10k"}


def _load(fixture: str) -> tuple[dict, dict]:
    """``(spec, golden combo)``; the #198 filter fixture has no golden combo."""
    if fixture == "mfb_lp_10k":
        from kicad_mcp.authoring import filter_fixtures as ff
        return copy.deepcopy(ff.load_fixture(fixture)["circuit_spec"]), {}
    spec = copy.deepcopy(golden.load_spec(fixture))
    return spec, json.loads(golden._combo_path(fixture).read_text())["combo"]


def _declared(motif: str, *, with_motif: bool = True, **kw) -> tuple[dict, dict]:
    fixture, name, parts = CONVERTED[motif]
    spec, combo = _load(fixture)
    if parts is None:              # mfb_lp_10k: no subsystems; the whole sheet is the stage
        name, parts = "stage", [p["ref"] for p in spec["parts"]]
    cl = {"name": name, "parts": parts, **({"motif": motif} if with_motif else {}), **kw}
    spec["clusters"] = [cl]
    return spec, combo


def _skip_without_lib(motif: str) -> None:
    if CONVERTED[motif][0] in _OPAMP_FIXTURES and not _HAS_OPAMP:
        pytest.skip("KiCad Amplifier_Operational library not installed")


def test_converted_set_is_registered_and_covered_here():
    assert set(CONVERTED) == set(STEERABLE)
    assert set(registered_motif_names()) >= STEERABLE
    assert set(steer.KIND_NEEDS) == set(STEERABLE)


# --- the pure precondition test (no build) --------------------------------------------

@pytest.mark.parametrize("motif", sorted(CONVERTED))
def test_precondition_holds_for_each_converted_motif_on_its_fixture(motif):
    _skip_without_lib(motif)
    spec, _ = _declared(motif)
    assert steer.declared_preconditions(spec) == []


def test_no_declared_motif_parses_nothing(monkeypatch):
    def boom(_spec):
        pytest.fail("parsed a spec that declares no motif")
    monkeypatch.setattr(steer, "_prepare", boom)
    spec, _ = _load("rc_lowpass")
    assert steer.declared_preconditions(spec) == []
    spec["clusters"] = [{"name": "afe", "parts": ["R1", "C1"]}]
    assert steer.declared_preconditions(spec) == []
    steer.refuse_inapplicable(spec)


@pytest.mark.skipif(not _HAS_OPAMP, reason="KiCad Amplifier_Operational library not installed")
def test_wrong_part_kinds_names_what_is_short():
    """``opamp_mfb`` on the integrator stage: one R where the MFB needs two."""
    spec, _ = _declared("opamp_integrator")
    spec["clusters"][0]["motif"] = "opamp_mfb"
    (f,) = steer.declared_preconditions(spec)
    assert f["code"] == "motif_not_applicable"
    assert f["parts"] == ["U1", "Rin", "Cf"]
    d = f["detail"]
    assert (d["cluster"], d["motif"], d["precondition"]) == ("amp", "opamp_mfb", "part_kinds")
    assert d["short"] == {"R": 2, "C": 2}
    assert d["have"] == {"C": 1, "R": 1, "opamp": 1}
    assert f["hint"]


def test_right_kinds_wrong_nets_is_instance_on_parts():
    """``rc_lowpass`` on the high-pass's R and C: the kinds are there, the shunt is not."""
    spec, _ = _declared("rc_highpass")
    spec["clusters"][0]["motif"] = "rc_lowpass"
    (f,) = steer.declared_preconditions(spec)
    assert f["detail"]["precondition"] == "instance_on_parts"
    assert f["detail"]["have"] == {"C": 1, "R": 1}
    assert f["detail"]["instances_elsewhere"] == []


@pytest.mark.skipif(not _HAS_OPAMP, reason="KiCad Amplifier_Operational library not installed")
def test_wrong_anchor_names_the_anchors_found():
    spec, _ = _declared("opamp_integrator", anchor="Rin")
    (f,) = steer.declared_preconditions(spec)
    assert f["detail"]["precondition"] == "anchor"
    assert f["detail"]["anchors_found"] == ["U1"]


def test_a_motif_not_yet_converted_is_refused_not_ignored():
    spec, _ = _load("led_single_sink")
    spec["clusters"] = [{"name": "led", "parts": ["R1", "D1"], "motif": "led_indicator"}]
    (f,) = steer.declared_preconditions(spec)
    assert f["detail"]["precondition"] == "declaration_supported"
    assert f["detail"]["supported"] == sorted(STEERABLE)
    with pytest.raises(SchematicBuildError) as err:
        steer.refuse_inapplicable(spec)
    assert err.value.as_dict() == f


def test_the_build_raises_the_pure_finding():
    """``run_on_spec`` refuses before any search, with the same finding the pure check
    returns."""
    from silkroute.schematic.authoring.sch_gd.glue import run_on_spec
    spec, _ = _declared("rc_highpass")
    spec["clusters"][0]["motif"] = "rc_lowpass"
    (f,) = steer.declared_preconditions(spec)
    with pytest.raises(SchematicBuildError) as err:
        run_on_spec(spec)
    assert err.value.as_dict() == f
    assert isinstance(err.value, ValueError)


# --- applied, and the same pose as the recognizer path --------------------------------

@pytest.mark.parametrize("motif", sorted(CONVERTED))
def test_declared_motif_is_applied_with_the_recognizer_pose(motif):
    """One pass under the fixture's golden combo, the restating cluster with and without
    ``motif``: the declared build reports ``applied`` and serializes to the same sheet."""
    _skip_without_lib(motif)
    from silkroute.schematic.authoring.sch_gd.glue import _run_once
    plain, combo = _declared(motif, with_motif=False)
    spec, _ = _declared(motif)
    a, b = _run_once(plain, **combo), _run_once(spec, **combo)
    (row,) = b.layer2["declared_motifs"]
    assert row["status"] == "applied", row
    assert row["steered"] is True
    assert "declared_motifs" not in a.layer2
    assert a.layer2["engaged"] == b.layer2["engaged"]
    assert golden._serialize(a) == golden._serialize(b)


# --- lever selection: dropped today, engaged when declared ----------------------------

def _ams1117(motif: bool) -> dict:
    spec, _ = _load("ams1117")
    spec["clusters"] = [{"name": "caps", "parts": ["C1", "C2"],
                         **({"motif": "decoupler"} if motif else {})}]
    return spec


def test_lever_selection_no_longer_drops_a_declared_decoupler():
    """``ams1117``: selection picks ``connector_ic_compact``, which puts C1/C2 on the
    decoupler's exclusion list — no decoupler engages (Stage 1 read ``not_engaged``).
    Declared, the build is redone without that lever and the decoupler owns both caps."""
    from silkroute.schematic.authoring.sch_gd.declared_motif_check import (
        check_declared_motifs,
    )
    from silkroute.schematic.authoring.sch_gd.glue import run_on_spec

    from kicad_mcp.authoring.pcb_writer import parse_spec
    base = run_on_spec(_ams1117(False))
    assert base.lever_selection["combo"].get("connector_ic_compact") is True
    assert not any(e["template"] == "decoupler" for e in base.layer2["engaged"])
    clusters = parse_spec(_ams1117(True), strict=False).clusters
    (was,) = check_declared_motifs(clusters, base.layer2["engaged"])
    assert was["status"] == "not_engaged"

    res = run_on_spec(_ams1117(True))
    (row,) = res.layer2["declared_motifs"]
    assert row["status"] == "applied", row
    assert row["owned"] == ["C1", "C2"]
    over = res.lever_selection["declared_motif_override"]
    assert over["dropped"] == ["connector_ic_compact"]
    assert over["clusters"] == ["caps"]
    assert "connector_ic_compact" not in res.lever_selection["combo"]


def test_explicit_levers_that_take_the_parts_refuse_the_build():
    """The caller named the lever: it is not second-guessed, the build is refused."""
    from silkroute.schematic.authoring.sch_gd.glue import run_on_spec
    with pytest.raises(SchematicBuildError) as err:
        run_on_spec(_ams1117(True), connector_ic_compact=True)
    d = err.value.detail
    assert (d["precondition"], d["status"], d["explicit_levers"]) == (
        "survives_levers", "not_engaged", True)
    assert d["tried"] == [{"connector_ic_compact": True}]


def test_fallbacks_drop_named_holders_first_then_every_owner_then_all():
    unmet = [{"foreign": {"C1": ["comb:None"]}}]
    combo = {"comb_planner": True, "lane_arbiter": True, "port_labels": True}
    assert steer._fallbacks(combo, unmet) == [
        {"lane_arbiter": True, "port_labels": True}, {"port_labels": True}, {}]
    assert steer._fallbacks({}, unmet) == []


# --- inside the Layer-2 pass ----------------------------------------------------------

class _Fake:
    """A recognizer that claims ``refs`` anchored on ``anchor``."""

    def __init__(self, name, anchor, refs):
        self.name, self.anchor, self.refs = name, anchor, refs

    def detect(self, ctx):
        from kicad_mcp.authoring.sch_gd.ir import PinRef
        from kicad_mcp.authoring.sch_gd.layer2_templates import Match
        return [Match(self.name, PinRef(self.anchor, ""), tuple(self.refs))]

    def emit(self, m, ctx):
        from kicad_mcp.authoring.sch_gd.ir import LocalLayout
        return LocalLayout(placed_parts={r: (ctx.part_at[r].at_mm, 0.0) for r in self.refs})


def _ctx(spec):
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    circuit, catalog, parts = steer._prepare(spec)
    ctx = steer._context(circuit, catalog, parts)
    ctx.diag = Diagnostics()
    return ctx


def test_a_rival_recognizer_may_not_place_a_declared_part(monkeypatch):
    """Registration order would let the rival (later) win R1; the declaration refuses its
    emission. A neutral motif (decoupler) on a declared part is support, never refused."""
    from kicad_mcp.authoring.sch_gd.layer2_templates import apply_templates, primitive
    spec, _ = _declared("rc_lowpass", anchor="R1")
    prims = [_Fake("rc_lowpass", "R1", ["R1", "C1"]), _Fake("decoupler", "C1", ["C1"]),
             _Fake("rc_highpass", "U1", ["R1"]), _Fake("rc_snubber", "U1", ["U1"])]
    monkeypatch.setattr(primitive, "PRIMITIVES", prims)
    ctx = _ctx(spec)
    app = apply_templates(ctx, diag=ctx.diag)
    assert [(e["template"], e["owns_refs"]) for e in app.engaged] == [
        ("rc_lowpass", ["C1", "R1"]), ("decoupler", ["C1"]), ("rc_snubber", ["U1"])]
    (rec,) = [r for r in ctx.diag.records if r.component == "declared_motif"]
    assert rec.decision == "declined" and rec.subject == "rc_highpass:U1"
    assert rec.features == {"cluster": "afe", "motif": "rc_lowpass", "parts": ["R1"]}


def test_the_same_motif_on_another_anchor_is_a_rival(monkeypatch):
    from kicad_mcp.authoring.sch_gd.layer2_templates import apply_templates, primitive
    spec, _ = _declared("rc_lowpass", anchor="R1")
    monkeypatch.setattr(primitive, "PRIMITIVES", [_Fake("rc_lowpass", "C1", ["R1"])])
    ctx = _ctx(spec)
    assert apply_templates(ctx, diag=ctx.diag).engaged == []


def test_no_declaration_refuses_nothing(monkeypatch):
    from kicad_mcp.authoring.sch_gd.layer2_templates import apply_templates, primitive
    spec, _ = _load("rc_lowpass")
    monkeypatch.setattr(primitive, "PRIMITIVES", [_Fake("rc_highpass", "U1", ["R1"])])
    ctx = _ctx(spec)
    assert [e["template"] for e in apply_templates(ctx, diag=ctx.diag).engaged] == [
        "rc_highpass"]


# --- the caption, the sheet, the board view -------------------------------------------

def test_title_is_drawn_with_the_names_geometry():
    from kicad_mcp.authoring.sch.emit import emit_subsystem_box
    bbox = (10.0, 10.0, 40.0, 30.0)
    rect_a, text_a = emit_subsystem_box("afe", bbox, seed="afe")
    rect_b, text_b = emit_subsystem_box("afe", bbox, seed="afe", text="Analog front end")
    assert rect_a == rect_b
    assert text_b == text_a.replace('"afe"', '"Analog front end"')


def test_build_project_draws_the_title_and_names_the_sheet_of_a_refusal(tmp_path):
    from kicad_mcp.authoring import build_project
    spec, _ = _declared("rc_lowpass", title="Anti-alias filter")
    r = build_project(spec, tmp_path / "ok", project_name="p")
    text = Path(r["files"]["sch"]).read_text()
    assert '(text_box "Anti-alias filter"' in text
    assert '(text_box "afe"' not in text
    assert r["declared_motifs"][0]["status"] == "applied"

    bad, _ = _declared("rc_highpass")
    bad["clusters"][0]["motif"] = "rc_lowpass"
    for p in bad["parts"]:
        p["sheet"] = "filt" if p["ref"] in ("R1", "C1") else "io"
    with pytest.raises(SchematicBuildError) as err:
        build_project(bad, tmp_path / "bad", project_name="p")
    assert err.value.code == "motif_not_applicable"
    assert err.value.sheet == "filt"


def test_a_cluster_over_parts_without_a_subsystem_groups_the_board():
    """The #367 finding, documented rather than changed: a member with its own
    ``subsystem`` keeps it on the board; a member with none takes the cluster name on
    the board too (moving ``subsystem`` strings into a block stays a no-op)."""
    from silkroute.core.authoring.pcb.cluster_spec import board_subsystems_restored

    from kicad_mcp.authoring.pcb_writer import parse_spec
    parts = [{"ref": r, "value": "1k", "footprint": "0603", **kw}
             for r, kw in (("R1", {}), ("R2", {"subsystem": "own"}), ("R3", {}))]
    c = parse_spec({"parts": parts, "nets": [],
                    "clusters": [{"name": "blk", "parts": ["R1", "R2"]}]})
    board = {p.ref: p.subsystem for p in board_subsystems_restored(c).parts}
    assert board == {"R1": "blk", "R2": "own", "R3": None}
