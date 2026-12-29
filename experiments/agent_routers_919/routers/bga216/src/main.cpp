// Autorouter: exact-clearance grid maze search, negotiated congestion, then ejection-based improvement.
#include <chrono>
#include <csignal>
#include <memory>
#include <queue>
#include <random>
#include "board.hpp"
typedef std::chrono::steady_clock Clk;
static const int DX[8] = {1, 1, 0, -1, -1, -1, 0, 1}, DY[8] = {0, 1, 1, 1, 0, -1, -1, -1};
static double envd(const char* n, double d) { const char* v = getenv(n); return v ? atof(v) : d; }

struct TM { double w, clr; };                 // a kind of track: width and clearance
struct VM { double d, hole, clr; };           // a kind of via
struct Seg { double x1, y1, x2, y2; int l, tm; };
struct Path { vector<int> key; vector<uint8_t> neck; int endVia = -1; vector<Seg> segs; vector<int> vias; int cost = 0; int comp = 0; double bb[4]; };
struct Term { int pad; vector<int> cells; bool thru; };

struct Router {
  Board& b; Clk::time_point t0 = Clk::now(); double limit; std::mt19937 rng{12345};
  double h, ox, oy; int W, H, N, L; vector<int> sig, sigOf;                  // signal layer <-> board layer
  vector<TM> tm; vector<VM> vm; vector<int> wide, neck, via;                  // per net
  struct Cell { int16_t s; uint16_t n; };                                      // s: fixed copper (0 none, net, -1 several), n: moving copper
  vector<vector<Cell>> tc, vc;                                                 // per track kind and layer, per via kind
  vector<float> hist, vhist; vector<int> routable; vector<vector<Term>> terms; vector<vector<Path>> paths;
  vector<char> isPlane; int V = 400; int bend = 3; double pf = 0; bool hard = false; double neckMul = 1.5;
  struct Nd { int g; uint32_t ep; int lv; uint8_t dir, fl; }; vector<Nd> nd; uint32_t ep = 0;
  vector<uint32_t> cep, bep; vector<int16_t> cid; uint32_t ce = 0; vector<vector<int>> compCells; vector<char> compDone, compMulti; vector<int> termComp;
  static constexpr long OPEN = 20000;   // price of an open connection (one via is V = 400)
  long searches = 0, pops = 0;
  int unit = 10, unitD = 14;   // cost of one straight and one diagonal step (100 per mm)
  Router(Board& b, double lim) : b(b), limit(lim) {}
  double now() { return std::chrono::duration<double>(Clk::now() - t0).count(); }
  double X(int c) { return ox + (c % N % W) * h; } double Y(int c) { return oy + (c % N / W) * h; }

  // ---- shapes on the grid ----
  // visit the cells whose centre is closer than R to the segment (a convex shape: one run of cells per row)
  template <class F> void capsule(double ax, double ay, double bx, double by, double R, F f, bool moving = false) {
    R -= 1e-6; const double Rc = moving && R > h ? sqrt(R * R + h * h / 2) : R;   // round ends: a diagonal step passes closer than its two cells
    double dx = bx - ax, dy = by - ay, len = hypot(dx, dy); int j0 = std::max(0, (int)ceil((std::min(ay, by) - Rc - oy) / h)), j1 = std::min(H - 1, (int)floor((std::max(ay, by) + Rc - oy) / h));
    for (int j = j0; j <= j1; j++) { double y = oy + j * h, lo = 1e18, hi = -1e18;
      auto disc = [&](double cx, double cy) { double d = Rc * Rc - (y - cy) * (y - cy); if (d >= 0) { d = sqrt(d); lo = std::min(lo, cx - d); hi = std::max(hi, cx + d); } }; disc(ax, ay); disc(bx, by);
      if (len > 1e-9) { double ux = dx / len, uy = dy / len, a = -1e18, c = 1e18; bool ok = true;     // strip: |cross|<=R and 0<=t<=len
        auto lim = [&](double k, double m, double p, double q) { if (fabs(k) < 1e-12) { if (m < p || m > q) ok = false; return; } double s = (p - m) / k, t = (q - m) / k; if (s > t) std::swap(s, t); a = std::max(a, s); c = std::min(c, t); };
        lim(uy, -uy * ax - ux * (y - ay), -R, R); lim(ux, -ux * ax + uy * (y - ay), 0, len); if (ok && a <= c) { lo = std::min(lo, a); hi = std::max(hi, c); } }
      if (lo > hi) continue; int i0 = std::max(0, (int)ceil((lo - ox) / h)), i1 = std::min(W - 1, (int)floor((hi - ox) / h)); for (int i = i0; i <= i1; i++) f(j * W + i); } }
  double viaR(const VM& v, const TM& t) { return std::max(v.d / 2 + std::max(v.clr, t.clr), v.hole / 2 + b.ru.holeClr) + t.w / 2; }
  double viaV(const VM& v, const VM& u) { return std::max(v.d / 2 + u.d / 2 + std::max(v.clr, u.clr), v.hole / 2 + u.hole / 2 + b.ru.h2h); }
  void stamp(int net, const Path& p, int d) {
    for (auto& s : p.segs) { const TM& t = tm[s.tm]; for (size_t m = 0; m < tm.size(); m++) { Cell* a = tc[m].data() + (size_t)s.l * N; capsule(s.x1, s.y1, s.x2, s.y2, t.w / 2 + tm[m].w / 2 + std::max(t.clr, tm[m].clr), [&](int c) { a[c].n += d; }, true); }
      for (size_t m = 0; m < vm.size(); m++) { Cell* a = vc[m].data(); capsule(s.x1, s.y1, s.x2, s.y2, viaR(vm[m], t), [&](int c) { a[c].n += d; }); } }
    const VM& v = vm[via[net]]; for (int c : p.vias) { double x = X(c), y = Y(c);
      for (size_t m = 0; m < tm.size(); m++) for (int l = 0; l < L; l++) { Cell* a = tc[m].data() + (size_t)l * N; capsule(x, y, x, y, viaR(v, tm[m]), [&](int c) { a[c].n += d; }, true); }
      for (size_t m = 0; m < vm.size(); m++) { Cell* a = vc[m].data(); capsule(x, y, x, y, viaV(vm[m], v), [&](int c) { a[c].n += d; }); } } }
  void stampNet(int n, int d) { for (auto& p : paths[n]) stamp(n, p, d); }

  // ---- set-up ----
  // with `from`, the grid is the given one refined by two
  void init(double hs, const Router* from = nullptr) {
    int nn = b.netName.size();
    // Finest pitch between pads of one part, and of area arrays (parts with many small round pads).
    double wmin = 1e9, cmin = 1e9; vector<int> np(nn, 0); for (auto& p : b.pads) np[p.net]++;
    for (int n = 1; n < nn; n++) if (np[n] > 1) { wmin = std::min(wmin, b.cls[n].w); cmin = std::min(cmin, b.cls[n].clr); }
    std::map<int, vector<const Pad*>> byPart; for (auto& p : b.pads) byPart[p.part].push_back(&p); double gridPitch = 0; std::set<int> gridNets;
    for (auto& kv : byPart) { auto& v = kv.second; if (v.size() < 40) continue; double pm = 1e9; int inner = 0; for (auto* p : v) { double best = 1e9; int near = 0; for (auto* q : v) if (q != p) best = std::min(best, hypot(p->x - q->x, p->y - q->y)); for (auto* q : v) if (q != p && hypot(p->x - q->x, p->y - q->y) < best * 1.1) near++; pm = std::min(pm, best); inner += near == 4; }
      if (inner * 4 > (int)v.size()) { gridPitch = gridPitch ? std::min(gridPitch, pm) : pm; for (auto* p : v) gridNets.insert(p->net); } }
    // Grid step: the largest one of 0.05 mm steps at which a pad-array pitch is a whole number of steps and a track still
    // fits between vias on the array diagonal; 0.1 mm without an array.
    h = hs > 0 ? hs : 0.1; if (gridPitch) { double k = gridPitch / h; if (fabs(k - round(k)) > 1e-3) h = gridPitch / ceil(k); } unit = (int)lround(100 * h); unitD = unit * 14 / 10;
    // Vias: class size, but in a pad array the smallest legal via if only that leaves plane copper between vias on the diagonal.
    double diag = gridPitch * M_SQRT2; bool shrink = false; double dmin = std::max(b.ru.viaD, b.ru.drill + 2 * b.ru.ann);
    wide.assign(nn, 0); neck = via = wide; auto addT = [&](TM t) { for (size_t i = 0; i < tm.size(); i++) if (tm[i].w == t.w && tm[i].clr == t.clr) return (int)i; tm.push_back(t); return (int)tm.size() - 1; };
    auto addV = [&](VM t) { for (size_t i = 0; i < vm.size(); i++) if (vm[i].d == t.d && vm[i].hole == t.hole && vm[i].clr == t.clr) return (int)i; vm.push_back(t); return (int)vm.size() - 1; };
    for (int n = 1; n < nn; n++) if (np[n] > 1) { auto& c = b.cls[n]; double d = c.viaD, o = c.viaH;
      if (gridPitch && diag - d - 2 * b.planeClr < b.planeMinT && gridNets.count(n)) { d = std::min(d, dmin); o = std::min(o, b.ru.drill); shrink = true; }
      wide[n] = addT({c.w, c.clr}); neck[n] = addT({std::min(c.w, wmin), c.clr}); via[n] = addV({d, o, c.clr}); }
    // Grid origin: the phase that puts most pad centres on grid points.
    auto phase = [&](bool y) { std::map<int, int> m; int per = lround(h * 1e4); for (auto& p : b.pads) { int v = lround((y ? p.y : p.x) * 1e4) % per; m[v]++; } int best = 0, bc = -1; for (auto& kv : m) if (kv.second > bc) bc = kv.second, best = kv.first; return best / 1e4; };
    ox = from ? from->ox : phase(false); ox += floor((b.x0 - ox) / h) * h; oy = from ? from->oy : phase(true); oy += floor((b.y0 - oy) / h) * h; W = ceil((b.x1 - ox) / h) + 1; H = ceil((b.y1 - oy) / h) + 1; N = W * H;
    sigOf.assign(b.layers.size(), -1); for (size_t l = 0; l < b.layers.size(); l++) if (b.planeNet[l] < 0) { sigOf[l] = sig.size(); sig.push_back(l); } L = sig.size();
    isPlane.assign(nn, 0); for (int p : b.planeNet) if (p > 0) isPlane[p] = 1;
    tc.assign(tm.size(), vector<Cell>((size_t)L * N)); vc.assign(vm.size(), vector<Cell>(N));
    hist.assign((size_t)L * N, 0); vhist.assign(N, 0); nd.assign((size_t)L * N, {}); cep.assign((size_t)L * N, 0); cid.assign((size_t)L * N, 0); bep.assign(N, 0); paths.resize(nn); terms.resize(nn);
    auto put = [](int16_t& v, int net) { if (net <= 0) v = -1; else if (!v) v = net; else if (v != net) v = -1; };
    const double eps = .002;   // rounded pad shapes are drawn as polygons by the checker
    for (size_t pi = 0; pi < b.pads.size(); pi++) { auto& p = b.pads[pi]; double pc = p.net && np[p.net] ? b.cls[p.net].clr : b.ru.clr, m = p.r > 0 ? eps : 0;
      double hl = (p.holeLen - p.hole) / 2, hx = p.hx >= p.hy ? hl * cos(p.rot) : hl * sin(p.rot), hy = p.hx >= p.hy ? -hl * sin(p.rot) : hl * cos(p.rot);
      auto area = [&](double R, auto f, bool moving = false) { int i0 = std::max(0, (int)floor((p.x - p.bound - R - ox) / h)), i1 = std::min(W - 1, (int)ceil((p.x + p.bound + R - ox) / h)), j0 = std::max(0, (int)floor((p.y - p.bound - R - oy) / h)), j1 = std::min(H - 1, (int)ceil((p.y + p.bound + R - oy) / h));
        for (int j = j0; j <= j1; j++) for (int i = i0; i <= i1; i++) { bool cn; double d = p.dist(ox + i * h, oy + j * h, &cn); if (d < (moving && cn && R > h ? sqrt(R * R + h * h / 2) : R) - 1e-6) f(j * W + i); } };
      for (size_t t = 0; t < tm.size(); t++) for (int l = 0; l < L; l++) { Cell* s = tc[t].data() + (size_t)l * N; if (std::find(p.layers.begin(), p.layers.end(), sig[l]) != p.layers.end() && !p.npth) area(tm[t].w / 2 + std::max(tm[t].clr, pc) + m, [&](int c) { put(s[c].s, p.net); }, true);
        if (p.hole > 0) capsule(p.x - hx, p.y - hy, p.x + hx, p.y + hy, p.hole / 2 + std::max(b.ru.holeClr, p.npth ? tm[t].clr : 0) + tm[t].w / 2 + eps, [&](int c) { put(s[c].s, p.npth ? 0 : p.net); }, true); }
      for (size_t t = 0; t < vm.size(); t++) { Cell* s = vc[t].data(); if (!p.npth) area(std::max(vm[t].d / 2 + std::max(vm[t].clr, pc), vm[t].hole / 2 + b.ru.holeClr) + m, [&](int c) { put(s[c].s, p.net); });
        if (p.hole > 0) capsule(p.x - hx, p.y - hy, p.x + hx, p.y + hy, std::max(p.hole / 2 + vm[t].hole / 2 + b.ru.h2h, p.npth ? p.hole / 2 + b.ru.holeClr + vm[t].d / 2 : 0) + eps, [&](int c) { s[c].s = -1; }); }
      if (p.net && np[p.net] > 1 && !p.npth) { Term t; t.pad = pi; t.thru = p.thru; vector<int> cs; for (double in = std::min({.05, p.hx / 2, p.hy / 2}); cs.empty() && in > -.1; in -= .03) area(-in, [&](int c) { cs.push_back(c); });
        for (int l = 0; l < L; l++) if (std::find(p.layers.begin(), p.layers.end(), sig[l]) != p.layers.end()) for (int c : cs) t.cells.push_back(l * N + c); terms[p.net].push_back(t); } }
    auto edgeBlock = [&](double R, Cell* s) { for (int j = 0; j < H; j++) for (int i = 0; i < W; i++) { double x = ox + i * h, y = oy + j * h; if (x < b.x0 || x > b.x1 || y < b.y0 || y > b.y1) s[j * W + i].s = -1; } for (auto& e : b.edges) capsule(e.x1, e.y1, e.x2, e.y2, R, [&](int c) { s[c].s = -1; }); };
    for (size_t t = 0; t < tm.size(); t++) for (int l = 0; l < L; l++) edgeBlock(b.ru.edge + tm[t].w / 2, tc[t].data() + (size_t)l * N);
    for (size_t t = 0; t < vm.size(); t++) edgeBlock(b.ru.edge + vm[t].d / 2, vc[t].data());
    for (int n = 1; n < nn; n++) if (terms[n].size() > 1) routable.push_back(n);
    fprintf(stderr, "grid %.3f mm, %dx%d x %d signal layers, %zu nets, %zu track kinds, %zu via kinds, array pitch %.3f, small vias %d\n", h, W, H, L, routable.size(), tm.size(), vm.size(), gridPitch, shrink); }

  // ---- connected pieces of one net ----
  void components(int n) {
    ce++; auto& T = terms[n]; auto& P = paths[n]; int m = T.size() + P.size(); vector<int> uf(m); for (int i = 0; i < m; i++) uf[i] = i; auto find = [&](int a) { while (uf[a] != a) a = uf[a] = uf[uf[a]]; return a; };
    auto touch = [&](int k, int i) { if (cep[k] == ce) uf[find(i)] = find(cid[k]); else cep[k] = ce, cid[k] = i; };
    for (size_t i = 0; i < T.size(); i++) for (int k : T[i].cells) touch(k, i);
    for (size_t i = 0; i < P.size(); i++) { for (int k : P[i].key) touch(k, T.size() + i); for (int v : P[i].vias) { for (int l = 0; l < L; l++) touch(l * N + v, T.size() + i); capsule(X(v), Y(v), X(v), Y(v), vm[via[n]].hole + b.ru.h2h, [&](int c) { bep[c] = ce; }); } }
    vector<int> num(m, -1); compCells.clear(); compDone.clear(); compMulti.clear(); termComp.assign(T.size(), 0);
    for (int i = 0; i < m; i++) { int r = find(i); if (num[r] < 0) { num[r] = compCells.size(); compCells.emplace_back(); compDone.push_back(0); compMulti.push_back(0); } int c = num[r]; auto& cc = compCells[c];
      if (i < (int)T.size()) { termComp[i] = c; cc.insert(cc.end(), T[i].cells.begin(), T[i].cells.end()); if (T[i].thru) compMulti[c] = 1, compDone[c] |= isPlane[n]; }
      else { auto& p = P[i - T.size()]; p.comp = c; cc.insert(cc.end(), p.key.begin(), p.key.end()); for (int v : p.vias) for (int l = 0; l < L; l++) cc.push_back(l * N + v); for (int k : p.key) if (k >= N) compMulti[c] = 1; if (!p.vias.empty()) compMulti[c] = 1, compDone[c] |= isPlane[n]; } }
    for (size_t c = 0; c < compCells.size(); c++) for (int k : compCells[c]) cid[k] = c; }
  int openCount(int n) { components(n); int k = 0; for (char d : compDone) k += !d; return isPlane[n] ? k : k - 1; }

  // For a net with two pads: exact cost to its first pad past the fixed copper alone, from every cell that matters.
  // It is the A* estimate of all later searches of that net, and its value at the other pad is a lower bound for the net.
  vector<vector<uint16_t>> toPad; vector<int> lower; static constexpr uint16_t FAR = 65535;
  void bounds() { toPad.assign(b.netName.size(), {}); lower.assign(b.netName.size(), 0); hard = true; maxCost = 1 << 29; bend = -bend; std::set<int> no;   // no bend cost in a bound
    for (int n : routable) { components(n); if (terms[n].size() != 2 || isPlane[n] || compCells.size() != 2) { if (!isPlane[n]) { bend = -bend; paths[n].clear(); if (!complete(n)) no.insert(n); for (auto& p : paths[n]) lower[n] += p.cost * 9 / 10; stampNet(n, -1); paths[n].clear(); bend = -bend; } continue; }
      vector<uint16_t> m((size_t)L * N, FAR); mapOut = &m; Path p; if (search(n, termComp[0], p)) { lower[n] = mapBest; toPad[n] = std::move(m); } else no.insert(n); mapOut = nullptr; }
    bend = -bend; for (int n : no) fprintf(stderr, "net %s has no way alone on this grid\n", b.netName[n].c_str());
    if (skipHopeless) routable.erase(std::remove_if(routable.begin(), routable.end(), [&](int n) { return no.count(n) > 0; }), routable.end()); }
  bool skipHopeless = false;   // on the coarse grid such nets are left for the fine one
  vector<uint16_t>* mapOut = nullptr; int mapBest = 0;

  // ---- maze search from one piece of a net to any other piece (or, for a plane net, to any place for a via) ----
  // A* with a bucket queue; the last cell put in a bucket comes out first, so equal costs are followed in depth.
  struct Box { int x0, x1, y0, y1; bool top; }; struct Ent { int k, next; }; vector<Ent> pool; vector<int> head; vector<int> usedB; int maxCost = 1 << 29; double hw = 1; long popCap = 1L << 40;
  bool search(int n, int src, Path& out) { return hard ? search2<true>(n, src, out) : search2<false>(n, src, out); }
  template <bool HARD> bool search2(int n, int src, Path& out) {
    searches++; ep++; const int tw = wide[n], tn = neck[n], v = via[n]; const bool two = tw != tn, plane = isPlane[n];
    const Cell *cw = tc[tw].data(), *cn = tc[tn].data(), *cv = vc[v].data(); const int NB = 1 << 17; if (head.empty()) head.assign(NB, -1);
    vector<Box> box; if (!plane) for (size_t c = 0; c < compCells.size(); c++) if ((int)c != src) { Box q{W, 0, H, 0, !compMulti[c]}; for (int k : compCells[c]) { int i = k % N % W, j = k % N / W; q.x0 = std::min(q.x0, i); q.x1 = std::max(q.x1, i); q.y0 = std::min(q.y0, j); q.y1 = std::max(q.y1, j); } box.push_back(q); }
    const int hw16 = mapOut ? 16 : (int)(hw * 16 + .5); const uint16_t* tp = !mapOut && !toPad[n].empty() && src == termComp[1] ? toPad[n].data() : nullptr;
    auto est = [&](int l, int i, int j) { if (plane) return 0; if (tp) { int u = tp[l * N + j * W + i]; if (u != FAR) return u * hw16 / 16; } int best = 1 << 28; for (auto& q : box) { int dx = std::max({q.x0 - i, 0, i - q.x1}), dy = std::max({q.y0 - j, 0, j - q.y1}); int d = (unit * std::max(dx, dy) + (unitD - unit) * std::min(dx, dy)) * hw16 / 16 + (q.top && l ? V : 0); if (d < best) best = d; } return best; };
    pool.clear(); int f0 = 1 << 29, cur = 0, top = 0; for (int k : compCells[src]) f0 = std::min(f0, est(k / N, k % N % W, k % N / W)); cur = f0;
    auto push = [&](int f, int k) { if (f > maxCost) return; int q = std::clamp(f - f0, 0, NB - 1); if (q < cur - f0) cur = q + f0; if (q > top) top = q; pool.push_back({k, head[q]}); head[q] = pool.size() - 1; };
    const double hw2 = pow((vm[v].hole + b.ru.h2h) / h - 1e-6, 2); int offs[8]; for (int d = 0; d < 8; d++) offs[d] = DY[d] * W + DX[d];
    for (int k : compCells[src]) if (nd[k].ep != ep) { nd[k] = {0, ep, -1, 15, 0}; push(est(k / N, k % N % W, k % N / W), k); }
    long left = popCap; int goal = -1, goalVia = -1, bestPlane = 1 << 30, planeK = -1; const float pfi = pf;
    auto viaCost = [&](int c, int lv) { int s = cv[c].s, k = cv[c].n; if ((s && s != n) || (HARD && k) || bep[c] == ce) return -1;
      if (lv >= 0) { double dx = lv % W - c % W, dy = lv / W - c / W; if (dx * dx + dy * dy < hw2) return -1; } return HARD ? V : V + (int)(V * (vhist[c] + pfi * .5f * std::min(k, 4))); };
    for (int qi = cur - f0; qi <= top; qi = cur - f0) { int e = head[qi]; if (e < 0) { cur++; continue; } int k = pool[e].k; head[qi] = pool[e].next; if (qi + f0 >= bestPlane) { goal = planeK; goalVia = planeK % N; break; }
      Nd& a = nd[k]; if (a.fl & 2) continue; a.fl |= 2; pops++; if (--left < 0) break; int l = k / N, c = k - l * N, i = c % W, j = c / W; int g = a.g, ad = a.dir, lv = a.lv;
      if (cep[k] == ce && cid[k] != src) { if (mapOut) { if (goal < 0) goal = k, mapBest = g; } else { goal = k; break; } }
      if (mapOut) { if (goal >= 0 && qi + f0 > mapBest + 1500) break; (*mapOut)[k] = std::min(g, 65000); }
      if (i < 1 || j < 1 || i >= W - 1 || j >= H - 1) continue;
      static const int ORD[5] = {0, 1, 7, 2, 6}; bool tight = false;     // a square corner is only looked at where something is in the way
      for (int di = 0; di < 8; di++) { int d = di, turn = 0; if (ad < 8) { if (di > 4 || (di > 2 && !tight)) break; d = (ad + ORD[di]) & 7; turn = (di + 1) / 2; }
        int kk = k + offs[d]; Nd& q = nd[kk]; if (q.ep == ep && (q.fl & 2)) continue;
        int base = d & 1 ? unitD : unit; int best = 1 << 30; uint8_t fl = 0; Cell z = cw[kk];
        if constexpr (HARD) { if ((!z.s || z.s == n) && !z.n) best = base; else if (two) { z = cn[kk]; if ((!z.s || z.s == n) && !z.n) best = (int)(base * neckMul), fl = 1; } }
        else { float mul = 1 + hist[kk]; if (!z.s || z.s == n) best = (int)(base * (mul + pfi * std::min<int>(z.n, 4))); if (two) { z = cn[kk]; if (!z.s || z.s == n) { int y = (int)(base * ((float)neckMul * mul + pfi * std::min<int>(z.n, 4))); if (y < best) best = y, fl = 1; } } }
        if (best == 1 << 30) { tight = true; continue; } if (!HARD && z.n) tight = true; int ng = g + best + (bend > 0 ? turn == 1 ? bend : turn == 2 ? bend * 4 : 0 : 0);
        if (q.ep != ep || ng < q.g) { q = {ng, ep, lv, (uint8_t)d, fl}; push(ng + est(l, i + DX[d], j + DY[d]), kk); } }
      if (ad >= 8 && ad < 15) continue; int vcst = viaCost(c, lv); if (vcst < 0) continue;
      if (plane) { if (g + vcst < bestPlane && g + vcst <= maxCost) bestPlane = g + vcst, planeK = k, push(bestPlane, k); continue; }
      for (int ll = 0; ll < L; ll++) if (ll != l) { int kk = ll * N + c; Nd& q = nd[kk]; if (q.ep == ep && (q.fl & 2)) continue; auto free = [&](Cell z) { return (!z.s || z.s == n) && !(HARD && z.n); }; bool okW = free(cw[kk]), okN = free(cn[kk]); if (!okW && !okN) continue;
        int ng = g + vcst; if (q.ep != ep || ng < q.g) { q = {ng, ep, c, (uint8_t)(8 + l), (uint8_t)(okW ? 0 : 1)}; push(ng + est(ll, i, j), kk); } } }
    std::fill(head.begin(), head.begin() + top + 1, -1);
    if (goal < 0 && planeK >= 0) goal = planeK, goalVia = planeK % N; if (goal < 0) return false;
    out = Path(); out.endVia = goalVia; for (int k = goal;;) { out.key.push_back(k); out.neck.push_back(nd[k].fl & 1); int d = nd[k].dir; if (d == 15) break; if (d >= 8) k = (d - 8) * N + k % N; else k -= offs[d]; }
    std::reverse(out.key.begin(), out.key.end()); std::reverse(out.neck.begin(), out.neck.end()); finish(n, out); return true; }

  // straight segments, vias and true cost of a path
  void finish(int n, Path& p) {
    p.segs.clear(); p.vias.clear(); p.cost = 0; int s = 0, m = p.key.size(); auto type = [&](int i) { return p.neck[i] || p.neck[i + 1] ? neck[n] : wide[n]; }; int pd = 0;
    for (int i = 0; i + 1 < m; i++) { int d = p.key[i + 1] - p.key[i]; if (p.key[i] / N != p.key[i + 1] / N) { p.vias.push_back(p.key[i] % N); p.cost += V; pd = 0; s = i + 1; continue; }
      if (pd && pd != d) p.cost += bend; pd = d; bool dg = abs(d) != 1 && abs(d) != W; p.cost += (int)((dg ? unitD : unit) * (type(i) != wide[n] ? neckMul : 1));
      bool end = i + 2 >= m || p.key[i + 2] - p.key[i + 1] != d || p.key[i + 2] / N != p.key[i + 1] / N || type(i + 1) != type(i);
      if (end) { p.segs.push_back({X(p.key[s]), Y(p.key[s]), X(p.key[i + 1]), Y(p.key[i + 1]), p.key[i] / N, type(i)}); s = i + 1; } }
    if (p.endVia >= 0) p.vias.push_back(p.endVia), p.cost += V;
    double* q = p.bb; q[0] = q[1] = 1e9; q[2] = q[3] = -1e9; for (int k : p.key) { double x = X(k), y = Y(k); q[0] = std::min(q[0], x); q[1] = std::min(q[1], y); q[2] = std::max(q[2], x); q[3] = std::max(q[3], y); } }

  // is this piece of the net shut in by copper that must stay? (looks at a few thousand cells at most)
  bool shutIn(int n, int comp) {
    ep++; const Cell *cw = tc[neck[n]].data(), *cv = vc[via[n]].data(); static vector<int> st; st.clear(); for (int k : compCells[comp]) nd[k].ep = ep, st.push_back(k); auto ok = [&](Cell z) { return (!z.s || z.s == n) && !z.n; };
    for (size_t q = 0; q < st.size(); q++) { if (q > 2500) return false; int k = st[q], l = k / N, c = k - l * N, i = c % W, j = c / W; if (cep[k] == ce && cid[k] != comp) return false; if (i < 1 || j < 1 || i >= W - 1 || j >= H - 1) continue;
      for (int d = 0; d < 8; d++) { int kk = k + DY[d] * W + DX[d]; if (nd[kk].ep != ep && ok(cw[kk])) nd[kk].ep = ep, st.push_back(kk); }
      if (ok(cv[c]) && bep[c] != ce) for (int ll = 0; ll < L; ll++) { int kk = ll * N + c; if (nd[kk].ep != ep && ok(cw[kk])) nd[kk].ep = ep, st.push_back(kk); } }
    return true; }
  // connect everything that is open in net n; its own stamps are off meanwhile
  bool complete(int n, vector<Path>* added = nullptr) {
    vector<char> off(paths[n].size(), 1); if (isPlane[n]) {   // many separate pieces: only those near the open pads matter
      components(n); vector<int> at; for (size_t c = 0; c < compCells.size(); c++) if (!compDone[c]) at.push_back(compCells[c][0]); const double g = 6;
      for (size_t i = 0; i < off.size(); i++) { off[i] = 0; auto* q = paths[n][i].bb; for (int k : at) { double x = X(k), y = Y(k); if (x > q[0] - g && x < q[2] + g && y > q[1] - g && y < q[3] + g) { off[i] = 1; break; } } } }
    for (size_t i = 0; i < off.size(); i++) if (off[i]) stamp(n, paths[n][i], -1);
    bool ok = true; while (true) { components(n); vector<int> open; for (size_t c = 0; c < compCells.size(); c++) if (!compDone[c]) open.push_back(c);
      if (isPlane[n] ? open.empty() : compCells.size() < 2) break; int c = toPad[n].empty() ? open[rng() % open.size()] : termComp[1]; Path p; if (hard && !isPlane[n]) { bool shut = false; for (int o : open) shut |= shutIn(n, o); if (shut) { ok = false; break; } }
      if (!search(n, c, p)) { ok = false; break; } if (added) added->push_back(p); paths[n].push_back(std::move(p)); }
    for (size_t i = 0; i < paths[n].size(); i++) if (i >= off.size() || off[i]) stamp(n, paths[n][i], 1);
    return ok; }

  // ---- negotiated congestion over all nets ----
  // Conflicts are judged on the true shapes, so both nets of a conflict see it.
  int overlaps(int n, bool addHist) {
    int bad = 0; for (auto& p : paths[n]) bad += !clashes(n, p).empty(); if (!bad || !addHist) return bad;
    stampNet(n, -1); for (auto& p : paths[n]) { for (size_t i = 0; i < p.key.size(); i++) if (tc[p.neck[i] ? neck[n] : wide[n]][p.key[i]].n) hist[p.key[i]] += histUp; for (int c : p.vias) if (vc[via[n]][c].n) vhist[c] += histUp; } stampNet(n, 1); return bad; }
  double histUp = envd("RT_HI", 1);
  bool negotiate(double until) { double grow = envd("RT_GROW", 1.2), cap = envd("RT_CAP", 10); bool late = false;
    vector<int> ord = routable; auto span = [&](int n) { double a = 1e9, c = -1e9, d = 1e9, e = -1e9; for (auto& t : terms[n]) { auto& p = b.pads[t.pad]; a = std::min(a, p.x); c = std::max(c, p.x); d = std::min(d, p.y); e = std::max(e, p.y); } return isPlane[n] ? 1e6 : c - a + e - d; };
    std::stable_sort(ord.begin(), ord.end(), [&](int a, int c) { return span(a) < span(c); }); hard = false; pf = .5;
    int least = 1 << 30, stuck = 0; for (int it = 0; it < 80 && now() < until; it++) { int re = 0; for (int n : ord) { if (it && !overlaps(n, false)) continue; stampNet(n, -1); paths[n].clear(); complete(n); re++; if (now() > until) break; }
      int bad = 0, nets = 0; for (int n : ord) { int k = overlaps(n, true); bad += k; nets += k > 0; } fprintf(stderr, "round %d: %d nets rerouted, %d in conflict (%d places), %.1f s\n", it, re, nets, bad, now()); if (!bad) return true; if (nets < least) least = nets, stuck = 0; else if (++stuck >= 4 && nets < (int)ord.size() / 2) { if (late) break; late = true; stuck = 0; grow = 1.35; cap = 60; } /* first let history decide, then force */ pf = std::min(pf * grow, cap); }
    return false; }

  // change the price of a via: new bounds, new costs of what is there
  void reprice(int price) { V = price; auto had = paths; for (int n : routable) { stampNet(n, -1); paths[n].clear(); } bool s = skipHopeless; skipHopeless = false; bounds(); skipHopeless = s; for (int n : routable) { paths[n] = std::move(had[n]); for (auto& p : paths[n]) finish(n, p); stampNet(n, 1); } }
  // take over the routes of a coarser grid: every step becomes `f` steps
  void adopt(const Router& c) {
    int f = (int)lround(c.h / h), sx = (int)lround((c.ox - ox) / h), sy = (int)lround((c.oy - oy) / h); auto at = [&](int k) { return k / c.N * N + ((k % c.N / c.W) * f + sy) * W + (k % c.N % c.W) * f + sx; };
    for (int n : routable) { for (auto& p : c.paths[n]) { Path q; for (size_t i = 0; i < p.key.size(); i++) { int k = at(p.key[i]); if (i && p.key[i] / c.N == p.key[i - 1] / c.N) { int d = (k - q.key.back()) / f; uint8_t nk = p.neck[i] || p.neck[i - 1]; for (int j = 1; j < f; j++) q.key.push_back(q.key.back() + d), q.neck.push_back(nk); } q.key.push_back(k); q.neck.push_back(p.neck[i]); }
        if (p.endVia >= 0) q.endVia = at(p.endVia); finish(n, q); paths[n].push_back(std::move(q)); } stampNet(n, 1); } }

  // ---- totals ----
  void totals(long& cost, int& open, int& nv, double& mm) { cost = 0; open = nv = 0; mm = 0; for (int n : routable) { open += openCount(n); for (auto& p : paths[n]) { cost += p.cost; nv += p.vias.size(); for (auto& s : p.segs) mm += hypot(s.x2 - s.x1, s.y2 - s.y1); } } cost += open * OPEN; }
  // drop paths until nothing overlaps (only needed when the negotiation ran out of time)
  void legalize() { while (true) { int bn = -1, bi = 0; size_t bw = 0; for (int n : routable) for (size_t i = 0; i < paths[n].size(); i++) { size_t w = clashes(n, paths[n][i]).size(); if (w > bw) bw = w, bn = n, bi = i; } if (bn < 0) return; stamp(bn, paths[bn][bi], -1); paths[bn].erase(paths[bn].begin() + bi); } }

#include "improve.inc"

  void write(const string& f) {
    string t = b.text; size_t e = t.rfind(')'); std::ostringstream o; o << t.substr(0, e); char s[400];
    for (int n : routable) for (auto& p : paths[n]) { auto nm = std::to_string(n); if (n == 0) continue;
      for (auto& g : p.segs) { snprintf(s, sizeof s, "\t(segment (start %.4f %.4f) (end %.4f %.4f) (width %.4g) (layer \"%s\") (net %s))\n", g.x1, g.y1, g.x2, g.y2, tm[g.tm].w, b.layers[sig[g.l]].c_str(), nm.c_str()); o << s; }
      for (int c : p.vias) { auto& v = vm[via[n]]; snprintf(s, sizeof s, "\t(via (at %.4f %.4f) (size %.4g) (drill %.4g) (layers \"F.Cu\" \"B.Cu\") (net %s))\n", X(c), Y(c), v.d, v.hole, nm.c_str()); o << s; } }
    o << ")\n"; string tmp = f + ".tmp"; { std::ofstream w(tmp); w << o.str(); } rename(tmp.c_str(), f.c_str()); }
};

int main(int argc, char** argv) {
  if (argc < 4) { fprintf(stderr, "usage: route <in.kicad_pcb> <out.kicad_pcb> <seconds>\n"); return 2; }
  Board b; if (!b.load(argv[1])) { fprintf(stderr, "cannot read %s\n", argv[1]); return 1; }
  double lim = atof(argv[3]); lim -= std::min(8., lim * .05 + 1); auto t0 = Clk::now(); const double fine = .1, share = envd("RT_SHARE", .45); auto seed = (unsigned)envd("RT_SEED", 12345);
  auto say = [&](Router& r, const char* w) { long c; int o, v; double mm; r.totals(c, o, v, mm); fprintf(stderr, "%s: cost %ld, open %d, vias %d, track %.1f mm, %.1f s, %ld searches, %ld M cells\n", w, c, o, v, mm, r.now(), r.searches, r.pops / 1000000); };
  const int price = (int)envd("RT_VIA", 1500), cheap = 400;      // a cheap via finds a complete solution sooner; the price is raised for the improvement
  auto setup = [&](Router& r, double h, const Router* from) { r.t0 = t0; r.V = from ? price : cheap; r.rng.seed(seed); r.init(h, from); r.skipHopeless = !from; r.bounds(); long z = 0; for (int v : r.lower) z += v; fprintf(stderr, "lower bound of the signal nets %ld, %.1f s\n", z, r.now()); };
  const double T0 = envd("RT_T0", 300), T1 = envd("RT_T1", 8), Tm = envd("RT_TM", 100);
  auto c = std::make_unique<Router>(b, lim); setup(*c, 2 * fine, nullptr); c->write(argv[2]);        // coarse grid: find a complete solution quickly
  bool ok = c->negotiate(lim * .25); say(*c, "negotiated"); if (!ok) c->legalize(); c->write(argv[2]);
  c->improve(lim * .04, 100, 20, argv[2]); c->reprice(price); say(*c, "via price raised"); c->improve(lim * share, T0, Tm, argv[2]); say(*c, "coarse grid done"); c->write(argv[2]);
  auto r = std::make_unique<Router>(b, lim); setup(*r, fine, c.get()); r->adopt(*c); c.reset(); say(*r, "taken over"); r->improve(lim, Tm, T1, argv[2]); say(*r, "final"); r->write(argv[2]); return 0; }
