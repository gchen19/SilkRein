"""S0 — cluster-stitching census (DESIGN slice; NO schematic emission).

Establishes the forward net-scope taxonomy for stitching the solar_charger clusters back
into a connected schematic, and validates the board-wide generalisation of
``reconcile_split_pin_nets`` (the u3 STAT/CE fix, unscoped). See
``design/greenfield/stitching/SCOPE.md`` S0.

What it does (analysis only):
  1. Build a BOARD-WIDE spec (all parts, all nets unioned by name across sheets).
  2. Classify every net into a scope TIER (the forward classifier the emitter will use):
       GLOBAL_SIGNAL  — net_style='global' in the source (the human used a global label)
       POWER          — supply/ground rail (power symbol)
       LOCAL          — single-cluster net (plain wire / local label)
       AUTONAMED_X    — cross-cluster auto-named Net-(<ref>-Pad<n>) (whole 2-node net, needs a label)
       SPLIT          — an IC pin alone on Net-(<ref>-Pad<n>) whose REAL net is a named net
                        elsewhere (the reconcile target; an UNCONNECTED pin until merged)
  3. Run the board-wide reconcile; report every merge; assert the invariant
     (after reconcile, no IC anchor pin is left on an isolated net that has a matching
     named net — i.e. SPLIT count → 0).

Gate (ratchet): the tier census + reconcile merge set must match _EXPECTED below;
drift fails loudly. Run from kicad_mcp/:
    .venv/bin/python ../experiments/greenfield_sch/stitch_census.py
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import importlib.util

_V = Path(__file__).resolve().parent / "_validate_solar_clusters_2026-06-20.py"
_spec = importlib.util.spec_from_file_location("_validate_solar_clusters_2026_06_20", _V)
V = importlib.util.module_from_spec(_spec)
sys.modules["_validate_solar_clusters_2026_06_20"] = V
_spec.loader.exec_module(V)

from kicad_mcp.authoring.pcb_writer import parse_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd._util import _catalog_for  # noqa: E402

_AUTONAME = re.compile(r"^Net-\(.+-Pad\d+\)$")


def _is_power(name: str) -> bool:
    return (name == "GND" or name.startswith("+")
            or re.match(r"^V(BUS|SYS|DD|CC|EE|DC|IN|OUT|BAT)", name) is not None)


def build_board_spec() -> tuple[dict, dict]:
    """One spec dict for the whole board + a ref->cluster map. Parts use the build_subspec
    parts_spec shape (parse_spec-compatible); nets are unioned by name across sheets."""
    ca = json.loads(V.CLUSTERS.read_text())["sheets"]
    ex = json.loads(V.EXTRACTED.read_text())["sheets"]
    ref_cluster: dict[str, str] = {}
    for _sh, mp in ca.items():
        for r, cl in mp.items():
            ref_cluster[r] = cl

    parts_spec, seen = [], set()
    style: dict[str, str] = {}
    nodes_by_name: dict[str, list] = defaultdict(list)
    for sh in ex.values():
        for p in sh["parts"]:
            if p["ref"] in seen:
                continue
            seen.add(p["ref"])
            parts_spec.append({
                "ref": p["ref"], "value": p["value"], "symbol": p["lib_id"],
                "footprint": p.get("footprint", ""), "subsystem": "board", "sheet": "main",
                "at_mm": p["at_mm"], "rotation_deg": p.get("rotation_deg", 0.0),
                "purpose": p.get("purpose", ""),
            })
        for n in sh["nets"]:
            if n.get("net_style"):
                style[n["name"]] = n["net_style"]
            for node in n["nodes"]:
                nodes_by_name[n["name"]].append(list(node))

    nets_out = [{"name": nm, "nodes": nds} for nm, nds in nodes_by_name.items()]
    lib_ids = {p["symbol"] for p in parts_spec}
    spec = {
        "_comment": "solar_charger FULL BOARD assembled for the stitch census",
        "_lib_symbols": V._preloaded_for(lib_ids),
        "parts": parts_spec, "nets": nets_out,
    }
    return spec, ref_cluster, style


def _clusters_of(net, ref_cluster):
    return {ref_cluster[r] for r, _p in net["nodes"] if r in ref_cluster}


def _anchor_pin_isolated_nets(spec):
    """Isolated 1-node Net-(<ref>-Pad<n>) sitting on a >=3-pin IC pin (reconcile candidates).
    Returns {net_name: (ref, pin)}."""
    cat = _catalog_for(parse_spec(spec, strict=False), spec.get("_lib_symbols", {}))
    out = {}
    for p in spec["parts"]:
        try:
            pins = cat.pin_numbers(p["symbol"])
        except Exception:
            continue
        if len(pins) < 3:
            continue
        for n in spec["nets"]:
            if (len(n["nodes"]) == 1 and _AUTONAME.match(n["name"])
                    and [p["ref"], n["nodes"][0][1]] == list(n["nodes"][0])):
                out[n["name"]] = (p["ref"], n["nodes"][0][1])
    return out


def classify(spec, ref_cluster, style):
    tiers = defaultdict(list)
    iso = _anchor_pin_isolated_nets(spec)
    # which isolated anchor-pin nets HAVE a matching named net (=SPLIT, reconcile target)?
    named = {n["name"] for n in spec["nets"]}
    cat = _catalog_for(parse_spec(spec, strict=False), spec.get("_lib_symbols", {}))
    split = set()
    for net_name, (ref, pin) in iso.items():
        p = next(pp for pp in spec["parts"] if pp["ref"] == ref)
        base = p["symbol"].split(":")[-1].upper()
        try:
            pinname = cat.pin_name(p["symbol"], pin).upper()
        except Exception:
            continue
        for cand in named:
            cu = cand.upper()
            if cand != net_name and cu.endswith("_" + pinname) \
                    and base.startswith(cu[: len(cu) - len(pinname) - 1]):
                split.add(net_name)
                break
    for n in spec["nets"]:
        name = n["name"]
        span = len(_clusters_of(n, ref_cluster))
        if name in split:
            tiers["SPLIT"].append((name, span))
        elif style.get(name) == "global":
            tiers["GLOBAL_SIGNAL"].append((name, span))
        elif _is_power(name):
            tiers["POWER"].append((name, span))
        elif _AUTONAME.match(name) and span > 1:
            tiers["AUTONAMED_CROSS"].append((name, span))
        elif span > 1:
            tiers["NAMED_CROSS_NOSTYLE"].append((name, span))
        else:
            tiers["LOCAL"].append((name, span))
    return tiers


_EXPECTED = {
    "GLOBAL_SIGNAL": 24, "POWER": 8, "AUTONAMED_CROSS": 7, "NAMED_CROSS_NOSTYLE": 0,
    # u3 BQ25622 STAT/INT/CE — the reconcile target (must → 0 after reconcile). NOTE this is
    # 3, not the 2 the u3-LOCAL reconcile (build_subspec) catches: board-wide reconcile also
    # fixes U3.INT (Pad11), whose named net BQ25622_INT lives in u1's cluster and is therefore
    # invisible to u3's isolated cut. Board-wide reconcile strictly subsumes the local one.
    "SPLIT": 3,
    # LOCAL is the remainder; not pinned (varies with extraction), reported not gated.
}


def main():
    spec, ref_cluster, style = build_board_spec()
    print(f"=== BOARD: {len(spec['parts'])} parts, {len(spec['nets'])} nets, "
          f"{len(set(ref_cluster.values()))} clusters ===\n")

    pre = classify(spec, ref_cluster, style)
    print("=== net-scope TIERS (before reconcile) ===")
    for tier in ("GLOBAL_SIGNAL", "POWER", "SPLIT", "AUTONAMED_CROSS",
                 "NAMED_CROSS_NOSTYLE", "LOCAL"):
        print(f"  {tier:22s} {len(pre[tier])}")
    print()
    for tier in ("SPLIT", "POWER", "AUTONAMED_CROSS"):
        print(f"  --- {tier} ---")
        for name, span in sorted(pre[tier], key=lambda t: (-t[1], t[0])):
            print(f"      {name:26s} span={span}")
    print("\n  --- GLOBAL_SIGNAL (the 24 hier/global named signals) ---")
    print("      " + ", ".join(sorted(n for n, _ in pre["GLOBAL_SIGNAL"])))

    print("\n=== board-wide reconcile_split_pin_nets ===")
    spec2, merges = V.reconcile_split_pin_nets(spec)
    for iso_net, target in merges:
        print(f"  merged  {iso_net:18s} -> {target}")
    post = classify(spec2, ref_cluster, style)
    print(f"\n  SPLIT after reconcile: {len(post['SPLIT'])}  (target 0)")

    # ---- gate ----
    fails = []
    for tier, exp in _EXPECTED.items():
        got = len(pre[tier])
        if got != exp:
            fails.append(f"{tier}: pre={got} expected {exp}")
    if len(post["SPLIT"]) != 0:
        fails.append(f"SPLIT after reconcile = {len(post['SPLIT'])} (must be 0)")
    if len(merges) != _EXPECTED["SPLIT"]:
        fails.append(f"reconcile merged {len(merges)} (expected {_EXPECTED['SPLIT']})")
    print()
    if fails:
        print("STITCH CENSUS FAILED:")
        for f in fails:
            print("  -", f)
        sys.exit(1)
    print("STITCH CENSUS OK")


if __name__ == "__main__":
    main()
