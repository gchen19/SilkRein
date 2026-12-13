"""SR-3453 — the SR-3431 motif exemption has to match wires on the sheet it scores.

``scoring._serialized_lex`` scores a sheet that ``serialize_to_file`` centres on
the page. The motif segments it hands ``score_schematic`` come from the
geometry, in the placer's frame. Before SR-3453 they were passed uncentred, so on
any layout the centring moved (``crystal_load_caps`` moves by (11.43, 6.35) mm)
no motif wire matched within ``cross_cluster``'s 0.02 mm tolerance and the
``cross_cluster_wire`` exemption could never fire in the selection frame. The
SR-3431 tests build pools directly and never reached this path.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from silkroute.parts.authoring.pcb.spec_parse import parse_spec
from silkroute.schematic.authoring.sch import boundary_score as bs
from silkroute.schematic.authoring.sch import cross_cluster as cc
from silkroute.schematic.authoring.sch.boundary_score_escalate import _wire_endpoints
from silkroute.schematic.authoring.sch.obstacle_pool import Kind
from silkroute.schematic.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from silkroute.schematic.authoring.sch_gd import motif_cost, scoring
from silkroute.schematic.authoring.sch_gd.serialize import serialize, serialize_to_file
from silkroute.schematic.authoring.sch_gd.verification.golden import load_spec


@pytest.fixture(scope="module")
def crystal():
    """The corpus crystal fixture, run through the real pipeline: the
    oscillator motif engages and draws its runs on ``XTAL:U1``."""
    from silkroute.schematic.authoring.sch_gd.glue import _run_once
    spec = load_spec("crystal_load_caps")
    return _run_once(spec), spec


@pytest.fixture
def switch_on(monkeypatch):
    monkeypatch.setattr(cc, "MOTIF_AWARE", True)


def _sheet_wires(path):
    pool = build_pool_from_sch(path)
    return [e for w in pool.iter_kind(Kind.WIRE_SEGMENT)
            if (e := _wire_endpoints(w)) is not None]


def _capture_scored(monkeypatch):
    """Wrap the production scorer so each call records the sheet it read and
    the motif segments it was given, then scores as normal."""
    calls = []
    real = bs.score_schematic

    def spy(path, *a, **kw):
        calls.append((_sheet_wires(path), tuple(kw.get("motif_segments") or ())))
        return real(path, *a, **kw)

    monkeypatch.setattr(bs, "score_schematic", spy)
    return calls


@pytest.mark.parametrize("emit_frame", [False, True], ids=["selection", "emit_frame"])
def test_selection_frame_motif_segments_lie_on_the_scored_sheet(
        crystal, switch_on, monkeypatch, emit_frame):
    """Through the real layout-picking scorer: every motif segment passed to
    ``score_schematic`` is on a wire of the sheet it scores, and the sheet's
    crystal wires pass the very predicate the ``cross_cluster_wire`` exemption
    uses. On main before SR-3453 neither held (0 of 8 segments matched)."""
    res, spec = crystal
    raw = motif_cost.motif_segments(res.geometry)
    assert len(raw) >= 2, "the oscillator motif should draw its runs"

    calls = _capture_scored(monkeypatch)
    lex = scoring._serialized_lex(res, parse_spec(spec, strict=False),
                                  emit_frame=emit_frame)
    assert lex is not None
    assert len(calls) == 1
    sheet, passed = calls[0]

    assert len(passed) == len(raw)
    off_sheet = [s for s in passed if not cc.on_motif_drawing(s[0], s[1], sheet)]
    assert off_sheet == [], f"motif segments not on the scored sheet: {off_sheet}"
    exempt = [w for w in sheet if cc.on_motif_drawing(w[0], w[1], passed)]
    assert len(exempt) >= len(raw) // 2


def test_the_centring_shift_is_what_separated_them(crystal, switch_on):
    """Pins the cause: this layout does move when centred, and the raw
    placer-frame segments miss the centred sheet while the shifted ones hit."""
    res, _ = crystal
    frame: dict = {}
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "c.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                          driven_power_nets=getattr(res, "driven_power_nets", None),
                          frame_out=frame)
        sheet = _sheet_wires(out)
    dx, dy = frame["translation"]
    assert (dx, dy) != (0.0, 0.0)
    raw = motif_cost.motif_segments(res.geometry)
    shifted = motif_cost.motif_segments(res.geometry, offset=(dx, dy))
    assert not any(cc.on_motif_drawing(s[0], s[1], sheet) for s in raw)
    assert all(cc.on_motif_drawing(s[0], s[1], sheet) for s in shifted)


def test_frame_out_reports_the_applied_translation_and_leaves_text_alone(crystal):
    res, _ = crystal
    kw = {"paper": "A4", "driven_power_nets": getattr(res, "driven_power_nets", None)}
    plain_frame: dict = {}
    plain = serialize(res.geometry, res.parts, res.catalog, frame_out=plain_frame, **kw)
    assert plain_frame["translation"] == (0.0, 0.0)          # serialize() defaults OFF
    assert plain == serialize(res.geometry, res.parts, res.catalog, **kw)

    centred_frame: dict = {}
    centred = serialize(res.geometry, res.parts, res.catalog, center_on_page=True,
                        frame_out=centred_frame, **kw)
    assert centred_frame["translation"] != (0.0, 0.0)
    assert centred == serialize(res.geometry, res.parts, res.catalog,
                                center_on_page=True, **kw)


def test_switch_off_passes_no_segments(crystal, monkeypatch):
    res, _ = crystal
    monkeypatch.setattr(cc, "MOTIF_AWARE", False)
    assert motif_cost.motif_segments(res.geometry, offset=(11.43, 6.35)) == ()
