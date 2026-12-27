// Board model: S-expression / JSON reading, shapes, rules. No board-specific data.
#pragma once
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <functional>
#include <map>
#include <set>
#include <sstream>
#include <string>
#include <vector>
using std::string; using std::vector;

struct P { double x = 0, y = 0; };
inline P operator+(P a, P b) { return {a.x + b.x, a.y + b.y}; }
inline P operator-(P a, P b) { return {a.x - b.x, a.y - b.y}; }
inline P operator*(P a, double k) { return {a.x * k, a.y * k}; }
inline double dot(P a, P b) { return a.x * b.x + a.y * b.y; }
inline double len(P a) { return std::sqrt(a.x * a.x + a.y * a.y); }
inline double dist(P a, P b) { return len(a - b); }
inline P lerp(P a, P b, double t) { return a + (b - a) * t; }
inline P closestOnSeg(P p, P a, P b) {
  P d = b - a; double q = dot(d, d);
  if (q < 1e-18) return a;
  return a + d * std::clamp(dot(p - a, d) / q, 0.0, 1.0);
}

// Every piece of copper, hole and outline is a rotated box core inflated by a radius.
struct Shape {
  P c; double hx = 0, hy = 0, ux = 1, uy = 0, r = 0;  // (ux,uy) = local x axis
  P loc(P p) const { P d = p - c; return {d.x * ux + d.y * uy, -d.x * uy + d.y * ux}; }
  P glob(P q) const { return {c.x + q.x * ux - q.y * uy, c.y + q.x * uy + q.y * ux}; }
  double ex() const { return std::fabs(hx * ux) + std::fabs(hy * uy) + r; }
  double ey() const { return std::fabs(hx * uy) + std::fabs(hy * ux) + r; }
  static double boxPt(P q, double hx, double hy) {
    double dx = std::max(std::fabs(q.x) - hx, 0.0), dy = std::max(std::fabs(q.y) - hy, 0.0);
    return std::sqrt(dx * dx + dy * dy);
  }
  double core(P p) const { return boxPt(loc(p), hx, hy); }
  // distance from a segment to the box core
  double core(P p, P q) const {
    P a = loc(p), b = loc(q);
    if (hx == 0 && hy == 0) return len(closestOnSeg({0, 0}, a, b));
    double t0 = 0, t1 = 1; P d = b - a; bool hit = true;
    auto clip = [&](double p0, double dd, double h) {
      if (std::fabs(dd) < 1e-12) { if (std::fabs(p0) > h) hit = false; return; }
      double u = (-h - p0) / dd, v = (h - p0) / dd; if (u > v) std::swap(u, v);
      t0 = std::max(t0, u); t1 = std::min(t1, v);
    };
    clip(a.x, d.x, hx); if (hit) clip(a.y, d.y, hy);
    if (hit && t0 <= t1) return 0;
    double m = std::min(boxPt(a, hx, hy), boxPt(b, hx, hy));
    for (int i = 0; i < 4; i++) {
      P k{i & 1 ? hx : -hx, i & 2 ? hy : -hy};
      m = std::min(m, dist(k, closestOnSeg(k, a, b)));
      if (hy == 0 && i == 1) break;
    }
    return m;
  }
  static Shape seg(P a, P b, double r) {
    Shape s; s.c = (a + b) * 0.5; double l = dist(a, b); s.hx = l / 2; s.r = r;
    if (l > 1e-9) { s.ux = (b.x - a.x) / l; s.uy = (b.y - a.y) / l; }
    return s;
  }
  static Shape disc(P a, double r) { Shape s; s.c = a; s.r = r; return s; }
};

struct NetClass { double clr = 0.2, w = 0.2, via = 0.6, drill = 0.3; };
struct Pad { Shape s; int net; uint32_t layers; bool tht; Shape hole; bool hasHole, npth; };
struct NetInfo { string name; int num; NetClass c; int plane = -1; vector<int> pads; };
struct Board {
  vector<string> layers;      // signal layers, routing order
  vector<Pad> pads; vector<NetInfo> nets; vector<Shape> edges;
  double holeClr = 0.25, h2h = 0.25, edgeClr = 0.5, minW = 0, minClr = 0;
  vector<int> planeNets;      // one entry per plane layer
  string text; double x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
};

struct Sx { string v; vector<Sx> k; bool list = false;
  const Sx* get(const char* n) const { for (auto& c : k) if (c.list && !c.k.empty() && c.k[0].v == n) return &c; return nullptr; }
  double num(size_t i) const { return i < k.size() ? atof(k[i].v.c_str()) : 0; }
};
inline Sx parseSx(const string& t) {
  vector<Sx> st(1); size_t i = 0, n = t.size();
  while (i < n) {
    char c = t[i];
    if (c == '(') { st.emplace_back(); st.back().list = true; i++; }
    else if (c == ')') { Sx x = std::move(st.back()); st.pop_back(); st.back().k.push_back(std::move(x)); i++; }
    else if (c == '"') { Sx a; i++; while (t[i] != '"') { if (t[i] == '\\') i++; a.v += t[i++]; } i++; st.back().k.push_back(a); }
    else if (isspace((unsigned char)c)) i++;
    else { Sx a; while (i < n && !isspace((unsigned char)t[i]) && t[i] != '(' && t[i] != ')') a.v += t[i++]; st.back().k.push_back(a); }
  }
  return st[0].k.at(0);
}
struct Js { string s; double n = 0; std::map<string, Js> o; vector<Js> a;
  const Js* at(const string& k) const { auto i = o.find(k); return i == o.end() ? nullptr : &i->second; }
  double num(const string& k, double d) const { auto j = at(k); return j ? j->n : d; }
};
inline Js parseJs(const string& t, size_t& i) {
  auto ws = [&] { while (i < t.size() && (isspace((unsigned char)t[i]) || t[i] == ',' || t[i] == ':')) i++; };
  ws(); Js j;
  auto str = [&] { string s; i++; while (t[i] != '"') { if (t[i] == '\\') i++; s += t[i++]; } i++; return s; };
  if (t[i] == '{') { i++; for (ws(); t[i] != '}'; ws()) { string k = str(); j.o[k] = parseJs(t, i); } i++; }
  else if (t[i] == '[') { i++; for (ws(); t[i] != ']'; ws()) j.a.push_back(parseJs(t, i)); i++; }
  else if (t[i] == '"') j.s = str();
  else { string s; while (i < t.size() && !strchr(",]} \n\r\t", t[i])) s += t[i++]; j.s = s; j.n = atof(s.c_str()); }
  return j;
}
inline string slurp(const string& p) { std::ifstream f(p); std::stringstream s; s << f.rdbuf(); return s.str(); }
inline bool glob(const char* p, const char* s) {
  if (!*p) return !*s;
  if (*p == '*') return glob(p + 1, s) || (*s && glob(p, s + 1));
  return *s && (*p == '?' || *p == *s) && glob(p + 1, s + 1);
}

inline Board loadBoard(const string& path) {
  Board b; b.text = slurp(path); Sx r = parseSx(b.text);
  string stem = path.substr(0, path.rfind('.'));
  std::map<string, NetClass> cls; std::map<string, int> prio; vector<std::pair<string, string>> pats;
  double minVia = 0, minDrill = 0; NetClass def;
  string pro = slurp(stem + ".kicad_pro");
  if (!pro.empty()) {
    size_t i = 0; Js j = parseJs(pro, i);
    if (auto bd = j.at("board")) if (auto ds = bd->at("design_settings")) if (auto ru = ds->at("rules")) {
      b.holeClr = ru->num("min_hole_clearance", b.holeClr); b.h2h = ru->num("min_hole_to_hole", b.h2h);
      b.edgeClr = ru->num("min_copper_edge_clearance", b.edgeClr); b.minW = ru->num("min_track_width", 0);
      b.minClr = ru->num("min_clearance", 0); minVia = ru->num("min_via_diameter", 0); minDrill = ru->num("min_through_hole_diameter", 0);
    }
    if (auto ns = j.at("net_settings")) {
      if (auto cs = ns->at("classes")) for (auto& c : cs->a) {
        NetClass k; k.clr = std::max(c.num("clearance", k.clr), b.minClr); k.w = std::max(c.num("track_width", k.w), b.minW);
        k.via = std::max(c.num("via_diameter", k.via), minVia); k.drill = std::max(c.num("via_drill", k.drill), minDrill);
        string nm = c.at("name")->s; cls[nm] = k; prio[nm] = (int)c.num("priority", 0); if (nm == "Default") def = k;
      }
      if (auto ps = ns->at("netclass_patterns")) for (auto& p : ps->a) pats.push_back({p.at("pattern")->s, p.at("netclass")->s});
    }
  }
  string dru = slurp(stem + ".kicad_dru");
  if (dru.find("(constraint") != string::npos) fprintf(stderr, "note: custom rules present; hole clearance is kept at the stricter board value\n");
  // layers: a copper layer that carries a zone on an inner layer is a plane
  vector<string> cu; std::map<string, string> zoneNet;
  for (auto& l : r.get("layers")->k) if (l.list && l.k.size() > 1 && l.k[1].v.size() > 3 && l.k[1].v.rfind(".Cu") == l.k[1].v.size() - 3) cu.push_back(l.k[1].v);
  std::map<string, int> netIdx; std::map<string, string> numName;
  for (auto& n : r.k) if (n.list && n.k[0].v == "net") {
    NetInfo ni; ni.num = atoi(n.k[1].v.c_str()); ni.name = n.k[2].v; ni.c = def; int best = 1 << 30;
    for (auto& p : pats) if (glob(p.first.c_str(), ni.name.c_str()) && cls.count(p.second) && prio[p.second] < best) { ni.c = cls[p.second]; best = prio[p.second]; }
    netIdx[ni.name] = (int)b.nets.size(); b.nets.push_back(ni);
  }
  for (auto& z : r.k) if (z.list && z.k[0].v == "zone" && !z.get("keepout")) {
    auto nn = z.get("net_name"); auto la = z.get("layer");
    if (nn && la && la->k[1].v[0] == 'I' && netIdx.count(nn->k[1].v)) zoneNet[la->k[1].v] = nn->k[1].v;
  }
  for (auto& l : cu) if (!zoneNet.count(l)) b.layers.push_back(l);
  for (auto& z : zoneNet) { int n = netIdx[z.second]; b.nets[n].plane = (int)b.planeNets.size(); b.planeNets.push_back(n); }
  auto layerMask = [&](const Sx* ls) { uint32_t m = 0; for (size_t i = 1; i < ls->k.size(); i++) for (size_t l = 0; l < b.layers.size(); l++) if (ls->k[i].v == "*.Cu" || ls->k[i].v == b.layers[l]) m |= 1u << l; return m; };
  for (auto& f : r.k) if (f.list && f.k[0].v == "footprint") {
    auto at = f.get("at"); double fa = at->num(3) * M_PI / 180; P fp{at->num(1), at->num(2)};
    for (auto& p : f.k) if (p.list && p.k[0].v == "pad") {
      Pad d; d.layers = layerMask(p.get("layers")); auto pa = p.get("at"); auto sz = p.get("size");
      string type = p.k[2].v, shp = p.k[3].v; double qx = pa->num(1), qy = pa->num(2);
      d.s.c = {fp.x + qx * cos(fa) + qy * sin(fa), fp.y - qx * sin(fa) + qy * cos(fa)};
      double a = pa->num(3) * M_PI / 180; d.s.ux = cos(a); d.s.uy = -sin(a);
      double hx = sz->num(1) / 2, hy = sz->num(2) / 2, rr = 0;
      if (shp == "circle" || shp == "oval") rr = std::min(hx, hy);
      else if (shp == "roundrect") rr = std::min(hx, hy) * 2 * (p.get("roundrect_rratio") ? p.get("roundrect_rratio")->num(1) : 0.25);
      else if (shp != "rect") fprintf(stderr, "note: pad shape %s is treated as its rectangle\n", shp.c_str());
      d.s.hx = hx - rr; d.s.hy = hy - rr; d.s.r = rr;
      d.npth = type == "np_thru_hole"; d.tht = type == "thru_hole"; d.hasHole = false;
      if (auto dr = p.get("drill")) if (dr->k.size() > 1) {
        bool ov = dr->k[1].v == "oval"; double dx = dr->num(ov ? 2 : 1) / 2, dy = ov && dr->k.size() > 3 && !dr->k[3].list ? dr->num(3) / 2 : dx;
        d.hasHole = true; d.hole = d.s; d.hole.r = std::min(dx, dy); d.hole.hx = dx - d.hole.r; d.hole.hy = dy - d.hole.r;
      }
      if (d.npth) d.layers = 0;
      auto n = p.get("net"); d.net = -1;
      if (n && n->k.size() > 2 && netIdx.count(n->k[2].v)) d.net = netIdx[n->k[2].v];
      if (!d.layers && !d.hasHole) continue;
      if (d.net >= 0) b.nets[d.net].pads.push_back((int)b.pads.size());
      b.pads.push_back(d);
    }
  }
  auto addEdge = [&](P a, P c, double w) { b.edges.push_back(Shape::seg(a, c, w / 2)); for (P q : {a, c}) { b.x0 = std::min(b.x0, q.x); b.x1 = std::max(b.x1, q.x); b.y0 = std::min(b.y0, q.y); b.y1 = std::max(b.y1, q.y); } };
  for (auto& g : r.k) if (g.list && g.get("layer") && g.get("layer")->k[1].v == "Edge.Cuts") {
    string k = g.k[0].v; double w = g.get("stroke") && g.get("stroke")->get("width") ? g.get("stroke")->get("width")->num(1) : 0;
    auto pt = [&](const char* n) { auto x = g.get(n); return P{x->num(1), x->num(2)}; };
    if (k == "gr_line") addEdge(pt("start"), pt("end"), w);
    else if (k == "gr_rect") { P a = pt("start"), c = pt("end"); addEdge(a, {c.x, a.y}, w); addEdge({c.x, a.y}, c, w); addEdge(c, {a.x, c.y}, w); addEdge({a.x, c.y}, a, w); }
    else if (k == "gr_arc" || k == "gr_circle") {
      P o, s; double sw = 2 * M_PI;
      if (k == "gr_circle") { o = pt("center"); s = pt("end"); }
      else { s = pt("start"); P m = pt("mid"), e = pt("end"); double d = 2 * (s.x * (m.y - e.y) + m.x * (e.y - s.y) + e.x * (s.y - m.y));
        double A = dot(s, s), B = dot(m, m), C = dot(e, e); o = {(A * (m.y - e.y) + B * (e.y - s.y) + C * (s.y - m.y)) / d, (A * (e.x - m.x) + B * (s.x - e.x) + C * (m.x - s.x)) / d};
        double a0 = atan2(s.y - o.y, s.x - o.x), am = atan2(m.y - o.y, m.x - o.x), a1 = atan2(e.y - o.y, e.x - o.x);
        auto nz = [](double v) { while (v < 0) v += 2 * M_PI; return v; }; double q = nz(a1 - a0); sw = nz(am - a0) < q ? q : q - 2 * M_PI; }
      double R = dist(o, s), a0 = atan2(s.y - o.y, s.x - o.x); P pr = s; int N = 48;
      for (int i = 1; i <= N; i++) { P q{o.x + R * cos(a0 + sw * i / N), o.y + R * sin(a0 + sw * i / N)}; addEdge(pr, q, w); pr = q; }
    }
  }
  return b;
}
