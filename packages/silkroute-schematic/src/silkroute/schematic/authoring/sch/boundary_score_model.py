"""The scoring model: ``Tier``, ``ViolationKind``, the tier thresholds, ``CriticalAttach`` /
``Violation`` / ``BoundaryScore`` and the overlap-area helpers every detector shares.

Split out of :mod:`boundary_score` (SR-1978); re-exported there.
"""
from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import Enum, IntEnum
from pathlib import Path
from typing import Optional

from .bbox_touch import TOUCH_TOL_MM, overlap_area, overlap_rect
from .obstacle_pool import Kind, Obstacle

# ----------------------------------------------------------------
# Tier rubric — design decisions live here, not in callers.
# ----------------------------------------------------------------


class Tier(IntEnum):
    """Severity tier for a boundary violation.

    Order is significant: the :class:`BoundaryScore.lex_tuple` puts
    LETHAL first so lexicographic comparison enforces "fix the worst
    tier before allowing improvements in lower tiers."
    """
    LETHAL = 0
    HARD = 1
    SOFT = 2
    COSMETIC = 3


class ViolationKind(str, Enum):
    """Specific kind of violation. Multiple kinds can share a tier;
    the kind disambiguates for debugging and per-kind toy fixtures.
    """
    # LETHAL — electrical bugs the renderer is silent about.
    WIRE_THROUGH_FOREIGN_PIN = "wire_through_foreign_pin"
    # A single electrically-bonded wire component carries >=2 distinct
    # net identities (labels / power symbols) — KiCad's
    # ``multiple_net_names``. The emitter can bond two nets at a shared
    # wire vertex (the K33 GND/VCC collision-shift short) with no wire
    # passing through a pin interior, so WIRE_THROUGH_FOREIGN_PIN misses
    # it. This is the scorer signal that makes the autoplacer's accept
    # gate ERC-merge-aware.
    NET_MERGE = "net_merge"
    # A wire whose interior RAKES a >=3-pin IC's pin STUB (the "wires on pins"
    # defect, user directive) — routed in the pin-stub band (body-edge..tip)
    # instead of beyond the pin tip, e.g. a collector bus down the IC pin column.
    # PIN_STUB obstacles exist ONLY for >=3-pin parts (the parser gates on pin
    # count), so this is scoped to real IC pin columns; gold = 0 on all 8. The
    # wire that legitimately CONNECTS at the tip shares it as an endpoint → excluded.
    WIRE_OVER_PIN_STUB = "wire_over_pin_stub"

    # ---- LETHAL — "visual short" overlaps ERC is silent about (the
    # ``detect_overlay_short`` family). A power symbol's glyph / stub or a wire is
    # drawn ON TOP OF foreign-net geometry so a human reads a connection KiCad
    # never makes (no junction node ⇒ ERC 0/0). The user flagged these on the
    # decap-hop renders (GND glyph on a cap body; a VCC wire raking a GND flag; a
    # GND stub lying on another pin's wire). Default-OFF (opt-in like
    # WIRE_OVER_PIN_STUB / NET_MERGE): the sch_gd authoring pipeline opts in; the
    # legacy build_sch path stays byte-identical. Gold references score 0 on all
    # three (verified on the 8-fixture corpus).
    #
    # A foreign-net wire overlaps a power symbol's GLYPH (e.g. a VCC escape wire
    # drawn across a GND flag). The wire that legitimately TERMINATES at the
    # glyph's pin tip is excluded (it's the power connection, not a rake).
    WIRE_OVER_POWER_GLYPH = "wire_over_power_glyph"
    # A power symbol's glyph overlaps a COMPACT (cap / resistor / IC) body — a GND
    # triangle sitting on top of a decoupling cap. Distinct from the connector case
    # (long-thin body, aspect >= 5) where the symbol library legitimately renders
    # pin labels inside the outline (STRUCTURAL_PIN_LABEL, kept COSMETIC there).
    POWER_GLYPH_ON_BODY = "power_glyph_on_body"
    # Two DIFFERENT-net wires/stubs drawn collinearly on top of each other (a
    # shared span, not a mere junction vertex). They read as one bonded wire even
    # though KiCad keeps them separate. Same-net collinear is merely a doubled wire
    # (COSMETIC); only the cross-net case is a visual short.
    INTER_NET_WIRE_OVERLAP = "inter_net_wire_overlap"
    # Two DIFFERENT-net power-symbol GLYPHS overlapping (a GND triangle sitting on
    # top of a +3V3 arrow). A reviewer reads the two rails as bonded, yet KiCad
    # makes no junction (the glyphs share bbox area but not an anchor) ⇒ ERC 0/0 —
    # the same "visual short" class as POWER_GLYPH_ON_BODY / WIRE_OVER_POWER_GLYPH.
    # Previously lumped into the SOFT INTER_NET_LABEL_OVERLAP bucket (graded as a
    # cosmetic label graze); promoted to its own LETHAL kind under
    # ``detect_overlay_short`` (opt-in — the default/legacy path stays SOFT
    # INTER_NET_LABEL_OVERLAP, byte-identical). Same-net power-symbol overlap is a
    # mere doubled rail marker (SAME_NET_POWER_SYMBOL_OVERLAP, COSMETIC); only the
    # cross-net case is the short. FOLDED into OVERLAY_SHORT_KINDS (the selector's
    # monotone visual-short guard) on 2026-07-20, the condition the old comment
    # here set: the corpus debt (four_sided_chip, mcu_quad_decoupling) reached 0,
    # first in the SHIPPED lens (SR-366 retired the ratcheted-floor debt ledger once
    # the SR-280/SR-299 destack rescue rung cleared both carriers) and then at the
    # SELECTION frame too. It is now a first-class member of the single
    # visual-short measure every gate consults — emit-block, selector guard,
    # cleanup guards, scorecard ratchet — which is the anti-Goodhart property this
    # module exists to hold.
    INTER_NET_POWER_SYMBOL_OVERLAP = "inter_net_power_symbol_overlap"
    # SR-2155 — SAME-net power glyphs from DIFFERENT anchors piled up: a glyph drawn
    # onto a PWR_FLAG (touching its drawn ink), or over a quarter of another
    # glyph's ink. SOFT: the net is right, but the marker is illegible — the
    # flag disappears into the pile. The harmless doubled marker (the driver
    # flag stacked on its own rail glyph, a corner kiss in a GND column) stays
    # COSMETIC SAME_NET_POWER_SYMBOL_OVERLAP. See ``power_glyph_ink``.
    POWER_GLYPH_PILEUP = "power_glyph_pileup"
    # SR-1547 — a rail GLYPH drawn on a FOREIGN net's label text (a GND triangle over
    # "VIN" on the VIN pin row; lmr33630's VCC arrow inside its BOOT label). The
    # reader sees the rail marker on that net's name — the same visual short as
    # POWER_GLYPH_ON_BODY, observed through the label instead of the part. Unpriced
    # until SR-1547 (the pair table had every neighbour but POWER_SYMBOL×LABEL); the
    # SR-1553 calibration found 205 such pairs, 29 judged LETHAL, and none of them
    # priced through any other pair. Ink, not bbox (154 of the 205 are boxes-only:
    # the glyph bbox carries its net-name text zone, the plain label its connection
    # pad). LETHAL under ``detect_overlay_short`` (the production default), HARD
    # otherwise; behind ``detect_ink_overlaps`` like its siblings, so the selector /
    # in-memory refine frames stay byte-identical (SR-1548 adopts it there).
    POWER_GLYPH_ON_LABEL = "power_glyph_on_label"
    # SR-1626 — WIRE_OVER_POWER_GLYPH's SR-1536 hole: a wire NO label colours, proven
    # foreign by the spec's pin nets, across a glyph's ink. REPORTER-ONLY (ink
    # frame, eyeball lens); see unnamed_glyph_short.py.
    UNNAMED_WIRE_OVER_POWER_GLYPH = "unnamed_wire_over_power_glyph"
    # SR-1605 — whole-RUN shape, SOFT, REPORTER-ONLY (eyeball lens): a wire run
    # leaving its subsystem frame, or detouring far past the route around the
    # part bodies. See wire_detour.py.
    WIRE_LEAVES_SUBSYSTEM_FRAME = "wire_leaves_subsystem_frame"
    WIRE_DETOUR = "wire_detour"
    # SR-2036 — the hole in ``label_over_foreign_wire``'s area gate: a foreign wire
    # crossing a global / hierarchical label's flag the short way shares 0.25 mm²
    # with it and was a graze. SOFT, REPORTER-ONLY (eyeball lens). See
    # wire_across_flag.py.
    WIRE_ACROSS_LABEL_FLAG = "wire_across_label_flag"
    # SR-2461 — the plain-label twin: a foreign wire crossing a plain net label's
    # TEXT perpendicular to its reading direction (0.15 mm² shared, a graze to
    # ``label_over_foreign_wire``). SOFT, REPORTER-ONLY (eyeball lens). See
    # label_crossed_by_foreign_wire.py.
    LABEL_CROSSED_BY_FOREIGN_WIRE = "label_crossed_by_foreign_wire"
    # SR-2165 — a part's Reference/Value caption within 0.5 mm of ANOTHER part's
    # body or caption without overprinting it, or set out with another part's
    # caption as one Reference/Value block. SOFT, REPORTER-ONLY (eyeball lens).
    # See caption_crowding.py.
    ANNOTATION_CROWDS_FOREIGN_PART = "annotation_crowds_foreign_part"
    # A component BODY whose bbox extends past the drawn sheet (SR-279). A
    # printed/PDF'd page cuts the part off — information loss, not a style
    # nit. Detection is opt-in via ``sheet_rect`` (default None ⇒ every
    # existing surface byte-identical). Without this cost the overlap
    # detectors treat off-sheet space as free, so pushing clutter past the
    # frame reads as an improvement — the class is an attractor until priced.
    PART_OUTSIDE_SHEET = "part_outside_sheet"

    # HARD — visually catastrophic, ERC-clean.
    WIRE_THROUGH_BODY = "wire_through_body"
    WIRE_THROUGH_OWN_POWER_BODY = "wire_through_own_power_body"
    LABEL_INSIDE_BODY = "label_inside_body"
    POWER_SYMBOL_INSIDE_BODY = "power_symbol_inside_body"
    # Two component bodies physically overlap. The placer's K22 audit
    # warns about these, but they should also surface here as a
    # placement-quality failure. Distinct from WIRE_THROUGH_BODY (which
    # is about routing) — this is parts piling on top of each other.
    BODY_OVERLAP = "body_overlap"
    # A FOREIGN part's body sits on a chip's pin LINE (body-edge→tip), e.g.
    # a decoupling cap parked on the PMID/SW pin column. BINARY (any overlap of
    # a foreign body with a pin stub — no area threshold), HARD: the body is
    # literally on the pins. Distinct from BODY_OVERLAP (body×body) and
    # WIRE_THROUGH_FOREIGN_PIN (a wire crossing a pin TIP). The cap's own pin is
    # exempt; only foreign body × pin stub counts.
    BODY_OVER_FOREIGN_PIN = "body_over_foreign_pin"
    # Dense cluster of wire/label-on-wire SOFTs in a small region —
    # a single trace crossing is acceptable, but N+ within a tight
    # radius is a real readability failure. Aggregate escalation
    # applied after the per-pair pass.
    EXCESSIVE_WIRE_OVERLAP = "excessive_wire_overlap"
    # Spatially clustered anchors: N+ obstacles of the same net /
    # same kind whose anchor coords fall within a small radius. The
    # rendered glyph extents often exceed the bbox model, so even
    # "non-overlapping" bboxes can produce visible stacking. This
    # is the "C1/C2/C3/C4 +3V3 power symbols stacked vertically"
    # case from long_pin_ic_with_neighbors.
    DENSE_ANCHOR_CLUSTER = "dense_anchor_cluster"
    # Net label / power symbol / wire text bbox overlaps a component's
    # auto-rendered Reference or Value annotation. The annotation lives
    # next to the body and can't be moved without losing the component
    # association; the FIX is to move the label out of that space. The
    # "C7 VBATB VBAT" mash-up where a VBAT net label crashed into the
    # C8 reference text.
    LABEL_OVER_ANNOTATION = "label_over_annotation"
    # SR-1870 — a wire whose centreline crosses a caption's glyph band
    # PERPENDICULAR to its reading axis: one character column, and whether that
    # column holds a stem or the gap beside it is sub-glyph detail the bbox
    # ruler cannot resolve (7 of 18 corpus findings carry ink, 11 carry none —
    # see caption_ruler._WIRE_CAPTION_TRAVERSAL_FRACTION).
    #
    # Split out of LABEL_OVER_ANNOTATION because after SR-1802 that kind named two
    # different defects: a wire STRUCK THROUGH every glyph ("10uF" with a line
    # through it, 4 of 4 carrying real ink) and this one. They need telling
    # apart — LABEL_OVER_ANNOTATION is enrolled in
    # ``legibility_floor.LEGIBILITY_KINDS`` at tier ``hard`` and ratcheted
    # toward zero, and ``legibility_floor`` measures through the EYEBALL lens,
    # so SR-1870's adoption of the caption ruler there put 4 benign crossings into
    # a hard-tier floor. The TIERS do not change — these were already SOFT in
    # the scorer; what changes is that a kind name now means one thing, so the
    # floor can map it ``soft`` and the corpus can count the two populations
    # separately (SR-1781 is driving the strike-throughs down).
    WIRE_CROSSES_ANNOTATION_BAND = "wire_crosses_annotation_band"
    # A label / power symbol / wire segment extending past the drawn sheet
    # (SR-279, HARD siblings of PART_OUTSIDE_SHEET — the geometry is cut off
    # on print but a label or rail glyph is one item of information, not a
    # whole part). Opt-in via ``sheet_rect``.
    LABEL_OUTSIDE_SHEET = "label_outside_sheet"
    WIRE_OUTSIDE_SHEET = "wire_outside_sheet"
    # Component A's auto-rendered Reference/Value annotation bbox
    # overlaps component B's body. The annotation is paired with A's
    # body; if it crashes into B's body the placer put A's annotation
    # too far from A or B too close to A's annotation region. Either
    # way, the components are too close together for the annotations
    # to fit.
    ANNOTATION_OVER_FOREIGN_BODY = "annotation_over_foreign_body"
    # A wire segment crosses a cluster boundary. The architectural
    # rule (per the cluster-perimeter-port design): inter-cluster
    # connections must be net labels (or hierarchical/global labels
    # for cross-sheet), NOT drawn wires. A wire whose endpoints sit
    # in different cluster bboxes, or whose interior crosses through
    # a cluster's bbox without both endpoints inside it, is a
    # placement-by-construction failure — the topology-aware label
    # classifier should have demoted this net to a label.
    CROSS_CLUSTER_WIRE = "cross_cluster_wire"
    # Two cluster bbox rectangles overlap. The placer assigns each
    # cluster a private rectangle on the sheet and the emitter draws
    # those rectangles as visual "subsystem boundary boxes" — but
    # nothing was previously stopping ONE cluster's rectangle from
    # spilling into another. The autoplacer (which is allowed to
    # move parts within a cluster) can grow a cluster's bbox into
    # its neighbour by shifting a ref outward, and the original
    # boundary_score had no kind for "cluster rectangles overlap",
    # so the optimizer's accept gate ignored it. HARD because two
    # overlapping rectangles confuse the reader about which parts
    # belong to which subsystem.
    CLUSTER_BBOX_OVERLAP = "cluster_bbox_overlap"
    # Two DIFFERENT-net net/port labels' text bboxes eclipsing each other —
    # the ecc83 heater-unit triple-stack (SR-984): three vertical labels pairwise
    # on top of one another, fully unreadable, scored lex (0,0) because the
    # label×label pair only had the SOFT INTER_NET_LABEL_OVERLAP kind. Two
    # overlapping different-net labels can be MISREAD as the wrong net —
    # correctness-adjacent, not cosmetic — so this classifies HARD, promoting
    # to LETHAL when either text is ≥60 % obscured. OPT-IN
    # (``detect_text_eclipse``): the eyeball-truth diagnose surface opts in;
    # default OFF keeps every emission-path lex byte-identical (the pair then
    # classifies as SOFT INTER_NET_LABEL_OVERLAP exactly as before).
    LABEL_OVER_LABEL = "label_over_label"

    # SOFT — degraded readability.
    LABEL_OVER_PIN_TEXT = "label_over_pin_text"
    WIRE_OVER_PIN_TEXT = "wire_over_pin_text"
    # Two pin-name texts overlapping EACH OTHER (a small QFN whose 16 long
    # generic names pile up in the body center — the four_sided "text mash"
    # the 2026-06-12 review flagged; the scorer was blind to it because no
    # PIN_TEXT×PIN_TEXT rule existed). OPT-IN (detect_pin_text_pile).
    PIN_TEXT_OVER_PIN_TEXT = "pin_text_over_pin_text"
    INTER_NET_LABEL_OVERLAP = "inter_net_label_overlap"
    # SR-1547 — a rail glyph drawn on the label of ITS OWN net (same name, or bonded to
    # the label's wire run: tps546c25's GOSNS ground sense under the GND triangle
    # that terminates its wire; a "V-" flag over a "V-" label). It reads correctly —
    # that rail IS this net — so it is a legibility defect, not a short: SOFT while
    # the text stays readable, HARD (``label_over_label``'s tier) once half the
    # label's text zone is under the glyph.
    POWER_GLYPH_ON_OWN_NET_LABEL = "power_glyph_on_own_net_label"
    # SR-1552 — a net label at a connector-strip pin (a ``Connector*`` symbol:
    # the corpus's ``Conn_01xN`` IC stand-ins and real headers) whose TEXT is
    # drawn into the strip outline. Used to be the COSMETIC
    # ``structural_pin_label`` demotion whatever the ink; the SR-1553 judge put
    # 67 of 67 such pairs in the soft band or worse. SOFT while the text
    # touches or enters the outline by less than a character cell, HARD once
    # a cell or more is printed over the strip
    # (``_STRIP_LABEL_OVERPRINT_HARD_MM2``). Behind ``detect_ink_overlaps``.
    LABEL_ON_CONNECTOR_STRIP = "label_on_connector_strip"
    # Two pieces of fixed annotation text whose bboxes overlap: a part's
    # own Reference stacked on its Value (the "C5"+"100nF" → "C00nF"
    # merge the VLM flags as the #1 legibility defect), two different
    # parts' refdes/value colliding, or a subsystem-box TITLE crashing a
    # part's refdes. None can move without losing its association, so the
    # reader gets an unreadable mash-up. Gold never stacks annotation text
    # (0 corpus-wide); ours residually does when the de-stack slot isn't
    # clear or a box title overruns a part. Previously SCORER-BLIND — two
    # FREE_TEXT obstacles collapse to a 1-element kind set, so the generic
    # FREE_TEXT branch (which keys on len(kinds)==2) skipped them, exactly
    # as diagonal wires went unscored. HARD since #129 (it was SOFT,
    # "degraded readability, the circuit topology is still clear"): the SR-3598
    # human ballot saw the injected kind on 3 of 3 pairs at normal viewing.
    ANNOTATION_OVER_ANNOTATION = "annotation_over_annotation"
    # HARD — SR-1813: the SEVERE half of the kind above, split off it for the
    # SR-1870 reason (one kind name must not span two severities: the floor and
    # the rescue see per-kind COUNTS against a STATIC ``KIND_TIER``). Two
    # captions' drawn GLYPH BANDS substantially superimposed, so the reader
    # gets a merged token rather than two overlapping ones — adp5052's ``C4``
    # over ``100k`` reads "C100k4", tps7h4012's ``1uF`` over ``100k`` reads
    # "1001kuF". Measured apart from the SOFT half by
    # ``_ANNOTATION_STACK_ILLEGIBLE_MM2``; behind ``detect_ink_overlaps``,
    # like every other ink-priced rule, so every emission-deciding frame (all
    # of which pin ``ink_overlaps=False``) keeps the ``annotation_over_annotation``
    # verdict it had (HARD since #129, so the two halves now share a tier and
    # differ only in name).
    ANNOTATION_STACK_ILLEGIBLE = "annotation_stack_illegible"

    # SOFT — a resistor DIVIDER whose two legs share a tap (mid) net but are drawn as
    # spatially separated FLOATERS, connected only by the shared net label rather than a
    # visible R-over-R stack. ERC-clean (the label bond is real) but the reader can't SEE
    # it's a divider — a circuit-INTENT legibility failure (SR-182). Scoped to a genuine
    # 2-resistor series tap net (≤3 total nodes so power rails / GND are excluded, and the
    # two resistors' OTHER pins on DIFFERENT nets so parallel pull-ups aren't caught).
    # OPT-IN (``detect_divider_floaters``): the faithful floor/diagnose opts in; the
    # emission-path scorer leaves it OFF so selection/levers stay byte-identical.
    DIVIDER_AS_FLOATERS = "divider_as_floaters"

    # SOFT — wire crossings + label-on-wire (visual density on dense
    # designs; ERC silent).
    INTER_NET_WIRE_CROSSING = "inter_net_wire_crossing"
    LABEL_OVER_FOREIGN_WIRE = "label_over_foreign_wire"
    # SOFT — SR-3140: a different-net crossing where one wire is drawn as two
    # segments meeting AT the crossing point (no junction; kicad-cli keeps the
    # nets apart), which the strict-interior WIRE x WIRE test cannot see.
    # REPORTER-only, and its own kind rather than ``inter_net_wire_crossing``,
    # whose name the tier maps and count gates key on. See split_crossing.py.
    SPLIT_WIRE_CROSSING = "split_wire_crossing"
    # SOFT — SR-3146: a wire drawn across a KiCad bus line or bus entry without
    # entering the bus. Fires only on a sheet that carries a bus. See bus_ink.py.
    WIRE_ACROSS_BUS = "wire_across_bus"
    # HARD — SR-3146: a net label's text drawn across a bus line or a bus entry (the
    # bus's own label, anchored on the line, excepted). The rung of
    # ``label_struck_by_own_wire``: a word with a line through it. See bus_ink.py.
    LABEL_OVER_BUS = "label_over_bus"

    # LETHAL — label's anchor sits on a different net's wire interior,
    # which silently bonds the wire to the label's net via KiCad's
    # connect-by-coord rule. Like wire_through_foreign_pin but
    # observed via label rather than pin tip.
    LABEL_ANCHOR_ON_FOREIGN_WIRE = "label_anchor_on_foreign_wire"

    # HARD — SR-2156: a wire END that touches nothing (no pin tip, wire end or span,
    # label anchor, power glyph pin, junction or no-connect at it) — KiCad ERC
    # ``unconnected_wire_endpoint``.
    # A move that carries a part away from its drawn wires leaves the stub; unpriced,
    # the move lost nothing on the lex. See unconnected_wire_endpoint.py.
    UNCONNECTED_WIRE_ENDPOINT = "unconnected_wire_endpoint"

    # HARD — SR-2177: a label whose TEXT is drawn along its own wire or the pin
    # stub it sits on (``justify left`` at 180° on a wire end: the wire runs
    # through the glyphs). The foreign-wire label kinds skip a same-net wire by
    # design and LABEL × PIN_STUB has no pair rule. See label_struck_by_own_wire.py.
    LABEL_STRUCK_BY_OWN_WIRE = "label_struck_by_own_wire"

    # HARD — SR-3292: a FOREIGN wire through any text (net name, pin name/number,
    # caption), priced per crossing instead of by area (a 0.1 mm wire box never
    # reaches the 0.5 mm² gate). Behind ``wire_through_text.IN_EVERY_FRAME``.
    WIRE_THROUGH_TEXT = "wire_through_text"

    # HARD — SR-2015/SR-2059: a power glyph anchored on a part pin tip and drawn back
    # along that pin (over the pin line and number, pointing into the part). The
    # glyph is scored against the BODY box, which ends where the pin starts, so no
    # other kind sees it. REPORTER-only. See glyph_into_own_pin.py.
    POWER_GLYPH_INTO_OWN_PIN = "power_glyph_into_own_pin"

    # HARD — SR-2599: a subsystem frame's border drawn through a symbol body (a
    # part half inside a group's frame). Frames are compared with frames
    # (cluster_bbox_overlap) and wires (cross_cluster_wire) but the pairwise
    # pass skips regions, so nothing else sees it. REPORTER-only. See
    # frame_through_body.py.
    FRAME_THROUGH_BODY = "frame_through_body"

    # HARD — SR-2755: a wire drawn back along a part's pin line, from the tip to
    # the body edge (the net reads as leaving the BODY). The body box ends where
    # the pin starts and a 2-pin passive's pins are not obstacles, so nothing
    # else sees it. REPORTER-only. See wire_along_own_pin.py.
    WIRE_ALONG_OWN_PIN = "wire_along_own_pin"

    # HARD — SR-3383: a foreign wire drawn across a small part's lead (pin tip to
    # origin). A two-pin part's pins are not PIN_STUB obstacles, so
    # ``wire_over_pin_stub`` cannot see it, and the body box ends where the pin
    # starts. REPORTER (``wire_through_lead.IN_SHIP_FRAMES`` OFF). See
    # wire_through_lead.py.
    WIRE_THROUGH_LEAD = "wire_through_lead"

    # HARD — #559: a two-pin part's lead drawn through a net label that is not at its
    # tip. REPORTER. See lead_through_label.py.
    LEAD_THROUGH_LABEL = "lead_through_label"

    # TIER-FIXED by ``pin_label_strip.TIER`` (SOFT) — #443: a foreign part body,
    # Reference/Value text or net name drawn in the strip beside an IC where its pins
    # write their net names, so it reads as one of them (``C2`` beside an unnamed pin,
    # ``PGIND`` against ``PG``). The pairwise pass sees only area overlaps with a
    # name, so a part set BETWEEN the names was a graze at most. Opt-in
    # (``detect_pin_label_strip``); see pin_label_strip.py for the frames that ask.
    PIN_LABEL_STRIP_INTRUSION = "pin_label_strip_intrusion"

    # COSMETIC — sub-threshold or duplicate-by-design.
    SUB_THRESHOLD_GRAZE = "sub_threshold_graze"
    SAME_NET_LABEL_OVERLAP = "same_net_label_overlap"
    SAME_NET_POWER_SYMBOL_OVERLAP = "same_net_power_symbol_overlap"
    SAME_NET_WIRE_CROSSING = "same_net_wire_crossing"
    # A label or power_symbol anchored at one of the body's own pin
    # tips, technically inside the body bbox but only because the
    # symbol's pin labeling design lives there. Common on connectors
    # like Conn_01x24 whose pin tips fall inside the body rectangle.
    # Demoted from LABEL_INSIDE_BODY when the user can't fix it
    # without modifying the symbol library.
    STRUCTURAL_PIN_LABEL = "structural_pin_label"

    # TIER-FLEXIBLE — carries its own tier via the CriticalAttach record.
    # An impedance-critical part (decoupler, crystal/oscillator + load
    # caps) placed too far from the pin it attaches to. This is the one
    # kind that needs net topology, so it's opt-in: the scorer only emits
    # it when a caller passes resolved attachments (see CriticalAttach /
    # derive_critical_attachments). Decoupler-far defaults SOFT,
    # oscillator-far HARD (real electrical risk).
    CRITICAL_ATTACH_FAR = "critical_attach_far"


# Pixels below this overlap area register as COSMETIC regardless of
# kind. 0.5 mm² is sub-render-threshold at default DPI 200 (one
# pixel ≈ 0.016 mm²); anything smaller is invisible to a reviewer.
# Tunable per-call via :func:`score_pool`.
DEFAULT_COSMETIC_AREA_THRESHOLD_MM2 = 0.5


_LABEL_KINDS = (Kind.LABEL, Kind.HIER_LABEL, Kind.GLOBAL_LABEL)

# ``detect_text_eclipse`` (SR-984) fraction thresholds. The fraction is
# overlap-area / min(text bbox areas) — "how much of the smaller text is
# gone". A different-net label×label eclipse at ≥60 % reads as the WRONG net
# (LETHAL); a text-over-text overlap at ≥50 % is a full-glyph eclipse, one
# tier above the corner graze the area-blind SOFT was treating it as.
_TEXT_ECLIPSE_LETHAL_FRACTION = 0.6
_TEXT_ECLIPSE_PROMOTE_FRACTION = 0.5

# SR-1560 — ``label_over_annotation`` priced by INK (behind ``detect_ink_overlaps``).
# A label's text zone drawn on a component's Reference/Value text is HARD once
# this much of it is overprinted — about two character cells of 1.27 mm text
# (a cell is ~1.1 × 1.4 mm). Below it the two texts touch or share a row edge
# and both still read (SOFT). Calibrated on the SR-1553 ledger: 77 judged
# free_text × label pairs, every "printed over" verdict (19) sits at
# ≥ 3.57 mm² and every "overlaps label top / value bottom" verdict (26) at
# ≤ 2.56 mm²; the residual 20 hard-vs-soft calls share geometry with soft
# ones (the judge's own soft/hard line, inter-judge agreement 0.86).
_ANNOTATION_OVERPRINT_HARD_MM2 = 3.0

# A power glyph's ink box is still a BOX around a triangle / bar / arrow, so it
# over-measures the glyph against a text beside it; the 17 judged "none"
# glyph × annotation pairs measure up to 1.23 mm² of box ink ("value text
# below GND glyph with gap"), the 11 judged soft from 1.81 mm² up.
_POWER_GLYPH_ON_ANNOTATION_GRAZE_MM2 = 1.5

#: SR-1547 — POWER_SYMBOL×LABEL: glyph-box ink over the label's text zone at or above
#: this is a glyph DRAWN ON the label (LETHAL on a foreign net); below it the glyph
#: TOUCHES a letter ("GND tip touches the N of AVIN", "bar cuts the lower bowl of B"
#: — soft, both judges). Calibrated on the SR-1553 ledger (2026-09-12): the ink of the
#: 35 judged foreign-net pairs above the cosmetic threshold is grid-quantised into
#: clusters (0.85–0.88, 1.02 | 1.22, 1.45, 1.51, 1.95+), and every cluster up to
#: 1.02 mm² is judged soft while 1.22 mm² and up is judged lethal — except the
#: 1.45 cluster, on which the two judges split (lt8640's SW: soft / lethal; the
#: pair reads "GND bar and stem cut through W"). 1.1 sits in the gap below 1.22
#: (25/35 band-agree; 1.5 would score 27/35 only by taking that split cluster and
#: would demote tps56a37's FB pair at 1.22, "GND reads as on FB").
_POWER_GLYPH_ON_LABEL_LETHAL_MM2 = 1.1

#: SR-1552 — LABEL × connector-strip BODY: text-zone ink over the strip outline at
#: or above this is a label PRINTED OVER the strip (HARD); below it the text
#: touches or enters the outline by less than a character cell (SOFT). Calibrated
#: on the SR-1553 ledger (2026-09-13): the 67 judged ``Connector*`` × label pairs
#: are grid-quantised at 0.93 / 2.50 / 2.90 / 4.00 / 4.64 mm² (0.51 / 1.59 /
#: 2.54 mm of text inside the 1.83 mm-tall zone). At 4.00 and up the judge says
#: hard 11 of 13 ("label text drawn across connector body; underscore lost in
#: pin"); at 2.90 and below soft 42 of 54 ("last letter touches connector
#: edge"). 3.5 sits in the gap: 55 of 67 band-agree, and the 12 residual share
#: their geometry with the majority — the judge's own soft/hard line
#: (inter-judge agreement 0.86). No judged pair below 0.5 mm² exists (the graze
#: threshold catches them first).
_STRIP_LABEL_OVERPRINT_HARD_MM2 = 3.5

#: SR-1552 — a rail glyph on the axis of its OWN net's pin is the intended bond
#: (COSMETIC ``structural_pin_label``), but a glyph DRAWN INSIDE the part is
#: still unreadable: glyph-box ink over a compact body at or above this is HARD
#: ``power_symbol_inside_body`` even on the own-net axis. led_single_source's
#: GND glyph is drawn through the LED's emission arrows (4.71 mm²) and
#: window_comparator's VREF sits inside R1 (3.60) — both judged hard; every
#: own-axis pair the judge called none measures ≤ 1.96 (a GND at a LED's
#: cathode) or 1.51 (an LM358's V+/V- stub).
_OWN_AXIS_GLYPH_INSIDE_BODY_HARD_MM2 = 3.0


# SR-1289/SR-1802: the caption ruler's geometry — "is this wire drawn THROUGH the
# caption" — lives in :mod:`caption_ruler`, which owns its census and its
# tiering note. ``pair_classify`` imports it from there.


def _bbox_eclipse_fraction(
    a_bbox: tuple[float, float, float, float],
    b_bbox: tuple[float, float, float, float],
    overlap_area: float,
) -> float:
    """Fraction of the SMALLER of the two bboxes covered by the overlap —
    max over both texts of "how much of me is obscured". Clamped to [0, 1]."""
    def _area(bb: tuple[float, float, float, float]) -> float:
        return max(0.0, bb[2] - bb[0]) * max(0.0, bb[3] - bb[1])

    smaller = min(_area(a_bbox), _area(b_bbox))
    if smaller <= 0.0:
        return 0.0
    return min(1.0, overlap_area / smaller)


@dataclass(frozen=True)
class CriticalAttach:
    """A "place these near each other" relationship for an impedance-
    critical part: a decoupler ↔ the power pin it bypasses, or a crystal /
    oscillator (and its load caps) ↔ the OSC pins.

    The two points are pre-resolved world coords; the scorer just measures
    the gap and flags it above :attr:`threshold_mm`. Built by
    :func:`derive_critical_attachments` from a spec + a pin map, and fed
    into :func:`score_pool` / :func:`score_schematic`. Default-absent so
    bare-pool scoring is byte-identical to before.
    """
    comp_ref: str
    anchor_ref: str
    comp_point: tuple[float, float]
    anchor_point: tuple[float, float]
    threshold_mm: float
    tier: Tier
    klass: str  # "decoupler" | "oscillator" | "load_cap"


# ----------------------------------------------------------------
# Data model
# ----------------------------------------------------------------


@dataclass(frozen=True)
class Violation:
    """One classified boundary violation.

    ``items`` is the tuple of obstacle UUIDs involved (always 2 for
    pairwise; LETHAL pin-merges could later carry 3). ``location`` is
    a representative ``(x, y)`` for the violation — the centroid of
    the overlap rectangle for pairwise overlaps.
    """
    tier: Tier
    kind: ViolationKind
    items: tuple[str, ...]
    overlap_area_mm2: float
    location: tuple[float, float]
    description: str

    def to_dict(self) -> dict:
        return {
            "tier": self.tier.name,
            "kind": self.kind.value,
            "items": list(self.items),
            "overlap_area_mm2": round(self.overlap_area_mm2, 4),
            "location": [round(self.location[0], 3), round(self.location[1], 3)],
            "description": self.description,
        }


@dataclass
class BoundaryScore:
    """Per-tier violation buckets + summary helpers.

    Use :meth:`lex_tuple` as the accept criterion when evaluating
    candidate moves. A move improves the score iff
    ``move_score.lex_tuple() < before_score.lex_tuple()`` —
    Python's tuple comparison gives lexicographic by default, which
    is the tier-strict-improvement contract we want.
    """
    lethal: list[Violation] = field(default_factory=list)
    hard: list[Violation] = field(default_factory=list)
    soft: list[Violation] = field(default_factory=list)
    cosmetic: list[Violation] = field(default_factory=list)

    def lex_tuple(self) -> tuple[int, int, int, int]:
        return (len(self.lethal), len(self.hard), len(self.soft), len(self.cosmetic))

    def total_violations(self) -> int:
        return sum(self.lex_tuple())

    def all(self) -> Iterator[Violation]:
        yield from self.lethal
        yield from self.hard
        yield from self.soft
        yield from self.cosmetic

    def to_dict(self) -> dict:
        return {
            "summary": {
                "lethal": len(self.lethal),
                "hard": len(self.hard),
                "soft": len(self.soft),
                "cosmetic": len(self.cosmetic),
                "total": self.total_violations(),
            },
            "violations": {
                "lethal": [v.to_dict() for v in self.lethal],
                "hard": [v.to_dict() for v in self.hard],
                "soft": [v.to_dict() for v in self.soft],
                "cosmetic": [v.to_dict() for v in self.cosmetic],
            },
        }

    def write_json(self, path: Path) -> None:
        path.write_text(json.dumps(self.to_dict(), indent=2))

    def append(self, violation: Violation) -> None:
        bucket = {
            Tier.LETHAL: self.lethal,
            Tier.HARD: self.hard,
            Tier.SOFT: self.soft,
            Tier.COSMETIC: self.cosmetic,
        }[violation.tier]
        bucket.append(violation)


# ----------------------------------------------------------------
# Geometry helpers
# ----------------------------------------------------------------


# SR-2369 / SR-2400: one overlap primitive for the scorer AND the emitter. A bbox
# touch whose shared edge comes out of two different float sums is 0 or
# ~1.4e-14 mm wide depending on where on the page it sits; ``bbox_touch`` reads
# anything at or under ``TOUCH_TOL_MM`` (1e-6 mm, both axes) as a touch, so no
# pair verdict, ink sum or move veto depends on the frame. The private names stay
# because ~20 modules import them from here.
_TOUCH_TOL_MM = TOUCH_TOL_MM
_overlap_rect = overlap_rect
_overlap_area = overlap_area
# SR-2369's name for the scorer's pair gate; now the same function.
_pair_overlap_area = overlap_area


def _overlap_center(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> tuple[float, float]:
    """Centroid of the overlap rectangle. Used as the violation's
    ``location`` — the spot a reviewer should look at first."""
    rect = _overlap_rect(a, b)
    if rect is None:
        # Caller filtered out non-overlapping pairs already; fall back
        # to bbox-a centre so the caller still gets a usable coord.
        return ((a[0] + a[2]) / 2.0, (a[1] + a[3]) / 2.0)
    return ((rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0)


def _wire_endpoints(wire: Obstacle) -> Optional[tuple[tuple[float, float], tuple[float, float]]]:
    """Recover ``(a, b)`` endpoints from a thin WIRE_SEGMENT bbox.

    The factory at :func:`make_wire_obstacle` pads 1D segments to ~0.1
    mm thickness, so the longer axis is the segment length and the
    midpoint of the thin axis is the wire's x or y. Returns None for
    diagonal or point-like wires (out of scope — emitter is Manhattan).
    """
    x0, y0, x1, y1 = wire.bbox
    w = x1 - x0
    h = y1 - y0
    if w < 0.2 and h >= 0.2:
        xm = (x0 + x1) / 2.0
        return ((xm, y0), (xm, y1))
    if h < 0.2 and w >= 0.2:
        ym = (y0 + y1) / 2.0
        return ((x0, ym), (x1, ym))
    return None
