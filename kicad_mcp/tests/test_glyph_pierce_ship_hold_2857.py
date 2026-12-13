"""SR-2857 — ``refine_glyph_pierce`` may not cost the shipped sheet a crossing.

The pass's gate holds every scored kind at baseline in the loose in-memory pool,
which is the sheet before the stage that runs next (L3: crossing-trunk -> label)
and before the ship frame's own glyph actors. Measured on lmr33630 under
``{fb_divider}``: BOOT's trunk crosses two foreign wires before the pass, in
both worlds. With the posed column's two GND glyphs left alone L3 converts the
trunk to labels (crossings 3 -> 1, HARD 2 -> 2). With them re-faced a HARD is
gone, L3's no-tier-rise gate refuses the conversion (HARD 1 -> 2), and the
trunk ships across a foreign wire — ``inter_net_wire_crossing``, LETHAL in the
selector's own ruler. The gate now also asks, last, for the crossings and the
``power_glyph_on_label`` count of the sheet as it ships (``_ship_frame_counts``,
L3 dry-run included) and refuses a trial that raises either.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.layer1_geometry import power_glyph_refine as pgr
from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

FIXTURE, COMBO = "lmr33630", {"fb_divider": True}


def _lethals(text: str, *, ink: bool) -> list[str]:
    spec = parse_spec(golden.load_spec(FIXTURE), strict=False)
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "sheet.kicad_sch"
        out.write_text(text)
        return sorted(v["kind"] for v in diagnose(out, spec, ink_overlaps=ink)["violations"]
                      if v["tier"] == "lethal")


def _state(geometry) -> tuple:
    return (list(geometry.wires), list(geometry.labels),
            [(p.sym_at, list(p.stub), p.rotation, p.flag_at, list(p.flag_stub))
             for p in geometry.power_symbols])


def test_posed_lmr33630_ships_without_a_lethal_in_either_lens(monkeypatch):
    """On the pose SR-2857 was reported on (``tests/_fb_pose_pre_3138.py``): SR-3138's
    pose never leaves the trunk across a wire, held or not. A build of its own,
    so the memoised sheet of today's pose is neither read nor replaced."""
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from tests._fb_pose_pre_3138 import pre_3138_pose
    pre_3138_pose(monkeypatch)
    spec = golden.load_spec(FIXTURE)
    text = golden.shipped_text(spec, _run_once(spec, **COMBO), dict(COMBO))
    assert _lethals(text, ink=False) == []
    assert _lethals(text, ink=True) == []


def test_todays_pose_ships_without_a_lethal_in_either_lens():
    text = golden.emit_fixed(FIXTURE, COMBO)
    assert _lethals(text, ink=False) == []
    assert _lethals(text, ink=True) == []


def test_without_the_shipped_hold_the_crossing_ships(monkeypatch):
    """The control: the same build with the hold's kinds emptied is the sheet
    SR-2857 reported, so the test above is asserting this change and not a sheet
    that moved for another reason."""
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from tests._fb_pose_pre_3138 import pre_3138_pose
    pre_3138_pose(monkeypatch)       # the sheet SR-2857 was reported on (see the helper)
    monkeypatch.setattr(pgr, "_SHIP_KINDS", ())
    # SR-3292: the trunk pass converts the crossing wire's net, so hold it off too.
    from silkroute.schematic.authoring.sch_gd import trunk_destrike
    monkeypatch.setattr(trunk_destrike, "DESTRIKE_TRUNKS", False)
    spec = golden.load_spec(FIXTURE)
    # A build of its own: ``emit_fixed`` would hand back the memoised held one.
    text = golden.shipped_text(spec, _run_once(spec, **COMBO), dict(COMBO))
    assert "inter_net_wire_crossing" in _lethals(text, ink=False)


def test_ship_frame_counts_reads_the_settled_sheet_and_restores_the_geometry():
    """``settle`` and the pool builder both work on the geometry in place; the
    counts are of the settled sheet and the geometry comes back as it was."""
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    res = _run_once(golden.load_spec(FIXTURE), **COMBO)
    geom, dpn = res.geometry, getattr(res, "driven_power_nets", frozenset())
    before = _state(geom)
    plain = pgr._ship_frame_counts(geom, res.parts, res.catalog, dpn)
    assert set(plain) == {pgr._SHIP + k for k in pgr._SHIP_KINDS}
    assert _state(geom) == before

    def _drop_every_wire() -> None:
        geom.wires[:] = []
        geom.labels[:] = []

    settled = pgr._ship_frame_counts(geom, res.parts, res.catalog, dpn, _drop_every_wire)
    assert settled[pgr._SHIP + "inter_net_wire_crossing"] == 0
    assert _state(geom) == before


@pytest.mark.parametrize("raised", pgr._SHIP_KINDS)
def test_a_trial_that_raises_a_shipped_kind_is_refused(monkeypatch, raised):
    """The gate itself: with the shipped count reported one higher for every
    state but the one the pass found, no re-face is kept — whatever the loose
    frame says about it."""
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    calls = {"n": 0}

    def _counts(*_a, **_k) -> dict:
        calls["n"] += 1
        return {pgr._SHIP + k: int(k == raised and calls["n"] > 1)
                for k in pgr._SHIP_KINDS}

    reports = []
    real = pgr.refine_glyph_pierce

    def _spy(*a, **k):
        reports.append(real(*a, **k))
        return reports[-1]

    monkeypatch.setattr(pgr, "_ship_frame_counts", _counts)
    monkeypatch.setattr(pgr, "refine_glyph_pierce", _spy)
    _run_once(golden.load_spec(FIXTURE), **COMBO)
    assert calls["n"] > 1, "no trial reached the shipped hold"
    assert reports == [{"n_cleared": 0}]
