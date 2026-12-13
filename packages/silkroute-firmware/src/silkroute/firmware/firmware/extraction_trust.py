"""SR-2617 — how far ``check_pinmux`` trusts a datasheet-extracted pin table.

The LLM pass (:mod:`kicad_mcp.extraction.pin_function_extractor`) was benched
against ST's ``STM32_open_pin_data`` on three datasheets
(``scripts/bench_pin_functions_2617.py``; recordings replayed by
``tests/test_pin_function_bench_2617.py``). On the UART / I2C / SPI signals
``check_pinmux`` reads:

=====================  =========  =======  ===================================
part (package)         precision  recall   false "can carry"
=====================  =========  =======  ===================================
STM32F407VET6 LQFP100  58/58      58/58    0
STM32L431CC  LQFP48    56/56      56/56    0
STM32L412T8  WLCSP36   34/40      34/34    6 — USART3 / I2C2 / SPI2, which the
                                           die's AF table prints and the
                                           36-ball package does not have
=====================  =========  =======  ===================================

Recall was 1.0 everywhere (no pin, page or AF column missed), so a pin the
table says CANNOT carry a signal is a real violation. Precision was not:
on the small package one "can carry" in seven was false, and a false "can
carry" is exactly what turns a real violation into a pass.

SR-2668 removes those six: :mod:`kicad_mcp.extraction.package_instances` drops
the functions of an instance whose core signals the package does not bond
out (L412 WLCSP36: I2C2 and SPI2 have only PB10, USART3 has no RX), and
records each drop in the table's ``dropped_instances``. Replaying the same
recordings, serial precision is 58/58, 56/56, 34/34 and recall stays 1.0
(every dropped instance is one ST's ``<IP>`` list lacks). Three parts is a
small sample, and an absent instance whose signals ARE all bonded out would
still pass the drop. Owner decision (2026-11-15, SR-2668): the pass is ON by
default, the second gate stays:

* ``datasheets=`` runs the pass and puts :data:`WARNING` in the result;
  ``allow_datasheet_extraction=False`` turns it off (the MCU is then
  ``unchecked`` with :func:`gated_reason`);
* an extracted table never yields ``ok``: a pin it says can carry the
  signal is ``undetermined`` (``unconfirmed``), until a person has read the
  JSON and set ``"reviewed": true`` in it (then pass it back as ``pin_data``).
  ``violation`` and ``undetermined`` stand as computed.
"""
from __future__ import annotations

import re

from silkroute.parts.firmware import pin_functions as PF

__all__ = ["BENCH", "WARNING", "demote_unconfirmed", "gated_reason"]

BENCH = ("bench vs ST open pin data: recall 1.0 on 3 STM32 datasheets; "
         "precision 0.85 on STM32L412 WLCSP36 (6 of 40 UART/I2C/SPI functions "
         "of peripherals that package lacks), 1.0 on all 3 once the instance drop removes "
         "instances the package does not bond out — a 3-part sample")

WARNING = (
    "DATASHEET EXTRACTION IN USE: at least one MCU's pin-function table was "
    "read from its datasheet by an LLM. " + BENCH + ". Its 'cannot carry' "
    "verdicts are reported as violations; its 'can carry' verdicts are NOT "
    "trusted and are reported undetermined until a person reviews the JSON "
    "and sets \"reviewed\": true in it.")


def gated_reason(ref: str) -> str:
    return (f"datasheet extraction was turned off with "
            f"allow_datasheet_extraction=False ({BENCH}); leave it on to run it "
            f"for {ref} — its 'ok' verdicts stay undetermined until the JSON is "
            f"reviewed")


def demote_unconfirmed(rows: list[dict], table: PF.PinFunctionTable) -> int:
    """Turn every table-derived ``ok`` into ``undetermined`` when the table is
    an unreviewed extraction. A ``GPIO`` requirement (chip select) never
    consulted the table and is left alone. Returns how many were demoted."""
    if table.confirmed:
        return 0
    ambiguous = {f.get("kind"): f for f in table.count_findings
                 if f.get("verdict") == "ambiguous"}
    n = 0
    for r in rows:
        if r["status"] != "ok" or r.get("required") == "GPIO":
            continue
        said = r.pop("resolved", None) or ", ".join(r.get("candidates") or []) \
            or r.get("required")
        r.update(status="undetermined", kind="unconfirmed", reason=(
            f"the datasheet extraction says this pin can carry {said}, but an "
            f"unreviewed extraction's 'can carry' is not trusted ({BENCH})"
            + _ambiguity(str(said), ambiguous)))
        n += 1
    return n


def _ambiguity(said: str, ambiguous: dict[str, dict]) -> str:
    """SR-2685: the device-feature count of a kind this row resolved to is
    below the number of its fully-bonded instances, so one of them is absent
    and the table does not say which — named here, never resolved."""
    from silkroute.parts.extraction.package_instances import instance_of
    kinds = {h[0] for tok in re.split(r"[\s,/]+", said) if (h := instance_of(tok))}
    hits = [ambiguous[k]["reason"] for k in sorted(kinds) if k in ambiguous]
    return "".join(f"; {r} [feature counts]" for r in hits)
