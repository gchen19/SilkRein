"""SR-2582 — carry a schematic that was edited OUTSIDE ``build_project`` to its board.

``schematic_parity_sync`` (SR-1797) is the build's own tail: it adds the symbol
fields the footprints lack and names the pads of one-pin nets, and by design
"never renames a net the board already carries" — inside a build the board and
the schematic are emitted from one spec, so a differing name is a bug to report
(SR-1974), not something to paper over. An agent that renames a net or changes a
value in the ``.kicad_sch`` afterwards is in the opposite position: the
schematic is now the authority, and nothing carried it to the board.

This module is that carrier — KiCad's *Update PCB from Schematic*, for the edits
that need no new geometry:

* **nets** — every pad gets the net name KiCad's netlist of the schematic gives
  its pin. A board net whose pads ALL moved to one schematic net is renamed (or
  merged into that net when the board already has it) as a whole, so its
  tracks, vias and zones follow; anything else is re-netted pad by pad and the
  copper is left where it is — the DRC delta is what says which track now
  shorts or dangles. The net classes and custom rules of a renamed net follow it
  in the ``.kicad_pro`` / ``.kicad_dru`` (#1161, :mod:`.net_rename_rules`); a net split
  off another gets a warning when it had a class there (#1245).
* **fields** — the SR-1797 pass (missing symbol fields onto the footprint), plus
  ``Value`` and any mirrored field whose value changed.
* **attributes** (SR-2612) — the footprint's ``(attr …)`` assembly flags follow
  the symbol: ``dnp`` and ``exclude_from_bom`` both ways,
  ``exclude_from_pos_files`` only ever added (``footprint_attrs`` says why).
  ``sync.attrs_updated`` lists ``{ref, attr, from, to}``.

What it cannot do it REFUSES, by reference, with nothing written: a schematic
part with pins and no footprint on the board (placing one is ``build_project``'s
job), one reference on two symbols, and a footprint KiCad linked to one sheet
whose reference the schematic now has on another.

Both board net dialects are handled (SR-1931): our emitter's ``(net N "name")``
table with id references, and KiCad 10's own table-less ``(net "name")``.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

from silkrein.core.authoring.board_record import rewrite_bytes
from silkrein.core.authoring.sheet_record import left_by_tools
from silkrein.core.drc import carry_project

from . import footprint_attrs as fa
from . import net_rename_rules as nrr
from . import schematic_parity_sync as sps

_FOOTPRINT = re.compile(r"^\t\(footprint\s", re.MULTILINE)
_FP_NAME = re.compile(r'\(footprint\s+"((?:[^"\\]|\\.)*)"')
_REFERENCE = re.compile(r'\(property\s+"Reference"\s+"((?:[^"\\]|\\.)*)"')
_SHEETNAME = re.compile(r'\(sheetname\s+"((?:[^"\\]|\\.)*)"\)')
_PROP_VALUE = re.compile(r'\(property\s+"((?:[^"\\]|\\.)*)"\s+"((?:[^"\\]|\\.)*)"')
_NET_ANY = re.compile(r'\(net\s+(?:(\d+)\s*)?(?:"((?:[^"\\]|\\.)*)")?\)')
_NET_ID_NAME = re.compile(r'\(net (\d+) "((?:[^"\\]|\\.)*)"\)')
_NET_ROW = re.compile(r'^\t\(net (\d+) "((?:[^"\\]|\\.)*)"\)\n', re.MULTILINE)
_NET_ID = re.compile(r"\(net (\d+)\)")
_NET_NAME = re.compile(r'\((net|net_name) "((?:[^"\\]|\\.)*)"\)')
# How many refs / pads one refusal or report line lists.
_SAMPLE = 12


class SyncRefused(ValueError):
    """The board cannot be brought to the schematic by this pass. ``kind`` is
    ``missing_footprint`` | ``duplicate_reference`` | ``sheet_mismatch`` (``refs``
    names every offender), or ``arguments`` | ``no_board`` | ``no_schematic`` |
    ``no_netlist`` | ``unverifiable`` from the file-level entry point."""

    def __init__(self, kind: str, refs: list, reason: str) -> None:
        super().__init__(reason)
        self.kind, self.refs = kind, refs


def _as_board_stores(name: str) -> str:
    """A net name as KiCad writes it on a pad. The XML netlist un-escapes names;
    KiCad builds ``Net-(REF-PINNAME)`` — like the ``unconnected-(…)`` form SR-1974
    already re-escapes — from the ESCAPED pin name, so ``Net-(J4-SWCLK/TCK)`` in
    the XML is ``Net-(J4-SWCLK{slash}TCK)`` on the board (4 such nets on
    solar_charger; written un-escaped they are 8 ``net_conflict`` pads)."""
    return name.replace("/", "{slash}") if name.startswith("Net-(") else name


def read_netlist(root: ET.Element) -> dict:
    """What the sync needs from ``schematic_parity_sync.export_netlist``'s
    tree: the SR-1797 ``identity`` (net names as the board stores them) plus
    ``comps`` — ``{ref: {value, footprint, sheet, attrs}}``, ``attrs`` being the
    ``Datasheet`` / ``Description`` a footprint may repeat — and ``duplicates``
    (a reference carried by two symbols)."""
    comps: dict[str, dict] = {}
    seen: Counter = Counter()
    for comp in root.iter("comp"):
        ref = str(comp.get("ref"))
        seen[ref] += 1
        sheet = comp.find("sheetpath")
        comps[ref] = {"value": comp.findtext("value") or "",
                      "footprint": comp.findtext("footprint") or "",
                      "sheet": sheet.get("names") if sheet is not None else None,
                      "attrs": {f.get("name"): (f.text or "") for f in comp.iter("field")
                                if f.get("name") in ("Datasheet", "Description")}}
    identity = sps.identity_from_netlist(root)
    for key in ("pin_nets", "single_pin_nets"):
        identity[key] = {pin: _as_board_stores(n) for pin, n in identity[key].items()}
    return {"identity": identity, "comps": comps, "flags": fa.netlist_flags(root),
            "duplicates": sorted(r for r, n in seen.items() if n > 1)}


def _footprints(text: str) -> list[dict]:
    """``[{ref, name, sheet, start, end}]`` for every footprint block."""
    out = []
    for m in _FOOTPRINT.finditer(text):
        start = m.start() + 1
        end = sps._block_end(text, start)
        block = text[start:end]
        ref = _REFERENCE.search(block)
        if not ref:
            continue
        name, sheet = _FP_NAME.match(block), _SHEETNAME.search(block)
        out.append({"ref": sps._unescape(ref.group(1)),
                    "name": sps._unescape(name.group(1)) if name else "",
                    "sheet": sps._unescape(sheet.group(1)) if sheet else None,
                    "start": start, "end": end})
    return out


def check_refusals(text: str, netlist: dict) -> dict:
    """Raise :class:`SyncRefused` for what this pass cannot carry; otherwise
    return the two things it reports and leaves alone: ``extra_footprints``
    (on the board, not in the schematic and not marked ``board_only``) and
    ``footprint_mismatch`` (the schematic names another library
    footprint than the board carries)."""
    comps, pin_nets = netlist["comps"], netlist["identity"]["pin_nets"]
    if netlist["duplicates"]:
        refs = netlist["duplicates"]
        msg = (f"the schematic has {len(refs)} reference(s) on more than one symbol "
               f"({', '.join(refs[:_SAMPLE])}) — a pad cannot be matched to one pin; "
               "annotate the schematic first")
        raise SyncRefused("duplicate_reference", refs, msg)
    fps = _footprints(text)
    on_board = {fp["ref"] for fp in fps}
    missing = sorted({ref for ref, _pin in pin_nets} - on_board)
    if missing:
        named = ", ".join(f"{r} ({comps.get(r, {}).get('footprint') or 'no footprint'})"
                          for r in missing[:_SAMPLE])
        msg = (f"{len(missing)} schematic part(s) have no footprint on the board: {named} "
               "— this pass carries names and fields, it does not place footprints; "
               "rebuild the board (build_project) or add them in the PCB editor")
        raise SyncRefused("missing_footprint", missing, msg)
    moved = sorted(
        ({"ref": fp["ref"], "board_sheet": fp["sheet"],
          "schematic_sheet": comps[fp["ref"]]["sheet"]}
         for fp in fps
         if fp["sheet"] and fp["ref"] in comps and comps[fp["ref"]]["sheet"]
         and fp["sheet"] != comps[fp["ref"]]["sheet"]),
        key=lambda m: m["ref"])
    if moved:
        named = ", ".join(f"{m['ref']} (board {m['board_sheet']}, schematic "
                          f"{m['schematic_sheet']})" for m in moved[:_SAMPLE])
        msg = (f"{len(moved)} footprint(s) are linked to one sheet and their reference "
               f"is on another in the schematic: {named} — matching by reference would "
               "tie each to a different symbol than KiCad linked it to")
        raise SyncRefused("sheet_mismatch", [m["ref"] for m in moved], msg)
    return {
        "extra_footprints": sorted(on_board - set(comps) - fa.board_only(text)),
        "footprint_mismatch": [
            {"ref": fp["ref"], "board": fp["name"], "schematic": comps[fp["ref"]]["footprint"]}
            for fp in fps if fp["ref"] in comps and comps[fp["ref"]]["footprint"]
            and fp["name"] and comps[fp["ref"]]["footprint"] != fp["name"]],
    }


# --- fields --------------------------------------------------------------------

def update_fields(text: str, netlist: dict) -> tuple[str, list]:
    """Rewrite ``Value``, ``Datasheet``, ``Description`` and every mirrored field
    the footprint ALREADY carries with another value than the schematic's (a
    missing one is the SR-1797 pass's to add). Returns ``(text, [{ref, field,
    from, to}])``."""
    comps, fields = netlist["comps"], netlist["identity"]["fields"]
    updated: list = []
    out, pos = [], 0
    for fp in _footprints(text):
        ref = fp["ref"]
        if ref not in comps:
            continue
        want = {**fields.get(ref, {}), **comps[ref].get("attrs", {})}
        if comps[ref]["value"] is not None:
            want["Value"] = comps[ref]["value"]
        block = text[fp["start"]:fp["end"]]
        edits = []
        for m in _PROP_VALUE.finditer(block):
            name, have = sps._unescape(m.group(1)), sps._unescape(m.group(2))
            if name in want and want[name] != have:
                edits.append((m.start(2), m.end(2), sps._escape(want[name])))
                updated.append({"ref": ref, "field": name, "from": have, "to": want[name]})
        for a, b, new in sorted(edits, reverse=True):
            block = block[:a] + new + block[b:]
        out += [text[pos:fp["start"]], block]
        pos = fp["end"]
    return ("".join(out) + text[pos:] if updated else text), updated


# --- attributes (SR-2612) --------------------------------------------------------

def sync_attrs(text: str, flags: dict) -> tuple[str, list]:
    """Bring each footprint's DNP / BOM / position-file flags to its symbol's
    (:func:`footprint_attrs.wanted`). Returns ``(text, [{ref, attr, from, to}])``."""
    want = fa.wanted(fa.board_flags(text), flags)
    return fa.set_flags(text, want)


# --- nets ----------------------------------------------------------------------

def _pad_nets(text: str) -> list[dict]:
    """``[{ref, pad, net, at, end}]`` — every numbered pad, with the span of its
    block; ``net`` is ``""`` for a pad that carries none."""
    out = []
    for fp in _footprints(text):
        block = text[fp["start"]:fp["end"]]
        for m in sps._PAD.finditer(block):
            number = sps._unescape(m.group(1))
            if not number:
                continue
            end = sps._block_end(block, m.start())
            net = sps._PAD_NET.search(block[m.start():end])
            out.append({"ref": fp["ref"], "pad": number,
                        "net": sps._unescape(net.group(1)) if net else "",
                        "at": fp["start"] + m.start(), "end": fp["start"] + end})
    return out


def _whole_net_moves(pads: list[dict], pin_nets: dict) -> dict[str, str]:
    """``{board net: schematic net}`` for each board net whose every pad the
    schematic knows sits on ONE schematic net of another name."""
    targets: dict[str, set] = {}
    for p in pads:
        want = pin_nets.get((p["ref"], p["pad"]))
        if p["net"] and want is not None:
            targets.setdefault(p["net"], set()).add(want)
    return {b: next(iter(t)) for b, t in targets.items() if len(t) == 1 and b not in t}


def _apply_whole_net_moves(text: str, moves: dict[str, str]) -> str:
    """Rename every moved net at once (so ``A``↔``B`` swaps cleanly). With a net
    table, two ids that end on one name collapse onto the lower id and the other
    row is dropped; id-only references follow."""
    esc = {sps._escape(b): sps._escape(s) for b, s in moves.items()}
    decls = {int(m.group(1)): m.group(2) for m in _NET_ROW.finditer(text)}
    if not decls:                         # KiCad 10: names only
        return _NET_NAME.sub(
            lambda m: f'({m.group(1)} "{esc.get(m.group(2), m.group(2))}")', text)
    new_name = {i: esc.get(n, n) for i, n in decls.items()}
    keep: dict[str, int] = {}
    for i in sorted(new_name):
        keep.setdefault(new_name[i], i)
    idmap = {i: keep[n] for i, n in new_name.items()}
    dropped = {i for i, j in idmap.items() if i != j}
    text = _NET_ROW.sub(lambda m: "" if int(m.group(1)) in dropped else m.group(0), text)

    def named(m: re.Match) -> str:
        i = int(m.group(1))
        if i not in idmap:
            return m.group(0)
        return f'(net {idmap[i]} "{new_name[i]}")'
    text = _NET_ID_NAME.sub(named, text)
    text = _NET_ID.sub(lambda m: f"(net {idmap.get(int(m.group(1)), int(m.group(1)))})", text)
    return re.sub(r'\(net_name "((?:[^"\\]|\\.)*)"\)',
                  lambda m: f'(net_name "{esc.get(m.group(1), m.group(1))}")', text)


def _apply_pad_nets(text: str, pin_nets: dict) -> tuple[str, list]:
    """Give each pad that still disagrees its schematic net, pad by pad.
    Returns ``(text, [{pad, from, to}])``; new names extend the net table."""
    decl_rows = list(_NET_ROW.finditer(text))
    ids = {m.group(2): int(m.group(1)) for m in decl_rows}
    next_id = max(ids.values(), default=0) + 1
    new_rows: list[tuple[int, str]] = []
    changes, edits = [], []
    for p in _pad_nets(text):
        want = pin_nets.get((p["ref"], p["pad"]))
        if want is None or want == p["net"]:
            continue
        name = sps._escape(want)
        if decl_rows:
            if name not in ids:
                ids[name] = next_id
                new_rows.append((next_id, name))
                next_id += 1
            node = f'(net {ids[name]} "{name}")'
        else:
            node = f'(net "{name}")'
        block = text[p["at"]:p["end"]]
        has = _NET_ANY.search(block)
        if has:
            edits.append((p["at"] + has.start(), p["at"] + has.end(), node))
        else:
            at = p["at"] + len(block[:-1].rstrip())
            edits.append((at, at, "\n\t\t\t" + node))
        changes.append({"pad": f"{p['ref']}.{p['pad']}", "from": p["net"], "to": want})
    for a, b, new in sorted(edits, reverse=True):
        text = text[:a] + new + text[b:]
    if new_rows:
        at = decl_rows[-1].end()
        text = text[:at] + "".join(f'\t(net {i} "{n}")\n' for i, n in new_rows) + text[at:]
    return text, changes


def sync_nets(text: str, pin_nets: dict) -> tuple[str, dict]:
    """Bring every pad's net name to the schematic's. Returns ``(text,
    {nets_renamed, nets_merged, pads_named, pads_renetted})``."""
    pads = _pad_nets(text)
    moves = _whole_net_moves(pads, pin_nets)
    # A destination no board net vacates and one already holds is a merge.
    staying = {p["net"] for p in pads if p["net"]} - set(moves)
    count = Counter(p["net"] for p in pads)
    renamed = [{"from": b, "to": s, "pads": count[b]}
               for b, s in sorted(moves.items()) if s not in staying]
    merged = [{"from": b, "into": s, "pads": count[b]}
              for b, s in sorted(moves.items()) if s in staying]
    if moves:
        text = _apply_whole_net_moves(text, moves)
    text, changes = _apply_pad_nets(text, pin_nets)
    return text, {
        "nets_renamed": renamed, "nets_merged": merged,
        "pads_named": [c for c in changes if not c["from"]],
        "pads_renetted": [c for c in changes if c["from"]],
    }


# --- the whole pass ------------------------------------------------------------

def sync_text(pcb_text: str, netlist: dict) -> tuple[str, dict]:
    """The pure pass: ``(new_text, report)``. Raises :class:`SyncRefused`.
    ``new_text is pcb_text`` when nothing had to change."""
    report = check_refusals(pcb_text, netlist)
    identity = netlist["identity"]
    # Fields only from the SR-1797 pass: pads are named below, in either dialect.
    text, added = sps.sync_board_text(pcb_text, {**identity, "single_pin_nets": {}})
    text, updated = update_fields(text, netlist)
    text, attrs = sync_attrs(text, netlist.get("flags", {}))
    text, nets = sync_nets(text, identity["pin_nets"])
    report = {"fields_added": added["fields_added"], "fields_updated": updated,
              "attrs_updated": attrs, **nets, **report}
    changed = bool(added["fields_added"] or updated or attrs or any(nets.values()))
    return (text if changed else pcb_text), report


def sync_warnings(report: dict, net_names: dict, pcb_path: Path,
                  sch_path: Path | None = None, *, graded: bool = False) -> list[str]:
    """What the caller must not miss: copper left on an old net, a net class or rule
    that did not follow a renamed or split one, and what the pass reports and leaves
    alone. ``graded``: the DRC delta was measured."""
    out = []
    if report["pads_renetted"]:
        n = len(report["pads_renetted"])
        out.append(f"{n} pad(s) changed net pad by pad — tracks, vias and zones were NOT "
                   "re-netted with them; read drc_delta for the shorts and opens, then "
                   "re-route those nets")
    out += nrr.carry_warnings(report, pcb_path, sch_path, graded=graded)
    if report["extra_footprints"]:
        refs = report["extra_footprints"]
        out.append(f"{len(refs)} footprint(s) are not in the schematic and were left alone: "
                   f"{', '.join(refs[:_SAMPLE])}")
    if report["footprint_mismatch"]:
        refs = [m["ref"] for m in report["footprint_mismatch"]]
        out.append(f"{len(refs)} part(s) name another footprint in the schematic than the "
                   f"board carries (not swapped): {', '.join(refs[:_SAMPLE])}")
    if net_names.get("renamed"):
        out.append(f"{len(net_names['renamed'])} net name(s) still differ after the sync — "
                   "see net_names.renamed")
    return out


# --- files: staging, the DRC delta, the write ----------------------------------

_SHEETFILE = re.compile(r'\(property\s+"Sheetfile"\s+"((?:[^"\\]|\\.)*)"')
_DRC_KINDS = ("violations", "unconnected_items", "schematic_parity")


def _sheet_files(root: Path) -> list[Path]:
    """``root`` and every sheet file it reaches, as paths relative to its
    directory. Raises :class:`SyncRefused` (``unverifiable``) naming a sheet
    that is missing or lies outside that directory — it could not be staged
    beside the board."""
    base = root.parent.resolve()
    seen: dict[Path, None] = {}
    todo = [root.resolve()]
    while todo:
        path = todo.pop()
        try:
            rel = path.relative_to(base)
        except ValueError:
            msg = (f"sheet file {path.name} lies outside {base.name}/ and cannot be staged "
                   "beside the board for the DRC delta — verify=False syncs without one")
            raise SyncRefused("unverifiable", [], msg) from None
        if rel in seen:
            continue
        if not path.is_file():
            msg = f"sheet file {rel.as_posix()} named by the schematic is not on disk"
            raise SyncRefused("unverifiable", [], msg)
        seen[rel] = None
        todo += [(path.parent / sps._unescape(m.group(1))).resolve()
                 for m in _SHEETFILE.finditer(path.read_text(encoding="utf-8",
                                                             errors="replace"))]
    return list(seen)


def _stage(dest: Path, pcb_text: str, pcb_path: Path, sch_path: Path) -> Path:
    """A project directory kicad-cli can run ``--schematic-parity`` in: the
    board text as ``<schematic stem>.kicad_pcb`` beside the schematic hierarchy
    and the ``.kicad_pro`` / ``.kicad_dru`` it is graded under
    (:func:`.net_rename_rules.rule_files`)."""
    import shutil
    dest.mkdir(parents=True)
    for rel in _sheet_files(sch_path):
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(sch_path.parent / rel, dest / rel)
    staged = dest / f"{sch_path.stem}.kicad_pcb"
    staged.write_bytes(pcb_text.encode("utf-8"))
    for ext, src in nrr.rule_files(pcb_path, sch_path).items():
        shutil.copy(src, staged.with_suffix(ext))
    return staged


def _key(kind: str, item: dict) -> tuple:
    """A DRC item's identity across the sync: its type and the uuids of what it
    is about. A violation's description is left out — it quotes net names, so
    one on a renamed net would read as one gone and one new. A parity item's
    description IS the finding (several per footprint), so it is kept."""
    about = tuple(sorted(str(i.get("uuid") or i.get("description"))
                         for i in item.get("items") or []))
    text = item.get("description") if kind == "schematic_parity" or not about else None
    return (item.get("type"), text, about)


def drc_delta(before: dict, after: dict) -> dict:
    """Per-kind before/after counts with the items that appeared and went —
    ``violations`` and ``unconnected_items`` as the other PCB mutation tools
    report them, plus ``schematic_parity``, which is what this tool moves."""
    out: dict = {"by_kind": {}, "totals": {}}
    for kind in _DRC_KINDS:
        b, a = before.get(kind) or [], after.get(kind) or []
        cb, ca = Counter(_key(kind, i) for i in b), Counter(_key(kind, i) for i in a)
        gone, came = cb - ca, ca - cb
        out["by_kind"][kind] = {
            "before_count": len(b), "after_count": len(a), "net": len(a) - len(b),
            "added": [i for i in a if _key(kind, i) in came],
            "removed": [i for i in b if _key(kind, i) in gone],
        }
    kinds = out["by_kind"].values()
    out["totals"] = {"before": sum(k["before_count"] for k in kinds),
                     "after": sum(k["after_count"] for k in kinds)}
    out["totals"]["net"] = out["totals"]["after"] - out["totals"]["before"]
    return out


def _verify(old: str, new: str, pcb_path: Path, sch_path: Path,
            moves: dict[str, str] | None = None) -> dict:
    """``{drc_delta, drc_before, drc_after}`` — both boards staged beside the
    schematic and graded with parity and an in-memory zone refill, the ``after`` one
    under the rules as they follow the renamed nets (``moves``). A board that did not
    change is graded once."""
    import tempfile

    from silkrein.core.cli import KiCadCli
    from silkrein.core.run_report import no_report_reason, read_report
    cli = KiCadCli()
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_boardsync_") as td:
        reports = []
        for label, text in (("before", old), ("after", new)):
            if label == "after" and new is old:
                reports.append(reports[0])
                continue
            staged = _stage(Path(td) / label, text, pcb_path, sch_path)
            if label == "after" and moves:
                nrr.carry_beside(staged, moves)
            # rules_from=staged: graded under the .kicad_pro / .kicad_dru that
            # _stage put beside it — the board's own (SR-1202).
            res = cli.drc(staged, report_path=Path(td) / f"{label}.drc.json",
                          schematic_parity=True, refill_zones=True, rules_from=staged)
            report = read_report(res)
            if report is None:                   # not measured, so not written (#143)
                msg = f"the {label} DRC of the sync: {no_report_reason(res)}"
                raise SyncRefused("unverifiable", [], msg)
            if res.parity_skipped:
                report["parity_skipped"] = res.parity_skipped
            reports.append(report)
    return {"drc_delta": drc_delta(*reports), "drc_before": reports[0],
            "drc_after": reports[1]}


def _check_arguments(pcb_path: Path, sch_path: Path, out_pcb, in_place: bool) -> None:
    if out_pcb and in_place:
        raise SyncRefused("arguments", [], "give out_pcb or in_place=True, not both")
    if out_pcb and Path(out_pcb).resolve() == pcb_path.resolve():
        msg = "out_pcb is the input board — to overwrite it, say in_place=True"
        raise SyncRefused("arguments", [], msg)
    if not pcb_path.is_file():
        msg = f"{pcb_path.name}: no such board"
        raise SyncRefused("no_board", [], msg)
    if not sch_path.is_file():
        msg = f"{sch_path.name}: no schematic to sync the board to"
        raise SyncRefused("no_schematic", [], msg)


def _drawn_by_tools(sch_path: Path) -> bool:
    """Whether every sheet is as its tool left it (#1162). Then a build and this sync give the
    board again, and the next build need not keep a copy of it. After an edit of a sheet the
    board carries that edit, and the spec does not have it: the board stays one to back up."""
    try:
        sheets = [sch_path.parent / rel for rel in _sheet_files(sch_path)]
    except (SyncRefused, OSError):
        return False
    return left_by_tools(sch_path, sheets)


def sync_board_file(pcb_path: Path | str, sch_path: Path | str | None = None, *,
                    out_pcb: Path | str | None = None, in_place: bool = False,
                    verify: bool = True) -> dict:
    """Bring the board at ``pcb_path`` to the schematic at ``sch_path`` (default:
    the same-stem ``.kicad_sch`` beside it) — see the module docstring.

    Writes to ``out_pcb``, or over ``pcb_path`` only with ``in_place=True``;
    with neither it is a dry run (``written: None``) that still reports what
    would change and the DRC delta of the result. Returns ``{ok: True, changed,
    written, sync, net_names, rules_carried, warnings, drc_delta, drc_before,
    drc_after}`` (``rules_carried``: ``[{file, nets}]``, the renamed nets whose classes
    and rules follow, by their old names), or
    ``{ok: False, refused, refs, reason}`` with nothing written. A board with no
    design rules to grade under raises ``drc.DetachedBoardError`` (the MCP
    boundary's ``detached_board`` refusal), also before anything is written."""
    from silkrein.core.authoring.netlist_partition import compare_net_names
    pcb_path = Path(pcb_path)
    sch_path = Path(sch_path) if sch_path else pcb_path.with_suffix(".kicad_sch")
    base = {"pcb_path": str(pcb_path), "sch_path": str(sch_path)}
    try:
        _check_arguments(pcb_path, sch_path, out_pcb, in_place)
        again = in_place and _drawn_by_tools(sch_path)      # asked before the sheets are read
        try:
            netlist = read_netlist(sps.export_netlist(sch_path))
        except RuntimeError as e:
            raise SyncRefused("no_netlist", [], str(e)) from e
        # Bytes in, bytes out: no locale decoding and no newline translation, so
        # a board that needs no change — or one line of it — keeps every other byte.
        old = pcb_path.read_bytes().decode("utf-8")
        new, report = sync_text(old, netlist)
        # Graded BEFORE anything is written: a sync whose delta cannot be
        # measured is refused, not shipped blind (verify=False is the opt-out).
        moves = nrr.renames(report)
        graded = _verify(old, new, pcb_path, sch_path, moves) if verify else {}
    except SyncRefused as e:
        return {"ok": False, "refused": e.kind, "refs": e.refs, "reason": str(e),
                "written": None, **base}
    net_names = compare_net_names(netlist["identity"]["pin_nets"],
                                  sps.read_board_pad_nets(new))
    out = {"ok": True, **base, "changed": new is not old, "written": None,
           "sync": report, "net_names": net_names,
           "rules_carried": nrr.carry_report(pcb_path, moves),
           "warnings": sync_warnings(report, net_names, pcb_path, sch_path,
                                     graded=verify), **graded}
    target = pcb_path if in_place else (Path(out_pcb) if out_pcb else None)
    if target is not None:
        if in_place:                # first: a stop here leaves names a new sync carries
            nrr.carry_beside(pcb_path, moves)
        if target != pcb_path or new is not old:
            target.parent.mkdir(parents=True, exist_ok=True)
            (rewrite_bytes if again else Path.write_bytes)(target, new.encode("utf-8"))
        out["written"] = str(target)
        # SR-3263: a synced copy written elsewhere keeps the input's project.
        copied = carry_project(target, pcb_path)
        out["pro_out"] = copied["project"]
        if not in_place and moves:
            out["rules_carried"] = nrr.carry_to_copy(
                pcb_path, target, copied["written"], moves)
            out["warnings"] += nrr.uncarried(target, copied["written"], moves)
    return out
