"""#157 — take an existing KiCad schematic in as a circuit spec, and say how
far the result can be trusted.

Two ways to read the nets, chosen with ``nets_from``:

* ``"kicad"`` — parts and nets come from ``kicad-cli sch export netlist`` of
  the file, so hierarchy of any depth, a sheet file drawn more than once,
  buses, mirrored symbols and junction rules are all KiCad's own answer. The
  sheet files are read only for each symbol's ``lib_id`` / unit and for the
  embedded ``lib_symbols``. Needs kicad-cli.
* ``"drawing"`` — :func:`~.sch_extractor.extract_spec` /
  :func:`~.sch_extractor.extract_multi_sheet_spec`: the connectivity is
  rebuilt from wire and label geometry. It keeps what only the drawing says
  (``net_style``, ``direction``, the R25 intent properties, ``subsystem``) and
  round-trips sheets this project emitted. On human-drawn projects it is NOT
  exact — measured on 11 hierarchical and 5 flat KiCad demos, none matched
  KiCad's netlist (``experiments/hier_corpus_157/results.md``).

Either way :func:`netlist_check` compares the spec with KiCad's netlist and the
result carries it, so a wrong spec is never returned as a plain success.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Iterable
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.authoring.netlist_partition import export_netlist
from silkrein.core.legacy_schematic import is_legacy_schematic
from silkrein.core.schematic_upgrade import current_format_text

from .sch.sheets_block import sheets_block_from_netlist
from .sch_extractor import (
    _discover_sub_sheets,
    _extract_lib_symbol_blocks,
    extract_multi_sheet_spec,
    extract_spec,
)

#: How many examples of each mismatch a check lists.
SAMPLE = 6
NETS_FROM = ("kicad", "drawing")
#: how a ``"drawing"`` read writes the symbol poses (#404).
POSE_KEYS = ("at_mm", "sch")
#: Joins the sheet names of a nested instance into ``PartSpec.sheet``, which is
#: one flat name (the emitter writes one file per name and does not nest).
SHEET_JOIN = "__"


def sheet_files(root_sch: Path | str) -> dict[str, str]:
    """``{sheet instance path: sheet file}`` by walking the ``(sheet …)``
    blocks from ``root_sch`` — ``"/"`` is the root, ``"/a/b/"`` sheet ``b``
    drawn on sheet ``a``. Files are POSIX paths relative to the root's
    directory (``Sheetfile`` is relative to the sheet that draws it). A file
    that is not on disk is listed and not descended into."""
    root_sch = Path(root_sch)
    base = root_sch.parent
    out: dict[str, str] = {"/": root_sch.name}
    todo = [("/", root_sch)]
    while todo:
        path, f = todo.pop()
        for sub in _discover_sub_sheets(sexpr.load(f)):
            child = (f.parent / sub["filename"]).resolve()
            sub_path = f"{path}{sub['name']}/"
            try:
                out[sub_path] = child.relative_to(base.resolve()).as_posix()
            except ValueError:
                out[sub_path] = sub["filename"]
            # an instance path cannot recurse through its own file
            if child.is_file() and sub_path.count("/") < 32:
                todo.append((sub_path, child))
    return out


def sheet_tree(nl: ET.Element, root_sch: Path | str | None = None) -> list[dict]:
    """One entry per sheet INSTANCE of a kicad-cli netlist, in its order:
    ``{path, depth, file, parts}``. ``file`` is relative to the root sheet's
    directory when ``root_sch`` is given (:func:`sheet_files`), else the bare
    file name the netlist carries."""
    files = sheet_files(root_sch) if root_sch is not None else {}
    count: dict[str, int] = {}
    for c in nl.findall(".//components/comp"):
        sp = c.find("sheetpath")
        path = (sp.get("names") if sp is not None else None) or "/"
        count[path] = count.get(path, 0) + 1
    out = []
    for sh in nl.findall(".//design/sheet"):
        path = sh.get("name") or "/"
        tb = sh.find("title_block")
        inner = path.strip("/")
        out.append({"path": path, "depth": len(inner.split("/")) if inner else 0,
                    "file": files.get(path)
                    or (tb.findtext("source") if tb is not None else None) or "",
                    "parts": count.get(path, 0)})
    return out


def kicad_nets(nl: ET.Element) -> dict[str, frozenset]:
    """``{net name: frozenset((ref, pin))}``; power symbols (``#…``) dropped."""
    nets: dict[str, frozenset] = {}
    for net in nl.findall(".//nets/net"):
        nets[net.get("name") or f"<code {net.get('code')}>"] = frozenset(
            (str(n.get("ref")), str(n.get("pin"))) for n in net.findall("node")
            if not str(n.get("ref")).startswith("#"))
    return nets


def pins_on_two_nets(nets: Iterable[tuple[str, Iterable[tuple[str, str, str]]]]) -> list[dict]:
    """The pins a spec cannot tell apart, of ``(net name, [(ref, pin number, pin name)])``.

    A spec names a pin by (reference, number). Where a symbol gives several pins one number,
    or none, and they sit on different nets, that key is on all of those nets and which pin
    is on which is gone (#911): exchanging two of them gives the same spec. One row per such
    key: ``{ref, pin, on: [{net, pin_name}]}``, the pin names being all that still tells
    them apart."""
    where: dict[tuple[str, str], set[tuple[str, str]]] = {}
    for net, nodes in nets:
        for ref, pin, name in nodes:
            where.setdefault((ref, pin), set()).add((net, name))
    return [{"ref": ref, "pin": pin,
             "on": [{"net": n, "pin_name": name} for n, name in sorted(on)]}
            for (ref, pin), on in sorted(where.items()) if len({n for n, _ in on}) > 1]


def _netlist_pins(nl: ET.Element) -> list[tuple[str, list[tuple[str, str, str]]]]:
    """:func:`pins_on_two_nets`' input from KiCad's netlist; power symbols dropped. KiCad
    writes a ``pinfunction`` as ``<name>_<number>``, so ``SCL_`` for a pin with no number."""
    return [(net.get("name") or f"<code {net.get('code')}>",
             [(str(n.get("ref")), str(n.get("pin")),
               (n.get("pinfunction") or "").removesuffix(f"_{n.get('pin')}"))
              for n in net.findall("node") if not str(n.get("ref")).startswith("#")])
            for net in nl.findall(".//nets/net")]


def pin_number_warnings(ambiguous: list[dict]) -> list[str]:
    """One warning per key of :func:`pins_on_two_nets`: the part, its nets, and the cure."""
    out = []
    for row in ambiguous:
        on = ", ".join(f"{o['pin_name'] or '(no name)'} on {o['net']}" for o in row["on"])
        what = (f"pins numbered {row['pin']!r}" if row["pin"] else "pins with no number")
        out.append(f"{row['ref']}: its symbol has several {what}, on different nets ({on}). A "
                   "spec names a pin by its number, so this one does NOT say which pin is on "
                   "which net. Give each pin of the symbol its own number in KiCad and read "
                   "the schematic again")
    return out


def _fmt(pins) -> list[str]:
    return [f"{r}.{p}" for r, p in sorted(pins)[:SAMPLE]]


def netlist_check(spec: dict, nl: ET.Element) -> dict:
    """``spec`` against KiCad's netlist ``nl`` of the schematic it came from.

    Parts are compared by reference (two entries of one reference must name
    different ``unit`` values). Nets are compared as a PARTITION of the pins,
    name-independent, over nets of two or more pins:

    * ``spec_shorts`` — a spec net holding pins of two or more KiCad nets;
    * ``spec_opens`` — a KiCad net whose pins sit on two or more spec nets;
    * ``pins_missing`` — pins of a KiCad net the spec puts on no net;
    * ``pins_unknown`` — spec pins KiCad's netlist does not have;
    * ``ambiguous_pins`` — (reference, number) keys on two or more KiCad nets, all of them
      listed in ``ambiguous`` (:func:`pins_on_two_nets`). Both sides of the comparison have
      then lost which pin is meant, so equal partitions prove nothing (#911).

    ``exact`` is true only when the parts agree, the partitions are equal and no pin is
    ambiguous.
    """
    k_refs = {str(c.get("ref")) for c in nl.findall(".//components/comp")
              if not str(c.get("ref")).startswith("#")}
    units: dict[str, list] = {}
    for p in spec["parts"]:
        units.setdefault(p["ref"], []).append(p.get("unit"))
    dup = {r for r, us in units.items()
           if len(us) > 1 and (None in us or len(set(us)) != len(us))}
    s_refs = {p["ref"] for p in spec["parts"]}

    k_all = kicad_nets(nl)
    knets = {n: pins for n, pins in k_all.items() if len(pins) >= 2}
    k_owner = {pin: n for n, pins in knets.items() for pin in pins}
    snets: dict[int, frozenset] = {}
    s_owner: dict[tuple, int] = {}
    twice = 0
    for i, n in enumerate(spec["nets"]):
        pins = frozenset((str(r), str(p)) for r, p in n["nodes"])
        for pin in pins:
            twice += pin in s_owner
            s_owner.setdefault(pin, i)
        if len(pins) >= 2:
            snets[i] = pins

    shorts, opens = [], []
    for i, pins in snets.items():
        hit = {k_owner[p] for p in pins if p in k_owner}
        if len(hit) >= 2:
            shorts.append({"spec_net": spec["nets"][i]["name"], "n_kicad_nets": len(hit),
                           "kicad_nets": sorted(hit)[:SAMPLE]})
    for name in sorted(knets):
        hit = {s_owner[p] for p in knets[name] if p in s_owner}
        if len(hit) >= 2:
            opens.append({"kicad_net": name, "n_spec_nets": len(hit),
                          "pins": _fmt(knets[name])})
    kset, sset = set(knets.values()), set(snets.values())
    missing = set(k_owner) - set(s_owner)
    known = {pin for pins in k_all.values() for pin in pins}
    unknown = {p for pins in snets.values() for p in pins} - known
    parts_exact = s_refs == k_refs and not dup
    ambiguous = pins_on_two_nets(_netlist_pins(nl))
    nets_exact = kset == sset and not ambiguous
    return {
        "exact": parts_exact and nets_exact,
        "parts": {
            "exact": parts_exact, "kicad": len(k_refs), "spec": len(s_refs),
            "missing_in_spec": len(k_refs - s_refs),
            "missing_sample": sorted(k_refs - s_refs)[:SAMPLE],
            "extra_in_spec": len(s_refs - k_refs),
            "extra_sample": sorted(s_refs - k_refs)[:SAMPLE],
            "duplicate_refs": len(dup), "duplicate_sample": sorted(dup)[:SAMPLE],
        },
        "nets": {
            "exact": nets_exact, "kicad": len(kset), "spec": len(sset),
            "identical": len(kset & sset),
            "spec_shorts": len(shorts), "shorts_sample": shorts[:SAMPLE],
            "spec_opens": len(opens), "opens_sample": opens[:SAMPLE],
            "pins_missing": len(missing), "pins_missing_sample": _fmt(missing),
            "pins_unknown": len(unknown), "pins_unknown_sample": _fmt(unknown),
            "pins_on_two_spec_nets": twice,
            "ambiguous_pins": len(ambiguous), "ambiguous": ambiguous,
        },
    }


def _lit(node: list, tag: str) -> str | None:
    n = sexpr.first(node, tag)
    if n is None:
        return None
    vals = [v for v in n[1:] if not isinstance(v, list)]
    return str(vals[0]) if vals else None


def _file_symbols(sch: Path, blocks: dict[str, str], conflicts: set[str],
                  lib_symbols: bool) -> dict[str, tuple[str, int]]:
    """``{symbol uuid: (symbol id, unit)}`` for the placed symbols of one sheet
    file; its embedded library blocks are added to ``blocks`` under the id.

    A symbol KiCad saved with a ``lib_name`` (its library copy differs from
    another of the same ``lib_id`` on the sheet) gets the id ``<lib>:<lib_name>``
    and its block is renamed to match, so two variants stay two symbols.
    """
    embedded = _extract_lib_symbol_blocks(current_format_text(sch)) if lib_symbols else {}
    out: dict[str, tuple[str, int]] = {}
    for sym in sexpr.load(sch)[1:]:
        if not isinstance(sym, list) or sexpr.tag_of(sym) != "symbol":
            continue
        uuid, lib_id = _lit(sym, "uuid"), _lit(sym, "lib_id")
        if not (uuid and lib_id):
            continue
        sid, block = lib_id, embedded.get(lib_id)
        variant = _lit(sym, "lib_name")
        if variant and variant in embedded:
            lib = lib_id.split(":", 1)[0] if ":" in lib_id else ""
            # A KiCad 5.99 sheet writes the library into the lib_name too.
            sid = variant if ":" in variant or not lib else f"{lib}:{variant}"
            block = embedded[variant].replace(f'(symbol "{variant}"', f'(symbol "{sid}"', 1)
        if block is not None and blocks.setdefault(sid, block) != block:
            conflicts.add(sid)
        out[uuid] = (sid, int(_lit(sym, "unit") or 1))
    return out


def _spec_net_name(raw: str, taken: set[str]) -> str:
    """KiCad's net name as a spec name: the leading ``/`` of a sheet-local
    name is dropped unless that would collide with another net."""
    name = raw
    if raw.startswith("/") and raw[1:] and raw[1:] not in taken:
        name = raw[1:]
    taken.add(name)
    return name


def root_sheet_warnings(parts: list[dict]) -> list[str]:
    """#767 — a read that leaves root-sheet parts on ``sheet: None`` beside named
    sheets rebuilds with those parts on a generated sub-sheet, not on the root page,
    which ``build_project`` leaves to the sheet boxes. One warning for that shape, else
    ``[]``."""
    named = {p["sheet"] for p in parts if p.get("sheet") is not None}
    root = sum(1 for p in parts if p.get("sheet") is None)
    if not named or not root:
        return []
    return [(f"{root} part(s) are drawn on the root sheet and carry `sheet: null` beside "
             f"{len(named)} named sheet(s): build_project draws them on a generated "
             "sub-sheet, not on the root page. Give those parts a sheet name to choose "
             "what it is called")]


def spec_from_netlist(root_sch: Path | str, nl: ET.Element, *,
                      lib_symbols: bool = True) -> dict:
    """The whole project under ``root_sch`` as one spec, read off KiCad's
    netlist ``nl`` of it.

    * a part per reference (one entry per placed unit, with ``unit``, when a
      part has several): ``ref``, ``value``, ``footprint``, ``symbol`` (the
      placed symbol's ``lib_id``) and ``sheet`` — ``None`` on the root, else
      the instance's sheet names joined with ``__``;
    * a net per KiCad net with two or more part pins, plus every NAMED net
      with one (an interface pin); one-pin ``unconnected-(…)`` / ``Net-(…)``
      nets are dropped;
    * ``_lib_symbols`` from the sheet files' embedded libraries;
      ``_meta.missing_symbols`` lists a symbol no sheet embeds,
      ``_meta.unresolved_parts`` a reference whose symbol was not found, and
      ``_meta.symbol_conflicts`` an id two sheets embed differently (the first
      sheet's copy is kept).
    """
    root_sch = Path(root_sch)
    tree = sheet_tree(nl, root_sch)
    by_uuid: dict[str, tuple[str, int]] = {}
    blocks: dict[str, str] = {}
    conflicts: set[str] = set()
    missing_files = []
    for rel in dict.fromkeys(s["file"] for s in tree):
        f = root_sch.parent / rel
        if not f.is_file():
            missing_files.append(rel)
            continue
        by_uuid.update(_file_symbols(f, blocks, conflicts, lib_symbols))

    parts, unresolved = [], []
    for c in nl.findall(".//components/comp"):
        ref = str(c.get("ref"))
        if ref.startswith("#"):
            continue
        sp = c.find("sheetpath")
        inner = ((sp.get("names") if sp is not None else "") or "").strip("/")
        placed = [by_uuid[u] for u in (c.findtext("tstamps") or "").split() if u in by_uuid]
        if not placed:
            src = c.find("libsource")
            unresolved.append(ref)
            placed = [(f"{src.get('lib')}:{src.get('part')}" if src is not None else "", 1)]
        units = sorted({u for _, u in placed})
        for u in units:
            part = {"ref": ref, "value": c.findtext("value") or "",
                    "footprint": c.findtext("footprint") or "",
                    "symbol": placed[0][0],
                    "sheet": SHEET_JOIN.join(inner.split("/")) if inner else None}
            if len(units) > 1 or u != 1:
                part["unit"] = u
            parts.append(part)

    nets = []
    taken: set[str] = set()
    for raw, pins in sorted(kicad_nets(nl).items()):
        auto = raw.startswith(("Net-(", "unconnected-"))
        if len(pins) < (2 if auto else 1):
            continue
        nets.append({"name": _spec_net_name(raw, taken),
                     "nodes": [list(p) for p in sorted(pins)]})

    spec: dict = {
        "_meta": {
            "source": str(root_sch), "nets_from": "kicad",
            "sheet_count": len(tree), "part_count": len({p["ref"] for p in parts}),
            "net_count": len(nets),
            "missing_symbols": sorted({p["symbol"] for p in parts} - set(blocks))
            if lib_symbols else None,
            "unresolved_parts": unresolved,
            "symbol_conflicts": sorted(conflicts),
            "missing_sheet_files": missing_files,
        },
        "parts": parts,
        "nets": nets,
    }
    if lib_symbols:
        used = {p["symbol"] for p in parts}
        spec["_lib_symbols"] = {k: v for k, v in blocks.items() if k in used}
    block = sheets_block_from_netlist(nl, sheet_files(root_sch), root_sch.parent, parts,
                                      SHEET_JOIN)
    if block:                         # #364: page order, titles and papers survive a rebuild
        spec["sheets"] = block
    return spec


def _refuse(reason: str, **extra) -> dict:
    return {"ok": False, "reason": reason, **extra}


def _to_sch_pose_keys(spec: dict) -> None:
    """#404: write each part's drawn pose as ``sch_at_mm`` / ``sch_rotation_deg``
    (schematic only) instead of ``at_mm`` / ``rotation_deg``, which also place the
    footprint of a part with no board pose of its own."""
    for p in spec.get("parts") or ():
        for old, new in (("at_mm", "sch_at_mm"), ("rotation_deg", "sch_rotation_deg")):
            if old in p:
                p[new] = p.pop(old)


def sch_to_spec(sch_path: Path | str, *, nets_from: str = "kicad", hierarchy: bool = True,
                lib_symbols: bool = True, check: bool = True,
                pose_keys: str = "at_mm") -> dict:
    """Read ``sch_path`` into a spec. Returns ``{ok, spec, nets_from, sheets,
    netlist_check, warnings}``, or ``{ok: False, reason}``.

    ``pose_keys="sch"`` (#404) writes a ``"drawing"`` read's symbol poses as
    ``sch_at_mm`` / ``sch_rotation_deg``, so a rebuild poses the symbols and the
    board places the footprints on its own. The default ``"at_mm"`` keeps the
    legacy keys, which also place the footprints.

    ``hierarchy=False`` reads the one sheet file alone and is a ``"drawing"``
    read only (KiCad's netlist always follows the hierarchy). ``check=False``
    skips the comparison with KiCad's netlist for a ``"drawing"`` read;
    ``netlist_check`` is then ``{checked: False, reason}``, as it is when
    kicad-cli is not available.
    """
    path = Path(sch_path)
    for name, got, allowed in (("nets_from", nets_from, NETS_FROM),
                               ("pose_keys", pose_keys, POSE_KEYS)):
        if got not in allowed:
            return _refuse(f"{name} must be one of {', '.join(allowed)}; got {got!r}")
    if is_legacy_schematic(path):
        return _refuse("legacy KiCad 5 schematic (.sch): open and save it in KiCad 6+ "
                       "first; kicad-cli 10 exports a netlist with no components for it")
    if path.suffix != ".kicad_sch" or not path.is_file():
        return _refuse(f"not a .kicad_sch file on disk: {path.name}")
    if not hierarchy and nets_from == "kicad":
        return _refuse("hierarchy=False reads one sheet file alone, which only "
                       "nets_from='drawing' can do: KiCad's netlist follows the hierarchy")

    warnings: list[str] = []
    nl = None
    oracle_reason = "check=False"
    if nets_from == "kicad" or (check and hierarchy):
        try:
            nl = export_netlist(path)
        except RuntimeError as e:
            oracle_reason = str(e)
            if nets_from == "kicad":
                return _refuse(f"{e}; nets_from='drawing' reads the nets from the wire "
                               "geometry without kicad-cli (not exact on human-drawn sheets)")
    elif check:
        oracle_reason = ("a single sheet of a hierarchy has no netlist of its own to "
                         "compare with")

    if nets_from == "kicad":
        spec = spec_from_netlist(path, nl, lib_symbols=lib_symbols)
        meta = spec["_meta"]
        if meta["unresolved_parts"]:
            warnings.append(f"{len(meta['unresolved_parts'])} part(s) had no placed symbol "
                            "in the sheet files; `symbol` is KiCad's libsource for them")
        if meta["symbol_conflicts"]:
            warnings.append(f"{len(meta['symbol_conflicts'])} symbol id(s) are embedded "
                            "differently by two sheets; the first copy was kept "
                            "(`_meta.symbol_conflicts`)")
        if meta["missing_symbols"]:
            warnings.append(f"{len(meta['missing_symbols'])} symbol(s) are not embedded in "
                            "any sheet (`_meta.missing_symbols`)")
    else:
        spec = extract_multi_sheet_spec(path) if hierarchy else extract_spec(path)
        spec.setdefault("_meta", {})["nets_from"] = "drawing"
        if not lib_symbols:
            spec.pop("_lib_symbols", None)
        if pose_keys == "sch":
            _to_sch_pose_keys(spec)

    warnings += root_sheet_warnings(spec.get("parts") or [])
    if nl is None:
        report = {"checked": False, "reason": oracle_reason}
        warnings += pin_number_warnings(pins_on_two_nets(
            (n["name"], [(str(r), str(p), "") for r, p in n["nodes"]]) for n in spec["nets"]))
        if nets_from == "drawing":
            warnings.append("the nets were read from the drawing and NOT compared with "
                            f"KiCad's netlist ({oracle_reason})")
    else:
        report = {"checked": True, **netlist_check(spec, nl)}
        n = report["nets"]
        warnings += pin_number_warnings(n["ambiguous"])
        if not (report["parts"]["exact"] and n["identical"] == n["kicad"] == n["spec"]):
            warnings.append(
                f"the spec does not match KiCad's netlist: {n['spec_shorts']} spec net(s) "
                f"join separate KiCad nets, {n['spec_opens']} KiCad net(s) are split, "
                f"{n['pins_missing']} connected pin(s) are missing, "
                f"{report['parts']['missing_in_spec']} part(s) are missing"
                + ("; use nets_from='kicad'" if nets_from == "drawing" else ""))
    return {
        "ok": True, "nets_from": nets_from, "spec": spec,
        "sheets": sheet_tree(nl, path) if nl is not None else None,
        "netlist_check": report, "warnings": warnings,
    }
