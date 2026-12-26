"""SR-3170 — the name a spec net carries on the board a build emitted.

Since SR-2943 a spec net with a KiCad auto-name (``Net-(J8-Pad5)``) can reach the board
under the auto-name the schematic gives it (``Net-(J8-Pin_5)``, ``auto_net_follow``).
``build_project`` lists each one in ``netlist_partition.auto_names_followed``. A tool
that takes the spec and the built board, and looks a net up on the board by the spec's
name, reads that map through :func:`followed_names`: the build result's list when the
caller passes it, else the same map read back off the board by ``auto_net_follow``'s
own rule (a spec auto-name absent from the board whose pads all sit on ONE board net,
an auto-name no spec net holds). Nothing is renamed; the lookup goes through the map.
A ``single_sheet_global_labels="follow"`` build (#159) lists the nets it left under
the sheet's name (``/power/LED_A``, ``Net-(D1-A)``) in the same place; the read-back
finds the sheet-path form, and an authored net left under an auto-name only through
that list (:func:`_may_stand_for`), or through the build record beside the board when the
rule layout drew the sheet (:func:`recorded_names`, #366).

:func:`absent_net_names` is for a caller-supplied net list read with no spec at all
(``autoroute(route_nets=…)``, ``dft_coverage(must_cover_nets=…)``): a literal name the
board does not carry matches nothing, and the tool says so by name.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

from .auto_net_follow import is_auto_name

_PATTERN = re.compile(r"[*?\[]")


def _pcb_text(pcb) -> str:
    """The board text — ``pcb`` is a path, or the text itself when it is a ``str``
    that starts with ``(kicad_pcb``."""
    if isinstance(pcb, str) and pcb.lstrip().startswith("(kicad_pcb"):
        return pcb
    return Path(pcb).read_text(encoding="utf-8")


def _spec_nets(circuit) -> list[tuple[str, list[tuple[str, str]]]]:
    """``[(name, [(ref, pin), …])]`` of a ``CircuitSpec`` or a spec dict."""
    nets = circuit.get("nets", []) if isinstance(circuit, dict) else circuit.nets
    out = []
    for net in nets:
        name = net.get("name") if isinstance(net, dict) else net.name
        nodes = net.get("nodes", []) if isinstance(net, dict) else net.nodes
        out.append((str(name), [(str(n[0]), str(n[1])) for n in nodes
                                if isinstance(n, (list, tuple)) and len(n) >= 2]))
    return out


def _may_stand_for(spec_name: str, board_name: str) -> bool:
    """Can ``board_name`` be what a build left ``spec_name`` under? An auto-name for an
    auto-name (SR-2943), or — on a ``single_sheet_global_labels="follow"`` board, #159 —
    the spec's own name behind a sheet path (``/power/LED_A``). NOT an auto-name for a
    name somebody chose, although ``"follow"`` leaves a bare-wire net so: read off the
    board alone that is indistinguishable from a rename (SR-3170 pins it as never
    followed), so such a net is found only through the build result's list."""
    from .sheet_name_follow import is_sheet_form
    return ((is_auto_name(spec_name) and is_auto_name(board_name))
            or is_sheet_form(board_name, spec_name))


def recorded_names(pcb) -> dict[str, str]:
    """``net_names`` of the build record beside the board, ``{spec net: board net}``: what a
    board of the rule layout (#366) cannot tell from its own text. A copy in the same folder
    whose name starts with the board's (``p.diff_routed.kicad_pcb``) finds the record too.
    Empty for a board text, and without a record."""
    if isinstance(pcb, str) and pcb.lstrip().startswith("(kicad_pcb"):
        return {}
    stem = Path(pcb).name.removesuffix(".kicad_pcb")
    while stem:
        try:
            names = json.loads(Path(pcb).with_name(f"{stem}.kicad_mcp.board.json").read_text())[
                "net_names"]
        except (OSError, ValueError, KeyError, TypeError):
            stem = stem.rpartition(".")[0]
            continue
        return names if isinstance(names, dict) else {}
    return {}


def followed_names(circuit, pcb, followed: list[dict] | None = None) -> dict[str, str]:
    """``{spec net: board net}`` for each spec net the board carries under another
    name (SR-2943). ``followed`` is ``netlist_partition.auto_names_followed`` from the
    build result, used as given when the caller has it; without it the map is read off
    ``pcb`` (a path or the board text; only a path has a build record). Empty when every
    spec net is on the board under its own name."""
    if followed is not None:
        return {f["spec_net"]: f["board_net"] for f in followed}
    from .schematic_parity_sync import read_board_pad_nets
    pads = read_board_pad_nets(_pcb_text(pcb))
    on_board = {n for names in pads.values() for n in names if n}
    recorded = recorded_names(pcb)
    nets = _spec_nets(circuit)
    spec_names = {name for name, _ in nets}
    moves = {}
    for name, nodes in nets:
        if name in on_board:
            continue
        seen = {n for node in nodes for n in pads.get(node, ()) if n}
        if len(seen) == 1:
            (board,) = seen
            if board not in spec_names and (
                    recorded.get(name) == board or _may_stand_for(name, board)):
                moves[name] = board
    taken = Counter(moves.values())
    return {s: b for s, b in moves.items() if taken[b] == 1}


def spec_keyed(circuit, pcb, *tables):
    """Each of ``tables`` (a dict keyed by board net name, or a set / dict of tuples
    whose first item is one) re-keyed by the spec's name, so a reader that looks the
    spec's name up finds a followed net's copper. Returns the tables in order."""
    spec_of = {b: s for s, b in followed_names(circuit, pcb).items()}

    def key(k):
        if isinstance(k, tuple) and k:
            return (spec_of.get(k[0], k[0]), *k[1:])
        return spec_of.get(k, k)
    return [{key(k): v for k, v in t.items()} if isinstance(t, dict)
            else type(t)(key(k) for k in t) for t in tables]


def board_net_set(pcb) -> set[str]:
    """Every net name the board declares or puts on a pad."""
    from .schematic_parity_sync import _unescape, read_board_pad_nets
    text = _pcb_text(pcb)
    names = {n for ns in read_board_pad_nets(text).values() for n in ns if n}
    names |= {_unescape(m.group(1)) for m in
              re.finditer(r'\(net\s+(?:\d+\s+)?"((?:[^"\\]|\\.)*)"\)', text)}
    return names - {""}


def absent_net_names(pcb, names) -> list[str]:
    """The literal names in ``names`` (a leading ``!`` stripped; a ``*`` / ``?`` /
    ``[`` pattern skipped) that are not nets on ``pcb``, in the order given."""
    on_board = board_net_set(pcb)
    out: list[str] = []
    for raw in names or ():
        name = str(raw).removeprefix("!")
        if name and not _PATTERN.search(name) and name not in on_board and name not in out:
            out.append(name)
    return out
