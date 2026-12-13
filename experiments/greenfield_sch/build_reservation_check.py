"""Slice 3a byte-identity self-check.

3a (the reservation pass) MUST be byte-identical everywhere: it only adds up-front
``canvas.reserve`` bookkeeping that no placer consumes yet. The hard risk is that a
Phase-1 reservation whose bottom-y sits below the live occupied bottom would push the
below-cluster consumers (the cut-SW buck output band, the remote rail-anode indicator
lane, K1's free lane — all of which call ``canvas.free_band`` → ``_lowest_bottom``)
DOWN, moving u3's (and any below-band cluster's) bytes.

This script builds the 4 real clusters + a couple of synthetics with ``auto_build_best``
and serializes them. Run it ONCE before the reservation change to capture a baseline
(``--capture``), then again after to assert byte-identity (``--check``, the default).

Run from kicad_mcp/:
    .venv/bin/python ../experiments/greenfield_sch/build_reservation_check.py --capture
    .venv/bin/python ../experiments/greenfield_sch/build_reservation_check.py --check
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.authoring.sch_gd.verification import golden

import auto

SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True,
              horizontal_fields=True)

CLUSTERS = ["cluster_u2", "cluster_u3", "cluster_u4", "cluster_u5"]
SYNTH = ["mcu_quad_decoupling", "regulator_with_fb_and_indicator", "i2c_bidir_ports"]

BASELINE = HERE / "_reservation_baseline.json"


def _load_cluster_mod():
    p = HERE / "_validate_solar_clusters_2026-06-20.py"
    spec = importlib.util.spec_from_file_location("_validate_solar_clusters_2026_06_20", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sys.modules["_validate_solar_clusters_2026_06_20"] = mod
    return mod


def _spec(fx, mod):
    if fx.startswith("cluster_"):
        return mod.build_subspec(fx)[0]
    return golden.load_spec(fx)


def _build_serialized(fx, mod):
    spec = _spec(fx, mod)
    cat = _catalog_for(parse_spec(spec, strict=False), spec.get("_lib_symbols", {}))
    geom, parts, _unh, _used = auto.auto_build_best(spec, cat)
    return serialize(geom, parts, cat, **SER_KW)


def _all(mod):
    out = {}
    for fx in CLUSTERS + SYNTH:
        s = _build_serialized(fx, mod)
        out[fx] = {"sha": hashlib.sha256(s.encode()).hexdigest(), "len": len(s), "text": s}
    return out


def main():
    mode = "--check"
    for a in sys.argv[1:]:
        if a in ("--capture", "--check"):
            mode = a
    mod = _load_cluster_mod()
    cur = _all(mod)

    if mode == "--capture":
        BASELINE.write_text(json.dumps({fx: {"sha": v["sha"], "len": v["len"], "text": v["text"]}
                                        for fx, v in cur.items()}))
        print(f"captured baseline for {len(cur)} fixtures -> {BASELINE.name}")
        for fx, v in cur.items():
            print(f"  {fx:34s} len={v['len']:<6} sha={v['sha'][:12]}")
        return

    if not BASELINE.exists():
        print("NO BASELINE — run with --capture first")
        sys.exit(2)
    base = json.loads(BASELINE.read_text())
    fails = []
    print("=== Slice 3a byte-identity check (reservations ON vs baseline) ===")
    for fx in CLUSTERS + SYNTH:
        b = base.get(fx)
        c = cur[fx]
        if b is None:
            print(f"  {fx:34s} NO BASELINE ENTRY")
            fails.append(fx)
            continue
        same = b["sha"] == c["sha"]
        print(f"  {fx:34s} {'IDENTICAL' if same else 'CHANGED'} "
              f"(len {b['len']}->{c['len']})")
        if not same:
            fails.append(fx)
    if fails:
        print(f"\nBYTE-IDENTITY FAILED: {fails}")
        sys.exit(1)
    print("\nALL BYTE-IDENTICAL — 3a invariant holds")


if __name__ == "__main__":
    main()
