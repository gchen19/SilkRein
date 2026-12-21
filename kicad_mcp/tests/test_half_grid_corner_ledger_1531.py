"""SR-1531 — ledger of HALF-grid wire corners in the pre-serialize geometry.

``routing._candidates`` builds its mid channel at the raw midpoint ``(a + b) / 2``,
which is half-grid (an odd multiple of 0.635 mm) whenever the endpoints are an
odd number of 1.27 mm steps apart. The serializer's ``_snap_endpoint`` then
rounds that corner onto one of the two adjacent rows, so every score gate in the
pipeline measures a corner the user does not receive, and the terminal fuse
model can be handed a wire on a foreign rail row (i2c_pullup_pair, SR-1513).

Measured 2026-09-08 (design/sch_gd_1531_half_grid_channel_2026-09-08.md): every
deterministic replacement for that channel — the serializer's own row, or both
adjacent rows — re-routes 7-8 corpus fixtures and is NET-NEGATIVE on the
never-declinable tiers (eyeball lethal 0 -> 2 on tps61088, HARD 8 -> 10),
because the router's clearance model rejects the snapped row where the scorer
would have accepted it. The accidental channel is a free lunch the two models
disagree about, so the router is left as it is and this ledger holds the line:
the class must not GROW silently, and a fix must announce itself here.

Two-sided, like the SR-1261 corpus floors: a rise is a regression, a drop is a
win to lock in (re-record deliberately). Counts are wire ENDPOINTS (each corner
is the endpoint of two segments, so one corner reads 2; pin-glued endpoints
are exempt, as in ``serialize.offgrid_connectivity_points``).
"""
from __future__ import annotations

import json

import pytest

from kicad_mcp.authoring.sch_gd._util import _GRID_MM
from kicad_mcp.authoring.sch_gd.serialize import _on_grid, _pin_tip_set
from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

# fixture -> half-grid wire endpoints in the recorded-combo emit (2026-09-08,
# main @ 00d2c93c). Every other corpus fixture reads 0.
_HALF_GRID_LEDGER = {
    "back_to_back_fet": 4,
    # SR-1596 (2026-09-20): 5 -> 4, re-recorded as the DROP this ledger's
    # two-sided rule says to lock in. Not a router change — the fixture's
    # production pick moved from {joint_power_annotation, port_labels} to {}
    # when the ship-frame LETHAL floor declined a combo that manufactured a
    # power_glyph_on_label, so the router is handed a different net to channel.
    # The other seven rows are unmoved, including the two other SR-1596 movers
    # that appear here (tps61235, tps7h4012 — both still 4).
    # SR-2142: 4 -> 0. The bypass row now starts past the IC lead
    # (bypass_rail._row_start_mm), and the rail wires to the moved row land on-grid.
    "bq25622_charger": 0,
    "diff_pair_mirror": 4,
    "indicator_not_anchored": 4,
    # SR-2375: 4 -> 0. The hygiene passes now vet a run at both roundings of a
    # half-grid corner (``ship_grid._ship_variants``); tps59124's half-grid
    # channels fail that vetting on one rounding, so the passes keep other routes.
    "tps59124": 0,
    # SR-1429: UNCHANGED at 4, and the history is worth one line because this row
    # briefly read 0 on that branch. Withdrawing the phantom dense_anchor_cluster
    # HARD moved this fixture's pick onto a combo whose wires all landed on-grid
    # — but that combo also shipped a SR-1547 power_glyph_on_label LETHAL, and
    # SR-1709's widened ship-frame LETHAL floor has since declined it. The pick is
    # now {align_decaps, decap_anchor, derake_body_ride}, which channels like
    # main's does, so this fixture reads 4 again. Re-measured 2026-09-21 on the
    # merge with SR-1709, not inherited from either side.
    # #443: 4 -> 0. Not a router change — the pick moved (the decap_fan_out lever,
    # then pin_pose / open_lanes), and that layout's wires land on-grid.
    "tps61088": 0,
    "tps61235": 4,
    # SR-2580: 4 -> 0. Not a router change — the SR-126 guard now judges the sheet
    # emit_shipped writes, refuses {connection_aware_orient, fb_divider,
    # pin_anchor, port_labels} (shipped HARD 1 vs {}'s 0) and ships
    # {align_decaps, decap_anchor, fb_divider}, whose wires land on-grid.
    "tps7h4012": 0,
}


def _half_grid_endpoints(fx: str) -> int:
    spec = gh.load_spec(fx)
    cp = gh.GOLDEN_DIR / f"{fx}.combo.json"
    combo = json.loads(cp.read_text())["combo"] if cp.exists() else {}
    res = cached_run_once(spec, combo)
    tips = _pin_tip_set(res.parts, res.catalog)
    n = 0
    for w in res.geometry.wires:
        for end in (w.a, w.b):
            if _on_grid(end) or (round(end[0], 3), round(end[1], 3)) in tips:
                continue
            if any(abs(abs(c / _GRID_MM - round(c / _GRID_MM)) - 0.5) < 1e-3 for c in end):
                n += 1
    return n


@pytest.mark.parametrize("fx", sorted(_HALF_GRID_LEDGER))
def test_half_grid_corner_ledger(fx):
    obs = _half_grid_endpoints(fx)
    exp = _HALF_GRID_LEDGER[fx]
    assert obs <= exp, (
        f"{fx}: {obs} half-grid wire endpoints, ledger says {exp} — the router is "
        f"proposing MORE coin-toss corners (SR-1531)")
    assert obs == exp, (
        f"{fx}: {obs} half-grid wire endpoints, ledger says {exp} — an improvement; "
        f"re-record the ledger deliberately (SR-1531)")


def test_a_clean_fixture_stays_clean():
    # A control with no half-grid corner today; the smallest cheap fixture in
    # the corpus that routes a Z at all.
    assert _half_grid_endpoints("i2c_pullup_pair") == 0
