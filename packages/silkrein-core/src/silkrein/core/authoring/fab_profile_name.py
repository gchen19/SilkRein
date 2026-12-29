"""What a ``fab_profile`` name means — the one resolver every tool uses (#499).

A ``fab_profile`` is a key of :data:`~.board_spec_fabs.FAB_PROFILES`
(``"jlcpcb_2layer"``), but a caller often writes the fab's own name
(``"jlcpcb"``): that is how ``export_fab_package`` spells its BOM variant. A
vendor name resolves to the vendor's profile for the board's copper-layer
count when exactly one profile serves it; an advanced/HDI profile is passed
over when a standard one also serves the count, since HDI is a process to ask
for by key. No match, several matches, or a vendor name with no layer count
to decide by is refused, and the refusal lists the candidates.

Every surface that takes a ``fab_profile`` — the spec's ``board`` block,
``validate_against_fab``, quoting, ``design_review``, ``ensure_project_file``
and the rest — goes through :func:`resolve_fab_profile_name` (most of them via
:func:`~.board_spec_fabs.get_fab_profile`), so no two tools can disagree about
what ``"jlcpcb"`` names.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .board_spec_fabs import _DEFAULT_PROFILE_KEY, FAB_PROFILES
from .board_spec_profiles import FabProfile

_COPPER_LAYER_RE = re.compile(r'\(\s*\d+\s+"((?:F|B|In\d+)\.Cu)"')


@dataclass(frozen=True)
class FabProfileName:
    """A resolved ``fab_profile``: ``key`` is the profile, ``requested`` what
    the caller wrote, ``layers`` the count a vendor name was resolved for."""

    key: str
    requested: str | None
    layers: int | None = None

    @property
    def by_vendor(self) -> bool:
        """Was ``requested`` a vendor name rather than a profile key?"""
        return self.requested is not None and self.requested != self.key

    @property
    def profile(self) -> FabProfile:
        return FAB_PROFILES[self.key]

    def note(self) -> dict | None:
        """The ``fab_profile_resolved`` block a result carries, else ``None``."""
        if not self.by_vendor:
            return None
        return {"requested": self.requested, "resolved": self.key,
                "layers": self.layers,
                "message": (f"fab_profile {self.requested!r} resolved to "
                            f"{self.key!r} for {self.layers} copper layers")}


def vendor_of(profile: FabProfile) -> str | None:
    """The fab a profile names (``"jlcpcb"``), ``None`` for a generic one."""
    return profile.key.split("_", 1)[0] if profile.names_a_fab else None


def vendor_names() -> list[str]:
    """Every vendor name a ``fab_profile`` may be written as."""
    return sorted({v for p in FAB_PROFILES.values() if (v := vendor_of(p))})


def _is_advanced(profile: FabProfile) -> bool:
    return "_hdi" in profile.key


def _listing(profiles: list[FabProfile]) -> str:
    return ", ".join(f"{p.key} (layers {list(p.supported_layers)})" for p in profiles)


def _unknown(name: str) -> ValueError:
    from .fab_user_profiles import LOAD_ERRORS
    refused = "".join(f"; refused {e['reason']}" for e in LOAD_ERRORS)
    return ValueError(
        f"fab_profile {name!r} not known (accepted: {sorted(FAB_PROFILES)}; "
        f"or a fab's name with the board's layer count: {vendor_names()}){refused}")


def resolve_fab_profile_name(name: str | None, layers: int | None = None
                             ) -> FabProfileName:
    """Resolve ``name`` — a profile key or a vendor name — to one profile.

    ``None`` is the generic default. ``layers`` is the board's copper-layer
    count, needed only when the vendor has more than one profile. Raises
    ``ValueError`` (listing the candidates) when ``name`` is neither, or when
    no profile or several profiles of the vendor serve ``layers``.
    """
    if name is None:
        return FabProfileName(_DEFAULT_PROFILE_KEY, None)
    text = str(name).strip()
    if text in FAB_PROFILES:
        return FabProfileName(text, text, layers)
    vendor = text.lower()
    if vendor in FAB_PROFILES:
        return FabProfileName(vendor, text, layers)
    own = [p for p in FAB_PROFILES.values() if vendor_of(p) == vendor]
    if not own:
        raise _unknown(text)
    if layers is None:
        if len(own) == 1:
            return FabProfileName(own[0].key, text, None)
        msg = (f"fab_profile {text!r} names a fab with {len(own)} profiles and no "
               f"layer count to choose by: pass the board's layers or one of "
               f"{_listing(own)}")
        raise ValueError(msg)
    serves = [p for p in own if layers in p.supported_layers]
    if len(serves) > 1:
        serves = [p for p in serves if not _is_advanced(p)] or serves
    if len(serves) == 1:
        return FabProfileName(serves[0].key, text, layers)
    if not serves:
        msg = (f"fab_profile {text!r}: no {vendor} profile supports {layers} "
               f"copper layers (profiles: {_listing(own)})")
        raise ValueError(msg)
    msg = (f"fab_profile {text!r}: {len(serves)} {vendor} profiles support "
           f"{layers} copper layers; name one: {_listing(serves)}")
    raise ValueError(msg)


def board_copper_layers(pcb: Path | str) -> int | None:
    """The copper-layer count a ``.kicad_pcb`` declares, ``None`` if unreadable."""
    try:
        head = Path(pcb).read_text(errors="replace")[:20000]
    except OSError:
        return None
    return len(set(_COPPER_LAYER_RE.findall(head))) or None


def resolve_for_board(name: str | None, pcb: Path | str | None) -> FabProfileName:
    """:func:`resolve_fab_profile_name` with the layer count read from ``pcb``."""
    layers = board_copper_layers(pcb) if pcb else None
    return resolve_fab_profile_name(name, layers)


def resolved_key(name: str | None, *, layers: int | None = None,
                 pcb: Path | str | None = None) -> str | None:
    """The profile key ``name`` names (``None`` stays ``None``): the form a
    tool hands on to code that indexes :data:`FAB_PROFILES` directly."""
    if name is None:
        return None
    if layers is None and pcb:
        layers = board_copper_layers(pcb)
    return resolve_fab_profile_name(name, layers).key


def profile_for_board(name: str | None, pcb: Path | str | None) -> FabProfile | None:
    """The profile ``name`` names on the board file ``pcb``; ``None`` stays ``None``."""
    return None if name is None else resolve_for_board(name, pcb).profile
