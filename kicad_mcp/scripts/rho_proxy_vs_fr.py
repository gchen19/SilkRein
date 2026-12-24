#!/usr/bin/env python3
"""SR-1012 — Spearman rho between the route-free routability PROXIES and FR truth.

The gate this lane must pass before any proxy is allowed to drive selection:

    a proxy that does not correlate with the router does not ship

(the SR-308 lesson — the KRT oracle was adopted as an arbiter, then measured
*unable* to rank the SR-297 ground-truth arms; and the Phase-16-B2 discipline that
killed the decap lever at rho~0.13.)

Two modes, cheap tier first (issue SR-1012 review note: tps59124 is ~51 min per FR
run, so the frontier-board seed sweep is multi-day — run the correlation on the
SR-1045 toys at <30 s per route, then confirm on a fast gold):

    cd kicad_mcp
    FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java \
        .venv/bin/python scripts/rho_proxy_vs_fr.py toys [--out F] [--seeds N]
    FREEROUTING_JAVA=... FANOUT=0 \
        .venv/bin/python scripts/rho_proxy_vs_fr.py board tps61235 [--seeds 6]

**The oracle is the M5 floor, not the unconnected count.** `unconnected` alone is
tie-dominated (every toy in `pcb_ledger.json` sits at floor 0 x3, FR
deterministic), so a rho against it is mostly undefined. The ranking key here is
the lexicographic ``(floor, vias, track_mm)`` — the M5 floor
(``unconnected + drc_errors``) with the ledger's two continuous tie-breakers
underneath, flattened to a rank before the correlation.

**Edge-clearance confound** (SR-1051): FR lays tracks inside the 0.5 mm
``copper_edge_clearance`` band because the DSN carries no edge clearance, which
inflates the floor with errors no placement proxy can see. Arms are routed with
``board_edge_clearance_mm=0.5`` AND the DRC violation types are recorded, so
``floor_ex_edge`` can be recomputed post hoc either way.

Emits one JSON line per arm plus a final summary line, so a run killed midway
still leaves every completed sample on disk (the instrument must survive the
failure).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
for p in (str(PKG), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from kicad_mcp.authoring.pcb import routability_oracle as ro   # noqa: E402
from kicad_mcp.authoring.pcb import toys                       # noqa: E402
from render_nogold_placements import PARTS                     # noqa: E402
from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig  # noqa: E402
from kicad_mcp.authoring.pcb.routability_oracle import density_sweep_configs  # noqa: E402

FANOUT = os.environ.get("FANOUT", "1") != "0"

# Every route-free proxy under test, plus the two incumbents it has to beat.
# ``hpwl`` is the placer's current tie-break; ``escape_deficit`` is the one term
# Phase 15 slice 1 validated (rho~-0.56); ``occupancy`` is the SR-308 arbiter whose
# "FR validation of the full loop pending" this study is.
PROXIES = {
    "hpwl": None,                                        # filled from board_score
    "escape_deficit": ro.score_placement_escape_deficit,  # incumbent (validated)
    "occupancy": ro.score_placement_escape_occupancy,     # incumbent (unvalidated)
    "rudy": ro.score_placement_rudy,                      # new (SR-1012)
    "crossings": ro.score_placement_crossings,            # new (SR-1012, NSLW-ish)
}

# Candidate-diversity axes. DENSITY is the axis that actually moves routability
# (routability_oracle.DEFAULT_DENSITY_SCALES: too tight boxes pads in, too loose
# lengthens and crosses nets) and it is the axis the shipped
# `select_placement_by_routability` already sweeps. `pack_order` is SR-1013's knob,
# in as a second, orthogonal axis.
DENSITY_SCALES = (0.5, 0.75, 1.0, 1.5, 2.0, 3.0)
PACK_ORDERS = ("height", "width")


# --------------------------------------------------------------------------
# statistics
# --------------------------------------------------------------------------

def _ranks(v):
    n = len(v)
    order = sorted(range(n), key=lambda i: v[i])
    r = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and v[order[j + 1]] == v[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            r[order[k]] = avg
        i = j + 1
    return r


def spearman(xs, ys):
    """Spearman rho with average ranks for ties. ``None`` when undefined."""
    n = len(xs)
    if n < 3:
        return None
    rx, ry = _ranks(xs), _ranks(ys)
    mx = sum(rx) / n
    my = sum(ry) / n
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    dx = sum((a - mx) ** 2 for a in rx) ** 0.5
    dy = sum((b - my) ** 2 for b in ry) ** 0.5
    if dx == 0 or dy == 0:
        return None      # a constant column has no correlation — NOT rho=0
    return num / (dx * dy)


def oracle_rank(samples, *, floor_key="floor"):
    """Flatten the lexicographic ``(floor, vias, track_mm)`` M5 oracle into one
    ascending scalar per sample, so rho has a ranking to correlate against.

    Lexicographic, not weighted: a board that fails to route is worse than any
    amount of copper on one that routes. Encoded by ranking the tuple.
    """
    keys = [(s.get(floor_key), s.get("vias"), s.get("track_mm")) for s in samples]
    order = sorted(range(len(keys)), key=lambda i: keys[i])
    out = [0.0] * len(keys)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and keys[order[j + 1]] == keys[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            out[order[k]] = avg
        i = j + 1
    return out


# --------------------------------------------------------------------------
# routing (the oracle)
# --------------------------------------------------------------------------

def route_arm(pcb: Path, *, timeout_s: float, passes: int = 25,
              edge_clearance_mm: float | None = 0.5) -> dict:
    """Route one arm and DRC it. Returns the M5 shape plus the DRC violation
    census, so ``floor`` can be recomputed with or without the SR-1051 edge band."""
    from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute
    from kicad_mcp.cli import KiCadCli
    from silkrein.core.run_report import require_report

    backend = FreeroutingJarBackend()
    ok, why = backend.available()
    if not ok:
        return {"ok": False, "reason": why}
    routed = Path(pcb).with_suffix(".routed.kicad_pcb")
    t0 = time.time()
    out = autoroute(Path(pcb), backend, options={"threads": 1, "passes": passes},
                    timeout_s=timeout_s, out_pcb=routed,
                    board_edge_clearance_mm=edge_clearance_mm)
    secs = round(time.time() - t0, 1)
    if not out.get("ok"):
        return {"ok": False, "stage": out.get("stage"),
                "reason": out.get("reason"), "secs": secs}
    cli = KiCadCli()
    rep = require_report(cli.drc(routed, report_path=routed.with_suffix(".drc.json"),
                                 schematic_parity=False, rules_from=routed))
    unc = rep.get("unconnected_items", []) or []
    errs = [v for v in rep.get("violations", []) if v.get("severity") == "error"]
    kinds: dict[str, int] = {}
    for v in errs:
        kinds[str(v.get("type"))] = kinds.get(str(v.get("type")), 0) + 1
    edge = kinds.get("copper_edge_clearance", 0)
    row = {"ok": True, "unconnected": len(unc), "drc_errors": len(errs),
           "drc_kinds": kinds,
           "floor": len(unc) + len(errs),
           "floor_ex_edge": len(unc) + len(errs) - edge,
           "secs": secs, "edge_clearance_mm": edge_clearance_mm}
    row.update(toys._count_copper(routed))
    return row


# --------------------------------------------------------------------------
# candidate generation
# --------------------------------------------------------------------------

def _placement_key(pcb: Path) -> str:
    """Hash of the poses — two arms with the same placement are the SAME
    candidate; routing both would manufacture a tie the placer never offered."""
    poses = sorted(toys.read_poses(Path(pcb)).items())
    return hashlib.sha256(json.dumps(poses, sort_keys=True).encode()).hexdigest()[:12]


def toy_arms(name: str, out_dir: Path, *, seeds: int):
    """Candidate placements for one toy: the shipped arm, each sabotage arm, a
    density x pack_order config sweep, and ``refine_seed`` variants. Deduped by
    pose hash — two arms with identical poses are one candidate, and routing both
    would manufacture a tie the placer never offered.

    The sabotage arms are the point: the toys' shipped placements are
    deterministic and mostly route to floor 0, so without a known-worse arm the
    oracle column is constant and rho is undefined by construction.

    NOTE the ``cfg:`` arms pass an EXPLICIT ``BoardPlacerConfig``, which
    build_project documents as taking the caller out of the recipe-derived
    intent/rule placer entirely — so they differ from ``default`` by more than
    the knob in their label. That is fine here and deliberate: the study
    correlates proxy(placement) against FR(placement), so any set of legal
    placements of the same netlist is valid diversity. It is NOT a pack_order
    A/B (that is SR-1013's, run through ``place_board`` directly).
    """
    t = toys.TOYS[name]
    seen: dict[str, str] = {}
    arms = []

    def add(label, build):
        try:
            b = build()
        except Exception as exc:                       # keep the sweep alive
            arms.append({"arm": label, "build_error": f"{type(exc).__name__}: {exc}"})
            return
        key = _placement_key(b.pcb)
        if key in seen:
            return                                     # duplicate placement
        seen[key] = label
        arms.append({"arm": label, "build": b, "pose_key": key})

    add("default", lambda: toys.build_toy(name, out_dir / "default"))
    for bad in sorted(t.bad_arms or {}):
        add(f"bad:{bad}", lambda bad=bad: toys.build_toy(name, out_dir / bad, arm=bad))
    if t.placed:
        for po in PACK_ORDERS:
            for label, cfg in density_sweep_configs(
                    DENSITY_SCALES, base=BoardPlacerConfig(pack_order=po)):
                add(f"cfg:{po}{label}", lambda cfg=cfg: toys.build_toy(
                    name, out_dir / f"cfg_{po}{label}", build_kw={"placer": cfg}))
        for s in range(seeds):
            add(f"seed:{s}", lambda s=s: toys.build_toy(
                name, out_dir / f"seed_{s}", build_kw={"refine_seed": s}))
    return arms


# --------------------------------------------------------------------------
# the sweep
# --------------------------------------------------------------------------

def score_arm(b, *, route_nets=None) -> dict:
    row = {}
    for key, fn in PROXIES.items():
        if fn is None:
            continue
        d = fn(b.pcb, route_nets=route_nets)
        row[key] = d.get("score") if d.get("ok") else None
    row["hpwl"] = toys.board_score_of(b).get("hpwl")
    return row


def summarize(board: str, samples: list[dict], emit) -> dict:
    routed = [s for s in samples if s.get("ok")]
    out = {"board": board, "n_arms": len(samples), "n_routed": len(routed)}
    if len(routed) < 3:
        out["rho"] = None
        out["why"] = f"fewer than 3 routed arms ({len(routed)})"
        emit(out)
        return out
    for okey in ("floor", "floor_ex_edge"):
        rank = oracle_rank(routed, floor_key=okey)
        out[f"oracle_{okey}"] = {
            "spread": sorted({(s.get(okey), s.get("vias"), s.get("track_mm"))
                              for s in routed}),
        }
        rho = {}
        for key in PROXIES:
            col = [s.get(key) for s in routed]
            rho[key] = None if any(v is None for v in col) else spearman(col, rank)
        out[f"rho_vs_{okey}"] = {k: (None if v is None else round(v, 3))
                                 for k, v in rho.items()}
    emit(out)
    return out


def run_toys(out_path: Path, seeds: int, only: list[str] | None) -> int:
    fh = out_path.open("a")

    def emit(obj):
        line = json.dumps(obj, default=str)
        print(line, flush=True)
        fh.write(line + "\n")
        fh.flush()

    names = only or [n for n, t in sorted(toys.TOYS.items())]
    summaries = []
    for name in names:
        t = toys.TOYS[name]
        with tempfile.TemporaryDirectory() as td:
            arms = toy_arms(name, Path(td), seeds=seeds)
            samples = []
            for a in arms:
                if "build" not in a:
                    emit({"board": name, **{k: v for k, v in a.items()}})
                    continue
                b = a["build"]
                row = {"board": name, "arm": a["arm"], "pose_key": a["pose_key"]}
                row.update(score_arm(b))
                row.update(route_arm(b.pcb, timeout_s=t.fr_timeout_s))
                emit(row)
                samples.append(row)
            summaries.append(summarize(name, samples, emit))
    emit({"study": "toys", "boards": len(summaries)})
    fh.close()
    return 0


def file_hpwl(pcb: Path, route_nets=None) -> float:
    """Node-count-weighted HPWL read straight off a placed board.

    The file-level twin of ``board_score.board_hpwl``: per net,
    ``(w + h) / max(1, nodes - 1)`` over its pad world positions. Computed from
    the board rather than the placer model so both study tiers report the SAME
    quantity — ``build_project``'s result does not carry an HPWL at all, and
    HPWL is the incumbent every other proxy here is measured against, so it
    cannot be the one column that goes missing.
    """
    nets, _bbox = ro._net_pads(pcb, route_nets)
    total = 0.0
    for pts in nets.values():
        xs = [q[0] for q in pts]
        ys = [q[1] for q in pts]
        total += ((max(xs) - min(xs)) + (max(ys) - min(ys))) / max(1, len(pts) - 1)
    return round(total, 3)


# The fast golds are NOT all catalog specs. tps61235 / tps25810 live as test
# modules whose ``_register()`` installs their land patterns before the spec can
# parse at all (without it: UnregisteredFootprintError on the IC footprint), and
# their recipe stem is not always the board name. Resolve both explicitly rather
# than guessing from PARTS, which only covers the render gallery's set.
BOARD_MODULES = {
    "tps61235": ("tps61235_2layer", "test_tps61235_2layer"),
    "tps25810": ("tps25810", "test_tps25810_genuine"),
    "max38641": ("max38641", "max38641_build"),
    "lmr33630": ("lmr33630", None),
}


def _resolve_board(name: str):
    """``(recipe stem, build module or None)`` for a study board."""
    if name in BOARD_MODULES:
        return BOARD_MODULES[name]
    module = next((m for n, _s, m, *_ in PARTS if n == name), None)
    return name, module


def run_board(name: str, out_path: Path, seeds: int) -> int:
    """The fast-gold seed sweep — the confirmation tier.

    Routes through ``placement_suite.m5_routability``: the standard recipe flow
    (pin/SW escapes + return vias -> Freerouting -> local power-island pours ->
    refill -> DRC) that the placement suite already treats as routability truth,
    so a rho here is against the same oracle the suite gates on. The fast golds
    (tps61235, tps25810, max38641, lmr33630) route in well under a minute; the
    frontier boards (tps59124 ~51 min/run) are deliberately NOT in this tier.
    """
    from render_nogold_placements import _load
    from render_nogold_wiring import _route_plan

    from kicad_mcp.authoring import build_project
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.recipes.placement_suite import m5_routability

    fh = out_path.open("a")

    def emit(obj):
        line = json.dumps(obj, default=str)
        print(line, flush=True)
        fh.write(line + "\n")
        fh.flush()

    stem, module = _resolve_board(name)
    spec, recipe, bound, lib = _load(name, stem, module)
    rec = json.loads((PKG / "../packages/silkrein-layout/src/silkrein/layout/authoring/recipes/library"
                      / f"{stem}.json").read_text())
    rspec, build_kw, _strip = _route_plan(spec, rec)
    route_nets = build_kw.get("route_nets")
    circuit = parse_spec(rspec, strict=True)

    # Same density x pack_order diversity as the toys, plus the plain seed axis.
    cand = [("default", None)]
    for po in PACK_ORDERS:
        for label, cfg in density_sweep_configs(
                DENSITY_SCALES, base=BoardPlacerConfig(pack_order=po)):
            cand.append((f"cfg:{po}{label}", cfg))
    for sd in range(seeds):
        cand.append((f"seed:{sd}", None))

    samples = []
    seen: dict[str, str] = {}
    for arm, cfg in cand:
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            kw = dict(build_kw)
            if cfg is not None:
                kw["placer"] = cfg
            elif arm.startswith("seed:"):
                kw["refine_seed"] = int(arm.split(":", 1)[1])
            row = {"board": name, "arm": arm}
            try:
                res = build_project(rspec, td / name, project_name=name,
                                    place_board=True, layout_recipes=[rec],
                                    extra_lib_symbols=lib,
                                    signal_taxonomy=True, **kw)
            except Exception as exc:
                row["build_error"] = f"{type(exc).__name__}: {exc}"
                emit(row)
                continue
            placed = Path(res["files"]["pcb"])
            key = _placement_key(placed)
            row["pose_key"] = key
            if key in seen:
                row["duplicate_of"] = seen[key]
                emit(row)
                continue
            seen[key] = arm
            for pkey, fn in PROXIES.items():
                if fn is None:
                    continue
                d = fn(placed, route_nets=route_nets)
                row[pkey] = d.get("score") if d.get("ok") else None
            row["hpwl"] = file_hpwl(placed, route_nets)
            routed = td / f"{name}.routed.kicad_pcb"
            t0 = time.time()
            floor, detail = m5_routability(placed, bound, circuit, recipe,
                                           out_pcb=routed, timeout_s=900)
            row["secs"] = round(time.time() - t0, 1)
            if floor is None:
                row.update({"ok": False, "reason": detail.get("reason")})
                emit(row)
                continue
            kinds = _drc_kinds(routed.with_suffix(".drc.json"))
            row.update({"ok": True, "floor": floor,
                        "unconnected": detail.get("unconnected"),
                        "drc_errors": detail.get("drc_errors"),
                        "drc_kinds": kinds,
                        "floor_ex_edge": floor - kinds.get("copper_edge_clearance", 0)})
            row.update(toys._count_copper(routed))
            emit(row)
            samples.append(row)
    summarize(name, samples, emit)
    fh.close()
    return 0


def _drc_kinds(drc_json: Path) -> dict:
    """``{violation type: count}`` over the ERROR-severity violations, so the
    SR-1051 edge band can be subtracted from the floor after the fact."""
    try:
        rep = json.loads(Path(drc_json).read_text())
    except Exception:
        return {}
    kinds: dict[str, int] = {}
    for v in rep.get("violations", []) or []:
        if v.get("severity") != "error":
            continue
        kinds[str(v.get("type"))] = kinds.get(str(v.get("type")), 0) + 1
    return kinds


# --------------------------------------------------------------------------
# report
# --------------------------------------------------------------------------

def _pair_concordance(rows, proxy, floor_key, *, kind="any"):
    """Over every arm PAIR the oracle strictly separates, does the proxy order it
    the same way? ``(agree, disagree, tied_by_proxy)``.

    The decision-relevant statistic, and the one that survives this study's
    shape. Per-board rho is computed over 7-9 arms whose oracle column is mostly
    CONSTANT (the toys route to floor 0 by design), so it is noisy where it is
    defined at all — and rho cannot be pooled across boards, whose proxy scales
    differ by an order of magnitude. A pair is a binary trial: "shown two
    placements the router ranks differently, does the proxy pick the better
    one?" That is exactly what a selection key is asked to do, and pairs pool
    legitimately across boards.

    ``kind`` selects WHAT the oracle separated the pair by, which is the
    difference between two very different questions:

    - ``"floor"`` — the pair differs in the M5 floor itself: one arm ROUTES and
      the other does not (or trips DRC). This is the routability question SR-1012
      exists to answer.
    - ``"tiebreak"`` — same floor, separated only by vias/track length. On a
      corpus where nearly every arm routes clean this is most of the pairs, and
      it is NOT a routability question: it asks whether the proxy predicts
      WIRELENGTH, which HPWL wins by construction (Phase 15 slice 1 already
      measured HPWL at rho=+0.71 with routed length and only -0.32 with routed
      failure). Reporting the two together lets HPWL's length skill masquerade
      as routability skill.
    - ``"any"`` — both, i.e. the headline pooled number.
    """
    agree = disagree = tied = 0
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            a, b = rows[i], rows[j]
            ka = (a.get(floor_key), a.get("vias"), a.get("track_mm"))
            kb = (b.get(floor_key), b.get("vias"), b.get("track_mm"))
            if ka == kb:
                continue                      # oracle does not separate them
            same_floor = ka[0] == kb[0]
            if kind == "floor" and same_floor:
                continue
            if kind == "tiebreak" and not same_floor:
                continue
            pa, pb = a.get(proxy), b.get(proxy)
            if pa is None or pb is None:
                continue
            if pa == pb:
                tied += 1                     # proxy blind to a real difference
            elif (pa < pb) == (ka < kb):
                agree += 1
            else:
                disagree += 1
    return agree, disagree, tied


def run_report(paths: list[Path], floor_key: str = "floor",
               legal_only: bool = False) -> int:
    """``legal_only`` drops the ``bad:`` sabotage arms.

    Run it BOTH ways and read the difference, because the two answer different
    questions. A sabotage arm mostly fails by SHORTING (``shorting_items`` /
    ``solder_mask_bridge`` — pads driven on top of each other), which is not a
    congestion failure at all, so scoring a congestion proxy against it asks it
    to predict something it does not model. But the placer never OFFERS a
    sabotage arm: the selection question is whether a key can rank the placer's
    own legal candidates, whose oracle differences are pure routing. All-arms is
    the "would it avoid a bad board" number; legal-only is the "would it pick the
    better of two good ones" number, and legal-only is the one a selection key
    has to win.
    """
    rows = []
    for path in paths:
        for line in Path(path).read_text().splitlines():
            if not line.strip():
                continue
            d = json.loads(line)
            if d.get("ok") and "arm" in d:
                if legal_only and str(d["arm"]).startswith("bad:"):
                    continue
                rows.append(d)
    by_board: dict[str, list] = {}
    for r in rows:
        by_board.setdefault(r["board"], []).append(r)

    scope = "legal arms only (no sabotage)" if legal_only else "all arms"
    print(f"# rho / concordance vs oracle ({floor_key}, vias, track_mm)"
          f" — SR-1012, {scope}\n")
    names = list(PROXIES)
    print("| board | arms | oracle spread | floor-pairs | "
          + " | ".join(names) + " |")
    print("|---|---|---|---|" + "---|" * len(names))
    for board, rs in sorted(by_board.items()):
        rank = oracle_rank(rs, floor_key=floor_key)
        spread = len({(r.get(floor_key), r.get("vias"), r.get("track_mm")) for r in rs})
        # how many pairs this board contributes to the ROUTABILITY question at
        # all — a board whose every arm routes clean contributes 0, however many
        # arms it has, and that has to be visible in the table.
        fa, fd, ft = _pair_concordance(rs, names[0], floor_key, kind="floor")
        cells = []
        for n in names:
            col = [r.get(n) for r in rs]
            if any(v is None for v in col) or len(rs) < 3:
                cells.append("—")
                continue
            rho = spearman(col, rank)
            cells.append("—" if rho is None else f"{rho:+.2f}")
        print(f"| {board} | {len(rs)} | {spread} | {fa + fd + ft} | "
              + " | ".join(cells) + " |")

    for kind, title in (("any", "all oracle-separated pairs"),
                        ("floor", "pairs separated by the M5 FLOOR "
                                  "(a routing failure — the SR-1012 question)"),
                        ("tiebreak", "pairs separated only by vias/track length "
                                     "(a WIRELENGTH question, not routability)")):
        print(f"\n## Pairwise concordance — {title}\n")
        print("| proxy | agree | disagree | proxy-tied | accuracy |")
        print("|---|---|---|---|---|")
        for n in names:
            A = D = T = 0
            for rs in by_board.values():
                a, d, t = _pair_concordance(rs, n, floor_key, kind=kind)
                A += a
            D += d
            T += t
            tot = A + D
            acc = f"{A / tot:.3f}" if tot else "—"
            print(f"| {n} | {A} | {D} | {T} | {acc} |")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", choices=("toys", "board", "report"))
    ap.add_argument("name", nargs="?")
    ap.add_argument("--seeds", type=int, default=4)
    ap.add_argument("--only", action="append")
    ap.add_argument("--out", type=Path,
                    default=Path("scratchpad/rho_1012.jsonl"))
    ap.add_argument("--floor-key", default="floor",
                    choices=("floor", "floor_ex_edge"))
    ap.add_argument("--legal-only", action="store_true",
                    help="report mode: drop the bad: sabotage arms")
    ap.add_argument("--jsonl", type=Path, action="append",
                    help="report mode: a study JSONL to read (repeatable)")
    a = ap.parse_args(argv)
    if a.mode == "report":
        return run_report(a.jsonl or [a.out], a.floor_key, a.legal_only)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    if a.mode == "toys":
        return run_toys(a.out, a.seeds, a.only)
    if not a.name:
        ap.error("board mode needs a board name")
    return run_board(a.name, a.out, a.seeds)


if __name__ == "__main__":
    sys.exit(main())
