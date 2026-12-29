"""Helper for the build entrypoint: decide whether a GND plane is actually
being poured for this build.

A ``gnd_stitch`` recipe companion realizes its low-inductance return either as a
board-wide stitch-via grid (``generate_stitching``) or as a per-cap return via
(``return_vias`` / :func:`authoring._stamp_recipe_return_vias`). Both DROP GND
through-vias whose only purpose is to tie the cap's ground straight down to the
GND **plane**. If no GND plane is poured (the default 2-layer build with
``generate_pours=False`` and no GND-role pour spec), those vias have nothing to
land in — Freerouting leaves them dangling and the route stalls (measured:
tlv70033 routes 22→18 unconnected WITH the orphan vias, 22→0 without). On a
plane-less board GND must route as ordinary traces, no orphan vias.

This module centralises the "is a GND plane poured?" test so the stitch-via and
return-via stamps can be gated on it.
"""
from __future__ import annotations

from typing import Optional

from silkrein.core.authoring.board_record import write_text
from silkrein.layout.authoring.recipes.schema import GROUND_ROLE_ALIASES


def _net_role(net_name: str) -> str:
    """The role suffix of a (possibly ``ROLE/...`` or ``...GND``) net name,
    upper-cased — the same convention the recipe compiler uses to tag pours."""
    return str(net_name or "").rsplit("/", 1)[-1].upper()


def _spec_net(spec) -> Optional[str]:
    if isinstance(spec, dict):
        return spec.get("net")
    return getattr(spec, "net", None)


def board_has_gnd_zone(pcb_path) -> bool:
    """``True`` iff the emitted ``.kicad_pcb`` actually carries a ground-role
    copper ``(zone …)`` — the ground-truth pour test.

    The predictive :func:`gnd_plane_poured` says whether a build *requests* a GND
    plane, but a request can silently produce no zone (e.g. a 2-layer plane pour
    the emitter drops). The return-via stamps run AFTER ``build_pcb``, so they can
    read the real file: a return via to a plane that never poured is the orphan
    that stalls the route. Cheap text scan (no S-expr parse): finds each ``(zone``
    block's ``(net_name "…")`` and asks whether any is a ground role. Missing /
    unreadable file ⇒ ``False`` (no plane ⇒ don't stamp)."""
    import re
    try:
        text = str(pcb_path)
        from pathlib import Path
        text = Path(pcb_path).read_text()
    except Exception:
        return False
    for m in re.finditer(r"\(zone\b", text):
        # Look at the zone header window for its net_name.
        window = text[m.start():m.start() + 400]
        nm = re.search(r'\(net_name\s+"([^"]*)"\)', window)
        if nm and _net_role(nm.group(1)) in GROUND_ROLE_ALIASES:
            return True
    return False


def board_has_zone_for_net(pcb_path, net_name) -> bool:
    """``True`` iff the emitted ``.kicad_pcb`` carries a copper ``(zone …)`` on
    ``net_name`` — the ground-truth "is THIS net poured?" test (the sense-via
    analog of :func:`board_has_gnd_zone`). A via dropping the IC's output-sense
    pad to the output plane only makes sense when that plane actually poured;
    otherwise it orphans (BUG C). Cheap text scan over each zone's ``net_name``;
    missing/unreadable file ⇒ ``False``."""
    import re
    from pathlib import Path
    try:
        text = Path(pcb_path).read_text()
    except Exception:
        return False
    if not net_name:
        return False
    for m in re.finditer(r"\(zone\b", text):
        window = text[m.start():m.start() + 400]
        nm = re.search(r'\(net_name\s+"([^"]*)"\)', window)
        if nm and nm.group(1) == net_name:
            return True
    return False


def _gnd_net_ids(text: str) -> set:
    """Set of ``(net N "NAME")`` ids whose NAME is a ground role."""
    import re
    ids = set()
    for m in re.finditer(r'\(net\s+(\d+)\s+"([^"]*)"\)', text):
        if _net_role(m.group(2)) in GROUND_ROLE_ALIASES:
            ids.add(m.group(1))
    return ids


def strip_orphan_gnd_vias(pcb_path) -> int:
    """Remove every top-level ``(via …)`` on a ground-role net when the emitted
    board carries no ground-role copper zone — the orphan-via case (BUG C).

    A recipe ``gnd_stitch`` realises its return as a board-wide stitch-via grid
    (emitted inside ``build_pcb`` when ``generate_stitching`` is on). That grid is
    laid down regardless of whether the GND pour actually landed; on a plane-less
    build (e.g. a 2-layer board whose plane pour the emitter drops) the grid is
    pure orphan copper that stalls the route. This is the post-build safety net
    that the predictive :func:`gnd_plane_poured` can't cover (the grid is in-build):
    when no GND zone exists, every GND ``(via …)`` is an orphan, so strip them and
    let GND route as ordinary traces. No-op (returns 0) when a GND zone IS present —
    so a properly-poured board (bq25622 / any ≥4-layer plane stack) is untouched.

    Surgical text edit: matches the deterministic ``(via … (net N) …)`` blocks the
    emitter writes (see :func:`pcb_writer._emit_via`); the via UUID line makes each
    block self-delimiting. Returns the number of vias removed."""
    import re
    from pathlib import Path
    try:
        text = Path(pcb_path).read_text()
    except Exception:
        return 0
    # Only act when there is genuinely no GND plane to land on.
    for m in re.finditer(r"\(zone\b", text):
        window = text[m.start():m.start() + 400]
        nm = re.search(r'\(net_name\s+"([^"]*)"\)', window)
        if nm and _net_role(nm.group(1)) in GROUND_ROLE_ALIASES:
            return 0
    gnd_ids = _gnd_net_ids(text)
    if not gnd_ids:
        return 0
    # Match each emitter-written via block: "\t(via\n …\t)" terminated by the
    # closing "\t)" that follows the via's "(uuid …)" line.
    via_block = re.compile(
        r'\t\(via\n(?:\t\t[^\n]*\n)*?\t\t\(net (\d+)\)\n(?:\t\t[^\n]*\n)*?\t\)\n')
    removed = 0

    def _drop(mo):
        nonlocal removed
        if mo.group(1) in gnd_ids:
            removed += 1
            return ""
        return mo.group(0)

    new_text = via_block.sub(_drop, text)
    if removed:
        write_text(pcb_path, new_text)
    return removed


def gnd_plane_poured(*, generate_pours: bool, pour_specs: Optional[list]) -> bool:
    """``True`` iff this build actually pours a GND plane.

    Two ways a GND plane lands in :func:`pcb_writer.build_pcb`:

    * ``generate_pours`` is on and there is **no** explicit ``pour_specs`` — the
      generic :func:`_generate_pour_zones` path, which *always* pours the ground
      return plane (2-layer ⇒ GND on B.Cu; ≥4-layer ⇒ GND on an inner plane).
    * an explicit ``pour_specs`` list (the datasheet plane stack) that contains a
      pour whose net is a ground role (``GND`` / ``PGND`` / ``AGND`` / …) — this
      list *supersedes* the generic flag (the ``elif`` in build_pcb), so the GND
      plane comes from the matching pour spec, not from ``generate_pours``.

    When ``pour_specs`` is given but carries no GND-role pour, the generic GND
    pour is skipped (the explicit list wins) — so there is no GND plane even if
    ``generate_pours`` was requested, and the stitch/return vias would orphan.
    """
    if pour_specs:
        return any(_net_role(_spec_net(s)) in GROUND_ROLE_ALIASES
                   for s in pour_specs)
    return bool(generate_pours)
