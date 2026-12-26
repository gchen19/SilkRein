// Two-layer grid router for boards with inner planes.
//   1. clearance maps: per object type (track widths, via) and layer, rasterised from the exact pad shapes
//   2. negotiated congestion until no two nets share space (several orders and via costs, best kept)
//   3. large-neighbourhood search: rip a few nearby nets / plane-pad stubs and reroute them (vias, length)
//   4. any-angle clean-up against exact shapes (smooth.h)
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <functional>
#include <queue>
#include <random>
#include <sstream>
#include <string>
#include <vector>
using std::vector;

static double H = 0.1;               // grid step, mm (halved for pads finer than 0.5 mm pitch)
static const double EPS = 0.01;     // a diagonal grid step can dip this far between two legal nodes
static double now() { return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count(); }

struct Pad { int net, npth, sides; double x, y, hx, hy, r, a, drill; };
struct Edge { double x0, y0, x1, y1; };
struct Type { double r, clear, drill; bool via; };
struct Net {
  int id = 0, route = 0, plane = 0;
  double width = 0.2, clear = 0.15, vd = 0.6, vdrill = 0.3;
  vector<int> types;                // track types, widest first
  int vtype = -1, self = 0;
  vector<int> pads;                 // indices of pads
};

static double minW, holeC, viaHoleC, h2h, edgeC;
static vector<Pad> pads;
static vector<Edge> edges;
static vector<Net> nets;
static vector<Type> types;
static int NX, NY, NC;
static double OX, OY;

static inline double px(int c) { return OX + (c % NX) * H; }
static inline double py(int c) { return OY + (c / NX) * H; }

static double padDist(const Pad &p, double x, double y) {   // signed distance to pad copper
  double a = p.a * M_PI / 180, c = cos(a), s = sin(a);
  double dx = x - p.x, dy = y - p.y;
  double lx = dx * c - dy * s, ly = dx * s + dy * c;
  double qx = fabs(lx) - (p.hx - p.r), qy = fabs(ly) - (p.hy - p.r);
  double ox = std::max(qx, 0.0), oy = std::max(qy, 0.0);
  return sqrt(ox * ox + oy * oy) + std::min(std::max(qx, qy), 0.0) - p.r;
}
static double segDist(const Edge &e, double x, double y) {
  double vx = e.x1 - e.x0, vy = e.y1 - e.y0, L = vx * vx + vy * vy;
  double t = L > 0 ? std::clamp(((x - e.x0) * vx + (y - e.y0) * vy) / L, 0.0, 1.0) : 0;
  return hypot(x - e.x0 - t * vx, y - e.y0 - t * vy);
}

// static obstacles: per type and layer, -1 free, n>=0 only net n may enter, -2 nobody
static vector<int16_t> stat_;
static inline int16_t &stat(int t, int l, int c) { return stat_[((size_t)t * 2 + l) * NC + c]; }
static void block(int t, int l, int c, int net) {
  int16_t &v = stat(t, l, c);
  if (v == -1) v = net >= 0 ? net : -2;
  else if (v != net) v = -2;
}
template <class F> static void forDisc(double x, double y, double R, F f) {
  int i0 = std::max(0, (int)floor((x - R - OX) / H)), i1 = std::min(NX - 1, (int)ceil((x + R - OX) / H));
  int j0 = std::max(0, (int)floor((y - R - OY) / H)), j1 = std::min(NY - 1, (int)ceil((y + R - OY) / H));
  for (int j = j0; j <= j1; j++)
    for (int i = i0; i <= i1; i++) f(j * NX + i, OX + i * H, OY + j * H);
}

static void buildStatic() {
  stat_.assign((size_t)types.size() * 2 * NC, -1);
  for (size_t t = 0; t < types.size(); t++) {
    const Type &T = types[t];
    for (const Pad &p : pads) {
      const Net *n = nullptr;
      for (const Net &m : nets) if (m.id == p.net) n = &m;
      double reach = std::max(p.hx, p.hy) * 1.5 + 2.0;
      int owner = (p.net > 0 && !p.npth) ? (int)(n - &nets[0]) : -2;
      forDisc(p.x, p.y, reach, [&](int c, double x, double y) {
        double d = padDist(p, x, y);
        double need;
        if (p.npth) need = T.r + std::max(holeC, T.clear);
        else {
          need = T.r + std::max(T.clear, n->clear);
          if (T.via) need = std::max(need, T.drill / 2 + viaHoleC);
        }
        if (d < need + EPS)
          for (int l = 0; l < 2; l++)
            if (p.npth || (p.sides >> l & 1)) block(t, l, c, owner);
        if (T.via && p.drill > 0 && hypot(x - p.x, y - p.y) < T.drill / 2 + p.drill / 2 + h2h - 0.001)
          for (int l = 0; l < 2; l++) block(t, l, c, -2);
      });
    }
    for (int c = 0; c < NC; c++) {
      double x = px(c), y = py(c);
      bool in = false;
      for (const Edge &e : edges)
        if ((e.y0 > y) != (e.y1 > y) && x < e.x0 + (y - e.y0) / (e.y1 - e.y0) * (e.x1 - e.x0)) in = !in;
      if (!in) for (int l = 0; l < 2; l++) block(t, l, c, -2);
    }
    for (const Edge &e : edges) {
      double R = T.r + edgeC + EPS;
      double len = hypot(e.x1 - e.x0, e.y1 - e.y0);
      for (double s = 0; s <= len + R; s += R) {
        double u = std::min(1.0, s / len);
        forDisc(e.x0 + u * (e.x1 - e.x0), e.y0 + u * (e.y1 - e.y0), 2 * R, [&](int c, double x, double y) {
          if (segDist(e, x, y) < R) for (int l = 0; l < 2; l++) block(t, l, c, -2);
        });
      }
    }
  }
}

// ---------------------------------------------------------------- routes and dynamic occupancy
struct Step { int c; int8_t l; };
struct Path { vector<Step> s; vector<int8_t> w; bool endVia = false; int pad = -1; };   // w[i]: track type of node i
struct Route {
  vector<Path> paths;
  int failed = 0;
  vector<uint32_t> occ;             // cells this route stamped (into use_)
  vector<int> hocc;                 // cells stamped into hole_
};
static vector<uint16_t> use_;       // [type][layer][cell]
static vector<uint16_t> hole_;      // [via type][cell]
static vector<float> hist_;         // [layer][cell]
static vector<uint32_t> mark_, hmark_;
static uint32_t stampNo = 1;
static inline size_t key(int t, int l, int c) { return ((size_t)t * 2 + l) * NC + c; }

static vector<vector<std::pair<int, int>>> discs_;   // offsets by radius index
static const vector<std::pair<int, int>> &disc(double R) {
  int k = (int)ceil(R * 1000);
  if ((int)discs_.size() <= k) discs_.resize(k + 1);
  auto &d = discs_[k];
  if (d.empty()) {
    int n = (int)ceil(R / H);
    for (int j = -n; j <= n; j++)
      for (int i = -n; i <= n; i++)
        if (hypot(i, j) * H < k / 1000.0) d.push_back({i, j});
  }
  return d;
}

static vector<vector<std::pair<int, int>>> crescents_;   // [radius key * 9 + direction]
static const vector<std::pair<int, int>> &crescent(double R, int dx, int dy) {
  const auto &d = disc(R);
  if (!dx && !dy) return d;
  int k = ((int)ceil(R * 1000)) * 9 + (dy + 1) * 3 + dx + 1;
  if ((int)crescents_.size() <= k) crescents_.resize(k + 9);
  auto &c = crescents_[k];
  if (c.empty())
    for (auto &o : d)
      if (!(hypot(o.first + dx, o.second + dy) * H < (int)ceil(R * 1000) / 1000.0)) c.push_back(o);
  return c;
}
// (dx, dy): step from the previously stamped node of the same size, or (0, 0) for a full disc
static void stampDisc(Route &r, int c, int l, double objR, double objClear, double objDrill, int dx = 0, int dy = 0) {
  int ci = c % NX, cj = c / NX;
  for (size_t t = 0; t < types.size(); t++) {
    const Type &T = types[t];
    double R = objR + T.r + std::max(objClear, T.clear) + EPS;
    for (auto &o : crescent(R, dx, dy)) {
      int i = ci + o.first, j = cj + o.second;
      if (i < 0 || j < 0 || i >= NX || j >= NY) continue;
      size_t k = key(t, l, j * NX + i);
      if (mark_[k] != stampNo) { mark_[k] = stampNo; use_[k]++; r.occ.push_back(k); }
    }
    if (objDrill > 0 && T.via) {
      for (auto &o : disc(objDrill / 2 + T.drill / 2 + h2h - 0.001)) {
        int i = ci + o.first, j = cj + o.second;
        if (i < 0 || j < 0 || i >= NX || j >= NY) continue;
        int k = t * NC + j * NX + i;
        if (hmark_[k] != stampNo) { hmark_[k] = stampNo; hole_[k]++; r.hocc.push_back(k); }
      }
    }
  }
}

static vector<std::pair<int, int>> viasOf(const Route &r) {   // (cell, 0)
  vector<std::pair<int, int>> v;
  for (const Path &p : r.paths) {
    for (size_t i = 1; i < p.s.size(); i++)
      if (p.s[i].l != p.s[i - 1].l) v.push_back({p.s[i].c, 0});
    if (p.endVia) v.push_back({p.s.back().c, 0});
  }
  std::sort(v.begin(), v.end());
  v.erase(std::unique(v.begin(), v.end()), v.end());
  return v;
}

static void restamp(Route &r) {
  for (uint32_t k : r.occ) use_[k]++;
  for (int k : r.hocc) hole_[k]++;
}
static void stamp(int ni, Route &r) {
  const Net &n = nets[ni];
  stampNo++;
  for (const Path &p : r.paths)
    for (size_t i = 0; i < p.s.size(); i++) {
      int w = p.w[i], dx = 0, dy = 0;
      if (i && p.s[i - 1].l == p.s[i].l && p.w[i - 1] == w) {
        dx = p.s[i].c % NX - p.s[i - 1].c % NX;
        dy = p.s[i].c / NX - p.s[i - 1].c / NX;
      }
      stampDisc(r, p.s[i].c, p.s[i].l, types[w].r, n.clear, 0, dx, dy);
    }
  for (auto &v : viasOf(r))
    for (int l = 0; l < 2; l++) stampDisc(r, v.first, l, n.vd / 2, n.clear, n.vdrill);
}
static void unstamp(Route &r) {   // the cell lists stay, so restamp() can undo this
  for (uint32_t k : r.occ) use_[k]--;
  for (int k : r.hocc) hole_[k]--;
}

// ---------------------------------------------------------------- search
struct Params { double pres = 0; bool hard = false; double viaCost = 30; double jitter = 0; uint32_t salt = 0;
  int i0 = 0, j0 = 0, i1 = 1 << 30, j1 = 1 << 30;   // search window in cells
  double limit = 1e30; };                           // give up beyond this cost   // search window in cells
static vector<float> g_;
static vector<int> par_;
static vector<uint32_t> seen_, goal_, tree_, near_;
static vector<int8_t> wsel_;
static uint32_t searchNo = 1, goalNo = 1, treeNo = 1, nearNo = 1;
static vector<vector<vector<Step>>> padNodes;   // per pad

static inline double cellCost(const Net &n, int ni, int l, int c, const Params &P, int &wOut) {
  double best = 1e30;
  for (size_t k = 0; k < n.types.size(); k++) {
    int t = n.types[k];
    int16_t s = stat(t, l, c);
    if (s != -1 && s != ni) continue;
    if (k > 0 && near_[c] != nearNo) break;
    int u = use_[key(t, l, c)];
    if (u && P.hard) continue;
    double v = (1 + 0.25 * k) * (1 + P.pres * u);
    if (v < best) { best = v; wOut = t; }
    if (u == 0) break;
  }
  return best;
}
static inline double viaPenalty(const Net &n, int ni, int c, const Params &P, const vector<std::pair<int, int>> &own) {
  int t = n.vtype;
  int u = 0;
  for (int l = 0; l < 2; l++) {
    int16_t s = stat(t, l, c);
    if (s != -1 && s != ni) return -1;
    u += use_[key(t, l, c)];
  }
  u += hole_[t * NC + c];
  if (u && P.hard) return -1;
  double m = (n.vdrill + h2h - 0.001) / H;
  for (auto &v : own) {
    int di = v.first % NX - c % NX, dj = v.first / NX - c / NX;
    if (v.first != c && di * di + dj * dj < m * m) return -1;
  }
  return P.viaCost * (1 + P.pres * u) * (1 + 0.3 * (hist_[c] + hist_[NC + c]));
}

// Connect `from` to a goal node; for plane nets a new via anywhere is a goal too.
// monotone bucket queue: far cheaper than a binary heap; last in, first out breaks ties towards the goal
struct Buckets {
  vector<vector<int>> b;
  int lo = 0, hi = -1;
  size_t n = 0;
  void clear() { for (int i = 0; i <= hi; i++) b[i].clear(); lo = 0; hi = -1; n = 0; }
  void push(double f, int k) {
    int i = std::clamp((int)(f * 4), 0, 4000000);
    if (i >= (int)b.size()) b.resize(i + 1024);
    b[i].push_back(k);
    if (i < lo) lo = i;
    if (i > hi) hi = i;
    n++;
  }
  std::pair<float, int> pop() {
    while (b[lo].empty()) lo++;
    int k = b[lo].back();
    b[lo].pop_back();
    n--;
    return {lo / 4.0f, k};
  }
};
static Buckets q;
static vector<uint32_t> closed_;
static bool search(int ni, const vector<Step> &from, const vector<Step> &to, bool plane,
                   const vector<std::pair<int, int>> &own, const Params &P, Path &out, const vector<int> *hint = nullptr) {
  const Net &n = nets[ni];
  searchNo++;
  goalNo++;
  double gx0 = 1e9, gy0 = 1e9, gx1 = -1e9, gy1 = -1e9;
  for (const Step &s : to) {
    goal_[s.l * NC + s.c] = goalNo;
    double i = s.c % NX, j = s.c / NX;
    gx0 = std::min(gx0, i); gx1 = std::max(gx1, i); gy0 = std::min(gy0, j); gy1 = std::max(gy1, j);
  }
  struct Aim { double first, second, third; };
  vector<Aim> aims;
  if (!plane && hint) for (int pi : *hint)
    aims.push_back({(pads[pi].x - OX) / H, (pads[pi].y - OY) / H, std::max(pads[pi].hx, pads[pi].hy) / H * 1.5 + 1});
  auto heur = [&](int c) -> double {
    if (plane) return 0;
    double i = c % NX, j = c / NX;
    if (!aims.empty() && aims.size() <= 6) {
      double best = 1e9;
      for (auto &a : aims) {
        double dx = fabs(i - a.first), dy = fabs(j - a.second);
        best = std::min(best, std::max(dx, dy) + 0.4142 * std::min(dx, dy) - a.third);
      }
      return std::max(best, 0.0);
    }
    double dx = std::max({gx0 - i, i - gx1, 0.0}), dy = std::max({gy0 - j, j - gy1, 0.0});
    return std::max(dx, dy) + 0.4142 * std::min(dx, dy);
  };
  q.clear();
  for (const Step &s : from) {
    int w = 0;
    if (cellCost(n, ni, s.l, s.c, P, w) > 1e29) continue;
    int k = s.l * NC + s.c;
    seen_[k] = searchNo; g_[k] = 0; par_[k] = -1; wsel_[k] = w; closed_[k] = 0;
    q.push(heur(s.c), k);
  }
  static const int DI[8] = {1, 1, 0, -1, -1, -1, 0, 1}, DJ[8] = {0, 1, 1, 1, 0, -1, -1, -1};
  double bestVia = 1e30;
  int bestViaNode = -1, found = -1;
  while (q.n) {
    auto [f, k] = q.pop();
    int l = k / NC, c = k % NC;
    if (closed_[k] == searchNo) continue;
    closed_[k] = searchNo;
    if (bestViaNode >= 0 && g_[k] >= bestVia) break;
    if (f > P.limit) break;
    if (goal_[k] == goalNo) { found = k; break; }
    double vp = viaPenalty(n, ni, c, P, own);
    if (plane && vp >= 0 && g_[k] + vp < bestVia) { bestVia = g_[k] + vp; bestViaNode = k; }
    int i = c % NX, j = c / NX;
    int pk = par_[k];
    int pdi = 0, pdj = 0;
    if (pk >= 0) { int pc = pk % NC; pdi = i - pc % NX; pdj = j - pc / NX; }
    for (int d = 0; d < 8; d++) {
      int a = i + DI[d], b = j + DJ[d];
      if (a < P.i0 || b < P.j0 || a > P.i1 || b > P.j1 || a < 0 || b < 0 || a >= NX || b >= NY) continue;
      int c2 = b * NX + a, k2 = l * NC + c2;
      int w = 0;
      double cc = cellCost(n, ni, l, c2, P, w);
      if (cc > 1e29) continue;
      double step = (d & 1) ? 1.41421 : 1.0;
      double ng = g_[k] + step * cc * (1 + hist_[k2]);
      if (pk >= 0 && (pdi != DI[d] || pdj != DJ[d])) ng += 0.05;
      if (P.jitter > 0) ng += step * P.jitter * (((uint32_t)(k2 * 2654435761u) ^ P.salt) % 1024) / 1024.0;
      if (seen_[k2] != searchNo || ng < g_[k2] - 1e-6) {
        seen_[k2] = searchNo; g_[k2] = ng; par_[k2] = k; wsel_[k2] = w;
        closed_[k2] = 0;
        q.push(ng + heur(c2), k2);
      }
    }
    if (vp >= 0) {
      int k2 = (1 - l) * NC + c;
      int w = 0;
      if (cellCost(n, ni, 1 - l, c, P, w) < 1e29) {
        double ng = g_[k] + vp;
        if (seen_[k2] != searchNo || ng < g_[k2] - 1e-6) {
          seen_[k2] = searchNo; g_[k2] = ng; par_[k2] = k; wsel_[k2] = w;
          closed_[k2] = 0;
          q.push(ng + heur(c), k2);
        }
      }
    }
  }
  out = Path();
  if (found < 0) {
    if (bestViaNode < 0) return false;
    found = bestViaNode;
    out.endVia = true;
  }
  for (int k = found; k >= 0; k = par_[k]) { out.s.push_back({k % NC, (int8_t)(k / NC)}); out.w.push_back(wsel_[k]); }
  std::reverse(out.s.begin(), out.s.end());
  std::reverse(out.w.begin(), out.w.end());
  return true;
}

// Route a whole net: plane nets pad by pad into the plane, other nets as a growing tree.
static vector<Net> units_;
// drop the paths of the chosen pads, and every path that only reached the plane through them
static Route prune(const Net &n, const Route &old, const vector<int> &drop) {
  Route r;
  treeNo++;
  for (int pi : n.pads)
    if (pads[pi].drill > 0) for (auto &s : padNodes[pi][0]) tree_[s.l * NC + s.c] = treeNo;
  vector<char> used(old.paths.size(), 0);
  for (size_t i = 0; i < old.paths.size(); i++)
    if (std::find(drop.begin(), drop.end(), old.paths[i].pad) != drop.end()) used[i] = 1;
  for (bool again = true; again;) {
    again = false;
    for (size_t i = 0; i < old.paths.size(); i++) {
      if (used[i]) continue;
      const Path &p = old.paths[i];
      if (!p.endVia && tree_[p.s.back().l * NC + p.s.back().c] != treeNo) continue;
      used[i] = 1;
      again = true;
      for (auto &s : p.s) tree_[s.l * NC + s.c] = treeNo;
      if (p.endVia) tree_[(1 - p.s.back().l) * NC + p.s.back().c] = treeNo;
      for (auto &s : padNodes[p.pad][0]) tree_[s.l * NC + s.c] = treeNo;
      r.paths.push_back(p);
    }
  }
  return r;
}

static Route routeNet(int ui, const Params &P, std::mt19937 &rng, bool shuffle, Route keep = Route()) {
  const Net &n = units_[ui];
  int ni = n.self;
  Route r;
  r.paths = std::move(keep.paths);
  nearNo++;
  for (int pi : n.pads) forDisc(pads[pi].x, pads[pi].y, 3.0, [&](int c, double x, double y) {
    if (hypot(x - pads[pi].x, y - pads[pi].y) < 3.0) near_[c] = nearNo;
  });
  vector<int> order = n.pads;
  if (shuffle) std::shuffle(order.begin(), order.end(), rng);
  vector<std::pair<int, int>> own;
  auto addTree = [&](vector<Step> &tree, const Path &p) {
    for (const Step &s : p.s) tree.push_back(s);
    for (size_t i = 1; i < p.s.size(); i++)
      if (p.s[i].l != p.s[i - 1].l) own.push_back({p.s[i].c, 0});
    if (p.endVia) { own.push_back({p.s.back().c, 0}); tree.push_back({p.s.back().c, (int8_t)(1 - p.s.back().l)}); }
  };
  if (n.plane) {
    vector<Step> done;
    for (int pi : nets[ni].pads)
      if (pads[pi].drill > 0) for (auto &s : padNodes[pi][0]) done.push_back(s);
    vector<int> have;
    for (const Path &p : r.paths) {
      addTree(done, p);
      for (auto &s : padNodes[p.pad][0]) done.push_back(s);
      have.push_back(p.pad);
    }
    for (int pi : order) {
      if (pads[pi].drill > 0 || std::find(have.begin(), have.end(), pi) != have.end()) continue;
      vector<Step> from = padNodes[pi][0];
      bool already = false;
      treeNo++;
      for (auto &s : done) tree_[s.l * NC + s.c] = treeNo;
      for (auto &s : from) if (tree_[s.l * NC + s.c] == treeNo) already = true;
      if (already) continue;
      Path p;
      if (search(ni, from, done, true, own, P, p)) {
        p.pad = pi;
        r.paths.push_back(p);
        addTree(done, p);
        for (auto &s : from) done.push_back(s);
      } else r.failed++;
    }
  } else {
    vector<Step> tree = padNodes[order[0]][0];
    vector<int> left(order.begin() + 1, order.end());
    while (!left.empty()) {
      vector<Step> to;
      for (int pi : left) for (auto &s : padNodes[pi][0]) to.push_back(s);
      // search from the tree to the nearest unconnected pad
      Path p;
      bool ok = false;
      int hit = -1;
      treeNo++;
      for (auto &s : tree) tree_[s.l * NC + s.c] = treeNo;
      for (size_t a = 0; a < left.size() && hit < 0; a++)
        for (auto &s : padNodes[left[a]][0]) if (tree_[s.l * NC + s.c] == treeNo) { hit = a; break; }
      if (hit >= 0) { left.erase(left.begin() + hit); continue; }
      // start at the single pad when only one is left: smaller heuristic box
      ok = search(ni, tree, to, false, own, P, p, &left);
      if (!ok) { r.failed += left.size(); break; }
      Step e = p.s.back();
      for (size_t a = 0; a < left.size(); a++) {
        bool in = false;
        for (auto &s : padNodes[left[a]][0]) if (s.c == e.c && s.l == e.l) in = true;
        if (in) {
          for (auto &s : padNodes[left[a]][0]) tree.push_back(s);
          left.erase(left.begin() + a);
          break;
        }
      }
      r.paths.push_back(p);
      addTree(tree, p);
    }
  }
  return r;
}

static double lengthOf(const Route &r) {
  double L = 0;
  for (const Path &p : r.paths)
    for (size_t i = 1; i < p.s.size(); i++)
      if (p.s[i].l == p.s[i - 1].l) L += hypot(px(p.s[i].c) - px(p.s[i - 1].c), py(p.s[i].c) - py(p.s[i - 1].c));
  return L;
}
static const double VIA_MM = 8.0;
static const double T0 = 4.0;       // starting allowance of the threshold acceptance, mm
static const double CYCLE_S = 280;  // target length of one anneal cycle     // one via is worth this much track when comparing results
static double costOf(const Route &r) {
  return lengthOf(r) + VIA_MM * viasOf(r).size() + 1000.0 * r.failed;
}

// number of nodes of a stamped route that violate clearance against other stamped routes
static int conflicts(int ni, const Route &r, bool addHistory) {
  const Net &n = nets[ni];
  int bad = 0;
  for (const Path &p : r.paths)
    for (size_t i = 0; i < p.s.size(); i++)
      if (use_[key(p.w[i], p.s[i].l, p.s[i].c)] > 1) {
        bad++;
        if (addHistory) hist_[p.s[i].l * NC + p.s[i].c] += 0.3f;
      }
  for (auto &v : viasOf(r)) {
    bool b = hole_[n.vtype * NC + v.first] > 1;
    for (int l = 0; l < 2; l++) b |= use_[key(n.vtype, l, v.first)] > 1;
    if (b) {
      bad++;
      if (addHistory) for (int l = 0; l < 2; l++) hist_[l * NC + v.first] += 0.3f;
    }
  }
  return bad;
}

// ---------------------------------------------------------------- output
#include "smooth.h"   // uses Pad, Net, Edge, padDist and segDist from above
static void writeResult(const char *file, const vector<Net> &units, const vector<Route> &routes, double smoothUntil = 0) {
  vector<Run> runs;
  vector<ViaOut> vias;
  for (size_t u = 0; u < units.size(); u++) {
    const Net &n = units[u];
    const Route &r = routes[u];
    // runs are broken wherever another path of the net may attach
    vector<int> joints;
    for (const Path &p : r.paths) {
      joints.push_back(p.s.front().l * NC + p.s.front().c);
      joints.push_back(p.s.back().l * NC + p.s.back().c);
    }
    std::sort(joints.begin(), joints.end());
    for (const Path &p : r.paths) {
      size_t i = 0;
      while (i + 1 < p.s.size()) {
        if (p.s[i + 1].l != p.s[i].l) { i++; continue; }
        auto edgeType = [&](size_t k) { return types[p.w[k]].r <= types[p.w[k + 1]].r ? p.w[k] : p.w[k + 1]; };
        int w = edgeType(i);
        Run run{n.id, p.s[i].l, 2 * types[w].r, n.clear, {{px(p.s[i].c), py(p.s[i].c)}}};
        size_t j = i;
        int d = 0;
        while (j + 1 < p.s.size() && p.s[j + 1].l == p.s[i].l && edgeType(j) == w) {
          if (j > i && std::binary_search(joints.begin(), joints.end(), p.s[j].l * NC + p.s[j].c)) break;
          int d2 = p.s[j + 1].c - p.s[j].c;
          if (j > i && d2 == d) run.p.pop_back();
          d = d2;
          j++;
          run.p.push_back({px(p.s[j].c), py(p.s[j].c)});
        }
        runs.push_back(run);
        i = j;
      }
    }
    for (auto &v : viasOf(r)) vias.push_back({n.id, {px(v.first), py(v.first)}, n.vd, n.vdrill, n.clear});
  }
  if (smoothUntil > 0) smooth(runs, vias, smoothUntil);
  std::string tmp = std::string(file) + ".tmp";
  FILE *f = fopen(tmp.c_str(), "w");
  double len = 0;
  for (const Run &r : runs)
    for (size_t i = 0; i + 1 < r.p.size(); i++) {
      len += hypot(r.p[i + 1].x - r.p[i].x, r.p[i + 1].y - r.p[i].y);
      fprintf(f, "S %.4f %.4f %.4f %.4f %.4f %d %d\n", r.p[i].x, r.p[i].y, r.p[i + 1].x, r.p[i + 1].y, r.w, r.layer, r.net);
    }
  for (const ViaOut &v : vias) fprintf(f, "V %.4f %.4f %g %g %d\n", v.at.x, v.at.y, v.d, v.drill, v.net);
  fclose(f);
  rename(tmp.c_str(), file);
  if (smoothUntil > 0) fprintf(stderr, "written: %zu vias, %.1f mm of track\n", vias.size(), len);
}

int main(int argc, char **argv) {
  double t0 = now(), budget = atof(argv[3]);
  std::ifstream in(argv[1]);
  std::string line;
  while (std::getline(in, line)) {
    std::istringstream s(line);
    char k;
    s >> k;
    if (k == 'R') s >> minW >> holeC >> viaHoleC >> h2h >> edgeC;
    else if (k == 'N') { Net n; s >> n.id >> n.route >> n.plane >> n.width >> n.clear >> n.vd >> n.vdrill; nets.push_back(n); }
    else if (k == 'P') { Pad p; s >> p.net >> p.npth >> p.sides >> p.x >> p.y >> p.hx >> p.hy >> p.r >> p.a >> p.drill; pads.push_back(p); }
    else if (k == 'E') { Edge e; s >> e.x0 >> e.y0 >> e.x1 >> e.y1; edges.push_back(e); }
  }
  // parts finer than 0.5 mm pitch need a finer grid than the usual 0.1 mm
  double pitch = 1e9;
  for (size_t i = 0; i < pads.size(); i++)
    for (size_t j = i + 1; j < pads.size(); j++)
      if (pads[i].net != pads[j].net) {
        double d = hypot(pads[i].x - pads[j].x, pads[i].y - pads[j].y);
        if (d > 0.05) pitch = std::min(pitch, d);
      }
  if (pitch < 0.45) H = 0.05;
  // grid: phase chosen so that as many pad centres as possible fall on grid points
  double x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
  for (auto &e : edges) { x0 = std::min({x0, e.x0, e.x1}); x1 = std::max({x1, e.x0, e.x1}); y0 = std::min({y0, e.y0, e.y1}); y1 = std::max({y1, e.y0, e.y1}); }
  auto phase = [&](bool xs) {
    vector<int> hist(100, 0);
    for (auto &p : pads) { double v = xs ? p.x : p.y; int b = ((int)llround(fmod(v, H) / H * 100)) % 100; hist[b]++; }
    return (std::max_element(hist.begin(), hist.end()) - hist.begin()) * H / 100;
  };
  double fx = phase(true), fy = phase(false);
  OX = floor(x0 / H) * H + fx - H; OY = floor(y0 / H) * H + fy - H;
  NX = (int)((x1 - OX) / H) + 2; NY = (int)((y1 - OY) / H) + 2; NC = NX * NY;
  // object types
  auto typeId = [&](double r, double clear, double drill, bool via) {
    for (size_t i = 0; i < types.size(); i++)
      if (fabs(types[i].r - r) < 1e-6 && fabs(types[i].clear - clear) < 1e-6 && fabs(types[i].drill - drill) < 1e-6 && types[i].via == via) return (int)i;
    types.push_back({r, clear, drill, via});
    return (int)types.size() - 1;
  };
  vector<int> routable;
  for (size_t i = 0; i < nets.size(); i++) {
    Net &n = nets[i];
    for (size_t p = 0; p < pads.size(); p++) if (pads[p].net == n.id && !pads[p].npth) n.pads.push_back(p);
    if (!n.route) continue;
    routable.push_back(i);
    n.types.push_back(typeId(n.width / 2, n.clear, 0, false));
    for (double w : {0.3, 0.2, minW})
      if (w < n.width - 1e-6) n.types.push_back(typeId(w / 2, n.clear, 0, false));
    n.vtype = typeId(n.vd / 2, n.clear, n.vdrill, true);
  }
  buildStatic();
  // access nodes of every pad: grid points inside the copper
  padNodes.assign(pads.size(), vector<vector<Step>>(1));
  for (size_t p = 0; p < pads.size(); p++) {
    const Pad &P = pads[p];
    if (P.npth) continue;
    double best = 1e9;
    int bc = 0;
    forDisc(P.x, P.y, std::max(P.hx, P.hy) + H, [&](int c, double x, double y) {
      double d = padDist(P, x, y);
      if (d < -0.03)
        for (int l = 0; l < 2; l++) if (P.sides >> l & 1) padNodes[p][0].push_back({c, (int8_t)l});
      if (d < best) { best = d; bc = c; }
    });
    if (padNodes[p][0].empty())
      for (int l = 0; l < 2; l++) if (P.sides >> l & 1) padNodes[p][0].push_back({bc, (int8_t)l});
  }
  use_.assign((size_t)types.size() * 2 * NC, 0);
  mark_.assign((size_t)types.size() * 2 * NC, 0);
  hole_.assign((size_t)types.size() * NC, 0);
  hmark_.assign((size_t)types.size() * NC, 0);
  hist_.assign(2 * NC, 0);
  g_.assign(2 * NC, 0); par_.assign(2 * NC, 0); seen_.assign(2 * NC, 0); goal_.assign(2 * NC, 0); tree_.assign(2 * NC, 0);
  wsel_.assign(2 * NC, 0); near_.assign(NC, 0); closed_.assign(2 * NC, 0);
  fprintf(stderr, "grid %dx%d, %zu types, %zu nets, setup %.1fs\n", NX, NY, types.size(), routable.size(), now() - t0);

  std::mt19937 rng(1);
  // units of work: one per signal net; plane nets in clusters of nearby pads
  vector<int> routable_;
  for (int ni : routable) {
    nets[ni].self = ni;
        units_.push_back(nets[ni]);
  }
  int NU = units_.size();
  auto span = [&](int u) {
    double a = 1e9, b = 1e9, c = -1e9, d = -1e9;
    for (int p : units_[u].pads) { a = std::min(a, pads[p].x); b = std::min(b, pads[p].y); c = std::max(c, pads[p].x); d = std::max(d, pads[p].y); }
    return (c - a) + (d - b);
  };
  vector<Route> best(NU), cur(NU);
  double bestScore = 1e30;
  auto score = [&](vector<Route> &rs) { double s = 0; for (int u = 0; u < NU; u++) s += costOf(rs[u]); return s; };
  auto report = [&](const char *what) {
    int open = 0, vias = 0;
    double len = 0;
    for (int u = 0; u < NU; u++) { open += best[u].failed; vias += viasOf(best[u]).size(); len += lengthOf(best[u]); }
    fprintf(stderr, "%.1fs %s: open %d vias %d length %.1f\n", now() - t0, what, open, vias, len);
  };
  auto clearAll = [&]() {
    std::fill(use_.begin(), use_.end(), 0);
    std::fill(hole_.begin(), hole_.end(), 0);
    std::fill(hist_.begin(), hist_.end(), 0);
    for (auto &r : cur) r = Route();
  };
  auto put = [&](int u, Route r) { cur[u] = std::move(r); stamp(units_[u].self, cur[u]); };

  // phase 1: negotiated congestion, from several orders and via costs
  for (int start = 0; start == 0 || (now() - t0 < budget * 0.15 && start < 8); start++) {
    clearAll();
    vector<int> order(NU);
    for (int u = 0; u < NU; u++) order[u] = u;
    std::stable_sort(order.begin(), order.end(), [&](int a, int b) { return span(a) < span(b); });
    if (start) std::shuffle(order.begin(), order.end(), rng);
    Params P;
    P.viaCost = VIA_MM / H * (start % 3 == 0 ? 1.0 : start % 3 == 1 ? 0.6 : 1.6);
    P.pres = 0.5;
    bool clean = false;
    for (int it = 0; it < 60 && now() - t0 < budget * 0.5; it++) {
      for (int u : order) {
        if (it && !cur[u].failed && !conflicts(units_[u].self, cur[u], false)) continue;
        unstamp(cur[u]);
        put(u, routeNet(u, P, rng, start > 0));
      }
      int bad = 0;
      for (int u : order) bad += conflicts(units_[u].self, cur[u], true);
      if (!bad) { clean = true; break; }
      P.pres = std::min(P.pres * 1.6, 1000.0);
    }
    if (!clean) {   // legalise: rip offenders and route them with other copper as a wall
      for (int u : order)
        if (conflicts(units_[u].self, cur[u], false)) {
          unstamp(cur[u]);
          Params Q = P; Q.hard = true;
          put(u, routeNet(u, Q, rng, false));
        }
    }
    double s = score(cur);
    if (s < bestScore) {
      bestScore = s;
      best = cur;
      writeResult(argv[2], units_, best);
      report("negotiated");
    }
  }

  // phase 2: large-neighbourhood search: rip a few nearby units, reroute them with all else as a wall
  clearAll();
  cur = best;
  for (auto &r : cur) restamp(r);
  double lastGain = now(), lastWrite = now();
  double reserve = std::min(12.0, budget * 0.12);   // left for the any-angle clean-up
  bool dirty = false;
  long rounds = 0, gains = 0;
  // threshold accepting: small losses are allowed early on; the best state is kept aside
  vector<int> picks;
  for (int u = 0; u < NU; u++)
    for (int i = 0; i < (units_[u].plane ? std::max(1, (int)units_[u].pads.size() / 4) : 1); i++) picks.push_back(u);
  double curScore = score(cur), lnsStart = now(), lastLog = now();
  bestScore = curScore;
  double lnsLen = std::max(1.0, budget - reserve - (lnsStart - t0));
  int cyclesDone = 0;
  while (now() - t0 < budget - reserve && now() - lastGain < std::max(90.0, budget * 0.6)) {
    rounds++;
    // several anneal cycles when there is time, each restarting from the best state
    int cycle = std::max(1, (int)std::lround(lnsLen / CYCLE_S));
    double pos = (now() - lnsStart) / (lnsLen / cycle);
    if ((int)pos > cyclesDone && (int)pos < cycle) {
      cyclesDone = (int)pos;
      clearAll();
      cur = best;
      for (auto &r : cur) restamp(r);
      curScore = bestScore;
    }
    double allow = T0 * std::max(0.0, 1 - (pos - (int)pos) / 0.75);
    if (now() - lastLog > 30) { fprintf(stderr, "%.0fs round %ld current %.1f best %.1f\n", now() - t0, rounds, curScore, bestScore); lastLog = now(); }
    // large plane nets are picked more often: each move only touches a few of their pads
    int seed = picks[rng() % picks.size()];
    vector<int> fails;
    for (int u = 0; u < NU; u++) if (cur[u].failed) fails.push_back(u);
    if (!fails.empty() && rng() % 2) seed = fails[rng() % fails.size()];
    vector<int> S = {seed};
    int extra = rng() % (fails.empty() ? 5 : 8);
    if (extra) {
      const Pad &at = pads[units_[seed].pads[rng() % units_[seed].pads.size()]];
      double x = at.x, y = at.y;
      if (!cur[seed].paths.empty() && rng() % 2) {
        const Path &p = cur[seed].paths[rng() % cur[seed].paths.size()];
        int c = p.s[rng() % p.s.size()].c;
        x = px(c); y = py(c);
      }
      double rad = 0.8 + (rng() % 30) / 10.0;
      vector<int> near;
      for (int u = 0; u < NU; u++) {
        if (u == seed) continue;
        bool hit = false;
        for (const Path &p : cur[u].paths) {
          for (size_t i = 0; i < p.s.size() && !hit; i += 3) hit = hypot(px(p.s[i].c) - x, py(p.s[i].c) - y) < rad;
          if (hit) break;
        }
        for (int p : units_[u].pads) if (hypot(pads[p].x - x, pads[p].y - y) < rad) hit = true;
        if (hit) near.push_back(u);
      }
      std::shuffle(near.begin(), near.end(), rng);
      for (int i = 0; i < extra && i < (int)near.size(); i++) S.push_back(near[i]);
    }
    std::shuffle(S.begin(), S.end(), rng);
    double before = 0, after = 0;
    vector<Route> saved;
    vector<vector<int>> drop(S.size());
    {
      const Pad &at = pads[units_[seed].pads[rng() % units_[seed].pads.size()]];
      for (size_t k = 0; k < S.size(); k++) {
        const Net &n = units_[S[k]];
        if (!n.plane) continue;
        vector<std::pair<double, int>> d;
        for (int p : n.pads) d.push_back({hypot(pads[p].x - at.x, pads[p].y - at.y) * (1 + (rng() % 100) / 200.0), p});
        std::sort(d.begin(), d.end());
        size_t cnt = 1 + rng() % 7;
        for (size_t i = 0; i < d.size() && i < cnt; i++) drop[k].push_back(d[i].second);
      }
    }
    for (int u : S) { before += costOf(cur[u]); unstamp(cur[u]); saved.push_back(std::move(cur[u])); }
    Params P;
    P.hard = true;
    P.viaCost = VIA_MM / H * (0.6 + (rng() % 9) / 10.0);
    P.jitter = (rng() % 3 == 0) ? 0.15 : 0.0;
    P.salt = rng();
    size_t done = 0;
    int margin = (int)((3 + rng() % 12) / H);
    // what a plane net keeps stays in place as a wall while the others are rerouted
    vector<Route> kept(S.size());
    for (size_t k = 0; k < S.size(); k++)
      if (units_[S[k]].plane) {
        kept[k] = prune(units_[S[k]], saved[k], drop[k]);
        stamp(units_[S[k]].self, kept[k]);
      }
    for (; done < S.size(); done++) {
      const Net &n = units_[S[done]];
      Params Q = P;
      Q.i0 = Q.j0 = 1 << 30; Q.i1 = Q.j1 = 0;
      auto grow = [&](int i, int j) { Q.i0 = std::min(Q.i0, i); Q.j0 = std::min(Q.j0, j); Q.i1 = std::max(Q.i1, i); Q.j1 = std::max(Q.j1, j); };
      for (int p : n.pads) grow((int)((pads[p].x - OX) / H), (int)((pads[p].y - OY) / H));
      for (const Path &pp : saved[done].paths) for (auto &st : pp.s) grow(st.c % NX, st.c / NX);
      Q.i0 -= margin; Q.j0 -= margin; Q.i1 += margin; Q.j1 += margin;
      Q.limit = (before + allow - after) / H * 1.3 + 60;
      if (n.plane) unstamp(kept[done]);
      put(S[done], routeNet(S[done], Q, rng, true, n.plane ? kept[done] : Route()));
      after += costOf(cur[S[done]]);
      if (after > before + allow + 1e-6) { done++; break; }
    }
    if (done == S.size() && after <= before + allow + 1e-6) {
      curScore += after - before;
      if (curScore < bestScore - 1e-3) { bestScore = curScore; best = cur; lastGain = now(); dirty = true; gains++; }
    } else {
      for (size_t i = 0; i < done; i++) unstamp(cur[S[i]]);
      for (size_t i = done; i < S.size(); i++) if (units_[S[i]].plane) unstamp(kept[i]);
      for (size_t i = 0; i < S.size(); i++) { cur[S[i]] = std::move(saved[i]); restamp(cur[S[i]]); }
    }
    if (dirty && now() - lastWrite > 5) {
      writeResult(argv[2], units_, best); lastWrite = now(); dirty = false;
    }
  }
  writeResult(argv[2], units_, best, t0 + budget);
  fprintf(stderr, "lns rounds %ld gains %ld\n", rounds, gains);
  report("final");
}
