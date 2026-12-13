"""Corpus eval + per-cluster netlist-gap diagnostic for the U2/U4/U5 motif-coverage work.
Builds the toy + the four solar_charger clusters (u2/u3/u4/u5) through `fanout_place` and reports
each one's AUTO lex + netlist health. With `diag` it also prints, per cluster, the analyze plan
(handled items vs deferred), and the netlist diff (spec_only / emit_only partitions) so the missing
coverage is explicit.

    cd kicad_mcp && .venv/bin/python ../experiments/greenfield_sch/_eval_corpus.py [diag]
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.authoring.sch_gd.ir import Geometry

from harness import measure, electrical
from auto import analyze
from motif_blocks import fanout_place
import build_u3_blocks as U3
import build_blocks_toy as TOY
import _oracle as O

SER_KW = dict(paper="A4", center_on_page=True, relocate_crossing_stubs=True, horizontal_fields=True)
RENDERS = HERE / "renders"
FIX = (("cluster_u2", "U2"), ("cluster_u3", "U3"), ("cluster_u4", "U4"), ("cluster_u5", "U5"))


def _load(cluster):
    p = HERE / "_validate_solar_clusters_2026-06-20.py"
    sm = importlib.util.spec_from_file_location("_v", p)
    mod = importlib.util.module_from_spec(sm)
    sm.loader.exec_module(mod)
    return mod.build_subspec(cluster, reconcile=True)[0]


# The relocator's candidate nudges for a raked block (dslot mm along the edge, dlane mm outward). UP
# (negative dslot, away from a divider it fanned into) first, then small down/lane shifts; the search
# keeps only a nudge that lowers the production score (improvement-or-no-op, netlist-gated).
_RELO_DSLOT = (-2.54, -5.08, -7.62, -10.16, 2.54, 5.08)
_RELO_DLANE = (0.0, 6.35)


def _relocate_raked_build(spec, ic_ref, base):
    """The block-RELOCATOR (the kickoff's "relocator block-slot search"): build with ``base``, find any
    single-body block whose body a FOREIGN wire RAKES (the U3 R1 ILIM pull, fanned DOWN into the
    divider's TS_BIAS top-tap corridor so its leg can only hug R1's edge), and search a small set of
    ``block_offsets`` nudges that lift it clear. Each candidate is scored by ``_oracle.score_placement``
    — the SAME ``(netlist_broken, lex, clutter)`` the oracle uses — so the relocation is kept only when
    it lowers the production lex netlist-whole (improvement-or-no-op vs ``base``). Greedy per culprit,
    accumulating offsets. Returns ``_build_geom``'s 6-tuple for the winning build (``base`` itself when
    nothing rakes or no nudge helps)."""
    from motif_blocks import _raked_block_refs, _item_primary_ref
    diag_spec = parse_spec(spec, strict=False)
    best_build = _build_geom(spec, ic_ref, base)
    geom, parts, cat, _plan, items, _deferred = best_build
    cand_refs = [r for r in (_item_primary_ref(it) for it in items) if r]
    culprits = _raked_block_refs(geom, parts, cat, cand_refs)
    if not culprits:
        return best_build
    best_score, _ = O.score_placement(geom, parts, cat, diag_spec, netlist_spec=spec)
    offsets = {}
    for ref in culprits:
        local_best, local_pick = best_score, None
        for dslot in _RELO_DSLOT:
            for dlane in _RELO_DLANE:
                trial = dict(offsets, **{ref: (dslot, dlane)})
                cand = _build_geom(spec, ic_ref, dict(base, block_offsets=trial))
                score, _ = O.score_placement(cand[0], cand[1], cand[2], diag_spec, netlist_spec=spec)
                if score < local_best:
                    local_best, local_pick = score, (trial, cand)
        if local_pick is not None:
            offsets, best_build = local_pick
            best_score = local_best
    return best_build


def _build_geom(spec, ic_ref, strategy):
    """One placement build (fresh parts) for the given ``strategy``. Returns (geom, parts, cat,
    plan, items, deferred) — re-parses so the oracle can build each candidate independently."""
    if strategy.get("relocate_raked"):
        base = {k: v for k, v in strategy.items() if k != "relocate_raked"}
        return _relocate_raked_build(spec, ic_ref, base)
    circ = parse_spec(spec, strict=False)
    cat = _catalog_for(circ, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circ.parts}
    geom = Geometry(sheet="/")
    geom.part_poses[ic_ref] = (tuple(parts[ic_ref].at_mm), parts[ic_ref].rotation_deg)
    plan = analyze(spec, parts, cat)[0][ic_ref]
    items, deferred = U3._items(plan, spec)
    fanout_place(geom, parts, cat, ic_ref, items, strategy=strategy)
    U3.place_deferred(geom, parts, cat, ic_ref, deferred)
    U3._place_loose_connectors(geom, parts, cat, spec)
    U3.bind_rail_remnants(geom, parts, cat, ic_ref, spec)
    # Route the vconf legs that fanout_place stashed (route_vconf="last") LAST — now every motif's
    # copper is down, so the 2-D router sees the full obstacle set (the deferred buck/indicator wires
    # the per-edge route_vconf shorted on). Pass ``circ`` so foreign wires are found by GEOMETRIC net
    # identity, not the unreliable wire.net name. No-op when the knob is off / nothing stashed.
    from motif_blocks import route_deferred_legs
    route_deferred_legs(geom, parts, cat, circ)
    return geom, parts, cat, plan, items, deferred


# The strategies the oracle searches per IC. FIRST is the current default (ties keep it), so an
# oracle build is a strict improvement-or-no-op over the hand-tuned placer.
STRATEGIES = [{"divider_lane": "deepest"}, {"divider_lane": "base"},
              {"divider_lane": "deepest", "route_legs": True},
              # ASSIGNMENT search — within-half lane order (the placement bottleneck lever).
              {"divider_lane": "deepest", "lane_order": "pin"},
              {"divider_lane": "deepest", "lane_order": "reach_desc"},
              {"divider_lane": "deepest", "lane_order": "net_priority"},
              {"divider_lane": "deepest", "lane_order": "net_priority", "route_legs": True},
              # De-densification (first measured lever): vconf legs to the OUTERMOST lanes, off the fan's
              # shallow legs. Small oracle-gated win on U3 (soft 5->4, cosmetic 13->11, netlist-whole);
              # net-negative on U5 so the per-cluster oracle keeps default there. Lethal mass unmoved —
              # lane ORDER can't move the collinear-column / out-of-scope-buck crossings (needs block
              # RELOCATION, the bigger build).
              {"divider_lane": "deepest", "lane_order": "conflict_outer"},
              {"divider_lane": "deepest", "lane_order": "conflict_outer", "route_legs": True},
              # Block-RELOCATION leg placer: place vconf legs in a post-pass, searching each leg's
              # vertical lane for the column with zero shorts + fewest perpendicular crossings. Big
              # netlist-whole LETHAL win (U3 7->4, U5 6->3); searched alone + with conflict_outer/route_legs.
              {"divider_lane": "deepest", "route_vconf": "relocate"},
              {"divider_lane": "deepest", "route_vconf": "relocate", "route_legs": True},
              {"divider_lane": "deepest", "route_vconf": "relocate", "lane_order": "conflict_outer"},
              {"divider_lane": "deepest", "route_vconf": "relocate", "lane_order": "conflict_outer",
               "route_legs": True},
              # The block-RELOCATOR: the prior winner + a post-pass that lifts a raked single-body block
              # (U3 R1 ILIM pull, hugged by the divider's TS_BIAS leg) clear of the foreign corridor,
              # scored by the same oracle (netlist-gated). U3 (0,2,5,7) -> (0,0,5,7); no-op where nothing
              # rakes (every other cluster), so byte-identical there.
              {"divider_lane": "deepest", "route_vconf": "relocate", "lane_order": "conflict_outer",
               "route_legs": True, "relocate_raked": True},
              # Relocator + the co-pin decap BANK (C2/C3 PMID parallel comb). The bank's caps sit a
              # bus-length off PMID (the crowded pin can't host an adjacent bank) so it trips
              # critical_attach_far — a PCB-layout-intent soft the user has ENDORSED trading for the
              # clean schematic bank, so it's exempted from this candidate's RANKING lex (see _bank_exempt
              # / score_placement exempt). Reported lex still counts it honestly.
              {"divider_lane": "deepest", "route_vconf": "relocate", "lane_order": "conflict_outer",
               "route_legs": True, "relocate_raked": True, "decap_array": True,
               "array_origin": "outboard"},
              # NAMED-rail input-cap BANK with a band-local origin (u5's +5V comb: C12/C16/C17/C18 on
              # IN1/IN2). Pairs decap_array with route_vconf=relocate (u5's vconf winner) — the only
              # combo that's netlist-whole on u5 — and array_origin="band", which clears just the
              # obstacles in the comb's IN-pin ROW (C19) instead of the global extent that flings it
              # 66 mm out. Replaces the diagonal +5V staircase (overlapping glyphs + a stranded C17)
              # with one clean comb; the 2 residual banked-cap critical_attach_far are the same
              # user-endorsed bank-vs-proximity trade as the C2/C3 PMID bank (exempt from RANKING via
              # _bank_exempt, reported honestly).
              {"divider_lane": "deepest", "route_vconf": "relocate", "decap_array": True,
               "array_origin": "band"},
              # The A2 family (route the both-short VCONF crossings away) + A2b (gravity half-split) were
              # the kickoff's levers — ALL MEASURED NET-NEGATIVE, kept only as opt-in knobs (default-off,
              # byte-identical) — see A2_vconf_routing_result_2026-06-26.md. The dense U3-left / U5-right
              # regions are copper-saturated: every route through them bonds a foreign net (the router's
              # same-net exclusion is by unreliable net-NAME), so even deferred-copper-aware routing
              # (route_vconf="last") SHORTS. The crossings need a PLACEMENT change, not routing. One
              # route_vconf="last" candidate stays as the live REGRESSION CASE: it exercises the deferred
              # route_deferred_legs path and is the board the netlist-aware oracle must (and does) reject
              # as BROKEN — proof the gate works.
              {"divider_lane": "deepest", "route_vconf": "last", "route_legs": True},
              {"divider_lane": "deepest", "decap_array": True, "array_origin": "outboard"},
              {"divider_lane": "deepest", "decap_array": True, "array_origin": "outboard",
               "route_legs": True},
              {"divider_lane": "deepest", "decap_array": True, "array_origin": "near"},
              {"divider_lane": "deepest", "decap_array": True, "array_origin": "far"}]


def _bank_refs(spec, ic_ref):
    """Refs of the decap BANKS this cluster would form under ``decap_array`` — both the co-pin autonet
    comb (C2/C3 PMID) and a named-rail input-cap comb (u5's +5V C12/C16/C17/C18). Their banked caps'
    ``critical_attach_far`` is a user-endorsed bank-vs-proximity cost (the clean comb sits a bus-length
    off the crowded pins), exempt from the oracle's RANKING lex but reported honestly. Recomputed from
    the analyze plan via the SAME extractor the placer uses, over EVERY array (any >=2-cap same-rail
    group); a LONE decap keeps its proximity term."""
    from motif_blocks import _extract_decap_arrays
    circ = parse_spec(spec, strict=False)
    cat = _catalog_for(circ, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circ.parts}
    plan = analyze(spec, parts, cat)[0][ic_ref]
    items, _ = U3._items(plan, spec)
    arrays, _ = _extract_decap_arrays(parts[ic_ref], cat, items)
    return {r for a in arrays for r in a["refs"]}


def _bank_exempt(spec, ic_ref):
    """``best_strategy`` exempt factory: for a ``decap_array`` candidate, drop ``critical_attach_far``
    on the banked co-pin caps from the ranking lex (user-endorsed bank-vs-proximity trade). Every other
    candidate / violation scores normally, so the search stays improvement-or-no-op elsewhere."""
    banked = _bank_refs(spec, ic_ref)

    def factory(strat, geom, parts, cat):
        if not (strat.get("decap_array") and banked):
            return None
        return lambda v: (v.get("kind") == "critical_attach_far"
                          and bool(banked & set(v.get("items", ()))))
    return factory


def build_cluster(cluster, ic_ref, label, *, return_plan=False, oracle=False, log=None):
    spec = _load(cluster)
    if oracle:
        best, geom, parts, results = O.best_strategy(
            lambda s: _build_geom(spec, ic_ref, s)[:3], STRATEGIES,
            parse_spec(spec, strict=False), netlist_spec=spec,
            label=lambda s: ",".join(f"{k}={v}" for k, v in s.items()), log=log,
            exempt=_bank_exempt(spec, ic_ref))
        # rebuild the winner to also get plan/items/deferred for diag
        geom, parts, cat, plan, items, deferred = _build_geom(spec, ic_ref, best)
        # AUTHORITATIVE netlist backstop: the oracle's in-process netlist gate is a fast pre-filter
        # with a known blind spot (label/coincidence shorts it can miss — see _oracle._netlist_broken).
        # Verify the WINNER with the kicad-cli netlist (the real oracle) and, if it's broken, fall back
        # to the DEFAULT strategy (always netlist-whole) so an oracle build can never SHIP a shorted
        # board. The default (first) strategy is byte-identical to the non-oracle path.
        out0 = RENDERS / label
        out0.mkdir(parents=True, exist_ok=True)
        (out0 / "p.kicad_sch").write_text(serialize(geom, parts, cat, **SER_KW))
        if not electrical(out0 / "p.kicad_sch", spec, out0, "p")["netlist_ok"]:
            if log:
                log(f"    [backstop] oracle winner {best} netlist-BROKEN per kicad-cli; "
                    f"falling back to default")
            best = STRATEGIES[0]
            geom, parts, cat, plan, items, deferred = _build_geom(spec, ic_ref, best)
    else:
        geom, parts, cat, plan, items, deferred = _build_geom(spec, ic_ref, {})
    out = RENDERS / label
    out.mkdir(parents=True, exist_ok=True)
    sch = out / "p.kicad_sch"
    sch.write_text(serialize(geom, parts, cat, **SER_KW))
    m = measure(sch, parse_spec(spec, strict=False), out, "p")
    e = electrical(sch, spec, out, "p")
    if return_plan:
        return m, e, plan, items, deferred, spec, parts
    return m, e


def main(diag=False, oracle=False):
    if oracle:
        print("[oracle mode: each cluster's placement strategy chosen by wire-score search]")
    rows = []
    try:
        m, e = TOY.run("evalcorpus-toy")
        rows.append(("toy", m["lex"], e["netlist_ok"], e["shorts"], e["unconnected"]))
    except SystemExit:
        rows.append(("toy", "FAIL(gate)", False, "-", "-"))
    for cl, ic in FIX:
        try:
            res = build_cluster(cl, ic, f"evalcorpus-{ic}", return_plan=diag,
                                oracle=oracle, log=(print if oracle else None))
            m, e = res[0], res[1]
            rows.append((ic, m["lex"], e["netlist_ok"], e["shorts"], e["unconnected"]))
            if diag:
                _, _, plan, items, deferred, spec, parts = res
                print(f"\n===== {ic} netlist gap diagnostic =====")
                print(f"  plan kinds: {[a['kind'] for a in plan]}")
                print(f"  handled by blocks: {[i['kind'] for i in items]}")
                print(f"  deferred (old motifs): {[a['kind'] for a in deferred]}")
                nd = e.get("netlist_diff")
                if nd:
                    so = nd.get("spec_only", []); eo = nd.get("emit_only", [])
                    print(f"  spec_only partitions ({len(so)}):")
                    for p in so[:8]:
                        print(f"    {p}")
                    print(f"  emit_only partitions ({len(eo)}):")
                    for p in eo[:8]:
                        print(f"    {p}")
        except Exception as ex:
            import traceback
            rows.append((ic, f"ERR:{str(ex)[:40]}", False, "-", "-"))
            if diag:
                traceback.print_exc()
    print("\n==== CORPUS EVAL ====")
    tot_leth = tot_hard = 0
    for name, lex, nlok, sh, un in rows:
        flag = "" if (nlok and isinstance(lex, tuple) and lex[0] == 0) else "  <<<"
        if isinstance(lex, tuple):
            tot_leth += lex[0]; tot_hard += lex[1]
        print(f"  {name:5s} lex={str(lex):18s} netlist_ok={nlok} shorts={sh} unconn={un}{flag}")
    print(f"  ---- corpus totals: lethal={tot_leth} hard={tot_hard}")


if __name__ == "__main__":
    args = sys.argv[1:]
    main(diag="diag" in args, oracle="oracle" in args)
