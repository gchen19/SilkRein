"""The fab stackup, carried into the fab bundle (SR-2555).

A board's impedance numbers hold on ONE laminate. ``jlcpcb_4layer`` defaults
to JLC04161H-3313 (SR-2567), and JLCPCB builds JLC04161H-7628 when an order
names no stackup — a 50 ohm trace sized on the first is about 76 ohm on the
second. Until this module the name reached only ``build_project``'s result;
the bundle that is actually sent to the fab said nothing.

**How the name gets from the build to the export.** It is not stored: the
record is the ``(stackup)`` block of the ``.kicad_pcb`` itself, compared layer
for layer with the published catalog (``authoring/fab_stackup_catalog``). That
is the one carrier that describes the board being exported rather than what a
build once intended — it follows an edit made in KiCad, and it works for a
board built before the catalog existed or drawn by hand. The price is stated
in the record: ``determined_by`` is ``"board_file_match"``, and a stackup that
equals no published entry is reported as NOT determined, with the nearest
entry and the per-layer differences, never as that entry.

:func:`stackup_record` builds the record, :func:`render_order_note` the text
file, and :func:`add_to_package` puts both into an ``export_fab_package`` run.

**Who chose it (SR-3112).** ``source`` is ``caller`` | ``recommended`` |
``default``. That is the one thing the layers cannot say, so ``build_project``
writes it into the project's ``text_variables`` when the spec chose the stackup
(:data:`SOURCE_VAR`, and :data:`NAME_VAR` for a published entry). A project
with no record is read from the layers: a profile's default is ``default``,
anything else was chosen by somebody and is ``caller``. ``impedance_table`` is
the declared controlled-impedance classes as rows (net class, layer, width,
gap, target, computed Z), present when the project declares one.
"""
from __future__ import annotations

import re
import textwrap
from pathlib import Path
from typing import Any

from silkrein.analysis.analysis.impedance import (
    StackLayer,
    geometry_out_of_range,
    layer_geometry,
    parse_stackup,
    solve_width_for_geometry,
    stack_layers,
)
from silkrein.core.analysis.mask_material import (
    RESULT_KEY as MASK_WARNINGS_KEY,
)
from silkrein.core.analysis.mask_material import (
    mask_warning_keys,
    mask_warning_messages,
)
from silkrein.core.authoring.fab_capabilities import reading_age
from silkrein.core.authoring.fab_stackup_catalog import (
    CatalogError,
    CatalogStackup,
    compare_with_catalog,
    load_catalog,
)
from silkrein.core.kicad_files import read_project
from silkrein.core.unrun_check import TOOL_FAILURES, mark

ORDER_NOTE_NAME = "STACKUP_ORDER_NOTE.txt"
#: The single-ended reference the note prices the wrong laminate with.
REFERENCE_Z0_OHM = 50.0
_MODEL_HEAD = ("quasi-static 2-D line models (Hammerstad-Jensen microstrip, "
               "boundary-element stripline at the trace's own offset; "
               "kicad_mcp.analysis.line_models), ")
_MODEL_TAIL = ("not the fab's own calculator — the fab's calculator is the "
               "authority")
#: What the figures are when the board's stackup declares no solder mask.
_MODEL = _MODEL_HEAD + "bare copper with no solder mask, " + _MODEL_TAIL


def _mask_of(stack: list[StackLayer]):
    """The solder mask the stackup declares over its top layer, else ``None``."""
    copper = [lay for lay in stack if lay.kind == "copper"]
    return copper[0].mask if copper else None


def _model_text(stack: list[StackLayer]) -> str:
    """SR-3120: which figure the note's outer-layer impedances are."""
    mask = _mask_of(stack)
    if mask is None:
        return _MODEL
    over = (f", {mask.over_laminate_mm:g} mm over the laminate"
            if mask.over_laminate_mm is not None else "")
    return (_MODEL_HEAD + f"outer layers under the solder mask the board's "
            f"stackup declares ({mask.thickness_mm:g} mm over the copper{over}, "
            f"er {mask.eps_r:g}; the bare-copper figure is beside each), "
            + _MODEL_TAIL)
#: ``.kicad_pro`` ``text_variables`` keys ``build_project`` records the decision in.
SOURCE_VAR = "KICAD_MCP_STACKUP_SOURCE"
NAME_VAR = "KICAD_MCP_STACKUP"
SOURCES = ("caller", "recommended", "default")
_COPPER_ROW = re.compile(r'^\s*\(\d+\s+"?((?:F|B|In\d+)\.Cu)"?\s', re.MULTILINE)


def _entry_stack(entry: CatalogStackup) -> list[StackLayer]:
    """The entry as an analysis stack, with the mask its fab publishes (SR-3120)."""
    return stack_layers(entry.to_layers(), entry.mask())


def _candidates(fab_profile: str | None, pcb: Path | None = None
                ) -> tuple[list[CatalogStackup], str]:
    """The entries to compare the board with, and what that set is."""
    catalog = load_catalog()
    if fab_profile is not None:
        from silkrein.core.authoring.board_spec_fabs import get_fab_profile
        from silkrein.core.authoring.fab_profile_name import board_copper_layers
        # unknown key raises; a fab's name resolves for the board's layers
        profile = get_fab_profile(fab_profile, layers=board_copper_layers(pcb) if pcb else None)
        names = [n for group in profile.offered_stackups.values() for n in group]
        if names:
            return [catalog[n] for n in names], f"fab profile {profile.key}"
        return list(catalog.values()), (
            f"the whole catalog ({profile.key} offers no published stackup)")
    return list(catalog.values()), "the whole catalog (no fab_profile given)"


def _fab_default(entry: CatalogStackup,
                 pool: list[CatalogStackup]) -> CatalogStackup | None:
    """What ``entry``'s fab builds for an order of this layer count that
    names no stackup — from ``pool`` first, else the whole catalog."""
    for group in (pool, list(load_catalog().values())):
        for e in group:
            if e.fab == entry.fab and e.layers == entry.layers and e.fab_default:
                return e
    return None


def _z(geo: dict, width: float, gap: float | None) -> float | None:
    """Z0 (or Zdiff at ``gap``), ``None`` outside the model's validated range."""
    from silkrein.core.analysis.line_models import OutsideModelRange
    from silkrein.fab.authoring.impedance_coupon import _z as line_z
    try:
        return float(line_z(geo, width, gap))
    except OutsideModelRange:
        return None


def _sides(geo: dict | None, width: float, gap: float | None) -> dict:
    """SR-3120: ``impedance_basis`` of an outer-layer row and, when the stackup
    declares a mask, the bare and the masked figure beside the one reported."""
    from silkrein.analysis.analysis.impedance import line_reading
    from silkrein.core.analysis.line_models import OutsideModelRange
    if geo is None:
        return {}
    try:
        read = line_reading(geo, width, gap)
    except OutsideModelRange:
        return {}
    if "impedance_basis" not in read:
        return {}
    out = {"impedance_basis": read["impedance_basis"]}
    if "mask" in read:
        bare = read.get("z0_ohm", read.get("z0_diff_ohm"))
        masked = read.get("z0_masked_ohm", read.get("z0_diff_masked_ohm"))
        out.update(bare_ohm=_rounded(bare), masked_ohm=_rounded(masked))
    return out


def _rounded(z: float | None) -> float | None:
    return None if z is None else round(z, 1)


def _width_for(geo: dict, target: float) -> float | None:
    """The width that gives ``target`` on ``geo``; ``None`` when no width inside
    the model's range does."""
    width = solve_width_for_geometry(geo, target)
    z = None if geometry_out_of_range(geo, width) else _z(geo, width, None)
    return width if z is not None and abs(z / target - 1.0) < 0.02 else None


def _on_entries(layer: str, width: float, gap: float | None,
                others: list[CatalogStackup]) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for e in others:
        geo = layer_geometry(_entry_stack(e), layer)
        out[e.name] = None if geo is None else _rounded(_z(geo, width, gap))
    return out


def _impedance(pcb: Path, stack: list[StackLayer],
               others: list[CatalogStackup]) -> dict:
    """The 50 ohm reference line and every declared controlled-impedance net
    class, on the board's own stackup and on each of ``others`` (the fab
    default, and the nearest entry when the board's stackup is unpublished)."""
    notes: list[str] = []
    reference: list[dict] = []
    copper = [lay.name for lay in stack if lay.kind == "copper"]
    geo = layer_geometry(stack, copper[0]) if copper else None
    width = None if geo is None else _width_for(geo, REFERENCE_Z0_OHM)
    if geo is not None and width is None:
        notes.append(
            f"no {copper[0]} width gives {REFERENCE_Z0_OHM:g} ohm inside the "
            f"impedance model's validated range on this stackup — no reference "
            f"line is priced")
    if geo is not None and width is not None:
        row = {"layer": copper[0], "kind": geo["kind"],
               "target_ohm": REFERENCE_Z0_OHM, "width_mm": round(width, 4),
               **_sides(geo, width, None),
               "on": _on_entries(copper[0], width, None, others),
               "width_for_target_on": {}}
        for e in others:
            g = layer_geometry(_entry_stack(e), copper[0])
            need = None if g is None else _width_for(g, REFERENCE_Z0_OHM)
            if need is not None:
                row["width_for_target_on"][e.name] = round(need, 4)
        reference.append(row)
    classes: list[dict] = []
    try:
        from silkrein.fab.authoring.impedance_coupon import declared_impedance_classes
        declared = declared_impedance_classes(pcb)
    except Exception as exc:  # a note, never a failed export
        why = (f"controlled-impedance classes could not be read "
               f"({type(exc).__name__}: {exc})")
        declared = {"classes": [], "project": None, "notes": [
            why, *mark({}, exc, expected=TOOL_FAILURES, what="controlled-impedance classes")]}
    notes += declared["notes"]
    for c in declared["classes"]:
        g = layer_geometry(stack, c.layer)
        classes.append({
            "net_class": c.name, "kind": c.kind, "layer": c.layer,
            "width_mm": round(c.width_mm, 4),
            "gap_mm": None if c.gap_mm is None else round(c.gap_mm, 4),
            "target_ohm": c.target_ohm, "target_declared": c.target_declared,
            "nets": list(c.nets_on_board),
            "board_ohm": (None if g is None
                          else _rounded(_z(g, c.width_mm, c.gap_mm))),
            **_sides(g, c.width_mm, c.gap_mm),
            "on": _on_entries(c.layer, c.width_mm, c.gap_mm, others),
            "layer_assumed": any("ASSUMED" in n for n in c.notes),
        })
    project = declared.get("project")
    mask = _mask_of(stack)
    notes += mask_warning_messages(stack)        # SR-3151: printed in the order note
    return {"model": _model_text(stack),
            "impedance_basis": "bare_copper" if mask is None else "masked",
            "solder_mask": None if mask is None else mask.to_dict(),
            **mask_warning_keys(stack),
            # SR-3120: a figure "on" a catalog stackup is under the mask its fab
            # publishes, whatever the board itself declares
            "on_basis": {e.name: ("bare_copper" if e.mask() is None else "masked")
                         for e in others},
            "reference": reference, "classes": classes,
            "project": Path(project).name if project else None,
            "notes": notes}


def _board_layers(stack: list[StackLayer]) -> list[dict]:
    return [{"name": lay.name, "kind": lay.kind,
             "thickness_mm": round(lay.thickness_mm, 4),
             **({"epsilon_r": lay.eps_r} if lay.kind == "dielectric" else {})}
            for lay in stack]


_UNDETERMINED = "the fab stackup could not be determined: "


def _default_block(default: CatalogStackup | None, entry_name: str | None) -> dict | None:
    if default is None:
        return None
    return {"name": default.name, "basis": default.fab_default_basis,
            "is_board_stackup": default.name == entry_name}


def _record_exact(rec: dict, stack: list[StackLayer], exact: list[CatalogStackup],
                  pool: list[CatalogStackup]) -> list[CatalogStackup]:
    """Fill ``rec`` for a board that equals ``exact[0]``; returns the other
    stackups the impedance table should price (the fab default, if different)."""
    entry = exact[0]
    default = _fab_default(entry, pool)
    rec.update(
        determined=True, status="exact", name=entry.name, fab=entry.fab,
        fab_name=entry.fab_name, determined_by="board_file_match",
        catalog=entry.to_dict(), catalog_age=reading_age(entry.retrieved),
        fab_default=_default_block(default, entry.name),
        detail=(f"the (stackup) written in {rec['pcb']} equals the published "
                f"{entry.name} layer for layer (copper and dielectric heights "
                f"within 0.5 um, dielectric constant within 0.005); no stackup "
                f"name is stored in the project — the layers are the record"))
    if len(exact) > 1:
        rec["also_matches"] = [e.name for e in exact[1:]]
    if default is None or default.name == entry.name:
        return []
    rec["select_at_order"] = True
    rec["fab_default"]["differs_in"] = compare_with_catalog(
        stack, [default])["deltas"]
    return [default]


def _record_unmatched(rec: dict, stack: list[StackLayer],
                      pool: list[CatalogStackup], pool_name: str) -> list[CatalogStackup]:
    """Fill ``rec`` for a board that equals no entry of ``pool``; returns the
    nearest entry and its fab's default for the impedance table."""
    cmp = compare_with_catalog(stack, pool)
    rec["status"] = cmp["status"]
    near = load_catalog().get(cmp["entry"] or "")
    if near is None:
        reason = cmp.get("reason", "no published stackup is close")
        rec["detail"] = f"{_UNDETERMINED}{reason} in {pool_name}"
        return []
    rec["nearest"] = {"name": near.name, "fab": near.fab,
                      "fab_name": near.fab_name,
                      "distance": cmp.get("distance"), "deltas": cmp["deltas"]}
    rec["fab"], rec["fab_name"] = near.fab, near.fab_name
    rec["detail"] = (
        f"{_UNDETERMINED}the (stackup) written in {rec['pcb']} equals no "
        f"published stackup in {pool_name}; the nearest is {near.name}, which "
        f"differs in {len(cmp['deltas'])} layer value(s)")
    default = _fab_default(near, pool)
    rec["fab_default"] = _default_block(default, None)
    if default is None or default.name == near.name:
        return [near]
    return [near, default]


def stackup_record(pcb: Path | str, fab_profile: str | None = None) -> dict:
    """Which published fab stackup the board at ``pcb`` is drawn on.

    ``determined`` is true only when the board's ``(stackup)`` equals a
    catalog entry layer for layer; ``name`` is then that entry, ``catalog``
    its published table (finished thickness, tolerance, per-layer rows,
    source URL and retrieval date) and ``fab_default`` what the same fab
    builds for an order that names no stackup. ``select_at_order`` is true
    when those two differ — the case the order note exists for.

    Otherwise ``status`` says why not (``nearest`` / ``no_match`` /
    ``no_stackup``), ``detail`` says it in a sentence, and ``nearest`` carries
    the closest entry with the per-layer differences (board minus catalog).

    ``fab_profile`` narrows the comparison to the stackups that profile
    offers; without it the whole catalog is searched. ``impedance`` prices the
    alternatives: a 50 ohm line on the top layer and each controlled-impedance
    net class the project declares, on the board's stackup and on the
    stackup(s) the fab could build instead.
    """
    pcb = Path(pcb)
    rec: dict[str, Any] = {
        "determined": False, "status": "no_stackup", "name": None,
        "fab": None, "fab_name": None, "determined_by": None,
        "fab_profile": fab_profile, "pcb": pcb.name,
        "select_at_order": False, "fab_default": None, "notes": [],
    }
    try:
        pool, pool_name = _candidates(fab_profile, pcb)
    except ValueError as exc:
        pool, pool_name = list(load_catalog().values()), "the whole catalog"
        rec["notes"].append(f"{exc}; compared with the whole catalog instead")
    rec["compared_with"] = pool_name
    stack = parse_stackup(pcb)
    if not stack:
        text = pcb.read_text(encoding="utf-8", errors="replace")
        n = len(set(_COPPER_ROW.findall(text)))
        rec["copper_layers"] = n
        rec["detail"] = (
            f"{_UNDETERMINED}{pcb.name} declares no (stackup), so nothing "
            f"states which laminate its {n or 'unknown number of'} copper "
            f"layers were drawn for")
        rec["impedance"] = _impedance(pcb, stack, [])
        return _with_decision(rec, pcb, stack)
    n = sum(1 for lay in stack if lay.kind == "copper")
    rec["copper_layers"] = n
    rec["board_thickness_mm"] = round(sum(lay.thickness_mm for lay in stack), 4)
    rec["board_layers"] = _board_layers(stack)
    exact = [e for e in pool if e.layers == n
             and compare_with_catalog(stack, [e])["status"] == "exact"]
    others = (_record_exact(rec, stack, exact, pool) if exact
              else _record_unmatched(rec, stack, pool, pool_name))
    rec["impedance"] = _impedance(pcb, stack, others)
    return _with_decision(rec, pcb, stack)


def _with_decision(rec: dict, pcb: Path, stack: list[StackLayer]) -> dict:
    """SR-3112: who chose the stackup, and the impedance table when there is one."""
    rec.update(decision_source(rec, pcb, stack))
    table = impedance_table(rec)
    if table:
        rec["impedance_table"] = table
    return rec


# --- who chose the stackup, and the impedance table (SR-3112) -------------------


def recorded_decision(pcb: Path | str) -> dict | None:
    """``{"source", "name"}`` from the project beside ``pcb``, or ``None`` when
    it records no stackup decision (or there is no readable project)."""
    pro = Path(pcb).with_suffix(".kicad_pro")
    try:
        tv = read_project(pro).get("text_variables") or {}
    except (OSError, ValueError, AttributeError):
        return None
    source = tv.get(SOURCE_VAR)
    if source not in SOURCES:
        return None
    return {"source": source, "name": tv.get(NAME_VAR) or None, "project": pro.name}


def _is_a_profile_default(stack: list[StackLayer]) -> str | None:
    """The fab profile whose default stackup for this copper count ``stack``
    equals layer for layer (0.5 um, dielectric constant 0.005), else ``None``."""
    from silkrein.core.authoring.board_spec_fabs import FAB_PROFILES
    mine = [lay for lay in stack if lay.kind in ("copper", "dielectric")]
    n = sum(1 for lay in mine if lay.kind == "copper")
    for key, profile in FAB_PROFILES.items():
        theirs = [lay for lay in profile.default_stackups.get(n) or ()
                  if lay.kind in ("copper", "dielectric")]
        if len(theirs) == len(mine) and all(
                a.kind == b.kind and abs(a.thickness_mm - b.thickness_mm) <= 5e-4
                and (a.kind == "copper"
                     or abs((a.eps_r or 0.0) - (b.epsilon_r or 0.0)) <= 5e-3)
                for a, b in zip(mine, theirs, strict=True)):
            return key
    return None


def decision_source(rec: dict, pcb: Path | str, stack: list[StackLayer]) -> dict:
    """``{source, source_basis, source_recorded}`` for the record of ``pcb``."""
    got = recorded_decision(pcb)
    if got is not None:
        named, now = got["name"], rec.get("name")
        if named is None or named == now or named in (rec.get("also_matches") or ()):
            what = f" ({named})" if named else ""
            return {"source": got["source"], "source_recorded": True, "source_basis": (
                f"{got['project']} records {SOURCE_VAR} = {got['source']}{what}, "
                f"written by build_project from the spec")}
        return {"source": "caller", "source_recorded": False, "source_basis": (
            f"{got['project']} records {named} as {got['source']}, but the board's "
            f"layers no longer equal it: they were changed after the build")}
    if not stack:
        return {"source": "default", "source_recorded": False, "source_basis": (
            "the board declares no (stackup) and the project records no decision: "
            "nothing was chosen")}
    key = _is_a_profile_default(stack)
    if key is not None:
        return {"source": "default", "source_recorded": False, "source_basis": (
            f"the project records no decision and the layers equal a fab profile's "
            f"default stackup ({key}): a build writes a record only when the spec chooses")}
    return {"source": "caller", "source_recorded": False, "source_basis": (
        "the project records no decision and the layers are no fab profile's "
        "default: somebody chose them, in a spec or in KiCad")}


def impedance_table(rec: dict) -> list[dict]:
    """One row per declared controlled-impedance class of ``rec``:
    ``net_class``, ``kind``, ``layer``, ``width_mm``, ``gap_mm`` (``None`` for
    single-ended), ``target_ohm``, ``computed_z_ohm`` (the model named in
    ``rec["impedance"]["model"]``, on the board's own layers) and ``nets``.

    SR-3120: a class on an outer layer also carries ``impedance_basis`` —
    ``"masked"`` when ``computed_z_ohm`` is under the solder mask the stackup
    declares, ``"bare_copper"`` when it declares none — and, with a mask,
    ``bare_z_ohm`` and ``masked_z_ohm`` side by side."""
    def row(c: dict) -> dict:
        out = {"net_class": c["net_class"], "kind": c["kind"], "layer": c["layer"],
               "width_mm": c["width_mm"], "gap_mm": c["gap_mm"],
               "target_ohm": c["target_ohm"], "computed_z_ohm": c["board_ohm"]}
        if "impedance_basis" in c:
            out["impedance_basis"] = c["impedance_basis"]
        if "masked_ohm" in c:
            out.update(bare_z_ohm=c["bare_ohm"], masked_z_ohm=c["masked_ohm"])
        return {**out, "nets": list(c["nets"])}
    return [row(c) for c in (rec.get("impedance") or {}).get("classes") or ()]


def _table_lines(rows: list[dict]) -> list[str]:
    def num(v, spec):
        return "-" if v is None else format(v, spec)
    wide = max([len("net class")] + [len(r["net_class"]) for r in rows]) + 2
    out = [(f"  {'net class':<{wide}}{'layer':<8}{'width mm':>10}{'gap mm':>9}"
            f"{'target ohm':>12}{'computed ohm':>14}")]
    out += [(f"  {r['net_class']:<{wide}}{r['layer']:<8}{num(r['width_mm'], '.4f'):>10}"
             f"{num(r['gap_mm'], '.4f'):>9}{num(r['target_ohm'], 'g'):>12}"
             f"{num(r['computed_z_ohm'], 'g'):>14}") for r in rows]
    masked = [r for r in rows if "masked_z_ohm" in r]
    if masked:
        # SR-3120: only when a mask is declared, so a bare-copper table is unchanged.
        out.append("  (outer layers: computed ohm is under the declared solder mask. "
                   "Bare copper: " + "; ".join(
                       f"{r['net_class']} {num(r['bare_z_ohm'], 'g')} ohm" for r in masked)
                   + ")")
    return out


# --- what the record means for the order ------------------------------------


def _shift_text(rec: dict, on: str) -> str | None:
    """"a 50 ohm F.Cu trace, 0.149 mm on this board, is 75.8 ohm on <on>" —
    ``None`` when the reference trace moves by less than 1 %."""
    for row in rec.get("impedance", {}).get("reference", ()):
        z = row["on"].get(on)
        if z is not None and abs(z - row["target_ohm"]) >= 0.01 * row["target_ohm"]:
            return (f"a {row['target_ohm']:g} ohm {row['layer']} trace, "
                    f"{row['width_mm']:.3f} mm on this board, is {z:g} ohm "
                    f"on {on}")
    return None


def _age_warnings(rec: dict) -> list[str]:
    """One sentence when the published stackup was read too long ago."""
    age = rec.get("catalog_age") or {}
    if not age.get("stale"):
        return []
    msg = (f"{rec['name']} was read from {rec['fab_name']}'s page {age['age_days']} days "
           f"ago ({age['read']}); compare it with the page before ordering")
    return [msg]


def order_warnings(rec: dict) -> list[str]:
    """The warnings an export carries for ``rec`` — empty when the board is on
    what the fab builds unasked, and for an undetermined 2-layer board with no
    controlled-impedance class (nothing there depends on the laminate)."""
    if rec["determined"]:
        if not rec["select_at_order"]:
            return _age_warnings(rec)
        default = rec["fab_default"]["name"]
        shift = _shift_text(rec, default)
        tail = (f": {shift}" if shift else
                " (the top-layer reference trace is unchanged; other layers differ)")
        msg = (f"this board is drawn on {rec['name']}, but {rec['fab_name']} "
               f"builds {default} for an order that names no stackup — select "
               f"{rec['name']} when ordering{tail}. See {ORDER_NOTE_NAME}")
        return [msg, *_age_warnings(rec)]
    classes = rec.get("impedance", {}).get("classes") or []
    if rec.get("copper_layers") == 2 and not classes:
        return []
    msg = (f"{rec['detail']}. A fab builds its own default unless the order "
           f"names a stackup; see {ORDER_NOTE_NAME}")
    return [msg]


def _layer_table(rows: list[dict]) -> list[str]:
    out = [f"  {'layer':<14}{'type':<10}{'material':<12}{'thickness mm':>13}{'er':>8}"]
    for r in rows:
        if r["kind"] == "copper":
            kind, er = "copper", ""
            material = f"{r['weight_oz']:g} oz" if r.get("weight_oz") else ""
        else:
            kind = r.get("type") or "dielectric"
            material = r.get("material") or ""
            er = f"{r['epsilon_r']:g}" if r.get("epsilon_r") else "?"
        row = (f"  {r['name']:<14}{kind:<10}{material:<12}"
               f"{r['thickness_mm']:>13.4f}{er:>8}")
        out.append(row.rstrip())
    return out


def _delta_lines(deltas: list[dict], ours: str, theirs: str) -> list[str]:
    return [f"  {d['layer']} {d['field']}: {ours} {d['board']}, "
            f"{theirs} {d['catalog']}" for d in deltas]


def _ohm(z: float | None) -> str:
    return "?" if z is None else f"{z:g}"


def _class_lines(c: dict) -> list[str]:
    target = (f"{c['target_ohm']:g} ohm" if c["target_ohm"] is not None
              else "target not declared")
    geom = f"width {c['width_mm']:.4g} mm"
    if c["gap_mm"] is not None:
        geom += f", gap {c['gap_mm']:.4g} mm"
    elsewhere = "".join(f"; on {n}: {_ohm(z)} ohm" for n, z in c["on"].items())
    head = (f"  {c['net_class']} ({c['kind']}): target {target}, "
            f"layer {c['layer']}, {geom}")
    under = (f" under the solder mask ({_ohm(c['bare_ohm'])} ohm bare copper)"
             if c.get("impedance_basis") == "masked" else "")
    lines = [head,
             f"    on this board's stackup: {_ohm(c['board_ohm'])} ohm{under}{elsewhere}"]
    if c["nets"]:
        lines.append(f"    nets: {', '.join(c['nets'])}")
    if c["layer_assumed"]:
        lines.append("    none of these nets is routed on the board, so the "
                     "layer is ASSUMED, not read")
    if not c["target_declared"]:
        lines.append("    the project records this class's width and gap but "
                     "no target impedance")
    return lines


def _basis_lines(imp: dict) -> list[str]:
    """SR-3120: say so when the board and the catalog stackups it is priced on
    are not on the same footing — a board that declares no mask is bare copper,
    a catalog stackup is under the mask its fab publishes."""
    masked = [n for n, b in (imp.get("on_basis") or {}).items() if b == "masked"]
    if imp.get("impedance_basis") != "bare_copper" or not masked:
        return []
    note = (f"  (this board's stackup declares no solder mask, so its own figure "
            f"is bare copper; the figures on {' and '.join(masked)} are under the "
            f"solder mask that fab publishes)")
    return [note]


def _impedance_lines(rec: dict) -> list[str]:
    imp = rec.get("impedance") or {}
    lines: list[str] = []
    for row in imp.get("reference", ()):
        if not row["on"]:
            continue
        under = (f" (under the solder mask; {_ohm(row['bare_ohm'])} ohm bare copper)"
                 if row.get("impedance_basis") == "masked" else "")
        lines.append(f"A {row['target_ohm']:g} ohm {row['kind']} on "
                     f"{row['layer']} is {row['width_mm']:.3f} mm wide on "
                     f"this board's stackup{under}. The same trace:")
        for name, z in row["on"].items():
            need = row["width_for_target_on"].get(name)
            there = (f"  ({row['target_ohm']:g} ohm there needs {need:.3f} mm)"
                     if need else "")
            lines.append(f"  on {name}: {_ohm(z)} ohm{there}")
        lines += _basis_lines(imp)
        lines.append("")
    classes = imp.get("classes") or []
    head = "Controlled-impedance net classes declared in the project:"
    if not classes:
        lines.append(f"{head} none.")
    else:
        lines.append(head)
        for c in classes:
            lines += _class_lines(c)
    lines += [f"  ({n})" for n in imp.get("notes", ())
              if classes or "declares no controlled-impedance" not in n]
    if rec.get("impedance_table"):
        lines += ["", "Impedance table (computed on this board's stackup):"]
        lines += _table_lines(rec["impedance_table"])
    return lines


def _sentence(text: str) -> str:
    return text[0].upper() + text[1:] + "."


def _wrap(line: str, width: int = 78) -> str:
    if len(line) <= width:
        return line
    indent = " " * (len(line) - len(line.lstrip(" ")))
    return textwrap.fill(line, width=width, initial_indent="",
                         subsequent_indent=indent, break_long_words=False,
                         break_on_hyphens=False)


def _mask_lines(published: dict | None, rec: dict) -> list[str]:
    """SR-3120: the solder mask the fab publishes, and whether the board's
    stackup declares it (an outer-layer impedance is then computed under it)."""
    declared = (rec.get("impedance") or {}).get("solder_mask")
    if published is None:
        return ["  solder mask: the fab publishes no thickness or no dielectric "
                "constant for it" + ("" if declared else
                                     "; outer-layer figures are bare copper")]
    over = (f", {published['over_laminate_mm']:g} mm over the laminate"
            if published.get("over_laminate_mm") else
            " (one figure is published; it is taken as the coat over the laminate too)")
    at = (f" at {published['epsilon_r_at_hz'] / 1e6:g} MHz"
          if published.get("epsilon_r_at_hz") else "")
    lines = [(f"  solder mask: {published['over_copper_mm']:g} mm over the copper"
              f"{over}, er {published['epsilon_r']:g}{at} "
              f"({published['source_url']}, retrieved {published['retrieved']})")]
    if not declared:
        lines.append("  the board's stackup does not declare a solder mask "
                     "(thickness and epsilon_r on F.Mask / B.Mask): the "
                     "outer-layer figures above are bare copper")
    return lines


def _determined_lines(rec: dict) -> list[str]:
    cat = rec["catalog"]
    name, fab = rec["name"], rec["fab_name"]
    what = f"({fab}, {cat['layers']} layers, {cat['finished_thickness_mm']:g} mm)"
    default = rec["fab_default"]
    lines: list[str] = []
    if rec["select_at_order"]:
        lines.append(f"SELECT THIS STACKUP WHEN ORDERING:  {name}")
        lines.append(what)
        lines.append("")
        lines.append(
            f"This board is drawn on {name}. That is NOT what {fab} builds "
            f"when an order names no stackup: an order that names none is "
            f"built as {default['name']}. Name {name} in the order - in the "
            f"fab's stackup / impedance-control selection, and in the order "
            f"remarks.")
        lines.append("")
        lines.append(f"IF THE FAB DEFAULT ({default['name']}) IS BUILT INSTEAD:")
        lines.append("")
        lines.append("The layers change:")
        lines += _delta_lines(default.get("differs_in", ()), "this board",
                              default["name"])
    else:
        lines.append(f"STACKUP:  {name}")
        lines.append(what)
        lines.append("")
        if default:
            lines.append(f"This is what {fab} builds for an order that names "
                         f"no stackup. Naming it in the order is still the "
                         f"safe choice.")
        else:
            lines.append(f"The catalog does not record what this fab builds "
                         f"for an order that names no stackup: name {name} in "
                         f"the order.")
    lines.append("")
    lines += _impedance_lines(rec)
    lines.append("")
    lines.append(f"{name} as published:")
    lines.append(f"  source: {cat['source_url']} (retrieved {cat['retrieved']})")
    lines.append(f"  {cat['published_as']}")
    lines.append("")
    lines += _layer_table(cat["layer_rows"])
    inner = cat.get("inner_copper_oz")
    inner_text = f", {inner:g} oz inner" if inner else ""
    lines.append("")
    lines.append(f"  finished thickness {cat['finished_thickness_mm']:g} mm +/- "
                 f"{cat['thickness_tolerance_mm']:g} mm; "
                 f"{cat['outer_copper_oz']:g} oz outer copper{inner_text}")
    lines += [f"  not published by the fab, assumed here: {a['field']} = "
              f"{a['value']} ({a['basis']})" for a in cat.get("assumed", ())]
    lines += _mask_lines(cat.get("solder_mask"), rec)
    if default and default.get("basis"):
        lines.append("")
        lines.append(f"Why {default['name']} is the fab default: "
                     f"{default['basis']}.")
    if rec.get("also_matches"):
        lines.append("")
        lines.append(f"The board's layers also equal: "
                     f"{', '.join(rec['also_matches'])}.")
    lines.append("")
    lines.append(f"How the stackup was identified: {rec['detail']}.")
    return lines


def _undetermined_lines(rec: dict) -> list[str]:
    lines = ["THE FAB STACKUP FOR THIS BOARD COULD NOT BE DETERMINED.", "",
             _sentence(rec["detail"].removeprefix(_UNDETERMINED)), ""]
    lines.append(
        "A fab builds its own default stackup unless the order names one. "
        "Decide which stackup this board is for and name it in the order; any "
        "impedance figure computed from this board holds only on the layers "
        "listed below.")
    lines.append("")
    near = rec.get("nearest")
    if near:
        lines.append(f"Nearest published stackup: {near['name']} "
                     f"({near['fab_name']}). Board minus catalog:")
        lines += _delta_lines(near["deltas"], "board", "catalog")
        default = rec.get("fab_default")
        if default:
            lines.append(f"{near['fab_name']} builds {default['name']} for an "
                         f"order that names no stackup.")
        lines.append("")
    lines += _impedance_lines(rec)
    if rec.get("board_layers"):
        lines.append("")
        lines.append(f"The (stackup) written in {rec['pcb']} "
                     f"({rec['board_thickness_mm']:g} mm copper + dielectric):")
        lines.append("")
        lines += _layer_table(rec["board_layers"])
    lines.append("")
    return lines


def render_order_note(rec: dict, project_name: str) -> str:
    """The plain-text note a person placing the order reads first."""
    title = f"STACKUP ORDER NOTE - {project_name}"
    lines = [title, "=" * len(title), ""]
    lines += _determined_lines(rec) if rec["determined"] else _undetermined_lines(rec)
    if rec.get("source"):
        lines.append(f"Stackup chosen by: {rec['source']} ({rec['source_basis']}).")
    lines.append(f"Compared with: {rec['compared_with']}.")
    lines.append(f"Impedance figures: {(rec.get('impedance') or {}).get('model', _MODEL)}.")
    lines += [f"Note: {n}." for n in rec["notes"]]
    return "\n".join(_wrap(line) for line in lines) + "\n"


def readme_lines(rec: dict | None) -> list[str]:
    """The ``## Stackup`` section of the bundle's README.md."""
    if rec is None:
        return []
    lines = ["## Stackup", ""]
    if rec.get("status") == "error":
        return [*lines, f"**NOT DETERMINED** — {rec['detail']}", ""]
    if rec["determined"] and rec["select_at_order"]:
        lines.append(
            f"**Select `{rec['name']}` when ordering.** {rec['fab_name']} "
            f"builds `{rec['fab_default']['name']}` for an order that names "
            f"no stackup, and this board's impedances do not hold on it.")
    elif rec["determined"]:
        lines.append(f"`{rec['name']}` ({rec['fab_name']}).")
    else:
        lines.append(f"**NOT DETERMINED** — {rec['detail']}.")
    lines += ["", f"See `{ORDER_NOTE_NAME}`.", ""]
    return lines


#: Why a stackup record legitimately cannot be built (SR-3354): the board or the
#: catalog cannot be read, or the catalog file does not satisfy its schema.
STACKUP_UNREADABLE = (*TOOL_FAILURES, CatalogError)


def add_to_package(pkg: Any, pcb: Path, out: Path, *, fab_profile: str | None,
                   project_name: str) -> Path | None:
    """Set ``pkg.stackup``, write the order note into ``out`` and add the
    order warnings. Returns the note's path (the caller hashes it). A record
    that cannot be built is itself recorded — an export never fails on it,
    and never ships without saying the stackup is unknown."""
    try:
        rec = stackup_record(pcb, fab_profile)
        text = render_order_note(rec, project_name)
        warnings = order_warnings(rec) + [
            w["message"] for w in rec["impedance"].get(MASK_WARNINGS_KEY, ())]
    except Exception as exc:  # recorded below, never swallowed
        pkg.stackup = {
            "determined": False, "status": "error", "name": None,
            "fab_profile": fab_profile, "select_at_order": False,
            "detail": (f"the fab stackup could not be determined: reading "
                       f"{Path(pcb).name} failed "
                       f"({type(exc).__name__}: {exc})")}
        pkg.warnings.append(f"stackup: {pkg.stackup['detail']}")
        pkg.warnings += mark(pkg.stackup, exc, expected=STACKUP_UNREADABLE, what="stackup")
        return None
    path = out / ORDER_NOTE_NAME
    path.write_text(text, encoding="utf-8")
    rec["order_note"] = ORDER_NOTE_NAME
    rec["warnings"] = warnings
    pkg.stackup = rec
    pkg.warnings += [f"stackup: {w}" for w in warnings]
    return path
