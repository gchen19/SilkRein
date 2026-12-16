"""SR-3365 — the fold offers a declined lever again once a later lever has changed
the sheet it was judged against.

lt8640's shape, with stand-in levers: ``names`` (rank 7) is declined against
the pick at rank 7, ``replace`` (rank 10) is accepted and re-places the sheet,
and on that sheet ``names`` would be accepted. Before SR-3365 nothing offered it
again.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from silkroute.schematic.authoring.sch_gd import fold_reoffer as fr
from silkroute.schematic.authoring.sch_gd import registry_select as rs


def _build(combo):
    """A stand-in build tuple: only slot 0 (the combo) is read here."""
    return (dict(combo), None, 0.0, (0, 0, 0, 0), None, 0, 0)


def _merge_lever(name, rank, accept, trigger=lambda ctx, chosen: True):
    """A lever that adds its own flag to the pick."""
    return SimpleNamespace(
        name=name, rank=rank, trigger=trigger, accept=accept,
        candidates=lambda ctx, chosen: ({**chosen[0], name: True},))


def _replace_lever(name, rank, accept):
    """A lever that replaces the combo, as ``connection_aware_orient`` does."""
    return SimpleNamespace(
        name=name, rank=rank, trigger=lambda ctx, chosen: True, accept=accept,
        candidates=lambda ctx, chosen: ({name: True},))


def _fold(levers, monkeypatch, seed=None, budget=None, seen=None):
    built = []

    def build(spec, circuit, combo, key, budget):
        built.append(dict(combo))
        return _build(combo)

    monkeypatch.setattr(rs, "_budgeted_build", build)
    out = rs._fold(None, None, None, None, seed or _build({}),
                   sorted(levers, key=lambda lv: lv.rank), budget, seen=seen)
    return out, built


def _names_needs_replace():
    """``names`` is accepted only on a sheet ``replace`` has re-placed."""
    names = _merge_lever("names", 7, lambda ctx, cand, chosen: bool(chosen[0].get("replace")))
    replace = _merge_lever("replace", 10, lambda ctx, cand, chosen: True)
    return names, replace


def test_extends_is_a_proper_superset_of_flags():
    assert fr.extends({"a": True, "b": True}, {"a": True})
    assert not fr.extends({"a": True}, {"a": True})              # nothing added
    assert not fr.extends({"b": True}, {"a": True})              # a flag dropped
    assert not fr.extends({"a": False, "b": True}, {"a": True})  # a flag changed


def test_a_decline_is_stale_only_after_a_later_acceptance():
    ledger = fr.Declined()
    ledger.declined("early")
    assert ledger.stale == []
    ledger.accepted()
    ledger.declined("late")
    assert ledger.stale == ["early"]


def test_the_fold_reoffers_a_lever_declined_before_a_later_acceptance(monkeypatch):
    names, replace = _names_needs_replace()
    seen: list = []
    out, built = _fold([names, replace], monkeypatch, seen=seen)
    assert out[0] == {"replace": True, "names": True}
    # one more build than the one-pass fold made, and it is in the rescue's pool
    assert built == [{"names": True}, {"replace": True}, {"replace": True, "names": True}]
    assert [t[0] for t in seen] == built


def test_the_fold_is_order_independent_with_the_reoffer(monkeypatch):
    names, replace = _names_needs_replace()
    a, _ = _fold([names, replace], monkeypatch)
    b, _ = _fold([replace, names], monkeypatch)
    assert a[0] == b[0]


def test_switched_off_the_fold_is_the_one_pass_fold(monkeypatch):
    monkeypatch.setattr(fr, "REOFFER_DECLINED", False)
    names, replace = _names_needs_replace()
    out, built = _fold([names, replace], monkeypatch)
    assert out[0] == {"replace": True}
    assert built == [{"names": True}, {"replace": True}]


def test_no_later_acceptance_no_extra_build(monkeypatch):
    """A decline with nothing accepted after it was judged against the pick the
    fold ends on: it is not offered again."""
    first = _merge_lever("first", 3, lambda ctx, cand, chosen: True)
    names = _merge_lever("names", 7, lambda ctx, cand, chosen: False)
    late = _merge_lever("late", 10, lambda ctx, cand, chosen: False)
    out, built = _fold([first, names, late], monkeypatch)
    assert out[0] == {"first": True}
    assert built == [{"first": True}, {"first": True, "names": True},
                     {"first": True, "late": True}]


def test_a_reoffered_lever_keeps_its_own_verdict(monkeypatch):
    """The re-offer relaxes nothing: a lever that declines again is not taken,
    and one whose trigger no longer fires is not built."""
    again = _merge_lever("again", 5, lambda ctx, cand, chosen: False)
    quiet = _merge_lever("quiet", 6, lambda ctx, cand, chosen: False,
                         trigger=lambda ctx, chosen: not chosen[0].get("replace"))
    replace = _merge_lever("replace", 10, lambda ctx, cand, chosen: True)
    out, built = _fold([again, quiet, replace], monkeypatch)
    assert out[0] == {"replace": True}
    assert built == [{"again": True}, {"quiet": True}, {"replace": True},
                     {"replace": True, "again": True}]


def test_a_lever_that_replaces_the_combo_is_not_reoffered(monkeypatch):
    """Re-offering ``orient`` would discard the lever that made it stale."""
    orient = _replace_lever("orient", 1, lambda ctx, cand, chosen: False)
    replace = _merge_lever("replace", 10, lambda ctx, cand, chosen: True)
    out, built = _fold([orient, replace], monkeypatch, seed=_build({"seed": True}))
    assert out[0] == {"seed": True, "replace": True}
    assert built == [{"orient": True}, {"seed": True, "replace": True}]


def test_the_reoffer_is_one_pass(monkeypatch):
    """A lever accepted in the re-offer pass does not start another pass:
    ``second`` needs ``first``, which only the re-offer adds."""
    second = _merge_lever("second", 4, lambda ctx, cand, chosen: bool(chosen[0].get("first")))
    first = _merge_lever("first", 7, lambda ctx, cand, chosen: bool(chosen[0].get("replace")))
    replace = _merge_lever("replace", 10, lambda ctx, cand, chosen: True)
    out, built = _fold([second, first, replace], monkeypatch)
    assert out[0] == {"replace": True, "first": True}
    assert len(built) == 5        # three in the walk, two re-offered, and no more


def test_the_reoffer_stops_with_the_budget(monkeypatch):
    names, replace = _names_needs_replace()
    budget = SimpleNamespace(exhausted=False)

    def accept_and_spend(ctx, cand, chosen):
        budget.exhausted = True
        return True

    replace.accept = accept_and_spend
    out, built = _fold([names, replace], monkeypatch, budget=budget)
    assert out[0] == {"replace": True}
    assert built == [{"names": True}, {"replace": True}]


def test_reoffer_survives_a_candidate_that_fails_to_build():
    names, _ = _names_needs_replace()
    ledger = fr.Declined()
    ledger.declined(names)
    ledger.accepted()
    pick = _build({"replace": True})

    def boom(combo):
        raise RuntimeError

    assert fr.reoffer(None, pick, ledger, build=boom, stop=lambda: False) is pick
    assert fr.reoffer(None, pick, ledger, build=lambda combo: None, stop=lambda: False) is pick


@pytest.mark.slow
def test_lt8640_gives_up_a_port_name_only_for_a_hard(monkeypatch):
    """The measured carrier, under SR-3378's "wires win over port names".

    Until #129 the pick under the honest count (SR-3165) carried ``port_labels``
    and named BIAS, INTVCC and RT. #129 re-tiered the floor kinds and the pick
    became {decap_anchor, fb_divider, pin_anchor}: pins 1, 2 and 15 are still
    wired to C6, C5 and R3, but their nets carry no name. Putting the names back
    on that pick costs three HARD ``label_struck_by_own_wire`` in the ink lens
    (each label lands on its own wire or pin line). The owner's call (#129,
    2026-12-16): the wired sheet is acceptable, a name it cannot carry is at
    most a SOFT loss, because the wires already show the connection.

    So the pick may drop only these port names, must ship clean in the
    selector lens, and every name it drops must cost a HARD to put back."""
    from silkroute.parts.authoring.pcb.spec_parse import parse_spec
    from silkroute.schematic.authoring.sch_gd import ship_guard
    from silkroute.schematic.authoring.sch_gd.layer1_geometry import same_ink
    from silkroute.schematic.authoring.sch_gd.layer3_judgment.detectors import _dropped_port_nets
    from silkroute.schematic.authoring.sch_gd.verification import golden
    from silkroute.schematic.authoring.sch_gd.verification.emit_cache import cached_run_once
    monkeypatch.setattr(same_ink, "COUNT_ON_DRAWN_LINE", True)
    spec = golden.load_spec("lt8640")
    combo = rs.select_lever_combo_registry(spec, levers=list(rs.LEVERS))   # no memo
    res = golden.shipped_build(spec, cached_run_once(spec, combo), combo)
    dropped = _dropped_port_nets(res, parse_spec(spec, strict=False))
    assert dropped <= {"BIAS", "INTVCC", "RT"}, dropped
    diag = ship_guard.shipped_diag_lex(spec, combo)
    assert diag is not None and tuple(diag[:2]) == (0, 0), diag   # no LETHAL, no HARD
    if dropped:
        named = {**combo, "port_labels": True}
        ink = ship_guard.shipped_ink_lex(spec, combo)
        ink_named = ship_guard.shipped_ink_lex(spec, named)
        assert ink is not None and ink_named is not None
        assert tuple(ink_named[:2]) > tuple(ink[:2]), (ink, ink_named)
