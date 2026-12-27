#include "grid.hpp"
#include "relax.hpp"
#include <new>
static double t0;
static void save(const Board& B, const Copper& C, const string& out) {
  string t = B.text; size_t e = t.find_last_of(')'); t.resize(e); char b[400];
  for (auto& s : C.seg) { snprintf(b, sizeof b, "\t(segment (start %.6f %.6f) (end %.6f %.6f) (width %g) (layer \"%s\") (net %d))\n", s.a.x, s.a.y, s.b.x, s.b.y, s.w, s.l ? "B.Cu" : "F.Cu", s.net); t += b; }
  for (auto& v : C.via) { snprintf(b, sizeof b, "\t(via (at %.6f %.6f) (size %g) (drill %g) (layers \"F.Cu\" \"B.Cu\") (net %d))\n", v.p.x, v.p.y, v.d, v.h, v.net); t += b; }
  t += ")\n"; string tmp = out + ".tmp"; { ofstream f(tmp); f << t; } rename(tmp.c_str(), out.c_str()); }
static double envd(const char* k, double d) { auto p = getenv(k); return p ? atof(p) : d; }
int main(int c, char** v) {
  t0 = now(); if (c < 4) { fprintf(stderr, "route <in> <out> <seconds>\n"); return 2; }
  double T = atof(v[3]), end = t0 + max(1., T - max(2., T * .012)); Board B; B.load(v[1]); double h = envd("STEP", .2); Grid G(B, h); G.viaMM = envd("VIA", 30); G.rnd = Rng(int(envd("SEED", 1)));
  printf("%zu pads, %zu nets to route, %zu classes, grid %dx%d step %g, %.2fs\n", B.pads.size(), G.live.size(), B.cls.size(), G.W, G.H, h, now() - t0);
  // each net alone: one that cannot be joined on the empty board gets a narrower track
  G.relabel(); for (int n : G.live) for (int t = 0; t < 4 && !G.reconnect(n, G.viaMM, 0, nullptr); t++) { Cls q = B.cls[B.nets[n].cls]; q.w = max(B.minW, q.w * .7); printf("net %d fails alone, width -> %g\n", n, q.w); Grid::Route z; for (int m : G.live) G.R[m] = z; B.setCls(B.nets[n], q); double vm = G.viaMM; G.~Grid(); new (&G) Grid(B, h); G.viaMM = vm; G.relabel(); }
  for (int n : G.live) { G.measure(n); } double alone = 0; for (int n : G.live) alone += G.R[n].len; printf("alone on the empty board: %.1f mm, %.2fs\n", alone, now() - t0);
  // first legal state: shortest nets first, each around the ones before
  vector<int> ord = G.live; sort(ord.begin(), ord.end(), [&](int a, int b) { return (a == G.zoneNet) != (b == G.zoneNet) ? b == G.zoneNet : G.R[a].len < G.R[b].len; });
  for (int n : ord) G.R[n].e.clear(); G.rebuildStamps(); for (int n : ord) { G.reconnect(n, G.viaMM, 0, nullptr); G.commit(n); G.refresh(n); }
  auto rep = [&](const char* w) { int o = 0, vi = 0; double l = 0; for (int n : G.live) o += G.R[n].open, vi += G.R[n].vias, l += G.R[n].len; printf("%-8s %7.1fs open %d vias %d len %.1f\n", w, now() - t0, o, vi, l); fflush(stdout); };
  rep("greedy"); auto best = G.R; double bc = G.cost(); save(B, toCopper(G, best), v[2]);
  // several cold starts, the better half goes on, the last one is cooled down slowly
  double gridEnd = t0 + (end - t0) * envd("GRIDF", .98), start = now(), span = gridEnd - start, lastSave = now(); long it = 0, ac = 0; bool dirty = false;
  struct St { vector<Grid::Route> R; double c; }; vector<St> elite; double keepWithin = 15;
  auto anneal = [&](St& s, double from, double to, double secs) { double b = now(), e = min(gridEnd, b + secs); G.R = s.R; G.rebuildStamps(); vector<Grid::Route> low = G.R; double lc = G.cost();
    while (now() < e) { double Tm = from * pow(to / from, (now() - b) / (e - b)); bool k = G.step(Tm, false); ac += k; it++; if (!k) continue; double cst = G.cost(); if (cst < lc - 1e-6) lc = cst, low = G.R; if (cst < bc - 1e-6) bc = cst, best = G.R, dirty = true;
      if (cst < bc + keepWithin) { bool seen = false; for (auto& x : elite) seen |= fabs(x.c - cst) < .3; if (!seen) { elite.push_back({G.R, cst}); sort(elite.begin(), elite.end(), [](const St& x, const St& y) { return x.c < y.c; }); if (elite.size() > 24) elite.pop_back(); while (elite.back().c > bc + keepWithin) elite.pop_back(); } }
      if (dirty && now() - lastSave > 5) { save(B, toCopper(G, best), v[2]); lastSave = now(); dirty = false; } }
    s.c = lc; s.R = low; printf("T %.1f-%.1f it %ld now %.1f low %.1f best %.1f ", from, to, it, G.cost(), lc, bc); rep("anneal"); };
  double Ta = envd("T0", 20), Tb = envd("TB", 8), Tc = envd("TC", 2), Td = envd("T1", .4); int starts = int(envd("STARTS", 2)); vector<St> pop(starts, {G.R, G.cost()});
  auto cull = [&](int k) { sort(pop.begin(), pop.end(), [](const St& x, const St& y) { return x.c < y.c; }); if ((int)pop.size() > k) pop.resize(k); };
  for (auto& s : pop) anneal(s, Ta, Tb, span * .45 / starts); cull(max(1, starts / 2)); for (auto& s : pop) anneal(s, Tb, Tc, span * .25 / pop.size()); cull(1); anneal(pop[0], Tc, Td, gridEnd - now());
  G.R = best; G.rebuildStamps(); rep("grid"); printf("%ld its, %ld kept; searches (hard, soft, pour net hard, soft):", it, ac); for (int i = 0; i < 4; i++) printf(" %ld (%ld failed) %.1fM cells;", G.calls[i], G.fails[i], G.stat[i] / 1e6); puts(""); G.kinds();
  // tighten the best few and keep the shortest
  Copper C = toCopper(G, best); save(B, C, v[2]); double sc = 1e18; elite.insert(elite.begin(), {best, bc});
  for (auto& e : elite) { if (now() > end) break; Relax X(B, G); X.run(toCopper(G, e.R), end); double c = X.length() + G.viaMM * X.nvias(); printf("tightened %.1f -> %.1f\n", e.c, c); if (c < sc) sc = c, C = X.out(); }
  save(B, C, v[2]); double L = 0; for (auto& s : C.seg) L += len(s.a - s.b); printf("done %.1fs len %.1f vias %zu\n", now() - t0, L, C.via.size());
}
