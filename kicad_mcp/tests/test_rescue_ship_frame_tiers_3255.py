"""SR-3255 — the SR-102 rescue may not veto a rung on a LETHAL / HARD that only the
selection frame carries.

``_try_rescue_rung`` scores both builds through ``_shipped_tuple`` →
``_serialized_lex``, the selector's cheap legacy frame (SR-628: no
``SERIALIZE_KW``, no ship step). On SR-3000's branch (eea09f36f) that frame read a
``label_inside_body`` HARD on dp83848's ``label_outward_justify`` rung (PFB over
R3, 0.62 mm²) that the shipped sheet does not carry; ``_override_holds`` refused
the rung, and TXD0 / TXD1 shipped struck by their own wires.

The fix re-judges ONLY the two never-declinable tiers, ONLY when every other
guarded dimension holds, on the sheet ``golden.shipped_text`` writes — in both
the production scorer and the SR-126 guard's diagnose lens. These tests drive the
real ``_try_rescue_rung`` / ``_override_holds`` with stubbed measurements: a
frame-only HARD is admitted; a HARD the shipped sheet also carries, a
wire-on-pin trade (SR-1274), an unmeasurable lens and a naming context all keep
the decline.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd import registry_rescue as RR
from kicad_mcp.authoring.sch_gd import selection as SEL
from kicad_mcp.authoring.sch_gd import ship_guard as SG
from kicad_mcp.authoring.sch_gd.verification import emit_cache

FLAG = "label_outward_justify"
INC = {"port_labels": True}
CAND = {**INC, FLAG: True}


def _key(combo):
    return tuple(sorted(combo.items()))


def _rig(monkeypatch, *, sel_hard=(0, 1), wofp=(0, 0), prod=((0, 0), (0, 0)),
         diag=((0, 0), (0, 0))):
    """Stub every measurement ``_try_rescue_rung`` takes. ``sel_hard`` is the
    selection-frame HARD count (incumbent, candidate); ``wofp`` the faithful
    wire-over-foreign-pin count; ``prod`` / ``diag`` the shipped lenses'
    ``(lethal, hard)`` (incumbent, candidate) — ``None`` = unmeasurable."""
    builds = {_key(INC): "inc_res", _key(CAND): "cand_res"}
    monkeypatch.setattr(emit_cache, "cached_run_once",
                        lambda spec, combo, ctx=None: builds[_key(combo)])
    # The rung's target: 2 label_over_pin_text (soft) on the incumbent, 0 after.
    counts = {"inc_res": {"label_over_pin_text": 2}, "cand_res": {}}
    monkeypatch.setattr(RR, "_final_frame_legibility", lambda res, c: counts[res])
    sel = {"inc_res": (0, sel_hard[0], 10, 5), "cand_res": (0, sel_hard[1], 8, 5)}
    monkeypatch.setattr(RR, "_shipped_tuple",
                        lambda combo, res, c: (combo, res, 0.0, sel[res], 0, 0, 0))
    monkeypatch.setattr(RR, "_netlist_preserved", lambda res, spec: True)
    w = {"inc_res": wofp[0], "cand_res": wofp[1]}
    monkeypatch.setattr(SEL, "_orient_override_metrics",
                        lambda res, c: (0, w[res], 0, 0, 0))
    for name, (inc, cand) in (("shipped_prod_lex", prod), ("shipped_diag_lex", diag)):
        table = {_key(INC): inc and (*inc, 3, 4), _key(CAND): cand and (*cand, 3, 4)}
        monkeypatch.setattr(SG, name, lambda spec, combo, res=None, t=table: t[_key(combo)])


def _rung(ctx=None):
    chosen = RR._shipped_tuple(INC, "inc_res", None)
    return RR._try_rescue_rung({"parts": []}, chosen, (0, 0, 2), FLAG, None, ctx or {})


def test_a_hard_only_the_selection_frame_carries_does_not_veto_the_rung(monkeypatch):
    """THE SR-3255 case: the candidate's selection frame reads +1 HARD, both
    shipped sheets read 0 — the rung is admitted (main declined it)."""
    _rig(monkeypatch)
    hit = _rung()
    assert hit is not None, "a selection-frame-only HARD vetoed the rung (SR-3255)"
    assert hit[0][0] == CAND
    assert hit[2] == (0, 0, 0)


def test_a_hard_the_shipped_sheet_also_carries_still_vetoes(monkeypatch):
    _rig(monkeypatch, prod=((0, 0), (0, 1)))
    assert _rung() is None


def test_every_shipped_lens_must_hold(monkeypatch):
    """Production holds, the SR-126 guard's lens reads the HARD: declined."""
    _rig(monkeypatch, diag=((0, 2), (0, 3)))
    assert _rung() is None


def test_a_shipped_lethal_rise_vetoes_even_with_fewer_hards(monkeypatch):
    """Both tiers are held elementwise, like ``_override_holds`` — no
    lexicographic trade of a LETHAL for HARDs."""
    _rig(monkeypatch, prod=((0, 3), (1, 0)))
    assert _rung() is None


def test_the_wire_on_pin_trade_1274_closed_is_still_refused(monkeypatch):
    """The shipped lens is reached only when every OTHER guarded dimension
    holds: a rung that pays a wire_over_foreign_pin is declined as before."""
    _rig(monkeypatch, wofp=(0, 2))
    assert _rung() is None


@pytest.mark.parametrize("which", ["prod", "diag"])
def test_an_unmeasurable_shipped_lens_keeps_the_decline(monkeypatch, which):
    _rig(monkeypatch, **{which: ((0, 0), None)})
    assert _rung() is None


@pytest.mark.parametrize("ctx", [{"hex_label_nets": frozenset({"A"})},
                                 {"wire_net_names": True}])
def test_a_naming_context_keeps_the_selection_frame_verdict(monkeypatch, ctx):
    """The shipped lenses build context-free sheets; under a naming context
    they would judge a sheet this caller does not ship (SR-1875)."""
    _rig(monkeypatch)
    assert _rung(ctx) is None


def test_a_rung_the_selection_frame_already_admits_never_asks_the_shipped_lens(
        monkeypatch):
    """Tightens nothing: the historical accept path is unchanged."""
    _rig(monkeypatch, sel_hard=(1, 1), prod=(None, None), diag=(None, None))
    assert _rung() is not None
