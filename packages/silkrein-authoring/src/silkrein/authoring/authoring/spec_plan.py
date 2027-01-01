"""#367 — a spec pre-planner: write the build's own plan back into the spec.

``plan_spec(spec)`` returns ``{"spec": planned, "report": report}``. The planned spec
is the input with the fields the author left EMPTY filled in, each with the answer the
build would reach on its own, so a rebuild of the planned spec draws what a build of
the original draws, and an agent can read the plan, correct it and hold it fixed. An
authored value is never overwritten. Planning a planned spec changes nothing.

What it fills, and from which build function the answer comes:

``sheets``
    The build's sheet plan (``project_builder_stages._plan_sheets``: the subsystem
    partitioner, the real-estate planner, the ``sheets`` block policy). A spec with no
    part ``sheet`` that the build draws as a hierarchy gets the planned page on every
    part and a ``sheets`` block in root page order, each entry ``"split": "never"`` —
    the pages ARE the planner's answer, and ``never`` is what keeps a rebuild from
    paging them again (with ``auto`` the SR-2460 gate would re-measure each page as an
    authored sheet). A spec whose parts all name a sheet gets only the block, in the
    order the root draws them (first appearance), with no ``split``: whether the
    planner's proposed pages ship is the SR-2460 gate's call at build time, and an
    omitted ``split`` leaves it to that gate exactly as before. A flat build, or a
    spec where only some parts name a sheet (drawn flat), gets nothing.
``clusters``
    One cluster per authored ``subsystem`` (the sch_gd grouping's first source,
    ``layer3_judgment/grouping._group_parts``), on the sheet its parts sit on. A
    subsystem cut across sheets, or one whose name an authored cluster already uses,
    is skipped. ``infer_clusters=True`` also writes the Louvain grouping the build
    infers for a sheet with no ``subsystem`` (``subsystem_inference``) — only on a
    hierarchical plan: on a flat one, two or more subsystems make the partitioner page
    the design. ``motif`` + ``anchor`` are written on a cluster only where the
    checker's forecast (``spec_check_motifs``, the recognizers' own ``detect``) says
    the declaration would come back ``matched``: exactly one non-neutral motif touches
    the cluster's parts and covers all of them but those a neutral motif
    (decoupler / bypass_rail) holds. A cluster is block-sized (it is the grouping),
    so a block holding two motifs gets none. Nor does one whose motif a declaration
    cannot steer yet: the build refuses that declaration (#406).
``net_style`` / ``direction``
    ``net_style: "global"`` on each cross-sheet, non-power net with no style — what
    ``build_multi_sheet_project`` resolves an unstyled cross-sheet net to. A
    per-sheet ``direction`` on a ``hierarchical`` net whose port shape the build
    derives from pin types (``port_direction.sheet_port_shape`` source
    ``pin_types``). A global net keeps its bidirectional label (port_direction
    rule 4), so its derivable driver is reported, not written.
seed poses (``seed_poses=True`` only)
    A coarse ``at_mm`` / ``rotation_deg`` for each part with no ``at_mm`` —
    :mod:`.spec_plan_poses`. See there for what the build does with them.

    python kicad_mcp/scripts/plan_spec.py SPEC.json -o OUT.json [--seed-poses]
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
import time
import warnings

from silkrein.authoring.authoring import spec_check as _sc
from silkrein.authoring.authoring.flattened_sheets import (
    generated_root_sheet,
    mixed_sheet_warnings,
    seat_root_parts,
)
from silkrein.authoring.authoring.spec_check_motifs import forecast_motifs
from silkrein.schematic.authoring.sch.multi_unit_sheets import unify_multi_unit_sheets

ROOT = _sc.ROOT


def _section() -> dict:
    return {"filled": [], "kept": [], "skipped": []}


def _row(field: str, value, reason: str) -> dict:
    return {"field": field, "value": value, "reason": reason}


def _raw_parts(spec: dict) -> list[dict]:
    return [p for p in spec.get("parts") or () if isinstance(p, dict)]


def _first_appearance(parts) -> list:
    seen: dict = {}
    for p in parts:
        seen.setdefault(p.sheet, None)
    return list(seen)


# --- sheets ------------------------------------------------------------------

def _plan_sheets_fill(out: dict, circuit, planned, hierarchical: bool, info: dict) -> dict:
    sec = _section()
    authored = {p.sheet for p in circuit.parts}
    if out.get("sheets"):
        sec["kept"].append(_row("sheets", [e.get("name") for e in out["sheets"]
                                           if isinstance(e, dict)], "authored block"))
        return sec
    if not hierarchical:
        why = ("; ".join(mixed_sheet_warnings(circuit.parts))             # #767
               or "the build draws this design on one sheet")
        sec["skipped"].append(_row("sheets", None, why))
        return sec
    if authored == {None}:
        _write_planned_pages(out, planned, info, sec)
    else:
        _write_authored_block(out, _name_root_parts(out, circuit, sec), info, sec)
    return sec


def _name_root_parts(out: dict, circuit, sec: dict):
    """#767: write the generated sheet's name on the parts that name none, as the block
    needs (it refuses a part with no sheet); the circuit with that name on them."""
    name = generated_root_sheet(circuit.parts)
    if name is None:
        return circuit
    homed = {p.ref for p in circuit.parts if p.sheet is not None}
    for raw in _raw_parts(out):
        if raw.get("sheet") is None and str(raw.get("ref")) not in homed:
            raw["sheet"] = name
            sec["filled"].append(_row(f"parts[{raw.get('ref')}].sheet", name,
                                      "it names no sheet while others do; the build draws "
                                      "those parts on this generated sub-sheet"))
    return seat_root_parts(unify_multi_unit_sheets(circuit))


def _write_planned_pages(out: dict, planned, info: dict, sec: dict) -> None:
    page_of = {p.ref: p.sheet for p in planned.parts}
    for raw in _raw_parts(out):
        page = page_of.get(str(raw.get("ref")))
        if page is not None:
            raw["sheet"] = page
            sec["filled"].append(_row(f"parts[{raw.get('ref')}].sheet", page,
                                      "the build's sheet plan puts it on this page"))
    order = [s for s in _first_appearance(planned.parts) if s is not None]
    out["sheets"] = [{"name": s, "split": "never"} for s in order]
    sec["filled"].append(_row(
        "sheets", order,
        "pages of the build's sheet plan (applied: "
        f"{info.get('applied')}), in root page order; split 'never' because the pages "
        "already are the planner's answer — 'auto' would let a rebuild page them again"))


def _write_authored_block(out: dict, circuit, info: dict, sec: dict) -> None:
    order = [s for s in _first_appearance(circuit.parts) if s is not None]
    out["sheets"] = [{"name": s} for s in order]
    proposed = {k: v for k, v in (info.get("split_report") or {}).items() if len(v) > 1}
    why = "the authored sheets, in the order the root draws them (first appearance)"
    if proposed:
        why += (f"; split left out — the planner proposes {proposed}, and whether those "
                "pages ship is the SR-2460 gate's call at build time")
    sec["filled"].append(_row("sheets", order, why))


# --- clusters ----------------------------------------------------------------

def _forecast(expanded: dict, planned, hierarchical: bool) -> dict:
    part_sheet = {p.ref: p.sheet for p in planned.parts} if hierarchical else None
    return forecast_motifs(expanded, part_sheet)


def _groups_by_subsystem(circuit) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for p in circuit.parts:
        if p.subsystem and p.ref not in groups.get(p.subsystem, ()):
            groups.setdefault(p.subsystem, []).append(p.ref)
    return groups


def _inferred_groups(expanded: dict, planned, hierarchical: bool) -> dict[str, list[str]]:
    """``{name: refs}`` — the Louvain grouping sch_gd infers on each sheet with no
    ``subsystem`` (each sub-sheet's run parses its own slice)."""
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec
    from silkrein.schematic.authoring.sch.hierarchy import _subset_spec_dict_for_sheet
    from silkrein.schematic.authoring.subsystem_inference import infer_subsystems_from_nets

    part_sheet = {p.ref: p.sheet for p in planned.parts}
    sheets = sorted({s for s in part_sheet.values() if s is not None}) if hierarchical else [None]
    out: dict[str, list[str]] = {}
    for sheet in sheets:
        sub = (_subset_spec_dict_for_sheet(expanded, sheet, part_sheet) if sheet is not None
               else expanded)
        sub = {k: v for k, v in sub.items() if k not in ("clusters", "sheets")}
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")        # the main parse has said them
            circuit = parse_spec(sub, strict=False, allow_pad_conflicts=True)
        if any(p.subsystem for p in circuit.parts):
            continue
        try:
            res = infer_subsystems_from_nets(circuit)
        except Exception:
            continue
        for ref in dict.fromkeys(p.ref for p in circuit.parts):
            name = res.subsystems.get(ref, "misc")
            key = name if sheet is None else f"{sheet}.{name}"
            out.setdefault(key, []).append(ref)
    return out


def _motif_for(refs: list[str], matches: list[dict]) -> tuple[dict | None, str]:
    """The one forecast match a cluster of ``refs`` can declare as ``matched``."""
    from silkrein.schematic.authoring.sch_gd.layer2_templates.declared import STEERABLE
    from silkrein.schematic.authoring.sch_gd.motif_audit import _NEUTRAL_MOTIFS

    want = set(refs)

    def covers(m):
        return {m["anchor_ref"], *m["member_refs"]}

    touching = [m for m in matches if covers(m) & want]
    real = [m for m in touching if m["template"] not in _NEUTRAL_MOTIFS]
    if not real:
        return None, "no non-neutral motif is forecast on these parts"
    keys = {(m["template"], m["anchor_ref"]) for m in real}
    if len(keys) > 1:
        return None, (f"{len(keys)} motifs are forecast on these parts "
                      f"({sorted(keys)}); one cluster declares one, the others would make "
                      "it 'foreign'")
    owned = set().union(*(covers(m) & want for m in real))
    support = set().union(set(), *(covers(m) & want for m in touching
                                   if m["template"] in _NEUTRAL_MOTIFS))
    missing = sorted(want - owned - support)
    if missing:
        return None, (f"{real[0]['template']} on {real[0]['anchor_ref']} would not own "
                      f"{missing}, so the declaration would report 'partial'")
    if real[0]["anchor_ref"] not in want:
        return None, f"the motif's anchor {real[0]['anchor_ref']} is not in the cluster"
    if real[0]["template"] not in STEERABLE:
        return None, (f"a declaration cannot steer {real[0]['template']} yet, so the "
                      "build would refuse it (motif_not_applicable)")
    return real[0], "forecast: the declaration would come back 'matched'"


def _matches_on(forecast: dict, sheet) -> list[dict]:
    row = forecast.get(ROOT if sheet is None else sheet) or {}
    return list(row.get("matches") or ())


def _cluster_sheet(refs, circuit, hierarchical: bool):
    """``(sheet, on one sheet?)`` — the AUTHORED sheet (a page the planner carves out of
    it is not a name the spec may use)."""
    if not hierarchical:
        return None, True
    sheets = {p.sheet for p in circuit.parts if p.ref in set(refs)}
    return (sheets.pop() if len(sheets) == 1 else None), len(sheets) <= 1


def _plan_clusters(out: dict, ctx: dict, *, infer_clusters: bool) -> dict:
    sec = _section()
    circuit, planned, hierarchical = ctx["circuit"], ctx["planned"], ctx["hierarchical"]
    authored = [c for c in out.get("clusters") or () if isinstance(c, dict)]
    taken = {r for c in authored for r in c.get("parts") or ()}
    names = {c.get("name") for c in authored}
    sec["kept"].extend(_row(f"clusters[{c.get('name')}]", c.get("parts"), "authored")
                       for c in authored)
    new = []
    groups = [(n, refs, "authored subsystem") for n, refs in
              _groups_by_subsystem(circuit).items()]
    inferred = _inferred_groups(ctx["expanded"], planned, hierarchical)
    sec["inferred_grouping"] = inferred
    if infer_clusters and hierarchical:
        why = "the grouping sch_gd infers (Louvain) on a sheet with no subsystem"
        groups += [(n, refs, why) for n, refs in inferred.items()]
    elif inferred:
        sec["skipped"].append(_row("clusters (inferred)", sorted(inferred), (
            "not written: on a flat plan two or more subsystems make the partitioner page "
            "the design" if not hierarchical else "not written without infer_clusters=True")
            + "; a written cluster also names the cluster box, sets the symbols' "
            "Subsystem and groups the BOARD placer, none of which the inferred grouping "
            "does"))
    for name, refs, why in groups:
        if name in names and set(refs) <= taken:
            continue                    # the authored cluster itself (parse folded it)
        if name in names or set(refs) & taken:
            sec["skipped"].append(_row(f"clusters[{name}]", refs,
                                       "an authored cluster already holds the name or "
                                       "some of its parts"))
            continue
        sheet, one_sheet = _cluster_sheet(refs, circuit, hierarchical)
        if not one_sheet:
            sec["skipped"].append(_row(f"clusters[{name}]", refs,
                                       "its parts sit on more than one sheet; a cluster "
                                       "stays on one page"))
            continue
        entry = {"name": name, "parts": list(refs), **({"sheet": sheet} if sheet else {})}
        new.append(entry)
        sec["filled"].append(_row(f"clusters[{name}]", list(refs), why))
    if new:
        out["clusters"] = [*(out.get("clusters") or []), *new]
    return sec


def _declare_motifs(out: dict, ctx: dict, forecast: dict, sec: dict) -> None:
    planned, hierarchical = ctx["planned"], ctx["hierarchical"]
    sheet_of = {p.ref: p.sheet for p in planned.parts}
    for c in out.get("clusters") or ():
        if not isinstance(c, dict) or c.get("motif") is not None:
            if isinstance(c, dict) and c.get("motif") is not None:
                sec["kept"].append(_row(f"clusters[{c.get('name')}].motif", c["motif"],
                                        "authored"))
            continue
        refs = list(c.get("parts") or ())
        pages = {sheet_of.get(r) for r in refs} if hierarchical else {None}
        if len(pages) != 1:
            sec["skipped"].append(_row(f"clusters[{c.get('name')}].motif", None,
                                       f"its parts are on pages {sorted(map(str, pages))}"))
            continue
        match, why = _motif_for(refs, _matches_on(forecast, pages.pop()))
        if match is None:
            sec["skipped"].append(_row(f"clusters[{c.get('name')}].motif", None, why))
            continue
        c["motif"], c["anchor"] = match["template"], match["anchor_ref"]
        sec["filled"].append(_row(f"clusters[{c.get('name')}].motif",
                                  {"motif": c["motif"], "anchor": c["anchor"]}, why))


# --- nets --------------------------------------------------------------------

def _plan_nets(out: dict, ctx: dict) -> dict:
    sec = _section()
    if not ctx["hierarchical"]:
        sec["skipped"].append(_row("nets", None, "flat design: no net crosses a sheet"))
        return sec
    plan = ctx["net_plan"]
    for net in out.get("nets") or ():
        if not isinstance(net, dict):
            continue
        row = plan.get(net.get("name"))
        if row is None or row["kind"] == "power" or len(row["sheets"]) < 2:
            continue
        _style_one(net, row, sec)
        _direction_one(net, row, sec)
    return sec


def _style_one(net: dict, row: dict, sec: dict) -> None:
    name = net.get("name")
    if net.get("net_style") is not None:
        sec["kept"].append(_row(f"nets[{name}].net_style", net["net_style"], "authored"))
        return
    net["net_style"] = row["kind"]
    sec["filled"].append(_row(f"nets[{name}].net_style", row["kind"],
                              f"crosses sheets {row['sheets']}; an unstyled cross-sheet net "
                              "is drawn global"))


def _direction_one(net: dict, row: dict, sec: dict) -> None:
    name = net.get("name")
    if net.get("direction") is not None or net.get("driver"):
        sec["kept"].append(_row(f"nets[{name}].direction",
                                net.get("direction") or {"driver": net.get("driver")},
                                "authored"))
        return
    derived = {s: d for s, d in row["direction"].items()
               if row["direction_source"].get(s) == "pin_types"}
    if not derived:
        return
    from silkrein.core.authoring.pcb.spec_model import SHAPE_TO_DIRECTION
    value = {s: SHAPE_TO_DIRECTION[d] for s, d in sorted(derived.items())}
    net["direction"] = value
    sec["filled"].append(_row(f"nets[{name}].direction", value,
                              "the build derives these port shapes from the pin types"))


def _report_global_drivers(ctx: dict, sec: dict) -> None:
    """A global net whose pin types name its driver: said, not written (a global label
    stays bidirectional unless the author asks)."""
    from silkrein.schematic.authoring.sch.port_direction import (
        derive_from_pin_types,
        pin_type_lookup,
    )
    planned = ctx["planned"]
    part_sheet = {p.ref: p.sheet for p in planned.parts}
    pin_type_of = None
    for net in planned.nets:
        row = ctx["net_plan"].get(net.name) or {}
        if row.get("kind") != "global" or net.direction or net.direction_by_sheet \
                or net.driver:
            continue
        pin_type_of = pin_type_of or pin_type_lookup(planned, ctx["lib_symbols"])
        derived = derive_from_pin_types(net, part_sheet, pin_type_of)
        if derived:
            sec["skipped"].append(_row(f"nets[{net.name}].direction", derived, (
                "the pin types name the driving sheet, but a global label keeps its "
                "bidirectional shape (port_direction rule 4); writing it would change "
                "the drawing — set net_style 'hierarchical' to have it drawn")))


# --- entry point --------------------------------------------------------------

def _context(spec: dict, extra_lib_symbols) -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")        # parse warnings are check_spec's to say
        circuit, expanded, lib_symbols = _sc._parse(spec, extra_lib_symbols)
    planned, hierarchical, info, err = _sc._plan(circuit)
    net_plan, _f = _sc._net_plan(planned, hierarchical, lib_symbols)
    return {"circuit": circuit, "expanded": expanded, "lib_symbols": lib_symbols,
            "planned": planned, "hierarchical": hierarchical, "info": info,
            "plan_error": err, "net_plan": net_plan}


def plan_spec(spec: dict, *, seed_poses: bool = False, infer_clusters: bool = False,
              extra_lib_symbols: dict | None = None) -> dict:
    """Plan ``spec`` (module docstring). Returns ``{"spec", "report"}``; the input is not
    modified. ``report`` has one section per field — ``sheets``, ``clusters``,
    ``nets``, ``poses`` — each ``{filled, kept, skipped}`` rows of
    ``{field, value, reason}``, plus ``changed``, ``warnings`` and ``seconds``. A spec
    ``parse_spec`` refuses comes back unchanged with ``report["error"]``."""
    t0 = time.perf_counter()
    out = copy.deepcopy(spec)
    report: dict = {"changed": False, "warnings": []}
    try:
        ctx = _context(out, extra_lib_symbols)
    except (ValueError, TypeError, KeyError) as exc:
        report["error"] = f"parse_spec refuses the spec: {exc}"
        report["seconds"] = round(time.perf_counter() - t0, 3)
        return {"spec": out, "report": report}
    report["sheets"] = _plan_sheets_fill(out, ctx["circuit"], ctx["planned"],
                                         ctx["hierarchical"], ctx["info"])
    if report["sheets"]["filled"]:
        ctx = _context(out, extra_lib_symbols)          # the sheets are authored now
    report["clusters"] = _plan_clusters(out, ctx, infer_clusters=infer_clusters)
    report["nets"] = _plan_nets(out, ctx)
    if ctx["hierarchical"]:
        _report_global_drivers(ctx, report["nets"])
    forecast = _forecast(ctx["expanded"], ctx["planned"], ctx["hierarchical"])
    if seed_poses:
        from silkrein.authoring.authoring.spec_plan_poses import seed_poses as _seed
        ctx = _context(out, extra_lib_symbols)
        report["poses"] = _seed(out, ctx, forecast)
        if report["poses"]["filled"]:
            report["warnings"].extend(report["poses"].pop("warnings", []))
            ctx = _context(out, extra_lib_symbols)
            forecast = _forecast(ctx["expanded"], ctx["planned"], ctx["hierarchical"])
    else:
        report["poses"] = {**_section(), "skipped": [_row("poses", None,
                                                          "seed_poses=False")]}
    _declare_motifs(out, ctx, forecast, report["clusters"])
    report["changed"] = out != spec
    report["seconds"] = round(time.perf_counter() - t0, 3)
    return {"spec": out, "report": report}


def main(argv: list[str] | None = None) -> int:
    """CLI: plan one spec file; write the planned spec; print the report as JSON."""
    ap = argparse.ArgumentParser(prog="plan_spec", description=__doc__.split("\n")[0])
    ap.add_argument("spec")
    ap.add_argument("-o", "--out", required=True, help="where to write the planned spec")
    ap.add_argument("--seed-poses", action="store_true")
    ap.add_argument("--infer-clusters", action="store_true")
    args = ap.parse_args(argv)
    with open(args.spec, encoding="utf-8") as fh:
        spec = json.load(fh)
    res = plan_spec(spec, seed_poses=args.seed_poses, infer_clusters=args.infer_clusters)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(res["spec"], fh, indent=1)
        fh.write("\n")
    json.dump(res["report"], sys.stdout, indent=1)
    sys.stdout.write("\n")
    return 1 if "error" in res["report"] else 0


if __name__ == "__main__":
    sys.exit(main())
