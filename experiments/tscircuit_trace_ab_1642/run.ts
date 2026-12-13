import { readFileSync, writeFileSync } from "node:fs"
import { SchematicTracePipelineSolver } from "lib/solvers/SchematicTracePipelineSolver/SchematicTracePipelineSolver"
const [inp, out] = process.argv.slice(2)
const problem = JSON.parse(readFileSync(inp!, "utf8"))
const t0 = performance.now()
const solver = new SchematicTracePipelineSolver(problem)
let err: string | undefined
try { solver.solve() } catch (e: any) { err = String(e?.stack ?? e) }
const last = solver.netLabelToTraceSolver ?? solver.inlineNetLabelSolver
const o: any = last?.getOutput?.() ?? {}
writeFileSync(out!, JSON.stringify({
  solved: solver.solved, failed: solver.failed, error: solver.error ?? err,
  ms: performance.now() - t0,
  traces: (o.traces ?? []).map((t: any) => ({ id: t.mspPairId, net: t.userNetId ?? t.globalConnNetId, pins: t.pinIds, path: t.tracePath })),
  labels: (o.netLabelPlacements ?? []).map((l: any) => ({ net: l.netId ?? l.globalConnNetId, text: l.netLabelText, pins: l.pinIds, orientation: l.orientation, anchor: l.anchorPoint, center: l.center, w: l.width, h: l.height })),
  inline: (o.inlineNetLabelPlacements ?? []),
  phaseMs: solver.timeSpentOnPhase,
}))
