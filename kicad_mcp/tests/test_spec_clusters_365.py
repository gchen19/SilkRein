"""#365 — the spec's top-level ``clusters`` block and the Stage-1 declared-motif check.

One test (or test group) per acceptance bullet of the issue's Stage 1:

* no ``clusters`` key ⇒ nothing changes (here: a block that only restates what the
  parts' ``subsystem`` already says emits the same schematic and board bytes; the
  corpus goldens of the gate train hold the absent-key case);
* a wrong declaration (``opamp_mfb`` on a stage the integrator recognizer takes) reports
  ``foreign`` naming the parts; a correct one reports ``matched``; a subset is ``partial``
  (since #406 a steerable declaration's ``matched`` reads ``applied``, and a build whose
  declaration the parts cannot form is refused — ``test_declared_motif_steer_406.py``);
* the parse refusals: unknown ref, ref in two clusters, sheet conflict, unknown motif;
* a declared cluster stays on one page under auto-split.
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest
from silkrein.authoring.authoring.declared_clusters import (
    refuse_unknown_motifs,
    stamp_declared_motifs,
)
from silkrein.core.authoring.pcb.cluster_spec import ClusterSpec, board_subsystems_restored
from silkrein.parts.authoring.pcb.cluster_parse import clusters_on_sheet
from silkrein.schematic.authoring.sch_gd.declared_motif_check import (
    check_declared_motifs,
    registered_motif_names,
)

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.symbol_lib import SymbolNotFound


def _lib_present(sym: str) -> bool:
    try:
        SymbolCatalog().ensure(sym)
    except SymbolNotFound:
        return False
    return True


_needs_opamp_lib = pytest.mark.skipif(
    not _lib_present("Amplifier_Operational:LM358"),
    reason="KiCad Amplifier_Operational library not installed")


def _p(ref, **kw):
    return {"ref": ref, "value": "1k", "footprint": "0603", **kw}


def _spec(clusters, parts=None):
    parts = parts or [_p("R1"), _p("R2", subsystem="own"), _p("R3"), _p("R4", sheet="b")]
    return {"parts": parts, "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]}],
            "clusters": clusters}


# --- parse: the fold -----------------------------------------------------------------

def test_absent_key_parses_to_no_clusters_and_untouched_parts():
    spec = _spec(None)
    del spec["clusters"]
    c = parse_spec(spec)
    assert c.clusters == ()
    assert [(p.ref, p.subsystem, p.sheet) for p in c.parts] == [
        ("R1", None, None), ("R2", "own", None), ("R3", None, None), ("R4", None, "b")]
    assert board_subsystems_restored(c) is c


def test_cluster_folds_into_subsystem_and_sheet_and_keeps_the_board_subsystem():
    c = parse_spec(_spec([{"name": "blk", "parts": ["R1", "R2"], "sheet": "a",
                           "title": "Block", "motif": "rc_lowpass", "anchor": "R1"}]))
    (cl,) = c.clusters
    assert cl == ClusterSpec(name="blk", parts=("R1", "R2"), sheet="a", title="Block",
                             motif="rc_lowpass", anchor="R1",
                             board_subsystems={"R2": "own"})
    got = {p.ref: (p.subsystem, p.sheet) for p in c.parts}
    assert got == {"R1": ("blk", "a"), "R2": ("blk", "a"), "R3": (None, None),
                   "R4": (None, "b")}
    # The page reads the cluster; the board reads the member's own subsystem.
    board = {p.ref: p.subsystem for p in board_subsystems_restored(c).parts}
    assert board == {"R1": "blk", "R2": "own", "R3": None, "R4": None}


def test_cluster_without_sheet_takes_its_one_member_sheet():
    c = parse_spec(_spec([{"name": "blk", "parts": ["R3", "R4"]}]))
    assert {p.ref: p.sheet for p in c.parts if p.ref in ("R3", "R4")} == {"R3": "b", "R4": "b"}


# --- parse: the refusals -------------------------------------------------------------

@pytest.mark.parametrize("clusters, needle", [
    ([{"name": "x", "parts": ["R9"]}], "'R9', which is not a part"),
    ([{"name": "x", "parts": ["R1"]}, {"name": "y", "parts": ["R1"]}],
     "in two clusters, 'x' and 'y'"),
    ([{"name": "x", "parts": ["R1", "R4"], "sheet": "a"}], "declare(s) another sheet"),
    ([{"name": "x", "parts": ["R1", "R4"]}, {"name": "x", "parts": ["R2"]}], "used twice"),
    ([{"name": "x", "parts": ["R1", "R1"]}], "listed twice"),
    ([{"name": "x", "parts": ["R1"], "anchor": "R1"}], "no 'motif'"),
    ([{"name": "x", "parts": ["R1"], "motif": "rc_lowpass", "anchor": "R2"}],
     "is not one of its parts"),
    ([{"name": "x", "parts": ["R1"], "colour": "red"}], "unknown key"),
    ([{"parts": ["R1"]}], "missing required field 'name'"),
    ([{"name": "x", "parts": []}], "non-empty list"),
    ({"name": "x"}, "'clusters' must be a list"),
])
def test_parse_refusals(clusters, needle):
    with pytest.raises(ValueError, match=None) as exc:
        parse_spec(_spec(clusters))
    assert needle in str(exc.value)


def test_members_on_two_sheets_are_refused():
    parts = [_p("R1", sheet="a"), _p("R2", sheet="b")]
    with pytest.raises(ValueError, match="members declare different sheets"):
        parse_spec(_spec([{"name": "x", "parts": ["R1", "R2"]}], parts=parts))


def test_unknown_motif_is_refused_listing_the_registered_names():
    names = registered_motif_names()
    assert "opamp_mfb" in names and "lc_output_filter" in names
    assert "user_pose" not in names
    c = parse_spec(_spec([{"name": "x", "parts": ["R1"], "motif": "opamp_mfbb"}]))
    with pytest.raises(ValueError) as exc:
        refuse_unknown_motifs(c)
    assert "'opamp_mfbb'" in str(exc.value) and "opamp_mfb, " in str(exc.value)
    refuse_unknown_motifs(parse_spec(_spec([{"name": "x", "parts": ["R1"],
                                             "motif": "opamp_mfb"}])))


def test_build_project_refuses_an_unknown_motif_before_writing(tmp_path):
    with pytest.raises(ValueError, match="not a registered motif"):
        from kicad_mcp.authoring import build_project
        build_project(_spec([{"name": "x", "parts": ["R1"], "motif": "nope"}]),
                      tmp_path, project_name="p")
    assert not any(tmp_path.iterdir())


# --- the sub-sheet slice and the reuse key -------------------------------------------

def test_sub_sheet_slice_narrows_the_clusters():
    raw = [{"name": "a", "parts": ["R1", "R2"], "motif": "rc_lowpass", "anchor": "R2"},
           {"name": "b", "parts": ["R3"]}]
    assert clusters_on_sheet(raw, {"R1"}) == [{"name": "a", "parts": ["R1"]}]
    assert clusters_on_sheet(raw, {"R3"}) == [{"name": "b", "parts": ["R3"]}]


def test_clusters_block_is_in_the_schematic_reuse_key():
    from silkrein.schematic.authoring.sch import sheet_reuse
    spec = _spec(None)
    del spec["clusters"]
    with_block = {**spec, "clusters": [{"name": "x", "parts": ["R1"]}]}
    assert sheet_reuse.run_key(spec, {}, {}) != sheet_reuse.run_key(with_block, {}, {})


# --- Stage 1: the declared-motif check -----------------------------------------------

def _eng(template, anchor, owns):
    return {"template": template, "anchor_ref": anchor, "owns_refs": sorted(owns)}


def _cl(parts, motif, anchor=None):
    return ClusterSpec(name="stage", parts=tuple(parts), motif=motif, anchor=anchor)


def test_check_partial_names_the_missing_parts():
    """The #198 subset signature: an integrator posed on an MFB stage owns U1/R3/C2."""
    engaged = [_eng("opamp_integrator", "U1", ["U1", "R3", "C2"])]
    (row,) = check_declared_motifs(
        [_cl(["U1", "R1", "R2", "R3", "C1", "C2"], "opamp_integrator", "U1")], engaged)
    assert row["status"] == "partial"
    assert row["missing"] == ["C1", "R1", "R2"]
    assert row["owned"] == ["C2", "R3", "U1"]


def test_check_not_engaged_and_unknown_and_no_declaration():
    (row,) = check_declared_motifs([_cl(["R1", "C1"], "rc_lowpass")], [])
    assert row["status"] == "not_engaged"
    (row,) = check_declared_motifs([_cl(["R1"], "bogus")], [])
    assert row["status"] == "unknown_motif"
    assert check_declared_motifs([ClusterSpec(name="x", parts=("R1",))], []) == []


def test_check_wrong_anchor_counts_as_foreign():
    engaged = [_eng("rc_lowpass", "R2", ["R1", "C1", "R2"])]
    (row,) = check_declared_motifs([_cl(["R1", "C1"], "rc_lowpass", "R9")], engaged)
    assert row["status"] == "foreign"
    assert row["foreign"] == {"C1": ["rc_lowpass:R2"], "R1": ["rc_lowpass:R2"]}


def test_stamp_merges_sub_sheets_and_warns():
    result = {"warnings": []}
    stamp_declared_motifs(result, sub_sheets=[
        {"name": "s1", "declared_motifs": [{"status": "matched", "detail": "ok"}]},
        {"name": "s2", "declared_motifs": [{"status": "foreign", "detail": "bad"}]},
        {"name": "s3"}])
    assert [r["sheet"] for r in result["declared_motifs"]] == ["s1", "s2"]
    assert result["warnings"] == ["declared motif foreign: bad"]
    empty = {"warnings": []}
    stamp_declared_motifs(empty, single={"layer2": {}})
    assert empty == {"warnings": []}


def _with_cluster(fixture: str, motif: str, parts=None, anchor="U1") -> dict:
    spec = copy.deepcopy(golden.load_spec(fixture))
    refs = parts or [p["ref"] for p in spec["parts"]]
    spec["clusters"] = [{"name": "stage", "parts": refs, "motif": motif, "anchor": anchor}]
    return spec


@_needs_opamp_lib
def test_run_refuses_mfb_declared_on_an_integrator_and_applies_the_truth():
    """The issue's case on the corpus ``opamp_integrator`` fixture. Stage 1 reported the
    wrong declaration ``foreign``; since #406 a steerable declaration the parts cannot
    form refuses the build (``motif_not_applicable``, naming the failed precondition),
    and the right one comes back ``applied`` with the V± bypass caps the decoupler took
    reported as ``support``. The report-only reading is still there for a row built from
    an engagement list (``check_declared_motifs``)."""
    from silkrein.core.sch_build_error import SchematicBuildError
    from silkrein.schematic.authoring.sch_gd.glue import run_on_spec
    with pytest.raises(SchematicBuildError) as err:
        run_on_spec(_with_cluster("opamp_integrator", "opamp_mfb"))
    assert err.value.code == "motif_not_applicable"
    assert err.value.detail["precondition"] == "part_kinds"
    assert err.value.detail["cluster"] == "stage"
    res = run_on_spec(_with_cluster("opamp_integrator", "opamp_integrator"))
    (ok,) = res.layer2["declared_motifs"]
    assert ok["status"] == "applied", ok
    assert set(ok["support"]) == {"Cvp", "Cvn"}
    assert ok["missing"] == []
    circuit = parse_spec(_with_cluster("opamp_integrator", "opamp_mfb"), strict=False)
    (row,) = check_declared_motifs(circuit.clusters, res.layer2["engaged"])
    assert row["status"] == "foreign"
    assert row["foreign"] == {"Cf": ["opamp_integrator:U1"], "Rin": ["opamp_integrator:U1"],
                              "U1": ["opamp_integrator:U1"]}
    assert "Rin is held by opamp_integrator:U1" in row["detail"]


@_needs_opamp_lib
def test_a_declaration_the_recognizer_already_honours_draws_nothing_differently(tmp_path):
    """A declaration that agrees with the recognizers changes nothing drawn: the same spec
    with and without a motif declaration on a restating cluster engages the same motifs."""
    from silkrein.schematic.authoring.sch_gd.glue import run_on_spec
    base = golden.load_spec("opamp_integrator")
    a = run_on_spec(copy.deepcopy(base))
    b = run_on_spec(_with_cluster("opamp_integrator", "opamp_integrator",
                                  parts=["U1", "Rin", "Cf"]))
    assert "declared_motifs" not in a.layer2
    assert b.layer2["declared_motifs"][0]["status"] == "applied"
    assert a.layer2["engaged"] == b.layer2["engaged"]


# --- auto-split: a declared cluster is one atom --------------------------------------

def test_declared_cluster_stays_on_one_page_under_auto_split():
    """Ten big single-part blocks force the planner to split; the declared cluster's
    three members — one with no subsystem, one whose own subsystem is another block's —
    land on one page together."""
    from kicad_mcp.authoring.sch.cluster_sheet_planner import plan_sheet_assignments
    parts = [_p(f"U{i}", subsystem=f"blk{i}") for i in range(10)]
    parts += [_p("R1"), _p("R2", subsystem="blk3"), _p("R3")]
    spec = {"parts": parts, "nets": [],
            "clusters": [{"name": "decl", "parts": ["R1", "R2", "R3"]}]}
    circuit = parse_spec(spec)
    half = {p.ref: (80.0, 80.0) for p in circuit.parts}
    planned, _report = plan_sheet_assignments(circuit, half)
    sheet = {p.ref: p.sheet for p in planned.parts}
    assert len(set(sheet.values())) >= 2, sheet
    assert sheet["R1"] == sheet["R2"] == sheet["R3"], sheet


# --- end to end ----------------------------------------------------------------------

def _build(spec, out: Path):
    from kicad_mcp.authoring import build_project
    return build_project(spec, out, project_name="p")


def _build_search(spec, out: Path):
    """#877: both sides on the search engine. A ``clusters`` block sends a sheet there
    (#771), so with the default the plain spec would go to the rule layout instead."""
    from kicad_mcp.authoring import build_project
    return build_project(spec, out, project_name="p", sheet_layout="search")


@pytest.mark.slow     # two full sch_gd builds, ~130 s
def test_a_cluster_restating_the_subsystems_emits_the_same_bytes(tmp_path):
    """No new information ⇒ no new bytes: ``signal_bus_crossing`` with its subsystems
    moved from the parts into a ``clusters`` block emits the same schematic and board."""
    base = golden.load_spec("signal_bus_crossing")
    moved = copy.deepcopy(base)
    groups: dict[str, list[str]] = {}
    for p in moved["parts"]:
        groups.setdefault(p.pop("subsystem"), []).append(p["ref"])
    moved["clusters"] = [{"name": n, "parts": refs} for n, refs in sorted(groups.items())]
    a = _build_search(copy.deepcopy(base), tmp_path / "a")
    b = _build_search(moved, tmp_path / "b")
    assert "declared_motifs" not in b
    for key in ("sch", "pcb"):
        assert Path(a["files"][key]).read_bytes() == Path(b["files"][key]).read_bytes(), key


@_needs_opamp_lib
def test_build_project_puts_the_check_on_the_result(tmp_path):
    r = _build(_with_cluster("opamp_integrator", "opamp_integrator", parts=["U1", "Rin", "Cf"]),
               tmp_path)
    (row,) = r["declared_motifs"]
    assert row["status"] == "applied"
    assert not any(w.startswith("declared motif") for w in r["warnings"])


# --- multi-sheet: the slice, the planner and the board view --------------------------

def test_planner_drops_clusters_and_the_build_puts_them_back():
    """``plan_sheet_assignments`` rebuilds ``CircuitSpec`` without ``clusters``;
    ``_plan_sheets`` restores them, so the board tail can still read
    ``board_subsystems``."""
    from silkrein.authoring.authoring.declared_clusters import keep_declared_clusters

    from kicad_mcp.authoring.sch.cluster_sheet_planner import plan_sheet_assignments
    parts = [_p(f"U{i}", subsystem=f"blk{i}") for i in range(10)] + [_p("R1", subsystem="own")]
    circuit = parse_spec({"parts": parts, "nets": [],
                          "clusters": [{"name": "decl", "parts": ["R1"]}]})
    planned, _ = plan_sheet_assignments(circuit, {p.ref: (80.0, 80.0) for p in circuit.parts})
    assert planned.clusters == ()
    kept = keep_declared_clusters(planned, circuit.clusters)
    assert kept.clusters == circuit.clusters
    assert {p.ref: p.subsystem for p in board_subsystems_restored(kept).parts}["R1"] == "own"
    assert keep_declared_clusters(planned, ()) is planned


def _two_sheet_spec() -> dict:
    spec = copy.deepcopy(golden.load_spec("opamp_integrator"))
    for p in spec["parts"]:
        p.pop("sheet", None)
    amp = [p["ref"] for p in spec["parts"]]
    out_net = next(n for n in spec["nets"] if n["name"] == "OUT")
    gnd = next(n for n in spec["nets"] if n["name"] == "GND")
    spec["parts"] += [
        {"ref": "R9", "value": "1k", "footprint": "0603", "symbol": "Device:R",
         "subsystem": "own"},
        {"ref": "C9", "value": "10n", "footprint": "0603", "symbol": "Device:C"}]
    out_net["nodes"].append(["R9", "1"])
    spec["nets"].append({"name": "LP_OUT", "nodes": [["R9", "2"], ["C9", "1"]]})
    gnd["nodes"].append(["C9", "2"])
    spec["clusters"] = [
        {"name": "amp", "sheet": "amp", "parts": amp,
         "motif": "opamp_integrator", "anchor": "U1"},
        {"name": "lp", "sheet": "filt", "parts": ["R9", "C9"], "motif": "rc_lowpass"}]
    return spec


@_needs_opamp_lib
def test_multi_sheet_build_checks_each_sheet_and_keeps_the_board_subsystem(
        tmp_path, monkeypatch):
    """Two clusters on two sheets: each sub-sheet parses its slice of the block (the
    other sheet's refs are cut out), each reports its declaration tagged with its
    sheet, and the board tail sees the declared clusters (R9 keeps ``own``)."""
    import silkrein.authoring.authoring.project_builder_stages as stages
    seen = []
    real = stages.board_subsystems_restored

    def spy(circuit):
        seen.append(circuit.clusters)
        out = real(circuit)
        seen.append({p.ref: p.subsystem for p in out.parts})
        return out
    monkeypatch.setattr(stages, "board_subsystems_restored", spy)
    r = _build(_two_sheet_spec(), tmp_path)
    assert {s["name"] for s in r["files"]["sub_sheets"]} == {"amp", "filt"}
    rows = {row["cluster"]: row for row in r["declared_motifs"]}
    assert rows["amp"]["sheet"] == "amp" and rows["amp"]["status"] == "applied", rows["amp"]
    assert rows["lp"]["sheet"] == "filt"
    assert [c.name for c in seen[0]] == ["amp", "lp"]
    assert seen[1]["R9"] == "own" and seen[1]["C9"] == "lp"


@_needs_opamp_lib
def test_board_only_identity_slices_the_block_per_sheet():
    """``spec_schematic_identity`` predicts a board-only build's fields through the same
    per-sheet slice; a block naming the other sheet's refs must not refuse there."""
    from silkrein.authoring.authoring.spec_schematic_identity import identity_from_spec
    spec = _two_sheet_spec()
    ident = identity_from_spec(parse_spec(spec, strict=False), spec)
    assert ident["fields"]["R9"]["Subsystem"] == "lp"
    assert ident["fields"]["U1"]["Subsystem"] == "amp"
