"""Corpus floor for the cross-net power-symbol glyph overlap (the visual
rail-to-rail short).

A ``GND`` triangle drawn on top of a ``+3V3`` arrow reads to a reviewer as the
two rails bonded, yet KiCad makes no junction node (the glyphs overlap in bbox,
not at a shared anchor) so ERC is silent (0/0). Until now the scorer lumped this
into the SOFT ``inter_net_label_overlap`` bucket — graded the same as a cosmetic
label graze, so the geometry-clean production lex was BLIND to it (the
greenfield motif-authoring handoff 2026-06-20 flagged the i2c/mcu residuals).

``boundary_score`` now classifies it as its own LETHAL
``INTER_NET_POWER_SYMBOL_OVERLAP`` kind under ``detect_overlay_short`` (opt-in;
the default/legacy path stays SOFT ``inter_net_label_overlap``, byte-identical —
so ``_serialized_lex`` and selection are untouched). This floor is the gate that
makes the corpus SEE it.

Floor (2026-07-18: the ledger now owns the SHIPPED lens, not the selection
frame — SR-188 lane C.1): every fixture's PRODUCTION artifact (what
``build_project`` ships = auto-select + the SR-102 rescue ladder) must score
``INTER_NET_POWER_SYMBOL_OVERLAP == 0``. There is no debt ledger — the two
former carriers (mcu_quad ×4, four_sided ×1) are cleared by the
``power_glyph_destack`` rescue rung (SR-280/SR-299), which the old faithful-emit
lens never ran, so their debt was a lens artifact, not a real short.

Measured two-stage to keep the corpus-wide cost fast: the faithful fixed-combo
emit is a cheap lower bound (the rescue only removes overlaps, never adds), so a
0 there ends the check; only a non-zero selection frame pays for the production
build. Now that the ledger is empty, ``INTER_NET_POWER_SYMBOL_OVERLAP`` can be
folded into ``OVERLAY_SHORT_KINDS`` (the selector's monotone visual-short guard)
— a separate hardening slice gated on the full 33-fixture floor sweep.

Cost class: one fast faithful emit per fixture (same as the golden gate); the
2 fixtures whose selection frame still shows an overlap additionally pay one
production build each. NOT slow-marked.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Optional

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)

ALL_FIXTURES = gh.list_fixtures()

# Named carriers: fixtures whose production emit still ships a cross-net
# power-symbol glyph overlap no candidate combo clears today. The count is the
def _count_xnet_power_overlaps(res, circuit) -> Optional[int]:
    """Score ``res``'s FAITHFUL serialized artifact (the ``driven_power_nets``
    emit ``build_project`` ships) with ``detect_overlay_short=True`` and count
    ``INTER_NET_POWER_SYMBOL_OVERLAP``. ``None`` on any serialize/score failure —
    a fixture that won't score is a hard failure, never silently clean."""
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    from kicad_mcp.authoring.sch.boundary_score import score_schematic, ViolationKind

    try:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "cand.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                              driven_power_nets=getattr(res, "driven_power_nets", None))
            sc = score_schematic(out, spec=circuit, detect_overlay_short=True)
        return sum(1 for v in sc.all()
                   if v.kind == ViolationKind.INTER_NET_POWER_SYMBOL_OVERLAP)
    except Exception:
        return None


def _xnet_power_overlap_count(spec: dict, combo: Optional[dict]) -> Optional[int]:
    """FAST lower bound: the fixed-combo faithful emit's overlap count (the
    ``score_schematic_lex`` / H1 emit-block path). This is the SELECTION frame —
    it never runs the SR-102 rescue ladder, so it can only OVER-count what actually
    ships (the rescue's ``power_glyph_destack`` rung strictly reduces overlaps,
    never adds — its acceptance gate rejects any lethal rise). A 0 here proves the
    shipped artifact is 0 too; a non-zero here is only a candidate for the
    slower shipped re-measure below."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

    return _count_xnet_power_overlaps(cached_run_once(spec, combo),
                                      parse_spec(spec, strict=False))


def _xnet_power_overlap_shipped(spec: dict) -> Optional[int]:
    """HONEST lens: the overlap count on the artifact production actually SHIPS —
    ``run_on_spec`` (auto-select + the SR-102 rescue ladder), the same path
    ``build_project`` drives. Only invoked for fixtures whose fast faithful lower
    bound is non-zero, so the rescue cost (a full select+rescue build) is paid
    solely where it can change the verdict — the corpus-wide floor stays the fast
    faithful emit."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec

    return _count_xnet_power_overlaps(run_on_spec(spec), parse_spec(spec, strict=False))


@pytest.mark.parametrize("fx", ALL_FIXTURES)
def test_corpus_cross_net_power_symbol_floor(fx):
    """The SHIPPED artifact must carry zero cross-net power-symbol overlaps.

    Measured two-stage so the corpus-wide cost stays fast: the faithful
    fixed-combo emit is a cheap lower bound (rescue only removes overlaps), so a 0
    there ends the check. Only when the selection frame still shows an overlap do
    we pay for the production build (select + rescue) and hold IT to zero — the
    lens that matches what ``build_project`` ships. The old ``KNOWN_OVERLAP_CARRIERS``
    debt ledger (mcu_quad ×4 / four_sided ×1) is retired: those overlaps are
    cleared by the ``power_glyph_destack`` rescue rung (SR-280/SR-299), invisible to
    the faithful lens but present in the shipped artifact."""
    spec = load_spec(fx)
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    n = _xnet_power_overlap_count(spec, combo)
    assert n is not None, f"{fx}: faithful emit failed to serialize/score"
    if n == 0:
        return  # rescue can only reduce → the shipped artifact is 0 too
    # Selection frame carries an overlap; the honest question is what SHIPS.
    n_shipped = _xnet_power_overlap_shipped(spec)
    assert n_shipped is not None, f"{fx}: production emit failed to serialize/score"
    assert n_shipped == 0, (
        f"{fx}: the SHIPPED artifact (select + rescue) carries {n_shipped} "
        f"cross-net power-symbol glyph overlap(s) — a visual rail-to-rail short "
        f"(the faithful selection frame had {n}). The corpus floor is ZERO; fix "
        f"the placement (a power glyph must not sit on a foreign-rail glyph) or "
        f"add a rescue rung that clears it — never hide it behind a debt ceiling.")
