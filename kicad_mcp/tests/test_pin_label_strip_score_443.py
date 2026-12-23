"""#443 — a part or caption drawn in an IC's pin-name strip is a scored defect.

* the kind: ``pin_label_strip_intrusion`` (``sch.pin_label_strip.detect_strip_intrusions``),
  one violation per foreign item per strip, at ``pin_label_strip.TIER``;
* where it is priced: ``score_schematic(detect_pin_label_strip=True)`` — the
  ``schematic_inspect`` production lens and, behind ``pin_label_strip.IN_SELECTION``
  (OFF), the selector's ``scoring._serialized_lex`` — and where it is not:
  ``score_schematic``'s default, the eyeball lens and both ``diagnose`` frames;
* the geometry pool's ``sym/<i>/…`` uuids resolve to their symbol (the ship repair reads
  a pool built from geometry);
* the ship-frame repair (``strip_caption_repair``) takes lt3045's R5 caption out of U1's
  strip without a LETHAL / HARD / SOFT more in either lens;
* the fan-out lever's trigger and improvement, and that it is not offered by default.
"""
from __future__ import annotations

import itertools
import re
import uuid as _uuid
from types import SimpleNamespace

from silkroute.schematic.authoring.sch import pin_label_strip as pls
from silkroute.schematic.authoring.sch.boundary_score import ViolationKind, score_schematic
from silkroute.schematic.authoring.sch.boundary_score_model import Tier
from silkroute.schematic.authoring.sch.obstacle_pool import make_body_obstacle

from kicad_mcp.authoring.sch_gd.verification import golden

KIND = ViolationKind.PIN_LABEL_STRIP_INTRUSION


def _golden_sheet(fixture: str, tmp_path):
    """A committed golden as a scoreable file: its ``<UUID>`` placeholders numbered apart
    (the check tells parts apart by uuid)."""
    n = itertools.count(1)
    text = re.sub(r"<UUID>", lambda _m: str(_uuid.UUID(int=next(n))),
                  golden._canon_path(fixture).read_text())
    p = tmp_path / f"{fixture}.kicad_sch"
    p.write_text(text)
    return p


def _of_kind(score) -> list:
    return [v for v in score.all() if v.kind is KIND]


# --- the kind ----------------------------------------------------------------------


def test_the_kind_is_one_violation_per_intrusion_at_its_tier():
    from tests.test_declared_relay_overlap_427 import _text, _u1_pool
    pool = _u1_pool()
    pool.add(make_body_obstacle("c2", "Device:C", (92.0, 106.8, 96.0, 108.4)))
    pool.add(_text("c2/prop/reference", "Reference", "C2", (96.9, 106.8, 99.4, 108.4)))
    vs = pls.detect_strip_intrusions(pool)
    assert len(vs) == len(pls.strip_intrusions(pool)) == 2
    assert {v.kind for v in vs} == {KIND} and {v.tier for v in vs} == {pls.TIER}
    assert {v.items[0] for v in vs} == {"c2", "c2/prop/reference"}
    assert all(v.items[1] == "u1" for v in vs)


def test_the_tier_is_soft_and_the_selector_lex_does_not_price_it_by_default():
    assert pls.TIER is Tier.SOFT and pls.IN_SELECTION is False


def test_a_geometry_pool_uuid_resolves_to_its_symbol():
    assert pls._owner("sym/9/pinstub/0") == "sym/9"
    assert pls._owner("sym/12/prop/value") == "sym/12"
    assert pls._owner("sym/3") == "sym/3"
    assert pls._owner("0b1e-77/pin/2") == "0b1e-77"
    assert pls._owner("label/4") == "label"


# --- where it is priced --------------------------------------------------------------


def test_score_schematic_prices_it_only_when_asked(tmp_path):
    # tps546c23 still carries intrusions; lt3045, the sheet this read first, has
    # none since its comb stands past U1's strip (#443)
    p = _golden_sheet("tps546c23", tmp_path)
    spec = golden.load_spec("tps546c23")
    off = score_schematic(p, spec=spec)
    on = score_schematic(p, spec=spec, detect_pin_label_strip=True)
    assert _of_kind(off) == []
    n = len(_of_kind(on))
    assert n > 0
    lo, ln = off.lex_tuple(), on.lex_tuple()
    assert ln[int(pls.TIER)] == lo[int(pls.TIER)] + n
    assert [a for i, a in enumerate(ln) if i != int(pls.TIER)] == \
        [a for i, a in enumerate(lo) if i != int(pls.TIER)]


def test_the_production_lens_reports_it_and_the_eyeball_frames_do_not(tmp_path):
    """Production lens: reported. The eyeball lens is ``diagnose``'s ink frame, which
    selection-stage guards read with SOFT held (``lever_wire_first.shipped_not_worse``),
    so a kind there is a selection input; neither it nor the emission frame
    ``diagnose(..., ink_overlaps=False)`` prices it."""
    from silkroute.parts.authoring.pcb.spec_parse import parse_spec
    from silkroute.schematic.authoring.sch_gd.verification.corpus_render import diagnose
    from silkroute.schematic.schematic_inspect import (
        EYEBALL_SCORE_KWARGS,
        score_schematic_report,
    )
    p = _golden_sheet("tps546c23", tmp_path)     # a carrier (lt3045 is clean since #443)
    spec = golden.load_spec("tps546c23")

    def kinds(rep):
        return [v["kind"] for t in rep["violations"].values() for v in t]
    assert KIND.value in kinds(score_schematic_report(str(p), spec=spec))
    assert KIND.value not in kinds(score_schematic_report(str(p), spec=spec, lens="eyeball"))
    assert "detect_pin_label_strip" not in EYEBALL_SCORE_KWARGS
    circuit = parse_spec(spec, strict=False)
    for ink in (True, False):
        assert not any(v["kind"] == KIND.value
                       for v in diagnose(p, circuit, ink_overlaps=ink)["violations"])


def test_one_global_label_does_not_read_it():
    from silkroute.schematic.authoring.sch.one_global_label import REPORT_ONLY_KWARGS
    assert REPORT_ONLY_KWARGS["detect_pin_label_strip"] is False


def test_the_selector_frame_prices_it_and_the_emit_frame_does_not(monkeypatch):
    from silkroute.parts.authoring.pcb.spec_parse import parse_spec
    from silkroute.schematic.authoring.sch_gd.scoring import _serialized_lex
    from silkroute.schematic.authoring.sch_gd.verification.emit_cache import cached_run_once
    spec = golden.load_spec("lt3045")
    res = cached_run_once(spec, _recorded("lt3045"))
    circuit = parse_spec(spec, strict=False)
    off, emit_off = _serialized_lex(res, circuit), _serialized_lex(res, circuit, emit_frame=True)
    monkeypatch.setattr(pls, "IN_SELECTION", True)
    on, emit_on = _serialized_lex(res, circuit), _serialized_lex(res, circuit, emit_frame=True)
    assert on[int(pls.TIER)] > off[int(pls.TIER)]
    assert emit_on == emit_off


def _recorded(fixture: str) -> dict:
    import json
    return json.loads(golden._combo_path(fixture).read_text())["combo"]


# --- the ship-frame caption repair --------------------------------------------------


def test_the_ship_repair_takes_r5s_caption_out_of_u1s_strip(tmp_path, monkeypatch):
    from silkroute.schematic.authoring.sch_gd.pin_label_strip import text_intrusions
    from silkroute.schematic.schematic_inspect import score_schematic_report
    spec, combo = golden.load_spec("lt3045"), _recorded("lt3045")
    fixed = golden.emit_shipped(spec, combo)
    monkeypatch.setitem(golden.SHIP_RUNGS, "strip_caption_repair", False)
    plain = golden.emit_shipped(spec, combo)
    before, after = text_intrusions(plain), text_intrusions(fixed)
    assert len(after) < len(before)
    assert ("free_text", "R5") in {(h["kind"], h["of"]) for h in before}
    assert "[Reference] R5" not in {h["item"] for h in after}
    for lens in ("production", "eyeball"):
        lex = {}
        for name, text in (("plain", plain), ("fixed", fixed)):
            p = tmp_path / f"{name}.kicad_sch"
            p.write_text(text)
            rep = score_schematic_report(str(p), spec=spec, lens=lens)
            lex[name] = [sum(1 for v in rep["violations"][t] if v["kind"] != KIND.value)
                         for t in ("lethal", "hard", "soft")]
        assert all(a <= b for a, b in zip(lex["fixed"], lex["plain"], strict=True)), (lens, lex)


def test_the_repair_is_a_ship_rung_only():
    assert golden.SHIP_RUNGS["strip_caption_repair"] is True
    assert "strip_caption_repair" not in golden.SERIALIZE_KW


# --- the fan-out lever ---------------------------------------------------------------


def test_the_fan_out_lever_is_registered_last():
    from silkroute.schematic.authoring.sch_gd import lever_fan_out
    from silkroute.schematic.authoring.sch_gd.registry import LEVERS
    lv = next(lv for lv in LEVERS if lv.name == "decap_fan_out")
    assert lv.rank == max(x.rank for x in LEVERS)
    combo = lv.candidates(None, ({"pin_anchor": True},))[0]
    assert combo == {"pin_anchor": True, lever_fan_out.FLAG: True}


def test_the_fan_out_lever_is_not_offered_by_default():
    from silkroute.schematic.authoring.sch_gd import lever_fan_out as fo
    assert fo.OFFERED is False
    caps = SimpleNamespace(circuit=SimpleNamespace(parts=[SimpleNamespace(ref="C1")]))
    assert not fo.trigger(caps, ({}, "a", 0.0, (0, 0, 5, 3)))


def test_the_fan_out_lever_fires_and_judges_on_the_strip_count(monkeypatch):
    from silkroute.schematic.authoring.sch_gd import lever_fan_out as fo
    monkeypatch.setattr(fo, "OFFERED", True)
    counts = {"a": 3, "b": 1, "c": 3}
    monkeypatch.setattr(fo, "strip_count", lambda build: counts[build[1]])
    shipped = {"a": 2, "b": 1, "c": 2, "h": 1}
    monkeypatch.setattr(fo, "shipped_count", lambda ctx, combo: shipped.get(combo.get("k", "a")))
    caps = SimpleNamespace(circuit=SimpleNamespace(parts=[SimpleNamespace(ref="C1")]))
    no_caps = SimpleNamespace(circuit=SimpleNamespace(parts=[SimpleNamespace(ref="R1")]))
    chosen = ({}, "a", 0.0, (0, 0, 5, 3))
    assert fo.trigger(caps, chosen)
    assert not fo.trigger(no_caps, chosen)
    assert not fo.trigger(caps, ({fo.FLAG: True}, "a", 0.0, (0, 0, 5, 3)))
    counts["z"] = 0
    assert not fo.trigger(caps, ({}, "z", 0.0, (0, 0, 0, 0)))
    shipped["q"] = 0       # an intrusion the candidate frame draws and the ship does not
    assert not fo.trigger(caps, ({"k": "q"}, "a", 0.0, (0, 0, 5, 3)))
    from silkroute.schematic.authoring.sch_gd import ship_guard
    ink = {"b": (0, 1, 4, 4), "a": (0, 1, 9, 9), "h": (0, 2, 0, 0)}
    monkeypatch.setattr(ship_guard, "shipped_ink_lex",
                        lambda spec, combo: ink.get(combo.get("k")))
    caps.spec = {}
    chosen = ({"k": "a"}, "a", 0.0, (0, 0, 5, 3))
    assert fo.improves(caps, ({"k": "b"}, "b", 0.0, (0, 0, 5, 9)), chosen)
    assert not fo.improves(caps, ({"k": "b"}, "b", 0.0, (0, 0, 6, 0)), chosen)   # SOFT up
    assert not fo.improves(caps, ({"k": "b"}, "c", 0.0, (0, 0, 2, 0)), chosen)   # no fewer
    counts["h"] = 1
    assert not fo.improves(caps, ({"k": "h"}, "h", 0.0, (0, 0, 2, 0)), chosen)   # ink HARD up
    assert not fo.improves(caps, ({"k": "x"}, "b", 0.0, (0, 0, 2, 0)), chosen)   # unmeasured
    shipped["s"] = 2       # fewer in the candidate frame, as many on the shipped sheet
    ink["s"] = (0, 0, 0, 0)
    assert not fo.improves(caps, ({"k": "s"}, "b", 0.0, (0, 0, 2, 0)), chosen)
