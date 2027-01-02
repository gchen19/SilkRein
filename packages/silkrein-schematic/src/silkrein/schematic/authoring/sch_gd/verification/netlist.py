"""Netlist-equivalence harness (sch_gd Phase-0 task 0c).

Two tiers + a spec oracle:

  spec_netlist(spec)                -> {net: frozenset((ref,pin))}   (ground truth)
  emitted_netlist_inprocess(run)    -> {net: frozenset((ref,pin))}   (fast, kicad-cli-free)
  emitted_netlist_kicadcli(sch,...) -> {net: frozenset((ref,pin))}   (authoritative oracle)
  compare(a, b)                     -> (ok, diff)                     (power-pseudo-ref-normalized)

The invariant (gates every refactor phase): for each corpus spec, the EMITTED
netlist's pin-set partition (minus power pseudo-refs) == the input SPEC's net
partition. A refactor that changes the partition broke a connection.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.schematic.authoring.sch.connection_points import (
    COINCIDENCE_TOL_MM,
    UnionFind,
    quantize_point,
)
from silkrein.schematic.authoring.sch.geometry import pin_world_position
from silkrein.schematic.authoring.sch.multi_unit_instances import (
    _expand_multi_unit_instances,
    bond_common_pin_renderings,
)
from silkrein.schematic.authoring.sch_gd.glue import run_on_spec
from silkrein.schematic.authoring.sch_gd.serialize import serialize


# Resolve kicad-cli the same way cli.KiCadCli does: $KICAD_BIN override → PATH →
# per-OS conventional install paths (macOS bundle, Linux dirs, Windows
# Program Files\KiCad\<ver>\bin). This must NOT hardcode a machine-specific path
# — the previous "/home/user/.local/bin/kicad-cli" default made every
# kicad-cli-backed netlist check fail on any other box (notably native Windows).
def _resolve_kicad_cli() -> str:
    from silkrein.core.cli import find_kicad_cli
    try:
        return find_kicad_cli()
    except FileNotFoundError:
        # Last resort: bare name, resolved off PATH at spawn time. Keeps import
        # from crashing on a box with no KiCad; the subprocess simply errors if
        # it's genuinely absent.
        return "kicad-cli"


KICAD_CLI = _resolve_kicad_cli()
_TOL = COINCIDENCE_TOL_MM  # mm — connection-point coincidence tolerance


# ---------------------------------------------------------------------------
# union-find + point quantizer — shared with the scorer's dangling-wire detector
# (SR-2156), so the two agree on what "the same point" means.
# ---------------------------------------------------------------------------
_UF = UnionFind
_q = quantize_point


# ---------------------------------------------------------------------------
# tier 0 — the spec oracle (ground truth partition)
# ---------------------------------------------------------------------------
def spec_netlist(spec: dict) -> dict[str, frozenset]:
    """The input spec's net partition: {net_name: frozenset((ref,pin))}.

    This is what the emitted netlist must reproduce. Single-pin nets are kept
    (they are real spec nets, e.g. an unrouted external port)."""
    out: dict[str, frozenset] = {}
    for net in spec.get("nets", []):
        name = net["name"]
        nodes = frozenset((str(r), str(p)) for r, p in net["nodes"])
        out[name] = nodes
    return out


# ---------------------------------------------------------------------------
# tier 1 — in-process geometric netlist (fast, kicad-cli-free)
# ---------------------------------------------------------------------------
def _written_wires(g, parts, catalog, driven=frozenset()) -> list[tuple[tuple, tuple]]:
    """SR-2375: the routed wires as ``serialize`` WRITES them — each endpoint
    snapped to the 1.27 mm grid unless it sits on a pin tip
    (``serialize_grid._snap_endpoint``), and a segment that then writes as one
    point dropped (``_emits_as_point``). Quantized, in THIS frame.

    The snap runs in the SHIPPED frame, after ``center_on_page`` translates the
    sheet by a whole number of grid steps — and that matters: an exact half-grid
    coordinate rounds half-to-even, so which way it lands depends on the parity
    of the shift. So the point is translated, snapped, and translated back.

    The pre-serialize geometry is not what KiCad reads. tps59124 under
    ``{pin_anchor, port_labels, power_glyph_avoid_pierce}`` routes its V5FILT
    trunk at y = 125.095, half a grid step off R1's pin row (125.73); the snap
    lands the trunk ON that row, through R1.1's tip and along R1's TRIP1 stub,
    and kicad-cli merges the two nets. Read raw, the trunk touched nothing."""
    from ..ir import WireSeg
    from ..serialize_frame import _center_translation
    from ..serialize_grid import _emits_as_point, _pin_tip_set, snap_wire_ends
    tips = _pin_tip_set(parts, catalog)
    try:                      # golden.SERIALIZE_KW: paper A4, center_on_page
        dx, dy = _center_translation(g, parts, catalog, "A4", driven)
    except Exception:
        dx, dy = 0.0, 0.0

    def shift(p, k=1.0):
        return (p[0] + k * dx, p[1] + k * dy)
    # SR-3287: the net-aware snap the serializer runs, in the shipped frame.
    shifted = [WireSeg(shift(w.a), shift(w.b), getattr(w, "net", None)) for w in g.wires]
    shipped_tips = {(round(x + dx, 3), round(y + dy, 3)) for x, y in tips}
    out = []
    for w, (sa, sb) in zip(g.wires, snap_wire_ends(shifted, shipped_tips), strict=True):
        a = w.a if (round(w.a[0], 3), round(w.a[1], 3)) in tips else shift(sa, -1.0)
        b = w.b if (round(w.b[0], 3), round(w.b[1], 3)) in tips else shift(sb, -1.0)
        if _emits_as_point(a, b):
            continue
        out.append((_q(a), _q(b)))
    return out


def _interior_joins(segs, pt_pins) -> list[tuple[tuple, tuple]]:
    """SR-2375: ``(segment_endpoint, point)`` pairs KiCad bonds through a wire's
    INTERIOR. Measured on kicad-cli 10.0.0 (variants of the tps59124 sheet):

      symbol pin tip + a wire end, on another wire's interior -> CONNECTED
        (collinear either side, perpendicular, either wire direction);
      a symbol pin tip alone on a wire's interior             -> not connected
        (the SR-1793 measurement);
      a wire end alone (a dotless T), wire ends only, a net label + a wire end,
      or a POWER-symbol pin + a wire end, on the interior     -> not connected;
      two collinear wires overlapping with no pin at either end -> not connected.

    So the rule is a point that holds a spec pin tip (``pt_pins``: power-symbol
    pins are not in it) AND an endpoint of some OTHER written wire, lying
    strictly inside a segment. Axis-aligned segments only — the router never
    writes a diagonal."""
    ends: dict[tuple, int] = {}
    for a, b in segs:
        ends[a] = ends.get(a, 0) + 1
        ends[b] = ends.get(b, 0) + 1
    cand = [p for p in ends if p in pt_pins]
    if not cand:
        return []
    out = []
    eps = 1e-6
    for a, b in segs:
        lo_x, hi_x = min(a[0], b[0]), max(a[0], b[0])
        lo_y, hi_y = min(a[1], b[1]), max(a[1], b[1])
        horiz, vert = abs(a[1] - b[1]) < eps, abs(a[0] - b[0]) < eps
        if not (horiz or vert):
            continue
        for p in cand:
            if p in (a, b):
                continue
            on_h = horiz and abs(p[1] - a[1]) < eps and lo_x + eps < p[0] < hi_x - eps
            on_v = vert and abs(p[0] - a[0]) < eps and lo_y + eps < p[1] < hi_y - eps
            if on_h or on_v:
                out.append((a, p))
    return out


class UnplacedPinsError(ValueError):
    """A pin of the spec has no place on the drawing, so its netlist cannot be read."""


def _drawn_nodes(run, spec: dict, missing: list | None) -> list[tuple]:
    """``[((drawn ref, pad), (ref, pad), point)]`` for each pin of the spec's nets.

    #1173: the drawing holds a part listed once per unit as ``U2#u1``, ``U2#u2`` …,
    and the spec says ``U2``. Look the pin up on its unit and report it as ``U2``. A
    pin common to all units is drawn on each of them, so it has one entry per unit.
    ``missing`` (if given) receives the ``(ref, pad)`` of each pin not found."""
    circuit = parse_spec(spec, strict=False)
    circuit, real = _expand_multi_unit_instances(circuit, run.catalog)
    circuit = bond_common_pin_renderings(circuit, run.catalog, real)
    out = []
    for net in circuit.nets:
        for ref, pad in net.nodes:
            drawn, pin = (str(ref), str(pad)), (str(real.get(ref, ref)), str(pad))
            part = run.parts.get(ref)
            try:
                at = None if part is None else pin_world_position(part, str(pad), run.catalog)
            except Exception:
                at = None
            if at is not None:
                out.append((drawn, pin, _q(at)))
            elif missing is not None:
                missing.append(pin)
    return out


def guard_partition(geometry, parts, catalog, spec: dict) -> frozenset:
    """The drawing's pin groups, for a pass that compares them before and after.

    Raises :class:`UnplacedPinsError` when a pin of the spec is not found on the drawing:
    both readings would lack it, so they would agree on a cut (#1173)."""
    from types import SimpleNamespace
    missing: list = []
    found = emitted_netlist_inprocess(
        SimpleNamespace(geometry=geometry, parts=parts, catalog=catalog), spec, missing)
    if missing:
        names = ", ".join(f"{r}.{p}" for r, p in sorted(set(missing)))
        raise UnplacedPinsError(names)
    return _partition(_drop_pseudo(found))


def emitted_netlist_inprocess(run, spec: dict,
                              missing: list | None = None) -> dict[str, frozenset]:
    """Geometric union-find over the RunResult's geometry → {net: frozenset(pins)}.

    Connectivity comes from COINCIDENCE, never from ``wire.net`` (template nets
    carry internal names like ``XTAL:U1`` yet land on the right pin tips):
      - every (ref,pin) world tip is a node (anchored to its pin identity);
      - each wire segment unions its two endpoints;
      - each net-label unions its anchor point into a per-NAME label group;
      - each power symbol unions its pin-tip into a per-NAME power group.
    Net NAME is then taken from the label/power group a component touches, else
    a synthetic ``_geo<N>`` for label-less nets (compared by pin-set, not name).

    ⚠ KNOWN BLIND SPOT (it marks part of its own homework): label membership is
    by the spec NAME the emitter wrote. A bug that drops a *wire* but keeps the
    *label* still names the net by coincidence at the label anchor only — if the
    label anchor sits on the pin tip, the pin stays attached via the label even
    though the wire is gone. The kicad-cli tier is the real oracle for that case.

    A pin of the spec that is not on the drawing is left out of the result; pass a
    list as ``missing`` to learn which (:func:`guard_partition` refuses on one).
    """
    g = run.geometry
    catalog = run.catalog
    parts = run.parts

    uf = _UF()

    # 1. pin tips — the only nodes we ultimately report. key = ("pin", ref, pad)
    #    ``ref`` is the drawn one (``U2#u2``); ``real_pin`` has the spec's.
    real_pin: dict[tuple, tuple] = {}   # key -> (ref,pad) as the spec says it
    pt_pins: dict[tuple, list] = {}     # quantized pt -> [(ref,pad), ...]
    for (ref, pad), pin, qp in _drawn_nodes(run, spec, missing):
        key = ("pin", ref, pad)
        uf.add(key)
        real_pin[key] = pin
        pt_pins.setdefault(qp, []).append(key)

    # 1b. SR-2130 — pins whose tips COINCIDE connect, wire or no wire (KiCad's
    # netlister bonds them; kicad-cli is the oracle). pin_anchor abuts a cap's pin
    # directly on its IC pin (tps7h4012 C7.1 on U1.6, LDOCAP). Until SR-2114 a
    # zero-length floating-pin "repair" wire sat on that point and bridged the two
    # by accident; once SR-2114 stopped writing it, this tier read the net as SPLIT
    # (kicad-cli: intact) and the SR-770 floor declined pin_anchor_fb, flipping the
    # selection. A different-net coincidence is a real short and now reads as one.
    for keys in pt_pins.values():
        for k in keys[1:]:
            uf.union(keys[0], k)

    # 2. wires — union endpoints; attach to any pin tip at that coordinate.
    def _coord_node(qp):
        return ("xy", qp)

    # SR-2375: read the wires AS WRITTEN — the serializer's grid snap, its zero-length
    # drop, and the KiCad rule that joins a wire's INTERIOR to a pin-plus-wire-end
    # point lying on it (see ``_written_wires`` / ``_interior_joins``).
    segs = _written_wires(g, parts, catalog,
                          getattr(run, "driven_power_nets", frozenset()))
    for a, b in segs:
        na, nb = _coord_node(a), _coord_node(b)
        uf.add(na); uf.add(nb)
        uf.union(na, nb)
        for qp, node in ((a, na), (b, nb)):
            for pk in pt_pins.get(qp, []):
                uf.union(node, pk)
    for seg_pt, pt in _interior_joins(segs, pt_pins):
        uf.add(_coord_node(pt))
        uf.union(_coord_node(seg_pt), _coord_node(pt))

    # 3. labels — group by NAME (KiCad: same-name local/global labels connect).
    label_group: dict[str, tuple] = {}
    for lg in g.labels:
        grp = ("label", lg.net)
        label_group.setdefault(lg.net, grp)
        uf.add(grp)
        qp = _q(lg.at)
        node = _coord_node(qp)
        uf.add(node); uf.union(grp, node)
        for pk in pt_pins.get(qp, []):
            uf.union(grp, pk)

    # 4. power symbols — group by NAME (all GND symbols share net GND).
    power_group: dict[str, tuple] = {}
    for ps in g.power_symbols:
        grp = ("power", ps.net)
        power_group.setdefault(ps.net, grp)
        uf.add(grp)
        qp = _q(ps.at)
        node = _coord_node(qp)
        uf.add(node); uf.union(grp, node)
        for pk in pt_pins.get(qp, []):
            uf.union(grp, pk)

    # collect components over pin nodes; name each from the label/power group it
    # is unioned with, else synthetic.
    comp_pins: dict = {}      # root -> set((ref,pad))
    comp_name: dict = {}      # root -> str|None
    for key, pin in real_pin.items():
        root = uf.find(key)
        comp_pins.setdefault(root, set()).add(pin)

    # find named groups' roots
    for name, grp in {**{n: g for n, g in label_group.items()},
                      **{n: g for n, g in power_group.items()}}.items():
        root = uf.find(grp)
        # prefer a name if the component is unnamed; if a component touches >1
        # name they have effectively merged (a real short) — keep first by sort.
        cur = comp_name.get(root)
        comp_name[root] = name if cur is None else min(cur, name)

    out: dict[str, frozenset] = {}
    synth = 0
    for root, pins in comp_pins.items():
        name = comp_name.get(root)
        if name is None:
            name = f"_geo{synth}"
            synth += 1
        # if two physical components map to the same name (shouldn't for sane
        # emit) merge them under the name.
        fs = frozenset((str(r), str(p)) for r, p in pins)
        if name in out:
            out[name] = out[name] | fs
        else:
            out[name] = fs
    return out


# ---------------------------------------------------------------------------
# tier 2 — kicad-cli authoritative netlist
# ---------------------------------------------------------------------------
def _sheet_uuid_from_sch(sch_text: str) -> Optional[str]:
    # root sheet uuid is the top-level (uuid "...") right after (kicad_sch ...).
    m = re.search(r'\(uuid\s+"([0-9a-fA-F-]+)"\)', sch_text)
    return m.group(1) if m else None


def emit_bundle(run, out_dir: Path, stem: str, *, with_pro: bool = True) -> Path:
    """Serialize the RunResult to <stem>.kicad_sch + (optional) <stem>.kicad_pro.

    Returns the .kicad_sch path. Matches the production final-emit args
    (center_on_page=True, relocate_crossing_stubs=True,
    hide_placeholder_pin_numbers=True — the S4/SR-198 flag every production emit
    passes; without it connector-as-IC boards overcount label_over_pin_text in
    the held-out scorecard, SR-227)."""
    from silkrein.core.authoring.project_writer import build_pro

    out_dir.mkdir(parents=True, exist_ok=True)
    sch_text = serialize(run.geometry, run.parts, run.catalog,
                         center_on_page=True, relocate_crossing_stubs=True,
                         hide_placeholder_pin_numbers=True,
                         # SR-1234: the flag every production emit passes (SR-656,
                         # glue's final serialize) — omitted here since SR-279,
                         # so every scorecard/draw_ab artifact shipped VERTICAL
                         # field text on rotated parts and scored the same.
                         horizontal_fields=True,
                         paper="auto")  # (SR-279) match the production final emit
    sch_path = out_dir / f"{stem}.kicad_sch"
    sch_path.write_text(sch_text)
    if with_pro:
        sheet_uuid = _sheet_uuid_from_sch(sch_text) or "00000000-0000-0000-0000-000000000000"
        build_pro(out_dir / f"{stem}.kicad_pro", sheet_uuid=sheet_uuid, project_name=stem)
    return sch_path


def _run_cli_netlist(sch_path: Path, *, fmt: Optional[str] = None) -> tuple[str, str, int]:
    out_net = sch_path.with_suffix(".net")
    cmd = [KICAD_CLI, "sch", "export", "netlist", "-o", str(out_net)]
    if fmt:
        cmd += ["--format", fmt]
    cmd.append(str(sch_path))
    # stdin=DEVNULL: kicad-cli never reads stdin, and on Windows inheriting an
    # invalid console stdin (CI runner, pytest capture) dies at spawn with
    # OSError [WinError 6] (SR-2256; rationale at cli.KiCadCli._run).
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=120,
                       stdin=subprocess.DEVNULL)
    text = out_net.read_text() if out_net.exists() else ""
    return text, (p.stdout + p.stderr), p.returncode


def parse_kicad_netlist(net_text: str) -> dict[str, frozenset]:
    """Parse an Eeschema (default-format) netlist's (net ...) blocks ->
    {net_name: frozenset((ref,pin))}."""
    out: dict[str, frozenset] = {}
    # split on each (net ...). each block: (net (code N)(name "X")(node (ref "U1")(pin "2"))...)
    for m in re.finditer(r'\(net\s+\(code\s+"?(\d+)"?\)\s*\(name\s+"([^"]*)"\)(.*?)(?=\(net\s+\(code|\)\s*$)',
                         net_text, re.DOTALL):
        name = m.group(2)
        body = m.group(3)
        nodes = set()
        for nm in re.finditer(r'\(node\s+\(ref\s+"([^"]+)"\)\s*\(pin\s+"([^"]+)"\)', body):
            nodes.add((nm.group(1), nm.group(2)))
        if nodes or name:
            out[name] = frozenset(nodes)
    return out


def emitted_netlist_kicadcli(run, out_dir: Path, stem: str, *,
                             with_pro: bool = True, fmt: Optional[str] = None,
                             ) -> tuple[dict[str, frozenset], dict]:
    """Full path: serialize bundle -> kicad-cli export -> parse. Returns
    (netlist, meta) where meta records the gotcha-confirming raw counts."""
    sch_path = emit_bundle(run, out_dir, stem, with_pro=with_pro)
    net_text, log, rc = _run_cli_netlist(sch_path, fmt=fmt)
    nl = parse_kicad_netlist(net_text)
    meta = {"raw_net_count": len(nl), "rc": rc, "with_pro": with_pro, "fmt": fmt or "default",
            "log_tail": log.strip().splitlines()[-3:] if log.strip() else []}
    return nl, meta


# ---------------------------------------------------------------------------
# normalization + compare
# ---------------------------------------------------------------------------
def _drop_pseudo(nl: dict[str, frozenset]) -> dict[str, frozenset]:
    """Drop #-prefixed power pseudo-refs (#PWR_*, #FLG_*) injected by power-symbol
    emit. They are not in the spec; their pins must not appear in the partition."""
    out = {}
    for name, pins in nl.items():
        kept = frozenset((r, p) for (r, p) in pins if not r.startswith("#"))
        out[name] = kept
    return out


def _restrict(nl: dict[str, frozenset], spec_pins: frozenset) -> dict[str, frozenset]:
    """Keep only (ref,pin) nodes that appear in the spec. KiCad invents an
    ``unconnected-(U1-Pin_5-Pad5)`` net for every genuinely-floating part pin the
    spec never mentions (e.g. the opamp's unused pins 5/6/7) — those are not a
    connectivity claim about the spec, so restrict to spec pins before comparing.
    A real short still shows: a spec pin landing in the wrong group remains."""
    out = {}
    for name, pins in nl.items():
        kept = frozenset(p for p in pins if p in spec_pins)
        out[name] = kept
    return out


def _partition(nl: dict[str, frozenset]) -> frozenset:
    """The pin-set partition: a frozenset of the non-empty pin frozensets,
    name-independent (label-less nets compared by membership, not KiCad's
    auto-assigned name)."""
    return frozenset(pins for pins in nl.values() if pins)


def compare(emitted: dict[str, frozenset], spec_nl: dict[str, frozenset]) -> tuple[bool, dict]:
    """Compare by PIN-SET PARTITION (minus power pseudo-refs, restricted to spec
    pins), name-independent.

    Returns (ok, diff). ok == partitions equal. diff lists the spec-only and
    emitted-only pin-sets so a failure is actionable."""
    spec_pins = frozenset().union(*spec_nl.values()) if spec_nl else frozenset()
    e = _partition(_restrict(_drop_pseudo(emitted), spec_pins))
    s = _partition(_drop_pseudo(spec_nl))
    ok = e == s
    diff = {}
    if not ok:
        spec_only = s - e
        emit_only = e - s
        diff = {
            "spec_only": [sorted(g) for g in spec_only],
            "emit_only": [sorted(g) for g in emit_only],
            "spec_partition_size": len(s),
            "emit_partition_size": len(e),
        }
    return ok, diff
