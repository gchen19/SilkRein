// Stage 2: gridless tightening. Tracks become strings between vertices; every vertex is pulled to shorten
// its net as long as exact clearances hold and the ground pour stays in one piece.
#pragma once
#include "grid.hpp"
struct Copper { struct S { P2 a, b; double w; int l, net, sa, sb; }; struct Vi { P2 p; double d, h; int net, st; }; vector<S> seg; vector<Vi> via; };
// unit steps -> straight segments; branch points, vias and pads break a segment
inline Copper toCopper(Grid& G, const vector<Grid::Route>& R) {
  Copper C; Board& B = G.B; int N = G.N;
  for (int n : G.live) { auto& E = R[n].e; if (E.empty()) continue; Cls& c = B.cls[B.nets[n].cls]; G.table(E); vector<char> used(E.size(), 0);
    auto skip = [&](Ed e) { return G.acc[e.first] && G.acc[e.first] == G.acc[e.second]; };
    for (size_t i = 0; i < E.size(); i++) { if (E[i].first / N != E[i].second / N) { C.via.push_back({G.pos(E[i].first), c.vd, c.vh, n, E[i].first % N}); used[i] = 1; } else if (skip(E[i])) used[i] = 1; }
    for (size_t i = 0; i < E.size(); i++) if (!used[i]) { used[i] = 1; int end[2] = {E[i].first, E[i].second}, d = end[1] - end[0];
      for (int s = 0; s < 2; s++) { int dir = s ? d : -d; for (;;) { int k = G.nid[end[s]], nx = -1; if (G.adjS[k + 1] - G.adjS[k] != 2 || G.acc[end[s]]) break; for (int q = G.adjS[k]; q < G.adjS[k + 1]; q++) { int e = G.adj[q]; if (used[e]) continue; int o = E[e].first == end[s] ? E[e].second : E[e].first; if (o - end[s] == dir) nx = e; } if (nx < 0) break; used[nx] = 1; end[s] += dir; } }
      C.seg.push_back({G.pos(end[0]), G.pos(end[1]), c.w, end[0] / N, n, end[0], end[1]}); } }
  return C; }

struct Relax { Board& B; Grid& G; const double eps = .0006;
  struct Vx { P2 p; int net, pad; bool via, fixed; vector<int> e; }; struct Eg { int u, v, l, net; bool on; };
  vector<Vx> V; vector<Eg> E; vector<int> vias; bool freezeB = false;
  Relax(Board& b, Grid& g) : B(b), G(g) {}
  int other(int e, int v) const { return E[e].u == v ? E[e].v : E[e].u; }
  double w(int net) const { return B.cls[B.nets[net].cls].w; }
  double dep(const Vx& v) const { return min(w(v.net) / 2, B.pads[v.pad].minHalf() * .5); }
  void build(const Copper& C) { V.clear(); E.clear(); vias.clear(); map<pair<int, int>, int> at; int N = G.N;
    auto padOf = [&](int s, int n) { int a = G.acc[s]; return a && B.pads[a - 1].net == n ? a - 1 : -1; };
    for (auto& v : C.via) { int pd = max(padOf(v.st, v.net), padOf(v.st + N, v.net)); at[{v.net, v.st}] = V.size(); vias.push_back(V.size()); V.push_back({v.p, v.net, pd, true, false, {}}); }
    auto vert = [&](int s, int n, P2 p) { auto k = at.find({n, s % N}); int pd = padOf(s, n); if (k != at.end() && pd < 0) return k->second; if (pd >= 0) { V.push_back({p, n, pd, false, false, {}}); return int(V.size()) - 1; }
      pair<int, int> key{n, s + 2 * N}; auto q = at.find(key); if (q != at.end()) return q->second; at[key] = V.size(); V.push_back({p, n, -1, false, false, {}}); return int(V.size()) - 1; };
    for (auto& s : C.seg) { int u = vert(s.sa, s.net, s.a), v = vert(s.sb, s.net, s.b), i = E.size(); E.push_back({u, v, s.l, s.net, true}); V[u].e.push_back(i); V[v].e.push_back(i); }
    for (auto& v : V) if (!v.via && v.pad < 0 && v.e.size() == 1) v.fixed = true; }
  bool trackOk(int n, int l, P2 a, P2 b) const { int k = B.nets[n].cls; const Cls& c = B.cls[k]; double hw = c.w / 2, R = hw + 1.2; double x0 = min(a.x, b.x) - R, x1 = max(a.x, b.x) + R, y0 = min(a.y, b.y) - R, y1 = max(a.y, b.y) + R;
    for (auto& e : E) { if (!e.on || e.l != l || e.net == n) continue; P2 p = V[e.u].p, q = V[e.v].p; if ((p.x < x0 && q.x < x0) || (p.x > x1 && q.x > x1) || (p.y < y0 && q.y < y0) || (p.y > y1 && q.y > y1)) continue; if (segSeg(a, b, p, q) < hw + w(e.net) / 2 + B.clear(k, B.nets[e.net].cls) + eps) return false; }
    for (int v : vias) { const Vx& t = V[v]; if (t.net == n || t.p.x < x0 || t.p.x > x1 || t.p.y < y0 || t.p.y > y1) continue; const Cls& d = B.cls[B.nets[t.net].cls]; if (ptSeg(t.p, a, b) < hw + max(d.vd / 2 + max(c.clr, d.clr), d.vh / 2 + B.holeClr) + eps) return false; }
    for (auto& p : B.pads) { if (p.net == n) continue; double r = p.rad(); if (p.p.x + r < x0 || p.p.x - r > x1 || p.p.y + r < y0 || p.p.y - r > y1) continue; double pc = max(max(p.clr, c.clr), p.net > 0 ? B.cls[B.nets[p.net].cls].clr : 0.);
      if ((p.layers >> l & 1) && p.seg(a, b) < hw + pc + eps) return false; if (p.drill > 0 && ptSeg(p.p, a, b) - p.drill / 2 < hw + B.holeClr + eps) return false; }
    return B.edgeDist(a, b) >= B.edgeClr + hw + eps; }
  bool viaOk(int self, P2 q) const { int n = V[self].net, k = B.nets[n].cls; const Cls& c = B.cls[k];
    for (auto& e : E) { if (!e.on || e.net == n) continue; int m = B.nets[e.net].cls; if (ptSeg(q, V[e.u].p, V[e.v].p) < w(e.net) / 2 + max(c.vd / 2 + B.clear(k, m), c.vh / 2 + B.holeClr) + eps) return false; }
    for (int v : vias) if (v != self) { const Vx& t = V[v]; const Cls& d = B.cls[B.nets[t.net].cls]; double g = len(t.p - q); if (g < (c.vh + d.vh) / 2 + B.holeHole + eps) return false; if (t.net != n && g < max((c.vd + d.vd) / 2 + max(c.clr, d.clr), max(c.vh + d.vd, c.vd + d.vh) / 2 + B.holeClr) + eps) return false; }
    for (auto& p : B.pads) { double g = p.drill > 0 ? len(p.p - q) - p.drill / 2 : 1e9; if (g < c.vh / 2 + B.holeHole + eps) return false; if (p.net == n) continue; double pc = max(max(p.clr, c.clr), p.net > 0 ? B.cls[B.nets[p.net].cls].clr : 0.); if (p.sd(q) < max(c.vd / 2 + pc, c.vh / 2 + B.holeClr) + eps || g < c.vd / 2 + B.holeClr + eps) return false; }
    return B.inside(q) && B.edgeDist(q, q) >= B.edgeClr + c.vd / 2 + eps; }
  double local(int v, P2 q) const { double s = 0; for (int e : V[v].e) s += len(V[other(e, v)].p - q); return s; }
  bool onB(int v) const { if (V[v].via) return true; for (int e : V[v].e) if (E[e].l == G.zoneLayer) return true; return false; }
  bool legal(int v, P2 q) const { if (V[v].via && !viaOk(v, q)) return false; for (int e : V[v].e) if (!trackOk(V[v].net, E[e].l, V[other(e, v)].p, q)) return false; return true; }
  bool shift(int v, P2 q, double minGain) { if (local(v, q) > local(v, V[v].p) - minGain || !legal(v, q)) return false; V[v].p = q; return true; }
  bool pull(int v) { Vx& x = V[v]; if (x.fixed || x.e.empty() || (freezeB && onB(v))) return false; bool ch = false;
    if (x.pad >= 0) { P2 d{0, 0}; for (int e : x.e) { P2 t = V[other(e, v)].p - x.p; double L = len(t); if (L > 1e-9) d = d + t * (1 / L); } P2 goal = x.e.size() == 1 ? V[other(x.e[0], v)].p : x.p + d * .3; const Pad& p = B.pads[x.pad]; P2 q = p.nearest(goal, dep(x));
      for (double t : {1., .5, .2, .05}) if (shift(v, x.p + (q - x.p) * t, 1e-5)) return true; return false; }
    if (!x.via && x.e.size() == 2) { int e0 = x.e[0], e1 = x.e[1], a = other(e0, v), c = other(e1, v); if (a == c) return false; P2 A = V[a].p, C = V[c].p;
      if (trackOk(x.net, E[e0].l, A, C)) { auto& ce = V[c].e; E[e1].on = false; ce.erase(std::find(ce.begin(), ce.end(), e1)); ce.push_back(e0); (E[e0].u == v ? E[e0].u : E[e0].v) = c; x.e.clear(); x.fixed = true; return true; }
      P2 d = C - A; double L = dot(d, d), t = L > 0 ? max(0., min(1., dot(x.p - A, d) / L)) : 0; P2 q = A + d * t;
      for (double s : {.7, .35, .15, .05, .015}) if (shift(v, x.p + (q - x.p) * s, 2e-4)) { ch = true; break; }
      // cut the corner: the vertex becomes two
      A = V[a].p; C = V[c].p; double la = len(A - x.p), lc = len(C - x.p); for (double s : {.5, .25, .1}) { double m = s * min(la, lc) * 1.0; if (m < .02) break; P2 q1 = x.p + (A - x.p) * (m / la), q2 = x.p + (C - x.p) * (m / lc); if (2 * m - len(q1 - q2) < 1e-3) break; if (!trackOk(x.net, E[e0].l, q1, q2)) continue;
        int nv = V.size(), ne = E.size(), net = x.net, l = E[e0].l; x.p = q1; auto& xe = x.e; xe.erase(std::find(xe.begin(), xe.end(), e1)); xe.push_back(ne); (E[e1].u == v ? E[e1].u : E[e1].v) = nv; V.push_back({q2, net, -1, false, false, {e1, ne}}); E.push_back({v, nv, l, net, true}); return true; }
      return ch; }
    P2 d{0, 0}; for (int e : x.e) { P2 t = V[other(e, v)].p - x.p; double L = len(t); if (L > 1e-9) d = d + t * (1 / L); } double L = len(d); if (L < 1e-3) return false; d = d * (1 / L);
    for (double s : {2., 1., .5, .2, .08, .03, .01}) if (shift(v, x.p + d * s, s * .02)) return true;
    // blocked straight on: slide along the obstacle
    for (double s : {.5, .1, .03}) for (double sg : {1., -1.}) { P2 k{d.x * .5 - sg * d.y * .866, d.y * .5 + sg * d.x * .866}; if (shift(v, x.p + k * s, s * .02)) return true; }
    return false; }
  // is every ground pad and via still on one connected piece of copper?
  bool pourOk() { if (!G.zone) return true; int z = G.zoneNet, zl = G.zoneLayer; fill(G.cP.begin(), G.cP.end(), 0); auto capsule = [&](P2 a, P2 b, double r) { int x0 = max(0, int((min(a.x, b.x) - r - G.o.x) / G.h)), x1 = min(G.W - 1, int((max(a.x, b.x) + r - G.o.x) / G.h) + 1), y0 = max(0, int((min(a.y, b.y) - r - G.o.y) / G.h)), y1 = min(G.H - 1, int((max(a.y, b.y) + r - G.o.y) / G.h) + 1);
        for (int y = y0; y <= y1; y++) for (int x = x0; x <= x1; x++) if (ptSeg(G.pos(y * G.W + x), a, b) < r) G.cP[y * G.W + x] = 1; };
    double m = G.zone->minth / 2 + G.mPour; for (auto& e : E) if (e.on && e.l == zl && e.net != z) capsule(V[e.u].p, V[e.v].p, w(e.net) / 2 + G.zclr(B.nets[e.net].cls) + m);
    for (int v : vias) if (V[v].net != z) { const Cls& c = B.cls[B.nets[V[v].net].cls]; capsule(V[v].p, V[v].p, max(c.vd / 2 + max(c.clr, G.zclr(-1)), c.vh / 2 + B.holeClr) + m); }
    G.pourDirty = true; G.relabel(); map<int, int> el; vector<int> uf(V.size() + B.pads.size()); for (size_t i = 0; i < uf.size(); i++) uf[i] = i; function<int(int)> f = [&](int i) { while (uf[i] != i) i = uf[i] = uf[uf[i]]; return i; };
    auto lb = [&](int c, int i) { int L = G.lab[c]; if (!L) return; auto k = el.find(L); if (k == el.end()) el[L] = i; else uf[f(i)] = f(k->second); };
    for (auto& e : E) if (e.on && e.net == z) uf[f(e.u)] = f(e.v); for (size_t i = 0; i < V.size(); i++) if (V[i].net == z && (V[i].via || !V[i].e.empty())) { if (V[i].pad >= 0) uf[f(i)] = f(V.size() + V[i].pad); if (V[i].via || (V[i].fixed && onB(i))) lb(G.cellOf(V[i].p), i); }
    for (int p : B.nets[z].pads) if (B.pads[p].layers >> zl & 1) lb(G.cellOf(B.pads[p].p), V.size() + p); set<int> roots; for (int p : B.nets[z].pads) roots.insert(f(V.size() + p)); return roots.size() == 1; }
  void run(const Copper& C, double end) { build(C); freezeB = false; if (!pourOk()) freezeB = true; auto sV = V; auto sE = E; double last = length();
    for (int it = 0; it < 400 && now() < end; it++) { sV = V; sE = E; bool ch = false; for (size_t i = 0; i < V.size(); i++) ch |= pull(i); if (!freezeB && !pourOk()) { V = sV; E = sE; freezeB = true; continue; } double L = length(); if (!ch || (it % 10 == 9 && last - L < .02)) break; if (it % 10 == 9) last = L; } }
  double length() const { double l = 0; for (auto& e : E) if (e.on) l += len(V[e.u].p - V[e.v].p); return l; }
  int nvias() const { return vias.size(); }
  Copper out() const { Copper C; for (auto& e : E) if (e.on && len(V[e.u].p - V[e.v].p) > 1e-6) C.seg.push_back({V[e.u].p, V[e.v].p, w(e.net), e.l, e.net, 0, 0}); for (int v : vias) { const Cls& c = B.cls[B.nets[V[v].net].cls]; C.via.push_back({V[v].p, c.vd, c.vh, V[v].net, 0}); } return C; }
};
