"""What ``build_project`` says it checked, beside what it drew.

Five report-only keys on the build result. None of them changes a file, and none can
refuse a build (an open supply pin is refused before it, :mod:`.supply_pin_gate`):

* ``scans_unchecked`` — the sheets an emit-block scan could not read
  (:mod:`.unread_sheets`), on every build that wrote a schematic; ``[]`` when every
  sheet was read.
* ``selection_unmeasured`` — how often the lever selection asked for one of the counts
  in ``run_stats.UNMEASURED``, got none and took the sheet for clean; absent when each
  of those counts ran.
* ``schematic_erc`` — KiCad's ERC of the delivered root sheet, read after the last step
  that writes one (:func:`schematic_erc`); absent on a ``schematic=False`` build.
* ``spec_check`` — the errors and warnings of the read-only spec check
  (:mod:`.spec_check`, #366) on the spec as it was given. The motif forecast, its
  slowest part, is left out; it reports ``info`` findings only. A ``schematic=False``
  build leaves out the rules about the sheets too. ``pins_not_in_spec`` in it lists the
  pins the sheet marks no-connect although the spec does not mention them (#854). A spec that
  leaves parts or pins open on purpose also has its ``verdict`` and ``waivers`` here (#1301).
* ``pwr_flags`` — every net that got a PWR_FLAG, which keeps ERC from asking what feeds it
  (:mod:`.flagged_nets`, #854); absent on a ``schematic=False`` build.
"""
from __future__ import annotations

import copy
import tempfile
import warnings
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

from silkrein.authoring.authoring.unread_sheets import unread_warnings

#: The warning rules of ``spec_check`` that also go into ``result["warnings"]`` (every
#: ``error`` finding does): each names a pin or a part that is wrong as written. The build
#: warns about the keys nothing reads by itself (``ignored_key_warnings``).
LOUD_RULES = frozenset({"parts.polarity_suspect", "parts.pinout_mismatch",
                        "parts.symbol_wrong_polarity", "parts.symbol_wrong_pins",
                        "parts.chip_as_connector", "structure.supply_pin_doubtful",
                        "structure.pin_not_in_spec", "netplan.rail_spelled_twice"})


def with_unread_sheets(result: dict, unread: list[dict]) -> dict:
    """``result`` with ``scans_unchecked`` and one warning per unread sheet."""
    result["scans_unchecked"] = [dict(r) for r in unread]
    result.setdefault("warnings", []).extend(unread_warnings(unread))
    return result


# --- KiCad's ERC of the delivered sheet --------------------------------------------

def _not_checked(reason: str, *, unexpected: bool = False) -> dict:
    """``board_load``'s shape (SR-3512): a missing kicad-cli is a plain "not checked", a
    kicad-cli that is there and gave no answer is ``unexpected`` and warned."""
    return {"checked": False, "reason": reason, **({"unexpected": True} if unexpected else {})}


#: KiCad's checks for units of a package that are on no sheet.
_UNIT_CHECKS = frozenset({"missing_unit", "missing_power_pin", "missing_input_pin",
                          "missing_bidi_pin"})


def _erc_counts(report: dict) -> dict:
    rows = [v for sheet in report["sheets"] for v in sheet.get("violations") or ()
            if not v.get("excluded")]
    sev = Counter(v.get("severity") for v in rows)
    units = sorted({v.get("description") or "" for v in rows if v.get("type") in _UNIT_CHECKS})
    return {**({"missing_units": units} if units else {}),
            "checked": True, "errors": sev["error"], "warnings": sev["warning"],
            "by_type": dict(sorted(Counter(v.get("type") for v in rows).items())),
            "errors_by_type": dict(sorted(Counter(
                v.get("type") for v in rows if v.get("severity") == "error").items()))}


def schematic_erc(root_sch: Path | str) -> dict:
    """``kicad-cli sch erc`` on the emitted root sheet (KiCad follows its sub-sheets):
    ``{checked, errors, warnings, by_type, errors_by_type}``, with ``missing_units``, KiCad's
    own words on units that are on no sheet, when there are any; or ``{checked: False,
    reason}`` when KiCad gave no report. Never raises."""
    report, failed = _erc_report(root_sch)
    if failed:
        return failed
    try:
        return _erc_counts(report)
    except Exception as exc:
        return _not_checked(f"kicad-cli's ERC report could not be read "
                            f"({type(exc).__name__}: {exc})", unexpected=True)


def erc_error_rows(root_sch: Path | str) -> list[dict]:
    """The errors :func:`schematic_erc` counts, as KiCad reports them; none without a report."""
    report, _failed = _erc_report(root_sch)
    return [v for sheet in (report or {}).get("sheets") or () for v in sheet.get("violations") or ()
            if v.get("severity") == "error" and not v.get("excluded")]


def _erc_report(root_sch: Path | str) -> tuple[dict | None, dict | None]:
    """``(KiCad's report, None)`` or ``(None, why there is none)``. The report goes to a scratch
    directory, and the ``.kicad_prl`` kicad-cli leaves beside a sheet it opens is removed."""
    from silkrein.core.cli import KiCadCli
    from silkrein.core.drc import UnreadableProjectError
    sch = Path(root_sch)
    prl = sch.with_suffix(".kicad_prl")
    had_prl = prl.exists()
    try:
        cli = KiCadCli()
        with tempfile.TemporaryDirectory(prefix="kicad_mcp_build_erc_") as td:
            res = cli.erc(sch, report_path=Path(td) / "erc.json")
    except FileNotFoundError as exc:
        return None, _not_checked(f"kicad-cli not found ({exc})")
    except UnreadableProjectError as exc:       # #1061: damaged since the build wrote it
        return None, _not_checked(str(exc), unexpected=True)
    except Exception as exc:
        return None, _not_checked(f"kicad-cli sch erc failed ({type(exc).__name__}: {exc})",
                                  unexpected=True)
    finally:
        if not had_prl:
            prl.unlink(missing_ok=True)
    if not isinstance(res.report, dict) or not isinstance(res.report.get("sheets"), list):
        said = " ".join(f"{res.stdout or ''} {res.stderr or ''}".split())[-300:]
        return None, _not_checked(f"kicad-cli sch erc exited {res.returncode} without a report: "
                                  f"{said or '(no output)'}", unexpected=True)
    return res.report, None


def erc_warnings(report: dict) -> list[str]:
    """One line naming the error types, or why a kicad-cli that ran gave no verdict."""
    if not report.get("checked"):
        return ([f"schematic ERC NOT checked: {report['reason']}"]
                if report.get("unexpected") else [])
    if not report["errors"]:
        return []
    kinds = ", ".join(f"{t} x{n}" for t, n in report["errors_by_type"].items())
    line = (f"schematic ERC: KiCad reports {report['errors']} error(s) on the emitted "
            f"schematic: {kinds}. Run kicad-cli sch erc on the sheet "
            "(files['sch'] in the result) to see where.")
    return [line]


# --- the spec check -----------------------------------------------------------------

def spec_check_report(spec, extra_lib_symbols: dict | None = None, *,
                      schematic: bool = True) -> dict:
    """:func:`~.spec_check.check_spec` as the build reports it: ``{checked, counts,
    findings}`` with the ``info`` findings counted and left out, or ``{checked: False,
    reason}``. ``schematic=False``: without the rules about the drawing. Never raises."""
    if not isinstance(spec, dict):
        return _not_checked(f"the spec is a {type(spec).__name__}, not a dict: its keys "
                            "were gone before the build saw it")
    from silkrein.authoring.authoring.spec_check import check_spec
    try:
        with warnings.catch_warnings():       # the build's own parse has warned already
            warnings.simplefilter("ignore")
            got = check_spec(spec, extra_lib_symbols=extra_lib_symbols, forecast=False,
                             schematic=schematic)
        waived = {k: got[k] for k in ("verdict", "waivers")} if got["waivers"] else {}
        return {"checked": True, **waived, "counts": got["counts"],
                "findings": [f for f in got["findings"] if f["severity"] != "info"],
                "pins_not_in_spec": got.get("pins_not_in_spec") or {}}
    except Exception as exc:
        return _not_checked(f"spec NOT checked: check_spec failed ({type(exc).__name__}: {exc})",
                            unexpected=True)


def spec_check_warnings(report: dict, said: Iterable[str] = ()) -> list[str]:
    """The findings loud enough for ``result["warnings"]``. ``said`` are the warnings the
    result has already: a chip that one of them says has no supply at all
    (:mod:`.open_supplies`) is not told again pin by pin."""
    told = {w.partition(" has no supply:")[0] for w in said if " has no supply:" in w}
    if not report.get("checked"):
        return [report["reason"]] if report.get("unexpected") else []
    return [f"spec {f['severity']} ({f['rule']}): {f['message']}" for f in report["findings"]
            if (f["severity"] == "error" or f["rule"] in LOUD_RULES)
            and not (f["rule"] == "structure.supply_pin_unwired" and told.issuperset(f["refs"]))]


# --- the build ----------------------------------------------------------------------

class BuildChecks:
    """The checks around one build. Made before the build, so the spec is judged as it was
    given; asked for its keys after the build's last write, so nothing here can reach
    a file."""

    def __init__(self, spec, extra_lib_symbols: dict | None) -> None:
        self._spec = copy.deepcopy(spec) if isinstance(spec, dict) else spec
        self._extra = extra_lib_symbols

    def _pwr_flags(self, root_sch) -> list[dict] | dict:
        from silkrein.authoring.authoring.flagged_nets import pwr_flags_report
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                return pwr_flags_report(root_sch, self._spec, self._extra)
        except Exception as exc:                # a report; the build stands
            return _not_checked(f"{type(exc).__name__}: {exc}", unexpected=True)

    def add(self, result: dict, unmeasured: dict) -> dict:
        """``result`` with ``selection_unmeasured``, ``schematic_erc`` and ``spec_check``."""
        if not isinstance(result, dict):
            return result
        said: list[str] = []
        if unmeasured:
            result["selection_unmeasured"] = dict(unmeasured)
            what = ", ".join(f"{k} x{n}" for k, n in unmeasured.items())
            said.append(f"schematic selection: {what} could not be measured and counted as "
                        "clean, so the drawing was picked without looking at them.")
        root_sch = (result.get("files") or {}).get("sch")
        if root_sch:
            result["schematic_erc"] = schematic_erc(root_sch)
            said += erc_warnings(result["schematic_erc"])
            result["pwr_flags"] = self._pwr_flags(root_sch)
        result["spec_check"] = spec_check_report(self._spec, self._extra,
                                                 schematic=bool(root_sch))
        said += [w for w in spec_check_warnings(result["spec_check"],
                                                result.get("warnings") or ())
                 if "(structure.node_without_pad)" not in w        # the board writer warned
                 and (root_sch or "(structure.no_connect_pin)" not in w)]  # so did #620
        if said:
            result["warnings"] = [*(result.get("warnings") or []), *said]
        return result
