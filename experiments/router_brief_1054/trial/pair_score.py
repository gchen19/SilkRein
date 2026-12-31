"""Is a pair of nets routed as a pair? (#1054, trial)

A pair is **kept** when both nets have track, no connection of either is open, at least half of
the longer net runs beside the other one on the same layer, and their lengths differ by at most
2 mm. Of the pairs that people drew on the boards of ``causes/`` 83 % pass, of those that the
eight routers of the pilot drew 23 %: they were not asked to.

Only pairs that the person who laid the board out kept too, over at least 5 mm, are judged: a
name with a plus and a minus is not always a pair, and some boards have no room for one.
"""
from __future__ import annotations

import re
from collections.abc import Iterable

import numpy as np

BESIDE, APART_MM, LEAST_MM = 0.5, 2.0, 5.0
#: Two tracks are side by side when the gap between them is at most this many clearances.
REACH = 2.5
STEP_MM = 0.5


def beside(a: np.ndarray, b: np.ndarray, reach: float) -> float:
    """Share of the length of tracks ``a`` with copper of ``b`` on their layer within ``reach``.
    Rows are ``layer, x1, y1, x2, y2, width``."""
    total = near = 0.0
    for ly, x1, y1, x2, y2, w in a:
        long = float(np.hypot(x2 - x1, y2 - y1))
        n = max(1, int(long / STEP_MM))
        t = ((np.arange(n) + 0.5) / n)[:, None]
        p = np.array([x1, y1]) + t * np.array([x2 - x1, y2 - y1])
        o = b[b[:, 0] == ly]
        total += long
        if not len(o):
            continue
        u, d = o[:, 1:3], o[:, 3:5] - o[:, 1:3]
        k = np.clip(((p[:, None] - u) * d).sum(-1) / np.maximum((d * d).sum(-1), 1e-12), 0, 1)
        gap = np.hypot(*np.moveaxis(p[:, None] - u - k[..., None] * d, -1, 0)) - o[:, 5] / 2
        near += long * float((gap.min(1) <= reach + w / 2).mean())
    return near / total if total else 0.0


def by_net(tracks: Iterable) -> dict[int, np.ndarray]:
    """``[net, layer, x1, y1, x2, y2, width]`` rows as one array for each net."""
    out: dict[int, list] = {}
    number: dict[str, int] = {}
    for net, layer, *rest in tracks:
        out.setdefault(int(net), []).append([number.setdefault(layer, len(number)), *rest])
    return {n: np.array(rows, float) for n, rows in out.items()}


def measure(problem: dict, tracks: Iterable, pairs: list) -> list[dict]:
    """For each pair of net numbers: how much of it runs side by side, and both lengths."""
    held, out = by_net(tracks), []
    for a, b in pairs:
        row = {"pair": [a, b], "beside": 0.0, "mm": [0.0, 0.0]}
        if a in held and b in held:
            long = [float(np.hypot(t[:, 3] - t[:, 1], t[:, 4] - t[:, 2]).sum())
                    for t in (held[a], held[b])]
            one, two = (held[a], held[b]) if long[0] >= long[1] else (held[b], held[a])
            row |= {"mm": [round(x, 2) for x in long], "beside": round(beside(
                one, two, REACH * problem["nets"][a]["clearance"]), 3)}
        out.append(row)
    return out


def kept(row: dict, broken: set[int] = frozenset()) -> bool:
    return (min(row["mm"]) > 0 and not broken & set(row["pair"]) and row["beside"] >= BESIDE
            and abs(row["mm"][0] - row["mm"][1]) <= APART_MM)


def broken_nets(report: dict, problem: dict) -> set[int]:
    """The nets with an open connection in KiCad's report."""
    number = {n["name"]: k for k, n in enumerate(problem["nets"])}
    said = (m[1] for v in report.get("unconnected_items", []) for it in v["items"]
            if (m := re.search(r"\[(.*?)\] (?:of|on|\()", it["description"] + " (")))
    return {number[n] for n in said if n in number}
