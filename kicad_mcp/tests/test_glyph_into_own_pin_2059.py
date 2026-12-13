"""SR-2015 / SR-2059 — the report-only kind for a power glyph drawn back along its
own pin, and the corpus gate built on it.

The kind (``sch.glyph_into_own_pin``) runs on the parsed pool of a FILE, so it
sees what the emitter actually drew — including the SR-2314 PWR_FLAG overrides,
which the in-memory predicate (``glyph_reface.faces_into_own_pin``) never runs
on. It is OFF in ``score_schematic``'s default and ON in the eyeball lens
(``schematic_inspect.EYEBALL_SCORE_KWARGS``, ``corpus_render.diagnose``'s ink
frame) — the ``label_struck_by_own_wire`` shape, so every ``diagnose(...,
ink_overlaps=False)`` call the emit pipeline makes is blind to it and no
selection, rescue, guard or golden moves. PR SR-2361 landed the kind but held it
out of the lens while it reported 20 glyphs on 11 goldens, all SR-2314's; with
SR-2314 and SR-2382 merged the goldens carry the one ledger entry below and the
lens adopted it (SR-2059).

The corpus gate is what catches the NEXT variant: no golden and no hand
reference may carry a glyph drawn into its own pin that is not on the ledger
below, and the ledger may only shrink.
"""
from __future__ import annotations

import inspect
import itertools
import re
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.boundary_score import score_pool, score_schematic
from kicad_mcp.authoring.sch.glyph_into_own_pin import detect_glyphs_into_own_pin
from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.schematic_inspect import EYEBALL_SCORE_KWARGS, _lens_kwargs

_PKG = Path(__file__).resolve().parent.parent
_GOLDENS = _PKG / "tests" / "goldens" / "sch_gd_emit"
_HAND = _PKG / "tests" / "datasets" / "hand_authored_references"
_KIND = "power_glyph_into_own_pin"

#: Every glyph drawn into its own pin on the goldens at main 54e271a1 was SR-2314's
#: (a PWR_FLAG override rotated by its net's GND table): 20. SR-2314 turned 15 of
#: them away from the pin and SR-2382 the four its guard had refused (sideways).
#: Left: tps56a37's de-stacked ERC flag, which the flag stage emits at a fixed
#: rotation. Remove an entry when a fix takes it off its golden; never add one.
#: (SR-2461 moved C2, and this same flag with it, 7.62 mm up: 106.68 -> 99.06.)
#: SR-3138 took it off: C2 sits in line on the VIN row now, and its ground flag
#: stands clear of the pin. The ledger is empty.
_KNOWN: frozenset[tuple[str, str, tuple[float, float]]] = frozenset()


def _real_uuids(canon: Path, tmp: Path) -> Path:
    """A ``.canon.sch`` golden writes every uuid as ``<UUID>``; the pool skips a
    duplicate uuid, so give each a distinct one before parsing."""
    n = itertools.count()
    out = tmp / canon.name.replace(".canon.sch", ".kicad_sch")
    out.write_text(re.sub("<UUID>", lambda _m: f"00000000-0000-4000-8000-{next(n):012d}",
                          canon.read_text()))
    return out


def _hits(sch: Path) -> list[tuple[str, tuple[float, float]]]:
    pool = build_pool_from_sch(sch)
    names = {o.uuid: o.name for o in pool.iter_kind(Kind.POWER_SYMBOL)}
    return [(names[v.items[0]], (round(v.location[0], 2), round(v.location[1], 2)))
            for v in detect_glyphs_into_own_pin(pool)]


# --- the kind on hand-made sheets --------------------------------------------

_SHEET = """(kicad_sch (version 20250114) (generator "t")
  (uuid "00000000-0000-4000-8000-000000000000")
  (paper "A4")
  (lib_symbols
    (symbol "Device:R" (pin_numbers (hide yes)) (pin_names (offset 0))
      (symbol "R_0_1" (rectangle (start -1.016 -2.54) (end 1.016 2.54)
        (stroke (width 0.254) (type default)) (fill (type none))))
      (symbol "R_1_1"
        (pin passive line (at 0 3.81 270) (length 1.27)
          (name "~" (effects (font (size 1.27 1.27))))
          (number "1" (effects (font (size 1.27 1.27)))))
        (pin passive line (at 0 -3.81 90) (length 1.27)
          (name "~" (effects (font (size 1.27 1.27))))
          (number "2" (effects (font (size 1.27 1.27)))))))
    (symbol "power:GND" (power) (pin_names (offset 0))
      (property "Reference" "#PWR" (at 0 -6.35 0) (effects (font (size 1.27 1.27)) (hide yes)))
      (property "Value" "GND" (at 0 -3.81 0) (effects (font (size 1.27 1.27))))
      (symbol "GND_0_1" (polyline (pts (xy 0 0) (xy 0 -1.27) (xy 1.27 -1.27) (xy 0 -2.54)
        (xy -1.27 -1.27) (xy 0 -1.27)) (stroke (width 0) (type default)) (fill (type none))))
      (symbol "GND_1_1" (pin power_in line (at 0 0 270) (length 0) (hide yes)
        (name "GND" (effects (font (size 1.27 1.27))))
        (number "1" (effects (font (size 1.27 1.27))))))))
  (symbol (lib_id "Device:R") (at 100 100 0) (unit 1)
    (uuid "00000000-0000-4000-8000-000000000001")
    (property "Reference" "R1" (at 102 100 0) (effects (font (size 1.27 1.27))))
    (property "Value" "1k" (at 98 100 0) (effects (font (size 1.27 1.27))))
    (pin "1" (uuid "00000000-0000-4000-8000-000000000002"))
    (pin "2" (uuid "00000000-0000-4000-8000-000000000003")))
  (symbol (lib_id "power:GND") (at 100 103.81 ROT) (unit 1)
    (uuid "00000000-0000-4000-8000-000000000004")
    (property "Reference" "#PWR01" (at 100 110 0) (effects (font (size 1.27 1.27)) (hide yes)))
    (property "Value" "GND" (at 100 107.62 0) (effects (font (size 1.27 1.27))))
    (pin "1" (uuid "00000000-0000-4000-8000-000000000005")))
)
"""


@pytest.mark.parametrize("rot, into", [(0, False), (90, False), (180, True), (270, False)])
def test_only_the_rotation_drawn_back_up_the_pin_is_reported(tmp_path, rot, into):
    """R1's pin 2 tip at (100, 103.81) faces DOWN. A GND triangle there extends
    down at rot 0 (away from the part), sideways at 90/270, and UP at 180 —
    over pin 2's line and into R1."""
    sch = tmp_path / f"r{rot}.kicad_sch"
    sch.write_text(_SHEET.replace("ROT", str(rot)))
    assert bool(_hits(sch)) is into
    sc = score_schematic(sch, detect_glyph_into_own_pin=True)
    assert sum(v.kind.value == _KIND for v in sc.hard) == int(into)
    # report-only: the default frame never prices it
    assert not any(v.kind.value == _KIND
                   for v in (*score_schematic(sch).hard, *score_schematic(sch).soft))


# --- where the rule is on ----------------------------------------------------

def _into_pin_sheet(tmp_path) -> Path:
    """The rot-180 sheet above: one GND triangle drawn up R1's pin 2."""
    sch = tmp_path / "r180.kicad_sch"
    sch.write_text(_SHEET.replace("ROT", "180"))
    return sch


def test_only_the_eyeball_lens_prices_it(tmp_path):
    sch = _into_pin_sheet(tmp_path)
    kinds = {ln: [v.kind.value for v in score_schematic(
        sch, **_lens_kwargs(ln, detect_net_merge=True, detect_annotation_stack=False)).hard]
        for ln in ("eyeball", "production")}
    assert kinds["eyeball"].count(_KIND) == 1
    assert _KIND not in kinds["production"]
    assert all(v.tier.name == "HARD" for v in score_schematic(sch, **EYEBALL_SCORE_KWARGS).all()
               if v.kind.value == _KIND)


def test_diagnose_reports_it_and_the_pinned_frame_does_not(tmp_path):
    """Every emission-deciding ``diagnose`` call (the rescue, the SR-126 ship guard,
    the refine gates, ``_diag_lex_final``) passes ``ink_overlaps=False``; that
    frame must not carry the reporter kind."""
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    sch = _into_pin_sheet(tmp_path)
    kinds = lambda d: [v["kind"] for v in d["violations"]]  # noqa: E731
    assert kinds(diagnose(sch, None)).count(_KIND) == 1
    assert _KIND not in kinds(diagnose(sch, None, ink_overlaps=False))


def test_reporter_only_flag_shape():
    """OFF in ``score_schematic``'s default, ON in the eyeball lens, absent from
    ``score_pool`` (the in-memory refine frames cannot even ask for it), and in
    neither the legibility floor's nor the rescue ladder's kind set."""
    from kicad_mcp.authoring.sch_gd.verification.legibility_floor import (
        LEGIBILITY_KINDS,
        RESCUE_KINDS,
    )
    flag = inspect.signature(score_schematic).parameters["detect_glyph_into_own_pin"]
    assert flag.default is False
    assert EYEBALL_SCORE_KWARGS["detect_glyph_into_own_pin"] is True
    assert "detect_glyph_into_own_pin" not in inspect.signature(score_pool).parameters
    assert _KIND not in LEGIBILITY_KINDS | RESCUE_KINDS


# --- the corpus gate ---------------------------------------------------------

@pytest.fixture(scope="module")
def golden_hits(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("canon")
    out = {}
    for canon in sorted(_GOLDENS.glob("*.canon.sch")):
        name = canon.name[: -len(".canon.sch")]
        for net, at in _hits(_real_uuids(canon, tmp)):
            out.setdefault((name, net, at), 0)
            out[(name, net, at)] += 1
    return out


def test_no_golden_draws_a_new_glyph_into_its_own_pin(golden_hits):
    new = sorted(set(golden_hits) - _KNOWN)
    assert not new, (
        f"{len(new)} power glyph(s) drawn back along their own pin, not on the "
        f"SR-2314 ledger — the SR-2015 defect in a new place: {new}")


def test_the_eyeball_lens_agrees_the_last_carrier_is_clean(tmp_path):
    """The lens and the census agree on the golden that carried the kind until
    SR-3138: tps56a37's eyeball score no longer names a flag, and the default
    score never did. (While the ledger held that flag this test asserted the
    lens found exactly it; the hand-made sheet above is what guards blindness.)"""
    assert not _KNOWN, "a ledger entry is back: restore the exact-match assertion"
    sch = _real_uuids(_GOLDENS / "tps56a37.canon.sch", tmp_path)
    found = [(round(v.location[0], 2), round(v.location[1], 2))
             for v in score_schematic(sch, **EYEBALL_SCORE_KWARGS).hard
             if v.kind.value == _KIND]
    assert found == []
    assert not any(v.kind.value == _KIND for v in score_schematic(sch).all())


def test_each_glyph_is_reported_once(golden_hits):
    """One finding per glyph. Blindness is guarded by the hand-made sheet above;
    an entry a fix took off its golden is simply absent (the ledger may only
    shrink)."""
    assert all(n == 1 for n in golden_hits.values())


def test_no_hand_reference_draws_a_glyph_into_its_own_pin():
    """The what-good-looks-like set: zero of 97 sheets at main 54e271a1."""
    sheets = sorted(_HAND.glob("*/*.kicad_sch"))
    assert len(sheets) >= 90
    hits = {s.parent.name: h for s in sheets if (h := _hits(s))}
    assert not hits, hits
