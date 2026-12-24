"""Say which differential pairs a whole-board route laid as ordinary nets (#687).

``autoroute`` asks no engine to couple the legs of a pair: each leg is a net like
any other, at its class width, wherever the router finds room. ``route_diff_pairs``
is the tool that lays them side by side. :func:`stamp_uncoupled_pairs` puts that
on the result of every engine, for the pairs this route was given.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

#: The coupled router lays a run up to ~10 um under the gap it is asked for,
#: which the class clearance would flag at exactly the class gap.
_GAP_HEADROOM_MM = 0.01


def _tracks_by_net(tracks) -> dict[int, set]:
    out: dict[int, set] = {}
    for t in tracks:
        out.setdefault(t.net_id, set()).add((t.start, t.end, t.layer))
    return out


def _parsed(pcb: Path | str | None) -> tuple[list, dict[str, int]] | None:
    from silkrein.core.analysis.pdn_parse import _parse_pcb
    if pcb is None or not Path(pcb).is_file():
        return None
    try:
        got = _parse_pcb(pcb)
    except (OSError, ValueError):
        return None
    return got["tracks"], {name: nid for nid, name in got["net_names"].items()}


def pairs_routed_uncoupled(pcb_in: Path | str, pcb_out: Path | str | None) -> list[dict]:
    """The pairs of ``pcb_in``'s differential net classes that this route laid.

    One record per pair: ``{netclass, pair, gap_mm, track_width_mm}`` and, where
    ``pcb_out`` can be read, ``measured_gap_mm`` / ``coupled_fraction`` /
    ``uncoupled_length_mm``. Left out: a pair whose copper the route did not
    change (``route_nets``), and one that came out coupled within its uncoupled
    length all the same. A pair that WAS coupled and that the router ripped up and
    laid apart is in the list: ``engine="krt"`` does that to a net it is not told
    to leave."""
    from silkrein.core.analysis.pair_coupling import measure_pair
    from silkrein.core.authoring.diff_pair_coupling import (
        MAX_UNCOUPLED_MM,
        class_pairs,
        gap_band,
        nets_by_pair_class,
        recorded_diff_classes,
    )
    before = _parsed(pcb_in)
    if before is None:
        return []
    had = _tracks_by_net(before[0])
    after = _parsed(pcb_out)
    has = _tracks_by_net(after[0]) if after else {}
    recorded = recorded_diff_classes(pcb_in)
    out = []
    for cls, got in nets_by_pair_class(pcb_in, list(before[1])).items():
        gap = float(got["class"]["diff_pair_gap"])
        limit = recorded.get(cls, {}).get("max_uncoupled_mm", MAX_UNCOUPLED_MM)
        width = got["class"].get("diff_pair_width") or got["class"].get("track_width")
        known = cls in recorded or cls.lower().startswith("diffpair")
        for pair in class_pairs(got["nets"], differential=known)[0]:
            old = [had.get(before[1][n], set()) for n in pair]
            row = {"netclass": cls, "pair": list(pair), "gap_mm": gap, "track_width_mm": width}
            if after is not None and all(n in after[1] for n in pair):
                ids = [after[1][n] for n in pair]
                if [has.get(i, set()) for i in ids] == old:
                    continue
                seen = measure_pair(after[0], *ids, gap_band(gap)[1])
                if seen and seen["coupled_fraction"] > 0.5 and (
                        seen["uncoupled_length_mm"] <= limit):
                    continue
                row.update(seen or {})
            out.append(row)
    return out


def _call(row: dict) -> str:
    """The ``route_diff_pairs`` call for one pair, at its class's own geometry (the
    tool's defaults are the Default class's)."""
    width = f", track_width_mm={row['track_width_mm']:g}" if row["track_width_mm"] else ""
    return (f"route_diff_pairs(nets={row['pair']}, "
            f"gap_mm={row['gap_mm'] + _GAP_HEADROOM_MM:g}{width})")


def stamp_uncoupled_pairs(result: Any, pcb_in: Path | str | None) -> Any:
    """Add ``result["uncoupled_pairs"]`` and one warning that names the pairs and
    ``route_diff_pairs``. A failed route, or one already stamped, is untouched."""
    if (not isinstance(result, dict) or not result.get("ok") or pcb_in is None
            or "uncoupled_pairs" in result):
        return result
    rows = pairs_routed_uncoupled(pcb_in, result.get("pcb_out") or result.get("out_pcb"))
    if not rows:
        return result
    result["uncoupled_pairs"] = rows
    keep = ["*", *(f"!{net}" for r in rows for net in r["pair"])]
    names = ", ".join(f"{' / '.join(r['pair'])} ({r['netclass']})" for r in rows)
    result["warnings"] = [*(result.get("warnings") or []), (
        f"differential pairs routed as ordinary nets, not coupled: {names}. autoroute "
        f"does not couple pairs: on the unrouted board run {_call(rows[0])}"
        f"{' and the same for the others' if len(rows) > 1 else ''} first, then "
        f"autoroute its output with route_nets={keep}, so the pair is left as laid")]
    return result
