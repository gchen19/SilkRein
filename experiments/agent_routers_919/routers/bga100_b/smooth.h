// Any-angle clean-up of a finished result: pull each track run tight against the exact obstacle shapes.
struct Pt { double x, y; };
struct Run { int net, layer; double w, clear; vector<Pt> p; };
struct ViaOut { int net; Pt at; double d, drill, clear; };

static double ptSeg(Pt q, Pt a, Pt b) { return segDist({a.x, a.y, b.x, b.y}, q.x, q.y); }
static double segSeg(Pt a, Pt b, Pt c, Pt d) {
  auto cr = [](Pt o, Pt u, Pt v) { return (u.x - o.x) * (v.y - o.y) - (u.y - o.y) * (v.x - o.x); };
  if (cr(a, b, c) * cr(a, b, d) < 0 && cr(c, d, a) * cr(c, d, b) < 0) return 0;
  return std::min({ptSeg(a, c, d), ptSeg(b, c, d), ptSeg(c, a, b), ptSeg(d, a, b)});
}
static bool legal(Pt a, Pt b, const Run &r, const vector<Run> &runs, const vector<ViaOut> &vias) {
  const double slack = 0.002;
  double half = r.w / 2;
  double lx = std::min(a.x, b.x), hx = std::max(a.x, b.x), ly = std::min(a.y, b.y), hy = std::max(a.y, b.y);
  auto far = [&](double x0, double y0, double x1, double y1, double m) { return x0 > hx + m || x1 < lx - m || y0 > hy + m || y1 < ly - m; };
  for (const Pad &p : pads) {
    if (!p.npth && (p.net == r.net || !(p.sides >> r.layer & 1))) continue;
    double ext = p.hx + p.hy;
    double cp = r.clear;
    if (p.npth) cp = std::max(holeC, r.clear);
    else
      for (const Net &n : nets)
        if (n.id == p.net) cp = std::max(cp, n.clear);
    double need = half + cp + slack;
    if (far(p.x - ext, p.y - ext, p.x + ext, p.y + ext, need)) continue;
    double lo = 0, up = 1;     // distance to a convex shape is convex along the segment
    auto f = [&](double t) { return padDist(p, a.x + t * (b.x - a.x), a.y + t * (b.y - a.y)); };
    for (int i = 0; i < 40; i++) {
      double m1 = lo + (up - lo) / 3, m2 = up - (up - lo) / 3;
      if (f(m1) < f(m2)) up = m2;
      else lo = m1;
    }
    if (f(lo) < need) return false;
  }
  for (const Run &o : runs) {
    if (o.net == r.net || o.layer != r.layer) continue;
    double need = half + o.w / 2 + std::max(r.clear, o.clear) + slack;
    for (size_t i = 0; i + 1 < o.p.size(); i++) {
      Pt c = o.p[i], d = o.p[i + 1];
      if (far(std::min(c.x, d.x), std::min(c.y, d.y), std::max(c.x, d.x), std::max(c.y, d.y), need)) continue;
      if (segSeg(a, b, c, d) < need) return false;
    }
  }
  for (const ViaOut &v : vias) {
    if (v.net == r.net) continue;
    double need = half + std::max(v.d / 2 + std::max(r.clear, v.clear), v.drill / 2 + viaHoleC) + slack;
    if (far(v.at.x, v.at.y, v.at.x, v.at.y, need)) continue;
    if (ptSeg(v.at, a, b) < need) return false;
  }
  for (const Edge &e : edges)
    if (segSeg(a, b, {e.x0, e.y0}, {e.x1, e.y1}) < half + edgeC + slack) return false;
  return true;
}
// move each corner towards the straight line between its neighbours, as far as the rules allow
static void tighten(Run &r, const vector<Run> &runs, const vector<ViaOut> &vias) {
  for (size_t k = 1; k + 1 < r.p.size(); k++) {
    Pt a = r.p[k - 1], b = r.p[k], c = r.p[k + 1];
    double vx = c.x - a.x, vy = c.y - a.y, L = vx * vx + vy * vy;
    double t = L > 0 ? std::clamp(((b.x - a.x) * vx + (b.y - a.y) * vy) / L, 0.0, 1.0) : 0;
    Pt m = {a.x + t * vx, a.y + t * vy};
    double lo = 0, up = 1;
    for (int i = 0; i < 9; i++) {
      double mid = (lo + up) / 2;
      Pt q = {b.x + (m.x - b.x) * mid, b.y + (m.y - b.y) * mid};
      if (legal(a, q, r, runs, vias) && legal(q, c, r, runs, vias)) lo = mid;
      else up = mid;
    }
    if (lo > 0.01) r.p[k] = {b.x + (m.x - b.x) * lo, b.y + (m.y - b.y) * lo};
  }
}
static void smooth(vector<Run> &runs, const vector<ViaOut> &vias, double deadline) {
  for (double piece : {2.0, 0.8, 0.4, 3.0, 1.2})
    for (Run &r : runs) {
      if (now() > deadline) return;
      if (r.p.size() < 3) continue;
      vector<Pt> q = {r.p[0]};
      for (size_t i = 1; i < r.p.size(); i++) {
        Pt a = r.p[i - 1], b = r.p[i];
        int n = std::max(1, (int)ceil(hypot(b.x - a.x, b.y - a.y) / piece));
        for (int k = 1; k <= n; k++) q.push_back({a.x + (b.x - a.x) * k / n, a.y + (b.y - a.y) * k / n});
      }
      vector<Pt> out = {q[0]};
      size_t i = 0;
      while (i + 1 < q.size()) {
        size_t j = std::min(q.size() - 1, i + 80);
        while (j > i + 1 && !legal(q[i], q[j], r, runs, vias)) j--;
        out.push_back(q[j]);
        i = j;
      }
      vector<Pt> s = {out[0]};       // drop collinear points
      for (size_t k = 1; k + 1 < out.size(); k++) {
        Pt a = s.back(), b = out[k], c = out[k + 1];
        if (fabs((b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x)) > 1e-7) s.push_back(b);
      }
      s.push_back(out.back());
      r.p = s;
      for (int it = 0; it < 3; it++) tighten(r, runs, vias);
    }
}
