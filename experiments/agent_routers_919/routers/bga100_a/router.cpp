// Autorouter: grid search over exact any-angle geometry, conflict rip-up, and
// large-neighbourhood search on (vias, length) with a taut-string relaxer.
#include "board.h"
#include <memory>
#include <unistd.h>

static double nowS() { using namespace std::chrono; return duration<double>(steady_clock::now().time_since_epoch()).count(); }
struct Rng { uint64_t s; uint64_t next() { s ^= s << 13; s ^= s >> 7; s ^= s << 17; return s; }
  double u() { return (next() >> 11) * (1.0 / 9007199254740992.0); } int i(int n) { return (int)(next() % (uint64_t)n); } };

enum Kind : uint8_t { COPPER, HOLE, EDGE, TRACK, VIA };
struct Item { Shape s; int net; uint32_t layers; Kind kind; double hr = 0; int ref = -1; };  // ref: edge / node index in its net

const int MAXDEG = 12;
struct Node { P p; int8_t via = 0, layer = 0, deg = 0, alive = 1; int pad = -1, item = -1; int adj[MAXDEG]; };
struct Edge { int a, b; int8_t layer, alive = 1; int item = -1; };
struct Route { vector<Node> n; vector<Edge> e; int open = 0; };

struct Router {
  Board& B; int L; Rng rng{0x9E3779B97F4A7C15ull};
  double viaCost, deadline = 0;
  // ---------------------------------------------------------------- spatial index
  double bs = 1.0; int BW, BH;
  vector<Item> items; vector<int> freeIt; vector<vector<int>> bins; vector<unsigned> seen; unsigned seenTick = 0;
  double maxR;                                   // largest reach needed by any query
  vector<Route> R; vector<int> work;             // nets with something to connect
  vector<int> padComp;                           // pads merged by touching copper
  const double EPS = 2e-4;

  // ---------------------------------------------------------------- grid
  double h = 0.1, gx, gy; int W, H, N;
  struct Stub { int cell, pad; P land; };          // off-grid pad: free cell reached by a checked straight stub
  struct Static { vector<Stub> stubs; vector<uint8_t> trk, via; vector<uint16_t> reg; int regs = 0; };   // hard-blocked cells per net
  vector<Static> st;
  // How many foreign tracks and vias each cell would conflict with, one map per rule class, updated by difference.
  struct Cap { P a, b; int8_t layer; bool operator==(const Cap& o) const { return a.x == o.a.x && a.y == o.a.y && b.x == o.b.x && b.y == o.b.y && layer == o.layer; } };
  struct Dyn { NetClass c; vector<uint8_t> T, V; vector<vector<Cap>> on; };
  vector<std::unique_ptr<Dyn>> dyns; uint8_t *dynT = nullptr, *dynV = nullptr; vector<uint32_t> ownV; vector<Cap> capTmp;
  struct Cell { float g; uint32_t tag; };        // tag = tick << 9 | closed << 8 | parent
  vector<Cell> cs; vector<uint32_t> sE, tE; uint32_t tick = 0;
  vector<vector<std::pair<float, int>>> buckets; vector<float> hX, hY;
  bool hitLimit = false; long searches = 0, noProg = 0, early = 0, popped = 0;

  Router(Board& b, double vc) : B(b), L((int)b.layers.size()), viaCost(vc) {
    BW = (int)((b.x1 - b.x0) / bs) + 3; BH = (int)((b.y1 - b.y0) / bs) + 3;
    bins.resize((size_t)BW * BH); R.resize(b.nets.size());
    maxR = 0; for (auto& n : b.nets) maxR = std::max(maxR, std::max(n.c.w, n.c.via) / 2 + std::max(n.c.clr, std::max(b.edgeClr, b.holeClr)));
    for (auto& p : b.pads) {
      if (p.layers) addItem({p.s, p.net, p.layers, COPPER});
      if (p.hasHole) addItem({p.hole, p.net, ~0u, HOLE});
    }
    for (auto& e : b.edges) addItem({e, -1, ~0u, EDGE});
    padComp.resize(b.pads.size());
    for (size_t i = 0; i < b.pads.size(); i++) { padComp[i] = (int)i;
      for (size_t j = 0; j < i; j++) if (b.pads[i].net >= 0 && b.pads[i].net == b.pads[j].net && (b.pads[i].layers & b.pads[j].layers) && b.pads[j].s.core(b.pads[i].s.c) <= b.pads[j].s.r) { padComp[i] = padComp[j]; break; } }
    for (size_t n = 0; n < b.nets.size(); n++) { std::set<int> c; for (int p : b.nets[n].pads) c.insert(padComp[p]);
      if (c.size() > 1 || (c.size() == 1 && b.nets[n].plane >= 0)) work.push_back((int)n); }
  }
  // ---- index primitives
  template <class F> void eachBin(const Shape& s, double pad, F f) {
    double ex = s.ex() + pad, ey = s.ey() + pad;
    int y0 = std::max(0, (int)((s.c.y - ey - B.y0) / bs + 1)), y1 = std::min(BH - 1, (int)((s.c.y + ey - B.y0) / bs + 1));
    int x0 = std::max(0, (int)((s.c.x - ex - B.x0) / bs + 1)), x1 = std::min(BW - 1, (int)((s.c.x + ex - B.x0) / bs + 1));
    double reach = s.r + pad + bs * 0.7072; bool big = (x1 - x0 + 1) * (y1 - y0 + 1) > 6;
    for (int y = y0; y <= y1; y++) for (int x = x0; x <= x1; x++) {
      if (big && s.core({B.x0 + (x - 0.5) * bs, B.y0 + (y - 0.5) * bs}) > reach) continue;
      if (f(bins[(size_t)y * BW + x])) return;
    }
  }
  int addItem(const Item& it) {
    int id; if (freeIt.empty()) { id = (int)items.size(); items.push_back(it); seen.push_back(0); } else { id = freeIt.back(); freeIt.pop_back(); items[id] = it; }
    eachBin(items[id].s, 0.01, [&](vector<int>& v) { v.push_back(id); return false; }); return id;
  }
  void delItem(int id) {
    eachBin(items[id].s, 0.01, [&](vector<int>& v) { for (size_t i = 0; i < v.size(); i++) if (v[i] == id) { v[i] = v.back(); v.pop_back(); break; } return false; });
    freeIt.push_back(id);
  }
  double clr(int a, int b) const { double c = B.nets[a].c.clr; return b >= 0 ? std::max(c, B.nets[b].c.clr) : c; }
  // ---- exact legality.  hits == null: stop at the first conflict.  Otherwise collect dynamic conflicts; static ones return false.
  bool legalSeg(int net, int layer, P a, P b, vector<int>* hits = nullptr) {
    double w2 = B.nets[net].c.w / 2; Shape s = Shape::seg(a, b, 0); bool ok = true; unsigned tk = ++seenTick;
    eachBin(s, maxR, [&](vector<int>& v) {
      for (int id : v) {
        if (seen[id] == tk) continue; seen[id] = tk; const Item& it = items[id];
        if (!(it.layers >> layer & 1) || (it.net == net && it.net >= 0)) continue;
        double need = w2 + it.s.r + (it.kind == HOLE ? B.holeClr : it.kind == EDGE ? B.edgeClr : clr(net, it.net)) + EPS;
        if (std::fabs(it.s.c.x - s.c.x) > s.ex() + it.s.ex() + need || std::fabs(it.s.c.y - s.c.y) > s.ey() + it.s.ey() + need) continue;
        double d = it.kind == TRACK || it.kind == VIA ? it.s.core(a, b) : it.s.core(a, b);
        if (d < need) { if (hits && it.kind >= TRACK) hits->push_back(id); else { ok = false; return true; } }
      }
      return false; });
    return ok;
  }
  bool legalVia(int net, P p, int self = -1, vector<int>* hits = nullptr) {
    double rv = B.nets[net].c.via / 2, hr = B.nets[net].c.drill / 2; Shape s = Shape::disc(p, 0); bool ok = true; unsigned tk = ++seenTick;
    double reach = std::max(maxR, hr + B.h2h);
    eachBin(s, reach + 0.3, [&](vector<int>& v) {
      for (int id : v) {
        if (seen[id] == tk || id == self) continue; seen[id] = tk; const Item& it = items[id];
        bool own = it.net == net && it.net >= 0; double d = it.s.core(p); bool bad = false;
        if (it.kind == EDGE) bad = d < rv + it.s.r + B.edgeClr + EPS;
        else {
          if (!own) bad = d < rv + it.s.r + (it.kind == HOLE ? B.holeClr : clr(net, it.net)) + EPS;
          if (it.kind == HOLE && d < hr + it.s.r + B.h2h - 1e-6) bad = true;
          if (it.kind == VIA && d < hr + it.hr + B.h2h - 1e-6) bad = true;
        }
        if (bad) { if (hits && it.kind >= TRACK && !own) hits->push_back(id); else { ok = false; return true; } }
      }
      return false; });
    return ok;
  }
  // ---------------------------------------------------------------- route graph
  void idxEdge(int n, int e) { Edge& x = R[n].e[e]; x.item = addItem({Shape::seg(R[n].n[x.a].p, R[n].n[x.b].p, B.nets[n].c.w / 2), n, 1u << x.layer, TRACK, 0, e}); }
  void idxVia(int n, int v) { Node& x = R[n].n[v]; x.item = addItem({Shape::disc(x.p, B.nets[n].c.via / 2), n, ~0u, VIA, B.nets[n].c.drill / 2, v}); }
  int addNode(int n, P p, int layer, bool via, int pad = -1) {
    Node x; x.p = p; x.layer = (int8_t)layer; x.via = via; x.pad = pad; R[n].n.push_back(x); int v = (int)R[n].n.size() - 1; if (via) idxVia(n, v); return v;
  }
  int addEdge(int n, int a, int b, int layer) {
    Route& r = R[n]; if (r.n[a].deg >= MAXDEG || r.n[b].deg >= MAXDEG) return -1;
    Edge x; x.a = a; x.b = b; x.layer = (int8_t)layer; r.e.push_back(x); int e = (int)r.e.size() - 1;
    r.n[a].adj[r.n[a].deg++] = e; r.n[b].adj[r.n[b].deg++] = e; idxEdge(n, e); return e;
  }
  void unlink(Node& x, int e) { for (int i = 0; i < x.deg; i++) if (x.adj[i] == e) { x.adj[i] = x.adj[--x.deg]; return; } }
  void delEdge(int n, int e) { Edge& x = R[n].e[e]; if (!x.alive) return; x.alive = 0; delItem(x.item); unlink(R[n].n[x.a], e); unlink(R[n].n[x.b], e); }
  void delNode(int n, int v) { Node& x = R[n].n[v]; if (!x.alive) return; while (x.deg) delEdge(n, x.adj[0]); x.alive = 0; if (x.via) delItem(x.item); }
  int other(int n, int e, int v) { Edge& x = R[n].e[e]; return x.a == v ? x.b : x.a; }
  void moveNode(int n, int v, P p) {
    Node& x = R[n].n[v]; for (int i = 0; i < x.deg; i++) delItem(R[n].e[x.adj[i]].item); if (x.via) delItem(x.item);
    x.p = p; for (int i = 0; i < x.deg; i++) idxEdge(n, x.adj[i]); if (x.via) idxVia(n, v);
  }
  void unindex(int n) { for (auto& e : R[n].e) if (e.alive) delItem(e.item); for (auto& v : R[n].n) if (v.alive && v.via) delItem(v.item); }
  void reindex(int n) { for (size_t e = 0; e < R[n].e.size(); e++) if (R[n].e[e].alive) idxEdge(n, (int)e); for (size_t v = 0; v < R[n].n.size(); v++) if (R[n].n[v].alive && R[n].n[v].via) idxVia(n, (int)v); }
  void compact(int n) {
    Route o; vector<int> nm(R[n].n.size(), -1), em(R[n].e.size(), -1); o.open = R[n].open;
    for (size_t i = 0; i < R[n].n.size(); i++) if (R[n].n[i].alive) { nm[i] = (int)o.n.size(); o.n.push_back(R[n].n[i]); }
    for (size_t i = 0; i < R[n].e.size(); i++) if (R[n].e[i].alive) { em[i] = (int)o.e.size(); Edge x = R[n].e[i]; x.a = nm[x.a]; x.b = nm[x.b]; items[x.item].ref = em[i]; o.e.push_back(x); }
    for (size_t i = 0; i < o.n.size(); i++) { auto& x = o.n[i]; for (int k = 0; k < x.deg; k++) x.adj[k] = em[x.adj[k]]; if (x.via) items[x.item].ref = (int)i; }
    R[n] = std::move(o);
  }
  // region of a pad where a track end (or a via centre) counts as landed: the pad shrunk by the inset
  Shape region(int pad, double inset) { Shape s = B.pads[pad].s; double k = std::min(s.r, inset); s.r -= k; inset -= k; s.hx = std::max(0.0, s.hx - inset); s.hy = std::max(0.0, s.hy - inset); return s; }
  double inset(int n, bool via) { double t = B.nets[n].c.w / 2; return via ? std::min(0.15, t) : t; }
  P snap(const Shape& s, P p) { P q = s.loc(p); P c{std::clamp(q.x, -s.hx, s.hx), std::clamp(q.y, -s.hy, s.hy)}; P d = q - c; double l = len(d); if (l > s.r) c = c + d * (s.r / l); else c = q; return s.glob(c); }
  int padAt(int n, int layer, P p, bool via) {
    for (int k : B.nets[n].pads) { const Pad& d = B.pads[k]; if (!(d.layers >> layer & 1) && !via) continue; if (via && !d.layers) continue;
      if (std::fabs(p.x - d.s.c.x) > d.s.ex() || std::fabs(p.y - d.s.c.y) > d.s.ey()) continue;
      if (dist(snap(region(k, inset(n, via)), p), p) < 1e-6) return k; }
    return -1;
  }
  double costOf(int, const Route& r) { double c = 0; for (auto& e : r.e) if (e.alive) c += dist(r.n[e.a].p, r.n[e.b].p); for (auto& v : r.n) if (v.alive && v.via) c += viaCost; return c + r.open * 1000.0; }
  double cost(int n) { return costOf(n, R[n]); }
  double total() { double c = 0; for (int n : work) c += cost(n); return c; }
  void stats(int& vias, double& mm, int& open) { vias = open = 0; mm = 0; for (int n : work) { open += R[n].open; for (auto& e : R[n].e) if (e.alive) mm += dist(R[n].n[e.a].p, R[n].n[e.b].p); for (auto& v : R[n].n) vias += v.alive && v.via; } }

  // ---------------------------------------------------------------- connectivity: ids for nodes, then pads, then the plane
  vector<int> uf; int fnd(int a) { while (uf[a] != a) a = uf[a] = uf[uf[a]]; return a; }
  int planeId(int n) { return (int)(R[n].n.size() + B.nets[n].pads.size()); }
  void comps(int n) {
    Route& r = R[n]; auto& ps = B.nets[n].pads; int nn = (int)r.n.size(); uf.resize(nn + ps.size() + 1); for (size_t i = 0; i < uf.size(); i++) uf[i] = (int)i;
    std::map<int, int> pi; for (size_t i = 0; i < ps.size(); i++) { pi[ps[i]] = nn + (int)i; }
    for (size_t i = 0; i < ps.size(); i++) if (padComp[ps[i]] != ps[i]) uf[fnd(nn + (int)i)] = fnd(pi[padComp[ps[i]]]);
    bool pl = B.nets[n].plane >= 0; int pid = planeId(n);
    if (pl) for (size_t i = 0; i < ps.size(); i++) if (B.pads[ps[i]].tht) uf[fnd(nn + (int)i)] = fnd(pid);
    for (int i = 0; i < nn; i++) if (r.n[i].alive) { if (r.n[i].pad >= 0) uf[fnd(i)] = fnd(pi[r.n[i].pad]); if (pl && r.n[i].via) uf[fnd(i)] = fnd(pid); }
    for (auto& e : r.e) if (e.alive) uf[fnd(e.a)] = fnd(e.b);
  }
  vector<int> padRoots(int n) { vector<int> v; int nn = (int)R[n].n.size(); for (size_t i = 0; i < B.nets[n].pads.size(); i++) v.push_back(fnd(nn + (int)i)); if (B.nets[n].plane >= 0) v.push_back(fnd(planeId(n))); std::sort(v.begin(), v.end()); v.erase(std::unique(v.begin(), v.end()), v.end()); return v; }
  void prune(int n) {
    bool ch = true; bool pl = B.nets[n].plane >= 0;
    while (ch) { ch = false; for (size_t i = 0; i < R[n].n.size(); i++) { Node& x = R[n].n[i]; if (!x.alive) continue;
      if ((x.deg == 0 && !(x.via && x.pad >= 0 && pl)) || (x.deg == 1 && x.pad < 0 && !(x.via && pl))) { delNode(n, (int)i); ch = true; } } }
  }
  // drop vias of a signal net that no longer change layer, and vias that the plane does not need
  void tidyVias(int n) {
    bool pl = B.nets[n].plane >= 0;
    if (!pl) for (size_t i = 0; i < R[n].n.size(); i++) { Node& x = R[n].n[i]; if (!x.alive || !x.via || !x.deg) continue;
      uint32_t m = 0; for (int k = 0; k < x.deg; k++) m |= 1u << R[n].e[x.adj[k]].layer; if (m & (m - 1)) continue;
      int l = __builtin_ctz(m); if (x.pad >= 0 && !(B.pads[x.pad].layers >> l & 1)) continue;
      delItem(x.item); x.via = 0; x.layer = (int8_t)l;
      if (x.pad >= 0) splitPad(n, (int)i); }
  }
  void splitPad(int n, int v) {  // one pad node per track end, so ends move independently
    int pad = R[n].n[v].pad; while (R[n].n[v].deg > 1) { int e = R[n].n[v].adj[R[n].n[v].deg - 1], u = other(n, e, v), l = R[n].e[e].layer; delEdge(n, e); int q = addNode(n, R[n].n[v].p, l, false, pad); addEdge(n, q, u, l); }
  }

  // ---------------------------------------------------------------- taut-string relaxation; every accepted step is legal and shorter
  double nodeLen(int n, int v, P p) { Node& x = R[n].n[v]; double s = 0; for (int i = 0; i < x.deg; i++) s += dist(p, R[n].n[other(n, x.adj[i], v)].p); return s; }
  bool legalMove(int n, int v, P p) {
    Node& x = R[n].n[v]; if (x.via && !legalVia(n, p, x.item)) return false;
    for (int i = 0; i < x.deg; i++) if (!legalSeg(n, R[n].e[x.adj[i]].layer, p, R[n].n[other(n, x.adj[i], v)].p)) return false; return true;
  }
  double tryMove(int n, int v, P to, std::initializer_list<double> fr) {
    P p = R[n].n[v].p; double l0 = nodeLen(n, v, p);
    for (double t : fr) { P q = lerp(p, to, t); double g = l0 - nodeLen(n, v, q); if (g > 1e-5 && legalMove(n, v, q)) { moveNode(n, v, q); return g; } }
    return 0;
  }
  double relaxNode(int n, int v) {
    Route& r = R[n]; Node x = r.n[v]; if (!x.alive) return 0; double w = B.nets[n].c.w; bool pl = B.nets[n].plane >= 0; double gain = 0;
    auto E = [&](int i) { return x.adj[i]; }; auto O = [&](int i) { return other(n, x.adj[i], v); };
    for (int i = 0; i < x.deg; i++) { int u = O(i); double l = dist(x.p, r.n[u].p);     // collapse tiny edges between plain nodes
      if (l < 1e-4 && !x.via && x.pad < 0 && x.deg + r.n[u].deg - 2 <= MAXDEG && r.n[u].pad < 0) {
        delEdge(n, E(i)); while (r.n[v].deg) { int e = r.n[v].adj[0], q = other(n, e, v), la = r.e[e].layer; delEdge(n, e); if (q != u) addEdge(n, u, q, la); } delNode(n, v); return l; } }
    if (!x.via && x.pad >= 0) {
      if (x.deg == 0) { delNode(n, v); return 0; }
      int e = E(0), u = O(0); Node& U = r.n[u]; int la = r.e[e].layer;
      bool uin = U.pad < 0 && dist(snap(region(x.pad, inset(n, U.via)), U.p), U.p) < 1e-6;
      if (U.pad == x.pad) { double l = dist(x.p, U.p); delNode(n, v); prune(n); return l; }
      if (uin) { double l = dist(x.p, U.p); delNode(n, v); r.n[u].pad = x.pad; if (!r.n[u].via) splitPad(n, u); return l + 1e-3; }
      (void)la; return tryMove(n, v, snap(region(x.pad, w / 2), U.p), {1, .5, .2, .05});
    }
    if (x.deg == 0) { if (!(x.via && x.pad >= 0 && pl)) delNode(n, v); return 0; }
    if (x.deg == 1 && x.pad < 0 && !(x.via && pl)) { double l = nodeLen(n, v, x.p); delNode(n, v); prune(n); return l; }
    if (!x.via && x.deg == 2) {
      int a = O(0), b = O(1), la = x.layer; P pa = r.n[a].p, pb = r.n[b].p; double l = dist(x.p, pa) + dist(x.p, pb);
      if (a == b) { delNode(n, v); return l; }
      if (legalSeg(n, la, pa, pb)) { delNode(n, v); addEdge(n, a, b, la); return l - dist(pa, pb) + 1e-4; }
      P c = closestOnSeg(x.p, pa, pb); gain += tryMove(n, v, c, {.7, .35, .15, .05, .015});
      if (gain == 0) { P da = (pa - x.p) * (1 / std::max(1e-9, dist(pa, x.p))), db = (pb - x.p) * (1 / std::max(1e-9, dist(pb, x.p))); P bi = da + db; double bl = len(bi);
        if (bl > 1e-6) { bi = bi * (1 / bl); P no{-bi.y, bi.x}; double s = 0.3 * std::pow(0.5, rng.i(8)); double a1 = (rng.u() - .5) * 2.8; gain += tryMove(n, v, x.p + (bi * cos(a1) + no * sin(a1)) * s, {1, .3}); } }
      P p = r.n[v].p; double l1 = dist(p, pa), l2 = dist(p, pb), m = std::min(l1, l2);
      if (gain == 0 && m > 0.12) for (double t : {.6, .3, .12}) { double s = t * m; if (m - s < .06 || s < .04) continue; P p1 = lerp(p, pa, s / l1), p2 = lerp(p, pb, s / l2); double gg = 2 * s - dist(p1, p2);
          if (gg < 1.5e-3) break; if (!legalSeg(n, la, p1, p2)) continue;
          delNode(n, v); int q1 = addNode(n, p1, la, false), q2 = addNode(n, p2, la, false); addEdge(n, a, q1, la); addEdge(n, q1, q2, la); addEdge(n, q2, b, la); return gain + gg; }
      return gain;
    }
    // branch nodes and vias: weighted median step, merge into a neighbour, land in a pad, split a sharp pair
    if (x.via && x.pad < 0) for (int i = 0; i < x.deg; i++) { int u = O(i); if (r.n[u].pad < 0 || r.n[u].via) continue; int pad = r.n[u].pad; P q = snap(region(pad, inset(n, true)), x.p);
        double g0 = nodeLen(n, v, x.p) - (nodeLen(n, v, q) - dist(q, r.n[u].p)); if (g0 < 1e-5) continue; if (!legalVia(n, q, x.item)) continue; bool ok = true;
        for (int k = 0; k < x.deg && ok; k++) if (k != i) ok = legalSeg(n, r.e[x.adj[k]].layer, q, r.n[O(k)].p); if (!ok) continue;
        delNode(n, u); moveNode(n, v, q); r.n[v].pad = pad; return g0; }
    double wx = 0; P m{}; for (int i = 0; i < x.deg; i++) { P q = r.n[O(i)].p; double k = 1 / std::max(1e-6, dist(q, x.p)); m = m + q * k; wx += k; }
    if (wx > 0) { m = m * (1 / wx); if (x.pad >= 0) m = snap(region(x.pad, inset(n, true)), m); gain += tryMove(n, v, m, {1, .4, .15, .05}); }
    if (gain == 0 && x.pad < 0) { double s = 0.4 * std::pow(0.5, rng.i(8)), a1 = rng.u() * 6.2832; gain += tryMove(n, v, x.p + P{cos(a1), sin(a1)} * s, {1}); }
    if (gain > 0) return gain;
    if (!x.via) for (int i = 0; i < x.deg; i++) { int u = O(i); Node U = r.n[u]; if (x.deg - 2 + U.deg > MAXDEG) continue; double g0 = nodeLen(n, v, x.p) - nodeLen(n, v, U.p); if (g0 < 1e-5) continue; bool ok = true;
        for (int k = 0; k < x.deg && ok; k++) if (k != i) ok = O(k) != u && legalSeg(n, x.layer, U.p, r.n[O(k)].p); if (!ok) continue;
        vector<int> q; for (int k = 0; k < x.deg; k++) if (k != i) q.push_back(O(k)); delNode(n, v);
        bool ends = U.pad >= 0 && !U.via; if (ends) delNode(n, u);
        for (int t : q) { int s = ends ? addNode(n, U.p, x.layer, false, U.pad) : u; addEdge(n, s, t, x.layer); } return g0; }
    if (x.deg >= 2) for (int i = 0; i < x.deg; i++) for (int k = i + 1; k < x.deg; k++) { int la = r.e[E(i)].layer; if (la != r.e[E(k)].layer) continue; if (!x.via && x.deg < 3) continue; int a = O(i), b = O(k); if (a == b) continue; P pa = r.n[a].p, pb = r.n[b].p; double l1 = dist(pa, x.p), l2 = dist(pb, x.p); if (l1 < 1e-4 || l2 < 1e-4) continue;
        P da = (pa - x.p) * (1 / l1), db = (pb - x.p) * (1 / l2); if (dot(da, db) < -0.45) continue; P bi = da + db; bi = bi * (1 / len(bi));
        for (double t : {.8, .4, .15, .05}) { P s = x.p + bi * (t * std::min(l1, l2)); double g0 = l1 + l2 - dist(s, x.p) - dist(s, pa) - dist(s, pb); if (g0 < 1e-3) continue;
          if (!legalSeg(n, la, x.p, s) || !legalSeg(n, la, s, pa) || !legalSeg(n, la, s, pb)) continue;
          int e1 = E(i), e2 = E(k); delEdge(n, e1); delEdge(n, e2); int q = addNode(n, s, la, false); addEdge(n, v, q, la); addEdge(n, q, a, la); addEdge(n, q, b, la); return g0; } }
    return 0;
  }
  double relax(int n, int sweeps) { double tot = 0; for (int s = 0; s < sweeps; s++) { double gsum = 0; size_t k = R[n].n.size(); for (size_t i = 0; i < k && i < R[n].n.size(); i++) gsum += relaxNode(n, (int)i); tot += gsum; if (gsum < 1e-3) break; } return tot; }

  // ---------------------------------------------------------------- grid
  void initGrid(double step = 0.1) {
    h = step;
    // anchor the grid where most pad centres fall on it
    auto best = [&](bool y) { std::map<int, int> c; int q = 40; for (auto& p : B.pads) { double v = (y ? p.s.c.y : p.s.c.x) / h; int k = (int)std::lround((v - std::floor(v)) * q) % q; c[k]++; } int bk = 0, bc = -1; for (auto& k : c) if (k.second > bc) { bc = k.second; bk = k.first; } return bk * h / q; };
    double fx = best(false), fy = best(true);
    // take the exact fraction from a representative pad, to stay on centre
    for (auto& p : B.pads) { double v = p.s.c.x - std::floor(p.s.c.x / h) * h; if (std::fabs(v - fx) < h / 80) { fx = v; break; } }
    for (auto& p : B.pads) { double v = p.s.c.y - std::floor(p.s.c.y / h) * h; if (std::fabs(v - fy) < h / 80) { fy = v; break; } }
    gx = std::floor(B.x0 / h) * h + fx; gy = std::floor(B.y0 / h) * h + fy; W = (int)((B.x1 - gx) / h) + 2; H = (int)((B.y1 - gy) / h) + 2; N = W * H;
    st.resize(B.nets.size());
    for (int n : work) { Static& s = st[n]; s.trk.assign((size_t)N * L, 0); s.via.assign(N, 0); auto& c = B.nets[n].c; double mg = 5e-4;  // chords are re-checked exactly in commit()
     
      for (int l = 0; l < L; l++) for (int x = 0; x < W; x++) { s.trk[(size_t)l * N + x] = s.trk[(size_t)l * N + (size_t)(H - 1) * W + x] = 1; } for (int l = 0; l < L; l++) for (int y = 0; y < H; y++) s.trk[(size_t)l * N + (size_t)y * W] = s.trk[(size_t)l * N + (size_t)y * W + W - 1] = 1;
      for (auto& it : items) { if (it.kind >= TRACK) continue; bool own = it.net == n; double cc = it.kind == HOLE ? B.holeClr : it.kind == EDGE ? B.edgeClr : clr(n, it.net);
        double dT = own ? -1 : c.w / 2 + cc + mg, dV = own ? -1 : c.via / 2 + cc + EPS; if (it.kind == HOLE) dV = std::max(dV, c.drill / 2 + B.h2h - 1e-6); double D = std::max(dT, dV); if (D < 0) continue;
        eachCell(it.s, D, [&](int x, int y) { double d = it.s.core({gx + x * h, gy + y * h}) - it.s.r; int i = y * W + x; if (d < dT) for (int l = 0; l < L; l++) if (it.layers >> l & 1) s.trk[(size_t)l * N + i] = 1; if (d < dV) s.via[i] = 1; }); }
      s.stubs.clear(); for (int k : B.nets[n].pads) { Shape g0 = region(k, inset(n, false)); vector<int> dummy;
        for (int l = 0; l < L; l++) if (B.pads[k].layers >> l & 1) { bool any = false; vector<std::pair<double, int>> cand;
          eachCell(B.pads[k].s, 0.8, [&](int x, int y) { size_t i = (size_t)l * N + (size_t)y * W + x; if (s.trk[i]) return; P p{gx + x * h, gy + y * h}; double d = dist(snap(g0, p), p); if (d < 1e-6) any = true; else cand.push_back({d, (int)i}); });
          if (any) continue; std::sort(cand.begin(), cand.end()); int m = 0;
          for (auto& c : cand) { P p = posOf(c.second % N), a = snap(g0, p); if (legalSeg(n, l, a, p, &dummy)) { s.stubs.push_back({c.second, k, a}); if (++m >= 6) break; } } } }
      s.reg.assign((size_t)N * L, 0); vector<int> q; int id = 0;
      for (int i = 0; i < N * L; i++) if (!s.trk[i] && !s.reg[i]) { if (id < 65000) id++; q.assign(1, i); s.reg[i] = (uint16_t)id; while (!q.empty()) { int c = q.back(); q.pop_back(); for (int d : {1, -1, W, -W, W + 1, W - 1, 1 - W, -W - 1}) if (!s.trk[c + d] && !s.reg[c + d]) { s.reg[c + d] = (uint16_t)id; q.push_back(c + d); } } }
      s.regs = id + 1; }
    dyns.clear(); ownV.assign(N, 0); size_t M = (size_t)N * L; cs.assign(M, {0, 0}); sE.assign(M, 0); tE.assign(M, 0); tick = 0;
  }
  template <class F> void eachCell(const Shape& s, double D, F f) {
    int y0 = std::max(0, (int)std::ceil((s.c.y - s.ey() - D - gy) / h)), y1 = std::min(H - 1, (int)std::floor((s.c.y + s.ey() + D - gy) / h)); int x0 = std::max(0, (int)std::ceil((s.c.x - s.ex() - D - gx) / h)), x1 = std::min(W - 1, (int)std::floor((s.c.x + s.ex() + D - gx) / h));
    for (int y = y0; y <= y1; y++) for (int x = x0; x <= x1; x++) f(x, y);
  }
  // all cells within D of segment a-b, row by row
  template <class F> void stamp(P a, P b, double D, F f) {
    int y0 = std::max(0, (int)std::ceil((std::min(a.y, b.y) - D - gy) / h)), y1 = std::min(H - 1, (int)std::floor((std::max(a.y, b.y) + D - gy) / h));
    P d = b - a; double l = len(d); P n = l > 1e-9 ? P{-d.y / l * D, d.x / l * D} : P{0, 0};
    for (int y = y0; y <= y1; y++) { double Y = gy + y * h, lo = 1e18, hi = -1e18; auto put = [&](double x) { lo = std::min(lo, x); hi = std::max(hi, x); };
      for (P q : {a, b}) { double k = D * D - (Y - q.y) * (Y - q.y); if (k >= 0) { k = std::sqrt(k); put(q.x - k); put(q.x + k); } }
      if (l > 1e-9 && std::fabs(d.y) > 1e-9) for (int s = -1; s <= 1; s += 2) { double t = (Y - (a.y + s * n.y)) / d.y; if (t >= 0 && t <= 1) put(a.x + s * n.x + t * d.x); }
      if (lo > hi) continue; int x0 = std::max(0, (int)std::ceil((lo - gx) / h)), x1 = std::min(W - 1, (int)std::floor((hi - gx) / h)); if (x0 <= x1) f(y * W + x0, y * W + x1); }
  }
  void put(Dyn& D, int o, const Cap& k, int sgn) {
    const double mg = 0.0072; auto& c = D.c; auto& q = B.nets[o].c; double cc = std::max(c.clr, q.clr);
    auto add = [&](uint8_t* m) { return [m, sgn](int i, int j) { for (; i <= j; i++) m[i] = (uint8_t)(m[i] + sgn); }; };
    if (k.layer >= 0) { stamp(k.a, k.b, c.w / 2 + cc + q.w / 2 + mg, add(&D.T[(size_t)k.layer * N])); stamp(k.a, k.b, c.via / 2 + cc + q.w / 2 + EPS, add(&D.V[0])); }
    else { for (int l = 0; l < L; l++) stamp(k.a, k.a, c.w / 2 + cc + q.via / 2 + mg, add(&D.T[(size_t)l * N])); stamp(k.a, k.a, std::max(c.drill / 2 + q.drill / 2 + B.h2h - 1e-6, c.via / 2 + q.via / 2 + cc + EPS), add(&D.V[0])); }
  }
  void buildDyn(int n) {
    auto& c = B.nets[n].c; Dyn* D = nullptr; for (auto& d : dyns) if (d->c.w == c.w && d->c.clr == c.clr && d->c.via == c.via && d->c.drill == c.drill) D = d.get();
    if (!D) { dyns.push_back(std::make_unique<Dyn>()); D = dyns.back().get(); D->c = c; D->T.assign((size_t)N * L, 0); D->V.assign(N, 0); D->on.resize(B.nets.size()); }
    for (int o : work) { capTmp.clear(); auto& r = R[o]; if (o != n) { for (auto& e : r.e) if (e.alive) capTmp.push_back({r.n[e.a].p, r.n[e.b].p, e.layer}); for (auto& v : r.n) if (v.alive && v.via) capTmp.push_back({v.p, v.p, -1}); }
      auto& on = D->on[o]; for (size_t i = 0; i < std::max(on.size(), capTmp.size()); i++) { if (i < on.size() && i < capTmp.size() && on[i] == capTmp[i]) continue; if (i < on.size()) put(*D, o, on[i], -1); if (i < capTmp.size()) put(*D, o, capTmp[i], 1); }
      on = capTmp; }
    dynT = &D->T[0]; dynV = &D->V[0]; ownTick++; for (auto& v : R[n].n) if (v.alive && v.via) stamp(v.p, v.p, c.drill + B.h2h - 1e-6, [&](int i, int j) { for (; i <= j; i++) ownV[i] = ownTick; });
  }
  uint32_t ownTick = 0;
  struct Tune { double pen = 5, viaMul = 1; double layMul[8] = {1, 1, 1, 1, 1, 1, 1, 1}; };
  int cellOf(P p) { int x = (int)std::lround((p.x - gx) / h), y = (int)std::lround((p.y - gy) / h); return std::clamp(y, 0, H - 1) * W + std::clamp(x, 0, W - 1); }
  P posOf(int c) { return {gx + (c % W) * h, gy + (c / W) * h}; }
  // Search from component src to any other component (or the plane). Returns cells (layer*N+cell), last = target; planeEnd: finish with a via.
  bool search(int n, int src, const Tune& T, vector<int>& path, bool& planeEnd, double limit = 1e18) {
    searches++; tick++; Route& r = R[n]; auto& ps = B.nets[n].pads; int nn = (int)r.n.size(); bool pl = B.nets[n].plane >= 0; int pid = pl ? fnd(planeId(n)) : -1; if (src == pid) return false;
    double bx0 = 1e9, by0 = 1e9, bx1 = -1e9, by1 = -1e9; auto& S = st[n]; vector<int> srcs; vector<uint8_t> tReg(S.regs, 0); const double vNeed = pl ? 0 : viaCost * T.viaMul;
    double c1[8], c2[8]; double mn = 1e9; for (int l = 0; l < L; l++) { c1[l] = h * T.layMul[l]; c2[l] = c1[l] * M_SQRT2; mn = std::min(mn, T.layMul[l]); }
    auto mark = [&](int l, int c, int comp) { size_t i = (size_t)l * N + c; if (S.trk[i]) return; if (comp == src) { if (sE[i] != tick) { sE[i] = tick; srcs.push_back((int)i); } } else { tE[i] = tick; tReg[S.reg[i]] = 1; P p = posOf(c); bx0 = std::min(bx0, p.x); bx1 = std::max(bx1, p.x); by0 = std::min(by0, p.y); by1 = std::max(by1, p.y); } };
    for (size_t k = 0; k < ps.size(); k++) { const Pad& d = B.pads[ps[k]]; int comp = fnd(nn + (int)k); Shape g0 = region(ps[k], inset(n, false));
      eachCell(g0, 1e-6, [&](int x, int y) { if (dist(snap(g0, {gx + x * h, gy + y * h}), {gx + x * h, gy + y * h}) < 1e-6) { for (int l = 0; l < L; l++) if (d.layers >> l & 1) mark(l, y * W + x, comp); } });
      for (auto& t : S.stubs) if (t.pad == ps[k]) mark(t.cell / N, t.cell % N, comp); }
    for (int i = 0; i < nn; i++) if (r.n[i].alive && r.n[i].via) for (int l = 0; l < L; l++) mark(l, cellOf(r.n[i].p), fnd(i));
    for (auto& e : r.e) if (e.alive) { P a = r.n[e.a].p, b = r.n[e.b].p; int m = (int)(dist(a, b) / (h * .7)) + 1; int comp = fnd(e.a), last = -1; for (int i = 0; i <= m; i++) { int c = cellOf(lerp(a, b, (double)i / m)); if (c != last) mark(e.layer, last = c, comp); } }
    if (!pl && bx0 > bx1) return false;
    const double q = 0.02, iq = 1 / q; double pcap = pl ? viaCost * T.viaMul : 1e18; for (auto& b : buckets) b.clear(); size_t cur = 0;
    hX.resize(W); hY.resize(H); for (int x = 0; x < W; x++) hX[x] = (float)(std::max({bx0 - gx - x * h, gx + x * h - bx1, 0.0}) * mn); for (int y = 0; y < H; y++) hY[y] = (float)(std::max({by0 - gy - y * h, gy + y * h - by1, 0.0}) * mn);
    const float cap = (float)std::min(pcap, 1e6), fq = (float)iq, vn = (float)vNeed; const uint16_t* reg = &S.reg[0]; const uint8_t* trk = &S.trk[0]; const uint32_t tk = tick << 9;
    auto push = [&](int i, int x, int y, float gg, uint32_t p) { Cell& c = cs[i]; if ((c.tag & ~511u) == tk && (c.tag & 256 || c.g <= gg + 1e-6f)) return; c.tag = tk | p; c.g = gg;
      float a = hX[x], e = hY[y], o = a > e ? a + 0.41421356f * e : e + 0.41421356f * a; if (o > cap) o = cap; size_t b = (size_t)((gg + o + (tReg[reg[i]] ? 0 : vn)) * fq); if (b >= buckets.size()) buckets.resize(b + 64); buckets[b > cur ? b : cur].push_back({gg, i}); };
    double pen = T.pen * h; bool hard = T.pen > 1e6; auto ent = [&](size_t i) -> double { return dynT[i] ? pen * dynT[i] : 0; };
    const int dx[8] = {1, 1, 0, -1, -1, -1, 0, 1}, dy[8] = {0, 1, 1, 1, 0, -1, -1, -1}; int goal = -1; planeEnd = false; double bestPl = 1e18; int plCell = -1;
    for (int i : srcs) { if (hard && dynT[i]) continue; push(i, i % N % W, i % N / W, (float)ent(i), 200); }
    for (cur = 0; cur < buckets.size() && goal < 0; cur++) {
      if (cur * q > limit) { hitLimit = true; return false; }
      if (bestPl <= cur * q) { goal = plCell; planeEnd = true; break; }
      while (!buckets[cur].empty()) { auto [gg, i] = buckets[cur].back(); buckets[cur].pop_back(); if (cs[i].tag & 256 || gg > cs[i].g + 1e-6f) continue; cs[i].tag |= 256; popped++;
        if (tE[i] == tick) { goal = i; break; } int l = i / N, c = i - l * N, cy = c / W, cx = c - cy * W; const float s1 = (float)c1[l], s2 = (float)c2[l], pf = (float)pen;
        for (int d = 0; d < 8; d++) { int j = i + dx[d] + dy[d] * W; if (trk[j]) continue; int k = dynT[j]; if (hard && k) continue; push(j, cx + dx[d], cy + dy[d], gg + (d & 1 ? s2 : s1) + pf * (float)k, (uint32_t)d); }
        if (!S.via[c] && ownV[c] != ownTick && !(hard && dynV[c])) { double vc = viaCost * T.viaMul + (dynV[c] ? T.pen * .6 * dynV[c] : 0); if (pl) { if (gg + vc < bestPl) { bestPl = gg + vc; plCell = i; } }
          else for (int m = 0; m < L; m++) if (m != l) { size_t j = (size_t)m * N + c; if (!S.trk[j] && !(hard && dynT[j])) push((int)j, cx, cy, (float)(gg + vc + ent(j)), (uint32_t)(100 + l)); } }
      } }
    if (goal < 0 && plCell >= 0) { goal = plCell; planeEnd = true; } if (goal < 0) return false;
    path.clear(); for (int i = goal;;) { path.push_back(i); int p = (int)(cs[i].tag & 255); if (p == 200) break; if (p >= 100) i = (p - 100) * N + i % N; else i -= dx[p] + dy[p] * W; } std::reverse(path.begin(), path.end()); return true;
  }
  // attach a path end at grid position p on layer l to the net's own copper; returns the node to continue from
  int attach(int n, int l, P p, bool via) {
    Route& r = R[n]; double best = 1e9; int bn = -1, be = -1; P bp;
    for (size_t i = 0; i < r.n.size(); i++) if (r.n[i].alive && r.n[i].via) { double d = dist(r.n[i].p, p); if (d < best) { best = d; bn = (int)i; } }
    if (bn >= 0 && best < h * .75) return bn; best = 1e9; bn = -1;
    int pad = padAt(n, l, p, false);
    if (pad < 0) for (auto& t : st[n].stubs) if (t.cell / N == l && dist(posOf(t.cell % N), p) < 1e-6) { bool own = false; for (auto& v : r.n) own |= v.alive && dist(v.p, p) < 1e-6 && v.layer == l; if (own) break;
      int a = addNode(n, t.land, l, false, t.pad), b = addNode(n, p, l, false); addEdge(n, a, b, l); return b; }
    if (pad >= 0) return via ? -2 : addNode(n, p, l, false, pad);
    for (size_t i = 0; i < r.e.size(); i++) if (r.e[i].alive && r.e[i].layer == l) { P q = closestOnSeg(p, r.n[r.e[i].a].p, r.n[r.e[i].b].p); double d = dist(q, p); if (d < best) { best = d; be = (int)i; bp = q; } }
    if (be < 0 || best > h * .8) return -1;
    int a = r.e[be].a, b = r.e[be].b, v; if (dist(bp, r.n[a].p) < 1e-3 && r.n[a].pad < 0 && r.n[a].deg < MAXDEG - 1) v = a; else if (dist(bp, r.n[b].p) < 1e-3 && r.n[b].pad < 0 && r.n[b].deg < MAXDEG - 1) v = b;
    else { delEdge(n, be); v = addNode(n, bp, l, false); addEdge(n, a, v, l); addEdge(n, v, b, l); }
    if (best < 1e-6) return v; if (!legalSeg(n, l, bp, p)) return -1; int q = addNode(n, p, l, false); addEdge(n, v, q, l); return q;
  }
  // chain of an edge between branch points / pads (through vias on signal nets)
  void ripChain(int n, int e) {
    if (!R[n].e[e].alive) return; bool pl = B.nets[n].plane >= 0; vector<int> del{e};
    for (int s = 0; s < 2; s++) { int v = s ? R[n].e[e].b : R[n].e[e].a, c = e; while (R[n].n[v].deg == 2 && R[n].n[v].pad < 0 && !(pl && R[n].n[v].via)) { int f = R[n].n[v].adj[0] == c ? R[n].n[v].adj[1] : R[n].n[v].adj[0]; if (f == e) break; del.push_back(f); v = other(n, f, v); c = f; } }
    for (int f : del) delEdge(n, f);
  }
  // ---------------------------------------------------------------- undo log per move
  std::map<int, Route> saved; vector<int> dirty; vector<uint8_t> isDirty;
  void touch(int n) { if (!saved.count(n)) saved.emplace(n, R[n]); }
  void rollback() { for (auto& s : saved) { unindex(s.first); R[s.first] = std::move(s.second); reindex(s.first); } saved.clear(); }
  void push(int n) { if (!isDirty[n]) { isDirty[n] = 1; dirty.push_back(n); } }

  // Connect everything in `dirty`; a path may cut other nets, which are then ripped and queued.
  bool connectAll(Tune T, int maxRip, double grow, double slack = 1e18) {
    double base = 0; if (slack < 1e17) { for (auto& s : saved) base += costOf(s.first, s.second); }
    int rips = 0; vector<int> path; bool ok = true;
    while (!dirty.empty()) {
      int k = rng.i((int)dirty.size()), n = dirty[k]; dirty[k] = dirty.back(); dirty.pop_back(); isDirty[n] = 0; if (!saved.count(n)) { touch(n); if (slack < 1e17) base += cost(n); } R[n].open = 0; prune(n); tidyVias(n);
      int guard = 0, last = 1 << 30; bool built = false;
      while (true) {
        comps(n); auto rt = padRoots(n); int pid = B.nets[n].plane >= 0 ? fnd(planeId(n)) : -1; if (rt.size() <= 1) break;
        if ((int)rt.size() >= last && !(learned && ++guard < 30) && ++guard > 2) { noProg++; R[n].open = (int)rt.size() - 1; ok = false; break; } last = (int)rt.size(); learned = false;
        int src; do src = rt[rng.i((int)rt.size())]; while (src == pid);
        if (!built) buildDyn(n); built = false; bool pe; Tune U = T; if (rips >= maxRip) U.pen = 1e9;
        double lim = 1e18; if (slack < 1e17) { double c = 0; for (auto& s : saved) c += cost(s.first); lim = (base + slack - c) * 1.08 + 1; } hitLimit = false;
        if (!search(n, src, U, path, pe, lim)) { if (hitLimit) { early++; for (int d : dirty) isDirty[d] = 0; dirty.clear(); return false; } R[n].open = (int)rt.size() - 1; ok = false; break; }
        int nr = commit(n, path, pe); rips += nr; if (nr) T.pen *= grow;
        if (slack < 1e17) { double c = 0; for (auto& s : saved) c += cost(s.first); base = 0; for (auto& s : saved) base += costOf(s.first, s.second); if (c > base + slack) { early++; for (int d : dirty) isDirty[d] = 0; dirty.clear(); return false; } }
      }
      compact(n);
    }
    return ok;
  }
  // a grid step may cut a rounded corner by a few microns: block the cell for this net and search again
  void learn(int n, const vector<int>& path) {
    vector<int> dummy; for (size_t i = 0; i + 1 < path.size(); i++) { int l = path[i] / N; if (l != path[i + 1] / N) continue; if (legalSeg(n, l, posOf(path[i] % N), posOf(path[i + 1] % N), &dummy)) continue;
      int c = padAt(n, l, posOf(path[i + 1] % N), false) >= 0 ? path[i] : path[i + 1]; st[n].trk[c] = 1; learned = true; }
  }
  bool learned = false;
  int commit(int n, vector<int>& path, bool planeEnd) {
    Route& r = R[n]; vector<int> hits; size_t m = path.size();
    // split into layer runs with corner points
    struct Run { int l; vector<P> p; }; vector<Run> runs;
    for (size_t i = 0; i < m; i++) { int l = path[i] / N; P p = posOf(path[i] % N); if (runs.empty() || runs.back().l != l) runs.push_back({l, {p}}); else { auto& q = runs.back().p; if (q.size() >= 2) { P a = q[q.size() - 1] - q[q.size() - 2], b = p - q.back(); if (std::fabs(a.x * b.y - a.y * b.x) < 1e-9 * 1 && dot(a, b) > 0) { q.back() = p; continue; } } q.push_back(p); } }
    for (auto& u : runs) for (size_t i = 0; i + 1 < u.p.size(); i++) if (!legalSeg(n, u.l, u.p[i], u.p[i + 1], &hits)) { learn(n, path); return 0; }
    for (int c : {path.front(), path.back()}) for (auto& t : st[n].stubs) if (t.cell == c) legalSeg(n, c / N, t.land, posOf(c % N), &hits);
    for (size_t i = 0; i + 1 < runs.size(); i++) legalVia(n, runs[i + 1].p[0], -1, &hits); if (planeEnd) legalVia(n, runs.back().p.back(), -1, &hits);
    // path ends may sit a fraction of a cell off own copper: their stubs count too
    int rip = 0; std::sort(hits.begin(), hits.end()); hits.erase(std::unique(hits.begin(), hits.end()), hits.end());
    vector<Item> hi; for (int id : hits) hi.push_back(items[id]);
    for (auto& it : hi) { if (it.net == n) continue; touch(it.net); rip++; push(it.net); if (it.kind == TRACK) ripChain(it.net, it.ref); else delNode(it.net, it.ref); }
    // build
    int prev = -1; for (size_t u = 0; u < runs.size(); u++) { auto& q = runs[u]; bool lastRun = u + 1 == runs.size(); bool viaAfter = !lastRun || planeEnd;
      if (u == 0) { prev = attach(n, q.l, q.p[0], viaAfter && q.p.size() == 1 && padAt(n, q.l, q.p[0], true) >= 0); if (prev == -1) return rip; }
      size_t e = q.p.size(); int endNode = -1; if (lastRun && !planeEnd) { if (e == 1 && u > 0) { /* via lands on own copper */ int t = attach(n, q.l, q.p[0], false); if (t >= 0 && t != prev && dist(r.n[t].p, r.n[prev].p) > 1e-9) addEdge(n, prev, t, q.l); else if (t >= 0 && t != prev) { if (r.n[t].pad >= 0 && r.n[t].deg == 0) { r.n[prev].pad = r.n[t].pad; delNode(n, t); } else addEdge(n, prev, t, q.l); } break; } endNode = attach(n, q.l, q.p[e - 1], false); }
      for (size_t i = 1; i < e; i++) { int v; if (i + 1 == e && lastRun && !planeEnd) { v = endNode; if (v < 0) return rip; } else if (i + 1 == e && viaAfter) { int pad = padAt(n, q.l, q.p[i], true); v = addNode(n, q.p[i], 0, true, pad); } else v = addNode(n, q.p[i], q.l, false); if (v != prev) addEdge(n, prev, v, q.l); prev = v; }
      if (e == 1 && viaAfter) { int pad = padAt(n, q.l, q.p[0], true); int v = addNode(n, q.p[0], 0, true, prev == -2 ? pad : -1); if (prev >= 0) addEdge(n, prev, v, q.l); prev = v; }
    }
    return rip;
  }
  // ---------------------------------------------------------------- does each plane reach its vias and holes past the foreign ones?
  bool planesOk() {
    for (size_t k = 0; k < B.planeNets.size(); k++) { int n = B.planeNets[k]; vector<uint8_t> f(N, 1); double half = 0.13;
      auto cut = [&](const Shape& s, double D) { eachCell(s, D, [&](int x, int y) { if (s.core({gx + x * h, gy + y * h}) < s.r + D) f[y * W + x] = 0; }); };
      for (auto& e : B.edges) cut(e, B.edgeClr + half);
      for (auto& it : items) if (it.kind == HOLE && it.net != n) cut(it.s, B.holeClr + half);
      for (auto& p : B.pads) if (p.tht && p.net != n) cut(p.s, clr(n, p.net) + half);
      for (int o : work) if (o != n) for (auto& v : R[o].n) if (v.alive && v.via) cut(Shape::disc(v.p, B.nets[o].c.via / 2), clr(n, o) + half);
      vector<int> lab(N, 0), q; int best = 0, bc = 0, id = 0; for (int s = 0; s < N; s++) if (f[s] && !lab[s]) { id++; q.assign(1, s); lab[s] = id; for (size_t i = 0; i < q.size(); i++) { int c = q[i], x = c % W, y = c / W; if (x > 0 && f[c - 1] && !lab[c - 1]) lab[c - 1] = id, q.push_back(c - 1); if (x < W - 1 && f[c + 1] && !lab[c + 1]) lab[c + 1] = id, q.push_back(c + 1); if (y > 0 && f[c - W] && !lab[c - W]) lab[c - W] = id, q.push_back(c - W); if (y < H - 1 && f[c + W] && !lab[c + W]) lab[c + W] = id, q.push_back(c + W); } if ((int)q.size() > bc) bc = (int)q.size(), best = id; }
      auto touchOk = [&](const Shape& s) { bool ok = false; eachCell(s, half, [&](int x, int y) { if (lab[y * W + x] == best && s.core({gx + x * h, gy + y * h}) < s.r + half - .02) ok = true; }); return ok; };
      for (auto& v : R[n].n) if (v.alive && v.via && !touchOk(Shape::disc(v.p, B.nets[n].c.via / 2))) return false;
      for (int p : B.nets[n].pads) if (B.pads[p].tht && !touchOk(B.pads[p].s)) return false; }
    return true;
  }
  // full exact self-check; returns the number of clearance faults
  int verify() {
    int bad = 0; for (int n : work) { for (auto& e : R[n].e) if (e.alive && !legalSeg(n, e.layer, R[n].n[e.a].p, R[n].n[e.b].p)) { bad++; fprintf(stderr, "fault: track %s (%.3f,%.3f)-(%.3f,%.3f) %s\n", B.nets[n].name.c_str(), R[n].n[e.a].p.x, R[n].n[e.a].p.y, R[n].n[e.b].p.x, R[n].n[e.b].p.y, B.layers[e.layer].c_str()); }
      for (auto& v : R[n].n) if (v.alive && v.via && !legalVia(n, v.p, v.item)) { bad++; fprintf(stderr, "fault: via %s (%.3f,%.3f)\n", B.nets[n].name.c_str(), v.p.x, v.p.y); }
      comps(n); int o = (int)padRoots(n).size() - 1; if (o) fprintf(stderr, "open: %s %d\n", B.nets[n].name.c_str(), o); }
    return bad;
  }
  void write(const string& path, const vector<Route>& S) {
    size_t cut = B.text.rfind(')'); string o = B.text.substr(0, cut); char b[400];
    for (int n : work) { auto& c = B.nets[n].c;
      for (auto& e : S[n].e) if (e.alive) { P p = S[n].n[e.a].p, q = S[n].n[e.b].p; if (dist(p, q) < 1e-6) continue; snprintf(b, sizeof b, "\t(segment (start %.6f %.6f) (end %.6f %.6f) (width %g) (layer \"%s\") (net %d))\n", p.x, p.y, q.x, q.y, c.w, B.layers[e.layer].c_str(), B.nets[n].num); o += b; }
      for (auto& v : S[n].n) if (v.alive && v.via) { snprintf(b, sizeof b, "\t(via (at %.6f %.6f) (size %g) (drill %g) (layers \"F.Cu\" \"B.Cu\") (net %d))\n", v.p.x, v.p.y, c.via, c.drill, B.nets[n].num); o += b; } }
    o += ")\n"; string t = path + ".tmp"; { std::ofstream f(t); f << o; } rename(t.c_str(), path.c_str());
  }
#include "search.h"
};

int main(int argc, char** argv) {
  if (argc < 4) { fprintf(stderr, "usage: route <in.kicad_pcb> <out.kicad_pcb> <seconds>\n"); return 2; }
  double t0 = nowS(), T = atof(argv[3]); Board b = loadBoard(argv[1]);
  double vc = getenv("VIA_COST") ? atof(getenv("VIA_COST")) : 10.0;
  Router r(b, vc); if (getenv("SEED")) r.rng.s += 7919ull * (uint64_t)atoll(getenv("SEED"));
  fprintf(stderr, "%zu pads, %zu nets to route, %zu signal layers, grid %dx%d, load %.2fs\n", b.pads.size(), r.work.size(), b.layers.size(), r.W, r.H, nowS() - t0);
  r.write(argv[2], r.R);
  r.run(argv[2], t0, T);
  return 0;
}
