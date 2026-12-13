"""SR-2581 — ``diff_schematics(a, b)``: what changed between two ``.kicad_sch``
files, with the ELECTRICAL changes kept apart from the position-only ones.

``diff_boards`` is the PCB precedent (match by reference, report added /
removed / moved). A schematic needs one thing more: a re-layout moves every
symbol, wire and label and changes nothing a board would notice, so the report
has three halves that never mix —

* ``parts``  — symbols added / removed / changed (value, footprint, lib_id,
  any other field, the dnp / in_bom / on_board flags), matched by reference
  and unit across the WHOLE hierarchy (a part that changes sheet is a change,
  not a remove + add). A reference that changed on the same symbol uuid is
  ``reannotated``.
* ``nets``   — renamed / merged / split / changed / added / removed, computed
  from ``kicad-cli sch export netlist`` of both sides (the SR-1868
  ``netlist_partition`` oracle), never from wire geometry. When kicad-cli
  cannot produce a netlist the half says ``checked: false`` with the reason
  and ``electrical_change`` is ``None`` unless a part change already decides
  it — an unavailable oracle is never read as "no change".
* ``position_only`` — moved / rotated / mirrored symbols, moved labels and
  power glyphs, moved fields, moved sheet symbols, and per-sheet counts of
  wires / junctions / graphics drawn differently.

Hierarchy: both roots are walked through their ``(sheet …)`` blocks and every
sheet INSTANCE is compared under its name path (``/``, ``/Power/``, …); a
symbol's reference is the one its ``(instances …)`` block gives for that
instance, so a sheet file used twice is two sets of parts. A sheet file that a
root names and that is not on disk refuses the diff by name.
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from silkroute.core import sexpr

# How many pins / items of one finding to list (the SR-1868 report's cap).
_PIN_SAMPLE = 8
_LABEL_KINDS = ("label", "global_label", "hierarchical_label")
# Top-level nodes that are neither a drawn item nor compared elsewhere.
_NOT_DRAWN = frozenset({
    "version", "generator", "generator_version", "uuid", "lib_symbols",
    "symbol", "sheet", "sheet_instances", "symbol_instances",
    "embedded_fonts", "paper", "title_block", *_LABEL_KINDS})
_FLAGS = ("dnp", "in_bom", "on_board", "exclude_from_sim")
_AUTO_NET = re.compile(r"(^|/)(Net-\(|unconnected-\()")


class SchematicDiffError(ValueError):
    """A side that cannot be read — the message names the file or sheet."""


def _r(v) -> float:
    return round(float(v), 4)


def _at(node: list) -> tuple[float, float, float]:
    at = sexpr.first(node, "at") or []
    nums = [v for v in at[1:] if isinstance(v, (int, float))]
    nums += [0.0] * (3 - len(nums))
    return _r(nums[0]), _r(nums[1]), _r(nums[2]) % 360


def _atom(v) -> str:
    sym = sexpr._sym(v)                   # sexpdata.Symbol subclasses str
    return str(sym) if sym is not None else str(v)


def _props(node: list) -> dict[str, list]:
    return {str(p[1]): p for p in node[1:]
            if isinstance(p, list) and sexpr.tag_of(p) == "property" and len(p) > 2}


def _canon(node) -> object:
    """A hashable copy of a node with every ``(uuid …)`` dropped."""
    if isinstance(node, list):
        return tuple(_canon(c) for c in node
                     if not (isinstance(c, list) and sexpr.tag_of(c) == "uuid"))
    if isinstance(node, float):
        return _r(node)
    return ("sym", _atom(node)) if sexpr._sym(node) is not None else node


def _hidden(prop: list) -> bool:
    eff = sexpr.first(prop, "effects")
    hide = sexpr.first(eff, "hide") if eff else None
    return hide is not None and (len(hide) < 2 or _atom(hide[1]) == "yes")


def _instance_ref(sym: list, inst_path: str) -> tuple[str | None, int | None]:
    """``(reference, unit)`` the symbol carries on the sheet instance
    ``inst_path`` (``/<root uuid>/<sheet uuid>…``), or ``(None, None)``."""
    inst = sexpr.first(sym, "instances")
    for path in sexpr.find_all(inst, "path") if inst else []:
        if len(path) > 1 and path[1] == inst_path:
            ref = sexpr.value_of(path, "reference")
            unit = sexpr.value_of(path, "unit")
            return (str(ref) if ref is not None else None,
                    int(unit) if isinstance(unit, int) else None)
    return None, None


def _symbol_record(sym: list, sheet: str, inst_path: str) -> dict:
    props = _props(sym)
    ref, unit = _instance_ref(sym, inst_path)
    if ref is None:
        ref = str(props["Reference"][2]) if "Reference" in props else "?"
    if unit is None:
        u = sexpr.value_of(sym, "unit", 1)
        unit = int(u) if isinstance(u, int) else 1
    mirror = sexpr.value_of(sym, "mirror")
    x, y, rot = _at(sym)
    flags = {f: _atom(sexpr.value_of(sym, f)) for f in _FLAGS
             if sexpr.value_of(sym, f) is not None}
    return {
        "ref": ref, "unit": unit, "sheet": sheet,
        "uuid": str(sexpr.value_of(sym, "uuid", "")),
        "lib_id": str(sexpr.value_of(sym, "lib_id", "")),
        "fields": {n: str(p[2]) for n, p in props.items() if n != "Reference"},
        "flags": flags,
        "at": (x, y), "rotation": rot,
        "mirror": _atom(mirror) if mirror is not None else None,
        "field_places": {n: (*_at(p), _hidden(p)) for n, p in props.items()},
    }


def _label_record(kind: str, node: list) -> dict:
    x, y, rot = _at(node)
    shape = sexpr.value_of(node, "shape")
    return {"kind": kind, "text": str(node[1]) if len(node) > 1 else "",
            "at": (x, y), "rotation": rot,
            "shape": _atom(shape) if shape is not None else None}


def _sheet_record(node: list) -> dict:
    props = _props(node)
    size = sexpr.first(node, "size") or []
    x, y, _ = _at(node)
    pins = {}
    for pin in node[1:]:
        if isinstance(pin, list) and sexpr.tag_of(pin) == "pin" and len(pin) > 2:
            pins[str(pin[1])] = {"shape": _atom(pin[2]), "at": _at(pin)}
    return {
        "name": str(props["Sheetname"][2]) if "Sheetname" in props else "",
        "file": str(props["Sheetfile"][2]) if "Sheetfile" in props else "",
        "uuid": str(sexpr.value_of(node, "uuid", "")),
        "at": (x, y),
        "size": tuple(_r(v) for v in size[1:3] if isinstance(v, (int, float))),
        "pins": pins,
    }


def _tree_of(trees: dict, path: Path) -> list:
    if path not in trees:
        try:
            trees[path] = sexpr.load(path)
        except Exception as e:
            msg = f"{path}: cannot parse ({type(e).__name__}: {e})"
            raise SchematicDiffError(msg) from e
    return trees[path]


def _sub_sheet(node: list, path: Path, sheet: str, stack: tuple) -> tuple[dict, Path]:
    """A ``(sheet …)`` block's record and the file it names — refused by name
    when that file is not on disk or is one of its own ancestors."""
    rec = _sheet_record(node)
    sub = (path.parent / rec["file"]).resolve()
    if not rec["file"] or not sub.is_file():
        msg = (f"sheet {rec['name']!r} ({rec['file'] or 'no Sheetfile'}) "
               f"named by {path.name} is not on disk — a hierarchical "
               "schematic is diffed whole or not at all")
        raise SchematicDiffError(msg)
    if sub in stack:
        msg = f"sheet {rec['name']!r} ({rec['file']}) on {sheet} includes itself"
        raise SchematicDiffError(msg)
    return rec, sub


def _walk(design: dict, trees: dict, path: Path, sheet: str, inst_path: str,
          stack: tuple) -> None:
    tree = _tree_of(trees, path)
    if sexpr.tag_of(tree) != "kicad_sch":
        msg = f"{path}: not a KiCad schematic (no kicad_sch root)"
        raise SchematicDiffError(msg)
    design["sheets"][sheet] = path.name
    labels = design["labels"].setdefault(sheet, [])
    drawn = design["drawn"].setdefault(sheet, Counter())
    meta = design["meta"].setdefault(sheet, {})
    for node in tree[1:]:
        tag = sexpr.tag_of(node)
        if tag == "symbol":
            rec = _symbol_record(node, sheet, inst_path)
            if rec["ref"].startswith("#"):
                labels.append({"kind": "power", "at": rec["at"],
                               "text": rec["fields"].get("Value", rec["lib_id"]),
                               "rotation": rec["rotation"], "shape": rec["mirror"]})
            else:
                design["symbols"].append(rec)
        elif tag in _LABEL_KINDS:
            labels.append(_label_record(tag, node))
        elif tag == "lib_symbols":
            for lib in node[1:]:
                if isinstance(lib, list) and len(lib) > 1:
                    design["lib_symbols"].setdefault(str(lib[1]), _canon(lib))
        elif tag in ("paper", "title_block"):
            meta[tag] = _canon(node)
        elif tag == "sheet":
            rec, sub = _sub_sheet(node, path, sheet, stack)
            child = f"{sheet}{rec['name']}/"
            design["sheet_symbols"][child] = rec
            _walk(design, trees, sub, child, f"{inst_path}/{rec['uuid']}", (*stack, sub))
        elif tag is not None and tag not in _NOT_DRAWN:
            drawn[(tag, _canon(node))] += 1


def load_design(root: Path | str) -> dict:
    """Walk the hierarchy from ``root``. Returns ``{sheets, symbols, labels,
    drawn, sheet_symbols, lib_symbols, meta}``, the per-sheet ones keyed by
    sheet-instance name path (power glyphs ride in ``labels``). Raises
    :class:`SchematicDiffError` naming what is unreadable."""
    root = Path(root)
    if root.suffix != ".kicad_sch":
        msg = f"{root}: not a .kicad_sch file"
        raise SchematicDiffError(msg)
    if not root.is_file():
        msg = f"{root}: no such schematic"
        raise SchematicDiffError(msg)
    design: dict = {"sheets": {}, "symbols": [], "labels": {}, "drawn": {},
                    "sheet_symbols": {}, "lib_symbols": {}, "meta": {}}
    trees: dict[Path, list] = {}
    top = root.resolve()
    _walk(design, trees, top, "/", f"/{sexpr.value_of(_tree_of(trees, top), 'uuid', '')}",
          (top,))
    return design


def _index_symbols(symbols: list[dict]) -> dict[tuple, dict]:
    """``{(ref, unit, n): record}`` — ``n`` separates duplicates of one
    reference and unit (an unannotated ``R?``), in a stable order."""
    out: dict[tuple, dict] = {}
    seen: Counter = Counter()
    for rec in sorted(symbols, key=lambda r: (r["ref"], r["unit"], r["sheet"], r["uuid"])):
        key = (rec["ref"], rec["unit"])
        out[(*key, seen[key])] = rec
        seen[key] += 1
    return out


def _brief(rec: dict) -> dict:
    return {"ref": rec["ref"], "unit": rec["unit"], "sheet": rec["sheet"],
            "value": rec["fields"].get("Value", ""),
            "footprint": rec["fields"].get("Footprint", ""),
            "lib_id": rec["lib_id"]}


def _part_changes(a: dict, b: dict) -> dict:
    out: dict = {}
    for name, key in (("lib_id", "lib_id"), ("sheet", "sheet")):
        if a[key] != b[key]:
            out[name] = {"a": a[key], "b": b[key]}
    for name in sorted(set(a["fields"]) | set(b["fields"])):
        va, vb = a["fields"].get(name), b["fields"].get(name)
        if va != vb:
            out[name.lower() if name in ("Value", "Footprint") else f"field:{name}"] = {
                "a": va, "b": vb}
    for name in _FLAGS:
        if a["flags"].get(name) != b["flags"].get(name):
            out[name] = {"a": a["flags"].get(name), "b": b["flags"].get(name)}
    return out


def _position_change(a: dict, b: dict) -> dict:
    out: dict = {}
    if a["at"] != b["at"]:
        out["moved"] = {"from": list(a["at"]), "to": list(b["at"])}
    if a["rotation"] != b["rotation"]:
        out["rotated"] = {"from": a["rotation"], "to": b["rotation"]}
    if a["mirror"] != b["mirror"]:
        out["mirrored"] = {"from": a["mirror"], "to": b["mirror"]}
    return out


def diff_parts(da: dict, db: dict) -> tuple[dict, dict, dict]:
    """``(parts, position_only, ref_map)`` — ``ref_map`` is ``{b ref: a ref}``
    for reannotated symbols, so the net comparison can follow them."""
    ia, ib = _index_symbols(da["symbols"]), _index_symbols(db["symbols"])
    only_a = {k: ia[k] for k in ia.keys() - ib.keys()}
    only_b = {k: ib[k] for k in ib.keys() - ia.keys()}
    pairs = [(ia[k], ib[k]) for k in sorted(ia.keys() & ib.keys())]
    # A reference that changed on the same symbol (same sheet, same uuid).
    by_uuid = {(r["sheet"], r["uuid"]): k for k, r in only_b.items() if r["uuid"]}
    reannotated, ref_map = [], {}
    for ka in sorted(only_a):
        kb = by_uuid.get((only_a[ka]["sheet"], only_a[ka]["uuid"]))
        if kb is None:
            continue
        ra, rb = only_a.pop(ka), only_b.pop(kb)
        reannotated.append({"a": ra["ref"], "b": rb["ref"], "unit": rb["unit"],
                            "sheet": rb["sheet"]})
        ref_map[rb["ref"]] = ra["ref"]
        pairs.append((ra, rb))

    changed: dict[str, dict] = {}
    moved, fields_moved = [], []
    for ra, rb in pairs:
        ch = _part_changes(ra, rb)
        if ch:
            entry = changed.setdefault(rb["ref"], {"ref": rb["ref"], "sheet": rb["sheet"],
                                                   "units": [], "changes": {}})
            entry["units"].append(rb["unit"])
            for k, v in ch.items():
                entry["changes"].setdefault(k, v)
        if ra["sheet"] != rb["sheet"]:
            continue                      # a change of sheet is not a "move"
        pos = _position_change(ra, rb)
        if pos:
            moved.append({"ref": rb["ref"], "unit": rb["unit"], "sheet": rb["sheet"], **pos})
            continue
        names = sorted(n for n in set(ra["field_places"]) & set(rb["field_places"])
                       if ra["field_places"][n] != rb["field_places"][n])
        if names:
            fields_moved.append({"ref": rb["ref"], "unit": rb["unit"],
                                 "sheet": rb["sheet"], "fields": names})
    lib_changed = sorted(n for n in set(da["lib_symbols"]) & set(db["lib_symbols"])
                         if da["lib_symbols"][n] != db["lib_symbols"][n])
    parts = {
        "added": [_brief(only_b[k]) for k in sorted(only_b)],
        "removed": [_brief(only_a[k]) for k in sorted(only_a)],
        "changed": [changed[r] for r in sorted(changed)],
        "reannotated": reannotated,
        "lib_symbols_changed": lib_changed,
    }
    return parts, {"symbols": moved, "fields": fields_moved}, ref_map


def _label_out(rec: dict, sheet: str) -> dict:
    return {"kind": rec["kind"], "text": rec["text"], "sheet": sheet,
            "at": list(rec["at"])}


def diff_labels(da: dict, db: dict, sheets: list[str]) -> tuple[dict, list]:
    """``(labels, moved)``: labels and power glyphs of each common sheet.
    Identical ones cancel; a leftover pair at one point is ``renamed`` (or
    ``changed`` when only its shape / rotation differs); a leftover pair with
    one text is ``moved``, nearest first; the rest are added / removed."""
    out: dict = {"added": [], "removed": [], "renamed": [], "changed": []}
    moved: list = []

    def ident(r):
        return (r["kind"], r["text"], r["at"], r["rotation"], r["shape"])

    for sheet in sheets:
        ca = Counter(ident(r) for r in da["labels"][sheet])
        cb = Counter(ident(r) for r in db["labels"][sheet])
        keys = ("kind", "text", "at", "rotation", "shape")
        la = [dict(zip(keys, k, strict=True)) for k in sorted((ca - cb).elements(), key=repr)]
        lb = [dict(zip(keys, k, strict=True)) for k in sorted((cb - ca).elements(), key=repr)]
        for ra in list(la):               # same place: renamed or restyled
            rb = next((r for r in lb if (r["kind"], r["at"]) == (ra["kind"], ra["at"])), None)
            if rb is None:
                continue
            la.remove(ra)
            lb.remove(rb)
            if ra["text"] != rb["text"]:
                out["renamed"].append({"kind": ra["kind"], "sheet": sheet,
                                       "at": list(ra["at"]), "a": ra["text"], "b": rb["text"]})
            else:
                out["changed"].append({
                    **_label_out(ra, sheet),
                    **{k: {"a": ra[k], "b": rb[k]} for k in ("rotation", "shape")
                       if ra[k] != rb[k]}})
        for ra in list(la):               # same text: moved, nearest first
            cands = [r for r in lb if (r["kind"], r["text"]) == (ra["kind"], ra["text"])]
            if not cands:
                continue
            rb = min(cands, key=lambda r: (abs(r["at"][0] - ra["at"][0])
                                           + abs(r["at"][1] - ra["at"][1]), r["at"]))
            la.remove(ra)
            lb.remove(rb)
            entry = {"kind": ra["kind"], "text": ra["text"], "sheet": sheet,
                     "from": list(ra["at"]), "to": list(rb["at"])}
            if ra["rotation"] != rb["rotation"]:
                entry["rotated"] = {"from": ra["rotation"], "to": rb["rotation"]}
            moved.append(entry)
        out["removed"] += [_label_out(r, sheet) for r in la]
        out["added"] += [_label_out(r, sheet) for r in lb]
    return out, moved


def diff_sheets(da: dict, db: dict) -> tuple[dict, list, list[str]]:
    """``(sheets, moved sheet symbols, common sheet paths)``."""
    sa, sb = da["sheets"], db["sheets"]
    common = sorted(set(sa) & set(sb))
    changed, moved = [], []
    for path in common:
        if path == "/":
            continue
        ra, rb = da["sheet_symbols"][path], db["sheet_symbols"][path]
        ch: dict = {}
        if ra["file"] != rb["file"]:
            ch["file"] = {"a": ra["file"], "b": rb["file"]}
        pa, pb = ra["pins"], rb["pins"]
        if set(pb) - set(pa):
            ch["pins_added"] = sorted(set(pb) - set(pa))
        if set(pa) - set(pb):
            ch["pins_removed"] = sorted(set(pa) - set(pb))
        shapes = sorted(n for n in set(pa) & set(pb) if pa[n]["shape"] != pb[n]["shape"])
        if shapes:
            ch["pins_changed"] = shapes
        if ch:
            changed.append({"sheet": path, **ch})
        pos: dict = {}
        if ra["at"] != rb["at"]:
            pos["moved"] = {"from": list(ra["at"]), "to": list(rb["at"])}
        if ra["size"] != rb["size"]:
            pos["resized"] = {"from": list(ra["size"]), "to": list(rb["size"])}
        pins_moved = sorted(n for n in set(pa) & set(pb) if pa[n]["at"] != pb[n]["at"])
        if pins_moved:
            pos["pins_moved"] = pins_moved
        if pos:
            moved.append({"sheet": path, **pos})
    sheets = {
        "compared": common,
        "added": [{"sheet": p, "file": sb[p]} for p in sorted(set(sb) - set(sa))],
        "removed": [{"sheet": p, "file": sa[p]} for p in sorted(set(sa) - set(sb))],
        "changed": changed,
    }
    return sheets, moved, common


def diff_drawn(da: dict, db: dict, sheets: list[str]) -> tuple[dict, list]:
    """Per-sheet ``{tag: {added, removed}}`` counts of wires, junctions,
    no-connects, buses, text and graphics that are not drawn identically, and
    the sheets whose paper / title block changed."""
    wiring: dict = {}
    meta_changed = []
    for sheet in sheets:
        ca, cb = da["drawn"][sheet], db["drawn"][sheet]
        per: dict = {}
        for (tag, _), n in (cb - ca).items():
            per.setdefault(tag, {"added": 0, "removed": 0})["added"] += n
        for (tag, _), n in (ca - cb).items():
            per.setdefault(tag, {"added": 0, "removed": 0})["removed"] += n
        if per:
            wiring[sheet] = dict(sorted(per.items()))
        ma, mb = da["meta"][sheet], db["meta"][sheet]
        meta_changed += [{"sheet": sheet, "item": k} for k in sorted(set(ma) | set(mb))
                         if ma.get(k) != mb.get(k)]
    return wiring, meta_changed


def _pins(pins) -> list[str]:
    return [f"{r}.{p}" for r, p in sorted(pins)[:_PIN_SAMPLE]]


def diff_nets(nets_a: dict[str, frozenset], nets_b: dict[str, frozenset],
              ref_map: dict[str, str] | None = None) -> dict:
    """The pure net comparison. Both arguments are ``{net name: frozenset((ref,
    pin))}`` (``netlist_partition._export_netlist``'s shape); ``ref_map`` maps a
    reannotated ``b`` reference back to its ``a`` reference.

    Nets are related through the pins BOTH netlists mention:

    * ``renamed`` — ``a`` net and ``b`` net correspond one-to-one and are named
      differently (``auto: true`` when both are KiCad auto-names).
    * ``changed`` — they correspond one-to-one and hold different pins.
    * ``merged``  — one ``b`` net holds common pins of several ``a`` nets.
    * ``split``   — one ``a`` net's common pins sit in several ``b`` nets.
    * ``added`` / ``removed`` — a net with no common pin on the other side.
    """
    ref_map = ref_map or {}
    nets_b = {n: frozenset((ref_map.get(r, r), p) for r, p in pins)
              for n, pins in nets_b.items()}
    owner_a = {pin: n for n, pins in nets_a.items() for pin in pins}
    owner_b = {pin: n for n, pins in nets_b.items() for pin in pins}
    a_to_b: dict[str, set] = {n: set() for n in nets_a}
    b_to_a: dict[str, set] = {n: set() for n in nets_b}
    for pin in owner_a.keys() & owner_b.keys():
        a_to_b[owner_a[pin]].add(owner_b[pin])
        b_to_a[owner_b[pin]].add(owner_a[pin])

    out: dict = {"renamed": [], "changed": [], "merged": [], "split": [],
                 "added": [], "removed": []}
    for nb in sorted(nets_b):
        if len(b_to_a[nb]) >= 2:
            out["merged"].append({
                "net": nb, "from": sorted(b_to_a[nb]),
                "pins": {na: _pins(nets_a[na] & nets_b[nb]) for na in sorted(b_to_a[nb])}})
        elif not b_to_a[nb]:
            out["added"].append({"net": nb, "pins": _pins(nets_b[nb]),
                                 "pin_count": len(nets_b[nb])})
    for na in sorted(nets_a):
        targets = a_to_b[na]
        if len(targets) >= 2:
            out["split"].append({
                "net": na, "into": sorted(targets),
                "pins": {nb: _pins(nets_a[na] & nets_b[nb]) for nb in sorted(targets)}})
        elif not targets:
            out["removed"].append({"net": na, "pins": _pins(nets_a[na]),
                                   "pin_count": len(nets_a[na])})
        else:
            (nb,) = targets
            if len(b_to_a[nb]) != 1:
                continue                  # part of a merge, said there
            if na != nb:
                out["renamed"].append({
                    "a": na, "b": nb, "pin_count": len(nets_b[nb]),
                    "auto": bool(_AUTO_NET.search(na) and _AUTO_NET.search(nb))})
            if nets_a[na] != nets_b[nb]:
                gained, lost = nets_b[nb] - nets_a[na], nets_a[na] - nets_b[nb]
                out["changed"].append({
                    "net": nb, **({"was": na} if na != nb else {}),
                    "pins_added": _pins(gained), "pins_removed": _pins(lost),
                    "pins_added_count": len(gained), "pins_removed_count": len(lost)})
    return out


def _export_nets(path: Path) -> dict[str, frozenset]:
    """The SR-1868 export, leaving the directory as found: kicad-cli drops a
    ``<project>.kicad_prl`` beside the schematic it loads, and a diff reads."""
    from silkroute.core.authoring.netlist_partition import _export_netlist
    prl = path.with_suffix(".kicad_prl")
    had_prl = prl.exists()
    try:
        return _export_netlist(path)
    finally:
        if not had_prl:
            prl.unlink(missing_ok=True)


def diff_schematics(a: Path | str, b: Path | str, *, nets: bool = True) -> dict:
    """Compare schematic ``a`` (before) with ``b`` (after). See the module
    docstring for the result's halves. ``nets=False`` skips the two kicad-cli
    netlist exports (``nets.checked`` is then false)."""
    try:
        da, db = load_design(a), load_design(b)
    except SchematicDiffError as e:
        return {"ok": False, "error": str(e), "a": str(a), "b": str(b)}
    sheets, sheets_moved, common = diff_sheets(da, db)
    parts, position, ref_map = diff_parts(da, db)
    labels, labels_moved = diff_labels(da, db, common)
    wiring, meta_changed = diff_drawn(da, db, common)
    position = {**position, "labels": labels_moved, "sheets": sheets_moved,
                "wiring": wiring}

    net_report: dict
    if not nets:
        net_report = {"checked": False, "reason": "nets=False"}
    else:
        try:
            net_report = {"checked": True,
                          **diff_nets(_export_nets(Path(a)), _export_nets(Path(b)), ref_map)}
        except RuntimeError as e:
            net_report = {"checked": False, "reason": str(e)}

    part_n = sum(len(parts[k]) for k in parts)
    sheet_n = len(sheets["added"]) + len(sheets["removed"]) + len(sheets["changed"])
    net_keys = ("renamed", "changed", "merged", "split", "added", "removed")
    net_n = sum(len(net_report.get(k, [])) for k in net_keys)
    electrical: bool | None = bool(part_n or sheet_n or net_n)
    if not electrical and not net_report["checked"]:
        electrical = None                 # the oracle was not asked
    label_n = sum(len(v) for v in labels.values())
    position_n = (len(position["symbols"]) + len(position["fields"])
                  + len(labels_moved) + len(sheets_moved))
    wiring_n = sum(c["added"] + c["removed"] for per in wiring.values() for c in per.values())
    summary = {
        "sheets_compared": len(common),
        "parts_added": len({p["ref"] for p in parts["added"]}),
        "parts_removed": len({p["ref"] for p in parts["removed"]}),
        "parts_changed": len(parts["changed"]),
        "parts_reannotated": len(parts["reannotated"]),
        "lib_symbols_changed": len(parts["lib_symbols_changed"]),
        "sheets_changed": sheet_n,
        **{f"nets_{k}": len(net_report.get(k, [])) for k in net_keys},
        "label_changes": label_n,
        "position_only": position_n,
        "wiring_items": wiring_n,
    }
    return {
        "ok": True, "a": str(a), "b": str(b),
        "identical": not (part_n or sheet_n or net_n or label_n or position_n
                          or wiring_n or meta_changed) and electrical is not None,
        "electrical_change": electrical,
        "summary": summary,
        "sheets": sheets,
        "parts": parts,
        "nets": net_report,
        "labels": labels,
        "position_only": position,
        "metadata_changed": meta_changed,
    }
