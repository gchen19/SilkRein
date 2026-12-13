"""SR-2036 — a foreign wire across a global label's flag was a sub-threshold graze in both
lenses, so ``one_global_label`` hung rs485_node's AIN1 flag across two neighbouring pins'
wires for nothing. Reporter-only SOFT (``wire_across_flag.py``), read by that one pass.

The sheet below is rs485_node's J4 corner reduced to its wires: the AIN1 run ends on a
pin at (40, 20); the two pins under it carry AIN2 (named by a label) and a run nothing
names, each a short wire ending in the same column."""
from __future__ import annotations

import inspect

from kicad_mcp.authoring.sch import wire_across_flag as WAF
from kicad_mcp.authoring.sch.boundary_score import Tier, ViolationKind, score_schematic
from kicad_mcp.authoring.sch.emit import emit_global_label, emit_label, emit_wire_segment
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.schematic_inspect import EYEBALL_SCORE_KWARGS, _lens_kwargs

PIN = (40.0, 20.0)
_DOWN, _LEFT = (270, "right"), (180, "right")


def _sheet(tmp_path, *blocks, name="s.kicad_sch"):
    sch = tmp_path / name
    sch.write_text("(kicad_sch\n" + "".join(b + "\n" for b in blocks) + ")\n")
    return sch


def _wires(*segs):
    return [emit_wire_segment(a, b, f"00000000-0000-4000-8000-{i:012d}")
            for i, (a, b) in enumerate(segs, 1)]


def _flag(name, at, pose, n=900):
    return emit_global_label(name, at, f"00000000-0000-4000-8000-{n:012d}",
                             rotation_deg=pose[0], justify=pose[1])


def _corner(flag_pose):
    """AIN1's own run, the AIN2 run one pin down, an unnamed run two pins down.

    SR-2177: AIN1's own run comes in from the RIGHT. Drawn from the left, the
    ``_LEFT`` pose (180, text -X) pointed the flag back along its own wire — a
    ``label_struck_by_own_wire`` HARD in the eyeball lens — so "clear" was not."""
    return [*_wires(((50.0, 20.0), PIN), ((20.0, 22.54), (40.0, 22.54)),
                    ((37.46, 25.08), (40.0, 25.08))),
            emit_label("AIN2", (20.0, 22.54), "00000000-0000-4000-8000-000000000800",
                       justify="right", rotation_deg=180),
            _flag("AIN1", PIN, flag_pose)]


def _found(sch):
    return WAF.detect_wires_across_flags(build_pool_from_sch(sch))


def test_a_flag_hung_across_two_foreign_wires_is_two_softs(tmp_path):
    vs = _found(_sheet(tmp_path, *_corner(_DOWN)))
    assert [(v.tier, v.kind) for v in vs] == [(Tier.SOFT, ViolationKind.WIRE_ACROSS_LABEL_FLAG)] * 2
    said = " | ".join(v.description for v in vs)
    assert "wire of AIN2" in said and "an unnamed net" in said
    # the hole it fills: the pairwise rule saw both as grazes
    assert all(v.overlap_area_mm2 < 0.5 for v in vs)


def test_the_same_flag_along_its_own_wire_is_clean(tmp_path):
    assert _found(_sheet(tmp_path, *_corner(_LEFT))) == []


def test_a_wire_of_the_flags_own_net_is_not_foreign(tmp_path):
    """Named the same by a second label: the same net, drawn as a second run."""
    blocks = [*_wires(((30.0, 20.0), PIN), ((37.46, 22.54), (40.0, 22.54))),
              emit_label("AIN1", (37.46, 22.54), "00000000-0000-4000-8000-000000000800",
                         justify="right", rotation_deg=180),
              _flag("AIN1", PIN, _DOWN)]
    assert _found(_sheet(tmp_path, *blocks)) == []


def test_a_wire_along_the_flags_edge_is_not_a_crossing(tmp_path):
    """The flag hangs from y=20 in the column x=38.73..41.27; a wire down x=41.2 runs its
    outline."""
    blocks = [*_wires(((30.0, 20.0), PIN), ((41.2, 21.0), (41.2, 40.0))), _flag("AIN1", PIN, _DOWN)]
    assert _found(_sheet(tmp_path, *blocks)) == []


def test_a_plain_label_is_not_a_flag(tmp_path):
    blocks = [*_wires(((30.0, 20.0), PIN), ((37.46, 22.54), (40.0, 22.54))),
              emit_label("AIN1", PIN, "00000000-0000-4000-8000-000000000800",
                         justify="right", rotation_deg=270)]
    assert _found(_sheet(tmp_path, *blocks)) == []


def test_only_the_eyeball_lens_prices_it(tmp_path):
    sch = _sheet(tmp_path, *_corner(_DOWN))
    kinds = {ln: [v.kind for v in score_schematic(
        sch, **_lens_kwargs(ln, detect_net_merge=True, detect_annotation_stack=False)).soft]
        for ln in ("eyeball", "production")}
    assert kinds["eyeball"].count(ViolationKind.WIRE_ACROSS_LABEL_FLAG) == 2
    assert ViolationKind.WIRE_ACROSS_LABEL_FLAG not in kinds["production"]


def test_reporter_only_flag_shape():
    assert inspect.signature(score_schematic).parameters["detect_wire_across_flag"].default is False
    assert EYEBALL_SCORE_KWARGS["detect_wire_across_flag"] is True


def test_diagnose_pinned_frame_turns_it_off(monkeypatch):
    """Every emission-deciding diagnose call passes ink_overlaps=False; that frame must not
    carry the reporter kind."""
    from kicad_mcp.authoring.sch import boundary_score as BS
    from kicad_mcp.authoring.sch_gd.verification import corpus_render
    seen = []
    monkeypatch.setattr(BS, "score_schematic",
                        lambda *a, **kw: seen.append(kw) or BS.BoundaryScore())
    corpus_render.diagnose("x.kicad_sch", None, ink_overlaps=False)
    corpus_render.diagnose("x.kicad_sch", None)
    assert [kw["detect_wire_across_flag"] for kw in seen] == [False, True]


# --- the one pass that reads it -----------------------------------------------------

def test_the_pass_now_ranks_a_clear_place_above_one_across_wires(tmp_path):
    """``one_global_label`` keeps the first candidate that costs nothing, else the cheapest
    by the lex summed over its two frames. Across the wires used to tie with clear on every
    tier above COSMETIC."""
    from kicad_mcp.authoring.sch import one_global_label as ogl
    kws = tuple(_lens_kwargs(ln, detect_net_merge=True, detect_annotation_stack=False)
                for ln in ("eyeball", "production"))
    scratch = tmp_path / "scratch.kicad_sch"

    def lex(pose):
        return ogl._lex(_sheet(tmp_path, *_corner(pose)).read_text(), scratch, kws)

    across, clear = lex(_DOWN), lex(_LEFT)
    assert across[:2] == clear[:2] and across[2] == clear[2] + 2, (across, clear)


def test_the_report_names_a_shipped_flag_that_crosses_wires(tmp_path):
    from kicad_mcp.authoring.sch.one_global_label import _across_wires
    sch = _sheet(tmp_path, *_corner(_DOWN))
    assert _across_wires(sch, {"AIN1", "AIN2"}) == [{"net": "AIN1", "over": ["", "AIN2"]}]
    assert _across_wires(sch, {"AIN2"}) == []
    assert _across_wires(_sheet(tmp_path, *_corner(_LEFT), name="c.kicad_sch"), {"AIN1"}) == []
