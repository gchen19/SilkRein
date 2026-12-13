"""The lenses a selector-gated lever's ledger row is recorded in (SR-2519).

A lever ledger (``test_sch_gd_fb_divider.py``; ``test_sch_gd_bootstrap_cap.py``
reads some of these lenses on a lever SR-2842 retired) used to score ONE lens —
``corpus_render.diagnose`` on the ``golden.SERIALIZE_KW`` final emit, every
eyeball reporter ON — while its comments said it recorded "the (lethal, hard)
prefix the selector actually compares". The registry never reads that lens.
Measured 2026-11-19 at main@d621ada5 the two disagreed on which side of the accept
gate a row falls for 6 of 18 rows, and the eyeball rows went stale every time an
eyeball-only reporter landed (``label_struck_by_own_wire`` SR-2177,
``wire_along_own_pin`` SR-2755) with nothing about the lever having changed.

So a row is now recorded in every frame that has an opinion, each named:

``selector_frame``  THE GATE. ``selection._build_candidate(spec, circuit, combo)[3]``
                    — the production scorer on the candidate frame, refine gates
                    off — for ``{}`` and ``{lever: True}``, judged by the
                    REGISTRY'S OWN ``Lever`` object (``trigger`` then ``accept``:
                    improvement, guard policy, SR-770 netlist floor). Nothing here
                    re-implements a predicate, so the row cannot drift from the
                    registry's.
``eyeball_lens``    A SECOND OPINION, asserted but never the gate: what a reader
                    of the sheet would count. This is the lens the ledgers used
                    to gate on.
``fold_events``     What the REAL selection asked of the lever. The selector-frame
                    row judges the lever alone against ``{}``; the fold consults
                    it at its rank, against whatever the earlier levers composed,
                    once per seed the absolute-floor rescue re-folds from. Read
                    off ``select_lever_combo_registry`` itself through recording
                    proxies — same code path, no parallel model.
``ships``           Whether the fixture's recorded combo golden carries the lever.
                    A lever can ship without any fold accepting it (SR-2035 weighs
                    candidates a lever DECLINED; the SR-599 rescue rung is keyed on
                    a kind), and can be accepted alone yet never ship.
"""
from __future__ import annotations

import dataclasses
import functools
import json
import tempfile
from pathlib import Path
from typing import NamedTuple

from kicad_mcp.authoring.sch_gd.verification import golden

# The registry's verdict on one (chosen, candidate) pair, in the order
# ``_fold`` + ``Lever.accept`` reach them.
NO_TRIGGER = "no-trigger"   # lever.trigger(ctx, chosen) is False — nothing is built
NO_GAIN = "no-gain"         # triggered; the named Improvement does not hold
GUARD = "guard"             # improves, but the guard policy / SR-770 netlist floor /
                            # SR-2841 shipped-LETHAL hold declines
ACCEPT = "accept"           # Lever.accept is True — the candidate displaces chosen

Lex2 = tuple[int, int]

_GOLDEN_DIR = Path(__file__).parent / "goldens" / "sch_gd_emit"


class Row(NamedTuple):
    """One ledger row. ``selector`` + ``verdict`` gate; the rest is on the record."""
    selector: tuple[Lex2, Lex2]   # (lethal, HARD) {} -> {lever}, `_build_candidate[3]`
    verdict: str                  # the registry Lever's verdict on that pair
    eyeball: tuple[Lex2, Lex2]    # (lethal, HARD) {} -> {lever}, diagnose lens
    ships: bool                   # the recorded combo golden carries the lever


def side(pair: tuple[Lex2, Lex2]) -> str:
    """Which way the lever moves ``(lethal, HARD)`` in one lens."""
    off, on = pair
    return "better" if on < off else "worse" if on > off else "same"


def lenses_disagree(row: Row) -> bool:
    """True when the eyeball lens would put the row on the other side of the
    accept gate from the registry's verdict in the selector frame."""
    return (row.verdict == ACCEPT) != (side(row.eyeball) == "better")


def registry_lever(name: str):
    from kicad_mcp.authoring.sch_gd.registry_levers import LEVERS
    (lever,) = [lv for lv in LEVERS if lv.name == name]
    return lever


def _verdict(lever, ctx, cand, chosen) -> str:
    if not lever.trigger(ctx, chosen):
        return NO_TRIGGER
    if lever.improvement is not None and not lever.improvement.fn(ctx, cand, chosen):
        return NO_GAIN
    return ACCEPT if lever.accept(ctx, cand, chosen) else GUARD


@functools.cache
def _ctx(fx: str):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.registry_levers import _Ctx
    spec = golden.load_spec(fx)
    circuit = parse_spec(spec, strict=False)
    return _Ctx(spec, circuit, {p.ref: p for p in circuit.parts})


@functools.cache
def _candidate(fx: str, flags: tuple[str, ...]):
    from kicad_mcp.authoring.sch_gd.selection import _build_candidate
    ctx = _ctx(fx)
    return _build_candidate(ctx.spec, ctx.circuit, dict.fromkeys(flags, True))


def selector_lex(fx: str, name: str) -> tuple[Lex2, Lex2]:
    """``(off, on)``: ``(lethal, HARD)`` of ``{}`` and ``{name: True}`` in the
    selector's own frame. No verdict, so it also reads a lever the registry does
    not offer (``bootstrap_cap``, retired by SR-2842)."""
    off, on = _candidate(fx, ()), _candidate(fx, (name,))
    assert off is not None and on is not None, f"{fx}: candidate did not build"
    return tuple(off[3][:2]), tuple(on[3][:2])


def selector_frame(fx: str, name: str) -> tuple[tuple[Lex2, Lex2], str]:
    """``((off, on), verdict)`` for lever ``name`` judged alone against ``{}`` in
    the selector's own frame, by the registry's own ``Lever``. The candidate is
    built even where the trigger declines, so the row records what the lever
    would have done there."""
    ctx, lever, pair = _ctx(fx), registry_lever(name), selector_lex(fx, name)
    off, on = _candidate(fx, ()), _candidate(fx, (name,))
    return pair, _verdict(lever, ctx, on, off)


@functools.cache
def _diagnosed(fx: str, flags: tuple[str, ...]):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    spec = golden.load_spec(fx)
    res = _run_once(spec, **dict.fromkeys(flags, True))
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / f"{fx}.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog,
                               **golden.SERIALIZE_KW))
        return diagnose(p, parse_spec(spec, strict=False))


def eyeball_lex(fx: str, *flags: str) -> tuple[int, ...]:
    """The full diagnose lex of ``fx``'s ``golden.SERIALIZE_KW`` emit under ``flags``."""
    return tuple(_diagnosed(fx, tuple(sorted(flags)))["lex"])


def eyeball_kind_count(fx: str, kind: str, *flags: str) -> int:
    return sum(1 for v in _diagnosed(fx, tuple(sorted(flags)))["violations"]
               if v.get("kind") == kind)


def eyeball_lens(fx: str, name: str) -> tuple[Lex2, Lex2]:
    return (eyeball_lex(fx)[:2], eyeball_lex(fx, name)[:2])


def shipped_lens(fx: str, name: str) -> tuple[tuple[Lex2, Lex2], tuple[Lex2, Lex2]]:
    """SR-2841: ``(lethal, HARD)`` of the sheet ``{}`` and ``{lever}`` SHIP — the
    full-default build through the ship step and every ship-frame rung
    (``ship_guard.shipped_diag_lex``) — as ``(selector ruler, ink lens)``, each
    ``(off, on)``. The first is what ``GuardPolicy.lethal_shipped_hold`` reads;
    the second is the eyeball lens' reporters on the same shipped text, which
    ``eyeball_lens`` (a raw ``_run_once`` under ``SERIALIZE_KW``) is not."""
    from kicad_mcp.authoring.sch_gd import ship_guard
    spec = _ctx(fx).spec
    off, on = {}, {name: True}
    return ((tuple(ship_guard.shipped_diag_lex(spec, off)[:2]),
             tuple(ship_guard.shipped_diag_lex(spec, on)[:2])),
            (tuple(ship_guard.shipped_ink_lex(spec, off)[:2]),
             tuple(ship_guard.shipped_ink_lex(spec, on)[:2])))


def shipped_combo(fx: str) -> dict:
    return json.loads((_GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]


class FoldEvent(NamedTuple):
    """One consultation of the lever by the real selection."""
    verdict: str
    chosen: tuple[str, ...]       # the then-current chosen combo's flags, sorted
    off: Lex2                     # chosen[3][:2]
    on: Lex2 | None               # cand[3][:2]; None where the trigger declined


def fold_events(fx: str, name: str) -> tuple[tuple[FoldEvent, ...], dict]:
    """Every DISTINCT question the production selection asked of lever ``name`` on
    ``fx``, in first-asked order, and the combo the registry returned.

    Runs ``select_lever_combo_registry`` itself, with ``levers=`` the registry's own
    list in which ``name`` is swapped for a recording proxy: same trigger, same
    candidates, same ``accept``. The fold sorts by rank, so the explicit list
    selects exactly as the default does; it only bypasses the combo memo."""
    from kicad_mcp.authoring.sch_gd.registry import select_lever_combo_registry
    from kicad_mcp.authoring.sch_gd.registry_levers import LEVERS, Lever

    seen: list[FoldEvent] = []

    def note(ev: FoldEvent):
        if ev not in seen:
            seen.append(ev)

    def flags(build):
        return tuple(sorted(k for k, v in build[0].items() if v))

    class _Recording(Lever):
        def accept(self, ctx, cand, chosen):
            ok = Lever.accept(self, ctx, cand, chosen)
            gain = (self.improvement is None
                    or self.improvement.fn(ctx, cand, chosen))
            note(FoldEvent(ACCEPT if ok else GUARD if gain else NO_GAIN,
                           flags(chosen), tuple(chosen[3][:2]), tuple(cand[3][:2])))
            return ok

    def proxy(lever):
        def trigger(ctx, chosen):
            fired = lever.trigger(ctx, chosen)
            if not fired:
                note(FoldEvent(NO_TRIGGER, flags(chosen), tuple(chosen[3][:2]), None))
            return fired
        kw = {f.name: getattr(lever, f.name) for f in dataclasses.fields(lever)}
        return _Recording(**{**kw, "trigger": trigger})

    levers = [proxy(lv) if lv.name == name else lv for lv in LEVERS]
    combo = select_lever_combo_registry(golden.load_spec(fx), levers=levers)
    return tuple(seen), dict(combo)
