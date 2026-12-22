"""Crystal/oscillator + load-caps motif (migration Step 5).

Wraps the proven ``sch/oscillator_template.py`` (detect + canonical-arrangement
emit) behind the `Primitive` protocol — the general placer/router can't
reconstruct the oscillator (two OSC legs that must route disjoint past the load
caps), which is why this motif owns the residual ``wire_through_body`` HARDs in
the sample runs. Reuse over reimplementation: the geometry is mature; this layer
just adapts it to the IR.
"""

from __future__ import annotations

from dataclasses import replace

from ..ir import LocalLayout, PinRef, WireSeg
from .primitive import Match, Primitive, TemplateContext, register


class OscillatorPrimitive:
    """Crystal + 2 load caps drawn as the idiomatic group at the OSC pins."""

    name = "oscillator"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        from ...sch.oscillator_template import detect_oscillator_motifs

        out: list[Match] = []
        for motif in detect_oscillator_motifs(ctx.circuit, ctx.catalog):
            members = [motif.crystal_ref, motif.cap_in_ref, motif.cap_out_ref]
            if motif.damp_r_ref is not None:
                members.append(motif.damp_r_ref)   # SR-395 series damping R
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(motif.chip_ref, motif.xtal_in_pin),
                member_refs=tuple(members),
                meta={"motif": motif},
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        from ...sch.oscillator_template import emit_oscillator

        motif = match.meta["motif"]
        chip = ctx.part_at.get(motif.chip_ref)
        if chip is None:
            return LocalLayout()
        posed = self._case_pad(motif, chip, ctx)
        if posed is not None:
            return posed
        em = emit_oscillator(motif, chip, ctx.catalog, ctx.pin_world, ctx.symbol_of)
        if em is None:
            return LocalLayout()
        # The XTAL net wires are drawn verbatim by the template; tag them with a
        # motif-scoped net name (which exact xtal net each segment carries isn't
        # tracked by the emission, and isn't needed for scoring).
        netname = f"XTAL:{motif.chip_ref}"
        wires = [WireSeg(a=a, b=b, net=netname) for (a, b) in em.wires]
        return LocalLayout(
            placed_parts=dict(em.positions),
            wires=wires,
            handled_nets=frozenset(em.handled_nets),
        )

    def _case_pad(self, motif, chip, ctx):
        """The SR-3000 pose of a crystal with a grounded case pad on a left / right
        edge; ``None`` for a two-pad crystal and when that pose does not fit."""
        from ...sch.geometry import body_world_bbox
        from ...sch.oscillator_case_pad import pose_case_pad

        refs = [motif.crystal_ref, motif.cap_in_ref, motif.cap_out_ref]
        if motif.damp_r_ref is not None:
            refs.append(motif.damp_r_ref)
        parts = {r: replace(ctx.part_at[r], symbol=ctx.symbol_of(r))
                 for r in refs if r in ctx.part_at and ctx.symbol_of(r)}
        if len(parts) < len(refs) or len(ctx.catalog.pin_numbers(parts[refs[0]].symbol)) <= 2:
            return None
        drawn = [(min(w.a[0], w.b[0]) - 0.3, min(w.a[1], w.b[1]) - 0.3,
                  max(w.a[0], w.b[0]) + 0.3, max(w.a[1], w.b[1]) + 0.3)
                 for w in ctx.wires_so_far]
        for ref, part in sorted(ctx.part_at.items()):
            # A free two-pin part is not counted: the place stage moves it off this group.
            if ref not in ctx.placed_so_far and len(
                    ctx.catalog.pin_numbers(ctx.symbol_of(ref))) <= 2:
                continue
            xy, rot = ctx.placed_so_far.get(ref, (part.at_mm, part.rotation_deg))
            drawn.append(body_world_bbox(replace(part, at_mm=xy, rotation_deg=rot),
                                         ctx.symbol_of(ref), ctx.catalog))
        pose = pose_case_pad(motif, chip, parts, ctx.catalog, ctx.pin_world, ctx.circuit,
                             drawn_boxes=drawn)
        if pose is None:
            return None
        handled = {motif.xtal_in_net, motif.xtal_out_net}
        if motif.damp_chip_net is not None:
            handled.add(motif.damp_chip_net)
        return LocalLayout(
            placed_parts=pose.positions, placed_mirror=pose.mirrors,
            wires=[WireSeg(a=a, b=b, net=net) for a, b, net in pose.wires],
            reserved=(pose.box,),
            handled_nets=frozenset(handled), annotation_hints=pose.hints)


_oscillator: Primitive = register(OscillatorPrimitive())
