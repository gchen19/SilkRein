"""#406 (Stage 2 of #365) — a declared cluster motif is an instruction, not a hope.

A spec's ``clusters`` block may say ``"motif": "<name>"`` (``"anchor"`` optional) on a
cluster. Stage 1 (:mod:`.declared_motif_check`) only reported, after the build, whether
the recognizers agreed. This module makes the declaration bind, in three places:

1. **Before the build** — :func:`declared_preconditions` (a pure function: no placement,
   no file) runs the declared motif's OWN recognizer (its ``detect``) on the parsed
   circuit and asks whether it finds an instance on the cluster's parts.
   :func:`refuse_inapplicable` raises the first failure as
   :class:`~silkroute.core.sch_build_error.SchematicBuildError` with code
   ``motif_not_applicable``. ``check_spec`` (#366) can call the same function to report
   the finding without a build.
2. **Inside the Layer-2 pass** — ``layer2_templates/declared.py``: another recognizer may
   not place a declared cluster's parts.
3. **After lever selection** — :func:`honour_declared`: when the shipped build still
   leaves a steerable declaration ``not_engaged`` or ``foreign`` (a lever such as the
   comb planner, the coupled mirror or the connector-IC compaction took the parts — the
   path a netlist forecast cannot see), the build is redone without the levers that
   held them. If no such build applies the motif, the build is refused. Of the builds
   that apply it, one with a part or text in an IC's pin-label strip is rejected, the
   caps are fanned out when every one is, and the best by the production lex ships
   (#427).

Only the motifs in :data:`~.layer2_templates.declared.STEERABLE` are steered. Declaring
any other registered motif is refused up front with ``precondition:
"declaration_supported"`` — a clear "not yet", never a silent no-op.

``detail["precondition"]`` names what failed, machine-readably:

``declaration_supported``
    the motif is registered but a declaration cannot steer it yet;
``part_kinds``
    the cluster lacks the part kinds the motif is built from (``need`` / ``have``);
``instance_on_parts``
    the part kinds are there, but the recognizer finds no instance on these parts — the
    nets do not connect them the way the motif needs (``instances_elsewhere`` lists
    where the recognizer does find one);
``anchor``
    the recognizer finds the motif on these parts, but not on the declared anchor
    (``anchors_found``);
``survives_levers``
    the motif applies before placement, but no lever combo the build tried leaves it
    owning its parts (``tried`` / ``holders``).

A spec with no declared motif never reaches any of this (every entry point returns
before parsing anything), so its emit is byte-identical.
"""
from __future__ import annotations

import contextlib
import dataclasses

from silkroute.core.sch_build_error import SchematicBuildError

from .layer2_templates.declared import STEERABLE, real_ref

#: Levers that take parts away from the Layer-2 recognizers, by the template name the
#: engagement report gives the parts they hold (``comb`` …). Dropped first when one of
#: them is named as a holder of a declared cluster's part.
HOLDER_LEVER = {
    "comb": "comb_planner",
    "coupled_mirror": "coupled_mirror",
    "lane_arbiter": "lane_arbiter",
    "multi_channel_repeat": "multi_channel_repeat",
    "quad_ic_carrier": "quad_ic_carrier",
    "stat_fanout": "stat_fanout",
}
#: Every lever that places parts outside the recognizers — including the ones that do
#: not report what they hold (``connector_ic_compact`` puts the caps it compacts on the
#: decoupler's exclusion list and records no engagement). Dropped second.
OWNING_LEVERS = frozenset(HOLDER_LEVER.values()) | {"connector_ic_compact", "current_mirror"}

#: The part kinds each steerable motif is built from — a NECESSARY condition only. The
#: recognizer decides applicability; this table only explains a refusal (``part_kinds``)
#: and can never make a declaration pass that the recognizer rejects.
KIND_NEEDS: dict[str, dict[str, int]] = {
    "decoupler": {"C": 1},
    "ferrite_bead_pi": {"L": 1, "C": 2},
    "lc_output_filter": {"L": 1, "C": 1},
    "opamp_integrator": {"opamp": 1, "R": 1, "C": 1},
    "opamp_inverting": {"opamp": 1, "R": 2},
    "opamp_mfb": {"opamp": 1, "R": 2, "C": 2},
    "opamp_noninverting": {"opamp": 1, "R": 2},
    "por_rc": {"R": 1, "C": 1},
    "rc_highpass": {"R": 1, "C": 1},
    "rc_lowpass": {"R": 1, "C": 1},
}

_HINT = {
    "declaration_supported": "drop 'motif' from the cluster (it stays a page group), or "
                             "declare one of the supported motifs",
    "part_kinds": "list the parts the motif is made of in the cluster, or drop 'motif'",
    "instance_on_parts": "check the nets between the cluster's parts, or declare the motif "
                         "the parts actually form",
    "anchor": "set 'anchor' to one of anchors_found, or drop it",
    "survives_levers": "drop 'motif', or give the cluster's parts their own sheet",
}


def declares_motif(spec) -> bool:
    """Cheap test on the raw spec dict: does any cluster declare a motif?"""
    raw = spec.get("clusters") if isinstance(spec, dict) else None
    return isinstance(raw, list) and any(isinstance(c, dict) and c.get("motif") for c in raw)


# --- the pure precondition test -------------------------------------------------------

def _prepare(spec: dict):
    """``(circuit, catalog, parts)`` as the pipeline's prepare stage makes them, without
    counting a pipeline run."""
    from silkroute.parts.authoring.pcb.spec_parse import parse_spec

    from ..sch.multi_unit_instances import _expand_multi_unit_instances
    from . import pin_pose
    from ._util import _assign_extra_units, _catalog_for
    from .diagnostics import Diagnostics
    from .glue_options import _RunOptions
    from .glue_stages_frame import _maybe_synth_ic_symbols
    from .spec_canon import canonicalize_spec_order

    opts = _RunOptions()
    spec = canonicalize_spec_order(spec)
    spec = pin_pose.inject(spec, opts.pin_pose)
    spec = _maybe_synth_ic_symbols(spec, opts.synth_ic_symbols, Diagnostics())
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    circuit, _alias = _expand_multi_unit_instances(circuit, catalog)
    parts = {p.ref: p for p in circuit.parts}
    _assign_extra_units(parts, circuit, catalog)
    return circuit, catalog, parts


def _context(circuit, catalog, parts):
    from ..sch.geometry import pin_world_position
    from .layer2_templates import TemplateContext

    def pin_world(ref, pad):
        try:
            return pin_world_position(parts[ref], pad, catalog)
        except Exception:
            return None

    return TemplateContext(circuit=circuit, catalog=catalog, part_at=dict(parts),
                           pin_world=pin_world,
                           symbol_of=lambda r: parts[r].symbol if r in parts else None)


def part_kind(part, catalog) -> str:
    """``R`` / ``C`` / ``L`` (inductor or bead) / ``opamp`` / ``other``."""
    from ._util import _lib_id
    from .layer2_templates.opamp_buffer import _gate_roles
    lib = _lib_id(part) or ""
    name = lib.split(":", 1)[-1]
    if lib.startswith("Device:R") and not lib.startswith("Device:Resonator"):
        return "R"
    if lib.startswith("Device:C") and not lib.startswith("Device:Crystal"):
        return "C"
    if (lib.startswith("Device:L") and not lib.startswith("Device:LED")) or "Ferrite" in name:
        return "L"
    if len(_gate_roles(catalog, lib, 1)) == 3:     # it catches a catalog miss itself
        return "opamp"
    return "other"


def _kinds(cluster, parts: dict, catalog) -> dict[str, int]:
    have: dict[str, int] = {}
    for ref in cluster.parts:
        part = parts.get(ref) or next((p for r, p in parts.items() if real_ref(r) == ref), None)
        if part is None:
            continue
        k = part_kind(part, catalog)
        have[k] = have.get(k, 0) + 1
    return dict(sorted(have.items()))


def _touches(m) -> set[str]:
    return {real_ref(r) for r in m.member_refs} | {real_ref(m.anchor.ref)}


def assess(cluster, matches, kinds: dict[str, int]) -> dict | None:
    """The first failed precondition of ``cluster``'s declared motif given its
    recognizer's ``matches`` on the sheet, as ``detail`` (module docstring), or ``None``
    when it holds."""
    motif = cluster.motif
    if motif not in STEERABLE:
        return {"precondition": "declaration_supported", "supported": sorted(STEERABLE)}
    want = set(cluster.parts)
    touching = [m for m in matches if _touches(m) & want]
    if not touching:
        need = KIND_NEEDS.get(motif, {})
        short = {k: n for k, n in need.items() if kinds.get(k, 0) < n}
        if short:
            return {"precondition": "part_kinds", "need": dict(need), "have": kinds,
                    "short": short}
        return {"precondition": "instance_on_parts", "have": kinds,
                "instances_elsewhere": sorted(
                    {f"{motif}:{real_ref(m.anchor.ref)}" for m in matches})}
    if cluster.anchor is not None and not any(
            real_ref(m.anchor.ref) == cluster.anchor for m in touching):
        return {"precondition": "anchor", "anchor": cluster.anchor,
                "anchors_found": sorted({real_ref(m.anchor.ref) for m in touching})}
    return None


def finding(cluster, failed: dict, *, sheet=None) -> dict:
    """One ``motif_not_applicable`` finding: the error's ``as_dict()`` shape."""
    return _error(cluster, failed, sheet=sheet).as_dict()


def _error(cluster, failed: dict, *, sheet=None) -> SchematicBuildError:
    pre = failed["precondition"]
    why = {
        "declaration_supported": f"a declaration cannot steer {cluster.motif!r} yet",
        "part_kinds": f"the parts lack {failed.get('short')} (have {failed.get('have')})",
        "instance_on_parts": "its recognizer finds no instance on these parts",
        "anchor": (f"its recognizer finds it anchored on {failed.get('anchors_found')}, "
                   f"not on {cluster.anchor!r}"),
        "survives_levers": "no lever combo leaves it owning its parts",
    }[pre]
    msg = (f"cluster {cluster.name!r} declares motif {cluster.motif!r} on "
           f"{list(cluster.parts)}, but {why} (precondition {pre!r})")
    return SchematicBuildError(
        "motif_not_applicable", msg, sheet=sheet, parts=cluster.parts,
        detail={"cluster": cluster.name, "motif": cluster.motif, "anchor": cluster.anchor,
                **failed},
        hint=_HINT[pre])


def declared_preconditions(spec: dict) -> list[dict]:
    """Every declared motif of ``spec`` whose precondition fails, as findings (the
    ``SchematicBuildError.as_dict()`` shape); ``[]`` when all hold. Pure: parses the
    spec and runs each declared motif's own recognizer on it, at the spec's positions —
    no placement, no build, no file. Each sheet of a multi-sheet spec should be passed
    on its own slice, as the build runs Layer-2 per sheet."""
    if not declares_motif(spec):
        return []
    circuit, catalog, parts = _prepare(spec)
    declared = [c for c in circuit.clusters if c.motif]
    if not declared:
        return []
    from .layer2_templates import iter_primitives
    prims = {p.name: p for p in iter_primitives()}
    ctx = _context(circuit, catalog, parts)
    out: list[dict] = []
    cache: dict[str, list] = {}
    for c in declared:
        matches: list = []
        if c.motif in STEERABLE and c.motif in prims:
            if c.motif not in cache:
                cache[c.motif] = list(prims[c.motif].detect(ctx) or ())
            matches = cache[c.motif]
        failed = assess(c, matches, _kinds(c, parts, catalog))
        if failed is not None:
            out.append(finding(c, failed))
    return out


def refuse_inapplicable(spec: dict) -> None:
    """Raise the first :func:`declared_preconditions` finding."""
    for f in declared_preconditions(spec):
        raise SchematicBuildError(
            f["code"], f["message"], sheet=f["sheet"], parts=f["parts"], nets=f["nets"],
            detail=f["detail"], hint=f["hint"])


# --- a holder that already draws the motif ----------------------------------------------

#: How near a held cap's supply pin must be drawn to the IC supply pin it decouples.
#: Two ways count, the two ways the corpus draws a bypass cap at its pin:
#:
#: * WIRED — one connected run of the net's own wires joins the cap's supply pin tip to
#:   the IC pin tip, and the tips are at most :data:`DECAP_WIRED_MM` apart (Manhattan).
#:   This is the comb tooth, the coupled-mirror decap row and the connector-IC
#:   compaction (measured 17.8-27.9 mm on mcu_quad_decoupling's comb, 20.3 mm on
#:   ams1117's compaction);
#: * GLYPHED — both tips carry the net (wire / power symbol / label) and lie at most
#:   :data:`DECAP_GLYPH_MM` apart (Euclidean): the decoupler snap's own drawing.
#:
#: ``tests/test_declared_motif_steer_406.py`` checks the test against every cap the
#: ``decoupler`` recognizer itself draws on the corpus fixtures it runs.
DECAP_WIRED_MM = 38.1
DECAP_GLYPH_MM = 22.86
_TOUCH_MM = 0.01


def _on(xy, pt) -> bool:
    return abs(xy[0] - pt[0]) <= _TOUCH_MM and abs(xy[1] - pt[1]) <= _TOUCH_MM


def _on_segment(pt, a, b) -> bool:
    (x0, y0), (x1, y1) = a, b
    if abs(x0 - x1) <= _TOUCH_MM:
        return abs(pt[0] - x0) <= _TOUCH_MM and min(y0, y1) - _TOUCH_MM <= pt[1] <= max(
            y0, y1) + _TOUCH_MM
    if abs(y0 - y1) <= _TOUCH_MM:
        return abs(pt[1] - y0) <= _TOUCH_MM and min(x0, x1) - _TOUCH_MM <= pt[0] <= max(
            x0, x1) + _TOUCH_MM
    return _on(pt, a) or _on(pt, b)


def attached(geometry, net: str, pt) -> bool:
    """Is the pin tip ``pt`` drawn into ``net`` on the sheet — a wire of the net through
    or ending on it, or a power symbol / label of the net standing on it?"""
    if any(w.net == net and _on_segment(pt, w.a, w.b) for w in geometry.wires):
        return True
    if any(ps.net == net and _on(ps.at, pt) for ps in geometry.power_symbols):
        return True
    return any(lab.net == net and _on(lab.at, pt) for lab in geometry.labels)


def wired_together(geometry, net: str, a, b) -> bool:
    """Do the drawn wires of ``net`` join ``a`` to ``b`` in one connected run (segments
    meeting end to end or end on segment)?"""
    segs = [(w.a, w.b) for w in geometry.wires if w.net == net]
    start = [i for i, (p, q) in enumerate(segs) if _on_segment(a, p, q)]
    seen, todo = set(start), list(start)
    while todo:
        p, q = segs[todo.pop()]
        if _on_segment(b, p, q):
            return True
        for k, (r, t) in enumerate(segs):
            if k not in seen and (_on_segment(p, r, t) or _on_segment(q, r, t)
                                  or _on_segment(r, p, q) or _on_segment(t, p, q)):
                seen.add(k)
                todo.append(k)
    return False


def drawn_as_decoupler(cap: str, circuit, parts: dict, catalog, geometry) -> dict | None:
    """The structural + geometric test (#406): ``cap`` is drawn as a decoupler on the
    shipped sheet when it is a two-pin cap with one pin on ground and the other on a net
    ``N`` that reaches a pin of a part with three or more pins (the consumer IC), both its
    pins are drawn into their nets (:func:`attached`), and its supply pin is drawn AT one
    such IC pin — wired to it or glyphed beside it (see :data:`DECAP_WIRED_MM`). Returns
    the evidence (``ic``, ``pin``, ``net``, ``how``, ``distance_mm``), or ``None``."""
    from ..sch.geometry import pin_world_position
    nodes = [(n.name, str(pad)) for n in circuit.nets for r, pad in n.nodes
             if real_ref(r) == cap]
    part = next((p for r, p in parts.items() if real_ref(r) == cap), None)
    if part is None or len(nodes) != 2 or part_kind(part, catalog) != "C":
        return None
    gnd = [x for x in nodes if _is_ground_net(x[0])]
    sup = [x for x in nodes if not _is_ground_net(x[0])]
    if len(gnd) != 1 or len(sup) != 1:
        return None
    (net, pad), (gnet, gpad) = sup[0], gnd[0]
    try:
        tip, gtip = pin_world_position(part, pad, catalog), pin_world_position(part, gpad, catalog)
    except Exception:  # an unresolvable pin is not drawn as anything
        return None
    if not (attached(geometry, net, tip) and attached(geometry, gnet, gtip)):
        return None
    pins_of: dict[str, int] = {}
    for n in circuit.nets:
        for r, _p in n.nodes:
            pins_of[real_ref(r)] = pins_of.get(real_ref(r), 0) + 1
    best = None
    for n in circuit.nets:
        if n.name != net:
            continue
        for r, ic_pad in n.nodes:
            if real_ref(r) == cap or pins_of.get(real_ref(r), 0) < 3 or r not in parts:
                continue
            try:
                at = pin_world_position(parts[r], str(ic_pad), catalog)
            except Exception:
                continue
            man = abs(at[0] - tip[0]) + abs(at[1] - tip[1])
            euc = ((at[0] - tip[0]) ** 2 + (at[1] - tip[1]) ** 2) ** 0.5
            if man <= DECAP_WIRED_MM and wired_together(geometry, net, tip, at):
                how, d = "wired", man
            elif euc <= DECAP_GLYPH_MM and attached(geometry, net, at):
                how, d = "glyphed", euc
            else:
                continue
            if best is None or d < best["distance_mm"]:
                best = {"ic": real_ref(r), "pin": str(ic_pad), "net": net, "how": how,
                        "distance_mm": round(d, 2)}
    return best


def _is_ground_net(name) -> bool:
    from ._util import _is_ground
    return _is_ground(name)


def _holder_of(row: dict, ref: str, combo: dict) -> str:
    """Who holds ``ref``: the engagement report's holder, else the part-owning lever the
    build ran with (the connector-IC compaction reports no engagement)."""
    hs = (row.get("foreign") or {}).get(ref)
    if hs:
        return hs[0].split(":", 1)[0]
    on = sorted(k for k in OWNING_LEVERS if combo.get(k))
    return on[0] if len(on) == 1 else "unreported"


def satisfy_by_holders(spec: dict, res) -> None:
    """Rewrite, in place, each declared ``decoupler`` row of ``res`` that a lever holds but
    draws as a decoupler (:func:`drawn_as_decoupler` on every cap the decoupler does not
    own): ``status: "applied"`` with ``via`` naming the holder and ``drawn`` the
    evidence. The sheet is not touched — a declaration never makes a sheet worse than the
    undeclared build. Only ``decoupler`` has such holders today: the levers that place
    other motifs' parts (``stat_fanout``, ``lane_arbiter``, ``quad_ic_carrier``) draw a
    different structure, so those keep the drop-and-rebuild."""
    rows = (getattr(res, "layer2", None) or {}).get("declared_motifs") or ()
    todo = [r for r in rows if r.get("motif") == "decoupler"
            and r.get("status") in ("not_engaged", "foreign", "partial")]
    if not todo:
        return
    circuit, _catalog, _parts = _prepare(spec)
    combo = dict((getattr(res, "lever_selection", None) or {}).get("combo") or {})
    for r in todo:
        # A cap the decoupler posed and a lever then re-placed is in both ``owned`` and
        # ``foreign``: the lever's drawing is the one that ships.
        held = [ref for ref in r.get("parts") or ()
                if ref in (r.get("foreign") or {}) or ref not in set(r.get("owned") or ())]
        holders = {ref: _holder_of(r, ref, combo) for ref in held}
        if any(h not in HOLDER_LEVER and h not in OWNING_LEVERS for h in holders.values()):
            continue                  # a recognizer took the cap as something else
        drawn = {ref: drawn_as_decoupler(ref, circuit, res.parts, res.catalog, res.geometry)
                 for ref in held}
        if not held or any(v is None for v in drawn.values()):
            continue
        via = sorted(set(holders.values()))
        r.update(status="applied", steered=True, via=via[0] if len(via) == 1 else via,
                 drawn=drawn, foreign={}, missing=[],
                 detail=(f"cluster {r['cluster']!r}: decoupler applied via "
                         f"{', '.join(via)} — " + "; ".join(
                             f"{ref} at {d['ic']}.{d['pin']} ({d['net']}, "
                             f"{d['distance_mm']} mm)" for ref, d in drawn.items())))


# --- after lever selection ------------------------------------------------------------

def _unmet(res) -> list[dict]:
    rows = (getattr(res, "layer2", None) or {}).get("declared_motifs") or ()
    return [r for r in rows
            if r.get("motif") in STEERABLE and r.get("status") in ("not_engaged", "foreign")]


def _fallbacks(combo: dict, unmet: list[dict]) -> list[dict]:
    """Combos to try, in order: ``combo`` without the levers named as holders, then
    without every part-owning lever, then the default build."""
    named = {HOLDER_LEVER[h.split(":", 1)[0]]
             for r in unmet for hs in (r.get("foreign") or {}).values() for h in hs
             if h.split(":", 1)[0] in HOLDER_LEVER}
    out: list[dict] = []
    for drop in (named, OWNING_LEVERS):
        cand = {k: v for k, v in combo.items() if k not in drop}
        if cand != combo and cand not in out:
            out.append(cand)
    if {} not in out and combo:
        out.append({})
    return out


def _relay_combos(combo: dict, unmet: list[dict]) -> list[dict]:
    """Every combo the re-lay builds (#427): :func:`_fallbacks`, then the first fallback
    with each of its remaining levers dropped in turn — the combos one lever away from
    the least change, which the first-that-passes rule never looked at."""
    out = _fallbacks(combo, unmet)
    if out and len(out[0]) > 1:
        for lever in sorted(out[0]):
            cand = {k: v for k, v in out[0].items() if k != lever}
            if cand not in out:
                out.append(cand)
    return out


#: The private build flag the fan-out repair runs with (``_RunOptions._decap_fan_out``).
FAN_OUT = "_decap_fan_out"


def _sheet_judge(spec: dict):
    """``judge(res) -> (intrusions, key)`` for :func:`honour_declared`: the shipped
    sheet's pin-label-strip intrusions (:mod:`.pin_label_strip`) and its rank — the
    serialized production lex lever selection ranks by, then the honest area."""
    from .pin_label_strip import sheet_intrusions
    from .scoring import _honest_lex_area, _serialized_lex
    circuit = _prepare(spec)[0]

    def judge(res):
        lex = _serialized_lex(res, circuit)
        try:
            area = round(float(_honest_lex_area(res)[1]), 3)
        except Exception:      # an unmeasurable area ranks last among equal lexes
            area = float("inf")
        return sheet_intrusions(res), (tuple(lex) if lex is not None else (99,) * 4, area)
    return judge


def honour_declared(spec: dict, res, rebuild, *, combo: dict | None, explicit: bool,
                    judge=None):
    """``res`` when every steerable declaration owns its parts; else a re-laid build,
    with ``lever_selection["declared_motif_override"]`` saying what was dropped. An
    ``explicit`` lever combo (the caller passed levers) is not second-guessed. Raises
    ``motif_not_applicable`` / ``survives_levers`` when no combo applies the motif.

    The re-lay (#427) builds every combo of :func:`_relay_combos` (``rebuild(combo,
    fan_out=False) -> RunResult``) and keeps those that apply every declaration. Each is
    judged (``judge(res) -> (intrusions, key)``, :func:`_sheet_judge` by default): one
    with a part, caption or label drawn in an IC's pin-label strip is rejected, and the
    best of the rest by ``key`` ships (ties: the earlier combo). When every one is
    rejected, the same combos are rebuilt with the decoupling caps fanned out
    (``fan_out=True``) and judged again. When those are all rejected too, the build
    with the fewest intrusions ships and the override says so: ``clean: False``, the
    intrusions under ``overlaps`` and a ``warning`` line — never silently."""
    unmet = _unmet(res)
    if not unmet:
        return res
    base = dict(combo or {})
    cands = [] if explicit else _relay_combos(base, unmet)
    tried, built = [base, *cands], []
    for fan in (False, True):
        if fan and not built:
            break                       # nothing applies the motif: fanning cannot help
        for order, cand in enumerate(cands):
            again = rebuild(cand, fan_out=fan)
            if _unmet(again):
                unmet = _unmet(again) or unmet
                continue
            judge = judge or _sheet_judge(spec)
            hits, key = judge(again)
            built.append({"combo": dict(cand, **({FAN_OUT: True} if fan else {})),
                          "res": again, "hits": hits, "key": key, "order": order})
        if any(not b["hits"] for b in built):
            break
    if not built:
        r = unmet[0]
        cluster = _RowCluster(r["cluster"], tuple(r.get("parts") or ()), r.get("motif"),
                              r.get("anchor"))
        raise _error(cluster, {"precondition": "survives_levers", "status": r.get("status"),
                               "holders": r.get("foreign") or {},
                               "tried": tried, "explicit_levers": explicit})
    pick = min(built, key=lambda b: (len(b["hits"]), b["key"], FAN_OUT in b["combo"],
                                     b["order"]))
    return _stamp_override(res, pick, built, base, unmet)


def _stamp_override(res, pick: dict, built: list[dict], base: dict, unmet: list[dict]):
    """``pick``'s build with ``lever_selection["declared_motif_override"]`` written."""
    again, cand = pick["res"], pick["combo"]
    to = {k: v for k, v in cand.items() if k != FAN_OUT}
    over = {"from": base, "to": to, "dropped": sorted(set(base) - set(to)),
            "clusters": [r["cluster"] for r in unmet],
            "fan_out": FAN_OUT in cand, "clean": not pick["hits"],
            "overlaps": pick["hits"],
            "candidates": [{"combo": b["combo"], "lex": list(b["key"][0]),
                            "area": b["key"][1], "overlaps": len(b["hits"])} for b in built]}
    if pick["hits"]:
        what = sorted({f"{h['of'] or h['item']} in {h['ic']}'s {h['side']} pin labels"
                       for h in pick["hits"]})
        over["warning"] = (f"declared motif re-lay: no candidate sheet is clear of the "
                           f"IC pin-label strips ({len(built)} tried); shipped the one "
                           f"with the fewest overlaps: " + "; ".join(what))
    sel = dict(getattr(res, "lever_selection", None) or {})
    # The combo carries the fan-out flag, so a rebuild from it (SR-3275's pinned build)
    # draws this sheet again.
    again.lever_selection = {**sel, "combo": dict(cand), "declared_motif_override": over}
    return again


def relay_warnings(lever_selection: dict | None) -> list[str]:
    """The build warning a re-lay that could not clear the pin-label strips leaves
    (``[]`` otherwise)."""
    over = (lever_selection or {}).get("declared_motif_override") or {}
    return [over["warning"]] if over.get("warning") else []


def steer_result(spec: dict, res, kwargs: dict, *, combo: dict | None, explicit: bool):
    """:func:`honour_declared` for ``run_on_spec``: a rebuild is the build
    ``_auto_select_levers`` ships for a combo — one pass, then ``ship_build`` — with the
    caller's context kwargs. ``res`` itself when the spec declares no motif."""
    if not declares_motif(spec):
        return res
    from .glue import CONTEXT_KWARGS, _run_once
    from .selection import ship_build
    ctx = {k: v for k, v in kwargs.items()
           if k in CONTEXT_KWARGS and k != "lever_budget_seconds" and v}
    if "hex_label_nets" in ctx:
        ctx["hex_label_nets"] = frozenset(ctx["hex_label_nets"])

    def rebuild(cand: dict, *, fan_out: bool = False):
        kw = {**cand, **({FAN_OUT: True} if fan_out else {}), **ctx}
        out = ship_build(spec, _run_once(spec, **kw), **kw)
        satisfy_by_holders(spec, out)
        return out

    satisfy_by_holders(spec, res)
    return honour_declared(spec, res, rebuild, combo=combo, explicit=explicit)


@dataclasses.dataclass(frozen=True)
class _RowCluster:
    name: str
    parts: tuple
    motif: str | None
    anchor: str | None


@contextlib.contextmanager
def on_sheet(sheet: str | None):
    """Name ``sheet`` on a :class:`SchematicBuildError` raised inside, when it names none
    (the engine runs one sheet at a time and does not know which one it is)."""
    try:
        yield
    except SchematicBuildError as exc:
        if exc.sheet is None:
            exc.sheet = sheet
        raise
