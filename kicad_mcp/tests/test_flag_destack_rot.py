"""SR-111(c) — de-stacked PWR_FLAG orientation (wire_through_own_power_body).

A de-stacked PWR_FLAG used to be emitted at rot 0 unconditionally — glyph body
extending ~3.04 mm UP from the anchor. When ``glue._place_flags`` de-stacks the
flag BELOW the branch node (the perpendicular-to-outward candidate on a
horizontal-outward power net), the stub's final leg descends INTO the anchor
and the rot-0 body sits ON that leg: the ``wire_through_own_power_body`` HARD
(crystal_load_caps GND, #111c — the last measured corpus HARD). ``serialize``
now flips exactly those flags to rot 180 (body hangs BELOW the anchor; the
stub touches only the anchor edge, detector pen≈0), mirrored in
``build_pool_from_geometry`` (in-memory pool) and ``_annotation_overrides``
(annotation occupancy) so every scorer sees the emitted footprint.

Covered here:
  (a) the flip rule's truth table — only the vertical-from-above leg flips;
  (b) crystal_load_caps under its RECORDED golden combo: the emitted GND flag
      is rot 180 (the mechanism actually fired — not a layout accident) and
      ``diagnose`` (all eyeball-truth detectors ON) reads ZERO
      wire_through_own_power_body with the (lethal, HARD) floor at (0, 0).

Byte-identity for every other golden (no rot-0 flag drifts) is the golden
harness's job — the flip condition is False for coincident, lateral, and
from-below flags, so their emits are untouched.
"""
from __future__ import annotations

import json
import re

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.serialize import _flag_descends_from_above
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

_PIERCE = "wire_through_own_power_body"


def test_flag_descend_rule_truth_table():
    """(a) Only a vertical stub leg entering the anchor from ABOVE flips."""
    assert _flag_descends_from_above((152.4, 118.11), (152.4, 123.19))
    # from below (flag above the node) — body-up rot 0 is already clean
    assert not _flag_descends_from_above((152.4, 123.19), (152.4, 118.11))
    # horizontal approach — grazes the anchor edge only (detector pen≈0)
    assert not _flag_descends_from_above((149.86, 118.11), (152.4, 118.11))
    # degenerate coincident point — no leg, no flip
    assert not _flag_descends_from_above((152.4, 118.11), (152.4, 118.11))


def test_crystal_downward_flag_emits_rot180_and_clears_pierce(tmp_path):
    """(b) crystal_load_caps' GND flag de-stacks DOWNWARD → rot-180 emit and a
    pierce-free artifact at the (lethal, HARD) = (0, 0) floor."""
    fx = "crystal_load_caps"
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    txt = gh.emit_fixed(fx, combo)

    flags = re.findall(
        r'\(lib_id "power:PWR_FLAG"\)\s*\(at ([\d.]+) ([\d.]+) (\d+)\)', txt)
    assert any(rot == "180" for _x, _y, rot in flags), (
        f"no rot-180 PWR_FLAG in the {fx} emit — the descend-flip never fired "
        f"(flags: {flags}); if _place_flags stopped choosing the downward "
        f"candidate, re-point this canary at a fixture that exercises it")

    sch = tmp_path / f"{fx}.kicad_sch"
    sch.write_text(txt)
    d = diagnose(sch, parse_spec(gh.load_spec(fx), strict=False))
    pierce = [v for v in d["violations"] if v["kind"] == _PIERCE]
    assert pierce == [], f"emit still carries {_PIERCE}: {pierce}"
    lex = tuple(d["lex"])
    assert lex[0] == 0 and lex[1] == 0, f"lethal/HARD floor broken: {lex}"
