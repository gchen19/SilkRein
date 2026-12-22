"""Layer 2 — recognize-then-draw sub-circuit templates.

The literature's most repeated, validated pattern (Arsintescu; Hsu–Lin; EEschematic;
Cadence Modgens): classify the netlist into building blocks, then place each block
as an atomic unit using its idiomatic drawing. This package replaces the three
bespoke decoupler mechanisms + the fixture-hardcoded oscillator template with a
single uniform ``Primitive`` registry.

Key recognition principle from the literature (GANA / library-free TUM work):
**avoid exact subgraph isomorphism** — one function has too many structural
variants. Use connectivity rules + the spec's role/purpose annotations instead.
"""

from __future__ import annotations

from .primitive import (
    PRIMITIVES,
    Match,
    Primitive,
    TemplateApplication,
    TemplateContext,
    apply_templates,
    iter_primitives,
    register,
)

# Importing the concrete motifs registers them. opamp_buffer is registered
# BEFORE the decoupler so the gate's vertical mirror is applied to ctx.part_at
# before the decoupler snaps the V± bypass caps to the (now-mirrored) supply pins.
from . import opamp_buffer as _opamp_buffer  # noqa: F401  (motif-library sprint)
# The op-amp gain-stage motifs register BEFORE the decoupler too — each gate's
# vertical mirror must reach ctx.part_at before the decoupler snaps the V± bypass
# caps to the (now-mirrored) supply pins.
from . import opamp_noninverting as _opamp_noninverting  # noqa: F401  (motif-library sprint)
from . import opamp_difference as _opamp_difference  # noqa: F401  (motif-library sprint)
from . import instrumentation_amp as _instrumentation_amp  # noqa: F401  (Tier-B: 3-op-amp in-amp)
from . import decoupler as _decoupler  # noqa: F401  (side-effect: registers)
from . import oscillator as _oscillator  # noqa: F401
from . import bypass_rail as _bypass_rail  # noqa: F401  (opt-in; gated in detect)
from . import compensation_network as _compensation_network  # noqa: F401  (motif-library sprint)
from . import mosfet_high_side_switch as _mosfet_high_side_switch  # noqa: F401  (motif-library sprint)
from . import source_follower as _source_follower  # noqa: F401  (motif-library sprint)
from . import bias_string as _bias_string  # noqa: F401  (motif-library sprint)
from . import tl431_shunt_ref as _tl431_shunt_ref  # noqa: F401  (motif-library sprint)
from . import common_source_amp as _common_source_amp  # noqa: F401  (motif-library sprint)
from . import current_source as _current_source  # noqa: F401  (motif-library sprint)
from . import hysteresis_comparator as _hysteresis_comparator  # noqa: F401  (motif-library sprint)
from . import opamp_inverting as _opamp_inverting  # noqa: F401  (motif-library sprint)
from . import opamp_summing as _opamp_summing  # noqa: F401  (motif-library sprint)
from . import opamp_integrator as _opamp_integrator  # noqa: F401  (motif-library sprint)
from . import transimpedance_amp as _transimpedance_amp  # noqa: F401  (motif-library sprint: Rf‖Cf TIA)
# opamp_differentiator is the integrator's DUAL (series input CAP + feedback R,
# reusing the TIA's Rf‖Cf pair). Disjoint from both neighbours: the integrator
# needs a series input RESISTOR + feedback CAP, the TIA a bare diode input — a
# series input capacitor trips both their "else → bail", so none can steal it.
from . import opamp_differentiator as _opamp_differentiator  # noqa: F401  (motif-library sprint: differentiator)
from . import rc_highpass as _rc_highpass  # noqa: F401  (motif-library sprint)
from . import rc_snubber as _rc_snubber  # noqa: F401  (motif-library sprint)
from . import ferrite_bead_pi as _ferrite_bead_pi  # noqa: F401  (motif-library sprint)
# t_filter (series-shunt-series) is the topological DUAL of ferrite_bead_pi
# (shunt-series-shunt). Registration order is immaterial between them: ferrite_bead_pi
# (the general C-L-C pi, §6) now accepts a bead OR a plain Device:L series element but
# requires a shunt cap on EACH side; the T keys on a single mid shunt. The gates are
# disjoint by SHUNT-CAP COUNT (pi = cap each side; T = one mid shunt), NOT by series
# symbol — so neither can steal the other's match.
from . import t_filter as _t_filter  # noqa: F401  (motif-library sprint)
from . import rc_lowpass as _rc_lowpass  # noqa: F401  (motif-library sprint)
# lc_output_filter keys on a power Device:L with EXACTLY ONE shunt cap (series-L +
# shunt-C). Disjoint from ferrite_bead_pi by cap count (the pi requires a shunt cap on
# BOTH sides) and from rc_lowpass by series symbol (rc_lowpass keys on series R);
# registered after both.
from . import lc_output_filter as _lc_output_filter  # noqa: F401  (motif-library sprint)
# opamp_sallen_key vs rc_lowpass: a Sallen-Key's R2/C2 shunt into +IN also matches
# rc_lowpass's generic series-R + shunt-C recognizer, but rc_lowpass's op-amp-
# BOOTSTRAP guard (its false-trigger guard (e), #111a) declines that match — the
# far-node C1 returning to the op-amp OUT is the signature — and opamp_sallen_key
# places/wires/claims the whole +IN network itself. Registration order between the
# two is NOT load-bearing (proven by the order-swap test in
# tests/test_sch_gd_opamp_sallen_key.py); the historical order is kept for diff
# hygiene only.
from . import opamp_sallen_key as _opamp_sallen_key  # noqa: F401  (motif-library sprint)
# opamp_mfb (#198): the multiple-feedback filter. Disjoint from opamp_inverting /
# opamp_integrator / opamp_differentiator by their MFB guard (the series element's
# far node feeding back to OUT a second time) and from opamp_sallen_key by OUT≢−IN.
# Registered after the decoupler, whose claim on an MFB low-pass's shunt C it
# retracts by re-posing that part.
from . import opamp_mfb as _opamp_mfb  # (#198) registers on import
# vdda_supply_filter registers before por_rc and boot_strap (#55): on a tall MCU it
# reserves the room of its short pose, and boot_strap stands clear of a reserved box.
# After them, their resistors already stood in front of the analog pin.
from . import vdda_supply_filter as _vdda_supply_filter  # noqa: F401  (SR-388 MCU family)
from . import por_rc as _por_rc  # noqa: F401  (motif-library sprint)
from . import boot_strap as _boot_strap  # noqa: F401  (SR-387 MCU family)
from . import mcu_internal_regulator as _mcu_internal_regulator  # noqa: F401  (SR-393 MCU family)
from . import led_indicator as _led_indicator  # noqa: F401  (SR-390 MCU family)
from . import mosfet_low_side_switch as _mosfet_low_side_switch  # noqa: F401  (motif-library sprint)
from . import level_shifter as _level_shifter  # noqa: F401  (motif-library sprint)
from . import push_pull_output as _push_pull_output  # noqa: F401  (motif-library sprint)
from . import window_comparator as _window_comparator  # noqa: F401  (motif-library sprint)
# bootstrap_cap registers AFTER decoupler on purpose (SR-404). A buck's boot cap is a
# small ceramic on a >=3-pin IC pin, so `decoupler` classifies it as a decap and
# snaps it to the nearest supply pin; apply_templates merges with last-writer-wins
# on position_overrides, so the boot-node-aware pose (registered later) wins. It is
# disjoint from every other motif by ANCHOR: it keys on a BST/BOOT-named net whose
# spanning cap lands on a switch node, which no symbol-gated recognizer can reach.
from . import bootstrap_cap as _bootstrap_cap  # noqa: F401  (SR-404 switching-regulator family)
# fb_divider registers after bootstrap_cap (SR-401). Disjoint from it by anchor
# (FB-stem net vs BST-stem net) and from bias_string / tl431_shunt_ref by the
# reciprocal negative tests documented in its module docstring.
from . import fb_divider as _fb_divider  # noqa: F401  (SR-401 switching-regulator family)
# qspi_flash registers LAST (SR-394). Role-gated on SR-385 'qspi' pin names, so it is
# disjoint from every symbol-gated recognizer; registering after boot_strap means
# nothing here fights it for the shared BOOTSEL/QSPI_SS node (boot_strap's strict
# whole-net membership declines that node — pinned in both directions in tests).
from . import qspi_flash as _qspi_flash  # noqa: F401  (SR-394 MCU family)
# debug_header registers after qspi_flash (SR-389). Disjoint by anchor role
# (debug vs qspi pin names) and by target class: it recognizes genuine
# connectors (symbol-name evidence), which the connector_ic lever's
# Conn_01xNN placeholder-IC compaction never touches — pinned in tests.
from . import debug_header as _debug_header  # noqa: F401  (SR-389 MCU family)
# multi_channel_repeat registers AFTER fb_divider (SR-402): it takes ownership of
# the per-channel dividers fb_divider declines on a multi-channel PMIC and poses
# them sequentially against one shared occupancy pool. Delegates geometry to
# fb_divider._plan, so it must import cleanly after it.
from . import multi_channel_repeat as _multi_channel_repeat  # noqa: F401  (SR-402)
# i2c_pullup_pair registers last (SR-391). Role-anchored (SDA+SCL pin names) so
# it is disjoint from boot_strap (strap roles) and the pullup_column LEVER
# (which keeps nameless fans — i2c_bidir_ports — per the SR-104 precedent).
# RECOGNIZER-ONLY: its candidate pose measured-declined on both fixtures it
# fires on (numbers in its module docstring), so emit is a no-op and every
# emission stays byte-identical to pre-SR-391.
from . import i2c_pullup_pair as _i2c_pullup_pair  # noqa: F401  (SR-391 MCU family)
# timer_555 (SR-467): the 555 astable/PWM timing core (DISCH chain + timing cap),
# anchored on DISCH/THRES/TRIG pin NAMES so NE555/TLC555/LM555 all match.
# RECOGNIZER-ONLY — no pose exists yet (deferred, NOT measured-declined; see
# its module docstring), so emit is a no-op and every emission stays
# byte-identical to pre-SR-467.
from . import timer_555 as _timer_555  # noqa: F401  (SR-467)
# usb_front_end (SR-392) registers after i2c_pullup_pair: both are role-anchored,
# and the roles are disjoint (usb DP/DM/CC vs i2c SDA/SCL), so neither can steal
# the other's Rs. It must also register after por_rc/boot_strap for the same
# reason qspi_flash does — its STRICT two-node MCU-side data net declines any
# node those two would want, and its connector-side net rejects every 2-pin
# passive except the one series R, so the arbitration is mutual silence.
from . import usb_front_end as _usb_front_end  # noqa: F401  (SR-392 MCU family)
# cross_coupled_pair (SR-1251) registers before wheatstone_bridge. Disjoint from
# every other transistor motif by FINGERPRINT, not by order: current_mirror
# needs the two bases TIED (this needs them distinct AND cross-coupled),
# push_pull_output needs OPPOSITE polarity and a SHARED drive+output node, and
# the single-device stages (mosfet_*_switch / source_follower /
# common_source_amp) never look for a partnered second device. It is the only
# motif that PLACES a discrete pair as two stacked mirrored halves.
from . import cross_coupled_pair as _cross_coupled_pair  # (SR-1251)
# wheatstone_bridge (SR-349) registers last. It is disjoint from every other
# resistor motif by shape, not by ordering: it needs a CLOSED 4-cycle with
# degree-2 tap nodes, which bias_string (a chain, end nets degree 1),
# fb_divider (a divider into an FB pin) and the gain motifs (an op-amp gate)
# all fail structurally. Its rail-excited variant emits NOTHING so the
# lane_arbiter lever — which runs after this pass and re-places template
# output on a multi-group IC's edge — keeps that case exactly as it is today.
from . import wheatstone_bridge as _wheatstone_bridge  # noqa: F401  (SR-349)
# quad_ic_carrier (SR-396) registers LAST. It must see the same pre-template
# placement every other motif saw, and it deliberately owns only 2-pin NON-CAP
# companions on strict two-node IC nets — so it cannot fight decoupler/comb for
# a bypass cap, nor lane_arbiter, whose gate is a SINGLE-edge IC while this one
# requires pins on >=3 sides. OPT-IN (ctx.use_quad_ic_carrier), so detect()
# returns [] and every emission is byte-identical unless the selector asks.
from . import quad_ic_carrier as _quad_ic_carrier  # noqa: F401  (SR-396)
# user_pose (SR-693) registers LAST of all: a spec ``draw`` entry is the user's
# explicit intent, so on a contested ref its position_overrides must win over
# every recognizer's. Absent ``draw`` ⇒ detect() is empty ⇒ byte-identical.
from . import user_pose as _user_pose  # (SR-693)

__all__ = [
    "Match",
    "Primitive",
    "PRIMITIVES",
    "iter_primitives",
    "register",
    "TemplateContext",
    "TemplateApplication",
    "apply_templates",
]
