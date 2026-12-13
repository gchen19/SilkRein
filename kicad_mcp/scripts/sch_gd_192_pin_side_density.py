#!/usr/bin/env python
"""SR-192 measurement — per-pin-side density table for dense ICs (>16 pins).

MEASUREMENT ONLY (issue SR-192 "no lever until the table exists"). For each
board it emits the production frame, scores it with the SAME diagnose()
detectors the honest legibility floor uses (ground truth for
``label_over_pin_text``), rebuilds the faithful obstacle pool from the emitted
file, and tabulates per dense-IC pin side:

  pins, net labels anchored to the side, pin pitch / side span (mm),
  available outward lateral room (mm) + what blocks it, label text demand
  (max & summed width, summed height) vs room, and the measured
  label_over_pin_text count + overlap area attributed to that side.

Two build flows, matching the existing instruments exactly:

  * tuning fixtures (hand_authored_references): the legibility-floor flow —
    ``cached_run_once(spec, golden combo)`` + ``serialize_to_file(...,
    hide_placeholder_pin_numbers=True)`` (crib: verification/legibility_floor.py).
  * held-out boards (tests/datasets/held_out): the scorecard flow —
    ``glue._run_once(spec)`` + ``verification.netlist.emit_bundle``
    (crib: scripts/pcb_to_spec.py::validate_spec, entry="single").

Read-only w.r.t. product code; writes .kicad_sch + .json sidecars to --out.

Usage (from kicad_mcp/, venv python):

  python scripts/sch_gd_192_pin_side_density.py \
      --out /tmp/192_meas adp5052 tps59124 tps546c25 \
      --held-out sonde_u interf_u
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
import traceback
from pathlib import Path

REPO_KMCP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_KMCP))

DENSE_PIN_MIN = 8           # table rows for every IC >= this; ">16" = the issue's
                            # "dense" bar, but held-out LoPT mass sits on 9-16 pin
                            # ICs too, so the table covers them (pins column tells)
PERP_ALIGN_MM = 1.3         # label anchor must align with a pin row/col within this
OUTWARD_MAX_MM = 30.0       # label anchored further out than this isn't the pin's
ROOM_CAP_MM = 40.0          # open-space cap when nothing blocks the lane
BAND_PAD_MM = 0.7           # half-height of the side band used for the room scan
STUB_WIRE_THICK_MM = 0.4    # a label stub wire is thinner than this across the row


def _pin_ob_key(uuid: str):
    """(sym_uuid, pin_index) from a /pin/, /pinnum/ or /pintip/ obstacle uuid."""
    m = re.match(r"^(.*)/(?:pin|pinnum|pintip)/(\d+)$", uuid)
    return (m.group(1), int(m.group(2))) if m else None


# ---------------------------------------------------------------- build flows

def build_tuning(fx: str, out_dir: Path) -> tuple[Path, dict, dict]:
    """Legibility-floor flow: golden combo + serialize_to_file (crib
    verification/legibility_floor.py::legibility_counts)."""
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    from kicad_mcp.authoring.sch_gd.verification import golden as gh
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

    spec = gh.load_spec(fx)
    combo_p = gh._combo_path(fx)
    combo = json.loads(combo_p.read_text())["combo"] if combo_p.exists() else {}
    res = cached_run_once(spec, combo)
    sch = out_dir / f"{fx}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, sch, paper="A4",
                      hide_placeholder_pin_numbers=True,
                      driven_power_nets=getattr(res, "driven_power_nets", None))
    return sch, spec, combo


def build_held_out(board: str, out_dir: Path) -> tuple[Path, dict, dict]:
    """Scorecard flow: _run_once + emit_bundle (crib scripts/pcb_to_spec.py
    validate_spec entry='single')."""
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.verification.netlist import emit_bundle

    spec = json.loads((REPO_KMCP / "tests/datasets/held_out" / board /
                       "spec.json").read_text())
    run = _run_once(spec)
    sch = emit_bundle(run, out_dir, board, with_pro=False)
    return sch, spec, {}


# ---------------------------------------------------------------- measurement

def measure(sch: Path, spec: dict) -> dict:
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.boundary_score import _trim_pin_text_overhang
    from kicad_mcp.authoring.sch.obstacle_pool import Kind
    from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

    circuit = parse_spec(spec, strict=False)
    diag = diagnose(sch, circuit)

    # The faithful pool — SAME flags score_schematic(faithful_pin_text=True)
    # uses inside diagnose(), so obstacle uuids match the violation items.
    pool = build_pool_from_sch(sch, drop_hidden_pin_names=True,
                               model_pin_numbers=True)
    _trim_pin_text_overhang(pool)

    # ---- symbols: sym_uuid -> {ref, body bbox, pins: pi -> (num, tip)}
    syms: dict[str, dict] = {}
    for ob in pool.iter_kind(Kind.PIN_TIP):
        key = _pin_ob_key(ob.uuid)
        if key is None or ob.name.startswith("#PWR"):
            continue
        sym, pi = key
        ref = ob.name.rsplit(".", 1)[0]
        pnum = ob.name.rsplit(".", 1)[1] if "." in ob.name else str(pi)
        syms.setdefault(sym, {"ref": ref, "pins": {}})
        syms[sym]["pins"][pi] = {"num": pnum, "tip": ob.anchor}
    for sym, info in syms.items():
        body = pool.get(sym)
        info["body"] = body.bbox if body is not None and body.kind == Kind.BODY else None

    dense = {sym: info for sym, info in syms.items()
             if len(info["pins"]) >= DENSE_PIN_MIN and info["body"] is not None}
    # side lookup for EVERY bodied symbol (attribution must reconcile the whole
    # board, not just the table rows)
    all_sided = {sym: info for sym, info in syms.items()
                 if info["body"] is not None}

    # ---- side classification (sch world coords: +y is DOWN; 'T' = min-y edge)
    def side_of(tip, bbox):
        x0, y0, x1, y1 = bbox
        tx, ty = tip
        if tx <= x0 + 1e-6:
            return "L"
        if tx >= x1 - 1e-6:
            return "R"
        return "T" if ty <= (y0 + y1) / 2.0 else "B"

    pin_side: dict[tuple[str, int], str] = {}
    for sym, info in all_sided.items():
        for pi, p in info["pins"].items():
            pin_side[(sym, pi)] = side_of(p["tip"], info["body"])

    # ---- labels & power symbols -> nearest aligned dense-IC pin, outward only
    LABEL_KINDS = (Kind.LABEL, Kind.GLOBAL_LABEL, Kind.HIER_LABEL)
    OUT = {"L": (-1, 0), "R": (1, 0), "T": (0, -1), "B": (0, 1)}

    def assign(ob):
        best = None
        lx, ly = ob.anchor
        for sym, info in dense.items():
            for pi, p in info["pins"].items():
                side = pin_side[(sym, pi)]
                tx, ty = p["tip"]
                ox, oy = OUT[side]
                if side in ("L", "R"):
                    perp, along = abs(ly - ty), (lx - tx) * ox
                else:
                    perp, along = abs(lx - tx), (ly - ty) * oy
                if perp <= PERP_ALIGN_MM and -0.01 <= along <= OUTWARD_MAX_MM:
                    cost = (perp, along)
                    if best is None or cost < best[0]:
                        best = (cost, sym, pi, side)
        return best

    side_labels: dict[tuple[str, str], list] = {}   # (sym, side) -> [label ob]
    side_glyphs: dict[tuple[str, str], int] = {}    # power glyphs riding the side
    assigned_uuids: set[str] = set()
    for ob in pool.iter_obstacles():
        if ob.kind in LABEL_KINDS:
            hit = assign(ob)
            if hit:
                _, sym, pi, side = hit
                side_labels.setdefault((sym, side), []).append(ob)
                assigned_uuids.add(ob.uuid)
        elif ob.kind == Kind.POWER_SYMBOL:
            hit = assign(ob)
            if hit:
                _, sym, pi, side = hit
                side_glyphs[(sym, hit[3])] = side_glyphs.get((sym, hit[3]), 0) + 1
                assigned_uuids.add(ob.uuid)

    # ---- per-side geometry + outward-room scan
    sides_out: list[dict] = []
    for sym, info in dense.items():
        for side in "LRTB":
            pins = [(pi, p) for pi, p in info["pins"].items()
                    if pin_side[(sym, pi)] == side]
            if not pins:
                continue
            tips = [p["tip"] for _, p in pins]
            axis = 1 if side in ("L", "R") else 0      # coord that varies along the side
            lat = 1 - axis
            coords = sorted(t[axis] for t in tips)
            span = coords[-1] - coords[0] if len(coords) > 1 else 0.0
            diffs = [b - a for a, b in zip(coords, coords[1:]) if b - a > 1e-3]
            pitch = statistics.median(diffs) if diffs else 0.0
            col = statistics.median(t[lat] for t in tips)
            outward = OUT[side][lat]                    # -1 or +1 along lat axis
            band = (coords[0] - BAND_PAD_MM, coords[-1] + BAND_PAD_MM)
            labels = side_labels.get((sym, side), [])

            # room: nearest non-exempt obstacle in the outward direction, split
            # into PLACER-owned occupancy (companion bodies + their ref/value
            # annotations + wire corridors — what a gutter constraint in
            # solve_layout could push out) and label-side FURNITURE (foreign
            # labels / power glyphs / subsystem titles — what an outward-lane
            # repack would reorganize).
            room_p, blk_p = ROOM_CAP_MM, None
            room_f, blk_f = ROOM_CAP_MM, None
            pin_rows = [t[axis] for t in tips]
            for ob in pool.iter_obstacles():
                if ob.uuid.startswith(sym) or ob.uuid in assigned_uuids:
                    continue
                if ob.kind in (Kind.PIN_TIP, Kind.PIN_STUB):
                    # pin points/lines are subsumed by their part's body/text zones
                    continue
                if ob.kind == Kind.SUBSYSTEM_REGION:
                    # the cluster boundary rectangle ENCLOSES the IC + its labels;
                    # it always straddles the pin column and is not lane occupancy
                    continue
                bb = ob.bbox
                lo_a, hi_a = (bb[axis], bb[axis + 2])
                if hi_a < band[0] or lo_a > band[1]:
                    continue
                lo_l, hi_l = (bb[lat], bb[lat + 2])
                if ob.kind == Kind.WIRE_SEGMENT:
                    thick = (hi_a - lo_a)
                    if thick <= STUB_WIRE_THICK_MM and any(
                            abs(((lo_a + hi_a) / 2.0) - r) <= BAND_PAD_MM
                            for r in pin_rows):
                        continue        # a label stub wire riding a pin row
                if outward > 0:
                    d = lo_l - col
                else:
                    d = col - hi_l
                if hi_l >= col >= lo_l:
                    d = 0.0
                if d < -0.01:
                    continue            # entirely inboard of the pin column
                d = max(d, 0.0)
                placer_owned = (
                    ob.kind in (Kind.BODY, Kind.PIN_TEXT, Kind.WIRE_SEGMENT)
                    or (ob.kind == Kind.FREE_TEXT and "/prop/" in ob.uuid))
                if placer_owned:
                    if d < room_p:
                        room_p, blk_p = d, f"{ob.kind.value}:{ob.name}"
                elif d < room_f:
                    room_f, blk_f = d, f"{ob.kind.value}:{ob.name}"

            # wrong-direction labels: text mass extends INWARD of the anchor
            # (plain labels are always justify=left => +X; on an L side that
            # renders across the pin zone/body regardless of available room —
            # the sonde_u J2 eyeball case). Counted via bbox-center vs anchor.
            inward = 0
            for ob in labels:
                cx = ((ob.bbox[0] + ob.bbox[2]) / 2.0,
                      (ob.bbox[1] + ob.bbox[3]) / 2.0)[lat]
                if (cx - ob.anchor[lat]) * outward < 0:
                    inward += 1
            widths = [ob.bbox[2] - ob.bbox[0] for ob in labels]
            heights = [ob.bbox[3] - ob.bbox[1] for ob in labels]
            lat_demand = (max(widths) if side in ("L", "R") else max(heights)) if labels else 0.0
            sum_lat = (sum(widths) if side in ("L", "R") else sum(heights)) if labels else 0.0
            axis_demand = (sum(heights) if side in ("L", "R") else sum(widths)) if labels else 0.0
            axis_room = span + (pitch if pitch else 2.54)
            sides_out.append({
                "ref": info["ref"], "sym": sym, "side": side,
                "pins": len(pins), "labels": len(labels),
                "labels_inward": inward,
                "power_glyphs": side_glyphs.get((sym, side), 0),
                "pitch_mm": round(pitch, 3), "span_mm": round(span, 2),
                "room_placer_mm": round(room_p, 2), "blocker_placer": blk_p,
                "room_furniture_mm": round(room_f, 2), "blocker_furniture": blk_f,
                "lane_width_needed_mm": round(lat_demand, 2),
                "sum_label_width_mm": round(sum_lat, 2),
                "axis_demand_mm": round(axis_demand, 2),
                "axis_room_mm": round(axis_room, 2),
                "lat_overcommit": round(lat_demand / room_p, 2) if room_p > 0 else float("inf"),
                "axis_overcommit": round(axis_demand / axis_room, 2) if axis_room > 0 else 0.0,
                "lopt_count": 0, "lopt_area_mm2": 0.0,
            })

    # ---- attribute the diagnose() label_over_pin_text ground truth to sides
    by_key = {(s["sym"], s["side"]): s for s in sides_out}
    lopt_other = {"count": 0, "area": 0.0, "items": []}
    lopt_by_ref: dict[str, dict[str, int]] = {}   # ref -> side -> count (ALL parts)
    kind_totals: dict[str, int] = {}
    for v in diag["violations"]:
        kind_totals[v["kind"]] = kind_totals.get(v["kind"], 0) + 1
        if v["kind"] != "label_over_pin_text":
            continue
        hit = None
        placed = False
        for it in v["items"]:
            key = _pin_ob_key(it)
            if key and key[0] in syms:
                side = pin_side.get((key[0], key[1]), "?")
                ref = syms[key[0]]["ref"]
                lopt_by_ref.setdefault(ref, {}).setdefault(side, 0)
                lopt_by_ref[ref][side] += 1
                placed = True
                hit = by_key.get((key[0], side))
                break
        if hit is not None:
            hit["lopt_count"] += 1
            hit["lopt_area_mm2"] = round(hit["lopt_area_mm2"] + v["overlap_area_mm2"], 3)
        elif not placed:
            lopt_other["count"] += 1
            lopt_other["area"] = round(lopt_other["area"] + v["overlap_area_mm2"], 3)
            lopt_other["items"].append(v["items"])

    return {
        "lex": diag["lex"],
        "kind_totals": dict(sorted(kind_totals.items(), key=lambda kv: -kv[1])),
        "dense_ics": [{"ref": i["ref"], "sym": s, "pins": len(i["pins"])}
                      for s, i in dense.items()],
        "sides": sorted(sides_out, key=lambda s: (s["ref"], "LRTB".index(s["side"]))),
        "label_over_pin_text_by_ref": lopt_by_ref,
        "label_over_pin_text_unattributed": lopt_other,
    }


# ---------------------------------------------------------------- driver

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("tuning", nargs="*", help="hand_authored_references fixtures")
    ap.add_argument("--held-out", nargs="*", default=[], help="held_out boards")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--reuse", action="store_true",
                    help="skip the build when <out>/<board>.kicad_sch already "
                         "exists (measure-only re-run on a saved emit)")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    results = {}
    for name, flow in ([(f, "tuning") for f in args.tuning] +
                       [(b, "held_out") for b in args.held_out]):
        t0 = time.time()
        print(f"== {name} ({flow}) ...", flush=True)
        try:
            prebuilt = args.out / f"{name}.kicad_sch"
            if args.reuse and prebuilt.exists():
                sch, combo = prebuilt, {}
                if flow == "tuning":
                    from kicad_mcp.authoring.sch_gd.verification import golden as gh
                    spec = gh.load_spec(name)
                    cp = gh._combo_path(name)
                    combo = json.loads(cp.read_text())["combo"] if cp.exists() else {}
                else:
                    spec = json.loads((REPO_KMCP / "tests/datasets/held_out" /
                                       name / "spec.json").read_text())
            else:
                sch, spec, combo = (build_tuning(name, args.out) if flow == "tuning"
                                    else build_held_out(name, args.out))
            m = measure(sch, spec)
            m.update(board=name, flow=flow, combo=combo,
                     seconds=round(time.time() - t0, 1))
            results[name] = m
            print(f"   lex={m['lex']} dense={[(d['ref'], d['pins']) for d in m['dense_ics']]}"
                  f" {m['seconds']}s", flush=True)
        except Exception as e:
            results[name] = {"board": name, "flow": flow, "error":
                             f"{type(e).__name__}: {e}",
                             "seconds": round(time.time() - t0, 1)}
            traceback.print_exc()
        (args.out / f"{name}.density.json").write_text(
            json.dumps(results[name], indent=1) + "\n")

    # markdown table
    hdr = ("| board | IC | side | pins | labels(inward) | glyphs | pitch | span "
           "| room_placer | blk_placer | room_furn | blk_furn | lane_w "
           "| axis_dem/room | lat_oc | ax_oc | LoPT n | LoPT mm2 |")
    print("\n" + hdr + "\n" + "|---" * 18 + "|")
    for name, m in results.items():
        if "error" in m:
            print(f"| {name} | BUILD FAILED: {m['error']} |" + " |" * 16)
            continue
        for s in m["sides"]:
            print(f"| {name} | {s['ref']} | {s['side']} | {s['pins']} "
                  f"| {s['labels']}({s['labels_inward']}) "
                  f"| {s['power_glyphs']} | {s['pitch_mm']} | {s['span_mm']} "
                  f"| {s['room_placer_mm']} | {s['blocker_placer'] or '-'} "
                  f"| {s['room_furniture_mm']} | {s['blocker_furniture'] or '-'} "
                  f"| {s['lane_width_needed_mm']} "
                  f"| {s['axis_demand_mm']}/{s['axis_room_mm']} | {s['lat_overcommit']} "
                  f"| {s['axis_overcommit']} | {s['lopt_count']} | {s['lopt_area_mm2']} |")
    (args.out / "ALL.density.json").write_text(json.dumps(results, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
