"""The router dials an agent may turn: one table (#143).

Everything that describes a dial comes from :data:`DIALS`: what ``router_backends`` lists,
which values an intent may give, which router honours it, and which failure cause
(:data:`CAUSES`) it treats. Two kinds of dial share the table:

* a **price** is relative, and lives in the intent's ``objective`` (``1.0`` is each router's
  own default). The routers count vias in different units, so the table gives the native
  default the weight multiplies.
* a **run setting** lives in the intent's ``dials`` block: engine, time, tries, pours, fanout.

``effect`` is what was measured, on which boards. Choosing the engine moves the result far
more than any price: on six boards the engines differed by up to 88 open or wrong items on the
same board, and in 254 trials with something to win a price or search setting was as often
worse as better. Settings that did nothing or did harm are left out on purpose
(``design/router_gap_review_2026-12-22.md``, section 4).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

#: Why a net is open or an error is there. ``explain_route`` gives one of these per row.
CAUSES: dict[str, str] = {
    "rule_gap": "the copper keeps every rule the router was given; it was not given this one",
    "router_defect": "the router, or the step that feeds it, broke a rule the board states",
    "pour_gap": "a pad or via that a pour should connect is cut off from the pour",
    "time": "the router was stopped before it finished",
    "unfinished": "the net closes on the finished board as it stands",
    "order": "copper of other nets is in the way, and they can move",
    "full_channel": "it closes only by opening another net",
    "plane_layer": "it closes only with a track on a plane layer",
    "walled_pad": "KRT finds no way out of the pad, even with no other net routed",
    "covered_pad": "the pad's own footprint draws copper of no net over its middle, across to "
                   "another net's pad, and declares no net tie",
    "unknown": "the evidence does not decide it",
}


@dataclass(frozen=True)
class Honour:
    """How one router takes a dial."""

    native: str
    default: Any = None
    unit: str = ""
    effect: str = ""


@dataclass(frozen=True)
class Dial:
    """One dial. ``set`` is where it goes in the intent."""

    set: str
    values: Any
    default: Any
    what: str
    treats: tuple[str, ...] = ()
    effect: str = ""
    #: router name (as ``engine=`` spells it) -> how; a router not listed ignores the dial
    routers: dict[str, Honour] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return self.set.rsplit(".", 1)[-1]


ROUTERS = ("freerouting", "krt", "trouting", "gridless", "topola")
#: ``router_backends`` rows are named after the backend; ``engine=`` says ``krt``.
ENGINE_OF_BACKEND = {"kicad-routing-tools": "krt"}
#: Prices outside this range are clamped: nothing beyond it was ever measured.
PRICE_RANGE = (0.05, 20.0)
TIMEOUT_RANGE_S = (30.0, 14400.0)
TRIES_RANGE = (1, 10)
FANOUTS = ("bga", "perimeter", "all")


def _all(native: str, **kw) -> dict[str, Honour]:
    return {r: Honour(native, **kw) for r in ROUTERS}


DIALS: tuple[Dial, ...] = (
    Dial("dials.engine", "a router, a two-stage pipeline, or \"best\"", None,
         "which router, or pipeline of two routers, does the work",
         treats=("router_defect", "unfinished", "order", "full_channel", "walled_pad", "unknown"),
         effect="the largest of all: clean boards of 15 with 4 layers were Trouting 7, "
                "Freerouting 2, KRT 2, any of them 9; of 50 with 2 layers KRT 38, Trouting 45, "
                "either 46",
         routers=_all("engine=")),
    Dial("dials.best_arms", "a list of engines", None,
         "the routers engine \"best\" runs and picks from",
         treats=("router_defect", "order"),
         effect="no router wins every board; each arm costs its own time",
         routers=_all("best_arms=")),
    Dial("dials.timeout_s", list(TIMEOUT_RANGE_S), 600.0,
         "seconds each router gets",
         treats=("time",),
         effect="decides whether a dense board comes back at all: a 100-ball board gave none "
                "at 240 s and one at 900 s",
         routers={"freerouting": Honour("--router.job_timeout", unit="s"),
                  "krt": Honour("stop file, then kill", unit="s"),
                  "trouting": Honour("--max-minutes", unit="whole minutes, 180 s held back"),
                  "gridless": Honour("kill", unit="s"), "topola": Honour("kill", unit="s")}),
    Dial("dials.tries", list(TRIES_RANGE), None,
         "how many setups a router that tries several may run; the best is kept",
         treats=("order", "full_channel", "unknown"),
         effect="a try beyond the fourth starts when one ends, so raise timeout_s with it: 8 "
                "tries in 1200 s closed a board that 4 in 600 s left 2 connections short on. "
                "More time alone (4 tries) closed another board's last one in 2 routes of 3",
         routers={"trouting": Honour("--tries", default=4)}),
    Dial("dials.allow_plane_layer_routing", [True, False], False,
         "let signal tracks use the plane layers",
         treats=("plane_layer", "full_channel"),
         effect="cuts the planes: keeping signals off them took Trouting from 413 plane-layer "
                "tracks to 7 on one board",
         routers={"freerouting": Honour("DSN layer rule"), "krt": Honour("--layer-costs"),
                  "trouting": Honour("--plane-layers")}),
    Dial("dials.confirm_pour", [True, False, "a track width in mm"], False,
         "lay a thin track through each net a pour serves, so a cut pour still connects",
         treats=("pour_gap",),
         effect="open pour connections before and after on six boards: 17 to 0, 11 to 8, "
                "10 to 10, 22 to 22, 31 to 27, 109 to 98",
         routers=_all("a KRT step after the route")),
    Dial("dials.pad_spokes", [True, False], False,
         "after the route, give each pad with too few spokes to its pour a short track into it; "
         "KiCad checks every one. With engine \"best\" only the board it picked gets the step. "
         "Without the dial, a KRT finish refused for starved pads alone still gets it",
         treats=("pour_gap",),
         effect="starved pads of the route before and after on nine boards: 1 to 0, 2 to 0, "
                "2 to 0, 2 to 1, 9 to 1, 3 to 2, 4 to 3, 1 to 1, 3 to 3; 5 to 25 s each",
         routers=_all("a step after the route")),
    Dial("dials.hole_clearance_rule", [True, False], True,
         "hold the board's own hole clearance between a via and a track in every KRT run, "
         "Freerouting's KRT finish too. Off: KRT may close a net with a hole too close to a "
         "track, which KiCad's DRC reports as hole_clearance",
         effect="three of 76 boards change: hole errors 96 to 0, 163 to 0 and 4 to 0, and two "
                "nets more stay open on the first two",
         routers={"krt": Honour("a .kicad_dru rule, for the run only", default=True)}),
    Dial("dials.fanout", list(FANOUTS), None,
         "escape the grid-array or fine-pitch parts first, then route",
         treats=("walled_pad",),
         effect="depends on the router: on one 100-ball board Freerouting went from 5 open to 3 "
                "and KRT from 3 to 5",
         routers=_all("a KRT step before the route")),
    Dial("dials.via_in_pad", [True, False], False,
         "consent to vias in pads for the fanout step; the fab must fill and cap them",
         treats=("walled_pad",),
         routers=_all("a KRT step before the route")),
    Dial("objective.vias", list(PRICE_RANGE), 1.0,
         "price of a via against track length; above 1: fewer vias, longer tracks. "
         "A matter of taste, not a repair",
         effect="see each router; it did not make boards cleaner on average",
         routers={
             "krt": Honour("--via-cost", 75, "0.1 mm of track",
                           "x4: -18 % vias, +9 % length; x0.27: +57 % vias and one board wrecked "
                           "(6 boards)"),
             "freerouting": Honour("--router.scoring.via_costs", 50, "router units",
                                   "x5: -27 % vias, but only 3 of 6 boards left the noise band "
                                   "(2.5.0)"),
             "trouting": Honour("via cost of every setup it tries", "8, 11, 6, 10",
                                "0.05 mm of track",
                                "x5 with a single setup: -23 % vias, +2 % length on 11 boards, "
                                "none cleaner or dirtier"),
             "gridless": Honour("[via] cost", 12.0, "mm of track",
                                "x0.08: +37 % vias; x1.7: within noise (6 boards)")}),
    Dial("objective.bends", [0.0, 100.0], None,
         "price of a corner against track length; leave it out to keep the router's own",
         effect="next to none: KRT plans most nets together first and that plan does not "
                "weigh it; with a net_order the plan is off and it counts",
         routers={"krt": Honour("--turn-cost", 1000, "KRT cost units")}),
    Dial("net_classes[].clearance_mm", "mm, at least the board minimum", None,
         "clearance of a class of nets",
         treats=("rule_gap",),
         effect="raising it to the mask opening made 3 of 50 boards clean on KRT and Trouting; "
                "+20 % everywhere took a clean KRT board to 36 errors and opens",
         routers=_all(".kicad_pro net class")),
    Dial("net_classes[].via_diameter_mm", "mm, with via_drill_mm", None,
         "via of a class of nets; a smaller one fits through a tighter gap",
         treats=("walled_pad", "full_channel"),
         effect="the smallest legal via took one 4-layer board from 40 to 21 on KRT and another "
                "from 53 to 102 on Freerouting",
         routers=_all(".kicad_pro net class")),
    Dial("net_classes[].priority", "a whole number, higher first", 0,
         "route these nets earlier",
         treats=("order",), effect="moves copper; not shown to make boards cleaner, "
                                   "and KRT's joint plan is off for the run",
         routers={"krt": Honour("--ordering original")}),
    Dial("net_order", "a list of nets", None,
         "route these nets first, in this order",
         treats=("order",), effect="moves copper; not shown to make boards cleaner, "
                                   "and KRT's joint plan is off for the run",
         routers={"krt": Honour("--ordering original")}),
    Dial("corridors", "polygons owned by nets, with a cost", None,
         "make a strip dearer for every other net",
         treats=("order", "full_channel"),
         effect="respected on 4 of 4 boards; not shown to make boards cleaner",
         routers={"krt": Honour("--soft-costs")}),
    Dial("keepouts", "polygons; hard, or soft with a cost", None,
         "keep tracks and vias out of an area",
         treats=("rule_gap",),
         effect="two strips along the board edge took one board from 27 edge errors to none "
                "on Freerouting (2 of 2 runs)",
         routers={"freerouting": Honour("DSN keepout (hard, every net; not its KRT finish)"),
                  "krt": Honour("--soft-costs (soft only)")}),
)


def default_of(name: str) -> Any:
    """The default of the dial ``name``."""
    return next(d.default for d in DIALS if d.name == name)


def how(dial: Dial, engine: str) -> Honour | None:
    """How ``engine`` takes ``dial``; ``None`` when it does not. A router declared in
    ``$SILKREIN_ROUTERS`` takes the run settings that are applied around every router; whether
    it reads net classes is not known."""
    if engine in ROUTERS or engine == "krt_guarded":
        return dial.routers.get("krt" if engine == "krt_guarded" else engine)
    around = dial.set.startswith("dials.") and set(ROUTERS) <= set(dial.routers)
    return dial.routers["gridless"] if around else None


def catalogue_for(engine: str) -> list[dict]:
    """The dials router ``engine`` honours, with its own unit, default and effect."""
    rows = []
    for d in DIALS:
        if (h := how(d, engine)) is None:
            continue
        row = {"set": d.set, "values": d.values, "default": d.default, "what": d.what,
               "treats": list(d.treats), "effect": h.effect or d.effect,
               "native": {k: v for k, v in asdict(h).items()
                          if v not in (None, "") and k != "effect"}}
        rows.append({k: v for k, v in row.items() if v not in (None, "", [])})
    return rows


def treating(cause: str, engine: str | None = None) -> list[Dial]:
    """The dials that treat ``cause``, in table order; with ``engine``, those it honours."""
    from .autorouter.external_arm import registered_engines
    single = engine in (*ROUTERS, "krt_guarded") or engine in registered_engines()
    return [d for d in DIALS if cause in d.treats and (not single or how(d, engine))]


# --- the intent's ``dials`` block ---------------------------------------------

@dataclass(frozen=True)
class RunDials:
    """The run settings of an intent; ``None`` leaves the tool's own argument alone."""

    engine: str | None = None
    best_arms: tuple[str, ...] | None = None
    timeout_s: float | None = None
    tries: int | None = None
    allow_plane_layer_routing: bool | None = None
    confirm_pour: bool | float | None = None
    pad_spokes: bool | None = None
    hole_clearance_rule: bool | None = None
    fanout: str | None = None
    via_in_pad: bool | None = None

    def given(self) -> dict[str, Any]:
        """Only what the intent set."""
        return {k: v for k, v in asdict(self).items() if v is not None}

    def route_kwargs(self) -> dict[str, Any]:
        """The ``autoroute`` arguments these settings stand for. ``pad_spokes`` has none: it is
        a step of ``route_with_intent``; nor has ``hole_clearance_rule``, which
        :func:`.autorouter.krt_hole_rule.asked` carries to the KRT runs."""
        kw: dict[str, Any] = {k: v for k, v in (
            ("timeout_s", self.timeout_s),
            ("allow_plane_layer_routing", self.allow_plane_layer_routing),
            ("fanout", self.fanout)) if v is not None}
        if self.confirm_pour is not None:
            kw["confirm_pour"] = bool(self.confirm_pour)
            if not isinstance(self.confirm_pour, bool):
                kw["confirm_width_mm"] = self.confirm_pour
        if self.via_in_pad is not None:
            kw["fanout_options"] = {"allow_via_in_pad": self.via_in_pad}
        return kw


RUN_DIALS = tuple(RunDials.__dataclass_fields__)


def _in_range(errs, key: str, value: float | None, span: tuple[float, float]) -> float | None:
    if value is not None and not span[0] <= value <= span[1]:
        errs.add(f"dials.{key}", "out_of_range", f"expected {span[0]:g} to {span[1]:g}")
        return None
    return value


def _choice(errs, path: str, value: Any, allowed: tuple[str, ...]) -> Any:
    if value is not None and value not in allowed:
        errs.add(path, "not_a_choice", f"expected one of {sorted(allowed)}")
        return None
    return value


def _flag(errs, obj: dict, key: str) -> bool | None:
    return None if obj.get(key) is None else errs.boolean(obj, key, "dials")


def _best_arms(errs, obj: dict, engines: tuple[str, ...]) -> tuple[str, ...] | None:
    arms = errs.strings(obj, "best_arms", "dials")
    for i, a in enumerate(arms):
        _choice(errs, f"dials.best_arms[{i}]", a, tuple(e for e in engines if e != "best"))
    return arms or None


def parse_dials(errs, obj: Any) -> RunDials | None:
    """Validate the ``dials`` block; problems go to ``errs`` (:class:`.intent._Errors`)."""
    if obj is None or not errs.keys(obj, set(RUN_DIALS), "dials"):
        return None
    from .autorouter.engines import known_engines
    engines = known_engines()
    tries = _in_range(errs, "tries", errs.number(obj, "tries", "dials"), TRIES_RANGE)
    if tries is not None and tries != int(tries):
        errs.add("dials.tries", "not_an_int", "expected a whole number")
    pour = obj.get("confirm_pour")
    if pour is not None and not isinstance(pour, bool):
        pour = errs.number(obj, "confirm_pour", "dials")
    dials = RunDials(
        engine=_choice(errs, "dials.engine", errs.string(obj, "engine", "dials", required=False),
                       engines),
        best_arms=_best_arms(errs, obj, engines),
        timeout_s=_in_range(errs, "timeout_s", errs.number(obj, "timeout_s", "dials"),
                            TIMEOUT_RANGE_S),
        tries=None if tries is None else int(tries),
        allow_plane_layer_routing=_flag(errs, obj, "allow_plane_layer_routing"),
        confirm_pour=pour,
        pad_spokes=_flag(errs, obj, "pad_spokes"),
        hole_clearance_rule=_flag(errs, obj, "hole_clearance_rule"),
        fanout=_choice(errs, "dials.fanout", errs.string(obj, "fanout", "dials", required=False),
                       FANOUTS),
        via_in_pad=_flag(errs, obj, "via_in_pad"))
    if dials.via_in_pad is not None and dials.fanout is None:
        errs.add("dials.via_in_pad", "needs_fanout", "it applies to the fanout step; set fanout")
    return dials if dials.given() else None


def ignored_dials(dials: RunDials | None, arms: list[str], engine: str) -> list[dict]:
    """One row per run setting an arm does not honour, straight from the table."""
    if dials is None:
        return []
    out = [{"field": d.set, "target": arm, "arm": arm, "reason": f"{arm} has no such setting"}
           for d in DIALS if d.name in dials.given() and d.set.startswith("dials.")
           for arm in arms if how(d, arm) is None]
    if dials.best_arms and engine != "best":
        out.append({"field": "dials.best_arms", "target": engine, "arm": engine,
                    "reason": "only engine \"best\" picks among routers"})
    return out
