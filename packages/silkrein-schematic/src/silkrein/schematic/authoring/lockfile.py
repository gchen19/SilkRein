"""Sidecar ``.kicad_mcp.lock.json`` — edit-preserving regeneration state.

Phase 4b-4. Every ``build_project`` call used to overwrite whatever a human
reviewer had moved in the ``.kicad_sch``. That makes "schematic as ground
truth across teams" unusable — the agent can't iterate on circuit logic
without clobbering manual layout fixes.

The lock records, per spec entity, the position we last emitted plus a hash
of that position. On regen we parse the existing ``.kicad_sch`` and compare
its current per-symbol position against the lock's ``last_emitted_hash``:

* ``current_hash == last_emitted_hash``  → nobody touched it, honor the lock
  position (so the layout stays stable even if the placer is re-tuned).
* ``current_hash != last_emitted_hash``  → human moved it, honor the sch
  position and update the lock on the next write.
* lock missing, or ref absent from lock → brand-new entity, run the placer.
* ref in lock but absent from spec → deleted entity, drop from the lock.

Power symbols, PWR_FLAGs, wires, and labels are all derived from part
positions and re-compute each run; only parts (and their rotations) are
locked. Moving a part carries its dependent plumbing along automatically.
So a hand edit of a label, glyph or wire (or a ``refine_region`` pass) does not
survive a rebuild that emits the sheet; ``drawn_edits`` records what each sheet
shipped with (``drawn_items`` on this lock) and the next build names what it redrew.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from silkrein.core import sexpr
from silkrein.core.authoring.sch.pose import schematic_pose

LOCK_VERSION = 1
LOCK_SUFFIX = ".kicad_mcp.lock.json"


@dataclass
class LockEntry:
    """One spec entity's persisted placement."""
    at_mm: tuple[float, float]
    rotation_deg: float
    last_emitted_hash: str
    # SR-1537: the emitted reflection (``"x"`` / ``"y"``). Written only when set, so
    # a lock with no mirrored part is byte-identical to before; it is NOT part of
    # ``last_emitted_hash`` (old locks stay valid) — the file's own ``(mirror …)``
    # is compared separately (``extract_part_mirrors``).
    mirror: str | None = None
    # SR-3278: the pose the SPEC asked for when this entry was written (``at_mm`` /
    # ``rotation_deg`` seed the solve; they are not where the part lands). A
    # rebuild whose spec asks for another pose is a new layout, not a placer
    # retune, and the lock yields to it. ``None`` on a lock written before SR-3278:
    # nothing to compare, so that lock keeps the old rule.
    spec_pose: str | None = None

    def to_json(self) -> dict:
        out = {
            "at_mm": [float(self.at_mm[0]), float(self.at_mm[1])],
            "rotation_deg": float(self.rotation_deg),
            "last_emitted_hash": self.last_emitted_hash,
        }
        if self.mirror in ("x", "y"):
            out["mirror"] = self.mirror
        if self.spec_pose is not None:
            out["spec_pose"] = self.spec_pose
        return out

    @classmethod
    def from_json(cls, obj: dict) -> "LockEntry":
        at = obj["at_mm"]
        mir = obj.get("mirror")
        return cls(
            at_mm=(float(at[0]), float(at[1])),
            rotation_deg=float(obj["rotation_deg"]),
            last_emitted_hash=str(obj["last_emitted_hash"]),
            mirror=mir if mir in ("x", "y") else None,
            spec_pose=str(obj["spec_pose"]) if obj.get("spec_pose") is not None else None,
        )


@dataclass
class Lock:
    """Top-level lock document. Keyed by part reference (R1, C3, U2, …)."""
    parts: dict[str, LockEntry]

    def to_json(self) -> dict:
        return {
            "version": LOCK_VERSION,
            "parts": {ref: e.to_json() for ref, e in sorted(self.parts.items())},
        }

    @classmethod
    def from_json(cls, obj: dict) -> "Lock":
        if obj.get("version") != LOCK_VERSION:
            # Forward-incompatible lock: treat as absent. Safer than silently
            # mis-reading a newer schema.
            return cls(parts={})
        parts_raw = obj.get("parts", {})
        return cls(parts={
            ref: LockEntry.from_json(entry)
            for ref, entry in parts_raw.items()
        })

    @classmethod
    def empty(cls) -> "Lock":
        return cls(parts={})


def position_hash(at_mm: tuple[float, float], rotation_deg: float) -> str:
    """Canonical per-position key. Quantized to keep 0.1 nm jitter from mattering.

    Human-readable on purpose — the lock's a debuggable artifact, not a crypto
    blob.
    """
    x = round(float(at_mm[0]), 4)
    y = round(float(at_mm[1]), 4)
    r = round(float(rotation_deg), 1)
    return f"{x:.4f}/{y:.4f}/{r:.1f}"


def spec_pose_keys(parts) -> dict[str, str]:
    """SR-3278: ``{ref: key}`` — the schematic pose each part's SPEC asks for.

    ``at_mm`` and ``rotation_deg`` as parsed, plus whether the author gave a
    rotation at all (SR-548: an explicit ``0`` is honoured, an absent one is the
    placer's to choose). A multi-unit ref joins its units' keys."""
    keys: dict[str, list[str]] = {}
    for p in parts:
        asked = "" if getattr(p, "sch_rotation_deg", None) is None else "!"
        keys.setdefault(str(p.ref), []).append(
            position_hash(*schematic_pose(p)) + asked)   # #404: sch_* first
    return {ref: "|".join(sorted(v)) for ref, v in keys.items()}


def lock_path_for(sch_path: Path | str) -> Path:
    """Return the lock path next to a ``.kicad_sch`` (or ``.kicad_pro`` stem)."""
    sch = Path(sch_path)
    return sch.parent / f"{sch.stem}{LOCK_SUFFIX}"


def load_lock(lock_path: Path | str) -> Lock:
    """Read a lock file, returning an empty Lock if missing or unreadable."""
    p = Path(lock_path)
    if not p.is_file():
        return Lock.empty()
    try:
        return Lock.from_json(json.loads(p.read_text()))
    except (json.JSONDecodeError, KeyError, ValueError):
        # A corrupt lock shouldn't wedge the build — degrade to "no lock".
        # The next emission will overwrite it with a fresh version.
        return Lock.empty()


def save_lock(lock_path: Path | str, lock: Lock) -> None:
    """Write a lock file deterministically (sorted keys, final newline)."""
    p = Path(lock_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(lock.to_json(), indent=2, sort_keys=False) + "\n")


def extract_part_positions(
    sch_path: Path | str,
) -> dict[str, tuple[tuple[float, float], float]]:
    """Parse ``.kicad_sch`` and return ``{ref: ((x_mm, y_mm), rotation_deg)}``.

    Only returns *instance* symbols whose ``Reference`` property is a regular
    component ref (starts with a letter, not ``#`` — so ``R1``/``C3``/``U2``
    land here; ``#PWR_GND/...`` power instances don't). Returns ``{}`` if the
    file is missing or unreadable. Used by the edit-preservation flow to see
    what the human actually has on-disk right now.
    """
    path = Path(sch_path)
    if not path.is_file():
        return {}
    try:
        root = sexpr.load(path)
    except Exception:
        return {}
    if sexpr.tag_of(root) != "kicad_sch":
        return {}

    out: dict[str, tuple[tuple[float, float], float]] = {}
    # Iterate direct children of kicad_sch. lib_symbols lives one level deeper;
    # the (symbol ...) instances we want are direct children here.
    for child in root:
        if not isinstance(child, list) or sexpr.tag_of(child) != "symbol":
            continue
        # Distinguish instance ``(symbol (lib_id "...") (at x y r) …)`` from
        # ``(symbol "Device:R" …)`` library blocks (string second element).
        # Both can appear at top level depending on file structure — guard
        # against the library shape by requiring a child ``(lib_id ...)`` node
        # and a child ``(at ...)`` node.
        lib_id = sexpr.first(child, "lib_id")
        at = sexpr.first(child, "at")
        if lib_id is None or at is None or len(at) < 3:
            continue

        # Pull the Reference property — it's the only stable identifier we
        # share with the spec. ``(property "Reference" "R1" ...)``.
        ref_value: Optional[str] = None
        for prop in child:
            if not isinstance(prop, list) or sexpr.tag_of(prop) != "property":
                continue
            if len(prop) >= 3 and prop[1] == "Reference":
                ref_value = str(prop[2])
                break
        if not ref_value or ref_value.startswith("#"):
            # Power-symbol instances have refs like "#PWR_..." — skip.
            continue

        try:
            x = float(at[1])
            y = float(at[2])
            rot = float(at[3]) if len(at) >= 4 else 0.0
        except (TypeError, ValueError):
            continue
        out[ref_value] = ((x, y), rot)
    return out


def extract_part_mirrors(sch_path: Path | str) -> dict[str, str | None]:
    """``{ref: "x" | "y" | None}`` — each placed part's ``(mirror …)`` in the file.

    The companion to :func:`extract_part_positions` (kept separate so that
    function's ``((x, y), rot)`` shape, which callers unpack, does not change).
    A hand mirror — or ``mirror_symbol`` (SR-1537) — is the one placement edit the
    position hash cannot see. Same instance filter; ``{}`` if unreadable."""
    path = Path(sch_path)
    if not path.is_file():
        return {}
    try:
        root = sexpr.load(path)
    except Exception:
        return {}
    out: dict[str, str | None] = {}
    for child in root:
        if not isinstance(child, list) or sexpr.tag_of(child) != "symbol":
            continue
        if sexpr.first(child, "lib_id") is None or sexpr.first(child, "at") is None:
            continue
        ref = None
        for prop in child:
            if (isinstance(prop, list) and sexpr.tag_of(prop) == "property"
                    and len(prop) >= 3 and prop[1] == "Reference"):
                ref = str(prop[2])
                break
        if not ref or ref.startswith("#"):
            continue
        m = sexpr.first(child, "mirror")
        tok = str(m[1]) if m is not None and len(m) >= 2 else None
        out[ref] = tok if tok in ("x", "y") else None
    return out


def unit_name(ref: str, unit: int) -> str:
    """The lock's key for one unit of a package that is drawn as several bodies, the search
    engine's placement alias (``U1#u2``)."""
    return f"{ref}#u{unit}"


def extract_unit_poses(sch_path: Path | str) -> dict[str, tuple]:
    """``{"U1#u2": ((x, y), rotation, mirror)}`` of every placed unit: what
    :func:`extract_part_positions` cannot say, as all units of a package share a reference.
    ``{}`` if unreadable."""
    try:
        root = sexpr.load(Path(sch_path))
    except Exception:
        return {}
    out: dict[str, tuple] = {}
    for sym in root:
        at, unit = (sexpr.first(sym, t) if sexpr.tag_of(sym) == "symbol" else None
                    for t in ("at", "unit"))
        if at is None or unit is None:
            continue
        ref = next((str(p[2]) for p in sym if sexpr.tag_of(p) == "property"
                    and p[1] == "Reference"), "#")
        if ref.startswith("#"):
            continue
        mirror = sexpr.value_of(sym, "mirror")
        x, y, rot = (float(v) for v in (*at[1:4], 0.0)[:3])
        out[unit_name(ref, int(unit[1]))] = ((x, y), rot, mirror and str(mirror))
    return out


# --- SR-1231: netlist fingerprint in the lock ---------------------------------
#
# ``build_project(reuse_schematic=True)`` may skip the schematic emit (the
# sch_gd lever selection is ~99 % of a small board's wall) when the schematic
# already on disk was built from the SAME netlist. The fingerprint lives in the
# lock file as a top-level ``netlist_hash`` key, read and written on the raw
# JSON so it rides along whatever ``parts`` schema the writer used.
NETLIST_HASH_KEY = "netlist_hash"


def netlist_hash_for(spec, circuit=None) -> str:
    """Stable fingerprint of a circuit's PARTS + NETS (refs, values, footprints,
    symbols, net names and their sorted nodes). A part's board pose, the board
    settings and recipes are excluded on purpose: they change the PCB, not the
    schematic (this package reads none of them). A part's ``at_mm`` / ``rotation_deg``
    DO reach the drawing (they pose the symbol, SR-3276) and are not in this hash:
    they are stamped beside it per part (``stamp_spec_poses``, SR-3311), so a
    rebuild can say WHICH parts' pose changed."""
    import hashlib
    import json as _json
    if isinstance(spec, dict):
        parts = sorted(
            (str(p.get("ref")), str(p.get("value", "")), str(p.get("footprint", "")),
             str(p.get("symbol", "")), str(p.get("sheet", "")))
            for p in spec.get("parts", []))
        nets = sorted(
            (str(n.get("name")), tuple(sorted((str(a), str(b)) for a, b in n.get("nodes", []))))
            for n in spec.get("nets", []))
    else:
        c = circuit if circuit is not None else spec
        parts = sorted(
            (str(p.ref), str(getattr(p, "value", "")), str(getattr(p, "footprint", "")),
             str(getattr(p, "symbol", "") or ""), str(getattr(p, "sheet", "") or ""))
            for p in c.parts)
        nets = sorted(
            (str(n.name), tuple(sorted((str(a), str(b)) for a, b in n.nodes)))
            for n in c.nets)
    blob = _json.dumps({"parts": parts, "nets": nets}, sort_keys=True, default=list)
    return hashlib.sha256(blob.encode()).hexdigest()[:32]


def read_netlist_hash(lock_path: Path | str) -> str | None:
    p = Path(lock_path)
    if not p.is_file():
        return None
    try:
        v = json.loads(p.read_text()).get(NETLIST_HASH_KEY)
    except (json.JSONDecodeError, ValueError):
        return None
    return str(v) if v else None


def stamp_netlist_hash(lock_path: Path | str, value: str) -> None:
    """Add/refresh ``netlist_hash`` on an existing lock without touching its
    ``parts`` (whatever schema the writer used). No-op when already equal."""
    _stamp(lock_path, {NETLIST_HASH_KEY: value})


# --- SR-3311: the spec's schematic poses, beside the netlist fingerprint -------
#
# ``at_mm`` / ``rotation_deg`` pose the symbol on the sheet, so a schematic kept
# under ``reuse_schematic`` must have been drawn from the SAME poses. They are
# stamped per part (``spec_pose_keys``, the SR-3278 key) rather than folded into
# ``netlist_hash`` so the build can name the parts that changed. A top-level
# stamp, not the entries' own ``spec_pose``: like the hash (SR-3272) it must name
# the sheet ON DISK, and a ``preserve_edits=False`` build replaces the sheet
# without rewriting the entries.
SPEC_POSES_KEY = "spec_poses"


def read_spec_poses(lock_path: Path | str) -> dict[str, str] | None:
    """The stamped ``{ref: spec pose key}``, or ``None`` when the lock is absent,
    unreadable, or was written before SR-3311."""
    p = Path(lock_path)
    if not p.is_file():
        return None
    try:
        v = json.loads(p.read_text()).get(SPEC_POSES_KEY)
    except (json.JSONDecodeError, ValueError, AttributeError):
        return None
    if not isinstance(v, dict):
        return None
    return {str(k): str(val) for k, val in v.items()}


def stamp_reuse_fingerprint(lock_path: Path | str, netlist_hash: str, parts) -> None:
    """Stamp ``netlist_hash`` and the ``spec_poses`` of ``parts`` on an existing
    lock in one write. No-op with no lock, or when both are already there."""
    _stamp(lock_path, {NETLIST_HASH_KEY: netlist_hash,
                       SPEC_POSES_KEY: dict(sorted(spec_pose_keys(parts).items()))})


def _stamp(lock_path: Path | str, values: dict) -> None:
    p = Path(lock_path)
    if not p.is_file():
        return
    try:
        d = json.loads(p.read_text())
    except (json.JSONDecodeError, ValueError):
        return
    if not isinstance(d, dict) or all(d.get(k) == v for k, v in values.items()):
        return
    d.update(values)
    p.write_text(json.dumps(d, indent=2, sort_keys=False) + "\n")
