"""R0: tests for the legibility-inspection MCP surface (score_schematic +
describe_schematic_region). These expose the boundary-score / obstacle-pool data
as an agent reasoning surface; they must not raise on bad input and must resolve
violation items back to refs."""
import json
import tempfile
from pathlib import Path

import pytest

from kicad_mcp import schematic_inspect as SI

_FX = Path(__file__).parent / "datasets" / "hand_authored_references"


def _emit(name: str) -> tuple[Path, dict]:
    """Build a fixture schematic to a temp .kicad_sch; return (path, spec)."""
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
    return out, spec


def test_score_schematic_report_shape():
    sch, spec = _emit("bq25622_charger")
    rep = SI.score_schematic_report(str(sch), spec=spec)
    assert rep["ok"] is True
    # lex mirrors summary as a 4-tuple usable for < progress comparison
    s = rep["summary"]
    assert rep["lex"] == [s["lethal"], s["hard"], s["soft"], s["cosmetic"]]
    # bq25622 is lethal/HARD-clean post EXP-I (the floor)
    # SR-1534-SR-1536 (2026-09-08): the ink-priced production ruler finds ONE real
    # HARD on this emit — STAT_DRV's label text 1.35 mm² over D1's LED body
    # (label_inside_body; the pad-strip structural demotion hid it). Deterministic
    # across three fresh emits.
    # SR-1547 (2026-09-12) priced POWER_SYMBOL x LABEL; SR-1622 re-baselines on it.
    # The emit is byte-identical and gains ONE LETHAL power_glyph_on_label: a
    # GND triangle apex 1.45 mm² into the PMID label's text @(177.8,128.9).
    # Rendered: the triangle's edge touches the P. It is the one judged-"none"
    # foreign pair above SR-1547's 1.1 mm² ink threshold (the 1.45 cluster is where
    # the two calibration judges split) — recorded as an accepted OVER in the
    # SR-1547 ledger and in KNOWN_LETHAL_CARRIERS["bq25622_charger"]. This test's
    # contract is the report SHAPE, so pin the kinds, not just the counts.
    # SR-1596 (2026-09-20) re-baselines the lethal half DOWNWARD: that GND-apex
    # -into-PMID `power_glyph_on_label` is GONE. It was manufactured by the
    # pick, not by the emitter — the ship-frame LETHAL floor declined
    # {joint_power_annotation, port_labels} because the default {} build's final
    # emit is strictly cleaner on the LETHAL tier, so production now ships {}.
    # Rendered and eyeballed
    # (renders/schematic/2026-09-20/1596-ci-red-adjudication/): the sheet is the
    # same circuit, less crowded (honest cost 130.6 -> 36.8). The residual HARD
    # is unchanged — STAT_DRV's label text over D1's LED body. This test's
    # contract is the report SHAPE, so the kinds stay pinned, not just counts.
    # SR-2419 (2026-11-07): that residual HARD is gone too. STAT_DRV's 1.35 mm²
    # was the LED's emission-arrow bbox, not its drawn body; label text is now
    # priced against the body's strokes (sch/body_ink.py), and the render
    # always showed STAT_DRV clear of the diode. Emission is byte-identical.
    assert rep["lex"][:2] == [0, 0], rep["lex"]
    assert [v["kind"] for v in rep["violations"]["lethal"]] == [], (
        rep["violations"]["lethal"])
    assert [v["kind"] for v in rep["violations"]["hard"]] == [], rep["violations"]["hard"]
    assert set(rep["violations"]) == {"lethal", "hard", "soft", "cosmetic"}


def test_score_violations_carry_named_items():
    """Every violation resolves its obstacle UUIDs to {uuid, kind, name} so an
    agent can act by ref (R1/C2/GND) instead of opaque UUIDs."""
    sch, spec = _emit("bq25622_charger")
    rep = SI.score_schematic_report(str(sch), spec=spec)
    seen = False
    for tier in rep["violations"].values():
        for v in tier:
            assert "items_named" in v
            assert len(v["items_named"]) == len(v["items"])
            for it in v["items_named"]:
                assert set(it) == {"uuid", "kind", "name"}
                seen = True
    assert seen, "expected at least one violation with named items on bq25622"


def test_score_schematic_missing_file_is_soft_error():
    rep = SI.score_schematic_report("/nonexistent/path.kicad_sch")
    assert rep["ok"] is False
    assert "not found" in rep["error"]


def test_describe_region_returns_obstacles_and_violations():
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    spec = json.loads((_FX / "bq25622_charger" / "spec.json").read_text())
    res = run_on_spec(spec)
    # rebuild the same artifact path the score uses
    sch, _ = _emit("bq25622_charger")
    u1 = res.ref_bboxes["U1"]
    reg = SI.describe_schematic_region(
        str(sch), u1[0] - 3, u1[1] - 3, u1[2] + 3, u1[3] + 3, spec=spec)
    assert reg["ok"] is True
    assert reg["obstacle_count"] > 0
    # U1's region contains a body (named by lib_id, e.g. "BQ25622RYKR:...") and
    # U1's pin_text obstacles, which DO carry the ref ("U1.1", …) or the net name.
    bodies = [ob for ob in reg["obstacles"] if ob["kind"] == "body"]
    assert len(bodies) >= 1
    pin_text_names = {ob["name"] for ob in reg["obstacles"]
                      if ob["kind"] == "pin_text"}
    assert pin_text_names, "expected U1's pin-text obstacles in its own region"
    # violations in-region carry named items too
    assert "violation_count" in reg
    for v in reg["violations"]:
        assert "items_named" in v


def test_describe_region_is_order_insensitive_and_empty_when_far():
    sch, _ = _emit("bq25622_charger")
    # swapped corners == same rect
    a = SI.describe_schematic_region(sch.as_posix(), 130, 127, 170, 158)
    b = SI.describe_schematic_region(sch.as_posix(), 170, 158, 130, 127)
    assert a["obstacle_count"] == b["obstacle_count"]
    far = SI.describe_schematic_region(sch.as_posix(), 5000, 5000, 5001, 5001)
    assert far["obstacle_count"] == 0


def test_server_registers_inspection_tools():
    import asyncio
    import kicad_mcp.server as S
    tools = asyncio.run(S.mcp.list_tools())
    names = {t.name for t in tools}
    assert "score_schematic" in names
    assert "describe_schematic_region" in names
