#!/usr/bin/env python3
"""SR-2778 — the per-PR layout-ruler guard for board changes (decided on SR-2543).

Board changes get no blind-judge guard yet; this is the per-PR check in the meantime. It
builds a small fixed set of boards at a BASE checkout and at a HEAD checkout, measures both
with the SR-2546 layout rulers (``experiments/authoring_ab_1792/harness/layout_rulers.py``)
and reports the delta.

usage (from the repo root of the checkout that carries this script — normally HEAD):

  layout_ruler_guard.py refs --base DIR --head DIR --out DIR
        [--stage placed|routed|both] [--boards a,b] [--base-runs 2] [--jobs 3] [--resume]
  layout_ruler_guard.py pair --base-pcb B.kicad_pcb --head-pcb H.kicad_pcb --spec S.json --out DIR
        [--stage routed] [--name NAME]
  layout_ruler_guard.py bite --out DIR [--remeasure] [--jobs 3]
  layout_ruler_guard.py report DIR            (re-prints DIR/report.md from DIR/report.json)
  layout_ruler_guard.py touches BASE HEAD     (which changed files make this a board PR;
                                               exit 0 = run the placed stage, 3 = nothing to run)

Exit status: 0 no legality regression, 1 a legality regression (or the bite test's
expectations failed), 2 no verdict (the base side did not build; or a routed board is worse
on a router-bound column while a route was cut off at its time budget — ``unresolved``).

**What fails the guard** — only the five legality columns (:data:`LEGALITY`), and only when
the head board is worse than EVERY base run (the base is built ``--base-runs`` times, 2 by
default, so each run carries its own noise measurement under its own box load):
new unconnected items and new DRC errors (KiCad's own DRC on a refilled copy, never a
router's summary), new fab-profile violations, new courtyard overlaps, new pad conflicts.
A head board that does not build, does not route, or whose legality column cannot be
measured also fails: the guard does not pass what it could not check.

**What is only reported** — every craft column (:data:`CRAFT`): SR-2546 measured that no
ruler tracks the blind panel, so a craft column is printed with base, head and delta and is
marked ``moved`` when the delta clears both the measured noise floor and the materiality
floor. It never changes the exit status.

**Two stages.** ``placed`` is ``build_project(schematic=False, place_board=True,
generate_pours=True)`` and no router: seconds per board, byte-reproducible, and the only
stage a PR lane can afford. ``routed`` adds the default ``autoroute`` (Freerouting plus the
cooperative finish) on that board: minutes per board and one Freerouting user box-wide, so
it is a manual cadence. Both sides are built by THEIR OWN checkout's code and measured by
ONE instrument (this checkout's rulers), so a ruler change cannot pass for a board change;
``instrument`` in the report says whether the base board reads the same under the base
checkout's graders.

The numbers behind the floors, the board set and the bite test:
``design/layout_ruler_guard_2778.md``. The cadence: ``.claude/skills/layout-ruler-guard``.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
REPO = PKG.parent
HARNESS = REPO / "experiments" / "authoring_ab_1792" / "harness"
SPECS = REPO / "experiments" / "authoring_ab_1792" / "specs"
PLANTED = REPO / "experiments" / "judge_planted_defects_2542"
PLANTED_ROWS = REPO / "experiments" / "authoring_ab_1792" / "judging" / "rulers_2546" / "planted_rows.json"

#: The fixed board set: the four SR-1792 circuits the rulers were back-filled on (SR-2546).
BOARDS = ("afe4ch", "rp2040_min", "rs485_node", "daq_node")
STAGES = ("placed", "routed")
#: The routed stage's per-route budget (SR-2796, measured on a quiet box). At 600 s two of the
#: four boards could not finish: rp2040_min needs ~600-800 s (Freerouting 225-320 s + the KRT
#: finish ~400-500 s) and daq_node ~1200-1300 s (Freerouting ends on its own at ~1040-1100 s).
#: At 1800 s autoroute grants Freerouting 1260 s and it stops itself at 1139 s: one daq_node
#: route of three, at load ~15, was cut there. 2400 s puts that stop near 1520 s. The budget
#: is a ceiling, so a route that finishes costs only what it takes.
ROUTE_TIMEOUT_S = 2400.0

#: The gate. column -> the stages it gates. An unrouted board is all ratsnest, so
#: ``veto.unconnected`` gates the routed stage only.
LEGALITY = {
    "veto.unconnected": ("routed",),
    "veto.drc_errors": ("placed", "routed"),
    "fab.violations": ("placed", "routed"),
    "placement.courtyard_overlaps": ("placed", "routed"),
    "placement.pad_conflicts": ("placed", "routed"),
}

#: The gated columns that move with HOW FAR a router got. When any side's route was cut off
#: at its time budget (a partial board), a worse head value on one of these is ``unresolved``,
#: not a failure: measured on SR-2778, the same code routed three times at box load 60-140 gave
#: 0 / 0 / 2 unconnected on afe4ch and 42 / 37 / 28 on rp2040_min.
ROUTER_BOUND = ("veto.unconnected", "veto.drc_errors")

#: Report only. column -> (stages, absolute floor, relative floor, lower-is-better sign).
#: A column is ``moved`` when |head - base| > max(noise floor, absolute floor, relative
#: floor x |base|). The materiality floors are CHOSEN, not fitted: 10 % or 2 counts, and
#: 0.05 on a fraction (SR-2546: ``plane.coverage`` "caught" extra_vias on changes of 0.001 to
#: 0.04, which real boards exceed for unrelated reasons).
_R, _P, _B = ("routed",), ("placed",), ("placed", "routed")
CRAFT = {
    "placement.outside_outline_errors": (_B, 0, 0.0, -1),
    "placement.pth_in_courtyard": (_B, 0, 0.0, -1),
    "placement.board_area_mm2": (_B, 0.0, 0.10, -1),
    "placement.ratsnest_crossings_per_edge": (_P, 0.5, 0.10, -1),
    "craft.power_pins_without_cap": (_B, 0, 0.0, -1),
    "craft.decaps_on_other_side": (_B, 0, 0.0, -1),
    "craft.decap_dist_mm_median": (_R, 0.5, 0.10, -1),
    "craft.decap_dist_mm_max": (_R, 0.5, 0.10, -1),
    "craft.decap_path_none": (_R, 0, 0.0, -1),
    "craft.vias": (_R, 2, 0.10, -1),
    "craft.vias_foreign_under_parts": (_R, 2, 0.10, -1),
    "craft.corners_90": (_R, 2, 0.10, -1),
    "craft.corners_acute": (_R, 0, 0.0, -1),
    "craft.off_angle_segments": (_R, 2, 0.10, -1),
    "craft.pads_not_escaped": (_R, 2, 0.10, -1),
    "craft.signal_segments_on_planes": (_R, 0, 0.0, -1),
    "craft.track_mm": (_R, 0.0, 0.10, -1),
    "plane.coverage": (_R, 0.05, 0.0, +1),
    "plane.worst_coverage": (_R, 0.05, 0.0, +1),
    "plane.crossings": (_R, 2, 0.10, -1),
    "ampacity.min_width_mm": (_R, 0.05, 0.0, +1),
    "ampacity.over_budget_nets": (_R, 0, 0.0, -1),
    "ampacity.over_budget_segments": (_R, 2, 0.10, -1),
    "fab.warnings": (_B, 0, 0.0, -1),
    "dft.must_cover_uncovered": (_R, 0, 0.0, -1),
}

#: Printed in every report (from RESULTS_LAYOUT_RULERS_2546.md and the SR-2778 bite test).
BLIND_SPOTS = (
    "No ruler measures crystal-to-MCU distance or connector-to-edge distance: a crystal "
    "moved 7 -> 15 mm or a header moved inboard changes no column here.",
    "The decoupling ruler reads the NEAREST capacitor per power pin: 0 of 3 planted decap "
    "moves on daq_node moved it (another capacitor on the rail is nearer).",
    "No craft column gates. A board that is legal and worse (jogs, vias, narrowed power, a "
    "cut ground return) passes; SR-2546 measured that no ruler tracks the blind panel.",
    "The DRC verdict is taken under each side's OWN .kicad_pro and .kicad_dru, so a change that "
    "lowers a rule's severity or drops a custom rule hides the errors it would have raised: read "
    "`rule_severities_changed` and `custom_rules_changed`.",
    "`placed` cannot see a router regression; `routed` is one default route of four small "
    "boards, not the router bench (design/router_bench/). A route that finishes reproduces "
    "itself (identical copper 3 of 3 on all four boards, quiet box, SR-2796); a route cut off "
    "at its time budget does not (2026-11-16, load 60-140: 0/0/2, 42/37/28, 0/2/0, 65/56/54 "
    "unconnected), so on a cut-off board a small routed delta is noise.",
)

#: The files beside a board that decide what its DRC reports.
RULE_FILES = (".kicad_pro", ".kicad_dru")

BUILD_KW = {"schematic": False, "place_board": True, "generate_pours": True}

#: Which changed files make a PR a board PR (``touches``). ``placed`` paths can move what
#: ``build_project`` emits, so the PR lane runs the placed stage on them; ``routed`` paths
#: only show in a routed board, which is the by-hand stage.
_A = "kicad_mcp/kicad_mcp/authoring/"
PLACED_PATHS = (_A + "pcb/", _A + "pcb_writer.py", _A + "project_builder", _A + "project_writer.py", _A + "board_spec",
                _A + "net_settings.py", _A + "netclass_fit.py", _A + "_pour_gate.py", _A + "recipe_stamps.py", _A + "recipes/",
                _A + "footprint_resolver.py", _A + "library_footprint.py",
                "kicad_mcp/scripts/layout_ruler_guard", "experiments/authoring_ab_1792/harness/layout_rulers.py",
                "experiments/authoring_ab_1792/specs/")
ROUTED_PATHS = ("kicad_mcp/kicad_mcp/autorouter/", "kicad_mcp/kicad_mcp/tools/routing.py", "references/KiCadRoutingTools",
                ".github/provision_freerouting.py")


def _legacy_path(rel: str) -> str:
    """The ``kicad_mcp/kicad_mcp/…`` path of a file moved into a ``silkrein-*``
    package (SR-3087): it keeps its path below the root, so the prefixes above
    still name it. ``.github/product_tree.py`` owns the mapping."""
    gh = str(Path(__file__).resolve().parents[2] / ".github")
    sys.path.insert(0, gh)
    try:
        import product_tree
    finally:
        sys.path.remove(gh)
    return product_tree.legacy_path(rel)


def touched(files) -> dict:
    """``{"placed": [...], "routed": [...]}`` — the changed files each stage answers for."""
    files = [f.strip() for f in files if f.strip()]
    return {"placed": [f for f in files if _legacy_path(f).startswith(PLACED_PATHS)],
            "routed": [f for f in files if _legacy_path(f).startswith(ROUTED_PATHS)]}


def _cpu() -> float:
    """CPU seconds of every finished child so far (0.0 where ``resource`` does not exist)."""
    try:
        import resource
    except ImportError:         # Windows
        return 0.0
    r = resource.getrusage(resource.RUSAGE_CHILDREN)
    return r.ru_utime + r.ru_stime


# ----------------------------------------------------------------------------- workers
def _py(tree: Path) -> str:
    venv = tree / "kicad_mcp" / ".venv" / "bin" / "python"
    return str(venv if venv.exists() else sys.executable)


def _run(tree: Path, args: list, log: Path, timeout: float) -> int:
    """This script's hidden sub-command ``args`` under ``tree``'s kicad_mcp. The script is
    always THIS file (the base checkout may predate it); only the package comes from
    ``tree``, through PYTHONPATH, which beats a venv's editable finder."""
    env = dict(os.environ, PYTHONPATH=str(tree / "kicad_mcp"), LAYOUT_GUARD_TREE=str(tree))
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "w") as fh:
        try:
            return subprocess.run([_py(tree), str(Path(__file__).resolve()), *map(str, args)], env=env,
                                  stdout=fh, stderr=subprocess.STDOUT, timeout=timeout).returncode
        except subprocess.TimeoutExpired:
            fh.write(f"\nTIMEOUT after {timeout} s\n")
            return 124


def _assert_tree():
    import kicad_mcp
    want = os.environ.get("LAYOUT_GUARD_TREE")
    got = str(Path(list(kicad_mcp.__path__)[0]).resolve())
    if want and not got.startswith(str(Path(want).resolve())):
        raise SystemExit(f"kicad_mcp imported from {got}, not from {want}")
    return got


def w_build(a):
    """(worker) spec -> DIR/<name>.kicad_pcb with this tree's ``build_project``."""
    got = _assert_tree()
    from kicad_mcp.tools import authoring
    out = Path(a.dir)
    t = time.time()
    r = authoring.build_project(json.loads(Path(a.spec).read_text(encoding="utf-8")), str(out), project_name=a.name, **BUILD_KW)
    res = {"ok": bool(r.get("ok")), "wall_s": round(time.time() - t, 1), "kicad_mcp": got,
           "reason": r.get("reason") or r.get("error"), "warnings": len(r.get("warnings") or []),
           "auto_placed": len((r.get("placement") or {}).get("auto_placed") or [])}
    (out / "build.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    return 0 if res["ok"] and (out / f"{a.name}.kicad_pcb").exists() else 1


def _pin_kicad_python():
    """``find_kicad_python`` accepts an interpreter only if ``import pcbnew`` answers in 5 s;
    on a loaded box that reads as "KiCad is not installed" and the route never starts
    (measured at load 140, SR-2778). Probe once with a patient timeout and pin the answer."""
    if os.environ.get("KICAD_BUNDLED_PYTHON"):
        return
    from kicad_mcp.autorouter import dsn
    for cand in (dsn._DEFAULT_MAC_PYTHON, *dsn._DEFAULT_LINUX_PYTHONS, shutil.which("python3") or ""):
        if cand and Path(cand).exists():
            try:
                if subprocess.run([cand, "-c", "import pcbnew"], stdin=subprocess.DEVNULL, capture_output=True, timeout=180).returncode == 0:
                    os.environ["KICAD_BUNDLED_PYTHON"] = cand
                    return
            except subprocess.TimeoutExpired:
                continue


def w_route(a):
    """(worker) SRC -> DIR/<name>.kicad_pcb with this tree's default ``autoroute``. One
    Freerouting user box-wide: takes the guard's lock, then waits on any foreign one."""
    got = _assert_tree()
    from kicad_mcp.autorouter.freerouting import freerouting_busy
    from kicad_mcp.tools import routing
    src, out = Path(a.src), Path(a.dir)
    out.mkdir(parents=True, exist_ok=True)
    dst = out / src.name
    with open(Path(tempfile.gettempdir()) / "silkroute-layout-ruler-guard-fr.lock", "w") as lock:
        try:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        except ImportError:     # Windows: no flock; the foreign-Freerouting wait below still holds
            pass
        waited = 0
        while (busy := freerouting_busy()) and waited < a.max_wait_s:
            print(f"waiting on a foreign Freerouting ({waited} s): {str(busy)[:200]}", flush=True)
            time.sleep(15)
            waited += 15
        if busy:
            res = {"ok": False, "reason": f"foreign Freerouting still running after {waited} s", "kicad_mcp": got}
        else:
            _pin_kicad_python()
            # SR-2796: Freerouting's pass-cap memo (``fr_pass_cap``) is box-wide state keyed on
            # the DSN's bytes. With it on, the first route of a board learns a cap and every
            # later route of the same board is launched capped: base 1 routed one configuration
            # and base 2 / head another (rp2040_min: 12 vs 5 unconnected on identical code),
            # and a head that moved a part never matches its base's key. Off, every side runs
            # the same configuration whatever the box routed before.
            # A base tree from before the rename reads only the old name.
            os.environ[PASS_CAP_ENV] = os.environ[OLD_PASS_CAP_ENV] = "off"
            t = time.time()
            r = routing.autoroute(str(src), out_pcb=str(dst), timeout_s=a.timeout_s)
            (out / "route_result.json").write_text(json.dumps(r, indent=1, default=str), encoding="utf-8")
            # ``ok`` here is "a routed board exists". The router's own account (its ok, its
            # counts) is recorded and never used for the verdict: KiCad's DRC decides.
            spent = _budget_spent(r)
            res = {"ok": dst.exists(), "partial": bool(r.get("partial") or r.get("timed_out") or spent),
                   "budget_spent": spent, "fr_pass_caps": os.environ[PASS_CAP_ENV],
                   "wall_s": round(time.time() - t, 1),
                   "waited_s": waited, "kicad_mcp": got, "reason": r.get("reason") or r.get("error"),
                   "engine": r.get("engine_chosen") or r.get("engine") or (r.get("backend_result") or {}).get("backend"),
                   "router_summary": {k: r.get(k) for k in ("ok", "timed_out", "partial", "unconnected_after", "drc_clean",
                                                            "not_clean_reasons", "warnings") if k in r}}
    if dst.exists():
        _copy_rules(src, dst)
    (out / "route.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    return 0 if res["ok"] else 1


def _copy_rules(src: Path, dst: Path) -> None:
    """``src``'s project and custom-rules files beside ``dst``, replacing what is there: a board
    is graded under the rules it was built with, not the ones a router left behind."""
    for ext in RULE_FILES:
        if src.with_suffix(ext).exists():
            shutil.copy(src.with_suffix(ext), dst.with_suffix(ext))
        else:
            dst.with_suffix(ext).unlink(missing_ok=True)


PASS_CAP_ENV = "SILKREIN_FR_PASS_CAPS"
OLD_PASS_CAP_ENV = "SILKROUTE_FR_PASS_CAPS"  # legacy-name


def _budget_spent(r: dict) -> bool:
    """Did the route run out of its budget in ANY stage? Since SR-2970 ``autoroute`` says so
    itself: ``budget_spent`` names the stage the budget cut (``None`` when none did). A
    result from before it (no such key) falls back to the SR-2796 reading — ``remaining_s``
    at 0 — which was how a KRT finish that ate the rest of the budget (daq_node at 600 s,
    ``krt_finish_failed``) was told apart from a finished route with ``partial: False``."""
    if "budget_spent" in r:
        return bool(r["budget_spent"])
    left = (r.get("budget") or {}).get("remaining_s")
    return isinstance(left, (int, float)) and left <= 1.0


def w_measure(a):
    """(worker) the SR-2546 rulers on one board, with this tree's graders -> OUT (json)."""
    got = _assert_tree()
    sys.path.insert(0, str(HARNESS))
    import layout_rulers as LR
    t = time.time()
    row = LR.measure(a.pcb, json.loads(Path(a.spec).read_text(encoding="utf-8")))
    out = {"columns": LR.flat(row), "row": row, "wall_s": round(time.time() - t, 1), "kicad_mcp": got,
           "errors": {k: v["error"] for k, v in row.items() if isinstance(v, dict) and "error" in v}}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    return 0


# ----------------------------------------------------------------------------- comparing
def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def compare(stage: str, bases: list, head, floors: dict | None = None, budget_bound: bool = False) -> dict:
    """One board at one stage. ``bases`` is one flat column dict per base run (a failed
    base run is ``None``), ``head`` the head's (``None`` = the head did not build / route /
    measure). ``floors`` is an optional ``{column: extra allowance}`` for this board and
    stage (``--floors FILE``, ``{"floors": {stage: {board: {column: n}}}}``); none ships.

    ``budget_bound``: a route on either side was cut off at its time budget, so a worse
    :data:`ROUTER_BOUND` column is ``unresolved`` instead of a failure.

    Returns ``{verdict: pass|fail|unresolved|no_verdict, failures: [...], unresolved: [...],
    legality: {...}, craft: {...}, noise: {...}}``. ``noise`` is the spread between the base
    runs."""
    floors = floors or {}
    ok_bases = [b for b in bases if b]
    out = {"stage": stage, "base_runs": len(bases), "budget_bound": bool(budget_bound), "failures": [], "unresolved": [],
           "notes": [], "legality": {}, "craft": {}, "noise": {}}
    if not ok_bases:
        out["verdict"] = "no_verdict"
        out["notes"].append("the base side did not produce a board: nothing to compare against")
        return out
    if len(ok_bases) < len(bases):
        out["notes"].append(f"{len(bases) - len(ok_bases)} of {len(bases)} base runs failed")
    for col in sorted(set(LEGALITY) | set(CRAFT)):
        vals = [_num(b.get(col)) for b in ok_bases]
        vals = [v for v in vals if v is not None]
        if len(vals) > 1 and max(vals) != min(vals):
            out["noise"][col] = round(max(vals) - min(vals), 4)
    if head is None:
        out["verdict"] = "fail"
        out["failures"].append({"column": "(build)", "why": "the head side produced no measurable board and the base side did"})
        return out
    for col, stages in LEGALITY.items():
        if stage not in stages:
            continue
        vals = [_num(b.get(col)) for b in ok_bases]
        vals = [v for v in vals if v is not None]
        h, floor = _num(head.get(col)), float(floors.get(col, 0))
        row = {"base": vals, "head": h, "floor": floor}
        if not vals:
            row["state"] = "unmeasured"
            out["notes"].append(f"{col} could not be measured on the base side" + ("" if h is None else f" (head {h})"))
        elif h is None:
            row["state"] = "FAIL"
            out["failures"].append({"column": col, "base": vals, "head": None,
                                    "why": "measured on the base side and not measurable on the head side"})
        elif h > max(vals) + floor:
            hit = {"column": col, "base": vals, "head": h, "new": h - max(vals), "floor": floor}
            row["new"] = h - max(vals)
            if budget_bound and col in ROUTER_BOUND:
                row["state"] = "UNRESOLVED"
                out["unresolved"].append(hit)
            else:
                row["state"] = "FAIL"
                out["failures"].append(hit)
        else:
            row["state"] = "improved" if h < min(vals) else "ok"
        out["legality"][col] = row
    for col, (stages, absf, relf, sense) in CRAFT.items():
        if stage not in stages:
            continue
        b, h = _num(ok_bases[0].get(col)), _num(head.get(col))
        row = {"base": b, "head": h}
        if b is None or h is None:
            row["state"] = "n/a" if b is None and h is None else "appeared" if b is None else "vanished"
        else:
            noise = max(float(floors.get(col, 0)), out["noise"].get(col, 0))
            floor = max(noise, absf, relf * abs(b))
            row.update(delta=round(h - b, 4), floor=round(floor, 4), noise=noise)
            row["state"] = "same" if abs(h - b) <= floor else ("worse" if (h - b) * sense < 0 else "better")
        out["craft"][col] = row
    out["verdict"] = "fail" if out["failures"] else "unresolved" if out["unresolved"] else "pass"
    return out


def severities_changed(base_pro: Path, head_pro: Path) -> dict:
    """DRC rule severities that differ between the two sides' project files."""
    def sev(p):
        try:
            return json.loads(p.read_text(encoding="utf-8")).get("board", {}).get("design_settings", {}).get("rule_severities", {})
        except Exception:
            return {}
    a, b = sev(base_pro), sev(head_pro)
    return {k: [a.get(k), b.get(k)] for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)}


def custom_rules_changed(base_dru: Path, head_dru: Path) -> dict:
    """Custom rules that differ between the two sides' ``.kicad_dru`` files (no file = no
    rules): ``{"removed" | "added" | "edited": [rule name, ...]}``, empty when equal."""
    def rules(p):
        text = p.read_text(encoding="utf-8") if p.exists() else ""
        chunks = re.split(r'^(?=\s*\(rule\s)', text, flags=re.M)[1:]
        out = {}
        for c in chunks:
            name = re.match(r'\s*\(rule\s+("(?:[^"\\]|\\.)*"|[^\s()]+)', c)
            out.setdefault(name.group(1).strip('"') if name else "?", []).append(" ".join(c.split()))
        return out
    a, b = rules(base_dru), rules(head_dru)
    d = {"removed": sorted(set(a) - set(b)), "added": sorted(set(b) - set(a)),
         "edited": sorted(k for k in set(a) & set(b) if a[k] != b[k])}
    return {k: v for k, v in d.items() if v}


# ----------------------------------------------------------------------------- report
def _fmt(v):
    if isinstance(v, list):
        return "/".join(_fmt(x) for x in v) if len(set(map(str, v))) > 1 else _fmt(v[0]) if v else "-"
    return "-" if v is None else f"{v:g}" if isinstance(v, float) else str(v)


def render_md(rep: dict) -> str:
    L = [f"# Layout-ruler guard: {rep['verdict'].upper()}", "",
         f"{rep.get('title', '')}".strip(), "",
         "Gate = the legality columns only. `base` lists every base run when they differ; a head "
         "value fails when it is above all of them. UNRESOLVED = worse than every base run on a "
         "column that depends on how far the router got, on a board where a route was cut off at its "
         "time budget: re-run on a quiet box (or with a larger --route-timeout-s) before believing it.", "",
         "## Legality (gates)", "",
         "| board | stage | " + " | ".join(c.split(".", 1)[1] for c in LEGALITY) + " | verdict |",
         "|---|---|" + "---|" * (len(LEGALITY) + 1)]
    for key, c in rep["boards"].items():
        cells = []
        for col in LEGALITY:
            r = c["legality"].get(col)
            cells.append("n/a" if r is None else f"{_fmt(r['base'])} -> {_fmt(r['head'])}"
                         + (f" **{r['state']}**" if r["state"] in ("FAIL", "UNRESOLVED") else ""))
        extra = "; ".join([f["why"] for f in c["failures"] if "why" in f] + c["notes"]
                          + (["head board identical to base"] if c.get("head_identical_to_base") else []))
        L.append(f"| {key.split('@')[0]} | {c['stage']} | " + " | ".join(cells) + f" | **{c['verdict']}**{' — ' + extra if extra else ''} |")
    moved = [(k, col, r) for k, c in rep["boards"].items() for col, r in c["craft"].items() if r["state"] not in ("same", "n/a")]
    L += ["", "## Craft (reported, never gated)", ""]
    if moved:
        L += ["| board | stage | column | base | head | delta | floor | reading |", "|---|---|---|---|---|---|---|---|"]
        L += [f"| {k.split('@')[0]} | {rep['boards'][k]['stage']} | `{col}` | {_fmt(r['base'])} | {_fmt(r['head'])} | "
              f"{_fmt(r.get('delta'))} | {_fmt(r.get('floor'))} | {r['state']} |" for k, col, r in moved]
    else:
        L.append("No craft column moved past its floor.")
    n_same = sum(1 for c in rep["boards"].values() for r in c["craft"].values() if r["state"] == "same")
    L += ["", f"{n_same} craft cells within their floor (see report.json)."]
    noise = {k: c["noise"] for k, c in rep["boards"].items() if c["noise"]}
    L += ["", "## Noise (base against base, this run)", ""]
    if any(c["base_runs"] > 1 for c in rep["boards"].values()):
        L += [f"- {k}: " + ", ".join(f"`{col}` {v:g}" for col, v in n.items()) for k, n in noise.items()] or \
             ["Every gated and reported column was identical across the base runs."]
    else:
        L.append("One base run: this comparison carries no noise measurement.")
    for name in ("instrument", "rule_severities_changed", "custom_rules_changed", "notes"):
        if rep.get(name):
            L += ["", f"## {name}", "", "```", json.dumps(rep[name], indent=1), "```"]
    L += ["", "## Wall time", "", "```", json.dumps(rep.get("wall_s", {})), "```",
          "", "## Known blind spots", ""] + [f"- {b}" for b in BLIND_SPOTS]
    return "\n".join(L) + "\n"


def finish(rep: dict, out: Path) -> int:
    verdicts = [c["verdict"] for c in rep["boards"].values()]
    rep["verdict"] = ("fail" if "fail" in verdicts else
                      "no_verdict" if {"no_verdict", "unresolved"} & set(verdicts) or not verdicts else "pass")
    rep["blind_spots"] = list(BLIND_SPOTS)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(rep, indent=1, default=str), encoding="utf-8")
    (out / "report.md").write_text(render_md(rep), encoding="utf-8")
    print(render_md(rep))
    print(f"report: {out / 'report.json'}  {out / 'report.md'}")
    return {"pass": 0, "fail": 1}.get(rep["verdict"], 2)


def load_floors(path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8")).get("floors", {}) if path else {}


def _cols(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))["columns"]
    except Exception:
        return None


def _measure_many(jobs: list, n: int, timeout=1800):
    """jobs: (tree, pcb, spec, out). Rulers run ``n`` at a time (each is ~1 CPU-minute)."""
    def one(j):
        tree, pcb, spec, out = j
        return _run(tree, ["_measure", "--pcb", pcb, "--spec", spec, "--out", out], Path(str(out) + ".log"), timeout)
    with concurrent.futures.ThreadPoolExecutor(max(1, n)) as ex:
        return list(ex.map(one, jobs))


# ----------------------------------------------------------------------------- refs
def cmd_refs(a) -> int:
    base, head, out = Path(a.base).resolve(), Path(a.head).resolve(), Path(a.out).resolve()
    stages = STAGES if a.stage == "both" else (a.stage,)
    boards = a.boards.split(",") if a.boards else list(BOARDS)
    floors, t0, c0, wall = load_floors(a.floors), time.time(), _cpu(), {}
    sides = [(f"base{i + 1}", base) for i in range(a.base_runs)] + [("head", head)]

    def sha(tree):
        r = subprocess.run(["git", "-C", str(tree), "rev-parse", "HEAD"], capture_output=True, text=True)
        return r.stdout.strip() or "?"
    rep = {"title": f"base `{sha(base)[:10]}` x{a.base_runs} vs head `{sha(head)[:10]}`; boards {', '.join(boards)}; stages {', '.join(stages)}",
           "base": {"tree": str(base), "sha": sha(base)}, "head": {"tree": str(head), "sha": sha(head)},
           "build_kwargs": BUILD_KW, "boards": {}, "notes": [], "wall_s": wall}

    def bdir(side, stage, board):
        return out / side / stage / board

    def pcb(side, stage, board):
        return bdir(side, stage, board) / f"{board}.kicad_pcb"

    t, c = time.time(), _cpu()
    with concurrent.futures.ThreadPoolExecutor(max(1, a.jobs)) as ex:   # builds: seconds each
        list(ex.map(lambda sb: _run(sb[0][1], ["_build", "--spec", SPECS / f"{sb[1]}.spec.json", "--dir", bdir(sb[0][0], "placed", sb[1]),
                                               "--name", sb[1]], bdir(sb[0][0], "placed", sb[1]) / "build.log", 1800),
                    [(s, b) for s in sides for b in boards if not (a.resume and pcb(s[0], "placed", b).exists())]))
    wall["build"], wall["build_cpu"] = round(time.time() - t, 1), round(_cpu() - c, 1)
    if "routed" in stages:
        t, c = time.time(), _cpu()
        for b in boards:            # strictly one at a time: Freerouting is a box-wide singleton
            for side, tree in sides:
                if pcb(side, "placed", b).exists() and not (a.resume and pcb(side, "routed", b).exists()):
                    _run(tree, ["_route", "--src", pcb(side, "placed", b), "--dir", bdir(side, "routed", b),
                                "--timeout-s", a.route_timeout_s, "--max-wait-s", a.max_wait_s],
                         bdir(side, "routed", b) / "route.log", a.route_timeout_s * 3 + a.max_wait_s + 600)
        wall["route"], wall["route_cpu"] = round(time.time() - t, 1), round(_cpu() - c, 1)
    t, c = time.time(), _cpu()
    # One measurement per distinct board: sides whose board AND rules files are the same
    # bytes (uuids aside) share a row. The placed stage is byte-reproducible, so a PR that
    # does not move a board costs one row per board, not three.
    jobs, same = {}, {}
    for s, _ in sides:
        for st in stages:
            for b in boards:
                if pcb(s, st, b).exists():
                    key = (st, b, _sha(pcb(s, st, b)), *(_sha(pcb(s, st, b).with_suffix(e)) for e in RULE_FILES))
                    row = out / "rows" / s / st / f"{b}.json"
                    if key in jobs:
                        same[row] = jobs[key][3]
                    else:
                        jobs[key] = (head, pcb(s, st, b), SPECS / f"{b}.spec.json", row)
    jobs = list(jobs.values())
    if a.instrument_check and base != head:   # the base board under the base checkout's own graders
        jobs += [(base, pcb("base1", st, b), SPECS / f"{b}.spec.json", out / "rows" / "base1_by_base" / st / f"{b}.json")
                 for st in stages for b in boards if pcb("base1", st, b).exists()]
    _measure_many([j for j in jobs if not (a.resume and _cols(j[3]))], a.jobs)
    for row, src in same.items():
        if src.exists():
            row.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(src, row)
    wall["measure"], wall["measure_cpu"] = round(time.time() - t, 1), round(_cpu() - c, 1)
    wall["boards_measured"], wall["rows_shared"], wall["load_avg_1m"] = len(jobs), len(same), round(os.getloadavg()[0], 1)
    instrument, sev, dru = {}, {}, {}
    for st in stages:
        for b in boards:
            rows = {s: _cols(out / "rows" / s / st / f"{b}.json") for s, _ in sides}
            cut = [s for s, _ in sides if st == "routed" and _route_partial(bdir(s, st, b) / "route.json")]
            c = compare(st, [rows[s] for s, _ in sides[:-1]], rows["head"], floors.get(st, {}).get(b, {}), budget_bound=bool(cut))
            if cut:
                c["notes"].append(f"route cut off at its time budget (a partial board; load-dependent): {', '.join(cut)}")
            shas = [_sha(pcb(s, st, b)) for s, _ in sides]
            c["base_runs_identical"] = len(set(shas[:-1])) == 1 and shas[0] is not None
            c["head_identical_to_base"] = shas[-1] is not None and shas[-1] in shas[:-1]
            for s, _ in sides:      # why a side has no board, from its own log
                if not pcb(s, st, b).exists():
                    log = bdir(s, st, b) / ("route.log" if st == "routed" else "build.log")
                    last = (log.read_text(encoding="utf-8").strip().splitlines() or ["(empty log)"])[-1] if log.exists() else "(not run: no placed board)"
                    c["notes"].append(f"{s}: no {st} board — {last[:240]}")
                elif rows[s] is None:
                    c["notes"].append(f"{s}: the board exists and its ruler row does not — rows/{s}/{st}/{b}.json.log")
            rep["boards"][f"{b}@{st}"] = c
            own = _cols(out / "rows" / "base1_by_base" / st / f"{b}.json")
            if own and rows["base1"]:
                d = {k: [own.get(k), rows["base1"].get(k)] for k in LEGALITY if own.get(k) != rows["base1"].get(k)}
                if d:
                    instrument[f"{b}@{st}"] = d
            if st == "placed":
                d = severities_changed(pcb("base1", st, b).with_suffix(".kicad_pro"), pcb("head", st, b).with_suffix(".kicad_pro"))
                if d:
                    sev[b] = d
                d = custom_rules_changed(pcb("base1", st, b).with_suffix(".kicad_dru"), pcb("head", st, b).with_suffix(".kicad_dru"))
                if d:
                    dru[b] = d
    if instrument:
        rep["instrument"] = {"what": "legality columns of the BASE board: [under the base checkout's graders, under this checkout's]. "
                                     "A difference is a change to the instrument, not to the board.", "columns": instrument}
    if sev:
        rep["rule_severities_changed"] = sev
    if dru:
        rep["custom_rules_changed"] = dru
    wall["total"], wall["total_cpu"] = round(time.time() - t0, 1), round(_cpu() - c0, 1)
    return finish(rep, out)


def _route_partial(route_json: Path) -> bool:
    """Was this side's route cut off at its time budget (``autoroute``'s ``partial`` /
    ``timed_out``)?"""
    try:
        r = json.loads(route_json.read_text(encoding="utf-8"))
    except Exception:
        return False
    summ = r.get("router_summary") or {}
    return bool(r.get("partial") or r.get("budget_spent") or summ.get("partial") or summ.get("timed_out")
                or "PARTIAL" in str(summ.get("warnings")))


def _sha(p: Path):
    import hashlib
    return hashlib.sha256(re.sub(r'\(uuid "[^"]*"\)', "", p.read_text(encoding="utf-8")).encode()).hexdigest() if p.exists() else None


# ----------------------------------------------------------------------------- pair
def cmd_pair(a) -> int:
    out, name = Path(a.out).resolve(), a.name or Path(a.head_pcb).stem
    t = time.time()
    _measure_many([(REPO, Path(p).resolve(), Path(a.spec).resolve(), out / "rows" / f"{s}.json")
                   for s, p in (("base", a.base_pcb), ("head", a.head_pcb))], 2)
    floors = load_floors(a.floors).get(a.stage, {}).get(name, {})
    rep = {"title": f"`{a.base_pcb}` vs `{a.head_pcb}` ({a.stage})", "notes": [], "wall_s": {"measure": round(time.time() - t, 1)},
           "boards": {f"{name}@{a.stage}": compare(a.stage, [_cols(out / "rows" / "base.json")], _cols(out / "rows" / "head.json"), floors)}}
    return finish(rep, out)


# ----------------------------------------------------------------------------- bite
def legality_plants(text: str) -> dict:
    """{plant id: (ops, the legality column it is planted to raise)} — five single defects,
    as ``pcbtext`` ops on a clean routed board. Pure geometry, no KiCad, no search with DRC
    in the loop: the bite test reports whatever the rulers then say about each."""
    sys.path.insert(0, str(PLANTED))
    import pcbtext as P
    b = P.load(text)
    out = {}
    two = [f for f in b.fps if len(f.pads) == 2 and f.pads[0].kind == "smd" and f.ref[:1] in "RC"
           and all(p.net for p in f.pads) and f.pads[0].net != f.pads[1].net]
    f = two[0]
    # a track of pad 1's net laid across the part onto pad 2
    out["short"] = ([{"op": "add_seg", "a": list(f.pad_xy(f.pads[0])), "b": list(f.pad_xy(f.pads[1])), "w": 0.2,
                      "layer": f.layer, "net": f.pads[0].net}], "veto.drc_errors")
    if b.segs and b.vias:       # an unrouted board has neither: the two placement plants remain
        seg = max(b.segs, key=lambda s: s.length)
        out["track_0.05mm"] = ([{"op": "set_width", "uuids": [seg.uuid], "w": 0.05}], "fab.violations")
        via = b.vias[0]
        out["via_drill_0.1mm"] = ([{"op": "delete", "uuids": [via.uuid]},
                                   {"op": "add_via", "at": list(via.at), "net": via.net, "size": via.size, "drill": 0.1}], "fab.violations")

    def gap(p, q):      # > 0: the two courtyard boxes are apart by this much on some axis
        return max(p[0] - q[2], q[0] - p[2], p[1] - q[3], q[1] - p[3])
    # nudge a passive into its nearest neighbour's courtyard, by less than half a pad so its
    # tracks still end on its pads
    best = None
    for f in two:
        for g in b.fps:
            if g is f or g.layer != f.layer:
                continue
            fb, gb = f.box(), g.box()
            d = gap(fb, gb)
            if d <= 0:
                continue
            dx = (gb[0] - fb[2]) if gb[0] >= fb[2] else (gb[2] - fb[0]) if gb[2] <= fb[0] else 0.0
            dy = (gb[1] - fb[3]) if gb[1] >= fb[3] else (gb[3] - fb[1]) if gb[3] <= fb[1] else 0.0
            if dx and dy:
                continue        # diagonal neighbours: skip
            if best is None or d < best[0]:
                best = (d, f, (dx, dy))
    d, f, (dx, dy) = best
    push = d + 0.3
    to = [round(f.at[0] + (push if dx > 0 else -push if dx < 0 else 0), 4), round(f.at[1] + (push if dy > 0 else -push if dy < 0 else 0), 4)]
    out["courtyard_nudge"] = ([{"op": "move_fp", "ref": f.ref, "to": to}], "placement.courtyard_overlaps")
    # one passive's pad 1 dropped onto a different-net pad of another passive
    f = two[0]
    g = next(g for g in two[1:] if g.layer == f.layer and g.pads[0].net != f.pads[0].net)
    px, py = f.pad_xy(f.pads[0], at=(0.0, 0.0))
    gx, gy = g.pad_xy(g.pads[0])
    out["pad_on_pad"] = ([{"op": "move_fp", "ref": f.ref, "to": [round(gx - px, 4), round(gy - py, 4)]}], "placement.pad_conflicts")
    return out


#: How far below the custom rule's minimum the planted track is.
DRU_PLANT_MM = 0.02


def dru_plant(text: str, min_track_mm: float) -> tuple[list, str]:
    """``(ops, .kicad_dru text)``: one violation only the custom rules can see. The rule holds
    one net to the narrowest track it has on the clean board, so the clean board passes it; the
    op narrows that net's longest track by :data:`DRU_PLANT_MM`, still at or above
    ``min_track_mm`` (the board's own floor), so without the rules file it is legal."""
    sys.path.insert(0, str(PLANTED))
    import pcbtext as P
    b = P.load(text)
    nets = {}
    for s in b.segs:
        nets.setdefault(s.net, []).append(s)
    able = {n: segs for n, segs in nets.items() if n and min(s.w for s in segs) - DRU_PLANT_MM >= min_track_mm}
    net = max(sorted(able), key=lambda n: max(s.length for s in able[n]))
    floor = min(s.w for s in able[net])
    seg = max(able[net], key=lambda s: s.length)
    rules = (f'(version 1)\n(rule "planted_min_width"\n  (constraint track_width (min {P.fmt(floor)}mm))\n'
             f"  (condition \"A.NetName == '{net}'\"))\n")
    return [{"op": "set_width", "uuids": [seg.uuid], "w": round(floor - DRU_PLANT_MM, 4)}], rules


def _bite_boards(text: str, pro: Path) -> dict:
    """``{variant id: (ops, planted-for column or None, .kicad_dru text or None, the variant it
    is compared with)}`` for one clean routed board. A ``None`` column must pass."""
    out = {"clean": ([], None, None, "clean"), "control": ([], None, None, "clean")}
    out.update({f"legality/{k}": (ops, want, None, "clean") for k, (ops, want) in legality_plants(text).items()})
    floor = json.loads(pro.read_text(encoding="utf-8"))["board"]["design_settings"]["rules"]["min_track_width"]
    ops, rules = dru_plant(text, floor)
    out["dru/clean"] = ([], None, rules, "clean")       # the rule alone: the clean board meets it
    out["dru/track_width"] = (ops, "veto.drc_errors", rules, "dru/clean")
    out["dru/track_width_no_rules"] = (ops, None, None, "clean")    # what a gate blind to the rules reads
    return out


def cmd_bite(a) -> int:
    """Does the gate bite? Per base board of the SR-2542 set: a clean control (must pass), five
    planted legality defects (each must fail, on the column it was planted for), one defect only
    the board's ``.kicad_dru`` can see (fails with that file, passes without it), and the 47
    committed SR-2542 variants (fail exactly when KiCad's DRC says errors or unconnected)."""
    sys.path.insert(0, str(PLANTED))
    import pcbtext as P
    out = Path(a.out).resolve()
    man = json.loads((PLANTED / "manifest.json").read_text(encoding="utf-8"))
    committed = json.loads(PLANTED_ROWS.read_text(encoding="utf-8"))["rows"]
    sys.path.insert(0, str(HARNESS))
    import layout_rulers as LR
    t0, jobs, plan = time.time(), [], []
    for name, info in man["boards"].items():
        src = REPO / info["source"]
        text = src.read_text(encoding="utf-8")
        spec = SPECS / f"{name}.spec.json"
        for vid, (ops, want, rules, against) in _bite_boards(text, src.with_suffix(".kicad_pro")).items():
            d = out / "boards" / name / vid
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{name}.kicad_pcb").write_text(P.apply_ops(P.load(text), ops, f"{name}/{vid}") if ops else text, encoding="utf-8")
            shutil.copy(src.with_suffix(".kicad_pro"), d / f"{name}.kicad_pro")
            if rules:
                (d / f"{name}.kicad_dru").write_text(rules, encoding="utf-8")
            jobs.append((REPO, d / f"{name}.kicad_pcb", spec, out / "rows" / name / f"{vid}.json"))
            if vid != "clean":
                plan.append((name, vid, want, against))
        if a.remeasure:
            for v in info["variants"]:
                d = out / "boards" / name / "m" / v["id"]
                d.mkdir(parents=True, exist_ok=True)
                (d / f"{name}.kicad_pcb").write_text(P.apply_ops(P.load(text), v["ops"], f"{name}/{v['id']}"), encoding="utf-8")
                shutil.copy(src.with_suffix(".kicad_pro"), d / f"{name}.kicad_pro")
                jobs.append((REPO, d / f"{name}.kicad_pcb", spec, out / "rows" / name / "m" / f"{v['id']}.json"))
    _measure_many(jobs, a.jobs)
    rows, bad, counts = [], 0, {}
    for name, vid, want, against in plan:
        clean, got = _cols(out / "rows" / name / f"{against}.json"), _cols(out / "rows" / name / f"{vid}.json")
        c = compare("routed", [clean], got)
        fired = sorted(f["column"] for f in c["failures"])
        expect = "pass" if want is None else "fail"
        ok = c["verdict"] == expect and (want is None or want in fired)
        if vid == "control":     # the control must also be column-for-column identical
            ok = ok and clean == got
        bad += not ok
        rows.append({"board": name, "variant": vid, "planted_for": want, "expect": expect, "verdict": c["verdict"], "fired": fired, "as_expected": ok})
    for name, info in man["boards"].items():
        for v in info["variants"]:
            if a.remeasure:
                clean, got = _cols(out / "rows" / name / "clean.json"), _cols(out / "rows" / name / "m" / f"{v['id']}.json")
            else:
                clean, got = LR.flat(committed[f"{name}/clean"]), LR.flat(committed[f"{name}/{v['id']}"])
            c = compare("routed", [clean], got)
            expect = "fail" if v["drc"]["drc_errors"] or v["drc"]["unconnected"] else "pass"
            ok = c["verdict"] == expect
            bad += not ok
            k = (v["defect"], c["verdict"])
            counts[k] = counts.get(k, 0) + 1
            rows.append({"board": name, "variant": f"2542/{v['id']}", "planted_for": v["defect"], "expect": expect, "verdict": c["verdict"],
                         "fired": sorted(f["column"] for f in c["failures"]), "as_expected": ok,
                         "craft_moved": sorted(col for col, r in c["craft"].items() if r["state"] in ("worse", "better"))})
    res = {"rows": rows, "not_as_expected": bad, "wall_s": round(time.time() - t0, 1),
           "manifest_rows": "re-measured" if a.remeasure else str(PLANTED_ROWS.relative_to(REPO)),
           "by_defect": {f"{d}:{v}": n for (d, v), n in sorted(counts.items())}}
    out.mkdir(parents=True, exist_ok=True)
    (out / "bite.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    L = ["| board | variant | planted for | expected | guard | gate columns that fired | |", "|---|---|---|---|---|---|---|"]
    L += [f"| {r['board']} | {r['variant']} | {r['planted_for'] or '(none: control)'} | {r['expect']} | **{r['verdict']}** | "
          f"{', '.join(r['fired']) or '-'} | {'ok' if r['as_expected'] else 'UNEXPECTED'} |" for r in rows]
    (out / "bite.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))
    print(f"\n{len(rows)} rows, {bad} not as expected, {res['wall_s']} s -> {out / 'bite.json'}")
    return 1 if bad else 0


def cmd_touches(a) -> int:
    """Does BASE..HEAD touch a board path? Prints the JSON; exit 0 when the placed stage
    should run, 3 when it need not."""
    r = subprocess.run(["git", "diff", "--name-only", a.base, a.head], capture_output=True, text=True, cwd=REPO)
    if r.returncode:
        print(r.stderr.strip(), file=sys.stderr)
        return 2
    t = touched(r.stdout.splitlines())
    print(json.dumps(t, indent=1))
    return 0 if t["placed"] else 3


def cmd_report(a) -> int:
    rep = json.loads((Path(a.dir) / "report.json").read_text(encoding="utf-8"))
    print(render_md(rep))
    return {"pass": 0, "fail": 1}.get(rep["verdict"], 2)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("refs")
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--stage", choices=("placed", "routed", "both"), default="placed")
    p.add_argument("--boards", default="")
    p.add_argument("--base-runs", type=int, default=2)
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--floors", default="")
    p.add_argument("--route-timeout-s", type=float, default=ROUTE_TIMEOUT_S)
    p.add_argument("--max-wait-s", type=int, default=3600)
    p.add_argument("--no-instrument-check", dest="instrument_check", action="store_false")
    p.add_argument("--resume", action="store_true", help="keep the boards and rows already under --out; redo only what is missing")
    p.set_defaults(fn=cmd_refs)
    p = sub.add_parser("pair")
    p.add_argument("--base-pcb", required=True)
    p.add_argument("--head-pcb", required=True)
    p.add_argument("--spec", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--stage", choices=STAGES, default="routed")
    p.add_argument("--name", default="")
    p.add_argument("--floors", default="")
    p.set_defaults(fn=cmd_pair)
    p = sub.add_parser("bite")
    p.add_argument("--out", required=True)
    p.add_argument("--remeasure", action="store_true")
    p.add_argument("--jobs", type=int, default=3)
    p.set_defaults(fn=cmd_bite)
    p = sub.add_parser("report")
    p.add_argument("dir")
    p.set_defaults(fn=cmd_report)
    p = sub.add_parser("touches")
    p.add_argument("base")
    p.add_argument("head")
    p.set_defaults(fn=cmd_touches)
    p = sub.add_parser("_build")
    p.add_argument("--spec", required=True)
    p.add_argument("--dir", required=True)
    p.add_argument("--name", required=True)
    p.set_defaults(fn=w_build)
    p = sub.add_parser("_route")
    p.add_argument("--src", required=True)
    p.add_argument("--dir", required=True)
    p.add_argument("--timeout-s", type=float, default=ROUTE_TIMEOUT_S)
    p.add_argument("--max-wait-s", type=float, default=3600)
    p.set_defaults(fn=w_route)
    p = sub.add_parser("_measure")
    p.add_argument("--pcb", required=True)
    p.add_argument("--spec", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(fn=w_measure)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
