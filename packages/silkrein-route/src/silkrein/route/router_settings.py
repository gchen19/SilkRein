"""An intent's prices and tries, handed to Freerouting, Trouting and GridLess (#143).

KRT takes its share through :mod:`.intent_krt`. The other three have no per-call options that
reach every stage: a route re-enters itself for derived rules, fanout, ``best`` and the
two-stage pipelines. So the settings travel in a context variable, are read where each router's
command line is built, and every use is logged with the value the router itself reports:

* Freerouting writes its merged settings to a file (2.6+, not through its API server);
* Trouting prints the via cost of the setup it kept;
* GridLess prints nothing, so its value is ``sent`` but not ``confirmed``.
"""
from __future__ import annotations

import contextlib
import contextvars
import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .dials import DIALS, PRICE_RANGE
from .intent import ObjectiveWeights, RoutingIntent, ignored

TARGET = "router_settings"
_PRICE = next(d for d in DIALS if d.set == "objective.vias").routers
FR_VIA_FLAG = "--router.scoring.via_costs"
#: the sweep behind the catalogue ran on 2.5.0; older jars were not tried
FR_VIA_MIN_VERSION = (2, 5)
FR_SNAPSHOT_MIN_VERSION = (2, 6)
_SNAPSHOT = "effective_settings.json"
_LAUNCHER = Path(__file__).parent / "autorouter" / "trouting_launch.py"


@dataclass(frozen=True)
class RouterSettings:
    """``via_price``: what the routers' own via cost is multiplied by."""

    via_price: float | None = None
    tries: int | None = None


_ACTIVE: contextvars.ContextVar[dict | None] = contextvars.ContextVar(
    "silkrein_router_settings", default=None)
_ARM: contextvars.ContextVar[str | None] = contextvars.ContextVar("silkrein_arm", default=None)


def compile_settings(intent: RoutingIntent) -> tuple[RouterSettings, list[dict]]:
    """``(settings, ignored)`` of the intent, whatever the router."""
    ob = intent.objective
    price, out = None, []
    if ob is not None:
        price, out = via_price(ob, TARGET)
        if ob.bends is not None:
            out.append(ignored("objective.bends", TARGET, "only KRT has a price for a corner"))
    return RouterSettings(via_price=price,
                          tries=intent.dials.tries if intent.dials else None), out


def via_price(ob: ObjectiveWeights, target: str) -> tuple[float | None, list[dict]]:
    """``(what a router's own via cost is multiplied by, ignored)``; ``None``: leave it alone."""
    if ob.length <= 0:
        return None, [ignored("objective.length", target,
                              "a via is priced against length, whose weight is zero")]
    want = ob.vias / ob.length
    if want == 1.0:
        return None, []
    price = min(max(want, PRICE_RANGE[0]), PRICE_RANGE[1])
    if price == want:
        return price, []
    return price, [ignored("objective.vias", target, f"{want:g} times the router's own price is "
                           f"outside what was tried; {price:g} is used instead")]


@contextlib.contextmanager
def settings_active(settings: RouterSettings) -> Iterator[list[dict]]:
    """Every router started inside gets ``settings``. Yields the log: one row per setting per
    router run, ``{router, arm, set, sent, native, confirmed}``."""
    log: list[dict] = []
    token = _ACTIVE.set({"settings": settings, "log": log})
    try:
        yield log
    finally:
        _ACTIVE.reset(token)


@contextlib.contextmanager
def running(arm: str) -> Iterator[None]:
    """Name the arm whose routers run inside, for the log."""
    token = _ARM.set(arm)
    try:
        yield
    finally:
        _ARM.reset(token)


def current_arm() -> str | None:
    """The innermost arm named by :func:`running`."""
    return _ARM.get()


def _log(router: str, what: str, native: str, sent: Any, **kw) -> dict:
    row = {"router": router, "arm": current_arm() or router, "set": what, "native": native,
           "sent": sent, "confirmed": None, **kw}
    _ACTIVE.get()["log"].append(row)
    return row


def _settings() -> RouterSettings:
    state = _ACTIVE.get()
    return state["settings"] if state else RouterSettings()


# --- Freerouting --------------------------------------------------------------

def freerouting_options(options: dict, version: tuple[int, ...]) -> dict:
    """``options`` with the via price added to ``extra``, so Freerouting's pass-cap memory
    tells runs with different prices apart."""
    price = _settings().via_price
    if price is None:
        return options
    sent = max(1, round(_PRICE["freerouting"].default * price))
    if version < FR_VIA_MIN_VERSION:
        _log("freerouting", "objective.vias", FR_VIA_FLAG, None,
             ignored="this Freerouting is older than 2.5")
        return options
    _log("freerouting", "objective.vias", FR_VIA_FLAG, sent)
    return {**options, "extra": [*options.get("extra", []), f"{FR_VIA_FLAG}={sent}"]}


def freerouting_snapshot_args(out_dir: Path, version: tuple[int, ...]) -> list[str]:
    """The flag that makes Freerouting write the settings it used; only when one was sent."""
    if _settings().via_price is None or version < FR_SNAPSHOT_MIN_VERSION:
        return []
    path = Path(out_dir) / _SNAPSHOT
    path.unlink(missing_ok=True)
    return [f"--router.result_json={path}"]


def freerouting_read_back(out_dir: Path) -> None:
    """Copy the via cost Freerouting reports into the last log row."""
    path = Path(out_dir) / _SNAPSHOT
    row = _last("freerouting", "objective.vias")
    if row is None or not path.is_file():
        return
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
        row["confirmed"] = json.loads(path.read_text())["settings_snapshot"]["scoring"]["via_costs"]


def _last(router: str, what: str) -> dict | None:
    state = _ACTIVE.get()
    rows = state["log"] if state else []
    return next((r for r in reversed(rows) if (r["router"], r["set"]) == (router, what)), None)


# --- Trouting and GridLess ----------------------------------------------------

def external_options(router: str, options: dict, template: Iterable[str]) -> dict:
    """``options`` with the number of tries (Trouting). ``template``: the router's command
    line, which a declared replacement may write without them."""
    tries = _settings().tries
    if tries is None or router != "trouting":
        return options
    if not any("{tries}" in token for token in template):
        _log(router, "dials.tries", "--tries", None,
             ignored="the command line declared for this Trouting has no number of tries")
        return options
    _log(router, "dials.tries", "--tries", tries)
    return {**options, "tries": tries}


def external_argv(router: str, exe: Path | None, argv: list[str], workdir: Path) -> list[str]:
    """``argv`` changed to carry the via price: Trouting through our launcher, GridLess
    through a settings file."""
    price = _settings().via_price
    if price is None or router not in ("trouting", "gridless"):
        return argv
    if router == "gridless":
        cost = round(_PRICE["gridless"].default * price, 3)
        toml = workdir / "silkrein.gridless.toml"
        toml.write_text(f"[via]\ncost = {cost:.3f}\n")
        _log(router, "objective.vias", "[via] cost", cost)
        return [*argv, "-c", str(toml)]
    if exe is None or str(exe) not in argv or not (exe.parent / "trouting" / "cli.py").is_file():
        _log(router, "objective.vias", "via cost", None,
             ignored="this Trouting is not a plain checkout, so its setups cannot be reached")
        return argv
    settings = workdir / "silkrein.trouting.json"
    settings.write_text(json.dumps({"via_price": price}))
    _log(router, "objective.vias", "via cost of every setup, times", price)
    i = argv.index(str(exe))
    return [*argv[:i], str(_LAUNCHER), str(exe), str(settings), *argv[i + 1:]]


def external_read_back(router: str, log: str) -> None:
    """The via cost of the setup Trouting kept, and how many setups it ran."""
    if router != "trouting":
        return
    if (row := _last(router, "objective.vias")) and (m := re.findall(
            r"^best: via cost ([\d.]+)", log, re.MULTILINE)):
        row["confirmed"] = f"via cost {float(m[-1]):g} won"
    ran = len(re.findall(r"^\s*setup via ", log, re.MULTILINE))
    # a setup cut because another one routed everything prints no line of its own
    ran += sum(int(n) for n in re.findall(r"\(stopped (\d+) setups", log))
    if ran and (row := _last(router, "dials.tries")):
        row["confirmed"] = ran
