"""#468 — is an exported fab package complete for the board it came from?

Questions a fab or an assembler would otherwise answer for you, late:

* **layers** — every fab layer the board USES (copper, mask, paste, silkscreen,
  outline) has a gerber. "Uses" is read from the items on it — pads (with
  ``*.Cu`` / ``F&B.Cu`` / ``*.Mask`` expanded), tracks, vias, zones and visible
  graphics — not from the ``(layers …)`` table. A pad that names ``F.Paste`` on
  a board whose table does not declare it gets no paste gerber from KiCad; the
  row says ``declared: false``, which is that cause (#105).
* **gerbers_vs_board** — ``diff_gerbers_vs_pcb``'s checks, unchanged: copper
  layer set, outline size, drill hits per kind and size, each hole's position, what
  every layer draws (``layer_content``, #858) and, with a ``manifest.json`` in the
  package, the hash of every gerber and drill file.
* **pnp_vs_bom** — the pick-and-place file and the BOM name the same parts, and
  no part the BOM marks DNP is placed.
* **pnp_vs_board** — every placement row's X, Y, side and rotation are its
  footprint's, on the origin the gerbers are on (:mod:`.fab_placement`, #707).
* **placement_complete**, **bom_vs_schematic** — every part of the current design is in
  the placement file and in each BOM, with its value (:mod:`.fab_package_parts`, #858).
* **features_on_board** — every fiducial, mounting hole, test point and mouse bite is
  inside the board outline, which KiCad's DRC does not check (#901).

Nothing here writes a file or re-derives a verdict the called checks own.
"""
from __future__ import annotations

import csv
import re
from collections.abc import Iterable
from pathlib import Path

#: fab layers that must reach a gerber when anything is on them
_FAB_LAYER = re.compile(r"^(?:F|B|In\d+)\.Cu$|^[FB]\.(?:Mask|Paste|SilkS)$|^Edge\.Cuts$")
_GRAPHIC_TAGS = ("fp_line", "fp_rect", "fp_circle", "fp_arc", "fp_poly", "fp_text",
                 "fp_text_box", "gr_line", "gr_rect", "gr_circle", "gr_arc", "gr_poly",
                 "gr_text", "gr_text_box", "property", "dimension")
_POS_NAMES = ("pick_and_place.csv",)
_REF_COLUMNS = ("refs", "reference", "references", "designator", "designators", "ref",
                "reference designator")
_RANGE = re.compile(r"^([A-Za-z_#]+)(\d+)-(?:\1)?(\d+)$")
#: names listed in one row
_ROW_NAMES = 8


def _declared(root: list) -> tuple[list[str], set[str]]:
    """``(copper, declared)`` from the board's ``(layers …)`` table."""
    from silkrein.core import sexpr
    table = sexpr.first(root, "layers") or []
    names = [str(e[1]) for e in table[1:]
             if isinstance(e, list) and len(e) >= 2 and isinstance(e[0], int)]
    return [n for n in names if n.endswith(".Cu")], set(names)


def _expand(name: str, copper: list[str]) -> list[str]:
    if name == "*.Cu":
        return copper
    if name == "F&B.Cu":
        return ["F.Cu", "B.Cu"]
    if name.startswith("*."):
        return [f"F.{name[2:]}", f"B.{name[2:]}"]
    return [name]


def _hidden(node: list) -> bool:
    from silkrein.core import sexpr
    effects = sexpr.first(node, "effects") or []
    # atoms are sexpdata Symbols, which do not compare equal to str; a quoted
    # text that reads "hide" is not one (tag_of reads a bare symbol only)
    bare = {sexpr.tag_of([a]) for a in (*node[1:], *effects[1:]) if not isinstance(a, list)}
    flags = {str(sexpr.value_of(n, "hide")) for n in (node, effects)}
    return "hide" in bare or "yes" in flags


def board_layers_used(pcb: str | Path) -> dict[str, dict[str, int]]:
    """Fab layer -> ``{kind: count}`` of the items on it (kinds: ``pads``,
    ``tracks``, ``vias``, ``zones``, ``graphics``)."""
    from silkrein.core import sexpr
    root = sexpr.load(Path(pcb))
    copper, _ = _declared(root)
    used: dict[str, dict[str, int]] = {}

    def add(layers, kind: str) -> None:
        for raw in layers:
            for name in _expand(str(raw), copper):
                if _FAB_LAYER.match(name):
                    row = used.setdefault(name, {})
                    row[kind] = row.get(kind, 0) + 1

    for pad in sexpr.find_all(root, "pad"):
        add((sexpr.first(pad, "layers") or [None])[1:], "pads")
    for tag in ("segment", "arc"):        # an outline's (arc …) point has no layer
        for t in sexpr.find_all(root, tag):
            lay = sexpr.value_of(t, "layer")
            if lay is not None:
                add([lay], "tracks")
    for via in sexpr.find_all(root, "via"):
        if sexpr.first(via, "at") is not None:
            # a through via plots on every copper layer it spans; KiCad writes
            # only the two ends, so a through via is all of them
            add(copper, "vias")
    for zone in sexpr.find_all(root, "zone"):
        lays = sexpr.first(zone, "layers")
        add(lays[1:] if lays else [sexpr.value_of(zone, "layer")], "zones")
    for tag in _GRAPHIC_TAGS:
        for g in sexpr.find_all(root, tag):
            lay = sexpr.value_of(g, "layer")
            if lay is not None and not _hidden(g):
                add([lay], "graphics")
    return used


# --- gerbers ---------------------------------------------------------------------

def _gerber_layers(fab_dir: Path) -> set[str]:
    from silkrein.fab.gerber_inspect import inspect_gerbers
    insp = inspect_gerbers(fab_dir)
    return {li["name"] for li in insp.layers}


def layer_check(pcb: str | Path, fab_dir: str | Path, *, have: set[str] | None = None) -> dict:
    """``{name: "layers", ok, missing: [{layer, used_by, declared}], gerber_layers}``.
    ``have``: the layers with a gerber, when the caller has read them already."""
    from silkrein.core import sexpr
    used = board_layers_used(pcb)
    _, declared = _declared(sexpr.load(Path(pcb)))
    if have is None:
        have = _gerber_layers(Path(fab_dir))
    missing = [{"layer": lay, "used_by": used[lay], "declared": lay in declared}
               for lay in sorted(used) if lay not in have]
    return {"name": "layers", "ok": not missing, "missing": missing,
            "used": len(used), "gerber_layers": len(have)}


# --- pick-and-place vs BOM --------------------------------------------------------

def _expand_refs(cell: str) -> list[str]:
    out: list[str] = []
    for tok in re.split(r"[,\s]+", cell or ""):
        m = _RANGE.match(tok)
        if m:
            out += [f"{m.group(1)}{i}" for i in range(int(m.group(2)), int(m.group(3)) + 1)]
        elif tok:
            out.append(tok)
    return out


def _bom_parts(bom: Path) -> tuple[set[str], set[str]] | None:
    """``(populated, dnp)`` references of a ``kicad-cli sch export bom`` CSV;
    ``None`` when it has no reference column."""
    with bom.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    head = [h.strip().lower() for h in rows[0]] if rows else []
    ref_col = next((head.index(c) for c in _REF_COLUMNS if c in head), None)
    if ref_col is None:
        return None
    dnp_col = head.index("dnp") if "dnp" in head else None
    populated: set[str] = set()
    dnp: set[str] = set()
    for r in rows[1:]:
        if len(r) <= ref_col:
            continue
        refs = _expand_refs(r[ref_col])
        flag = dnp_col is not None and len(r) > dnp_col and r[dnp_col].strip() not in (
            "", "0", "no", "No", "false", "False")
        (dnp if flag else populated).update(refs)
    return populated, dnp


def _find(fab_dir: Path, names: tuple[str, ...], pattern: str) -> Path | None:
    for n in names:
        if (fab_dir / n).is_file():
            return fab_dir / n
    return next(iter(sorted(fab_dir.glob(pattern))), None)


def _sorted(refs) -> list[str]:
    def key(r: str):
        m = re.match(r"([A-Za-z_#]*)(\d*)", r)
        return (m.group(1), int(m.group(2) or 0), r)
    return sorted(refs, key=key)


def pnp_bom_check(fab_dir: str | Path, excluded: Iterable[str] = ()) -> dict:
    """``{name: "pnp_vs_bom", ok, ...}``: the parts placed, the parts the BOM
    populates, and the three ways they can disagree. ``checked: False`` (and
    ``ok: False``) when either file is missing. A part in ``excluded`` (kept out of
    placement files by the design, a test point) may be in the BOM alone."""
    from silkrein.fab.fab_dnp import pos_refs
    d = Path(fab_dir)
    pos = _find(d, _POS_NAMES, "*pos*.csv")
    # the raw BOM carries a DNP column; a vendor BOM leaves DNP parts out
    bom = _find(d, ("bom.csv",), "bom*.csv")
    if pos is None or bom is None:
        absent = [n for n, p in (("pick-and-place CSV", pos), ("BOM CSV", bom)) if p is None]
        return {"name": "pnp_vs_bom", "ok": False, "checked": False,
                "reason": f"no {' and no '.join(absent)} in the package"}
    parts = _bom_parts(bom)
    if parts is None:
        return {"name": "pnp_vs_bom", "ok": False, "checked": False,
                "reason": f"{bom.name} has no reference column"}
    placed = set(pos_refs(pos))
    populated, dnp = parts
    rows = {
        "placed_dnp": _sorted(placed & dnp),
        "placed_not_in_bom": _sorted(placed - populated - dnp),
        "in_bom_not_placed": _sorted(populated - placed - set(excluded)),
    }
    out = {"name": "pnp_vs_bom", "ok": not any(rows.values()), "checked": True,
           "pos": pos.name, "bom": bom.name, "placed": len(placed),
           "bom_populated": len(populated), "bom_dnp": len(dnp)}
    for k, v in rows.items():
        if v:
            out[k] = v[:_ROW_NAMES]
            out[f"{k}_count"] = len(v)
    return out


# --- the whole package ------------------------------------------------------------

def check_fab_package(pcb: str | Path, fab_dir: str | Path,
                      sch: str | Path | None = None) -> dict:
    """Every completeness check of the package in ``fab_dir`` (an
    ``export_fab_package`` out_dir, or a flat gerber + drill folder) against
    ``pcb`` and its schematic (``sch``, else the one the board was made from).
    ``{ok, checks: [{name, ok, ...}], not_compared: [{what, why}], errors}``."""
    from silkrein.fab.fab_package_parts import package_checks
    from silkrein.fab.fab_placement import placement_checks
    from silkrein.fab.gerber_inspect import diff_gerbers_vs_pcb
    from silkrein.layout.authoring.pcb.feature_outline import features_on_board
    d = Path(fab_dir)
    if not d.is_dir():
        return {"ok": False, "checks": [], "not_compared": [],
                "errors": [f"no such directory: {d}"]}
    checks = [layer_check(pcb, d)]
    manifest = d / "manifest.json" if (d / "manifest.json").is_file() else None
    diff = diff_gerbers_vs_pcb(d, pcb, manifest=manifest).to_dict()
    checks += [{"name": c["name"], "ok": bool(c["ok"]),
                **({"detail": c.get("detail")} if not c["ok"] or c["name"] == "layer_content"
                   else {})}
               for c in diff["checks"]]
    pos = _find(d, _POS_NAMES, "*pos*.csv")
    parts, skipped = package_checks(Path(pcb), d, pos, Path(sch) if sch else None)
    checks.append(pnp_bom_check(d, parts[0].get("excluded", ())))
    checks += placement_checks(pcb, pos, diff["checks"])
    checks += parts
    checks.append({"name": "features_on_board", **features_on_board(pcb)})
    return {"ok": not diff["errors"] and all(c["ok"] for c in checks),
            "checks": checks, "not_compared": [*diff["not_compared"], *skipped],
            "errors": diff["errors"], "degraded": diff["degraded"]}
