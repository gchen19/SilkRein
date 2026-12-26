// Stage 1: grid maze search + ruin-and-recreate (rip a few branches, reroute, keep if cheaper).
#pragma once
#include "board.hpp"
typedef uint32_t u32; typedef uint16_t u16; typedef int16_t i16;
typedef pair<int, int> Ed;  // two grid states; a via when they differ in layer
inline double now() { using namespace chrono; return duration<double>(steady_clock::now().time_since_epoch()).count(); }
struct Rng { uint64_t s; explicit Rng(uint64_t x) : s(x * 0x9E3779B97F4A7C15ull + 1) {} uint64_t next() { s ^= s << 13; s ^= s >> 7; s ^= s << 17; return s; }
  double u() { return (next() >> 11) * (1.0 / 9007199254740992.0); } int n(int k) { return int(u() * k); } double lu(double a, double b) { return a * pow(b / a, u()); } };

struct Grid {
  Board& B; double h, mDyn, mStat, mPour; int W, H, N; P2 o; Rng rnd{1};
  int K, V, zoneNet = 0, zoneLayer = -1; const Zone* zone = nullptr;
  vector<int> viaKind; vector<Cls> vk;               // via kind of a class
  vector<vector<i16>> oT, oV; vector<i16> oP;         // static owner: 0 free, n = only net n may use it, -1 nobody
  struct Occ { i16 o; u16 c; }; vector<vector<Occ>> cT; vector<vector<u16>> cV; vector<u16> cP; // how many routed nodes forbid this cell
  vector<i16> acc;                                    // pad+1 whose copper accepts a track end here
  vector<vector<int>> padAcc;
  struct Row { int dy, x; }; typedef vector<Row> Disc;
  vector<vector<Disc>> dTT, dTV, dVT, dVV; vector<Disc> dTP, dVP;
  struct Route { vector<Ed> e; double len = 0; int vias = 0, open = 0; };
  vector<Route> R; vector<int> live;                  // nets to route
  vector<int> lab; int labMain = 0, labN = 0; bool pourDirty = true;
  double viaMM = 10, openMM = 2000;

  int st(int l, int x, int y) const { return l * N + y * W + x; }
  P2 pos(int s) const { s %= N; return {o.x + (s % W) * h, o.y + (s / W) * h}; }
  Disc disc(double r) { Disc d; int k = int(r / h) + 1; for (int dy = -k; dy <= k; dy++) { double q = r * r - dy * h * dy * h; if (q <= 0) continue; int x = int(ceil(sqrt(q) / h - 1e-6)) - 1; if (x >= 0) d.push_back({dy, x}); } return d; }

  Grid(Board& b, double step) : B(b), h(step) {
    mDyn = .008 * (h / .1) * (h / .1); mStat = .0105 * (h / .1) * (h / .1); mPour = .004 + .018 * (h / .2) * (h / .2);
    auto phase = [&](bool y) { map<int, int> v; for (auto& p : B.pads) v[int(floor(fmod(y ? p.p.y : p.p.x, h) * 1000 + .5)) % int(h * 1000 + .5)]++; int bk = 0, bv = 0; for (auto& k : v) if (k.second > bv) bv = k.second, bk = k.first; return bk / 1000.; };
    o.x = floor(B.lo.x / h) * h + phase(false); o.y = floor(B.lo.y / h) * h + phase(true); W = int((B.hi.x - o.x) / h) + 1; H = int((B.hi.y - o.y) / h) + 1; N = W * H;
    K = B.cls.size(); for (auto& c : B.cls) { size_t i = 0; while (i < vk.size() && (vk[i].vd != c.vd || vk[i].vh != c.vh || vk[i].clr != c.clr)) i++; if (i == vk.size()) vk.push_back(c); viaKind.push_back(i); } V = vk.size();
    for (auto& z : B.zones) if (!zone) { zone = &z; zoneNet = z.net; zoneLayer = z.layer; }
    oT.assign(K * 2, vector<i16>(N, 0)); oV.assign(V, vector<i16>(N, 0)); oP.assign(N, 0); cT.assign(K * 2, vector<Occ>(N, {0, 0})); cV.assign(V, vector<u16>(N, 0)); cP.assign(N, 0); acc.assign(2 * N, 0); lab.assign(N, 0); shown.resize(B.nets.size());
    statics(); for (int k = 0; k < K * 2; k++) for (int c = 0; c < N; c++) cT[k][c].o = oT[k][c]; discs(); R.resize(B.nets.size()); for (size_t i = 1; i < B.nets.size(); i++) if (B.nets[i].pads.size() > 1) live.push_back(i);
    cell.assign(2 * N, 0); tver.assign(2 * N, 0); hver.assign(N, 0); for (auto& v : markT) v.assign(0, 0); markT.assign(K * 2, vector<u32>(N, 0)); markV.assign(V, vector<u32>(N, 0)); nid.assign(2 * N, 0); }

  static void own(i16& c, int n) { if (c == 0) c = n; else if (c != n) c = -1; }
  double zclr(int k) const { return max(max(zone->clr, B.cls[B.nets[zoneNet].cls].clr), k < 0 ? 0. : B.cls[k].clr); }
  void statics() {
    padAcc.assign(B.pads.size(), {});
    for (size_t pi = 0; pi < B.pads.size(); pi++) { const Pad& p = B.pads[pi]; int pc = p.net > 0 ? B.nets[p.net].cls : 0, pn = p.net; double rad = p.rad() + 2;
      int x0 = max(0, int((p.p.x - rad - o.x) / h)), x1 = min(W - 1, int((p.p.x + rad - o.x) / h) + 1), y0 = max(0, int((p.p.y - rad - o.y) / h)), y1 = min(H - 1, int((p.p.y + rad - o.y) / h) + 1);
      double pclr = max(p.clr, pn > 0 ? B.cls[pc].clr : 0.);
      for (int y = y0; y <= y1; y++) for (int x = x0; x <= x1; x++) { P2 q = pos(y * W + x); int c = y * W + x; double d = p.sd(q), dh = p.drill > 0 ? len(q - p.p) - p.drill / 2 : 1e9;
        for (int l = 0; l < 2; l++) for (int k = 0; k < K; k++) if ((p.layers >> l & 1 && d < B.cls[k].w / 2 + max(pclr, B.cls[k].clr) + mStat) || dh < B.cls[k].w / 2 + B.holeClr + mStat) own(oT[k * 2 + l][c], pn);
        for (int k = 0; k < V; k++) { if (d < max(vk[k].vd / 2 + max(pclr, vk[k].clr), vk[k].vh / 2 + B.holeClr) + mStat || dh < vk[k].vd / 2 + B.holeClr + mStat) own(oV[k][c], pn); if (dh < vk[k].vh / 2 + B.holeHole + .002) oV[k][c] = -1; }
        if (zone && ((p.layers >> zoneLayer & 1 && d < max(pclr, zclr(-1)) + zone->minth / 2 + mPour) || dh < B.holeClr + zone->minth / 2 + mPour)) own(oP[c], pn);
      }
      for (int l = 0; l < 2; l++) if (p.layers >> l & 1 && pn > 0) { double w = B.cls[pc].w, dep = min(w / 2, p.minHalf() * .5); for (int y = y0; y <= y1; y++) for (int x = x0; x <= x1; x++) { int s = st(l, x, y); if (p.sd(pos(s)) <= -dep + 1e-9) { acc[s] = pi + 1; i16 q = oT[pc * 2 + l][s % N]; (void)q; padAcc[pi].push_back(s); } } } }
    for (int y = 0; y < H; y++) for (int x = 0; x < W; x++) { int c = y * W + x; P2 q = pos(c); double d = B.inside(q) ? B.edgeDist(q, q) : -1;
      for (int k = 0; k < K; k++) if (d < B.cls[k].w / 2 + B.edgeClr + .002) oT[k * 2][c] = oT[k * 2 + 1][c] = -1;
      for (int k = 0; k < V; k++) if (d < vk[k].vd / 2 + B.edgeClr + .002) oV[k][c] = -1;
      if (zone && (d < B.edgeClr + zone->minth / 2 || !inPoly(zone->poly, q) || polyDist(zone->poly, q) < zone->minth / 2)) oP[c] = -1; } }
  void discs() {
    dTT.assign(K, vector<Disc>(K)); dTV.assign(K, vector<Disc>(V)); dVT.assign(V, vector<Disc>(K)); dVV.assign(V, vector<Disc>(V)); dTP.resize(K); dVP.resize(V);
    auto tv = [&](const Cls& t, const Cls& v) { return t.w / 2 + max(v.vd / 2 + max(t.clr, v.clr), v.vh / 2 + B.holeClr) + mDyn; };
    for (int a = 0; a < K; a++) { for (int b = 0; b < K; b++) dTT[a][b] = disc((B.cls[a].w + B.cls[b].w) / 2 + B.clear(a, b) + mDyn); for (int v = 0; v < V; v++) dTV[a][v] = dVT[v][a] = disc(tv(B.cls[a], vk[v])); if (zone) dTP[a] = disc(B.cls[a].w / 2 + zclr(a) + zone->minth / 2 + mPour); }
    for (int a = 0; a < V; a++) { for (int b = 0; b < V; b++) dVV[a][b] = disc(max(max((vk[a].vd + vk[b].vd) / 2 + max(vk[a].clr, vk[b].clr), (vk[a].vh + vk[b].vh) / 2 + B.holeHole), max(vk[a].vh + vk[b].vd, vk[a].vd + vk[b].vh) / 2 + B.holeClr) + .002);
      if (zone) dVP[a] = disc(max(vk[a].vd / 2 + max(vk[a].clr, zclr(-1)), vk[a].vh / 2 + B.holeClr) + zone->minth / 2 + mPour); } }

  template <class T, class F> void paint(vector<T>& m, const Disc& d, int c, F f) { int x = c % W, y = c / W; for (auto& r : d) { int yy = y + r.dy; if (yy < 0 || yy >= H) continue; int a = max(0, x - r.x), b = min(W - 1, x + r.x); T* p = &m[yy * W]; for (int i = a; i <= b; i++) f(p[i]); } }
  // ---- a net's node table
  vector<int> nodes; vector<u32> nid; vector<int> adjS, adj; vector<char> isVia;
  void table(const vector<Ed>& e) { nodes.clear(); for (auto& k : e) nodes.push_back(k.first), nodes.push_back(k.second); sort(nodes.begin(), nodes.end()); nodes.erase(unique(nodes.begin(), nodes.end()), nodes.end()); for (size_t i = 0; i < nodes.size(); i++) nid[nodes[i]] = i;
    adjS.assign(nodes.size() + 1, 0); adj.assign(e.size() * 2, 0); for (auto& k : e) adjS[nid[k.first] + 1]++, adjS[nid[k.second] + 1]++; for (size_t i = 0; i < nodes.size(); i++) adjS[i + 1] += adjS[i];
    static vector<int> f; f.assign(adjS.begin(), adjS.end()); for (size_t i = 0; i < e.size(); i++) adj[f[nid[e[i].first]]++] = i, adj[f[nid[e[i].second]]++] = i; }
  // The forbidden-area counts follow each net's copper. hide(n) lifts n out of the maps its own search reads;
  // commit(n) brings all maps in line with R[n], touching only what changed.
  struct Shown { vector<int> node, via; bool hidden = false; }; vector<Shown> shown;
  void put(int n, const vector<int>& v, bool isV, int sgn, bool ownMaps, bool otherMaps) { int k = B.nets[n].cls, vi = viaKind[k]; auto f = [&](u16& q) { q += sgn; }; auto fo = [&](Occ& q) { q.c += sgn; };
    for (int s : v) { int l = s / N, c = s % N; for (int j = 0; j < K; j++) if (j == k ? ownMaps : otherMaps) { if (!isV) paint(cT[j * 2 + l], dTT[k][j], c, fo); else for (int q = 0; q < 2; q++) paint(cT[j * 2 + q], dVT[vi][j], c, fo); }
      for (int j = 0; j < V; j++) if (j == vi ? ownMaps : otherMaps) paint(cV[j], isV ? dVV[vi][j] : dTV[k][j], c, f);
      if (otherMaps && zone && n != zoneNet && (isV || l == zoneLayer)) { paint(cP, isV ? dVP[vi] : dTP[k], c, f); pourDirty = true; } } }
  void hide(int n) { auto& S = shown[n]; if (S.hidden) return; S.hidden = true; put(n, S.node, false, -1, true, false); put(n, S.via, true, -1, true, false); }
  void commit(int n) { auto& S = shown[n]; static vector<int> a, b, d; a.clear(); b.clear(); for (auto& e : R[n].e) { a.push_back(e.first); a.push_back(e.second); if (e.first / N != e.second / N) b.push_back(e.first % N); }
    for (auto* v : {&a, &b}) { sort(v->begin(), v->end()); v->erase(unique(v->begin(), v->end()), v->end()); auto& old = v == &a ? S.node : S.via; bool isV = v == &b; d.clear(); set_difference(old.begin(), old.end(), v->begin(), v->end(), back_inserter(d)); put(n, d, isV, -1, !S.hidden, true); d.clear(); set_difference(v->begin(), v->end(), old.begin(), old.end(), back_inserter(d)); put(n, d, isV, 1, !S.hidden, true); if (S.hidden) put(n, *v, isV, 1, true, false); swap(old, *v); }
    S.hidden = false; }
  // ---- pour: pieces KiCad's fill will leave (centre of a min-thickness disc must fit)
  void relabel() { if (!zone || !pourDirty) return; pourDirty = false; struct Run { int a, b, y; }; static vector<Run> r; static vector<int> uf, area; r.clear(); uf.clear(); size_t ps = 0, pe = 0;
    auto find = [&](int i) { while (uf[i] != i) i = uf[i] = uf[uf[i]]; return i; };
    for (int y = 0; y < H; y++) { size_t cs = r.size(), j = ps; const i16* op = &oP[y * W]; const u16* cp = &cP[y * W]; int x = 0;
      while (x < W) { while (x < W && !((op[x] == 0 || op[x] == zoneNet) && cp[x] == 0)) x++; if (x >= W) break; int a = x; while (x < W && (op[x] == 0 || op[x] == zoneNet) && cp[x] == 0) x++;
        int me = r.size(); r.push_back({a, x - 1, y}); uf.push_back(me); while (j < pe && r[j].b < a) j++; for (size_t q = j; q < pe && r[q].a <= x - 1; q++) { int u = find(q), v = find(me); if (u != v) uf[max(u, v)] = min(u, v); } }
      ps = cs; pe = r.size(); }
    area.assign(r.size(), 0); for (size_t i = 0; i < r.size(); i++) area[find(i)] += r[i].b - r[i].a + 1; labMain = 0; int best = 0; for (size_t i = 0; i < r.size(); i++) if (area[i] > best) best = area[i], labMain = i + 1;
    fill(lab.begin(), lab.end(), 0); for (size_t i = 0; i < r.size(); i++) { int f = find(i) + 1; for (int x = r[i].a; x <= r[i].b; x++) lab[r[i].y * W + x] = f; } }
  int labAt(int n, int s) const { return n == zoneNet && s / N == zoneLayer ? lab[s % N] : 0; }
  // ---- components of a net: nodes, then pads, then the pour pieces it touches
  vector<int> uf; int fnd(int i) { while (uf[i] != i) i = uf[i] = uf[uf[i]]; return i; }
  map<int, int> labEl; int nComp;
  void comps(int n) { auto& P = B.nets[n].pads; int nn = nodes.size(); uf.resize(nn + P.size()); for (size_t i = 0; i < uf.size(); i++) uf[i] = i; labEl.clear(); auto un = [&](int a, int b) { uf[fnd(a)] = fnd(b); };
    for (auto& e : R[n].e) un(nid[e.first], nid[e.second]); static vector<int> pidx; pidx.resize(B.pads.size()); for (size_t i = 0; i < P.size(); i++) pidx[P[i]] = nn + i;
    if (n == zoneNet) { labEl[labMain] = uf.size(); uf.push_back(uf.size()); }
    auto lb = [&](int L, int el) { if (!L) return; auto it = labEl.find(L); if (it == labEl.end()) { labEl[L] = uf.size(); uf.push_back(uf.size()); it = labEl.find(L); } un(el, it->second); };
    for (int i = 0; i < nn; i++) { if (int a = acc[nodes[i]]) if (B.pads[a - 1].net == n) un(i, pidx[a - 1]); if (int L = labAt(n, nodes[i])) if (contact(i, n)) lb(L, i); }
    if (n == zoneNet) for (size_t i = 0; i < P.size(); i++) if (B.pads[P[i]].layers >> zoneLayer & 1) lb(lab[cellOf(B.pads[P[i]].p)], nn + i);
    nComp = 0; for (size_t i = 0; i < uf.size(); i++) nComp += fnd(i) == (int)i; }
  int cellOf(P2 p) const { int x = int((p.x - o.x) / h + .5), y = int((p.y - o.y) / h + .5); return y * W + x; }
  bool contact(int i, int n) { if (adjS[i + 1] - adjS[i] == 1) return true; for (int k = adjS[i]; k < adjS[i + 1]; k++) { auto& e = R[n].e[adj[k]]; if (e.first / N != e.second / N) return true; } return false; }
  bool anchored(int i, int n) { int s = nodes[i]; if (int a = acc[s]) if (B.pads[a - 1].net == n) return true; return labAt(n, s) && contact(i, n); }
  void measure(int n) { auto& r = R[n]; r.len = 0; r.vias = 0; for (auto& e : r.e) { if (e.first / N != e.second / N) { r.vias++; continue; } if (acc[e.first] && acc[e.first] == acc[e.second]) continue; int d = abs(e.first - e.second); r.len += d == 1 || d == W ? h : h * M_SQRT2; } }
  // ---- remove the branches holding the given edges, then dangling ends
  void ripEdges(int n, vector<char>& kill) { auto& E = R[n].e; table(E); static vector<int> q; q.clear(); for (size_t i = 0; i < E.size(); i++) if (kill[i]) q.push_back(i);
    while (!q.empty()) { int e = q.back(); q.pop_back(); for (int s : {E[e].first, E[e].second}) { int i = nid[s]; if (adjS[i + 1] - adjS[i] != 2) continue; if (acc[s] && B.pads[acc[s] - 1].net == n) continue; for (int k = adjS[i]; k < adjS[i + 1]; k++) if (!kill[adj[k]]) kill[adj[k]] = 1, q.push_back(adj[k]); } }
    drop(n, kill); prune(n); }
  void drop(int n, vector<char>& kill) { auto& E = R[n].e; size_t j = 0; for (size_t i = 0; i < E.size(); i++) if (!kill[i]) E[j++] = E[i]; E.resize(j); }
  void prune(int n) { auto& E = R[n].e; table(E); static vector<int> deg, q; static vector<char> kill; kill.assign(E.size(), 0); int nn = nodes.size(); deg.resize(nn); q.clear(); for (int i = 0; i < nn; i++) { deg[i] = adjS[i + 1] - adjS[i]; if (deg[i] == 1) q.push_back(i); }
    while (!q.empty()) { int i = q.back(); q.pop_back(); if (deg[i] != 1 || anchored(i, n)) continue; for (int k = adjS[i]; k < adjS[i + 1]; k++) { int e = adj[k]; if (kill[e]) continue; kill[e] = 1; deg[i]--; int j = nid[E[e].first == nodes[i] ? E[e].second : E[e].first]; if (--deg[j] == 1) q.push_back(j); } }
    drop(n, kill); }
  // ---- maze search from one component to the nearest other
  vector<u32> cell; u32 cv = 0;  // per state: search number (10 bits), distance in 2 um (18 bits), step taken (4 bits)
  vector<u32> tver, hver; bool tl[2]; u32 tick = 0; vector<vector<pair<int, int>>> bk; vector<int> srcs; long pops = 0; long stat[4] = {0, 0, 0, 0}, calls[4] = {0, 0, 0, 0}, fails[4] = {0, 0, 0, 0};
  // returns goal state or -1; soft: pen > 0 lets the path cross other nets' tracks at that price per step
  int search(int n, int viaC, int pen, int limit, bool hcost, P2 tlo, P2 thi, const vector<char>& goalLab) {
    int k = B.nets[n].cls, vki = viaKind[k]; const int orth = int(h * 1000 + .5) & ~1, diag = int(h * 1000 * M_SQRT2 + 1) & ~1; viaC &= ~1; pen &= ~1; int dx[8] = {1, -1, 0, 0, 1, 1, -1, -1}, dy[8] = {0, 0, 1, -1, 1, -1, 1, -1};
    int ax = int(tlo.x), bx = int(thi.x), ay = int(tlo.y), by = int(thi.y); const int lp[2] = {hcost && !tl[0] ? viaC : 0, hcost && !tl[1] ? viaC : 0}; auto heur = [&](int x, int y) { if (!hcost) return 0; int a = max(max(ax - x, x - bx), 0), b = max(max(ay - y, y - by), 0); return orth * max(a, b) + (diag - orth) * min(a, b); };
    const int flipD = rnd.n(8);  // equal-cost paths: vary which one is found
    if (++cv == 1024) { fill(cell.begin(), cell.end(), 0); cv = 1; } const u32 tag = cv << 22; const int Q = 64; if ((int)bk.size() < limit / Q + 2) bk.resize(limit / Q + 2); int hiB = -1, cur = 1 << 30; auto push = [&](int s, int g, u32 dir, int X, int Y) { u32 q = cell[s], me = tag | u32(g >> 1) << 4; if ((q & ~15u) <= me && q >= tag) return; int l = s >= N, f = g + lp[l] + heur(X, Y); if (f >= limit) return; cell[s] = me | dir; int b = f / Q; bk[b].push_back({s, g}); hiB = max(hiB, b); cur = min(cur, b); };
    for (int s : srcs) push(s, 0, 15, s % N % W, s % N / W); int res = -1;
    for (; cur <= hiB && res < 0; cur++) { int here = cur; while (!bk[here].empty()) { auto [s, g] = bk[here].back(); bk[here].pop_back(); if ((cell[s] & ~15u) != (tag | u32(g >> 1) << 4)) continue; pops++; int l = s >= N, c = s - l * N;
        if (tver[s] == tick || (!goalLab.empty() && l == zoneLayer && goalLab[lab[c]])) { res = s; break; }
        int x = c % W, y = c / W; const Occ* oc = cT[k * 2 + l].data();
        for (int i = 0; i < 8; i++) { int d = i ^ flipD; int X = x + dx[d], Y = y + dy[d]; if (X < 0 || Y < 0 || X >= W || Y >= H) continue; int nc = Y * W + X; Occ ob = oc[nc]; if (ob.o && ob.o != n) continue; int w = d < 4 ? orth : diag; if (ob.c) { if (!pen) continue; w += pen; } push(l * N + nc, g + w, d, X, Y); }
        if (hver[c] != tick) { i16 v = oV[vki][c]; if ((v == 0 || v == n)) { int ol = 1 - l; i16 t = oT[k * 2 + ol][c]; if (t == 0 || t == n) { int w = viaC; bool ok = true; if (cV[vki][c]) { if (!pen) ok = false; w += pen * 4; } if (ok) push(ol * N + c, g + w, 8, x, y); } } }
        } }
    for (int b = 0; b <= hiB; b++) bk[b].clear(); int z = (n == zoneNet) * 2 + (pen > 0); stat[z] += pops; pops = 0; calls[z]++; fails[z] += res < 0; return res; }
  // joins the components of net n; its own copper must be unstamped. path nodes are added to `added`
  bool reconnect(int n, double viaCost, double penMM, vector<int>* added, double budget = 1e9) {
    for (int guard = 0; guard < 200; guard++) { table(R[n].e); if (n == zoneNet) relabel(); comps(n); R[n].open = nComp - 1; if (nComp <= 1) return true;
      auto& P = B.nets[n].pads; int nn = nodes.size(); static vector<int> roots; roots.clear(); int mainRoot = n == zoneNet ? fnd(labEl[labMain]) : -1; for (size_t i = 0; i < uf.size(); i++) if (fnd(i) == (int)i && (int)i != mainRoot) roots.push_back(i);
      int src = roots[rnd.n(roots.size())]; const bool flip = n != zoneNet;  // search from everything else towards one small piece: a tight A* bound
      if (flip) { static vector<array<double, 4>> bb; bb.assign(uf.size(), {1e9, 1e9, -1e9, -1e9}); auto ad = [&](int r, P2 p) { auto& b = bb[r]; b[0] = min(b[0], p.x); b[1] = min(b[1], p.y); b[2] = max(b[2], p.x); b[3] = max(b[3], p.y); }; for (int i = 0; i < nn; i++) ad(fnd(i), pos(nodes[i])); for (size_t i = 0; i < P.size(); i++) ad(fnd(nn + i), B.pads[P[i]].p);
        auto ext = [&](int r) { return bb[r][2] - bb[r][0] + bb[r][3] - bb[r][1]; }; int big = roots[0]; for (int r : roots) if (ext(r) > ext(big)) big = r; while (src == big) { if (roots.size() == 2) src = roots[roots[0] == big]; else src = roots[rnd.n(roots.size())]; } }
      tick++; srcs.clear(); P2 lo{1e9, 1e9}, hi{-1e9, -1e9}; tl[0] = tl[1] = false; auto tgt = [&](int s) { tver[s] = tick; tl[s / N] = true; int c = s % N; lo.x = min(lo.x, double(c % W)); hi.x = max(hi.x, double(c % W)); lo.y = min(lo.y, double(c / W)); hi.y = max(hi.y, double(c / W)); };
      int cl = B.nets[n].cls; for (int i = 0; i < nn; i++) if ((fnd(i) == src) != flip) srcs.push_back(nodes[i]); else tgt(nodes[i]);
      for (size_t i = 0; i < P.size(); i++) { bool sc = (fnd(nn + i) == src) != flip; for (int s : padAcc[P[i]]) { i16 w = oT[cl * 2 + s / N][s % N]; if (w && w != n) continue; if (penMM <= 0 && cT[cl * 2 + s / N][s % N].c) continue; if (sc) srcs.push_back(s); else tgt(s); } }
      for (auto& e : R[n].e) if (e.first / N != e.second / N) { Cls& c = vk[viaKind[cl]]; paint(hver, disc(c.vh + B.holeHole + .002), e.first % N, [&](u32& q) { q = tick; }); }
      static vector<char> gl; gl.clear(); if (n == zoneNet) { gl.assign(1 + *max_element(lab.begin(), lab.end()), 0); for (auto& L : labEl) if (L.first && fnd(L.second) != src && L.first < (int)gl.size()) gl[L.first] = 1; }
      int g = search(n, int(viaCost * 1000), int(penMM * 1000), int(1000 * max(1., min(400., budget))), n != zoneNet, lo, hi, gl); if (g < 0) return false;
      const int back[9] = {-1, 1, -W, W, -1 - W, -1 + W, 1 - W, 1 + W, 0}; for (int s = g, p; (cell[s] & 15) != 15; s = p) { int d = cell[s] & 15; p = d == 8 ? (s >= N ? s - N : s + N) : s + back[d]; R[n].e.push_back({p, s}); budget -= s / N != p / N ? viaCost : abs(s - p) == 1 || abs(s - p) == W ? h : h * M_SQRT2; if (added) added->push_back(s), added->push_back(p); } }
    return false; }
  // ---- which branches of other nets does the new path collide with
  vector<vector<u32>> markT, markV; u32 mtick = 0;
  void collide(int n, const vector<int>& path, vector<pair<int, vector<char>>>& out) { mtick++; int k = B.nets[n].cls, vi = viaKind[k]; auto f = [&](u32& q) { q = mtick; };
    for (size_t i = 0; i < path.size(); i += 2) { int a = path[i], b = path[i + 1]; for (int s : {a, b}) { int l = s / N, c = s % N; for (int j = 0; j < K; j++) paint(markT[j * 2 + l], dTT[k][j], c, f); for (int j = 0; j < V; j++) paint(markV[j], dTV[k][j], c, f); }
      if (a / N != b / N) { for (int j = 0; j < K; j++) for (int l = 0; l < 2; l++) paint(markT[j * 2 + l], dVT[vi][j], a % N, f); for (int j = 0; j < V; j++) paint(markV[j], dVV[vi][j], a % N, f); } }
    for (int m : live) if (m != n) { int c = B.nets[m].cls; vector<char> kill; auto& E = R[m].e; for (size_t i = 0; i < E.size(); i++) { auto& e = E[i]; bool hit = markT[c * 2 + e.first / N][e.first % N] == mtick || markT[c * 2 + e.second / N][e.second % N] == mtick || (e.first / N != e.second / N && markV[viaKind[c]][e.first % N] == mtick); if (hit) { if (kill.empty()) kill.assign(E.size(), 0); kill[i] = 1; } } if (!kill.empty()) out.push_back({m, move(kill)}); } }
  // ---- cost and one ruin-and-recreate move
  double cost() const { double c = 0; for (int n : live) c += R[n].len + R[n].vias * viaMM + R[n].open * openMM; return c; }
  void refresh(int n) { table(R[n].e); if (n == zoneNet) relabel(); comps(n); R[n].open = nComp - 1; measure(n); }
  map<int, Route> old; vector<int> queue_;
  void touch(int n) { if (!old.count(n)) old[n] = R[n]; }
  void rip(int n, vector<char>& kill) { touch(n); ripEdges(n, kill); commit(n); if (find(queue_.begin(), queue_.end(), n) == queue_.end()) queue_.push_back(n); }
  int kind = 0; struct KS { long n = 0, acc = 0, imp = 0; double t = 0, gain = 0; } ks[8][2]; int opsUsed = 0; long opHist[16][2] = {};
  void ruin() { double u = rnd.u(); if (rnd.u() < .6) { static vector<int> o; o.clear(); for (int n : live) if (R[n].open) o.push_back(n); if (!o.empty()) { int n = o[rnd.n(o.size())]; touch(n); queue_.push_back(n); if (rnd.u() < .5) return; } }
    kind = 0; if (u < .32) { static vector<pair<int, int>> v; v.clear(); for (int n : live) for (size_t i = 0; i < R[n].e.size(); i++) if (R[n].e[i].first / N != R[n].e[i].second / N) v.push_back({n, i}); if (!v.empty()) { auto p = v[rnd.n(v.size())]; vector<char> k(R[p.first].e.size(), 0); k[p.second] = 1; rip(p.first, k); return; } }
    double tot = 0; for (int n : live) tot += R[n].e.size() + 20; double r = rnd.u() * tot; int n = live.back(); for (int m : live) { r -= R[m].e.size() + 20; if (r <= 0) { n = m; break; } }
    kind = 1; if (R[n].e.empty()) { touch(n); if (std::find(queue_.begin(), queue_.end(), n) == queue_.end()) queue_.push_back(n); return; }
    int i = rnd.n(R[n].e.size()); vector<char> k(R[n].e.size(), 0);
    if (u < .7) { k[i] = 1; rip(n, k); return; }
    kind = 2; if (u < .8) { fill(k.begin(), k.end(), 1); rip(n, k); return; }
    kind = 3; P2 c = pos(R[n].e[i].first); double rad = rnd.lu(1.5, 10), pr = .3 + .7 * rnd.u(); for (int m : live) { if (m != n && rnd.u() > pr) continue; vector<char> q(R[m].e.size(), 0); bool any = false; for (size_t j = 0; j < q.size(); j++) { P2 d = pos(R[m].e[j].first) - c; if (dot(d, d) < rad * rad) q[j] = any = true; } if (any) rip(m, q); } }
  bool step(double T, bool plain) { double a = cost(), t = now(); int ob = 0; for (int n : live) ob += R[n].open; bool ok = step_(T, plain); double b = cost(); bool sf = false; auto& q = ks[kind][sf]; q.n++; q.t += now() - t; q.acc += ok && fabs(a - b) > 1e-6; if (ok && !ob) opHist[min(15, opsUsed)][0]++; if (ok && b < a - .5 && !ob) { q.imp++; q.gain += a - b; opHist[min(15, opsUsed)][1]++; } return ok; }
  void kinds() { for (int k = 0; k < 4; k++) { auto& q = ks[k][0]; printf("kind %d: n %ld changed %ld better %ld time %.1f gain %.0f gain/s %.1f\n", k, q.n, q.acc, q.imp, q.t, q.gain, q.gain / q.t); } }
  bool step_(double T, bool plain) { old.clear(); queue_.clear(); double before = cost(), thr = before - T * log(rnd.u() + 1e-300); static vector<int> labOld; int mOld = labMain; labOld = lab; bool dOld = pourDirty; ruin();
    double viaC = viaMM * rnd.lu(.6, 2.5), pen = rnd.lu(.1, 3); double softP = plain ? 0 : .75; int ops = 0; bool ok = true;
    for (int i = queue_.size() - 1; i > 0; i--) swap(queue_[i], queue_[rnd.n(i + 1)]);
    while (!queue_.empty()) { opsUsed = ops + 1; if (++ops > 14) { ok = false; break; } int n = queue_.front(); queue_.erase(queue_.begin()); touch(n); hide(n); bool soft = rnd.u() < softP; if (ops == 1 && softP == 1) softP = .8; static vector<int> path; path.clear(); bool done = false; vector<pair<int, vector<char>>> hit; measure(n); double spent = 0; for (int m : live) spent += R[m].len + R[m].vias * viaMM; double left = thr - spent; if (left < 0) { ok = false; commit(n); break; } left += max(0., viaC - viaMM) * floor(left / viaMM);
      if (!soft) done = reconnect(n, viaC, 0, nullptr, left); if (!done) { if (softP <= 0 && R[n].open) {} else { reconnect(n, viaC, pen, &path, left + 10 * pen); } }
      measure(n); if (!path.empty()) collide(n, path, hit); commit(n); softP *= .75; for (auto& q : hit) rip(q.first, q.second);
      if (queue_.empty() && zone && pourDirty) { bool z = false; touch(zoneNet); relabel(); table(R[zoneNet].e); comps(zoneNet); z = nComp > 1; R[zoneNet].open = nComp - 1; if (z) queue_.push_back(zoneNet), softP = 0; }
      }
    if (ok && old.count(zoneNet)) { touch(zoneNet); dedupe(); commit(zoneNet); }
    if (ok) for (auto& q : old) refresh(q.first); if (ok && zone && !old.count(zoneNet)) { touch(zoneNet); relabel(); table(R[zoneNet].e); comps(zoneNet); R[zoneNet].open = nComp - 1; }
    double after = cost(); if (ok && after <= thr + 1e-9) return true;
    for (auto& q : old) { R[q.first] = q.second; commit(q.first); } lab = labOld; labMain = mOld; pourDirty = dOld; table(R[zoneNet].e); return false; }
  // the pour can close a loop: drop one ground branch that is no longer needed
  void dedupe() { if (!zone) return; auto& E = R[zoneNet].e; if (E.empty()) return; relabel(); table(E); comps(zoneNet); int base = nComp; vector<int> vs; for (size_t i = 0; i < E.size(); i++) if (E[i].first / N != E[i].second / N) vs.push_back(i);
    for (size_t t = 0; t < 2 && !vs.empty(); t++) { auto keep = R[zoneNet].e; int i = vs[rnd.n(vs.size())]; if (i >= (int)E.size()) return; vector<char> k(E.size(), 0); k[i] = 1; ripEdges(zoneNet, k); table(E); comps(zoneNet); if (nComp > base) E = keep; else return; } }
  void rebuildStamps() { for (auto& v : cT) for (auto& q : v) q.c = 0; for (auto& v : cV) fill(v.begin(), v.end(), 0); fill(cP.begin(), cP.end(), 0); pourDirty = true; for (int n : live) { shown[n] = {}; commit(n); } for (int n : live) refresh(n); }
};
