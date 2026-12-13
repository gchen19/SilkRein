"""Issue SR-745 — the substrate an antenna footprint was drawn for.

A vendor reference antenna is only valid **on the substrate it was drawn for**,
and until now nothing anywhere recorded what that substrate was. That is the
deeper cause behind ``experiments/asset_tag_ble_2026-07-25`` landing 14 % high
(2.787 GHz measured against a 2.45 GHz target, in-band |S11| −1.2 dB — see
``design/pcb_antenna_verification_2026-07-28.md``): TI's reference IFA was
dropped onto a 0.6 mm two-layer stack chosen for an unrelated reason, and
SWRA117D §4.3 warns about exactly that —

    "It is also recommended to use the same thickness and type of PCB material
     as used in the reference design. […] To compensate for a thicker/thinner
     PCB the antenna could be made slightly shorter/longer."

A KiCad footprint records none of it. ``descr`` is a URL and ``tags`` is
``"PCB antenna"``; there is no field for reference εr, reference thickness, or
design frequency. So this module supplies the missing half in three pieces:

1. **A property convention** (:data:`SUBSTRATE_KEYS`) — KiCad footprints carry
   arbitrary ``(property "name" "value")`` entries, so the convention needs no
   format change, only agreement on a key set.
2. **A parser** (:func:`parse_declaration`) that reads those properties off a
   footprint instance in a ``.kicad_pcb`` or off a ``.kicad_mod``, plus
   :func:`board_substrate` for the board side of the comparison.
3. **A seed registry** (:data:`SEED_PATH`) for the antennas we actually use,
   because no stock KiCad footprint carries the properties yet.

The check itself lives next to the SR-583 slice C rules in
:mod:`~.antenna_rules` (``antenna_reference_substrate``).

Three decisions worth arguing with
----------------------------------

**``unknown`` is a first-class value, and it is not a pass.** SWRA117D does not
print its reference thickness — it defers to a readme inside the CC2511 dongle
design files. A declaration of ``unknown`` still buys something silence does
not: the check can say *"this antenna's reference stackup is unrecorded; reuse
is unverified"* instead of returning a clean bill. Hence the ``unverified``
status, distinct from both ``pass`` and ``skipped``.

**Nothing here is inferred from geometry.** Back-solving a design frequency from
the copper would produce a plausible number nobody can falsify — the specific
failure mode SR-583 spent three slices learning to distrust. Every value is either
read from a vendor document (with the document named in ``source``) or declared
unknown. There is no third path.

**No predicted Δf.** The check reports the substrate deltas and their
*direction* (thinner/lower-εr ⇒ less dielectric loading ⇒ resonance moves up),
never a predicted resonant frequency. Direction follows from the physics with no
free parameters; a magnitude would need a model of an IFA on a finite slab that
this module does not have, and SR-583 slice A/B can *measure* one in ~2 min on a
synthetic rig if a number is genuinely needed.

Which thickness?
----------------
The primary comparable is **total board thickness** (copper + dielectric,
solder mask excluded) because that is the quantity vendors actually publish and
the one SWRA117D §4.3 names — "the same thickness […] of PCB material". Total
**dielectric** thickness is carried as a second axis when the reference itemises
its stackup, since it is the physically cleaner quantity: for a PCB IFA the
radiator has no reference plane under it at all (rule C1
``antenna_keepout_declared`` *requires* all-layer clearance), so what loads it
is the dielectric slab, not a core-to-plane gap. Either axis failing fails the
rule; an axis the reference leaves unknown is reported, not guessed.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from silkroute.core import sexpr
from silkroute.core.analysis.board_stackup import resolve_board_stackup

__all__ = [
    "SEED_PATH",
    "SUBSTRATE_KEYS",
    "UNKNOWN_TOKENS",
    "ReferenceSubstrate",
    "board_substrate",
    "footprint_declarations",
    "lookup_seed",
    "parse_declaration",
    "resolve_reference_substrate",
    "seed_registry",
    "stamp_reference_substrate",
]


#: The agreed key set. KiCad property names are free-form strings, so the only
#: thing that makes this a convention is writing it down — here.
#:
#: ============================  ==================================================
#: property                      value
#: ============================  ==================================================
#: ``Antenna_Ref_Board_mm``      total finished thickness (mm) of the PCB the
#:                               antenna was drawn on: copper + dielectric, mask
#:                               excluded. The primary comparable.
#: ``Antenna_Ref_Dielectric_mm`` total dielectric thickness (mm) of that PCB, when
#:                               the reference itemises its stackup. Second axis.
#: ``Antenna_Ref_Eps_R``         relative permittivity of that dielectric.
#: ``Antenna_Ref_Stackup``       free text describing the reference stackup, e.g.
#:                               ``"4-layer FR4, 0.25/0.50/0.25 mm dielectrics"``.
#: ``Antenna_Design_F0_Hz``      the frequency the antenna was designed/matched at.
#: ``Antenna_Ref_Source``        provenance — the document these came from. A
#:                               value without a source is a value nobody can
#:                               check, so this is reported and warned about when
#:                               missing.
#: ============================  ==================================================
#:
#: Every numeric key also accepts a **declared-unknown** token (see
#: :data:`UNKNOWN_TOKENS`) — that is a recorded fact, not an omission.
SUBSTRATE_KEYS = (
    "Antenna_Ref_Board_mm",
    "Antenna_Ref_Dielectric_mm",
    "Antenna_Ref_Eps_R",
    "Antenna_Ref_Stackup",
    "Antenna_Design_F0_Hz",
    "Antenna_Ref_Source",
)

_NUMERIC_KEYS = ("Antenna_Ref_Board_mm", "Antenna_Ref_Dielectric_mm",
                 "Antenna_Ref_Eps_R", "Antenna_Design_F0_Hz")

#: Values that mean "we looked and could not source it". ``unknown`` is
#: canonical; the rest are accepted so a human writing the obvious thing is not
#: silently misread as a malformed number. An **empty** value is deliberately
#: NOT in this set — blank is absence, and absence must not masquerade as a
#: deliberate declaration.
UNKNOWN_TOKENS = ("unknown", "unrecorded", "unsourced", "n/a", "na", "tbd")

#: Curated reference substrates for footprints that ship no properties of their
#: own (which today is all of them). Keyed by KiCad ``Lib:Footprint`` id.
SEED_PATH = Path(__file__).parent / "data" / "antenna_reference_substrates.json"

#: Namespace for deterministic property UUIDs, so restamping a footprint is a
#: no-op in the diff instead of churning a fresh random uuid every time.
_UUID_NS = uuid.UUID("1f0b0f6e-745a-5e11-9c44-0a1b2c3d4e5f")


@dataclass
class ReferenceSubstrate:
    """A footprint's declared reference substrate.

    A field is ``None`` when it was never declared and appears in
    :attr:`unknown` when it was declared as unknown. Those are different facts
    and the check treats them differently in its message, though both leave the
    axis unverified.
    """

    board_mm: float | None = None
    dielectric_mm: float | None = None
    eps_r: float | None = None
    f0_hz: float | None = None
    stackup: str | None = None
    source: str | None = None
    #: keys explicitly declared as unknown (see :data:`UNKNOWN_TOKENS`)
    unknown: tuple[str, ...] = ()
    #: where the declaration came from: ``"footprint_property"`` | ``"seed"``
    origin: str = ""
    #: the ``Lib:Footprint`` id or board reference the declaration was read from
    origin_detail: str = ""
    warnings: list[str] = field(default_factory=list)

    @property
    def declared(self) -> bool:
        """True when *any* convention key was present — including an explicit
        ``unknown``. A footprint that declares everything unknown has still made
        a statement, and that is the point of the convention."""
        return bool(self.origin)

    def to_dict(self) -> dict:
        return {
            "board_mm": self.board_mm,
            "dielectric_mm": self.dielectric_mm,
            "eps_r": self.eps_r,
            "f0_hz": self.f0_hz,
            "stackup": self.stackup,
            "source": self.source,
            "unknown": list(self.unknown),
            "origin": self.origin,
            "origin_detail": self.origin_detail,
            "warnings": list(self.warnings),
        }


# --- reading the convention -------------------------------------------------


def _coerce(key: str, raw: str, unknown: list[str],
            warnings: list[str]) -> float | str | None:
    text = (raw or "").strip()
    if not text:
        return None                       # absent, not declared-unknown
    if key not in _NUMERIC_KEYS:
        return text
    if text.lower() in UNKNOWN_TOKENS:
        unknown.append(key)
        return None
    # Tolerate a trailing unit a human would naturally type ("1.14 mm").
    m = re.match(r"^([-+]?[0-9]*\.?[0-9]+(?:[eE][-+]?[0-9]+)?)\s*"
                 r"(mm|hz|ghz|mhz|khz)?$", text, re.IGNORECASE)
    if m is None:
        warnings.append(
            f"{key}={text!r} is neither a number nor a declared-unknown token "
            f"{list(UNKNOWN_TOKENS)} — treating the axis as unverified rather "
            f"than guessing at it")
        unknown.append(key)
        return None
    value = float(m.group(1))
    suffix = (m.group(2) or "").lower()
    scale = {"ghz": 1e9, "mhz": 1e6, "khz": 1e3}.get(suffix)
    if scale and key == "Antenna_Design_F0_Hz":
        value *= scale
    return value


def parse_declaration(props: dict, *, origin: str = "",
                      origin_detail: str = "") -> ReferenceSubstrate | None:
    """Build a :class:`ReferenceSubstrate` from a ``{property: value}`` map.

    Returns ``None`` when the map carries no convention key at all — that is
    "undeclared", which is a different and weaker statement than "declared
    unknown", and the caller must be able to tell them apart.
    """
    present = {k: props[k] for k in SUBSTRATE_KEYS if k in props}
    if not present or not any(str(v).strip() for v in present.values()):
        return None
    unknown: list[str] = []
    warnings: list[str] = []
    vals = {k: _coerce(k, str(present.get(k, "")), unknown, warnings)
            for k in SUBSTRATE_KEYS}
    sub = ReferenceSubstrate(
        board_mm=vals["Antenna_Ref_Board_mm"],
        dielectric_mm=vals["Antenna_Ref_Dielectric_mm"],
        eps_r=vals["Antenna_Ref_Eps_R"],
        f0_hz=vals["Antenna_Design_F0_Hz"],
        stackup=vals["Antenna_Ref_Stackup"],
        source=vals["Antenna_Ref_Source"],
        unknown=tuple(unknown),
        origin=origin or "footprint_property",
        origin_detail=origin_detail,
        warnings=warnings,
    )
    if not sub.source:
        sub.warnings.append(
            "declaration carries no Antenna_Ref_Source — a reference substrate "
            "nobody can trace back to a document is not much better than none")
    return sub


def _properties_of(fp_node: list) -> dict:
    out: dict[str, str] = {}
    for child in fp_node:
        if sexpr.tag_of(child) == "property" and len(child) >= 3:
            out[str(child[1])] = str(child[2])
    return out


def footprint_declarations(path: Path | str) -> dict[str, dict]:
    """``{reference_designator: {properties…}}`` for every footprint on a board.

    Also usable on a ``.kicad_mod``, where the single footprint keys off its
    ``Reference`` property (usually ``REF**``).
    """
    doc = sexpr.load(path)
    out: dict[str, dict] = {}
    for fp in sexpr.find_all(doc, "footprint"):
        props = _properties_of(fp)
        ref = props.get("Reference") or (str(fp[1]) if len(fp) > 1 else "")
        out[ref] = {"library_id": str(fp[1]) if len(fp) > 1 else "",
                    "properties": props}
    return out


# --- the seed registry ------------------------------------------------------


def seed_registry(path: Path | str = SEED_PATH) -> dict:
    """The curated ``Lib:Footprint`` → reference-substrate table."""
    try:
        raw = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return {}
    return raw.get("footprints", {})


def lookup_seed(library_id: str,
                path: Path | str = SEED_PATH) -> ReferenceSubstrate | None:
    """Seeded reference substrate for a ``Lib:Footprint`` id, or ``None``."""
    entry = seed_registry(path).get(library_id)
    if entry is None:
        return None
    return parse_declaration(entry, origin="seed", origin_detail=library_id)


def resolve_reference_substrate(
    pcb_path: Path | str, antenna_ref: str, *,
    seed_path: Path | str = SEED_PATH,
) -> tuple[ReferenceSubstrate | None, str]:
    """Best available declaration for ``antenna_ref`` on ``pcb_path``.

    Precedence: the footprint instance's **own** properties beat the seed
    registry, because the board is what ships — a designer who stamped a
    corrected reference onto their copy of the footprint has said something more
    specific than our table. Returns ``(substrate_or_None, library_id)``;
    ``library_id`` is ``""`` when the designator is not on the board at all.
    """
    fps = footprint_declarations(pcb_path)
    entry = fps.get(antenna_ref)
    if entry is None:
        return None, ""
    lib_id = entry["library_id"]
    own = parse_declaration(entry["properties"], origin="footprint_property",
                            origin_detail=f"{antenna_ref} ({lib_id})")
    if own is not None:
        return own, lib_id
    return lookup_seed(lib_id, seed_path), lib_id


# --- the board side ---------------------------------------------------------


def board_substrate(pcb_path: Path | str) -> dict:
    """The board's own substrate, from its ``(setup (stackup …))`` block.

    ``board_mm`` sums copper **and** dielectric; solder mask and silk are
    excluded (they are ~10 µm and not structural, and fabs quote finished
    thickness with them included, so the two differ by a few percent —
    ``mask_excluded`` records the choice rather than hiding it).
    ``eps_r`` is the thickness-weighted mean over dielectric layers, with the
    raw spread in ``eps_r_range`` so a mixed stack cannot look uniform.
    Empty stackup ⇒ every value ``None``; the caller reports that, never
    substitutes a default. ``stackup_source`` is ``"board"``, or ``"none"``
    when no declared dielectric carries an εr (SR-2886).
    """
    board_stack = resolve_board_stackup(pcb_path, allow_assumed=False)
    stack = list(board_stack.layers)
    diel = [ly for ly in stack if ly.kind == "dielectric"]
    cu = [ly for ly in stack if ly.kind == "copper"]
    d_total = sum(ly.thickness_mm for ly in diel)
    cu_total = sum(ly.thickness_mm for ly in cu)
    weighted = [(ly.thickness_mm, ly.eps_r) for ly in diel if ly.eps_r]
    w_sum = sum(t for t, _ in weighted)
    eps = (sum(t * e for t, e in weighted) / w_sum) if w_sum else None
    eps_vals = sorted({e for _, e in weighted})
    return {
        **board_stack.provenance(),
        "board_mm": round(d_total + cu_total, 6) if stack else None,
        "dielectric_mm": round(d_total, 6) if diel else None,
        "copper_mm": round(cu_total, 6) if cu else None,
        "eps_r": round(eps, 4) if eps is not None else None,
        "eps_r_range": [eps_vals[0], eps_vals[-1]] if eps_vals else None,
        "copper_layers": len(cu),
        "dielectric_layers": len(diel),
        "mask_excluded": True,
        "layers": [{"name": ly.name, "kind": ly.kind,
                    "thickness_mm": ly.thickness_mm, "eps_r": ly.eps_r}
                   for ly in stack],
    }


# --- populating a footprint -------------------------------------------------


_PROP_TEMPLATE = """\t(property "{key}" "{value}"
\t\t(at 0 0 0)
\t\t(unlocked yes)
\t\t(layer "F.Fab")
\t\t(hide yes)
\t\t(uuid "{uid}")
\t\t(effects
\t\t\t(font
\t\t\t\t(size 1 1)
\t\t\t\t(thickness 0.15)
\t\t\t)
\t\t)
\t)
"""


_escape = sexpr.escape          # the shared KiCad string writer (SR-3518)


def _fmt(value) -> str:
    if value is None:
        return "unknown"
    if isinstance(value, float):
        return repr(round(value, 6)).rstrip("0").rstrip(".") if value % 1 else str(int(value))
    return str(value)


def stamp_reference_substrate(text: str, sub: ReferenceSubstrate, *,
                              key_prefix: str = "") -> str:
    """Write the convention's properties into a ``.kicad_mod``'s text.

    This is the "way to populate it" half of the convention: take a footprint
    (typically a copy of a stock one, in a local ``.pretty`` override) and stamp
    what it was drawn for. The authoring emitter copies a library footprint's
    source text verbatim into the board (``library_source_text`` in
    ``authoring/library_footprint.py``), so a stamped ``.kicad_mod`` propagates
    to every board built from it and the check reads it back off the board.

    Existing convention properties are **replaced**, not duplicated, so the call
    is idempotent. UUIDs are derived from ``(footprint name, key)`` so restamping
    produces a byte-identical file rather than churning the diff.
    """
    name_m = re.search(r'\(\s*footprint\s+"([^"]*)"', text)
    fp_name = name_m.group(1) if name_m else "footprint"
    values = {
        "Antenna_Ref_Board_mm": sub.board_mm,
        "Antenna_Ref_Dielectric_mm": sub.dielectric_mm,
        "Antenna_Ref_Eps_R": sub.eps_r,
        "Antenna_Design_F0_Hz": sub.f0_hz,
        "Antenna_Ref_Stackup": sub.stackup,
        "Antenna_Ref_Source": sub.source,
    }
    for key in sub.unknown:
        values[key] = None                      # re-emit the declared unknown

    # Drop any existing convention properties first (balanced-paren scan — a
    # regex cannot match the nested (effects (font …)) body reliably).
    for key in SUBSTRATE_KEYS + tuple(f"{key_prefix}{k}" for k in SUBSTRATE_KEYS if key_prefix):
        text = _drop_property(text, key)

    blocks = "".join(
        _PROP_TEMPLATE.format(
            key=key_prefix + key, value=_escape(_fmt(values.get(key))),
            uid=uuid.uuid5(_UUID_NS, f"{fp_name}|{key_prefix}{key}"))
        for key in SUBSTRATE_KEYS)

    # Insert after the last existing top-level property, else after the header.
    anchor = text.rfind('\t(property "')
    if anchor >= 0:
        end = _block_end(text, anchor)
        return text[:end] + "\n" + blocks.rstrip("\n") + text[end:]
    close = text.rfind(")")
    return text[:close] + blocks + text[close:]


def _block_end(text: str, start: int) -> int:
    """Index just past the ``)`` closing the s-expr that starts at ``start``."""
    depth = 0
    i = text.index("(", start)
    in_str = False
    while i < len(text):
        ch = text[i]
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(text)


def _drop_property(text: str, key: str) -> str:
    marker = f'(property "{key}"'
    while True:
        at = text.find(marker)
        if at < 0:
            return text
        end = _block_end(text, at)
        line_start = text.rfind("\n", 0, at) + 1
        while end < len(text) and text[end] in " \t":
            end += 1
        if end < len(text) and text[end] == "\n":
            end += 1
        text = text[:line_start] + text[end:]
