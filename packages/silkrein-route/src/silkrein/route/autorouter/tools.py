"""Phase 6b helpers: unrouted-net inspection + offline track stripping.

Both are lightweight utilities that sit around the autoroute core loop:

* :func:`list_unrouted_nets` parses ``kicad-cli pcb drc``'s ``unconnected_items``
  into a per-net summary so an agent can ask "what's left to route?" without
  eyeballing DRC JSON. Decoupled from IPC — works on any ``.kicad_pcb`` file.
* :func:`strip_tracks_and_vias` rewrites a ``.kicad_pcb`` with every
  ``(segment …)``, ``(arc …)``, and ``(via …)`` removed. Primary use case:
  build the "stripped-back" fixture Phase 6b's exit criterion calls for, so
  an agent (or test) can verify a clean board can be autorouted end-to-end.

Neither function requires IPC; both run entirely from ``kicad-cli`` + local
file edits, so they work whether or not KiCad's PCB editor is open.
"""
from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from silkrein.core import sexpr
from silkrein.core.analysis.pdn_parse import _loads_board_text, _net_name_of, _net_tables
from silkrein.core.cli import KiCadCli
from silkrein.core.drc import DRC_COULD_NOT_RUN, carry_project
from silkrein.core.run_report import read_report
from silkrein.core.unrun_check import mark

# --- list_unrouted_nets -----------------------------------------------------


_NET_IN_DESC_RE = re.compile(r"\[([^\]]+)\]")


@dataclass
class UnroutedNet:
    """One net with pads still needing a connection."""
    name: str
    pad_count: int             # distinct pads mentioned across all groups
    missing_connection_count: int   # how many DRC groups mention this net
    sample_items: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "pad_count": self.pad_count,
            "missing_connection_count": self.missing_connection_count,
            "sample_items": list(self.sample_items),
        }


def _extract_net_name(description: str) -> Optional[str]:
    """Parse ``"Pad 1 [VOUT] of R2 on F.Cu"`` → ``"VOUT"``.

    DRC descriptions consistently wrap the net name in square brackets.
    Returns ``None`` if no bracketed token is present.
    """
    m = _NET_IN_DESC_RE.search(description or "")
    return m.group(1) if m else None


def list_unrouted_nets(
    pcb: Path | str,
    *,
    cli: Optional[KiCadCli] = None,
    sample_pads_per_net: int = 3,
) -> dict:
    """Summarize every net with missing connections.

    Runs ``kicad-cli pcb drc`` (``schematic_parity=False``, since we're
    reasoning about topology, not the sch↔pcb contract), then walks
    ``unconnected_items`` and groups by net. ``sample_pads_per_net`` caps
    how many example pad descriptions are attached per net so the return
    stays JSON-small on big boards.

    Returns::

        {
          "ok": True,
          "pcb": str,
          "net_count": int,                      # distinct unrouted nets
          "group_count": int,                    # raw DRC groups
          "nets": [ {name, pad_count, missing_connection_count, sample_items}, ... ],
          "drc_violation_count": int,            # side-band, for context
        }
    """
    cli = cli or KiCadCli()
    pcb = Path(pcb).resolve()
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_unrouted_") as td:
        report_path = Path(td) / "drc.json"
        # rules_from=pcb (SR-1202): grade the board where it lives.
        res = cli.drc(pcb, report_path=report_path, schematic_parity=False,
                      rules_from=pcb)
        report = read_report(res)
        if report is None:
            return {
                "ok": False,
                "pcb": str(pcb),
                "reason": f"drc failed rc={res.returncode}: {res.stderr.strip()[:400]}",
            }

    groups = report.get("unconnected_items", []) or []
    per_net: dict[str, UnroutedNet] = {}
    for group in groups:
        net_name: Optional[str] = None
        seen_uuids: set[str] = set()
        for item in group.get("items", []) or []:
            n = _extract_net_name(item.get("description", ""))
            if n and net_name is None:
                net_name = n
            seen_uuids.add(item.get("uuid") or "")
        if net_name is None:
            net_name = "<unnamed>"
        entry = per_net.setdefault(net_name, UnroutedNet(name=net_name, pad_count=0, missing_connection_count=0))
        entry.missing_connection_count += 1
        entry.pad_count += len(seen_uuids)
        if len(entry.sample_items) < sample_pads_per_net:
            for item in group.get("items", []) or []:
                if len(entry.sample_items) >= sample_pads_per_net:
                    break
                entry.sample_items.append({
                    "description": item.get("description", ""),
                    "pos_mm": item.get("pos"),
                })

    sorted_nets = sorted(per_net.values(), key=lambda e: (-e.pad_count, e.name))
    return {
        "ok": True,
        "pcb": str(pcb),
        "net_count": len(per_net),
        "group_count": len(groups),
        "nets": [n.to_dict() for n in sorted_nets],
        "drc_violation_count": len(report.get("violations", []) or []),
    }


# --- strip_tracks_and_vias --------------------------------------------------


# Top-level node names we strip. We deliberately DO NOT strip zones — they're
# fill regions tied to nets, not routed traces, and removing them would
# destabilize copper pours the router expects as context.
_STRIPPABLE_TAGS = {"segment", "via", "arc"}


def strip_tracks_and_vias(
    pcb_in: Path | str,
    pcb_out: Path | str,
    *,
    drop_zone_fills: bool = True,
) -> dict:
    """Write a copy of ``pcb_in`` with every track (segment/arc) + via removed.

    Preserves footprints, zones, outline, layer stack, netclass rules, and
    everything else that isn't a routed trace. The input's ``.kicad_pro`` /
    ``.kicad_dru`` are copied beside ``pcb_out`` (``pro_out``, SR-3263).

    ``drop_zone_fills`` (default on, SR-1753) also drops every zone's
    ``(filled_polygon …)``. That is the pour KiCad computed against the copper
    just removed, so it is stale by definition, and it is not harmless. When
    kicad-cli later refills and saves the ROUTED board (``--refill-zones
    --save-board``, which both routers' result handling runs), vias that the
    stale pour covered are re-netted to the pour's net. On a stripped
    solar_charger routed by KRT, every via of +3V0 and Net-(J7-Pin_1) (41 + 2)
    became GND / +BATT / +VSYS / +5V: 164 ``shorting_items`` and 57 unconnected.
    With the fills dropped, the same route grades 6 shorts and 8 unconnected.
    The zone definitions (outline, net, layer, rules) are kept, and a refill
    rebuilds the pour from the new copper. Works by scanning the
    ``.kicad_pcb`` line-by-line for top-level ``(segment …)`` / ``(via …)``
    / ``(arc …)`` blocks and dropping them. Nested occurrences inside a
    footprint wouldn't be top-level anyway — the indent check guards us.

    Returns a summary dict with removed counts. Doesn't validate the output
    via ``kicad-cli`` — caller should run DRC themselves to see the effect.
    """
    src = Path(pcb_in).read_text()
    lines = src.splitlines()
    out_lines: list[str] = []
    removed_counts: dict[str, int] = {t: 0 for t in _STRIPPABLE_TAGS}
    removed_counts["filled_polygon"] = 0

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.lstrip()
        # Top-level children of (kicad_pcb ...) are indented exactly one tab
        # (per the writer convention) or one level in spaces. We accept either.
        is_top_level = len(line) - len(stripped) <= 1
        tag_match = None
        if is_top_level and stripped.startswith("("):
            # Match "(segment" / "(via" / "(arc" followed by whitespace or paren close.
            for tag in _STRIPPABLE_TAGS:
                if stripped.startswith(f"({tag}") and (
                    len(stripped) == len(tag) + 1
                    or not (stripped[len(tag) + 1].isalnum() or stripped[len(tag) + 1] == "_")
                ):
                    tag_match = tag
                    break
        if (tag_match is None and drop_zone_fills and not is_top_level
                and stripped.startswith("(filled_polygon")
                and stripped[len("(filled_polygon"):][:1] in ("", " ", "\t", "(")):
            tag_match = "filled_polygon"         # SR-1753: nested inside a (zone …)
        if tag_match is None:
            out_lines.append(line)
            i += 1
            continue

        # Skip the whole balanced (tag …) block.
        depth = 0
        start_i = i
        while i < len(lines):
            for ch in lines[i]:
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
            i += 1
            if depth == 0:
                break
        removed_counts[tag_match] += 1
        _ = start_i  # kept for debug; no-op

    out_path = Path(pcb_out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(out_lines) + ("\n" if src.endswith("\n") else ""))

    return {
        "ok": True,
        "pcb_in": str(Path(pcb_in).resolve()),
        "pcb_out": str(out_path.resolve()),
        # SR-3263: the stripped board keeps the input's project, or the route
        # that follows refuses it as a detached board.
        "pro_out": carry_project(out_path, pcb_in)["project"],
        "removed": removed_counts,
        "total_removed": sum(removed_counts.values()),
        "input_bytes": len(src),
        "output_bytes": out_path.stat().st_size,
    }


# --- delete_tracks (SR-570) ----------------------------------------------------


# A copper block's own ``(net …)`` in any of the three forms a board can carry
# (SR-1931): ``(net 2)`` / ``(net 2 "Y")`` from a board with a net table, and
# ``(net "Y")`` from KiCad 10's own save, which has no table at all.
_BLOCK_NET_RE = re.compile(r'\(net\s+(?:(\d+)\s*)?(?:"((?:[^"\\]|\\.)*)")?\)')


def _block_net_name(block: str, id_to_name: dict[int, str]) -> str | None:
    """The net NAME a ``segment`` / ``arc`` / ``via`` block sits on, or ``None``
    when it carries no ``(net …)``. An id the board declares nowhere comes back
    as ``<id N>`` so the caller still reports it."""
    m = _BLOCK_NET_RE.search(block)
    if m is None or (m.group(1) is None and m.group(2) is None):
        return None
    if m.group(2) is not None:
        return sexpr.unescape(m.group(2))
    return id_to_name.get(int(m.group(1)), f"<id {m.group(1)}>")
_BLOCK_UUID_RE = re.compile(r'\(uuid "([^"]+)"\)')
_BLOCK_LAYER_RE = re.compile(r'\(layers? ((?:"[^"]+"\s*)+)\)')
_BLOCK_POINT_RE = re.compile(
    r"\((?:start|end|mid|at) (-?\d+(?:\.\d+)?) (-?\d+(?:\.\d+)?)\)")


def _top_level_strippable_tag(line: str) -> str | None:
    """Return the tag when ``line`` opens a top-level segment/via/arc block."""
    stripped = line.lstrip()
    if len(line) - len(stripped) > 1 or not stripped.startswith("("):
        return None
    for tag in _STRIPPABLE_TAGS:
        if stripped.startswith(f"({tag}") and (
            len(stripped) == len(tag) + 1
            or not (stripped[len(tag) + 1].isalnum()
                    or stripped[len(tag) + 1] == "_")
        ):
            return tag
    return None


@dataclass
class _DeleteFilters:
    """Resolved ``delete_tracks`` filters (SR-570). AND semantics."""
    nets: list[str] | None
    uuids: list[str] | None
    region_mm: list[float] | None
    layers: list[str] | None
    include_vias: bool
    wanted_nets: set[str] = field(default_factory=set)
    id_to_name: dict[int, str] = field(default_factory=dict)
    wanted_uuids: set[str] = field(default_factory=set)
    wanted_layers: set[str] = field(default_factory=set)
    bbox: tuple[float, float, float, float] | None = None

    def matches(self, tag: str, block: str) -> bool:
        if tag == "via" and not self.include_vias:
            return False
        ok = True
        if ok and self.nets:
            ok = _block_net_name(block, self.id_to_name) in self.wanted_nets
        if ok and self.uuids:
            m = _BLOCK_UUID_RE.search(block)
            ok = m is not None and m.group(1) in self.wanted_uuids
        if ok and self.layers:
            m = _BLOCK_LAYER_RE.search(block)
            ok = m is not None and bool(
                set(re.findall(r'"([^"]+)"', m.group(1)))
                & self.wanted_layers)
        if ok and self.bbox is not None:
            x1, y1, x2, y2 = self.bbox
            pts = [(float(x), float(y))
                   for x, y in _BLOCK_POINT_RE.findall(block)]
            ok = any(x1 <= x <= x2 and y1 <= y <= y2 for x, y in pts)
        return ok


def _resolve_delete_filters(
    nets: list[str] | None,
    uuids: list[str] | None,
    region_mm: list[float] | None,
    layers: list[str] | None,
    include_vias: bool,
    id_to_name: dict[int, str],
) -> _DeleteFilters:
    f = _DeleteFilters(nets=nets, uuids=uuids, region_mm=region_mm,
                       layers=layers, include_vias=include_vias,
                       id_to_name=id_to_name)
    known = set(id_to_name.values())
    f.wanted_nets = {n for n in (nets or []) if n in known}
    f.wanted_uuids = set(uuids or [])
    f.wanted_layers = set(layers or [])
    if region_mm is not None:
        x1, y1, x2, y2 = (float(v) for v in region_mm)
        f.bbox = (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
    return f


def _delete_matching_blocks(
    lines: list[str], filters: _DeleteFilters,
    id_to_name: dict[int, str],
) -> tuple[list[str], dict[str, int], list[str], dict[str, int]]:
    """One pass over ``lines``; drop matching top-level copper blocks.

    Returns ``(kept_lines, removed_counts, removed_uuids, removed_by_net)``.
    """
    out_lines: list[str] = []
    removed_counts: dict[str, int] = dict.fromkeys(_STRIPPABLE_TAGS, 0)
    removed_uuids: list[str] = []
    removed_by_net: dict[str, int] = {}
    i = 0
    while i < len(lines):
        tag = _top_level_strippable_tag(lines[i])
        if tag is None:
            out_lines.append(lines[i])
            i += 1
            continue
        # Collect the whole balanced (tag …) block.
        depth = 0
        block_lines: list[str] = []
        while i < len(lines):
            block_lines.append(lines[i])
            depth += lines[i].count("(") - lines[i].count(")")
            i += 1
            if depth == 0:
                break
        block = "\n".join(block_lines)
        if not filters.matches(tag, block):
            out_lines.extend(block_lines)
            continue
        removed_counts[tag] += 1
        um = _BLOCK_UUID_RE.search(block)
        if um:
            removed_uuids.append(um.group(1))
        net_name = _block_net_name(block, id_to_name)
        if net_name is not None:
            removed_by_net[net_name] = removed_by_net.get(net_name, 0) + 1
    return out_lines, removed_counts, removed_uuids, removed_by_net


def copper_by_net(pcb_text: str) -> dict[str, int]:
    """How many top-level ``segment`` / ``arc`` / ``via`` blocks ``pcb_text``
    carries per net NAME, in either net dialect — the count a net-filtered
    :func:`delete_tracks` would remove (SR-2092)."""
    id_to_name, _ = _net_tables(_loads_board_text(pcb_text))
    every = _resolve_delete_filters(None, None, None, None, True, id_to_name)
    return _delete_matching_blocks(pcb_text.splitlines(), every, id_to_name)[3]


def delete_tracks(
    pcb_in: Path | str,
    pcb_out: Path | str | None = None,
    *,
    nets: list[str] | None = None,
    uuids: list[str] | None = None,
    region_mm: list[float] | None = None,
    layers: list[str] | None = None,
    include_vias: bool = True,
    verify: bool = True,
) -> dict:
    """Selectively remove tracks / arcs / vias from a ``.kicad_pcb`` — the
    headless counterpart of ``ipc_delete_track`` / ``ipc_delete_via`` (SR-570).

    The copper-editing surface used to split into "add copper" (autoroute &
    friends), "delete ALL copper" (:func:`strip_tracks_and_vias`) and
    "delete SPECIFIC copper" (IPC only — needs the PCB open in the editor).
    This closes the third cell for headless flows: targeted repair ("delete
    this one shorting segment", "rip up net CV and re-route it") without
    discarding every routing decision on the board.

    Filters — at least ONE is required (deleting everything is
    :func:`strip_tracks_and_vias`'s job); a block is removed iff it matches
    ALL provided filters (AND semantics):

    * ``nets`` — net NAMES, in either net dialect: resolved through the
      board's ``(net N "name")`` table where it has one, and read straight
      off the copper's ``(net "name")`` on a KiCad-10-saved board, which has
      none (SR-1931 — a net-filtered delete used to remove nothing there and
      still say ``ok: True``). Unknown names are reported in ``unknown_nets``
      instead of silently matching nothing; a board whose nets cannot be
      read at all (pads, and none names a net) is refused with ``ok: False``.
    * ``uuids`` — exact per-item uuids, the precise form
      (``describe_region`` / ``describe_net`` surface them).
    * ``region_mm`` — ``[x1, y1, x2, y2]`` board-space bbox; an item matches
      when ANY of its points (``start``/``end``/``mid``/``at``) falls inside.
    * ``layers`` — layer names (``"F.Cu"``); a via matches when any of its
      span layers is listed.

    ``include_vias=False`` restricts deletion to segments/arcs. The input
    board is never modified — output lands at ``pcb_out`` (default sibling
    ``<stem>.repaired.kicad_pcb``) and ``verify=True`` (needs ``kicad-cli``)
    reports an honest ``drc_delta`` with the design-rule sidecars staged
    (degrades to a warning when kicad-cli is unavailable).
    """
    src_path = Path(pcb_in)
    src = src_path.read_text()
    if not any((nets, uuids, region_mm, layers)):
        return {
            "ok": False,
            "error": "no filter given (nets/uuids/region_mm/layers) — "
                     "refusing to delete everything; use "
                     "strip_tracks_and_vias for that",
        }
    if region_mm is not None and len(region_mm) != 4:
        return {"ok": False,
                "error": f"region_mm must be [x1, y1, x2, y2], got {region_mm!r}"}

    # id -> NAME for every net the board carries, in either dialect (SR-1931).
    doc = _loads_board_text(src)
    id_to_name, _ = _net_tables(doc)
    if nets:
        pads = sexpr.find_all(doc, "pad")
        if pads and not any(_net_name_of(p, id_to_name) for p in pads):
            return {
                "ok": False,
                "error": (f"{src_path}: {len(pads)} pads but none resolves to "
                          "a named net — the board's nets could not be read, "
                          "so a net-filtered delete would match nothing"),
                "unknown_nets": list(nets),
            }
    known = set(id_to_name.values())
    unknown_nets = [n for n in (nets or []) if n not in known]
    filters = _resolve_delete_filters(
        nets, uuids, region_mm, layers, include_vias, id_to_name)

    out_lines, removed_counts, removed_uuids, removed_by_net = (
        _delete_matching_blocks(src.splitlines(), filters, id_to_name))

    out_path = Path(pcb_out) if pcb_out else src_path.with_name(
        src_path.stem + ".repaired.kicad_pcb")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        "\n".join(out_lines) + ("\n" if src.endswith("\n") else ""))

    result: dict = {
        "ok": True,
        "pcb_in": str(src_path.resolve()),
        "pcb_out": str(out_path.resolve()),
        # SR-3263: with or without verify, the repaired board keeps the project.
        "pro_out": carry_project(out_path, src_path)["project"],
        "removed": removed_counts,
        "total_removed": sum(removed_counts.values()),
        "removed_uuids": removed_uuids,
        "removed_by_net": removed_by_net,
        "filters": {
            "nets": nets, "uuids": uuids,
            "region_mm": region_mm, "layers": layers,
            "include_vias": include_vias,
        },
        "unknown_nets": unknown_nets,
    }
    if unknown_nets:
        result["warnings"] = [
            f"net name(s) not on the board: {unknown_nets}"
        ]
    if verify:
        _verify_delete(src_path, out_path, result)
    return result


def _verify_delete(src_path: Path, out_path: Path, result: dict) -> None:
    """Best-effort DRC before/after for :func:`delete_tracks`."""
    try:
        from ._verify import drc_before_after
        cli = KiCadCli()
        with tempfile.TemporaryDirectory(
                prefix="kicad_mcp_delete_tracks_") as td:
            result.update(drc_before_after(src_path, out_path, cli, Path(td)))
    except Exception as exc:
        result.setdefault("warnings", []).extend([
            f"verify skipped — DRC could not run ({exc})",
            *mark(result, exc, expected=DRC_COULD_NOT_RUN, what="delete_tracks verify DRC")])

