"""SR-1565 — a ``place`` is a TRADE, and the engine now says so.

Placing a part shortens some nets by stretching others. The legibility lex
cannot see the stretched half (a long label-connected net is cheap), so
sonde_u shipped three pull-ups ~100 mm from the part they decouple while the
card still read IMPROVED. ``user_place.span_report`` reports that; it does not
repair it — see the helper's docstring for why "carry the placed part's
satellites" does not survive the carrier it was proposed for.
"""
from __future__ import annotations

from types import SimpleNamespace as NS

from kicad_mcp.authoring.sch_gd.user_place import SPAN_REPORT_MM, span_report


def _net(name, *refs):
    return NS(name=name, nodes=[(r, "1") for r in refs])


def _parts(**xy):
    return {r: NS(at_mm=p) for r, p in xy.items()}


def test_reports_only_beyond_the_threshold_worst_first():
    parts = _parts(U2=(0.0, 0.0), NEAR=(10.0, 0.0), FAR=(120.0, 0.0), MID=(60.0, 0.0))
    circuit = NS(nets=[_net("SHORT", "U2", "NEAR"),
                       _net("LONG", "U2", "FAR"),
                       _net("MIDDLING", "U2", "MID")])
    got = span_report(parts, circuit, ["U2"])
    assert [(r["net"], r["furthest"]) for r in got] == [("LONG", "FAR"), ("MIDDLING", "MID")]
    assert got[0]["mm"] == 120.0 and got[0]["ref"] == "U2"
    assert SPAN_REPORT_MM < 60.0  # the MIDDLING case is deliberately just over


def test_rails_are_excluded_they_are_glyphs_not_cross_sheet_wires():
    """A rail-blind version reported GND(128 mm), GND(124 mm) and VCC(107 mm)
    against ONE real finding on sonde_u. A sheet-spanning rail is normal and
    is not emitted as a cross-sheet connection — it ships as a power glyph at
    each pin — so reporting it is both noise and a false claim about the
    emitted sheet."""
    parts = _parts(U2=(0.0, 0.0), FAR=(150.0, 0.0))
    circuit = NS(nets=[_net("GND", "U2", "FAR"), _net("VCC", "U2", "FAR"),
                       _net("+3V3", "U2", "FAR"), _net("SIG", "U2", "FAR")])
    assert [r["net"] for r in span_report(parts, circuit, ["U2"])] == ["SIG"]


def test_reports_the_furthest_member_not_the_first():
    parts = _parts(U2=(0.0, 0.0), A=(55.0, 0.0), B=(200.0, 0.0))
    circuit = NS(nets=[_net("N", "U2", "A", "B")])
    got = span_report(parts, circuit, ["U2"])
    assert len(got) == 1 and got[0]["furthest"] == "B" and got[0]["mm"] == 200.0


def test_quiet_when_nothing_is_placed_or_nothing_is_far():
    parts = _parts(U2=(0.0, 0.0), NEAR=(5.0, 5.0))
    circuit = NS(nets=[_net("N", "U2", "NEAR")])
    assert span_report(parts, circuit, []) == []
    assert span_report(parts, circuit, ["U2"]) == []
    # a member with no placement, and a ref that is not in the spec, are skipped
    assert span_report({"U2": NS(at_mm=(0.0, 0.0))}, circuit, ["U2", "GHOST"]) == []


def test_sonde_u_place_reports_its_stretched_nets():
    """The carrier. The two `place` entries buy six fan-out nets (~100 mm ->
    6.4 mm) and pay for them on the P1/J2 side; the report is what makes the
    bill visible. Asserted by SHAPE — that the stretch is reported against the
    placed parts and names a real net member — not by pinning distances that
    an unrelated placement improvement would move."""
    import json
    from pathlib import Path

    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.glue import _run_once

    d = Path(__file__).parent / "datasets" / "held_out" / "sonde_u"
    spec = json.loads((d / "spec.json").read_text())
    spec["draw"] = json.loads((d / "draw_place_example.json").read_text())
    diag = Diagnostics()
    res = _run_once(spec, diag=diag)
    recs = [r for r in diag.records
            if r.component == "user_pose" and r.decision == "stretched"]
    assert recs, "the sonde_u placement stretches nets; the report said nothing"
    assert {r.subject for r in recs} <= {"U2", "J1"}, {r.subject for r in recs}
    for r in recs:
        f = r.features
        assert f["mm"] > SPAN_REPORT_MM
        assert f["furthest"] in res.parts and f["ref"] in res.parts
        assert "spanning" in r.rationale and f["net"] in r.rationale
    # and the pull-ups that started this issue are among what it names
    assert any(r.features["net"] == "Net-(U1A-O)" for r in recs), \
        sorted({r.features["net"] for r in recs})


def test_no_place_entry_reports_nothing():
    """The contract every ``draw`` seam owes: absent ⇒ silent."""
    import json
    from pathlib import Path

    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    from kicad_mcp.authoring.sch_gd.glue import _run_once

    d = Path(__file__).parent / "datasets" / "held_out" / "sonde_u"
    spec = json.loads((d / "spec.json").read_text())
    diag = Diagnostics()
    _run_once(spec, diag=diag)
    assert not [r for r in diag.records if r.decision == "stretched"]
