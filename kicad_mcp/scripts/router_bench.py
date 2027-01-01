#!/usr/bin/env python3
"""SR-1449 — the standing router head-to-head.

Routes the SAME pre-route board with every engine we could ship and grades
each output the only way that counts: ``kicad-cli pcb drc`` **in place**
against the project's own rules, after a zone refill, with the pre-route
board's own violations subtracted. The routing twin of ``pcb_bench.py``.

Why it exists: every router verdict in this repo was a memo — the June 2026
bench (KRT 0.15.11: "4/11 vs FR 1/0, never swap it in") sat in docstrings
while KRT went 0.18 → 0.22 and Freerouting 2.2 → 2.4. Re-measured 2026-09-05,
KRT 0.22 held to the board's rules beat FR 2.2.4 on bq25622. A verdict that
does not re-run is a date, not a fact.

Per board (mirrors ``placement_suite.m5_routability``): ``build_project`` with
the library recipe → stamp SW escapes + return vias → ``pre.kicad_pcb`` →
each engine → recipe local power pours → **refill** → DRC in place.

Engines (``--engines``, comma-separated):

* ``fr``        Freerouting, the jar ``FreeroutingJarBackend`` resolves (PCM).
* ``fr_jar``    Freerouting from ``--fr-jar PATH`` (a newer release).
* ``krt_then_fr`` / ``krt_then_fr_jar``  KRT then Freerouting finishes around the
  locked copper (SR-1527); the ``_jar`` form finishes with ``--fr-jar`` (needs 2.3.0+).
* ``krt_pin``   KiCadRoutingTools at ``KICAD_ROUTING_TOOLS_DIR`` (submodule)
                through ``KiCadRoutingToolsBackend``.
* ``krt_pin_guarded``  same, with ``hole_clearance_guard`` on — the
                ``engines`` arm ``krt_guarded`` (SR-1529).
* ``krt_pin_no_rule``  ``krt_pin`` without the board's hole clearance written as a rule
                (#1018), as every ``krt_pin`` row before 2026-12-30 was; ``krt_pin_rule`` asks
                for the rule, which is the default; ``krt_pin_rule_guarded``: rule AND guard.
* ``krt_dir``   KiCadRoutingTools at ``--krt-dir PATH`` driven directly —
                flat (``route.py``) or ``py_router/`` (SR-522) layout; passes
                ``--escalation board`` when the checkout speaks it, so the
                router is held to what KiCad's DRC accepts.
* ``krt_dir_auto``  same checkout under its default escalation (the
                fab-unsafe arm — measured 23 errors with ``failed: 0``).
* ``ext:<name>`` any router registered with ``register_backend`` (SR-3283):
                ``ext:topola``, ``ext:gridless``, ``ext:trouting`` and whatever
                ``$SILKREIN_ROUTERS`` adds; binaries are found through their
                env vars (``TOPOLA_BIN``, ``GRIDLESS_BIN``, ``TROUTING`` +
                ``TROUTING_PYTHON``) — see ``autorouter/external.py``.
* ``tool:<engine>`` the MCP tool ``autoroute(engine=…)`` for every engine it takes
                (#658): what an agent gets. ``tool:freerouting`` includes the KRT finish.
* ``trouting_then_fr`` and the other two-stage pipelines of
                ``autorouter/hybrid.py`` (SR-3389), as ``autoroute(engine=…)``
                runs them; ``--fr-jar`` picks the Freerouting of an FR stage.

Usage (from ``kicad_mcp/``; FR is a shared resource on this box — one user)::

    FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java .venv/bin/python \\
        scripts/router_bench.py run lmr33630 bq25622 --engines fr,krt_pin,krt_dir \\
        --krt-dir /path/to/KiCadRoutingTools-0.22 --out rows.jsonl --work /tmp/rb
    .venv/bin/python scripts/router_bench.py report rows.jsonl   # markdown table

Real boards (#141): ``--corpus pcbworld-d3 --subset pr50`` adds PCBWorld's D3
eval boards as ``d3:<id>`` (``router_bench_corpus.py``: fetched + converted to
KiCad 10 at bench time, never committed); the report then adds a clean-pass
table per tier, with ``any`` (virtual best) and the human ``reference``.

Four layers and up (#658): ``--corpus pcbench-4l`` adds 15 real boards with poured
inner layers as ``ml:<id>``. The BGA fixtures ``bga100_stm32f103``,
``bga216_stm32f429_sdram`` and ``ufbga81_stm32u073_hdi`` are boards by name.

``--reuse-pre`` skips the build when ``<work>/<board>/pre.kicad_pcb`` exists
(add an engine to an existing sweep without a 4-minute sch_gd rebuild).
Rows are JSONL, one per (board, engine, rep), flushed as they land.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
for p in (str(PKG), str(HERE), str(PKG / "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

import kicad_mcp  # noqa: E402
from kicad_mcp.authoring import build_project  # noqa: E402
from kicad_mcp.authoring.pcb.toys import _count_copper  # noqa: E402
from kicad_mcp.authoring.pcb_writer import parse_spec  # noqa: E402
from kicad_mcp.authoring.recipes import (generate_return_vias,  # noqa: E402
                                         generate_sw_escape)
from kicad_mcp.authoring.recipes.hot_loop import local_power_pour_specs  # noqa: E402
from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute  # noqa: E402
from kicad_mcp.autorouter.freerouting import freerouting_busy  # noqa: E402
from kicad_mcp.autorouter.fixed_wiring import (stamp_fixed_wiring_file,  # noqa: E402
                                               stamp_zone_pours_file)
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend  # noqa: E402
from kicad_mcp.cli import KiCadCli  # noqa: E402
from silkrein.core.run_report import NoReportError, require_report  # noqa: E402
from silkrein.route.autorouter import krt_net_args  # noqa: E402

import router_bench_corpus as corpus  # noqa: E402

LIB = PKG / "../packages/silkrein-layout/src/silkrein/layout/authoring/recipes/library"
#: SR-1724: boards benched from a COMMITTED, already-routed ``.kicad_pcb`` rather
#: than a spec + recipe build. The pre-route board is that file with every track,
#: arc and via stripped (footprints, zones, outline and rules kept), so the bench
#: measures the router on the real layout. There is no recipe, so there are no
#: recipe pours in the grade.
FIXTURE_BOARDS: dict[str, Path] = {
    "solar_charger": PKG.parent / "solar_charger" / "solar_charger.kicad_pcb",
}
#: #658: the BGA fixtures of SR-2549, built board-only from their specs with the planes
#: a BGA board carries, and placed by today's placer.
SPEC_BOARDS: dict[str, Path] = {
    n: PKG / "tests/datasets/bga_2549" / f"{n}.spec.json"
    for n in ("bga100_stm32f103", "bga216_stm32f429_sdram", "ufbga81_stm32u073_hdi")
}
SPEC_BUILD_KW = {"schematic": False, "generate_pours": True, "pour_power_planes": True,
                 "pour_thermal": False}


# --------------------------------------------------------------------------
# boards
# --------------------------------------------------------------------------

def resolve(name: str):
    """``(recipe stem, registration module or None)`` — GOLDS first, then the
    gallery PARTS table (a gold's recipe stem is not always its name)."""
    from render_nogold_placements import PARTS
    from test_corpus_pipeline import GOLDS
    g = next((g for g in GOLDS if g["name"] == name), None)
    if g:
        return g["recipe"], g["mod"]
    m = next((m for n, _s, m, *_ in PARTS if n == name), None)
    return name, m


def _copy_pair(src: Path, dst: Path) -> None:
    """``src`` and the rules it is graded by (project and custom rules) as ``dst``. A rules
    file ``src`` does not have is removed beside ``dst``: a reused work directory must not
    grade one board under another build's rules."""
    shutil.copy(src, dst)
    for ext in (".kicad_pro", ".kicad_dru"):
        side = src.with_suffix(ext)
        if side.exists():
            shutil.copy(side, dst.with_suffix(ext))
        else:
            dst.with_suffix(ext).unlink(missing_ok=True)


#: #141: the copper a router lays. A mask aperture that exposes one of these
#: next to another net's pad is a manufacturing short risk.
ROUTED_COPPER = ("Track", "Arc", "Via")


def mask_bridge_is_error(v: dict) -> bool:
    """#141 policy for ``solder_mask_bridge``: a WARNING when the aperture holds
    only pads (a footprint / mask-margin property, no router involved), an ERROR
    when one of the bridged items is routed copper — a track, arc or via of
    another net exposed in a pad's opening, which solder can short at assembly.
    Classified on ``items[*].description`` (the top-level ``description`` is only
    the rule's message and never names the item kind)."""
    return any(str(it.get("description", "")).startswith(ROUTED_COPPER)
               for it in v.get("items", []) or [])


def census(rep: dict) -> dict:
    """Unconnected + ERROR census of a ``kicad-cli pcb drc`` JSON report, with
    pad-only solder-mask bridges demoted to warnings (:func:`mask_bridge_is_error`)."""
    unc = rep.get("unconnected_items", []) or []
    errs, pad_bridges = [], 0
    for v in rep.get("violations", []) or []:
        if v.get("severity") != "error":
            continue
        if v.get("type") == "solder_mask_bridge" and not mask_bridge_is_error(v):
            pad_bridges += 1
            continue
        errs.append(v)
    kinds: dict[str, int] = {}
    for v in errs:
        kinds[str(v.get("type"))] = kinds.get(str(v.get("type")), 0) + 1
    nets = set()
    for u in unc:
        for it in u.get("items", []):
            d = it.get("description", "")
            nets.add(d.split("[", 1)[1].split("]", 1)[0] if "[" in d else "?")
    return {"unconnected": len(unc), "drc_errors": len(errs), "drc_kinds": kinds,
            "mask_bridge_pad_only": pad_bridges,
            "floor": len(unc) + len(errs), "unc_nets": sorted(nets)[:12]}


def _drc_census(cli: KiCadCli, pcb: Path, rules_from) -> dict:
    rep = require_report(cli.drc(pcb, report_path=pcb.with_suffix(".drc.json"),
                                 schematic_parity=False, rules_from=rules_from))
    return census(rep)


def build_pre(name: str, work: Path, cli: KiCadCli, *, reuse: bool) -> dict:
    """Build the board through the recipe flow and stamp the pre-route copper.
    Returns the context every engine arm and the grader need."""
    if name in FIXTURE_BOARDS:
        return _build_pre_fixture(name, work, cli, reuse=reuse)
    if corpus.corpus_of(name):
        return _build_pre_corpus(name, work, cli, reuse=reuse)
    if name in SPEC_BOARDS:
        return _build_pre_spec(name, work, cli, reuse=reuse)
    from render_nogold_placements import _load
    from render_nogold_wiring import _route_plan

    stem, module = resolve(name)
    spec, recipe, bound, lib = _load(name, stem, module)
    rec = json.loads((LIB / f"{stem}.json").read_text())
    rspec, build_kw, _strip = _route_plan(spec, rec)
    circuit = parse_spec(rspec, strict=True)
    bdir = work / name
    bdir.mkdir(parents=True, exist_ok=True)
    pre = bdir / "pre.kicad_pcb"
    ctx = {"pre": pre, "circuit": circuit, "recipe": recipe, "bound": bound,
           "route_nets": build_kw.get("route_nets"), "stem": stem}
    if reuse and pre.exists():
        ctx["build_secs"] = 0.0
        ctx["reused_pre"] = True
    else:
        t0 = time.time()
        res = build_project(rspec, bdir / "build", project_name=name, place_board=True,
                            layout_recipes=[rec], extra_lib_symbols=lib,
                            signal_taxonomy=True, **build_kw)
        placed = Path(res["files"]["pcb"])
        sw = generate_sw_escape(bound, circuit, placed)
        # SR-1509: `build_project(..., layout_recipes=[rec])` runs the recipe flow,
        # and `recipes/placement_suite.py` ALREADY calls `generate_return_vias`
        # there. Calling it again here emitted every return via twice — 7 of
        # bq25622's 8 were exact duplicates (same position/size/drill/net), which
        # surfaced only as `holes_co_located` DRC *warnings*, so `drc_errors`
        # never showed them and every router benched here saw a wrong board.
        # `generate_return_vias` is idempotent as of SR-1509, so the duplicates
        # cannot come back; this call is kept for the non-recipe path but is now
        # a no-op when the flow already placed them.
        stamp_fixed_wiring_file(placed, sw,
                                generate_return_vias(bound, circuit, placed, cli=cli))
        _copy_pair(placed, pre)
        ctx["build_secs"] = round(time.time() - t0, 1)
    # The pre-route board's OWN violations (stamped copper, courtyards) are
    # not the router's; every arm subtracts them.
    ctx["baseline"] = _drc_census(cli, pre, pre)
    ctx["pre_sha"] = hashlib.sha256(pre.read_bytes()).hexdigest()[:16]
    return ctx


def _build_pre_spec(name: str, work: Path, cli: KiCadCli, *, reuse: bool) -> dict:
    """#658: a :data:`SPEC_BOARDS` entry. There is no human routing to compare with."""
    src = work / name / "build" / f"{name}.kicad_pcb"
    t0 = time.time()
    if not (reuse and src.exists()):
        res = build_project(json.loads(SPEC_BOARDS[name].read_text()), src.parent,
                            project_name=name, **SPEC_BUILD_KW)
        src = Path(res["files"]["pcb"])
    secs = round(time.time() - t0, 1)
    ctx = _build_pre_fixture(name, work, cli, reuse=reuse, src=src)
    return ctx | {"tier": "bga", "build_secs": secs}


def _build_pre_corpus(name: str, work: Path, cli: KiCadCli, *, reuse: bool) -> dict:
    """A board of a real-board corpus (``d3:<id>``, #141; ``ml:<id>``, #658) —
    converted to KiCad 10 on first use (:mod:`router_bench_corpus`), then stripped like a fixture. The
    human routing it came with is graded too, as ``reference``."""
    src, entry = corpus.resolve_board(name)
    ctx = _build_pre_fixture(name, work, cli, reuse=reuse, src=src,
                             bdir=work / entry["id"])
    ctx["tier"] = entry["tier"]
    try:
        ctx["reference"] = _filled_census(cli, src, src,
                                          work / entry["id"] / "reference.kicad_pcb")
    except NoReportError as exc:                 # the engines are still worth running
        ctx["reference"] = None
        print(f"{name}: no reference: {exc}", file=sys.stderr)
    return ctx


def _build_pre_fixture(name: str, work: Path, cli: KiCadCli, *, reuse: bool,
                       src: Path | None = None, bdir: Path | None = None) -> dict:
    """SR-1724: the pre-route board of a :data:`FIXTURE_BOARDS` entry. It is the
    committed board with its routing stripped; the project and rules files ride
    along, so DRC grades against the design's own rules."""
    from kicad_mcp.autorouter.tools import strip_tracks_and_vias

    src = src or FIXTURE_BOARDS[name]
    bdir = bdir or work / name
    bdir.mkdir(parents=True, exist_ok=True)
    pre = bdir / "pre.kicad_pcb"
    ctx = {"pre": pre, "circuit": None, "recipe": None, "bound": None,
           "route_nets": None, "stem": name, "fixture": str(src)}
    if reuse and pre.exists():
        ctx["build_secs"], ctx["reused_pre"] = 0.0, True
    else:
        t0 = time.time()
        ctx["stripped"] = strip_tracks_and_vias(src, pre).get("removed")
        for ext in (".kicad_pro", ".kicad_dru"):
            side = src.with_suffix(ext)
            if side.exists():
                shutil.copy(side, pre.with_suffix(ext))
        ctx["build_secs"] = round(time.time() - t0, 1)
    ctx["baseline"] = _filled_census(cli, pre, pre, bdir / "pre.filled.kicad_pcb")
    ctx["pre_sha"] = hashlib.sha256(pre.read_bytes()).hexdigest()[:16]
    return ctx


def _filled_census(cli: KiCadCli, pcb: Path, rules_from: Path, copy: Path) -> dict:
    """#658: the census of ``pcb`` with its pours filled, as :func:`grade` sees a routed
    board; what the fill itself breaks (a starved thermal) is not a router's error.
    Filled in ``copy``; a board without zones is graded as it is."""
    if "(zone" not in pcb.read_text(errors="replace"):
        return _drc_census(cli, pcb, rules_from)
    _copy_pair(pcb, copy)
    cli.refill_zones(copy, rules_from=rules_from)
    return _drc_census(cli, copy, rules_from)


def net_new_errors(row: dict, base: dict) -> int:
    """Errors ``row`` has and the pre-route board does not, counted per kind: an error
    of the pour that routing cured must not hide one the router made."""
    if "drc_kinds" not in base or "drc_kinds" not in row:
        return row["drc_errors"] - base["drc_errors"]
    return sum(max(0, n - base["drc_kinds"].get(kind, 0))
               for kind, n in row["drc_kinds"].items())


def grade(routed: Path, ctx: dict, cli: KiCadCli) -> dict:
    """Recipe pours → refill → DRC in place. The refill is unconditional:
    ``autoroute()`` refills its own output, KRT's is raw — unrefilled, every
    stamped GND via reads as unconnected (measured: 13 on lm2662)."""
    pre = ctx["pre"]
    roles = list(getattr(ctx["recipe"], "local_power_pours", []) or [])
    row: dict = {}
    if roles:
        pours = local_power_pour_specs(ctx["circuit"], routed, roles, margin_mm=0.5)
        stamp_zone_pours_file(routed, pours)
        from kicad_mcp.authoring.recipes.hot_loop import pour_fragmentation
        frag = pour_fragmentation(routed, [p["net"] for p in pours])
        row["pour_fragmented"] = sorted(n for n, k in frag.items() if k > 1)
    try:
        cli.refill_zones(routed, rules_from=pre)
    except Exception as exc:                     # a board with no zones
        row["refill_note"] = str(exc)[:80]
    row.update(_drc_census(cli, routed, pre))
    base = ctx["baseline"]
    row["net_new_errors"] = net_new_errors(row, base)
    row["net_new_floor"] = row["unconnected"] + row["net_new_errors"]
    row.update(_count_copper(routed))
    return row


def rule_canary(row: dict) -> str | None:
    """SR-1455: a router that says it routed everything while KiCad's DRC counts
    net-new errors is the bench's FAILURE mode, never a pass. KRT 0.22 under
    its default escalation reported ``failed: 0`` on bq25622 against 23
    violations; under ``--escalation board`` it still leaves copper-to-hole
    grazes it does not model. Returns the canary text, or ``None``."""
    summ = row.get("krt_summary") or {}
    failed = summ.get("failed")
    if failed is None or not row.get("ok"):
        return None
    added = row.get("net_new_errors") or 0
    if failed == 0 and added > 0:
        kinds = ",".join(f"{t}x{n}" for t, n in (row.get("drc_kinds") or {}).items())
        return (f"router reported failed=0 but DRC in place added {added} error(s) "
                f"({kinds}) — the router's summary is not the verdict")
    return None


# --------------------------------------------------------------------------
# engines
# --------------------------------------------------------------------------

def route_fr(pre: Path, routed: Path, ctx: dict, timeout_s: float, *,
             jar: Path | None = None, fanout: bool | None = None) -> dict:
    """``fanout=True`` enables 2.3+'s SMD fanout pre-pass (`BatchFanout`).

    ⚠ SR-1454 CORRECTED: `router.fanout.enabled` is a nullable Boolean left null by
    the constructor, and **null behaves as ON** (measured on 2.4.1, same DSN:
    absent and `true` both emit "Fanout stage" and give out.ses 6432; only
    `false` suppresses it, 6298). So an `fr_jar` row ALREADY has the pre-pass,
    `fr_fanout` is the same arm, and the control is `fr_nofanout`. An A/B of
    `fr_jar` vs `fr_fanout` measures nothing.
    """
    backend = FreeroutingJarBackend(jar_path=jar) if jar else FreeroutingJarBackend()
    ok, why = backend.available()
    if not ok:
        return {"ok": False, "reason": why}
    opts = {"threads": 1, "passes": 25}
    if fanout is not None:
        opts["fanout"] = fanout
    t0 = time.time()
    out = autoroute(pre, backend, options=opts,
                    timeout_s=timeout_s, out_pcb=routed, route_nets=ctx["route_nets"])
    return {"ok": bool(out.get("ok")), "stage": out.get("stage"),
            "reason": out.get("reason"), "route_secs": round(time.time() - t0, 1),
            "fanout": fanout,
            "engine_version": f"freerouting {backend.version}"}


def route_krt_backend(pre: Path, routed: Path, ctx: dict, timeout_s: float, *,
                      krt_dir: Path | None = None, guard: bool = False,
                      rule: bool | None = None) -> dict:
    krt = KiCadRoutingToolsBackend(krt_dir=krt_dir) if krt_dir else KiCadRoutingToolsBackend()
    ok, why = krt.available()
    if not ok:
        return {"ok": False, "reason": why}
    t0 = time.time()
    res = krt.route_pcb(pre, routed, nets=ctx["route_nets"],
                        options={"grid_step": 0.05, "max_ripup": 8, "hole_clearance_guard": guard}
                        | ({} if rule is None else {"hole_clearance_rule": rule}),
                        timeout_s=timeout_s)
    d = {"ok": bool(getattr(res, "ok", False)), "route_secs": round(time.time() - t0, 1),
         "engine_version": f"krt {krt.version}",
         "hole_clearance_rule": (getattr(res, "stats", None) or {}).get("hole_clearance_rule")}
    if guard:
        d["hole_clearance_guard"] = (getattr(res, "stats", None) or {}).get("hole_clearance_guard")
    for k in ("reason", "stage"):
        if getattr(res, k, None) is not None:
            d[k] = getattr(res, k)
    if routed.exists():                          # SR-1108: KRT may rewrite the project
        shutil.copy(pre.with_suffix(".kicad_pro"), routed.with_suffix(".kicad_pro"))
    return d


def _krt_layout(krt_dir: Path) -> tuple[Path, str] | None:
    """``(route.py path, python)`` for a flat or ``py_router/`` checkout."""
    for rel in ("py_router/route.py", "route.py"):
        if (krt_dir / rel).exists():
            py = os.environ.get("KICAD_ROUTING_TOOLS_PYTHON") or str(krt_dir / ".venv/bin/python")
            return krt_dir / rel, py
    return None


def route_krt_dir(pre: Path, routed: Path, ctx: dict, timeout_s: float, *,
                  krt_dir: Path, escalation: str | None = "board") -> dict:
    lay = _krt_layout(krt_dir)
    if lay is None:
        return {"ok": False, "reason": f"{krt_dir}: no route.py / py_router/route.py"}
    script, py = lay
    _copy_pair(pre, routed)
    js = routed.with_suffix(".krt.json")
    cmd = [py, str(script), str(routed), "--overwrite", "--grid-step", "0.05",
           "--max-ripup", "8", "--json-out", str(js)]
    if ctx["route_nets"]:
        cmd += ["--nets", *krt_net_args.names(ctx["route_nets"])]
    # the flag may be declared in a sibling CLI-args module (upstream ≥ 0.22)
    speaks_escalation = any("--escalation" in f.read_text(errors="replace")
                            for f in script.parent.glob("*.py"))
    if escalation and speaks_escalation:
        cmd += ["--escalation", escalation]
    t0 = time.time()
    try:
        p = subprocess.run(cmd, cwd=krt_dir, capture_output=True, text=True, timeout=timeout_s)
        rc, err, log = p.returncode, (p.stderr or "")[-600:], p.stdout or ""
    except subprocess.TimeoutExpired as e:
        so = e.stdout
        log = so.decode(errors="replace") if isinstance(so, bytes) else (so or "")
        rc, err = -9, "timeout"
    d = {"ok": rc == 0, "rc": rc, "route_secs": round(time.time() - t0, 1),
         "engine_version": f"krt {(krt_dir / 'VERSION').read_text().strip() if (krt_dir / 'VERSION').exists() else '?'}",
         "krt_flags": (f"--escalation {escalation}" if escalation and speaks_escalation
                       else "(default escalation)")}
    if rc != 0:
        d["reason"] = err
    for line in log.splitlines():
        if "JSON_SUMMARY" in line:
            try:
                summ = json.loads(line.split("JSON_SUMMARY", 1)[1].lstrip(": "))
            except Exception:
                continue
            d["krt_summary"] = {k: (len(v) if isinstance(v, list) else v)
                                for k, v in summ.items()
                                if k in ("routed", "failed", "iterations", "vias")}
            if isinstance(summ.get("design_rules"), dict):
                d["krt_design_rules"] = {k: v for k, v in summ["design_rules"].items()
                                         if not isinstance(v, (list, dict))}
    routed.with_suffix(".krt.log").write_text(log)
    shutil.copy(pre.with_suffix(".kicad_pro"), routed.with_suffix(".kicad_pro"))
    return d


def route_krt_then_fr_arm(pre: Path, routed: Path, ctx: dict, timeout_s: float, *,
                          jar: Path | None = None, krt_dir: Path | None = None) -> dict:
    """SR-1527: KRT (pinned backend, ``--escalation board``) then Freerouting
    finishes around the locked copper — :func:`engines.route_krt_then_fr` as
    the MCP tool runs it. ``jar`` is the Freerouting to finish with; the arm
    refuses a jar below ``engines.FR_LOCKED_COPPER_MIN_VERSION`` up front."""
    from kicad_mcp.autorouter import engines
    backend = FreeroutingJarBackend(jar_path=jar) if jar else FreeroutingJarBackend()
    ok, why = backend.available()
    if not ok:
        return {"ok": False, "reason": why}
    krt = KiCadRoutingToolsBackend(krt_dir=krt_dir) if krt_dir else KiCadRoutingToolsBackend()

    def _fr(pcb_in, out, fr_timeout_s):
        return autoroute(pcb_in, backend, options={"threads": 1, "passes": 25},
                         timeout_s=fr_timeout_s, out_pcb=out, route_nets=ctx["route_nets"])

    t0 = time.time()
    out = engines.route_krt_then_fr(pre, out_pcb=routed, fr_route=_fr, krt_backend=krt,
                                    route_nets=ctx["route_nets"], timeout_s=timeout_s,
                                    verify=False, fr_version=backend.version)
    d = {"ok": bool(out.get("ok")), "stage": out.get("stage"), "reason": out.get("reason"),
         "route_secs": round(time.time() - t0, 1), "krt_locked": out.get("krt_locked"),
         "engine_version": f"krt {krt.version} + freerouting {backend.version}"}
    if routed.exists():                          # SR-1108: KRT may rewrite the project
        shutil.copy(pre.with_suffix(".kicad_pro"), routed.with_suffix(".kicad_pro"))
    return d


def route_ext(pre: Path, routed: Path, ctx: dict, timeout_s: float, *, name: str) -> dict:
    """SR-3283: any router registered with ``register_backend`` (the
    ``autorouter.external`` built-ins — topola, gridless, trouting — and
    ``$SILKREIN_ROUTERS``), run through its own ``route_pcb``. The grade is
    the bench's, like every other arm."""
    from silkrein.route.autorouter.base import get_backend
    backend = get_backend(name)
    ok, why = backend.available()
    if not ok:
        return {"ok": False, "reason": why}
    t0 = time.time()
    res = backend.route_pcb(pre, routed, nets=ctx["route_nets"], timeout_s=timeout_s)
    stats = res.stats or {}
    d = {"ok": bool(res.ok) and routed.exists(), "route_secs": round(time.time() - t0, 1),
         "engine_version": f"{name} {backend.version}", "reason": res.reason,
         "timed_out": stats.get("timed_out"), "router_argv": stats.get("argv"),
         "zero_width_wires_dropped": stats.get("zero_width_wires_dropped"),
         "signal_segments_on_plane_layers": (stats.get("plane_layers") or {}).get(
             "signal_segments_on_plane_layers")}
    if routed.exists() and pre.with_suffix(".kicad_pro").exists():
        shutil.copy(pre.with_suffix(".kicad_pro"), routed.with_suffix(".kicad_pro"))
    return d


def tool_routers(engine: str) -> tuple[str, ...]:
    """The routers behind the MCP tool's ``engine``, in the order they first run."""
    from silkrein.route.autorouter.engines import DEFAULT_BEST_ARMS
    from silkrein.route.autorouter.hybrid import HYBRIDS
    if engine == "best":
        return tuple(dict.fromkeys(r for a in DEFAULT_BEST_ARMS for r in tool_routers(a)))
    stages = {"krt_then_fr": ("krt", "freerouting"), "krt_guarded": ("krt",),
              "freerouting": ("freerouting", "krt"),     # the tool's KRT finish
              **HYBRIDS}
    return stages.get(engine, (engine,))


def route_tool(pre: Path, routed: Path, ctx: dict, timeout_s: float, *, engine: str) -> dict:
    """#658: the MCP tool ``autoroute(engine=…)`` as an agent calls it: the derived
    rules, the plane policy, the KRT finish of Freerouting, and the repairs that only
    run with its own DRC check on. Two arguments are not its defaults: ``timeout_s`` is
    the bench's, and the placement check only warns, because a corpus board's human
    placement may overlap courtyards. ``ok`` here means a board came back to grade;
    what the tool said is ``tool_ok``."""
    from silkrein.route.autorouter.base import get_backend
    from silkrein.server.tools.routing import autoroute as autoroute_tool
    routed.unlink(missing_ok=True)          # ``ok`` must mean this call's board
    t0 = time.time()
    out = autoroute_tool(str(pre), out_pcb=str(routed), engine=engine, timeout_s=timeout_s,
                         route_nets=ctx["route_nets"], placement_preflight="warn")
    planes = out.get("plane_layers") or {}
    versions = [f"{r} {(KiCadRoutingToolsBackend() if r == 'krt' else get_backend(r)).version}"
                for r in tool_routers(engine)]
    d = {"ok": routed.exists(), "tool_ok": bool(out.get("ok")), "stage": out.get("stage"),
         "reason": out.get("reason"), "route_secs": round(time.time() - t0, 1),
         "engine_version": f"tool {engine}: " + " + ".join(versions),
         "engine_chosen": out.get("engine_chosen"),
         "krt_pin_warning": out.get("krt_pin_warning"),
         "signal_segments_on_plane_layers": planes.get("signal_segments_on_plane_layers")}
    if routed.exists() and pre.with_suffix(".kicad_pro").exists():
        shutil.copy(pre.with_suffix(".kicad_pro"), routed.with_suffix(".kicad_pro"))
    return d


def route_hybrid_arm(pre: Path, routed: Path, ctx: dict, timeout_s: float, *,
                     name: str, jar: Path | None = None) -> dict:
    """SR-3389: a two-stage pipeline (``autorouter.hybrid.HYBRIDS``) exactly as
    ``autoroute(engine=<name>)`` runs it — the bench's Freerouting closure for
    an FR stage, the pinned KRT backend for a KRT stage. ``verify=False``: the
    bench grades the final board itself; stage A is graded inside the arm."""
    from silkrein.route.autorouter import engines
    backend = FreeroutingJarBackend(jar_path=jar) if jar else FreeroutingJarBackend()
    krt = KiCadRoutingToolsBackend()

    def _fr(pcb_in, out, fr_timeout_s):
        return autoroute(pcb_in, backend, options={"threads": 1, "passes": 25},
                         timeout_s=fr_timeout_s, out_pcb=out, route_nets=ctx["route_nets"])

    t0 = time.time()
    out = engines.route_with_engine(pre, name, out_pcb=routed, fr_route=_fr, krt_backend=krt,
                                    route_nets=ctx["route_nets"], timeout_s=timeout_s,
                                    verify=False, fr_version=backend.version)
    d = {"ok": bool(out.get("ok")), "stage": out.get("stage"), "reason": out.get("reason"),
         "route_secs": round(time.time() - t0, 1),
         "engine_version": f"krt {krt.version} + freerouting {backend.version}"}
    for k in ("stages", "ripped", "residual_nets", "locked", "first_copper_kept", "budget",
              "warnings"):
        if out.get(k) is not None:
            d[k] = out[k]
    d["signal_segments_on_plane_layers"] = (out.get("plane_layers") or {}).get(
        "signal_segments_on_plane_layers")
    if routed.exists() and pre.with_suffix(".kicad_pro").exists():
        shutil.copy(pre.with_suffix(".kicad_pro"), routed.with_suffix(".kicad_pro"))
    return d


def engine_table(a) -> dict:
    from silkrein.route.autorouter.engines import known_engines
    from silkrein.route.autorouter.external_arm import registered_engines
    from silkrein.route.autorouter.hybrid import HYBRIDS
    ext = {f"ext:{n}": (lambda n: lambda pre, routed, ctx: route_ext(
        pre, routed, ctx, a.timeout, name=n))(n) for n in registered_engines()}
    hyb = {n: (lambda n: lambda pre, routed, ctx: route_hybrid_arm(
        pre, routed, ctx, a.timeout, name=n, jar=a.fr_jar))(n) for n in HYBRIDS}
    tool = {f"tool:{n}": (lambda n: lambda pre, routed, ctx: route_tool(
        pre, routed, ctx, a.timeout, engine=n))(n)
        for n in known_engines()}
    return ext | hyb | tool | {
        "fr": lambda pre, routed, ctx: route_fr(pre, routed, ctx, a.timeout),
        "fr_jar": lambda pre, routed, ctx: route_fr(pre, routed, ctx, a.timeout, jar=a.fr_jar),
        # SR-1454: `fr_jar` ALREADY runs the pre-pass (null == on), so the only
        # honest control is `fr_nofanout`. Bench `fr_nofanout` vs `fr_jar` to
        # price the feature; `fr_fanout` is the explicit-on arm that proves null
        # and true agree.
        "fr_fanout": lambda pre, routed, ctx: route_fr(pre, routed, ctx, a.timeout,
                                                       jar=a.fr_jar, fanout=True),
        "fr_nofanout": lambda pre, routed, ctx: route_fr(pre, routed, ctx, a.timeout,
                                                         jar=a.fr_jar, fanout=False),
        "krt_pin": lambda pre, routed, ctx: route_krt_backend(pre, routed, ctx, a.timeout),
        "krt_pin_guarded": lambda pre, routed, ctx: route_krt_backend(pre, routed, ctx, a.timeout,
                                                                      guard=True),
        "krt_pin_no_rule": lambda pre, routed, ctx: route_krt_backend(pre, routed, ctx, a.timeout,
                                                                      rule=False),
        "krt_pin_rule": lambda pre, routed, ctx: route_krt_backend(pre, routed, ctx, a.timeout,
                                                                   rule=True),
        "krt_pin_rule_guarded": lambda pre, routed, ctx: route_krt_backend(
            pre, routed, ctx, a.timeout, guard=True, rule=True),
        "krt_dir": lambda pre, routed, ctx: route_krt_dir(pre, routed, ctx, a.timeout,
                                                          krt_dir=a.krt_dir, escalation="board"),
        "krt_dir_auto": lambda pre, routed, ctx: route_krt_dir(pre, routed, ctx, a.timeout,
                                                               krt_dir=a.krt_dir, escalation=None),
        # SR-1527: the inverse cooperative flow. `krt_then_fr` finishes with the
        # installed jar (2.2.4 refuses in ms — the row records why);
        # `krt_then_fr_jar` with `--fr-jar` (2.3.0+ is what makes it run).
        "krt_then_fr": lambda pre, routed, ctx: route_krt_then_fr_arm(pre, routed, ctx, a.timeout),
        "krt_then_fr_jar": lambda pre, routed, ctx: route_krt_then_fr_arm(
            pre, routed, ctx, a.timeout, jar=a.fr_jar),
    }


# --------------------------------------------------------------------------
# run / report
# --------------------------------------------------------------------------

def runs_freerouting(engine: str) -> bool:
    """Whether an arm starts a Freerouting process, by its name."""
    from silkrein.route.autorouter.hybrid import HYBRIDS
    name = engine.removeprefix("tool:")
    return name in ("freerouting", "best") or "fr" in name.split("_") \
        or "freerouting" in HYBRIDS.get(name, ())


def run(a) -> int:
    # SR-1454: the predicate lives in the autorouter package, NOT here. The inline
    # `pgrep -f "[j]ava.*freerouting"` this replaces matched the caller's own
    # shell — `--fr-jar .../freerouting-X.jar` puts both words on the command
    # line — so the `fr_jar` engine refused every documented invocation of itself.
    if any(runs_freerouting(e) for e in a.engines) \
            and (busy := freerouting_busy()):
        print("refusing: another Freerouting process is running on this box "
              "(shared resource — see the silkroute-machine skill):\n" + busy,
              file=sys.stderr)
        return 3
    if ("krt_dir" in a.engines or "krt_dir_auto" in a.engines) and not a.krt_dir:
        print("--krt-dir is required for the krt_dir engines", file=sys.stderr)
        return 2
    if any(e in ("fr_jar", "fr_fanout", "fr_nofanout", "krt_then_fr_jar") for e in a.engines) \
            and not a.fr_jar:
        print("--fr-jar is required for the fr_jar / fr_fanout / fr_nofanout / "
              "krt_then_fr_jar engines", file=sys.stderr)
        return 2
    # Absolute paths: the KRT backend runs route.py with cwd=<its checkout>
    # and opens the pcb path verbatim, so a relative --work/--out fails every
    # krt_* rep with FileNotFoundError while `fr` routes fine (SR-1530).
    a.work, a.out = a.work.resolve(), a.out.resolve()
    a.work.mkdir(parents=True, exist_ok=True)
    cli = KiCadCli()
    engines = engine_table(a)
    if unknown := [e for e in a.engines if e not in engines]:
        print(f"unknown engine(s) {unknown}; there are: {sorted(engines)}", file=sys.stderr)
        return 2
    fh = a.out.open("a")

    def emit(obj):
        line = json.dumps(obj, default=str)
        print(line, flush=True)
        fh.write(line + "\n")
        fh.flush()

    emit({"event": "start", "kicad_mcp": kicad_mcp.__file__, "engines": a.engines,
          "krt_dir": str(a.krt_dir) if a.krt_dir else None,
          "fr_jar": str(a.fr_jar) if a.fr_jar else None, "reps": a.reps})
    for name in a.boards:
        try:
            ctx = build_pre(name, a.work, cli, reuse=a.reuse_pre)
        except Exception as exc:
            emit({"board": name, "build_error": f"{type(exc).__name__}: {exc}"})
            continue
        emit({"board": name, "event": "built", "build_secs": ctx["build_secs"],
              "reused_pre": ctx.get("reused_pre", False), "pre_sha": ctx["pre_sha"],
              "route_nets": ctx["route_nets"], "stem": ctx["stem"],
              "baseline": ctx["baseline"], "tier": ctx.get("tier"),
              "reference": ctx.get("reference")})
        for rep in range(a.reps):
            for eng in a.engines:
                routed = ctx["pre"].parent / f"{eng}.rep{rep}.kicad_pcb"
                for f in (routed, routed.with_suffix(".kicad_pro"), routed.with_suffix(".kicad_dru")):
                    if f.exists():
                        f.unlink()
                row = {"board": name, "engine": eng, "rep": rep}
                try:
                    row.update(engines[eng](ctx["pre"], routed, ctx))
                    if row.get("ok") and routed.exists():
                        row.update(grade(routed, ctx, cli))
                        canary = rule_canary(row)
                        if canary:
                            row["rule_canary"] = canary
                except Exception as exc:
                    row["error"] = f"{type(exc).__name__}: {exc}"
                emit(row)
    fh.close()
    return 0


def is_clean(r: dict) -> bool:
    """#141: a clean pass — the router ran, nothing is left unconnected and DRC
    in place finds no error the stripped pre-route board did not already have."""
    return bool(r.get("ok")) and "error" not in r and r.get("unconnected") == 0 \
        and (r.get("net_new_errors") or 0) <= 0


def clean_pass_table(rows: list[dict]) -> list[str]:
    """#141: clean-pass rate per engine per corpus tier, the number published
    routing results are quoted in. A (board, engine) counts only if EVERY rep
    is clean; a board with no row for an engine counts as not clean. ``any`` is
    the virtual best — clean by at least one engine, what ``engine="best"`` could
    reach at most. ``reference`` is the board's own human routing, held to the
    same net-new rule against the same stripped baseline."""
    built = {r["board"]: r for r in rows if r.get("event") == "built" and r.get("tier")}
    if not built:
        return []
    engines: list[str] = []
    clean: dict[tuple[str, str], bool] = {}
    for r in rows:
        if r.get("board") in built and "engine" in r:
            if r["engine"] not in engines:
                engines.append(r["engine"])
            key = (r["board"], r["engine"])
            clean[key] = clean.get(key, True) and is_clean(r)
    tiers = sorted({b["tier"] for b in built.values()})
    cols = [*engines, "any", "reference"]
    out = ["", "Clean pass (0 unconnected, 0 net-new DRC errors), boards per tier:", "",
           "| tier | boards | " + " | ".join(cols) + " |",
           "|---|---|" + "---|" * len(cols)]
    for tier in [*tiers, "all"]:
        bs = [b for b, r in built.items() if tier in ("all", r["tier"])]
        cells = []
        for col in cols:
            if col == "reference":
                # a BGA fixture has no human routing: it is in no reference count
                refs = [b for b in bs if built[b].get("reference")]
                n = sum(_reference_clean(built[b]) for b in refs)
                cells.append(f"{n} ({100 * n / len(refs):.0f}%)" if refs else "-")
                continue
            if col == "any":
                n = sum(any(clean.get((b, e)) for e in engines) for b in bs)
            else:
                n = sum(bool(clean.get((b, col))) for b in bs)
            cells.append(f"{n} ({100 * n / len(bs):.0f}%)")
        out.append(f"| {tier} | {len(bs)} | " + " | ".join(cells) + " |")
    return out


def _reference_clean(built: dict) -> bool:
    ref, base = built.get("reference") or {}, built.get("baseline") or {}
    return bool(ref) and ref.get("unconnected") == 0 \
        and net_new_errors({"drc_errors": 1, **ref}, {"drc_errors": 0, **base}) <= 0


def report(paths: list[Path]) -> int:
    rows = [json.loads(line) for p in paths for line in p.read_text().splitlines() if line.strip()]
    base = {r["board"]: r["baseline"] for r in rows if r.get("event") == "built"}
    by: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    engines: list[str] = []
    for r in rows:
        if "engine" in r:
            by[r["board"]][r["engine"]].append(r)
            if r["engine"] not in engines:
                engines.append(r["engine"])
    print("`u` = top-level unconnected_items; `e` = ERROR violations **net of the "
          "pre-route baseline** (kinds listed); vias / track mm / route seconds. "
          "Worst rep shown first when reps > 1.")
    print()
    print("| board | baseline | " + " | ".join(engines) + " |")
    print("|---|---|" + "---|" * len(engines))
    for b in sorted(by):
        bl = base.get(b, {})
        blk = ",".join(f"{t}x{n}" for t, n in (bl.get("drc_kinds") or {}).items())
        cells = []
        for eng in engines:
            rs = by[b].get(eng) or []
            if not rs:
                cells.append("—")
                continue
            parts = []
            for r in sorted(rs, key=lambda r: -(r.get("net_new_floor") or 0)):
                if "error" in r or not r.get("ok"):
                    parts.append("ERR " + str(r.get("error") or r.get("reason") or r.get("stage"))[:50])
                    continue
                kinds = ",".join(f"{t}x{n - (bl.get('drc_kinds') or {}).get(t, 0)}"
                                 for t, n in (r.get("drc_kinds") or {}).items()
                                 if n - (bl.get("drc_kinds") or {}).get(t, 0) > 0)
                parts.append(f"**{r['unconnected']}u / {r['net_new_errors']}e**"
                             f"{' (' + kinds + ')' if kinds else ''} · {r.get('vias')}v "
                             f"{r.get('track_mm')} mm · {r.get('route_secs')} s"
                             + (" ⚠ CANARY" if r.get("rule_canary") else ""))
            cells.append("<br>".join(parts))
        print(f"| {b} | {bl.get('drc_errors', '?')}e{' (' + blk + ')' if blk else ''} | "
              + " | ".join(cells) + " |")
    canaries = [r for r in rows if r.get("rule_canary")]
    if canaries:
        print()
        print("⚠ Rule canaries (SR-1455) — the router said failed=0, KiCad's DRC disagreed:")
        for r in canaries:
            print(f"- {r['board']} / {r['engine']}: {r['rule_canary']}")
    for line in clean_pass_table(rows):
        print(line)
    versions = {r["engine"]: r.get("engine_version") for r in rows if r.get("engine_version")}
    if versions:
        print()
        print("Engines: " + "; ".join(f"`{k}` = {v}" for k, v in versions.items()))
    return 0


def _board_dir(work: Path, board: str) -> Path:
    of = corpus.corpus_of(board)
    return work / (board.removeprefix(of.prefix) if of else board)


def regrade(rows_path: Path, work: Path, out: Path) -> int:
    """#141: re-score saved rows from the DRC reports the run left in ``work``
    (``pre.drc.json``, ``<engine>.rep<n>.drc.json``, the corpus reference's
    ``board.drc.json``) under the current :func:`census` — a grading change
    without a re-route. A row whose report is missing is kept and marked."""
    rows = [json.loads(ln) for ln in rows_path.read_text().splitlines() if ln.strip()]
    base: dict[str, dict] = {}

    def load(path: Path) -> dict | None:
        return census(json.loads(path.read_text())) if path.exists() else None

    with out.open("w") as fh:
        for r in rows:
            b = r.get("board")
            if r.get("event") == "built":
                bdir = _board_dir(work, b)
                r["baseline"] = load(bdir / "pre.filled.drc.json") \
                    or load(bdir / "pre.drc.json") or r["baseline"]
                if of := corpus.corpus_of(b):
                    ref = load(bdir / "reference.drc.json") \
                        or load(corpus.converted_dir(b, corpus=of) / "board.drc.json")
                    r["reference"] = ref or r.get("reference")
                base[b] = r["baseline"]
            elif "engine" in r and r.get("ok"):
                g = load(_board_dir(work, b) / f"{r['engine']}.rep{r['rep']}.drc.json")
                if g is None:
                    r["regrade_missing"] = True
                else:
                    r.update(g)
                    r["net_new_errors"] = net_new_errors(r, base[b])
                    r["net_new_floor"] = g["unconnected"] + r["net_new_errors"]
            fh.write(json.dumps(r, default=str) + "\n")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="build + route + grade")
    r.add_argument("boards", nargs="*")
    r.add_argument("--corpus", choices=list(corpus.CORPORA), default=None,
                   help="add a real-board corpus's boards (d3:<id>, #141; ml:<id>, #658)")
    r.add_argument("--subset", default=None,
                   help="corpus subset: all | a | b | c, and pr50 for pcbworld-d3 "
                        "(router_bench_corpus.py); default: the corpus's own")
    r.add_argument("--engines", default="fr,krt_pin")
    r.add_argument("--reps", type=int, default=1)
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--work", type=Path, required=True)
    r.add_argument("--timeout", type=float, default=1200.0)
    r.add_argument("--reuse-pre", action="store_true")
    r.add_argument("--krt-dir", type=Path, default=None)
    r.add_argument("--fr-jar", type=Path, default=None)
    g = sub.add_parser("regrade", help="re-score rows from the run's saved DRC reports")
    g.add_argument("rows", type=Path)
    g.add_argument("--work", type=Path, required=True)
    g.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("report", help="markdown table from JSONL rows")
    p.add_argument("rows", nargs="+", type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "run":
        a.engines = [e.strip() for e in a.engines.split(",") if e.strip()]
        if a.corpus:
            a.boards += corpus.bench_names(corpus.CORPORA[a.corpus], a.subset)
        if not a.boards:
            ap.error("name boards, or pass --corpus")
        return run(a)
    if a.cmd == "regrade":
        return regrade(a.rows, a.work, a.out)
    return report(a.rows)


if __name__ == "__main__":
    sys.exit(main())
