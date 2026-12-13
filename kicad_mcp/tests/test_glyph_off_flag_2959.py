"""SR-2959 — a power glyph must not be moved onto the outline of a neighbour's FLAG.

rp2040_min's one-part SWD page (``flash_debug_p3``: J2, a 1x3 header — SWCLK, GND,
SWDIO, pins facing left) shipped its GND triangle on the SWDIO ``global_label``:
``power_glyph_on_label``, LETHAL, "reads as the GND rail on net SWDIO".

The pass that put it there is the one written to prevent it. ``refine_glyph_off_label``
(SR-1991) found the glyph on the SWDIO label at the placer's 2.54 mm stub and moved it to
the first spot clear of every label — sized as PLAIN text. SWCLK and SWDIO leave the
sheet, so the emit draws them as flags: the hex outline, 5.0 mm longer in the scorer's
model and 2.54 mm tall. The "clear" spot at 7.62 mm was past the letters and on the
outline, and the pass's own gate — a pool that registered every label as plain — scored
the move as clearing the finding. Both now size a label of ``Geometry.hex_label_nets``
as the flag it ships as.

Sized right, the placer's search space has no spot at all for this pin: the tiers stop
at 10.16 mm and a five-letter flag is 10.4 mm long, on both neighbouring rows. So on a
sheet that draws flags the pass also offers the run-out — the straight stub lengthened
past the longest tier — and the glyph lands beyond the ends of the two flags.

The control the issue names (the same J2 page of ``cross_sheet/rp2040_flash_gpio``) was
clean for a different reason: there SWCLK / SWDIO are single-pin nets that
``promote_one_label_per_net`` turns into flags on the FILE, and its own restub (SR-2135)
moved the glyph the same 12.7 mm. Cross-sheet flags are drawn by ``serialize`` and no
file pass answers to them.

``tests/datasets/cross_sheet/swd_header_between_flags.spec.json`` is the reduction (two
sheets, one such header each; a ~5 s build against ~7-20 min for rp2040_min). It is
also a hierarchical golden (``test_hier_goldens``), so the page itself is pinned.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.sch.boundary_score import _POWER_GLYPH_ON_LABEL_LETHAL_MM2
from kicad_mcp.authoring.sch.obstacle_pool import Kind, ObstaclePool
from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, PowerSym
from kicad_mcp.authoring.sch_gd.layer1_geometry import glyph_off_label as gol
from kicad_mcp.schematic_inspect import score_schematic_report

_SPEC = (Path(__file__).resolve().parent / "datasets" / "cross_sheet"
         / "swd_header_between_flags.spec.json")
_TIP = (144.78, 105.41)                           # the GND pin's tip, as the solve has it
_FLAGS = frozenset({"SWCLK", "SWDIO"})


def _labels():
    return [LabelGlyph(at=(_TIP[0], _TIP[1] - 2.54), net="SWCLK", rotation=180.0,
                       justify="right"),
            LabelGlyph(at=(_TIP[0], _TIP[1] + 2.54), net="SWDIO", rotation=180.0,
                       justify="right")]


def _gnd(stub_mm: float):
    sym = (_TIP[0] - stub_mm, _TIP[1])
    return PowerSym(at=_TIP, net="GND", outward=(-1.0, 0.0), sym_at=sym, stub=[_TIP, sym])


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("swd_2959")
    res = build_project(json.loads(_SPEC.read_text()), str(out), project_name="swd",
                        engine="sch_gd", strict_footprints=False)
    return out, res


@pytest.mark.parametrize("sheet", ["debug", "mcu"])
@pytest.mark.parametrize("lens", ["production", "eyeball"])
def test_the_header_page_ships_no_glyph_on_a_flag(built, sheet, lens):
    """The issue's page, reduced: 0 LETHAL and 0 HARD in both lenses. On main e91df79c
    ``debug`` read (2, 0, 0, 0) — GND on SWDIO, its PWR_FLAG on SWCLK — and ``mcu``
    (1, 0, 0, 0)."""
    out, _res = built
    rep = score_schematic_report(str(out / f"{sheet}.kicad_sch"), lens=lens)
    assert rep["ok"]
    found = [(v["kind"], v["description"]) for tier in ("lethal", "hard")
             for v in rep["violations"].get(tier, [])]
    assert rep["lex"][:2] == [0, 0], found


def test_the_build_keeps_its_nets(built):
    _out, res = built
    part = res["netlist_partition"]
    assert part["checked"] and part["ok"], part
    assert not part["merged"] and not part["split"] and not part["renamed"], part


def test_a_flag_zone_reaches_past_the_plain_text():
    """The cause: the 7.62 mm spot is clear of the letters and on the flag."""
    plain = gol.label_text_zones(_labels())
    flags = gol.label_text_zones(_labels(), _FLAGS)
    sym = _gnd(7.62).sym_at
    assert gol.glyph_ink_on_labels("GND", sym, 0, plain) == 0.0
    assert gol.glyph_ink_on_labels("GND", sym, 0, flags) >= _POWER_GLYPH_ON_LABEL_LETHAL_MM2
    assert gol.stuck_glyphs(Geometry(power_symbols=[_gnd(7.62)]), plain) == []
    assert gol.stuck_glyphs(Geometry(power_symbols=[_gnd(7.62)]), flags) != []
    for (px0, _py0, px1, py1), (fx0, fy0, fx1, fy1) in zip(
            (z for z, _n in plain), (z for z, _n in flags), strict=True):
        assert fx0 < px0 and fx1 == pytest.approx(px1)      # longer, away from the pin
        assert fy1 - fy0 == pytest.approx(2.54)             # the outline's height,
        assert fy1 > py1                                    # centred on the pin's row


def test_no_flag_nets_is_the_plain_zone_unchanged():
    """A single-sheet build has no flag nets: the zones are the ones before SR-2959."""
    assert gol.label_text_zones(_labels(), frozenset()) == gol.label_text_zones(_labels())
    assert gol.label_text_zones(_labels(), frozenset({"OTHER"})) == gol.label_text_zones(
        _labels())


def test_the_placers_tiers_have_no_spot_between_two_flags_and_the_run_out_does():
    flags = gol.label_text_zones(_labels(), _FLAGS)
    ps = _gnd(2.54)
    assert list(gol._candidates(ps, flags, [], [])) == []
    run_out = list(gol._candidates(ps, flags, [], [], stubs=gol._RUNOUT_STUBS_MM,
                                   lats=(0.0,)))
    assert run_out, "no straight stub clears the two flags"
    sym, path, rot = run_out[0]
    assert sym == pytest.approx((_TIP[0] - 12.7, _TIP[1]))   # the first tier past them
    assert path == [_TIP, sym]                               # straight, down its own row
    assert gol.glyph_ink_on_labels("GND", sym, rot, flags) == 0.0
    assert min(gol._RUNOUT_STUBS_MM) > max(gol._STUBS_MM)    # never a tier twice


def _sheet(hex_nets):
    geometry = Geometry(power_symbols=[_gnd(2.54)], labels=_labels())
    geometry.hex_label_nets = frozenset(hex_nets)
    zones = gol.label_text_zones(geometry.labels, gol._flag_nets(geometry))
    return gol._Sheet(geometry, {}, None, None, frozenset(), zones), geometry


def test_the_run_out_is_offered_only_on_a_sheet_that_draws_flags():
    """Single-sheet builds keep the placer's search space, so they stay byte-identical:
    with plain labels the tiers themselves have spots, and nothing past 10.16 mm is
    offered."""
    sheet, geometry = _sheet(())
    spots = list(sheet.spots(geometry.power_symbols[0], [], []))
    assert spots and len(spots) <= gol._MAX_SCORED
    assert all(abs(sym[0] - _TIP[0]) <= max(gol._STUBS_MM) + 1e-6 for sym, _p, _r in spots)

    sheet, geometry = _sheet(_FLAGS)
    spots = list(sheet.spots(geometry.power_symbols[0], [], []))
    assert 1 <= len(spots) <= gol._MAX_RUNOUT
    assert all(abs(sym[0] - _TIP[0]) > max(gol._STUBS_MM) for sym, _p, _r in spots)


def test_the_gates_pool_sizes_a_flag_as_the_file_does():
    """``_sheet_counts`` scores "the sheet as it ships": a label of a flag net is a
    ``global_label`` in the pool, with the flag's box; without ``flag_nets`` (every
    other caller) each label registers as plain text, as before."""
    from kicad_mcp.authoring.sch.obstacle_pool_from_geometry import (
        _register_geometry_labels,
    )
    geometry = Geometry(labels=_labels())
    plain, flagged = ObstaclePool(), ObstaclePool()
    assert _register_geometry_labels(geometry, plain, 0) == 2
    assert _register_geometry_labels(geometry, flagged, 0, frozenset({"SWDIO"})) == 2
    assert [ob.name for ob in plain.iter_kind(Kind.LABEL)] == ["SWCLK", "SWDIO"]
    assert list(plain.iter_kind(Kind.GLOBAL_LABEL)) == []
    assert [ob.name for ob in flagged.iter_kind(Kind.LABEL)] == ["SWCLK"]
    (swdio,) = flagged.iter_kind(Kind.GLOBAL_LABEL)
    (was,) = (ob for ob in plain.iter_kind(Kind.LABEL) if ob.name == "SWDIO")
    assert swdio.bbox[0] < was.bbox[0] - 3.0                 # the hex outline, past the text
    assert swdio.bbox[3] - swdio.bbox[1] > was.bbox[3] - was.bbox[1]
