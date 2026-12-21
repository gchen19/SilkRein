"""#320: a power-glyph re-stub is not drawn through a part body.

In #210, Opus t2's ``usb_hs_si`` spec (20 parts, no position hints) shipped two
eyeball-lens LETHALs at one decoupler: a ``+3V3`` arrow on C7's body and a wire
through C7's plates. The agent cleared them by hand with ``move_symbol``.

Traced on main 2f60b6b: wire hygiene's ``restub_dirty_power`` found the arrow on
the FT232H's VCCIO pin 46 dirty and took the first clean spot of its fan, a
10.16 mm stub whose lateral leg ran along C7's pin axis: through C7's GND lead and
plates, ending with the arrow on the far lead. The fan checked the glyph's spot
against bodies (SR-2794), never the stub that reaches it. The cleanup gate that
keeps the pass's work scores with ``detect_wire_body_lethal=False``, so it saw no
LETHAL rise (lex ``(0, 4, 48, 39) -> (0, 4, 49, 28)``). The pass runs in the base
build, so every lever combo carried it: the selection, the rescue and the
SR-2209 ship guard had no cleaner sheet to pick. The shipped production ruler did
report it (``wire_through_body``).

The fan now refuses a candidate whose stub cuts a body interior, with the hop
rerouter's own predicate (``wire_cleanup._seg_through_bbox``).
"""
from __future__ import annotations

import itertools
import json
import re
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.ir import Geometry, PowerSym, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry import power_restub as pr
from kicad_mcp.authoring.sch_gd.occupancy import power_symbol_bbox

_SPEC = Path(__file__).parent / "fixtures" / "usb_hs_si_320" / "opus_t2.json"

#: C7's body and the stub the fan took on the trace (geometry frame, before the
#: sheet offset), pin 46's tip first.
_C7 = (197.358, 10.668, 198.882, 14.732)
_TAKEN = [(195.58, 22.86), (195.58, 12.7), (200.66, 12.7)]


def test_the_traced_stub_cuts_c7():
    assert pr._path_cuts_body(_TAKEN, {"C7": _C7})


def test_a_stub_that_only_reaches_a_body_edge_does_not_cut_it():
    """A stub ending on a pin tip at the outline, or running past the body, is
    not a cut (0.3 mm inset)."""
    assert not pr._path_cuts_body([(195.58, 12.7), (197.358, 12.7)], {"C7": _C7})
    assert not pr._path_cuts_body([(195.58, 22.86), (195.58, 12.7)], {"C7": _C7})
    assert not pr._path_cuts_body(_TAKEN, {})


def _restub(bodies):
    """A stubless ``+3V3`` arrow on an up-facing pin, dirty because a foreign wire
    runs through its pin. Every candidate of the fan leaves straight up the pin."""
    ps = PowerSym(at=(0.0, 0.0), net="+3V3", rotation=0.0, outward=(0.0, -1.0),
                  sym_at=(0.0, 0.0), stub=[])
    geo = Geometry()
    geo.power_symbols = [ps]
    geo.wires = [WireSeg(a=(-10.16, 0.0), b=(10.16, 0.0), net="SIG")]
    n = pr.restub_dirty_power(geo, pin_tips={("U1", "46"): ps.at},
                              pwr_pin_owner={id(ps): ("U1", "46")},
                              glyph_bbox=power_symbol_bbox, bodies=bodies,
                              net_refs={"+3V3": {"U1", "C7"}})
    return n, ps


def test_without_a_body_in_the_way_the_glyph_is_restubbed():
    n, ps = _restub({})
    assert n == 1 and ps.sym_at == (0.0, -2.54)


def test_the_glyph_stays_put_rather_than_stub_through_a_body():
    """A cap across the pin's axis, 0.4-2.2 mm out: the first leg of every
    candidate crosses it. On main the fan took the 2.54 mm stub through it."""
    n, ps = _restub({"C7": (-0.76, -2.2, 0.76, -0.4)})
    assert n == 0
    assert ps.sym_at == (0.0, 0.0) and ps.stub == []


@pytest.mark.slow
def test_the_paid_spec_ships_no_lethal_at_c7(tmp_path):
    """The agent's spec, ``board`` and ``pcb_*`` fields dropped (the schematic stage
    does not read them), shipped under ``{}`` as the golden harness ships it
    (~60 s). Selection picked ``open_lanes=0`` on the paid run; that combo ships
    the same C7 defect on main, so ``{}`` stands in for it. On main this reads
    ``wire_through_body`` + ``wire_on_body`` with the ship guard's ruler, eyeball
    lens ``(1, 8, 7, 16)``; fixed ``{}`` and ``(0, 6, 7, 15)``."""
    from silkroute.parts.authoring.pcb.spec_parse import parse_spec

    from kicad_mcp.authoring.sch_gd.ship_lethal_guard import shipped_lethal_kinds
    from kicad_mcp.authoring.sch_gd.verification import golden
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

    spec = json.loads(_SPEC.read_text())
    circuit = parse_spec(spec, strict=False)
    shipped = golden.shipped_build(spec, cached_run_once(spec, {}), {})
    assert not shipped_lethal_kinds(spec, shipped, circuit)
    n = itertools.count()
    sch = tmp_path / "usb_hs.kicad_sch"
    sch.write_text(re.sub("<UUID>", lambda _m: f"00000000-0000-4000-8000-{next(n):012d}",
                          golden._serialize(shipped)))
    lethal = [v for v in diagnose(sch, circuit)["violations"] if v["tier"] == "lethal"]
    assert lethal == []
