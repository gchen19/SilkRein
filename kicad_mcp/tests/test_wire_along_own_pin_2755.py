"""SR-2755 — the report-only kind for a wire drawn back along a part's pin line to
its body edge, and the corpus gate built on it.

On ``opamp_difference`` the SR-126 guard (SR-2580's shipped-sheet lens) refused the
recorded pick ``{pin_anchor, port_labels}`` — one ``label_over_annotation``
HARD — for ``{align_decaps}``, whose sheet carried no ruled HARD but drew R3's
pin-2 net as a wire from the pin TIP back over the pin line to R3's body edge,
the net dropping from there. The blind judge preferred the refused pick in both
orders ("the R3 wire seems to leave from inside the resistor body"). The netlist
is the spec's (the wire's far end is the pin tip), so this is legibility, not
connectivity.

``sch.wire_along_own_pin`` prices it HARD in the eyeball / ink lens — the lens
SR-2481's ``_worse_on_ink`` reads — so the guard's fallback now has to beat the
pick there too, and ``opamp_difference`` ships its pick again (the selection
golden locks that). It is the ``glyph_into_own_pin`` shape: OFF in
``score_schematic``'s default and every ``diagnose(..., ink_overlaps=False)``
frame, in neither the floor's nor the rescue's kind set.
"""
from __future__ import annotations

import inspect
import itertools
import re
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.boundary_score import score_pool, score_schematic
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.wire_along_own_pin import detect_wires_along_own_pin
from kicad_mcp.schematic_inspect import EYEBALL_SCORE_KWARGS

_PKG = Path(__file__).resolve().parent.parent
_GOLDENS = _PKG / "tests" / "goldens" / "sch_gd_emit"
_HAND = _PKG / "tests" / "datasets" / "hand_authored_references"
_KIND = "wire_along_own_pin"

#: Goldens carrying the kind at SR-2756's head dd1be6b3 + this fix (PYTHONHASHSEED=0),
#: each eyeballed: a wire run along a capacitor's / resistor's pin to its plate or
#: body edge and turning away there. ``(fixture, location rounded to 0.01 mm)``.
#: Remove an entry when a fix takes it off its golden; never add one.
#:
#: SR-2761 took five of the eleven off (the corner choice in ``orthogonalize_wires``,
#: ``pin_retrace``). Left, with their follow-ups
#: (each pin-aware form was measured in SR-2761 and cost more elsewhere):
#: * diff_pair_mirror — the VCC power rail picks the 1-bend L back along U1 pin 1
#:   (rail router told the pins: SOFT +1 on four op-amp sheets) — SR-2822;
#: * lm2662 — the comb rail from C3 (comb told the pins: the rail ran on the
#:   N_CAPM pin row and the blind judge preferred the old sheet) — SR-2822;
#: * tps61235 — the floating-pin repair joins R5's stray end to C2's tip along
#:   C2's pin (repair router told the pins, even as its last tie-break: lmr33630's
#:   generic fallback HARD 1 -> 3 on the legibility floor) — SR-2822;
#:
#: SR-2845 took tps7h4012 (173.99, 53.85) off (the uncross pass rerouted C7's LDOCAP
#: run back up the pin, SR-2822): the fixture's pick moved from {align_decaps,
#: decap_anchor, fb_divider} to {connection_aware_orient, pin_anchor}, a sheet
#: without that run.
#: SR-2820 took tps546c23 (130.81, 108.71) off: C2's GND power-glyph STUB, laid by
#: the serializer's glyph movers (``_relocate_crossing_stubs`` /
#: ``_relocate_pierced_glyphs``), whose fans now rank a stub that runs back up
#: the pin and turns there last (``serialize_glyphs._stub_retraces``).
#: SR-3441 took tps546c23 (139.7, 123.7) off (a wire-net hop on BP3, SR-2822): the
#: side comb hangs C7 on the BP3 pin's row and draws that wire itself.
_KNOWN: frozenset[tuple[str, tuple[float, float]]] = frozenset({
    ("diff_pair_mirror", (110.49, 110.49)),
    ("lm2662", (114.3, 99.82)),  # SR-3292: sheet re-centred -6.35 mm; same C3 comb rail
    ("tps61235", (176.53, 111.0)),  # #914: same C2 site, sheet laid out 3.81 mm further left
})

# The reported shape, on the committed opamp_difference golden (which ships the
# pick, R3's pin 2 wired straight to U1's +IN): the {align_decaps} sheet's two
# wires — tip (142.24) back to the body edge (140.97), then down from there.
_R3_WIRES = (((142.24, 110.49), (140.97, 110.49)), ((140.97, 110.49), (140.97, 118.11)))


def _real_uuids(text: str, out: Path) -> Path:
    """A ``.canon.sch`` writes every uuid as ``<UUID>``; the pool skips a
    duplicate uuid, so give each a distinct one before parsing."""
    n = itertools.count()
    out.write_text(re.sub("<UUID>", lambda _m: f"00000000-0000-4000-8000-{next(n):012d}",
                          text))
    return out


def _wire(a, b) -> str:
    return (f'\t(wire\n\t\t(pts (xy {a[0]:.4f} {a[1]:.4f}) (xy {b[0]:.4f} {b[1]:.4f}))\n'
            f'\t\t(stroke (width 0) (type default))\n\t\t(uuid "<UUID>")\n\t)\n')


def _opamp(tmp: Path, wires=()) -> Path:
    text = (_GOLDENS / "opamp_difference.canon.sch").read_text()
    extra = "".join(_wire(a, b) for a, b in wires)
    i = text.index("\t(label ")
    return _real_uuids(text[:i] + extra + text[i:], tmp / "opamp_difference.kicad_sch")


def _hits(sch: Path) -> list[tuple[float, float]]:
    return [(round(v.location[0], 2), round(v.location[1], 2))
            for v in detect_wires_along_own_pin(build_pool_from_sch(sch))]


# --- the kind ------------------------------------------------------------------

def test_the_reported_r3_wire_is_seen(tmp_path):
    """The SR-2755 sheet's R3 wire is ONE HARD, located at R3's body edge."""
    assert _hits(_opamp(tmp_path)) == []
    assert _hits(_opamp(tmp_path, _R3_WIRES)) == [(140.97, 110.49)]


def test_a_wire_that_only_ends_at_the_tip_is_clean(tmp_path):
    """The connecting wire leaving the tip outward covers none of the pin line."""
    out = ((142.24, 110.49), (142.24, 113.03))
    assert _hits(_opamp(tmp_path, (out,))) == []


def test_a_run_with_no_turn_at_the_body_edge_is_not_this_kind(tmp_path):
    """Along the pin but nothing leaving at its inner end (a label-in-a-strip
    idiom on the hand references): the label kinds' business, not this one."""
    assert _hits(_opamp(tmp_path, _R3_WIRES[:1])) == []


def test_a_wire_on_through_the_body_is_not_this_kind(tmp_path):
    """Along the pin and on into the body is ``wire_through_body``'s defect."""
    through = (((142.24, 110.49), (137.16, 110.49)), ((137.16, 110.49), (137.16, 113.03)))
    assert _hits(_opamp(tmp_path, through)) == []


def test_it_rides_the_ink_frame_only(tmp_path):
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    sch = _opamp(tmp_path, _R3_WIRES)
    kinds = lambda d: [v["kind"] for v in d["violations"]]  # noqa: E731
    assert kinds(diagnose(sch, None)).count(_KIND) == 1
    assert _KIND not in kinds(diagnose(sch, None, ink_overlaps=False))
    assert not any(v.kind.value == _KIND for v in score_schematic(sch).all())
    assert [v.kind.value for v in score_schematic(sch, **EYEBALL_SCORE_KWARGS).hard
            ].count(_KIND) == 1


def test_reporter_only_flag_shape():
    """OFF in ``score_schematic``'s default, ON in the eyeball lens, absent from
    ``score_pool`` (the in-memory refine frames cannot even ask for it), and in
    neither the legibility floor's nor the rescue ladder's kind set."""
    from kicad_mcp.authoring.sch_gd.verification.legibility_floor import (
        LEGIBILITY_KINDS,
        RESCUE_KINDS,
    )
    flag = inspect.signature(score_schematic).parameters["detect_wire_along_own_pin"]
    assert flag.default is False
    assert EYEBALL_SCORE_KWARGS["detect_wire_along_own_pin"] is True
    assert "detect_wire_along_own_pin" not in inspect.signature(score_pool).parameters
    assert _KIND not in LEGIBILITY_KINDS | RESCUE_KINDS


# --- the corpus gate -------------------------------------------------------------

@pytest.fixture(scope="module")
def golden_hits(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("canon")
    out = set()
    for canon in sorted(_GOLDENS.glob("*.canon.sch")):
        name = canon.name[: -len(".canon.sch")]
        sch = _real_uuids(canon.read_text(), tmp / f"{name}.kicad_sch")
        out.update((name, at) for at in _hits(sch))
    return out


def test_no_golden_draws_a_new_wire_along_its_own_pin(golden_hits):
    new = sorted(golden_hits - _KNOWN)
    assert not new, f"SR-2755 — a wire drawn back along its own pin in a new place: {new}"


def test_the_ledger_carries_no_cleared_site(golden_hits):
    """SR-2761: the ledger may only shrink, so an entry a fix took off its golden is
    removed in the same change — a stale entry would let the site come back."""
    gone = sorted(_KNOWN - golden_hits)
    assert not gone, f"cleared, remove from _KNOWN: {gone}"


def test_opamp_difference_ships_the_pick_without_the_r3_wire(golden_hits):
    """The fixture SR-2755 is about: its golden is the pick, clean of the kind."""
    assert not any(n == "opamp_difference" for n, _at in golden_hits)


def test_no_hand_reference_draws_a_wire_along_its_own_pin():
    """The what-good-looks-like set — the hand-wired and good-placement sheets
    (``initial`` / ``autoplaced`` are the bad starting points): zero."""
    sheets = sorted(p for p in _HAND.glob("*/*.kicad_sch")
                    if p.stem in ("hand_wired", "good_placement"))
    assert len(sheets) >= 55
    hits = {f"{s.parent.name}/{s.stem}": h for s in sheets if (h := _hits(s))}
    assert not hits, hits
