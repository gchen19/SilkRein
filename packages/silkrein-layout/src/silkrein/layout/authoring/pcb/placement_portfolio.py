"""A real placement portfolio, replacing the dead ``refine_seed`` axis (SR-1453).

Every placement-selection study in this repo (SR-297, SR-308, SR-1012, SR-1154) sampled
"candidates" along ``refine_seed``. Measured (SR-1453, 2026-09-06, four fast
golds × seeds 0–2): **the seed never produced a second placement.** Three
mechanisms, all inert: ``lmr33630`` — every part recipe-anchored, the move set
is empty; ``tps25810`` / ``max38641`` — moves accepted, every seed converges to
the same pose; ``tps61235`` — eleven movable parts, zero accepted moves. So a
selector fed by seeds was choosing among one point per config.

Upstream KiCadRoutingTools exists in the same place ("the quench is
deterministic by design, so re-running it never produces a different
placement") and answers it with ``place_portfolio.py``: seeded LEGAL
perturbations of the input, deduplicated, pruned to a diverse slate,
probe-routed at the top. This is that design against our emitted boards:

1. **candidate 0 is the input** — "keep what I have" is a first-class outcome
   and the identity anchor;
2. **moves** on the movable parts (not ICs by pad count, not locked): jitter
   within a cap on the placement grid, a 90° turn of a two-pad part, and a
   same-footprint swap; ``seed`` makes the slate reproducible;
3. **legality is KiCad's** — each candidate is DRC'd in place (unrouted) and
   kept only if it adds no ERROR the input did not carry;
4. **dedupe by pose hash, prune by farthest-point** to ``k`` so the slate
   spans pose space instead of clustering around one basin;
5. **the recipe grade is a floor, not a term** — a candidate whose
   ``placement_mean`` drops below the input's minus ``grade_tolerance`` is out
   (the SR-1452 gate, applied before any routing is paid for);
6. **the production router ranks** what survives: KRT (``--escalation board``,
   refilled, DRC in place — the SR-1450 backend) gives each candidate its M5 key
   ``(unconnected, DRC errors, vias, track mm)``, 5–35 s each.

The result names every candidate — its moves, grade, key and why it was
dropped — so "was there anything to choose from" is a number
(``unique_poses``, ``router_separated``) rather than a memory. That is the
issue's step 3: whether selection is worth its cost is decided by that
number, per board.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from silkrein.core.cli import KiCadCli
from silkrein.core.run_report import (
    NoReportError,
    no_report_reason,
    read_report,
    require_report,
)
from silkrein.route.autorouter.routability import KiCadRoutingToolsBackend

from .quench_board import write_poses
from .route_feedback import _outline_from_text

_FP_RE = re.compile(r'\(footprint "([^"]*)"(.*?)\n\t\)\n', re.DOTALL)
_REF_RE = re.compile(r'\(property "Reference" "([^"]+)"')
_AT_RE = re.compile(r'\n\t\t\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)')
LEGALITY_KINDS = ("courtyards_overlap", "clearance", "shorting_items", "hole_clearance",
                  "hole_to_hole", "copper_edge_clearance", "items_not_allowed")


@dataclass
class Candidate:
    idx: int
    tag: str                      # "input" | "jitter:<n>" | "rotate:<ref>" | "swap:<a>,<b>"
    pcb: str
    pose_hash: str
    moves: dict[str, dict] = field(default_factory=dict)
    legal: bool | None = None
    legality: dict = field(default_factory=dict)
    placement_mean: float | None = None
    dropped: str | None = None    # why it left the slate, if it did
    m5_key: list | None = None
    probe: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


@dataclass
class PortfolioResult:
    ok: bool
    reason: str | None = None
    input_pcb: str | None = None
    candidates: list[Candidate] = field(default_factory=list)
    unique_poses: int = 0
    slate: list[int] = field(default_factory=list)          # candidate idx, ranked
    router_separated: int = 0                               # distinct M5 keys on the slate
    best: int | None = None
    movable: list[str] = field(default_factory=list)
    locked: list[str] = field(default_factory=list)
    generated: int = 0
    legal: int = 0
    secs: float = 0.0

    def to_dict(self) -> dict:
        d = {k: getattr(self, k) for k in self.__dataclass_fields__ if k != "candidates"}
        d["candidates"] = [c.to_dict() for c in self.candidates]
        return d


# --------------------------------------------------------------------------
# board readers / writers (text-level: the emitted board is the truth)
# --------------------------------------------------------------------------

def read_footprints(text: str) -> dict[str, dict]:
    """``ref -> {footprint, x, y, rot, pads}`` for every footprint on the board."""
    out: dict[str, dict] = {}
    for m in _FP_RE.finditer(text):
        blk = m.group(2)
        ref = _REF_RE.search(blk)
        at = _AT_RE.search(blk)
        if not (ref and at):
            continue
        out[ref.group(1)] = {
            "footprint": m.group(1), "x": float(at.group(1)), "y": float(at.group(2)),
            "rot": float(at.group(3)) if at.group(3) else 0.0,
            "pads": len(re.findall(r'\n\t\t\(pad "', blk)),
        }
    return out


def pose_hash(fps: dict[str, dict]) -> str:
    poses = {r: (round(f["x"], 4), round(f["y"], 4), round(f["rot"] % 360, 2))
             for r, f in fps.items()}
    return hashlib.sha256(json.dumps(poses, sort_keys=True).encode()).hexdigest()[:12]


def pose_distance(a: dict[str, dict], b: dict[str, dict]) -> float:
    """Σ over parts of |Δx| + |Δy| + (1 mm per 90° of rotation)."""
    d = 0.0
    for r, fa in a.items():
        fb = b.get(r)
        if fb is None:
            continue
        d += abs(fa["x"] - fb["x"]) + abs(fa["y"] - fb["y"])
        d += (abs(((fa["rot"] - fb["rot"]) + 180) % 360 - 180) / 90.0)
    return round(d, 4)


def _snap(v: float, grid: float) -> float:
    return round(round(v / grid) * grid, 4)


# --------------------------------------------------------------------------
# moves
# --------------------------------------------------------------------------

def movable_refs(fps: dict[str, dict], *, lock_min_pads: int,
                 lock_refs) -> tuple[list[str], list[str]]:
    named = set(lock_refs or ())
    locked = sorted(r for r, f in fps.items() if f["pads"] >= lock_min_pads or r in named)
    movable = sorted(r for r in fps if r not in set(locked))
    return movable, locked


def propose(fps: dict[str, dict], movable: list[str], rng: random.Random, *,
            jitter_cap_mm: float, grid: float, outline) -> tuple[str, dict[str, dict]]:
    """One perturbation of ``fps``: ``(tag, {ref: {x, y, rot}})`` for the parts
    it moves. Families are drawn with equal weight; a family with no eligible
    part falls through to jitter."""
    families = ["jitter", "rotate", "swap"]
    fam = rng.choice(families)
    two_pad = [r for r in movable if fps[r]["pads"] == 2]
    by_fp: dict[str, list[str]] = {}
    for r in movable:
        by_fp.setdefault(fps[r]["footprint"], []).append(r)
    swappable = [g for g in by_fp.values() if len(g) >= 2]
    if fam == "rotate" and two_pad:
        r = rng.choice(two_pad)
        turn = rng.choice((90.0, -90.0, 180.0))
        pose = {"x": fps[r]["x"], "y": fps[r]["y"], "rot": (fps[r]["rot"] + turn) % 360}
        return f"rotate:{r}", {r: pose}
    if fam == "swap" and swappable:
        a, b = rng.sample(rng.choice(swappable), 2)
        return f"swap:{a},{b}", {a: {"x": fps[b]["x"], "y": fps[b]["y"], "rot": fps[b]["rot"]},
                                 b: {"x": fps[a]["x"], "y": fps[a]["y"], "rot": fps[a]["rot"]}}
    # jitter: every movable part, an independent offset within the cap
    x0, y0, x1, y1 = outline
    moves: dict[str, dict] = {}
    for r in movable:
        dx = _snap(rng.uniform(-jitter_cap_mm, jitter_cap_mm), grid)
        dy = _snap(rng.uniform(-jitter_cap_mm, jitter_cap_mm), grid)
        if dx == 0 and dy == 0:
            continue
        nx = min(max(fps[r]["x"] + dx, x0), x1)
        ny = min(max(fps[r]["y"] + dy, y0), y1)
        moves[r] = {"x": round(nx, 4), "y": round(ny, 4), "rot": fps[r]["rot"]}
    return "jitter", moves


def apply_moves(text: str, moves: dict[str, dict]) -> str:
    """The board with each part of ``moves`` at its new pose, its pads and texts turned
    with it (#1028)."""
    return write_poses(text, {r: (m["x"], m["y"], m["rot"]) for r, m in moves.items()})


# --------------------------------------------------------------------------
# gates
# --------------------------------------------------------------------------

def _drc_kinds(cli: KiCadCli, pcb: Path, rules_from: Path) -> dict[str, int]:
    rep = require_report(cli.drc(pcb, report_path=pcb.with_suffix(".legal.drc.json"),
                                 schematic_parity=False, rules_from=rules_from))
    kinds: dict[str, int] = {}
    for v in rep.get("violations", []):
        if v.get("severity") == "error":
            kinds[str(v.get("type"))] = kinds.get(str(v.get("type")), 0) + 1
    return kinds


def legality(cli: KiCadCli, pcb: Path, rules_from: Path,
             baseline: dict[str, int]) -> tuple[bool, dict]:
    """Legal iff no legality-class ERROR exceeds the input's own count. A board
    kicad-cli gave no DRC report for was not graded, so it is not legal."""
    try:
        kinds = _drc_kinds(cli, pcb, rules_from)
    except NoReportError as exc:
        return False, {"kinds": {}, "added": {"drc_did_not_run": 1}, "reason": str(exc)}
    added = {k: kinds.get(k, 0) - baseline.get(k, 0) for k in LEGALITY_KINDS
             if kinds.get(k, 0) > baseline.get(k, 0)}
    return (not added), {"kinds": kinds, "added": added}


def grade(pcb: Path, spec: dict, recipe: Any) -> float | None:
    from ..recipes.considerations_report import grade_considerations as grade_layout_considerations
    g = grade_layout_considerations(str(pcb), spec, recipe)
    means = [x.get("placement_mean") for x in (g.get("grades") or [])
             if isinstance(x.get("placement_mean"), (int, float))]
    return min(means) if means else None


def probe_route(krt: KiCadRoutingToolsBackend, cli: KiCadCli, pcb: Path, rules_from: Path,
                *, route_nets, timeout_s: float) -> dict:
    """KRT routes a copy; DRC in place after the backend's refill. The M5 key
    ``[unconnected, errors, vias, track_mm]`` plus the census."""
    routed = pcb.with_name(pcb.stem + ".routed.kicad_pcb")
    br = krt.route_pcb(pcb, routed, nets=route_nets,
                       options={"grid_step": 0.05, "max_ripup": 8}, timeout_s=timeout_s)
    if not br.ok:
        return {"ok": False, "reason": br.reason}
    res = cli.drc(routed, report_path=routed.with_suffix(".drc.json"),
                  schematic_parity=False, rules_from=rules_from)
    rep = read_report(res)
    if rep is None:
        return {"ok": False, "reason": no_report_reason(res)}
    unc = len(rep.get("unconnected_items", []) or [])
    errs = sum(1 for v in rep.get("violations", []) if v.get("severity") == "error")
    txt = routed.read_text(errors="replace")
    vias = len(re.findall(r"\(via\s", txt))
    seg = re.compile(r"\(segment\s*\(start (-?[\d.]+) (-?[\d.]+)\)"
                     r"\s*\(end (-?[\d.]+) (-?[\d.]+)\)")
    track = round(sum(math.hypot(float(m.group(3)) - float(m.group(1)),
                                 float(m.group(4)) - float(m.group(2)))
                      for m in seg.finditer(txt)), 2)
    failed = list((br.stats or {}).get("failed_single") or [])
    return {"ok": True, "unconnected": unc, "drc_errors": errs, "vias": vias,
            "track_mm": track, "m5_key": [unc, errs, vias, track], "krt_failed": failed}


# --------------------------------------------------------------------------
# the portfolio
# --------------------------------------------------------------------------

def _farthest_point(cands: list[Candidate], fps_of: dict[int, dict], k: int) -> list[Candidate]:
    """Candidate 0 first, then repeatedly the one farthest (in pose distance)
    from everything already chosen — the slate spans pose space."""
    if len(cands) <= k:
        return cands
    chosen = [cands[0]]
    rest = cands[1:]
    while rest and len(chosen) < k:
        best = max(rest, key=lambda c: min(pose_distance(fps_of[c.idx], fps_of[s.idx])
                                           for s in chosen))
        chosen.append(best)
        rest.remove(best)
    return chosen


def build_portfolio(
    pcb: Path | str,
    spec: dict,
    recipe: Any,
    *,
    k: int = 8,
    seed: int = 0,
    oversample: int = 3,
    jitter_cap_mm: float = 1.0,
    grid_mm: float = 0.1,
    lock_min_pads: int = 12,
    lock_refs: list[str] | None = None,
    grade_tolerance: float = 0.02,
    probe: bool = True,
    route_nets: list[str] | None = None,
    probe_timeout_s: float = 300.0,
    krt_backend: KiCadRoutingToolsBackend | None = None,
    cli: KiCadCli | None = None,
    work_dir: Path | str | None = None,
) -> PortfolioResult:
    """K diverse, legal, grade-preserving candidates of ``pcb``'s placement,
    probe-routed and ranked. Same ``seed`` + same input ⇒ the same slate."""
    import time
    t0 = time.time()
    pcb = Path(pcb).resolve()
    cli = cli or KiCadCli()
    work = Path(work_dir) if work_dir else pcb.parent / f".{pcb.stem}.portfolio"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    text = pcb.read_text(errors="replace")
    fps0 = read_footprints(text)
    if not fps0:
        return PortfolioResult(ok=False, reason="no footprints on the board", input_pcb=str(pcb))
    movable, locked = movable_refs(fps0, lock_min_pads=lock_min_pads, lock_refs=lock_refs)
    positions = {r: (f["x"], f["y"]) for r, f in fps0.items()}
    outline = _outline_from_text(text, positions)
    try:
        baseline_kinds = _drc_kinds(cli, pcb, pcb)
    except NoReportError as exc:
        return PortfolioResult(ok=False, reason=str(exc), input_pcb=str(pcb))
    base_mean = grade(pcb, spec, recipe)

    def _stage(idx: int, txt: str) -> Path:
        p = work / f"cand_{idx:02d}.kicad_pcb"
        p.write_text(txt)
        for ext in (".kicad_pro", ".kicad_dru"):
            s = pcb.with_suffix(ext)
            if s.exists():
                shutil.copy(s, p.with_suffix(ext))
        return p

    c0 = Candidate(idx=0, tag="input", pcb=str(_stage(0, text)), pose_hash=pose_hash(fps0),
                   legal=True, legality={"kinds": baseline_kinds, "added": {}},
                   placement_mean=base_mean)
    gen = _Generation(cands=[c0], fps_of={0: fps0}, seen={c0.pose_hash: 0})
    rng = random.Random(seed)
    for i in range(1, oversample * k + 1):
        if not movable:
            break
        tag, moves = propose(fps0, movable, rng, jitter_cap_mm=jitter_cap_mm,
                             grid=grid_mm, outline=outline)
        if moves:
            _consider(gen, i, tag, moves, text=text, stage=_stage, cli=cli, pcb=pcb,
                      baseline_kinds=baseline_kinds, spec=spec, recipe=recipe,
                      base_mean=base_mean, grade_tolerance=grade_tolerance)
    keep = [c for c in gen.cands if c.legal and not c.dropped]
    slate = _farthest_point(keep, gen.fps_of, k)
    for c in keep:
        if c not in slate:
            c.dropped = "pruned: slate full (farthest-point)"
    res = PortfolioResult(ok=True, input_pcb=str(pcb), candidates=gen.cands, movable=movable,
                          locked=locked, generated=gen.generated, legal=len(keep),
                          unique_poses=len(gen.seen))
    if probe:
        _rank(res, slate, pcb, krt_backend, cli, route_nets, probe_timeout_s)
    else:
        res.slate = [c.idx for c in slate]
    (work / "portfolio.json").write_text(json.dumps(res.to_dict(), indent=1, default=str))
    res.secs = round(time.time() - t0, 1)
    return res


@dataclass
class _Generation:
    cands: list[Candidate]
    fps_of: dict[int, dict]
    seen: dict[str, int]
    generated: int = 0


def _consider(gen: _Generation, i: int, tag: str, moves: dict, *, text: str, stage, cli,
              pcb: Path, baseline_kinds: dict, spec: dict, recipe: Any,
              base_mean: float | None, grade_tolerance: float) -> None:
    """One proposal through dedupe → legality → grade floor, recorded either way."""
    gen.generated += 1
    txt = apply_moves(text, moves)
    fps = read_footprints(txt)
    h = pose_hash(fps)
    if h in gen.seen:
        return
    p = stage(i, txt)
    c = Candidate(idx=i, tag=tag if tag != "jitter" else f"jitter:{i}", pcb=str(p),
                  pose_hash=h, moves=moves)
    c.legal, c.legality = legality(cli, p, pcb, baseline_kinds)
    if not c.legal:
        c.dropped = "illegal: " + ", ".join(f"{k}+{v}" for k, v in c.legality["added"].items())
        gen.cands.append(c)
        return
    gen.seen[h] = i
    c.placement_mean = grade(p, spec, recipe)
    if (base_mean is not None and c.placement_mean is not None
            and c.placement_mean < base_mean - grade_tolerance):
        c.dropped = (f"grade {c.placement_mean:.4f} < input {base_mean:.4f} "
                     f"- tolerance {grade_tolerance}")
    gen.cands.append(c)
    gen.fps_of[i] = fps


def _rank(res: PortfolioResult, slate: list[Candidate], pcb: Path, krt_backend, cli,
          route_nets, probe_timeout_s: float) -> None:
    """Probe-route the slate with the production router; rank by the M5 key."""
    krt = krt_backend or KiCadRoutingToolsBackend()
    ok, why = krt.available()
    if not ok:
        res.reason = f"probe skipped: {why}"
        res.slate = [c.idx for c in slate]
        return
    for c in slate:
        c.probe = probe_route(krt, cli, Path(c.pcb), pcb, route_nets=route_nets,
                              timeout_s=probe_timeout_s)
        c.m5_key = c.probe.get("m5_key")
    # SR-1721: rank by the fab key — an error-free candidate beats any candidate
    # with DRC errors (KRT's are mostly unmodelled hole_clearance grazes, SR-1455).
    from silkrein.route.autorouter.engines import fab_key
    ranked = sorted(slate, key=lambda c: (c.m5_key is None,
                                          fab_key(c.m5_key) if c.m5_key else (), c.idx))
    res.slate = [c.idx for c in ranked]
    res.best = ranked[0].idx if ranked and ranked[0].m5_key is not None else None
    res.router_separated = len({tuple(c.m5_key) for c in slate if c.m5_key})
