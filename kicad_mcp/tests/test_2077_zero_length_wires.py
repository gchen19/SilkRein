"""SR-2077 — no shipped sheet carries a wire written with two identical endpoints.

Nine such wires sat in six committed emit goldens. None came from a motif: eight
are ``place_port_labels`` "stubbing" a port label that stayed AT its pin
(``_slide_clear_anchor``'s ``k = 0`` step returns ``_snap(pin + outward * 0.0)``,
one bit off the raw pin, so ``anchor != boundary`` holds), and one is
``_repair_floating_pins`` splicing a raw endpoint onto a snapped vertex. The
serializer's degenerate filter compared FLOATS, and ``_snap_endpoint`` keeps a
pin-coincident endpoint exact, so nothing collapsed them: ``132.07999999999998``
and ``132.08`` both print ``132.0800``.

Each one also fed two endpoints to the junction pass, which draws a dot at three:
eight of the nine put a junction dot on a pin that has ONE wire.

The wires are read through the S-expr parser, never by matching text.
"""
from __future__ import annotations

import json

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring.sch_gd.serialize_grid import _emits_as_point
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

# The six fixtures whose shipped sheet carried one, with how many (issue census,
# reproduced). Since SR-2104 fixed the sources, no frame of theirs carries one.
_CARRIERS = {
    "ams1117": 1, "led_bank4": 2, "lt8640s": 2, "mcu_dec_bank": 2,
    "mosfet_high_side_switch": 1, "opamp_summing": 1,
}


def _written(v) -> str:
    return f"{float(v):.4f}"


def _wires(text: str) -> list[tuple[tuple[str, str], ...]]:
    """Every ``(wire …)``'s endpoints as WRITTEN (``%.4f`` strings)."""
    out = []
    for w in sexpr.find_all(sexpr.loads(text), "wire"):
        pts = tuple((_written(p[1]), _written(p[2])) for p in sexpr.find_all(w, "xy"))
        assert len(pts) >= 2, f"wire with {len(pts)} point(s): {w!r}"
        out.append(pts)
    return out


def _point_wires(text: str) -> list[tuple[str, str]]:
    return [pts[0] for pts in _wires(text) if len(set(pts)) == 1]


def _flag_anchors(text: str) -> set[tuple[str, str]]:
    return {(_written(at[1]), _written(at[2]))
            for s in sexpr.find_all(sexpr.loads(text), "symbol")
            if (lib := sexpr.first(s, "lib_id")) and lib[1] == "power:PWR_FLAG"
            and (at := sexpr.first(s, "at"))}


def _junctions(text: str) -> set[tuple[str, str]]:
    out = set()
    for j in sexpr.find_all(sexpr.loads(text), "junction"):
        at = sexpr.find_all(j, "at")[0]
        out.add((_written(at[1]), _written(at[2])))
    return out


def test_written_point_test_sees_through_float_noise():
    # the two values the ams1117 wire actually carried
    assert _emits_as_point((132.07999999999998, 99.05999999999999),
                           (132.08, 99.05999999999999))
    assert (132.07999999999998, 99.05999999999999) != (132.08, 99.05999999999999)
    # one written unit apart is a real (if tiny) wire, not a point
    assert not _emits_as_point((132.08, 99.06), (132.0801, 99.06))
    assert not _emits_as_point((132.08, 99.06), (132.08, 100.33))


def test_no_committed_golden_carries_a_zero_length_wire():
    goldens = sorted(gh.GOLDEN_DIR.glob("*.canon.sch"))
    assert len(goldens) >= 100, f"only {len(goldens)} canon goldens under {gh.GOLDEN_DIR}"
    scanned = 0
    offenders: list[str] = []
    for gp in goldens:
        text = gp.read_text()
        scanned += len(_wires(text))
        offenders += [f"{gp.name[:-len('.canon.sch')]}: wire at {pt}"
                      for pt in _point_wires(text)]
    assert scanned > 1500, f"scanned only {scanned} wires — parser or corpus changed shape"
    assert not offenders, (
        f"{len(offenders)} zero-length wire(s) in the committed goldens "
        f"(of {scanned} wires scanned):\n  " + "\n  ".join(offenders))


@pytest.mark.parametrize("fx", sorted(_CARRIERS))
def test_fresh_emit_of_a_former_carrier_has_no_point_wire(fx):
    """The shipped emit of each former carrier has none, and (SR-2104) neither has
    the SAME build serialized without the ship-frame rung: the sources no longer
    create them, so the rung has nothing to drop and the two frames agree."""
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    spec = gh.load_spec(fx)
    shipped = gh.emit_fixed(fx, combo)
    # cached_run_once hands out a private copy per call (serialize mutates geometry)
    raw = gh.serialize_shipped(cached_run_once(spec, combo), omit_invented_titles=True)

    assert _point_wires(raw) == [], (
        f"{fx}: the un-collapsed frame carries {len(_point_wires(raw))} point "
        f"wire(s) — a SR-2104 source is creating them again")
    assert _point_wires(shipped) == []
    # SR-3292's trunk pass converts a striking wire net to per-pin labels on the
    # shipped build only, so the ship frame may drop wires but adds none, save the
    # stub of a PWR_FLAG that got a place of its own there (#915).
    flags = _flag_anchors(shipped)
    added = [w for w in _wires(shipped) if w not in set(_wires(raw))]
    assert [w for w in added if not flags & set(w)] == []
    # ... and no dot, save the one where such a stub, or such a flag, joins its net (#1239).
    joints = flags.union(*added)
    assert _junctions(shipped) - _junctions(raw) - joints == set()


def test_scoring_frames_carry_no_point_wire():
    """A plain ``serialize`` (what every in-pipeline scoring frame calls) writes
    none either since SR-2104 fixed the sources; on SR-2077's tree it wrote one here."""
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    fx = "mosfet_high_side_switch"
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    res = cached_run_once(gh.load_spec(fx), combo)
    text = serialize(res.geometry, res.parts, res.catalog, **gh.SERIALIZE_KW)
    assert len(_wires(text)) > 5
    assert _point_wires(text) == []


def test_public_writer_ships_no_point_wire(tmp_path):
    """``build_sch`` (the file a user receives) carries the rung too."""
    from kicad_mcp.authoring.sch_writer import build_sch
    fx = "mosfet_high_side_switch"
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    sch = tmp_path / f"{fx}.kicad_sch"
    build_sch(gh.load_spec(fx), sch, preserve_edits=False, engine="sch_gd",
              sch_gd_levers=dict(combo))
    text = sch.read_text()
    assert len(_wires(text)) > 5
    assert _point_wires(text) == []
