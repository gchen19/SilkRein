"""SR-3305, SR-3497 — the distributed elements' lines and coupled sections under a
declared solder mask.

``synthesize_distributed_element`` sizes every single microstrip line (feeds,
through lines, transformer sections, stubs) with one width solve and one
effective permittivity. When the request's stackup declares a solder mask
(``mask_thickness_mm`` + ``mask_epsilon_r``) both are the MASKED line's: the
width that gives the target impedance under the coat
(:func:`silkroute.core.analysis.line_models.microstrip_mask_ratio` on the
Hammerstad-Jensen figure, what ``impedance_solve: "width"`` targets since
SR-3120) and the permittivity the coat leaves the line with
(``microstrip_mask_eps_eff``), which sets every length. The emitted board
declares the same mask in its ``(stackup)``, so the openEMS export draws it
(:mod:`silkroute.em.openems.mask_coat`).

A mask outside the mask model's validated range is not solved for: the lines
stay bare copper and the result says why (``mask_status``), as every board
reader does.

A bandpass's coupled sections are solved under the same mask (SR-3497): the
width and gap that give Z0e / Z0o on the MASKED mode impedances
(``line_models.solve_microstrip_pair(mask=)``), the length on the masked mode
permittivities, the open end's ΔL on the masked strip, and so the verification
cascade on the masked figures (``coupled_sections_basis: "masked"``). No masked
bandpass is field-solved, and the dispersion law the cascade reports with is
the bare line's (``coupled_line_dispersion``: a mask is not modelled there);
the result says both. Under a mask outside the model's range the sections are
bare copper like the lines, and each is re-read as far as the model goes
(``z0e_masked_ohm`` / ``z0o_masked_ohm``, else ``mask_status``).
"""
from __future__ import annotations

from dataclasses import replace

from silkroute.core.analysis import line_models
from silkroute.core.analysis.mask_declared import (
    mask_of,
    stackup_mask_layers,
    stackup_mask_lines,
)
from silkroute.core.analysis.tline import (
    SolderMask,
    microstrip_eps_eff,
    microstrip_z0,
    solve_width_for_z0,
)
from silkroute.core.authoring.mask_default import MaskChoice, choose_mask, is_explicit_bare

BASIS_MASKED = "masked"
BASIS_BARE = "bare_copper"
_HALF = "a declared mask needs mask_thickness_mm > 0 and mask_epsilon_r >= 1"
_BOTH = ("the stackup states solder_mask: False and a mask_epsilon_r: declare "
         "the mask or bare copper, not both")


def choice_for(req: dict) -> MaskChoice:
    """The mask a request is solved under and where it came from (SR-3500):

    * ``stackup.solder_mask: False`` (or ``"none"``) — bare copper, stated;
    * ``stackup.mask_thickness_mm`` + ``mask_epsilon_r`` — the caller's mask;
    * else the published coat of the request's ``fab_profile``, when it names
      one and that fab publishes a coat. A ``mask_thickness_mm`` given alone
      replaces the published thickness and keeps the published dielectric
      constant, as a board spec does (SR-3120);
    * else bare copper, with the warning every result then carries.
    """
    su = req.get("stackup") or {}
    profile = req.get("fab_profile")
    tm, em = su.get("mask_thickness_mm"), su.get("mask_epsilon_r")
    over = su.get("mask_over_laminate_mm")
    if is_explicit_bare(su.get("solder_mask")):
        if em is not None:
            raise ValueError(_BOTH)
        return choose_mask(False, profile)
    if su.get("solder_mask") is not None:
        return choose_mask(su["solder_mask"], profile)
    if tm is not None and em is not None:
        if float(tm) <= 0 or float(em) < 1.0:
            raise ValueError(_HALF)
        mask = {"thickness_mm": float(tm), "epsilon_r": float(em)}
        if over is not None:
            mask["over_laminate_mm"] = float(over)
        return choose_mask(mask, profile)
    found = choose_mask(None, profile)
    if tm is None:
        return found
    if float(tm) <= 0:
        raise ValueError(_HALF)
    if found.mask is None:
        return replace(found, reason=(
            "the stackup gives mask_thickness_mm and no mask_epsilon_r, and "
            + (found.reason or "").replace("none was declared and ", "")))
    return replace(found, published={**(found.published or {}), "thickness_from": "request"},
                   mask=SolderMask(float(tm), found.mask.eps_r,
                                   float(over) if over is not None else None))


def resolve(su: dict) -> dict:
    """Settle what the single lines of ``su`` are solved on. Adds nothing to a
    stackup that declares no mask; with one, ``impedance_basis`` and — when
    the mask is outside the model's range — ``mask_status`` / ``mask_reason``."""
    mask = mask_of(su.get("solder_mask"))
    if mask is None:
        return su
    bad = line_models.mask_out_of_range(su["copper_mm"], mask.thickness_mm,
                                        mask.eps_r, mask.base_mm)
    if bad:
        su.update(impedance_basis=BASIS_BARE, mask_reason="; ".join(bad),
                  mask_status=line_models.OutsideModelRange.status)
    else:
        su["impedance_basis"] = BASIS_MASKED
    return su


def pair_mask(su: dict) -> dict | None:
    """The mask a coupled section of ``su`` is solved under (SR-3497), as
    ``line_models.solve_microstrip_pair`` takes it; ``None`` on bare copper
    and under a mask outside the model's range."""
    return su["solder_mask"] if su.get("impedance_basis") == BASIS_MASKED else None


def section_reading(sol: dict, su: dict) -> dict:
    """What a solved coupled section reads under the declared mask:
    ``z0e_masked_ohm`` / ``z0o_masked_ohm``. Solved under it (SR-3497) they are
    the section's own ``achieved_*`` figures; under a mask outside the model's
    range the section is bare copper and this is the SR-3150 re-read (``None``
    with ``mask_status`` where the model cannot say). ``{}`` with no mask."""
    mask = su.get("solder_mask")
    if not mask:
        return {}
    if pair_mask(su) is not None:
        return {"z0e_masked_ohm": sol["achieved_z0e_ohm"],
                "z0o_masked_ohm": sol["achieved_z0o_ohm"]}
    return line_models.microstrip_pair_masked_modes(
        sol["width_mm"], sol["gap_mm"], su["height_mm"], su["copper_mm"],
        su["eps_r"], mask)


def sections_basis(su: dict) -> str:
    """How a bandpass's own warning names the copper its sections are solved
    on."""
    return ("under the declared solder mask" if pair_mask(su) is not None
            else "bare copper")


def _mask_args(su: dict) -> tuple | None:
    if su.get("impedance_basis") != BASIS_MASKED:
        return None
    mask = mask_of(su["solder_mask"])
    return (su["height_mm"], su["copper_mm"], su["eps_r"], mask.thickness_mm,
            mask.eps_r, mask.over_laminate_mm)


def z0(width_mm: float, su: dict) -> float:
    """The line's impedance at ``width_mm``: masked where ``su`` says so."""
    bare = microstrip_z0(width_mm, su["height_mm"], su["copper_mm"], su["eps_r"])
    args = _mask_args(su)
    return bare if args is None else bare * line_models.microstrip_mask_ratio(width_mm, *args)


def solve_width(z0_ohm: float, su: dict, lo: float, hi: float) -> float:
    """The width that gives ``z0_ohm`` on the line's own figure."""
    if _mask_args(su) is None:
        return solve_width_for_z0(z0_ohm, su["height_mm"], su["copper_mm"], su["eps_r"])
    return line_models.solve_monotone(lambda w: z0(w, su), z0_ohm, lo, hi)


def eps_eff(width_mm: float, su: dict) -> float:
    """The line's effective permittivity: under the mask where ``su`` says so,
    else Hammerstad-Jensen's with the copper's thickness (SR-3160)."""
    args = _mask_args(su)
    if args is None:
        return microstrip_eps_eff(width_mm, su["height_mm"], su["eps_r"], su["copper_mm"])
    return line_models.microstrip_mask_eps_eff(width_mm, *args)


def label(result: dict, su: dict, kind: str, choice: MaskChoice | None = None) -> None:
    """Name the basis of ``result`` and what a declared mask did and did not
    reach; with ``choice`` (SR-3500), where the mask came from and — on copper
    left bare by default — the warning."""
    result["impedance_basis"] = su.get("impedance_basis", BASIS_BARE)
    if choice is not None:
        choice.label(result)
    if not su.get("solder_mask"):
        return
    result["solder_mask"] = su["solder_mask"]
    coupled = kind == "edge_coupled_bandpass"
    if result["impedance_basis"] == BASIS_MASKED:
        result["solved_for"] = BASIS_MASKED
        result["mask_model"] = line_models.MASK_MODEL
        if coupled:
            result["coupled_sections_basis"] = BASIS_MASKED
            result["coupled_line_model"] = line_models.microstrip_pair_model_block(
                su["solder_mask"])
            result["warnings"].append(
                "each coupled section's width, gap and length are solved under "
                "the declared solder mask (the masked Z0e / Z0o and "
                "mode permittivities, and the verification cascade runs on "
                "them); no masked bandpass is field-solved, and the dispersion "
                "law in verification is fitted to a line without a mask")
        return
    result["mask_status"], result["mask_reason"] = su["mask_status"], su["mask_reason"]
    result["warnings"].append(
        "the stackup declares a solder mask outside the mask model's validated "
        f"range ({su['mask_reason']}), so nothing is solved under it: every "
        "width, gap and length is bare copper, and the built lines read lower "
        "than their targets under the coat"
        + ("; z0e_masked_ohm / z0o_masked_ohm on each coupled section are "
           "what it reads there" if coupled else ""))


def stackup_text(su: dict) -> tuple[list[str], list[str], list[str]]:
    """``(layer-table rows, the F.Mask stackup entry, the B.Mask one)`` for the
    emitted board; three empty lists when no mask is declared."""
    mask = mask_of(su.get("solder_mask"))
    front, back = stackup_mask_lines(mask)
    return stackup_mask_layers(mask), front, back
