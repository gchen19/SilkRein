"""On-grid invariant audit for emitted schematics (SR-193).

The connection-grid discipline the pipeline must hold on every build: any
IC/placeholder anchor that drifts off the 1.27 mm grid makes its pins land a
fraction off-grid while snapped companion stubs stay on-grid, and a downstream
center-and-snap then rounds the IC vs its companions DIFFERENTLY — the
tlv70033 one-grid pull-up jog (fixed narrowly by ``connector_ic_compact``,
PR SR-187). This module is the general, lever-independent guard: a static audit
of an emitted sheet that proves every placed pin lands on-grid.

Soundness: a placed pin's world position is ``anchor + R(rot) @ pin_offset``
(mirror only negates an axis). So all four of

  1. every placed-symbol anchor on the grid,
  2. every placed-symbol rotation a multiple of 90 deg,
  3. every ``lib_symbols`` pin offset on the grid,
  4. every wire endpoint on the grid (ERC ``endpoint_off_grid``),

together imply every pin (and every wire meeting one) is on-grid. Checking
the sheet TEXT keeps the audit independent of the placement code under test —
it can't share a bug with the pipeline it guards.

Consumers: the emit-golden corpus test (``tests/test_on_grid_invariant.py``,
which locks the discipline at golden re-record time) and any harness that
wants a per-build report (e.g. the held-out scorecard, SR-191).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import sexpdata
from silkroute.core import sexpr

from .._util import _GRID_MM

# Tolerance in GRID units: 1e-4 * 1.27 mm = 0.127 um — far below any emitted
# coordinate precision, far above float repr noise.
_TOL = 1e-4


def on_grid(v: float, grid_mm: float = _GRID_MM) -> bool:
    """True iff ``v`` (mm) lies on the connection grid within tolerance."""
    r = v / grid_mm
    return abs(r - round(r)) <= _TOL


@dataclass
class OffGridReport:
    """Everything off-grid in one emitted sheet. Empty lists == invariant holds."""

    anchors: list[tuple[str, float, float]] = field(default_factory=list)
    rotations: list[tuple[str, float]] = field(default_factory=list)
    lib_pins: list[tuple[str, str, float, float]] = field(default_factory=list)
    wire_points: list[tuple[float, float]] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        return not (self.anchors or self.rotations or self.lib_pins
                    or self.wire_points)

    def total(self) -> int:
        return (len(self.anchors) + len(self.rotations) + len(self.lib_pins)
                + len(self.wire_points))

    def summary(self) -> str:
        if self.clean:
            return "on-grid: clean"
        return ("off-grid: "
                f"{len(self.anchors)} anchors {self.anchors[:4]}, "
                f"{len(self.rotations)} rotations {self.rotations[:4]}, "
                f"{len(self.lib_pins)} lib pins {self.lib_pins[:4]}, "
                f"{len(self.wire_points)} wire points {self.wire_points[:4]}")


def _num(v) -> float:
    if isinstance(v, sexpdata.Symbol):
        return float(v.value())
    return float(v)


def audit_sheet_text(text: str, grid_mm: float = _GRID_MM) -> OffGridReport:
    """Audit one ``.kicad_sch`` document (as text) against the grid invariant."""
    doc = sexpdata.loads(text)
    report = OffGridReport()
    for node in doc[1:]:
        tag = sexpr.tag_of(node)
        if tag == "symbol":
            lib_id = sexpr.value_of(node, "lib_id", "?")
            at = sexpr.first(node, "at")
            if at is not None and len(at) >= 3:
                x, y = _num(at[1]), _num(at[2])
                if not (on_grid(x, grid_mm) and on_grid(y, grid_mm)):
                    report.anchors.append((str(lib_id), x, y))
                if len(at) >= 4:
                    rot = _num(at[3])
                    if rot % 90.0 != 0.0:
                        report.rotations.append((str(lib_id), rot))
        elif tag == "wire":
            pts = sexpr.first(node, "pts")
            for xy in (pts or [])[1:]:
                if sexpr.tag_of(xy) == "xy":
                    x, y = _num(xy[1]), _num(xy[2])
                    if not (on_grid(x, grid_mm) and on_grid(y, grid_mm)):
                        report.wire_points.append((x, y))
        elif tag == "lib_symbols":
            for sym in node[1:]:
                if sexpr.tag_of(sym) != "symbol":
                    continue
                name = str(sym[1]) if len(sym) > 1 else "?"
                for pin in sexpr.find_all(sym, "pin"):
                    at = sexpr.first(pin, "at")
                    if at is None or len(at) < 3:
                        continue
                    x, y = _num(at[1]), _num(at[2])
                    if not (on_grid(x, grid_mm) and on_grid(y, grid_mm)):
                        number = sexpr.value_of(pin, "number", "?")
                        report.lib_pins.append((name, str(number), x, y))
    return report


def audit_sheet(path: Path | str, grid_mm: float = _GRID_MM) -> OffGridReport:
    """Audit a ``.kicad_sch`` file on disk."""
    return audit_sheet_text(Path(path).read_text(), grid_mm)
