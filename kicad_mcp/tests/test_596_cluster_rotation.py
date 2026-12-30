"""SR-596 framing 1 — the per-cluster rotation trial.

``_orient_min_trace`` evaluates only ``{base_rot, base_rot+180}``: a companion can
flip along its authored axis but can never turn onto the *other* axis, so the
trace-length-optimal 90°/270° pose is unreachable by construction. LIMITATIONS
records the measured cost in active-pad→pin distance (bq25622 C5 5.07 vs 4.04 mm)
**and** why widening it per-part does not work: rotation, the part's AABB and the
legalizer's packing are coupled, so freeing every companion breaks the column
(tps61235 M4 1.0 → 0.5).

Framing 1 makes the CLUSTER the degree of freedom instead of the part: one
rotation delta for every member of an IC-edge (``side_hint``) group, chosen by
re-placing the whole board. These tests pin the properties that make it safe to
carry: it is OFF by default and inert when off, the forced angle genuinely reaches
**both** orientation branches (the ``side_hint`` one and the offset/intent one
``_orient_min_trace`` owns), the cluster set is the side-hint grouping, and an
accepted rotation never raises the board-wide gap it is chosen on.

The measurement itself — does it help? — is
``design/rotation_per_cluster_m1m4_2026-09-19.md``; the flag stays default-OFF.
"""
import json
import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb.board_placer import (
    BoardPlacerConfig,
    _active_pad_gaps,
    _cluster_rot_candidates,
    _relative_anchors,
    place_board,
)
from kicad_mcp.authoring.pcb.intent_objective import build_intent_plan
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import library_recipe
from kicad_mcp.authoring.recipes.compiler import compile_recipes
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests._tps56a37_assets import register_turned_land
from tests.conftest import seeded_footprints

sys.path.insert(0, str(Path(__file__).parent))   # the corpus registrar modules
_FIX = Path(__file__).parent / "datasets" / "hand_authored_references"
_NAME = "tps56a37"
_RAN_WITH_FLAG_OFF = "cluster rotation search ran with the flag off"


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("VQFN-HR-10_TPS56A37", "WQFN-HR18__RYK_TEX"):
        register_turned_land()  # the board where a rotation wins; see its docstring
        yield


def _register(name):
    for mod in sorted((_FIX / name / "footprints").glob("*.kicad_mod")):
        if mod.stem not in pcb_writer.FOOTPRINT_CATALOG:
            entry, _ = footprint_to_catalog_entry(parse_kicad_mod(mod))
            pcb_writer.FOOTPRINT_CATALOG[mod.stem] = entry


@pytest.fixture(scope="module")
def circ_cons():
    """A real recipe board on the path a recipe build takes (the intent
    objective). ``tps56a37`` is self-contained — it vendors its own footprints —
    and carries a full side-hint companion ring, which is what a *cluster* is."""
    _register(_NAME)
    spec = json.loads((_FIX / _NAME / "spec.json").read_text())
    spec.setdefault("board", {"layers": 4, "fab_profile": "jlcpcb_4layer"})
    circuit = parse_spec(spec)
    compiled = compile_recipes(circuit, [library_recipe(_NAME)])
    plans = [p for p in (build_intent_plan(b, circuit) for b in compiled.bound)
             if not p.is_empty()]
    return circuit, compiled.constraints, plans


def _place(circ_cons_plans, **cfg_kw):
    circuit, cons, plans = circ_cons_plans
    # ``loop_orient_force={}`` is this fixture's honest no-SR-1404-trial baseline:
    # tps56a37's own recipe opts INTO the SR-1404 trial (``loop_orient_trial`` on the
    # anchors), so omitting the config flag would still run it and every arm here
    # would be measuring two searches at once.
    cfg_kw.setdefault("loop_orient_force", {})
    cfg = BoardPlacerConfig(
        refine=True, refine_objective="intent", intent_plan=plans,
        intent_loop_gate=True, intent_anchor_w=0.2, refine_seed=0, **cfg_kw)
    return place_board(circuit, config=cfg, constraints=cons)


def _rel(circ_cons_plans):
    circuit, cons, _plans = circ_cons_plans
    return _relative_anchors(cons, {p.ref: p for p in circuit.parts})


def _clusters(circ_cons_plans, placement):
    return _cluster_rot_candidates(_rel(circ_cons_plans), placement.rotations)


def _gap_sum(circ_cons_plans, placement):
    circuit, _cons, _plans = circ_cons_plans
    by_ref = {p.ref: p for p in circuit.parts}
    return sum(_active_pad_gaps(placement, _rel(circ_cons_plans), by_ref).values())


def test_default_off_and_inert(circ_cons):
    """Opt-in: the flag defaults off, and with it off the board is identical to
    one placed with the search's own recursion guard set — i.e. nothing about the
    trial is on the default path."""
    assert BoardPlacerConfig().cluster_rotation is False
    assert BoardPlacerConfig().cluster_rot_force is None
    a = _place(circ_cons)
    b = _place(circ_cons, cluster_rotation=False, cluster_rot_force={})
    assert a.positions == b.positions
    assert a.rotations == b.rotations
    assert "cluster_rotation_trial" not in a.report


def test_search_is_not_entered_when_the_flag_is_off(circ_cons, monkeypatch):
    """The guard, asserted behaviourally. ``place_board`` re-enters itself, so a
    flag that merely *looked* off while the search still ran would be invisible in
    the output on a board where nothing is accepted."""
    from kicad_mcp.authoring.pcb import placer_cascade

    def _boom(*a, **k):
        raise AssertionError(_RAN_WITH_FLAG_OFF)

    monkeypatch.setattr(placer_cascade, "_cluster_rotation_search", _boom)
    assert _place(circ_cons).positions


def test_forced_rotation_reaches_the_side_hint_branch(circ_cons):
    """``cluster_rot_force`` must actually move the part. A lever that is dropped
    on the way to the placer reports a clean measurement of nothing (SR-1404's own
    history has two such fixes)."""
    base = _place(circ_cons)
    clusters = _clusters(circ_cons, base)
    assert clusters, "fixture no longer carries orientable side-hint companions"
    refs = sorted(next(iter(sorted(clusters.items())))[1])
    want = {r: (base.rotations[r] + 90.0) % 360.0 for r in refs}
    forced = _place(circ_cons, cluster_rot_force=want)
    for r, w in want.items():
        assert forced.rotations[r] == pytest.approx(w), r
    assert any(forced.positions[r] != base.positions[r] for r in refs), \
        "forced rotation changed no geometry — the angle is cosmetic"


def test_clusters_are_the_side_hint_groups(circ_cons):
    """The DOF is the cluster, and the cluster is the IC-edge group the packer
    itself packs as a row — not one part, and not the whole board."""
    base = _place(circ_cons)
    clusters = _clusters(circ_cons, base)
    by_ref = {a.ref: a for a in _rel(circ_cons)}
    for (ic, hint), refs in clusters.items():
        assert len(set(refs)) == len(refs)
        for r in refs:
            a = by_ref[r]
            assert a.ic_ref == ic
            assert (a.side_hint or "*") == hint
            assert a.orient and a.face_pad is not None and a.pin is not None
            assert a.pin2 is None          # between-pins bridges are excluded
            assert (a.role or "") != "inductor"   # full-grid role, left alone
    # every member belongs to exactly one cluster
    flat = [r for refs in clusters.values() for r in refs]
    assert len(flat) == len(set(flat))


def test_accepted_rotation_never_raises_the_board_wide_gap(circ_cons):
    """Acceptance is the BOARD-WIDE active-pad→pin sum, not the cluster's own:
    rotating one cluster re-flows the packer for its neighbours, so a
    cluster-local win paid for by everyone else is not a win. The report must say
    the same thing the geometry does."""
    base = _place(circ_cons)
    got = _place(circ_cons, cluster_rotation=True)
    rep = got.report.get("cluster_rotation_trial")
    assert rep is not None, got.report.keys()
    assert rep["placements"] == 1 + 3 * len(rep["clusters"])
    assert rep["clusters"], "no clusters found — the search measured nothing"
    before, after = rep["active_pad_gap_mm"]
    assert after <= before + 1e-6
    # the report's numbers are the board's, re-derived independently
    assert _gap_sum(circ_cons, base) == pytest.approx(before, abs=1e-3)
    assert _gap_sum(circ_cons, got) == pytest.approx(after, abs=1e-3)
    if not rep["taken"]:
        assert got.rotations == base.rotations


def test_an_auto_bridged_cap_now_receives_the_force():
    """SR-1657 closed the drop this test used to pin. ``ams1117``'s two caps pass
    the candidate filter (no recipe ``pin2``) and ``_maybe_bridge_to_gnd`` used to
    rebind them to between-pins bridges that ignored the force, so every candidate
    came back in ``rotation_not_reached``. A forced ref is no longer auto-bridged,
    so every trial angle reaches the finished board, and a decline is a measured
    one. The detector stays: it is what would catch the next branch that drops a
    force."""
    import test_bq25622_genuine  # noqa: F401  (keeps the corpus path importable)

    spec = json.loads((_FIX / "ams1117" / "spec.json").read_text())
    circuit = parse_spec(spec)
    compiled = compile_recipes(circuit, [library_recipe("ams1117")])
    got = place_board(circuit, constraints=compiled.constraints,
                      config=BoardPlacerConfig(cluster_rotation=True,
                                               loop_orient_force={}))
    rep = got.report["cluster_rotation_trial"]
    assert rep["clusters"], rep
    assert rep["rotation_not_reached"] == [], rep


def test_forced_rotation_reaches_the_intent_offset_branch(tmp_path):
    """The branch SR-596 is actually about. The intent realizer places a companion
    by explicit OFFSET and orients it with ``_orient_min_trace`` — a *different*
    code path from the side-hint ``_orient_toward`` one the SR-1404 force rides. A
    force that only reached the side-hint branch would leave every intent board
    (bq25622, tps61235) silently unrotated."""
    import test_bq25622_genuine as gen

    gen._register()
    spec = json.loads((_FIX / "bq25622" / "spec.json").read_text())
    circuit = parse_spec(spec)
    compiled = compile_recipes(circuit, [library_recipe("bq25622")])
    cfg = BoardPlacerConfig(loop_orient_force={})
    base = place_board(circuit, config=cfg, constraints=compiled.constraints)
    rel = _relative_anchors(compiled.constraints,
                            {p.ref: p for p in circuit.parts})
    offset = [a.ref for a in rel
              if a.offset is not None and a.orient and a.ref in base.rotations]
    assert offset, "bq25622 no longer places any companion by intent OFFSET"
    want = {r: (base.rotations[r] + 90.0) % 360.0 for r in sorted(offset)}
    forced = place_board(circuit, config=BoardPlacerConfig(
        loop_orient_force={}, cluster_rot_force=want),
        constraints=compiled.constraints)
    for r, w in want.items():
        assert forced.rotations[r] == pytest.approx(w), r


def test_build_project_forwards_the_flag_to_the_recipe_placer(monkeypatch, tmp_path):
    """The recipe path builds its OWN ``BoardPlacerConfig`` and discards a
    caller's ``placer``, so a knob that lives only on the dataclass is unreachable
    exactly where it matters (SR-1440). Intercept at construction so this costs a
    recipe compile, not a build."""
    from kicad_mcp.authoring.pcb import board_placer as bp

    class _Stop(Exception):
        pass

    seen = {}

    def _spy(**kw):
        seen.update(kw)
        raise _Stop

    monkeypatch.setattr(bp, "BoardPlacerConfig", _spy)
    _register(_NAME)
    spec = json.loads((_FIX / _NAME / "spec.json").read_text())
    spec.setdefault("board", {"layers": 4, "fab_profile": "jlcpcb_4layer"})
    from kicad_mcp.authoring import project_builder
    for want in (False, True):
        seen.clear()
        with pytest.raises(_Stop):
            project_builder.build_project(
                spec, tmp_path / f"out-{want}", project_name="p",
                place_board=True, layout_recipes=[_NAME],
                cluster_rotation=want)
        assert "cluster_rotation" in seen, sorted(seen)
        assert seen["cluster_rotation"] is want
