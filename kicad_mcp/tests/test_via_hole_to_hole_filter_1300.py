"""SR-1300 — the via filters ran the DRC oracle and threw away its answer.

Every strategic-copper generator in `recipes/hot_loop.py` DRC-probes its
candidate vias/legs/stubs and keeps the survivors — KiCad as the obstacle
oracle. The set of violations treated as disqualifying was maintained in **four
separate literals**, and *all four omitted* ``hole_to_hole``:

    {"clearance", "shorting_items", "solder_mask_bridge",
     "hole_clearance", "via_hole_clearance", "items_not_allowed"}
    {"clearance", "shorting_items", "items_not_allowed", "solder_mask_bridge"}   x2
    {"clearance", "shorting_items", "solder_mask_bridge",
     "hole_clearance", "via_hole_clearance", "items_not_allowed"}

So the probe reported the violation and the filter discarded the report. The
adp5052 genuine build kept vias whose drills sit **0.0536 mm** apart against a
0.5 mm fab floor — two 0.3 mm barrels nearly breaking into each other, annuli
overlapping. A scrapped panel, not a tolerance miss.

## Why it stayed invisible, and why it is fixable now

`hole_to_hole` was only a **warning** until SR-1255/SR-1256 began stamping the fab
floors into every `.kicad_pro` as real DRC rules at ``error`` severity — and
every one of these filters matches on ``severity == "error"``. The change that
made the defect visible is the same change that makes it filterable.

⚠ SR-1300 was filed asserting a different mechanism — that the generators lay a
rectangular grid and check the *axis* pitch while DRC constrains Euclidean
distance. That is **not** what these generators do: `_via_array_positions` puts
one via on each net pad and interpolates any extras along the longest pad-to-pad
span, so the offending pairs are diagonal because pads are, not because of a
grid. The real defect is the missing violation type. Recorded here because the
grid story was plausible and wrong.
"""
from __future__ import annotations

import inspect

import pytest

from kicad_mcp.authoring.recipes import hot_loop as H

# --- the constant -----------------------------------------------------------

def test_hole_to_hole_disqualifies_a_generated_via():
    """THE fix. A drilled-hole-too-close violation must disqualify a candidate,
    like every other copper defect the oracle can report."""
    assert "hole_to_hole" in H._DRC_BLOCKING_KINDS


def _hot_loop_source() -> str:
    """The generators' source. Since SR-1685 ``hot_loop`` is a façade and they live in
    ``hot_loop_*`` siblings: scanning ``H`` alone finds NO ``bad_kinds`` at all, so the
    "no literal survives" check below would pass vacuously — for ever, whatever a sibling
    grew. (The ``>= 4`` count is what made that loud instead of silent.)"""
    import importlib
    import pkgutil

    pkg = importlib.import_module(H.__name__.rsplit(".", 1)[0])
    siblings = sorted(m.name for m in pkgutil.iter_modules(pkg.__path__)
                      if m.name.startswith("hot_loop_"))
    assert len(siblings) >= 2, f"expected the hot_loop_* siblings, found {siblings}"
    mods = [H] + [importlib.import_module(f"{pkg.__name__}.{name}") for name in siblings]
    return "\n".join(inspect.getsource(m) for m in mods)


def test_there_is_exactly_ONE_list_and_no_literal_survives():
    """The defect was four hand-maintained copies drifting apart — two of them
    were also missing `hole_clearance` / `via_hole_clearance`. A fifth generator
    must inherit the whole list, not a partial copy."""
    src = _hot_loop_source()
    assert "bad_kinds = {" not in src, (
        "a literal bad_kinds set is back — use _DRC_BLOCKING_KINDS so the next "
        "generator cannot inherit a partial list")
    assert src.count("bad_kinds = _DRC_BLOCKING_KINDS") >= 4


def test_the_list_still_covers_the_defects_it_always_covered():
    """A control: the union must not have LOST anything while gaining
    hole_to_hole."""
    assert {"clearance", "shorting_items", "solder_mask_bridge",
            "hole_clearance", "via_hole_clearance",
            "items_not_allowed"} <= H._DRC_BLOCKING_KINDS


# --- the oracle round-trip --------------------------------------------------

_BOARD = """(kicad_pcb
\t(version 20241229)
\t(generator "kicad_mcp_test_1300")
\t(general (thickness 1.6))
\t(paper "A4")
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(31 "B.Cu" signal)
\t\t(44 "Edge.Cuts" user)
\t)
\t(net 0 "")
\t(net 1 "GND")
{edges}
)
"""


def _edges():
    pts = [(140, 90), (170, 90), (170, 115), (140, 115)]
    out = []
    for i, (ax, ay) in enumerate(pts):
        bx, by = pts[(i + 1) % len(pts)]
        out.append(f'\t(gr_line (start {ax} {ay}) (end {bx} {by}) '
                   f'(stroke (width 0.1) (type solid)) (layer "Edge.Cuts") '
                   f'(uuid "0e5e5a5e-1300-4000-8000-00000000000{i}"))')
    return "\n".join(out)


@pytest.fixture
def board(tmp_path):
    from kicad_mcp.cli import find_kicad_cli
    if find_kicad_cli() is None:
        pytest.skip("kicad-cli not found — the DRC oracle is unavailable")
    pcb = tmp_path / "h2h.kicad_pcb"
    pcb.write_text(_BOARD.format(edges=_edges()))
    pro = tmp_path / "h2h.kicad_pro"
    # A real 0.5 mm hole-to-hole floor at ERROR severity — the SR-1255/SR-1256 shape
    # that makes the violation visible to a severity=="error" filter at all.
    pro.write_text(
        '{\n  "board": {\n    "design_settings": {\n'
        '      "rules": { "min_hole_to_hole": 0.5 },\n'
        '      "rule_severities": { "hole_to_hole": "error" }\n'
        '    }\n  }\n}\n')
    return pcb


def test_the_oracle_drops_the_offending_via(board, tmp_path):
    """End to end through the real filter: two GND vias 0.35 mm apart
    centre-to-centre (0.05 mm of laminate between 0.3 mm drills, against a
    0.5 mm floor). At least one must be filtered out.

    Before the fix the probe reported `hole_to_hole` and `_drc_filter_return_vias`
    kept both, because the type was not in its set.
    """
    from kicad_mcp.autorouter.dsn_si import FixedVia
    from kicad_mcp.cli import KiCadCli

    vias = [FixedVia(net="GND", at_mm=(150.0, 100.0)),
            FixedVia(net="GND", at_mm=(150.25, 100.25))]
    kept = H._drc_filter_return_vias(board, vias, KiCadCli(),
                                     via_size_mm=0.6, via_drill_mm=0.3)
    assert len(kept) < len(vias), (
        f"both vias survived a 0.354 mm centre-to-centre pair against a 0.5 mm "
        f"hole-to-hole floor: {[v.at_mm for v in kept]}")


def test_a_clean_pair_is_kept(board):
    """The control. Two vias comfortably apart must BOTH survive — without
    this, a filter that dropped everything would pass the test above."""
    from kicad_mcp.autorouter.dsn_si import FixedVia
    from kicad_mcp.cli import KiCadCli

    vias = [FixedVia(net="GND", at_mm=(148.0, 100.0)),
            FixedVia(net="GND", at_mm=(152.0, 100.0))]
    kept = H._drc_filter_return_vias(board, vias, KiCadCli(),
                                     via_size_mm=0.6, via_drill_mm=0.3)
    assert len(kept) == 2, [v.at_mm for v in kept]
