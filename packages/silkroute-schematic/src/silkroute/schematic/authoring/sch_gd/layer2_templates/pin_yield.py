"""#405 — a motif may not move a pinned part.

A part with ``sch_at_mm`` (``sch_rotation_deg``) is pinned (``sch/sch_pins.py``).
A motif whose emission re-places a pinned part — another spot, or another
rotation for a rotation pin — is withdrawn, the way a motif that enters a
reserved box is (``reserved.py``, SR-3000): its parts stay where the solver had
them and their nets go by label or by the router. The withdrawal is recorded
(``component="templates"``, ``rule="sch_pin"``) and reported in the build's
``schematic_pins.motifs_withdrawn``, so it is never silent. A motif that poses
its other parts AROUND a pinned anchor, leaving the pin where it is, is not
touched. No pinned part, no effect.
"""
from __future__ import annotations

_EPS = 1e-6


def moved_pins(local, ctx) -> list[str]:
    """The pinned refs ``local`` would move or turn, sorted."""
    out = []
    for ref, (xy, rot) in local.placed_parts.items():
        part = ctx.part_at.get(ref)
        if part is None:
            continue
        moved = (getattr(part, "sch_at_mm", None) is not None and part.at_mm is not None
                 and (abs(xy[0] - part.at_mm[0]) > _EPS or abs(xy[1] - part.at_mm[1]) > _EPS))
        turned = (getattr(part, "sch_rotation_keyed", False)
                  and float(rot) % 360.0 != float(part.rotation_deg) % 360.0)
        if moved or turned:
            out.append(ref)
    return sorted(out)


def record(diag, prim, m, refs) -> None:
    if diag is not None:
        diag.record(component="templates", subject=f"{prim.name}:{m.anchor.ref}",
                    decision="declined", rule="sch_pin",
                    rationale=f"its drawing moves the pinned part(s) {', '.join(refs)}")


def withdrawn(diag) -> list[dict]:
    """``[{motif, anchor, parts}]`` — the motifs a pin withdrew, from ``diag``."""
    out = []
    for r in getattr(diag, "records", None) or ():
        if r.component == "templates" and r.rule == "sch_pin" and r.decision == "declined":
            motif, _, anchor = str(r.subject).partition(":")
            parts = str(r.rationale).rsplit(") ", 1)[-1].split(", ")
            row = {"motif": motif, "anchor": anchor, "parts": parts}
            if row not in out:            # a re-run of the pipeline records it again
                out.append(row)
    return out
