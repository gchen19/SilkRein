"""R3: tests for the steerable region-refinement MCP surface (refine_region).

The write counterpart to R0's read-only describe_schematic_region: it re-orients
in-region net labels + power glyphs to lower the honest legibility cost, gated so it
never regresses the floor, and writes the refined sheet back. Contract tests (not
exact magnitudes) so they survive cost-weight tuning."""
import json
import tempfile
from pathlib import Path

import pytest

from kicad_mcp import schematic_refine as SR
from kicad_mcp.schematic_inspect import score_schematic_report

_FX = Path(__file__).parent / "datasets" / "hand_authored_references"

#: The fixture for the two tests that need refine to actually MOVE something.
#:
#: SR-1596 (2026-09-20): this was ``bq25622_charger`` until the ship-frame LETHAL
#: floor moved that fixture's production pick from
#: ``{joint_power_annotation, port_labels}`` to ``{}``. The new sheet is not
#: crowded any more — measured on one tree, combo the only variable:
#:
#:     old pick  14 targets, 2 moves, before lex (1,1,8,12), honest cost 130.56
#:     new pick   9 targets, 0 moves, before lex (0,1,8,11), honest cost  36.79
#:
#: i.e. refine is handed a sheet with 3.5x less honest cost and one fewer LETHAL
#: and correctly reports nothing left to rotate. That is refine agreeing with the
#: selector, NOT the floor blocking a repair — ``refine_region`` is a post-hoc
#: tool over an emitted ``.kicad_sch`` and never consults the selector; only its
#: INPUT changed. Rendered and eyeballed:
#: renders/schematic/2026-09-20/1596-ci-red-adjudication/.
#:
#: So the fixture moves rather than the assertions: relaxing ``n_moves > 0``
#: would have left the only gate on refine doing work asserting nothing.
#: ``signal_bus_crossing``'s production emit still refines (5 targets, 2 moves,
#: cost 24.64 -> 6.95, lethal/HARD/SOFT all held) and is not a SR-1596 mover.
_CROWDED_FX = "signal_bus_crossing"


def _emit(name: str) -> Path:
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

    spec_path = _FX / name / "spec.json"
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    spec = json.loads(spec_path.read_text())
    res = run_on_spec(spec)
    out = Path(tempfile.mkdtemp()) / f"{name}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    return out


def test_refine_region_lowers_cost_and_holds_floor():
    """On a crowded emitted sheet, refining a region covering the drawn area
    strictly lowers the honest cost while holding lethal/HARD and not raising SOFT,
    and writes a sheet that re-scores consistently (round-trip integrity)."""
    sch = _emit(_CROWDED_FX)
    rep = SR.refine_region(str(sch), 80, 80, 230, 180, apply=True)

    assert rep["ok"] is True
    assert rep["targets_in_region"] > 0
    assert rep["n_moves"] > 0
    assert rep["after"]["lex"][0] <= rep["before"]["lex"][0]   # lethal held
    assert rep["after"]["lex"][1] <= rep["before"]["lex"][1]   # HARD held
    assert rep["after"]["lex"][2] <= rep["before"]["lex"][2]   # SOFT not risen
    assert rep["after"]["cost"] < rep["before"]["cost"]        # honest win
    assert rep["written"] == str(sch)

    # The written file is valid and re-scores to the reported after-lex (the dump
    # round-trips through build_pool_from_sch, i.e. connectivity/geometry intact).
    rescored = score_schematic_report(str(sch))
    assert rescored["ok"] is True
    assert rescored["lex"] == rep["after"]["lex"]


def test_refine_region_preview_does_not_write():
    """apply=False reports the would-be delta but leaves the file byte-identical."""
    sch = _emit("bq25622_charger")
    before_bytes = sch.read_bytes()
    rep = SR.refine_region(str(sch), 80, 80, 230, 180, apply=False)
    assert rep["ok"] is True
    assert rep["written"] is None
    assert sch.read_bytes() == before_bytes


def test_refine_region_empty_region_noops():
    """A region with no rotatable elements is a safe no-op (0 moves, 0 delta,
    nothing written)."""
    sch = _emit("bq25622_charger")
    before_bytes = sch.read_bytes()
    rep = SR.refine_region(str(sch), 5, 5, 15, 15, apply=True)  # far corner, empty
    assert rep["ok"] is True
    assert rep["targets_in_region"] == 0
    assert rep["n_moves"] == 0
    assert rep["delta_cost"] == 0.0
    assert rep["written"] is None
    assert sch.read_bytes() == before_bytes


def test_refine_region_missing_file():
    rep = SR.refine_region("/no/such/file.kicad_sch", 0, 0, 1, 1)
    assert rep["ok"] is False and "not found" in rep["error"]


def test_refine_region_fast_path_matches_slow(monkeypatch):
    """The incremental fast path must produce byte-identical output + identical
    moves/deltas to the slow dump-reparse fallback (the incremental score is exact,
    so the greedy makes identical decisions).

    The two paths are run on the SAME emitted bytes — emit once, byte-COPY — because
    ``run_on_spec`` is not hash-seed-deterministic across calls, so two independent
    emissions can differ; the invariant under test is fast≡slow on identical input."""
    # SR-1596: same fixture move as above — on the post-floor bq25622_charger both
    # paths made ZERO moves, so "fast == slow" held vacuously.
    src = _emit(_CROWDED_FX)
    sch_fast = src.with_name("fast.kicad_sch")
    sch_slow = src.with_name("slow.kicad_sch")
    sch_fast.write_bytes(src.read_bytes())
    sch_slow.write_bytes(src.read_bytes())
    assert sch_fast.read_bytes() == sch_slow.read_bytes()  # identical by construction

    rep_fast = SR.refine_region(str(sch_fast), 80, 80, 230, 180, apply=True)
    monkeypatch.setattr(SR, "_try_attach_obstacles", lambda *a, **k: False)
    rep_slow = SR.refine_region(str(sch_slow), 80, 80, 230, 180, apply=True)

    assert rep_fast["n_moves"] > 0, (
        "both paths made zero moves — fast==slow would hold vacuously; the "
        "fixture is no longer crowded enough to exercise the greedy (SR-1596)")
    assert rep_fast["moves"] == rep_slow["moves"]
    assert rep_fast["before"] == rep_slow["before"]
    assert rep_fast["after"] == rep_slow["after"]
    assert sch_fast.read_bytes() == sch_slow.read_bytes()
