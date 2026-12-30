"""The tables of the router-brief backtest (#1054). Every figure beside its naive baseline."""
from __future__ import annotations

import math
from collections import Counter

import numpy as np

SEED, DRAWS = 1054, 2000
#: Second copies of one design: another repository, or another file of the same board.
COPIES = {"PocketBone_pocketbone-kicad": "pocketbone-kicad_pocketbone-kicad",
          "moonpunchorg_pcieduino": "MAVRIC_Hardware_pcieduino",
          "flat-hierarchy": "pic-programmer"}


def boot(values: list[float], stat=np.median) -> str:
    """``stat`` of ``values`` with a 95 % interval, resampling boards."""
    x = np.array([v for v in values if v is not None], float)
    if len(x) < 3:
        return f"n={len(x)}"
    rng = np.random.default_rng(SEED)
    draws = stat(x[rng.integers(0, len(x), (DRAWS, len(x)))], axis=1)
    lo, hi = np.percentile(draws, [2.5, 97.5])
    return f"{stat(x):.3f} [{lo:.3f}, {hi:.3f}] n={len(x)}"


def boot_groups(groups: list[list[float]]) -> str:
    """The median of all values with a 95 % interval: whole boards are drawn, since the values
    of one board go together."""
    groups = [g for g in groups if g]
    if len(groups) < 3:
        return f"n={len(groups)} boards"
    rng = np.random.default_rng(SEED)
    picks = rng.integers(0, len(groups), (DRAWS, len(groups)))
    draws = [np.median(np.concatenate([groups[k] for k in row])) for row in picks]
    lo, hi = np.percentile(draws, [2.5, 97.5])
    every = np.concatenate(groups)
    return (f"{np.median(every):.3f} [{lo:.3f}, {hi:.3f}] n={len(every)} "
            f"on {len(groups)} boards")


def paired(a: list, b: list) -> str:
    """Boards on which ``a`` beats ``b``, and the median gap."""
    d = [x - y for x, y in zip(a, b, strict=True) if x is not None and y is not None]
    return f"{boot(d)}; better on {sum(x > 0 for x in d)}, worse on {sum(x < 0 for x in d)}"


def get(rows: list[dict], block: str, key: str) -> list:
    return [r[block][key] for r in rows]


def rules(rows: list[dict]) -> None:
    share = [r["rules"]["at_class"] / r["rules"]["mm"] for r in rows if r["rules"]["mm"]]
    under = [r["rules"]["under_class"] / r["rules"]["mm"] for r in rows if r["rules"]["mm"]]
    vias = [r["rules"]["vias_at_class"] / r["rules"]["vias"] for r in rows if r["rules"]["vias"]]
    print("  signal track drawn at the class width, median share", boot(share))
    print(f"  boards with > 10 % of it narrower than the class: {sum(x > .1 for x in under)}"
          f" of {len(under)}; mean share narrower {np.mean(under):.3f}")
    print("  vias of the class size, median share", boot(vias))


def planes(rows: list[dict]) -> None:
    on = off = base = 0.0
    called = used = missed = 0
    for r in rows:
        p = r["planes"]
        mm = sum(p["by_layer"].values())
        for ly in p["inner"]:
            x = p["by_layer"].get(ly, 0.0)
            base += x
            if ly in p["planes"]:
                called += 1
                used += x > 0.02 * mm
                on += x
            else:
                off += x
                missed += x <= 0.02 * mm
    kinds: dict[tuple, list[float]] = {}
    for r in rows:
        p = r["planes"]
        mm = sum(p["by_layer"].values()) or 1.0
        for ly in p["planes"]:
            key = (p["reason"][ly], "ground" if ly in p["ground"] else "supply")
            kinds.setdefault(key, []).append(p["by_layer"][ly] / mm)
    for key, x in sorted(kinds.items()):
        print(f"    {' / '.join(key):24} {len(x):3} layers, signals on {sum(q > .02 for q in x)}, "
              f"mean share of the board's signal track {np.mean(x):.3f}")
    print(f"  inner layers called planes: {called}; with > 2 % of the signal track: {used}")
    print(f"  signal track on them {on:.0f} mm; on inner layers called free {off:.0f} mm "
          f"(hardly used: {missed}); 'every inner layer is a plane' would miss {base:.0f} mm")


def escape(rows: list[dict]) -> None:
    kinds: dict[str, Counter] = {}
    boards: Counter = Counter()
    for r in rows:
        for k, c in r["escape"]["kinds"].items():
            kinds.setdefault(k, Counter()).update(c)
            boards[k] += 1
    for k, c in sorted(kinds.items()):
        print(f"  {k:11} pads {c['pads']:5} on {boards[k]:3} boards  "
              f"via in pad {c['via_in_pad'] / c['pads']:.3f}  "
              f"narrower than class at the pad {c['necked'] / max(1, c['has_track']):.3f}  "
              f"track got clear on the pad's layer {c['got_clear']} of {c['has_track']}")
    rule = Counter()
    for r in rows:
        rule.update(r["escape"]["one_line_rule"])
    ours = kinds.get("narrow", Counter())
    necked = rule["necked, pad slim"] + rule["necked, pad wide"]
    print(f"  pads the person necked: {necked}; the escape set calls {ours['necked']} of them "
          f"narrow ({ours['has_track'] - ours['necked']} wrongly); 'pad slimmer than its track' "
          f"finds {rule['necked, pad slim']} ({rule['full, pad slim']} wrongly)")
    for k in ("no_track_fits", "a_track_fits"):
        n = sum(r["escape"][k]["parts"] for r in rows)
        g = [r["escape"][k]["gaps_used"] for r in rows if r["escape"][k]["parts"]]
        print(f"  {k}: {n} parts on {len(g)} boards; foreign tracks between two pads {sum(g)}, "
              f"on {sum(x > 0 for x in g)} boards")


def congestion(rows: list[dict]) -> None:
    c = [r["congestion"] for r in rows]
    print("  within-board rank agreement of the map with the person's track",
          boot([x["map"] for x in c]))
    print("    pad count per cell instead", boot([x["map_pad_count"] for x in c]))
    print("    map minus pad count", paired([x["map"] for x in c], [x["map_pad_count"] for x in c]))
    print("  person's track in the fullest fifth: map", boot([x["top_fifth"] for x in c]),
          "| pad count", boot([x["top_fifth_pad_count"] for x in c]),
          "| best possible", boot([x["top_fifth_best"] for x in c]))
    print("  cuts: rank agreement of tree crossings with tracks drawn",
          boot([x["cut_nets"] for x in c]))
    n = sum(x["cuts"] for x in c)
    print(f"  cuts where fewer nets cross than must: {sum(x['cut_bound_broken'] for x in c)} "
          f"of {n}; "
          f"where more tracks cross than fit: {sum(x['cut_capacity_broken'] for x in c)} of {n}")
    print("  fullest cut as the person drew it", boot([x["human_fill_max"] for x in c]))


def order(rows: list[dict]) -> None:
    a, b = get(rows, "order", "auc_crossed"), get(rows, "order", "auc_length")
    print("  which surface-only nets got a via: AUC of crossings", boot(a))
    print("    tree length instead", boot(b))
    print("    crossings minus length", paired(a, b))


def pairs(rows: list[dict]) -> None:
    p = [x for r in rows for x in r["pairs"]["pairs"]]
    c = [x for r in rows for x in r["pairs"]["control"]]
    print("  share of a pair's length beside its partner",
          boot_groups([r["pairs"]["pairs"] for r in rows]))
    print("    beside other nets of the same two parts",
          boot_groups([r["pairs"]["control"] for r in rows]))
    both = [[x for x, n in zip(r["pairs"]["pairs"], r["pairs"]["shared"], strict=True) if n >= 2]
            for r in rows]
    print("    of these, pairs that share two parts or more", boot_groups(both))
    print(f"  pairs drawn together (> half): {sum(x > .5 for x in p)} of {len(p)}; "
          f"others: {sum(x > .5 for x in c)} of {len(c)}")


def _fit(rows, names, target):
    x = np.array([[1.0] + [math.log(r[n] + 1) for n in names] for r in rows])
    return x, np.array([math.log(target(r) + 1) for r in rows])


def _error(coef, x, y) -> np.ndarray:
    """The factor a prediction is off by, less one."""
    return np.exp(np.abs(x @ coef - y)) - 1


SIZE = ["signal_connections", "area_mm2", "signal_layers"]
MODELS = {"size alone": SIZE, "size + tree length": [*SIZE, "tree_mm"],
          "size + crossings": [*SIZE, "crossings"],
          "size + tree length + crossings": [*SIZE, "tree_mm", "crossings"]}


def totals(rows: list[dict]) -> None:
    """Fitted on the development half, tested on the other boards."""
    rows = [r | {"crossings": r["order"]["crossings"]} for r in rows if r["human"]["signal_mm"] > 0]
    dev = [r for r in rows if r["half"] == "dev"]
    for half in ("held", "outside"):
        if dev and (test := [r for r in rows if r["half"] == half]):
            _forecast(dev, test, half)
    ratio = [r["human"]["signal_mm"] / r["tree_mm"] for r in rows if r["tree_mm"]]
    q = np.percentile(ratio, [10, 50, 90])
    print(f"  track drawn over tree length: 10 / 50 / 90 % = {q[0]:.2f} / {q[1]:.2f} / {q[2]:.2f}")


def _forecast(dev: list[dict], held: list[dict], half: str) -> None:
    for what, target in (("signal track", lambda r: r["human"]["signal_mm"]),
                         ("signal vias", lambda r: r["human"]["signal_vias"])):
        print(f"  {what}: typical factor off on {len(held)} {half} boards")
        errors = {}
        for name, cols in MODELS.items():
            x, y = _fit(dev, cols, target)
            coef, *_ = np.linalg.lstsq(x, y, rcond=None)
            errors[name] = _error(coef, *_fit(held, cols, target))
            print(f"    {name:32} {boot(list(errors[name]))}")
        every, tree = errors["size + tree length + crossings"], errors["size + tree length"]
        print("    size alone minus all", paired(list(errors["size alone"]), list(every)))
        print("    gain of crossings on top of tree length", paired(list(tree), list(every)))


TABLES = {"RULES": rules, "PLANES": planes, "ESCAPE": escape, "CONGESTION": congestion,
          "ORDER": order, "PAIRS": pairs}


def report(rows: list[dict]) -> int:
    bad = [r for r in rows if "error" in r]
    rows = [r for r in rows if "error" not in r]
    print(f"{len(rows)} boards measured, {len(bad)} failed")
    for r in bad:
        print("  ", r["board"], r["error"])
    names = {r["board"] for r in rows}
    copies = {r["board"] for r in rows if COPIES.get(r["board"]) in names}
    rows = [r for r in rows if r["board"] not in copies]
    print("left out as second copies of a design:", ", ".join(sorted(copies)) or "none")
    took = [r["export_s"] for r in rows]
    print("all sets and both files, seconds per board", boot(took), f"longest {max(took):.0f}")
    print("boards where a mask opening is wider than the pad's clearance:",
          sum(r["mask_wide"] > 0 for r in rows), "of", len(rows))
    for h in ("dev", "held", "outside"):
        part = [r for r in rows if r["half"] == h]
        if not part:
            continue
        print(f"\n===== {h}: {len(part)} boards")
        for name, table in TABLES.items():
            print(name)
            table(part)
    print("\n===== TOTALS")
    totals(rows)
    return 0
