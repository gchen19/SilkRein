"""SR-1920 — a pinned rescue and an unpinned one must not share a memo entry.

At SR-1920 ``rescue_levers(..., pinned_refs=...)`` walked the ladder WITHOUT the
SR-1596 per-rung lethal floor (37de3895 / PR SR-1679), so on a carrier where a rung
manufactures a ship-frame LETHAL the two calls reached DIFFERENT answers, and a
shared bare-spec memo key cross-served them. SR-1927 measured the floor's premise
false (``pinned_refs`` does not change the emitted sheet) and made the floor
run pinned too, so the two answers now AGREE; the pin-keyed memo stays as a
defensive split.

Pinned here:
  * the memo key: unpinned/default keeps EXACTLY the bare spec key (no golden
    moves), a pin set gets its own key, the poses are part of it, and a JSON
    list pose keys the same as a tuple pose;
  * the real ladder, run pinned and unpinned in one process in BOTH orders:
    each call walks its own ladder and the floor declines the
    LETHAL-manufacturing rung (SR-1927) — no order serves a pinned build an
    answer the floor never judged.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd import glue
from kicad_mcp.authoring.sch_gd import registry as reg
from kicad_mcp.authoring.sch_gd import registry_rescue as RR
from kicad_mcp.authoring.sch_gd.selection import _spec_key
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from tests.util.rebind import rebind_everywhere

_FX = "current_source"
_RUNG_KIND, _RUNG = "label_inside_body", "interior_pin_labels"


def _pins(spec, *, dx=0.0, as_list=False):
    p = spec["parts"][0]
    x, y = (p.get("at_mm") or (100.0, 50.0))[:2]
    pose = [[x + dx, y], 0] if as_list else ((x + dx, y), 0.0)
    return {p["ref"]: pose}


# -- the key --------------------------------------------------------------

def test_unpinned_key_is_the_bare_spec_key():
    spec = gh.load_spec(_FX)
    assert RR._rescue_context(spec, None, (), False)[2] == _spec_key(spec)
    assert RR._rescue_context(spec, {}, (), False)[2] == _spec_key(spec)


def test_a_pinned_call_gets_its_own_key():
    spec = gh.load_spec(_FX)
    bare = RR._rescue_context(spec, None, (), False)[2]
    pinned = RR._rescue_context(spec, _pins(spec), (), False)[2]
    assert pinned != bare
    assert isinstance(pinned, tuple) and pinned[0] == bare
    # pinned + naming is distinct from naming alone too
    assert (RR._rescue_context(spec, _pins(spec), (), True)[2]
            != RR._rescue_context(spec, None, (), True)[2])


def test_the_poses_are_part_of_the_key():
    spec = gh.load_spec(_FX)
    k0 = RR._rescue_context(spec, _pins(spec), (), False)[2]
    k1 = RR._rescue_context(spec, _pins(spec, dx=2.54), (), False)[2]
    kl = RR._rescue_context(spec, _pins(spec, as_list=True), (), False)[2]
    assert k0 != k1
    assert k0 == kl
    hash(k0)


# -- the real ladder, both orders -----------------------------------------

@pytest.fixture
def ladder(monkeypatch):
    """The real ``rescue_levers`` with the expensive parts stubbed: one rung
    (``interior_pin_labels``) always engages, and the SR-1596 lens says its
    composed emit ships a LETHAL the incumbent does not (the ltm4644 shape).
    Since SR-1927 the floor declines it pinned AND unpinned. ``lens_calls``
    records the floor's measurements, so a decline is provably the floor's and
    a memo hit (no measurement) is visible."""
    rebind_everywhere(monkeypatch, reg, "_RESCUE_COMBO_CACHE", {})
    lens_calls: list = []

    def _lens(spec, combo, **kw):
        lens_calls.append(dict(combo))
        return {"power_glyph_on_label": 1} if combo.get(_RUNG) else {}

    rebind_everywhere(monkeypatch, reg, "_final_frame_lethal_kinds", _lens)
    rebind_everywhere(monkeypatch, reg, "_final_frame_legibility",
                      lambda res, circuit: {_RUNG_KIND: 1})
    rebind_everywhere(monkeypatch, reg, "_shipped_tuple",
                      lambda combo, res, circuit: (combo, res, 0.0,
                                                   (0, 0, 0, 0), 0, 0, 0))

    def _rung(spec, chosen, cur, flag, circuit, _ctx):
        if flag != _RUNG:
            return None
        return ((dict(chosen[0], **{flag: True}), "rung-build", 0.0,
                 (0, 0, 0, 0), 0, 0, 0), {}, (0, 0, 1))

    rebind_everywhere(monkeypatch, reg, "_try_rescue_rung", _rung)
    monkeypatch.setattr(glue, "_run_once",
                        lambda spec, **kw: ("rebuild", dict(kw)))
    spec = gh.load_spec(_FX)

    def run(pinned):
        combo, _ = reg.rescue_levers(
            spec, {}, "incumbent",
            pinned_refs=_pins(spec) if pinned else None)
        return dict(combo)
    run.lens_calls = lens_calls
    return run


#: The floor-declined answer — the same pinned and unpinned since SR-1927.
_ANSWER: dict = {}


def test_each_call_is_judged_by_the_floor_cold(ladder):
    """Non-vacuity: measured cold, each in a fresh memo, the floor MEASURES the
    rung — pinned too (SR-1927) — and declines it."""
    assert ladder(pinned=False) == _ANSWER
    assert ladder.lens_calls, "the unpinned floor never measured"
    RR._RESCUE_COMBO_CACHE.clear()
    ladder.lens_calls.clear()
    assert ladder(pinned=True) == _ANSWER, (
        "the pinned rescue kept a rung that manufactures a LETHAL (SR-1927)")
    assert ladder.lens_calls, "the pinned floor never measured"


def test_unpinned_then_pinned(ladder):
    assert ladder(pinned=False) == _ANSWER
    ladder.lens_calls.clear()
    assert ladder(pinned=True) == _ANSWER
    assert ladder.lens_calls, (
        "the pinned build was served the unpinned rescue's cached answer "
        "instead of walking its own ladder")


def test_pinned_then_unpinned(ladder):
    assert ladder(pinned=True) == _ANSWER
    ladder.lens_calls.clear()
    assert ladder(pinned=False) == _ANSWER
    assert ladder.lens_calls, (
        "the unpinned build was served the pinned rescue's cached answer "
        "instead of walking its own ladder")


# -- a real carrier (slow) --------------------------------------------------

#: Measured 2026-10-04 on main 63128741: the registry pick is
#: {connection_aware_orient, decap_power_hop, port_labels}; the unpinned rescue
#: adds ``interior_pin_labels``, the pinned one (floor skipped) added
#: ``label_outward_justify`` — the rung the SR-1596 floor declines. Since SR-1927
#: the floor runs pinned too, so both ship the recorded combo.
_CARRIER = "timer_555_pwm"


@pytest.mark.slow
def test_real_carrier_pinned_and_unpinned_each_get_their_own_rescue():
    """The end-to-end shape, both orders in one process (~3 min). Before SR-1920
    the second call of each order was served the first one's answer; before
    SR-1927 the pinned call shipped ``label_outward_justify``, the rung the
    floor declines."""
    from kicad_mcp.authoring.sch_gd.selection import _auto_select_levers
    spec = gh.load_spec(_CARRIER)
    pins = _pins(spec)

    def shipped(**ctx):
        return dict(_auto_select_levers(spec, **ctx).lever_selection["combo"])

    RR._RESCUE_COMBO_CACHE.clear()
    try:
        bare_first = shipped()
        pinned_second = shipped(pinned_refs=pins)
        RR._RESCUE_COMBO_CACHE.clear()
        pinned_first = shipped(pinned_refs=pins)
        bare_second = shipped()
    finally:
        RR._RESCUE_COMBO_CACHE.clear()

    import json
    recorded = json.loads(
        (gh.GOLDEN_DIR / f"{_CARRIER}.combo.json").read_text())["combo"]
    assert bare_first == bare_second == recorded, (bare_first, bare_second)
    assert pinned_first == pinned_second == recorded, (
        f"{_CARRIER}: the pinned rescue shipped {sorted(pinned_first)}, not the "
        f"recorded {sorted(recorded)} — the SR-1596 floor did not judge it (SR-1927)")
