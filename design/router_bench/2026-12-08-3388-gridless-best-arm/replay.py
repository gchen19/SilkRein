"""SR-3388 — replay ``best``'s selection offline over the committed bench rows.

No routing: every arm's grade is a row some earlier record committed. The
selection is the real ``engines.select_best`` (``selection_key``: the SR-1721 DRC
veto widened by the SR-3323 plane veto) imported from the tree this runs in, so
run it with that tree on ``PYTHONPATH``:

    PYTHONPATH=<wt>/packages/silkroute-route/src:<wt>/kicad_mcp \\
        kicad_mcp/.venv/bin/python design/router_bench/2026-12-08-3388-gridless-best-arm/replay.py

Rows used (all graded the bench's way: recipe pours, refill, KiCad DRC in
place, pre-route violations subtracted):

* FR / KRT: ``2026-12-06-3283-external-routers/rows_nightly_fr_krt.jsonl``
  (the 12-06 nightly's ``fr.rep0`` / ``krt_pin.rep0``);
* Trouting as shipped (planes shim SR-3323, 900 s):
  ``2026-12-07-3323-trouting-plane-layers/w900c.jsonl``;
* GridLess 0.2.0 (22e9a10): ``2026-12-07-3298-gridless-topola-rebench/rows.jsonl``.

``krt_then_fr`` has no row on these inputs; see the record.
"""
from __future__ import annotations

import json
from pathlib import Path

from silkroute.route.autorouter import engines

HERE = Path(__file__).resolve().parent
RB = HERE.parent
BOARDS = ["ams1117", "lm2662", "lmr33630", "max38641", "tps25810", "tps61235",
          "bq25622", "adp5052", "tps65263", "tps546c23", "solar_charger"]


def _rows(rel: str, engine: str) -> dict[str, dict]:
    out = {}
    for line in (RB / rel).read_text().splitlines():
        r = json.loads(line)
        if r.get("engine") == engine:
            out[r["board"]] = r
    return out


def _result(r: dict) -> dict:
    """A bench row as the ``autoroute`` result ``select_best`` reads."""
    errs = int(r["net_new_errors"])
    kinds = r.get("drc_kinds") if "drc_kinds" in r else r.get("kinds")
    kinds = dict(kinds or {})
    if sum(kinds.values()) != errs:  # kinds are totals; keep the net-new count
        kinds = {"net_new": errs}
    return {"ok": True, "unconnected_after": int(r["unconnected"]),
            "drc_errors_by_type": kinds, "vias": int(r["vias"]),
            "track_mm": float(r["track_mm"]),
            # FR and KRT are hard-restricted off the plane layers (SR-1824)
            "plane_layers": {"signal_segments_on_plane_layers":
                             int(r.get("signal_segments_on_plane_layers") or 0)}}


ARMS = {
    "freerouting": _rows("2026-12-06-3283-external-routers/rows_nightly_fr_krt.jsonl",
                         "nightly_fr"),
    "krt": _rows("2026-12-06-3283-external-routers/rows_nightly_fr_krt.jsonl",
                 "nightly_krt_pin"),
    "trouting": _rows("2026-12-07-3323-trouting-plane-layers/w900c.jsonl", "ext:trouting"),
    "gridless": _rows("2026-12-07-3298-gridless-topola-rebench/rows.jsonl", "ext:gridless"),
}

# the two alternative orderings SR-3388 asks about, applied only where they could
# differ: the vetoed tier (every arm has errors or a plane cut)
def _shorts(res: dict) -> int:
    return int((res.get("drc_errors_by_type") or {}).get("shorting_items", 0))


ORDERINGS = {
    "current (unc, errs)": lambda k, res: engines.selection_key(k, res),
    "shorts first": lambda k, res: (engines.selection_key(k, res)[0], _shorts(res),
                                    *engines.selection_key(k, res)[1:]),
    "errors first": lambda k, res: (engines.selection_key(k, res)[0], k[1], k[0], *k[2:]),
}


def pick(results: dict[str, dict], order: str) -> str | None:
    keyed = [(ORDERINGS[order](engines.m5_key(r), r), n) for n, r in results.items()
             if engines.m5_key(r) is not None]
    return min(keyed)[1] if keyed else None


def _cell(r: dict | None) -> str:
    if r is None:
        return "-"
    k = engines.m5_key(r)
    pl = r["plane_layers"]["signal_segments_on_plane_layers"]
    sh = _shorts(r)
    return (f"{k[0]}u/{k[1]}e" + (f" ({sh} short)" if sh else "") + f" {k[2]}v {k[3]:g}"
            + (f" pl{pl}" if pl else ""))


def main() -> None:
    scenarios = {
        "shipped (FR, KRT, Trouting)": ("freerouting", "krt", "trouting"),
        "+ GridLess": ("freerouting", "krt", "trouting", "gridless"),
        "no Trouting (FR, KRT)": ("freerouting", "krt"),
        "no Trouting + GridLess": ("freerouting", "krt", "gridless"),
    }
    print("| board | " + " | ".join(ARMS) + " |")
    print("|---|" + "---|" * len(ARMS))
    for b in BOARDS:
        print(f"| {b} | " + " | ".join(_cell(_result(ARMS[a][b]) if b in ARMS[a] else None)
                                       for a in ARMS) + " |")
    print()
    for order in ORDERINGS:
        print(f"### ordering: {order}")
        print("| board | " + " | ".join(scenarios) + " |")
        print("|---|" + "---|" * len(scenarios))
        for b in BOARDS:
            cells = []
            for arms in scenarios.values():
                res = {a: _result(ARMS[a][b]) for a in arms if b in ARMS[a]}
                w = pick(res, order)
                if order.startswith("current"):  # the shipped function agrees
                    assert w == engines.select_best(res)[0], (b, arms)
                cells.append(w or "-")
            print(f"| {b} | " + " | ".join(cells) + " |")
        print()


if __name__ == "__main__":
    main()
