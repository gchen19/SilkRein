// Two-layer router: negotiated rip-up on an exact-rule grid, pour treated as free wiring of its net,
// then neighbourhood search on  J = viaCost * vias + track mm.
#include "board.hpp"
using Clock = std::chrono::steady_clock; static Clock::time_point T0;
static double now() { return std::chrono::duration<double>(Clock::now() - T0).count(); }
static double envd(const char* k, double d) { auto* s = getenv(k); return s ? atof(s) : d; }

struct Edge { int a; uint8_t d, w; };                   // d: 0 E,1 SE,2 S,3 SW from cell a; 4 via (a on layer 0). w: 1 full width, 0 neck
struct Run { double x1, y1, x2, y2, hw, clr, hole; int L; uint8_t d, w; int gx, gy, len, net; };  // L=-1: via, hw = radius
struct Mover { double hw, clr; };                       // track mover
struct ViaT { double r, clr, h; };
static const int DX[8] = {1, 1, 0, -1, -1, -1, 0, 1}, DY[8] = {0, 1, 1, 1, 0, -1, -1, -1};

static double TM[8]; struct Tm { int i; double t; Tm(int i) : i(i), t(now()) {} ~Tm() { TM[i] += now() - t; } };
struct Row { int y, a, z; };
static const double PM = envd("PM", .02);   // reserve on the half width of a pour neck
struct Router {
  Board b; double h; int NX, NY, N; double ox, oy, delta; int STEP = 29, DIAG = 41; double unit;   // unit = cost per mm
  vector<Mover> mv; vector<ViaT> vt; struct NetT { int wide, neck, via; double wW, wN; }; vector<NetT> nt;
  vector<vector<int16_t>> stT, stV; vector<vector<uint16_t>> ocT, ocV;       // static owner and dynamic count
  vector<uint16_t> hist, histV; vector<int16_t> padAt; vector<vector<int>> padCells; vector<vector<int>> netPads;
  int pourNet = 0, pourL = 1, pourT = -1; vector<int> pourLab;
  vector<vector<Edge>> net; vector<vector<Run>> runs; vector<vector<uint32_t>> hmap;
  double Omm = envd("RO", 150), Wj = 10; double Wmm = 10, bMul = 1.0; int neckNum = 24;      // neck cost = neckNum/16
  std::mt19937 rng{1}; int HT = envd("HT", 2), HV = envd("HV", 8); long nSearch = 0, nPop = 0;
  double X(int c) const { return ox + (c % N % NX) * h; } double Y(int c) const { return oy + (c % N / NX) * h; }

  // ---- geometry: which cells does a piece of copper forbid at radius R
  template <class F> void capsule(double x1, double y1, double x2, double y2, double R, F f) const {   // f(row, x0, x1)
    double len = hypot(x2 - x1, y2 - y1), ux = len ? (x2 - x1) / len : 1, uy = len ? (y2 - y1) / len : 0, Rs = R - 1e-4, Re = R + delta;
    int r0 = std::max(0, (int)ceil((std::min(y1, y2) - Re - oy) / h)), r1 = std::min(NY - 1, (int)floor((std::max(y1, y2) + Re - oy) / h));
    for (int r = r0; r <= r1; r++) { double y = oy + r * h; int lo = 1 << 30, hi = -1;
      for (int e = 0; e < (len ? 2 : 1); e++) { double cx = e ? x2 : x1, dy = y - (e ? y2 : y1); double q = Re * Re - dy * dy; if (q < 0) continue; q = sqrt(q); int a = (int)ceil((cx - q - ox) / h), z = (int)floor((cx + q - ox) / h);
        auto bad = [&](int c) { double dx = ox + c * h - cx, d = hypot(dx, dy); return d >= Rs && (fabs(dx) < 1e-6 || fabs(dy) < 1e-6 || fabs(fabs(dx) - fabs(dy)) < 1e-6); };
        if (a <= z && bad(a)) a++; if (a <= z && bad(z)) z--; if (a <= z) { lo = std::min(lo, a); hi = std::max(hi, z); } }
      if (len) { double A = -1e9, B = 1e9, dy = y - y1; auto lin = [&](double k, double m, double l, double u) { if (fabs(k) < 1e-9) { if (m < l || m > u) A = 1e9; return; } double p = (l - m) / k, q = (u - m) / k; if (p > q) std::swap(p, q); A = std::max(A, p); B = std::min(B, q); };
        lin(-uy, dy * ux, -Rs, Rs); lin(ux, dy * uy, 0, len); if (A <= B) { int a = (int)ceil((x1 + A - ox) / h - 1e-7), z = (int)floor((x1 + B - ox) / h + 1e-7); if (a <= z) { lo = std::min(lo, a); hi = std::max(hi, z); } } }
      lo = std::max(lo, 0); hi = std::min(hi, NX - 1); if (lo <= hi) f(r, lo, hi); } }
  bool inCapsule(int c, const Run& r, double R) const { double px = X(c), py = Y(c), dx = r.x2 - r.x1, dy = r.y2 - r.y1, l2 = dx * dx + dy * dy, t = l2 ? ((px - r.x1) * dx + (py - r.y1) * dy) / l2 : 0; bool end = t <= 1e-9 || t >= 1 - 1e-9; t = std::max(0., std::min(1., t)); double ex = fabs(px - r.x1 - t * dx), ey = fabs(py - r.y1 - t * dy), d = hypot(ex, ey); if (end && (ex < 1e-6 || ey < 1e-6 || fabs(ex - ey) < 1e-6)) end = false; return d < (end ? R + delta : R - 1e-4); }
  double rrDist(const Shape& s, double x, double y, bool& flat) const { double t = s.rot * M_PI / 180, dx = x - s.x, dy = y - s.y; double u = fabs(dx * cos(t) - dy * sin(t)) - (s.hx - s.r), v = fabs(dx * sin(t) + dy * cos(t)) - (s.hy - s.r); flat = u <= 1e-9 || v <= 1e-9;
    double d = hypot(std::max(u, 0.), std::max(v, 0.)) + std::min(std::max(u, v), 0.); return d - s.r; }
  static double segd(double px, double py, double x1, double y1, double x2, double y2) { double dx = x2 - x1, dy = y2 - y1, l = dx * dx + dy * dy, t = l ? ((px - x1) * dx + (py - y1) * dy) / l : 0; t = std::max(0., std::min(1., t)); return hypot(px - x1 - t * dx, py - y1 - t * dy); }
  double Rtt(const Mover& m, const Run& r) const { return m.hw + r.hw + std::max(m.clr, r.clr); }
  double Rvt(const ViaT& v, const Run& r) const { double R = v.r + r.hw + std::max(v.clr, r.clr); return r.L < 0 ? std::max(R, v.h + r.hole + b.hole2hole) : R; }

  void init() {
    delta = h * h / 1.28; unit = STEP / h;
    // grid origin: phase shared by most fine-pitch pads
    auto phase = [&](bool ax) { std::map<int, int> v; for (auto& p : b.pads) if (!p.th && std::min(p.s.hx, p.s.hy) < .16) { bool turn = fabs(fmod(p.s.rot, 180)) > 45; double across_x = turn ? p.s.hy : p.s.hx; bool narrowX = across_x < .16; if (narrowX != ax) continue; double c = ax ? p.s.x : p.s.y; double m = fmod(c, h); v[(int)lround(m * 1e4) % (int)lround(h * 1e4)]++; } int best = 0, bc = 0; for (auto& q : v) if (q.second > bc) bc = q.second, best = q.first; return best / 1e4; };
    double px = phase(true), py = phase(false); ox = floor(b.x0 / h) * h + px; oy = floor(b.y0 / h) * h + py; NX = (int)((b.x1 - ox) / h) + 1; NY = (int)((b.y1 - oy) / h) + 1; N = NX * NY;
    nt.resize(b.nets); auto addM = [&](double hw, double c) { for (size_t i = 0; i < mv.size(); i++) if (fabs(mv[i].hw - hw) < 1e-9 && fabs(mv[i].clr - c) < 1e-9) return (int)i; mv.push_back({hw, c}); return (int)mv.size() - 1; };
    double base = b.cls[0].w; for (auto& c : b.cls) base = std::min(base, c.w);
    for (int n = 1; n < b.nets; n++) { auto& c = b.cls[b.netCls[n]]; int v = -1; for (size_t i = 0; i < vt.size(); i++) if (fabs(vt[i].r - c.vd / 2) + fabs(vt[i].clr - c.clr) + fabs(vt[i].h - c.vh / 2) < 1e-9) v = i; if (v < 0) { vt.push_back({c.vd / 2, c.clr, c.vh / 2}); v = vt.size() - 1; } double nw = std::max(b.minW, std::min(c.w, envd("NW", base))); nt[n] = {addM(c.w / 2, c.clr), addM(nw / 2, c.clr), v, c.w, nw}; }
    if (!b.pours.empty()) { auto& p = b.pours[0]; pourNet = p.net; pourL = p.layer; mv.push_back({p.minw / 2 + PM, p.clr}); pourT = mv.size() - 1; }
    stT.assign(mv.size(), vector<int16_t>(2 * N)); stV.assign(vt.size(), vector<int16_t>(N)); ocT.assign(mv.size(), vector<uint16_t>(2 * N)); ocV.assign(vt.size(), vector<uint16_t>(N));
    hist.assign(2 * N, 0); histV.assign(N, 0); padAt.assign(2 * N, -1); padCells.resize(b.pads.size()); netPads.resize(b.nets); net.resize(b.nets); runs.resize(b.nets); wt.assign(b.nets, 1); hmap.resize(b.nets);
    auto claim = [](int16_t& o, int n) { if (o == 0) o = n; else if (o != n) o = -1; };
    auto region = [&](double x, double y, double e, auto f) { int r0 = std::max(0, (int)((y - e - oy) / h)), r1 = std::min(NY - 1, (int)((y + e - oy) / h) + 1), c0 = std::max(0, (int)((x - e - ox) / h)), c1 = std::min(NX - 1, (int)((x + e - ox) / h) + 1); for (int r = r0; r <= r1; r++) for (int c = c0; c <= c1; c++) f(r * NX + c); };
    for (size_t pi = 0; pi < b.pads.size(); pi++) { auto& p = b.pads[pi]; double pc = b.cls[b.netCls[p.net]].clr; double ext = std::max(p.s.hx, p.s.hy);
      for (int L = 0; L < 2; L++) if (p.on[L]) region(p.s.x, p.s.y, ext + 1.2, [&](int c) { bool fl; double d = rrDist(p.s, X(c), Y(c), fl), dh = p.th ? segd(X(c), Y(c), p.hole.x1, p.hole.y1, p.hole.x2, p.hole.y2) - p.hole.r : 1e9;
          auto hit = [&](double R, double Rh) { return (!p.npth && d < R + (fl ? -1e-4 : delta)) || dh < Rh + delta; };
          for (size_t t = 0; t < mv.size(); t++) if (hit(mv[t].hw + std::max(mv[t].clr, pc), mv[t].hw + b.holeClr)) claim(stT[t][L * N + c], p.npth ? -1 : p.net);
          for (size_t t = 0; t < vt.size(); t++) { if (hit(vt[t].r + std::max(vt[t].clr, pc), vt[t].r + b.holeClr)) claim(stV[t][c], p.npth ? -1 : p.net); if (dh < vt[t].h + b.hole2hole) stV[t][c] = -1; } });
      if (!p.npth && p.net) { netPads[p.net].push_back(pi); } }
    for (int c = 0; c < N; c++) { double e = std::min(std::min(X(c) - b.x0, b.x1 - X(c)), std::min(Y(c) - b.y0, b.y1 - Y(c))); for (size_t t = 0; t < mv.size(); t++) if (e < mv[t].hw + b.edgeClr) stT[t][c] = stT[t][c + N] = -1; for (size_t t = 0; t < vt.size(); t++) if (e < vt[t].r + b.edgeClr) stV[t][c] = -1; }
    if (pourT >= 0) { auto& pl = b.pours[0].poly; double m = b.pours[0].minw / 2 + PM; for (int c = 0; c < N; c++) { bool in = false; double x = X(c), y = Y(c), md = 1e9; for (size_t i = 0, j = pl.size() - 1; i < pl.size(); j = i++) { if ((pl[i].second > y) != (pl[j].second > y) && x < (pl[j].first - pl[i].first) * (y - pl[i].second) / (pl[j].second - pl[i].second) + pl[i].first) in = !in; md = std::min(md, segd(x, y, pl[i].first, pl[i].second, pl[j].first, pl[j].second)); } if (!in || md < m) stT[pourT][pourL * N + c] = -1; else if (false) {} } }
    for (size_t pi = 0; pi < b.pads.size(); pi++) { auto& p = b.pads[pi]; if (p.npth || !p.net) continue; if (netPads[p.net].size() < 2) continue;
      double sh = std::min(.05, std::min(p.s.hx, p.s.hy) * .4); for (int L = 0; L < 2; L++) if (p.on[L]) region(p.s.x, p.s.y, std::max(p.s.hx, p.s.hy), [&](int c) { bool fl; if (rrDist(p.s, X(c), Y(c), fl) > -sh + 1e-6) return; int q = L * N + c; int16_t o = stT[nt[p.net].neck][q]; if (o != 0 && o != p.net) return; padCells[pi].push_back(q); padAt[q] = pi; });
      if (padCells[pi].empty()) fprintf(stderr, "pad %zu of net %s has no legal grid point\n", pi, b.netName[p.net].c_str()); }
    nd.assign(2 * N, {0, 0, 0}); lab.assign(2 * N, 0); good.assign(N, 0); labE.assign(2 * N, 0); pourLab.assign(N, 0);
    fprintf(stderr, "grid %.3f  %d x %d x 2, origin %.3f %.3f, movers %zu, via types %zu\n", h, NX, NY, ox, oy, mv.size(), vt.size()); }

  // ---- copper bookkeeping. The forbidden cells of a run depend only on radius, direction and length, so they are kept
  std::unordered_map<uint64_t, vector<Row>> sten;
  const vector<Row>& stencil(double R, int d, int len) { uint64_t key = ((uint64_t)llround(R * 1e5) << 20) | (len << 3) | d; auto it = sten.find(key); if (it != sten.end()) return it->second; auto& v = sten[key]; int k = d == 4 ? 0 : len;
    double sx = ox, sy = oy; int nx = NX, ny = NY; ox = oy = 0; NX = NY = 4 * std::max(nx, ny); int o = NX / 2; double x = o * h, y = o * h; capsule(x, y, x + (k ? DX[d] * k * h : 0), y + (k ? DY[d] * k * h : 0), R, [&](int r, int a, int z) { v.push_back({r - o, a - o, z - o}); }); ox = sx; oy = sy; NX = nx; NY = ny; return v; }
  void paint(uint16_t* o, const Run& r, double R, int s) { for (auto& w : stencil(R, r.d, r.len)) { int y = w.y + r.gy; if (y < 0 || y >= NY) continue; int a = std::max(0, w.a + r.gx), z = std::min(NX - 1, w.z + r.gx); uint16_t* q = o + y * NX; for (int i = a; i <= z; i++) q[i] += s; } }
  vector<int> wt;      // price weight of each net's copper; changed only while the net is out of the maps
  void setWeight(int n, int w) { addRuns(runs[n], -1); wt[n] = w; addRuns(runs[n], 1); }
  void addRuns(const vector<Run>& rs, int s) { Tm tm(0); if (rs.empty()) return; s *= wt[rs[0].net];
    for (auto& r : rs) { for (size_t t = 0; t < mv.size(); t++) { double R = Rtt(mv[t], r); for (int L = 0; L < 2; L++) if (r.L < 0 || r.L == L) paint(ocT[t].data() + L * N, r, R, s); }
      for (size_t t = 0; t < vt.size(); t++) paint(ocV[t].data(), r, Rvt(vt[t], r), s); } }
  int step(int c, int d) const { return c + DX[d] + DY[d] * NX; }
  vector<Run> makeRuns(int n, vector<Edge> e) const { vector<Run> o; auto& T = nt[n]; double clr = b.cls[b.netCls[n]].clr; auto& v = vt[T.via];
    auto key = [&](const Edge& q) { int x = q.a % N % NX, y = q.a % N / NX; long line = q.d == 0 ? y : q.d == 1 ? y - x + 4096 : q.d == 2 ? x : x + y; long pos = q.d == 2 ? y : q.d == 3 ? y : x; return (((((long)(q.a / N) << 4) | (q.d << 1) | q.w) << 40) | (line << 20) | pos); };
    std::sort(e.begin(), e.end(), [&](const Edge& a, const Edge& b) { return key(a) < key(b); });
    for (size_t i = 0; i < e.size();) { auto& q = e[i]; double x = X(q.a), y = Y(q.a); int gx = q.a % N % NX, gy = q.a % N / NX; if (q.d == 4) { o.push_back({x, y, x, y, v.r, clr, v.h, -1, 4, 1, gx, gy, 0, n}); i++; continue; }
      size_t j = i + 1; long k = key(q); while (j < e.size() && key(e[j]) == k + (long)(j - i)) j++; int len = j - i; o.push_back({x, y, x + DX[q.d] * h * len, y + DY[q.d] * h * len, (q.w ? T.wW : T.wN) / 2, clr, 0, q.a / N, q.d, q.w, gx, gy, len, n}); i = j; }
    return o; }
  static bool sameRun(const Run& a, const Run& b) { return a.gx == b.gx && a.gy == b.gy && a.len == b.len && a.d == b.d && a.L == b.L && a.w == b.w; }
  void setNet(int n, vector<Edge> e) { net[n] = std::move(e); auto nr = makeRuns(n, net[n]); vector<Run> del, add; vector<char> used(nr.size(), 0); size_t j0 = 0;   // both lists are in the same sorted order
    for (auto& r : runs[n]) { bool f = false; for (size_t j = j0; j < nr.size(); j++) if (!used[j] && sameRun(r, nr[j])) { used[j] = 1; f = true; while (j0 < nr.size() && used[j0]) j0++; break; } if (!f) del.push_back(r); }
    for (size_t j = 0; j < nr.size(); j++) if (!used[j]) add.push_back(nr[j]); addRuns(del, -1); addRuns(add, 1); runs[n] = std::move(nr); }
  int vias(int n) const { int k = 0; for (auto& e : net[n]) k += e.d == 4; return k; }
  double length(int n) const { double k = 0; for (auto& e : net[n]) if (e.d < 4) k += e.d & 1 ? M_SQRT2 : 1; return k * h; }

  // ---- connected parts of one net
  struct Nd { int dist; uint16_t st; uint8_t par; }; vector<Nd> nd; uint16_t ep = 0; vector<uint32_t> labE; vector<int> lab; uint32_t lep = 0; int fTop = 0;
  vector<int> uf, alive; vector<vector<int>> compCells;
  int fnd(int a) { while (uf[a] != a) a = uf[a] = uf[uf[a]]; return a; }
  void uni(int a, int c) { a = fnd(a); c = fnd(c); if (a == c) return; if (a > c) std::swap(a, c); uf[c] = a; alive[a] |= alive[c]; if (compCells[c].size() > compCells[a].size()) std::swap(compCells[a], compCells[c]); compCells[a].insert(compCells[a].end(), compCells[c].begin(), compCells[c].end()); compCells[c].clear(); }
  int nPads; bool pourOK(int c) const { return good[c - pourL * N]; } vector<uint8_t> good;   // pour that is certain to be filled and usable, as of the last scan
  int newComp(bool al) { uf.push_back(uf.size()); alive.push_back(al); compCells.emplace_back(); return uf.size() - 1; }
  void setLab(int c, int id) { if (labE[c] == lep) { uni(lab[c], id); return; } labE[c] = lep; lab[c] = id; compCells[fnd(id)].push_back(c); }
  int mainPour = -1; vector<Row> rr; vector<int> ruf;
  // parts of the pour as row runs; pieces under a third of a square millimetre are not relied on
  int PMIN = envd("PMIN", 33), mainRow = 0; vector<int> rid, rsz; int pfd(int a) { while (ruf[a] != a) a = ruf[a] = ruf[ruf[a]]; return a; }
  void pourScan() { rr.clear(); ruf.clear(); size_t p0 = 0, p1 = 0; const int n = pourNet; const int16_t* st = stT[pourT].data() + pourL * N; const uint16_t* oc = ocT[pourT].data() + pourL * N;
    for (int y = 0; y < NY; y++) { size_t q0 = rr.size(), i = p0; const int16_t* s = st + y * NX; const uint16_t* o = oc + y * NX; for (int x = 0; x < NX;) { while (x < NX && ((s[x] != 0 && s[x] != n) || o[x])) x++; if (x >= NX) break; int a = x; while (x < NX && (s[x] == 0 || s[x] == n) && !o[x]) x++; int id = rr.size(); rr.push_back({y, a, x - 1}); ruf.push_back(id);
        while (i < p1 && rr[i].z < a) i++; for (size_t j = i; j < p1 && rr[j].a <= x - 1; j++) { int k = pfd(j), m = pfd(id); if (k != m) ruf[std::max(k, m)] = std::min(k, m); } } p0 = q0; p1 = rr.size(); }
    rid.assign(rr.size(), -1); rsz.assign(rr.size(), 0); for (size_t i = 0; i < rr.size(); i++) rsz[pfd(i)] += rr[i].z - rr[i].a + 1; std::fill(good.begin(), good.end(), 0); for (size_t i = 0; i < rr.size(); i++) if (rsz[pfd(i)] >= PMIN) memset(&good[rr[i].y * NX + rr[i].a], 1, rr[i].z - rr[i].a + 1); }
  void label(int n) { Tm tm(1);                       // n's own copper must not be in the occupancy maps
    lep++; uf.clear(); alive.clear(); compCells.clear(); mainPour = -1;
    if (n == pourNet) { pourScan(); for (size_t i = 0; i < rr.size(); i++) if (int r = pfd(i); rsz[r] >= PMIN) { if (rid[r] < 0) { rid[r] = newComp(false); if (mainPour < 0 || rsz[r] > rsz[mainRow]) mainPour = rid[r], mainRow = r; } int q = pourL * N + rr[i].y * NX; for (int x = rr[i].a; x <= rr[i].z; x++) labE[q + x] = lep, lab[q + x] = rid[r]; } }
    for (int p : netPads[n]) { int id = newComp(true); for (int c : padCells[p]) setLab(c, id); }
    for (auto& e : net[n]) { int id = newComp(false); setLab(e.a, id); setLab(e.d == 4 ? e.a + N : step(e.a, e.d), id); } }
  // drop dangling ends
  void prune(int n, vector<Edge>& e) { Tm tm(6); std::unordered_map<int, int> deg; deg.reserve(e.size() * 2); auto o = [&](const Edge& q) { return q.d == 4 ? q.a + N : step(q.a, q.d); }; for (auto& q : e) deg[q.a]++, deg[o(q)]++;
    auto fix = [&](int c) { return (padAt[c] >= 0 && b.pads[padAt[c]].net == n) || (n == pourNet && c / N == pourL && pourOK(c)); };
    std::unordered_map<int, vector<int>> inc; for (size_t i = 0; i < e.size(); i++) inc[e[i].a].push_back(i), inc[o(e[i])].push_back(i); vector<char> dead(e.size(), 0); vector<int> q; for (auto& d : deg) if (d.second == 1 && !fix(d.first)) q.push_back(d.first);
    while (!q.empty()) { int c = q.back(); q.pop_back(); if (deg[c] != 1) continue; for (int i : inc[c]) if (!dead[i]) { dead[i] = 1; deg[c]--; int z = e[i].a == c ? o(e[i]) : e[i].a; if (--deg[z] == 1 && !fix(z)) q.push_back(z); } }
    size_t k = 0; for (size_t i = 0; i < e.size(); i++) if (!dead[i]) e[k++] = e[i]; e.resize(k); }

  // ---- search
  vector<int> cd; static const int BK = 1 << 17; vector<int> head = vector<int>(BK, -1); vector<std::pair<int, int>> pool;   // buckets as linked lists in one pool
  void put(int F, int c) { int& q = head[F & (BK - 1)]; pool.push_back({c, q}); q = pool.size() - 1; }
  struct SP { int pf = 0; int viaC = 0; bool hard = false; };
  vector<std::pair<int, double>> dummy;
  bool viaHolesOK(int n, int c, const vector<int>& own) const { double m = 2 * vt[nt[n].via].h + b.hole2hole - 1e-4; for (int v : own) if (hypot(X(v) - X(c), Y(v) - Y(c)) < m) return false; return true; }
  // from component `src` to any other live component; appends edges
  bool search(int n, int src, const SP& sp, vector<Edge>& out, vector<int>& ownVias, const vector<uint32_t>* H) {
    Tm tm(n == pourNet ? 3 : H ? 2 : 4); nSearch++; auto& T = nt[n]; const int16_t *sw = stT[T.wide].data(), *sn = stT[T.neck].data(), *sv = stV[T.via].data(); const uint16_t *ow = ocT[T.wide].data(), *on = ocT[T.neck].data(), *ov = ocV[T.via].data(); bool same = T.wide == T.neck, pn = n == pourNet;
    const bool B = bMul != 1.0; int neckS = STEP * neckNum / 16, neckD = DIAG * neckNum / 16; int pfv = sp.pf * 6; vector<int> banned;
  again: if (++ep == 0) { for (auto& q : nd) q.st = 0; ep = 1; } long cnt = 0; int f = 1 << 30, goal = -1, top = 0;
    // bounding box of the targets gives an octile lower bound when there is no exact map
    const float hwt = HW; const int CB = 4, cw = (NX + CB - 1) / CB, ch = (NY + CB - 1) / CB; const bool coarse = !H && !pn; if (coarse) { cd.assign(cw * ch, 1 << 27); int src0 = 0; for (size_t i = 0; i < uf.size(); i++) if (fnd(i) == (int)i && (int)i != src && alive[i]) for (int c : compCells[i]) cd[c % N / NX / CB * cw + c % N % NX / CB] = 0, src0 = 1; if (!src0) return false;
      const int a = STEP * CB, dg = DIAG * CB; for (int y = 0; y < ch; y++) for (int x = 0; x < cw; x++) { int& v = cd[y * cw + x]; if (x) v = std::min(v, cd[y * cw + x - 1] + a); if (y) { v = std::min(v, cd[(y - 1) * cw + x] + a); if (x) v = std::min(v, cd[(y - 1) * cw + x - 1] + dg); if (x + 1 < cw) v = std::min(v, cd[(y - 1) * cw + x + 1] + dg); } }
      for (int y = ch - 1; y >= 0; y--) for (int x = cw - 1; x >= 0; x--) { int& v = cd[y * cw + x]; if (x + 1 < cw) v = std::min(v, cd[y * cw + x + 1] + a); if (y + 1 < ch) { v = std::min(v, cd[(y + 1) * cw + x] + a); if (x) v = std::min(v, cd[(y + 1) * cw + x - 1] + dg); if (x + 1 < cw) v = std::min(v, cd[(y + 1) * cw + x + 1] + dg); } } }
    auto hh = [&](int c) -> int { if (H) return (*H)[c] >> 28 ? 1 << 30 : (int)((*H)[c] * hwt); if (pn) return 0; int q = c < N ? c : c - N; return (int)(hwt * std::max(0, cd[q / NX / CB * cw + q % NX / CB] - (CB - 1) * DIAG)); };
    auto push = [&](int c, int g, int p) { Nd& u = nd[c]; if (u.st == ep && u.dist <= g) return; int q = hh(c); if (q > 1 << 28) return; u.st = ep; u.dist = g; u.par = p; int F = g + q; if (F < f) f = F; if (F > top) top = F; put(F, c); cnt++; };
    pool.clear(); f = 1 << 30; { int m = 1 << 30; for (int c : compCells[src]) m = std::min(m, hh(c)); f = m; if (m > 1 << 28) return false; } for (int c : compCells[src]) push(c, 0, 255);
    const int off[8] = {1, 1 + NX, NX, NX - 1, -1, -1 - NX, -NX, 1 - NX};
    while (cnt > 0) { int& v = head[f & (BK - 1)]; if (v < 0) { f++; continue; } int c = pool[v].first; v = pool[v].second; cnt--; int g = nd[c].dist; if (g + hh(c) != f) continue; nPop++;
      if (nd[c].par != 255 && labE[c] == lep) { int r = fnd(lab[c]); if (r != src && alive[r]) { goal = c; break; } }
      int L = c >= N; const bool pa = pn && L == pourL && pourOK(c); bool aw = !same && (sw[c] == 0 || sw[c] == n) && (!sp.hard || ow[c] == 0);
      bool aN = (sn[c] == 0 || sn[c] == n) && (!sp.hard || on[c] == 0);
      if (pa) for (int d = 0; d < 8; d += 2) if (pourOK(c + off[d])) push(c + off[d], g, 24 + d);
      // a turn of 90 degrees or more is never cheaper than the direct step, so only three directions follow a step
      const int pc = nd[c].par; int d0 = 0, dn = 8; if (pc < 16) d0 = (pc & 7) + 7, dn = 3;
      if (aN) for (int di = 0; di < dn; di++) { int d = (d0 + di) & 7, w = c + off[d];
        if ( !(sn[w] == 0 || sn[w] == n)) continue; int base = d & 1 ? DIAG : STEP; int best, kind; int ocn = on[w];
        if (sp.hard && ocn) continue;
        if (same) { best = base + ocn * sp.pf; kind = 0; }
        else { best = (d & 1 ? neckD : neckS) + ocn * sp.pf; kind = 8; if (aw && (sw[w] == 0 || sw[w] == n) && !(sp.hard && ow[w])) { int cw = base + ow[w] * sp.pf; if (cw <= best) best = cw, kind = 0; } }
        if (hist[w] && !sp.hard) best += base * hist[w] / 16; if (B && L) best = best * bMul; push(w, g + std::min(best, 20000), kind + d); }
      int q = c % N; if ((sv[q] == 0 || sv[q] == n) && (!sp.hard || !ov[q])) { int o = c < N ? c + N : c - N; int nc = g + sp.viaC + ov[q] * pfv + histV[q] * STEP; if (nd[o].st != ep || nd[o].dist > nc) { if (viaHolesOK(n, q, ownVias) && std::find(banned.begin(), banned.end(), q) == banned.end()) push(o, std::min(nc, g + 60000), 16); } } }
    if (cnt) for (int F = f; F <= top; F++) head[F & (BK - 1)] = -1;
    if (goal < 0) return false; vector<Edge> e; vector<int> nv; int c = goal;
    while (nd[c].par != 255) { int p = nd[c].par; if (p == 16) { nv.push_back(c % N); e.push_back({c % N, 4, 1}); c = c < N ? c + N : c - N; continue; } int d = p & 7; int a = c - off[d]; if (p < 24) { bool wide = p < 8; if (d < 4) e.push_back({a, (uint8_t)d, wide}); else e.push_back({c, (uint8_t)(d - 4), wide}); } c = a; }
    for (size_t i = 0; i < nv.size(); i++) for (size_t j = 0; j < i; j++) if (!viaHolesOK(n, nv[i], {nv[j]}) && banned.size() < 40) { banned.push_back(nv[rng() % 2 ? i : j]); goto again; }
    // join the labels
    int gr = fnd(lab[goal]); int id = newComp(false); for (auto& q : e) { setLab(q.a, id); setLab(q.d == 4 ? q.a + N : step(q.a, q.d), id); } uni(id, src); uni(fnd(id), gr); for (int v : nv) ownVias.push_back(v); out.insert(out.end(), e.begin(), e.end()); return true; }

  // exact cost-to-go on the empty board for nets with two pads
  double HW = 1; void buildH(double wmm) { least.assign(b.nets, 0); for (int n = 1; n < b.nets; n++) { hmap[n].clear(); if (netPads[n].size() != 2 || n == pourNet) continue; auto& m = hmap[n]; m.assign(2 * N, 1u << 30); auto& T = nt[n]; auto &sn = stT[T.neck], &sv = stV[T.via]; pool.clear(); long cnt = 0; int f = 0; int W = lround(wmm * unit); for (int c : padCells[netPads[n][1]]) m[c] = 0, put(0, c), cnt++;
      while (cnt) { int& v = head[f & (BK - 1)]; if (v < 0) { f++; continue; } int c = pool[v].first; v = pool[v].second; cnt--; if ((int)m[c] != f) continue; if (sn[c] == 0 || sn[c] == n) for (int d = 0; d < 8; d++) { int w = step(c, d); if (sn[w] != 0 && sn[w] != n) continue; uint32_t g = f + (d & 1 ? DIAG : STEP); if (g < m[w]) m[w] = g, put(g, w), cnt++; } int q = c % N; if (sv[q] == 0 || sv[q] == n) { int o = c < N ? c + N : c - N; uint32_t g = f + W; if (g < m[o]) m[o] = g, put(g, o), cnt++; } } uint32_t k = 1u << 30; for (int c : padCells[netPads[n][0]]) k = std::min(k, m[c]); if (k < 1u << 28) least[n] = k / unit; } }

  // complete net n; its copper is lifted out of the maps meanwhile. Returns false if something stays open
  bool connect(int n, SP sp) { addRuns(runs[n], -1); vector<Edge> e = net[n]; if (n == pourNet) pourScan(); prune(n, e); net[n] = e; label(n); vector<int> own; for (auto& q : e) if (q.d == 4) own.push_back(q.a); bool ok = true; const vector<uint32_t>* H = nullptr; int src0 = -1;
    if (!hmap[n].empty() && e.empty()) { H = &hmap[n]; src0 = lab[padCells[netPads[n][0]][0]]; }
    vector<char> stuck(uf.size() + 4000, 0);
    while (true) { vector<int> r; for (size_t i = 0; i < uf.size(); i++) if (fnd(i) == (int)i && alive[i] && !(i < stuck.size() && stuck[i])) r.push_back(i); int total = 0; for (size_t i = 0; i < uf.size(); i++) total += fnd(i) == (int)i && alive[i]; if (total < 2 || r.empty()) break;
      if (n == pourNet && mainPour >= 0 && r.size() > 1) { int m = fnd(mainPour); r.erase(std::remove(r.begin(), r.end(), m), r.end()); if (r.empty()) break; }
      int s = H ? fnd(src0) : r[rng() % r.size()]; if (n == pourNet) { /* island: every pour cell of the part is a source */ if (compCells[s].empty()) { ok = false; stuck[s] = 1; continue; } }
      if (!search(n, s, sp, e, own, H)) { ok = false; if (s < (int)stuck.size()) stuck[s] = 1; else break; if (H) break; } H = nullptr; }
    net[n] = e; prune(n, net[n]); findBad(n); runs[n] = makeRuns(n, net[n]); addRuns(runs[n], 1); return ok; }
  vector<std::array<int, 3>> bad;    // cell, layer (-1 via), type: where the net routed last meets others
  void findBad(int n) { auto& T = nt[n]; bad.clear(); for (auto& e : net[n]) { if (e.d == 4) { if (ocV[T.via][e.a]) bad.push_back({e.a, -1, T.via}); } else { int t = e.w ? T.wide : T.neck; for (int c : {e.a, step(e.a, e.d)}) if (ocT[t][c]) bad.push_back({c, c / N, t}); } } }
  int openParts(int n) { addRuns(runs[n], -1); label(n); addRuns(runs[n], 1); int t = 0; for (size_t i = 0; i < uf.size(); i++) t += fnd(i) == (int)i && alive[i]; return t - 1; }

  // nets whose copper the copper of n violates; optionally records history
  void conflicts(int n, vector<std::pair<int, int>>& hit, int addHist, bool fresh = false) { Tm tm(5);      // (net, run index)
    if (!fresh) { addRuns(runs[n], -1); findBad(n); addRuns(runs[n], 1); } if (bad.empty()) return; if (addHist) for (auto& q : bad) { if (q[1] >= 0) hist[q[0]] = std::min(4000, hist[q[0]] + addHist), hT.push_back(q[0]); else histV[q[0]] = std::min(4000, histV[q[0]] + addHist / 2), hT.push_back(-1 - q[0]); }
    double x0 = 1e9, x1 = -1e9, y0 = 1e9, y1 = -1e9; for (auto& q : bad) { x0 = std::min(x0, X(q[0])); x1 = std::max(x1, X(q[0])); y0 = std::min(y0, Y(q[0])); y1 = std::max(y1, Y(q[0])); }
    for (int m = 1; m < b.nets; m++) if (m != n) for (size_t i = 0; i < runs[m].size(); i++) { auto& r = runs[m][i]; if (std::min(r.x1, r.x2) > x1 + 1.5 || std::max(r.x1, r.x2) < x0 - 1.5 || std::min(r.y1, r.y2) > y1 + 1.5 || std::max(r.y1, r.y2) < y0 - 1.5) continue;
        for (auto& q : bad) if (q[1] < 0 ? inCapsule(q[0], r, Rvt(vt[q[2]], r)) : (r.L < 0 || r.L == q[1]) && inCapsule(q[0], r, Rtt(mv[q[2]], r))) { hit.push_back({m, (int)i}); break; } } }
  vector<int> hT; void clearHist() { for (int c : hT) if (c >= 0) hist[c] = 0; else histV[-1 - c] = 0; hT.clear(); }   // price memory of one move
  int HL = envd("HL", 400);
  void dropRuns(int m, const vector<int>& idx) { vector<Edge> e; for (auto& q : net[m]) { bool del = false; int gx = q.a % N % NX, gy = q.a % N / NX; for (int i : idx) { auto& r = runs[m][i]; if (r.d != q.d) continue; if (q.d == 4) del |= r.gx == gx && r.gy == gy; else if (r.L == q.a / N && r.w == q.w) { int k = r.d == 2 ? gy - r.gy : r.d == 3 ? gy - r.gy : gx - r.gx; del |= k >= 0 && k < r.len && r.gx + DX[r.d] * k == gx && r.gy + DY[r.d] * k == gy; } } if (!del) e.push_back(q); }
    if (m == pourNet) { addRuns(runs[m], -1); pourScan(); prune(m, e); addRuns(runs[m], 1); } else prune(m, e); setNet(m, e); }

  // ---- journal for undo
  std::map<int, vector<Edge>> jr; bool jon = false; void touch(int n) { if (jon && !jr.count(n)) jr[n] = net[n]; }
  void undo() { for (auto& p : jr) setNet(p.first, p.second); jr.clear(); }

  // reroute everything in `q`, pushing other nets out of the way at a rising price. The copper stays legal throughout;
  // nets still waiting when the allowance ends stay open. opens[] is brought up to date. True when nothing was left waiting
  vector<int> opens; vector<double> least;   // least[n]: cost of a two-pad net alone on the empty board
  // `limit`: give up as soon as the copper in place plus the least the waiting nets can cost exceeds it
  bool negotiate(vector<int> q, SP sp, double grow, int maxRoutes, double tEnd, double limit = 1e18) { double place = 0; if (limit < 1e17) for (int n = 1; n < b.nets; n++) place += Wj * vias(n) + length(n); auto netC = [&](int n) { return Wj * vias(n) + length(n); };
    std::set<int> in(q.begin(), q.end()); double pf = sp.pf; int k = 0; bool pourChk = pourNet != 0, all = true;
    while (true) { if (q.empty()) { if (!pourChk) break; pourChk = false; if (openParts(pourNet) > 0) { q.push_back(pourNet); in.insert(pourNet); } else { opens[pourNet] = 0; break; } }
      if (k++ >= maxRoutes || now() > tEnd) { all = false; break; }
      if (limit < 1e17) { double lb = place; for (int m : q) lb += std::max(0., least[m] - netC(m)); if (lb > limit) { all = false; break; } }
      size_t i = rng() % q.size(); int n = q[i]; q.erase(q.begin() + i); in.erase(n); touch(n); SP s2 = sp; s2.pf = (int)std::min(pf, pfLns); s2.viaC = std::min(sp.viaC, 14000);
      place -= netC(n); opens[n] = connect(n, s2) ? 0 : openParts(n); place += netC(n); if (opens[n]) all = false; vector<std::pair<int, int>> hit; conflicts(n, hit, HL, true); std::map<int, vector<int>> by; for (auto& p : hit) by[p.first].push_back(p.second);
      for (auto& p : by) { int m = p.first; touch(m); place -= netC(m); if (netPads[m].size() == 2) setNet(m, {}); else dropRuns(m, p.second); place += netC(m); if (!in.count(m)) in.insert(m), q.push_back(m); }
      pourChk = pourNet != 0; pf *= grow; }
    clearHist(); for (int m : q) opens[m] = netPads[m].size() == 2 ? 1 : openParts(m); if (pourChk) opens[pourNet] = openParts(pourNet); return all; }
  int openSum() const { int t = 0; for (int o : opens) t += o; return t; }
  // lift the nets with the most overlap until the copper is legal
  void legalise() { while (true) { int w = 0, wb = 0; for (int n = 1; n < b.nets; n++) if (!net[n].empty()) { int k = badCells(n, false); if (k > wb) wb = k, w = n; } if (!w) break; touch(w); if (netPads[w].size() == 2) setNet(w, {}); else { vector<int> idx; for (int m = 1; m < b.nets; m++) if (m != w) { vector<std::pair<int, int>> hit; conflicts(m, hit, false); for (auto& p : hit) if (p.first == w) idx.push_back(p.second); } if (idx.empty()) setNet(w, {}); else dropRuns(w, idx); } }
    opens.assign(b.nets, 0); for (int n = 1; n < b.nets; n++) if (netPads[n].size() > 1) opens[n] = net[n].empty() && netPads[n].size() == 2 ? 1 : openParts(n); }

  // rounds of simultaneous negotiation: overlaps are allowed and get dearer; only nets that take part in one are rerouted
  int badCells(int n, bool addHist) { addRuns(runs[n], -1); auto& T = nt[n]; int k = 0; for (auto& e : net[n]) { if (e.d == 4) { if (ocV[T.via][e.a]) { k++; if (addHist) histV[e.a] = std::min(2000, histV[e.a] + HV); } } else { int t = e.w ? T.wide : T.neck, c = step(e.a, e.d); if (ocT[t][c] || ocT[t][e.a]) { k++; if (addHist) hist[c] = std::min(2000, hist[c] + HT); } } } addRuns(runs[n], 1); return k; }
  // completion: open nets are routed one after another through the cheapest set of others, which are lifted and join the pool.
  // Nothing is undone; a net that keeps coming back gets heavier, so that the others learn to leave it alone
  bool complete(SP sp, double tEnd) { vector<int> pool; for (int n = 1; n < b.nets; n++) if (opens[n]) pool.push_back(n); int best = 1 << 30; vector<vector<Edge>> bn = net; vector<int> bo = opens; long k = 0; double tl = now();
    while (now() < tEnd) { if (pool.empty()) { if (!pourNet || openParts(pourNet) == 0) { opens.assign(b.nets, 0); for (int n = 1; n < b.nets; n++) setWeight(n, 1); return true; } pool.push_back(pourNet); }
      int tot = 0; for (int o : opens) tot += o; if (tot < best) best = tot, bn = net, bo = opens; if (now() - tl > 10) { tl = now(); string w; for (int n : pool) w += b.netName[n] + ":" + std::to_string(wt[n]) + " "; fprintf(stderr, "%7.1fs step %ld pool %zu best %d  %s\n", now(), k, pool.size(), best, w.substr(0, 150).c_str()); }
      k++; size_t i = rng() % pool.size(); int n = pool[i]; pool.erase(pool.begin() + i); setWeight(n, std::min(200, wt[n] + 1)); if (netPads[n].size() > 2 && rng() % 6 == 0) setNet(n, {}); opens[n] = connect(n, sp) ? 0 : 1;
      vector<std::pair<int, int>> hit; conflicts(n, hit, false); std::map<int, vector<int>> by; for (auto& p : hit) by[p.first].push_back(p.second);
      for (auto& p : by) { int m = p.first; if (netPads[m].size() == 2) setNet(m, {}); else dropRuns(m, p.second); opens[m] = 1; if (std::find(pool.begin(), pool.end(), m) == pool.end()) pool.push_back(m); }
      if (k % 300 == 0) for (int m = 1; m < b.nets; m++) if (wt[m] > 1) setWeight(m, (wt[m] * 9 + 9) / 10); }
    for (int n = 1; n < b.nets; n++) { setNet(n, {}); wt[n] = 1; } for (int n = 1; n < b.nets; n++) setNet(n, bn[n]); opens = bo; return false; }
  // second kind of move: the nets in q are rerouted with overlap allowed, then all nets in conflict again and again at a rising
  // price with a local history; what still overlaps at the end is lifted
  void renegotiate(const vector<int>& q, int viaC, double pf, double grow, int maxR, double tEnd) {
    std::fill(hist.begin(), hist.end(), 0); std::fill(histV.begin(), histV.end(), 0); vector<char> need(b.nets, 0); for (int n : q) need[n] = 1; int best = 1 << 30, since = 0;
    for (int r = 0; r < maxR; r++) { vector<int> o; for (int n = 1; n < b.nets; n++) if (need[n]) o.push_back(n); std::shuffle(o.begin(), o.end(), rng);
      for (int n : o) { if (now() > tEnd) break; touch(n); if (r || !net[n].empty()) { if (netPads[n].size() == 2 || rng() % 4 == 0) setNet(n, {}); else setNet(n, goodEdges(n)); } SP sp{(int)std::min(pf, pfLns * 2), std::min(viaC, 14000), false}; connect(n, sp); }
      int bad = 0; for (int n = 1; n < b.nets; n++) { need[n] = !net[n].empty() && badCells(n, true) > 0; bad += need[n]; } if (!bad) { if (!pourNet || openParts(pourNet) == 0) break; need[pourNet] = 1; bad = 1; } pf *= grow; if (bad < best) best = bad, since = 0; else if (++since > 6) break; }
    legalise(); std::fill(hist.begin(), hist.end(), 0); std::fill(histV.begin(), histV.end(), 0); }
  vector<Edge> goodEdges(int n) { addRuns(runs[n], -1); auto& T = nt[n]; vector<Edge> o; for (auto& e : net[n]) { bool bad; if (e.d == 4) bad = ocV[T.via][e.a]; else { auto& oc = ocT[e.w ? T.wide : T.neck]; bad = oc[e.a] || oc[step(e.a, e.d)]; } if (!bad) o.push_back(e); } prune(n, o); addRuns(runs[n], 1); return o; }
  bool rounds(vector<int> nets, int viaC, double pf, double grow, double pfMax, int maxR, double tEnd, bool log) { vector<char> need(b.nets, 0); for (int n : nets) need[n] = 1; int bestBad = 1 << 30, since = 0;
    for (int r = 0; r < maxR; r++) { int done = 0; std::shuffle(nets.begin(), nets.end(), rng); for (int n : nets) if (need[n]) { if (now() > tEnd) return false; setNet(n, {}); SP sp{(int)std::min(pf, pfMax), std::min(viaC, 14000), false}; if (!connect(n, sp)) failed.insert(n); done++; }
      int bad = 0, cells = 0; for (int n : nets) { int k = badCells(n, true); if (n == pourNet && openParts(n) > 0) k++; need[n] = k > 0; bad += k > 0; cells += k; } if (log) { int v = 0; double l = 0; for (int n : nets) v += vias(n), l += length(n); fprintf(stderr, "  round %d t %.1f pf %.0f rerouted %d, nets in conflict %d (%d cells) vias %d len %.0f\n", r, now(), pf, done, bad, cells, v, l); }
      if (!bad) return true; pf *= grow; if (bad < bestBad) bestBad = bad, since = 0; else if (++since > 6) { since = 0; for (int n : nets) if (rng() % 3 == 0) need[n] = 1; } } return false; }
  std::set<int> failed; double pfCap = envd("PFCAP", 9000), pfLns = envd("LPF", 800);

  double cost() const { double j = 0; for (int n = 1; n < b.nets; n++) j += Wj * vias(n) + length(n) + Omm * opens[n]; return j; }
  void stats(const char* tag) { int v = 0, open = 0; double l = 0; for (int n = 1; n < b.nets; n++) { v += vias(n); l += length(n); if (netPads[n].size() > 1) open += openParts(n); } fprintf(stderr, "%7.1fs %-10s open %d vias %d (pour net %d) length %.1f J %.1f searches %ld pops %ldM\n", now(), tag, open, v, pourNet ? vias(pourNet) : 0, l, Wmm * v + l, nSearch, nPop / 1000000); fprintf(stderr, "   time: stamp %.1f label %.1f search2 %.1f pour %.1f multi %.1f conflicts %.1f prune %.1f\n", TM[0], TM[1], TM[2], TM[3], TM[4], TM[5], TM[6]); }

  void write(const string& out) const { string s; char u[400]; int k = 0; auto uid = [&]() { char q[60]; snprintf(q, 60, "%08x-0000-4000-8000-%012x", ++k, k); return string(q); };
    for (int n = 1; n < b.nets; n++) for (auto& r : runs[n]) { if (r.L < 0) snprintf(u, 400, "\t(via (at %.4f %.4f) (size %.4f) (drill %.4f) (layers \"F.Cu\" \"B.Cu\") (net %d) (uuid \"%s\"))\n", r.x1, r.y1, r.hw * 2, r.hole * 2, n, uid().c_str()); else snprintf(u, 400, "\t(segment (start %.4f %.4f) (end %.4f %.4f) (width %.4f) (layer \"%s\") (net %d) (uuid \"%s\"))\n", r.x1, r.y1, r.x2, r.y2, r.hw * 2, r.L ? "B.Cu" : "F.Cu", n, uid().c_str()); s += u; }
    string t = b.text; size_t e = t.rfind(')'); t = t.substr(0, e) + s + ")\n"; string tmp = out + ".tmp"; { std::ofstream f(tmp, std::ios::binary); f << t; } rename(tmp.c_str(), out.c_str()); }
};

int main(int argc, char** argv) { T0 = Clock::now(); if (argc < 4) { fprintf(stderr, "route in out seconds\n"); return 2; } double limit = atof(argv[3]); double stop = limit - std::max(6., limit * .015); string out = argv[2];
  Router R; R.b = readBoard(argv[1]); R.h = envd("RH", .1); R.Wmm = envd("RW", 10); R.rng.seed((unsigned)envd("RSEED", 1)); R.init(); double RWO = envd("RWO", 3), RW1 = envd("RW1", 3), HWO = envd("HWO", 1.3), HWC = envd("HWC", 1.05); R.buildH(std::min(RWO * .4, RW1)); R.HW = HWO; fprintf(stderr, "%.2fs maps ready\n", now()); R.write(out);
  auto& b = R.b; int W = lround(R.Wmm * R.unit);
  if (getenv("ALONE")) { for (int n = 1; n < b.nets; n++) if (R.netPads[n].size() > 1) { double t = now(); Router::SP sp{0, W, false}; bool ok = R.connect(n, sp); fprintf(stderr, "alone %-12s %s vias %d len %.1f  %.0f ms\n", b.netName[n].c_str(), ok ? "ok" : "FAIL", R.vias(n), R.length(n), 1e3 * (now() - t)); R.setNet(n, {}); } return 0; }
  vector<int> all; for (int n = 1; n < b.nets; n++) if (R.netPads[n].size() > 1 && n != R.pourNet) all.push_back(n);
  std::sort(all.begin(), all.end(), [&](int a, int c) { auto f = [&](int n) { double x0 = 1e9, x1 = -1e9, y0 = 1e9, y1 = -1e9; for (int p : R.netPads[n]) { auto& s = b.pads[p].s; x0 = std::min(x0, s.x); x1 = std::max(x1, s.x); y0 = std::min(y0, s.y); y1 = std::max(y1, s.y); } return x1 - x0 + y1 - y0; }; return f(a) < f(c); });
  if (R.pourNet) all.push_back(R.pourNet);
  double t0r = now(); bool ok = R.rounds(all, lround(RW1 * R.unit), envd("PF0", 20), envd("GROW", 1.12), R.pfCap, (int)envd("ROUNDS", 40), std::min(stop, t0r + .1 * limit), getenv("DBG") != nullptr);
  if (!ok) { R.legalise(); fprintf(stderr, "rounds ended with overlaps; %d connections lifted\n", R.openSum()); } else { R.opens.assign(b.nets, 0); }
  if (!ok && getenv("POOL")) { ok = R.complete({(int)envd("PFP", 40), (int)lround(RWO * R.unit), false}, stop); fprintf(stderr, "pool: %s\n", ok ? "complete" : "not complete"); }
  R.stats("first"); R.write(out); std::fill(R.hist.begin(), R.hist.end(), 0); std::fill(R.histV.begin(), R.histV.end(), 0);
  // ---- neighbourhood search: open connections are part of the cost, so completion and tidying are one process
  R.Wj = RWO; double J = R.cost(), best = J; vector<vector<Edge>> bestNet = R.net; auto bestOp = R.opens; double t1 = now(), tw = t1, tl = t1; double tOpen = envd("RTO", 10), temp0 = envd("RT0", 6), temp1 = envd("RT1", .3); long it = 0, acc = 0; R.jon = true; std::uniform_real_distribution<double> U(0, 1); auto& g = R.rng; bool cleanSeen = false;
  struct MS { long n = 0, better = 0; double t = 0, gain = 0; } ms[2][2];
  while (now() < stop) { if (!cleanSeen && R.openSum() == 0) { cleanSeen = true; R.stats("clean"); R.write(out); R.buildH(R.Wmm); R.HW = HWC; R.Wj = R.Wmm; J = best = R.cost(); t1 = now(); if (getenv("TTC")) return 0; } it++; double fr = (now() - t1) / std::max(1., stop - t1), temp = cleanSeen ? temp0 * pow(temp1 / temp0, fr) : tOpen; R.jr.clear(); auto oldOp = R.opens; int op = R.openSum();
    vector<int> q; int n0 = 0; double cx, cy, rad = .5 + 6 * U(g) * U(g); int want = 1 + g() % 5;
    vector<int> cand; for (int n = 1; n < b.nets; n++) if (R.opens[n]) cand.push_back(n);
    if (!cand.empty() && g() % 4) { n0 = cand[g() % cand.size()]; q.push_back(n0); R.touch(n0); if (g() % 2) R.setNet(n0, {}); auto& p = b.pads[R.netPads[n0][g() % R.netPads[n0].size()]].s; cx = p.x; cy = p.y; }
    else { int guard = 0; do n0 = 1 + g() % (b.nets - 1); while (R.runs[n0].empty() && guard++ < 1000); if (R.runs[n0].empty()) break; auto& r0 = R.runs[n0][g() % R.runs[n0].size()]; double t = U(g); cx = r0.x1 + t * (r0.x2 - r0.x1); cy = r0.y1 + t * (r0.y2 - r0.y1); n0 = -n0; }
    vector<int> order(b.nets - 1); for (int i = 1; i < b.nets; i++) order[i - 1] = i; std::shuffle(order.begin(), order.end(), g);
    auto rip = [&](int n) { R.touch(n); if (R.netPads[n].size() == 2 || g() % 8 == 0) R.setNet(n, {}); else { vector<int> idx; for (size_t i = 0; i < R.runs[n].size(); i++) { auto& r = R.runs[n][i]; if (Router::segd(cx, cy, r.x1, r.y1, r.x2, r.y2) < rad) idx.push_back(i); } R.dropRuns(n, idx); } q.push_back(n); };
    if (n0 < 0) { n0 = -n0; rip(n0); } for (int n : order) if (n != n0 && (int)q.size() < want) { bool nr = R.opens[n] && g() % 2; for (auto& r : R.runs[n]) nr |= Router::segd(cx, cy, r.x1, r.y1, r.x2, r.y2) < rad; if (nr) rip(n); }
    double vm = op ? RWO / R.Wmm * (.4 + U(g)) : g() % 3 == 0 ? 1 + 2 * U(g) : 1; Router::SP sp{(int)(40 + 400 * U(g) * U(g)), (int)(W * vm), false}; static const double PB = envd("PB", 0); int kind = U(g) < PB; double tm0 = now(); if (kind) R.renegotiate(q, sp.viaC, sp.pf * .3, 1.15 + .4 * U(g), 20, stop); else R.negotiate(q, sp, 1.0 + .3 * U(g), 10 + 3 * want + (op ? 15 : 0), stop, cleanSeen ? J + 4 * temp : 1e18); ms[cleanSeen][kind].t += now() - tm0; ms[cleanSeen][kind].n++; bool keep = false; double j = R.cost(); if (j < J + 1e-9 || U(g) < exp((J - j) / temp)) { keep = true; if (j < J - 1e-6) ms[cleanSeen][kind].better++, ms[cleanSeen][kind].gain += J - j; J = j; acc++; }
    if (!keep) { R.undo(); R.opens = oldOp; } else if (J < best - 1e-6) { best = J; bestNet = R.net; bestOp = R.opens;  }
    if (now() - tw > 60) { tw = now(); auto cur = R.net; for (int n = 1; n < b.nets; n++) R.setNet(n, bestNet[n]); R.write(out); for (int n = 1; n < b.nets; n++) R.setNet(n, cur[n]); }
    if (now() - tl > limit / 60) { tl = now(); int v = 0; string w; for (int n = 1; n < b.nets; n++) { v += R.vias(n); if (R.opens[n]) w += " " + b.netName[n]; } fprintf(stderr, "%7.1fs it %ld acc %ld J %.1f best %.1f open %d vias %d T %.2f %s\n", now(), it, acc, J, best, R.openSum(), v, temp, w.c_str()); } }
  for (int i = 0; i < 4; i++) { auto& m = ms[i / 2][i % 2]; fprintf(stderr, "   moves %s %s: %ld tried, %ld better, %.1f s, gain %.1f\n", i / 2 ? "clean" : "open", i % 2 ? "rounds" : "push", m.n, m.better, m.t, m.gain); }
  R.jon = false; for (int n = 1; n < b.nets; n++) R.setNet(n, bestNet[n]); R.stats("final"); R.write(out); return 0; }
