"""Pick the fab's published stackup from the board's copper-weight and
thickness knobs, and say plainly when the fab publishes none (SR-2556).

Before this, ``inner_copper_weight_oz: 1.0`` or ``target_thickness_mm`` on a
catalog profile re-weighted / re-scaled the profile's DEFAULT entry — a
laminate the fab does not list (``catalog_match: "nearest"``) — even when the
catalog held the fab's own table for that copper weight or thickness. Now the
knobs first SELECT an offered entry whose published finished thickness and
copper weights are the ones asked for; only when no entry has them do the
heights get re-derived, and the build result then says so under
``catalog_selection``.

The second half answers "does this fab profile have a published stackup for
this layer count at all?" — a fab-named profile with none still emits the
repo's generic table, and every consumer has to be able to see that.
"""
from __future__ import annotations

from .board_spec_fabs import get_fab_profile
from .board_spec_model import BoardSpec
from .board_spec_profiles import FabProfile
from .fab_stackup_catalog import CatalogStackup, get_stackup

# A published finished thickness is a nominal (1.6, 1.0, ...): equal means
# equal to the transcribed figure, not "within the fab's +/- 10 %".
_THICKNESS_EQ_MM = 1e-6
_OZ_EQ = 1e-6


def requested_stackup_properties(board: BoardSpec) -> dict:
    """The catalog properties the board's knobs ask for. Inner copper falls
    back to ``copper_weight_oz`` exactly as the copper re-weighting does, and
    is not asked of a 2-layer board (it has no inner layers)."""
    out: dict = {}
    if board.target_thickness_mm is not None:
        out["finished_thickness_mm"] = float(board.target_thickness_mm)
    if board.copper_weight_oz is not None:
        out["outer_copper_oz"] = float(board.copper_weight_oz)
    inner = (board.inner_copper_weight_oz
             if board.inner_copper_weight_oz is not None
             else board.copper_weight_oz)
    if inner is not None and board.layers > 2:
        out["inner_copper_oz"] = float(inner)
    return out


def _matches(entry: CatalogStackup, want: dict) -> bool:
    for key, value in want.items():
        have = getattr(entry, key)
        tol = _THICKNESS_EQ_MM if key == "finished_thickness_mm" else _OZ_EQ
        if have is None or abs(float(have) - value) > tol:
            return False
    return True


def _knob_names(board: BoardSpec, want: dict) -> list[str]:
    names = []
    if "finished_thickness_mm" in want:
        names.append("target_thickness_mm")
    if board.copper_weight_oz is not None:
        names.append("copper_weight_oz")
    if "inner_copper_oz" in want and board.inner_copper_weight_oz is not None:
        names.append("inner_copper_weight_oz")
    return names


def select_catalog_entry(board: BoardSpec) -> dict | None:
    """The published entry the board's knobs select, or why none does.

    ``None`` when there is nothing to select: the spec has its own
    ``stackup``, names one with ``fab_stackup`` (an explicit name wins; the
    knobs then modify it, as before), sets none of ``target_thickness_mm`` /
    ``copper_weight_oz`` / ``inner_copper_weight_oz``, or the profile offers
    no entry for this layer count.

    Otherwise ``{"requested", "selected_by", "entry", "candidates",
    "reason"}``: ``entry`` is the offered entry whose published finished
    thickness and copper weights equal every requested value (the profile's
    default first, then the fab's no-requirement build, then offered order),
    or ``None`` with ``reason`` saying that the fab publishes no such table
    and the default's heights are re-derived instead.
    """
    if board.stackup or board.fab_stackup is not None:
        return None
    want = requested_stackup_properties(board)
    if not want:
        return None
    profile = get_fab_profile(board.fab_profile)
    names = profile.offered_stackups.get(board.layers, ())
    if not names:
        return None
    entries = [get_stackup(n) for n in names]
    default = profile.default_stackup_names.get(board.layers)
    hits = [e for e in entries if _matches(e, want)]
    hits.sort(key=lambda e: (e.name != default, not e.fab_default,
                             names.index(e.name)))
    out = {"requested": want, "selected_by": _knob_names(board, want),
           "entry": hits[0].name if hits else None,
           "candidates": [e.name for e in hits]}
    if hits:
        out["reason"] = (f"{hits[0].name} is the {profile.key} entry "
                         f"published with {_describe(want)}; emitted as "
                         f"published, not re-derived")
    else:
        out["reason"] = (
            f"{profile.key} publishes no {board.layers}-layer stackup with "
            f"{_describe(want)} (offered: {list(names)}); {default}'s "
            f"heights are re-derived instead, so the emitted stackup is not "
            f"one the fab lists")
    return out


def _describe(want: dict) -> str:
    parts = []
    if "finished_thickness_mm" in want:
        parts.append(f"{want['finished_thickness_mm']:g} mm finished")
    if "outer_copper_oz" in want:
        parts.append(f"{want['outer_copper_oz']:g} oz outer")
    if "inner_copper_oz" in want:
        parts.append(f"{want['inner_copper_oz']:g} oz inner")
    return " / ".join(parts)


# --- does the fab publish a stackup at all? ---------------------------------


def no_published_stackup_warning(profile: FabProfile, layers: int,
                                 board_file: str | None = None) -> dict | None:
    """The ``validate_against_fab`` warning for a fab-named profile with no
    published ``layers``-layer stackup in the catalog (``board_file``: the
    check is of a written board, not of what the profile emits). ``None`` for
    the generic profile — it names no fab, so there is no published table for
    it to have missed — and for a count that has one."""
    if not profile.names_a_fab or layers in profile.default_stackup_names:
        return None
    if board_file is None:
        consequence = (
            "the build emits the repo's generic table, not the fab's "
            "laminate, so its dielectric heights, dielectric constants and "
            "every impedance computed from them are unverified. Get the "
            "fab's stackup for this order and pass it as board.stackup")
    else:
        consequence = (
            f"the stackup written in {board_file} is compared with nothing. "
            f"Confirm it with the fab before ordering")
    return {
        "rule": "stackup", "severity": "warning", "requested": layers,
        "minimum": None, "nearest": None, "published_stackup": False,
        "message": (f"{profile.key} has no published {layers}-layer stackup "
                    f"in the fab stackup catalog: {consequence}")}
