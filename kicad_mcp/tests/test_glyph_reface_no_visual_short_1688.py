"""SR-1688 — the seconds-long canary for a 45-minute test nobody's PR ran.

SR-1632 taught the emitter to re-face a stubless power glyph drawn into its own
part. On ``mcu_quad_decoupling`` (combo ``{}``) it turned U1 pin 28's VDD arrow UP
— onto the GND stub of pin 27 — and ``main`` went red on
``test_cross_consumer_lethal_agreement_set``: the production scorer saw a LETHAL
``wire_over_power_glyph`` the selector (overlay-short detectors pinned off) could
not. SR-1690 / PR SR-1694 fixed the repair; this file is about why it took a day to
notice:

* that corpus test builds every fixture through both consumers — ~45 minutes —
  and imports no emitter module, so an emitter diff never selects it; it surfaced
  only on full-suite runs (PR SR-1678, three times);
* SR-1632's own census measured RECORDED combos, and on this fixture the re-face
  fires only at the default one.

So: the same question, for the one fixture that broke, in seconds — and this file
imports ``serialize``, so ``ci_affected`` selects it for the next emitter change.

It is deliberately independent of HOW the repair decides. The rotation table below
is measured by rewriting the single ``(at x y rot)`` line a re-face changes in the
shipped file (a byte diff of ``main`` vs a fix shows exactly that one line), so it
states a fact about the SHEET: at pin 28 the placer's rotation is the only one of
the four the production ruler does not call lethal. Any repair that moves that
glyph is wrong here, whatever its reasoning.
"""
from __future__ import annotations

import re
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.authoring.sch_gd import glyph_reface
from kicad_mcp.authoring.sch_gd import serialize as ser
from kicad_mcp.authoring.sch_gd.verification import invariants as inv
from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

FIXTURE = "mcu_quad_decoupling"
PIN28_AT = re.compile(r"\(at 139\.7000 130\.8100 (\d+)\)")     # the VDD glyph at U1 pin 28
PLACER_ROT = 270


@pytest.fixture(scope="module")
def shipped():
    spec = inv.load_spec(FIXTURE)
    res = cached_run_once(spec, {})
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "sheet.kicad_sch"
        ser.serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                              driven_power_nets=getattr(res, "driven_power_nets", None))
        text = out.read_text()
    return SimpleNamespace(text=text, circuit=parse_spec(spec, strict=False))


def _lethal_kinds(text: str, circuit) -> list[str]:
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "sheet.kicad_sch"
        path.write_text(text)
        card = score_schematic(path, spec=circuit)
    return sorted(v.to_dict()["kind"] for v in card.lethal)


def test_the_emitter_calls_the_repair_this_file_is_selected_for():
    """``ci_affected`` selects tests by import. The repair lives in ``glyph_reface``
    since SR-1690, and a diff there selected ONE file — its own unit test, synthetic
    parts only. Importing the module here is what puts a real sheet behind it; this
    assertion keeps that import honest rather than decorative."""
    assert ser.repair_glyph_drawn_into_own_body is glyph_reface.repair_glyph_drawn_into_own_body


def test_the_shipped_sheet_carries_no_lethal(shipped):
    assert _lethal_kinds(shipped.text, shipped.circuit) == []


def test_both_lethal_consumers_agree_on_the_fixture_1632_re_split():
    r = inv.cross_consumer_lethal(FIXTURE, combo={})
    assert r.agree, r.detail


def test_the_pin28_glyph_ships_at_the_placers_rotation(shipped):
    rots = PIN28_AT.findall(shipped.text)
    assert rots == [str(PLACER_ROT)], (
        f"expected exactly one power symbol at pin 28, at rotation {PLACER_ROT}; got {rots}")


@pytest.mark.parametrize("rot,lethal", [
    (270, []),
    (0, ["wire_over_power_glyph"]),                                     # SR-1632's choice
    (90, ["inter_net_power_symbol_overlap", "wire_over_power_glyph"]),
    (180, ["inter_net_power_symbol_overlap"]),
])
def test_every_other_rotation_of_that_glyph_is_lethal(shipped, rot, lethal):
    """Why the repair must DECLINE here rather than pick a better rotation: there is
    none. Pins 27 (GND) and 28 (VDD) sit 2.54 mm apart and both glyphs are crammed
    at the pin tips — the cure is a placement that gives this glyph a stub, not a
    cleverer re-face."""
    text, n = PIN28_AT.subn(f"(at 139.7000 130.8100 {rot})", shipped.text)
    assert n == 1
    assert _lethal_kinds(text, shipped.circuit) == lethal
