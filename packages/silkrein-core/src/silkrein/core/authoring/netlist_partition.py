"""SR-1868 — the post-emit netlist-partition check: does the schematic KiCad
reads connect the pins the spec says it connects?

Every other emit-block scan is geometry *we* interpret (`score_schematic`'s
union-find, a detector per defect shape). This one asks KiCad: export the
netlist with ``kicad-cli`` from the file on disk and compare its pin-set
partition with the spec's. It is name-independent — a renamed net is not a
finding, a differently CONNECTED one is — and it needs no model of *how* the
short was drawn, which is the point: SR-1868's supply-to-supply short (a `place`
that landed TP103.1 on R101.1's pin tip, +3V3_PI into +5V) was ERC-clean and
invisible to ``_detect_lethal_net_merge``, and only this comparison saw it.

Two findings, both over the pins the spec and the netlist have in common:

* ``merged`` — one emitted net holds pins of two or more spec nets (a short).
* ``split``  — no emitted net holds all of a spec net's pins (an open).

A spec pin KiCad's netlist never mentions (a pin referenced by a name the
symbol does not number, a part the sheet does not carry) is counted in
``unverified_pins`` and is not a finding: this check never claims more than
the netlist can show.

SR-1974 — the partition is name-independent on purpose, and that left a hole:
a schematic that groups the pins correctly but CALLS a net something else than
the board does (``/+3V3`` against ``+3V3``, SR-1967) was ``ok``, ERC-clean, and
28 ``net_conflict`` items in ``kicad-cli pcb drc --schematic-parity``.
:func:`compare_net_names` is the other half — the same netlist's names against
the names on the board's pads, pin by pin — and ``build_project`` folds it into
the same report (:func:`with_net_names`) as a third finding:

* ``renamed`` — a pin whose pad carries a different net name than its
  schematic net (or no net at all).

``build_sch`` on its own writes no board, so its report has no name half.

SR-2943 — one kind of net never reaches ``renamed``: a net the spec names with a KiCad
auto-name (``Net-(J8-Pad5)``) and the schematic leaves to KiCad's own naming. The
board takes the schematic's name for it before the comparison
(``pcb.auto_net_follow``), and the report lists those nets as
``auto_names_followed`` — ``[{spec_net, board_net, schematic_net, pads}]``, absent
when there are none — because the board no longer says what the spec said.
"""
from __future__ import annotations

import subprocess
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from pathlib import Path

from silkrein.core.authoring.stacked_pin_numbers import expand_pin_number

# How many pins of a group to list in a finding. The full set is recoverable
# from the spec; the report has to stay readable on a 115-part board.
_PIN_SAMPLE = 8


def export_netlist(sch_path: Path | str) -> ET.Element:
    """``kicad-cli sch export netlist --format kicadxml`` on the ROOT schematic (it follows
    the hierarchy), parsed (SR-1797; here since SR-3090, so the schematic engine reads it
    without importing the board pass). Raises ``RuntimeError`` when kicad-cli is absent or writes no
    netlist."""
    from silkrein.core.cli import find_kicad_cli
    try:
        cli = find_kicad_cli()
    except FileNotFoundError as e:
        msg = f"kicad-cli not found ({e})"
        raise RuntimeError(msg) from e
    # kicad-cli drops a ``<project>.kicad_prl`` (local UI state) beside the schematic it
    # loads. It is not part of the bundle; leave the directory as it was found.
    prl = Path(sch_path).with_suffix(".kicad_prl")
    had_prl = prl.exists()
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_parity_") as td:
        xml = Path(td) / "netlist.xml"
        try:
            p = subprocess.run(
                [cli, "sch", "export", "netlist", "--format", "kicadxml",
                 "-o", str(xml), str(sch_path)],
                capture_output=True, text=True, timeout=300, check=False,
                stdin=subprocess.DEVNULL)    # SR-2258: WinError 6, see cli.KiCadCli._run
        except (OSError, subprocess.TimeoutExpired) as e:
            msg = f"kicad-cli netlist export failed ({e})"
            raise RuntimeError(msg) from e
        finally:
            if not had_prl:
                prl.unlink(missing_ok=True)
        if not xml.exists():
            tail = (p.stderr or p.stdout or "").strip().splitlines()[-1:]
            msg = f"kicad-cli wrote no netlist (rc {p.returncode}) {' '.join(tail)}"
            raise RuntimeError(msg)
        return ET.parse(xml).getroot()


def _export_netlist(sch_path: Path) -> dict[str, frozenset]:
    """``kicad-cli sch export netlist`` → ``{emitted_net: frozenset((ref, pin))}``.
    Raises ``RuntimeError`` when kicad-cli is absent or writes no netlist."""
    from silkrein.core.cli import find_kicad_cli
    try:
        cli = find_kicad_cli()
    except FileNotFoundError as e:
        msg = f"kicad-cli not found ({e})"
        raise RuntimeError(msg) from e
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_netpart_") as td:
        xml = Path(td) / "netlist.xml"
        try:
            p = subprocess.run(
                [cli, "sch", "export", "netlist", "--format", "kicadxml",
                 "-o", str(xml), str(sch_path)],
                capture_output=True, text=True, timeout=300, check=False,
                stdin=subprocess.DEVNULL)    # SR-2258: WinError 6, see cli.KiCadCli._run
        except (OSError, subprocess.TimeoutExpired) as e:
            msg = f"kicad-cli netlist export failed ({e})"
            raise RuntimeError(msg) from e
        if not xml.exists():
            tail = (p.stderr or p.stdout or "").strip().splitlines()[-1:]
            msg = f"kicad-cli wrote no netlist (rc {p.returncode}) {' '.join(tail)}"
            raise RuntimeError(msg)
        nets: dict[str, frozenset] = {}
        for net in ET.parse(xml).findall(".//net"):
            nets[net.get("name") or f"<code {net.get('code')}>"] = frozenset(
                (str(n.get("ref")), str(n.get("pin"))) for n in net.findall("node"))
    return nets


def compare_partition(spec_nets: Iterable[tuple[str, Iterable]],
                      emitted: dict[str, frozenset]) -> dict:
    """The pure comparison: ``spec_nets`` is ``(name, [(ref, pin), ...])`` pairs,
    ``emitted`` is :func:`_export_netlist`'s shape. Returns the report dict
    (without ``checked``). A spec pin in stacked notation (``"[1,15]"``) is compared as
    the pins KiCad's netlist lists for it (#693)."""
    spec = {name: frozenset((str(r), n) for r, p in nodes for n in expand_pin_number(p))
            for name, nodes in spec_nets}
    emitted_pins = frozenset().union(*emitted.values()) if emitted else frozenset()
    owner: dict[tuple, str] = {}
    for name, pins in spec.items():
        for pin in pins:
            owner.setdefault(pin, name)
    unverified = sum(1 for pin in owner if pin not in emitted_pins)

    merged = []
    for ename in sorted(emitted):
        by_net: dict[str, list] = {}
        for pin in sorted(emitted[ename]):
            if pin in owner:
                by_net.setdefault(owner[pin], []).append(pin)
        if len(by_net) >= 2:
            merged.append({
                "emitted_net": ename,
                "spec_nets": sorted(by_net),
                "pins": {n: [f"{r}.{p}" for r, p in pins[:_PIN_SAMPLE]]
                         for n, pins in sorted(by_net.items())},
            })

    split = []
    for name in sorted(spec):
        found = spec[name] & emitted_pins
        if len(found) < 2 or any(found <= pins for pins in emitted.values()):
            continue
        groups = sorted(
            (sorted(found & pins) for pins in emitted.values() if found & pins),
            key=lambda g: (-len(g), g))
        split.append({
            "spec_net": name,
            "groups": [[f"{r}.{p}" for r, p in g[:_PIN_SAMPLE]] for g in groups],
        })

    return {
        "ok": not merged and not split,
        "spec_nets": len(spec),
        "merged": merged,
        "split": split,
        "unverified_pins": unverified,
    }


def pin_nets(emitted: dict[str, frozenset]) -> dict[tuple, str]:
    """:func:`_export_netlist`'s shape inverted: ``{(ref, pin): net name}``."""
    return {pin: name for name, pins in emitted.items() for pin in pins}


def compare_net_names(sch_pins: dict[tuple, str],
                      board_pads: dict[tuple, frozenset]) -> dict:
    """The pure name comparison (SR-1974). ``sch_pins`` is ``{(ref, pin): net
    name}`` from KiCad's netlist of the schematic; ``board_pads`` is ``{(ref,
    pad number): frozenset(net names)}`` read off the ``.kicad_pcb`` (``""`` =
    the pad carries no net).

    A pin is ``renamed`` when its pad's name is not EXACTLY the schematic's —
    the test ``--schematic-parity`` applies per pad, which is why nothing is
    normalised: a ``/`` prefix, a sheet path and an auto-name are all the
    difference between "same net" and ``net_conflict`` to KiCad. Findings are
    grouped by ``(schematic name, board name)`` so a 28-pin rail is one entry.

    Two things are counted and are not findings, because neither is a NAME:

    * ``pins_without_pad`` — a schematic pin the board has no pad for: a part
      skipped under ``strict_footprints=False`` (parity: ``missing_footprint``)
      or a symbol pin its footprint does not number (``Q1.B`` on a footprint
      numbered 1-3 — parity files "No pad found for pin B" under
      ``net_conflict`` too). One the spec put on a net is a finding all the same:
      :func:`with_nodes_without_pad` lists it (#693).
    * ``pads_without_pin`` — a pad no schematic pin numbers (an unused
      footprint pad, a mounting hole); parity is silent on a netless one.

    Measured SR-1974 over 114 builds of the reference corpus (10 hierarchical):
    2,271 pins equal, 316 without a pad, 480 pads without a pin, and a renamed
    pin in exactly the builds — and on exactly the pads — where parity reports
    "Pad net (X) doesn't match net given by schematic (Y)"."""
    groups: dict[tuple[str, str], list] = {}
    compared = no_pad = 0
    for pin in sorted(sch_pins):
        on_board = board_pads.get(pin)
        if on_board is None:
            no_pad += 1
            continue
        compared += 1
        for bname in sorted(on_board - {sch_pins[pin]}):
            groups.setdefault((sch_pins[pin], bname), []).append(pin)
    renamed = [{"schematic_net": sname, "board_net": bname, "pins": len(pins),
                "sample": [f"{r}.{p}" for r, p in pins[:_PIN_SAMPLE]]}
               for (sname, bname), pins in sorted(
                   groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))]
    return {"names_checked": True, "renamed": renamed, "pins_compared": compared,
            "pins_without_pad": no_pad,
            "pads_without_pin": sum(1 for pad in board_pads if pad not in sch_pins)}


def names_not_checked(reason: str) -> dict:
    """The name half of a report when nothing was compared — said, never ``ok``."""
    return {"names_checked": False, "names_reason": reason}


def with_net_names(report: dict, names: dict | None) -> dict:
    """Fold a :func:`compare_net_names` result into a partition ``report``.
    ``ok`` (present only on a checked partition) additionally requires no
    ``renamed`` pin; names that could not be compared leave ``ok`` as the
    partition's and are warned about (:func:`partition_warnings`). A spec node with no
    pad (:func:`with_nodes_without_pad`) makes it false whether or not they were."""
    names = names or names_not_checked("no board was compared")
    out = {**report, **names}
    if report.get("checked") and names["names_checked"]:
        out["ok"] = bool(report["ok"]) and not names["renamed"]
    if report.get("checked") and names.get("nodes_without_pad"):
        out["ok"] = False
    return out


def with_nodes_without_pad(names: dict, rows: list[dict] | None) -> dict:
    """The name half of a report plus ``nodes_without_pad`` (#693): each spec node the
    board has no pad for, as ``{ref, pin, net, footprint}``. ``rows`` are the board
    writer's ``pin_pad_map["unresolved"]``, whose warning names them; the key is absent
    when there are none. ``pins_without_pad`` counts SCHEMATIC pins, wired or not."""
    if not rows:
        return names
    return {**names, "nodes_without_pad": [
        {k: r[k] for k in ("ref", "pin", "net", "footprint")} for r in rows]}


def check_netlist_partition(sch_path: Path | str,
                            spec_nets: Iterable[tuple[str, Iterable]]) -> dict:
    """Compare the ROOT schematic at ``sch_path`` (kicad-cli follows the
    hierarchy from it) against the spec's nets.

    Returns ``{checked: True, ok, spec_nets, merged, split, unverified_pins}``,
    or ``{checked: False, reason}`` when kicad-cli could not produce a netlist —
    an unavailable oracle is reported, never mistaken for a pass."""
    try:
        emitted = _export_netlist(Path(sch_path))
    except RuntimeError as e:
        return {"checked": False, "reason": str(e)}
    return {"checked": True, **compare_partition(spec_nets, emitted)}


def partition_warnings(report: dict | None) -> list[str]:
    """The one-line warnings a build result carries for a report that is not
    clean — a mismatch that did not refuse the build must still be said."""
    if not report:
        return []
    if not report.get("checked"):
        return [f"netlist partition NOT checked: {report.get('reason')}",
                *net_name_warnings(report)]
    return [
        f"netlist partition: spec nets {', '.join(m['spec_nets'])} are ONE net "
        f"({m['emitted_net']}) in the emitted schematic — a short"
        for m in report["merged"]
    ] + [
        f"netlist partition: spec net {s['spec_net']} is {len(s['groups'])} "
        f"separate nets in the emitted schematic — an open"
        for s in report["split"]
    ] + net_name_warnings(report) + (
        [f"net names NOT compared with the board: {report.get('names_reason')}"]
        if report.get("names_checked") is False else [])


# How many renamed nets get a warning line each; the rest are one count. Every
# one is in ``renamed`` — a disabled global-label option renames every net.
_RENAME_WARNINGS = 6


def net_name_warnings(report: dict | None) -> list[str]:
    """One line per ``renamed`` group (SR-1974) — the build is not refused, so
    the mismatch has to be said where a caller reads."""
    renamed = (report or {}).get("renamed") or []
    lines = [
        f"net name mismatch: schematic net {r['schematic_net']!r} is "
        + (f"{r['board_net']!r}" if r["board_net"] else "NO net")
        + f" on the board ({r['pins']} pin(s): {', '.join(r['sample'])}) — "
        "`kicad-cli pcb drc --schematic-parity` reports each as net_conflict"
        for r in renamed[:_RENAME_WARNINGS]]
    if len(renamed) > _RENAME_WARNINGS:
        rest = renamed[_RENAME_WARNINGS:]
        lines.append(f"net name mismatch: {len(rest)} more renamed net(s), "
                     f"{sum(r['pins'] for r in rest)} pin(s) — see "
                     "netlist_partition.renamed")
    return lines
