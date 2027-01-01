#!/usr/bin/env python3
"""Gold-FREE WIRING gallery on the NO-GOLD parts.

Sibling to render_nogold_placements.py, but one step further: take the seed-best
placement (gold-free), pour the GND plane, AUTOROUTE it (Freerouting), and render
the routed copper. Lets a human judge the WIRING — trace topology, loop geometry,
congestion — on parts the placer has never seen a gold for, not just the floorplan.

Reports unconnected items before/after so an incomplete route is never read as
"clean". No hand reference is read.

Usage:  .venv/bin/python3 scripts/render_nogold_wiring.py [part ...]
Output: kicad_mcp/renders/pcb/<date>/nogold-wiring/{<part>.png, INDEX.md}
"""
from __future__ import annotations

import json
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
for p in (str(PKG), str(PKG / "tests"), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from kicad_mcp.authoring import build_project                       # noqa: E402
from kicad_mcp.authoring.pcb_writer import parse_spec               # noqa: E402
from kicad_mcp.authoring.recipes import (score_layout_considerations,  # noqa: E402
                                         bind_recipe, library_recipe,
                                         generate_via_in_pad_fanout)
from kicad_mcp.authoring.recipes.datasheet_intent import score_datasheet_intent  # noqa: E402
from kicad_mcp.autorouter import autoroute, FreeroutingJarBackend   # noqa: E402
from kicad_mcp.autorouter.cooperative import cooperative_route       # noqa: E402
from kicad_mcp.autorouter.orchestrator import _has_copper_pour       # noqa: E402
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend  # noqa: E402
from kicad_mcp.autorouter.fixed_wiring import stamp_fixed_wiring_file  # noqa: E402
from kicad_mcp.authoring.pcb.drc_triage import (                    # noqa: E402
    triage_placement_drc, describe_violation)
from kicad_mcp.cli import KiCadCli                                   # noqa: E402
from silkrein.core.run_report import require_report  # noqa: E402
from kicad_mcp.rendering import render_pcb                          # noqa: E402
from kicad_mcp.render_dir import category_render_dir                # noqa: E402
from render_nogold_placements import (PARTS, LIB, _load,            # noqa: E402
                                      _selection_key)

import copy
import re
import shutil

N_SEEDS = 4


def _is_buck(rec) -> bool:
    """A buck/boost switcher = a recipe carrying an inductor companion."""
    return any(c.get("role") == "inductor" for c in rec.get("companions", []))


def _route_plan(spec, rec):
    """``(spec, build_kw, strip_pours)`` for the gallery route.

    Bucks route on their real **4-layer** stack with poured GND/power planes +
    the strategic via fan-out (``return_vias`` / ``wide_net_vias``) and the
    in-line output-cap chain (``cluster_output_caps``) — the dogbone-fan-out path
    the hand solar_charger layout uses, now that the verify refills the pours and
    the keep-out frees the flipped inductor pad (see
    design/dogbone_fanout_result_2026-06-25.md). Everything else routes as 2-layer
    traces with the GND stitch/pour stripped (a plane those simple builds don't
    pour just dangles its return vias)."""
    spec = copy.deepcopy(spec)
    if _is_buck(rec):
        spec["board"] = {"layers": 4, "fab_profile": "jlcpcb_4layer"}
        build_kw = dict(generate_pours=True, pour_power_planes=True,
                        return_vias=True, wide_net_vias=True,
                        cluster_output_caps=True, sense_vias=True,
                        # The gallery routes the realistic HDI-capable 4-layer
                        # stack, so opt into the microvia via-in-pad escapes:
                        # the external-FET gate escape (tps59124, auto-recognized)
                        # and the multi-rail wide-net escape (tps65263, set below).
                        # build_project gates both behind this flag (standard vias
                        # otherwise); no-op on bucks with neither escape.
                        hdi_via_escape=True)
        # A multi-rail QFN (tps65263) fans a whole channel onto each IC edge;
        # the 1-D side_hint row overflows the courtyard corners. Wrap the
        # overflow into deeper radial RANKS (a real per-channel spoke) instead
        # of cramming past the corners. Scoped to the multi-rail recipe — the
        # rank-wrap regresses the tightly-tuned single-rail bucks (see
        # design/rank_wrapping_2026-06-29.md), so other bucks stay byte-identical.
        # A multi-rail QFN (tps65263) fans a whole channel onto each IC edge; the
        # 1-D side_hint row overflows the courtyard corners. Wrap the overflow into
        # deeper radial RANKS (a real per-channel spoke) instead of cramming past
        # the corners. Scoped per-recipe — the rank-wrap regresses the tightly-tuned
        # single-rail bucks (design/rank_wrapping_2026-06-29.md), so only recipes
        # that opt in change. ``_multi_rail_note`` implies it (tps65263);
        # ``_rank_wrap_overflow`` opts in WITHOUT the wide-vip (adp5052: 12→8 unrouted,
        # FR ×3 — its W-edge cram, not a wide-net escape).
        if rec.get("_multi_rail_note") or rec.get("_rank_wrap_overflow"):
            build_kw["rank_wrap_overflow"] = True
        # Wide power-net IC-pad escape: the multi-rail QFN routes its LX/VIN/VOUT
        # traces almost to the IC pad but can't make the final fine-pitch attachment
        # across the boxed pin ring. A DRC-filtered MICROVIA via-in-pad (F.Cu↔In1.Cu)
        # lets FR finish them on the free inner layer (tps65263 11→6, residual arc to
        # 2). ONLY for recipes whose In1.Cu is free (tps65263 pours GND on B.Cu) —
        # adp5052 pours its GND plane on In1, so the F↔In1 microvia is mis-targeted
        # and is deliberately NOT enabled there (would stamp into the GND plane).
        if rec.get("_multi_rail_note"):
            build_kw["via_in_pad_fanout"] = "wide"
        # Exposed thermal pad (EPAD) is GND-only; without an under-IC via field it is
        # isolated from the GND plane (datasheet mandates vias "directly under the
        # device"). DRC-filtered standard 0.6/0.3 GND via grid — no HDI. tps65263:
        # closed the GND/EPAD residual (5→2). adp5052: ties the isolated EPAD to its
        # In1/B.Cu GND planes (count-neutral on the !GND route, but the real EPAD
        # ground/thermal tie).
        if rec.get("_multi_rail_note") or rec.get("_thermal_via_field"):
            build_kw["thermal_via_field"] = True
        return spec, build_kw, False
    return spec, {}, True


def _best_seed(name, stem, module, routability_select=False):
    """Return (spec, recipe, lib, best_seed, best, build_kw, strip_pours) — best
    placement by the gold-free quality score, built with the SAME route plan
    (layers + plane flags) we will route, so the chosen seed is representative.

    ``routability_select`` (SR-308, default OFF = shipped behaviour): double the
    candidate set to {seeds} × {``strip_unreliable_side_hints`` off, on} and
    select lexicographically (arbiter routability, then the quality score) —
    the same key as ``place_best_by_rules(select_by_routability=…)``.
    ``True``/``"fr"`` = plain-FR probe (measured directionally faithful);
    ``"krt"`` = KRT oracle (research only — measured-NEGATIVE on the SR-297
    arms, design/routability_selection_308_2026-07-18.md). The winning arm's
    strip flag is folded into the returned ``build_kw`` so the caller's
    rebuild reproduces the selected candidate."""
    from kicad_mcp.authoring.recipes.place_best import (_arbiter_mode,
                                                        _routability_sort)

    spec, recipe, bound, lib = _load(name, stem, module)
    if bound.unresolved:
        raise RuntimeError(f"unresolved: {[u.role for u in bound.unresolved]}")
    rec = json.loads((LIB / f"{stem}.json").read_text())
    rspec, build_kw, strip_pours = _route_plan(spec, rec)
    best = None
    best_key = None
    best_strip = None
    arbiter = _arbiter_mode(routability_select)
    arms = (False, True) if arbiter else (None,)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        for seed in range(N_SEEDS):
            for strip in arms:
                tag = f"{name}_s{seed}" if strip is None else \
                    f"{name}_s{seed}_{'strip' if strip else 'keep'}"
                bk = dict(build_kw)
                if strip is not None:
                    bk["strip_unreliable_side_hints"] = strip
                res = build_project(rspec, td / tag, project_name=name,
                                    place_board=True, layout_recipes=[rec],
                                    extra_lib_symbols=lib, refine_seed=seed,
                                    schematic=False, **bk)   # scored on the board alone (#1066)
                pcb = Path(res["files"]["pcb"])
                if recipe.layout_considerations:
                    v = score_layout_considerations(pcb, bound, parse_spec(rspec, strict=True),
                                                    part=name).placement_mean or 0.0
                else:
                    v = score_datasheet_intent(pcb, bound, parse_spec(rspec, strict=True),
                                               part=name).placement_score or 0.0
                if strip is None:
                    krt_sort = 0.0
                else:
                    krt_sort, _ = _routability_sort(
                        pcb, {"route_nets": ["*", "!GND"]}, arbiter)
                # SR-594: total, enumeration-order-independent key (see
                # _selection_key). Ties go to the lowest seed / un-stripped arm.
                key = _selection_key(krt_sort, v, seed, strip)
                if best_key is None or key > best_key:
                    best_key = key
                    best = v
                    best_seed = seed
                    best_strip = strip
    if best_strip:
        build_kw = dict(build_kw)
        build_kw["strip_unreliable_side_hints"] = True
    return rspec, rec, lib, best_seed, best, build_kw, strip_pours


def _unrouted(ar) -> int:
    return len(ar.get("drc_after", {}).get("unconnected_items", []) or [])


def _count_unrouted(pcb: Path, cli: KiCadCli) -> int:
    """Top-level ``unconnected_items`` on a routed board — the SAME metric
    ``autoroute(verify=True)`` reports, so a cooperatively-routed board compares
    apples-to-apples with the FR variants. Refills copper pours first (DRC is
    zone-BLIND on an unfilled plane board — it phantom-counts every plane-tied pad
    as unconnected); cooperative_route copies the ``.kicad_dru`` beside its output
    so the refill reads the board's real rules."""
    pcb = Path(pcb)
    if _has_copper_pour(pcb):
        try:
            cli.refill_zones(pcb, rules_from=pcb)
        except Exception:
            pass
    rep = require_report(cli.drc(pcb, schematic_parity=False, rules_from=pcb))
    return len(rep.get("unconnected_items", []) or [])


def _apply_local_power_pours(routed: Path, spec, stem, cli: KiCadCli) -> list:
    """Stamp the recipe's POST-ROUTE F.Cu local-power-pour islands (e.g. tps546c23
    VIN/VOUT) onto the routed board, then refill — joining each power net's fine-pitch
    pads into one connected F.Cu island so a no-exposed-pad IC's power pads reach their
    net without a via-in-pad (closes the VOUT plane-tie FR leaves open). Mirrors the
    ``route_floor_distance`` recipe flow. Returns the stamped net names ([] if none)."""
    from kicad_mcp.authoring.recipes.hot_loop import (
        local_power_pour_specs, stitch_floating_power_islands)
    from kicad_mcp.autorouter.fixed_wiring import stamp_zone_pours_file
    recipe = library_recipe(stem)
    roles = list(getattr(recipe, "local_power_pours", []) or [])
    if not roles:
        return []
    circuit = parse_spec(spec, strict=True)
    pours = local_power_pour_specs(circuit, routed, roles, margin_mm=0.5)
    if not pours:
        return []
    stamp_zone_pours_file(routed, pours)
    cli.refill_zones(routed, rules_from=routed)
    # SR-116: the merged-bbox pour can void into disjoint same-net F.Cu islands
    # (a stranded pad with no via). Reconnect each — DRC-gated, no-op when the
    # board has no floating zone<->zone pair. nets=None auto-scopes to every net
    # KiCad reports as a floating pair (incl. build-time SW islands, not just the
    # local_power_pour roles).
    stitched = stitch_floating_power_islands(routed, circuit, cli, None)
    # SR-612: pours emit at island_removal_mode 0 (orphan slivers never ship, so
    # they no longer count as routing residual); the fragmentation signal rides
    # its own channel — per-net island counts, reported as ``frag:NET:N``.
    from kicad_mcp.authoring.recipes.hot_loop import pour_fragmentation
    frag = pour_fragmentation(routed, [p["net"] for p in pours])
    return ([p["net"] for p in pours]
            + [f"stitch:{s['net']}:{s['kind']}" for s in stitched]
            + [f"frag:{n}:{k}" for n, k in sorted(frag.items()) if k > 1])


def _placement_drc(placed: Path, cli: KiCadCli):
    """``(n_placement, n_footprint, sample_lines)`` for the PLACED (unrouted) board.

    The routing ``unconnected_items`` metric is blind to shorts, so check DRC on the
    placed board directly and split placement-actionable shorts (the GOODHART class a
    clustering lever regresses) from intra-IC synthetic-footprint shorts. A non-zero
    placement count is a loud warning — a clustering regression can't hide behind a
    "routed to N" headline."""
    rep = require_report(cli.drc(placed, schematic_parity=False, rules_from=placed))
    placement, footprint = triage_placement_drc(rep)
    samples = [describe_violation(v) for v in placement[:4]]
    return len(placement), len(footprint), samples


def _poured_nets(pcb: Path) -> set:
    """Net names carrying a real (non-keepout) copper zone on ``pcb``.

    SR-118: the one-line regex this replaced —
    ``\\(zone\\b[^)]*?\\(net_name "([^"]+)"`` — matched **neither** zone form the
    project emits, because ``[^)]*?`` cannot cross the ``)`` of the ``(net 2)``
    that precedes ``(net_name …)``. It therefore returned an empty set on every
    board, which silently made the ``via-in-pad:plane`` arm of :func:`_route_best`
    a **no-op for the whole of epic SR-121** (``nets=set()`` → no pads match → no
    vias → ``continue``). Verified on tps65263: ``poured nets on placed board: []``
    against a board that pours GND.

    Two forms exist and both must be read: the build-time pour from ``pcb_writer``
    writes ``(zone (net 2) (net_name "GND") …)``; the post-route pour from
    ``stamp_zone_pours`` writes ``(zone (net "VOUT2") …)`` (KiCad 10 style, name in
    the ``net`` slot). Keepouts span layers but pour no copper, so they don't count.
    """
    text = pcb.read_text()
    out: set = set()
    for m in re.finditer(r"\(zone\b", text):
        w = text[m.start():m.start() + 400]
        if "(keepout" in w:
            continue
        nm = re.search(r'\(net_name\s+"([^"]*)"\)', w)
        if nm is None:                      # KiCad-10 form: name in the net slot
            nm = re.search(r'\(net\s+"([^"]*)"\)', w)
        if nm and nm.group(1).strip():
            out.add(nm.group(1))
    return out


def _route_best(placed, spec, stem, backend, work, name, try_fanout,
                krt_backend=None, try_coop=None):
    """Route the placed board and return ``(routed_path, before, after, variant)``.

    For dense plane-backed bucks (``try_fanout``) the IC's fine-pitch pads can't
    escape the top-side ring; via-in-pad fanout helps SOME boards and hurts others
    (measured), so try {baseline, plane-fanout, full-fanout} and KEEP THE BEST —
    never a regression, captures the wins (e.g. adp5052 13→7). When a KRT backend is
    available the **cooperative** route (FR routes the bulk, KRT finishes the
    congestion-class residual) is tried too: it closes escapes FR-alone can't on a
    tight cluster (tps546c23 FR-alone 16 → cooperative 5, the input-cap-clustering
    pin-ring escapes), matching the project's full-board-FR / finish-KRT split
    (autorouter/base.py). Plain (non-buck) boards just route once.

    SR-613 — the two searches are INDEPENDENT gates. ``try_coop`` selects the
    cooperative finish: ``None`` (default) follows ``try_fanout``, which is
    byte-identical to the historical behaviour (the old early return sat before
    both blocks, so ``try_fanout=False`` silently disabled the cooperative
    finish too — that is how SR-118's "FR+KRT" baseline turned out to be
    FR-alone); explicit ``True``/``False`` overrides, giving all four arms:
    FR-alone, FR+coop, FR+fanout, full. ⚠ Every recorded ``FANOUT=0`` baseline
    (lt7826 SR-120, adp5052 SR-116, tps65263 recount) is an **FR-alone** number
    measured under the legacy coupling — name the arm when quoting."""
    cli = KiCadCli()
    coop = try_fanout if try_coop is None else try_coop
    base = work / f"{name}_routed.kicad_pcb"
    ar = autoroute(placed, backend=backend, out_pcb=base, timeout_s=180,
                   options={"passes": 30}, verify=True)
    best = (base, len(ar.get("drc_before", {}).get("unconnected_items", []) or []),
            _unrouted(ar), "baseline")
    if (not try_fanout and not coop) or best[2] == 0:
        return best
    if try_fanout:
        bound = bind_recipe(parse_spec(spec, strict=True), library_recipe(stem))[0]
        circuit = parse_spec(spec, strict=True)
        poured = _poured_nets(placed)
        for mode, nets in (("plane", poured), ("full", None)):
            cand = work / f"{name}_{mode}.kicad_pcb"
            shutil.copy(placed, cand)
            for ext in (".kicad_pro", ".kicad_dru"):
                s = placed.with_suffix(ext)
                if s.exists():
                    shutil.copy(s, cand.with_suffix(ext))
            vias, od, drill = generate_via_in_pad_fanout(
                bound, circuit, cand, cli=cli, nets=nets)
            if not vias:
                continue
            stamp_fixed_wiring_file(cand, [], vias, via_size_mm=od, via_drill_mm=drill)
            rp = work / f"{name}_routed_{mode}.kicad_pcb"
            ar2 = autoroute(cand, backend=backend, out_pcb=rp, timeout_s=180,
                            options={"passes": 30}, verify=True)
            if _unrouted(ar2) < best[2]:
                best = (rp, best[1], _unrouted(ar2), f"via-in-pad:{mode}")
    # Cooperative finish: KRT closes the congestion residual FR leaves on the dense
    # cluster (GND is a poured plane → exclude it from track-routing). Strictly adds
    # locked copper to FR's bulk route, so keep it only when it routes strictly more.
    if coop and krt_backend is not None and best[2] > 0:
        coop_pcb = work / f"{name}_coop.kicad_pcb"
        try:
            out = cooperative_route(
                placed, out_pcb=coop_pcb, fr_backend=backend, krt_backend=krt_backend,
                route_nets=["*", "!GND"], fr_options={"passes": 30},
                timeout_s=360, cli=cli)
            rp = Path(out.get("pcb_out") or coop_pcb)
            if out.get("ok") and rp.exists():
                n = _count_unrouted(rp, cli)
                if n < best[2]:
                    best = (rp, best[1], n, "cooperative")
        except Exception:
            traceback.print_exc(file=sys.stderr)
    return best


def main(which):
    out = category_render_dir("pcb", "nogold-wiring")
    parts = [p for p in PARTS if not which or p[0] in which]
    index = ["# Gold-free WIRING on the NO-GOLD parts\n",
             "Seed-best placement (gold-free) → route → routed copper. **Bucks**"
             " (inductor present) route their real **4-layer** stack with poured"
             " GND/power planes + the strategic via fan-out (the dogbone path), and"
             " a **cooperative FR+KRT finish** (KRT closes the congestion residual FR"
             " leaves on the dense cluster) — best-of, never a regression;"
             " everything else routes as 2-layer traces. `unrouted` counts top-level"
             " unconnected_items AFTER refill — a non-zero count means the route is"
             " INCOMPLETE.\n"]
    done = 0
    backend = FreeroutingJarBackend()
    avail, why = backend.available()
    if not avail:
        print(f"Freerouting unavailable: {why}", file=sys.stderr)
        return 1
    # KRT finishes FR's congestion residual on dense plane bucks (cooperative route).
    # Degrade cleanly to FR-only if the submodule isn't built.
    krt_backend = KiCadRoutingToolsBackend()
    krt_ok, krt_why = krt_backend.available()
    if not krt_ok:
        print(f"KRT unavailable ({krt_why}) — bucks route FR-only", file=sys.stderr)
        krt_backend = None
    for name, stem, module, note in parts:
        try:
            spec, rec, lib, seed, qual, build_kw, strip_pours = _best_seed(
                name, stem, module)
            work = out / "_work"
            work.mkdir(exist_ok=True)
            layers = spec.get("board", {}).get("layers", 2)
            if strip_pours:
                # 2-layer path: route every net (incl. GND) as TRACES so the WIRING
                # topology is fully visible. Strip the recipe's GND stitch vias +
                # pours — they target a GND PLANE these simple 2-layer builds don't
                # pour, so FR leaves them dangling (tlv70033 7→0 once removed).
                for comp in rec.get("companions", []):
                    comp.pop("gnd_stitch", None)
                rec.pop("pours", None)
            res = build_project(spec, work / name, project_name=name, place_board=True,
                                layout_recipes=[rec], extra_lib_symbols=lib,
                                refine_seed=seed, signal_taxonomy=True, **build_kw)
            placed = Path(res["files"]["pcb"])
            # GUARDRAIL: the routing unconnected_items metric is short-BLIND, so check
            # DRC on the placed board and loudly flag placement-actionable shorts (a
            # clustering lever that seats a cap on a pad — the GOODHART class). Intra-IC
            # synthetic-footprint shorts are reported separately (data issue, expected).
            n_pl, n_fp, pl_samples = _placement_drc(placed, KiCadCli())
            # Bucks (plane-backed) get the via-in-pad-fanout best-of; plain boards
            # route once. strip_pours marks the 2-layer trace path (non-bucks).
            routed, before, after, variant = _route_best(
                placed, spec, stem, backend, work, name, try_fanout=not strip_pours,
                krt_backend=krt_backend)
            # Post-route F.Cu local-power-pour islands (recipe-driven): join a no-
            # exposed-pad IC's fine-pitch power pads into one connected island so they
            # reach their net without a via-in-pad (tps546c23 VOUT). Recount after.
            lpp = _apply_local_power_pours(routed, spec, stem, KiCadCli()) if not strip_pours else []
            if lpp:
                after = _count_unrouted(routed, KiCadCli())
            png = out / f"{name}.png"
            render_pcb(routed if routed.exists() else placed, png, dpi=300, crop=True)
            mark = "✅ fully routed" if after == 0 else f"⚠ {after} unrouted"
            stack = f"{layers}L{'+planes' if not strip_pours else ''}"
            via = f" · {variant}" if variant != "baseline" else ""
            via += f" · F.Cu pour:{'+'.join(lpp)}" if lpp else ""
            drc_mark = (f"🛑 {n_pl} PLACEMENT short(s)" if n_pl
                        else "DRC-clean placement")
            drc_note = f" · {n_fp} synthetic-footprint short(s)" if n_fp else ""
            index.append(f"## {name} — {note}\nqual={qual:.3f} seed={seed} · {stack}{via} · "
                         f"unrouted {before}→**{after}** {mark}\n\nplaced DRC: "
                         f"**{drc_mark}**{drc_note}"
                         + ("".join(f"\n  - `{s}`" for s in pl_samples) if pl_samples else "")
                         + f"\n\n![{name}]({png.name})\n")
            print(f"  {name:11} {stack:9} routed {before}→{after}  {mark}  [{variant}]  "
                  f"· placed {drc_mark}{drc_note}  → {png}", flush=True)
            if n_pl:
                print(f"    🛑 {name}: {n_pl} placement short(s) on the placed board — "
                      f"a clustering regression. First: {pl_samples[0]}", file=sys.stderr)
            done += 1
        except Exception as e:
            print(f"  {name:11} SKIP — {type(e).__name__}: {str(e)[:90]}", flush=True)
            index.append(f"## {name} — {note}\nSKIPPED: {type(e).__name__}: {str(e)[:120]}\n")
            traceback.print_exc(file=sys.stderr)
        (out / "INDEX.md").write_text("\n".join(index))   # incremental — survives a kill
    print(f"\n{done}/{len(parts)} routed → {out}/INDEX.md")


if __name__ == "__main__":
    main(set(sys.argv[1:]))
