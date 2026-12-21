"""Run ``kicad-cli pcb drc`` against a single ``.kicad_mod`` file.

Builds a minimal synthetic ``.kicad_pcb`` that wraps the footprint, assigns
each pad to its own net (so DRC sees pin-to-pin clearance, not same-net
copper merging), then invokes KiCad's own DRC engine.

This is the authoritative complement to the bbox-based
:mod:`~kicad_mcp.footprints.validate` checker — slower (~1 s/footprint
including KiCad startup) but uses KiCad's exact clearance and short-circuit
geometry. Catches edge cases the bbox check approximates over (rotated
pads, oval-pad-to-rect tangencies, mask vs. paste vs. copper layer-aware
checks).

The synthetic PCB strips body outlines, silk, and reference text — DRC
ignores them anyway and emitting them risks pulling in fp_text formatting
quirks that don't survive the KicadModTree → .kicad_pcb round-trip.

Returns a :class:`DrcResult` carrying ``ok`` (True iff KiCad reported zero
hard violations), the parsed JSON report, and a list of relevant pad-pair
violations for easy display.
"""
from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from silkroute.core import sexpr
from silkroute.parts.footprints.parse import Pad, parse_kicad_mod
from silkroute.parts.footprints.shared_pads import may_coincide, pad_signals

_PCB_FORMAT_VERSION = 20241229


_PCB_LAYERS = """\
  (layers
    (0 "F.Cu" signal)
    (31 "B.Cu" signal)
    (32 "B.Adhes" user "B.Adhesive")
    (33 "F.Adhes" user "F.Adhesive")
    (34 "B.Paste" user)
    (35 "F.Paste" user)
    (36 "B.SilkS" user "B.Silkscreen")
    (37 "F.SilkS" user "F.Silkscreen")
    (38 "B.Mask" user)
    (39 "F.Mask" user)
    (40 "Dwgs.User" user "User.Drawings")
    (41 "Cmts.User" user "User.Comments")
    (42 "Eco1.User" user "User.Eco1")
    (43 "Eco2.User" user "User.Eco2")
    (44 "Edge.Cuts" user)
    (45 "Margin" user)
    (46 "B.CrtYd" user "B.Courtyard")
    (47 "F.CrtYd" user "F.Courtyard")
    (48 "B.Fab" user)
    (49 "F.Fab" user)
  )
"""


@dataclass
class DrcViolation:
    """One reported DRC issue."""
    severity: str           # "error" | "warning" | "exclusion"
    kind: str               # KiCad's rule type ID, e.g. "clearance", "shorting_items"
    description: str
    items: list[dict] = field(default_factory=list)


@dataclass
class DrcResult:
    """Outcome of running KiCad's DRC engine on a synthetic PCB containing
    just the footprint under test."""
    ok: bool
    pcb_path: Optional[Path]
    report: Optional[dict]
    violations: list[DrcViolation] = field(default_factory=list)
    unconnected: int = 0
    parity: int = 0
    error: Optional[str] = None

    def hard_violations(self) -> list[DrcViolation]:
        """Filter to error-severity items only — warnings (e.g. silk-over-mask
        cosmetic issues we don't care about for a single footprint) are kept
        in ``violations`` but excluded here."""
        return [v for v in self.violations if v.severity == "error"]


def _pad_to_sexpr(pad: Pad, net_id: int, net_name: str) -> str:
    """Re-emit a parsed Pad into the KiCad 6+ ``(pad ...)`` syntax used by
    ``.kicad_pcb`` embedded footprints. We don't trust round-tripping the
    raw .kicad_mod node — we own the geometry via the dataclass and re-
    emit cleanly with the bits DRC cares about."""
    layers_quoted = " ".join(f'"{l}"' for l in pad.layers)
    pad_type = pad.pad_type
    shape = pad.shape
    px, py = pad.position_mm
    sx, sy = pad.size_mm
    # A slot must stay a slot: drilled round at its first (often longer) size it
    # reports a hole gap the part does not have (SR-3051).
    size = ("oval {} {}".format(*pad.drill_slot_mm) if pad.drill_slot_mm
            else pad.drill_mm)
    drill = (
        f" (drill {size})"
        if pad.drill_mm is not None and pad_type in ("thru_hole", "np_thru_hole")
        else ""
    )
    return (
        f'  (pad "{sexpr.escape(pad.number)}" {pad_type} {shape} '
        f'(at {px} {py}) (size {sx} {sy}){drill} '
        f'(layers {layers_quoted}) (net {net_id} "{sexpr.escape(net_name)}"))'
    )


def _build_synthetic_pcb(kicad_mod_path: Path) -> tuple[str, dict[str, int]]:
    """Construct the .kicad_pcb text. Returns (pcb_text, net_id_by_pad_number)."""
    fp = parse_kicad_mod(kicad_mod_path)
    if not fp.pads:
        raise ValueError(f"footprint has no pads: {kicad_mod_path}")

    # Stable net-id allocation: each distinct pad NUMBER gets one net,
    # UNLESS two differently-numbered pads share the same physical
    # position AND the same signal by standard (USB-C "A1 + B12 both at
    # x=-3.2 for GND" convention, ``shared_pads``) — those must share a net
    # so DRC doesn't spuriously flag them as shorts. Coincident pads of
    # different signals keep their own nets: that IS a short (SR-3051). The
    # grouping key is the (x, y) position to ±0.001 mm; pads on different
    # layers but at the same (x, y) still group together because most
    # multi-layer pads are physically through-holes.
    signals = pad_signals(fp)
    coords_to_canonical: dict[tuple[float, float], Pad] = {}
    canonical_number_for_pad: dict[int, str] = {}
    distinct_numbers: list[str] = []
    seen = set()
    for idx, pad in enumerate(fp.pads):
        if not pad.number:
            continue
        coord_key = (round(pad.position_mm[0], 3), round(pad.position_mm[1], 3))
        first = coords_to_canonical.get(coord_key)
        if first is None or not may_coincide(signals, first, pad):
            coords_to_canonical[coord_key] = first = pad
        canonical = first.number
        canonical_number_for_pad[idx] = canonical
        if canonical not in seen:
            seen.add(canonical)
            distinct_numbers.append(canonical)
    net_id_by_number = {n: i + 1 for i, n in enumerate(distinct_numbers)}

    # Board outline: bbox of all pads plus a 5mm margin.
    xs = []
    ys = []
    for pad in fp.pads:
        cx, cy = pad.position_mm
        w, h = pad.size_mm
        xs += [cx - w / 2, cx + w / 2]
        ys += [cy - h / 2, cy + h / 2]
    margin = 5.0
    x_min, x_max = min(xs) - margin, max(xs) + margin
    y_min, y_max = min(ys) - margin, max(ys) + margin

    # Center the board around (50, 50) so it sits in a positive coord range.
    cx_shift = 50.0 - (x_min + x_max) / 2
    cy_shift = 50.0 - (y_min + y_max) / 2
    x_min, x_max = x_min + cx_shift, x_max + cx_shift
    y_min, y_max = y_min + cy_shift, y_max + cy_shift

    net_lines = ['  (net 0 "")']
    for number in distinct_numbers:
        net_lines.append(f'  (net {net_id_by_number[number]} "Net-(P1-{number})")')

    # Pads with no pin number (mechanical mount tabs, shield pads) get net 0
    # — KiCad's "no net" sentinel. They still participate in clearance checks
    # but aren't bound to any signal. Matches KiCad's stock USB-C / FFC
    # convention (see Connector_USB.pretty/USB_C_Receptacle_GCT_*).
    pad_lines = []
    for idx, pad in enumerate(fp.pads):
        if not pad.number:
            pad_lines.append(_pad_to_sexpr(pad, 0, ""))
            continue
        canonical = canonical_number_for_pad[idx]
        pad_lines.append(_pad_to_sexpr(
            pad, net_id_by_number[canonical], f"Net-(P1-{canonical})",
        ))

    edge_cuts = [
        f'  (gr_line (start {x_min} {y_min}) (end {x_max} {y_min}) '
        f'(stroke (width 0.05) (type default)) (layer "Edge.Cuts"))',
        f'  (gr_line (start {x_max} {y_min}) (end {x_max} {y_max}) '
        f'(stroke (width 0.05) (type default)) (layer "Edge.Cuts"))',
        f'  (gr_line (start {x_max} {y_max}) (end {x_min} {y_max}) '
        f'(stroke (width 0.05) (type default)) (layer "Edge.Cuts"))',
        f'  (gr_line (start {x_min} {y_max}) (end {x_min} {y_min}) '
        f'(stroke (width 0.05) (type default)) (layer "Edge.Cuts"))',
    ]

    pcb_text = (
        f'(kicad_pcb (version {_PCB_FORMAT_VERSION}) (generator "kicad_mcp_drc_wrapper")\n'
        f'  (general (thickness 1.6))\n'
        f'  (paper "A4")\n'
        f'{_PCB_LAYERS}'
        f'  (setup\n'
        f'    (pad_to_mask_clearance 0)\n'
        f'  )\n'
        + "\n".join(net_lines) + "\n"
        + "\n".join(edge_cuts) + "\n"
        + f'  (footprint "{fp.name or "test"}" (layer "F.Cu") (uuid "00000000-0000-0000-0000-000000000001") (at {50.0 + cx_shift - 50.0} {50.0 + cy_shift - 50.0})\n'
        + "\n".join(pad_lines) + "\n"
        + "  )\n"
        + ")\n"
    )
    return pcb_text, net_id_by_number


def run_drc(
    kicad_mod_path: Path | str, *,
    work_dir: Optional[Path] = None,
    keep_artifacts: bool = False,
) -> DrcResult:
    """Run ``kicad-cli pcb drc`` against a synthetic PCB containing only
    the given footprint. Each pad on its own net so any pad-to-pad
    clearance violation is reported as a hard short.

    ``work_dir`` lets the caller pick where the synthetic .kicad_pcb +
    .drc.json land; defaults to a TemporaryDirectory cleaned up on
    return. Set ``keep_artifacts=True`` to retain them for inspection.
    """
    from silkroute.core.cli import KiCadCli

    kicad_mod_path = Path(kicad_mod_path)
    if not kicad_mod_path.is_file():
        return DrcResult(
            ok=False, pcb_path=None, report=None,
            error=f"kicad_mod not found: {kicad_mod_path}",
        )

    try:
        pcb_text, _ = _build_synthetic_pcb(kicad_mod_path)
    except Exception as e:
        return DrcResult(
            ok=False, pcb_path=None, report=None,
            error=f"synthetic-PCB build failed: {type(e).__name__}: {e}",
        )

    ctx = (
        tempfile.TemporaryDirectory()
        if work_dir is None and not keep_artifacts
        else None
    )
    if ctx is not None:
        work_root = Path(ctx.name)
    elif work_dir is not None:
        work_root = Path(work_dir)
        work_root.mkdir(parents=True, exist_ok=True)
    else:
        # SR-867 audit — reached only when ``keep_artifacts=True``: a DECLARED
        # keep, which is the shape the openEMS ``keep_sim_dir`` flag copies.
        # The default path above is a self-cleaning ``TemporaryDirectory``.
        work_root = Path(tempfile.mkdtemp(prefix="kicad_mcp_drc_"))

    try:
        pcb_path = work_root / f"{kicad_mod_path.stem}.kicad_pcb"
        pcb_path.write_text(pcb_text)
        cli = KiCadCli()
        # allow_builtin_rules (SR-1202): this board is SYNTHESISED here to wrap
        # one .kicad_mod — there is no project and no netclass to honour, so
        # KiCad's built-in defaults ARE the yardstick. Declared, not silent.
        result = cli.drc(pcb_path, schematic_parity=False,
                         allow_builtin_rules=True)

        report = result.report or {}
        violations_raw = (
            report.get("violations") or []
        ) if isinstance(report, dict) else []

        violations: list[DrcViolation] = []
        for v in violations_raw:
            violations.append(DrcViolation(
                severity=v.get("severity", "warning"),
                kind=v.get("type", "unknown"),
                description=v.get("description", ""),
                items=v.get("items", []) or [],
            ))

        unconnected = len(report.get("unconnected_items") or []) if isinstance(report, dict) else 0
        parity = len(report.get("schematic_parity") or []) if isinstance(report, dict) else 0

        hard = [v for v in violations if v.severity == "error"]
        return DrcResult(
            ok=len(hard) == 0 and result.ok,
            pcb_path=pcb_path if (keep_artifacts or work_dir is not None) else None,
            report=report if isinstance(report, dict) else None,
            violations=violations,
            unconnected=unconnected,
            parity=parity,
            error=None if result.ok else "kicad-cli pcb drc exited non-zero",
        )
    finally:
        if ctx is not None:
            ctx.cleanup()
