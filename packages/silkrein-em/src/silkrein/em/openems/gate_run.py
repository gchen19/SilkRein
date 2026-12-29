"""One solve of the antenna gate, graded: the nominal laminate's, or a corner's (#717).

What it takes from the board (the match, the copper left out, the hash the solve
started from) is read from the board's own file; only the laminate can come from a
copy (:mod:`.gate_stackup`)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import gate_bands, gate_corners
from .omitted_copper import gate_view
from .run_health import engine_misses


@dataclass(frozen=True)
class GateRun:
    """What every solve of one gate call has in common."""

    pcb_path: Path
    sha: str
    antenna_ref: str
    port: dict
    signal_layer: str
    ref_layer: str
    explicit_cell: bool
    matching: Any
    parts_model: str
    #: Why the board's match cannot be graded (#636).
    problems: list
    radiator_bbox: Any
    knobs: dict
    sim_dir: str | None
    #: ``f0_hz``, ``band_hz``, ``s11_max_db``, ``resonance_tol_pct``.
    ask: dict
    #: The same of each further band the solve answers for (:func:`.gate_bands.asks`).
    more: tuple = ()

    def solve(self, board: Path, knobs: dict, sim_dir: str | None) -> tuple[dict, dict]:
        """``(sim, mesh_cell)`` of ``board``; ``knobs`` takes the cell that was used."""
        from . import antenna_gate
        return antenna_gate._solve_within_budget(
            board, self.port, knobs, f0_hz=max(a["f0_hz"] for a in (self.ask, *self.more)),
            explicit_cell=self.explicit_cell,
            signal_layer=self.signal_layer, ref_layer=self.ref_layer, sim_dir=sim_dir)

    def view(self, zf: dict, ask: dict, stack: tuple | None) -> tuple[dict, dict | None]:
        """``(verdict, lumped)`` of one band on a sweep of the port."""
        from . import antenna_gate as gate
        from .ifa_lumped_match import gate_match_view
        z0 = float(self.port.get("z0", 50.0))
        verdict = gate.antenna_verdict(zf["freq_hz"], zf["re"], zf["im"], z_ref_ohm=z0, **ask)
        # SR-2415: a board carrying its L match is graded MATCHED, bare beside it.
        lumped = gate_match_view(
            self.pcb_path, self.antenna_ref, self.matching, zf, z0=z0, bare_verdict=verdict,
            parts_model=self.parts_model, stack=stack, **ask)
        return (lumped["verdict"] if lumped else verdict), lumped

    def grade(self, board: Path, sim: dict, knobs: dict) -> dict:
        """``{verdict, lumped, omitted, bands, reasons, warnings}`` of a solve of ``board``;
        ``bands`` is ``None`` for a gate on one."""
        from . import antenna_gate as gate
        pcb, zf = self.pcb_path, sim["z_in_freq_ohm"]
        stack = gate._pad_stack(board, self.signal_layer, self.parts_model)
        bands, said = None, []
        if self.more:
            verdict, lumped, bands, said = gate_bands.grade(
                lambda part, ask: self.view(part, ask, stack), zf, self.ask, self.more)
        else:
            verdict, lumped = self.view(zf, self.ask, stack)
        health = sim.get("engine_health") or {}
        # #257: the whole run-health rule, not only `healthy is False` — a tail
        # risen 18 dB+ or a verdict that measured nothing passed here before.
        unhealthy = [f"engine health '{health.get('verdict')}' — {m}"
                     for m in engine_misses(health, refuse_no_evidence=True)]
        dropped, notes = gate._dropped_copper(health, pcb, self.antenna_ref,
                                              matched=bool(lumped))
        omitted = gate_view(sim.get("omitted_copper"), pcb, self.antenna_ref,
                            radiator_bbox=self.radiator_bbox, recipe=knobs,
                            port={"signal_layer": self.signal_layer, **self.port})
        run = unhealthy + dropped + omitted["reasons"] + gate._board_changed(pcb, self.sha)
        if run or self.problems or gate.void_reasons(verdict["reasons"]):
            gate_bands.ungraded(bands, unread=bool(self.problems))
        return {"verdict": verdict, "lumped": lumped, "omitted": omitted, "bands": bands,
                "reasons": run + gate._graded_reasons(verdict, self.problems),
                "warnings": (notes + omitted["warnings"] + gate._real_part_warning(lumped)
                             + said)}

    def corner(self, board: Path, name: str) -> dict:
        """One corner, in the nominal's recipe."""
        knobs = dict(self.knobs)
        sim, cell = self.solve(board, knobs, self.sim_dir and str(
            Path(self.sim_dir) / f"corner_{name}"))
        if not sim.get("ok"):
            return {"status": gate_corners.FAILED, "error": sim.get("error")}
        found = self.grade(board, sim, knobs)
        return gate_corners.case_result(found, refused_on(found["reasons"]), cell)


def refused_on(reasons: list) -> str | None:
    """What a refusal is ABOUT (SR-1095): every reason a rig reason → the measurement
    is void and must be repeated; any antenna/rule reason → the board is detuned. Fab
    and the acceptance tests read this, not the strings."""
    if not reasons:
        return None
    from .antenna_gate import _RIG_REASON_MARKS
    rig = all(any(mark in r for mark in _RIG_REASON_MARKS) for r in reasons)
    return "rig" if rig else "antenna"
